"""Generate a reviewer summary from bounded, non-document data."""

import json
import time
from functools import lru_cache

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI
from opentelemetry.trace import StatusCode

from src.config import Config
from src.instrumentation.metrics import ai_metrics
from src.instrumentation.otel import observation

SUMMARY = {
    "matched": "The invoice matches the purchase order and receipt.",
    "manual_review": "Review the discrepancies against the cited documents before processing the invoice.",
    "missing_documents": "Obtain the missing documents before completing the invoice review.",
}


class StubLLM(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "stub"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        decision = json.loads(messages[-1].content)
        message = AIMessage(content=SUMMARY[decision["disposition"]])
        return ChatResult(generations=[ChatGeneration(message=message)])


@lru_cache(maxsize=1)
def get_llm() -> BaseChatModel:
    if Config.LLM_PROVIDER == "stub":
        return StubLLM()
    if Config.LLM_PROVIDER == "ollama":
        if not Config.OLLAMA_BASE_URL.strip():
            raise RuntimeError("OLLAMA_BASE_URL must point to Ollama's OpenAI-compatible /v1 endpoint")
        return ChatOpenAI(
            model=Config.MODEL_NAME,
            base_url=Config.OLLAMA_BASE_URL,
            api_key="ollama",
            use_responses_api=False,
            temperature=0,
            # Ollama's compatibility endpoint reads max_tokens.
            extra_body={"max_tokens": 128},
            timeout=120,
            max_retries=0,
        )
    if Config.LLM_PROVIDER == "openai" and Config.OPENAI_API_KEY:
        return ChatOpenAI(model=Config.MODEL_NAME, timeout=15, max_retries=1)
    raise RuntimeError("Set LLM_PROVIDER to stub, ollama, or openai (requires OPENAI_API_KEY)")


def summarize_review(disposition: str, checks: dict[str, int]) -> str:
    model = get_llm()
    provider = Config.LLM_PROVIDER
    model_name = "invoice-review-stub" if provider == "stub" else Config.MODEL_NAME
    data = json.dumps({"disposition": disposition, "checks": checks}, sort_keys=True)
    with observation("review.generate_summary", "generation") as span:
        span.set_attribute("gen_ai.provider.name", provider)
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.request.model", model_name)
        span.set_attribute("langfuse.observation.input", data)
        started = time.monotonic()
        ai_metrics.inc_requests_in_flight("review_summary")
        try:
            response = model.invoke([
                SystemMessage(content="Write one short invoice review summary in English. Use only the decision "
                                      "and check counts provided. Preserve the decision and add no document details."),
                HumanMessage(content=data),
            ])
            usage = response.usage_metadata
            if usage:
                ai_metrics.record_tokens(provider, model_name, usage["input_tokens"], usage["output_tokens"])
                span.set_attribute("gen_ai.usage.input_tokens", usage["input_tokens"])
                span.set_attribute("gen_ai.usage.output_tokens", usage["output_tokens"])
                span.set_attribute("langfuse.observation.usage_details", json.dumps({
                    "input": usage["input_tokens"], "output": usage["output_tokens"],
                }))
            if isinstance(response.content, str) and response.content.strip():
                return response.content.strip()[:500]
            return SUMMARY[disposition]
        except Exception as error:
            error_type = type(error).__name__
            ai_metrics.record_error(phase="completion", error_type=error_type)
            span.set_attribute("error.type", error_type)
            span.set_status(StatusCode.ERROR)
            return SUMMARY[disposition]
        finally:
            ai_metrics.record_request_duration("review_summary", time.monotonic() - started)
            ai_metrics.dec_requests_in_flight("review_summary")
