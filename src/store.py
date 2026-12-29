"""Finished ads, kept in a SQLite file so that GET /ads can list them.

Its spans have no langfuse.observation.type on purpose: they are plumbing, not AI work,
so Alloy sends them to Tempo and leaves them out of Langfuse.
"""

import logging
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from opentelemetry.trace import SpanKind

from src.brief import AdBrief, AdResponse, StoredAd
from src.config import Config
from src.instrumentation.otel import tracer

logger = logging.getLogger("ad-writer")

SCHEMA = """CREATE TABLE IF NOT EXISTS ads (
    trace_id TEXT NOT NULL, created_at TEXT NOT NULL, medium TEXT NOT NULL, channel TEXT NOT NULL,
    status TEXT NOT NULL, rounds INTEGER NOT NULL, ad TEXT NOT NULL)"""


@contextmanager
def database(name: str, operation: str):
    """A connection inside its span. One per call: SQLite connections belong to a single thread."""
    with tracer.start_as_current_span(name, kind=SpanKind.CLIENT, attributes={
        "db.system.name": "sqlite", "db.operation.name": operation, "db.collection.name": "ads",
    }) as span, closing(sqlite3.connect(Config.ADS_DB)) as connection:
        connection.row_factory = sqlite3.Row
        with connection:  # Commits, or rolls back on error.
            connection.execute(SCHEMA)
            yield connection, span


def save_ad(brief: AdBrief, response: AdResponse) -> None:
    """Store a finished ad. A storage failure is logged: the client still gets the ad."""
    try:
        with database("db.save_ad", "INSERT") as (connection, _):
            connection.execute("INSERT INTO ads VALUES (?, ?, ?, ?, ?, ?, ?)", (
                response.trace_id, datetime.now(timezone.utc).isoformat(), brief.medium, brief.channel,
                response.status, len(response.rounds), response.ad))
    except sqlite3.Error as error:
        logger.warning("Ad not stored", extra={"trace_id": response.trace_id, "error_type": type(error).__name__})


def latest_ads(limit: int) -> list[StoredAd]:
    """The most recent ads, newest first."""
    with database("db.list_ads", "SELECT") as (connection, span):
        rows = connection.execute(
            "SELECT trace_id AS run_trace_id, created_at, medium, channel, status, rounds, ad "
            "FROM ads ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
        span.set_attribute("db.response.returned_rows", len(rows))
    return [StoredAd(**row) for row in rows]
