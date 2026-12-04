"""Environment configuration shared by the API and telemetry."""

import os
from importlib.metadata import version

from dotenv import load_dotenv

load_dotenv()


class Config:
    DEPLOYMENT_ENV = os.getenv("DEPLOYMENT_ENV", "dev")
    SERVICE_NAME = "invoice-review"
    SERVICE_VERSION = version("ai-multiagent-demo")
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "stub")
    MODEL_NAME = os.getenv("MODEL_NAME", "gpt-4o-mini")
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
