# 🧩 AI Multi-Agent Demo

A complete, production-ready **AI multi-agent demo** built with **Python 3.12**, **FastAPI**, **LangGraph**, and **LangChain**, fully instrumented with **OpenTelemetry**. The observability stack uses **Grafana Alloy** to route telemetry data to both **LGTM (Tempo/Loki/Prometheus)** and **Langfuse** for AI-specific analytics.

## 🎯 Overview

This demo showcases a multi-agent system with two agents orchestrated by LangGraph:

-   **Planner Agent**: Decomposes high-level goals into actionable steps
-   **Worker Agent**: Executes steps using LangChain tools (math, search, etc.)

All telemetry is exported via OpenTelemetry to Grafana Alloy, which:

-   Routes **everything** (traces, logs, metrics) → **LGTM stack** (Tempo/Loki/Prometheus)
-   Routes **only GenAI/LLM spans** → **Langfuse** via OTLP/HTTP with Basic Auth

## 🏗️ Architecture

```
┌─────────────┐
│  FastAPI    │
│   App       │────┐
└─────────────┘    │
                   │ OTLP/HTTP
                   ▼
           ┌─────────────┐
           │   Alloy     │
           └──────┬──────┘
                  │
         ┌────────┴────────┐
         │                 │
         ▼                 ▼
    ┌────────┐        ┌──────────┐
    │  LGTM  │        │ Langfuse │
    │ Stack  │        │(GenAI)   │
    └────────┘        └──────────┘
  (Tempo/Loki/
   Prometheus)
```

## 🚀 Quick Start

### Prerequisites

-   Python 3.12+
-   Docker and Docker Compose
-   (Optional) OpenAI API key for real LLM usage

### Installation

1. **Clone the repository:**

```bash
git clone <repository-url>
cd agentic-observability
```

2. **Install dependencies:**

```bash
pip install -e .
```

3. **Configure environment variables:**

Create a `.env` file in the project root (this file is excluded from git via `.gitignore`):

```bash
# Deployment
DEPLOYMENT_ENV=dev

# OpenTelemetry (app → Alloy)
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4320

# Langfuse (for Alloy exporter)
LANGFUSE_PUBLIC_KEY=pk_...
LANGFUSE_SECRET_KEY=sk_...
LANGFUSE_OTEL_ENDPOINT=https://cloud.langfuse.com/api/public/otel

# LLM Provider (optional - defaults to stub mode)
LLM_PROVIDER=openai
MODEL_NAME=gpt-4o-mini
OPENAI_API_KEY=sk-...
```

Alternatively, you can set environment variables directly in your shell:

```bash
# Deployment
export DEPLOYMENT_ENV=dev

# OpenTelemetry (app → Alloy)
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4320

# Langfuse (for Alloy exporter)
export LANGFUSE_PUBLIC_KEY=pk_...
export LANGFUSE_SECRET_KEY=sk_...
export LANGFUSE_OTEL_ENDPOINT=https://cloud.langfuse.com/api/public/otel

# LLM Provider (optional - defaults to stub mode)
export LLM_PROVIDER=openai
export MODEL_NAME=gpt-4o-mini
export OPENAI_API_KEY=sk-...
```

**Security Note**: Never commit `.env` files or sensitive credentials to version control. The `.gitignore` file is configured to exclude these files automatically.

4. **Start the observability stack:**

```bash
docker-compose -f docker/docker-compose.observability.yml up -d
```

**Note**: Make sure to create a `.env` file with your environment variables (see step 3). The `.gitignore` file is configured to exclude sensitive files like `.env` from version control.

5. **Run the application:**

```bash
uvicorn src.main:app --host 0.0.0.0 --port 8000
```

Or use the built-in runner:

```bash
python -m src.main
```

## 📡 API Endpoints

### `POST /run`

Execute a multi-agent task.

**Request:**

```json
{
    "goal": "Calculate the sum of 15 and 27, then search for information about AI agents",
    "user_id": "user123",
    "session_id": "session456"
}
```

**Response:**

```json
{
    "trace_id": "a1b2c3d4e5f6...",
    "goal": "Calculate the sum of 15 and 27...",
    "steps": [
        { "step_id": 1, "description": "Calculate sum", "tool": "math" },
        {
            "step_id": 2,
            "description": "Search for AI agents",
            "tool": "search"
        }
    ],
    "outputs": [
        {
            "step_id": 1,
            "status": "completed",
            "output": "42",
            "tool_used": "math"
        },
        {
            "step_id": 2,
            "status": "completed",
            "output": "[Search results...]",
            "tool_used": "search"
        }
    ],
    "latency_ms": 1234
}
```

### `GET /health`

Health check endpoint.

### `GET /metrics`

Prometheus metrics endpoint (infrastructure metrics only).

## 🔧 Configuration

### LLM Providers

The application supports two LLM modes:

1. **OpenAI** (requires API key):

    ```bash
    export LLM_PROVIDER=openai
    export OPENAI_API_KEY=sk-...
    ```

2. **Stub Mode** (default, no API key needed):
    - Generates realistic token/cost estimates
    - Creates proper OpenTelemetry spans with GenAI attributes
    - Useful for testing and development

### Observability Ports

The docker-compose setup uses these ports (adjusted to avoid conflicts):

-   **Alloy**:
    -   OTLP gRPC: `4319` (host) → `4317` (container)
    -   OTLP HTTP: `4320` (host) → `4318` (container)
    -   Alloy UI: `8888`
-   **Grafana**: `3000`
-   **Prometheus**: `9090`
-   **Tempo**: `3200` (query), `4317/4318` (OTLP)
-   **Loki**: `3100`

Update `OTEL_EXPORTER_OTLP_ENDPOINT` to match your Alloy HTTP endpoint:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4320
```

## 📊 Observability

### Telemetry Routing

**Grafana Alloy** acts as the central collector:

-   **LGTM Stack** receives:

    -   All traces → Tempo
    -   All logs → Loki
    -   All metrics → Prometheus

-   **Langfuse** receives:
    -   Only GenAI/LLM spans (filtered by `gen_ai.system` attribute)
    -   Sent via OTLP/HTTP with Basic Auth
    -   Includes: latency, token usage, cost, model info, user/session context

### GenAI Span Attributes

All LLM calls are instrumented with semantic convention attributes:

-   `gen_ai.system` - Provider (e.g., "openai", "stub")
-   `gen_ai.request.model` - Model name
-   `gen_ai.usage.input_tokens` - Input token count
-   `gen_ai.usage.output_tokens` - Output token count
-   `gen_ai.usage.total_tokens` - Total tokens
-   `gen_ai.latency_ms` - Request latency
-   `gen_ai.usage.cost` - Estimated cost (USD)
-   `gen_ai.prompt` - Hashed/summarized prompt (privacy-safe)
-   `gen_ai.completion` - Hashed/summarized completion
-   `langfuse.user.id` - User identifier
-   `langfuse.session.id` - Session identifier

### Accessing Dashboards

1. **Grafana**: http://localhost:3000

    - Default credentials: `admin` / `admin`
    - Pre-provisioned datasources: Tempo, Loki, Prometheus
    - Dashboard: `demo-agent.json` in `observability/grafana/dashboards/`

2. **Prometheus**: http://localhost:9090

3. **Alloy UI**: http://localhost:8888

4. **Langfuse**: https://cloud.langfuse.com (your project)

## 📁 Project Structure

```
agentic-observability/
├── src/
│   ├── agents/
│   │   ├── __init__.py
│   │   ├── planner.py          # Planner agent (goal decomposition)
│   │   └── worker.py            # Worker agent (step execution)
│   ├── instrumentation/
│   │   ├── __init__.py
│   │   ├── otel.py              # OpenTelemetry setup
│   │   ├── logging.py           # Logging configuration
│   │   └── metrics.py           # Prometheus metrics
│   ├── __init__.py
│   ├── config.py                # Configuration management
│   ├── graph.py                 # LangGraph orchestration
│   ├── llm.py                   # LLM factory (OpenAI/Stub)
│   └── main.py                  # FastAPI application
├── observability/
│   ├── alloy/
│   │   └── config.alloy.hcl     # Alloy configuration
│   ├── grafana/
│   │   ├── dashboards/
│   │   │   └── demo-agent.json  # Grafana dashboard
│   │   └── provisioning/
│   │       └── datasources/
│   │           └── datasources.yaml  # Datasource provisioning
│   ├── loki/
│   │   └── loki.yaml            # Loki configuration
│   ├── prometheus/
│   │   └── prometheus.yaml     # Prometheus configuration
│   └── tempo/
│       ├── tempo.yaml           # Tempo configuration
│       └── tempo-overrides.yaml # Tempo overrides
├── docker/
│   └── docker-compose.observability.yml  # Observability stack
├── pyproject.toml               # Python dependencies and project config
├── .gitignore                   # Git ignore rules
└── README.md                    # This file
```

**Note**: The `observability/` folder contains the main configuration files used by the observability stack. The `docker/observability/` folder contains Docker-specific configurations. Generated files like `ai_multiagent_demo.egg-info/` and `__pycache__/` directories are excluded by `.gitignore`.

## ✨ Features

-   ✅ **Multi-Agent System**: Planner + Worker agents orchestrated with LangGraph
-   ✅ **Dual Observability**: Full telemetry to LGTM, filtered GenAI spans to Langfuse
-   ✅ **Stub Mode**: Works without API keys, generates realistic telemetry
-   ✅ **OpenTelemetry**: Complete instrumentation with GenAI semantic conventions
-   ✅ **Production Ready**: Proper error handling, logging, metrics
-   ✅ **Trace ID Visibility**: Trace IDs in responses, logs, and spans
-   ✅ **Prometheus Metrics**: Infrastructure metrics exposed at `/metrics`

## 🧪 Testing

### Test with Stub Mode (No API Key)

```bash
export LLM_PROVIDER=stub
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4320
python -m src.main
```

Then test the endpoint:

```bash
curl -X POST http://localhost:8000/run \
  -H "Content-Type: application/json" \
  -d '{
    "goal": "Calculate 10 + 20",
    "user_id": "test_user",
    "session_id": "test_session"
  }'
```

### Verify Observability

1. Check traces in Grafana: Navigate to Explore → Tempo
2. Check logs in Grafana: Navigate to Explore → Loki
3. Check metrics in Grafana: Navigate to Explore → Prometheus
4. Check Langfuse: Verify GenAI spans appear in your Langfuse project

## 🔍 Troubleshooting

### Alloy not receiving traces

-   Verify `OTEL_EXPORTER_OTLP_ENDPOINT` points to Alloy's HTTP endpoint
-   Check Alloy logs: `docker logs alloy`
-   Access Alloy UI at http://localhost:8888
-   Verify the observability stack is running: `docker ps`

### Langfuse not receiving spans

-   Verify `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set
-   Check that spans have `gen_ai.system` attribute (required for filtering)
-   Review Alloy logs for export errors
-   Verify Langfuse endpoint is accessible: `curl -I https://cloud.langfuse.com/api/public/otel`

### Port conflicts

If ports are already in use, modify `docker-compose.observability.yml` to change port mappings.

### Environment variables not loading

-   Ensure `.env` file exists in the project root
-   Verify environment variables are set correctly (no quotes needed in `.env` file)
-   Check that `python-dotenv` is installed (included in dependencies)
-   Restart the application after changing environment variables

## 📚 Dependencies

See `pyproject.toml` for full dependency list. Key dependencies:

-   `fastapi` - Web framework
-   `langchain` / `langchain-openai` - LLM integration
-   `langgraph` - Agent orchestration
-   `opentelemetry-*` - Observability SDK
-   `prometheus-client` - Metrics export
-   `python-dotenv` - Environment variable management

## 🔒 Security

-   The `.gitignore` file is configured to exclude sensitive files:
    -   `.env` files (environment variables)
    -   Secrets, keys, and certificates
    -   Python cache files (`__pycache__/`, `*.pyc`)
    -   Virtual environments (`venv/`, `env/`)
    -   Build artifacts and distribution files

Always keep your API keys and credentials secure. Never commit them to version control.

## 📄 License

This project is provided as-is for demonstration purposes.

## 🤝 Contributing

This is a demo project. Feel free to fork and modify as needed.
