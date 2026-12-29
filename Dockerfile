FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so source edits reuse this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev

# The ads database lives in /app/data: mount a volume there to keep it.
RUN useradd --system --uid 10001 app && install -d -o app /app/data
ENV ADS_DB=/app/data/ads.db
USER app

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8765
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8765"]
