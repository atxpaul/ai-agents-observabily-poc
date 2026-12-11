import json
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import REGISTRY

from src.config import Config
from src.llm import get_llm
from src.main import app

ROOT = Path(__file__).resolve().parents[1]

CASES = ROOT / "examples"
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

    def test_multi_line_discrepancies_reference_the_correct_skus_and_documents(self):
        result = self.review(self.request_data("multi_line_discrepancy"))
        self.assertEqual(result["disposition"], "manual_review")
        findings = [
            (finding["check"], [
                (item["document_id"], item["sku"]) for item in finding["evidence"]
            ])
            for finding in result["findings"]
        ]
        self.assertCountEqual(findings, [
            ("quantity_exceeds_receipt", [("INV-200", "FILTER-A"), ("GR-200", "FILTER-A")]),
            ("unit_price_mismatch", [("INV-200", "GASKET-B"), ("PO-200", "GASKET-B")]),
        ])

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
            with self.assertLogs("src.llm", level="WARNING") as logs:
                result = self.review(self.request_data("discrepancy"))
        self.assertEqual(result["disposition"], "manual_review")
        self.assertEqual(result["findings"][0]["check"], "quantity_exceeds_receipt")
        self.assertIn("discrepancies", result["summary"])
        self.assertEqual(result["summary_source"], "fallback")
        self.assertEqual(logs.records[0].error_type, "TimeoutError")
        generation = next(s for s in exporter.get_finished_spans() if s.name == "review.generate_summary")
        self.assertEqual(generation.status.status_code, trace.StatusCode.ERROR)
        self.assertEqual(generation.status.description, "TimeoutError")

    def test_stub_reports_model_summary_with_simulated_usage(self):
        result = self.review(self.request_data())
        self.assertEqual(result["summary_source"], "model")
        spans = {span.name: span.attributes for span in exporter.get_finished_spans()}
        generation = spans["review.generate_summary"]
        self.assertGreater(generation["gen_ai.usage.input_tokens"], 0)
        self.assertGreater(generation["gen_ai.usage.output_tokens"], 0)
        prompt = json.loads(generation["langfuse.observation.input"])
        self.assertEqual([message["role"] for message in prompt], ["system", "user"])
        self.assertEqual(json.loads(prompt[1]["content"]), {"checks": {}, "disposition": "matched"})
        self.assertEqual(json.loads(generation["langfuse.observation.output"]),
                         {"role": "assistant", "content": result["summary"]})
        workflow = spans["workflow.invoice_review"]
        self.assertEqual(json.loads(workflow["langfuse.trace.input"])["invoice_lines"], 1)
        self.assertEqual(json.loads(workflow["langfuse.trace.output"])["disposition"], "matched")

    def test_validation_errors_are_counted_in_http_metrics(self):
        def rejected():
            return REGISTRY.get_sample_value(
                "http_requests_total", {"method": "POST", "endpoint": "/run", "status": "422"}) or 0

        before = rejected()
        request = self.request_data()
        request["invoice"]["lines"][0]["quantity"] = -1
        self.assertEqual(self.client.post("/run", json=request).status_code, 422)
        self.assertEqual(rejected(), before + 1)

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


class ModelProviderTests(unittest.TestCase):
    def setUp(self):
        get_llm.cache_clear()
        self.addCleanup(get_llm.cache_clear)

    def test_ollama_uses_its_own_endpoint_and_needs_no_openai_key(self):
        with patch.multiple(
            Config, LLM_PROVIDER="ollama", OPENAI_API_KEY=None,
            MODEL_NAME="qwen2.5:0.5b", OLLAMA_BASE_URL="http://127.0.0.1:11434/v1",
        ), patch("src.llm.ChatOpenAI") as factory:
            self.assertIs(get_llm(), factory.return_value)

        args = factory.call_args.kwargs
        self.assertEqual(args["base_url"], "http://127.0.0.1:11434/v1")
        self.assertEqual(args["model"], "qwen2.5:0.5b")
        self.assertEqual(args["api_key"], "ollama")
        self.assertFalse(args["use_responses_api"])

    def test_openai_remains_available(self):
        with patch.multiple(
            Config, LLM_PROVIDER="openai", OPENAI_API_KEY="test-key", MODEL_NAME="gpt-4o-mini",
        ), patch("src.llm.ChatOpenAI") as factory:
            self.assertIs(get_llm(), factory.return_value)

        factory.assert_called_once_with(model="gpt-4o-mini", timeout=15, max_retries=1)


class DashboardTests(unittest.TestCase):
    def test_query_variables_define_a_query(self):
        # Grafana resolves variables without "query" to an empty regex: every panel shows "No data".
        path = ROOT / "observability/grafana/dashboards/demo-agent.json"
        variables = json.loads(path.read_text())["templating"]["list"]
        queries = [v for v in variables if v["type"] == "query"]
        self.assertTrue(queries)
        for variable in queries:
            self.assertEqual(variable["query"]["query"], variable["definition"], variable["name"])
