"""Logging setup with OpenTelemetry integration."""
import logging
import sys
# LoggingHandler moved out of the SDK in OpenTelemetry Python 1.46.
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.sdk._logs import LoggerProvider


def setup_logging(logger_provider: LoggerProvider = None):
    """Configure logging with OTel integration."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)]
    )

    if logger_provider:
        handler = LoggingHandler(logger_provider=logger_provider)
        handler.setLevel(logging.INFO)
        root_logger = logging.getLogger()
        root_logger.addHandler(handler)

    return logging.getLogger(__name__)
