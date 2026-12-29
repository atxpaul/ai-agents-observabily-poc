"""The reviewer checks measurable rules, then asks the editor model about fit and accuracy."""

import json
import re

from src.brief import AdBrief, Round
from src.instrumentation.metrics import ad_metrics
from src.instrumentation.otel import observation
from src.llm import judge_ad

APPROVAL_SCORE = 4  # Every editor criterion must reach it.

# "km/h", "1.5", "10,5" and "e-mail" count as one word each.
WORD = re.compile(r"\w+(?:[-'’/.,]\w+)*")


def review(brief: AdBrief, draft: str, number: int) -> Round:
    violations = check_constraints(brief, draft)
    issues, reasons = list(violations.values()), list(violations)
    verdict = judge_ad(brief.model_dump(exclude={"max_rounds"}), draft)
    if verdict is None:
        # Without the editor, the rules alone decide: a draft is never lost to a model failure.
        return Round(
            round=number, draft=draft, approved=not issues, issues=issues, reasons=reasons,
            scores=None, feedback=None, review_source="fallback",
        )
    scores, feedback = verdict
    for criterion, score in scores.items():
        ad_metrics.record_score(criterion, score)
        if score < APPROVAL_SCORE:
            ad_metrics.record_rejection(criterion)
            reasons.append(criterion)
    editor_approved = min(scores.values()) >= APPROVAL_SCORE
    return Round(
        round=number, draft=draft, approved=editor_approved and not issues, issues=issues, reasons=reasons,
        scores=scores, feedback=None if editor_approved else feedback, review_source="model",
    )


def check_constraints(brief: AdBrief, draft: str) -> dict[str, str]:
    """Rule checks that need no model: the name of each broken rule -> what to change."""
    with observation("tool.check_constraints", "tool") as span:
        issues = {}
        words = len(WORD.findall(draft))
        if words > brief.max_words:
            issues["too_long"] = (
                f"The ad has {words} words; the limit is {brief.max_words}: "
                f"remove at least {words - brief.max_words}.")
        missing = [term for term in brief.must_include if not contains(draft, term)]
        if missing:
            issues["missing_term"] = "Include: " + ", ".join(missing) + "."
        banned = [term for term in brief.must_avoid if contains(draft, term)]
        if banned:
            issues["banned_term"] = "Remove: " + ", ".join(banned) + "."
        for rule in issues:
            ad_metrics.record_rejection(rule)
        span.set_attribute("ad.word_count", words)
        span.set_attribute("langfuse.observation.output", json.dumps(
            {"word_count": words, "issues": list(issues.values())}, ensure_ascii=False))
        return issues


def contains(text: str, term: str) -> bool:
    """Whole-word, case-insensitive match, so "ruido" does not match "ruidoso"."""
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE) is not None
