"""Configuration module."""
import os
from typing import Optional

# Load environment variables from .env file if it exists
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # python-dotenv not installed, continue without it
    pass


class Config:
    """Application configuration."""

    # Deployment
    DEPLOYMENT_ENV: str = os.getenv("DEPLOYMENT_ENV", "dev")
    SERVICE_NAME: str = "multiagent-demo"
    SERVICE_VERSION: str = "0.1.0"

    # OpenTelemetry
    OTEL_EXPORTER_OTLP_ENDPOINT: str = os.getenv(
        "OTEL_EXPORTER_OTLP_ENDPOINT", "http://alloy:4318")

    # LLM
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "stub")
    MODEL_NAME: str = os.getenv("MODEL_NAME", "gpt-4o-mini")
    OPENAI_API_KEY: Optional[str] = os.getenv("OPENAI_API_KEY")

    # Langfuse (for Alloy)
    LANGFUSE_PUBLIC_KEY: Optional[str] = os.getenv("LANGFUSE_PUBLIC_KEY")
    LANGFUSE_SECRET_KEY: Optional[str] = os.getenv("LANGFUSE_SECRET_KEY")
    LANGFUSE_OTEL_ENDPOINT: str = os.getenv(
        "LANGFUSE_OTEL_ENDPOINT",
        "https://cloud.langfuse.com/api/public/otel"
    )
