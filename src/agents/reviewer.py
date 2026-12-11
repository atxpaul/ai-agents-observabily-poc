"""Apply the review policy and produce a short explanation."""

from collections import Counter

from src.instrumentation.otel import observation
from src.invoice import Disposition, Evidence, Finding, InvoiceRequest, Review
from src.llm import summarize_review


def review(request: InvoiceRequest, findings: list[Finding]) -> Review:
    with observation("tool.apply_policy", "tool"):
        checks = Counter(finding.check for finding in findings)
        disposition: Disposition = "matched"
        if checks["missing_purchase_order"] or checks["missing_receipt"]:
            disposition = "missing_documents"
        elif findings:
            disposition = "manual_review"

        evidence = [Evidence(document="invoice", document_id=request.invoice.id)]
        if request.purchase_order:
            evidence.append(Evidence(document="purchase_order", document_id=request.purchase_order.id))
        if request.receipt:
            evidence.append(Evidence(document="receipt", document_id=request.receipt.id))

    summary, source = summarize_review(disposition, dict(checks))
    return Review(
        disposition=disposition, findings=findings, evidence=evidence,
        summary=summary, summary_source=source,
    )
