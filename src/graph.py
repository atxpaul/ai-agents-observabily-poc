"""Run reconciliation and policy review as a bounded LangGraph workflow."""

import json
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from src.agents.reconciler import reconcile
from src.agents.reviewer import review
from src.instrumentation.metrics import ai_metrics
from src.instrumentation.otel import observation
from src.invoice import Finding, InvoiceRequest, Review


class InvoiceState(TypedDict, total=False):
    request: InvoiceRequest
    findings: list[Finding]
    review: Review


def reconcile_node(state: InvoiceState) -> dict:
    name = "reconciler"
    ai_metrics.record_agent_run(name)
    with observation("agent.reconcile", "agent") as span:
        request = state["request"]
        findings = reconcile(request)
        span.set_attribute("langfuse.observation.output", json.dumps({
            "documents": ["invoice"] + [
                name for name in ("purchase_order", "receipt") if getattr(request, name) is not None
            ],
            "checks": sorted({finding.check for finding in findings}),
        }))
    ai_metrics.record_agent_success(name)
    return {"findings": findings}


def review_node(state: InvoiceState) -> dict:
    name = "reviewer"
    ai_metrics.record_agent_run(name)
    with observation("agent.review", "agent") as span:
        decision = review(state["request"], state["findings"])
        span.set_attribute("invoice.disposition", decision.disposition)
        span.set_attribute("langfuse.observation.output", json.dumps({
            "disposition": decision.disposition, "finding_count": len(decision.findings),
        }))
    ai_metrics.record_agent_success(name)
    return {"review": decision}


workflow = StateGraph(InvoiceState)
workflow.add_node("reconcile", reconcile_node)
workflow.add_node("review", review_node)
workflow.add_edge(START, "reconcile")
workflow.add_edge("reconcile", "review")
workflow.add_edge("review", END)
graph = workflow.compile()
