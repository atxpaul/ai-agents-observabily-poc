"""Product results of each ad, sent to Langfuse as scores for its dashboards.

Off unless LANGFUSE_SCORES_URL is set. Sending happens in the background and never
delays or fails an ad.
"""

import base64
import json
import logging
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from statistics import mean

from src.brief import Round
from src.config import Config

logger = logging.getLogger("ad-writer")
# How the dashboard names each reason for sending a draft back.
PROBLEMS = {
    "too_long": "Too long",
    "missing_term": "Required words missing",
    "banned_term": "Uses banned words",
    "objective": "Misses the goal",
    "audience": "Wrong for the audience",
    "medium": "Wrong for the medium",
    "tone": "Wrong tone",
    "accuracy": "Unsupported claims",
}
_sender = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scores")


def ad_scores(rounds: list[Round], seconds: float) -> dict[str, tuple[str, float]]:
    """Score name -> (data type, value) for a finished ad."""
    first, last = rounds[0], rounds[-1]
    scores = {
        "approved": ("BOOLEAN", int(last.approved)),
        # 0 or 100, so that their average reads as a percentage: Langfuse shows a BOOLEAN rate as 0.9.
        "ready_to_use_pct": ("NUMERIC", 100 * last.approved),
        "right_first_time_pct": ("NUMERIC", 100 * first.approved),
        "rounds": ("NUMERIC", len(rounds)),
        "wait_seconds": ("NUMERIC", round(seconds, 1)),
    }
    # The editor may have failed in a round; then there is no opinion to report.
    if first.scores and last.scores:
        scores["quality_first_draft"] = ("NUMERIC", round(mean(first.scores.values()), 2))
        scores["quality_final_ad"] = ("NUMERIC", round(mean(last.scores.values()), 2))
    for criterion, score in (last.scores or {}).items():
        scores[criterion] = ("NUMERIC", score)
    return scores


def ad_problems(rounds: list[Round]) -> list[tuple[str, str]]:
    """(score name, problem) for what the first draft got wrong and what the final ad still does."""
    return [(name, PROBLEMS[reason])
            for name, draft in (("first_draft_problem", rounds[0]), ("final_ad_problem", rounds[-1]))
            for reason in draft.reasons]


def send_scores(trace_id: str, rounds: list[Round], seconds: float) -> None:
    if Config.LANGFUSE_SCORES_URL:
        _sender.submit(_send, trace_id, ad_scores(rounds, seconds), ad_problems(rounds))


def _send(trace_id: str, scores: dict[str, tuple[str, float]], problems: list[tuple[str, str]] = ()) -> None:
    items = [(f"{trace_id}-{name}", name, data_type, value) for name, (data_type, value) in scores.items()]
    # An ad can have several problems, so each one needs its own id.
    items += [(f"{trace_id}-{name}-{problem}".replace(" ", "-").lower(), name, "CATEGORICAL", problem)
              for name, problem in problems]
    credentials = f"{Config.LANGFUSE_PUBLIC_KEY}:{Config.LANGFUSE_SECRET_KEY}".encode()
    headers = {
        "Authorization": "Basic " + base64.b64encode(credentials).decode(),
        "Content-Type": "application/json",
    }
    try:
        for score_id, name, data_type, value in items:
            body = {
                "id": score_id, "traceId": trace_id, "name": name,
                "dataType": data_type, "value": value, "environment": Config.DEPLOYMENT_ENV,
            }
            request = urllib.request.Request(
                Config.LANGFUSE_SCORES_URL.rstrip("/") + "/api/public/scores",
                json.dumps(body).encode(), headers, method="POST")
            urllib.request.urlopen(request, timeout=5).close()
    except Exception as error:
        logger.warning("Scores not sent", extra={"trace_id": trace_id, "error_type": type(error).__name__})
