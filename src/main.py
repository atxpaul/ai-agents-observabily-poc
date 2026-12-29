"""FastAPI entry point for the ad writer demo."""

import json
import time

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST

from src.agents.writer import ModelUnavailable
from src.brief import AdBrief, AdList, AdResponse
from src.config import Config
from src.graph import graph
from src.instrumentation.logging import setup_logging
from src.instrumentation.metrics import ad_metrics, get_metrics, setup_prometheus_metrics
from src.instrumentation.otel import observation, setup_otel
from src.instrumentation.scores import send_scores
from src.llm import get_llm
from src.store import latest_ads, save_ad

get_llm()  # Validate the configured provider at startup.
app = FastAPI(title="Multi-agent ad writer")
logger = setup_logging(setup_otel(app))
request_counter, request_duration = setup_prometheus_metrics()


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


# Async, so both keep answering while ads occupy every worker thread.
@app.get("/health")
async def health():
    return {"status": "healthy", "service": Config.SERVICE_NAME, "version": Config.SERVICE_VERSION}


@app.get("/metrics")
async def metrics_endpoint():
    return Response(content=get_metrics(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.post("/run", response_model=AdResponse)
def run(brief: AdBrief) -> AdResponse:
    # Retain the HTTP parent when the collector sends the workflow hierarchy.
    trace.get_current_span().set_attribute("langfuse.observation.type", "span")
    with observation("workflow.write_ad", "chain") as span:
        started = time.monotonic()
        trace_id = f"{span.get_span_context().trace_id:032x}"
        span.set_attribute("langfuse.trace.name", "ad-writer")
        span.set_attribute("langfuse.trace.tags", [brief.channel])
        brief_json = brief.model_dump_json()
        span.set_attribute("langfuse.trace.input", brief_json)
        span.set_attribute("langfuse.observation.input", brief_json)
        try:
            rounds = graph.invoke({"brief": brief})["rounds"]
            last = rounds[-1]
            status = "approved" if last.approved else "max_rounds_reached"
            output = json.dumps({"status": status, "rounds": len(rounds), "ad": last.draft}, ensure_ascii=False)
            span.set_attribute("ad.status", status)
            span.set_attribute("ad.rounds", len(rounds))
            span.set_attribute("langfuse.observation.output", output)
            span.set_attribute("langfuse.trace.output", output)
            logger.info("Ad completed", extra={"trace_id": trace_id, "status": status, "rounds": len(rounds)})
            seconds = time.monotonic() - started
            ad_metrics.record_ad(status, seconds, len(rounds))
            send_scores(trace_id, rounds, seconds)
            response = AdResponse(trace_id=trace_id, status=status, ad=last.draft, rounds=rounds)
            save_ad(brief, response)
            return response
        except Exception as error:
            error_type = type(error).__name__
            span.set_attribute("error.type", error_type)
            span.set_status(trace.StatusCode.ERROR)
            ad_metrics.record_ad("failed", time.monotonic() - started)
            logger.error("Ad writing failed", extra={"trace_id": trace_id, "error_type": error_type})
            if isinstance(error, ModelUnavailable):
                raise HTTPException(502, "The writer model is unavailable", headers={"X-Trace-Id": trace_id}) from None
            raise HTTPException(500, "Ad writing failed", headers={"X-Trace-Id": trace_id}) from None


@app.get("/ads", response_model=AdList)
def ads(limit: int = Query(20, ge=1, le=100)) -> AdList:
    """The latest ads, newest first. Traced in Tempo only: no span here is marked for Langfuse."""
    trace_id = f"{trace.get_current_span().get_span_context().trace_id:032x}"
    return AdList(trace_id=trace_id, ads=latest_ads(limit))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765)
