# Multi-agent invoice review

The demo performs a three-way match between a supplier invoice, a purchase order and a goods receipt. Its two agents use a bounded LangGraph workflow:

1. **Reconciler** checks currency and exact unit prices, and compares invoiced quantities against ordered and received quantities.
2. **Reviewer** applies the partial-delivery policy and returns a disposition with document references. A language model writes a short explanation from the disposition and counts of findings. The checks and disposition come from application rules.

The API accepts structured documents, with one line per SKU per document. References in the response point to the supplied documents. The demo assumes documents for a single transaction and leaves OCR, cumulative billing and payments outside its scope.

## Run locally

Requires Python 3.12, [uv](https://docs.astral.sh/uv/), Docker and Docker Compose.

```bash
uv sync --locked --python 3.12
docker compose -f docker/docker-compose.observability.yml up -d
LLM_PROVIDER=stub uv run --locked uvicorn src.main:app --host 0.0.0.0 --port 8765
```

Alloy scrapes the app on port 8765 via `host.docker.internal`, so the app must listen on an address the Alloy container can reach. `--host 0.0.0.0` also exposes the unauthenticated API to your local network. On a shared network, bind the app to the Docker bridge gateway instead (for example `--host 172.17.0.1`; see `docker network inspect bridge`) and set `OBSERVABILITY_APP_HOST` to that address before starting Compose. The published ports of the observability services bind to loopback. Grafana listens on port 3000 with local demo credentials `admin` / `admin`. The stack runs Loki 3 (TSDB, schema v13) and Tempo 3 (data in `/var/tempo`). Data volumes from the earlier Loki 2.9 / Tempo 2.2 setup are not migrated: remove them with `docker compose -f docker/docker-compose.observability.yml down -v` before the first start. Alloy listens on 8888 and receives OTLP/HTTP on 4320.

From a second terminal:

```bash
curl -fsS http://localhost:8765/health
for example in matched discrepancy multi_line_discrepancy missing_receipt; do
  curl -fsS http://localhost:8765/run \
    -H 'Content-Type: application/json' --data-binary "@examples/$example.json"
  printf '\n'
done
```

| Example | Disposition | Evidence |
| --- | --- | --- |
| [Matched invoice](examples/matched.json) | `matched` | All ten units match across the three documents. |
| [Quantity discrepancy](examples/discrepancy.json) | `manual_review` | The invoice bills ten units and the receipt lists eight. |
| [Multi-line discrepancy](examples/multi_line_discrepancy.json) | `manual_review` | One line exceeds the received quantity, another has a price discrepancy, and the third matches. |
| [Missing receipt](examples/missing_receipt.json) | `missing_documents` | The invoice needs a receipt before review can finish. |

`POST /run` now accepts an invoice request in place of the old `goal` payload. See `/docs` for the request schema. Each response includes a `trace_id`, a disposition, findings, document references, a summary and `summary_source`. `summary_source` is `model`, or `fallback` when the provider failed or returned nothing and the built-in summary was used.

## Run Langfuse locally

Enable the optional Compose profile with the demo environment file:

```bash
docker compose --env-file docker/langfuse.local.env.example \
  -f docker/docker-compose.observability.yml up -d --wait --wait-timeout 180
```

This starts Langfuse v4 (web app and worker), PostgreSQL, Redis, ClickHouse and RustFS (S3-compatible storage). Compose creates the event bucket and Langfuse provisions the **Invoice Review** project on first boot. Alloy uses the project's demo keys and the internal OTLP endpoint at `http://langfuse-web:3000/api/public/otel`.

Open `http://localhost:3001` and sign in with `demo@example.test` / `invoice-review-demo`. The bundled credentials are for synthetic data on this loopback-only demo. Grafana remains on port 3000. Use `LANGFUSE_LOCAL_PORT` to change the Langfuse host port. Storage services are reachable only within Docker.

Langfuse v4 needs ClickHouse 25.12 or later. Compose pins 25.12, because ClickHouse 26.8 failed Langfuse 4.97's migrations on a fresh install. Volumes created by the earlier Langfuse v3 profile need the official [v3 to v4 upgrade guide](https://langfuse.com/self-hosting/upgrade/upgrade-guides/upgrade-v3-to-v4); for synthetic demo data, `down -v` and a fresh start is simpler.

Run the API and submit an example as above. After ingestion, search for the response's `trace_id` in Langfuse and Tempo. Allow a short delay for Alloy's batch and Langfuse's worker.

To stop both stacks while keeping their data:

```bash
docker compose --env-file docker/langfuse.local.env.example \
  -f docker/docker-compose.observability.yml down
```

## Explore the same run in LGTM and Langfuse

Open the **Invoice review agents** dashboard in Grafana for API latency, decisions and model metrics. Use the response's `trace_id` in Tempo and to search correlated Loki logs. Prometheus receives application metrics via Alloy. The app also exposes `/metrics`.

Alloy sends operational traces, logs and metrics to LGTM. The optional Langfuse exporter sends the marked request, workflow, agent, tool and generation spans. Both destinations share a trace ID. The spans report the types of documents checked, check codes, the disposition and model usage when reported by the provider. Document IDs, SKUs and prices stay in the API request and response. The model receives only the disposition and aggregated check codes. Langfuse shows the generation as a chat: the system prompt, the user prompt (that same disposition and check counts) and the model's reply.

### Use a hosted Langfuse project

Start Alloy without the local profile's environment file and supply the hosted project's endpoint and keys:

```bash
export LANGFUSE_ENABLED=true
export LANGFUSE_OTEL_ENDPOINT=https://cloud.langfuse.com/api/public/otel
# Provide LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY through your environment.
docker compose -f docker/docker-compose.observability.yml up -d alloy
```

Use the OTLP endpoint for your Langfuse region. Langfuse export is disabled by default. Once enabled, submit a fresh example and search its trace ID in Langfuse. The trace shows each agent and tool call plus the reviewer's summary generation.

Set `OTEL_EXPORTER_OTLP_ENDPOINT` to override the default OTLP/HTTP endpoint at `http://127.0.0.1:4320`.

## Choose a model provider

Model choice and telemetry routing are independent. The reconciliation and decision rules always run in the API process. The provider generates the final summary from the decision and aggregated check codes.

| `LLM_PROVIDER` | Summary provider | Default model |
| --- | --- | --- |
| `stub` (default) | Built-in summaries with no server or API key. | — |
| `ollama` | A local Ollama server, using its OpenAI-compatible chat endpoint. | `qwen2.5:0.5b` |
| `openai` | OpenAI, using `OPENAI_API_KEY` from the environment. | `gpt-4o-mini` |

### Run Ollama locally

Use an existing Ollama server, or start the optional Compose service:

```bash
docker compose -f docker/docker-compose.observability.yml --profile ollama up -d --wait ollama
docker compose -f docker/docker-compose.observability.yml --profile ollama exec \
  -e OLLAMA_HOST=127.0.0.1:11434 ollama ollama pull qwen2.5:0.5b
```

If Ollama is installed directly on the host, run the same `ollama pull qwen2.5:0.5b` with its CLI. Download the model once before running the API. Compose stores models in a persistent volume and binds Ollama to loopback on port 11434.

```bash
LLM_PROVIDER=ollama uv run --locked uvicorn src.main:app --host 0.0.0.0 --port 8765
```

Use `MODEL_NAME` to select another model installed in Ollama. Override `OLLAMA_BASE_URL` if Ollama is listening elsewhere, including the `/v1` path. Its default is `http://127.0.0.1:11434/v1`. No OpenAI key is needed. The Ollama service and the local or hosted Langfuse options can be used together.

To use OpenAI, set `LLM_PROVIDER=openai` and supply `OPENAI_API_KEY`. If the selected provider call fails, the app uses the built-in summary, returns `summary_source: fallback`, logs a warning with the error type, marks the generation span as an error and increments `ai_request_errors_total`. The stub reports simulated token usage (word counts) under the model name `invoice-review-stub`, so the token panels and the Langfuse generation have data without a model server. Use Ollama or OpenAI for real counts.

`qwen2.5:0.5b` is enough for a demo, but its 128-token summaries can include Markdown, repeat the prompt or claim things that did not happen. Use a larger model or validate the output before showing summaries to users.

## Tests

```bash
LLM_PROVIDER=stub uv run --locked python -m unittest discover -s tests -v
```

The tests cover the demo cases, partial deliveries, exact price comparison, validation (including its HTTP metrics), model failure and fallback, simulated stub usage, the dashboard variables and the trace hierarchy with document data omitted. CI also validates the Compose file and the dashboard JSON. GitHub Actions runs the same suite using the locked dependencies.
