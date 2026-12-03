"""What the book can fix by itself, or offer back, without the reader asking.

* A sale an import refused only for want of shares is kept (`portfolio.held`)
  and offered back once the book can carry it — a split or transfer written
  later is the usual reason — instead of being lost with the request.
* A book imported before that lost such sales for good; a split written after
  a broker's last import, on a name that broker still shows open, is the trace
  it left, and Import says which statement to upload again.
* Revolut crypto buys booked with the fee still in their coins are the app's
  own mistake, repaired once per book from the warm (`portfolio.heal`),
  journalled so the reader's Undo takes it back and is never overruled.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api.app import app as fastapi_app
from stocks.data import fetch, symbols
from stocks.data.dividends import DividendHistory
from stocks.portfolio import edits, heal, held, validate, venue
from stocks.portfolio.ledger import Transaction, add_many, all_transactions
from tests.patching import patch_import, patch_loaders

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WHO = {"account": EMAIL}

BUY = Transaction("2022-05-24", "AMZN", "buy", 1.0, 2050.0, "USD", 1.0,
                  "clicktrade Amazon")
SPLIT = Transaction("2022-06-06", "AMZN", "split", 20.0, 0.0, "USD", 0.0,
                    "20:1 split (Yahoo corporate action)")
SELL = Transaction("2024-12-31", "AMZN", "sell", 20.0, 220.0, "USD", 1.0,
                   "clicktrade Amazon")


def refused(*txs: Transaction) -> list[validate.Checked]:
    return [
        validate.Checked(
            tx=t, issues=[validate.Issue("error", "quantity", held.OVERSELL)]
        )
        for t in txs
    ]


# ------------------------------------------------------------- held sales
def test_a_refused_sale_is_kept_and_offered_once_the_split_lands(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY], db)
    assert held.keep(refused(SELL), "clicktrade", db) == 1
    assert held.ready(db) == []  # one share cannot carry a sale of twenty
    add_many([SPLIT], db)
    [ready] = held.ready(db)
    assert (ready.tx.ticker, ready.tx.quantity) == ("AMZN", 20.0)
    assert held.take([ready.id], db) is not None


def test_a_sale_refused_twice_is_kept_once(tmp_path):
    db = tmp_path / "portfolio.db"
    held.keep(refused(SELL), "clicktrade", db)
    held.keep(refused(SELL), "clicktrade", db)
    assert len(held.held(db)) == 1


def test_a_row_refused_for_anything_else_is_not_kept(tmp_path):
    db = tmp_path / "portfolio.db"
    bad = validate.Checked(
        tx=SELL,
        issues=[
            validate.Issue("error", "quantity", held.OVERSELL),
            validate.Issue("error", "date", "validate.future_date"),
        ],
    )
    assert held.keep([bad], "clicktrade", db) == 0


def test_a_sale_the_book_has_by_now_leaves_the_shelf(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY, SPLIT], db)
    held.keep(refused(SELL), "clicktrade", db)
    add_many([SELL], db)  # typed by hand, or uploaded again
    assert held.ready(db) == []
    assert held.held(db) == []


def test_two_sales_are_offered_only_as_far_as_the_position_reaches(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY, SPLIT], db)
    second = Transaction("2025-01-10", "AMZN", "sell", 5.0, 230.0, "USD", 1.0,
                         "clicktrade Amazon")
    held.keep(refused(SELL, second), "clicktrade", db)
    assert [h.tx.date for h in held.ready(db)] == ["2024-12-31"]
    ids = [h.id for h in held.held(db)]
    assert held.take(ids, db) is None


# --------------------------------------------------------- re-upload hints
def test_a_split_written_after_a_brokers_import_names_that_statement(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY], db)
    add_many([SPLIT], db)
    [hint] = held.reuploads(all_transactions(db), db)
    assert (hint.broker, hint.ticker, hint.split_date) == (
        "clicktrade", "AMZN", "2022-06-06"
    )


def test_importing_that_broker_again_retires_the_hint(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY, SPLIT], db)
    held.seen_broker("clicktrade", db)
    assert held.reuploads(all_transactions(db), db) == []


def test_a_broker_imported_since_the_shelf_names_nothing(tmp_path):
    # That import kept whatever it refused; re-uploading recovers nothing.
    db = tmp_path / "portfolio.db"
    add_many([BUY], db)
    held.seen_broker("clicktrade", db)
    add_many([SPLIT], db)
    assert held.reuploads(all_transactions(db), db) == []


def test_a_dismissed_hint_stays_dismissed(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY], db)
    add_many([SPLIT], db)
    [hint] = held.reuploads(all_transactions(db), db)
    held.dismiss(hint.key, db)
    assert held.reuploads(all_transactions(db), db) == []


def test_a_position_that_broker_closed_names_nothing(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY], db)
    add_many([SPLIT, SELL], db)
    assert held.reuploads(all_transactions(db), db) == []


# ------------------------------------------------------------ fee in coins
CHILLGUY = [
    Transaction("2025-05-08", "CHILLGUY-EUR", "buy", 9302.54766102, 0.05, "EUR", 4.94,
                "revolut crypto CHILLGUY"),
    Transaction("2025-05-10", "CHILLGUY-EUR", "sell", 9210.45243918, 0.07, "EUR", 6.15,
                "revolut crypto CHILLGUY"),
]


def test_the_fee_comes_out_of_the_coins_once(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many(CHILLGUY, db)
    done = heal.fee_in_coins(db)
    assert done is not None and done.source == "doctor"
    [buy] = [t for t in all_transactions(db) if t.action == "buy"]
    assert buy.quantity == pytest.approx(9210.45243918)
    assert [(k, c.id) for k, c in heal.recent(db)] == [("fee_in_coins", done.id)]
    assert heal.fee_in_coins(db) is None


def test_an_undone_repair_is_never_written_again(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many(CHILLGUY, db)
    done = heal.fee_in_coins(db)
    edits.undo(done.id, path=db)
    assert heal.fee_in_coins(db) is None
    assert heal.recent(db) == []
    [buy] = [t for t in all_transactions(db) if t.action == "buy"]
    assert buy.quantity == pytest.approx(9302.54766102)


def test_a_book_without_such_buys_is_left_unmarked(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY], db)
    assert heal.fee_in_coins(db) is None
    add_many(CHILLGUY, db)  # an old export imported later
    assert heal.fee_in_coins(db) is not None


# ---------------------------------------------------------- net dividends
KO = DividendHistory("KO", (("2024-03-14", 0.48), ("2024-06-13", 0.48)), "USD")
KO_BUY = Transaction("2024-01-02", "KO", "buy", 100.0, 60.0, "USD", 0.0, "revolut")
KO_MARCH = Transaction("2024-04-01", "KO", "dividend", 0.0, 40.80, "USD", 0.0, "revolut")
KO_JUNE = Transaction("2024-07-01", "KO", "dividend", 0.0, 40.80, "USD", 0.0, "revolut")


def ko_history(names):
    return {"KO": KO} if "KO" in names else {}


def test_a_net_revolut_dividend_gets_its_withholding_back_once(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([KO_BUY, KO_MARCH], db)
    done = heal.net_dividends(db, ko_history)
    assert done is not None and done.source == "doctor"
    [div] = [t for t in all_transactions(db) if t.action == "dividend"]
    assert (div.price, div.fee) == (48.0, 7.2)
    assert [(k, c.id) for k, c in heal.recent(db)] == [("net_dividends", done.id)]
    assert heal.net_dividends(db, ko_history) is None
    add_many([KO_JUNE], db)  # next month's statement
    again = heal.net_dividends(db, ko_history)
    assert again is not None and len(again.changes) == 1


def test_an_undone_dividend_repair_is_never_written_again(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([KO_BUY, KO_MARCH], db)
    done = heal.net_dividends(db, ko_history)
    edits.undo(done.id, path=db)
    assert heal.net_dividends(db, ko_history) is None
    [div] = [t for t in all_transactions(db) if t.action == "dividend"]
    assert (div.price, div.fee) == (40.80, 0.0)


def test_a_dividend_history_cannot_explain_is_asked_about_again(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([KO_BUY, KO_MARCH], db)
    assert heal.net_dividends(db, lambda names: {}) is None  # Yahoo said nothing
    assert heal.net_dividends(db, ko_history) is not None


def test_other_brokers_dividends_are_not_touched(tmp_path):
    db = tmp_path / "portfolio.db"
    ibkr = Transaction("2024-04-01", "KO", "dividend", 0.0, 40.80, "USD", 0.0, "ibkr")
    add_many([KO_BUY, ibkr], db)
    assert heal.net_dividends(db, ko_history) is None


# --------------------------------------------------------------------- API
@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    from stocks.portfolio import diagnostics

    patch_import(monkeypatch, "_ticker_exists", lambda ticker: None)
    patch_import(monkeypatch, "_charted", lambda ticker, budget: None)
    monkeypatch.setattr(
        symbols, "symbol_for_code", lambda code, currency, **_: None
    )
    monkeypatch.setattr(fetch, "splits", lambda ticker: [])
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    patch_import(monkeypatch, "_exists_memo", {})
    monkeypatch.setattr(diagnostics, "DIAGNOSTICS_DIR", tmp_path / "diagnostics")
    monkeypatch.setattr(diagnostics.storage, "persist", lambda path: None)


@pytest.fixture
def account(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AMZN\n")
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    return paths


@pytest.fixture
def signed_in(client, sign_in):
    return sign_in(client, EMAIL)


def row(t: Transaction) -> dict:
    return {k: getattr(t, k) for k in edits.FIELDS}


def test_a_commit_keeps_the_sale_it_refused_and_checkup_offers_it_back(
    client, account, signed_in
):
    payload = signed_in.post(
        "/v1/import/commit",
        json={"filename": "trades.csv", "rows": [row(BUY), row(SELL)],
              "broker": "clicktrade"},
    ).json()
    assert payload["imported"] == 1 and len(payload["rejected"]) == 1
    checkup = client.get("/v1/import/checkup", params=WHO, headers=AUTH).json()
    assert checkup["held"] == []

    add_many([SPLIT], account.db)
    checkup = client.get("/v1/import/checkup", params=WHO, headers=AUTH).json()
    [sale] = checkup["held"]
    assert (sale["ticker"], sale["quantity"], sale["broker"]) == (
        "AMZN", 20.0, "clicktrade"
    )
    # The shelf carries the sale, so the statement is not named as well.
    assert checkup["reupload"] == []

    applied = signed_in.post("/v1/import/held/apply", json={"ids": [sale["id"]]})
    assert applied.json()["applied"] == 1
    assert [t.action for t in all_transactions(account.db)] == ["buy", "split", "sell"]
    again = signed_in.post("/v1/import/held/apply", json={"ids": [sale["id"]]})
    assert again.status_code == 409


def test_a_token_may_read_the_checkup_but_not_apply_from_it(client, account):
    add_many([BUY, SPLIT], account.db)
    held.keep(refused(SELL), "clicktrade", account.db)
    [sale] = client.get("/v1/import/checkup", params=WHO, headers=AUTH).json()["held"]
    response = client.post(
        "/v1/import/held/apply", params=WHO, headers=AUTH, json={"ids": [sale["id"]]}
    )
    assert response.status_code == 403
    assert len(all_transactions(account.db)) == 2


def test_a_finding_is_fixed_from_a_scan_run_now_and_undone_by_its_change(
    client, account, signed_in
):
    twice = Transaction("2024-03-01", "AMZN", "buy", 2.0, 180.0, "USD", 1.0,
                        "revolut Amazon")
    add_many([twice, Transaction(**{**row(twice), "note": "ibkr Amazon"})], account.db)
    [finding] = signed_in.get("/v1/import/checkup").json()["findings"]
    assert finding["kind"] == "duplicate"
    done = signed_in.post("/v1/import/fix", json={"key": finding["key"]}).json()
    assert len(all_transactions(account.db)) == 1
    again = signed_in.post("/v1/import/fix", json={"key": finding["key"]})
    assert again.status_code == 409
    signed_in.delete(f"/v1/portfolio/changes/{done['change_id']}")
    assert len(all_transactions(account.db)) == 2


def test_the_checkup_lists_the_repair_the_app_made(client, account, signed_in):
    add_many(CHILLGUY, account.db)
    done = heal.fee_in_coins(account.db)
    [healed] = signed_in.get("/v1/import/checkup").json()["healed"]
    assert (healed["kind"], healed["change_id"], healed["rows"]) == (
        "fee_in_coins", done.id, 1
    )
    assert "CHILLGUY-EUR" in healed["summary"]


def test_dismissing_a_hint_is_a_write(client, account, signed_in):
    add_many([BUY], account.db)
    add_many([SPLIT], account.db)
    [hint] = signed_in.get("/v1/import/checkup").json()["reupload"]
    assert signed_in.post(
        "/v1/import/reupload/dismiss", json={"key": hint["key"]}
    ).status_code == 204
    assert signed_in.get("/v1/import/checkup").json()["reupload"] == []


# ------------------------------------------------------------ in the chat
def said(key: str, **kw) -> str:
    return key + json.dumps(kw, sort_keys=True, default=str)


def checked(db, ticker: str = ""):
    from stocks.chat import book
    from stocks.chat.tools import Action

    return book.draft(Action("check_book", ticker), db=db, translate=said,
                      today="2026-10-31")


def test_the_chat_check_offers_a_held_sale_and_approving_writes_it(
    tmp_path, monkeypatch
):
    from stocks.chat import book

    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    db = tmp_path / "portfolio.db"
    add_many([BUY], db)
    held.keep(refused(SELL), "clicktrade", db)
    add_many([SPLIT], db)
    drafted = checked(db, "AMZN")
    assert "chat.book_finding_held" in drafted.text
    assert drafted.book is not None
    assert drafted.book["summary"].startswith("chat.book_summary_held")
    book.apply({"book": drafted.book}, db=db, source="chat", translate=said)
    assert [t.action for t in all_transactions(db)] == ["buy", "split", "sell"]
    assert held.ready(db) == []
    assert held.held(db) == []  # off the shelf once the ledger has it
    assert checked(db).text.startswith("chat.book_healthy")


def test_the_chat_check_names_the_statement_to_upload_again(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many([BUY], db)
    add_many([SPLIT], db)
    drafted = checked(db, "AMZN")
    assert "chat.book_finding_reupload" in drafted.text
    assert '"broker": "clicktrade"' in drafted.text
    assert drafted.book is None  # an upload, not an edit
    assert checked(db, "MSFT").text.startswith("chat.book_healthy")


# ------------------------------------------------------------- bare coins
# A Revolut statement printed Bitcoin as "BTC", and books imported before the
# importer learned to price a bare coin as its pair (`venue.coin_pair`) hold
# it under Yahoo's bare "BTC", a forty-dollar trust: unpriced, held at cost
# (prod 2026-11-11). Proven by price like the import does, then moved once.
BTC = [
    Transaction("2025-03-03", "BTC", "buy", 0.01, 80000.0, "EUR", 1.0, "revolut"),
    Transaction("2025-06-02", "BTC", "buy", 0.01, 92000.0, "EUR", 1.0, "revolut"),
]
PICK = venue.pick  # bound at import, before conftest's autouse stub
TRUST_BTC = Transaction("2025-06-02", "BTC", "buy", 2.0, 41.0, "USD", 0.0, "ibkr")


@pytest.fixture
def real_pick(monkeypatch):
    """The heal decides with the import's own `pick`, which conftest stubs."""
    monkeypatch.setattr(venue, "pick", PICK)


def closes(prices: dict[str, float]):
    return lambda symbol, day: prices.get(symbol)


def no_rate(currency, day):
    return None


def test_a_bare_coin_moves_to_its_pair_once(tmp_path, real_pick):
    db = tmp_path / "portfolio.db"
    add_many([*BTC, TRUST_BTC], db)
    close = closes({"BTC-EUR": 88000.0, "BTC": 41.0})
    done = heal.bare_coins(db, close, no_rate)
    assert done is not None and done.source == "doctor"
    labels = sorted((t.ticker, t.currency) for t in all_transactions(db))
    # The dollar "BTC" is the trust the other broker bought: it stays.
    assert labels == [("BTC", "USD"), ("BTC-EUR", "EUR"), ("BTC-EUR", "EUR")]
    assert [(k, c.id) for k, c in heal.recent(db)] == [("bare_coins", done.id)]
    assert heal.bare_coins(db, close, no_rate) is None


def test_a_bare_coin_the_price_does_not_prove_stays(tmp_path, real_pick):
    db = tmp_path / "portfolio.db"
    add_many(BTC, db)
    assert heal.bare_coins(db, closes({}), no_rate) is None  # Yahoo said nothing
    assert heal.bare_coins(db, closes({"BTC-EUR": 20000.0}), no_rate) is None
    assert {t.ticker for t in all_transactions(db)} == {"BTC"}
    # Unproven is not refused: asked again on the next warm.
    assert heal.bare_coins(db, closes({"BTC-EUR": 88000.0}), no_rate) is not None


def test_an_undone_coin_move_is_never_written_again(tmp_path, real_pick):
    db = tmp_path / "portfolio.db"
    add_many(BTC, db)
    close = closes({"BTC-EUR": 88000.0})
    done = heal.bare_coins(db, close, no_rate)
    edits.undo(done.id, path=db)
    assert heal.bare_coins(db, close, no_rate) is None
    assert {t.ticker for t in all_transactions(db)} == {"BTC"}


# ------------------------------------------------- prices the fills disagree with
def kept_frames(monkeypatch, **closes: float) -> None:
    """The book's last kept frames: one flat close per name over 2024."""
    import pandas as pd

    from stocks.data import listing
    from stocks.loaders import closes as loader

    days = pd.bdate_range("2024-01-01", "2024-12-31")
    frames = {
        ticker: pd.DataFrame({"Close": close, "Adj Close": close}, index=days)
        for ticker, close in closes.items()
    }
    monkeypatch.setattr(loader, "_stored_base", lambda db: ("2024-01-01", frames, 0.0))
    monkeypatch.setattr(listing, "listing_currencies", lambda tickers, **_: {})


def test_a_held_name_its_fills_say_is_another_instrument_is_named(
    client, account, signed_in, monkeypatch
):
    # ERR-04: a fund imported at a price a hundred times its NAV line reads
    # unpriced, carried at cost, and nothing on screen said why.
    fund = Transaction("2024-06-03", "FUND", "buy", 3.0, 1050.0, "EUR", 0.0,
                       "myinvestor Fund")
    fine = Transaction("2024-03-01", "AMZN", "buy", 2.0, 180.0, "USD", 1.0,
                       "revolut Amazon")
    add_many([fund, fine], account.db)
    kept_frames(monkeypatch, FUND=10.5, AMZN=185.0)

    [off] = signed_in.get("/v1/import/checkup").json()["prices"]
    assert (off["ticker"], off["date"], off["price"], off["currency"]) == (
        "FUND", "2024-06-03", 1050.0, "EUR"
    )
    assert off["close"] == pytest.approx(10.5)


def test_a_name_no_longer_held_or_never_priced_is_not_named(
    client, account, signed_in, monkeypatch
):
    sold = [
        Transaction("2024-06-03", "FUND", "buy", 3.0, 1050.0, "EUR", 0.0, "x Fund"),
        Transaction("2024-09-02", "FUND", "sell", 3.0, 1080.0, "EUR", 0.0, "x Fund"),
        Transaction("2024-03-01", "AMZN", "buy", 2.0, 180.0, "USD", 1.0, "x Amazon"),
    ]
    add_many(sold, account.db)
    kept_frames(monkeypatch, FUND=10.5)

    assert signed_in.get("/v1/import/checkup").json()["prices"] == []


def test_a_book_whose_prices_were_never_kept_names_nothing(
    client, account, signed_in, monkeypatch
):
    from stocks.loaders import closes as loader

    add_many([BUY], account.db)
    monkeypatch.setattr(loader, "_stored_base", lambda db: None)
    assert signed_in.get("/v1/import/checkup").json()["prices"] == []


def test_a_retry_landing_mid_write_does_not_write_the_sales_twice(
    client, account, monkeypatch
):
    """API-02: a client that timed out retries while the first try is still
    writing; the second must find the sales gone, not still held."""
    import threading

    from fastapi import HTTPException

    from stocks.api.routes.import_statement import book_checkup

    add_many([BUY, SPLIT], account.db)
    held.keep(refused(SELL), "clicktrade", account.db)
    [sale] = held.held(account.db)
    writing, release = threading.Event(), threading.Event()
    real = book_checkup.add_many

    def slow(rows, path):
        if not writing.is_set():
            writing.set()
            release.wait(5)
        return real(rows, path)

    monkeypatch.setattr(book_checkup, "add_many", slow)
    pick = book_checkup.HeldPick(ids=[sale.id])
    outcomes: list[object] = []

    def apply():
        try:
            outcomes.append(book_checkup.held_apply(account, pick).applied)
        except HTTPException as exc:
            outcomes.append(exc.status_code)

    first = threading.Thread(target=apply)
    first.start()
    assert writing.wait(5)
    retry = threading.Thread(target=apply)
    retry.start()
    retry.join(0.3)
    release.set()
    first.join(5)
    retry.join(5)
    assert sorted(outcomes, key=str) == [1, 409]
    assert [t.action for t in all_transactions(account.db)] == ["buy", "split", "sell"]
