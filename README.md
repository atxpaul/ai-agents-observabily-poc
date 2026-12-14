# Multi-agent ad writer

The demo writes advertising copy from a brief. Two agents loop in a bounded LangGraph workflow:

1. **Writer** drafts one ad from the brief: the product description, objective, audience, medium, reach, tone, language, word limit and terms to include or avoid. On later rounds it rewrites its last draft to address the reviewer's notes.
2. **Reviewer** checks the draft in two ways. Rules check what can be measured: the word limit and the terms to include or avoid. An editor model scores from 1 to 5 what rules cannot judge: fit with the objective, audience, medium and tone, and accuracy (no claims beyond the product description). The draft is approved when it passes the rules and every score is 4 or more. Otherwise it returns to the writer with the rule issues and the editor's feedback.

The loop ends when a draft is approved or after `max_rounds` rounds (3 by default, at most 5). If the editor model fails, the rules alone decide that round. If the writer model fails, the API returns 502.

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
for example in headphones_instagram coffee_radio bike_billboard; do
  curl -fsS http://localhost:8765/run \
    -H 'Content-Type: application/json' --data-binary "@examples/$example.json"
  printf '\n'
done
```

| Example | Medium | Constraints |
| --- | --- | --- |
| [Headphones](examples/headphones_instagram.json) | Instagram post | 45 words; must include "cancelación de ruido" and "129 euros"; avoid "barato". |
| [Coffee shop](examples/coffee_radio.json) | 20-second local radio spot | 55 words; must include the address; warm tone with humour. |
| [E-bike](examples/bike_billboard.json) | Motorway billboard | 10 words, read in 3 seconds; up to 4 rounds. |

See `/docs` for the brief schema. Each response includes a `trace_id`, a `status` (`approved` or `max_rounds_reached`), the final `ad` and every round: its draft, rule `issues`, editor `scores` and `feedback`, and `review_source` (`fallback` when the editor model failed and only the rules applied). With the stub provider, the first headphones draft leaves out a required term, so the reviewer sends it back once.

## Run everything in Docker Compose with LM Studio

The `app` profile builds the API from the [Dockerfile](Dockerfile) and runs it next to LGTM and Langfuse. This setup uses a model served by LM Studio on the host:

```bash
docker compose --env-file docker/langfuse.local.env.example \
  --env-file docker/lmstudio.local.env.example \
  -f docker/docker-compose.observability.yml up -d --build --wait --wait-timeout 300
```

Start LM Studio's server on port 1234 first and set `MODEL_NAME` in [lmstudio.local.env.example](docker/lmstudio.local.env.example) to the model id listed at `http://127.0.0.1:1234/v1/models` (default `qwen3-8b`). The container reaches it at `http://host.docker.internal:1234/v1`, sends OTLP to `alloy:4318`, and Alloy scrapes it at `ad-writer:8765`. The API is published on `127.0.0.1:8765`, so the `curl` examples below work unchanged. Rebuild with `--build` after code changes.

## Run Langfuse locally

Enable the optional Compose profile with the demo environment file:

```bash
docker compose --env-file docker/langfuse.local.env.example \
  -f docker/docker-compose.observability.yml up -d --wait --wait-timeout 180
```

This starts Langfuse v4 (web app and worker), PostgreSQL, Redis, ClickHouse and RustFS (S3-compatible storage). Compose creates the event bucket and Langfuse provisions the **Ad Writer** project on first boot. Alloy uses the project's demo keys and the internal OTLP endpoint at `http://langfuse-web:3000/api/public/otel`.

Open `http://localhost:3001` and sign in with `demo@example.test` / `ad-writer-demo`. The bundled credentials are for synthetic data on this loopback-only demo. Grafana remains on port 3000. Use `LANGFUSE_LOCAL_PORT` to change the Langfuse host port. Storage services are reachable only within Docker.

Langfuse v4 needs ClickHouse 25.12 or later. Compose pins 25.12, because ClickHouse 26.8 failed Langfuse 4.97's migrations on a fresh install. Volumes created by the earlier Langfuse v3 profile need the official [v3 to v4 upgrade guide](https://langfuse.com/self-hosting/upgrade/upgrade-guides/upgrade-v3-to-v4); for synthetic demo data, `down -v` and a fresh start is simpler.

Run the API and submit an example as above. After ingestion, search for the response's `trace_id` in Langfuse and Tempo. Allow a short delay for Alloy's batch and Langfuse's worker.

To stop both stacks while keeping their data:

```bash
docker compose --env-file docker/langfuse.local.env.example \
  -f docker/docker-compose.observability.yml down
```

## Explore the same run in LGTM and Langfuse

Open the **Ad writer agents** dashboard in Grafana for API latency, outcomes and model metrics. Use the response's `trace_id` in Tempo and to search correlated Loki logs. Prometheus receives application metrics via Alloy. The app also exposes `/metrics`.

Alloy sends operational traces, logs and metrics to LGTM. The optional Langfuse exporter sends the marked request, workflow, agent, tool and generation spans. Both destinations share a trace ID. The trace input is the brief and its output is the final ad and status. Each round adds `agent.write` with its `writer.draft_ad` generation, then `agent.review` with `tool.check_constraints` and the `review.judge_ad` generation. Langfuse shows each generation as a chat (system prompt, user prompt and reply) with the model parameters and token usage; the editor's reply holds its scores. Replies the app rejects are marked with level `WARNING`. Filter the Tracing view by type `GENERATION` to list only the model calls.

### Use a hosted Langfuse project

Start Alloy without the local profile's environment file and supply the hosted project's endpoint and keys:

```bash
export LANGFUSE_ENABLED=true
export LANGFUSE_OTEL_ENDPOINT=https://cloud.langfuse.com/api/public/otel
# Provide LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY through your environment.
docker compose -f docker/docker-compose.observability.yml up -d alloy
```

Use the OTLP endpoint for your Langfuse region. Langfuse export is disabled by default. Once enabled, submit a fresh example and search its trace ID in Langfuse. The trace shows each round's agents, the rule check and both generations.

Set `OTEL_EXPORTER_OTLP_ENDPOINT` to override the default OTLP/HTTP endpoint at `http://127.0.0.1:4320`.

## Choose a model provider

Model choice and telemetry routing are independent. The rule checks and the approval threshold always run in the API process. The provider writes the drafts and scores them as the editor. The writer runs at temperature 0.7 for variety between rewrites, the editor at 0 for consistent verdicts.

| `LLM_PROVIDER` | Writer and editor | Default model |
| --- | --- | --- |
| `stub` (default) | Deterministic drafts and approvals with no server or API key. | — |
| `ollama` | A local Ollama server, using its OpenAI-compatible chat endpoint. | `qwen2.5:0.5b` |
| `lmstudio` | An LM Studio server, using its OpenAI-compatible chat endpoint (`LMSTUDIO_BASE_URL`, default `http://127.0.0.1:1234/v1`). | `qwen3-8b` |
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

To use OpenAI, set `LLM_PROVIDER=openai` and supply `OPENAI_API_KEY`. If a provider call fails, the app logs a warning with the error type, marks the generation span as an error and increments `ai_request_errors_total`; an editor failure falls back to the rules and a writer failure returns 502. The stub reports simulated token usage (word counts) under the model name `ad-writer-stub`, so the token panels and the Langfuse generation have data without a model server. Use Ollama or OpenAI for real counts.

With `lmstudio`, `MODEL_NO_THINK` defaults to `true` and appends Qwen3's `/no_think` to the system prompt, because reasoning would otherwise consume the 600-token budget and leave an empty reply. Set `MODEL_NO_THINK=false` for models without that switch.

`qwen2.5:0.5b` is enough to run the loop, but its editor replies are often invalid JSON and its drafts rarely meet the brief. Use a larger model, such as `qwen3-8b` in LM Studio, for meaningful results. Small models also count words poorly, so tight limits like the billboard's can take several rounds.

## Tests

```bash
LLM_PROVIDER=stub uv run --locked python -m unittest discover -s tests -v
```

The tests cover the revision loop and its round limit, editor feedback reaching the writer, the rule checks, brief validation (including its HTTP metrics), writer and editor failures, rejection of invalid model replies, the trace hierarchy with its Langfuse input and output, the providers and the dashboard variables. The tests set `OTEL_TRACES_EXPORTER`, `OTEL_METRICS_EXPORTER` and `OTEL_LOGS_EXPORTER` to `none`, which the app honours, so they send no telemetry to a running stack even when a local `.env` sets OTLP endpoints. CI also validates the Compose file and the dashboard JSON. GitHub Actions runs the same suite using the locked dependencies.
