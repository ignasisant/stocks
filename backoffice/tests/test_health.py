"""`collect.health`: what the browsers and the server said about how the app held up."""

from __future__ import annotations

import json
from datetime import date

from backoffice import collect

TODAY = date(2026, 12, 10)


def line(event: str, day: str = "2026-12-10", **fields) -> dict:
    return {"ts": f"{day}T10:00:00Z", "event": event, **fields}


def build(lines: list[dict], days: int = 3) -> dict:
    return collect.health(lines, today=TODAY, days=days)


def test_nothing_reported_is_a_healthy_zero_not_a_crash():
    h = build([])
    assert h["status"] == "ok"
    assert h["vitals"] == [] and h["tabs"] == []
    assert h["freezes"]["total"] == 0 and h["freezes"]["p95_ms"] is None
    assert h["server"] == {"last": None}
    assert [d["day"] for d in h["daily"]] == ["2026-12-08", "2026-12-09", "2026-12-10"]


def test_vitals_give_percentiles_and_the_share_rated_good():
    lines = [
        line("client.vital", metric="LCP", duration_ms=ms, rating=r)
        for ms, r in [
            (1000, "good"),
            (2000, "good"),
            (3000, "needs-improvement"),
            (6000, "poor"),
        ]
    ] + [line("client.vital", metric="CLS", score=0.0213, rating="good")]
    h = build(lines)
    lcp = next(v for v in h["vitals"] if v["metric"] == "LCP")
    assert (lcp["n"], lcp["good"]) == (4, 50)
    assert lcp["p50"] == 2000 and lcp["p95"] == 6000
    cls = next(v for v in h["vitals"] if v["metric"] == "CLS")
    assert cls["p50"] == 0.021


def test_freezes_are_counted_per_day_page_and_account():
    lines = [
        line(
            "client.freeze",
            user="ana",
            where="portfolio",
            duration_ms=2000,
            ua="chrome/ios",
            scripts=["click → sort @ app-1.js (1900ms)"],
        ),
        line(
            "client.freeze",
            user="ana",
            where="portfolio",
            duration_ms=4000,
            ua="chrome/ios",
            scripts=["click → sort @ app-1.js (3900ms)"],
        ),
        line(
            "client.freeze",
            "2026-12-09",
            user="bo",
            where="home",
            duration_ms=1200,
            ua="safari/mac",
        ),
        line("client.freeze", "2026-11-01", user="old", where="home", duration_ms=9000),
    ]
    f = build(lines)["freezes"]
    assert (f["total"], f["users"]) == (3, 2)
    assert f["by_page"][0] == {"page": "portfolio", "n": 2, "p95_ms": 4000}
    assert f["by_ua"][0] == {"ua": "chrome/ios", "n": 2}
    # The same place, blamed twice, however long each took.
    assert f["blamed"] == [{"where": "click → sort @ app-1.js", "n": 2}]
    assert [d["freezes"] for d in build(lines)["daily"]] == [0, 1, 2]


def test_calls_that_never_answered_rank_above_slow_ones_seen_more_often():
    lines = [
        line("client.request", user="a", path="/v1/guide", outcome="slow")
        for _ in range(5)
    ] + [line("client.request", user="a", path="/v1/today", outcome="network")]
    top = build(lines)["calls"]["top"]
    assert [(r["path"], r["outcome"]) for r in top] == [
        ("/v1/today", "network"),
        ("/v1/guide", "slow"),
    ]


def test_failed_calls_and_errors_are_ranked():
    lines = [
        line("client.request", user="a", path="/v1/portfolio", outcome="timeout"),
        line("client.request", user="b", path="/v1/portfolio", outcome="timeout"),
        line("client.request", user="b", path="/v1/ticker/:id", outcome="network"),
        line(
            "client.error",
            user="a",
            exc="TypeError",
            error="x is undefined",
            where="home",
            stale_bundle=False,
        ),
        line(
            "client.error",
            user="b",
            exc="TypeError",
            error="x is undefined",
            where="home",
            stale_bundle=False,
        ),
        line("client.error", user="b", exc="RangeError", error="too deep", where="tax"),
    ]
    h = build(lines)
    assert h["calls"]["by_outcome"] == {"slow": 0, "timeout": 2, "network": 1}
    assert h["calls"]["users"] == 2
    assert h["calls"]["top"][0] == {"path": "/v1/portfolio", "outcome": "timeout", "n": 2}
    top = h["errors"]["top"]
    assert top[0]["n"] == 2
    assert h["errors"]["total"] == 3


def test_errors_count_only_the_last_week_and_current_builds():
    today = date(2026, 12, 20)
    lines = [
        line("client.error", "2026-12-19", exc="E", error="live", where="home"),
        line("client.error", "2026-12-12", exc="E", error="a week back", where="home"),
        line("client.error", "2026-12-19", exc="E", error="old tab", where="home",
             stale_bundle=True),
        line("client.error", "2026-12-19", exc="E", error="old tab", where="home",
             stale_bundle=True),
    ]
    h = collect.health(lines, today=today, days=30)["errors"]
    assert [r["error"] for r in h["top"]] == ["live"]
    assert (h["total"], h["days"], h["old_build"]) == (1, 7, 2)


def test_an_error_is_filed_under_its_page_without_the_query():
    lines = [
        line("client.error", exc="E", error="m", where="ticker?symbol=AAPL&tab=fees"),
        line("client.error", exc="E", error="m", where="ticker?symbol=MSFT"),
    ]
    top = build(lines)["errors"]["top"]
    assert top == [{"exc": "E", "error": "m", "page": "ticker", "n": 2}]


def test_tab_heap_is_read_by_age_so_a_leak_shows():
    lines = [
        line("client.session", milestone_min=5, heap_mb=100, dom_nodes=2000),
        line("client.session", milestone_min=5, heap_mb=140, dom_nodes=3000),
        line("client.session", milestone_min=60, heap_mb=420, dom_nodes=9000),
        line("client.session", milestone_min=30),
    ]
    tabs = {t["minutes"]: t for t in build(lines)["tabs"]}
    # A row with neither heap nor DOM says nothing about its age.
    assert list(tabs) == [5, 60]
    assert (tabs[5]["n"], tabs[5]["heap_p50"], tabs[5]["heap_p95"]) == (2, 100, 140)
    assert tabs[60]["heap_p95"] == 420 and tabs[60]["dom_p95"] == 9000


def test_server_memory_keeps_the_daily_peak_and_the_latest_sample():
    lines = [
        line("mem.sample", "2026-12-09", rss_mb=500),
        line("mem.sample", cgroup_mb=900.4, limit_mb=2048),
        {
            "ts": "2026-12-10T12:00:00Z",
            "event": "mem.sample",
            "cgroup_mb": 700,
            "limit_mb": 2048,
        },
    ]
    h = build(lines)
    assert [d["mem_peak_mb"] for d in h["daily"]] == [None, 500, 900.4]
    assert h["server"]["last"] == {
        "at": "2026-12-10T12:00:00Z",
        "used_mb": 700,
        "limit_mb": 2048,
    }


def test_a_slow_call_did_answer_so_the_day_does_not_count_it_as_failed():
    outcomes = ("slow", "slow", "timeout", "network")
    h = build(
        [line("client.request", user=o, outcome=o, path="/x") for o in outcomes]
    )
    assert (h["calls"]["users"], h["calls"]["lost_users"]) == (3, 2)
    assert sum(d["failed"] for d in h["daily"]) == 2


def test_fetch_reads_only_the_health_events_and_reports_a_cut():
    seen: list[list[str]] = []

    def run(cmd: list[str]) -> str:
        seen.append(cmd)
        return json.dumps(
            [
                {
                    "timestamp": "2026-12-10T10:00:00Z",
                    "jsonPayload": {
                        "event": "client.freeze",
                        "duration_ms": 1500,
                        "user": "ana",
                    },
                },
                {"timestamp": "2026-12-10T09:00:00Z", "jsonPayload": {}},
            ]
        )

    rows, cut = collect.fetch_health(7, run)
    assert cut is False and len(rows) == 1 and rows[0]["duration_ms"] == 1500
    assert '"client.freeze"' in seen[0][3] and '"mem.sample"' in seen[0][3]
    assert "jsonPayload.heap_mb" in seen[0][-1]


def test_faults_name_the_account_and_add_up_to_the_totals():
    lines = [
        line("client.request", user="ana", outcome="network", path="/onboarding"),
        line("client.request", user="ana", outcome="slow", path="/portfolio"),
        line("client.request", user="leo", outcome="timeout", path="/movers"),
        line("client.freeze", user="leo", where="portfolio", duration_ms=1200),
        line("client.error", user="leo", where="home?installed=1", exc="TypeError"),
        # Neither the totals nor the account take an old build's error.
        line("client.error", user="leo", exc="TypeError", stale_bundle=True),
        # Out of the window, or nobody's.
        line("client.request", "2026-11-01", user="ana", outcome="network"),
        line("client.vital", user="ana", metric="LCP", duration_ms=900),
    ]
    got = collect.faults(lines, today=TODAY, days=3)
    h = build(lines)
    assert set(got) == {"ana", "leo"}
    assert (got["ana"]["network"], got["ana"]["slow"]) == (1, 1)
    assert [r["what"] for r in got["ana"]["recent"]] == ["/onboarding"]
    assert {r["kind"]: r["what"] for r in got["leo"]["recent"]} == {
        "timeout": "/movers",
        "freeze": "portfolio",
        "error": "home",
    }
    calls = ("slow", "timeout", "network")
    assert sum(r[k] for r in got.values() for k in calls) == h["calls"]["total"]
    assert sum(r["error"] for r in got.values()) == h["errors"]["total"]
    assert sum(r["freeze"] for r in got.values()) == h["freezes"]["total"]


def test_faults_keep_the_newest_and_count_them_all():
    n = collect.FAULTS_KEPT + 5
    lines = [
        {
            **line("client.request", user="ana", outcome="network", path=f"/{i}"),
            "ts": f"2026-12-10T10:{i // 60:02}:{i % 60:02}Z",
        }
        for i in range(n)
    ]
    ana = collect.faults(lines, today=TODAY, days=3)["ana"]
    assert ana["network"] == n
    assert len(ana["recent"]) == collect.FAULTS_KEPT
    assert ana["recent"][0]["what"] == f"/{n - 1}"
