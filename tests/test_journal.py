"""The decision journal (`chat/journal.py`) and the ways it is read.

What is pinned: a proposal shown again is the same entry, once a day; a
different proposal about the same thing replaces it and the two are linked;
the Review page withdrawing a verdict lapses it, while a name it could not
rate does not; nothing is written for the guest. Then the readers: the HTTP
route, the chat tool and the connector's.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api.app import app as fastapi_app
from stocks.chat import journal, toolbox
from tests.patching import patch_engine, patch_loaders

DAY = date(2026, 10, 1)
TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _no_bucket(monkeypatch):
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "decisions.json"


def _shown(subject="review:AMD", action="sell", **kw):
    return journal.Shown(source=kw.pop("source", "review"), subject=subject,
                         action=action, ticker=kw.pop("ticker", "AMD"), **kw)


def _row(ticker, verdict, **kw):
    fields = {"quality": 40.0, "cheapness": 20.0, "weight": 0.15,
              "target_weight": 0.0, "pnl_pct": 0.5, "value": 1500.0,
              "held": True, "reasons": ["weak_quality"]}
    return SimpleNamespace(ticker=ticker, verdict=verdict, **{**fields, **kw})


# -------------------------------------------------------------------- store


def test_a_proposal_shown_again_is_one_entry_counted_once_a_day(path):
    assert journal.record(path, [_shown(line="Vende AMD")], DAY) == 1
    assert journal.record(path, [_shown()], DAY) == 0
    assert journal.record(path, [_shown()], DAY + timedelta(days=2)) == 1
    [entry] = journal.load(path)
    assert (entry.day, entry.last, entry.times) == ("2026-10-01", "2026-10-03", 2)
    assert entry.state == "open" and entry.line == "Vende AMD"


def test_a_new_action_on_the_same_subject_replaces_and_links(path):
    journal.record(path, [_shown(action="trim")], DAY)
    journal.record(path, [_shown(action="sell")], DAY + timedelta(days=1))
    old, new = journal.load(path)
    assert (old.action, old.state) == ("trim", "lapsed")
    assert (new.action, new.state) == ("sell", "open")
    assert old.links == (new.id,) and new.links == (old.id,)


def test_a_verdict_withdrawn_lapses_but_an_unrated_name_does_not(path):
    journal.record(path, journal.from_review([_row("AMD", "sell"),
                                              _row("SNAP", "trim")]), DAY)
    rows = [_row("AMD", "hold"), _row("SNAP", "unrated")]
    journal.record(path, journal.from_review(rows), DAY + timedelta(days=1),
                   judged=journal.judged_in_review(rows))
    states = {e.ticker: e.state for e in journal.load(path)}
    assert states == {"AMD": "lapsed", "SNAP": "open"}


def test_what_is_not_shown_for_lapse_days_lapses(path):
    journal.record(path, [_shown(source="daily", subject="harvest:ADBE",
                                 action="harvest", ticker="ADBE")], DAY)
    later = DAY + timedelta(days=journal.LAPSE_DAYS + 1)
    assert journal.record(path, [], later) == 1
    assert journal.load(path)[0].state == "lapsed"


def test_the_review_keeps_the_figures_it_judged_on(path):
    journal.record(path, journal.from_review([_row("AMD", "sell"),
                                              _row("BKNG", "pass")]), DAY)
    [entry] = journal.load(path)
    assert entry.reasons == ("weak_quality",)
    assert entry.snapshot["weight"] == 0.15 and entry.snapshot["verdict"] == "sell"


def test_a_review_that_moves_nothing_is_one_stay_on_the_book(path):
    rows = [_row("AMD", "hold"), _row("ADBE", "hold")]
    journal.record(path, [journal.stay_in_review(10_000.0, "EUR")], DAY,
                   judged=journal.judged_in_review(rows))
    [stay] = journal.load(path)
    assert (stay.action, stay.subject, stay.ticker) == ("stay", "review:book", "")
    # The next plan that moves something withdraws it.
    rows = [_row("AMD", "sell"), _row("ADBE", "hold")]
    journal.record(path, journal.from_review(rows), DAY + timedelta(days=1),
                   judged=journal.judged_in_review(rows))
    states = {e.action: e.state for e in journal.load(path)}
    assert states == {"stay": "lapsed", "sell": "open"}


def test_the_review_reads_back_the_moves_it_still_proposes(path):
    journal.record(path, journal.from_review([_row("AMD", "sell"),
                                              _row("adbe", "add")]), DAY)
    journal.record(path, [journal.stay_in_review(1.0, "EUR")], DAY)
    journal.record(path, [_shown(source="daily", subject="harvest:SNAP",
                                 action="harvest", ticker="SNAP")], DAY)
    assert journal.open_in_review(path) == {"AMD": "sell", "ADBE": "add"}
    rows = [_row("AMD", "hold")]
    journal.record(path, [], DAY + timedelta(days=1),
                   judged=journal.judged_in_review(rows))
    assert journal.open_in_review(path) == {"ADBE": "add"}


def test_card_lines_that_propose_nothing_are_not_recorded(path):
    items = [
        {"key": "harvest:ADBE", "kind": "harvest", "line": "Vende ADBE",
         "tickers": ["ADBE"]},
        {"key": "earnings:NVDA", "kind": "earnings", "line": "NVDA publica",
         "tickers": ["NVDA"]},
    ]
    facts = {"actions": [{"key": "harvest:ADBE", "ticker": "ADBE",
                          "loss": -500.0, "rows": [1, 2]}]}
    [shown] = journal.from_card(items, facts)
    assert (shown.subject, shown.action, shown.ticker) == (
        "harvest:ADBE", "harvest", "ADBE")
    journal.record(path, [shown], DAY)
    # Scalars only: nested facts are the evidence, not the snapshot.
    assert journal.load(path)[0].snapshot == {"loss": -500.0}


def test_a_chat_answer_is_recorded_settled(path):
    offer = {"id": "p1", "kind": "set_alerts", "ticker": "NVDA",
             "args": {"below": 100.0, "rules": [{"x": 1}]}, "state": "done"}
    shown = journal.from_chat(offer, "¿Pongo una alerta en NVDA a 100?")
    journal.settle(path, shown, "followed", DAY)
    [entry] = journal.load(path)
    assert (entry.source, entry.action, entry.state) == ("chat", "alert", "followed")
    assert entry.snapshot == {"below": 100.0}
    # Bookkeeping proposals are not decisions.
    assert journal.from_chat({"id": "p2", "kind": "add_transactions"}, "") is None


def test_the_engine_journals_approve_and_cancel(tmp_path):
    from stocks.chat import engine

    chat = tmp_path / "chat.json"
    engine._journal({"id": "p1", "kind": "add_ticker", "ticker": "ASML",
                     "state": "cancelled"}, chat, "¿Sigo ASML?")
    engine._journal({"id": "p2", "kind": "add_ticker", "ticker": "TSM",
                     "state": "pending"}, chat, "¿Sigo TSM?")
    [entry] = journal.load(journal.path_for(chat))
    assert (entry.ticker, entry.state) == ("ASML", "declined")


def test_attach_keeps_the_analysis_on_the_open_entry(path):
    journal.record(path, [_shown(source="daily", subject="harvest:ADBE",
                                 action="harvest", ticker="ADBE")], DAY)
    assert journal.attach(path, "daily", "harvest:ADBE", "Pérdida deducible")
    assert not journal.attach(path, "daily", "harvest:ADBE", "Pérdida deducible")
    assert not journal.attach(path, "daily", "missing", "x")
    assert journal.load(path)[0].evidence == "Pérdida deducible"


def test_nothing_is_written_for_the_guest(monkeypatch, tmp_path):
    guest = tmp_path / "_guest"
    monkeypatch.setattr(accounts, "GUEST_DIR", guest)
    target = guest / journal.FILE
    assert journal.safely(journal.record, target, [_shown()], DAY) is None
    assert not target.exists()


def test_a_failed_write_never_reaches_the_surface(monkeypatch, path):
    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(journal, "_save", boom)
    assert journal.safely(journal.record, path, [_shown()], DAY) is None


def test_settled_entries_are_pruned_first(monkeypatch, path):
    monkeypatch.setattr(journal, "MAX_ENTRIES", 2)
    journal.settle(path, _shown(subject="a", source="chat"), "declined", DAY)
    journal.record(path, [_shown(subject="b"), _shown(subject="c")], DAY)
    assert sorted(e.subject for e in journal.load(path)) == ["b", "c"]


def _bucket_holds(monkeypatch, path):
    """A bucket copy written by another process: whatever `path` holds now."""
    body = path.read_bytes()
    path.unlink()
    monkeypatch.setattr("stocks.storage.read", lambda p: body if p == path else None)


def test_a_stale_process_keeps_the_rules_another_one_wrote(monkeypatch, path):
    # The 2026-10-29 loss: rules written on one instance, the journal then
    # saved by a process that never saw them.
    journal.add_criteria(path, "UBER", [{"rule": "below", "level": 51.23}], DAY)
    _bucket_holds(monkeypatch, path)
    journal.record(path, [_shown()], DAY)
    entries = journal.load(path)
    assert [e.subject for e in journal.criteria(entries)] == ["criterion:UBER:below"]
    assert any(e.subject == "review:AMD" for e in entries)


def test_the_later_change_to_one_entry_wins(monkeypatch, path):
    monkeypatch.setattr(journal, "_now", lambda: "2026-10-01T09:00:00+00:00")
    [rule] = journal.add_criteria(path, "UBER", [{"rule": "below", "level": 50}], DAY)
    stale = path.read_bytes()
    monkeypatch.setattr(journal, "_now", lambda: "2026-10-01T10:00:00+00:00")
    assert journal.retire(path, rule.id)
    _bucket_holds(monkeypatch, path)
    path.write_bytes(stale)
    journal.record(path, [_shown()], DAY)
    assert {e.id: e.state for e in journal.load(path)}[rule.id] == "retired"


def test_an_unreadable_bucket_still_writes_locally(monkeypatch, path):
    monkeypatch.setattr("stocks.storage.read", lambda p: 1 / 0)
    assert journal.record(path, [_shown()], DAY) == 1
    assert len(journal.load(path)) == 1


def test_the_account_carries_and_syncs_its_journal(tmp_path):
    paths = accounts.paths_for(EMAIL, None, users_dir=tmp_path)
    assert paths.journal == paths.chat.with_name("decisions.json")
    assert journal.FILE in accounts.USER_FILES


def test_query_matches_a_ticker_across_exchanges(path):
    journal.record(path, [_shown(subject="review:ASML.AS", ticker="ASML.AS"),
                          _shown(subject="review:AMD")], DAY)
    found = journal.query(journal.load(path), ticker="asml")
    assert [e.ticker for e in found] == ["ASML.AS"]
    assert journal.query(journal.load(path), state="lapsed") == []



# Whose line is whose, as the profile memo names them: TM is 7203.T's ADR,
# SAN.MC Santander and SAN.PA Sanofi.
_COMPANIES = {"TM": "toyota motor corporation", "7203.T": "toyota motor corporation",
              "SAN.MC": "banco santander s a", "SAN.PA": "sanofi",
              "SAP": "sap se", "SAP.DE": "sap se"}


@pytest.fixture
def companies(monkeypatch):
    from stocks.data import profiles

    monkeypatch.setattr(profiles, "company", _COMPANIES.get)


def test_one_company_is_one_name_whatever_the_root(companies):
    assert journal.same_name("TM", "7203.T")
    assert journal.same_name("sap", "SAP.DE")
    assert not journal.same_name("SAN.MC", "SAN.PA")
    # Unknown to the memo: the root still says whose it is.
    assert journal.same_name("ASML", "ASML.AS")
    assert not journal.same_name("ASML", "")


def test_query_takes_every_line_of_the_company_and_no_other(companies, path):
    journal.record(path, [_shown(subject="review:7203.T", ticker="7203.T"),
                          _shown(subject="review:SAN.PA", ticker="SAN.PA"),
                          _shown(subject="review:SAN.MC", ticker="SAN.MC")], DAY)
    saved = journal.load(path)
    assert [e.ticker for e in journal.query(saved, ticker="TM")] == ["7203.T"]
    assert [e.ticker for e in journal.query(saved, ticker="san.mc")] == ["SAN.MC"]


def test_a_rule_on_another_line_is_about_the_holding(companies, path):
    journal.add_criteria(path, "SAP", [{"rule": "buy_below", "level": 200},
                                       {"rule": "below", "level": 150}], DAY)
    journal.add_criteria(path, "SAN.PA", [{"rule": "thesis", "pillars": ["A"]}], DAY)
    entries = journal.load(path)
    held = {"SAP.DE", "SAN.MC"}
    assert journal.held_as("SAP", held) == "SAP.DE"
    assert journal.held_as("SAN.PA", held) is None
    buys = journal.entry_status(entries, held)
    assert [(n["ticker"], n["held"]) for n in buys["names"]] == [("SAP", True)]
    exits = journal.criteria_status(entries, held)
    assert exits["without_rules"] == ["SAN.MC"]
    assert exits["without_thesis"] == ["SAN.MC", "SAP.DE"]
    assert exits["not_held"] == ["SAN.PA"]

# ------------------------------------------------------------------ readers


@pytest.fixture
def book(monkeypatch, tmp_path):
    monkeypatch.setenv("API_TOKEN", TOKEN)
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AMD\n")
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(accounts, "paths_for",
                        lambda email, owner=None, users_dir=users: paths)
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    journal.record(paths.journal, [_shown(action="trim")], DAY)
    journal.record(paths.journal, [_shown(action="sell"),
                                   _shown(subject="review:SNAP", ticker="SNAP",
                                          action="trim")],
                   DAY + timedelta(days=1))
    return paths


def test_the_route_lists_newest_first_with_state_counts(book):
    client = TestClient(fastapi_app)
    body = client.get("/v1/journal", params={"account": EMAIL, "ticker": "AMD"},
                      headers=AUTH).json()
    assert [(e["action"], e["state"]) for e in body["entries"]] == [
        ("sell", "open"), ("trim", "lapsed")]
    assert body["states"] == {"open": 1, "followed": 0, "declined": 0, "lapsed": 1,
                              "hit": 0, "retired": 0}
    only = client.get("/v1/journal", params={"account": EMAIL, "state": "open"},
                      headers=AUTH).json()
    assert only["total"] == 2
    assert {e["ticker"] for e in only["entries"]} == {"AMD", "SNAP"}
    assert client.get("/v1/journal", params={"account": EMAIL, "since": "ayer"},
                      headers=AUTH).status_code == 422


def test_the_chat_tool_reads_it_and_is_offered_only_with_an_account(book):
    ctx = toolbox.Context(journal=book.journal)
    _, handler = toolbox.TOOLS["decisions"]
    out = handler({"ticker": "AMD"}, ctx)
    assert "review · sell AMD · open" in out and "lapsed" in out
    assert "decisions" in {s.name for s in toolbox.specs(ctx)}
    assert "decisions" not in {s.name for s in toolbox.specs(toolbox.Context())}
    assert "Nothing" in handler({"ticker": "NVDA"}, ctx)


# ------------------------------------------------------------- the ledger


def _trade(day, ticker, action, qty=10.0, price=100.0):
    from stocks.portfolio.ledger import Transaction

    return Transaction(date=day.isoformat(), ticker=ticker, action=action,
                       quantity=qty, price=price)


def test_a_sale_in_the_book_settles_a_sell_proposal(path):
    # The reader is never asked whether they took a proposal: the book says.
    journal.record(path, [_shown(action="sell"),
                          _shown(subject="review:ADBE", ticker="ADBE", action="add"),
                          _shown(subject="review:SNAP", ticker="SNAP", action="trim")],
                   DAY)
    trades = [
        _trade(DAY + timedelta(days=5), "AMD", "sell"),      # takes the sell
        _trade(DAY + timedelta(days=2), "ADBE", "sell"),     # wrong side for an add
        _trade(DAY - timedelta(days=1), "SNAP", "sell"),     # before it was proposed
    ]
    assert journal.settle_from_ledger(path, trades, DAY + timedelta(days=6)) == 1
    by = {e.ticker: e for e in journal.load(path)}
    assert by["AMD"].state == "followed" and by["AMD"].settled == "ledger:2026-10-06"
    assert by["ADBE"].state == "open" and by["SNAP"].state == "open"
    # The same trades again change nothing: followed stands.
    assert journal.settle_from_ledger(path, trades, DAY + timedelta(days=6)) == 0


def test_a_trade_too_long_after_the_last_showing_does_not_count(path):
    journal.record(path, [_shown(action="sell")], DAY)
    late = DAY + timedelta(days=journal.SETTLE_DAYS + 1)
    assert journal.settle_from_ledger(path, [_trade(late, "AMD", "sell")], late) == 0
    assert journal.load(path)[0].state == "open"


def test_a_lapsed_proposal_settles_and_names_match_across_venues(path):
    # A name sold is never judged again, so its sell lapses before anyone
    # looks; the sale still answers it. ASML on screen, ASML.AS in the book.
    journal.record(path, [_shown(subject="review:ASML", ticker="ASML", action="sell")],
                   DAY)
    journal.record(path, [], DAY + timedelta(days=journal.LAPSE_DAYS + 1))
    assert journal.load(path)[0].state == "lapsed"
    sale = _trade(DAY + timedelta(days=3), "ASML.AS", "sell")
    assert journal.settle_from_ledger(path, [sale], DAY + timedelta(days=40)) == 1
    assert journal.load(path)[0].state == "followed"


def test_a_declined_proposal_is_not_reopened_by_a_trade(path):
    journal.settle(path, _shown(source="chat", subject="p1", action="unwatch"),
                   "declined", DAY)
    journal.settle(path, _shown(source="chat", subject="p2", action="buy"),
                   "declined", DAY)
    bought = _trade(DAY + timedelta(days=1), "AMD", "buy")
    assert journal.settle_from_ledger(path, [bought], DAY + timedelta(days=2)) == 0
    assert {e.state for e in journal.load(path)} == {"declined"}
    assert {e.settled for e in journal.load(path)} == {"chat"}


def test_settle_from_db_reads_the_book_only_when_something_could_settle(
        monkeypatch, path, tmp_path):
    from stocks.portfolio import ledger

    db = tmp_path / "portfolio.db"
    ledger.add(_trade(DAY + timedelta(days=2), "AMD", "sell"), path=db)
    reads: list[Path] = []
    real = ledger.all_transactions
    monkeypatch.setattr(ledger, "all_transactions",
                        lambda p: reads.append(p) or real(p))
    # An alert has no trade that would mean "done": the book is not opened.
    journal.record(path, [_shown(source="daily", subject="alert_hit:AMD",
                                 action="alert")], DAY)
    assert journal.settle_from_db(path, db, DAY + timedelta(days=3)) == 0
    assert reads == []
    journal.record(path, [_shown(action="sell")], DAY)
    assert journal.settle_from_db(path, db, DAY + timedelta(days=3)) == 1
    assert reads == [db]
    assert journal.settle_from_db(path, tmp_path / "missing.db", DAY) == 0


# ------------------------------------------------------------- the record


def test_track_record_counts_what_became_of_the_proposals(path):
    journal.record(path, [_shown(action="sell"),
                          _shown(subject="review:SNAP", ticker="SNAP", action="trim"),
                          journal.stay_in_review(1000.0, "EUR")], DAY)
    journal.settle(path, _shown(source="chat", subject="p1", action="watch"),
                   "declined", DAY)
    journal.settle_from_ledger(path, [_trade(DAY + timedelta(days=1), "AMD", "sell")],
                               DAY + timedelta(days=1))
    record = journal.track_record(journal.load(path))
    # The stay is advice to do nothing, not a move made.
    assert {k: record[k] for k in ("proposed", "open", "followed", "declined",
                                   "lapsed")} == {
        "proposed": 3, "open": 1, "followed": 1, "declined": 1, "lapsed": 0}
    assert record["by_source"]["review"]["proposed"] == 2
    assert record["by_source"]["chat"]["declined"] == 1


def test_history_lines_say_what_was_proposed_and_what_came_of_it(path):
    journal.record(path, [_shown(action="sell"),
                          _shown(subject="review:SNAP", ticker="SNAP", action="trim")],
                   DAY)
    journal.settle_from_ledger(path, [_trade(DAY + timedelta(days=4), "AMD.US", "sell")],
                               DAY + timedelta(days=4))
    journal.settle(path, journal.Shown(source="chat", subject="p9", action="watch",
                                       ticker="NVDA"),
                   "declined", DAY + timedelta(days=2))
    # Shown for the first time today: not history yet.
    journal.record(path, [_shown(subject="review:ADBE", ticker="ADBE", action="add")],
                   DAY + timedelta(days=5))
    lines = journal.history_for(path, ["amd", "NVDA", "ADBE.DE", "SNAP"],
                                DAY + timedelta(days=5))
    # Newest showing first; ADBE is shown for the first time today.
    assert lines == [
        "NVDA: watch (chat, 2026-10-03) · the user declined",
        "AMD: sell (review, 2026-10-01) · the user did it (trade on 2026-10-05)",
        "SNAP: trim (review, 2026-10-01) · still open",
    ]
    assert journal.history_for(path, [], DAY) == []
    # Older than HISTORY_DAYS is forgotten.
    assert journal.history_for(path, ["AMD"],
                               DAY + timedelta(days=journal.HISTORY_DAYS + 10)) == []


def test_the_chat_proposal_tool_reads_what_was_proposed_before(path):
    # The tool reads the journal as of today, so the proposal is dated
    # yesterday (today's is not history yet): pinned to DAY it fell out of
    # HISTORY_DAYS on 2026-12-31 and the test broke with no code change.
    day = date.today() - timedelta(days=1)
    journal.settle(path, journal.Shown(source="chat", subject="p1", action="watch",
                                       ticker="ASML"), "declined", day)
    note = toolbox._proposed_before(toolbox.Context(journal=path), "ASML.AS")
    assert f"ASML: watch (chat, {day.isoformat()}) · the user declined" in note
    assert "not pressed again" in note
    assert toolbox._proposed_before(toolbox.Context(), "ASML") == ""
    assert toolbox._proposed_before(toolbox.Context(journal=path), "NVDA") == ""


# ------------------------------------------------------------- the export


def test_to_markdown_is_one_obsidian_file(path):
    journal.record(path, [_shown(action="trim")], DAY)
    journal.record(path, [_shown(action="sell", line="Sell AMD: margins keep falling.",
                                 reasons=("weak_quality",),
                                 snapshot={"quality": 40.0, "cheapness": 20.0})],
                   DAY + timedelta(days=1))
    journal.attach(path, "review", "review:AMD", "Margins fell two quarters running.")
    journal.settle_from_ledger(path, [_trade(DAY + timedelta(days=3), "AMD", "sell")],
                               DAY + timedelta(days=3))
    sell, trim = journal.load(path)[1], journal.load(path)[0]
    text = journal.to_markdown(journal.load(path), DAY + timedelta(days=4))
    assert text.startswith("---\ntitle: Decision journal\nexported: 2026-10-05\n"
                           "entries: 2\n---\n")
    # One sale answers both the trim and the sell that replaced it.
    assert "Proposed 2 · followed 2 · declined 0 · lapsed 0 · open 0" in text
    assert "> Sell AMD: margins keep falling." in text
    # Newest first; each entry a section with its block id, tags and links.
    assert text.index(f"^{sell.id}") < text.index(f"^{trim.id}")
    assert "## 2026-10-02 · review · sell AMD · followed" in text
    assert "#ticker/AMD #state/followed #source/review #move/sell" in text
    assert "- **State:** followed (trade on 2026-10-04)" in text
    assert "- **Why:** weak_quality" in text
    assert "- **Figures then:** quality 40.0, cheapness 20.0" in text
    assert "- **Analysis:** Margins fell two quarters running." in text
    assert f"- **Linked:** [[decisions#^{trim.id}]]" in text
    assert journal.to_markdown([], DAY).endswith("open 0\n")


def test_the_route_exports_the_file_and_counts_the_record(book):
    client = TestClient(fastapi_app)
    body = client.get("/v1/journal", params={"account": EMAIL}, headers=AUTH).json()
    assert body["record"]["proposed"] == 3 and body["record"]["lapsed"] == 1
    assert body["entries"][0]["settled"] == ""
    got = client.get("/v1/journal.md", params={"account": EMAIL}, headers=AUTH)
    assert got.status_code == 200
    assert got.headers["content-type"].startswith("text/markdown")
    disposition = got.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="decisions-')
    assert "## 2026-10-02 · review · sell AMD · open" in got.text


# ------------------------------------------------------------- the outcome


class _Closes:
    """`journal.ClosesOn` off a table of {day: close}; logs every ask."""

    def __init__(self, table: dict[date, float], fail: bool = False):
        self.table, self.fail, self.asked = table, fail, []

    def __call__(self, ticker: str, days: list[date]) -> list[float | None]:
        self.asked.append((ticker, list(days)))
        if self.fail:
            raise TimeoutError("throttled")
        return [self.table.get(d) for d in days]


def test_the_price_is_read_back_a_month_and_a_quarter_on(path):
    journal.record(path, [_shown(action="sell"),
                          _shown(source="daily", subject="alert_hit:AMD",
                                 action="alert")], DAY)
    closes = _Closes({DAY: 100.0, DAY + timedelta(days=30): 88.0,
                      DAY + timedelta(days=90): 120.0})
    # Not due yet: nothing is fetched.
    assert journal.mark_outcomes(path, closes, DAY + timedelta(days=29)) == 0
    assert closes.asked == []
    assert journal.mark_outcomes(path, closes, DAY + timedelta(days=31)) == 1
    sell = journal.load(path)[0]
    assert sell.outcome == {"then": 100.0, "d30": -12.0}
    assert journal.went_its_way(sell) is True
    # An alert bets on no direction and is never priced.
    assert journal.load(path)[1].outcome == {}
    # The quarter mark asks for the quarter only, from the close kept.
    assert journal.mark_outcomes(path, closes, DAY + timedelta(days=95)) == 1
    assert closes.asked[-1] == ("AMD", [DAY, DAY + timedelta(days=90)])
    sell = journal.load(path)[0]
    assert sell.outcome == {"then": 100.0, "d30": -12.0, "d90": 20.0}
    assert journal.went_its_way(sell) is False
    assert journal.since_line(sell) == "−12.0 % 30 days on, +20.0 % 90 days on"
    assert journal.mark_outcomes(path, closes, DAY + timedelta(days=200)) == 0


def test_a_price_that_cannot_be_read_stays_due(path):
    journal.record(path, [_shown(subject="review:ADBE", ticker="ADBE", action="add")],
                   DAY)
    later = DAY + timedelta(days=31)
    assert journal.mark_outcomes(path, _Closes({}, fail=True), later) == 0
    assert journal.mark_outcomes(path, _Closes({}), later) == 0  # no close yet
    assert journal.load(path)[0].outcome == {}
    closes = _Closes({DAY: 50.0, DAY + timedelta(days=30): 55.0})
    assert journal.mark_outcomes(path, closes, later) == 1
    add = journal.load(path)[0]
    assert add.outcome == {"then": 50.0, "d30": 10.0}
    assert journal.went_its_way(add) is True


def test_one_pass_prices_a_bounded_number_of_names(path, monkeypatch):
    monkeypatch.setattr(journal, "MAX_MARKED", 2)
    journal.record(path, [_shown(subject=f"review:T{i}", ticker=f"T{i}", action="sell")
                          for i in range(4)], DAY)
    closes = _Closes({DAY: 10.0, DAY + timedelta(days=30): 9.0})
    assert journal.mark_outcomes(path, closes, DAY + timedelta(days=31)) == 2
    assert journal.mark_outcomes(path, closes, DAY + timedelta(days=31)) == 2
    assert all(e.outcome for e in journal.load(path))


def test_the_record_and_the_lines_carry_the_price_since(path):
    journal.record(path, [_shown(action="sell"),
                          _shown(subject="review:SNAP", ticker="SNAP", action="trim"),
                          _shown(subject="review:ADBE", ticker="ADBE", action="add")],
                   DAY)
    month = DAY + timedelta(days=30)
    table = {"AMD": {DAY: 100.0, month: 90.0}, "SNAP": {DAY: 10.0, month: 11.0}}

    def closes(ticker, days):
        return [table.get(ticker, {}).get(d) for d in days]

    journal.mark_outcomes(path, closes, DAY + timedelta(days=31))
    record = journal.track_record(journal.load(path))
    # AMD fell after a sell, SNAP rose after a trim, ADBE has no price yet.
    assert (record["marked"], record["its_way"]) == (2, 1)
    assert record["by_source"]["review"]["marked"] == 2
    amd = journal.load(path)[0]
    assert journal.history_line(amd).endswith("· still open · price −10.0 % 30 days on")
    assert "  price since: −10.0 % 30 days on" in journal.line_for(amd)
    text = journal.to_markdown(journal.load(path), DAY + timedelta(days=31))
    assert "· went its way 1 of 2 priced" in text
    assert "- **Price since:** −10.0 % 30 days on (close 100 on 2026-10-01)" in text


def test_the_route_returns_the_outcome(book):
    client = TestClient(fastapi_app)
    body = client.get("/v1/journal", params={"account": EMAIL}, headers=AUTH).json()
    assert body["entries"][0]["outcome"] == {}
    assert body["record"]["marked"] == 0 and body["record"]["its_way"] == 0


def test_the_card_job_reads_closes_off_the_window_download(monkeypatch):
    import pandas as pd

    from stocks.views import briefing

    asked = []

    def window(ticker, days):
        asked.append((ticker, days))
        return pd.Series([float("nan"), 12.5], index=pd.DatetimeIndex(days.split(",")))

    patch_loaders(monkeypatch, "window_closes", window)
    got = briefing.closes_on("AMD", [DAY, DAY + timedelta(days=30)])
    assert got == [None, 12.5]
    assert asked == [("AMD", "2026-10-01,2026-10-31")]
    patch_loaders(monkeypatch, "window_closes", lambda t, d: pd.Series(dtype=float))
    assert briefing.closes_on("AMD", [DAY]) == [None]


# ----------------------------------------------------------------- criteria


def test_rules_are_cleaned_before_they_are_kept():
    assert journal.clean_rules([
        {"rule": "below", "level": "95,5"},
        {"rule": "drawdown_cost", "level": "30%"},
        {"rule": "drawdown_cost", "level": 25},   # the last one per rule wins
        {"rule": "weight_above", "level": 120},   # no weight past 100 %
        {"rule": "below", "level": -3},           # overwritten by nothing: dropped
        {"rule": "moon", "level": 5},
        "not a rule",
    ]) == [{"rule": "below", "level": 95.5}, {"rule": "drawdown_cost", "level": 25.0}]


def test_a_new_rule_retires_the_old_one_and_links_both(path):
    [old] = journal.add_criteria(path, "nvda", [{"rule": "below", "level": 100}],
                                 DAY, thesis="AI capex leader")
    [new] = journal.add_criteria(path, "NVDA", [{"rule": "below", "level": 90}],
                                 DAY + timedelta(days=1))
    saved = {e.id: e for e in journal.load(path)}
    assert saved[old.id].state == "retired" and new.id in saved[old.id].links
    assert saved[new.id].state == "open" and old.id in saved[new.id].links
    assert old.evidence == "AI capex leader" and old.ticker == "NVDA"
    assert [e.id for e in journal.criteria(journal.load(path))] == [new.id]
    assert journal.add_criteria(path, "NVDA", [{"rule": "moon", "level": 1}], DAY) == []


def test_criteria_never_lapse_and_survive_the_proposal_bookkeeping(path):
    [rule] = journal.add_criteria(path, "AMD", [{"rule": "drawdown_cost", "level": 30}],
                                  DAY)
    # A Review run that no longer names AMD lapses its proposals, never a rule.
    journal.record(path, [_shown(subject="review:SNAP", ticker="SNAP")],
                   DAY + timedelta(days=60))
    assert {e.id: e.state for e in journal.load(path)}[rule.id] == "open"


def test_each_rule_reads_its_own_figure():
    import pandas as pd

    tbl = pd.DataFrame({"pnl_pct": [-0.32], "weight": [0.21]}, index=["AMD"])
    row = journal._row(tbl, "AMD")
    prices = [100.0, 120.0, 90.0]
    assert journal.measure_rule("below", 95, prices, row) == (90.0, -5.26, True)
    assert journal.measure_rule("drawdown_high", 20, prices, row) == (-25.0, -5.0, True)
    assert journal.measure_rule("drawdown_cost", 40, prices, row) == (-32.0, 8.0, False)
    assert journal.measure_rule("weight_above", 20, prices, row) == (21.0, -1.0, True)
    # A figure missing today is not judged at all.
    assert journal.measure_rule("drawdown_cost", 40, prices, None) is None
    assert journal.measure_rule("below", 95, [], row) is None


def test_a_met_rule_is_marked_hit_once_and_keeps_its_first_day(path):
    journal.add_criteria(path, "AMD", [{"rule": "below", "level": 95}], DAY)
    closes = {"AMD": [100.0, 90.0]}
    rows = journal.mark_hit(path, journal.measured(journal.load(path), closes, None),
                            DAY + timedelta(days=1))
    assert rows[0]["state"] == "hit" and rows[0]["hit_day"] == "2026-10-02"
    later = journal.mark_hit(path, journal.measured(journal.load(path), closes, None),
                             DAY + timedelta(days=5))
    assert later[0]["hit_day"] == "2026-10-02"
    [entry] = journal.load(path)
    assert entry.state == "hit" and entry.snapshot["hit_value"] == 90.0


def test_retire_takes_down_only_a_live_rule(path):
    [rule] = journal.add_criteria(path, "AMD", [{"rule": "below", "level": 95}], DAY)
    journal.record(path, [_shown()], DAY)
    proposal = next(e for e in journal.load(path) if e.type == "proposal")
    assert journal.retire(path, proposal.id) is None
    assert journal.retire(path, rule.id).state == "retired"
    assert journal.retire(path, rule.id) is None
    assert journal.criteria(journal.load(path)) == []


def test_restore_puts_a_retired_rule_back_as_it_was(path):
    [rule] = journal.add_criteria(path, "AMD", [{"rule": "below", "level": 95}], DAY)
    assert journal.restore(path, rule.id) is None  # live: nothing to undo
    journal.retire(path, rule.id)
    assert journal.restore(path, rule.id).state == "open"
    [met] = journal.add_criteria(path, "NVDA", [{"rule": "below", "level": 90}], DAY)
    saved = journal.load(path)
    i = next(i for i, e in enumerate(saved) if e.id == met.id)
    saved[i] = replace(saved[i], state="hit",
                       snapshot={**saved[i].snapshot, "hit_day": DAY.isoformat()})
    journal._save(path, saved)
    journal.retire(path, met.id)
    assert journal.restore(path, met.id).state == "hit"


def test_restore_never_doubles_a_measure(path):
    [old] = journal.add_criteria(path, "AMD", [{"rule": "below", "level": 95}], DAY)
    journal.retire(path, old.id)
    journal.add_criteria(path, "AMD", [{"rule": "below", "level": 80}], DAY)
    assert journal.restore(path, old.id) is None
    assert len(journal.criteria(journal.load(path))) == 1


def test_a_rule_reads_as_a_journal_line(path):
    [rule] = journal.add_criteria(path, "AMD", [{"rule": "drawdown_high", "level": 25}],
                                  DAY, thesis="Data-centre share gains")
    line = journal.line_for(rule)
    assert "exit rule AMD" in line and "25%" in line and "Data-centre" in line


def test_the_route_retires_a_rule_for_a_writer(book, sign_in):
    [rule] = journal.add_criteria(book.journal, "AMD", [{"rule": "below", "level": 95}],
                                  DAY)
    url = f"/v1/journal/criteria/{rule.id}"
    # A token reads the journal but never writes it.
    refused = TestClient(fastapi_app).delete(url, params={"account": EMAIL}, headers=AUTH)
    assert refused.status_code == 403
    session = sign_in(TestClient(fastapi_app), EMAIL)
    assert session.delete(url).status_code == 204
    assert session.delete(url).status_code == 404
    assert session.delete("/v1/journal/criteria/not a path").status_code in (404, 422)
    body = TestClient(fastapi_app).get(
        "/v1/journal", params={"account": EMAIL, "state": "retired"}, headers=AUTH).json()
    assert [e["id"] for e in body["entries"]] == [rule.id]


def test_the_chat_prompt_carries_the_live_rules(tmp_path):
    from stocks.chat import engine

    chat = tmp_path / "chat.json"
    assert engine.criteria_block(chat) == ""
    journal.add_criteria(journal.path_for(chat), "AMD",
                         [{"rule": "below", "level": 95}], DAY, thesis="Share gains")
    block = engine.criteria_block(chat)
    assert "exit rules" in block and "AMD" in block and "Share gains" in block


# ---------------------------------------------------------------- slow rules


def _quarters(*rows):
    """Quarters newest first from (end, revenue, gross_profit, operating_income)."""
    from stocks.data.earnings import Quarter

    return [Quarter(end=date.fromisoformat(end), revenue=rev, gross_profit=gp,
                    operating_income=op) for end, rev, gp, op in rows]


BOOK = _quarters(
    ("2026-09-30", 100.0, 38.0, 12.0),
    ("2026-06-30", 100.0, 39.0, 14.0),
    ("2026-03-31", 100.0, 45.0, 20.0),
    ("2025-12-31", 100.0, 45.0, 20.0),
    ("2025-09-30", 95.0, 44.0, 19.0),
)


def test_fundamental_and_event_rules_are_cleaned_too():
    assert journal.clean_rules([
        {"rule": "operating_margin_below", "level": "15", "quarters": 9},
        {"rule": "revenue_growth_below", "level": -5},        # shrinking is a level
        {"rule": "gross_margin_below", "level": 140},         # no margin past 100 %
        {"rule": "ceo_change", "level": 3},                   # an event has no level
    ]) == [
        {"rule": "operating_margin_below", "level": 15.0, "quarters": 4},
        {"rule": "revenue_growth_below", "level": -5.0, "quarters": 1},
        {"rule": "ceo_change"},
    ]


def test_a_fundamental_rule_needs_every_quarter_of_its_run_under_the_line():
    one = journal.measure_fundamental("gross_margin_below", 40, 1, BOOK)
    assert one == {"value": 38.0, "gap": -2.0, "met": True, "quarter_end": "2026-09-30"}
    assert journal.measure_fundamental("gross_margin_below", 40, 2, BOOK)["met"]
    assert not journal.measure_fundamental("gross_margin_below", 40, 3, BOOK)["met"]
    growth = journal.measure_fundamental("revenue_growth_below", 10, 1, BOOK)
    assert growth["value"] == pytest.approx(5.26, abs=0.01) and growth["met"]
    # A quarter without its year-ago twin cannot be judged at all.
    assert journal.measure_fundamental("revenue_growth_below", 10, 2, BOOK) is None
    assert journal.measure_fundamental("gross_margin_below", 40, 9, BOOK) is None


def _no_passages(ticker, since):
    raise AssertionError("no event rule here")


def _no_judge(rule, ticker, passages):
    raise AssertionError("nothing to judge")


def test_a_fundamental_rule_is_read_once_per_new_quarter(path):
    [rule] = journal.add_criteria(
        path, "AMD", [{"rule": "operating_margin_below", "level": 15, "quarters": 2}],
        DAY)
    asked = []

    def quarters_of(ticker):
        asked.append(ticker)
        return BOOK

    day = date(2026, 10, 30)
    fired = journal.check_slow(path, day, quarters_of=quarters_of,
                               passages_of=_no_passages, judge=_no_judge)
    assert [(r["id"], r["value"], r["quarters"]) for r in fired] == [(rule.id, 12.0, 2)]
    [entry] = journal.load(path)
    assert entry.state == "hit" and entry.snapshot["hit_value"] == 12.0
    assert entry.snapshot["quarter_end"] == "2026-09-30"
    # Met once: never read again, and the card reads it back from the snapshot.
    assert journal.check_slow(path, day + timedelta(days=100), quarters_of=quarters_of,
                              passages_of=_no_passages, judge=_no_judge) == []
    assert asked == ["AMD"]
    [row] = journal.measured(journal.load(path), {}, None)
    assert row["met"] and row["value"] == 12.0


def test_an_open_fundamental_rule_waits_for_the_next_quarter(path):
    journal.add_criteria(path, "AMD", [{"rule": "gross_margin_below", "level": 30}], DAY)
    asked = []

    def quarters_of(ticker):
        asked.append(ticker)
        return BOOK

    day = date(2026, 10, 30)
    for later in (0, 1, 30):
        assert journal.check_slow(path, day + timedelta(days=later),
                                  quarters_of=quarters_of, passages_of=_no_passages,
                                  judge=_no_judge) == []
    assert asked == ["AMD"]  # the 2026-09-30 quarter is read, the next one not out
    assert journal.fundamental_due(journal.load(path)[0], date(2026, 12, 20))
    [row] = journal.measured(journal.load(path), {}, None)
    assert row["state"] == "open" and row["gap_pct"] == 8.0


def _passage(text, day="2026-10-20", source="8-K (5.02)"):
    return {"source": source, "day": day, "text": text}


def test_an_event_rule_is_met_only_on_a_quote_its_passage_holds(path):
    [rule] = journal.add_criteria(path, "AMD", [{"rule": "ceo_change"}], DAY)
    passages = [
        _passage("Dividend declared.", day="2026-10-02"),               # no keyword
        _passage("Old news: the CEO resigned.", day="2026-09-01"),      # before the rule
        _passage("Lisa Su will step down as CEO on December 1."),
    ]
    calls = []

    def judge(rule_, ticker, shown):
        calls.append([p["text"] for p in shown])
        return {"met": True, "item": 0, "quote": "Lisa Su will  step down as CEO"}

    fired = journal.check_slow(path, date(2026, 10, 21), quarters_of=list,
                               passages_of=lambda t, since: passages, judge=judge)
    assert calls == [["Lisa Su will step down as CEO on December 1."]]
    assert fired[0]["id"] == rule.id
    assert fired[0]["quote"] == "Lisa Su will step down as CEO"
    assert fired[0]["source"] == "8-K (5.02)" and fired[0]["source_day"] == "2026-10-20"
    assert "8-K (5.02)" in journal.line_for(journal.load(path)[0])


def test_an_invented_quote_or_a_silent_model_fires_nothing(path):
    journal.add_criteria(path, "AMD", [{"rule": "dividend_cut"}], DAY)
    passages = [_passage("AMD suspends its dividend.", source="Reuters")]
    day = date(2026, 10, 21)

    def silent(rule, ticker, shown):
        return None

    assert journal.check_slow(path, day, quarters_of=list,
                              passages_of=lambda t, s: passages, judge=silent) == []
    # Nobody answered: nothing was stamped, the passage is judged next time.
    assert "checked" not in journal.load(path)[0].snapshot

    def invents(rule, ticker, shown):
        return {"met": True, "item": 0, "quote": "AMD cuts its dividend by half"}

    assert journal.check_slow(path, day, quarters_of=list,
                              passages_of=lambda t, s: passages, judge=invents) == []
    [entry] = journal.load(path)
    assert entry.state == "open" and len(entry.snapshot["seen"]) == 1
    # A passage judged once is not shown to the model again.
    assert journal.check_slow(path, day + timedelta(days=1), quarters_of=list,
                              passages_of=lambda t, s: passages, judge=_no_judge) == []


def test_a_failed_fetch_leaves_the_rule_for_the_next_card(path):
    journal.add_criteria(path, "AMD", [{"rule": "guidance_cut"},
                                       {"rule": "gross_margin_below", "level": 40}], DAY)

    def down(*args):
        raise TimeoutError("throttled")

    assert journal.check_slow(path, date(2026, 10, 21), quarters_of=down,
                              passages_of=down, judge=_no_judge) == []
    assert all("checked" not in e.snapshot for e in journal.load(path))


def test_slow_rules_read_as_words(path):
    journal.add_criteria(path, "AMD", [
        {"rule": "operating_margin_below", "level": 15, "quarters": 2},
        {"rule": "ceo_change"}], DAY)
    margin, ceo = journal.load(path)
    assert "2 quarters running" in journal.criterion_text(margin)
    assert "CEO" in journal.criterion_text(ceo)


def test_the_judge_reads_its_contract_and_asks_one_question_per_event(monkeypatch):
    from stocks.chat import exit_judge

    assert exit_judge.parse('{"met": true, "item": 1, "quote": "steps down"}') == {
        "met": True, "item": 1, "quote": "steps down"}
    assert exit_judge.parse("the CEO left") is None
    assert set(exit_judge.QUESTIONS) == set(journal.EVENT_RULES)
    asked = {}

    def complete(prefs, system, messages, timeout_s, *, spend_free, accept, **_kw):
        asked.update(system=system, text=messages[-1]["content"])
        return accept('{"met": false}')

    patch_engine(monkeypatch, "complete_attempts", complete)
    judge = exit_judge.make_judge({}, spend_free=lambda prefs: True)
    verdict = judge("dividend_cut", "AMD", [_passage("AMD suspends its dividend.")])
    assert verdict == {"met": False, "item": None, "quote": ""}
    assert "AMD" in asked["system"] and "[0] 8-K (5.02) 2026-10-20" in asked["text"]
    assert judge("moon", "AMD", [_passage("x")]) is None


def test_a_long_release_is_judged_on_the_stretch_that_says_it(path):
    journal.add_criteria(path, "AMD", [{"rule": "guidance_cut"}], DAY)
    # The words far apart are not a guidance cut; together, pages in, they are.
    scattered = "We reaffirm our guidance. " + "Filler. " * 200 + "Costs were lower."
    release = "Results. " * 600 + "We now lower our full-year guidance to 30 billion."
    shown = []

    def judge(rule, ticker, passages):
        shown.extend(passages)
        return {"met": False}

    journal.check_slow(path, date(2026, 10, 21), quarters_of=list,
                       passages_of=lambda t, s: [_passage(scattered),
                                                 _passage(release, source="8-K (2.02)")],
                       judge=judge)
    [passage] = shown
    assert passage["source"] == "8-K (2.02)"
    assert len(passage["text"]) == journal.EXCERPT_CHARS
    assert "lower our full-year guidance" in passage["text"]


@pytest.mark.parametrize(("left", "charged"), [(5, True), (3, True), (2, False),
                                               (0, False)])
def test_the_judge_never_takes_the_cards_free_units(monkeypatch, left, charged):
    from stocks.chat import daily
    from stocks.views import briefing

    assert daily.FREE_UNITS == 2
    patch_engine(monkeypatch, "free_left", lambda prefs: left)
    calls = []
    assert briefing.spend_for_judge({}, lambda p: calls.append(p) or True) is charged
    assert len(calls) == int(charged)


@pytest.mark.parametrize(("left", "charged"), [(400, True), (201, True),
                                               (200, False), (0, False)])
def test_a_judgement_nobody_asked_for_takes_the_pot_never_the_account(
    monkeypatch, left, charged
):
    """The night's rules and theses are charged to the shared free pot, and
    stop while half of it is left: the reader's own 30 stay theirs."""
    from stocks.views import briefing

    patch_engine(monkeypatch, "free_global_daily_cap", lambda: 400)
    patch_engine(monkeypatch, "free_global_left", lambda: left)
    pot = []
    patch_engine(monkeypatch, "spend_free_global", lambda p: pot.append(p) or True)
    patch_engine(monkeypatch, "spend_free_quota",
                 lambda *a: pytest.fail("charged to the account"))
    prefs: dict = {}
    assert briefing.spend_in_background(prefs) is charged
    assert len(pot) == int(charged) and prefs == {}


def test_regenerate_pays_its_judgements_from_the_account(monkeypatch):
    """The button has no limit of its own: a judge whose model keeps failing
    would drain the pot press after press. Pressed, the account pays."""
    from stocks.views import briefing

    assert briefing.judge_charge(False, None) is briefing.spend_in_background
    patch_engine(monkeypatch, "free_left", lambda prefs: 10)
    account = []
    charge = briefing.judge_charge(True, lambda p: account.append(p) or True)
    assert charge({}) and len(account) == 1


# ------------------------------------------------------------- thesis rules

PILLARS = ["Hyperscalers keep raising AI capex", "Data center revenue keeps growing"]


def _thesis(path, pillars=PILLARS, ticker="NVDA"):
    [rule] = journal.add_criteria(path, ticker,
                                  [{"rule": "thesis", "pillars": pillars}], DAY)
    return rule


def _theses(path, day, passages, judge, **kw):
    return journal.check_theses(path, day, passages_of=lambda t, since: passages,
                                judge=judge, **kw)


def test_a_thesis_rule_keeps_up_to_three_distinct_pillars(path):
    assert journal.clean_rules([{"rule": "thesis"}]) == []
    assert journal.clean_rules([{"rule": "thesis", "pillars": ["  ", 3]}]) == []
    [rule] = journal.clean_rules([{"rule": "thesis", "level": 5, "pillars": [
        "Capex grows", "capex grows", "Margins hold", "x" * 300, "Fourth"]}])
    assert rule["pillars"][:2] == ["Capex grows", "Margins hold"]
    assert len(rule["pillars"]) == 3 and len(rule["pillars"][2]) <= journal.MAX_PILLAR
    assert "level" not in rule
    entry = journal.load(path) or [_thesis(path)]
    assert "Hyperscalers keep raising AI capex" in journal.criterion_text(entry[0])


def test_a_quiet_day_asks_no_model_and_marks_the_noise_read(path):
    _thesis(path)
    noise = [_passage("NVIDIA stock jumps 4% in early trading", source="Yahoo"),
             _passage("Old: data center revenue fell", day="2026-09-01",
                      source="Reuters")]
    assert _theses(path, date(2026, 10, 21), noise, _no_judge) == []
    [entry] = journal.load(path)
    assert entry.snapshot["checked"] == "2026-10-21" and entry.state == "open"
    assert len(entry.snapshot["seen"]) == 1  # the old one is not this rule's
    # Read today already: not again on a Regenerate.
    assert _theses(path, date(2026, 10, 21), [_passage("Revenue guidance cut")],
                   _no_judge) == []


def test_damage_to_a_pillar_meets_the_rule_with_its_quote(path):
    rule = _thesis(path)
    news = [_passage("Microsoft cuts its capex plan for AI data centers by 20%",
                     source="Reuters"),
            _passage("NVIDIA price target raised at Morgan Stanley", source="Barron's")]
    shown = []

    def judge(ticker, pillars, passages):
        shown.extend(passages)
        return {"verdicts": [{"pillar": "A", "verdict": "damaged", "item": 0,
                              "quote": "Microsoft cuts its capex plan"}]}

    [row] = _theses(path, date(2026, 10, 21), news, judge)
    # A price target says nothing a pillar stands on: sieved out unasked.
    assert [p["source"] for p in shown] == ["Reuters"]
    assert row["id"] == rule.id and row["met"]
    assert row["pillar"] == PILLARS[0] and row["verdict"] == "damaged"
    assert row["quote"] == "Microsoft cuts its capex plan" and row["source"] == "Reuters"
    line = journal.line_for(journal.load(path)[0])
    assert "pillar damaged: Hyperscalers" in line
    [again] = journal.measured(journal.load(path), {}, None)
    assert again["pillar"] == PILLARS[0]


def test_one_watch_is_noise_the_same_worry_again_within_a_month_is_not(path):
    _thesis(path)

    def watch(pillar="B"):
        def judge(ticker, pillars, passages):
            return {"verdicts": [{"pillar": pillar, "verdict": "watch", "item": 0,
                                  "quote": passages[0]["text"][:20]}]}
        return judge

    day = date(2026, 10, 10)
    assert _theses(path, day, [_passage("Data center orders slip at one customer",
                                        day="2026-10-10")], watch()) == []
    [entry] = journal.load(path)
    assert entry.snapshot["watch"] == ["1:2026-10-10"]
    assert "watching since 2026-10-10: Data center" in journal.line_for(entry)
    # A watch on the other pillar is its own worry.
    assert _theses(path, day + timedelta(days=1),
                   [_passage("Capex plans paused at Meta", day="2026-10-11")],
                   watch("A")) == []
    # The first pillar again, 40 days on: the first watch has aged out.
    later = day + timedelta(days=40)
    assert _theses(path, later,
                   [_passage("Data center sales slow", day=later.isoformat())],
                   watch()) == []
    # And once more within the month: met, on the second watch.
    [row] = _theses(path, later + timedelta(days=5),
                    [_passage("Data center revenue misses", day="2026-11-24")], watch())
    assert row["verdict"] == "watch" and row["pillar"] == PILLARS[1]


def test_a_verdict_off_what_it_was_shown_is_dropped(path):
    _thesis(path)
    news = [_passage("Revenue for data center grew 50%", source="Reuters")]
    for bad in ({"pillar": "C", "verdict": "damaged", "item": 0, "quote": "Revenue"},
                {"pillar": "A", "verdict": "damaged", "item": 4, "quote": "Revenue"},
                {"pillar": "A", "verdict": "damaged", "item": 0, "quote": "revenue fell"},
                {"pillar": "A", "verdict": "fatal", "item": 0, "quote": "Revenue"}):
        assert journal._thesis_judged("NVDA", PILLARS, news,
                                      lambda *a, v=bad: {"verdicts": [v]}) == []
    # No model answered: nothing stamped, the passages wait for tomorrow.
    assert _theses(path, date(2026, 10, 21), news, lambda *a: None) == []
    assert "checked" not in journal.load(path)[0].snapshot


def test_a_round_asks_at_most_max_calls_the_longest_unread_first(path):
    for ticker in ("AMD", "NVDA", "TSM"):
        _thesis(path, ticker=ticker)
    asked = []

    def judge(ticker, pillars, passages):
        asked.append(ticker)
        return {"verdicts": []}

    news = [_passage("Data center revenue grows", source="Reuters")]
    _theses(path, date(2026, 10, 21), news, judge, max_calls=2)
    assert asked == ["AMD", "NVDA"]
    unread = [e.ticker for e in journal.load(path) if "checked" not in e.snapshot]
    assert unread == ["TSM"]
    _theses(path, date(2026, 10, 22), news, judge, max_calls=2)
    assert asked[2] == "TSM"


def test_a_thesis_rule_is_left_out_of_the_event_round(path):
    _thesis(path)
    assert journal.check_slow(path, date(2026, 10, 21), quarters_of=list,
                              passages_of=_no_passages, judge=_no_judge) == []


def test_the_thesis_judge_reads_its_contract(monkeypatch):
    from stocks.chat import exit_judge

    assert exit_judge.parse_thesis('{"verdicts": []}') == {"verdicts": []}
    assert exit_judge.parse_thesis("all noise") is None
    asked = {}

    def complete(prefs, system, messages, timeout_s, *, spend_free, accept, **_kw):
        asked.update(system=system, text=messages[-1]["content"])
        return accept('{"verdicts": [{"pillar": "B", "verdict": "watch", '
                      '"item": 0, "quote": "slip"}]}')

    patch_engine(monkeypatch, "complete_attempts", complete)
    judge = exit_judge.make_thesis_judge({}, spend_free=lambda prefs: True)
    got = judge("NVDA", PILLARS, [_passage("Orders slip")])
    assert got == {"verdicts": [{"pillar": "B", "verdict": "watch", "item": 0,
                                 "quote": "slip"}]}
    assert "B. Data center revenue keeps growing" in asked["system"]
    assert "[0] 8-K (5.02)" in asked["text"]
    assert judge("NVDA", [], [_passage("x")]) is None


def test_the_judges_are_told_which_company_the_symbol_is(monkeypatch):
    from stocks.chat import exit_judge

    assert exit_judge.named("JD", lambda t: "JD.com, Inc.") == "JD (JD.com, Inc.)"
    assert exit_judge.named("SAP", lambda t: "sap") == "SAP"
    assert exit_judge.named("JD", lambda t: 1 / 0) == "JD"
    assert exit_judge.named("JD", None) == "JD"
    asked = []

    def complete(prefs, system, messages, timeout_s, *, spend_free, accept, **_kw):
        asked.append(system)
        return accept('{"met": false}')

    patch_engine(monkeypatch, "complete_attempts", complete)
    name_of = {"JD": "JD.com, Inc."}.get
    exit_judge.make_judge({}, spend_free=lambda p: True, name_of=name_of)(
        "guidance_cut", "JD", [_passage("JD Sports trims guidance")])
    exit_judge.make_thesis_judge({}, spend_free=lambda p: True, name_of=name_of)(
        "JD", PILLARS, [_passage("JD Sports trims guidance")])
    assert all("JD (JD.com, Inc.)" in system for system in asked)
    assert all("other companies" in system for system in asked)


def test_the_route_serves_a_rule_whose_checks_keep_lists(book):
    journal.add_criteria(book.journal, "AMD", [
        {"rule": "ceo_change"}, {"rule": "thesis", "pillars": PILLARS}], DAY)
    journal.check_slow(book.journal, date(2026, 10, 21), quarters_of=list,
                       passages_of=lambda t, s: [_passage("Nothing to see")],
                       judge=_no_judge)
    _theses(book.journal, date(2026, 10, 21),
            [_passage("NVDA shares rise", source="Yahoo")], _no_judge)
    got = TestClient(fastapi_app).get("/v1/journal",
                                      params={"account": EMAIL, "type": "criterion"},
                                      headers=AUTH)
    assert got.status_code == 200
    snaps = {e["snapshot"]["rule"]: e["snapshot"] for e in got.json()["entries"]}
    assert snaps["thesis"]["pillars"] == PILLARS
    assert isinstance(snaps["ceo_change"]["seen"], list)


# ------------------------------------------------------- thesis, tried first


def test_a_thesis_tried_first_sifts_judges_and_writes_nothing(path):
    news = [_passage("NVIDIA price target raised at Morgan Stanley", source="Barron's"),
            _passage("Data center orders slip at one customer", day="2026-10-10",
                     source="Reuters"),
            _passage("Data center orders slip again at a second customer",
                     day="2026-10-14", source="Reuters")]

    def judge(ticker, pillars, passages):
        return {"verdicts": [
            {"pillar": "B", "verdict": "watch", "item": i,
             "quote": passages[i]["text"][:20]} for i in range(len(passages))]}

    out = journal.trial_thesis("NVDA", PILLARS, news, judge)
    assert out["passages"] == 3 and out["material"] == 2
    assert [s["source"] for s in out["shown"]] == ["Reuters", "Reuters"]
    assert out["judged"] and {v["pillar"] for v in out["verdicts"]} == {PILLARS[1]}
    # Watches on one pillar from two different days: the live rule would meet.
    assert out["would_meet"]["verdict"] == "watch"
    assert not path.exists()


def test_a_tried_thesis_with_one_watch_or_no_model_would_not_meet(path):
    one = [_passage("Data center orders slip at one customer", source="Reuters")]

    def watch(ticker, pillars, passages):
        return {"verdicts": [{"pillar": "B", "verdict": "watch", "item": 0,
                              "quote": "orders slip"}]}

    assert journal.trial_thesis("NVDA", PILLARS, one, watch)["would_meet"] is None
    silent = journal.trial_thesis("NVDA", PILLARS, one, lambda *a: None)
    assert not silent["judged"] and silent["shown"]
    quiet = journal.trial_thesis("NVDA", PILLARS, [], _no_judge)
    assert quiet["shown"] == [] and not quiet["judged"]


def test_many_holdings_write_once_and_an_unusable_one_writes_nothing(path, monkeypatch):
    saves = []
    real = journal._save
    monkeypatch.setattr(journal, "_save", lambda p, e: saves.append(1) or real(p, e))
    done = journal.add_criteria_many(path, [
        ("nvda", [{"rule": "thesis", "pillars": PILLARS}], "AI capex"),
        ("AMD", [{"rule": "drawdown_cost", "level": 150}], ""),
        ("MSFT", [{"rule": "below", "level": 300}, {"rule": "ceo_change"}], ""),
    ], DAY)
    assert [len(w) for w in done] == [1, 0, 2] and len(saves) == 1
    assert done[0][0].ticker == "NVDA" and done[0][0].evidence == "AI capex"
    assert {e.ticker for e in journal.criteria(journal.load(path))} == {"NVDA", "MSFT"}


# ---------------------------------------------------------------- buy rules


def test_a_buy_price_rule_can_be_a_ladder_of_tranches():
    got = journal.clean_rules([
        {"rule": "buy_below", "level": 250},
        {"rule": "buy_below", "level": 228},
        {"rule": "buy_below", "level": 250},  # the same level twice is one
        {"rule": "buy_below", "level": 200},
        {"rule": "buy_pe_fwd_below", "level": 25},
        {"rule": "buy_pe_fwd_below", "level": 20},  # other measures keep one
    ])
    assert [(r["rule"], r["level"]) for r in got] == [
        ("buy_below", 250.0), ("buy_below", 228.0), ("buy_below", 200.0),
        ("buy_pe_fwd_below", 20.0)]
    many = journal.clean_rules([{"rule": "buy_below", "level": 100 + i}
                                for i in range(journal.MAX_TRANCHES + 3)])
    assert len(many) == journal.MAX_TRANCHES


def test_a_ladder_lives_together_and_a_new_one_replaces_it_whole(tmp_path):
    path = tmp_path / "journal.json"
    first = journal.add_criteria(path, "lpla", [
        {"rule": "buy_below", "level": 250}, {"rule": "buy_below", "level": 228},
        {"rule": "buy_below", "level": 200}], DAY, "ladder")
    assert [e.subject for e in first] == [
        "criterion:LPLA:buy_below:250", "criterion:LPLA:buy_below:228",
        "criterion:LPLA:buy_below:200"]
    assert len(journal.criteria(journal.load(path), "LPLA", "buy")) == 3

    # Another measure on the same name leaves the ladder alone.
    journal.add_criteria(path, "LPLA", [{"rule": "buy_pe_fwd_below", "level": 18}], DAY)
    assert len(journal.criteria(journal.load(path), "LPLA", "buy")) == 4

    # A shorter ladder retires the tranche it dropped and relinks the kept one.
    second = journal.add_criteria(path, "LPLA", [
        {"rule": "buy_below", "level": 250}, {"rule": "buy_below", "level": 220}], DAY)
    live = journal.criteria(journal.load(path), "LPLA", "buy")
    assert sorted(e.snapshot.get("level") for e in live
                  if e.action == "buy_below") == [220.0, 250.0]
    assert any(e.action == "buy_pe_fwd_below" for e in live)
    gone = [e for e in journal.load(path) if e.state == "retired"]
    assert {e.snapshot["level"] for e in gone} == {250.0, 228.0, 200.0}
    assert all(e.links for e in gone)
    assert len(second) == 2


def test_a_legacy_single_buy_rule_is_replaced_by_a_ladder(tmp_path):
    path = tmp_path / "journal.json"
    [old] = journal.add_criteria(path, "GS", [{"rule": "buy_below", "level": 560}], DAY)
    entries = journal.load(path)
    entries[0] = replace(entries[0], subject="criterion:GS:buy_below")  # pre-ladder id
    journal._save(path, entries)
    journal.add_criteria(path, "GS", [{"rule": "buy_below", "level": 560},
                                      {"rule": "buy_below", "level": 520}], DAY)
    live = journal.criteria(journal.load(path), "GS")
    assert sorted(e.snapshot["level"] for e in live) == [520.0, 560.0]
    assert old.id not in {e.id for e in live}


def test_restoring_a_tranche_the_reader_retired_but_not_a_replaced_one(tmp_path):
    path = tmp_path / "journal.json"
    a, b = journal.add_criteria(path, "GS", [{"rule": "buy_below", "level": 560},
                                             {"rule": "buy_below", "level": 520}], DAY)
    assert journal.retire(path, b.id)
    assert journal.restore(path, b.id) is not None
    journal.add_criteria(path, "GS", [{"rule": "buy_below", "level": 500}], DAY)
    assert journal.restore(path, a.id) is None


def test_buy_rules_are_cleaned_like_their_exit_twins():
    assert journal.clean_rules([
        {"rule": "buy_below", "level": "80"},
        {"rule": "buy_drawdown_high", "level": 120},  # a drawdown past 100 %
        {"rule": "buy_gross_margin_above", "level": 40, "quarters": 9},
        {"rule": "buy_pe_fwd_below", "level": 25},
        {"rule": "buy_pe_fwd_below", "level": 0},  # no line, the 25 stands
    ]) == [
        {"rule": "buy_below", "level": 80.0},
        {"rule": "buy_gross_margin_above", "level": 40.0,
         "quarters": journal.MAX_QUARTERS},
        {"rule": "buy_pe_fwd_below", "level": 25.0},
    ]
    assert journal.clean_rules([{"rule": "buy_pe_fwd_below",
                                 "level": journal.MAX_PE + 1}]) == []
    assert journal.rule_side("buy_below") == "buy"
    assert journal.rule_side("below") == "exit"


def test_a_buy_price_rule_reads_as_its_exit_twin():
    prices = [100.0, 90.0, 80.0]
    assert journal.measure_rule("buy_below", 85.0, prices, None) == \
        journal.measure_rule("below", 85.0, prices, None)
    value, gap, met = journal.measure_rule("buy_drawdown_high", 15.0, prices, None)
    assert value == -20.0 and gap == -5.0 and met


def test_a_buy_fundamental_rule_is_met_when_every_quarter_reaches_it():
    met = journal.measure_fundamental("buy_gross_margin_above", 38.0, 2, BOOK)
    assert met == {"value": 38.0, "gap": 0.0, "met": True,
                   "quarter_end": "2026-09-30"}
    short = journal.measure_fundamental("buy_gross_margin_above", 39.0, 2, BOOK)
    assert short["gap"] == 1.0 and not short["met"]


def test_a_forward_loss_is_never_under_a_pe_line():
    assert journal.measure_value(25.0, {"pe_fwd": 20.0}) == \
        {"value": 20.0, "gap": -5.0, "met": True}
    assert journal.measure_value(25.0, {"pe_fwd": -4.0}) == \
        {"value": -4.0, "gap": None, "met": False}
    assert journal.measure_value(25.0, {}) is None


def test_buy_and_exit_rules_are_read_apart(path):
    journal.add_criteria(path, "AMD", [{"rule": "below", "level": 90}], DAY)
    journal.add_criteria(path, "NVDA", [{"rule": "buy_below", "level": 100},
                                        {"rule": "buy_pe_fwd_below", "level": 30}],
                         DAY)
    entries = journal.load(path)
    assert {e.ticker for e in journal.criteria(entries, side="exit")} == {"AMD"}
    assert {e.ticker for e in journal.criteria(entries, side="buy")} == {"NVDA"}
    exits = journal.criteria_status(entries, {"AMD"})
    assert [h["ticker"] for h in exits["holdings"]] == ["AMD"]
    assert exits["not_held"] == []
    buys = journal.entry_status(entries, {"AMD"})
    assert [(n["ticker"], n["held"]) for n in buys["names"]] == [("NVDA", False)]
    assert {r["rule"] for r in buys["names"][0]["rules"]} == \
        {"buy_below", "buy_pe_fwd_below"}
    assert all(r["side"] == "buy" for r in buys["names"][0]["rules"])
    assert buys["met"] == []


def test_the_route_restores_a_retired_rule(book, sign_in):
    [rule] = journal.add_criteria(book.journal, "AMD", [{"rule": "below", "level": 95}],
                                  DAY)
    session = sign_in(TestClient(fastapi_app), EMAIL)
    url = f"/v1/journal/criteria/{rule.id}/restore"
    assert session.post(url).status_code == 404  # still live
    assert session.delete(f"/v1/journal/criteria/{rule.id}").status_code == 204
    assert session.post(url).status_code == 204
    assert [e.id for e in journal.criteria(journal.load(book.journal))] == [rule.id]
    session.delete(f"/v1/journal/criteria/{rule.id}")
    journal.add_criteria(book.journal, "AMD", [{"rule": "below", "level": 80}], DAY)
    assert session.post(url).status_code == 409


# ------------------------------------------------------------------ coverage


def _held(ticker, weight, kind="stock", price=None):
    return {"ticker": ticker, "weight": weight, "kind": kind, "price": price}


def test_coverage_reads_each_holding_by_what_its_kind_needs(path):
    today = DAY + timedelta(days=40)
    journal.add_criteria(path, "AMD", [{"rule": "thesis", "pillars": ["AI share"]},
                                       {"rule": "below", "level": 90}], DAY)
    journal.add_criteria(path, "SNAP", [{"rule": "drawdown_high", "level": 30}], DAY)
    journal.add_criteria(path, "IWDA.AS", [{"rule": "drawdown_high", "level": 25}], DAY)
    journal.add_criteria(path, "NVDA", [{"rule": "buy_below", "level": 100}], DAY)
    got = journal.coverage(journal.load(path), [
        _held("SNAP", 0.1), _held("AMD", 0.4, price=100),
        _held("IWDA.AS", 0.3, kind="fund"), _held("NVDA", 0.2),
        _held("BTC-EUR", None, kind="crypto"),
    ], today)
    rows = {r["ticker"]: r for r in got["rows"]}
    # Heaviest first, the unpriced last.
    assert [r["ticker"] for r in got["rows"]] == ["AMD", "IWDA.AS", "NVDA", "SNAP",
                                                  "BTC-EUR"]
    assert (rows["AMD"]["status"], rows["AMD"]["missing"]) == ("ok", [])
    assert [r["family"] for r in rows["AMD"]["rules"]] == ["thesis", "price"]
    # A fund needs no thesis; a share with a floor alone lacks one.
    assert rows["IWDA.AS"]["status"] == "ok"
    assert (rows["SNAP"]["status"], rows["SNAP"]["missing"]) == ("gap", ["thesis"])
    # A buy zone is no exit rule.
    assert (rows["NVDA"]["status"], rows["NVDA"]["missing"]) == (
        "none", ["thesis", "price"])
    assert rows["BTC-EUR"]["status"] == "none"
    summary = got["summary"]
    assert summary["covered"] == pytest.approx(0.7)
    assert (summary["ok"], summary["gap"], summary["none"]) == (2, 1, 2)
    assert summary["no_buy"] == 4


def test_coverage_flags_rules_due_a_second_look(path):
    old = DAY - timedelta(days=journal.THESIS_STALE_DAYS + 1)
    journal.add_criteria(path, "AMD", [{"rule": "thesis", "pillars": ["A"]}], old)
    journal.add_criteria(path, "AMD", [{"rule": "below", "level": 60},
                                       {"rule": "weight_above", "level": 10}], DAY)
    journal.add_criteria(path, "SNAP", [{"rule": "thesis", "pillars": ["B"]},
                                        {"rule": "below", "level": 8},
                                        {"rule": "weight_above", "level": 10}], DAY)
    got = journal.coverage(journal.load(path), [
        _held("AMD", 0.04, price=95), _held("SNAP", 0.06, price=10)], DAY)
    rows = {r["ticker"]: r for r in got["rows"]}
    assert {r["rule"]: r.get("flag") for r in rows["AMD"]["rules"]} == {
        "thesis": "old", "below": "drift", "weight_above": "cap"}
    assert rows["AMD"]["status"] == "review"
    # 10 % cap on a 6 % position and a floor 20 % under: nothing to review.
    assert rows["SNAP"]["status"] == "ok"
    assert not any(r.get("flag") for r in rows["SNAP"]["rules"])


def test_coverage_puts_a_met_rule_first_and_counts_the_retired(path):
    [floor, thesis] = journal.add_criteria(
        path, "AMD", [{"rule": "below", "level": 90},
                      {"rule": "thesis", "pillars": ["A"]}], DAY)
    saved = journal.load(path)
    saved = [replace(e, state="hit") if e.id == floor.id else e for e in saved]
    journal._save(path, saved)
    [gone] = journal.add_criteria(path, "AMD", [{"rule": "ceo_change"}], DAY)
    journal.retire(path, gone.id)
    [row] = journal.coverage(journal.load(path), [_held("AMD", 1.0)], DAY)["rows"]
    assert (row["status"], row["retired"]) == ("hit", 1)
    assert {r["id"] for r in row["rules"]} == {floor.id, thesis.id}


def test_coverage_takes_a_rule_on_another_line_of_the_company(companies, path):
    journal.add_criteria(path, "SAP", [{"rule": "thesis", "pillars": ["Cloud"]},
                                       {"rule": "below", "level": 150}], DAY)
    [row] = journal.coverage(journal.load(path),
                             [_held("SAP.DE", 1.0, price=400)], DAY)["rows"]
    assert row["status"] == "ok"
    # A level is its own line's currency: no drift read across lines.
    assert [r["ticker"] for r in row["rules"]] == ["SAP", "SAP"]
    assert not any(r.get("flag") for r in row["rules"])


def test_the_coverage_route_weighs_the_book(book, monkeypatch):
    import pandas as pd

    table = pd.DataFrame({"shares": [10.0, 5.0], "cost": [800.0, 500.0],
                          "value": [900.0, 100.0], "ccy": ["USD", "EUR"]},
                         index=["AMD", "BTC-EUR"])
    patch_loaders(monkeypatch, "positions_table", lambda db, mtime, ccy: table)
    patch_loaders(monkeypatch, "spot_rates", lambda ccys, ccy: {"USD": 0.9, "EUR": 1.0})
    journal.add_criteria(book.journal, "AMD", [{"rule": "below", "level": 50}], DAY)
    body = TestClient(fastapi_app).get(
        "/v1/journal/coverage", params={"account": EMAIL}, headers=AUTH).json()
    assert [(r["ticker"], r["kind"], r["status"]) for r in body["rows"]] == [
        ("AMD", "stock", "gap"), ("BTC-EUR", "crypto", "none")]
    assert body["rows"][0]["weight"] == pytest.approx(0.9)
    # 900 € over 10 shares at 0.9 €/$ is $100, twice the $50 floor.
    assert body["rows"][0]["rules"][0]["flag"] == "drift"
    assert body["summary"]["holdings"] == 2
