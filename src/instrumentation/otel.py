import os
from typing import Optional
from opentelemetry import trace, metrics
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.langchain import LangchainInstrumentor


def setup_otel(app: Optional[object] = None):
    service_name = os.getenv("OTEL_SERVICE_NAME", "agentic-demo")
    resource = Resource.create({"service.name": service_name})

    trace_provider = TracerProvider(resource=resource)
    trace.set_tracer_provider(trace_provider)
    span_exporter = OTLPSpanExporter(endpoint=os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", os.getenv(
        "OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4320") + "/v1/traces"))
    trace_processor = BatchSpanProcessor(span_exporter)
    trace_provider.add_span_processor(trace_processor)

    metric_reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=os.getenv(
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4320") + "/v1/metrics")))
    metrics_provider = MeterProvider(
        resource=resource, metric_readers=[metric_reader])
    metrics.set_meter_provider(metrics_provider)

    logs_provider = LoggerProvider(resource=resource)
    log_exporter = OTLPLogExporter(endpoint=os.getenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", os.getenv(
        "OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4320") + "/v1/logs"))
    logs_provider.add_log_record_processor(
        BatchLogRecordProcessor(log_exporter))

    if app:
        FastAPIInstrumentor.instrument_app(
            app, excluded_urls="/metrics,/health,/livez,/readyz",)
    LangchainInstrumentor().instrument()

    return trace_provider, metrics_provider, logs_provider
