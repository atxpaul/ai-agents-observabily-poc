"""FastAPI entry point for the invoice review demo."""

import json
import time

from fastapi import FastAPI, HTTPException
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


@app.get("/health")
def health():
    return {"status": "healthy", "service": Config.SERVICE_NAME, "version": Config.SERVICE_VERSION}


@app.get("/metrics")
def metrics_endpoint():
    return Response(content=get_metrics(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.post("/run", response_model=InvoiceResponse)
def run(payload: InvoiceRequest) -> InvoiceResponse:
    started = time.monotonic()
    status = "500"
    # Retain the HTTP parent when the collector sends the workflow hierarchy.
    trace.get_current_span().set_attribute("langfuse.observation.type", "span")
    with observation("workflow.invoice_review", "chain") as span:
        trace_id = f"{span.get_span_context().trace_id:032x}"
        span.set_attribute("langfuse.trace.name", "invoice-review")
        span.set_attribute("invoice.line_count", len(payload.invoice.lines))
        try:
            decision = graph.invoke({"request": payload})["review"]
            result = InvoiceResponse(trace_id=trace_id, **decision.model_dump())
            span.set_attribute("langfuse.observation.output", json.dumps({
                "disposition": decision.disposition, "finding_count": len(decision.findings),
            }))
            logger.info("Invoice review completed", extra={
                "trace_id": trace_id, "disposition": decision.disposition,
            })
            review_counter.labels(disposition=decision.disposition).inc()
            status = "200"
            return result
        except Exception as error:
            error_type = type(error).__name__
            span.set_attribute("error.type", error_type)
            span.set_status(trace.StatusCode.ERROR)
            logger.error("Invoice review failed", extra={"trace_id": trace_id, "error_type": error_type})
            raise HTTPException(500, "Invoice review failed", headers={"X-Trace-Id": trace_id}) from None
        finally:
            request_counter.labels(method="POST", endpoint="/run", status=status).inc()
            request_duration.labels(method="POST", endpoint="/run").observe(time.monotonic() - started)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765)
