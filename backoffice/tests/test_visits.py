"""Landing views on the overview: what counts, and what a failed read shows."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from backoffice import collect
from stocks.logs_query import LogsError

TODAY = date(2026, 12, 3)


def view(day: str, *, bot: bool = False, src: str = "", ref: str = "") -> dict:
    return {"ts": f"{day}T08:00:00Z", "bot": bot, "src": src, "ref": ref}


def test_people_and_automated_fetches_are_counted_apart():
    lines = [
        view("2026-12-03"),
        view("2026-12-03", bot=True),
        view("2026-12-02"),
    ]
    v = collect.visits(lines, today=TODAY, days=30)
    assert (v["human"], v["automated"]) == (2, 1)
    by_day = {d["day"]: d for d in v["daily"]}
    assert by_day["2026-12-03"] == {
        "day": "2026-12-03",
        "human": 1,
        "automated": 1,
    }
    assert by_day["2026-12-02"]["human"] == 1


def test_the_daily_series_covers_the_window_oldest_first_with_zeros():
    v = collect.visits([], today=TODAY, days=30)
    days = [d["day"] for d in v["daily"]]
    assert len(days) == 30 and days == sorted(days)
    assert days[-1] == "2026-12-03"
    assert all(d["human"] == 0 and d["automated"] == 0 for d in v["daily"])


def test_views_outside_the_window_do_not_count():
    v = collect.visits([view("2026-10-01")], today=TODAY, days=30)
    assert v["human"] == 0 and v["automated"] == 0


@pytest.mark.parametrize(
    "ref, search",
    [
        ("google.com", True),
        ("google.es", True),
        ("google.co.uk", True),
        ("bing.com", True),
        ("duckduckgo.com", True),
        ("accounts.google.com", False),
        ("mybrainstock.com", False),
        ("l.instagram.com", False),
        ("", False),
    ],
)
def test_search_referrers_are_the_organic_share(ref, search):
    assert collect._is_search(ref) is search


def test_by_source_uses_the_signup_token_and_keeps_untagged_views():
    lines = [
        view("2026-12-03", src="instagram"),
        view("2026-12-03", src="instagram"),
        view("2026-12-03", src=""),
        view("2026-12-03", src="rankia", bot=True),
    ]
    v = collect.visits(lines, today=TODAY, days=30)
    assert v["by_source"] == [
        {"source": "instagram", "views": 2},
        {"source": "", "views": 1},
    ]
    assert v["search"] == 0


def test_search_views_are_counted_among_people_only():
    lines = [
        view("2026-12-03", ref="google.com"),
        view("2026-12-03", ref="google.com", bot=True),
    ]
    v = collect.visits(lines, today=TODAY, days=30)
    assert (v["human"], v["search"]) == (1, 1)


@pytest.mark.parametrize(
    "ref",
    ["mybrainstock.com", "topstocks-613330607457.europe-we"],
)
def test_the_app_sending_people_back_is_not_a_human_visit(ref):
    lines = [
        view("2026-12-03", src="ig", ref="google.com"),
        view("2026-12-03", ref=ref, src="ig"),
        view("2026-12-03", ref=ref),
    ]
    v = collect.visits(lines, today=TODAY, days=30)
    assert (v["human"], v["from_app"], v["search"]) == (1, 2, 1)
    assert v["by_source"] == [{"source": "ig", "views": 1}]
    assert v["daily"][-1]["human"] == 1


def test_a_bot_from_the_app_host_is_automated_not_from_app():
    v = collect.visits(
        [view("2026-12-03", bot=True, ref="mybrainstock.com")],
        today=TODAY,
        days=30,
    )
    assert (v["automated"], v["from_app"], v["human"]) == (1, 0, 0)


@pytest.mark.parametrize("ref", ["mybrainstock.com.evil.net", "example.com", ""])
def test_other_hosts_are_not_the_app(ref):
    assert collect._is_app(ref) is False


def test_the_query_names_the_landing_event_and_the_service():
    q = collect.visit_filter()
    assert 'jsonPayload.event="landing.view"' in q
    assert f'resource.labels.service_name="{collect.SERVICE}"' in q


def test_fetch_reads_the_window_and_returns_sorted_lines():
    payload = [
        {
            "timestamp": "2026-12-03T09:00:00Z",
            "jsonPayload": {"bot": False, "src": "rankia", "ref": "google.com"},
        },
        {"timestamp": "2026-12-02T09:00:00Z", "jsonPayload": {"bot": True}},
    ]
    seen_cmd: list[list[str]] = []

    def run(cmd):
        seen_cmd.append(cmd)
        return json.dumps(payload)

    lines, cut = collect.fetch_visits(30, run=run)
    assert cut is False
    assert [v["ts"] for v in lines] == ["2026-12-02T09:00:00Z", "2026-12-03T09:00:00Z"]
    assert lines[1] == {
        "ts": "2026-12-03T09:00:00Z",
        "bot": False,
        "src": "rankia",
        "ref": "google.com",
    }
    cmd = seen_cmd[0]
    assert cmd[cmd.index("--freshness") + 1] == "30d"


def test_a_read_at_the_limit_is_flagged_truncated(monkeypatch):
    monkeypatch.setattr(collect, "VISIT_LIMIT", 2)
    payload = [{"timestamp": "2026-12-03T09:00:00Z", "jsonPayload": {}}] * 2
    _, cut = collect.fetch_visits(30, run=lambda _c: json.dumps(payload))
    assert cut is True


@pytest.fixture
def out_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    monkeypatch.setattr(collect, "DATA_DIR", data)
    monkeypatch.setattr(collect, "OUT_DIR", data / "backoffice")
    monkeypatch.setattr(collect, "SNAPSHOT_FILE", data / "backoffice" / "snapshot.json")
    monkeypatch.setattr(collect, "accounts", lambda: ([], None))
    monkeypatch.setattr(collect, "logs", lambda days, run: ([], {"status": "ok"}))
    monkeypatch.setattr(collect, "feedback", lambda: [])
    monkeypatch.setattr(collect, "pseudonym_key", lambda: None)
    monkeypatch.setattr(collect, "source", lambda: "local")
    return data


def test_a_failed_visit_read_is_an_error_status_not_a_zero(out_dir, monkeypatch):
    def broken(_days, _run):
        raise LogsError("auth expired")

    monkeypatch.setattr(collect, "fetch_visits", broken)
    data = collect.snapshot(run=lambda _c: "[]")
    assert data["visits"]["status"] == "error"
    assert "auth expired" in data["visits"]["error"]
    assert "human" not in data["visits"]


def test_a_good_read_lands_in_the_snapshot(out_dir, monkeypatch):
    monkeypatch.setattr(
        collect,
        "fetch_visits",
        lambda _days, _run: (
            [view(datetime.now(UTC).date().isoformat(), src="x")],
            False,
        ),
    )
    data = collect.snapshot(run=lambda _c: "[]")
    assert data["visits"]["status"] == "ok"
    assert data["visits"]["human"] == 1


def test_tiktok_views_count_by_tag_or_referrer_host():
    lines = [
        view("2026-12-03", src="tiktok"),
        view("2026-12-03", src="tiktok-dia3"),
        view("2026-12-02", ref="vm.tiktok.com"),
        view("2026-12-02", src="instagram"),
        view("2026-12-02", src="tiktok", bot=True),
        view("2026-12-02", src="tiktok", ref="mybrainstock.com"),
    ]
    v = collect.visits(lines, today=TODAY, days=30)
    assert (v["tiktok"], v["tiktok_tagged"]) == (3, 2)


def test_the_views_per_source_and_day_add_up_both_ways():
    lines = [
        view("2026-12-03", src="instagram"),
        view("2026-12-03"),
        view("2026-12-03", src="instagram", bot=True),
        view("2026-12-03", src="instagram", ref="mybrainstock.com"),
        view("2026-12-01", src="instagram"),
        view("2026-10-01", src="rankia"),
    ]
    v = collect.visits(lines, today=TODAY, days=30)
    series = v["by_source_daily"]
    assert set(series) == {"instagram", ""}
    assert series["instagram"][-3:] == [1, 0, 1]
    assert [sum(day) for day in zip(*series.values(), strict=True)] == [
        d["human"] for d in v["daily"]
    ]
    assert {s: sum(n) for s, n in series.items()} == {
        r["source"]: r["views"] for r in v["by_source"]
    }
