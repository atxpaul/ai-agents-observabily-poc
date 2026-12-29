"""Create the Langfuse dashboard for product people, and a queue for human review.

Run it once per Langfuse project, with the stack up:

    python observability/langfuse/product_dashboard.py

Existing items are kept, so it is safe to run again: that adds newer ads to the review
queue. --replace rebuilds this dashboard and its widgets. Needs only Python.
"""

import argparse
import base64
import json
import os
import urllib.error
import urllib.request

URL = os.getenv("LANGFUSE_LOCAL_URL_FROM_HOST", "http://127.0.0.1:3001")
PUBLIC_KEY = os.getenv("LANGFUSE_LOCAL_PUBLIC_KEY", "pk-lf-ad-writer-local-demo")
SECRET_KEY = os.getenv("LANGFUSE_LOCAL_SECRET_KEY", "sk-lf-ad-writer-local-demo")

DASHBOARD = "Ad Writer: product review"
WIDGETS = "/api/public/unstable/dashboard-widgets"
DASHBOARDS = "/api/public/unstable/dashboards"
QUEUE = "Ads to review by a person"
QUEUE_SAMPLE = 5  # Latest approved and latest rejected ads added on each run.

CRITERIA = {
    "objective": "Does the ad pursue the goal of the brief?",
    "audience": "Does it speak to the intended audience?",
    "medium": "Does it work in the place where it will run?",
    "tone": "Does it sound the way the brief asks?",
    "accuracy": "Is every claim supported by the product description?",
}


def call(method: str, path: str, body: dict | None = None):
    request = urllib.request.Request(
        URL.rstrip("/") + path, json.dumps(body).encode() if body is not None else None,
        {"Content-Type": "application/json",
         "Authorization": "Basic " + base64.b64encode(f"{PUBLIC_KEY}:{SECRET_KEY}".encode()).decode()},
        method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        raise SystemExit(f"{method} {path}: {error.code} {error.read().decode()[:500]}") from None


def scores(*names: str, source: str = "API") -> list[dict]:
    """The app's own scores, or with source="ANNOTATION" the ones people give in the review queue."""
    return [{"column": column, "type": "stringOptions", "operator": "any of", "value": value}
            for column, value in (("name", list(names)), ("source", [source]))]


def tile(name, description, box, chart, filters, *metrics, by=(), view="scores-numeric", config=None):
    x, y, width, height = box
    return {"x": x, "y": y, "width": width, "height": height}, {
        "name": name, "description": description, "view": view, "chartType": chart,
        "metrics": [{"measure": measure, "agg": agg} for measure, agg in metrics],
        "dimensions": [{"field": field} for field in by], "filters": filters,
        "chartConfig": {"type": chart, **(config or {})},
    }


COUNT, AVERAGE = ("count", "count"), ("value", "avg")

# Each row answers one question of a product review, in the order people ask them.
TILES = [
    # 1. Can we use what it writes?
    tile("Ready to publish, %", "Pass the rules and the AI editor.",
         (0, 0, 3, 4), "NUMBER", scores("ready_to_use_pct"), AVERAGE),
    tile("Ready first time, %", "Approved without a rewrite.",
         (3, 0, 3, 4), "NUMBER", scores("right_first_time_pct"), AVERAGE),
    tile("Ads written", "Few ads? Read the % with care.",
         (6, 0, 3, 4), "NUMBER", scores("ready_to_use_pct"), COUNT),
    tile("Wait, in seconds", "9 out of 10 ads take less.",
         (9, 0, 3, 4), "NUMBER", scores("wait_seconds"), ("value", "p90")),
    # 2. What should we fix?
    tile("Why are ads still not ready?", "Problems left after the last rewrite. An ad can have several.",
         (0, 4, 6, 6), "HORIZONTAL_BAR", scores("final_ad_problem"), COUNT,
         by=["stringValue"], view="scores-categorical", config={"show_value_labels": True}),
    tile("What does the first draft get wrong?", "Fixing the most common one saves rewrites and waiting.",
         (6, 4, 6, 6), "HORIZONTAL_BAR", scores("first_draft_problem"), COUNT,
         by=["stringValue"], view="scores-categorical", config={"show_value_labels": True}),
    # 3. Where does it work?
    tile("Which channels can we rely on?", "Count: ads written. Avg Value: % ready to publish. Worst first.",
         (0, 10, 6, 7), "PIVOT_TABLE", scores("ready_to_use_pct"), COUNT, AVERAGE,
         by=["tags"], config={"defaultSort": {"column": "avg_value", "order": "ASC"}}),
    tile("What goes wrong in each channel?", "Problems left after the last rewrite. No problems, not listed.",
         (6, 10, 6, 7), "PIVOT_TABLE", scores("final_ad_problem"), COUNT,
         by=["tags", "stringValue"], view="scores-categorical"),
    # 4. Is it improving?
    tile("Is it getting better?", "Ads ready to publish, in %. Check the ads written: no ads also shows as 0.",
         (0, 17, 6, 5), "BAR_TIME_SERIES", scores("ready_to_use_pct"), AVERAGE),
    tile("Is it being used?", "Ads written over time.",
         (6, 17, 6, 5), "BAR_TIME_SERIES", scores("ready_to_use_pct"), COUNT),
    # 5. Can we trust the figures above?
    tile("What do people think of the ads?",
         "Count: scores given in the review queue. Avg Value: average from 1 to 5, where 4 is publishable. "
         "While it is empty, only the AI vouches for the ads.",
         (0, 22, 12, 4), "PIVOT_TABLE", scores(*CRITERIA, source="ANNOTATION"), COUNT, AVERAGE, by=["name"]),
]


def find(path: str, name: str) -> dict | None:
    return next((item for item in call("GET", f"{path}?limit=100")["data"] if item["name"] == name), None)


def create_dashboard(replace: bool) -> str:
    existing = find(DASHBOARDS, DASHBOARD)
    if existing and not replace:
        return existing["id"]
    if existing:
        call("DELETE", f"{DASHBOARDS}/{existing['id']}")
        for placement in existing["definition"]["widgets"]:
            if placement["type"] == "widget":
                call("DELETE", f"{WIDGETS}/{placement['widgetId']}")
    dashboard = call("POST", DASHBOARDS, {
        "name": DASHBOARD, "description": "Can we publish what the AI writes, what should we fix first, where does it work, is it "
                                          "improving, and do people agree? One row per question.",
    })["id"]
    for box, widget in TILES:
        widget_id = call("POST", WIDGETS, widget)["id"]
        call("POST", f"{DASHBOARDS}/{dashboard}/placements", {"type": "widget", "widgetId": widget_id, **box})
    return dashboard


def create_queue() -> str:
    configs = {item["name"]: item["id"] for item in call("GET", "/api/public/score-configs?limit=100")["data"]}
    for name, description in CRITERIA.items():
        if name not in configs:
            configs[name] = call("POST", "/api/public/score-configs", {
                "name": name, "dataType": "NUMERIC", "minValue": 1, "maxValue": 5, "description": description})["id"]
    queues = "/api/public/annotation-queues"
    queue = find(queues, QUEUE) or call("POST", queues, {
        "name": QUEUE, "description": "Score each ad from 1 to 5, to compare people with the AI editor.",
        "scoreConfigIds": [configs[name] for name in CRITERIA]})
    items = f"{queues}/{queue['id']}/items"
    queued = {item["objectId"] for item in call("GET", f"{items}?limit=100")["data"]}
    for approved in ("true", "false"):
        latest = call("GET", f"/api/public/v3/scores?name=approved&dataType=BOOLEAN&value={approved}"
                             f"&fields=subject&limit={QUEUE_SAMPLE}")["data"]
        for score in latest:
            # Queue the step that holds the brief and the final ad: the trace opens on an empty HTTP span.
            steps = call("GET", f"/api/public/v2/observations?traceId={score['subject']['id']}&fields=core,basic")
            step = next((item["id"] for item in steps["data"] if item["name"] == "workflow.write_ad"), None)
            if step and step not in queued:
                call("POST", items, {"objectId": step, "objectType": "OBSERVATION"})
    return queue["id"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--replace", action="store_true", help="rebuild the dashboard and its widgets")
    dashboard_id, queue_id = create_dashboard(parser.parse_args().replace), create_queue()
    project = call("GET", "/api/public/projects")["data"][0]["id"]
    print(f"Dashboard:    {URL}/project/{project}/dashboards/{dashboard_id}?dateRange=30d")
    print(f"Review queue: {URL}/project/{project}/annotation-queues/{queue_id}")
