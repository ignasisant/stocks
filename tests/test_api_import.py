"""Importing a broker statement over HTTP.

Parsing a given broker's export and deciding which rows are importable belong
to `stocks.portfolio` and are tested there, per broker. What is tested here is
the contract the two endpoints add:

* a preview writes nothing, whatever it says;
* the parsers read first and the model checks them, unless a parser accounted
  for every line: the platform a request names is tried first and trusted no
  further, and the preview says who read it;
* a commit does not trust the preview — the rows it sends back, or the file
  read again, are validated again, because the ledger is shared and moves
  under both;
* a row that fails validation is quarantined and reported, never committed;
* an undo removes exactly the ids that commit inserted, and nothing near them;
* the file travels as base64 in a JSON body, which is what keeps the CSRF
  argument the same as every other write here.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api.app import app as fastapi_app
from stocks.api.routes.import_statement import _charted as _real_charted
from stocks.api.routes.import_statement import doubts
from stocks.data import fetch, fx, symbols
from stocks.portfolio import ledger, platforms
from stocks.portfolio.ledger import Transaction, all_transactions

# The real one, held before the suite's conftest swaps `venue.pick` out for
# every test: the relabel tests below put it back.
from stocks.portfolio.venue import pick as _real_pick
from tests import import_samples
from tests.patching import patch_import, patch_loaders

# Likewise the pricing of a model's names, which conftest keeps off.
_real_doubts = doubts.find

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WHO = {"account": EMAIL}

CLEAN = """date,ticker,action,quantity,price,currency,fee,note
2024-01-02,AAPL,buy,10,100.00,EUR,1.00,revolut Apple
2024-02-01,MSFT,buy,5,200.00,EUR,1.00,revolut Microsoft
"""

# A sale of shares the book never held: validation rejects it, and the buy
# beside it still has to get through.
OVERSELL = """date,ticker,action,quantity,price,currency,fee,note
2024-03-01,NVDA,buy,4,500.00,EUR,1.00,revolut Nvidia
2024-03-02,TSLA,sell,99,200.00,EUR,1.00,revolut Tesla
"""


def upload(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """No Yahoo and no repo writes from the validation's live lookups.

    Validation asks the market — does an unfamiliar symbol trade, did an
    oversold ticker split — and files an anonymised diagnostic for every
    attempt. Neither belongs in a unit test:
    the lookups answer "could not check" and no splits unless a test says
    otherwise, the memo starts empty, no buy has a quote to measure its gain
    against, and diagnostics land in tmp rather than in the checkout's
    data/imports.
    """
    from stocks.portfolio import diagnostics

    patch_import(monkeypatch, "_ticker_exists", lambda ticker: None)
    patch_import(monkeypatch, "_charted", lambda ticker, budget: None)
    monkeypatch.setattr(
        symbols, "symbol_for_code", lambda code, currency, **_: None
    )
    monkeypatch.setattr(fetch, "splits", lambda ticker: [])
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})
    patch_import(monkeypatch, "_exists_memo", {})
    monkeypatch.setattr(diagnostics, "DIAGNOSTICS_DIR", tmp_path / "diagnostics")
    monkeypatch.setattr(diagnostics.storage, "persist", lambda path: None)


@pytest.fixture
def account(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n")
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
    """A browser session for EMAIL — what a write needs, since a token cannot."""
    return sign_in(client, EMAIL)


def body(text: str = CLEAN, **extra) -> dict:
    return {
        "platform": "generic",
        "filename": "ledger.csv",
        "content": upload(text),
        **extra,
    }


# ------------------------------------------------------------------- registry


def test_the_platforms_say_what_they_accept(client, account):
    payload = client.get("/v1/import/platforms", params=WHO, headers=AUTH).json()
    keys = {p["key"] for p in payload["platforms"]}
    assert {"revolut", "generic"} <= keys
    generic = next(p for p in payload["platforms"] if p["key"] == "generic")
    assert "csv" in generic["file_types"]


def test_a_branded_platform_carries_its_logo_and_a_generic_one_none(
    client, account, monkeypatch
):
    """The picker draws the brand mark beside the name; a platform with no
    brand site gets no image rather than a broken one."""

    patch_loaders(
        monkeypatch, "brand_logo", lambda key: f"/app/static/logos/{key}.png"
        if key == "revolut" else None
    )
    payload = client.get("/v1/import/platforms", params=WHO, headers=AUTH).json()
    by_key = {p["key"]: p for p in payload["platforms"]}
    assert by_key["revolut"]["logo"] == "/app/static/logos/revolut.png"
    assert by_key["generic"]["logo"] is None


# -------------------------------------------------------------------- preview


def test_a_preview_writes_no_rows(client, account, signed_in):
    """It reads the ledger to validate against it — which opens the database —
    but nothing it parsed ends up in there, and no import is recorded."""
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert len(payload["importable"]) == 2
    assert all_transactions(account.db) == []
    assert not account.last_import.exists()


def test_a_preview_says_whether_the_statement_adds_up(
    client, account, signed_in, monkeypatch
):
    from stocks.portfolio import autodetect

    read = autodetect.read

    def stated(*args, **kwargs):
        found = read(*args, **kwargs)
        found.result.moved = {found.result.transactions[0].ticker: 9999.0}
        return found

    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert (payload["settled"], payload["unsettled"]) == (None, [])
    monkeypatch.setattr(autodetect, "read", stated)
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert payload["settled"] is False and len(payload["unsettled"]) == 1


def test_a_preview_hands_back_a_digest_of_what_it_read(client, account, signed_in):
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert payload["digest"] == hashlib.sha256(CLEAN.encode()).hexdigest()


def test_a_rejected_row_is_reported_and_kept_out_of_importable(
    client, account, signed_in
):
    """A bad export must not be able to corrupt a cost basis quietly."""
    payload = signed_in.post("/v1/import/preview", json=body(OVERSELL)).json()
    assert [row["ticker"] for row in payload["importable"]] == ["NVDA"]
    assert [row["ticker"] for row in payload["rejected"]] == ["TSLA"]
    assert payload["rejected"][0]["issues"][0]["severity"] == "error"


def test_a_statement_that_names_its_broker_needs_no_second_answer(
    client, account, signed_in
):
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert payload["broker"] == "revolut"  # the note's first word
    assert payload["needs_broker"] is False


def test_a_file_with_the_wrong_columns_is_told_which_ones(client, account, signed_in):
    """Not a 422: the caller needs the reason, and "which columns are missing"
    is exactly the thing a status code cannot carry."""
    response = signed_in.post("/v1/import/preview", json=body("not,a,ledger\n1,2,3\n"))
    assert response.status_code == 200
    payload = response.json()
    assert payload["importable"] == []
    assert "date" in payload["skipped"][0]["reason"]


REVOLUT_SKIPS = (
    "Date,Ticker,Type,Quantity,Price per share,Total Amount,Currency,FX Rate\n"
    "2024-01-02T14:30:00.000Z,AAPL,BUY - MARKET,5,$130.15,$650.75,USD,1.05\n"
    "2024-01-01T00:00:00.000Z,,CASH TOP-UP,,,\"$1,000.00\",USD,\n"
    "2024-05-25T00:00:00.000Z,AAPL,DIVIDEND TAX (CORRECTION),,,$1.20,USD,\n"
)


def test_a_skip_names_its_reason_for_the_catalog(client, account, signed_in):
    """The reason is the parser's English. The key, and whether the row leaves
    a step to take by hand, are what a page in another language prints — the
    way an issue carries its key beside its English message."""
    payload = signed_in.post(
        "/v1/import/preview",
        json=body(REVOLUT_SKIPS, platform="revolut", filename="statement.csv"),
    ).json()
    by_type = {s["type"]: s for s in payload["skipped"]}
    assert by_type["CASH TOP-UP"]["reason_key"] == "import.skip_cash"
    assert by_type["CASH TOP-UP"]["manual"] is False
    correction = by_type["DIVIDEND TAX (CORRECTION)"]
    assert correction["reason_key"] == "import.skip_div_tax"
    assert correction["manual"] is True
    # The parser's own fields ride along untouched.
    assert correction["amount"] == 1.2


def quoted(monkeypatch, prices: dict[str, tuple[float, str]]) -> list:
    """Today's quotes for the preview's buys, and a log of what it asked for."""

    asked: list = []

    def quotes(tickers):
        asked.append(tickers)
        return {
            t: {"price": price, "pct": 0.0, "currency": currency}
            for t, (price, currency) in prices.items()
            if t in tickers
        }

    patch_loaders(monkeypatch, "quotes", quotes)
    return asked


def test_a_buy_shows_its_gain_against_todays_quote(
    client, account, signed_in, monkeypatch
):
    """Cost is what the book counts — shares times price plus the fee — and
    the quotes are one request for every name bought."""
    asked = quoted(monkeypatch, {"AAPL": (120.0, "EUR"), "MSFT": (150.0, "EUR")})
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    gains = {row["ticker"]: row["gain"] for row in payload["importable"]}
    assert gains["AAPL"] == pytest.approx(10 * 120 / 1001 - 1)
    assert gains["MSFT"] == pytest.approx(5 * 150 / 1001 - 1)
    assert asked == [("AAPL", "MSFT")]


def test_a_quote_in_another_currency_is_no_gain_and_pence_are_pounds(
    client, account, signed_in, monkeypatch
):
    """A dollar quote beside a euro buy is an exchange rate, not a gain; a
    London line quoted in pence beside a buy in pounds is a hundredfold."""
    quoted(monkeypatch, {"AAPL": (190.0, "USD"), "VOD.L": (80.0, "GBp")})
    text = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,AAPL,buy,10,100.00,EUR,0,revolut Apple\n"
        "2024-01-03,VOD.L,buy,100,0.70,GBP,0,revolut Vodafone\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(text)).json()
    gains = {row["ticker"]: row["gain"] for row in payload["importable"]}
    assert gains["AAPL"] is None
    assert gains["VOD.L"] == pytest.approx(0.80 / 0.70 - 1)


def test_a_sale_shows_what_it_realized_against_the_book_it_lands_in(
    client, account, signed_in
):
    """FIFO over the ledger plus the batch: the sale takes the book's older,
    cheaper lot, and the commission comes off the proceeds."""
    ledger.add(
        Transaction("2023-05-01", "AAPL", "buy", 10, 50.0, "EUR", 0.0, "revolut"),
        account.db,
    )
    text = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,AAPL,buy,10,100.00,EUR,0,revolut Apple\n"
        "2024-03-01,AAPL,sell,5,80.00,EUR,2.00,revolut Apple\n"
        "2024-04-01,AAPL,dividend,0,4.00,EUR,0,revolut Apple\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(text)).json()
    sale = next(r for r in payload["importable"] if r["action"] == "sell")
    assert sale["gain"] == pytest.approx((5 * 80 - 2) / (5 * 50) - 1)
    dividend = next(r for r in payload["importable"] if r["action"] == "dividend")
    assert dividend["gain"] is None


def test_quotes_that_hang_cost_the_gain_not_the_preview(
    client, account, signed_in, monkeypatch
):
    import time as clock


    patch_import(monkeypatch, "QUOTES_BUDGET_S", 0.05)
    patch_loaders(
        monkeypatch, "quotes", lambda tickers: clock.sleep(1) or {}
    )
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert [row["gain"] for row in payload["importable"]] == [None, None]


def test_each_row_carries_the_money_it_moves_in_the_readers_currency(
    client, account, signed_in, monkeypatch
):
    """Cash is the book's own reading of a row (a buy's shares plus fee, a
    sale's proceeds less fee, a dividend's amount) and a buy's worth is its
    shares at today's quote: per row, so the page can sum what it writes."""
    quoted(monkeypatch, {"AAPL": (120.0, "EUR")})
    text = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,AAPL,buy,10,100.00,EUR,1.00,revolut Apple\n"
        "2024-03-01,AAPL,sell,5,80.00,EUR,2.00,revolut Apple\n"
        "2024-04-01,AAPL,dividend,0,4.00,EUR,0,revolut Apple\n"
        "2024-04-02,AAPL,fee,0,0,EUR,1.00,revolut Apple\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(text)).json()
    assert payload["base"] == "EUR"
    by = {row["action"]: row for row in payload["importable"]}
    assert by["buy"]["cash"] == pytest.approx(1001.0)
    assert by["buy"]["worth"] == pytest.approx(1200.0)
    assert by["sell"]["cash"] == pytest.approx(398.0)
    assert by["sell"]["worth"] == pytest.approx(600.0)
    assert by["dividend"]["cash"] == pytest.approx(4.0)
    assert by.get("fee", {}).get("cash") is None


def test_money_is_converted_at_the_trade_date_and_worth_at_todays_rate(
    client, account, signed_in, monkeypatch
):
    from stocks.data import fx

    quoted(monkeypatch, {"AAPL": (120.0, "USD")})
    rates = {"2024-01-02": 0.5}
    monkeypatch.setattr(
        fx, "rate_on", lambda day, code, base: rates.get(str(day), 0.25)
    )
    text = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,AAPL,buy,10,100.00,USD,0,revolut Apple\n"
    )
    row = signed_in.post("/v1/import/preview", json=body(text)).json()["importable"][0]
    assert row["cash"] == pytest.approx(10 * 100 * 0.5)
    assert row["worth"] == pytest.approx(10 * 120 * 0.25)


def test_rates_that_hang_cost_the_money_not_the_preview(
    client, account, signed_in, monkeypatch
):
    import time as clock

    from stocks.data import fx

    patch_import(monkeypatch, "MONEY_BUDGET_S", 0.05)
    monkeypatch.setattr(
        fx, "rate_on", lambda day, code, base: clock.sleep(1) or 1.0
    )
    text = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,AAPL,buy,10,100.00,USD,0,revolut Apple\n"
    )
    response = signed_in.post("/v1/import/preview", json=body(text))
    assert response.status_code == 200
    row = response.json()["importable"][0]
    assert row["cash"] is None and row["worth"] is None


def test_a_platform_nobody_ships_is_a_404_not_a_silent_fallback(
    client, account, signed_in
):
    """`platforms.by_key` falls back to the first platform, which is right for a
    stale selectbox and wrong here: it would answer "0 importable rows"."""
    response = signed_in.post("/v1/import/preview", json=body(platform="etrade"))
    assert response.status_code == 404


def test_content_that_is_not_base64_is_refused(client, account, signed_in):
    response = signed_in.post(
        "/v1/import/preview", json=body() | {"content": "not base64!!"}
    )
    assert response.status_code == 422


def test_an_oversized_statement_is_refused_before_it_is_parsed(
    client, account, signed_in, monkeypatch
):
    # The cap shrunk for the test: sending 50 MB of base64 through a test
    # client proves nothing a kilobyte does not.

    patch_import(monkeypatch, "MAX_BYTES", 1024)
    huge = base64.b64encode(b"x" * 1025).decode()
    response = signed_in.post("/v1/import/preview", json=body() | {"content": huge})
    assert response.status_code == 413


def test_an_xlsx_that_inflates_past_the_ceiling_is_refused_unopened(
    client, account, signed_in, monkeypatch
):
    """A few KB on the wire, gigabytes once the sheet XML is expanded: the
    zip's own directory says so before openpyxl or pandas touch it."""
    import io
    import zipfile

    from stocks.portfolio import upload_guard

    monkeypatch.setattr(upload_guard, "MAX_UNZIPPED", 64 * 1024)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b"0" * (65 * 1024))
    content = base64.b64encode(packed.getvalue()).decode()
    response = signed_in.post(
        "/v1/import/preview",
        json=body() | {"filename": "bomb.xlsx", "content": content},
    )
    assert response.status_code == 413


def test_a_pdf_past_the_page_ceiling_is_refused():
    from types import SimpleNamespace

    from stocks.portfolio import upload_guard

    pdf = SimpleNamespace(pages=[object()] * (upload_guard.MAX_PDF_PAGES + 1))
    with pytest.raises(upload_guard.TooCostly):
        upload_guard.pages(pdf)
    pdf.pages = pdf.pages[:-1]
    assert len(upload_guard.pages(pdf)) == upload_guard.MAX_PDF_PAGES


def test_the_cap_is_well_past_a_real_statement():
    """Not 8 MB any more: a decade of activity as a PDF runs to tens."""
    from stocks.api.routes import import_statement

    assert import_statement.MAX_BYTES >= 50 * 1024 * 1024


def test_a_statement_with_nothing_in_it_is_unreadable_not_empty(
    client, account, signed_in
):
    """No transaction and not even a skipped line: a file from the wrong
    platform or the wrong export. The page says "is this a … statement?", and
    a preview of zero rows would say nothing."""
    header_only = "date,ticker,action,quantity,price,currency,fee,note\n"
    response = signed_in.post("/v1/import/preview", json=body(header_only))
    assert response.status_code == 422
    assert "no transactions" in response.json()["detail"]


def test_a_symbol_the_market_quotes_carries_no_unknown_ticker_warning(
    client, account, signed_in, monkeypatch
):
    """The page's live lookup, on this surface too: without it the same
    statement read clean there and warned here."""

    unusual = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,ZZZQX.DE,buy,10,100.00,EUR,1.00,revolut Something\n"
    )

    def keys(payload):
        return [i["key"] for i in payload["importable"][0]["issues"]]

    blind = signed_in.post("/v1/import/preview", json=body(unusual)).json()
    assert "validate.unknown_ticker" in keys(blind)

    asked: list[str] = []
    patch_import(
        monkeypatch, "_ticker_exists", lambda t: asked.append(t) or True
    )
    seen = signed_in.post("/v1/import/preview", json=body(unusual)).json()
    assert "validate.unknown_ticker" not in keys(seen)
    signed_in.post("/v1/import/preview", json=body(unusual))
    assert asked == ["ZZZQX.DE"], "a definite answer is remembered"


def test_a_lookup_that_hangs_is_given_up_on(client, account, signed_in, monkeypatch):
    """A worker thread is not a spinner: past the budget the answer is "could
    not check", the warning stays, and the preview still comes back."""
    import time as clock

    from stocks.api.routes import import_statement

    patch_import(monkeypatch, "LOOKUP_BUDGET_S", 0.05)
    patch_import(
        monkeypatch, "_ticker_exists", lambda t: clock.sleep(1) or True
    )
    unusual = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,ZZZQX.DE,buy,10,100.00,EUR,1.00,revolut Something\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(unusual)).json()
    issues = [i["key"] for i in payload["importable"][0]["issues"]]
    assert "validate.unknown_ticker" in issues
    assert import_statement._exists_memo == {}, "a timeout is not remembered"
    assert payload["unlisted"] == [], "could not check is not a verdict"


def test_a_code_the_quotes_hear_disowned_is_asked_about(
    client, account, signed_in, monkeypatch
):
    """On a slow Yahoo the lookup gives up with no verdict and the quote request
    reaches it: the reader is asked which company it is all the same."""
    from stocks.data import fetch

    patch_import(monkeypatch, "_ticker_exists", lambda t: None)

    def quotes(tickers):
        fetch.mark_unlisted("ZZZQX")
        return {}

    patch_loaders(monkeypatch, "quotes", quotes)
    unusual = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,ZZZQX,buy,10,100.00,EUR,1.00,revolut Something\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(unusual)).json()
    assert payload["unlisted"] == ["ZZZQX"]


def test_a_symbol_yahoo_says_it_does_not_list_is_named_in_the_preview(
    client, account, signed_in, monkeypatch
):
    """The rows go in, but hold at cost with no price: the reader has to hear
    which ones before committing, not find n/a on the portfolio later."""

    patch_import(monkeypatch, "_ticker_exists", lambda t: False)
    unusual = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,ZZZQX,buy,10,100.00,EUR,1.00,revolut Something\n"
        "2024-01-03,AAPL,buy,1,100.00,EUR,1.00,revolut Apple\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(unusual)).json()
    assert len(payload["importable"]) == 2
    assert payload["unlisted"] == ["ZZZQX"]


def test_a_code_the_book_already_holds_is_flagged_once_yahoo_disowns_it(
    client, account, signed_in, monkeypatch
):
    """A bare broker code in the ledger counts as known, so every later
    statement carrying it read clean while it sat unpriced. The price pass's
    verdict (`fetch.unlisted`) takes it back out of the known set — and is
    trusted without asking Yahoo a second time."""
    from stocks.data import fetch

    ledger.add_many(
        [Transaction("2024-01-02", "SAN", "buy", 10, 4.0, "EUR", 0.0, note="manual")],
        account.db,
    )
    asked: list[str] = []
    patch_import(
        monkeypatch, "_ticker_exists", lambda t: asked.append(t) or True
    )
    again = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-06-03,SAN,buy,5,4.50,EUR,1.00,revolut Santander\n"
    )

    before = signed_in.post("/v1/import/preview", json=body(again)).json()
    assert before["importable"][0]["issues"] == []
    assert before["unlisted"] == []

    fetch.mark_unlisted("SAN")
    after = signed_in.post("/v1/import/preview", json=body(again)).json()
    warning = after["importable"][0]["issues"]
    assert [i["key"] for i in warning] == ["validate.unknown_ticker"]
    assert warning[0]["params"]["sources"].endswith("/yfinance")
    assert after["unlisted"] == ["SAN"]
    assert asked == [], "the download's verdict needs no second lookup"


def test_a_code_yahoo_disowns_but_its_search_places_imports_clean(
    client, account, signed_in, monkeypatch
):
    """Revolut prints Siemens as "SIE"; Yahoo quotes no bare SIE but lists
    SIE.DE. The search is asked on the trade currency's venues, and a hit
    makes the row known — no warning, not named as unpriced — and teaches the
    price path the symbol."""
    from stocks.data import fetch, symbols

    asked: list[tuple[str, str]] = []

    def search(code, currency, **_):
        asked.append((code, currency))
        return {"SIE": "SIE.DE"}.get(code)

    patch_import(monkeypatch, "_ticker_exists", lambda t: False)
    monkeypatch.setattr(symbols, "symbol_for_code", search)
    statement = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,SIE,buy,2,150.00,EUR,1.00,revolut Siemens\n"
        "2024-01-03,ZZZQX,buy,10,100.00,EUR,1.00,revolut Something\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(statement)).json()
    issues = {row["ticker"]: row["issues"] for row in payload["importable"]}
    assert issues["SIE"] == []
    assert payload["unlisted"] == ["ZZZQX"]
    assert sorted(asked) == [("SIE", "EUR"), ("ZZZQX", "EUR")]

    # What the search learned, the price path reads (the fake stood in for the
    # write the real one makes).
    symbols._code_memo = {"SIE": "SIE.DE"}
    assert fetch.resolve("SIE") == "SIE.DE"


def test_a_quote_check_that_cannot_say_still_asks_the_search(
    client, account, signed_in, monkeypatch
):
    """yfinance 1.7 raises on a bare code it has no quote for (KeyError
    'currentTradingPeriod'), so the quote check answers "could not ask", not
    "no". The search still runs on that — a Revolut statement of nine euro
    codes warned on all 35 rows without it — and each code is asked once,
    however many rows trade it."""

    quoted: list[str] = []
    searched: list[str] = []
    patch_import(
        monkeypatch, "_ticker_exists", lambda t: quoted.append(t) and None
    )
    monkeypatch.setattr(
        symbols,
        "symbol_for_code",
        lambda code, currency, **_: searched.append(code) or {"SIE": "SIE.DE"}.get(code),
    )
    statement = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,SIE,buy,2,150.00,EUR,1.00,revolut Siemens\n"
        "2024-01-05,SIE,buy,3,152.00,EUR,1.00,revolut Siemens\n"
        "2024-01-03,ZZZQX,buy,10,100.00,EUR,1.00,revolut Something\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(statement)).json()
    issues = {row["ticker"]: row["issues"] for row in payload["importable"]}
    assert issues["SIE"] == []
    assert [i["key"] for i in issues["ZZZQX"]] == ["validate.unknown_ticker"]
    assert payload["unlisted"] == [], "no venue after could-not-ask is no verdict"
    assert searched.count("SIE") == 1 and quoted.count("SIE") <= 2


def test_a_code_nothing_places_is_asked_of_the_chart(
    client, account, signed_in, monkeypatch
):
    """The quote check could not say and the search found no venue: the chart
    has the last word. Its "No data found" makes the code unlisted on the first
    preview — not only after the book's own download heard it — so the page
    can offer the code's lines right away; bars make it known."""

    charted: list[str] = []
    patch_import(
        monkeypatch, "_charted",
        lambda t, budget: charted.append(t) or {"MRLQ": False, "NEWCO": True}.get(t),
    )
    statement = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2026-08-20,MRLQ,buy,10,14.05,EUR,1.00,revolut Merlin\n"
        "2026-09-15,MRLQ,buy,10,12.42,EUR,1.00,revolut Merlin\n"
        "2026-09-16,NEWCO,buy,5,20.00,EUR,1.00,revolut Newco\n"
        "2026-09-17,ZZZQX,buy,5,20.00,EUR,1.00,revolut Something\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(statement)).json()
    issues = {row["ticker"]: row["issues"] for row in payload["importable"]}
    assert payload["unlisted"] == ["MRLQ"]
    assert issues["NEWCO"] == []
    assert [i["key"] for i in issues["ZZZQX"]] == ["validate.unknown_ticker"]
    assert charted.count("MRLQ") == 1, "asked once however many rows trade it"


def test_the_chart_is_not_asked_of_a_code_the_search_places(
    client, account, signed_in, monkeypatch
):

    charted: list[str] = []
    patch_import(
        monkeypatch, "_charted", lambda t, budget: charted.append(t) or False
    )
    monkeypatch.setattr(
        symbols,
        "symbol_for_code",
        lambda code, currency, **_: {"SIE": "SIE.DE"}.get(code),
    )
    statement = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,SIE,buy,2,150.00,EUR,1.00,revolut Siemens\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(statement)).json()
    assert payload["unlisted"] == [] and charted == []


def test_the_chart_reads_yahoos_404_as_unlisted(monkeypatch):
    """`fetch_many` files a "No data found" under `fetch.unlisted`; anything
    else short of bars is not a verdict."""
    from stocks.data import fetch

    fetch.clear_unlisted()
    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 0)

    def download(tickers, period, budget):
        assert period == "5d" and budget == 2.0
        if tickers == ["GONE"]:
            fetch.mark_unlisted("GONE")
        return {"LIVE": object()} if tickers == ["LIVE"] else {}

    monkeypatch.setattr(fetch, "fetch_many", download)
    try:
        assert _real_charted("GONE", 2.0) is False
        assert _real_charted("LIVE", 2.0) is True
        assert _real_charted("MUTE", 2.0) is None
        assert _real_charted("GONE", 0) is None, "no budget, no ask"
    finally:
        fetch.clear_unlisted()


def test_the_chart_is_not_asked_of_a_throttled_yahoo(monkeypatch):
    from stocks.data import fetch

    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 30)
    monkeypatch.setattr(
        fetch, "fetch_many", lambda *a, **k: pytest.fail("asked a throttled Yahoo")
    )
    assert _real_charted("GONE", 2.0) is None


def test_a_search_that_runs_out_of_time_is_not_a_verdict(
    client, account, signed_in, monkeypatch
):
    """Yahoo said no to the bare code and the venue search did not answer in
    time: "could not check", not "will import unpriced"."""
    import threading


    released = threading.Event()
    patch_import(monkeypatch, "LOOKUP_BUDGET_S", 0.3)
    patch_import(monkeypatch, "_ticker_exists", lambda t: False)
    monkeypatch.setattr(
        symbols,
        "symbol_for_code",
        lambda code, currency, **_: released.wait(5) and None,
    )
    statement = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,SIE,buy,2,150.00,EUR,1.00,revolut Siemens\n"
    )
    try:
        payload = signed_in.post("/v1/import/preview", json=body(statement)).json()
    finally:
        released.set()
    assert payload["unlisted"] == []


def test_a_code_the_map_holds_on_a_floor_is_asked_for_its_home_line(
    account, monkeypatch
):
    """MEQA was imported before the search looked past Frankfurt, so the book
    knows it and validation never looks it up: the statement's ISIN and fills
    are put to the search anyway, and the price check it is handed reads the
    candidate's close against the fills."""
    from stocks.api.routes import import_statement
    from stocks.data import symbols
    from stocks.portfolio.statement import ParseResult

    asked = []

    def search(code, currency, *, isin="", vet=None):
        asked.append((code, currency, isin, vet("MRL.MC"), vet("MEQA.SG")))
        return "MRL.MC"

    monkeypatch.setattr(symbols, "symbol_for_code", search)
    monkeypatch.setattr(
        fetch,
        "close_on",
        lambda symbol, day: {"MRL.MC": 12.1, "MEQA.SG": 9.0}.get(symbol),
    )
    symbols._code_memo = {"MEQA": "MEQA.F", "SIE": "SIE.DE"}
    parsed = ParseResult(
        transactions=[
            Transaction(
                "2025-01-02", "MEQA", "buy", 10, 12.0, "EUR", 0.0, note="revolut"
            ),
            Transaction("2025-01-02", "SIE", "buy", 1, 200.0, "EUR", 0.0, note="revolut"),
        ],
        isins={"MEQA": "ES0105025003", "SIE": "DE0007236101"},
    )
    import_statement._validated(account, parsed)
    assert asked == [("MEQA", "EUR", "ES0105025003", True, False)]


# ------------------------------------------- the line a code was traded on

MERLIN_ROWS = [
    {"symbol": symbol, "quoteType": kind, "longname": name, "exchDisp": venue}
    for symbol, kind, name, venue in (
        ("MEQA.F", "EQUITY", "Merlin Properties SOCIMI S.A. A", "Frankfurt"),
        ("MRL.MC", "EQUITY", "Merlin Properties SOCIMI, S.A.", "Madrid"),
        ("MRPRF", "EQUITY", "Merlin Properties SOCIMI", "OTC"),
        ("MRL.MC", "EQUITY", "dup", "Madrid"),
        ("MERL.MC", "MUTUALFUND", "a fund", "Madrid"),
    )
]
MEQA_FILLS = [
    {"date": "2025-01-02", "price": 12.0},
    {"date": "2025-01-02", "price": 12.2},
    {"date": "2024-12-20", "price": 11.0},
    {"date": "2024-11-04", "price": 99.0},
]


def merlin(**extra) -> dict:
    return {"code": "MEQA", "currency": "EUR", "fills": MEQA_FILLS, **extra}


@pytest.fixture
def picker(monkeypatch):
    """A Yahoo that does not quote MEQA bare, finds Merlin's lines by name and
    closed MRL.MC near the fills and MEQA.F nowhere near. Returns the queries
    the search was asked."""

    closes = {
        ("MRL.MC", "2025-01-02"): 12.1,
        ("MRL.MC", "2024-12-20"): 11.2,
        ("MEQA.F", "2025-01-02"): 9.0,
    }
    queries = []
    patch_import(monkeypatch, "_ticker_exists", lambda ticker: False)
    monkeypatch.setattr(fetch, "ticker_aliases", lambda: {})
    monkeypatch.setattr(
        fetch, "close_on", lambda symbol, day: closes.get((symbol, day))
    )
    monkeypatch.setattr(
        symbols,
        "_quotes",
        lambda query, count, min_len=1: queries.append(query) or MERLIN_ROWS,
    )
    return queries


def test_a_code_is_offered_the_lines_its_name_finds_priced_on_its_fills(
    account, signed_in, picker
):
    response = signed_in.post("/v1/import/venues", json=merlin(query="Merlin"))
    assert response.status_code == 200
    payload = response.json()
    assert picker == ["Merlin"]
    assert (payload["day"], payload["price"]) == ("2025-01-02", 12.2)
    # Euro lines only, once each, the floor last; the fund and the OTC are out.
    assert [(o["symbol"], o["close"], o["agrees"]) for o in payload["options"]] == [
        ("MRL.MC", 12.1, True),
        ("MEQA.F", 9.0, False),
    ]


def test_with_no_name_the_code_suggests_what_it_could_be(account, signed_in, picker):
    """The code finds a floor's line, and that line's name the issuer's own.
    Only a line whose closes fit is offered: MEQA.F is ruled out."""
    payload = signed_in.post("/v1/import/venues", json=merlin()).json()
    assert picker == ["MEQA", "Merlin Properties"]
    assert [(o["symbol"], o["confidence"]) for o in payload["options"]] == [
        ("MRL.MC", "high")
    ]


def test_the_name_the_statement_prints_is_searched_first(account, signed_in, picker):
    signed_in.post("/v1/import/venues", json=merlin(name="Merlin Properties SOCIMI SA"))
    assert picker[0] == "Merlin Properties"


def test_a_search_the_reader_makes_carries_no_confidence(account, signed_in, picker):
    payload = signed_in.post("/v1/import/venues", json=merlin(query="Merlin")).json()
    assert [o["confidence"] for o in payload["options"]] == [None, None]


def _option(symbol, name, agrees, confidence=None):
    from stocks.api.routes.import_statement.venue_lines import VenueOption

    return VenueOption(
        symbol=symbol, name=name, exchange="", close=1.0, agrees=agrees,
        confidence=confidence,
    )


def test_two_lines_of_one_company_are_one_suggestion_and_two_companies_two_maybes():
    from stocks.api.routes.import_statement.venue_lines import _suggested

    solaria = [
        _option("SLR.MC", "Solaria Energía y Medio Ambiente, S.A.", True, "high"),
        _option("AOR.DE", "Solaria Energia Y Medio Ambi. A", True, "high"),
    ]
    assert [(o.symbol, o.confidence) for o in _suggested(solaria)] == [
        ("SLR.MC", "high")
    ]
    both = _suggested([*solaria, _option("X.MC", "Xerta Holding SA", True, "high")])
    assert [(o.symbol, o.confidence) for o in both] == [
        ("SLR.MC", "possible"),
        ("X.MC", "possible"),
    ]
    # Nothing fits: only what could not be priced is worth showing.
    left = _suggested([_option("A", "A", False), _option("B", "B", None)])
    assert [o.symbol for o in left] == ["B"]


def test_a_printed_name_is_offered_the_companies_it_is_like(
    account, signed_in, monkeypatch
):
    from stocks.data import symbols

    monkeypatch.setattr(
        symbols,
        "lines_named",
        lambda name, currency: [
            ("AAPL", "Apple Inc.", "NMS", 1.0),
            ("APLE", "Apple Hospitality REIT, Inc.", "NYQ", 0.8),
            ("FIG", "Figma, Inc.", "NYQ", 0.3),
        ],
    )
    response = signed_in.get("/v1/import/like", params={"name": "APPLE INC"})
    assert response.status_code == 200
    assert [(o["symbol"], o["confidence"]) for o in response.json()["options"]] == [
        ("AAPL", "high"),
        ("APLE", "possible"),
    ]


def test_the_reading_says_which_step_it_is_on(account, signed_in, monkeypatch):
    """What the page polls while the preview is out: every step in order, what
    the file turned out to hold, and nothing once it has answered."""
    from stocks import progress
    from stocks.api.routes.import_statement import statements

    seen = []
    moved = progress.step

    def step(name, total=0):
        moved(name, total)
        seen.append(signed_in.get("/v1/import/progress").json())

    monkeypatch.setattr(progress, "step", step)
    real = statements._read
    monkeypatch.setattr(
        statements,
        "_read",
        lambda *a, **k: (
            seen.append(signed_in.get("/v1/import/progress").json()), real(*a, **k)
        )[1],
    )
    response = signed_in.post("/v1/import/preview", json=body())
    assert response.status_code == 200
    steps = [s["step"] for s in seen]
    assert steps[0] == "read"
    assert steps[-3:] == ["companies", "prices", "totals"]
    assert seen[-1]["rows"] > 0
    assert seen[steps.index("companies")]["total"] > 0
    assert signed_in.get("/v1/import/progress").json()["step"] is None


def test_a_line_that_closed_near_the_fills_becomes_the_codes_answer(
    account, signed_in, picker
):
    from stocks.data import fetch, symbols

    fetch.mark_unlisted("MEQA")
    response = signed_in.post("/v1/import/venue", json=merlin(symbol="mrl.mc"))
    assert response.status_code == 200
    assert response.json() == {"code": "MEQA", "symbol": "MRL.MC"}
    assert symbols.code_symbol("MEQA") == "MRL.MC"
    assert fetch.resolve("MEQA") == "MRL.MC"
    assert json.loads(symbols.CODE_CACHE.read_text()) == {"MEQA": "MRL.MC"}
    assert not fetch.unlisted({"MEQA"})  # the download asks MRL.MC next


def test_a_code_just_placed_is_called_what_it_is(account, signed_in, picker):
    """Asked for before the pick, its bare face is not kept for the day."""
    from stocks.data import fetch

    def face():
        found = signed_in.get("/v1/market/profiles?tickers=MEQA").json()["profiles"][0]
        return found["symbol"], found["name"]

    fetch.mark_unlisted("MEQA")
    assert face() == ("MEQA", "")
    options = signed_in.post("/v1/import/venues", json=merlin(query="merlin")).json()
    called = {o["symbol"]: o["name"] for o in options["options"]}["MRL.MC"]
    signed_in.post("/v1/import/venue", json=merlin(symbol="MRL.MC"))
    assert called
    assert face() == ("MRL.MC", called)


@pytest.mark.parametrize(
    "pick",
    [
        pytest.param({"symbol": "MEQA.F"}, id="closed-elsewhere"),
        pytest.param({"symbol": "MRL"}, id="not-a-euro-line"),
        pytest.param({"symbol": "MRL.MC", "currency": "USD"}, id="not-a-dollar-line"),
    ],
)
def test_a_line_the_fills_do_not_prove_is_refused(account, signed_in, picker, pick):
    from stocks.data import symbols

    response = signed_in.post("/v1/import/venue", json=merlin(**pick))
    assert response.status_code == 409
    assert symbols.code_symbol("MEQA") is None


def test_a_code_something_already_prices_is_not_this_pick_to_move(
    account, signed_in, picker, monkeypatch
):
    """The map is every account's: a code another statement placed, a code
    Yahoo quotes as it is, and one its search places now all keep their
    answer, whatever fills this pick brings."""
    from stocks.data import symbols

    symbols._code_memo = {"MEQA": "MEQA.F"}
    response = signed_in.post("/v1/import/venue", json=merlin(symbol="MRL.MC"))
    assert response.status_code == 409
    assert symbols.code_symbol("MEQA") == "MEQA.F"

    symbols._code_memo = {}
    patch_import(monkeypatch, "_ticker_exists", lambda ticker: True)
    response = signed_in.post("/v1/import/venue", json=merlin(symbol="MRL.MC"))
    assert response.status_code == 409

    patch_import(monkeypatch, "_ticker_exists", lambda ticker: False)
    monkeypatch.setattr(
        symbols, "symbol_for_code", lambda code, currency, **_: "MRL.MC"
    )
    response = signed_in.post("/v1/import/venue", json=merlin(symbol="MRL.MC"))
    assert response.status_code == 409


def test_a_yahoo_that_cannot_be_asked_is_a_retry_not_a_verdict(
    account, signed_in, picker, monkeypatch
):
    from stocks.data import symbols

    patch_import(monkeypatch, "_ticker_exists", lambda ticker: None)
    response = signed_in.post("/v1/import/venue", json=merlin(symbol="MRL.MC"))
    assert response.status_code == 503
    assert symbols.code_symbol("MEQA") is None


def test_a_quote_check_that_cannot_say_is_settled_by_the_chart(
    account, signed_in, picker, monkeypatch
):
    """yfinance raises on a code Yahoo has no quote for, so the pick asks the
    chart — on whichever instance it lands, not only the one whose preview
    heard the 404."""
    from stocks.data import symbols

    patch_import(monkeypatch, "_ticker_exists", lambda ticker: None)
    patch_import(
        monkeypatch, "_charted", lambda t, budget: {"MEQA": False}.get(t)
    )
    response = signed_in.post("/v1/import/venue", json=merlin(symbol="MRL.MC"))
    assert response.status_code == 200
    assert symbols.code_symbol("MEQA") == "MRL.MC"

    patch_import(monkeypatch, "_charted", lambda t, budget: True)
    response = signed_in.post(
        "/v1/import/venue", json=merlin(code="OZTA", symbol="MRL.MC")
    )
    assert response.status_code == 409, "a code with bars is priced as it is"


def test_a_token_cannot_pick_a_line(client, account, picker):
    for url, payload in (
        ("/v1/import/venues", merlin()),
        ("/v1/import/venue", merlin(symbol="MRL.MC")),
    ):
        response = client.post(url, params=WHO, headers=AUTH, json=payload)
        assert response.status_code == 403, url


# ------------------------------------------- which ticker a row really is


@pytest.fixture
def answers(monkeypatch):
    """The `import.ticker_answer` lines an answer writes."""
    from stocks import obs

    said: list[dict] = []
    real = obs.event

    def event(name, **fields):
        if name == "import.ticker_answer":
            said.append(fields)
        else:
            real(name, **fields)

    patch_import(monkeypatch, "obs", type("Obs", (), {**vars(obs), "event": event}))
    return said


def test_a_ticker_the_reader_confirms_is_kept_and_counted(
    account, signed_in, picker, answers
):
    response = signed_in.post("/v1/import/ticker", json=merlin(code="meqa.f"))
    assert response.status_code == 200
    assert response.json() == {"code": "MEQA.F", "symbol": "MEQA.F", "answer": "kept"}
    assert answers == [
        {"code": "MEQA.F", "symbol": "MEQA.F", "answer": "kept", "why": "doubt"}
    ]


def test_a_ticker_the_reader_corrects_is_checked_against_the_fills(
    account, signed_in, picker, answers
):
    """The search and the fills stay out of the log: two tickers and a verdict."""
    from stocks.data import symbols

    response = signed_in.post(
        "/v1/import/ticker",
        json=merlin(code="MEQA.F", symbol="mrl.mc", why="reader", query="Merlin"),
    )
    assert response.status_code == 200
    assert response.json() == {"code": "MEQA.F", "symbol": "MRL.MC", "answer": "fixed"}
    assert answers == [
        {"code": "MEQA.F", "symbol": "MRL.MC", "answer": "fixed", "why": "reader"}
    ]
    # The rows carry the answer back with the commit; the shared map is untouched.
    assert symbols.code_symbol("MEQA.F") is None
    assert all_transactions(account.db) == []


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"symbol": "MEQA.F"}, id="closed-elsewhere"),
        pytest.param({"symbol": "MEQA"}, id="the-ticker-it-has"),
        pytest.param({"symbol": "MRL"}, id="not-a-euro-line"),
        pytest.param({"symbol": "MRL.MC", "currency": "USD"}, id="not-a-dollar-line"),
    ],
)
def test_a_correction_the_fills_do_not_prove_is_refused(
    account, signed_in, picker, answers, answer
):
    response = signed_in.post("/v1/import/ticker", json=merlin(**answer))
    assert response.status_code == 409
    assert answers == []


def test_a_correction_yahoo_cannot_price_is_a_retry(
    account, signed_in, picker, answers, monkeypatch
):
    monkeypatch.setattr(fetch, "close_on", lambda symbol, day: None)
    response = signed_in.post("/v1/import/ticker", json=merlin(symbol="MRL.MC"))
    assert response.status_code == 503
    assert answers == []


def test_a_token_cannot_answer_for_a_ticker(client, account, picker):
    response = client.post(
        "/v1/import/ticker", params=WHO, headers=AUTH, json=merlin(symbol="MRL.MC")
    )
    assert response.status_code == 403


# A euro "ALV" is Allianz; the bare ALV Yahoo quotes is Autoliv, in dollars.
ALLIANZ = (
    "date,ticker,action,quantity,price,currency,fee,note\n"
    "2025-03-03,ALV,buy,2,248.60,EUR,1.00,revolut Allianz\n"
)


@pytest.fixture
def venues(monkeypatch):
    """The relabel's Yahoo: it quotes every code bare, offers ALV.DE and ALV.F
    for ALV, closed ALV.DE at 249.10 and Autoliv at 95 USD on the fill's day,
    and the dollar buys 0.92 of anything. Returns the closes, to empty."""
    from stocks.portfolio import venue

    closes = {("ALV.DE", "2025-03-03"): 249.1, ("ALV", "2025-03-03"): 95.0}
    monkeypatch.setattr(venue, "pick", _real_pick)
    patch_import(monkeypatch, "_ticker_exists", lambda t: True)
    monkeypatch.setattr(
        symbols,
        "listings_for_code",
        lambda code, currency, limit=6: ["ALV.DE", "ALV.F"] if code == "ALV" else [],
    )
    monkeypatch.setattr(
        fetch, "close_on", lambda symbol, day: closes.get((symbol, day))
    )
    monkeypatch.setattr(fx, "rate_on", lambda day, base, quote: 0.92)
    return closes


def test_a_euro_code_yahoo_quotes_in_dollars_previews_under_its_venue(
    client, account, signed_in, venues
):
    payload = signed_in.post("/v1/import/preview", json=body(ALLIANZ)).json()
    [row] = payload["importable"]
    assert (row["ticker"], row["issues"]) == ("ALV.DE", [])
    assert payload["unlisted"] == []
    assert all_transactions(account.db) == [], "a preview still writes nothing"


def test_a_venue_no_price_confirms_leaves_the_code_as_printed(
    client, account, signed_in, venues
):
    venues.clear()  # throttled, or no history that day
    payload = signed_in.post("/v1/import/preview", json=body(ALLIANZ)).json()
    assert [row["ticker"] for row in payload["importable"]] == ["ALV"]


def test_a_commit_moves_the_books_euro_rows_and_leaves_the_dollar_ones(
    client, account, signed_in, venues
):
    """The Allianz bought before the fix joins the new row: one position, not
    an Allianz priced as Autoliv beside it. Autoliv stays Autoliv."""
    ledger.add_many(
        [
            Transaction(
                "2025-01-02", "ALV", "buy", 1, 240.0, "EUR", 0.0, note="revolut Allianz"
            ),
            Transaction(
                "2025-01-02", "ALV", "buy", 3, 90.0, "USD", 0.0, note="revolut Autoliv"
            ),
        ],
        account.db,
    )
    payload = signed_in.post("/v1/import/commit", json=body(ALLIANZ)).json()
    assert payload["imported"] == 1
    assert sorted((t.ticker, t.currency) for t in all_transactions(account.db)) == [
        ("ALV", "USD"),
        ("ALV.DE", "EUR"),
        ("ALV.DE", "EUR"),
    ]


def test_a_statement_imported_again_finds_its_rows_under_the_venue(
    client, account, signed_in, venues
):
    signed_in.post("/v1/import/commit", json=body(ALLIANZ))
    venues.clear()  # and Yahoo has started throttling since
    again = signed_in.post("/v1/import/preview", json=body(ALLIANZ)).json()
    assert again["duplicates"] == 1
    assert [row["ticker"] for row in again["importable"]] == ["ALV.DE"]


def test_a_refused_commit_leaves_the_books_codes_alone(
    client, account, signed_in, venues
):
    """Nothing written, nothing moved: the relabel waits for an import that
    lands."""
    ledger.add_many(
        [
            Transaction(
                "2025-01-02", "ALV", "buy", 1, 240.0, "EUR", 0.0, note="revolut Allianz"
            )
        ],
        account.db,
    )
    oversold = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2025-03-03,ALV,sell,50,248.60,EUR,1.00,revolut Allianz\n"
    )
    response = signed_in.post("/v1/import/commit", json=body(oversold))
    assert response.status_code == 422
    assert [t.ticker for t in all_transactions(account.db)] == ["ALV"]


def test_an_oversold_ticker_is_rescued_by_the_split_the_file_never_printed(
    client, account, signed_in, monkeypatch
):
    """A statement of trades alone: 1 share bought, 20 sold after a 20:1. The
    page adds the split row instead of rejecting the sell, and so does this."""

    monkeypatch.setattr(
        fetch, "splits", lambda t: [("2024-02-01", 20.0)]
    )
    split_hidden = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-01-02,AAPL,buy,1,2000.00,USD,0,revolut Apple\n"
        "2024-03-01,AAPL,sell,20,110.00,USD,0,revolut Apple\n"
    )
    payload = signed_in.post("/v1/import/preview", json=body(split_hidden)).json()
    assert payload["rejected"] == []
    assert "split" in [row["action"] for row in payload["importable"]]


def test_every_preview_files_an_anonymised_diagnostic(
    client, account, signed_in, monkeypatch
):
    """What the page records — the parse failure, the empty file and the full
    outcome — tagged with the door the file came through."""
    from stocks.portfolio import diagnostics

    filed: list[dict] = []
    real = diagnostics.report

    def spy(*args, **kwargs):
        filed.append({"n": len(args), **kwargs})
        return real(*args, **kwargs)

    monkeypatch.setattr(diagnostics, "report", spy)
    signed_in.post("/v1/import/preview", json=body())
    signed_in.post("/v1/import/preview", json=body(surface="paste"))
    header_only = "date,ticker,action,quantity,price,currency,fee,note\n"
    signed_in.post("/v1/import/preview", json=body(header_only))
    assert [f["surface"] for f in filed] == ["import", "paste", "import"]
    assert filed[0]["n"] == 5, "the parse and the validation both travel"


def test_a_commit_of_a_previewed_file_is_not_counted_twice(
    client, account, signed_in, monkeypatch
):
    """`expect` means its preview already filed this upload. A blind commit is
    the one attempt nothing else would record."""
    from stocks.portfolio import diagnostics

    filed: list[str] = []
    monkeypatch.setattr(
        diagnostics, "report", lambda *a, **k: filed.append(k["surface"]) or {}
    )
    digest = signed_in.post("/v1/import/preview", json=body()).json()["digest"]
    assert filed == ["import"]
    signed_in.post("/v1/import/commit", json=body(expect=digest))
    assert filed == ["import"]
    signed_in.post("/v1/import/commit", json=body(OVERSELL))
    assert filed == ["import", "import"]


def test_the_surface_is_one_of_the_two_doors(client, account, signed_in):
    response = signed_in.post("/v1/import/preview", json=body(surface="email"))
    assert response.status_code == 422


# --------------------------------------------------------------------- commit


def test_a_commit_writes_the_importable_rows(client, account, signed_in):
    payload = signed_in.post("/v1/import/commit", json=body()).json()
    assert payload["imported"] == 2
    assert len(payload["tx_ids"]) == 2
    assert {t.ticker for t in all_transactions(account.db)} == {"AAPL", "MSFT"}


def test_a_commit_refuses_a_file_that_is_not_the_one_previewed(
    client, account, signed_in
):
    digest = signed_in.post("/v1/import/preview", json=body()).json()["digest"]
    response = signed_in.post(
        "/v1/import/commit", json=body(OVERSELL, expect=digest)
    )
    assert response.status_code == 409
    assert all_transactions(account.db) == []


def test_a_commit_leaves_the_rejected_rows_out_and_says_so(
    client, account, signed_in
):
    payload = signed_in.post("/v1/import/commit", json=body(OVERSELL)).json()
    assert payload["imported"] == 1
    assert [row["ticker"] for row in payload["rejected"]] == ["TSLA"]
    assert {t.ticker for t in all_transactions(account.db)} == {"NVDA"}


def test_a_commit_revalidates_instead_of_trusting_the_preview(
    client, account, signed_in
):
    """The ledger moves under both calls: rows that were fresh at preview time
    are duplicates once they have been committed once."""
    first = signed_in.post("/v1/import/commit", json=body()).json()
    assert first["imported"] == 2
    again = signed_in.post("/v1/import/commit", json=body())
    # Re-importing the same statement adds nothing twice.
    assert again.status_code == 422
    assert "already in the book" in again.json()["detail"]
    assert len(all_transactions(account.db)) == 2


def test_a_commit_leaves_out_only_what_the_book_already_holds(
    client, account, signed_in
):
    signed_in.post("/v1/import/commit", json=body())
    longer = CLEAN + "2024-03-04,MSFT,buy,1,400.00,EUR,1.00,revolut Microsoft\n"
    payload = signed_in.post("/v1/import/commit", json=body(longer)).json()
    assert (payload["imported"], payload["duplicates"]) == (1, 2)
    assert len(all_transactions(account.db)) == 3


def test_duplicates_go_in_only_when_asked_for(client, account, signed_in):
    """Two identical fills on one day are two movements, and only the reader
    can say so."""
    signed_in.post("/v1/import/commit", json=body())
    payload = signed_in.post(
        "/v1/import/commit", json={**body(), "keep_duplicates": True}
    ).json()
    assert (payload["imported"], payload["duplicates"]) == (2, 0)
    assert len(all_transactions(account.db)) == 4


def test_a_statement_with_nothing_importable_is_refused(client, account, signed_in):
    only_bad = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-03-02,TSLA,sell,99,200.00,EUR,1.00,broker one\n"
    )
    response = signed_in.post("/v1/import/commit", json=body(only_bad))
    assert response.status_code == 422


def test_an_unattributed_batch_has_to_be_told_its_broker(client, account, signed_in):
    """The fees and custody views read the book by the note's first word; a
    batch committed without one is tedious to attribute afterwards."""
    unnamed = (
        "date,ticker,action,quantity,price,currency,fee\n"
        "2024-01-02,AAPL,buy,10,100.00,EUR,1.00\n"
    )
    assert signed_in.post("/v1/import/commit", json=body(unnamed)).status_code == 422
    payload = signed_in.post(
        "/v1/import/commit", json=body(unnamed, broker="clicktrade")
    ).json()
    assert payload["broker"] == "clicktrade"
    assert all_transactions(account.db)[0].note.split()[0] == "clicktrade"


def test_a_broker_named_before_is_offered_on_the_next_import(client, account, signed_in):
    """Finizens has no parser: named under "other" once, the next import's
    broker question offers it by name instead of asking for it retyped."""
    first = (
        "date,ticker,action,quantity,price,currency,fee\n"
        "2024-01-02,AAPL,buy,10,100.00,EUR,1.00\n"
    )
    assert signed_in.post(
        "/v1/import/commit", json=body(first, broker="Finizens")
    ).status_code == 200
    second = (
        "date,ticker,action,quantity,price,currency,fee\n"
        "2024-02-02,AAPL,buy,5,110.00,EUR,1.00\n"
    )
    preview = signed_in.post("/v1/import/preview", json=body(second)).json()
    assert preview["needs_broker"] is True
    # Beside the brokers no importer reads yet, by name.
    assert [b["label"] for b in preview["brokers"]] == [
        "eToro", "Finizens", "ING (Broker Naranja)", "MyInvestor", "Renta 4", "XTB",
    ]


@pytest.mark.parametrize("key", platforms.OFFERED_BROKERS)
def test_a_broker_with_no_importer_is_offered_and_kept_under_its_name(
        client, account, signed_in, key):
    text = (
        "date,ticker,action,quantity,price,currency,fee\n"
        "2024-01-02,AAPL,buy,10,100.00,EUR,1.00\n"
    )
    preview = signed_in.post("/v1/import/preview", json=body(text)).json()
    assert key in [b["key"] for b in preview["brokers"]]
    done = signed_in.post("/v1/import/commit", json=body(text, broker=key))
    assert done.status_code == 200
    (row,) = signed_in.get("/v1/portfolio/transactions").json()["transactions"]
    assert row["note"].split()[0] == key



def rows_of(preview: dict) -> list[dict]:
    """The commit's `rows`, as a client builds them from the preview."""
    keep = ("date", "ticker", "action", "quantity", "price", "currency", "fee", "note",
            "line", "ref")
    return [{k: row[k] for k in keep} for row in preview["importable"]
            if not row["duplicate"]]


def held_of(preview: dict) -> list[dict]:
    """The commit's `held`: the booked rows a client sends beside the new."""
    keep = ("date", "ticker", "action", "quantity", "price", "currency", "fee", "note",
            "line", "ref")
    return [{k: row[k] for k in keep} for row in preview["importable"]
            if row["duplicate"] and (row["ref"] or row["line"])]


# Two fills of one order, at two prices; and two equal ones that only the
# broker's own numbers tell apart.
TWO_PRICES = """date,ticker,action,quantity,price,currency,fee,note
2024-05-06,AAPL,buy,2,100.83,EUR,0.35,revolut Apple
2024-05-06,AAPL,buy,2,100.705,EUR,0.35,revolut Apple
"""
TWO_NUMBERS = (
    "Action,Time,ISIN,Ticker,Name,No. of shares,Price / share,"
    "Currency (Price / share),Exchange rate,Total,Currency (Total),ID\n"
    "Market buy,2024-05-06 14:30:15,US0378331005,AAPL,Apple,2,100,EUR,1,200,EUR,A1\n"
    "Market buy,2024-05-06 14:31:15,US0378331005,AAPL,Apple,2,100,EUR,1,200,EUR,A2\n"
)


# Two orders of one share each, told apart by the moment Revolut prints.
TWO_MOMENTS = (
    "Date,Ticker,Type,Quantity,Price per share,Total Amount,Currency,FX Rate\n"
    "2024-05-06T14:31:02.113Z,AAPL,BUY - MARKET,2,$100.00,$200.00,USD,1.05\n"
    "2024-05-06T16:02:45.907Z,AAPL,BUY - MARKET,2,$100.00,$200.00,USD,1.05\n"
)
# Two DEGIRO orders, by their id and the minute each filled.
_DEGIRO_HEAD = (
    "Date,Time,Product,ISIN,Exchange,Venue,Quantity,Price,,Local value,,"
    "Value,,Exchange rate,Transaction costs,,Total,,Order ID\n"
)


def _degiro_buy(time: str, order: str) -> str:
    return (f"06-05-2024,{time},APPLE INC,US0378331005,NDQ,XNAS,2,100.00,USD,"
            f"-200.00,USD,-200.00,USD,,-1.00,USD,-201.00,USD,{order}\n")


TWO_ORDERS = _DEGIRO_HEAD + _degiro_buy("10:01", "o1") + _degiro_buy("15:42", "o2")
# Two Trade Republic bookings, each under its own transaction id.
_TR_HEAD = (
    "datetime,date,account_type,category,type,asset_class,name,symbol,shares,"
    "price,amount,fee,tax,currency,description,transaction_id\n"
)


def _tr_buy(hour: str, number: str) -> str:
    return (f'"2024-05-06T{hour}:00:00Z","2024-05-06","DEFAULT","TRADING","BUY",'
            f'"STOCK","Apple","US0378331005","2","100.00","-200.00","1","0","EUR",'
            f'"","{number}"\n')


TWO_BOOKINGS = _TR_HEAD + _tr_buy("07", "id1") + _tr_buy("13", "id2")


@pytest.mark.parametrize(("platform", "text"), [
    ("generic", TWO_PRICES), ("trading212", TWO_NUMBERS),
    ("revolut", TWO_MOMENTS), ("degiro", TWO_ORDERS),
    ("trade_republic", TWO_BOOKINGS)])
def test_two_fills_of_one_day_reach_the_ledger(
    client, account, signed_in, platform, text
):
    """The preview knows them apart by the file, which the commit never sees."""
    sent = body(text, platform=platform)
    preview = signed_in.post("/v1/import/preview", json=sent).json()
    assert len(rows_of(preview)) == 2
    payload = signed_in.post(
        "/v1/import/commit",
        json={"filename": "ledger.csv", "rows": rows_of(preview), "platform": platform},
    ).json()
    assert payload["imported"] == 2
    assert sum(t.quantity for t in all_transactions(account.db)) == 4

    again = signed_in.post("/v1/import/preview", json=sent).json()
    assert rows_of(again) == []


@pytest.mark.parametrize(("platform", "text"), [
    ("revolut", TWO_MOMENTS), ("degiro", TWO_ORDERS),
    ("trade_republic", TWO_BOOKINGS)])
def test_a_book_that_holds_one_of_two_equal_fills_is_shown_the_other(
    client, account, signed_in, platform, text
):
    """By count, as the ledger keeps no numbers: of two equal fills in the
    file, one booked, one is new."""
    sent = body(text, platform=platform)
    first = rows_of(signed_in.post("/v1/import/preview", json=sent).json())[:1]
    done = signed_in.post(
        "/v1/import/commit",
        json={"filename": "ledger.csv", "rows": first, "platform": platform},
    ).json()
    assert done["imported"] == 1
    again = signed_in.post("/v1/import/preview", json=sent).json()
    assert len(rows_of(again)) == 1 and again["duplicates"] == 1

    # The booked twin goes back beside the new row, and only the new one is
    # written: sent alone, it would be taken for the one the book holds.
    payload = signed_in.post(
        "/v1/import/commit",
        json={"filename": "ledger.csv", "rows": rows_of(again),
              "held": held_of(again), "platform": platform},
    ).json()
    assert payload["imported"] == 1
    assert sum(t.quantity for t in all_transactions(account.db)) == 4
    assert rows_of(signed_in.post("/v1/import/preview", json=sent).json()) == []


def test_the_rows_the_book_holds_are_never_written(client, account, signed_in):
    """`held` only counts. A row sent there that the book turns out not to
    hold is still not this commit's to write."""
    preview = signed_in.post(
        "/v1/import/preview", json=body(TWO_NUMBERS, platform="trading212")
    ).json()
    first, second = rows_of(preview)
    payload = signed_in.post(
        "/v1/import/commit",
        json={"filename": "ledger.csv", "rows": [second], "held": [first],
              "platform": "trading212"},
    ).json()
    assert payload["imported"] == 1
    assert sum(t.quantity for t in all_transactions(account.db)) == 2


def test_two_degiro_parts_in_one_minute_are_still_one_trade(
    client, account, signed_in
):
    """One order filled twice in the same minute prints two lines the file
    gives nothing to tell apart, so they stay with the ordinary check: the
    reader keeps both with "keep duplicates"."""
    text = _DEGIRO_HEAD + _degiro_buy("10:01", "o1") * 2
    preview = signed_in.post(
        "/v1/import/preview", json=body(text, platform="degiro")
    ).json()
    assert len(rows_of(preview)) == 1


def test_the_previewed_rows_are_written_without_the_file(client, account, signed_in):
    preview = signed_in.post("/v1/import/preview", json=body()).json()
    payload = signed_in.post(
        "/v1/import/commit",
        json={"filename": "ledger.csv", "rows": rows_of(preview),
              "platform": preview["platform"]},
    ).json()
    assert payload["imported"] == 2
    assert payload["platform"] == "generic"
    assert {t.ticker for t in all_transactions(account.db)} == {"AAPL", "MSFT"}


def test_the_rows_sent_back_are_validated_against_the_ledger_as_it_is_now(
    client, account, signed_in
):
    """A row the preview called clean can be an oversell by the time it comes
    back — here the buy it leaned on was never sent — and it is left out and
    named, not written."""
    preview = signed_in.post("/v1/import/preview", json=body()).json()
    sell = {**rows_of(preview)[0], "action": "sell", "date": "2024-03-01"}
    payload = signed_in.post(
        "/v1/import/commit",
        json={"filename": "ledger.csv", "rows": [rows_of(preview)[1], sell]},
    ).json()
    assert payload["imported"] == 1
    assert [row["ticker"] for row in payload["rejected"]] == ["AAPL"]
    assert {t.ticker for t in all_transactions(account.db)} == {"MSFT"}


def test_a_row_sent_back_with_an_action_the_ledger_does_not_know_is_refused(
    client, account, signed_in
):
    preview = signed_in.post("/v1/import/preview", json=body()).json()
    rows = rows_of(preview)
    rows[0]["action"] = "teleport"
    response = signed_in.post(
        "/v1/import/commit", json={"filename": "ledger.csv", "rows": rows}
    )
    assert response.status_code == 422
    assert all_transactions(account.db) == []


def test_rows_sent_back_are_never_read_again(client, account, signed_in, monkeypatch):

    preview = signed_in.post("/v1/import/preview", json=body()).json()

    def never(*a, **k):
        raise AssertionError("a commit with rows reads no file")

    patch_import(monkeypatch, "_read", never)
    response = signed_in.post(
        "/v1/import/commit",
        json={"filename": "ledger.csv", "rows": rows_of(preview)},
    )
    assert response.status_code == 200


# -------------------------------------------------------------- who reads it


class _Backend:
    id = "fake"
    needs_key = False


@pytest.fixture
def model(monkeypatch):
    """A model that reads every file as the one NVDA buy, and counts its calls.

    Patched where `autodetect` calls it, with a provider in front so it is
    reached at all (conftest keeps every other test on the parsers alone).
    """
    from stocks.portfolio import autodetect, llm_map
    from stocks.portfolio.statement import ParseResult

    calls: list[str] = []

    def extract(filename, data, provider, api_key, mapping=None, fiat="", using=None):
        calls.append(filename)
        return llm_map.Extraction(
            ParseResult(transactions=[Transaction(
                date="2024-03-01", ticker="NVDA", action="buy", quantity=4,
                price=500.0, currency="EUR", fee=1.0, note="revolut Nvidia",
            )]),
            kind=llm_map.KIND_TRADES,
        )

    monkeypatch.setattr(autodetect.llm_map, "extract", extract)
    patch_import(
        monkeypatch, "_provider", lambda paths, held=None: (_Backend(), "k")
    )
    return calls


def test_the_preview_says_which_parser_read_the_file(client, account, signed_in):
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert payload["platform"] == "generic"
    assert payload["label"]
    assert payload["kind"] == "trades"
    assert payload["unavailable"] is False


def test_a_named_platform_is_tried_first_and_trusted_no_further(
    client, account, signed_in
):
    """The page preselects a platform; a generic ledger uploaded under Revolut
    is still read, by the parser that owns it, and the answer says so."""
    payload = signed_in.post(
        "/v1/import/preview", json=body(platform="revolut")
    ).json()
    assert payload["platform"] == "generic"
    assert len(payload["importable"]) == 2


@pytest.mark.parametrize("named", ["", "llm"])
def test_naming_no_platform_still_reads_the_file(client, account, signed_in, named):
    payload = signed_in.post("/v1/import/preview", json=body(platform=named)).json()
    assert payload["platform"] == "generic"
    assert len(payload["importable"]) == 2


def test_the_model_reads_a_file_no_parser_owns(client, account, signed_in, model):
    foreign = "When,What,Units,Each\n01/03/2024,NVDA,4,500\n"
    payload = signed_in.post(
        "/v1/import/preview", json=body(foreign, filename="extracto.csv")
    ).json()
    assert payload["platform"] == "llm"
    assert payload["label"] == ""
    assert [r["ticker"] for r in payload["importable"]] == ["NVDA"]
    assert model == ["extracto.csv"]


def test_a_parser_that_reads_as_much_as_the_model_wins(
    client, account, signed_in, model
):
    """The parser read every line of the ledger: its read is kept and the
    model is not asked to check it — it is exact where a model is only
    likely, and a model that found more would have made them up."""
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert payload["platform"] == "generic"
    assert [r["ticker"] for r in payload["importable"]] == ["AAPL", "MSFT"]
    assert model == [], "a parser that missed no line is not second-guessed"


def test_a_commit_of_the_previewed_file_does_not_ask_the_model_twice(
    client, account, signed_in, model
):
    foreign = "When,What,Units,Each\n01/03/2024,NVDA,4,500\n"
    preview = signed_in.post(
        "/v1/import/preview", json=body(foreign, filename="extracto.csv")
    ).json()
    payload = signed_in.post(
        "/v1/import/commit",
        json=body(foreign, filename="extracto.csv", expect=preview["digest"]),
    ).json()
    assert payload["platform"] == "llm"
    assert payload["imported"] == 1
    assert len(model) == 1, "the preview's read is remembered for the commit"


@pytest.fixture
def priced(monkeypatch):
    """A Yahoo where NVDA closed at 880 dollars the day the model's row bought
    it at 500 euros, and a dollar was 0.9 euros."""
    closes = {("NVDA", "2024-03-01"): 880.0, ("AAPL", "2024-01-02"): 500.0}
    monkeypatch.setattr(doubts, "find", _real_doubts)
    monkeypatch.setattr(fetch, "close_on", lambda symbol, day: closes.get((symbol, day)))
    monkeypatch.setattr(fetch, "splits", lambda ticker: [])
    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 0)
    monkeypatch.setattr(fx, "rate_on", lambda day, base, quote: 0.9)


FOREIGN = "When,What,Units,Each\n01/03/2024,NVDA,4,500\n"


def test_a_name_the_model_gave_is_held_to_its_prices(
    client, account, signed_in, model, priced
):
    payload = signed_in.post(
        "/v1/import/preview", json=body(FOREIGN, filename="extracto.csv")
    ).json()
    assert payload["platform"] == "llm"
    assert payload["doubted"] == ["NVDA"]
    (bought,) = payload["importable"]
    (issue,) = [i for i in bought["issues"] if i["key"] == "validate.ticker_doubt"]
    assert issue["severity"] == "warning"
    assert issue["params"] == {"ticker": "NVDA", "date": "2024-03-01"}
    assert all_transactions(account.db) == []


def test_a_doubted_row_still_imports(client, account, signed_in, model, priced):
    """The doubt is a question, not a verdict: unanswered, the row is written
    as it was read."""
    preview = signed_in.post(
        "/v1/import/preview", json=body(FOREIGN, filename="extracto.csv")
    ).json()
    payload = signed_in.post(
        "/v1/import/commit",
        json=body(FOREIGN, filename="extracto.csv", expect=preview["digest"]),
    ).json()
    assert payload["imported"] == 1


def test_a_parsers_symbol_is_not_doubted(client, account, signed_in, priced):
    """AAPL at 100 against a close of 500 would be a doubt; a parser copied the
    symbol its broker printed, and nothing is asked."""
    payload = signed_in.post("/v1/import/preview", json=body()).json()
    assert payload["platform"] == "generic"
    assert payload["doubted"] == []

def test_the_demo_book_does_not_survive_a_real_import(client, account, signed_in):
    """An invented cost basis must never end up mixed into a real one."""
    from stocks.portfolio import demo

    demo.seed(account.db)
    assert any(demo.is_demo(t) for t in all_transactions(account.db))
    signed_in.post("/v1/import/commit", json=body())
    assert not any(demo.is_demo(t) for t in all_transactions(account.db))


# ----------------------------------------------------------------------- undo


def test_the_last_import_is_remembered(client, account, signed_in):
    signed_in.post("/v1/import/commit", json=body())
    payload = client.get("/v1/import/last", params=WHO, headers=AUTH).json()
    assert payload["filename"] == "ledger.csv"
    assert payload["platform"] == "generic"
    assert payload["rows"] == 2


def test_the_record_says_how_much_of_the_batch_survived(client, account, signed_in):
    """Committed and still there are two counts, and they part company.

    A row deleted by hand after the commit leaves the record's own count
    unchanged, so an undo offered as "2 rows" would take one. The surviving
    rows ride along with the number: a count nobody can check from outside is
    a count nobody has to believe.
    """
    signed_in.post("/v1/import/commit", json=body())
    kept = all_transactions(account.db)
    ledger.delete_many([kept[0].id], account.db)

    payload = client.get("/v1/import/last", params=WHO, headers=AUTH).json()
    assert payload["rows"] == 2, "what the commit wrote does not change"
    assert payload["still_here"] == 1
    assert [row["ticker"] for row in payload["transactions"]] == [kept[1].ticker]


def test_an_undo_removes_that_batch_and_only_that_batch(client, account, signed_in):
    """By id, not by re-reading the file: anything broader would take somebody
    else's import with it."""
    ledger.add_many(
        [Transaction("2023-01-02", "OLD", "buy", 1, 10.0, "EUR", 0.0, note="manual")],
        path=account.db,
    )
    signed_in.post("/v1/import/commit", json=body())
    assert len(all_transactions(account.db)) == 3
    assert signed_in.delete("/v1/import/last").json()["rows"] == 2
    assert [t.ticker for t in all_transactions(account.db)] == ["OLD"]


def test_an_undo_is_logged_with_what_it_took_back(
    client, account, signed_in, monkeypatch
):
    """The one write that says an import was wrong. Without it a commit and a
    second, different one read in the logs as two imports."""
    from stocks import obs

    signed_in.post("/v1/import/commit", json=body())
    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(obs, "event", lambda name, **f: seen.append((name, f)))
    signed_in.delete("/v1/import/last")
    undone = [f for name, f in seen if name == "import.undone"]
    assert len(undone) == 1
    assert undone[0]["n"] == 2 and undone[0]["wiped"] is False
    assert undone[0]["age_s"] is not None and undone[0]["age_s"] >= 0


def test_a_preview_logs_the_currencies_and_actions_it_read(
    client, account, signed_in, monkeypatch
):
    """Counts per currency and per action — nothing that names a holding —
    so an abandoned model-read preview says what it got wrong, if not why."""
    from stocks import obs

    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(obs, "event", lambda name, **f: seen.append((name, f)))
    signed_in.post("/v1/import/preview", json=body())
    preview = next(f for name, f in seen if name == "import.preview")
    assert preview["currencies"] == "EUR:2"
    assert preview["actions"] == "buy:2"


def test_undoing_twice_is_a_404_rather_than_a_second_deletion(
    client, account, signed_in
):
    signed_in.post("/v1/import/commit", json=body())
    assert signed_in.delete("/v1/import/last").status_code == 200
    assert signed_in.delete("/v1/import/last").status_code == 404


def test_an_account_that_never_imported_has_nothing_to_show(client, account):
    payload = client.get("/v1/import/last", params=WHO, headers=AUTH).json()
    assert payload["filename"] is None and payload["rows"] == 0


# ----------------------------------------------------------------------- gate


def test_a_token_can_neither_preview_nor_commit(client, account):
    for url in ("/v1/import/preview", "/v1/import/commit"):
        response = client.post(url, params=WHO, headers=AUTH, json=body())
        assert response.status_code == 403, url
    assert all_transactions(account.db) == []


# ---------------------------------------------------------------- starting over


def wipe(client, **body):
    """`client.delete` will not send a body; this route requires one."""
    return client.request("DELETE", "/v1/portfolio/transactions", json=body)


def test_a_wipe_has_to_name_the_book_it_is_emptying(client, account, signed_in):
    """There is no undo and no backup, so a client must not be able to do this
    by accident — a stray boolean on an unrelated request is exactly how that
    happens."""
    signed_in.post("/v1/import/commit", json=body())
    assert wipe(signed_in, confirm="someone@else.com").status_code == 422
    assert wipe(signed_in).status_code == 422
    assert len(all_transactions(account.db)) == 2


def test_a_confirmed_wipe_empties_the_book_and_says_how_much(
    client, account, signed_in
):
    signed_in.post("/v1/import/commit", json=body())
    response = wipe(signed_in, confirm=EMAIL)
    assert response.status_code == 200
    assert response.json()["removed"] == 2
    assert all_transactions(account.db) == []


def test_a_wipe_drops_the_undo_it_can_no_longer_honour(client, account, signed_in):
    """The record points at ids that no longer exist; offering to undo a batch
    inside a book that is gone would be a lie."""
    signed_in.post("/v1/import/commit", json=body())
    wipe(signed_in, confirm=EMAIL)
    assert client.get("/v1/import/last", params=WHO, headers=AUTH).json()["rows"] == 0
    assert signed_in.delete("/v1/import/last").status_code == 404


def test_a_token_cannot_wipe_a_book(client, account):
    """No session fixture here on purpose: `signed_in` sets its cookie on this
    same client, and a request carrying both is a session request — the token
    would never be reached."""
    ledger.add_many(
        [Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 1.0)],
        path=account.db,
    )
    response = client.request(
        "DELETE",
        "/v1/portfolio/transactions",
        params=WHO,
        headers=AUTH,
        json={"confirm": EMAIL},
    )
    assert response.status_code == 403
    assert len(all_transactions(account.db)) == 1


# ------------------------------------------------- replacing a book, not adding to it
# The page's "wipe first" checkbox. Two calls — empty the book, then commit —
# are not the same thing: a commit that fails after the wipe leaves an empty
# ledger and no undo, which is the one outcome nobody can recover from.

REPLACEMENT = """date,ticker,action,quantity,price,currency,fee,note
2024-04-01,NVDA,buy,3,500.00,EUR,1.00,revolut Nvidia
"""


def test_a_wipe_on_a_commit_has_to_name_the_book_it_replaces(
    client, account, signed_in
):
    """The same confirmation `DELETE /v1/portfolio/transactions` demands: one
    rule for destroying a book, not two."""
    signed_in.post("/v1/import/commit", json=body())
    assert signed_in.post(
        "/v1/import/commit", json=body(REPLACEMENT, wipe=True)
    ).status_code == 422
    assert signed_in.post(
        "/v1/import/commit",
        json=body(REPLACEMENT, wipe=True, wipe_confirm="someone@else.com"),
    ).status_code == 422
    assert len(all_transactions(account.db)) == 2


def test_a_confirmed_wipe_replaces_the_book_in_one_call(client, account, signed_in):
    signed_in.post("/v1/import/commit", json=body())
    payload = signed_in.post(
        "/v1/import/commit", json=body(REPLACEMENT, wipe=True, wipe_confirm=EMAIL)
    ).json()
    assert payload["imported"] == 1
    assert [t.ticker for t in all_transactions(account.db)] == ["NVDA"]

    record = client.get("/v1/import/last", params=WHO, headers=AUTH).json()
    assert record["wiped"] is True, "the record has to say the book was replaced"
    assert record["rows"] == 1


def test_a_wipe_that_imports_nothing_destroys_nothing(client, account, signed_in):
    """The whole reason the option lives on this route: everything is parsed,
    validated and found worth writing before a single row is deleted."""
    signed_in.post("/v1/import/commit", json=body())
    unimportable = (
        "date,ticker,action,quantity,price,currency,fee,note\n"
        "2024-03-02,TSLA,sell,99,200.00,EUR,1.00,revolut Tesla\n"
    )
    response = signed_in.post(
        "/v1/import/commit", json=body(unimportable, wipe=True, wipe_confirm=EMAIL)
    )
    assert response.status_code == 422
    assert len(all_transactions(account.db)) == 2


def test_a_wipe_is_previewed_against_the_ledger_it_will_leave_behind(
    client, account, signed_in
):
    """Otherwise every row of a clean re-import comes back flagged as a
    duplicate of one that is on its way out."""
    signed_in.post("/v1/import/commit", json=body())
    assert signed_in.post("/v1/import/preview", json=body()).json()["duplicates"] == 2
    replacing = signed_in.post("/v1/import/preview", json=body(wipe=True)).json()
    assert replacing["duplicates"] == 0
    assert len(replacing["importable"]) == 2
    assert len(all_transactions(account.db)) == 2, "a preview still writes nothing"


# ------------------------------------------------------------ who read it
# The anonymised diagnostics carry the reader's slug, so three failures can be
# told apart as three readers or one retrying. The request middleware binds
# it, and without it every diagnostic said `user="-"`.


def _filed() -> list[dict]:
    from stocks.portfolio import diagnostics

    return [
        json.loads(path.read_text())
        for path in sorted(diagnostics.DIAGNOSTICS_DIR.glob("*.json"))
    ]


def test_a_failed_preview_is_filed_under_its_reader(client, account, signed_in):
    signed_in.post("/v1/import/preview", json=body(OVERSELL))
    (filed,) = _filed()
    assert filed["user"] == accounts.slug(EMAIL)


def test_with_user_logging_off_the_reader_is_anonymous(
    client, account, signed_in, monkeypatch
):
    # By module: `stocks.api.app` the attribute is the FastAPI instance.
    monkeypatch.setattr(sys.modules["stocks.api.app"], "LOG_USER", False)
    signed_in.post("/v1/import/preview", json=body(OVERSELL))
    (filed,) = _filed()
    assert filed["user"] == "anon"


# ------------------------------------------------------- where it was read
# The same middleware says which screen the request came from, so an event can
# be read back as "on Importar" without a field in every call.


def _bound(monkeypatch) -> list[dict]:
    """What was bound to the log context each time an import was previewed."""
    from stocks import obs
    from stocks.api.routes.import_statement import statements

    seen: list[dict] = []
    real = statements._prefer

    def spy(platform):
        seen.append(obs.current())
        return real(platform)

    monkeypatch.setattr(statements, "_prefer", spy)
    return seen


def test_an_event_carries_the_screen_it_happened_on(
    client, account, signed_in, monkeypatch
):
    seen = _bound(monkeypatch)
    signed_in.post("/v1/import/preview", json=body(),
                   headers={"referer": "http://testserver/import?tab=x"})
    signed_in.post("/v1/import/preview", json=body())
    assert seen[0]["page"] == "/import"
    assert seen[0]["user"] == accounts.slug(EMAIL)
    assert "page" not in seen[1]


def test_log_page_is_the_path_of_this_apps_referer():
    from starlette.requests import Request

    page = sys.modules["stocks.api.app"]._log_page

    def asked(referer: str) -> Request:
        headers = [(b"host", b"mybrainstock.test")]
        if referer:
            headers.append((b"referer", referer.encode()))
        return Request({"type": "http", "headers": headers})

    assert page(asked("https://mybrainstock.test/import")) == "/import"
    # The query names a ticker or a share: the screen is enough.
    assert page(asked("https://mybrainstock.test/ticker?ticker=ASML")) == "/ticker"
    assert page(asked("https://elsewhere.test/import")) is None
    assert page(asked("https://mybrainstock.test/Some%20Thing/../x")) is None
    assert page(asked("")) is None
# The page reads the file before anything goes out, so a phone that hands over
# a file it cannot open used to fail with no request and no record at all.


def failure(**extra) -> dict:
    return {
        "platform": "revolut",
        "filename": "Estado_12345678.csv",
        "bytes": 2048,
        "error": "NotReadableError",
        "message": "The requested file could not be read",
        **extra,
    }


def test_a_file_the_browser_could_not_read_is_filed(client, account, signed_in):
    response = signed_in.post("/v1/import/client-failure", json=failure())
    assert response.status_code == 204
    (filed,) = _filed()
    assert filed["surface"] == "client"
    assert filed["platform"] == "revolut"
    assert filed["user"] == accounts.slug(EMAIL)
    assert filed["file"] == "Estado_99999999.csv", "the account number is masked"
    assert filed["ext"] == "csv"
    assert filed["bytes"] == 2048
    assert filed["error_type"] == "NotReadableError"


def test_only_an_exception_name_is_kept_as_one(client, account, signed_in):
    signed_in.post("/v1/import/client-failure", json=failure(error="ES12 3456 7890"))
    (filed,) = _filed()
    assert filed["error_type"] == "Error"


def test_a_failure_report_needs_a_session(client, account):
    assert client.post("/v1/import/client-failure", json=failure()).status_code == 401
    token = client.post(
        "/v1/import/client-failure", params=WHO, headers=AUTH, json=failure()
    )
    assert token.status_code == 403
    assert _filed() == []


def test_only_the_first_real_import_is_flagged_as_the_activation(
    client, account, signed_in, monkeypatch
):
    """The funnel counts one import per account: the one that replaced the
    demo book. A later statement, and a wipe-and-reimport, say `first=False`."""
    from stocks import obs
    from stocks.portfolio import demo

    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(obs, "event", lambda name, **f: seen.append((name, f)))
    demo.seed(account.db)
    signed_in.post("/v1/import/commit", json=body())
    longer = CLEAN + "2024-03-01,NVDA,buy,1,800.00,EUR,1.00,revolut Nvidia\n"
    signed_in.post("/v1/import/commit", json=body(longer))
    signed_in.post(
        "/v1/import/commit", json=body(wipe=True, wipe_confirm=EMAIL)
    )
    flags = [f["first"] for name, f in seen if name == "import.committed"]
    assert flags == [True, False, False]


# ------------------------------------------------------- dating a holdings report


HOLDINGS = """Symbol,ISIN,Quantity,Average price,Currency
AAPL,US0378331005,10,150.5,USD
VWCE,IE00BK5BQT80,3,,EUR
"""

HISTORY = pd.DataFrame(
    {"Low": [98.0, 120.0, 95.0], "High": [104.0, 130.0, 101.0],
     "Close": [103.0, 125.0, 97.0]},
    index=pd.DatetimeIndex(["2024-01-03", "2024-02-01", "2024-03-01"], name="Date"),
)


@pytest.fixture
def market(monkeypatch):
    from stocks.api.routes.import_statement import buy_dates as route
    from stocks.data import profiles

    asked: list[str] = []

    def fetch_many(tickers, period="1y", auto_adjust=True, **_):
        asked.extend(tickers)
        assert (period, auto_adjust) == ("max", False)
        return {t: HISTORY for t in tickers if t != "GONE"}

    route._bars.cache_clear()
    monkeypatch.setattr(fetch, "fetch_many", fetch_many)
    monkeypatch.setattr(profiles, "known", lambda symbol: {"currency": "usd"})
    monkeypatch.setattr(symbols, "symbol_for_isin", lambda isin: "AAPL")
    return asked


def test_the_preview_hands_back_what_a_holdings_report_holds(signed_in):
    payload = signed_in.post("/v1/import/preview", json=body(HOLDINGS)).json()
    assert payload["kind"] == "positions"
    assert payload["importable"] == []
    assert [(h["ticker"], h["quantity"], h["cost"]) for h in payload["holdings"]] == [
        ("AAPL", 10.0, 150.5), ("VWCE", 3.0, None),
    ]
    assert payload["needs_broker"] is True


def test_buy_dates_answers_with_the_stretches_and_the_listing(signed_in, market):
    answer = signed_in.get(
        "/v1/import/buy-dates",
        params={"ticker": "Apple", "isin": "US0378331005", "price": 100},
    )
    assert answer.status_code == 200
    payload = answer.json()
    assert (payload["symbol"], payload["currency"], payload["first"]) == (
        "AAPL", "USD", "2024-01-03",
    )
    assert [run["day"] for run in payload["runs"]] == ["2024-03-01", "2024-01-03"]
    assert market == ["AAPL"]


def test_a_listing_with_no_history_is_a_404_and_a_down_yahoo_a_503(
    signed_in, market, monkeypatch
):
    gone = signed_in.get("/v1/import/buy-dates", params={"ticker": "GONE", "price": 1})
    assert gone.status_code == 404

    def down(*a, **k):
        raise fetch.YFRateLimitError()

    from stocks.api.routes.import_statement import buy_dates as route

    route._bars.cache_clear()
    monkeypatch.setattr(fetch, "fetch_many", down)
    busy = signed_in.get("/v1/import/buy-dates", params={"ticker": "MSFT", "price": 1})
    assert busy.status_code == 503


@pytest.mark.parametrize(
    "price", ["0", "-1", "abc", "inf", "-inf", "nan", "1e10", "", "150,25"]
)
def test_buy_dates_needs_a_share_price(signed_in, market, price):
    answer = signed_in.get(
        "/v1/import/buy-dates", params={"ticker": "AAPL", "price": price}
    )
    assert answer.status_code == 422
    assert market == []


@pytest.mark.parametrize(
    "extra",
    [
        {"currency": "EU"},
        {"currency": "EURO"},
        {"currency": "E1R"},
        {"isin": "US037833100"},
        {"isin": "US03783310-5"},
        {"ticker": ""},
        {"ticker": "X" * 33},
    ],
)
def test_buy_dates_refuses_a_malformed_line(signed_in, market, extra):
    params = {"ticker": "AAPL", "price": 100, **extra}
    answer = signed_in.get("/v1/import/buy-dates", params=params)
    assert answer.status_code == 422
    assert market == []


def test_buy_dates_takes_a_lower_case_currency_and_no_isin(signed_in, market):
    answer = signed_in.get(
        "/v1/import/buy-dates",
        params={"ticker": "AAPL", "price": "100.5", "currency": "usd", "isin": ""},
    )
    assert answer.status_code == 200


def test_buy_dates_never_offers_a_day_after_the_last_session(signed_in, market):
    payload = signed_in.get(
        "/v1/import/buy-dates", params={"ticker": "AAPL", "price": 100}
    ).json()
    last = HISTORY.index[-1].date().isoformat()
    for run in payload["runs"]:
        assert run["start"] <= run["day"] <= run["end"] <= last


def _dated(date: str, **extra) -> dict:
    """A holdings line as the form sends it once dated."""
    return {
        "date": date, "ticker": "AAPL", "action": "buy", "quantity": 10,
        "price": 150.5, "currency": "USD", "fee": 0, "note": "", **extra,
    }


@pytest.mark.parametrize(
    "date, key",
    [
        ("2999-01-01", "validate.future_date"),
        ("1989-12-31", "validate.ancient_date"),
        ("2024-02-30", "validate.bad_date"),
        ("01/03/2024", "validate.bad_date"),
    ],
)
def test_a_dated_holding_with_a_bad_day_is_never_written(
    client, account, signed_in, date, key
):
    """The form refuses these too; the server does not take its word for it.
    Beside a good line the bad one is named with its rule; alone, the whole
    commit is refused."""
    good = _dated("2024-03-01", ticker="MSFT")
    mixed = signed_in.post(
        "/v1/import/commit",
        json={"filename": "holdings.csv", "broker": "ibkr", "rows": [good, _dated(date)]},
    ).json()
    assert mixed["imported"] == 1
    [bad] = mixed["rejected"]
    assert bad["ticker"] == "AAPL"
    assert key in {issue["key"] for issue in bad["issues"]}
    assert {t.ticker for t in all_transactions(account.db)} == {"MSFT"}

    alone = signed_in.post(
        "/v1/import/commit",
        json={"filename": "holdings.csv", "broker": "ibkr", "rows": [_dated(date)]},
    )
    assert alone.status_code == 422
    assert {t.ticker for t in all_transactions(account.db)} == {"MSFT"}


def test_a_holding_dated_tomorrow_is_refused_and_today_is_written(
    client, account, signed_in
):
    from datetime import date, timedelta

    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    refused = signed_in.post(
        "/v1/import/commit",
        json={"filename": "holdings.csv", "broker": "ibkr", "rows": [_dated(tomorrow)]},
    )
    assert refused.status_code == 422
    assert all_transactions(account.db) == []

    written = signed_in.post(
        "/v1/import/commit",
        json={
            "filename": "holdings.csv",
            "broker": "ibkr",
            "rows": [_dated(date.today().isoformat())],
        },
    )
    assert written.status_code == 200, written.text
    assert written.json()["imported"] == 1


@pytest.mark.parametrize(
    "extra, key",
    [
        ({"price": -5}, "validate.negative_price"),
        ({"quantity": -10}, "validate.negative_quantity"),
    ],
)
def test_a_dated_holding_with_a_negative_number_is_never_written(
    client, account, signed_in, extra, key
):
    rows = [_dated("2024-03-01", ticker="MSFT"), _dated("2024-03-01", **extra)]
    payload = signed_in.post(
        "/v1/import/commit",
        json={"filename": "holdings.csv", "broker": "ibkr", "rows": rows},
    ).json()
    assert payload["imported"] == 1
    [bad] = payload["rejected"]
    assert key in {issue["key"] for issue in bad["issues"]}
    assert {t.ticker for t in all_transactions(account.db)} == {"MSFT"}


def test_a_buy_at_zero_is_still_a_free_share(client, account, signed_in):
    """Zero is a real price (a broker's free share); only the form, which asks
    what was paid for a holding, refuses it."""
    payload = signed_in.post(
        "/v1/import/commit",
        json={
            "filename": "holdings.csv",
            "broker": "ibkr",
            "rows": [_dated("2024-03-01", price=0)],
        },
    ).json()
    assert payload["imported"] == 1


def test_the_first_real_import_offers_the_newcomer_the_tour(
    client, account, signed_in
):
    """`onboarding.first_book`: Home's tour offer and the pages' first-visit
    tips, raised by the import that replaced the demo book and by no other."""
    from stocks.portfolio import demo
    from stocks.web import onboarding

    demo.seed(account.db)
    signed_in.post("/v1/import/commit", json=body())
    prefs = signed_in.get("/v1/prefs").json()
    assert prefs["tour_offer"] is True
    assert prefs["page_tips"] == list(onboarding.TIPS)

    signed_in.post("/v1/onboarding/seen", json={"walked": True})
    longer = CLEAN + "2024-03-01,NVDA,buy,1,800.00,EUR,1.00,revolut Nvidia\n"
    signed_in.post("/v1/import/commit", json=body(longer))
    assert signed_in.get("/v1/prefs").json()["tour_offer"] is False


def test_an_empty_book_s_first_import_offers_the_tour_too(client, account, signed_in):
    """No demo book to replace — an account that never had one — is the
    common newcomer, and their first commit raises the offer all the same."""
    signed_in.post("/v1/import/commit", json=body())
    assert signed_in.get("/v1/prefs").json()["tour_offer"] is True


def test_a_failed_preview_keeps_the_file_for_the_account(
    client, account, signed_in, monkeypatch
):
    """The real route and the real log context: the file lands under the
    account's slug, encrypted, and a clean preview keeps nothing."""
    from cryptography.fernet import Fernet

    from stocks.portfolio import diagnostics, failed_files

    monkeypatch.setenv("CHAT_ENC_KEY", Fernet.generate_key().decode())
    bad = "not,a,ledger\n1,2,3\n"
    assert signed_in.post("/v1/import/preview", json=body(bad)).status_code == 200
    [file_id] = failed_files.kept()
    assert file_id.startswith(accounts.slug(EMAIL) + "/")
    assert failed_files.read(file_id) == bad.encode()
    assert (diagnostics.DIAGNOSTICS_DIR / "raw").is_dir()
    signed_in.post("/v1/import/preview", json=body())
    assert failed_files.kept() == [file_id]


def test_every_unplaced_euro_code_is_searched_not_only_the_first_few(monkeypatch):
    """A robo book prints two dozen fund codes: all are placed, none left unpriced."""
    from stocks.api.routes.import_statement.lookups import _Lookup

    codes = [f"F{n:03d}" for n in range(20)]
    asked: list[str] = []
    monkeypatch.setattr(fetch, "resolve", lambda t: t)
    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 0)

    def search(code, currency, **_):
        asked.append(code)
        return f"{code}.DE"

    monkeypatch.setattr(symbols, "symbol_for_code", search)
    lookup = _Lookup({**{c: "EUR" for c in codes}, "AAPL": "USD", "SIE.DE": "EUR"})
    lookup.place()
    assert sorted(asked) == codes


def test_a_code_the_map_places_is_not_quoted_under_its_bare_name(monkeypatch):
    """Sixteen European ETFs spent the whole lookup budget on codes already placed."""
    from stocks.api.routes.import_statement import lookups

    monkeypatch.setattr(symbols, "code_symbol", lambda t: {"SXR8": "SXR8.DE"}.get(t))
    monkeypatch.setattr(lookups, "_ticker_exists",
                        lambda t: pytest.fail(f"quoted {t}"))
    lookup = lookups._Lookup({"SXR8": "EUR"})
    assert lookup("SXR8") is True
    assert lookup.disowned == set()


# ------------------------------------------- corrected rows, and typed positions


def _typed(ticker="AAPL", quantity=10, price=100.0) -> dict:
    return {"date": "2023-05-02", "ticker": ticker, "action": "buy",
            "quantity": quantity, "price": price, "currency": "EUR",
            "note": "#inicio"}


def test_corrected_rows_are_read_again_and_nothing_is_written(signed_in, account):
    first = signed_in.post("/v1/import/preview", json=body(OVERSELL)).json()
    sale = first["rejected"][0]
    row = {k: sale[k] for k in ("ticker", "currency", "note")}
    rows = [
        {**row, "date": "2024-02-01", "action": "buy", "quantity": 99, "price": 180},
        {**row, "date": sale["date"], "action": "sell", "quantity": 99, "price": 200},
    ]
    again = signed_in.post(
        "/v1/import/recheck", json={"rows": rows, "platform": "generic"}
    ).json()
    assert again["rejected"] == []
    assert [r["action"] for r in again["importable"]] == ["buy", "sell"]
    assert again["kind"] == "trades"
    assert all_transactions(account.db) == []


def test_a_token_cannot_recheck(client, account):
    said = client.post("/v1/import/recheck", params=WHO, headers=AUTH,
                       json={"rows": [_typed()]})
    assert said.status_code == 403


def _commit(client, **extra):
    said = client.post("/v1/import/commit", json=extra)
    assert said.status_code == 200, said.text
    return said.json()


def test_a_statement_replaces_the_typed_position_and_undo_brings_it_back(
    signed_in, account
):
    _commit(signed_in, platform="", filename="typed", rows=[_typed()],
            broker="manual")
    (sketch,) = all_transactions(account.db)
    assert sketch.note == "manual #inicio"

    preview = signed_in.post("/v1/import/preview", json=body()).json()
    assert preview["replaces"] == ["AAPL"]
    assert preview["new_positions"] == ["AAPL", "MSFT"]
    assert _commit(signed_in, **body())["replaced"] == 1
    assert [t.note for t in all_transactions(account.db)] == [
        "revolut Apple", "revolut Microsoft"]

    signed_in.delete("/v1/import/last")
    (back,) = all_transactions(account.db)
    assert (back.ticker, back.quantity, back.note) == ("AAPL", 10, "manual #inicio")


def test_a_partial_statement_leaves_the_typed_position(signed_in, account):
    _commit(signed_in, platform="", filename="typed", rows=[_typed(quantity=50)],
            broker="manual")
    assert signed_in.post("/v1/import/preview", json=body()).json()["replaces"] == []
    assert _commit(signed_in, **body())["replaced"] == 0
    assert len(all_transactions(account.db)) == 3


# --------------------------------------------------------------- the reminder


def test_the_link_goes_to_the_signed_in_address_once_a_day(
    signed_in, account, monkeypatch
):
    from stocks.notify import mail

    sent = []
    monkeypatch.setenv("APP_PUBLIC_URL", "https://app.example")
    monkeypatch.setattr(mail, "configured", lambda: True)
    monkeypatch.setattr(
        mail, "send", lambda to, *a, **k: sent.append((to, a, k)) or mail.Sent(True)
    )
    assert signed_in.get("/v1/import/platforms").json()["can_mail"] is True
    for _ in range(2):
        assert signed_in.post("/v1/import/reminder").json() == {"sent": True}
    (to, (subject, html, text), extra) = sent[0]
    assert to == EMAIL
    assert "https://app.example/import" in html and "https://app.example/import" in text
    assert "import.mail" not in subject + html + text
    assert sent[1][2]["idempotency_key"] == extra["idempotency_key"]


def test_no_sender_means_no_reminder(signed_in, account, monkeypatch):
    from stocks.notify import mail

    monkeypatch.setattr(mail, "configured", lambda: False)
    assert signed_in.get("/v1/import/platforms").json()["can_mail"] is False
    assert signed_in.post("/v1/import/reminder").json() == {"sent": False}


# ------------------------------------------------ a payment the broker took back

_IBKR_DIVIDENDS = "Dividends,Header,Currency,Date,Description,Amount\n"


def _ibkr_paid(day: str, amount: str, what: str = "(Ordinary Dividend)") -> str:
    return (
        f"Dividends,Data,USD,{day},AAPL(US0378331005) Cash Dividend USD 0.26 "
        f"per Share {what},{amount}\n"
    )


_IBKR_RESTATED = (
    _IBKR_DIVIDENDS + _ibkr_paid("2025-05-15", "2.6")
    + _ibkr_paid("2025-05-20", "-2.6", "- Reversal (Ordinary Dividend)")
    + _ibkr_paid("2025-05-20", "2.5")
)


def _reversal(payload: dict) -> dict:
    (found,) = [s for s in payload["skipped"] if s["type"] == "dividend reversal"]
    return found


def test_a_book_that_kept_a_cancelled_dividend_is_told_to_delete_it(
    client, account, signed_in
):
    """Imported before reversals were read, the book holds the payment the
    broker took back beside the one that replaced it. The statement, read
    again, is the only thing that knows which is which."""
    from stocks.portfolio import ibkr

    old = ibkr.parse_csv(
        _IBKR_DIVIDENDS + _ibkr_paid("2025-05-15", "2.6")
        + _ibkr_paid("2025-05-20", "2.5")
    ).transactions
    ids = ledger.add_many(old, account.db)
    send = {"platform": "ibkr", "filename": "activity.csv",
            "content": upload(_IBKR_RESTATED)}

    said = _reversal(signed_in.post("/v1/import/preview", json=send).json())
    assert said["reason_key"] == "import.skip_reversal_booked"
    assert said["manual"] is True
    assert (said["date"], said["amount"]) == ("2025-05-15", 2.6)
    assert len(ledger.all_transactions(account.db)) == 2  # a preview writes nothing

    # Once the reader deletes it, the same statement has nothing left to say.
    gone = next(i for i, t in zip(ids, old, strict=True) if t.price == 2.6)
    ledger.delete_many([gone], account.db)
    said = _reversal(signed_in.post("/v1/import/preview", json=send).json())
    assert said["reason_key"] == "import.skip_reversal"
    assert said["manual"] is False


def test_a_new_book_is_not_told_to_delete_anything(client, account, signed_in):
    payload = signed_in.post(
        "/v1/import/preview",
        json={"platform": "ibkr", "filename": "activity.csv",
              "content": upload(_IBKR_RESTATED)},
    ).json()
    assert _reversal(payload)["reason_key"] == "import.skip_reversal"
    assert [r["price"] for r in payload["importable"]] == [2.5]


# ------------------------------------------- a statement with no trades in it

TR_HEAD = ("datetime,date,account_type,category,type,asset_class,name,symbol,"
           "shares,price,amount,fee,tax,currency,description,transaction_id\n")
SAXO_HEAD = ["Fecha de transacción", "Tipo", "Instrumento", "Divisa del instrumento",
             "Símbolo del instrumento", "Evento", "Importe liquidado",
             "Tipo de cambio"]


def _workbook(*rows) -> dict:
    import io

    buf = io.BytesIO()
    pd.DataFrame(rows, columns=SAXO_HEAD).to_excel(buf, index=False)
    return body() | {"filename": "Transactions_1_2026.xlsx",
                     "content": base64.b64encode(buf.getvalue()).decode()}


def test_an_export_of_card_payments_previews_no_trades(client, account, signed_in):
    """Money that only moves is no buy and no sell."""
    text = TR_HEAD + "".join(
        f"2026-03-0{n}T10:00:00Z,2026-03-0{n},DEFAULT,CASH,CARD_TRANSACTION,,Shop,,"
        f",,-{n}.50,,,EUR,Shop,id{n}\n" for n in range(1, 5))
    got = client.post("/v1/import/preview",
                      json=body(text, filename="Transaction export.csv"))

    assert got.status_code == 200
    said = got.json()
    assert said["platform"] == "trade_republic"
    assert said["importable"] == []
    assert {s["reason"] for s in said["skipped"]} == {
        "cash movement — not position-affecting"}


def test_a_saxo_transactions_report_previews_its_trade(client, account, signed_in):
    got = client.post("/v1/import/preview", json=_workbook(
        ["2026-03-02", "Operar", "Molino NV", "EUR", "MOLI:xams",
         "Compra 15 @ 28.00 EUR", -424.0, 1]))

    assert got.status_code == 200
    (row,) = got.json()["importable"]
    assert (row["ticker"], row["action"], row["quantity"], row["price"]) == (
        "MOLI.AS", "buy", 15.0, 28.0)


def test_an_empty_saxo_report_is_answered_not_refused(client, account, signed_in):
    got = client.post("/v1/import/preview", json=_workbook())

    assert got.status_code == 200
    said = got.json()
    assert said["importable"] == []
    assert "empty ClickTrade/Saxo report" in said["skipped"][0]["reason"]


@pytest.mark.parametrize("sample", import_samples.REAL, ids=import_samples.name)
def test_a_whole_export_previews_as_its_broker(client, account, signed_in, sample):
    got = client.post("/v1/import/preview", json=body(
        platform="", filename=sample.filename,
        content=base64.b64encode(sample.data).decode()))

    assert got.status_code == 200
    said = got.json()
    assert said["platform"] == sample.platform
    assert {(r["action"], r["ticker"], r["quantity"] or 0.0, r["currency"])
            for r in said["importable"]} == sample.books
    assert said["rejected"] == []
