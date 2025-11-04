"""Planner agent: decomposes goals into steps."""
from typing import List, Dict, Any
from opentelemetry import trace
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


def plan_goal(goal: str) -> List[Dict[str, Any]]:
    """Break down a goal into 2-5 actionable steps."""
    agent = "planner"
    ai_metrics.record_agent_run(agent)

    try:
        with tracer.start_as_current_span("planner.plan") as span:
            # Truncate for privacy
            span.set_attribute("planner.goal", goal[:100])

            llm = get_llm()

            prompt = ChatPromptTemplate.from_messages([
                ("system", "You are a planning agent. Break down goals into 2-5 clear, actionable steps. "
                           "Return a JSON list of steps, each with 'step_id', 'description', and 'tool' fields."),
                ("human", "Goal: {goal}\n\nReturn JSON array of steps.")
            ])

            chain = prompt | llm
            response = chain.invoke({"goal": goal})

            # Parse response (simple extraction)
            content = response.content if hasattr(
                response, 'content') else str(response)

            # In a real implementation, parse JSON from response
            # For simplicity, create default steps
            steps = []
            if "step" in content.lower() or "json" in content.lower():
                # Extract or create steps
                import json
                try:
                    # Try to extract JSON from response
                    json_start = content.find('[')
                    json_end = content.rfind(']') + 1
                    if json_start >= 0 and json_end > json_start:
                        steps = json.loads(content[json_start:json_end])
                    else:
                        raise ValueError("No JSON found")
                except:
                    # Fallback: create default steps
                    steps = [
                        {"step_id": 1,
                            "description": f"Analyze: {goal[:50]}", "tool": "analyze"},
                        {"step_id": 2,
                            "description": f"Execute: {goal[:50]}", "tool": "execute"},
                    ]
            else:
                steps = [
                    {"step_id": 1,
                        "description": f"Analyze: {goal[:50]}", "tool": "analyze"},
                    {"step_id": 2,
                        "description": f"Execute: {goal[:50]}", "tool": "execute"},
                ]

            span.set_attribute("planner.steps_count", len(steps))
            ai_metrics.record_agent_success(agent)
            return steps
    except Exception as e:
        ai_metrics.record_error(phase="prompt", error_type=type(e).__name__)
        raise
