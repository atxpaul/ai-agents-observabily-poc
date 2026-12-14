"""Model calls for the writer and the editor, with validated replies.

Each call runs inside a Langfuse generation. A reply that fails validation
counts as no reply: the caller decides the fallback.
"""

import json
import logging
import re
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI
from opentelemetry.trace import StatusCode

from src.config import Config
from src.instrumentation.metrics import ai_metrics
from src.instrumentation.otel import observation

logger = logging.getLogger(__name__)

WRITER_TEMPERATURE = 0.7  # Some variety between rewrites.
EDITOR_TEMPERATURE = 0  # The same draft gets the same verdict.
MAX_TOKENS = 600

WRITER_PROMPT = (
    "You are a marketing copywriter. Write one ad for the product in the brief, suited to its "
    "medium, audience, objective, reach and tone, in the brief's language. State only facts "
    "found in the product description. Stay within max_words, use every must_include term "
    "and none of the must_avoid terms. When a previous draft and feedback are given, rewrite "
    "the draft so that it addresses all of the feedback. Reply with the ad text only, without "
    "a title, quotation marks or comments."
)

CRITERIA = ("objective", "audience", "medium", "tone", "accuracy")

EDITOR_PROMPT = (
    "You are a strict marketing editor. Score the draft ad from 1 to 5 on each criterion. "
    "objective: it serves the brief's objective. audience: it speaks to that audience. "
    "medium: it suits the medium and its format, such as being read aloud for radio or read "
    "at a glance on a billboard. tone: it has the requested tone. accuracy: every claim is "
    "supported by the product description; score 1 if anything is invented. A 4 means the "
    "client could publish it as is; a plain list of product features rarely deserves a 4 "
    "for tone. Word limits and required or banned terms are checked separately: ignore them. "
    "When any score is below 4, give specific, actionable changes in one or two sentences. "
    "Reply with JSON only, where each n is your integer score for that criterion: "
    '{"scores": {"objective": n, "audience": n, "medium": n, "tone": n, "accuracy": n}, '
    '"feedback": "..."}'
)


class StubLLM(BaseChatModel):
    """Deterministic stand-in for a model server.

    The writer's first draft leaves out the must_include terms, so the rules send it
    back once and the demo shows a revision round without a model server.
    """

    @property
    def _llm_type(self) -> str:
        return "stub"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        data = json.loads(messages[-1].content)
        content = self._judge(data) if "draft" in data else self._write(data)
        # Simulated usage (whitespace word counts) so token panels and the Langfuse
        # generation have data in the default mode. Reported as "ad-writer-stub".
        input_tokens = sum(len(str(m.content).split()) for m in messages)
        output_tokens = len(content.split())
        message = AIMessage(content=content, usage_metadata={
            "input_tokens": input_tokens, "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        })
        return ChatResult(generations=[ChatGeneration(message=message)])

    @staticmethod
    def _write(data: dict) -> str:
        brief = data["brief"]
        sentence = re.split(r"(?<=[.!?])\s", brief["product"].strip())[0]
        terms = ", ".join(brief["must_include"]) + ". " if data.get("feedback") and brief["must_include"] else ""
        return " ".join(f"{terms}{sentence}".split()[:brief["max_words"]])

    @staticmethod
    def _judge(data: dict) -> str:
        return json.dumps({"scores": dict.fromkeys(CRITERIA, 4), "feedback": ""})


@lru_cache(maxsize=1)
def get_llm() -> BaseChatModel:
    if Config.LLM_PROVIDER == "stub":
        return StubLLM()
    if Config.LLM_PROVIDER in ("ollama", "lmstudio"):
        setting = f"{Config.LLM_PROVIDER.upper()}_BASE_URL"
        base_url = getattr(Config, setting)
        if not base_url.strip():
            raise RuntimeError(f"{setting} must point to an OpenAI-compatible /v1 endpoint")
        return ChatOpenAI(
            model=Config.MODEL_NAME,
            base_url=base_url,
            api_key=Config.LLM_PROVIDER,
            use_responses_api=False,
            # The local compatibility endpoints read max_tokens.
            extra_body={"max_tokens": MAX_TOKENS},
            timeout=120,
            max_retries=0,
        )
    if Config.LLM_PROVIDER == "openai" and Config.OPENAI_API_KEY:
        return ChatOpenAI(model=Config.MODEL_NAME, timeout=15, max_retries=1)
    raise RuntimeError("Set LLM_PROVIDER to stub, ollama, lmstudio, or openai (requires OPENAI_API_KEY)")


def system_prompt(prompt: str) -> str:
    return f"{prompt} /no_think" if Config.MODEL_NO_THINK else prompt


def parse_json(text: str) -> Any:
    """Read the JSON object in a reply, ignoring Markdown fences and surrounding prose."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def generate(name: str, prompt: str, payload: dict, parse: Callable[[str], Any], temperature: float) -> Any:
    """Call the model inside a Langfuse generation and return parse(reply).

    Returns None when the call fails or parse rejects the reply.
    """
    model = get_llm()
    provider = Config.LLM_PROVIDER
    model_name = "ad-writer-stub" if provider == "stub" else Config.MODEL_NAME
    prompt = system_prompt(prompt)
    data = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    with observation(name, "generation") as span:
        trace_id = f"{span.get_span_context().trace_id:032x}"
        span.set_attribute("gen_ai.provider.name", provider)
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.request.model", model_name)
        if provider != "stub":
            span.set_attribute("langfuse.observation.model.parameters", json.dumps(
                {"temperature": temperature, "max_tokens": MAX_TOKENS}))
        # Chat-shaped input so Langfuse shows the system and user prompts as messages.
        span.set_attribute("langfuse.observation.input", json.dumps([
            {"role": "system", "content": prompt},
            {"role": "user", "content": data},
        ], ensure_ascii=False))
        started = time.monotonic()
        ai_metrics.inc_requests_in_flight(name)
        try:
            response = model.invoke([SystemMessage(content=prompt), HumanMessage(content=data)], temperature=temperature)
            usage = response.usage_metadata
            if usage:
                ai_metrics.record_tokens(provider, model_name, usage["input_tokens"], usage["output_tokens"])
                span.set_attribute("gen_ai.usage.input_tokens", usage["input_tokens"])
                span.set_attribute("gen_ai.usage.output_tokens", usage["output_tokens"])
                span.set_attribute("langfuse.observation.usage_details", json.dumps({
                    "input": usage["input_tokens"], "output": usage["output_tokens"],
                }))
            text = response.content.strip() if isinstance(response.content, str) else ""
            span.set_attribute("langfuse.observation.output", json.dumps(
                {"role": "assistant", "content": text[:4000]}, ensure_ascii=False))
            result = parse(text) if text else None
            if result is None:
                problem = "EmptyModelOutput" if not text else "InvalidModelOutput"
                ai_metrics.record_error(phase="parse", error_type=problem)
                span.set_attribute("error.type", problem)
                # Visible in Langfuse as a warning, so unusable replies are easy to filter.
                span.set_attribute("langfuse.observation.level", "WARNING")
                span.set_attribute("langfuse.observation.status_message", problem)
                logger.warning("Model reply unusable; using fallback", extra={
                    "trace_id": trace_id, "error_type": problem,
                })
            return result
        except Exception as error:
            error_type = type(error).__name__
            ai_metrics.record_error(phase="completion", error_type=error_type)
            span.set_attribute("error.type", error_type)
            span.set_status(StatusCode.ERROR, error_type)
            # Exception type only: provider messages can echo request content.
            span.add_event("exception", {"exception.type": error_type})
            logger.warning("Model call failed; using fallback", extra={
                "trace_id": trace_id, "error_type": error_type,
            })
            return None
        finally:
            ai_metrics.record_request_duration(name, time.monotonic() - started)
            ai_metrics.dec_requests_in_flight(name)


def write_ad(brief: dict, previous_draft: str | None, feedback: list[str]) -> str | None:
    """Return a draft ad, or None when the model fails or replies with nothing usable."""
    payload: dict[str, Any] = {"brief": brief}
    if previous_draft is not None:
        payload |= {"previous_draft": previous_draft, "feedback": feedback}

    def parse(text: str) -> str | None:
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
        text = text.strip("`").strip()
        if len(text) > 1 and text[0] + text[-1] in ('""', "''", "\u00ab\u00bb", "\u201c\u201d"):
            text = text[1:-1].strip()
        return text[:4000] or None

    return generate("writer.draft_ad", WRITER_PROMPT, payload, parse, WRITER_TEMPERATURE)


def judge_ad(brief: dict, draft: str) -> tuple[dict[str, int], str] | None:
    """Return (scores from 1 to 5 per criterion, feedback) from the editor, or None when unusable."""

    def parse(text: str) -> tuple[dict[str, int], str] | None:
        reply = parse_json(text)
        scores = reply.get("scores") if isinstance(reply, dict) else None
        if not isinstance(scores, dict) or set(scores) != set(CRITERIA) or not all(
            type(value) is int and 1 <= value <= 5 for value in scores.values()
        ):
            return None
        feedback = reply.get("feedback") or ""
        if not isinstance(feedback, str) or (min(scores.values()) < 4 and not feedback.strip()):
            return None
        return {name: scores[name] for name in CRITERIA}, feedback.strip()[:1000]

    return generate(
        "review.judge_ad", EDITOR_PROMPT, {"brief": brief, "draft": draft}, parse, EDITOR_TEMPERATURE)
