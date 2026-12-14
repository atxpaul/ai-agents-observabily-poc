otelcol.receiver.otlp "apps" {
  http { endpoint = "0.0.0.0:4318" }
  grpc { endpoint = "0.0.0.0:4317" }
  output {
    traces  = [otelcol.processor.batch.default.input]
    metrics = [otelcol.processor.batch.default.input]
    logs    = [otelcol.processor.batch.default.input]
  }
}

otelcol.processor.batch "default" {
  timeout         = "10s"
  send_batch_size = 1024
  output {
    traces  = [otelcol.exporter.otlphttp.tempo.input, otelcol.processor.filter.langfuse.input]
    metrics = [otelcol.exporter.prometheus.to_prom.input]
    logs    = [otelcol.exporter.loki.to_loki.input]
  }
}

otelcol.exporter.prometheus "to_prom" {
  forward_to = [prometheus.remote_write.to_prom.receiver]
}

otelcol.processor.filter "langfuse" {
  error_mode = "ignore"
  traces {
    span = [
      string.format("%q != %q", sys.env("LANGFUSE_ENABLED"), "true"),
      string.format("%t == false", sys.env("LANGFUSE_PUBLIC_KEY") != "disabled" && sys.env("LANGFUSE_SECRET_KEY") != "disabled"),
      "attributes[\"langfuse.observation.type\"] == nil",
    ]
  }
  output {
    traces = [otelcol.exporter.otlphttp.langfuse.input]
  }
}

otelcol.auth.basic "langfuse" {
  username = sys.env("LANGFUSE_PUBLIC_KEY")
  password = sys.env("LANGFUSE_SECRET_KEY")
}

otelcol.exporter.otlphttp "tempo" {
  client { endpoint = "http://tempo:4318" }
}

otelcol.exporter.otlphttp "langfuse" {
  client {
    endpoint = sys.env("LANGFUSE_OTEL_ENDPOINT")
    auth     = otelcol.auth.basic.langfuse.handler
  }
}

otelcol.exporter.loki "to_loki" {
  forward_to = [loki.write.local.receiver]
}

loki.write "local" {
  endpoint { url = "http://loki:3100/loki/api/v1/push" }
}

prometheus.scrape "targets" {
  targets = [
    {"__address__" = sys.env("APP_METRICS_TARGET"), "__metrics_path__" = "/metrics"},
  ]
  scrape_interval = "15s"
  forward_to = [prometheus.remote_write.to_prom.receiver]
}

prometheus.remote_write "to_prom" {
  endpoint { url = "http://prometheus:9090/api/v1/write" }
}
