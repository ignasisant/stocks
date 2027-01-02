"""Ledger edits asked for in the chat: proposed, approved, journalled, undone.

The classifier is stubbed to hear a given `Action` (what it can parse is
pinned at the end); everything after it is real — `chat/book.py` finds the
rows and plans the edit, the engine files the proposal, the approval commits
it through `stocks.portfolio.edits` under the plan's token, and the undo takes
it back through the same journal the portfolio API uses.

The Grifols book of test_api_edits.py: DEGIRO's sale under the ISIN, IBKR's
buy at the carried basis under the symbol — a move nothing paired. Labels
resolve through a dict, so nothing here touches the network.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from stocks import accounts, identity
from stocks.api.app import app as fastapi_app
from stocks.chat import book, conversations, engine, tools
from stocks.chat.tools import Action
from stocks.portfolio import edits
from stocks.portfolio.ledger import Transaction, add, add_many, all_transactions
from tests.patching import patch_engine

EMAIL = "holder@example.com"
PREFS = {"currency": "EUR", "chat_skills_mode": "off"}

BOOK = [
    Transaction("2024-03-01", "ES0171996087", "buy", 100, 8.0, "EUR", 2.0,
                "degiro GRIFOLS"),
    Transaction("2026-08-06", "ES0171996087", "sell", 100, 12.0, "EUR", 0.0,
                "degiro GRIFOLS"),
    Transaction("2026-08-20", "GRF.MC", "buy", 100, 8.02, "EUR", 0.0, "ibkr"),
]
SYMBOLS = {"ES0171996087": "GRF.MC", "GRF": "GRF.MC"}
MOVE = Action("mark_transfer", "GRF.MC", {"broker": "degiro", "to_broker": "ibkr"})


class Provider:
    """Answers anything; a book action must never get as far as asking it."""

    needs_key = False
    domain = None
    id = "fake"
    label = "Fake"
    models = ("fake-1",)
    default_model = "fake-1"

    def stream(self, api_key, model, system, messages):
        yield "Model answer."

    def complete(self, api_key, model, system, messages):
        return "Model answer."

    def available(self):
        return True


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(book, "resolver", lambda: lambda s: SYMBOLS.get(s, s))
    patch_engine(monkeypatch, "attempts", lambda prefs: [(Provider(), "k", "fake-1")])
    monkeypatch.setattr(engine.market, "lookup_for", lambda *a, **k: [])
    # The questions say a label as given unless a test names it: the name
    # sources (profiles, EDGAR) differ between a checkout and CI.
    monkeypatch.setattr(identity, "company_name", lambda ticker, watchlist: None)


@pytest.fixture
def hears(monkeypatch):
    """Make the classifier hear `act` in the next message, and only that one."""

    def install(act):
        heard = iter([act])
        monkeypatch.setattr(tools, "maybe_action", lambda text: True)
        monkeypatch.setattr(tools, "detect", lambda *a, **k: next(heard, None))

    return install


@pytest.fixture
def account(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist: []\n")
    paths.prefs.write_text(json.dumps(PREFS))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    add_many(BOOK, paths.db)
    return paths


@pytest.fixture(autouse=True)
def closes(monkeypatch) -> dict:
    """(ticker, day) -> (close, split factor since) for `book.market_close`.

    Empty, the market cannot say and any price goes through — as offline.
    """
    quotes: dict = {}
    monkeypatch.setattr(book, "market_close",
                        lambda ticker, day, currency: quotes.get((ticker, day)))
    return quotes


@pytest.fixture
def signed_in(sign_in):
    return sign_in(TestClient(fastapi_app), EMAIL)


def actions(account) -> list[str]:
    return [t.action for t in all_transactions(account.db)]


# ------------------------------------------------------------- the drawer


def run(message=None, resume=None) -> dict:
    body: dict = {
        "threadId": "", "runId": "run-1", "state": {}, "tools": [],
        "forwardedProps": {"lang": "en"},
        "messages": ([{"id": "m1", "role": "user", "content": message}]
                     if message is not None else []),
    }
    if resume is not None:
        body["resume"] = resume
    return body


def events(body: str) -> list[dict]:
    # A run's events carry an `id:` line first, for a reader to resume from.
    blocks = [b.strip() for b in body.split("\n\n")]
    return [json.loads(b[b.index("data: ") + len("data: "):]) for b in blocks
            if b and not b.startswith(":")]


def ask(signed_in, hears, act) -> tuple[list[dict], dict]:
    hears(act)
    stream = events(signed_in.post("/v1/chat/runs", json=run("arregla grifols")).text)
    (end,) = [e for e in stream if e["type"] in ("RUN_FINISHED", "RUN_ERROR")]
    return stream, end


def answer(signed_in, pid, approved=True) -> list[dict]:
    entry = {"interruptId": pid, "status": "resolved",
             "payload": {"approved": approved}}
    return events(signed_in.post("/v1/chat/runs", json=run(resume=[entry])).text)


def fill(signed_in, pid, form) -> list[dict]:
    entry = {"interruptId": pid, "status": "resolved",
             "payload": {"approved": True, "form": form}}
    return events(signed_in.post("/v1/chat/runs", json=run(resume=[entry])).text)


SALE_SAID = Action("add_transaction", "GRF.MC",
                   {"trade": "sell", "price": 13.0, "date": "2026-10-09"})


def test_a_trade_missing_a_figure_opens_a_form_then_the_trade_to_confirm(
    account, signed_in, hears
):
    """Rated in prod: "he vendido sentinel one a 26.51 el viernes" was asked
    "buy or sale?" in words. Now the side, price and day said come preset in a
    form, Review plans the trade, and the same card asks Confirm on it."""
    stream, end = ask(signed_in, hears, SALE_SAID)
    offer = end["result"]["proposal"]
    assert offer["state"] == "pending" and offer["book"]["fill"]["trade"] == "sell"
    assert end["outcome"]["interrupts"][0]["id"] == offer["id"]
    text = "".join(e["delta"] for e in stream if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "sell" in text and "buy or a sale" not in text and "how many shares" in text
    (shown,) = [e for e in stream if e["type"] == "ACTIVITY_SNAPSHOT"]
    assert shown["messageId"] == f"form_{offer['id']}"
    (data,) = [m["updateDataModel"]["value"] for m in shown["content"]["messages"]
               if "updateDataModel" in m]
    assert data["form"] == {"trade": "sell", "quantity": "", "price": "13",
                            "date": "2026-10-09"}
    # The parcels still held, FIFO, for the live "how it leaves you" figures:
    # the degiro lot was sold, the ibkr one stays.
    assert data["position"] == {"lots": [[100, 8.02]]}

    half = fill(signed_in, offer["id"], {**data["form"]})
    assert half[-1]["type"] == "RUN_ERROR"
    assert half[-1]["code"] == "chat.book_fill_missing"

    planned = fill(signed_in, offer["id"], {**data["form"], "quantity": "50"})
    end = planned[-1]
    assert end["type"] == "RUN_FINISHED"
    asked = end["result"]["proposal"]
    assert asked["id"] == offer["id"] and asked["state"] == "pending"
    assert asked["book"]["ops"] and "fill" not in asked["book"]
    assert end["outcome"]["interrupts"][0]["id"] == offer["id"]
    (diff,) = [e for e in planned if e["type"] == "ACTIVITY_SNAPSHOT"]
    assert diff["messageId"] == f"diff_{offer['id']}"
    assert len(all_transactions(account.db)) == 3

    # Review pressed again because its answer was lost: the trade it became
    # has not been seen, so nothing is booked.
    review = {"interruptId": offer["id"], "status": "resolved", "payload": {
        "approved": True, "form": {**data["form"], "quantity": "50"}}}
    again = signed_in.post("/v1/chat/runs", json=run(resume=[review]))
    assert again.status_code == 409
    assert len(all_transactions(account.db)) == 3

    done = answer(signed_in, offer["id"])
    assert done[-1]["result"]["proposal"]["state"] == "done"
    added = all_transactions(account.db)[-1]
    assert (added.action, added.quantity, added.price, added.date) == (
        "sell", 50, 13.0, "2026-10-09")


def test_a_filled_form_the_book_refuses_says_why_and_stays_open(
    account, signed_in, hears
):
    _, end = ask(signed_in, hears, SALE_SAID)
    pid = end["result"]["proposal"]["id"]
    form = {"trade": "sell", "quantity": "500", "price": "13", "date": "2026-10-09"}
    refused = fill(signed_in, pid, form)
    assert refused[-1]["type"] == "RUN_ERROR"
    assert not refused[-1]["code"].startswith("chat.")  # the book's own words
    ok = fill(signed_in, pid, {**form, "quantity": "100"})
    assert ok[-1]["result"]["proposal"]["book"]["ops"]


def test_a_price_far_from_the_close_is_refused_and_the_form_stays(
    account, signed_in, hears, closes
):
    """Rated in prod: an Oracle sale "at 20000" was planned as typed."""
    closes[("GRF.MC", "2026-10-09")] = (12.6, 1.0)
    _, end = ask(signed_in, hears, SALE_SAID)
    pid = end["result"]["proposal"]["id"]
    form = {"trade": "sell", "quantity": "50", "price": "20000",
            "date": "2026-10-09"}
    refused = fill(signed_in, pid, form)
    assert refused[-1]["type"] == "RUN_ERROR"
    assert refused[-1]["code"] == ("20000 EUR doesn't fit: GRF.MC closed at "
                                   "12.6 EUR on 2026-10-09. Check the price.")
    ok = fill(signed_in, pid, {**form, "price": "13"})
    assert ok[-1]["result"]["proposal"]["book"]["ops"]
    assert len(all_transactions(account.db)) == 3


def test_a_whole_trade_at_an_unreal_price_comes_back_as_the_form(
    account, signed_in, hears, closes
):
    closes[("GRF.MC", "2026-10-09")] = (12.6, 1.0)
    stream, end = ask(signed_in, hears, replace(SALE_SAID, args={
        **SALE_SAID.args, "quantity": 50.0, "price": 1300.0}))
    offer = end["result"]["proposal"]
    assert offer["book"]["fill"]["price"] == 1300.0
    text = "".join(e["delta"] for e in stream if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "doesn't fit" in text
    (shown,) = [e for e in stream if e["type"] == "ACTIVITY_SNAPSHOT"]
    assert shown["messageId"] == f"form_{offer['id']}"


@pytest.mark.parametrize("price, quote, fits", [
    (13.0, (12.6, 1.0), True),
    (6.5, (12.6, 1.0), True),      # half the close: a wild day, not a typo
    (5.0, (12.6, 1.0), False),
    (126.0, (12.6, 10.0), True),   # paid before a 10:1 split, at face value
    (300.0, (12.6, 10.0), False),
    (20000.0, None, True),         # a market that cannot say lets it through
])
def test_how_far_a_price_may_sit_from_the_close(account, price, quote, fits):
    act = Action("add_transaction", "GRF.MC", {
        "trade": "buy", "quantity": 1.0, "price": price, "date": "2026-10-09"})
    drafted = book.draft(act, db=account.db, translate=lambda k, **kw: k,
                         resolve=SYMBOLS.get,
                         market=lambda ticker, day, currency: quote)
    assert (drafted.book is not None) is fits
    assert (drafted.text == "chat.book_price_off") is not fits


def test_a_whole_sale_without_a_price_opens_the_form_with_every_share(
    account, signed_in, hears
):
    """Rated locally: "he vendido oracle" was read as a sale of everything and
    asked "¿a qué precio?" in words. Now it is the trade form, the shares the
    book holds preset, and Review books it as the reported sale it is."""
    stream, end = ask(signed_in, hears, Action("close_position", "GRF.MC", {}))
    offer = end["result"]["proposal"]
    assert offer["kind"] == "close_position" and offer["state"] == "pending"
    (shown,) = [e for e in stream if e["type"] == "ACTIVITY_SNAPSHOT"]
    (data,) = [m["updateDataModel"]["value"] for m in shown["content"]["messages"]
               if "updateDataModel" in m]
    assert data["form"]["trade"] == "sell" and data["form"]["quantity"] == "100"
    assert data["form"]["price"] == ""

    planned = fill(signed_in, offer["id"], {**data["form"], "price": "13",
                                            "date": "2026-10-09"})
    asked = planned[-1]["result"]["proposal"]
    assert asked["kind"] == "add_transaction" and asked["book"]["ops"]
    answer(signed_in, offer["id"])
    added = all_transactions(account.db)[-1]
    assert (added.ticker, added.action, added.quantity, added.price) == (
        "GRF.MC", "sell", 100, 13.0)


def test_the_form_answered_in_words_is_put_away(account, signed_in, hears):
    _, end = ask(signed_in, hears, SALE_SAID)
    pid = end["result"]["proposal"]["id"]
    _, again = ask(signed_in, hears, replace(SALE_SAID, args={
        **SALE_SAID.args, "quantity": 100.0}))
    assert again["result"]["proposal"]["book"]["ops"]
    stored = [e.get("proposal") for e in conversations.load_chat(account.chat)]
    (old,) = [o for o in stored if o and o["id"] == pid]
    assert old["state"] == "cancelled"


def test_headless_a_missing_figure_is_asked_in_words(account, hears):
    hears(SALE_SAID)
    asked = typed(account, "he vendido grifols a 13 el viernes")
    assert asked.proposal is None
    assert asked.text == ("Para apuntar la venta de GRF.MC me falta saber "
                          "cuántas acciones.")


def test_a_move_is_proposed_with_its_impact_and_nothing_is_written(
    account, signed_in, hears
):
    before = all_transactions(account.db)
    stream, end = ask(signed_in, hears, MOVE)
    assert end["type"] == "RUN_FINISHED"
    assert end["outcome"]["interrupts"][0]["reason"] == "confirm_action"
    offer = end["result"]["proposal"]
    assert offer["kind"] == "mark_transfer" and offer["state"] == "pending"
    assert offer["book"]["token"] and offer["book"]["ops"]
    assert offer["book"]["impact"]["realized"] == {"2026": {"EUR": -398.0}}
    text = "".join(e["delta"] for e in stream if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "-398.00 EUR" in text
    # A diff surface, never the watchlist form: a planned edit is not edited.
    (shown,) = [e for e in stream if e["type"] == "ACTIVITY_SNAPSHOT"]
    assert shown["messageId"] == f"diff_{offer['id']}"
    labels = [c.get("label") for m in shown["content"]["messages"]
              for c in m.get("updateComponents", {}).get("components", [])]
    assert "Realized gain 2026" in labels
    assert all_transactions(account.db) == before


def test_approved_it_is_journalled_and_undo_puts_the_book_back(
    account, signed_in, hears
):
    before = all_transactions(account.db)
    _, end = ask(signed_in, hears, MOVE)
    pid = end["result"]["proposal"]["id"]

    done = answer(signed_in, pid)
    assert done[-1]["type"] == "RUN_FINISHED"
    assert done[-1]["result"]["proposal"]["state"] == "done"
    assert set(actions(account)) == {"buy", "transfer_out", "transfer_in"}
    (change,) = edits.history(account.db)
    assert change.source == "chat"
    assert done[-1]["result"]["proposal"]["book"]["change"] == change.id

    undone = signed_in.post(f"/v1/chat/proposals/{pid}/undo")
    assert undone.status_code == 200
    assert undone.json()["proposal"]["state"] == "undone"
    assert all_transactions(account.db) == before
    # The thread says so, under the turn that still says it was done.
    last = conversations.load_chat(account.chat)[-1]
    assert last["action"] == "undo_change"
    assert signed_in.post(f"/v1/chat/proposals/{pid}/undo").status_code == 409
    assert signed_in.post("/v1/chat/proposals/nope/undo").status_code == 404


def test_a_fund_switch_asked_for_is_marked_on_both_rows_and_undone(
    account, signed_in, hears, monkeypatch
):
    from stocks.portfolio import traspasos

    monkeypatch.setattr(traspasos, "kind", lambda t, fetch=False: t.startswith("0P"))
    add_many([
        Transaction("2020-01-02", "0PCOBAS.F", "buy", 100, 10.0, "EUR", 0.0, "myinv"),
        Transaction("2024-03-01", "0PCOBAS.F", "sell", 100, 15.0, "EUR", 0.0, "myinv"),
        Transaction("2024-03-05", "0PMAGAL.F", "buy", 50, 30.0, "EUR", 0.0, "myinv"),
    ], account.db)
    before = all_transactions(account.db)
    _, end = ask(signed_in, hears,
                 Action("mark_fund_switch", "0PCOBAS.F", {"to": "0PMAGAL.F"}))
    offer = end["result"]["proposal"]
    assert offer["kind"] == "mark_fund_switch" and offer["state"] == "pending"
    answer(signed_in, offer["id"])
    marked = [t for t in all_transactions(account.db) if traspasos.key(t)]
    assert [(t.ticker, t.action) for t in marked] == [
        ("0PCOBAS.F", "sell"), ("0PMAGAL.F", "buy")]
    assert signed_in.post(f"/v1/chat/proposals/{offer['id']}/undo").status_code == 200
    assert all_transactions(account.db) == before


def test_a_book_that_moved_since_the_proposal_refuses_it(account, signed_in, hears):
    _, end = ask(signed_in, hears, MOVE)
    pid = end["result"]["proposal"]["id"]
    add(Transaction("2026-09-01", "SAN.MC", "buy", 10, 4.0, "EUR"), account.db)
    stream = answer(signed_in, pid)
    assert stream[-1]["type"] == "RUN_ERROR"
    assert stream[-1]["code"] == "chat.book_stale"
    assert "transfer_out" not in actions(account)
    assert edits.history(account.db) == []


def test_cancelled_nothing_changes(account, signed_in, hears):
    before = all_transactions(account.db)
    _, end = ask(signed_in, hears, MOVE)
    stream = answer(signed_in, end["result"]["proposal"]["id"], approved=False)
    assert stream[-1]["result"]["proposal"]["state"] == "cancelled"
    assert all_transactions(account.db) == before


def test_a_watchlist_proposal_has_nothing_to_undo(account, signed_in, hears):
    _, end = ask(signed_in, hears, Action("favorite", "AAPL", {}))
    pid = end["result"]["proposal"]["id"]
    answer(signed_in, pid)
    assert signed_in.post(f"/v1/chat/proposals/{pid}/undo").status_code == 409


def test_a_listing_asks_nothing(account, signed_in, hears):
    stream, end = ask(signed_in, hears, Action("show_transactions", "GRF.MC",
                                               {"broker": "degiro"}))
    assert "proposal" not in end["result"]
    text = "".join(e["delta"] for e in stream if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert text.startswith("2 recorded trades:")


# ------------------------------------------------------------- Headless


def typed(account, message: str) -> engine.Reply:
    return engine.answer(prefs=dict(PREFS), prefs_path=account.prefs,
                         chat_path=account.chat, watchlist=account.watchlist,
                         db=account.db, message=message, lang="es")


def test_headless_a_ledger_edit_waits_for_a_typed_yes(account, hears):
    """A headless caller acts on watchlist requests at once; the book it only touches
    once the reader writes "sí" under the question."""
    hears(Action("delete_transactions", "GRF.MC", {"broker": "ibkr"}))
    asked = typed(account, "borra la compra de grifols en ibkr")
    assert asked.proposal and asked.proposal["state"] == "pending"
    assert asked.text.endswith("Responde «sí» para aplicarlo o «no» para dejarlo.")
    assert len(all_transactions(account.db)) == 3

    done = typed(account, "sí")
    assert done.proposal and done.proposal["state"] == "done"
    assert [t.note for t in all_transactions(account.db)] == ["degiro GRIFOLS"] * 2
    (change,) = edits.history(account.db)
    assert change.source == "chat"


def test_headless_a_no_leaves_the_book_alone(account, hears):
    hears(Action("delete_transactions", "GRF.MC", {"broker": "ibkr"}))
    typed(account, "borra la compra de grifols en ibkr")
    said = typed(account, "no")
    assert said.proposal and said.proposal["state"] == "cancelled"
    assert len(all_transactions(account.db)) == 3


def test_a_sale_told_over_several_messages_becomes_one_proposal(
        account, monkeypatch):
    """Rated down in prod: "vendí SentinelOne", then the shares and the price
    on their own, then "sí" — and the model kept asking for it "in one
    sentence". The short follow-up reaches the classifier with the turns above
    it, which is what lets it name the company the message never says."""
    heard = iter([Action("add_transaction", "GRF.MC", {"trade": "sell"}),
                  Action("add_transaction", "GRF.MC",
                         {"trade": "sell", "quantity": 100.0, "price": 12.5})])
    contexts: list[str] = []

    def detect(provider, key, message, context="", **kw):
        contexts.append(context)
        return next(heard, None)

    monkeypatch.setattr(tools, "detect", detect)
    asked = typed(account, "Ayer vendí Grifols")
    assert asked.proposal is None and "GRF.MC" in asked.text

    offered = typed(account, "100 a 12,5")
    assert offered.proposal and offered.proposal["state"] == "pending"
    assert "Earlier in this conversation" in contexts[-1]
    assert "User: Ayer vendí Grifols" in contexts[-1]


def test_the_side_of_a_trade_is_read_from_the_words():
    assert tools.trade_said("he vendido sentinel one a 26.51 el viernes") == "sell"
    assert tools.trade_said("es venta 100 acciones") == "sell"
    assert tools.trade_said("I bought 10 AAPL") == "buy"
    assert tools.trade_said("compré 10") == "buy"
    assert tools.trade_said("vendí X para comprar Y") is None
    assert tools.trade_said("apunta 100 S a 26") is None


def test_the_trade_form_reads_only_whole():
    form = {"trade": "sell", "quantity": "100", "price": "26,51", "date": "2026-10-09"}
    assert tools.trade_args(form) == {"trade": "sell", "quantity": 100.0,
                                      "price": 26.51, "date": "2026-10-09"}
    for gap in ({"trade": ""}, {"quantity": "0"}, {"price": "x"},
                {"date": "viernes"}, {"trade": "dividend"}):
        assert tools.trade_args({**form, **gap}) is None


def test_a_reply_under_an_open_trade_form_continues_it():
    form = {"role": "assistant", "content": "¿Cuántas?", "action": "add_transaction",
            "proposal": {"state": "pending", "book": {"fill": {}}}}
    assert tools.continues("100", [{"role": "user", "content": "vendí S"}, form])


def test_a_short_reply_continues_only_an_action_request():
    asked = [{"role": "user", "content": "apunta una venta de S"},
             {"role": "assistant", "content": "¿Cuántas?",
              "action": "add_transaction"}]
    assert tools.continues("100 a 26,17", asked)
    # The app's own question is enough, whatever the user said before it.
    assert tools.continues("sí", [{"role": "user", "content": "S"}, asked[1]])
    # A proposal on screen is answered by its own path, not re-parsed.
    shown = {**asked[1], "proposal": {"state": "pending"}}
    assert not tools.continues("vale", [{"role": "user", "content": "hola"}, shown])
    assert not tools.continues("gracias", [{"role": "user", "content": "¿qué tal NVDA?"},
                                           {"role": "assistant", "content": "Bien."}])
    long = "y ya que estamos explícame bien qué es el ratio PEG y por qué falla"
    assert not tools.continues(long, asked)


def test_earlier_turns_are_cut_and_labelled():
    turns = [{"role": "user", "content": "a" * 900},
             {"role": "assistant", "content": "  two\n words "}]
    text = tools.earlier_turns(turns)
    assert text.splitlines() == ["Earlier in this conversation (oldest first):",
                                 "User: " + "a" * 300, "Assistant: two words"]
    assert tools.earlier_turns([]) == ""


# ------------------------------------------------------------- the reading


def test_the_classifier_reply_is_read_into_selectors():
    act = tools.parse_action(json.dumps({
        "action": "edit_transaction", "ticker": "grf", "broker": "DeGiro",
        "date": "2026-08-06", "ids": ["#2", 2, "x"], "new_price": "12,5",
        "currency": "eur", "since": "ayer",
    }))
    assert act == Action("edit_transaction", "GRF", {
        "broker": "degiro", "date": "2026-08-06", "ids": [2],
        "new_price": 12.5, "currency": "EUR",
    })


def test_a_ledger_tool_that_needs_a_company_refuses_a_reply_without_one():
    assert tools.parse_action('{"action": "rename_security", "to": "GRF.MC"}') is None
    assert tools.parse_action('{"action": "undo_change"}') == Action(
        "undo_change", "", {})


# ------------------------------------------------------------- closing


# Revolut booked the fee inside the coins bought, so a sale of everything
# left 1% behind — the CAT-EUR leftover a reader asked the chat to remove. Sold
# at a price that makes it five euros: one worth cents closes by itself
# (`portfolio.dust`), and there is nothing to ask for.
DUST = [
    Transaction("2025-05-10", "CAT-EUR", "buy", 44471331.2889, 1.1243198382163106e-05,
                "EUR", 4.95, "revolut crypto CAT"),
    Transaction("2026-06-18", "CAT-EUR", "sell", 44031065.1091,
                1.1326094400949036e-05, "EUR", 0.0, "revolut crypto CAT"),
]


def _translate(key, **kw):
    from stocks.i18n import translate

    return translate(key, "en", **kw)


def test_closing_a_revolut_leftover_takes_the_fee_coins_off_the_buy(tmp_path):
    # The CAT-EUR case: the 440,266 coins left are the ones the 4.95 € fee
    # took, booked into the buy by an older import. Fixing the buy also takes
    # the fee out of the cost twice over; booking a sale would invent one.
    db = tmp_path / "book.db"
    add_many(DUST, db)
    drafted = book.draft(Action("close_position", "CAT-EUR", {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    (op,) = drafted.book["ops"]
    assert op["op"] == "update"
    assert op["fields"]["quantity"] == DUST[1].quantity
    assert op["fields"]["note"] == "revolut crypto CAT net"
    impact = drafted.book["impact"]
    assert impact["positions"] == [1, 0]
    assert impact["held"][0]["after"] == 0


def test_a_leftover_worth_cents_is_already_closed(tmp_path):
    # The same coins at the price they were really sold at: 0.50 € left.
    db = tmp_path / "book.db"
    cents = [DUST[0], replace(DUST[1], price=DUST[1].price / 10)]
    add_many([replace(t, note="kraken CAT") for t in cents], db)
    drafted = book.draft(Action("close_position", "CAT-EUR", {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    assert drafted.book is None
    assert drafted.text == "The book holds no CAT-EUR any more — nothing to close."


CHILL = [replace(t, ticker="CHILLGUY-EUR", note="revolut crypto CHILLGUY")
         for t in DUST]


@pytest.mark.parametrize("said", ["CHILL", "CHILL GUY", "chillguy"])
def test_closing_reads_a_coin_by_the_name_the_reader_says(tmp_path, said):
    # Prod 2026-10-28: "elimina el euro que queda de chill guy" reached the
    # tool as CHILL, and the card asked "which one?" with CHILLGUY-EUR the
    # only candidate. One held symbol starting that way is the one meant.
    db = tmp_path / "book.db"
    add_many(CHILL, db)
    drafted = book.draft(Action("close_position", said.upper(), {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    (op,) = drafted.book["ops"]
    assert op["op"] == "update" and drafted.book["impact"]["positions"] == [1, 0]


def test_closing_still_asks_when_two_held_symbols_start_that_way(tmp_path):
    db = tmp_path / "book.db"
    add_many([*CHILL, Transaction("2025-05-10", "CHILLHOUSE-EUR", "buy", 10.0,
                                  1.0, "EUR", 0.0, "revolut crypto CHILLHOUSE")], db)
    drafted = book.draft(Action("close_position", "CHILL", {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    assert drafted.book is None and "CHILLGUY-EUR" in drafted.text


def test_closing_books_the_leftover_as_sold_on_the_emptying_sale(tmp_path):
    db = tmp_path / "book.db"
    add_many([replace(t, note="kraken CAT") for t in DUST], db)
    drafted = book.draft(Action("close_position", "CAT-EUR", {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    (op,) = drafted.book["ops"]
    row = op["row"]
    assert row["action"] == "sell" and row["date"] == "2026-06-18"
    assert row["quantity"] == pytest.approx(440266.1798, abs=1e-3)
    assert row["price"] == DUST[1].price and row["note"] == "kraken CAT"
    impact = drafted.book["impact"]
    assert impact["positions"] == [1, 0]
    assert impact["held"][0]["after"] == 0


def test_closing_books_a_leftover_bought_and_sold_the_same_day(tmp_path):
    """Answered in prod (2026-12-30) with "would break the book"."""
    db = tmp_path / "book.db"
    add_many([
        Transaction("2026-03-02", "ACME", "buy", 50.7300001, 4.0, "EUR", 1, "revolut"),
        Transaction("2026-03-02", "ACME", "sell", 50, 4.5, "EUR", 1, "revolut"),
    ], db)
    drafted = book.draft(Action("close_position", "ACME", {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    assert drafted.book is not None, drafted.text
    assert drafted.book["ops"][0]["row"]["date"] == "2026-03-02"
    assert drafted.book["impact"]["positions"] == [1, 0]


def test_closing_asks_for_a_price_when_no_sale_emptied_it(tmp_path):
    db = tmp_path / "book.db"
    add_many(DUST[:1], db)
    drafted = book.draft(Action("close_position", "CAT-EUR", {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    assert drafted.book is None and "price" in drafted.text


def test_closing_what_the_book_no_longer_holds_proposes_nothing(tmp_path):
    db = tmp_path / "book.db"
    add_many([*DUST, Transaction("2026-06-18", "CAT-EUR", "sell", 440266.1798,
                                 1e-6, "EUR", 0.0, "revolut crypto CAT")], db)
    drafted = book.draft(Action("close_position", "CAT-EUR", {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    assert drafted.book is None and "no CAT-EUR" in drafted.text


def test_closing_finds_the_pair_under_its_bare_symbol(tmp_path):
    # "ciérrala" said CAT, the book says CAT-EUR (and the other way round).
    db = tmp_path / "book.db"
    add_many([replace(t, note="kraken CAT") for t in DUST], db)
    for said in ("CAT", "CAT-EUR"):
        drafted = book.draft(Action("close_position", said, {}), db=db,
                             translate=_translate, resolve=lambda s: s)
        assert drafted.book is not None, said


def test_closing_an_unknown_symbol_lists_the_closest_held(tmp_path):
    db = tmp_path / "book.db"
    add_many([*BOOK[:1], Transaction("2026-08-20", "CATX", "buy", 3, 5.0,
                                     "EUR", 0.0, "ibkr")], db)
    drafted = book.draft(Action("close_position", "CATT", {}), db=db,
                         translate=_translate, resolve=lambda s: s)
    assert drafted.book is None
    assert "CATX" in drafted.text and "nothing to close" not in drafted.text


@pytest.mark.parametrize("said", [
    "el reembolso de Cobas fue un traspaso a Magallanes",
    "that Cobas sale was a fund switch into Magallanes",
    "I switched from Cobas to Magallanes in March",
])
def test_fund_switch_wording_reaches_the_action_classifier(said):
    assert tools.maybe_action(said)


def test_close_wording_reaches_the_action_classifier():
    assert tools.maybe_action("ya no tengo CAT, ciérrala")
    assert tools.maybe_action("I sold all my CAT, close it")


def test_a_bare_symbol_does_not_select_the_coin_when_the_stock_is_held():
    stock = Transaction("2026-08-20", "CAT", "buy", 2, 300.0, "USD", 0.0, "ibkr")
    coin = Transaction("2026-08-21", "CAT-EUR", "buy", 100, 0.01, "EUR", 0.0,
                       "kraken CAT")
    picked = edits.select([stock, coin], edits.Selector(ticker="CAT"))
    assert [t.ticker for t in picked] == ["CAT"]
    picked = edits.select([coin], edits.Selector(ticker="CAT"))
    assert [t.ticker for t in picked] == ["CAT-EUR"]


def test_close_price_questions_do_not_wake_the_action_classifier():
    assert not tools.maybe_action("what was NVDA's close price yesterday?")


@pytest.mark.parametrize("ticker, unit", [
    ("0P00006SZ0.F", "fund"), ("GRF.MC", "share")])
def test_a_fund_buy_asks_for_units_with_the_day_s_nav_preset(account, ticker, unit):
    """Rated locally: "si tengo, quiero añadir" on a fund asked "cuántas
    acciones y a qué precio". A fund deals at its NAV, which the app knows:
    the form asks for units only, the price already filled in."""
    act = Action("add_transaction", ticker, {"trade": "buy", "date": "2026-11-18"})
    drafted = book.draft(act, db=account.db, translate=lambda k, **kw: k,
                         market=lambda symbol, day, currency: (422.62, 1.0))
    assert drafted.book is None and drafted.fill is not None
    assert drafted.fill["unit"] == unit
    if unit == "fund":
        assert drafted.fill["price"] == 422.62
    else:
        assert drafted.fill["price"] is None


def test_cancel_on_the_planned_trade_goes_back_to_its_form(account, signed_in, hears):
    """Rated locally: Cancel on the Review step dropped the whole trade. It is
    a step back: the form again, with what was typed in it, the question
    above it unchanged; a second Review and Confirm still book it."""
    stream, end = ask(signed_in, hears, SALE_SAID)
    offer = end["result"]["proposal"]
    question = "".join(e["delta"] for e in stream
                       if e["type"] == "TEXT_MESSAGE_CONTENT")
    form = {"trade": "sell", "quantity": "50", "price": "13", "date": "2026-10-09"}
    fill(signed_in, offer["id"], form)

    back = answer(signed_in, offer["id"], approved=False)
    end = back[-1]
    assert end["type"] == "RUN_FINISHED"
    again = end["result"]["proposal"]
    assert again["state"] == "pending" and "fill" in again["book"]
    assert end["outcome"]["interrupts"][0]["id"] == offer["id"]
    said = "".join(e["delta"] for e in back if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert said == question
    (shown,) = [e for e in back if e["type"] == "ACTIVITY_SNAPSHOT"]
    assert shown["messageId"] == f"form_{offer['id']}"
    (data,) = [m["updateDataModel"]["value"] for m in shown["content"]["messages"]
               if "updateDataModel" in m]
    assert data["form"] == form
    assert len(all_transactions(account.db)) == 3

    fill(signed_in, offer["id"], form)
    answer(signed_in, offer["id"])
    added = all_transactions(account.db)[-1]
    assert (added.action, added.quantity, added.price) == ("sell", 50, 13.0)


def test_a_fund_is_bought_by_the_sum_as_well_as_by_the_units(
    account, signed_in, hears, monkeypatch
):
    """Asked locally: a fund is bought as "1.000 €", not as units. A sum with
    no units is that many units at the price; going back shows the sum typed;
    the question names the fund, not its ISIN."""
    monkeypatch.setattr(identity, "company_name",
                        lambda ticker, watchlist: "Grifols SA")
    monkeypatch.setattr(book, "_unit", lambda ticker, ctx: "fund")
    stream, end = ask(signed_in, hears, SALE_SAID)
    offer = end["result"]["proposal"]
    question = "".join(e["delta"] for e in stream
                       if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "Grifols SA" in question and "GRF.MC" not in question
    (form_shown,) = [e for e in stream if e["type"] == "ACTIVITY_SNAPSHOT"]
    assert '"f_amount"' in json.dumps(form_shown)
    form = {"trade": "sell", "quantity": "", "amount": "650", "price": "13",
            "date": "2026-10-09"}
    fill(signed_in, offer["id"], form)

    back = answer(signed_in, offer["id"], approved=False)
    (shown,) = [e for e in back if e["type"] == "ACTIVITY_SNAPSHOT"]
    (data,) = [m["updateDataModel"]["value"] for m in shown["content"]["messages"]
               if "updateDataModel" in m]
    assert data["form"] == form

    fill(signed_in, offer["id"], form)
    answer(signed_in, offer["id"])
    added = all_transactions(account.db)[-1]
    assert (added.action, added.quantity, added.price) == ("sell", 50, 13.0)


def test_typed_units_win_over_a_sum_and_a_sum_needs_a_price():
    whole = {"trade": "buy", "price": "422,62", "date": "2026-11-18"}
    assert tools.trade_args({**whole, "amount": "1000"})["quantity"] == round(
        1000 / 422.62, 6)
    assert tools.trade_args({**whole, "quantity": "2", "amount": "1000"})[
        "quantity"] == 2
    assert tools.trade_args({**whole, "price": "", "amount": "1000"}) is None
    assert tools.trade_args({**whole, "amount": "0"}) is None


def test_a_question_names_the_holding_and_falls_back_to_its_label(tmp_path):
    act = Action("add_transaction", "LU0270904781", {"trade": "buy"})

    def said(key, **kw):
        return str(kw.get("ticker", key))

    def broken(ticker):
        raise ConnectionError("offline")

    named = book.draft(act, db=tmp_path / "book.db", translate=said,
                       name=lambda ticker: "Allianz Europe Equity Growth")
    assert named.text == "Allianz Europe Equity Growth"
    for name in (None, lambda ticker: None, broken):
        plain = book.draft(act, db=tmp_path / "book.db", translate=said, name=name)
        assert plain.text == "LU0270904781"


def test_cancel_on_the_form_itself_still_drops_the_trade(account, signed_in, hears):
    _, end = ask(signed_in, hears, SALE_SAID)
    gone = answer(signed_in, end["result"]["proposal"]["id"], approved=False)
    assert gone[-1]["result"]["proposal"]["state"] == "cancelled"


def test_a_planned_buy_spells_out_units_times_price_equals_total(tmp_path):
    """Rated locally: "16,16135 0P00006SZ0.F a 5000 EUR" read as 5000 for all
    of them and booked 80.807 €. The summary says the sum it books."""
    act = Action("add_transaction", "0P00006SZ0.F",
                 {"trade": "buy", "quantity": 16.16135, "price": 5000,
                  "date": "2021-06-14"})
    drafted = book.draft(act, db=tmp_path / "book.db", translate=_translate)
    assert "16.16135 × 5000 EUR" in drafted.book["summary"]
    assert "= 80806.75 EUR" in drafted.book["summary"]


def test_units_and_the_sum_typed_make_the_price():
    """A broker's statement gives units and the sum: the price is divided
    from them, whatever sits in the price box."""
    form = {"trade": "buy", "quantity": "16,16135", "amount": "5000",
            "price": "5000", "date": "2021-06-14"}
    args = tools.trade_args(form)
    assert args["quantity"] == 16.16135
    assert args["price"] == pytest.approx(309.3801, abs=1e-4)


def _no_old_close(symbol, day, currency):
    return (422.62, 1.0) if day == "2026-11-19" else None


@pytest.mark.parametrize("ticker, price, refused", [
    ("0P00006SZ0.F", 5000, True),      # the sum typed as the price
    ("0P00006SZ0.F", 309.38, False),   # the NAV it really dealt at
    ("GRF.MC", 5000, False),           # a share: no stale check
])
def test_a_fund_price_with_no_close_that_day_is_held_to_its_latest_nav(
        tmp_path, ticker, price, refused):
    """Rated locally: Yahoo had no NAV for 2021-06-14, so 5000 per unit went
    through and booked 80.807 € for a 5.000 € buy."""
    act = Action("add_transaction", ticker,
                 {"trade": "buy", "quantity": 16.16135, "price": price,
                  "date": "2021-06-14"})
    drafted = book.draft(act, db=tmp_path / "book.db", translate=_translate,
                         today="2026-11-19", market=_no_old_close)
    assert (drafted.book is None) is refused
    if refused:
        assert "422.62" in drafted.text and drafted.fill["price"] == 5000


def test_a_total_read_as_the_price_opens_the_form_with_the_price_each(account):
    """Prod 2026-12-10: a sale pasted from a broker's app printed only the
    total (541,35 €) and it was filed as the price of each of 45.5 shares.
    The close says the total ÷ shares is the price, so the form carries that."""
    act = Action("add_transaction", "GRF.MC", {
        "trade": "sell", "quantity": 45.0, "price": 540.0, "date": "2026-10-09"})
    drafted = book.draft(act, db=account.db, translate=lambda k, **kw: k,
                         resolve=SYMBOLS.get,
                         market=lambda ticker, day, currency: (12.0, 1.0))
    assert drafted.book is None
    assert drafted.text == "chat.book_price_total"
    assert drafted.fill["price"] == 12.0 and drafted.fill["quantity"] == 45.0


def test_a_wrong_price_that_is_no_total_keeps_the_price_off_answer(account):
    act = Action("add_transaction", "GRF.MC", {
        "trade": "sell", "quantity": 45.0, "price": 20000.0, "date": "2026-10-09"})
    drafted = book.draft(act, db=account.db, translate=lambda k, **kw: k,
                         resolve=SYMBOLS.get,
                         market=lambda ticker, day, currency: (12.0, 1.0))
    assert drafted.text == "chat.book_price_off"
    assert drafted.fill["price"] == 20000.0


# ------------------------------------------------ positions told in words
# Prod 2026-12-22: a new account typed its positions, approved "position
# saved" four times and its portfolio stayed empty; a fifth, misspelt and
# dated next year, was answered with another company's figures.

STERLING = ("Tengo 300 euros de sterling infradtructure comprado a 250,40 "
            "comprado el 14-11-2027")
LISTED = [("NTCR", "Nuveen Technology & Infrastructure Credit ETF"),
          ("KEEL", "Keel Infrastructure Corp."),
          ("STRL", "Sterling Infrastructure, Inc.")]


def tr(key, **kw):
    from stocks.i18n import translate

    return translate(key, "es", **kw)


def detected(monkeypatch, message, **reply):
    """What `tools.detect` makes of `message` when the router says `reply`."""
    monkeypatch.setattr(tools.structured, "ask",
                        lambda *a, **k: tools.ActionCall(**reply))
    return tools.detect(Provider(), "k", message)


def booked(act, tmp_path, find=lambda name: LISTED, rows=(), today="2026-12-22"):
    db = tmp_path / "book.db"
    if rows:
        add_many(list(rows), db)
    return book.draft(act, db=db, translate=tr, today=today, find=find)


@pytest.mark.parametrize("ticker", ["STI", "STRL", "STERLING INFRASTRUCTURE", None])
def test_a_misspelt_company_bought_by_the_sum_opens_its_form(
    monkeypatch, tmp_path, ticker
):
    act = detected(monkeypatch, STERLING, action="add_transaction", ticker=ticker,
                   name="sterling infradtructure", trade="buy", quantity=1.198,
                   price=250.40, date="2027-11-14")
    draft = booked(act, tmp_path)
    assert draft.ticker == "STRL" and draft.book is None
    assert "2027-11-14" in draft.text
    assert draft.fill["date"] == "2026-11-14" and draft.fill["trade"] == "buy"
    assert draft.fill["quantity"] == round(300 / 250.40, 6)
    assert draft.fill["currency"] == "EUR"


def test_a_stated_holding_is_a_buy_in_the_book(monkeypatch, tmp_path):
    act = detected(monkeypatch, "Tengo: 10 NVDA a 120, compradas el 2024-03-01",
                   action="add_transaction", ticker="NVDA", name="NVDA",
                   trade="buy", quantity=10, price=120, date="2024-03-01")
    (op,) = booked(act, tmp_path).book["ops"]
    assert (op["row"]["action"], op["row"]["quantity"], op["row"]["date"]) == (
        "buy", 10, "2024-03-01")


def test_the_router_is_not_offered_the_watchlist_position():
    assert '"set_position"' not in tools._catalog()
    assert "set_position" in tools.TOOLS  # cards already in a thread


def test_a_holding_the_book_has_is_not_bought_again(monkeypatch, tmp_path):
    rows = [Transaction("2025-01-02", "NVDA", "buy", 40, 100, "USD")]
    said = {"action": "add_transaction", "ticker": "NVDA", "name": "NVDA",
            "trade": "buy", "quantity": 50, "price": 110}
    held = booked(detected(monkeypatch, "Tengo 50 NVDA a 110", **said),
                  tmp_path, rows=rows)
    assert held.book is None and held.fill is None and "40" in held.text
    more = booked(detected(monkeypatch, "He comprado 50 NVDA a 110", **said), tmp_path)
    assert more.book is not None


def test_a_company_nobody_lists_or_several_do_is_asked_for(tmp_path):
    act = Action("add_transaction", "", {"name": "zzyzx", "trade": "buy",
                                         "quantity": 1, "price": 1})
    none = booked(act, tmp_path, find=lambda n: [])
    assert none.book is None and "zzyzx" in none.text
    twins = [("ABC", "Acme Inc."), ("ABD", "Acme Corp.")]
    which = booked(replace(act, args={**act.args, "name": "acme"}), tmp_path,
                   find=lambda n: twins)
    assert which.book is None and "ABC" in which.text and "ABD" in which.text


def test_a_symbol_stands_when_typed_listed_or_the_search_is_down(tmp_path):
    def down(name):
        raise OSError

    act = Action("add_transaction", "META", {"name": "facebook", "trade": "buy",
                                             "quantity": 1, "price": 1})
    assert booked(act, tmp_path, find=down).ticker == "META"
    assert booked(act, tmp_path, find=lambda n: [("META", "Meta Platforms")]
                  ).ticker == "META"
    itx = replace(act, ticker="ITX", args={**act.args, "name": "Inditex"})
    assert booked(itx, tmp_path, find=lambda n: [("ITX.MC", "Industria de Diseño")]
                  ).ticker == "ITX.MC"
    typed = replace(act, ticker="STI", args={**act.args, "name": "STI"})
    assert booked(typed, tmp_path).ticker == "STI"


@pytest.mark.parametrize("message, said", [
    ("Tengo 200 euros de Caterpillar a 500", (200, "EUR")),
    ("compré 1.000 € de NVDA", (1000, "EUR")),
    ("I bought $1,500.50 of Apple", (1500.5, "USD")),
    ("compré 10 NVDA a 200 euros de media", None),
    ("compré 10 NVDA a 120 euros en marzo", None),
    ("compré 10 NVDA con 5 euros de comisión", None),
    ("tengo 10 NVDA a 120", None),
])
def test_a_sum_put_in_is_told_from_a_price(message, said):
    assert tools.sum_said(message) == said


def test_a_sum_read_as_shares_becomes_the_shares_it_bought(monkeypatch):
    said = {"action": "add_transaction", "ticker": "NVDA", "trade": "buy"}
    act = detected(monkeypatch, "compré 200 euros de NVDA a 100", **said,
                   quantity=200, price=100)
    assert act.args["quantity"] == 2
    act = detected(monkeypatch, "compré 200 euros de NVDA", **said, quantity=200)
    assert act.args["amount"] == 200 and "quantity" not in act.args
    act = detected(monkeypatch, "compré 200 euros de NVDA a 100 dólares", **said,
                   quantity=200, price=100, currency="USD")
    assert "quantity" not in act.args and "amount" not in act.args


def test_a_sum_without_a_price_opens_a_form_that_takes_the_sum(tmp_path):
    from stocks.chat import a2ui

    act = Action("add_transaction", "NVDA",
                 {"trade": "buy", "amount": 200.0, "currency": "EUR"})
    draft = booked(act, tmp_path)
    assert draft.fill["amount"] == 200 and tr("chat.book_add_need_price") in draft.text
    messages = a2ui.trade_form({"id": "x", "book": {"fill": draft.fill}}, tr)
    assert "f_amount" in json.dumps(messages)


def test_a_typed_position_lands_in_the_portfolio(account, signed_in, hears, monkeypatch):
    from datetime import date

    monkeypatch.setattr(book.clock, "today", lambda: date(2026, 12, 22))
    monkeypatch.setattr(book, "companies", lambda name: LISTED)
    _, end = ask(signed_in, hears, Action("add_transaction", "", {
        "name": "sterling infradtructure", "trade": "buy", "holding": True,
        "quantity": 1.198083, "price": 250.4, "date": "2027-11-14",
        "currency": "EUR"}))
    offer = end["result"]["proposal"]
    assert offer["ticker"] == "STRL" and "name" not in offer["args"]
    form = {"trade": "buy", "quantity": "1.198083", "price": "250.4"}
    late = fill(signed_in, offer["id"], {**form, "date": "2027-11-14"})
    assert late[-1]["type"] == "RUN_ERROR" and "2027-11-14" in late[-1]["code"]
    fill(signed_in, offer["id"], {**form, "date": "2026-11-14"})
    answer(signed_in, offer["id"])
    added = all_transactions(account.db)[-1]
    assert (added.ticker, added.date, added.action) == ("STRL", "2026-11-14", "buy")


def test_a_correction_to_a_day_still_to_come_is_refused(account):
    act = Action("edit_transaction", "GRF.MC",
                 {"broker": "ibkr", "new_date": "2027-08-20"})
    draft = book.draft(act, db=account.db, translate=tr, today="2026-12-22")
    assert draft.book is None and "2027-08-20" in draft.text


def test_a_symbol_that_is_another_companys_now_is_asked_about(tmp_path):
    """The model's GOLD for "Barrick Gold": Barrick is B, GOLD is Gold.com."""
    act = Action("add_transaction", "GOLD", {"name": "Barrick Gold", "trade": "buy",
                                             "quantity": 15, "price": 30})
    names = {"Barrick Gold": [("ABX", "Abacus Global Management, Inc.")],
             "GOLD": [("GOLD", "Gold.com, Inc.")],
             "Barrick": [("B", "Barrick Mining Corporation")]}
    draft = booked(act, tmp_path, find=names.__getitem__)
    assert draft.book is None and draft.fill is None
    assert "B · Barrick Mining" in draft.text and "GOLD ·" not in draft.text
    # The name given as if it were the symbol is not one.
    act = replace(act, ticker="BARRICK", args={**act.args, "name": "Barrick"})
    assert booked(act, tmp_path, find=names.__getitem__).ticker == "B"
    # Another share class of the company the search does list is not doubted.
    act = replace(act, ticker="GOOGL", args={**act.args, "name": "google"})
    assert booked(act, tmp_path, find=lambda n: [("GOOG", "Alphabet Inc.")]
                  ).ticker == "GOOGL"


def test_a_trade_on_a_book_changed_outside_stays_pending(
    account, signed_in, hears, monkeypatch
):
    from stocks import storage

    _, end = ask(signed_in, hears, Action("add_transaction", "GRF.MC", {
        "trade": "buy", "quantity": 1, "price": 10, "date": "2026-01-05"}))
    offer = end["result"]["proposal"]

    def changed(*a, **k):
        raise storage.Conflict("portfolio.db")

    monkeypatch.setattr(book, "apply", changed)
    said = json.dumps(answer(signed_in, offer["id"]))
    assert "common.storage_conflict" in said
