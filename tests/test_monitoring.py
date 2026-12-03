"""The alert definitions in infra/monitoring/ against the code that logs.

An alert on a log event is a string match on a name the code is free to
rename. Renamed, the alert keeps its green tick and never fires again — the
worst kind of monitoring, because it reads as "all quiet". So every event a
filter names has to still be emitted, every metric a policy counts has to be
one infra/monitoring.tf creates, and every filter has to watch the service
the script was pointed at rather than a name spelled into the file.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MONITORING = ROOT / "infra" / "monitoring"
POLICIES = sorted(MONITORING.glob("*.json"))
METRICS = sorted((MONITORING / "metrics").glob("*.json"))
DASHBOARDS = sorted((MONITORING / "dashboards").glob("*.json"))

_EVENT = re.compile(r'jsonPayload\.event\s*=\s*"([^"]+)"')
_USER_METRIC = re.compile(r"logging\.googleapis\.com/user/([A-Za-z0-9_.-]+)")


def _load(path: Path) -> dict:
    return json.loads(path.read_text())


def _filters(policy: dict) -> list[str]:
    return [
        body["filter"]
        for condition in policy["conditions"]
        for kind, body in condition.items()
        if kind.startswith("condition") and "filter" in body
    ]


def _all_filters() -> list[tuple[str, str]]:
    return [(path.name, f) for path in POLICIES for f in _filters(_load(path))] + [
        (f"metrics/{path.name}", _load(path)["filter"]) for path in METRICS
    ]


def test_there_is_something_to_check():
    assert POLICIES and METRICS


@pytest.mark.parametrize("path", POLICIES + METRICS, ids=lambda p: p.name)
def test_every_definition_is_valid_json(path):
    assert isinstance(_load(path), dict)


def test_every_event_a_filter_names_is_still_logged():
    source = "\n".join(p.read_text() for p in (ROOT / "src").rglob("*.py"))
    missing = [
        f"{name}: {event}"
        for name, text in _all_filters()
        for event in _EVENT.findall(text)
        if f'"{event}"' not in source
    ]
    assert not missing, (
        "an alert matches an event nothing in src/ emits any more — rename "
        "the filter with the event:\n" + "\n".join(missing)
    )


def test_every_metric_a_policy_counts_is_created_by_terraform():
    defined = {_load(path)["name"] for path in METRICS}
    for path in METRICS:
        assert _load(path)["name"] == path.stem, "keep file = name"
    counted = {
        (path.name, metric)
        for path in POLICIES
        for text in _filters(_load(path))
        for metric in _USER_METRIC.findall(text)
    }
    assert counted, "no rate alert left: drop this test with the metrics dir"
    missing = [f"{name}: {metric}" for name, metric in counted if metric not in defined]
    assert not missing, "\n".join(missing)


def test_every_log_filter_watches_the_service_terraform_names():
    for name, text in _all_filters():
        if "cloud_run_revision" in text and "metric.type" not in text:
            assert 'service_name="__SERVICE__"' in text, name


def test_every_per_line_alert_is_rate_limited():
    # A matched-log policy fires once per matching line; unlimited, a burst of
    # a thousand lines is a thousand emails.
    for path in POLICIES:
        policy = _load(path)
        if any("conditionMatchedLog" in c for c in policy["conditions"]):
            assert policy["alertStrategy"]["notificationRateLimit"]["period"], path.name


def test_a_labelled_metric_extracts_a_field_its_event_logs():
    source = "\n".join(p.read_text() for p in (ROOT / "src").rglob("*.py"))
    for path in METRICS:
        metric = _load(path)
        for label, extractor in metric.get("labelExtractors", {}).items():
            field = re.fullmatch(r"EXTRACT\(jsonPayload\.(\w+)\)", extractor)
            assert field, f"{path.name}: {label}"
            for event in _EVENT.findall(metric["filter"]):
                call = re.search(rf'"{re.escape(event)}"[^)]*', source)
                assert call and f"{field[1]}=" in call[0], f"{path.name}: {event}"


def test_the_deploy_smoke_reads_a_route_a_guest_may_read():
    # deploy.sh asks the candidate for this path with no session; a route the
    # gate shuts to guests answers 401 and would block every deploy.
    from stocks.api import guest

    script = (ROOT / "scripts" / "deploy.sh").read_text()
    path = re.search(r'^API_SMOKE_PATH="/api(/v1/[^"]+)"', script, re.M)
    assert path, "deploy.sh lost its API smoke"
    assert (path[1], "GET") in guest.OPEN


def _charts(dashboard: dict) -> list[str]:
    return [
        data["timeSeriesQuery"]["timeSeriesFilter"]["filter"]
        for tile in dashboard["mosaicLayout"]["tiles"]
        for data in tile["widget"]["xyChart"]["dataSets"]
    ]


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.name)
def test_a_dashboard_watches_the_service_and_metrics_that_exist(path):
    """A dashboard is free and in git; a chart on a renamed metric or on a
    service spelled into the file is a flat line that reads as quiet."""
    defined = {_load(m)["name"] for m in METRICS}
    charts = _charts(_load(path))
    assert charts
    for text in charts:
        assert 'service_name="__SERVICE__"' in text, path.name
        for metric in _USER_METRIC.findall(text):
            assert metric in defined, f"{path.name}: {metric}"


# Every key infra/monitoring.tf passes on to the provider. A key outside this
# list would be dropped without a word: the policy in GCP would quietly lack it.
_TF_POLICY_KEYS = {
    "displayName", "documentation", "combiner", "conditions", "alertStrategy",
}
_TF_CONDITION_KEYS = {
    "displayName": set(),
    "conditionMatchedLog": {"filter", "labelExtractors"},
    "conditionThreshold": {
        "filter", "aggregations", "comparison", "duration", "thresholdValue", "trigger",
    },
}
_TF_STRATEGY_KEYS = {"autoClose", "notificationRateLimit"}
_TF_AGGREGATION_KEYS = {"alignmentPeriod", "perSeriesAligner", "crossSeriesReducer"}


@pytest.mark.parametrize("path", POLICIES, ids=lambda p: p.name)
def test_terraform_carries_every_field_a_policy_sets(path):
    policy = _load(path)
    assert path.name.startswith("policy-"), "monitoring.tf reads policy-*.json"
    assert set(policy) <= _TF_POLICY_KEYS, path.name
    assert set(policy["documentation"]) <= {"content", "mimeType", "subject"}
    assert set(policy.get("alertStrategy", {})) <= _TF_STRATEGY_KEYS, path.name
    for condition in policy["conditions"]:
        for kind, body in condition.items():
            assert kind in _TF_CONDITION_KEYS, f"{path.name}: {kind}"
            if isinstance(body, dict):
                assert set(body) <= _TF_CONDITION_KEYS[kind], f"{path.name}: {kind}"
            for agg in body.get("aggregations", []) if isinstance(body, dict) else []:
                assert set(agg) <= _TF_AGGREGATION_KEYS, path.name


def test_terraform_reads_every_definition_and_the_weekly_sheet_reads_health():
    tf = (ROOT / "infra" / "monitoring.tf").read_text()
    for glob in ('"policy-*.json"', '"${local.monitoring_dir}/metrics", "*.json"',
                 '"${local.monitoring_dir}/dashboards", "*.json"'):
        assert glob in tf, glob
    assert "__SERVICE__" in tf and "var.cloud_run_service" in tf
    assert DASHBOARDS
    sheet = (ROOT / "scripts" / "kpi_week.sh").read_text()
    # Errors, latency per route, and a copy of the week before GCP's 30 days.
    assert "--level ERROR" in sheet and "stats" in sheet
    assert "--http" in sheet
    assert "logs export" in sheet
