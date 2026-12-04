"""Compare the invoice with its purchase order and receipt."""

from src.instrumentation.otel import observation
from src.invoice import Evidence, Finding, InvoiceRequest


def reconcile(request: InvoiceRequest) -> list[Finding]:
    with observation("tool.compare_documents", "tool") as span:
        findings = compare_documents(request)
        span.set_attribute("invoice.finding_count", len(findings))
        return findings


def compare_documents(request: InvoiceRequest) -> list[Finding]:
    invoice, order, receipt = request.invoice, request.purchase_order, request.receipt
    invoice_ref = Evidence(document="invoice", document_id=invoice.id)
    findings = []
    if order is None:
        findings.append(Finding(check="missing_purchase_order", evidence=[invoice_ref]))
    if receipt is None:
        findings.append(Finding(check="missing_receipt", evidence=[invoice_ref]))
    if order and order.currency != invoice.currency:
        findings.append(Finding(check="currency_mismatch", evidence=[
            invoice_ref, Evidence(document="purchase_order", document_id=order.id),
        ]))

    ordered = {line.sku: line for line in order.lines} if order else {}
    received = {line.sku: line.quantity for line in receipt.lines} if receipt else {}
    for line in invoice.lines:
        billed = Evidence(document="invoice", document_id=invoice.id, sku=line.sku)
        expected = ordered.get(line.sku)
        if order:
            order_line = Evidence(document="purchase_order", document_id=order.id, sku=line.sku)
            if expected is None:
                findings.append(Finding(check="line_not_ordered", evidence=[
                    billed, Evidence(document="purchase_order", document_id=order.id),
                ]))
            else:
                if line.quantity > expected.quantity:
                    findings.append(Finding(check="quantity_exceeds_order", evidence=[billed, order_line]))
                if invoice.currency == order.currency and line.unit_price != expected.unit_price:
                    findings.append(Finding(check="unit_price_mismatch", evidence=[billed, order_line]))
        if receipt:
            receipt_line = Evidence(
                document="receipt", document_id=receipt.id,
                sku=line.sku if line.sku in received else None,
            )
            quantity_received = received.get(line.sku, 0)
            if line.quantity > quantity_received:
                findings.append(Finding(check="quantity_exceeds_receipt", evidence=[billed, receipt_line]))
            if order and expected and not order.allow_partial_delivery and quantity_received < expected.quantity:
                findings.append(Finding(check="partial_delivery_disallowed", evidence=[
                    billed, order_line, receipt_line,
                ]))
    return findings
