"""The `stocks logs` read side (stocks.logs_query): filters, rendering, stats."""

from __future__ import annotations

import json

import pytest

from stocks import logs_query as lq


def entry(**payload) -> dict:
    sev = payload.pop("severity", "INFO")
    return {
        "timestamp": payload.pop("timestamp", "2026-08-31T13:29:11.000Z"),
        "severity": sev,
        "jsonPayload": payload,
    }


# ------------------------------------------------------------------- filters


def test_filter_excludes_the_access_log_by_default():
    f = lq.build_filter(project="p", service="svc")
    assert 'resource.labels.service_name="svc"' in f
    assert 'logName!="projects/p/logs/run.googleapis.com%2Frequests"' in f


def test_filter_reads_the_cron_job_beside_the_service():
    # The morning market read runs as a Cloud Run job (infra/cron.tf) and logs
    # under its own resource type; a view of the app's lines includes it.
    f = lq.build_filter(service="svc", job="svc-cron")
    app = 'resource.type="cloud_run_revision" AND resource.labels.service_name="svc"'
    cron = 'resource.type="cloud_run_job" AND resource.labels.job_name="svc-cron"'
    assert f"(({app}) OR ({cron}))" in f


def test_admin_audit_entries_are_excluded_from_the_app_view():
    # A 403 on a console API call is logged against the same resource at ERROR;
    # it is not the app failing.
    assert 'NOT logName:"cloudaudit"' in lq.build_filter()
    assert "cloudaudit" not in lq.build_filter(http=True)


def test_http_flag_selects_the_access_log_instead():
    f = lq.build_filter(project="p", http=True)
    assert 'logName="projects/p/logs/run.googleapis.com%2Frequests"' in f
    assert "logName!=" not in f


def test_structured_options_become_field_equalities():
    f = lq.build_filter(level="error", event="page.render", user="u_1",
                        revision="topstocks-00005-r7w")
    assert "severity>=ERROR" in f
    assert 'jsonPayload.event="page.render"' in f
    assert 'jsonPayload.user="u_1"' in f
    assert 'resource.labels.revision_name="topstocks-00005-r7w"' in f


def test_grep_searches_both_payload_shapes():
    f = lq.build_filter(grep="rate limit")
    assert 'textPayload:"rate limit"' in f
    assert 'jsonPayload.message:"rate limit"' in f


def test_grep_quotes_are_escaped():
    assert '\\"boom\\"' in lq.build_filter(grep='say "boom"')


# ------------------------------------------------------------------ payloads


def test_payload_reads_free_text_lines():
    assert lq.payload({"textPayload": "HTTP Error 404"})["message"] == "HTTP Error 404"


def test_payload_summarizes_access_log_entries():
    body = lq.payload({"httpRequest": {"requestMethod": "GET", "status": 500,
                                       "requestUrl": "/portfolio",
                                       "latency": "1.2s", "remoteIp": "1.2.3.4"}})
    assert body["message"] == "GET /portfolio"
    assert body["status"] == 500


# ----------------------------------------------------------------- rendering


def test_render_is_oldest_first_with_the_fields_appended():
    out = lq.render([
        entry(event="b", message="second", backend="groq"),
        entry(event="a", message="first"),
    ])
    lines = out.splitlines()
    assert lines[0].split()[3] == "a"       # the older entry leads
    assert "backend=groq" in lines[1]


def test_render_hides_stack_traces_unless_asked():
    e = entry(event="page.render", message="boom", severity="ERROR",
              stack_trace="Traceback...\n  ValueError")
    assert "Traceback" not in lq.render([e])
    assert "Traceback" in lq.render([e], show_trace=True)


def test_multiline_messages_collapse_to_one_row():
    out = lq.render([entry(event="x", message="head\nTraceback (most recent...)")])
    assert out.count("\n") == 0
    assert "Traceback" not in out


# --------------------------------------------------------------------- stats


def test_stats_counts_errors_and_percentiles_per_event():
    rows = lq.stats([
        entry(event="page.render", duration_ms=100),
        entry(event="page.render", duration_ms=300),
        entry(event="page.render", severity="ERROR", duration_ms=900),
        entry(event="chat.answered", duration_ms=50),
    ])
    page = next(r for r in rows if r["key"] == "page.render")
    assert page["count"] == 3
    assert page["errors"] == 1
    assert page["max_ms"] == 900
    assert page["p50_ms"] == 300
    assert rows[0]["key"] == "page.render"  # busiest first


def test_stats_groups_by_any_field():
    rows = lq.stats([entry(event="e", user="u_1"), entry(event="e", user="u_2")],
                    by="user")
    assert {r["key"] for r in rows} == {"u_1", "u_2"}


def test_stats_keeps_unstructured_lines_visible():
    rows = lq.stats([{"timestamp": "", "severity": "ERROR",
                      "textPayload": "HTTP Error 404"}])
    assert rows[0]["key"] == "-"
    assert rows[0]["errors"] == 1
    assert rows[0]["p50_ms"] is None


def test_render_stats_handles_an_empty_range():
    assert "no entries" in lq.render_stats([])


# ------------------------------------------------------------- export/import


def test_export_round_trips_through_jsonl(tmp_path):
    entries = [entry(event="a"), entry(event="b")]
    out = lq.export(entries, tmp_path / "snap.jsonl")
    assert lq.read_file(out) == entries


def test_read_surfaces_gcloud_failures_as_logs_error(monkeypatch):
    monkeypatch.setattr(lq.shutil, "which", lambda _: "/usr/bin/gcloud")

    class Proc:
        returncode = 1
        stdout = ""
        stderr = "ERROR: (gcloud.logging.read) You do not have permission"

    monkeypatch.setattr(lq.subprocess, "run", lambda *a, **k: Proc())
    with pytest.raises(lq.LogsError, match="permission"):
        lq.read("filter")


def test_read_without_gcloud_or_credentials_explains_how_to_get_them(monkeypatch):
    import google.auth
    from google.auth.exceptions import DefaultCredentialsError

    monkeypatch.setattr(lq.shutil, "which", lambda _: None)

    def no_creds(**_):
        raise DefaultCredentialsError("nothing here")

    monkeypatch.setattr(google.auth, "default", no_creds)
    with pytest.raises(lq.LogsError, match="gcloud auth login"):
        lq.read("filter")


def test_span_reads_gclouds_freshness_spelling():
    assert lq._span("30m") == lq.timedelta(minutes=30)
    assert lq._span("7d") == lq.timedelta(days=7)
    with pytest.raises(lq.LogsError, match="unreadable"):
        lq._span("last week")


class _Resp:
    def __init__(self, payload: dict, status: int = 200):
        self._payload, self.status_code = payload, status
        self.text = str(payload)

    def json(self) -> dict:
        return self._payload


def test_read_without_gcloud_pages_through_the_logging_api(monkeypatch):
    monkeypatch.setattr(lq.shutil, "which", lambda _: None)
    monkeypatch.setattr(lq, "_access_token", lambda: "tok")
    calls: list[dict] = []
    pages = [
        {"entries": [{"n": 1}, {"n": 2}], "nextPageToken": "p2"},
        {"entries": [{"n": 3}]},
    ]

    class Client:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, *, json, headers):
            calls.append({"url": url, "json": dict(json), "headers": headers})
            return _Resp(pages[len(calls) - 1])

    monkeypatch.setattr(lq.httpx, "Client", Client)
    out = lq.read("severity>=ERROR", project="p", freshness="2d", limit=10)
    assert out == [{"n": 1}, {"n": 2}, {"n": 3}]
    assert len(calls) == 2
    first = calls[0]["json"]
    assert first["resourceNames"] == ["projects/p"]
    assert first["filter"].startswith("(severity>=ERROR) AND timestamp>=")
    assert first["orderBy"] == "timestamp desc"
    assert first["pageSize"] == 10
    assert "pageToken" not in first
    assert calls[1]["json"]["pageToken"] == "p2"
    assert calls[0]["headers"] == {"Authorization": "Bearer tok"}


def test_the_logging_api_refusal_is_a_logs_error(monkeypatch):
    monkeypatch.setattr(lq.shutil, "which", lambda _: None)
    monkeypatch.setattr(lq, "_access_token", lambda: "tok")

    class Client:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            return _Resp({"error": "PERMISSION_DENIED"}, status=403)

    monkeypatch.setattr(lq.httpx, "Client", Client)
    with pytest.raises(lq.LogsError, match="403"):
        lq.read("filter")


def test_usage_entries_reads_the_app_log_then_the_access_log(monkeypatch):
    filters: list[str] = []

    def fake_read(log_filter, *, project, freshness, limit):
        filters.append(log_filter)
        return [{"f": len(filters)}]

    monkeypatch.setattr(lq, "read", fake_read)
    out = lq.usage_entries(project="p", service="s", freshness="7d", limit=5)
    assert out == [{"f": 1}, {"f": 2}]
    access = '"projects/p/logs/run.googleapis.com%2Frequests"'
    assert f"logName!={access}" in filters[0]
    assert f"logName={access}" in filters[1]
    assert "/livez" in filters[1]


def test_read_parses_the_gcloud_json_output(monkeypatch):
    monkeypatch.setattr(lq.shutil, "which", lambda _: "/usr/bin/gcloud")
    captured = {}

    class Proc:
        returncode = 0
        stdout = json.dumps([entry(event="a")])
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return Proc()

    monkeypatch.setattr(lq.subprocess, "run", fake_run)
    got = lq.read("my-filter", project="p", freshness="6h", limit=5)
    assert got[0]["jsonPayload"]["event"] == "a"
    assert "my-filter" in captured["cmd"]
    assert "--freshness" in captured["cmd"] and "6h" in captured["cmd"]


# --------------------------------------------------------------------- usage

BROWSER = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605"


def hit(url: str, *, ip: str = "1.2.3.4", at: str = "2026-08-31T13:29:11.000Z",
        ua: str = BROWSER, status: int = 200) -> dict:
    """One line of the Cloud Run access log, as `gcloud logging read` ships it."""
    return {
        "timestamp": at,
        "severity": "INFO",
        "httpRequest": {
            "requestMethod": "GET", "requestUrl": f"https://mybrainstock.example{url}",
            "status": status, "remoteIp": ip, "userAgent": ua, "latency": "0.1s",
        },
    }


def test_page_of_maps_api_calls_and_shell_routes_to_a_page():
    assert lq.page_of("https://h/api/v1/home/market") == "home"
    assert lq.page_of("/api/v1/movers?span=1d") == "home"
    assert lq.page_of("/api/v1/watchlist") == "home"
    assert lq.page_of("/api/v1/watchlist/AAPL/alerts") == "ticker"
    assert lq.page_of("/api/v1/ticker/AAPL/bars") == "ticker"
    assert lq.page_of("/api/v1/portfolio/summary") == "portfolio"
    assert lq.page_of("/api/v1/review/returns") == "review"
    assert lq.page_of("/api/v1/pulse/book") == "sentiment"
    assert lq.page_of("/api/v1/sectors/Technology") == "sector"
    assert lq.page_of("/api/v1/earnings/NFLX/result") == "earnings"
    assert lq.page_of("/api/v1/chat/conversations") == "chat"
    assert lq.page_of("/portfolio") == "portfolio"
    assert lq.page_of("/ticker?ticker=AAPL") == "ticker"
    # Every page makes these; they say nothing about which one was open.
    for url in ("/api/v1/progress", "/api/v1/me", "/api/v1/prefs", "/api/v1/i18n/es",
                "/api/v1/market/status", "/api/v1/hold", "/livez", "/", "/status",
                "/next-assets/app.js", "/lp/og.png"):
        assert lq.page_of(url) is None, url


def test_usage_http_filter_drops_the_probe_and_the_assets_server_side():
    f = lq.build_filter(project="p", http=True, extra=lq.USAGE_HTTP_EXTRA)
    assert 'logName="projects/p/logs/run.googleapis.com%2Frequests"' in f
    for noise in ("/livez", "/next-assets/", "/app/static/", "/lp/"):
        assert f'NOT httpRequest.requestUrl:"{noise}"' in f


def test_usage_counts_people_from_the_app_log_and_the_access_log_together():
    entries = [
        # Who: the app's events, stamped with the account slug by the middleware.
        entry(event="yahoo.quotes", user="jane_1a"),
        entry(event="auth.login", user="jane_1a", via="oidc"),
        entry(event="prices.live", user="bob_2b"),
        entry(event="chat.answered", chars=300),  # no slug on a chat turn
        entry(event="feedback", user="bob_2b", kind="bug"),
        entry(event="import.committed", user="bob_2b", first=True, n=40),
        entry(event="import.committed", user="jane_1a", first=False, n=12),
        # Stand-ins for "nobody" are never an account.
        entry(event="api.warm", user="token"),
        entry(event="prices.live", user="guest"),
        entry(event="cron.market", user="-"),
        entry(message="free text, no event"),
        # What: the Home page fans out into several calls — one view.
        hit("/api/v1/home/market", at="2026-08-31T13:29:11.000Z"),
        hit("/api/v1/movers", at="2026-08-31T13:29:12.000Z"),
        hit("/api/v1/daily", at="2026-08-31T13:29:40.000Z"),
        # ...and a second look well after the window is a second view.
        hit("/api/v1/home/market", at="2026-08-31T14:10:00.000Z"),
        # Another address, another page; the shell's own route counts too.
        hit("/portfolio", ip="9.9.9.9", at="2026-08-31T13:30:00.000Z"),
        hit("/api/v1/portfolio/summary", ip="9.9.9.9", at="2026-08-31T13:30:01.000Z"),
        # Not people: the probe, a scheduler, a link unfurler, a script.
        hit("/api/v1/home/market", ip="5.5.5.5", ua="Google-Cloud-Scheduler"),
        hit("/api/v1/movers", ip="6.6.6.6",
            ua="Slack-ImgProxy (+https://api.slack.com/robots)"),
        hit("/api/v1/earnings", ip="7.7.7.7", ua="python-httpx/0.28.1"),
        hit("/livez", ip="8.8.8.8", ua="GoogleStackdriverMonitoring-UptimeChecks"),
        # Calls every page makes say nothing about which page was open.
        hit("/api/v1/progress", ip="3.3.3.3"),
        # The next day, one account back on the ticker page.
        entry(event="yahoo.spark", user="jane_1a", timestamp="2026-09-01T09:00:00.000Z"),
        hit("/api/v1/ticker/AAPL/bars", at="2026-09-01T09:00:01.000Z"),
    ]
    s = lq.usage(entries)
    assert (s["total_users"], s["total_visitors"]) == (2, 2)
    d1, d2 = s["days"]
    assert d1["day"] == "2026-08-31"
    assert (d1["users"], d1["visitors"], d1["views"]) == (2, 2, 3)
    assert (d1["chat"], d1["logins"], d1["signups"]) == (1, 1, 0)
    assert (d1["imports"], d1["first_imports"], d1["feedback"]) == (2, 1, 1)
    assert (d2["day"], d2["users"], d2["visitors"], d2["views"]) == (
        "2026-09-01", 1, 1, 1,
    )
    assert s["pages"] == [("home", 2), ("portfolio", 1), ("ticker", 1)]


def test_usage_reads_the_entries_in_any_order():
    # gcloud ships newest first; the view window must not depend on that.
    forward = [
        hit("/api/v1/home/market", at="2026-08-31T13:29:11.000Z"),
        hit("/api/v1/movers", at="2026-08-31T13:29:12.000Z"),
        hit("/api/v1/home/market", at="2026-08-31T14:10:00.000Z"),
    ]
    assert lq.usage(forward)["pages"] == lq.usage(forward[::-1])["pages"] == [("home", 2)]


def test_usage_renders_and_survives_empty_input():
    assert lq.render_usage(lq.usage([])) == "(no entries in range)"
    text = lq.render_usage(lq.usage([
        entry(event="auth.login", user="jane_1a"),
        entry(event="import.committed", user="jane_1a", first=True),
        hit("/api/v1/home/market"),
    ]))
    assert "2026-08-31" in text
    assert ("in range: 1 accounts, 1 addresses; "
            "1 of 1 imports were an account's first") in text
    assert "views by page:" in text and "home" in text


def test_the_usage_command_reads_the_app_log_and_the_access_log(monkeypatch, capsys):
    import argparse

    from stocks import cli

    filters: list[str] = []

    def fake_read(log_filter, *, project, freshness, limit):
        filters.append(log_filter)
        if 'logName="projects/p/logs/run.googleapis.com%2Frequests"' in log_filter:
            return [hit("/api/v1/home/market")]
        return [entry(event="auth.login", user="jane_1a")]

    monkeypatch.setattr(lq, "read", fake_read)
    args = argparse.Namespace(
        logs_command="usage", file=None, level=None, service="svc", project="p",
        since="7d", limit=20000, event=None, user=None, grep=None, http=False,
        revision=None,
    )
    cli.cmd_logs(args)
    out = capsys.readouterr().out
    assert len(filters) == 2
    assert 'logName!="projects/p/logs/run.googleapis.com%2Frequests"' in filters[0]
    assert 'logName="projects/p/logs/run.googleapis.com%2Frequests"' in filters[1]
    assert 'NOT httpRequest.requestUrl:"/livez"' in filters[1]
    assert "2026-08-31" in out and "in range: 1 accounts, 1 addresses" in out


def test_several_snapshots_are_read_together(tmp_path, capsys):
    import argparse

    from stocks import cli

    app = tmp_path / "app.jsonl"
    app.write_text(json.dumps(entry(event="auth.login", user="jane_1a")) + "\n")
    http = tmp_path / "http.jsonl"
    http.write_text(json.dumps(hit("/api/v1/home/market")) + "\n")
    args = argparse.Namespace(
        logs_command="usage", file=[str(app), str(http)], level=None, service="svc",
        project="p", since="7d", limit=20000,
    )
    cli.cmd_logs(args)
    assert "in range: 1 accounts, 1 addresses" in capsys.readouterr().out


# ---------------------------------------------------------------------- skills


def _cost(turn, skills, usd, **extra):
    body = {"event": "chat.cost", "turn": turn, "usd": usd}
    if skills is not None:
        body["skills"] = skills
    return {"timestamp": "2026-10-20T10:00:00Z", "jsonPayload": {**body, **extra}}


def _vote(turn, vote, **extra):
    return {
        "kind": "rating",
        "turn": turn,
        "vote": vote,
        "user": "a@b.c",
        "question": "never read",
        **extra,
    }


def test_skills_crosses_cost_with_thumbs_by_skill():
    entries = [
        _cost("t1", ["tech"], 0.04),
        _cost("t2", ["tech", "value"], 0.02),
        _cost("t3", ["value"], 0.0),
        _cost("t4", [], 0.01),
        _cost("t5", ["tech"], None),  # unpriced model
        {"timestamp": "x", "jsonPayload": {"event": "chat.answered"}},
    ]
    ratings = [
        _vote("t1", "up"),
        _vote("t2", "down"),
        _vote("t3", "up"),
        _vote("gone", "up"),
        {"kind": "bug", "turn": "t1", "vote": "up"},
    ]
    out = lq.skills(entries, ratings)
    rows = {r["skill"]: r for r in out["rows"]}
    tech = rows["tech"]
    assert (tech["answers"], tech["priced"], tech["up"], tech["down"]) == (3, 2, 1, 1)
    assert tech["usd"] == pytest.approx(0.06)
    assert tech["mean_usd"] == pytest.approx(0.03)
    assert tech["share_up"] == 0.5
    assert rows["value"]["share_up"] == 0.5 and rows["value"]["usd"] == 0.02
    assert rows[lq.NO_SKILL]["answers"] == 1 and rows[lq.NO_SKILL]["share_up"] is None
    assert [r["skill"] for r in out["rows"]][0] == "tech"  # dearest first
    assert out["answers"] == 5 and out["usd"] == pytest.approx(0.07)
    assert out["unmatched"] == 1


def test_skills_reads_the_names_off_a_rating_for_turns_logged_before_they_were():
    out = lq.skills(
        [_cost("t1", None, 0.01), _cost("t2", None, 0.01)],
        [_vote("t1", "down", skills=["macro"])],
    )
    rows = {r["skill"]: r for r in out["rows"]}
    assert rows["macro"]["down"] == 1
    assert rows[lq.UNKNOWN_SKILL]["answers"] == 1


def test_render_skills_is_a_table_with_no_text_of_anyone():
    out = lq.skills([_cost("t1", ["tech"], 0.04)], [_vote("t1", "up")])
    text = lq.render_skills(out)
    assert "tech" in text and "0.0400" in text and "100%" in text
    assert "never read" not in text and "a@b.c" not in text
    assert lq.render_skills(lq.skills([])) == "(no chat.cost entries in range)"


# ---------------------------------------------------------------- http stats


def http_entry(method: str, url: str, latency: str, status: int = 200,
               timestamp: str = "2026-10-27T08:52:00.000Z") -> dict:
    return {
        "timestamp": timestamp,
        "severity": "INFO",
        "httpRequest": {
            "requestMethod": method, "requestUrl": url,
            "latency": latency, "status": status,
        },
    }


def test_route_of_collapses_ids_and_drops_the_query():
    assert lq.route_of("https://h/api/v1/ticker/NVDA/compare?base=EUR") == (
        "/api/v1/ticker/{t}/compare"
    )
    assert lq.route_of("/api/v1/chat/runs/abc123/stop") == "/api/v1/chat/runs/{id}/stop"
    assert lq.route_of("/api/v1/i18n/es") == "/api/v1/i18n/{lang}"


def test_http_stats_groups_by_route_with_percentiles_and_the_slow_ones():
    summary = lq.http_stats([
        http_entry("GET", "https://h/api/v1/ticker/NVDA/compare", "1.2s"),
        http_entry("GET", "https://h/api/v1/ticker/AAPL/compare", "0.8s"),
        http_entry("GET", "https://h/api/v1/home/market", "28.5s", status=200,
                   timestamp="2026-10-26T08:52:00.000Z"),
        http_entry("GET", "https://h/api/v1/home/market", "0.9s", status=503),
        entry(event="not.http"),
    ])
    by_key = {r["key"]: r for r in summary["rows"]}
    compare = by_key["GET /api/v1/ticker/{t}/compare"]
    assert compare["count"] == 2
    assert compare["p50_ms"] == 800 and compare["max_ms"] == 1200
    market = by_key["GET /api/v1/home/market"]
    assert market["errors"] == 1
    assert market["p90_ms"] == 28500
    assert summary["total"] == 4
    assert [s["key"] for s in summary["slow"]] == ["GET /api/v1/home/market"]
    assert summary["slow"][0]["ms"] == 28500


def test_render_http_stats_lists_the_slow_requests_under_the_table():
    out = lq.render_http_stats(lq.http_stats([
        http_entry("GET", "/api/v1/extremes", "21.0s"),
        http_entry("GET", "/api/v1/extremes", "0.5s"),
    ]))
    assert "GET /api/v1/extremes" in out
    assert "requests over 10s: 1 of 2" in out
    assert lq.render_http_stats(lq.http_stats([])) == "(no requests in range)"


# ------------------------------------------------------------------- connector


def _con(event: str, user: str = "", **fields) -> dict:
    return {"timestamp": "2026-10-27T10:00:00Z",
            "jsonPayload": {"event": event, "user": user, **fields}}


def test_the_connector_funnel_counts_accounts_not_events():
    entries = [
        _con("connector.card", "a", src="chat"),
        _con("connector.card", "a", src="profile"),
        _con("connector.card", "b", src="news"),
        _con("connector.copy", "a", what="url"),
        _con("connector.copy", "a", what="command", app="codex"),
        _con("mcp.consent", "a", step="allow"),
        _con("mcp.consent", "b", step="deny"),
        _con("mcp.grant", grant="g_1"),
        _con("mcp.tool", "a", tool="portfolio"),
        _con("mcp.tool", "a", tool="positions"),
        _con("mcp.tool", "c", tool="portfolio"),  # connected before the range
        _con("connector.card", "anon", src="chat"),  # LOG_USER off: no one
    ]
    got = lq.connector(entries)
    assert got["steps"] == {"card": 2, "copy": 1, "allow": 1, "used": 2}
    assert got["grants"] == 1 and got["denied"] == 1
    assert {r["src"]: r["accounts"] for r in got["sources"]} == {
        "chat": 1, "profile": 1, "news": 1,
    }
    assert {r["app"]: r["accounts"] for r in got["apps"]} == {"-": 1, "codex": 1}
    out = lq.render_connector(got)
    assert "saw the MCP tab" in out and "50.0%" in out and "codex" in out


def test_the_connector_funnel_tells_what_readers_said_after_the_steps():
    entries = [
        _con("connector.outcome", "a", app="claude", worked=True, grants=1),
        _con("connector.outcome", "b", app="claude", worked=True, grants=0),
        _con("connector.outcome", "c", app="claude", worked=False, reason="not_found"),
        _con("connector.outcome", "d", app="chatgpt", worked=False, reason="plan"),
        _con("connector.outcome", "e", app="chatgpt", worked=False, reason="plan"),
    ]
    got = lq.connector(entries)
    rows = {r["app"]: r for r in got["outcomes"]}
    assert rows["claude"] == {"app": "claude", "worked": 2, "failed": 1,
                              "unbacked": 1, "reasons": {"not_found": 1}}
    assert rows["chatgpt"]["failed"] == 2 and rows["chatgpt"]["reasons"] == {"plan": 2}
    assert got["outcomes"][0]["app"] == "chatgpt"  # most failures first
    out = lq.render_connector(got)
    assert "said after the steps" in out and "plan 2" in out


def test_no_connector_events_says_so():
    assert lq.render_connector(lq.connector([])) == "(no connector events in range)"


# -------------------------------------------------------------------- installs


def _launch(user: str, device: str, ts: str, ua: str = "safari/ios") -> dict:
    return {"timestamp": ts, "jsonPayload": {
        "event": "app.launch", "user": user, "device": device, "ua": ua}}


def test_installs_are_one_row_per_account_and_device():
    entries = [
        _launch("u_aaaaaaaaaaaa", "ios", "2026-10-30T10:00:00Z"),
        _launch("u_aaaaaaaaaaaa", "ios", "2026-11-02T08:00:00Z"),
        _launch("u_aaaaaaaaaaaa", "ios", "2026-10-31T09:00:00Z"),
        _launch("u_aaaaaaaaaaaa", "desktop", "2026-10-29T09:00:00Z", ua="chrome/windows"),
        _launch("u_bbbbbbbbbbbb", "android", "2026-11-01T17:00:00Z", ua="chrome/android"),
        _launch("guest", "ios", "2026-11-01T12:00:00Z"),
        _launch("-", "ios", "2026-11-01T12:00:00Z"),
        {"timestamp": "2026-11-01T12:00:00Z",
         "jsonPayload": {"event": "client.vital", "user": "u_cccccccccccc"}},
    ]
    got = lq.installs(entries)
    assert got["accounts"] == 2
    assert got["guest_launches"] == 2
    rows = {(r["user"], r["device"]): r for r in got["rows"]}
    assert set(rows) == {("u_aaaaaaaaaaaa", "ios"), ("u_aaaaaaaaaaaa", "desktop"),
                         ("u_bbbbbbbbbbbb", "android")}
    ana = rows[("u_aaaaaaaaaaaa", "ios")]
    assert ana["launches"] == 3
    assert ana["first"] == "2026-10-30T10:00:00Z"
    assert ana["last"] == "2026-11-02T08:00:00Z"
    # Newest launch first.
    first = got["rows"][0]
    assert first["user"] == "u_aaaaaaaaaaaa" and first["device"] == "ios"
    out = lq.render_installs(got)
    assert "u_bbbbbbbbbbbb" in out and "chrome/android" in out and "accounts: 2" in out


def test_no_launches_says_so():
    assert lq.render_installs(lq.installs([])) == (
        "(no launches from a Home Screen in range)"
    )


# ----------------------------------------------------------------- screenshots


def _shot(event: str, user: str = "u_aaaaaaaaaaaa", ts: str = "2026-11-12T10:00:00Z",
          **fields) -> dict:
    return {"timestamp": ts,
            "jsonPayload": {"event": f"shot.{event}", "user": user, **fields}}


def test_shots_follow_a_paste_to_the_question_it_was_asked_with():
    lite = {"backend": "gemini", "model": "flash-lite", "free": False}
    entries = [
        _shot("ok", took_ms=2000, **lite),
        _shot("ok", took_ms=4000, via="pick", **lite),
        # Passed over on the way to the free reader that did read it.
        _shot("failed", user="u_bbbbbbbbbbbb", backend="groq", model="scout", free=True),
        _shot("ok", user="u_bbbbbbbbbbbb", ts="2026-11-12T11:00:00Z", took_ms=9000,
              backend="openrouter", model="qwen:free", free=True, via="paste"),
        _shot("refused", user="u_bbbbbbbbbbbb", reason="failed", status=503),
        _shot("refused", reason="too_big", status=413),
        _shot("used", n=2, chars=900),
        _shot("used", user="u_bbbbbbbbbbbb", n=1, chars=300),
        # The browser's half. A refusal the server answered is not counted twice.
        _shot("client", what="refused", why="failed", sent=True, user="u_bbbbbbbbbbbb"),
        _shot("client", what="refused", why="too_many", sent=False),
        _shot("client", what="ignored", user="guest"),
        _shot("client", what="removed", read=True),
        _shot("client", what="removed", read=False),
        _shot("client", what="opened", ts="2026-11-12T12:00:00Z"),
        {"timestamp": "2026-11-12T10:00:00Z",
         "jsonPayload": {"event": "chat.cost", "user": "u_cccccccccccc"}},
    ]
    got = lq.shots(entries)
    assert (got["pastes"], got["read"], got["refused"], got["ours"]) == (5, 3, 2, 1)
    assert (got["questions"], got["used"]) == (2, 3)
    assert got["refusals"] == [{"why": "failed", "n": 1}, {"why": "too_big", "n": 1}]
    assert got["unsent"] == [{"why": "too_many", "n": 1}]
    assert (got["ignored"], got["removed"], got["removed_read"], got["opened"]) == (
        1, 2, 1, 1)
    assert got["took_p50"] == 4000
    # A line from before the clip took pictures was a paste.
    assert got["ways"] == [{"why": "paste", "n": 2}, {"why": "pick", "n": 1}]

    readers = {r["model"]: r for r in got["readers"]}
    assert (readers["flash-lite"]["read"], readers["flash-lite"]["p50"]) == (2, 2000)
    assert readers["qwen:free"]["free"] is True
    # Never read one, and still on the list: that is the reader to look at.
    assert (readers["scout"]["read"], readers["scout"]["passed"]) == (0, 1)

    rows = {r["user"]: r for r in got["rows"]}
    assert set(rows) == {"u_aaaaaaaaaaaa", "u_bbbbbbbbbbbb", "(guests)"}
    assert rows["u_aaaaaaaaaaaa"] == {"user": "u_aaaaaaaaaaaa", "read": 2, "refused": 2,
                                      "used": 2, "opened": 1,
                                      "last": "2026-11-12T12:00:00Z"}
    assert rows["u_bbbbbbbbbbbb"]["read"] == 1 and rows["u_bbbbbbbbbbbb"]["refused"] == 1
    assert got["rows"][0]["user"] == "u_aaaaaaaaaaaa"

    out = lq.render_shots(got)
    assert "pastes sent         5   read 3 (60%)" in out
    assert "too_many 1" in out and "gemini/flash-lite" in out
    assert "came in by      paste 2  pick 1" in out
    assert "openrouter/qwen:free (free)" in out


def test_no_pasted_screenshots_says_so():
    assert lq.render_shots(lq.shots([])) == "(no pasted screenshots in range)"


# ---------------------------------------------------------------------- shares


def _shr(event: str, ts: str, **fields) -> dict:
    return {"timestamp": ts, "jsonPayload": {"event": event, **fields}}


def test_shares_credit_each_link_with_what_it_brought():
    entries = [
        _shr("share.created", "2026-11-01T09:00:00Z", share="aaaaaaaa", masked=True),
        _shr("share.created", "2026-11-01T09:05:00Z", share="bbbbbbbb", masked=False),
        _shr("share.opened", "2026-11-01T10:00:00Z", share="aaaaaaaa"),
        _shr("share.opened", "2026-11-01T10:01:00Z", share="aaaaaaaa"),
        _shr("share.opened", "2026-11-01T10:02:00Z", share="bbbbbbbb"),
        _shr("share.opened", "2026-11-01T10:03:00Z", share="aaaaaaaa", bot=True),
        _shr("share.continued", "2026-11-01T10:05:00Z", share="aaaaaaaa", user="old"),
        _shr("auth.signup", "2026-11-01T10:10:00Z", share="aaaaaaaa", user="ana"),
        _shr("auth.signup", "2026-11-01T10:11:00Z", src="rankia", user="bo"),
        # The new account's first import counts for the share; a second does not.
        _shr("import.committed", "2026-11-01T11:00:00Z", user="ana", first=True),
        _shr("import.committed", "2026-11-02T11:00:00Z", user="ana", first=False),
        # An account that arrived some other way imports for no share.
        _shr("import.committed", "2026-11-01T12:00:00Z", user="bo", first=True),
    ]
    got = lq.shares(entries)
    assert got["created"] == 2 and got["masked"] == 1
    assert got["totals"] == {"opens": 3, "continues": 1, "signups": 1, "imports": 1}
    top = got["shares"][0]
    assert top == {"share": "aaaaaaaa", "opens": 2, "continues": 1,
                   "signups": 1, "imports": 1}
    out = lq.render_shares(got)
    assert "shared: 2 links (1 masked)" in out and "aaaaaaaa" in out


def test_invites_count_what_their_links_brought():
    entries = [
        _shr("invite.asked", "2026-11-01T09:00:00Z", code="abcdefghjk", user="ana"),
        _shr("invite.asked", "2026-11-01T09:01:00Z", code="abcdefghjk", user="ana"),
        _shr("landing.view", "2026-11-01T10:00:00Z", src="inv-abcdefghjk"),
        _shr("landing.view", "2026-11-01T10:01:00Z", src="inv-abcdefghjk", bot=True),
        _shr("landing.cta", "2026-11-01T10:02:00Z", src="inv-abcdefghjk"),
        _shr("landing.view", "2026-11-01T10:03:00Z", src="rankia"),
        _shr("auth.signup", "2026-11-01T10:10:00Z", src="inv-abcdefghjk", user="bo"),
        _shr("import.committed", "2026-11-01T11:00:00Z", user="bo", first=True),
        _shr("import.committed", "2026-11-02T11:00:00Z", user="bo", first=False),
    ]
    got = lq.shares(entries)
    assert got["invites"] == {"asked": 1, "visits": 2, "signups": 1, "imports": 1}
    # An invite is not a shared answer.
    assert got["totals"]["signups"] == 0
    assert "invites: 1 accounts took their link" in lq.render_shares(got)


def test_no_share_events_says_so():
    assert lq.render_shares(lq.shares([])) == "(no share events in range)"


# ------------------------------------------------------------------- wizard


def _wz(user, step, action, value=None, ms=None):
    return entry(event="wizard.step", user=user, step=step, action=action,
                 value=value, ms=ms)


def test_wizard_counts_accounts_who_finished_skipped_or_stopped():
    entries = [
        _wz("ana", "lang", "shown"), _wz("ana", "lang", "answered", "es", 2000),
        _wz("ana", "ai", "shown"), _wz("ana", "ai", "answered", "yes", 3000),
        _wz("ana", "ai", "answered", "no", 3000),  # changed mind: still one account
        _wz("ana", "done", "shown"),
        _wz("bo", "lang", "shown"), _wz("bo", "all", "skipped", "lang"),
        _wz("cy", "lang", "shown"), _wz("cy", "residence", "shown"),
        _wz("cy", "focus", "answered", "income,growth"),
    ]
    out = lq.wizard(entries)
    counts = (out["started"], out["finished"], out["skipped_all"], out["left"])
    assert counts == (3, 1, 1, 1)
    assert out["left_at"] == [{"step": "residence", "accounts": 1}]
    lang = next(r for r in out["steps"] if r["step"] == "lang")
    assert (lang["shown"], lang["answered"]) == (3, 1)
    assert lang["median_s"] == 2
    assert out["audience"]["ai"] == [{"value": "no", "accounts": 1}]
    assert {r["value"] for r in out["audience"]["focus"]} == {"income", "growth"}


def test_wizard_ignores_anonymous_and_other_events():
    out = lq.wizard([_wz("-", "lang", "shown"), entry(event="other", user="ana")])
    assert out["started"] == 0
    assert lq.render_wizard(out) == "(no wizard events in range)"


def test_render_wizard_shows_the_funnel():
    text = lq.render_wizard(
        lq.wizard([_wz("ana", "lang", "shown"), _wz("ana", "done", "shown")])
    )
    assert "opened the wizard: 1 accounts" in text
    assert "reached the end:  1" in text


def test_wizard_counts_where_newcomers_heard_of_us():
    def entry(user, value):
        return {"jsonPayload": {"event": "wizard.step", "step": "source",
                                "action": "answered", "value": value, "user": user}}

    summary = lq.wizard([entry("a", "tiktok"), entry("b", "friend"),
                                 entry("b", "tiktok")])
    assert summary["audience"]["source"] == [{"value": "tiktok", "accounts": 2}]
    assert "source (2 answered)" in lq.render_wizard(summary)
