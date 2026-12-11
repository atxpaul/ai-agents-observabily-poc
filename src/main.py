"""FastAPI entry point for the invoice review demo."""

import json
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, Counter

from src.config import Config
from src.graph import graph
from src.instrumentation.logging import setup_logging
from src.instrumentation.metrics import get_metrics, setup_prometheus_metrics
from src.instrumentation.otel import observation, setup_otel
from src.invoice import InvoiceRequest, InvoiceResponse
from src.llm import get_llm

get_llm()  # Validate the configured provider at startup.
app = FastAPI(title="Multi-agent invoice review")
logger = setup_logging(setup_otel(app))
request_counter, request_duration = setup_prometheus_metrics()
review_counter = Counter("invoice_reviews_total", "Completed invoice reviews", ["disposition"])


@app.middleware("http")
async def http_metrics(request: Request, call_next):
    """Count every response, including 422 validation errors raised before the handler."""
    started = time.monotonic()
    status = "500"
    try:
        response = await call_next(request)
        status = str(response.status_code)
        return response
    finally:
        route = request.scope.get("route")
        # Use the route template to keep label cardinality bounded.
        endpoint = getattr(route, "path", "unmatched")
        if endpoint != "/metrics":
            request_counter.labels(method=request.method, endpoint=endpoint, status=status).inc()
            request_duration.labels(method=request.method, endpoint=endpoint).observe(
                time.monotonic() - started)


@app.get("/health")
def health():
    return {"status": "healthy", "service": Config.SERVICE_NAME, "version": Config.SERVICE_VERSION}


@app.get("/metrics")
def metrics_endpoint():
    return Response(content=get_metrics(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.post("/run", response_model=InvoiceResponse)
def run(payload: InvoiceRequest) -> InvoiceResponse:
    # Retain the HTTP parent when the collector sends the workflow hierarchy.
    trace.get_current_span().set_attribute("langfuse.observation.type", "span")
    with observation("workflow.invoice_review", "chain") as span:
        trace_id = f"{span.get_span_context().trace_id:032x}"
        span.set_attribute("langfuse.trace.name", "invoice-review")
        span.set_attribute("invoice.line_count", len(payload.invoice.lines))
        # Shape only: document IDs, SKUs and prices stay out of telemetry.
        shape = json.dumps({
            "invoice_lines": len(payload.invoice.lines),
            "documents": ["invoice"] + [
                name for name in ("purchase_order", "receipt") if getattr(payload, name) is not None
            ],
        })
        span.set_attribute("langfuse.trace.input", shape)
        span.set_attribute("langfuse.observation.input", shape)
        try:
            decision = graph.invoke({"request": payload})["review"]
            result = InvoiceResponse(trace_id=trace_id, **decision.model_dump())
            output = json.dumps({
                "disposition": decision.disposition, "finding_count": len(decision.findings),
                "summary_source": decision.summary_source,
            })
            span.set_attribute("langfuse.observation.output", output)
            span.set_attribute("langfuse.trace.output", output)
            logger.info("Invoice review completed", extra={
                "trace_id": trace_id, "disposition": decision.disposition,
                "summary_source": decision.summary_source,
            })
            review_counter.labels(disposition=decision.disposition).inc()
            return result
        except Exception as error:
            error_type = type(error).__name__
            span.set_attribute("error.type", error_type)
            span.set_status(trace.StatusCode.ERROR)
            logger.error("Invoice review failed", extra={"trace_id": trace_id, "error_type": error_type})
            raise HTTPException(500, "Invoice review failed", headers={"X-Trace-Id": trace_id}) from None


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765)
