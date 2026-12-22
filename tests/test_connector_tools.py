"""The connector's tools, called the way Claude calls them: JSON-RPC at `/mcp`.

The token comes straight from the ledger rather than through the consent
dance (`test_connector_oauth.py` walks that). What matters here is what a
tool answers with: the account the token names and no other, the same
figures the app's own routes compute, a size a model can read, and an error
sentence — never a traceback — when anything underneath gives way.
"""

from __future__ import annotations

import json

import pandas as pd
import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from stocks import accounts, loaders
from stocks.connector import oauth, store, tools
from stocks.connector.server import Door
from stocks.portfolio import ledger
from stocks.portfolio.ledger import Transaction
from tests.patching import patch_engine, patch_loaders

ORIGIN = "https://testserver"
EMAIL = "holder@example.com"
PROTOCOL = "2025-11-25"


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setenv("APP_PUBLIC_URL", ORIGIN)
    door = Door()
    app = Starlette(
        routes=[Route(p, door) for p in oauth.PATHS],
        lifespan=lambda app: door.lifespan(),
    )
    with TestClient(app, base_url=ORIGIN) as client:
        yield client


@pytest.fixture(autouse=True)
def _offline_prices(monkeypatch):
    """Nothing below a tool may reach Yahoo from a test."""
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: pd.DataFrame())
    patch_loaders(monkeypatch, "basket_values", lambda *a, **k: pd.DataFrame())
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})


@pytest.fixture
def book(monkeypatch, tmp_path):
    """One account: a watchlist, two buys and a sale, in EUR."""
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n")
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    ledger.add_many([
        Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 2.0, note="t"),
        Transaction("2024-02-01", "AAPL", "buy", 5, 110.0, "EUR", 1.0, note="t"),
        Transaction("2024-03-01", "AAPL", "sell", 4, 130.0, "EUR", 1.5, note="t"),
    ], path=paths.db)
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    for fn in vars(loaders).values():
        if callable(fn) and hasattr(fn, "cache_clear"):
            fn.cache_clear()
    return paths


@pytest.fixture
def token(book) -> str:
    return store.ledger().issue(
        email=EMAIL, client_id="c1", client_name="Claude", client_kind="cimd",
        redirect_host="claude.ai",
    ).access


@pytest.fixture
def editor(book, monkeypatch) -> str:
    """A token whose holder ticked the edits box at consent."""
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    return store.ledger().issue(
        email=EMAIL, client_id="c1", client_name="Claude", client_kind="cimd",
        redirect_host="claude.ai", scopes=store.SCOPES,
    ).access


def rpc(client: TestClient, token: str, method: str, params: dict | None = None,
        **headers):
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 7, "method": method, "params": params or {}},
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL,
            **headers,
        },
    )


def call(client: TestClient, token: str, name: str, **arguments) -> dict:
    r = rpc(client, token, "tools/call", {"name": name, "arguments": arguments})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "error" not in body, body
    return body["result"]


def ok(result: dict) -> dict:
    assert not result.get("isError"), result["content"][0]["text"]
    return result["structuredContent"]


# ------------------------------------------------------------------ catalog


def listed(client: TestClient, token: str) -> dict[str, dict]:
    tools_ = rpc(client, token, "tools/list").json()["result"]["tools"]
    return {t["name"]: t for t in tools_}


def test_a_read_only_token_is_shown_only_the_reading_tools(site, token):
    shown = listed(site, token)
    assert set(shown) == {spec.name for spec in tools.TOOLS if not spec.write}
    for name, tool in shown.items():
        # One that spends the model allowance, or sends the person's words
        # to the operator, is not read-only (API-10): the host asks first.
        asks = name in {spec.name for spec in tools.TOOLS
                        if spec.spends or spec.sends}
        assert tool["annotations"]["readOnlyHint"] is not asks, name
        assert tool["annotations"]["destructiveHint"] is False
        assert tool["title"]
        assert tool["description"]


def test_a_token_allowed_to_edit_sees_every_tool_marked_for_what_it_does(
    site, editor
):
    shown = listed(site, editor)
    assert set(shown) == {spec.name for spec in tools.TOOLS}
    assert shown["delete_transactions"]["annotations"]["readOnlyHint"] is False
    assert shown["delete_transactions"]["annotations"]["destructiveHint"] is True
    assert shown["follow_ticker"]["annotations"]["destructiveHint"] is False
    assert shown["list_positions"]["annotations"]["readOnlyHint"] is True
    # Spends the person's model allowance: a host should ask (API-10).
    assert shown["check_thesis"]["annotations"]["readOnlyHint"] is False
    assert shown["check_thesis"]["annotations"]["openWorldHint"] is True
    # A split multiplies every share held before it.
    assert shown["apply_splits"]["annotations"]["destructiveHint"] is True


def test_nothing_that_wipes_imports_or_wanders_is_exposed(site, editor):
    """No wiping the book, no statement imports (a file, and far over the
    body limit), no global ticker map, no web, no account deletion."""
    names = set(listed(site, editor))
    for word in ("wipe", "clear", "commit_import", "preview_import", "code_map",
                 "venue", "web", "recall", "account"):
        assert not any(word in n for n in names), names


def test_a_read_only_token_calling_a_write_tool_is_refused(site, token, book):
    before = ledger.all_transactions(book.db)
    result = call(site, token, "delete_transactions", ids=[before[0].id],
                  plan_token="x")
    assert result["isError"] is True
    assert "can only read" in result_text(result)
    assert ledger.all_transactions(book.db) == before


# -------------------------------------------------------------- the book


def test_the_overview_puts_priced_holdings_first(site, token, monkeypatch):
    """An unpriced name ranks by nothing it is worth today, so it goes last."""
    table = pd.DataFrame(
        {
            "shares": [6.0, 5.0],
            "ccy": ["EUR", "EUR"],
            "cost": [600.0, 1000.0],
            "value": [900.0, float("nan")],
            "pnl": [300.0, float("nan")],
            "pnl_pct": [0.5, float("nan")],
        },
        index=pd.Index(["AAPL", "MSFT"], name="ticker"),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    data = ok(call(site, token, "portfolio_overview"))
    assert data["kind"] == "overview"
    assert data["summary"]["base"] == "EUR"
    assert data["summary"]["unpriced"] == 1
    assert [p["ticker"] for p in data["positions"]] == ["AAPL", "MSFT"]
    assert data["positions"][1]["value"] is None
    assert data["positions_total"] == 2
    # Each row says where its logo is, absolute on this site or None.
    assert all("logo" in p for p in data["positions"])


def test_text_and_structure_carry_the_same_figures(site, token):
    result = call(site, token, "list_positions")
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]


def test_transactions_page_newest_first(site, token):
    data = ok(call(site, token, "list_transactions", limit=2))
    dates = [row["date"] for row in data["transactions"]]
    assert dates == sorted(dates, reverse=True)
    assert len(dates) == 2


def test_the_tax_report_lists_the_sale(site, token):
    data = ok(call(site, token, "tax_report"))
    assert data["kind"] == "tax"
    assert [s["ticker"] for s in data["sales"]] == ["AAPL"]


def test_the_watchlist_is_the_accounts_own(site, token):
    data = ok(call(site, token, "get_watchlist"))
    assert "AAPL" in json.dumps(data)


# ----------------------------------------------------- the shared memory


def test_claude_reads_the_memory_the_assistant_keeps(site, token, book):
    """One AI, one memory: what the user told the app's assistant reaches
    Claude too, with the profile sentence the chat is given."""
    from stocks.chat import learnings

    learnings.add(book.learnings, "Nunca pasaré de un 10% en ASML",
                  kind="constraint", tickers=["ASML"])
    learnings.add(book.learnings, "Cada día dime cómo va el Nasdaq", kind="routine")
    book.prefs.write_text(json.dumps({
        "currency": "EUR",
        "investor_profile": {"risk": "conservative", "horizon": "1_3y", "set": True},
    }))
    data = ok(call(site, token, "investor_context"))
    assert data["kind"] == "context"
    assert data["memory_enabled"] is True
    assert [(m["kind"], m["text"]) for m in data["memories"]] == [
        ("constraint", "Nunca pasaré de un 10% en ASML"),
        ("routine", "Cada día dime cómo va el Nasdaq"),
    ]
    assert data["memories"][0]["tickers"] == ["ASML"]
    assert data["profile"]["set"] is True
    assert "a conservative" in data["profile"]["persona"]


def test_claude_reads_the_plan_the_book_is_held_to(site, token, book):
    book.prefs.write_text(json.dumps({
        "currency": "EUR",
        "investor_plan": {"set": True, "limits": {"max_position_pct": 10},
                          "contribution": {"amount": 500, "every": "monthly",
                                           "day": 5}},
    }))
    data = ok(call(site, token, "investor_context"))
    assert data["plan"]["set"] is True
    assert data["plan"]["limits"]["max_position_pct"] == 10
    assert data["plan"]["contribution"]["amount"] == 500
    # The sentence the chat is given says it too.
    assert "at most 10% in one position" in data["profile"]["persona"]


def test_memory_switched_off_is_no_memory_here_either(site, token, book):
    from stocks.chat import learnings

    learnings.add(book.learnings, "Prefiero dividendos crecientes")
    book.prefs.write_text(json.dumps({"currency": "EUR", "chat_memory": False}))
    data = ok(call(site, token, "investor_context"))
    assert data["memory_enabled"] is False
    assert data["memories"] == []
    assert "dividendos" not in result_text(call(site, token, "investor_context"))


def test_the_decision_journal_reads_what_the_app_proposed(site, token, book):
    from datetime import date

    from stocks.chat import journal

    journal.record(book.journal, [journal.Shown(
        source="review", subject="review:AMD", action="sell", ticker="AMD",
        reasons=("weak_quality",), snapshot={"weight": 0.15})], date(2026, 10, 1))
    data = ok(call(site, token, "decision_journal", ticker="AMD"))
    assert data["kind"] == "decisions" and data["total"] == 1
    [entry] = data["entries"]
    assert (entry["action"], entry["state"], entry["snapshot"]) == (
        "sell", "open", {"weight": 0.15})
    assert ok(call(site, token, "decision_journal", state="lapsed"))["total"] == 0


def test_the_server_tells_claude_to_read_the_memory_first():
    from stocks.connector import server

    assert "investor_context" in server.INSTRUCTIONS
    assert "investor_context" in {spec.name for spec in tools.TOOLS}


# --------------------------------------------------------------- frameworks


def test_claude_reads_the_frameworks_the_assistant_analyses_with(site, token):
    from stocks.chat import skills as chat_skills

    listed_ = ok(call(site, token, "list_skills"))["skills"]
    assert {s["id"] for s in listed_} == chat_skills.valid_ids()
    framework = ok(call(site, token, "read_skill", skill=" Earnings-Review "))
    expected = next(s for s in chat_skills.catalog() if s.id == "earnings-review")
    assert framework["framework"] == expected.body
    missing = call(site, token, "read_skill", skill="astrology")
    assert missing["isError"] is True
    assert "list_skills" in result_text(missing)


def test_every_pinnable_lens_is_a_prompt_that_carries_its_framework(site, token):
    from stocks.chat import skills as chat_skills

    prompts = rpc(site, token, "prompts/list").json()["result"]["prompts"]
    assert {p["name"] for p in prompts} == {s.id for s in chat_skills.pickable()}
    r = rpc(site, token, "prompts/get",
            {"name": "earnings-review", "arguments": {"subject": "NVDA"}})
    (message,) = r.json()["result"]["messages"]
    text = message["content"]["text"]
    assert "NVDA" in text and "investor_context" in text
    expected = next(s for s in chat_skills.catalog() if s.id == "earnings-review")
    assert expected.body in text


@pytest.mark.parametrize("info, skill", [
    ({"quoteType": "ETF", "sector": "Technology"}, "etfs"),
    ({"quoteType": "CRYPTOCURRENCY"}, "crypto"),
    ({"quoteType": "EQUITY", "sector": "Technology",
      "industry": "Semiconductors"}, "semiconductors"),
    ({"quoteType": "EQUITY", "sector": "Utilities", "industry": "?"}, "utilities"),
    ({}, ""),
])
def test_a_ticker_names_the_framework_the_chat_would_read_it_through(
    monkeypatch, info, skill
):
    from types import SimpleNamespace


    patch_loaders(monkeypatch, "fundamentals", lambda code: SimpleNamespace(info=info))
    assert tools._skill_for("X") == skill


def test_the_server_tells_claude_to_read_the_frameworks():
    from stocks.connector import server

    assert "read_skill" in server.INSTRUCTIONS
    assert "`skill`" in server.INSTRUCTIONS


def result_text(result: dict) -> str:
    return result["content"][0]["text"]


@pytest.mark.parametrize("name, arguments", [
    ("portfolio_performance", {"window": "1y"}),
    ("income_report", {}),
    ("risk_metrics", {}),
])
def test_the_analytic_tools_answer_offline(site, token, name, arguments):
    result = call(site, token, name, **arguments)
    assert not result.get("isError"), result["content"][0]["text"]


def test_money_can_be_asked_for_in_another_currency(site, token, monkeypatch):
    from stocks.api.routes import portfolio

    seen: list[str | None] = []
    real = portfolio.positions

    def spy(paths, base=None):
        seen.append(base)
        return real(paths, "EUR")

    monkeypatch.setattr(portfolio, "positions", spy)
    ok(call(site, token, "list_positions", base="USD"))
    assert seen == ["USD"]


# ------------------------------------------------------------ the market


def test_quotes_are_deduplicated_and_upper_cased(site, token, monkeypatch):
    from stocks.api.routes import market
    from stocks.schemas import Quotes

    asked: list[str] = []

    def quotes(tickers: str):
        asked.append(tickers)
        return Quotes(quotes=[])

    monkeypatch.setattr(market, "quotes", quotes)
    ok(call(site, token, "get_quotes", tickers=["aapl", "AAPL ", "msft"]))
    assert asked == ["AAPL,MSFT"]


@pytest.mark.parametrize("tool, arguments, module, handler, expected", [
    ("ticker_details", {"ticker": "aapl", "base": "USD"},
     "ticker", "quote", ("AAPL", "USD")),
    ("ticker_trend", {"ticker": "san.mc"}, "ticker", "trend", ("SAN.MC",)),
    ("search_tickers", {"query": " apple ", "limit": 5},
     "search", "find", ("<paths>", "apple", 5)),
    ("upcoming_earnings", {}, "earnings", "earnings", ("<paths>",)),
])
def test_the_market_tools_ask_their_route_the_right_question(
    site, token, book, monkeypatch, tool, arguments, module, handler, expected
):
    """What each tool hands the route it wraps; the 4xx detail comes back."""
    from importlib import import_module

    from starlette.exceptions import HTTPException

    seen: list[tuple] = []

    def spy(*args):
        seen.append(tuple("<paths>" if a == book else a for a in args))
        raise HTTPException(404, "no such thing")

    monkeypatch.setattr(import_module(f"stocks.api.routes.{module}"), handler, spy)
    result = call(site, token, tool, **arguments)
    assert seen == [expected]
    assert result["isError"] is True
    assert result["content"][0]["text"] == "no such thing"


@pytest.mark.parametrize("bad", ["../etc", "A B", "<script>", "X" * 40])
def test_a_ticker_that_is_not_a_symbol_is_refused_in_words(site, token, bad):
    result = call(site, token, "ticker_details", ticker=bad)
    assert result["isError"] is True
    assert "ticker" in result["content"][0]["text"].lower()


# ----------------------------------------------------------------- failure


def test_an_internal_failure_is_a_sentence_and_a_place(site, token, monkeypatch, caplog):
    from stocks.api.routes import portfolio

    def boom(*a, **k):
        raise RuntimeError("holder@example.com owns 11 AAPL")

    monkeypatch.setattr(portfolio, "positions", boom)
    result = call(site, token, "list_positions")
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert "AAPL" not in text and "Traceback" not in text
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "mcp.tool_failed" in logged
    assert "holder@example.com" not in logged
    assert "owns 11" not in logged


def test_a_throttled_feed_says_so(site, token, monkeypatch):
    from yfinance.exceptions import YFRateLimitError

    from stocks.api.routes import market

    def throttled(tickers: str):
        raise YFRateLimitError()

    monkeypatch.setattr(market, "quotes", throttled)
    result = call(site, token, "get_quotes", tickers=["AAPL"])
    assert result["isError"] is True
    assert "rate limiting" in result["content"][0]["text"]


def test_a_burst_hits_the_accounts_own_wall(site, token, monkeypatch):
    monkeypatch.setattr(tools, "TOOL_MAX", 3)
    for _ in range(3):
        ok(call(site, token, "get_watchlist"))
    result = call(site, token, "get_watchlist")
    assert result["isError"] is True
    assert "try again" in result["content"][0]["text"]


def test_a_token_whose_account_is_gone_reads_nothing(site, monkeypatch, tmp_path):
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    users = tmp_path / "nobody"
    real = accounts.paths_for
    monkeypatch.setattr(
        accounts, "paths_for",
        lambda email, owner=None, users_dir=users: real(email, owner, users_dir=users),
    )
    ghost = store.ledger().issue(
        email="ghost@example.com", client_id="c1", client_name="Claude",
        client_kind="cimd", redirect_host="claude.ai",
    ).access
    result = call(site, ghost, "get_watchlist")
    assert result["isError"] is True
    assert not (users / accounts.slug("ghost@example.com")).exists()


# ----------------------------------------------------------- size and shape


def test_a_long_answer_is_cut_to_fit_and_says_so():
    rows = [{"ticker": f"T{i}", "note": "x" * 200} for i in range(500)]
    data, text = tools._fit({"kind": "positions", "positions": rows})
    assert len(text) <= tools.TEXT_LIMIT
    assert data["truncated"] is True
    assert json.loads(text) == data
    # What went is named, so a cut list is not read as the whole of it.
    kept = {row["ticker"] for row in data["positions"]}
    assert data["omitted"]["rows"] == 500 - len(kept)
    # Named from the first row cut, up to the cap.
    first = len(kept)
    assert data["omitted"]["tickers"] == [
        f"T{i}" for i in range(first, min(500, first + tools._OMITTED_NAMES))]


def test_a_cut_page_says_where_the_next_one_starts():
    # A paged list cut to fit names the offset to ask from, so the rows that
    # went are reachable, not only counted (API-09).
    def rows():
        return [{"ticker": f"T{i}", "note": "x" * 200} for i in range(200)]

    data, _ = tools._fit({"kind": "transactions", "total": 900,
                          "transactions": rows()}, ("transactions", 400))
    assert data["omitted"]["next_offset"] == 400 + len(data["transactions"])
    # Uncut, or another list cut: no offset to follow.
    small, _ = tools._fit({"transactions": rows()[:3]}, ("transactions", 0))
    assert "omitted" not in small
    other, _ = tools._fit({"transactions": rows()[:3], "positions": rows()},
                          ("transactions", 0))
    assert "next_offset" not in other["omitted"]


def test_floats_lose_noise_not_meaning():
    assert tools._compact({"v": 0.1 + 0.2, "n": [1 / 3]}) == {
        "v": 0.3, "n": [0.33333333]}


def test_a_long_history_keeps_its_last_point():
    points = list(range(1000))
    thinned = tools._thin(points, 160)
    assert len(thinned) == 160
    assert thinned[0] == 0 and thinned[-1] == 999


# --------------------------------------------------------------- the view


def test_the_view_is_served_as_an_mcp_app(site, token):
    from stocks.connector import views

    r = rpc(site, token, "resources/read", {"uri": views.URI})
    (content,) = r.json()["result"]["contents"]
    assert content["mimeType"] == "text/html;profile=mcp-app"
    assert '"origin":"https://testserver"' in content["text"]
    assert views.CONFIG_MARK not in content["text"]
    # Logos come from the mirror on this site, the one origin it may load.
    assert content["_meta"]["ui"]["csp"]["resourceDomains"] == [ORIGIN]
    tools_ = rpc(site, token, "tools/list").json()["result"]["tools"]
    listed = {t["name"]: t for t in tools_}
    assert listed["portfolio_overview"]["_meta"]["ui"]["resourceUri"] == views.URI


# ----------------------------------------------------------- editing the book


def ids(book) -> list[int]:
    return [t.id for t in ledger.all_transactions(book.db)]


def test_an_edit_previews_then_applies_under_its_token_and_undoes(
    site, editor, book
):
    before = ledger.all_transactions(book.db)
    sale = before[-1].id
    plan = ok(call(site, editor, "delete_transactions", ids=[sale]))
    assert plan["kind"] == "edit_plan" and plan["applied"] is False
    assert plan["ok"] and plan["plan_token"]
    assert [c["kind"] for c in plan["changes"]] == ["deleted"]
    assert ledger.all_transactions(book.db) == before

    done = ok(call(site, editor, "delete_transactions", ids=[sale],
                   plan_token=plan["plan_token"]))
    assert done["applied"] is True and done["source"] == "mcp"
    assert sale not in ids(book)

    history = ok(call(site, editor, "change_history"))
    assert [c["id"] for c in history["changes"]] == [done["id"]]

    preview = ok(call(site, editor, "undo_change"))
    assert preview["applied"] is False and preview["id"] == done["id"]
    assert sale not in ids(book)
    # One spelling for every two-call write (API-10): a token, not a bool.
    forged = call(site, editor, "undo_change", change_id=done["id"], plan_token="x")
    assert forged["isError"] is True and sale not in ids(book)
    ok(call(site, editor, "undo_change", change_id=done["id"],
            plan_token=preview["plan_token"]))
    assert ledger.all_transactions(book.db) == before
    again = call(site, editor, "undo_change", change_id=done["id"],
                 plan_token=preview["plan_token"])
    assert again["isError"] is True


def test_a_token_from_another_plan_applies_nothing(site, editor, book):
    first, second, sale = ids(book)
    plan = ok(call(site, editor, "delete_transactions", ids=[sale]))
    result = call(site, editor, "delete_transactions", ids=[second],
                  plan_token=plan["plan_token"])
    assert result["isError"] is True
    assert "Preview it again" in result_text(result)
    assert ids(book) == [first, second, sale]


def test_a_book_that_moved_since_the_preview_applies_nothing(site, editor, book):
    sale = ids(book)[-1]
    plan = ok(call(site, editor, "delete_transactions", ids=[sale]))
    ledger.add(Transaction("2024-04-01", "MSFT", "buy", 1, 300.0, "EUR"), book.db)
    result = call(site, editor, "delete_transactions", ids=[sale],
                  plan_token=plan["plan_token"])
    assert result["isError"] is True
    assert sale in ids(book)


def test_an_edit_that_breaks_the_book_says_why_and_cannot_apply(site, editor, book):
    plan = ok(call(site, editor, "delete_transactions", ids=ids(book)[:2]))
    assert plan["ok"] is False and "exceeds held" in plan["problems"][0]
    assert "cannot be applied" in plan["next"]


def test_a_new_broker_replaces_only_the_notes_first_word(site, editor, book):
    first = ids(book)[0]
    plan = ok(call(site, editor, "edit_transaction", id=first, broker="IBKR",
                   price=101.0))
    (change,) = plan["changes"]
    assert change["after"]["note"] == "ibkr"
    assert change["after"]["price"] == 101.0


def test_a_new_broker_keeps_a_fund_switch_mark():
    from stocks.connector.tools import _with_broker

    assert _with_broker("#traspaso:9", "IBKR") == "ibkr #traspaso:9"
    assert _with_broker("degiro #traspaso:9", "IBKR") == "ibkr #traspaso:9"
    assert _with_broker("", "IBKR") == "ibkr"


def test_a_fund_switch_is_marked_on_both_rows_by_id(site, editor, book, monkeypatch):
    from stocks.portfolio import traspasos

    monkeypatch.setattr(traspasos, "kind", lambda t, fetch=False: t.startswith("0P"))
    ledger.add_many([
        Transaction("2024-01-02", "0PCOBAS.F", "buy", 100, 10.0, "EUR", note="myinv"),
        Transaction("2024-06-03", "0PCOBAS.F", "sell", 100, 12.0, "EUR", note="myinv"),
        Transaction("2024-06-06", "0PMAGAL.F", "buy", 40, 30.0, "EUR", note="myinv"),
    ], path=book.db)
    sale, buy = ids(book)[-2:]
    plan = ok(call(site, editor, "record_fund_switch", sale_id=sale, buy_ids=[buy]))
    assert plan["ok"], plan
    ok(call(site, editor, "record_fund_switch", sale_id=sale, buy_ids=[buy],
            plan_token=plan["plan_token"]))
    notes = {t.id: t.note for t in ledger.all_transactions(book.db)}
    assert notes[sale] == notes[buy] == "myinv #traspaso:1"
    wrong = call(site, editor, "record_fund_switch", sale_id=buy, buy_ids=[sale])
    assert wrong["isError"] and "not a sale" in wrong["content"][0]["text"]


def test_rows_added_by_hand_carry_their_broker(site, editor, book):
    row = {"date": "2024-05-02", "ticker": "msft", "action": "buy", "quantity": 2,
           "price": 300.0, "currency": "EUR", "broker": "Revolut", "note": "app"}
    plan = ok(call(site, editor, "add_transactions", rows=[row]))
    ok(call(site, editor, "add_transactions", rows=[row],
            plan_token=plan["plan_token"]))
    added = ledger.all_transactions(book.db)[-1]
    assert (added.ticker, added.note) == ("MSFT", "revolut app")


def _book_rows():
    return [
        {"date": "2024-05-02", "ticker": "MSFT", "action": "buy", "quantity": 2,
         "price": 300.0, "currency": "EUR"},
        {"date": "2024-06-03", "ticker": "AAPL", "action": "buy", "quantity": 1,
         "price": 180.0, "currency": "EUR"},
    ]


def test_import_book_previews_then_writes_one_undoable_batch(site, editor, book):
    before = len(ledger.all_transactions(book.db))
    rows = _book_rows()
    plan = ok(call(site, editor, "import_book", rows=rows, broker="Revolut"))
    assert plan["applied"] is False and plan["importable"] == 2
    assert len(ledger.all_transactions(book.db)) == before  # preview writes nothing
    done = ok(call(site, editor, "import_book", rows=rows, broker="Revolut",
                   plan_token=plan["plan_token"]))
    assert done["applied"] is True and done["imported"] == 2
    assert len(ledger.all_transactions(book.db)) == before + 2
    assert ledger.all_transactions(book.db)[-1].note.startswith("revolut")
    undo = ok(call(site, editor, "undo_last_import"))
    assert undo["applied"] is False and undo["still_here"] == 2
    assert len(ledger.all_transactions(book.db)) == before + 2
    stale = call(site, editor, "undo_last_import", plan_token="x")
    assert stale["isError"] is True
    undone = ok(call(site, editor, "undo_last_import", plan_token=undo["plan_token"]))
    assert undone["applied"] is True
    assert len(ledger.all_transactions(book.db)) == before


def test_an_import_undo_previewed_before_the_batch_changed_is_refused(
        site, editor, book):
    plan = ok(call(site, editor, "import_book", rows=_book_rows(), broker="revolut"))
    ok(call(site, editor, "import_book", rows=_book_rows(), broker="revolut",
            plan_token=plan["plan_token"]))
    undo = ok(call(site, editor, "undo_last_import"))
    gone = undo["transactions"][0]["id"]
    drop = ok(call(site, editor, "delete_transactions", ids=[gone]))
    ok(call(site, editor, "delete_transactions", ids=[gone],
            plan_token=drop["plan_token"]))
    stale = call(site, editor, "undo_last_import", plan_token=undo["plan_token"])
    assert stale["isError"] is True
    assert len(ok(call(site, editor, "undo_last_import"))["transactions"]) == 1


def test_import_book_leaves_out_what_the_book_already_holds(site, editor, book):
    rows = _book_rows()
    plan = ok(call(site, editor, "import_book", rows=rows, broker="revolut"))
    ok(call(site, editor, "import_book", rows=rows, broker="revolut",
            plan_token=plan["plan_token"]))
    again = ok(call(site, editor, "import_book", rows=rows, broker="revolut"))
    assert again["importable"] == 0 and again["already_in_book"] == 2


def test_import_book_refuses_a_token_for_other_rows(site, editor, book):
    plan = ok(call(site, editor, "import_book", rows=_book_rows(), broker="revolut"))
    other = _book_rows()[:1]
    result = call(site, editor, "import_book", rows=other, broker="revolut",
                  plan_token=plan["plan_token"])
    assert result["isError"] is True


def test_a_book_started_from_the_connector_is_a_first_book(site, editor, book):
    """A first row added from Claude or ChatGPT makes a newcomer of the
    account like an import does; one more row in a book that exists does not."""
    from stocks.web import onboarding

    row = {"date": "2024-05-02", "ticker": "msft", "action": "buy", "quantity": 2,
           "price": 300.0, "currency": "EUR", "broker": "Revolut", "note": "app"}

    def add():
        plan = ok(call(site, editor, "add_transactions", rows=[row]))
        ok(call(site, editor, "add_transactions", rows=[row],
                plan_token=plan["plan_token"]))

    add()
    assert onboarding.PREF_OFFER not in json.loads(book.prefs.read_text())
    ledger.clear(book.db)
    add()
    stored = json.loads(book.prefs.read_text())
    assert stored[onboarding.PREF_OFFER] is True
    assert stored[onboarding.PREF_TIPS] == list(onboarding.TIPS)


GRIFOLS = [
    Transaction("2024-03-01", "ES0171996087", "buy", 100, 8.0, "EUR", 2.0,
                "degiro GRIFOLS"),
    Transaction("2026-08-06", "ES0171996087", "sell", 100, 12.0, "EUR", 0.0,
                "degiro GRIFOLS"),
    Transaction("2026-08-20", "GRF.MC", "buy", 100, 8.02, "EUR", 0.0, "ibkr"),
]


def test_the_grifols_move_is_found_and_its_fix_applied_in_two_calls(
    site, editor, book, monkeypatch
):
    """The case behind all this: one broker's sale under the ISIN, the
    other's buy under the symbol, read as a 398 EUR gain that never was."""
    ledger.add_many(GRIFOLS, book.db)
    patch_loaders(monkeypatch, "display_symbol", {"ES0171996087": "GRF.MC"}.get)
    [finding] = ok(call(site, editor, "check_book"))["findings"]
    assert finding["kind"] == "transfer"
    plan = ok(call(site, editor, "apply_fix", key=finding["key"]))
    assert plan["ok"]
    (gain,) = [e for e in plan["effects"] if e["realized_before"]]
    assert gain["realized_after"] == {}
    ok(call(site, editor, "apply_fix", key=finding["key"],
            plan_token=plan["plan_token"]))
    assert ok(call(site, editor, "check_book"))["findings"] == []
    stale = call(site, editor, "apply_fix", key=finding["key"])
    assert "check_book again" in result_text(stale)


def test_sales_an_import_left_out_are_a_finding_applied_like_any_other(
    site, editor, book
):
    """A sale refused for want of shares, kept by the import, comes back once
    a split covers it — and the connector applies it in the same two calls."""
    from stocks.portfolio import held, validate

    sale = Transaction("2024-04-01", "AAPL", "sell", 30, 40.0, "EUR", 0.0,
                       "t")
    held.keep([validate.Checked(tx=sale, issues=[
        validate.Issue("error", "quantity", held.OVERSELL)])], "t", book.db)
    assert ok(call(site, editor, "check_book"))["findings"] == []
    ledger.add_many([Transaction("2024-03-15", "AAPL", "split", 4, 0.0, "EUR",
                                 0.0, "split")], book.db)
    [finding] = ok(call(site, editor, "check_book"))["findings"]
    assert finding["kind"] == "held_sales"
    plan = ok(call(site, editor, "apply_fix", key=finding["key"]))
    assert plan["ok"]
    ok(call(site, editor, "apply_fix", key=finding["key"],
            plan_token=plan["plan_token"]))
    assert ledger.all_transactions(book.db)[-1].quantity == 30
    assert ok(call(site, editor, "check_book"))["findings"] == []
    stale = call(site, editor, "apply_fix", key=finding["key"])
    assert "check_book again" in result_text(stale)


def test_a_rename_by_label_touches_only_that_label_at_that_broker(
    site, editor, book
):
    ledger.add_many(GRIFOLS, book.db)
    plan = ok(call(site, editor, "rename_security", label="es0171996087",
                   broker="degiro", to="grf.mc"))
    assert {c["after"]["ticker"] for c in plan["changes"]} == {"GRF.MC"}
    assert len(plan["changes"]) == 2


@pytest.mark.parametrize("tool, arguments, text", [
    ("rename_security", {"to": "X"}, "a label or ids"),
    ("rename_security", {"to": "X", "label": "NOPE"}, "No transactions"),
    ("edit_transaction", {"id": 1}, "at least one field"),
    ("edit_transaction", {"id": 999, "broker": "ibkr"}, "no transaction 999"),
])
def test_an_edit_that_names_nothing_is_refused_in_words(
    site, editor, tool, arguments, text
):
    result = call(site, editor, tool, **arguments)
    assert result["isError"] is True
    assert text in result_text(result)


def test_the_ledger_narrows_to_the_rows_named(site, token, book):
    ledger.add_many(GRIFOLS, book.db)
    data = ok(call(site, token, "list_transactions", broker="DeGiro", action="sell"))
    assert [(t["ticker"], t["action"]) for t in data["transactions"]] == [
        ("ES0171996087", "sell")]
    assert all(t["id"] for t in data["transactions"])


# ------------------------------------------------- watchlist, memory, settings


def test_follow_alert_and_unfollow(site, editor, book):
    ok(call(site, editor, "follow_ticker", ticker="msft", favorite=True,
            tags=["cloud"]))
    rule = {"type": "below", "price": 300.0}
    ok(call(site, editor, "set_alerts", ticker="MSFT", alerts=[rule]))
    alerts = ok(call(site, editor, "get_alerts", ticker="MSFT"))["alerts"]
    assert [(a["type"], a["price"]) for a in alerts] == [("below", 300.0)]
    # Replaced or removed, what was there comes back, to restore (API-10).
    swapped = ok(call(site, editor, "set_alerts", ticker="MSFT", alerts=[]))
    assert [(a["type"], a["price"]) for a in swapped["replaced"]] == [("below", 300.0)]
    ok(call(site, editor, "set_alerts", ticker="MSFT", alerts=[rule]))
    dropped = ok(call(site, editor, "unfollow_ticker", ticker="MSFT"))
    assert dropped["removed"]["favorite"] is True
    assert dropped["removed"]["tags"] == ["cloud"]
    assert [a["price"] for a in dropped["removed"]["alerts"]] == [300.0]
    gone = call(site, editor, "unfollow_ticker", ticker="MSFT")
    assert gone["isError"] is True and "not on this watchlist" in result_text(gone)


def test_remember_and_forget_by_the_id_investor_context_gives(site, editor):
    saved = ok(call(site, editor, "remember", text="Cada día dime cómo va el Nasdaq",
                    kind="routine"))
    memories = ok(call(site, editor, "investor_context"))["memories"]
    assert [(m["id"], m["kind"]) for m in memories] == [(saved["id"], "routine")]
    forgot = ok(call(site, editor, "forget", memory_id=saved["id"]))
    assert forgot["text"] == "Cada día dime cómo va el Nasdaq"
    assert ok(call(site, editor, "investor_context"))["memories"] == []
    again = call(site, editor, "forget", memory_id=saved["id"])
    assert again["isError"] is True


def test_preferences_change_only_what_is_named_and_refuse_nonsense(site, editor):
    ok(call(site, editor, "set_preferences", currency="usd"))
    prefs = ok(call(site, editor, "get_preferences"))
    # Name and birth date never reach the reader's model.
    assert not {"display_name", "birth_date"} & set(prefs)
    assert prefs["currency"] == "USD"
    bad = call(site, editor, "set_preferences", currency="XXX")
    assert bad["isError"] is True and "currency must be one of" in result_text(bad)
    empty = call(site, editor, "set_preferences")
    assert empty["isError"] is True


def test_the_theme_is_a_preference_the_connector_reads_and_sets(site, editor):
    assert ok(call(site, editor, "get_preferences"))["theme"] is None
    ok(call(site, editor, "set_preferences", theme="light"))
    prefs = ok(call(site, editor, "get_preferences"))
    assert prefs["theme"] == "light" and prefs["currency"]
    assert call(site, editor, "set_preferences", theme="blue")["isError"] is True


def test_a_plan_is_written_whole_and_read_back_in_investor_context(site, editor):
    ok(call(site, editor, "set_plan",
            targets={"stocks": 50, "equity_funds": 30, "bonds": 10, "cash": 10},
            max_position_pct=12, contribution_amount=400, reserve_min_pct=5,
            reserve_max_pct=15))
    plan = ok(call(site, editor, "investor_context"))["plan"]
    assert plan["mix"]["targets"]["stocks"] == 50
    assert plan["limits"]["max_position_pct"] == 12
    assert plan["contribution"]["amount"] == 400
    second = ok(call(site, editor, "set_plan", max_position_pct=8))
    assert second["replaced"]["limits"]["max_position_pct"] == 12
    assert second["replaced"]["mix"]["targets"]["stocks"] == 50
    bad = call(site, editor, "set_plan", targets={"stocks": 80, "crypto": 30})
    assert bad["isError"] is True and "add up to 100" in result_text(bad)
    empty = call(site, editor, "set_plan")
    assert empty["isError"] is True


def test_a_plan_needs_the_write_scope(site, token):
    refused = call(site, token, "set_plan", targets={"stocks": 100})
    assert refused["isError"] is True and "can only read" in result_text(refused)


def test_a_sale_is_simulated_by_the_tax_engine(site, token, monkeypatch):
    from stocks.chat import whatif

    seen: list[dict] = []

    def simulate(**kw):
        seen.append(kw)

    monkeypatch.setattr(whatif, "simulate", simulate)
    result = call(site, token, "simulate_sale", ticker="aapl", shares=3, price=150,
                  currency="eur")
    assert result["isError"] is True and "No holding of AAPL" in result_text(result)
    assert seen[0]["ticker"] == "AAPL" and seen[0]["shares"] == 3
    assert seen[0]["price"] == (150, "EUR")


# ------------------------------------------------- research the chat already had


def test_the_apps_own_documentation_answers_how_it_works(site, token):
    found = ok(call(site, token, "app_help", query="Modelo 720"))
    assert found["passages"], found
    first = found["passages"][0]
    listing = ok(call(site, token, "app_help", doc=first["doc"]))
    assert first["section"] in listing["sections"]
    whole = ok(call(site, token, "app_help", doc=first["doc"],
                    section=first["section"]))
    assert whole["passages"][0]["doc"] == first["doc"]
    for args, text in [({}, "Ask with query"), ({"doc": "nonsense"}, "No document"),
                       ({"doc": first["doc"], "section": "nonsense"}, "No section")]:
        bad = call(site, token, "app_help", **args)
        assert bad["isError"] is True and text in result_text(bad)


def test_exit_rules_are_written_to_the_journal_and_retired_by_id(site, editor, book):
    rules = [{"rule": "below", "level": 90.0},
             {"rule": "revenue_growth_below", "level": 0, "quarters": 2},
             {"rule": "ceo_change"}]
    saved = ok(call(site, editor, "set_kill_criteria", ticker="aapl", rules=rules,
                    thesis="Services keep growing"))
    assert [e["ticker"] for e in saved["written"]] == ["AAPL"] * 3
    journal = ok(call(site, editor, "decision_journal"))["entries"]
    assert {e["id"] for e in saved["written"]} <= {e["id"] for e in journal}
    gone = ok(call(site, editor, "retire_kill_criterion",
                   criterion_id=saved["written"][0]["id"]))
    assert gone["state"] != "open"
    again = call(site, editor, "retire_kill_criterion",
                 criterion_id=saved["written"][0]["id"])
    assert again["isError"] is True and "No live rule" in result_text(again)


def test_buy_rules_are_written_apart_and_follow_the_name(site, editor, book):
    saved = ok(call(site, editor, "set_entry_criteria", ticker="nvda",
                    rules=[{"rule": "buy_below", "level": 120.0},
                           {"rule": "buy_pe_fwd_below", "level": 30}]))
    assert [e["side"] for e in saved["written"]] == ["buy", "buy"]
    assert "NVDA" in book.watchlist.read_text()
    status = ok(call(site, editor, "entry_criteria_status"))
    assert [n["ticker"] for n in status["names"]] == ["NVDA"]
    assert status["checklist"]["set"] is False
    exits = ok(call(site, editor, "kill_criteria_status"))
    assert exits["holdings"] == []


def test_the_entry_checklist_is_written_whole(site, editor, token, book):
    saved = ok(call(site, editor, "set_entry_checklist",
                    rules=[{"rule": "pe_fwd_max", "level": 30}],
                    note="No pre-revenue biotech"))
    assert saved["set"] is True and saved["rules"][0]["rule"] == "pe_fwd_max"
    context = ok(call(site, editor, "investor_context"))
    assert context["entry_criteria"]["note"] == "No pre-revenue biotech"
    bad = call(site, editor, "set_entry_checklist",
               rules=[{"rule": "pe_fwd_max", "level": -3}])
    assert bad["isError"] is True
    refused = call(site, token, "set_entry_checklist", rules=[])
    assert refused["isError"] is True and "can only read" in result_text(refused)


def test_exit_rules_with_no_usable_level_write_nothing(site, editor, book):
    bad = call(site, editor, "set_kill_criteria", ticker="AAPL",
               rules=[{"rule": "drawdown_cost", "level": 150}])
    assert bad["isError"] is True and "No rule was usable" in result_text(bad)


def test_a_read_only_token_sets_no_exit_rules(site, token, book):
    result = call(site, token, "set_kill_criteria", ticker="AAPL",
                  rules=[{"rule": "below", "level": 90.0}])
    assert result["isError"] is True and "can only read" in result_text(result)
    assert not book.journal.exists() or "AAPL" not in book.journal.read_text()


@pytest.mark.parametrize("arguments, handler, expected", [
    ({"section": "dcf"}, "dcf", ("AAPL",)),
    ({"section": "insiders"}, "insiders", ("AAPL",)),
    ({"section": "fund"}, "fund", ("AAPL",)),
    ({"section": "compare", "span": "6m", "against": ["spy", "qqq"], "base": "USD"},
     "compare", ("AAPL", "<paths>", "6m", "SPY,QQQ", "USD")),
    ({"section": "compare"}, "compare", ("AAPL", "<paths>", "1y", None, None)),
])
def test_ticker_research_asks_the_section_its_route(
    site, token, book, monkeypatch, arguments, handler, expected
):
    from starlette.exceptions import HTTPException

    from stocks.api.routes import ticker as routes

    seen: list[tuple] = []

    def spy(*args):
        seen.append(tuple("<paths>" if a == book else a for a in args))
        raise HTTPException(404, "no such thing")

    monkeypatch.setattr(routes, handler, spy)
    result = call(site, token, "ticker_research", ticker="aapl", **arguments)
    assert seen == [expected]
    assert result_text(result) == "no such thing"


def test_peers_come_with_their_side_by_side_table(site, token, monkeypatch):
    from stocks.api.routes import comparables
    from stocks.api.routes import ticker as routes
    from stocks.schemas import Comparables, Peer, Peers

    asked: list[str] = []

    def table(tickers: str) -> Comparables:
        asked.append(tickers)
        return Comparables(tickers=tickers.split(","), labels=["P/E"])

    monkeypatch.setattr(routes, "peers", lambda code: Peers(
        ticker=code, related=[Peer(ticker=f"P{i}") for i in range(9)]))
    monkeypatch.setattr(comparables, "comparables", table)
    data = ok(call(site, token, "ticker_research", ticker="msft", section="peers"))
    rivals = [f"P{i}" for i in range(tools.PEERS_COMPARED - 1)]
    assert asked == [",".join(["MSFT", *rivals])]
    assert len(data["related"]) == 9 and data["table"]["labels"] == ["P/E"]


def test_a_long_pe_history_is_thinned_to_its_bands_and_a_path(site, token, monkeypatch):
    from stocks.api.routes import ticker as routes
    from stocks.schemas import Valuation

    days = [f"2020-01-{i:04d}" for i in range(1000)]
    monkeypatch.setattr(routes, "valuation", lambda code: Valuation(
        ticker=code, current=20.0, dates=days, pe=[float(i) for i in range(1000)]))
    data = ok(call(site, token, "ticker_research", ticker="AAPL", section="valuation"))
    assert "dates" not in data and "pe" not in data
    assert len(data["path"]) == tools.HISTORY_POINTS
    assert data["path"][-1] == {"date": days[-1], "pe": 999.0}


@pytest.mark.parametrize("section", ["attribution", "monthly", "projection"])
def test_the_breakdowns_answer_offline(site, token, section):
    data = ok(call(site, token, "portfolio_breakdown", section=section))
    assert data["kind"] == section


def test_a_projection_reads_a_point_a_year(site, token):
    data = ok(call(site, token, "portfolio_breakdown", section="projection", years=3))
    assert "p50" not in data
    assert [p["date"] for p in data["path"]] == sorted(p["date"] for p in data["path"])
    assert len(data["path"]) <= 3 + 2


def test_a_window_a_breakdown_does_not_take_says_so(site, token):
    bad = call(site, token, "portfolio_breakdown", section="monthly", window="6mo")
    assert bad["isError"] is True and "window must be one of" in result_text(bad)


def test_the_book_against_the_index_is_cut_to_its_end_and_a_path():
    from stocks.schemas import RiskCurves

    n = 500
    curves = RiskCurves(
        dates=[f"d{i:03d}" for i in range(n)], invested=[1.0] * n,
        portfolio=[i / 100 for i in range(n)], basket=[0.0] * n,
        benchmarks={"SPY": [*([0.5] * (n - 1)), None]},
    )
    out = tools._versus(curves)
    assert out["end"] == {"date": "d499", "portfolio": 4.99, "basket": 0.0, "SPY": 0.5}
    assert len(out["path"]) == tools.VERSUS_POINTS
    assert out["path"][-1]["date"] == "d499"


def test_harvest_and_rebalance_run_the_chats_engines(site, token, monkeypatch):
    from stocks.chat import rebalance
    from stocks.chat.rebalance import Reweigh

    patch_engine(monkeypatch, "enriched_frame", lambda db, base="EUR": pd.DataFrame())
    none = call(site, token, "harvest_losses")
    assert none["isError"] is True and "No open positions" in result_text(none)

    asked: list[tuple] = []

    def build(book, tbl, ticker, target):
        asked.append((ticker, target))
        return Reweigh("AAPL", 11, 1500.0, 3000.0, 25.0, -5.0, -682.0, 120.0,
                       10.0, 40.0, "EUR", "es", "2026")

    monkeypatch.setattr(rebalance, "build", build)
    moved = ok(call(site, token, "rebalance_position", ticker="aapl", target_pct=25))
    assert asked == [("AAPL", 25)]
    assert moved["shares"] == -5.0 and moved["extra_tax"] == 30.0
    assert moved["weight"] == 50.0


# ----------------------------------------------------- exit rules from outside

NEWS = [
    {"source": "8-K (Results)", "day": "2026-10-30",
     "text": "Item 2.02. Apple reported revenue of $102 billion, up 8%."},
    {"source": "Reuters", "day": "2026-11-02",
     "text": "Apple faces EU antitrust probe over App Store fees"},
    {"source": "Barron's", "day": "2026-11-03", "text": "Apple stock jumps 2%"},
]


def test_news_is_what_the_rules_read_newest_first(site, token, monkeypatch):
    from stocks.views import briefing

    asked = []
    monkeypatch.setattr(briefing, "thesis_passages",
                        lambda t, since: asked.append((t, since)) or NEWS)
    data = ok(call(site, token, "ticker_news", ticker="aapl", since="2026-10-25"))
    assert asked[0][0] == "AAPL" and data["total"] == 3
    assert [i["day"] for i in data["items"]] == ["2026-11-03", "2026-11-02", "2026-10-30"]
    assert data["items"][2]["filing"] is True
    bad = call(site, token, "ticker_news", ticker="AAPL", since="last week")
    assert bad["isError"] is True and "ISO date" in result_text(bad)


def test_news_keeps_more_of_a_filing_when_asked(site, token, monkeypatch):
    from stocks.views import briefing

    body = "Revenue was $1 billion. " + "GAAP EPS was $0.75 per diluted share. " * 40
    rows = [{"source": "8-K (results)", "day": "2026-12-01", "text": body,
             "url": "https://sec.example/8k"}]
    monkeypatch.setattr(briefing, "thesis_passages", lambda t, since: rows)
    short = ok(call(site, token, "ticker_news", ticker="MRVL"))["items"][0]
    wide = ok(call(site, token, "ticker_news", ticker="MRVL", max_chars=1500))["items"][0]
    assert len(short["text"]) == 700 and len(wide["text"]) == 1500
    assert wide["url"] == "https://sec.example/8k"
    bad = call(site, token, "ticker_news", ticker="MRVL", max_chars=99999)
    assert bad["isError"] is True


def test_a_thesis_is_tried_without_writing_a_rule(site, token, book, monkeypatch):
    from stocks.chat import exit_judge
    from stocks.views import briefing

    monkeypatch.setattr(briefing, "thesis_passages", lambda t, since: NEWS)

    def make(prefs, *, spend_free):
        def judge(ticker, pillars, passages):
            return {"verdicts": [{"pillar": "A", "verdict": "damaged", "item": 1,
                                  "quote": "EU antitrust probe"}]}
        return judge

    monkeypatch.setattr(exit_judge, "make_thesis_judge", make)
    data = ok(call(site, token, "check_thesis", ticker="AAPL",
                   pillars=["App Store fees stay intact"], days=10))
    assert data["material"] == 2  # the price move is sieved out
    assert data["would_meet"]["quote"] == "EU antitrust probe"
    assert data["would_meet"]["pillar"] == "App Store fees stay intact"
    assert not book.journal.exists()


def test_the_status_lists_rules_by_holding_and_the_bare_ones(
        site, editor, book, monkeypatch):
    from stocks.views import briefing

    monkeypatch.setattr(briefing, "held_symbols", lambda paths: {"AAPL", "MSFT", "NVDA"})
    ok(call(site, editor, "set_kill_criteria_batch", holdings=[
        {"ticker": "aapl", "rules": [{"rule": "thesis", "pillars": ["Services grow"]}]},
        {"ticker": "MSFT", "rules": [{"rule": "below", "level": 300}]},
        {"ticker": "TSLA", "rules": [{"rule": "ceo_change"}]},
    ]))
    data = ok(call(site, editor, "kill_criteria_status"))
    assert [h["ticker"] for h in data["holdings"]] == ["AAPL", "MSFT", "TSLA"]
    assert data["holdings"][0]["rules"][0]["pillars"] == ["Services grow"]
    assert data["without_rules"] == ["NVDA"]
    assert data["without_thesis"] == ["MSFT", "NVDA"]
    assert data["not_held"] == ["TSLA"]

    # The names a cut answer listed can be asked for alone (API-09).
    only = ok(call(site, editor, "kill_criteria_status", tickers=["msft", "nvda"]))
    assert [h["ticker"] for h in only["holdings"]] == ["MSFT"]
    assert only["without_rules"] == ["NVDA"]
    assert only["without_thesis"] == ["MSFT", "NVDA"]
    assert only["not_held"] == []


def test_every_name_a_cut_answer_lists_can_be_asked_back(site, editor, book, monkeypatch):
    # `omitted.tickers` names up to `_OMITTED_NAMES`; the filter must take
    # them all in one call, not refuse past the quote cap (API-09).
    from stocks.connector import tools
    from stocks.views import briefing

    many = [f"N{i:03d}" for i in range(tools._OMITTED_NAMES)]
    monkeypatch.setattr(briefing, "held_symbols", lambda paths: set(many))
    data = ok(call(site, editor, "kill_criteria_status", tickers=many))
    assert sorted(data["without_rules"]) == many
    too_many = call(site, editor, "kill_criteria_status", tickers=[*many, "X"])
    assert too_many["isError"] is True


def test_a_batch_names_each_ticker_once_and_needs_the_write_scope(site, token, editor):
    rule = [{"rule": "below", "level": 90.0}]
    twice = call(site, editor, "set_kill_criteria_batch", holdings=[
        {"ticker": "AAPL", "rules": rule}, {"ticker": "aapl", "rules": rule}])
    assert twice["isError"] is True and "repeated: AAPL" in result_text(twice)
    mixed = ok(call(site, editor, "set_kill_criteria_batch", holdings=[
        {"ticker": "AAPL", "rules": rule},
        {"ticker": "AMD", "rules": [{"rule": "drawdown_cost", "level": 150}]}]))
    assert list(mixed["written"]) == ["AAPL"] and mixed["refused"] == ["AMD"]
    refused = call(site, token, "set_kill_criteria_batch",
                   holdings=[{"ticker": "AAPL", "rules": rule}])
    assert refused["isError"] is True and "can only read" in result_text(refused)


def test_the_brief_reads_the_stored_card_and_never_writes(site, token, monkeypatch):
    from stocks.api.routes import today
    from stocks.views import daily_card

    monkeypatch.setattr(today, "_market", lambda lang: (None, True))
    monkeypatch.setattr(daily_card, "request", lambda *a, **k: pytest.fail("wrote"))
    data = ok(call(site, token, "daily_brief"))
    assert data["market"] is None and data["market_stale"] is True
    assert data["card"]["action_day"] == data["action_day"]


def test_push_history_and_a_test_push(site, token, editor, book, monkeypatch):
    from stocks.notify import webpush

    webpush.log(book.push, {"title": "NVDA below 90", "url": "/x"},
                topic="alerts", devices=2, took=1)
    data = ok(call(site, token, "push_history"))
    assert data["sent"][0]["title"] == "NVDA below 90"
    assert data["sent"][0]["at"].endswith("+00:00")
    monkeypatch.setattr(webpush, "configured", lambda: True)
    none = call(site, editor, "send_test_push")
    assert none["isError"] is True and "No device" in result_text(none)
    monkeypatch.setattr(webpush, "devices", lambda path: 2)
    monkeypatch.setattr(webpush, "send_all", lambda path, message, topic: 2)
    assert ok(call(site, editor, "send_test_push")) == {
        "kind": "push_test", "devices": 2, "took": 2}


def test_feedback_is_filed_with_the_apps_own_from_a_read_only_token(
    site, token, book, monkeypatch, tmp_path
):
    from stocks.web import feedback

    monkeypatch.setattr(feedback, "FEEDBACK_DIR", tmp_path / "feedback")
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    book.prefs.write_text(json.dumps({"currency": "EUR", "language": "es"}))
    assert "send_feedback" in listed(site, token)  # no edit scope needed

    sent = ok(call(site, token, "send_feedback", kind="bug", about="income_report",
                   text="  El dividendo de marzo sale dos veces  "))
    assert sent["kind"] == "feedback_sent"
    filed = json.loads((tmp_path / "feedback" / f"{sent['id']}.json").read_text())
    assert filed["kind"] == "bug" and filed["page"] == "mcp:income_report"
    assert filed["text"] == ("El dividendo de marzo sale dos veces\n"
                             "[via Claude · about income_report]")
    assert filed["user"] == book.root.name and filed["lang"] == "es"

    # The page is logged: anything but a tool name stays in the text only.
    ticker = ok(call(site, token, "send_feedback", text="x" * 4000, about="SAN.MC"))
    filed = json.loads((tmp_path / "feedback" / f"{ticker['id']}.json").read_text())
    assert filed["page"] == "mcp:general" and filed["kind"] == "other"
    assert filed["text"].endswith("\n[via Claude · about SAN.MC]")
    assert len(filed["text"]) == feedback.MAX_CHARS

    blank = call(site, token, "send_feedback", text="   ")
    assert blank["isError"] is True and "empty" in result_text(blank)


def test_feedback_from_one_account_is_capped_per_hour_and_day(
    site, token, book, monkeypatch, tmp_path
):
    from stocks.web import feedback

    monkeypatch.setattr(feedback, "FEEDBACK_DIR", tmp_path / "feedback")
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    from stocks import ratelimit

    monkeypatch.setattr(tools, "FEEDBACK_MAX", 2)
    monkeypatch.setattr(tools, "FEEDBACK_DAY_MAX", 3)
    for _ in range(2):
        ok(call(site, token, "send_feedback", text="otra vez"))
    over = call(site, token, "send_feedback", text="y otra")
    assert over["isError"] is True and "try again in" in result_text(over)
    assert len(list((tmp_path / "feedback").glob("*.json"))) == 2
    # A new hour, the same day: one more, then the day is spent.
    ratelimit._events.pop(f"mcp_feedback::{book.root}")
    ok(call(site, token, "send_feedback", text="una más"))
    ratelimit._events.pop(f"mcp_feedback::{book.root}")
    day = call(site, token, "send_feedback", text="y otra")
    assert day["isError"] is True and "try again in" in result_text(day)
    assert len(list((tmp_path / "feedback").glob("*.json"))) == 3


def test_the_version_names_the_tool_catalog():
    from stocks.connector import server

    assert "+tools." in server._version()


def test_a_split_is_previewed_applied_on_the_token_and_undone(
        site, editor, book, monkeypatch):
    # A split multiplies every share held before it: like any ledger edit it
    # is shown first, written only on the token, and undoable (API-10).
    from stocks.data import fetch

    monkeypatch.setattr(fetch, "splits", lambda t: [("2024-06-10", 10.0)]
                        if t == "AAPL" else [])
    monkeypatch.setattr(fetch, "close_on", lambda t, day: 13.0)
    monkeypatch.setattr(fetch, "range_on", lambda t, day: (12.0, 14.0), raising=False)
    gaps = ok(call(site, editor, "missing_splits"))["splits"]
    assert [(g["ticker"], g["date"]) for g in gaps] == [("AAPL", "2024-06-10")]
    pick = [{"ticker": "AAPL", "date": "2024-06-10"}]
    plan = ok(call(site, editor, "apply_splits", splits=pick))
    assert plan["applied"] is False and plan["plan_token"]
    assert not [t for t in ledger.all_transactions(book.db) if t.action == "split"]
    done = ok(call(site, editor, "apply_splits", splits=pick,
                   plan_token=plan["plan_token"]))
    assert done["applied"] is True
    assert [(t.ticker, t.quantity) for t in ledger.all_transactions(book.db)
            if t.action == "split"] == [("AAPL", 10.0)]
    undo = ok(call(site, editor, "undo_change", change_id=done["id"]))
    ok(call(site, editor, "undo_change", change_id=done["id"],
            plan_token=undo["plan_token"]))
    assert not [t for t in ledger.all_transactions(book.db) if t.action == "split"]
