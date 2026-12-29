import inspect
import json
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Tests must not send telemetry to a running stack, whatever a local .env configures.
for _signal in ("TRACES", "METRICS", "LOGS"):
    os.environ[f"OTEL_{_signal}_EXPORTER"] = "none"
os.environ["LANGFUSE_SCORES_URL"] = ""
_data = tempfile.TemporaryDirectory()
os.environ["ADS_DB"] = str(Path(_data.name) / "ads.db")

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import REGISTRY

from src.agents.reviewer import check_constraints, review
from src.brief import AdBrief, Round
from src.config import Config
from src.instrumentation.scores import PROBLEMS, _send, ad_problems, ad_scores, send_scores
from src.llm import CRITERIA, WRITER_PROMPT, get_llm, judge_ad, system_prompt, write_ad
from src.main import app

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
exporter = InMemorySpanExporter()
trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exporter))


def example(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


def model_reply(content: str):
    message = AIMessage(content=content)
    return patch("src.llm.get_llm", return_value=MagicMock(invoke=MagicMock(return_value=message)))


class AdWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        exporter.clear()

    def tearDown(self):
        self.client.close()

    def run_brief(self, brief: dict) -> dict:
        response = self.client.post("/run", json=brief)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertRegex(result["trace_id"], re.compile(r"^[0-9a-f]{32}$"))
        return result

    def test_reviewer_sends_the_draft_back_until_it_meets_the_brief(self):
        # The stub writer leaves out must_include terms until it receives feedback.
        result = self.run_brief(example("headphones_instagram"))
        self.assertEqual(result["status"], "approved")
        first, second = result["rounds"]
        self.assertFalse(first["approved"])
        self.assertEqual(first["issues"], ["Include: 129 euros."])
        self.assertTrue(second["approved"])
        self.assertEqual(second["issues"], [])
        self.assertIn("129 euros", result["ad"])
        self.assertEqual(result["ad"], second["draft"])

    def test_a_compliant_first_draft_is_approved_in_one_round(self):
        result = self.run_brief(example("bike_billboard"))
        self.assertEqual(result["status"], "approved")
        self.assertEqual(len(result["rounds"]), 1)

    def test_the_loop_stops_at_max_rounds(self):
        brief = example("headphones_instagram") | {"max_rounds": 1}
        result = self.run_brief(brief)
        self.assertEqual(result["status"], "max_rounds_reached")
        self.assertEqual(len(result["rounds"]), 1)
        self.assertEqual(result["ad"], result["rounds"][0]["draft"])

    def test_editor_feedback_reaches_the_writer(self):
        brief = example("bike_billboard")
        low = dict.fromkeys(CRITERIA, 4) | {"medium": 2}
        verdicts = [(low, "Haz que se entienda en tres segundos."), (dict.fromkeys(CRITERIA, 5), "")]
        with patch("src.agents.reviewer.judge_ad", side_effect=verdicts):
            result = self.run_brief(brief)
        first, second = result["rounds"]
        self.assertFalse(first["approved"])
        self.assertEqual(first["issues"], [])
        self.assertEqual(first["feedback"], "Haz que se entienda en tres segundos.")
        self.assertEqual(first["scores"]["medium"], 2)
        self.assertTrue(second["approved"])
        drafts = [s for s in exporter.get_finished_spans() if s.name == "writer.draft_ad"]
        prompt = json.loads(drafts[1].attributes["langfuse.observation.input"])
        self.assertEqual(json.loads(prompt[1]["content"])["feedback"], ["Haz que se entienda en tres segundos."])

    def test_editor_failure_falls_back_to_the_rules(self):
        with patch("src.agents.reviewer.judge_ad", return_value=None):
            result = self.run_brief(example("bike_billboard"))
        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["rounds"][0]["review_source"], "fallback")

    def test_writer_failure_returns_502_with_the_trace_id(self):
        with patch("src.llm.get_llm") as get_llm_mock:
            get_llm_mock.return_value.invoke.side_effect = TimeoutError("provider timeout")
            with self.assertLogs("src.llm", level="WARNING") as logs:
                response = self.client.post("/run", json=example("bike_billboard"))
        self.assertEqual(response.status_code, 502)
        self.assertRegex(response.headers["X-Trace-Id"], r"^[0-9a-f]{32}$")
        self.assertEqual(logs.records[0].error_type, "TimeoutError")
        generation = next(s for s in exporter.get_finished_spans() if s.name == "writer.draft_ad")
        self.assertEqual(generation.status.status_code, trace.StatusCode.ERROR)

    def test_trace_hierarchy_and_langfuse_input_output(self):
        result = self.run_brief(example("headphones_instagram"))
        spans = [s for s in exporter.get_finished_spans() if f"{s.context.trace_id:032x}" == result["trace_id"]]
        by_id = {s.context.span_id: s for s in spans}
        parents = sorted({(s.name, by_id[s.parent.span_id].name) for s in spans if s.parent and s.parent.span_id in by_id})
        self.assertEqual(parents, sorted([
            ("agent.review", "workflow.write_ad"),
            ("agent.write", "workflow.write_ad"),
            ("review.judge_ad", "agent.review"),
            ("tool.check_constraints", "agent.review"),
            ("db.save_ad", "workflow.write_ad"),
            ("workflow.write_ad", "POST /run"),
            ("writer.draft_ad", "agent.write"),
        ]))
        self.assertEqual(sum(s.name == "writer.draft_ad" for s in spans), 2)
        workflow = next(s for s in spans if s.name == "workflow.write_ad")
        self.assertEqual(json.loads(workflow.attributes["langfuse.trace.input"])["medium"], "Publicación de Instagram")
        self.assertEqual(json.loads(workflow.attributes["langfuse.trace.output"])["ad"], result["ad"])
        generation = next(s for s in spans if s.name == "writer.draft_ad")
        prompt = json.loads(generation.attributes["langfuse.observation.input"])
        self.assertEqual([m["role"] for m in prompt], ["system", "user"])
        # Readable non-ASCII text for the model and in Langfuse.
        self.assertIn("cancelación de ruido", generation.attributes["langfuse.observation.input"])

    def test_outcomes_rejections_and_scores_are_counted(self):
        def sample(name, **labels):
            return REGISTRY.get_sample_value(name, labels) or 0

        series = [
            ("ad_results_total", {"status": "approved"}, 1),
            ("ad_results_total", {"status": "failed"}, 1),
            ("ad_duration_seconds_count", {"status": "approved"}, 1),
            ("ad_rejections_total", {"reason": "missing_term"}, 1),
            ("ad_editor_score_count", {"criterion": "tone"}, 2),
        ]
        before = [sample(name, **labels) for name, labels, _ in series]
        self.run_brief(example("headphones_instagram"))
        with patch("src.agents.writer.write_ad", return_value=None):
            self.assertEqual(self.client.post("/run", json=example("bike_billboard")).status_code, 502)
        for (name, labels, change), value in zip(series, before):
            self.assertEqual(sample(name, **labels), value + change, (name, labels))

    def test_health_and_metrics_do_not_wait_for_worker_threads(self):
        for route in app.routes:
            if getattr(route, "path", None) in ("/health", "/metrics"):
                self.assertTrue(inspect.iscoroutinefunction(route.endpoint), route.path)

    def test_invalid_briefs_are_rejected_and_counted(self):
        def rejected():
            return REGISTRY.get_sample_value(
                "http_requests_total", {"method": "POST", "endpoint": "/run", "status": "422"}) or 0

        before = rejected()
        for change in (
            {"must_include": ["oferta"], "must_avoid": ["Oferta"]},
            {"max_rounds": 6},
            {"max_words": 0},
            {"product": ""},
        ):
            brief = example("bike_billboard") | change
            self.assertEqual(self.client.post("/run", json=brief).status_code, 422, change)
        self.assertEqual(rejected(), before + 4)


class StoredAdsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        exporter.clear()

    def test_the_latest_ads_are_listed_newest_first(self):
        runs = [self.client.post("/run", json=example(name)).json()
                for name in ("bike_billboard", "headphones_instagram")]
        listed = self.client.get("/ads?limit=2").json()["ads"]
        self.assertEqual([ad["run_trace_id"] for ad in listed], [run["trace_id"] for run in reversed(runs)])
        self.assertEqual((listed[0]["ad"], listed[0]["channel"], listed[0]["rounds"]), (runs[1]["ad"], "social", 2))
        self.assertEqual(len(self.client.get("/ads?limit=1").json()["ads"]), 1)
        for limit in (0, 101):
            self.assertEqual(self.client.get(f"/ads?limit={limit}").status_code, 422)

    def test_the_list_reports_its_own_trace(self):
        result = self.client.get("/ads").json()
        span = next(s for s in exporter.get_finished_spans() if s.name == "db.list_ads")
        self.assertEqual(result["trace_id"], f"{span.context.trace_id:032x}")

    def test_storage_spans_are_not_marked_for_langfuse(self):
        self.client.post("/run", json=example("bike_billboard"))
        self.client.get("/ads")
        marked = {span.name: "langfuse.observation.type" in span.attributes for span in exporter.get_finished_spans()}
        self.assertEqual({name: marked[name] for name in ("db.save_ad", "GET /ads", "db.list_ads", "POST /run")},
                         {"db.save_ad": False, "GET /ads": False, "db.list_ads": False, "POST /run": True})

    def test_an_ad_is_returned_even_if_it_cannot_be_stored(self):
        with patch("src.store.sqlite3.connect", side_effect=sqlite3.OperationalError("disk full")), \
                self.assertLogs("ad-writer", "WARNING"):
            self.assertEqual(self.client.post("/run", json=example("bike_billboard")).status_code, 200)


class ProductScoreTests(unittest.TestCase):
    ROUNDS = [
        Round(round=1, draft="a", approved=False, issues=["Too long"], feedback="Shorter",
              scores=dict.fromkeys(CRITERIA, 3), review_source="model"),
        Round(round=2, draft="b", approved=True, issues=[], feedback=None,
              scores=dict.fromkeys(CRITERIA, 4) | {"tone": 5}, review_source="model"),
    ]

    def test_scores_compare_the_first_draft_with_the_final_ad(self):
        scores = {name: value for name, (_, value) in ad_scores(self.ROUNDS, 12.34).items()}
        self.assertEqual(scores, {
            "approved": 1, "ready_to_use_pct": 100, "right_first_time_pct": 0, "rounds": 2, "wait_seconds": 12.3,
            "quality_first_draft": 3, "quality_final_ad": 4.2,
            "objective": 4, "audience": 4, "medium": 4, "tone": 5, "accuracy": 4,
        })

    def test_no_editor_opinion_is_invented_when_the_editor_failed(self):
        failed = self.ROUNDS[0].model_copy(update={"scores": None, "review_source": "fallback"})
        self.assertEqual(set(ad_scores([failed], 1)), {
            "approved", "ready_to_use_pct", "right_first_time_pct", "rounds", "wait_seconds"})

    def test_each_problem_of_the_first_and_final_drafts_is_sent(self):
        brief = AdBrief.model_validate(example("headphones_instagram") | {"max_words": 3, "must_avoid": []})
        with patch("src.agents.reviewer.judge_ad", return_value=(dict.fromkeys(CRITERIA, 4) | {"tone": 2}, "Warmer")):
            first = review(brief, "Uno dos tres cuatro.", 1)
        self.assertNotIn("reasons", first.model_dump())
        problems = ad_problems([first, self.ROUNDS[1]])
        self.assertEqual(problems, [("first_draft_problem", problem) for problem in (
            "Too long", "Required words missing", "Wrong tone")])
        with patch.object(Config, "LANGFUSE_SCORES_URL", "http://langfuse.test"), \
                patch("urllib.request.urlopen") as urlopen:
            _send("0" * 32, {}, problems)
        bodies = [json.loads(call.args[0].data) for call in urlopen.call_args_list]
        self.assertEqual([body["value"] for body in bodies], [problem for _, problem in problems])
        self.assertEqual(len({body["id"] for body in bodies}), 3)

    def test_every_editor_criterion_has_a_problem_name(self):
        self.assertLessEqual(set(CRITERIA), set(PROBLEMS))

    def test_nothing_is_sent_unless_configured(self):
        with patch("src.instrumentation.scores._sender") as sender:
            send_scores("0" * 32, self.ROUNDS, 1)
            sender.submit.assert_not_called()
            with patch.object(Config, "LANGFUSE_SCORES_URL", "http://langfuse.test"):
                send_scores("0" * 32, self.ROUNDS, 1)
            sender.submit.assert_called_once()

    def test_an_unreachable_langfuse_is_only_logged(self):
        with patch.object(Config, "LANGFUSE_SCORES_URL", "http://langfuse.test"), \
                patch("urllib.request.urlopen", side_effect=OSError("down")) as urlopen, \
                self.assertLogs("ad-writer", "WARNING"):
            _send("0" * 32, ad_scores(self.ROUNDS, 1))
        urlopen.assert_called_once()

    def test_the_medium_is_grouped_into_a_channel(self):
        brief = example("headphones_instagram")
        for medium, channel in {
            "Publicación de Instagram": "social", "Cuña de radio local": "audio",
            "Valla publicitaria en autopista": "outdoor", "Newsletter mensual": "email",
            "Anuncio de TV": "video", "Folleto en el buzón": "other",
        }.items():
            with self.subTest(medium=medium):
                self.assertEqual(AdBrief(**brief | {"medium": medium}).channel, channel)


class ConstraintTests(unittest.TestCase):
    def brief(self, **changes) -> AdBrief:
        return AdBrief.model_validate(example("headphones_instagram") | changes)

    def test_word_limit(self):
        issues = check_constraints(self.brief(max_words=3, must_include=[], must_avoid=[]), "Uno dos tres cuatro.")
        self.assertEqual(issues, {"too_long": "The ad has 4 words; the limit is 3: remove at least 1."})

    def test_terms_match_whole_words_ignoring_case(self):
        brief = self.brief(must_include=["ruido"], must_avoid=["barato"])
        self.assertEqual(check_constraints(brief, "Un mundo menos ruidoso y BARATO."), {
            "missing_term": "Include: ruido.", "banned_term": "Remove: barato.",
        })
        self.assertEqual(check_constraints(brief, "Adiós al Ruido."), {})


class ModelReplyTests(unittest.TestCase):
    def test_editor_replies_are_validated(self):
        brief = {"product": "p"}
        with self.assertLogs("src.llm", level="WARNING"):
            for content in (
                "not json",
                '{"scores": {"objective": 4}, "feedback": ""}',
                json.dumps({"scores": dict.fromkeys(CRITERIA, 6), "feedback": ""}),
                json.dumps({"scores": dict.fromkeys(CRITERIA, 3), "feedback": ""}),
            ):
                with model_reply(content):
                    self.assertIsNone(judge_ad(brief, "draft"), content)
        scores = dict.fromkeys(CRITERIA, 5) | {"tone": 2}
        reply = json.dumps({"scores": scores, "feedback": "Más cercano."})
        with model_reply(f"```json\n{reply}\n```"):
            self.assertEqual(judge_ad(brief, "draft"), (scores, "Más cercano."))

    def test_writer_reply_is_cleaned(self):
        with model_reply('<think></think>\n"¡Escucha solo lo que importa!"'):
            self.assertEqual(write_ad({"product": "p"}, None, []), "¡Escucha solo lo que importa!")
        with self.assertLogs("src.llm", level="WARNING"), model_reply("   "):
            self.assertIsNone(write_ad({"product": "p"}, None, []))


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

    def test_lmstudio_uses_its_own_endpoint_and_disables_thinking(self):
        with patch.multiple(
            Config, LLM_PROVIDER="lmstudio", OPENAI_API_KEY=None, MODEL_NAME="qwen3-8b",
            LMSTUDIO_BASE_URL="http://host.docker.internal:1234/v1", MODEL_NO_THINK=True,
        ), patch("src.llm.ChatOpenAI") as factory:
            self.assertIs(get_llm(), factory.return_value)
            self.assertTrue(system_prompt(WRITER_PROMPT).endswith(" /no_think"))

        args = factory.call_args.kwargs
        self.assertEqual(args["base_url"], "http://host.docker.internal:1234/v1")
        self.assertEqual(args["model"], "qwen3-8b")
        self.assertEqual(args["api_key"], "lmstudio")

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


if __name__ == "__main__":
    unittest.main()
