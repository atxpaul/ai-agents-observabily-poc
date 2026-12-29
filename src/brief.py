"""The ad brief the writer works from, and the result returned to the client."""

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


# The medium is free text; dashboards need a few stable groups. The first match wins.
CHANNELS = {
    "social": r"instagram|tiktok|facebook|linkedin|twitter|stories|reel|redes|social",
    "audio": r"radio|cuña|podcast|spotify|audio",
    "outdoor": r"valla|billboard|marquesina|cartel|póster|poster|outdoor|exterior",
    "email": r"e-?mail|correo|newsletter|bolet[ií]n",
    "video": r"v[ií]deo|televisi[oó]n|tv|youtube",
    "web": r"banner|web|landing|google",
}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AdBrief(Record):
    product: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)] = Field(
        description="What is being advertised. The ad may only state facts found here.")
    objective: Text = Field(description="What the ad should achieve, e.g. drive pre-orders.")
    audience: Text = Field(description="Who the ad speaks to.")
    medium: Text = Field(description="Where it runs, e.g. Instagram post, radio spot, billboard.")
    reach: Text | None = Field(None, description="Scope of the campaign, e.g. local or national.")
    tone: Text | None = None
    language: Text = "Spanish"
    max_words: int = Field(60, ge=3, le=300)
    must_include: Annotated[list[Term], Field(max_length=10)] = Field(
        default_factory=list, description="Words or phrases the ad must contain.")
    must_avoid: Annotated[list[Term], Field(max_length=20)] = Field(
        default_factory=list, description="Words or phrases the ad must not contain.")
    max_rounds: int = Field(3, ge=1, le=5, description="Writer and reviewer rounds before giving up.")

    @property
    def channel(self) -> str:
        return next((name for name, words in CHANNELS.items()
                     if re.search(rf"\b(?:{words})", self.medium, re.IGNORECASE)), "other")

    @model_validator(mode="after")
    def no_contradictory_terms(self):
        if {t.lower() for t in self.must_include} & {t.lower() for t in self.must_avoid}:
            raise ValueError("A term cannot be both in must_include and must_avoid")
        return self


class Round(Record):
    round: int
    draft: str
    approved: bool
    issues: list[str] = Field(description="Rule violations: length and required or banned terms.")
    # Why the draft was sent back: rule names and editor criteria. For telemetry, not the client.
    reasons: list[str] = Field(default_factory=list, exclude=True)
    scores: dict[str, int] | None = Field(
        description="Editor scores from 1 to 5: objective, audience, medium, tone, accuracy. "
                    "Approval needs 4 or more in each.")
    feedback: str | None = Field(description="The editor model's requested changes, if any.")
    review_source: Literal["model", "fallback"] = Field(
        description="fallback: the editor model failed and only the rules were applied.")


class AdResponse(Record):
    trace_id: str
    status: Literal["approved", "max_rounds_reached"]
    ad: str
    rounds: list[Round]


class StoredAd(Record):
    run_trace_id: str = Field(description="Trace of the POST /run that wrote this ad, in Tempo and Langfuse.")
    created_at: datetime
    medium: str
    channel: str
    status: Literal["approved", "max_rounds_reached"]
    rounds: int
    ad: str


class AdList(Record):
    trace_id: str = Field(description="Trace of this request, in Tempo only.")
    ads: list[StoredAd]
