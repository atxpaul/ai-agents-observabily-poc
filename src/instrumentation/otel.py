"""One OpenTelemetry pipeline for API, graph, agent, tool and model spans."""

import os
from contextlib import contextmanager

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from src.config import Config

tracer = trace.get_tracer(__name__)


@contextmanager
def observation(name: str, kind: str):
    with tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False,
        attributes={"langfuse.observation.type": kind},
    ) as span:
        try:
            yield span
        except Exception as error:
            span.set_attribute("error.type", type(error).__name__)
            span.set_status(trace.StatusCode.ERROR)
            raise


def exporting(signal: str) -> bool:
    """Honour OTEL_{TRACES,METRICS,LOGS}_EXPORTER=none, as the OpenTelemetry SDK does."""
    return os.getenv(f"OTEL_{signal}_EXPORTER", "otlp").strip().lower() != "none"


def setup_otel(app):
    os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4320")
    resource = Resource.create({
        "service.name": os.getenv("OTEL_SERVICE_NAME", Config.SERVICE_NAME),
        "service.version": Config.SERVICE_VERSION,
        "deployment.environment.name": Config.DEPLOYMENT_ENV,
    })
    trace_provider = TracerProvider(resource=resource)
    trace.set_tracer_provider(trace_provider)
    if exporting("TRACES"):
        trace_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))

    metric_readers = [PeriodicExportingMetricReader(OTLPMetricExporter())] if exporting("METRICS") else []
    metrics_provider = MeterProvider(resource=resource, metric_readers=metric_readers)
    metrics.set_meter_provider(metrics_provider)

    logs_provider = LoggerProvider(resource=resource)
    if exporting("LOGS"):
        logs_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))

    FastAPIInstrumentor.instrument_app(
        app, excluded_urls="/metrics,/health", exclude_spans=["receive", "send"],
    )
    return logs_provider
