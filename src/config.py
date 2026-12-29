"""Environment configuration shared by the API and telemetry."""

import os
from importlib.metadata import version

from dotenv import load_dotenv

load_dotenv()


class Config:
    DEPLOYMENT_ENV = os.getenv("DEPLOYMENT_ENV", "dev")
    SERVICE_NAME = "ad-writer"
    SERVICE_VERSION = version("ai-multiagent-demo")
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "stub")
    # Empty values count as unset: Compose passes "" for variables nobody defined.
    MODEL_NAME = os.getenv("MODEL_NAME") or ({
        "ollama": "qwen2.5:0.5b", "lmstudio": "qwen3-8b",
    }.get(LLM_PROVIDER, "gpt-4o-mini"))
    OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
    LMSTUDIO_BASE_URL = os.getenv("LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1")
    # Appends Qwen3's "/no_think" so reasoning does not consume the 128-token budget.
    MODEL_NO_THINK = (
        os.getenv("MODEL_NO_THINK") or ("true" if LLM_PROVIDER == "lmstudio" else "false")
    ).strip().lower() == "true"
    # Where to send the product scores of each ad, e.g. http://127.0.0.1:3001. Empty disables it.
    LANGFUSE_SCORES_URL = os.getenv("LANGFUSE_SCORES_URL") or None
    LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")
    # SQLite file with the finished ads, listed by GET /ads.
    ADS_DB = os.getenv("ADS_DB") or "ads.db"
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY") or None
