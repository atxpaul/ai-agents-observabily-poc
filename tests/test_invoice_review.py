import json
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from src.main import app

CASES = Path(__file__).resolve().parents[1] / "examples"
exporter = InMemorySpanExporter()
trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exporter))


class InvoiceReviewTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        exporter.clear()

    def tearDown(self):
        self.client.close()

    def request_data(self, case="matched"):
        return json.loads((CASES / f"{case}.json").read_text())

    def review(self, request):
        response = self.client.post("/run", json=request)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertRegex(result["trace_id"], re.compile(r"^[0-9a-f]{32}$"))
        return result

    def test_matched_invoice(self):
        result = self.review(self.request_data())
        self.assertEqual(result["disposition"], "matched")
        self.assertEqual(result["findings"], [])
        self.assertEqual([item["document_id"] for item in result["evidence"]], ["INV-100", "PO-100", "GR-100"])

    def test_quantity_disagreement_cites_the_invoice_and_receipt(self):
        result = self.review(self.request_data("discrepancy"))
        self.assertEqual(result["disposition"], "manual_review")
        self.assertEqual(len(result["findings"]), 1)
        finding = result["findings"][0]
        self.assertEqual(finding["check"], "quantity_exceeds_receipt")
        self.assertEqual([item["document_id"] for item in finding["evidence"]], ["INV-101", "GR-100"])

    def test_missing_receipt_is_not_a_match(self):
        result = self.review(self.request_data("missing_receipt"))
        self.assertEqual(result["disposition"], "missing_documents")
        self.assertEqual(result["findings"][0]["check"], "missing_receipt")

    def test_partial_delivery_policy(self):
        request = self.request_data("discrepancy")
        request["invoice"]["lines"][0]["quantity"] = 8
        self.assertEqual(self.review(request)["disposition"], "matched")
        request["purchase_order"]["allow_partial_delivery"] = False
        self.assertEqual(self.review(request)["findings"][0]["check"], "partial_delivery_disallowed")

    def test_exact_decimal_price_and_currency_check(self):
        request = self.request_data()
        request["invoice"]["lines"][0]["unit_price"] = "12.5000"
        self.assertEqual(self.review(request)["disposition"], "matched")
        request["invoice"]["lines"][0]["unit_price"] = "12.5001"
        self.assertEqual(self.review(request)["findings"][0]["check"], "unit_price_mismatch")
        request["invoice"]["currency"] = "USD"
        self.assertEqual(self.review(request)["findings"][0]["check"], "currency_mismatch")

    def test_invalid_quantity_and_duplicate_sku_are_rejected(self):
        request = self.request_data()
        request["invoice"]["lines"][0]["quantity"] = True
        self.assertEqual(self.client.post("/run", json=request).status_code, 422)
        request = self.request_data()
        request["invoice"]["lines"] *= 2
        self.assertEqual(self.client.post("/run", json=request).status_code, 422)

    def test_model_failure_leaves_the_evidence_based_decision_intact(self):
        with patch("src.llm.get_llm") as get_llm:
            get_llm.return_value.invoke.side_effect = TimeoutError("provider timeout")
            result = self.review(self.request_data("discrepancy"))
        self.assertEqual(result["disposition"], "manual_review")
        self.assertEqual(result["findings"][0]["check"], "quantity_exceeds_receipt")
        self.assertIn("discrepancies", result["summary"])

    def test_trace_has_the_workflow_hierarchy_without_invoice_details(self):
        result = self.review(self.request_data("discrepancy"))
        spans = {
            span.name: span for span in exporter.get_finished_spans()
            if f"{span.context.trace_id:032x}" == result["trace_id"]
        }
        for child, parent in [
            ("agent.reconcile", "workflow.invoice_review"),
            ("tool.compare_documents", "agent.reconcile"),
            ("agent.review", "workflow.invoice_review"),
            ("tool.apply_policy", "agent.review"),
            ("review.generate_summary", "agent.review"),
        ]:
            self.assertEqual(spans[child].parent.span_id, spans[parent].context.span_id)

        attributes = repr([span.attributes for span in spans.values()])
        for value in ("INV-101", "PO-100", "GR-100", "FILTER-A", "12.50"):
            self.assertNotIn(value, attributes)
