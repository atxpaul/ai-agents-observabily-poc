// Grafana Alloy pipeline: collects telemetry from the app and routes it to each backend.
//
//   OTLP traces  -> batch -> Tempo (all spans) and Langfuse (LLM spans only)
//   OTLP metrics -> batch -> Prometheus
//   OTLP logs    -> batch -> Loki
//   /metrics     -> scrape -> Prometheus
//
// Components are wired by reference (for example, "<component>.input"), so their
// order in this file does not matter.
//
// --- Ingestion ---
//
// Entry point for OTLP telemetry pushed by the app.
// 4318 is the standard OTLP/HTTP port and 4317 the standard OTLP/gRPC port.
otelcol.receiver.otlp "apps" {
  http { endpoint = "0.0.0.0:4318" }
  grpc { endpoint = "0.0.0.0:4317" }
  output {
    traces  = [otelcol.processor.batch.default.input]
    metrics = [otelcol.processor.batch.default.input]
    logs    = [otelcol.processor.batch.default.input]
  }
}

// Groups telemetry to reduce outgoing requests. A batch is sent once it holds
// 1024 items or 10 seconds have passed, whichever comes first.
otelcol.processor.batch "default" {
  timeout         = "10s"
  send_batch_size = 1024
  output {
    // Every span goes to Tempo; the Langfuse branch is filtered first.
    traces  = [otelcol.exporter.otlphttp.tempo.input, otelcol.processor.filter.langfuse.input]
    metrics = [otelcol.exporter.prometheus.to_prom.input]
    logs    = [otelcol.exporter.loki.to_loki.input]
  }
}

// --- Metrics: OTLP to Prometheus ---
//
// Converts OTLP metrics to the Prometheus format.
otelcol.exporter.prometheus "to_prom" {
  forward_to = [prometheus.remote_write.to_prom.receiver]
}

// --- Traces: Langfuse branch ---
//
// Decides which spans reach Langfuse. A span is DROPPED if ANY condition below is
// true. This does not affect Tempo, which receives its own copy.
otelcol.processor.filter "langfuse" {
  // If a condition fails to evaluate, log the error and continue with the next one.
  error_mode = "ignore"
  traces {
    span = [
      // Drop everything unless LANGFUSE_ENABLED is exactly "true".
      string.format("%q != %q", sys.env("LANGFUSE_ENABLED"), "true"),
      // Drop everything if either key is "disabled", the Docker Compose default.
      string.format("%t == false", sys.env("LANGFUSE_PUBLIC_KEY") != "disabled" && sys.env("LANGFUSE_SECRET_KEY") != "disabled"),
      // Drop spans that are not Langfuse observations (for example, plain HTTP spans).
      "attributes[\"langfuse.observation.type\"] == nil",
    ]
  }
  output {
    traces = [otelcol.exporter.otlphttp.langfuse.input]
  }
}

// Langfuse uses HTTP Basic auth: public key as username, secret key as password.
otelcol.auth.basic "langfuse" {
  username = sys.env("LANGFUSE_PUBLIC_KEY")
  password = sys.env("LANGFUSE_SECRET_KEY")
}

// --- Trace exporters ---
//
// Sends all traces to Tempo over OTLP/HTTP.
otelcol.exporter.otlphttp "tempo" {
  client { endpoint = "http://tempo:4318" }
}

// Sends the filtered spans to Langfuse (cloud or local, depending on the endpoint).
otelcol.exporter.otlphttp "langfuse" {
  client {
    endpoint = sys.env("LANGFUSE_OTEL_ENDPOINT")
    auth     = otelcol.auth.basic.langfuse.handler
  }
}

// --- Logs: OTLP to Loki ---
//
// Converts OTLP logs to Loki log entries.
otelcol.exporter.loki "to_loki" {
  forward_to = [loki.write.local.receiver]
}

// Pushes the log entries to Loki.
loki.write "local" {
  endpoint { url = "http://loki:3100/loki/api/v1/push" }
}

// --- Metrics: scraping and storage ---
//
// Pulls metrics from the app's /metrics endpoint every 15 seconds.
// APP_METRICS_TARGET is the app's host:port.
prometheus.scrape "targets" {
  targets = [
    {"__address__" = sys.env("APP_METRICS_TARGET"), "__metrics_path__" = "/metrics"},
  ]
  scrape_interval = "15s"
  forward_to = [prometheus.remote_write.to_prom.receiver]
}

// Writes both the scraped and the OTLP metrics to Prometheus.
prometheus.remote_write "to_prom" {
  endpoint { url = "http://prometheus:9090/api/v1/write" }
}
