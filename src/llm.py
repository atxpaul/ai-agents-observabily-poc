"""LLM factory and stub implementation."""
import time
from typing import Any, Dict, Optional, List, Union
from opentelemetry import trace
from langchain_openai import ChatOpenAI
try:
    from langchain_core.messages import BaseMessage, HumanMessage, AIMessage
    from langchain_core.language_models import BaseChatModel
    from langchain_core.callbacks import CallbackManagerForLLMRun
except ImportError:
    from langchain.schema import BaseMessage, HumanMessage, AIMessage
    from langchain.chat_models.base import BaseChatModel
    from langchain.callbacks.manager import CallbackManagerForLLMRun
from src.config import Config
from src.instrumentation.metrics import ai_metrics


tracer = trace.get_tracer(__name__)


class StubLLM(BaseChatModel):
    """Stub LLM for testing without API keys."""

    model_name: str = "stub-gpt-4o-mini"

    def __init__(self, model_name: str = "stub-gpt-4o-mini", **kwargs):
        try:
            super().__init__(**kwargs)
        except TypeError:
            # Fallback if BaseChatModel doesn't accept kwargs
            pass
        self.model_name = model_name

    @property
    def _llm_type(self) -> str:
        return "stub"

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> Any:
        """Generate a response using the stub LLM."""
        result = self._invoke_internal(messages)
        # Return in the format expected by LangChain _generate
        try:
            from langchain_core.outputs import ChatGeneration, ChatResult
            return ChatResult(generations=[ChatGeneration(message=result)])
        except ImportError:
            # Fallback for older versions
            class ChatResult:
                def __init__(self, generations):
                    self.generations = generations

            class ChatGeneration:
                def __init__(self, message):
                    self.message = message
            return ChatResult(generations=[ChatGeneration(message=result)])

    def _invoke_internal(self, messages: List[BaseMessage]) -> AIMessage:
        """Invoke stub LLM with realistic token estimates."""
        provider = "stub"
        model = self.model_name
        endpoint = "completion"

        # Track request in flight
        ai_metrics.inc_requests_in_flight(endpoint)

        try:
            with tracer.start_as_current_span("llm.invoke") as span:
                span.set_attribute("gen_ai.system", "stub")
                span.set_attribute("gen_ai.request.model", self.model_name)
                span.set_attribute("gen_ai.stub", True)

                # Extract prompt text
                prompt_text = " ".join(
                    [str(msg.content) for msg in messages if isinstance(msg, HumanMessage)])

                start_time = time.time()

                # Simulate latency
                time.sleep(0.1)

                duration_seconds = time.time() - start_time
                latency_ms = int(duration_seconds * 1000)

                # Estimate tokens (rough: 1 token ≈ 4 chars)
                input_tokens = len(prompt_text) // 4
                output_tokens = max(50, input_tokens // 2)
                total_tokens = input_tokens + output_tokens

                # Estimate cost (gpt-4o-mini: $0.15/$0.60 per 1M tokens)
                cost = (input_tokens * 0.15 + output_tokens * 0.60) / 1_000_000

                # Set GenAI span attributes
                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                span.set_attribute("gen_ai.usage.total_tokens", total_tokens)
                span.set_attribute("gen_ai.latency_ms", latency_ms)
                span.set_attribute("gen_ai.usage.cost", cost)

                # Record metrics
                ai_metrics.record_tokens(
                    provider, model, input_tokens, output_tokens)
                ai_metrics.record_request_duration(endpoint, duration_seconds)

                # Hash prompt for privacy (simple hash)
                span.set_attribute(
                    "gen_ai.prompt", f"[stub-hash:{hash(prompt_text) % 10000}]")

                # Generate stub response
                response_text = f"[Stub Response] Processed request with {total_tokens} tokens. This is a simulated response."

                span.set_attribute("gen_ai.completion",
                                   f"[stub-hash:{hash(response_text) % 10000}]")

                return AIMessage(content=response_text)
        except Exception as e:
            # Record error
            error_type = type(e).__name__
            ai_metrics.record_error(phase="completion", error_type=error_type)
            raise
        finally:
            # Always decrement requests in flight
            ai_metrics.dec_requests_in_flight(endpoint)

    def invoke(self, messages: Union[List[BaseMessage], Any], **kwargs: Any) -> AIMessage:
        """Invoke method for compatibility."""
        if isinstance(messages, list):
            return self._invoke_internal(messages)
        else:
            # Handle case where messages might be in a different format
            try:
                msg_list = list(messages) if hasattr(
                    messages, '__iter__') else [messages]
                return self._invoke_internal(msg_list)
            except:
                # Last resort: create a simple response
                return AIMessage(content="[Stub Response] Unable to process request format.")


class InstrumentedChatOpenAI(ChatOpenAI):
    """ChatOpenAI wrapper with metrics instrumentation."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._provider = "openai"
        self._model = kwargs.get("model", "unknown")

    def invoke(self, input: Any, config: Any = None, *args: Any, **kwargs: Any) -> AIMessage:
        """Invoke with metrics instrumentation."""
        provider = self._provider
        model = self._model
        endpoint = "completion"

        # Track request in flight
        ai_metrics.inc_requests_in_flight(endpoint)

        try:
            start_time = time.time()

            # Call parent invoke - LangChain's invoke signature varies
            # Try different combinations to handle compatibility
            try:
                # Standard LangChain v0.1+ signature: invoke(input, config=None, **kwargs)
                if config is not None:
                    response = super().invoke(input, config=config, **kwargs)
                else:
                    response = super().invoke(input, **kwargs)
            except TypeError as e:
                # If that fails, try without config or with args
                # This handles cases where parent expects different signature
                try:
                    # Try just input and kwargs
                    response = super().invoke(input, **kwargs)
                except TypeError:
                    # Last resort: try with all args but only known kwargs
                    filtered_kwargs = {k: v for k, v in kwargs.items()
                                       if k in ['tags', 'metadata', 'run_name', 'callbacks']}
                    if config is not None:
                        response = super().invoke(input, config=config, **filtered_kwargs)
                    else:
                        response = super().invoke(input, **filtered_kwargs)

            duration_seconds = time.time() - start_time

            # Extract token usage if available
            # OpenAI responses typically include usage info in response_metadata
            input_tokens = 0
            output_tokens = 0

            if hasattr(response, 'response_metadata'):
                usage = response.response_metadata.get('token_usage', {}) if isinstance(
                    response.response_metadata, dict) else {}
                input_tokens = usage.get('prompt_tokens', 0)
                output_tokens = usage.get('completion_tokens', 0)
            elif hasattr(response, 'usage_metadata'):
                # Alternative location for usage info
                input_tokens = getattr(
                    response.usage_metadata, 'input_tokens', 0)
                output_tokens = getattr(
                    response.usage_metadata, 'completion_tokens', 0)

            # Record metrics
            if input_tokens > 0 or output_tokens > 0:
                ai_metrics.record_tokens(
                    provider, model, input_tokens, output_tokens)
            ai_metrics.record_request_duration(endpoint, duration_seconds)

            return response

        except Exception as e:
            error_type = type(e).__name__
            error_str = str(e).lower()

            # Check for specific error types
            if "429" in error_str or "rate limit" in error_str:
                ai_metrics.record_provider_429(provider, model)
                ai_metrics.record_error(
                    phase="completion", error_type="rate_limit")
            elif "timeout" in error_str or "timed out" in error_str:
                ai_metrics.record_timeout(phase="completion")
                ai_metrics.record_error(
                    phase="completion", error_type="timeout")
            elif "500" in error_str or "502" in error_str or "503" in error_str:
                ai_metrics.record_provider_5xx(provider)
                ai_metrics.record_error(
                    phase="completion", error_type="provider_error")
            else:
                ai_metrics.record_error(
                    phase="completion", error_type=error_type)

            raise
        finally:
            # Always decrement requests in flight
            ai_metrics.dec_requests_in_flight(endpoint)


def get_llm():
    """Get LLM instance based on configuration."""
    # If OpenAI API key is provided and provider is not explicitly set to stub, use OpenAI
    if Config.OPENAI_API_KEY and Config.LLM_PROVIDER != "stub":
        return InstrumentedChatOpenAI(
            model=Config.MODEL_NAME,
            api_key=Config.OPENAI_API_KEY,
            temperature=0.7
        )
    # Otherwise, use stub mode
    else:
        if Config.OPENAI_API_KEY and Config.LLM_PROVIDER == "stub":
            print(
                "Warning: OPENAI_API_KEY is set but LLM_PROVIDER=stub. Using stub mode.")
        elif not Config.OPENAI_API_KEY:
            print("Info: No OPENAI_API_KEY found. Using stub LLM mode.")
        return StubLLM(model_name=Config.MODEL_NAME)
