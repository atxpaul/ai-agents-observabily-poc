"""Writer and reviewer in a bounded LangGraph loop: rewrite until approved or out of rounds."""

import json
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from src.agents.reviewer import review
from src.agents.writer import write
from src.brief import AdBrief, Round
from src.instrumentation.metrics import ai_metrics
from src.instrumentation.otel import observation


class AdState(TypedDict, total=False):
    brief: AdBrief
    draft: str
    rounds: list[Round]


def write_node(state: AdState) -> dict:
    name = "writer"
    rounds = state.get("rounds", [])
    previous = rounds[-1] if rounds else None
    ai_metrics.record_agent_run(name)
    with observation("agent.write", "agent") as span:
        span.set_attribute("ad.round", len(rounds) + 1)
        span.set_attribute("langfuse.observation.input", json.dumps({
            "round": len(rounds) + 1,
            "changes_requested": (previous.issues + ([previous.feedback] if previous.feedback else []))
            if previous else [],
        }, ensure_ascii=False))
        draft = write(state["brief"], previous)
        span.set_attribute("langfuse.observation.output", draft)
    ai_metrics.record_agent_success(name)
    return {"draft": draft}


def review_node(state: AdState) -> dict:
    name = "reviewer"
    rounds = state.get("rounds", [])
    ai_metrics.record_agent_run(name)
    with observation("agent.review", "agent") as span:
        result = review(state["brief"], state["draft"], len(rounds) + 1)
        span.set_attribute("ad.round", result.round)
        span.set_attribute("ad.approved", result.approved)
        span.set_attribute("langfuse.observation.input", state["draft"])
        span.set_attribute("langfuse.observation.output", json.dumps({
            "approved": result.approved, "issues": result.issues, "scores": result.scores,
            "feedback": result.feedback,
            "review_source": result.review_source,
        }, ensure_ascii=False))
    ai_metrics.record_agent_success(name)
    return {"rounds": rounds + [result]}


def next_step(state: AdState) -> str:
    last = state["rounds"][-1]
    return END if last.approved or last.round >= state["brief"].max_rounds else "write"


workflow = StateGraph(AdState)
workflow.add_node("write", write_node)
workflow.add_node("review", review_node)
workflow.add_edge(START, "write")
workflow.add_edge("write", "review")
workflow.add_conditional_edges("review", next_step, ["write", END])
graph = workflow.compile()
