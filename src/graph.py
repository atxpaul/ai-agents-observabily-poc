"""LangGraph orchestration for multi-agent system."""
from typing import TypedDict, Annotated, List, Dict, Any
from opentelemetry import trace
from langgraph.graph import StateGraph, END
from src.agents.planner import plan_goal
from src.agents.worker import execute_step


tracer = trace.get_tracer(__name__)


class AgentState(TypedDict):
    """State for the agent graph."""
    goal: str
    steps: List[Dict[str, Any]]
    outputs: List[Dict[str, Any]]
    current_step_index: int


def planner_node(state: AgentState) -> AgentState:
    """Planner node: decompose goal into steps."""
    with tracer.start_as_current_span("graph.planner") as span:
        goal = state["goal"]
        steps = plan_goal(goal)
        span.set_attribute("graph.steps_planned", len(steps))
        return {
            **state,
            "steps": steps,
            "current_step_index": 0,
        }


def worker_node(state: AgentState) -> AgentState:
    """Worker node: execute current step."""
    with tracer.start_as_current_span("graph.worker") as span:
        steps = state["steps"]
        current_index = state["current_step_index"]
        outputs = state.get("outputs", [])

        if current_index < len(steps):
            step = steps[current_index]
            result = execute_step(step)
            outputs.append(result)
            span.set_attribute("graph.step_executed", current_index)

        return {
            **state,
            "outputs": outputs,
            "current_step_index": current_index + 1,
        }


def decider_node(state: AgentState) -> str:
    """Decider node: check if more steps need execution."""
    steps = state["steps"]
    current_index = state["current_step_index"]

    if current_index < len(steps):
        return "worker"
    else:
        return END


def create_graph() -> StateGraph:
    """Create and compile the agent graph."""
    workflow = StateGraph(AgentState)

    # Add nodes
    workflow.add_node("planner", planner_node)
    workflow.add_node("worker", worker_node)

    # Define edges
    workflow.set_entry_point("planner")
    workflow.add_conditional_edges(
        "planner",
        lambda state: "worker"
    )
    workflow.add_conditional_edges(
        "worker",
        decider_node
    )

    return workflow.compile()


def run_agent_graph(goal: str) -> Dict[str, Any]:
    """Run the complete agent graph."""
    with tracer.start_as_current_span("graph.run") as span:
        span.set_attribute("graph.goal", goal[:100])

        graph = create_graph()

        initial_state = {
            "goal": goal,
            "steps": [],
            "outputs": [],
            "current_step_index": 0,
        }

        final_state = graph.invoke(initial_state)

        span.set_attribute("graph.steps_completed",
                           len(final_state["outputs"]))

        return {
            "steps": final_state["steps"],
            "outputs": final_state["outputs"],
        }
