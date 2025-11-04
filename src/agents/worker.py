"""Worker agent: executes steps using tools."""
from typing import Dict, Any, List
from opentelemetry import trace
try:
    from langchain_core.tools import Tool
except ImportError:
    from langchain.tools import Tool
try:
    from langchain_core.prompts import ChatPromptTemplate
except ImportError:
    from langchain.prompts import ChatPromptTemplate
try:
    from langchain_core.messages import BaseMessage
except ImportError:
    from langchain.schema import BaseMessage
from src.llm import get_llm
from src.instrumentation.metrics import ai_metrics


tracer = trace.get_tracer(__name__)


def math_tool(query: str) -> str:
    """Simple math calculation tool."""
    try:
        result = eval(query.replace(
            "calculate", "").replace("what is", "").strip())
        return str(result)
    except:
        return "Error: Could not calculate"


def search_tool(query: str) -> str:
    """Stub search tool."""
    return f"[Search results for: {query}]"


# Available tools
TOOLS = [
    Tool(
        name="math",
        func=math_tool,
        description="Useful for mathematical calculations. Input should be a mathematical expression."
    ),
    Tool(
        name="search",
        func=search_tool,
        description="Useful for searching information. Input should be a search query."
    ),
]


def execute_step(step: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a single step using available tools."""
    agent = "worker"
    ai_metrics.record_agent_run(agent)

    try:
        with tracer.start_as_current_span("worker.execute") as span:
            step_id = step.get("step_id", "unknown")
            description = step.get("description", "")
            tool_name = step.get("tool", "general")

            span.set_attribute("worker.step_id", str(step_id))
            span.set_attribute("worker.tool", tool_name)
            span.set_attribute("worker.description", description[:100])

            llm = get_llm()

            # Select and use tool
            tool = None
            for t in TOOLS:
                if t.name == tool_name or tool_name in t.name:
                    tool = t
                    break

            if tool:
                try:
                    output = tool.func(description)
                    span.set_attribute("worker.output", output[:200])
                    ai_metrics.record_agent_success(agent)
                    return {
                        "step_id": step_id,
                        "status": "completed",
                        "output": output,
                        "tool_used": tool_name
                    }
                except Exception as e:
                    span.set_attribute("worker.error", str(e))
                    span.set_status(trace.Status(
                        trace.StatusCode.ERROR, str(e)))
                    ai_metrics.record_error(
                        phase="tool", error_type=type(e).__name__)
                    return {
                        "step_id": step_id,
                        "status": "error",
                        "output": str(e),
                        "tool_used": tool_name
                    }
            else:
                # Use LLM for general tasks
                prompt = ChatPromptTemplate.from_messages([
                    ("system", "You are a worker agent. Execute the given step."),
                    ("human", "Step: {step_description}")
                ])

                chain = prompt | llm
                response = chain.invoke({"step_description": description})
                output = response.content if hasattr(
                    response, 'content') else str(response)

                span.set_attribute("worker.output", output[:200])
                ai_metrics.record_agent_success(agent)
                return {
                    "step_id": step_id,
                    "status": "completed",
                    "output": output,
                    "tool_used": "llm"
                }
    except Exception as e:
        ai_metrics.record_error(phase="tool", error_type=type(e).__name__)
        raise
