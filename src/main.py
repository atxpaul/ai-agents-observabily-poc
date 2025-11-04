"""FastAPI main application."""
import time
import json
from typing import Dict, Any
from fastapi import FastAPI, Request, Body
from fastapi.responses import JSONResponse, Response
from opentelemetry import trace
from prometheus_client import Counter, Histogram
from src.config import Config
from src.instrumentation.otel import setup_otel
from src.instrumentation.logging import setup_logging
from src.instrumentation.metrics import setup_prometheus_metrics, get_metrics
from src.graph import run_agent_graph


app = FastAPI(title="AI Multi-Agent Demo")

# Setup observability
trace_provider, metrics_provider, logs_provider = setup_otel(app)
logger = setup_logging(logs_provider)
request_counter, request_duration = setup_prometheus_metrics()

tracer = trace.get_tracer(__name__)


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy", "service": Config.SERVICE_NAME, "version": Config.SERVICE_VERSION}


@app.get("/metrics")
async def metrics_endpoint():
    """Prometheus metrics endpoint."""
    return Response(content=get_metrics(), media_type="text/plain")


@app.post("/run")
async def run(payload: Dict[str, Any] = Body(...)):
    start_time = time.time()

    with tracer.start_as_current_span("api.run") as span:
        goal = payload.get("goal", "No goal provided")
        user_id = payload.get("user_id", "anonymous")
        session_id = payload.get("session_id", "default")

        trace_id = format(span.get_span_context().trace_id, '032x')

        span.set_attribute("gen_ai.system", "app")

        input_json = json.dumps(payload, ensure_ascii=False)[:8000]
        span.set_attribute("gen_ai.input_messages", input_json)
        span.set_attribute("input", input_json)
        span.set_attribute("langfuse.trace.input", input_json)

        span.set_attribute("langfuse.user.id", user_id)
        span.set_attribute("langfuse.session.id", session_id)
        span.set_attribute("api.goal", goal[:100])

        logger.info("Starting agent execution", extra={
            "trace_id": trace_id,
            "goal": goal[:50],
            "user_id": user_id
        })

        try:
            result = run_agent_graph(goal)

            latency_ms = int((time.time() - start_time) * 1000)

            response_data = {
                "trace_id": trace_id,
                "goal": goal,
                "steps": result["steps"],
                "outputs": result["outputs"],
                "latency_ms": latency_ms,
            }

            span.set_attribute("api.latency_ms", latency_ms)
            span.set_attribute("api.success", True)

            output_json = json.dumps(response_data, ensure_ascii=False)[:8000]
            span.set_attribute("gen_ai.response.output", output_json)
            span.set_attribute("output", output_json)
            span.set_attribute("langfuse.trace.output", output_json)

            logger.info("Agent execution completed", extra={
                "trace_id": trace_id,
                "latency_ms": latency_ms,
                "steps_count": len(result["steps"])
            })

            request_counter.labels(
                method="POST", endpoint="/run", status="200").inc()
            request_duration.labels(
                method="POST", endpoint="/run").observe(latency_ms / 1000.0)

            return JSONResponse(content=response_data)

        except Exception as e:
            latency_ms = int((time.time() - start_time) * 1000)
            span.set_status(trace.Status(trace.StatusCode.ERROR, str(e)))
            span.set_attribute("api.error", str(e))
            span.set_attribute("api.success", False)

            err_json = json.dumps({"error": str(e)}, ensure_ascii=False)[:2000]
            span.set_attribute("gen_ai.response.output", err_json)
            span.set_attribute("output", err_json)
            span.set_attribute("langfuse.trace.output", err_json)

            logger.error("Agent execution failed", extra={
                "trace_id": trace_id,
                "error": str(e)
            })

            request_counter.labels(
                method="POST", endpoint="/run", status="500").inc()
            request_duration.labels(
                method="POST", endpoint="/run").observe(latency_ms / 1000.0)

            return JSONResponse(
                status_code=500,
                content={
                    "trace_id": trace_id,
                    "error": str(e),
                    "latency_ms": latency_ms
                }
            )

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
