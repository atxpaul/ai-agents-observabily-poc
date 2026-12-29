"""The writer drafts an ad from the brief, or rewrites the last draft from the reviewer's notes."""

from src.brief import AdBrief, Round
from src.llm import write_ad


class ModelUnavailable(RuntimeError):
    """The writer model failed or replied with nothing usable: there is no draft to return."""


def write(brief: AdBrief, previous: Round | None) -> str:
    feedback = []
    if previous is not None:
        feedback = previous.issues + ([previous.feedback] if previous.feedback else [])
    draft = write_ad(
        brief.model_dump(exclude={"max_rounds"}),
        previous.draft if previous else None,
        feedback,
    )
    if draft is None:
        raise ModelUnavailable("The writer model returned no draft")
    return draft
