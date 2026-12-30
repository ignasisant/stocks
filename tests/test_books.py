"""Every portfolio archetype in `tests/books.py`, through every API route.

Two layers. First, no page breaks on any shape of book: every GET route the
app serves answers each book without a server error, and a route added later
must be listed here — run per book, run per held name, or left out with the
reason — or `test_every_route_is_accounted_for` fails. Second, the figures a
reader trusts agree with the truth written beside each book: the positions
are the shares and the cost the rows add up to, the value is those shares at
the day's price, the value path ends where the summary stands, the tax year
holds the gain the rows realized, and the log carries exactly the
inconsistencies the book is expected to have.

Only the network is replaced: one fake download serves a flat close per name
(`fetch_many`, the seam every loader prices through), and conftest already
pins FX and keeps Yahoo, OpenFIGI and the rest offline. The loaders, the
replay and the routes run as they do in production.
"""

from __future__ import annotations

import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts, loaders
from stocks.api.app import app
from stocks.api.routes.portfolio import _ledger_csv
from stocks.data import fetch as data_fetch
from stocks.data import symbols
from stocks.portfolio import consistency, ledger
from tests.books import BOOKS, Book, to_base
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
EMAIL = "books@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WHO = {"account": EMAIL}
FIRST_DAY = "2019-12-02"  # before every book's first row

# Answered per held name, with the name in the path.
PER_NAME = {
    "/v1/ticker/{symbol}/position",
}
PER_COIN = {
    "/v1/ticker/{symbol}/crypto/holding",
}

# Routes no book changes the answer of, or that a bearer token may not call.
LEFT_OUT = {
    # session only: a token is refused by design (403), whatever the book
    "/v1/account/export": "signed-in session only",
    "/v1/account/sessions": "signed-in session only",
    "/v1/bank": "signed-in session only",
    "/v1/bank/aspsps": "signed-in session only",
    "/v1/connections": "signed-in session only",
    "/v1/feedback/replies": "signed-in session only",
    "/v1/sharing/grants": "signed-in session only",
    "/v1/sharing/with-me": "signed-in session only",
    "/v1/sharing/view/{grant_id}": "signed-in session only, and a grant id",
    # market-wide: the same answer for every book, and slow offline
    "/v1/pulse/tables": "market tables, no book in it",
    # need an id the book does not have
    "/v1/chat/conversations/{cid}": "a conversation id",
    "/v1/chat/models/{provider}": "a model provider",
    "/v1/chat/runs/{rid}": "a chat run id",
    "/v1/earnings/{symbol}/result": "an earnings date",
    "/v1/feedback/statement/{digest}": "a statement digest",
    "/v1/i18n/{lang}": "copy, not the book",
    "/v1/learn/lessons/{lesson_id}": "lesson copy, not the book",
    "/v1/onboarding/tips/{screen}": "copy, not the book",
    "/v1/shares/{share_id}": "a shared answer id",
    "/v1/earnings/feed/{token}/calendar.ics": "a calendar link's secret token",
    "/v1/import/sample": "a platform's sample file, not the book",
    "/v1/import/buy-dates": "one name and one price, asked by the import form",
    "/v1/import/like": "one printed name, asked by the import form",
    "/v1/import/progress": "a dict read; null unless a preview is running",
    "/v1/ticker/{symbol}/price-check": "one trade's day and price",
    "/v1/comparables": "market data for named tickers",
    "/v1/market/profiles": "market data for named tickers",
    "/v1/market/quotes": "market data for named tickers",
    "/v1/watchlist/{symbol}/alerts": "the watchlist, not the book",
    "/v1/sectors/{sector}": "sector scan, no book in it",
    "/v1/sectors/{sector}/funds": "sector scan, no book in it",
    "/v1/sectors/{sector}/funds/returns": "sector scan, no book in it",
    "/v1/sectors/{sector}/rescan": "sector scan, no book in it",
    "/v1/sectors/{sector}/verdict": "sector scan, no book in it",
    # the ticker page's market panels: the name's data, not the holding
    **{f"/v1/ticker/{{symbol}}/{panel}": "market data for the name"
       for panel in ("analysts", "bars", "compare", "crypto", "crypto/cycle",
                     "crypto/positioning", "dcf", "entry", "events",
                     "financials", "fund", "fund/fit", "insiders", "metrics",
                     "moat", "options", "peers", "profile", "quote", "shorts",
                     "splits", "trend", "valuation", "about", "big-holders",
                     "dividend", "downside", "health", "insider-aftermath",
                     "levels", "margins", "news-feed", "reaction",
                     "stock-pay", "target-history")},
}


def _get_paths() -> dict[str, list[str]]:
    """Every GET path the app serves, with its required parameters."""
    paths = {}
    for path, ops in app.openapi()["paths"].items():
        if "get" in ops:
            paths[path] = [p["name"] for p in ops["get"].get("parameters", [])
                           if p.get("required") and p["name"] != "account"]
    return paths


GET_PATHS = _get_paths()
PER_BOOK = sorted(p for p, need in GET_PATHS.items()
                  if not need and p not in LEFT_OUT)


def test_every_route_is_accounted_for():
    known = set(PER_BOOK) | PER_NAME | PER_COIN | set(LEFT_OUT)
    assert set(GET_PATHS) - known == set(), "run it per book, per name, or say why not"
    assert known - set(GET_PATHS) == set(), "a listed route the app no longer serves"


# ---------------------------------------------------------------- the account

def _clear_memos() -> None:
    for fn in (*vars(loaders).values(), _ledger_csv):
        if hasattr(fn, "cache_clear"):
            fn.cache_clear()


def _download(book: Book):
    """A fake `fetch_many`: a flat close per priced name, from before the book
    to today, `Adj Close` beside `Close` so which one a reader takes cannot
    move a figure. Index and market tickers get nothing, as offline."""
    days = pd.date_range(FIRST_DAY, pd.Timestamp.today().normalize(), freq="B")

    def fetch_many(tickers, *_, **__):
        return {
            t: pd.DataFrame({"Close": [p] * len(days), "Adj Close": [p] * len(days)},
                            index=days)
            for t, p in book.prices.items() if t in tickers
        }

    return fetch_many


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture
def account(monkeypatch, tmp_path):
    """Opens a book on a fresh account; returns the client and the log lines."""
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(accounts, "paths_for",
                        lambda email, owner=None, users_dir=users: paths)
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    # What a replay learns about a symbol is written beside the app's data: a
    # book that reads an ISIN as its own name would teach the live cache.
    monkeypatch.setattr(symbols, "ISIN_CACHE", tmp_path / "isin_symbols.json")
    monkeypatch.setattr(symbols, "_isin_memo", None)
    monkeypatch.setattr(symbols, "CODE_CACHE", tmp_path / "code_symbols.json")
    monkeypatch.setattr(symbols, "_code_memo", None)

    logged: list[tuple[str, str, bool | None]] = []

    def report(kind, *, source, ticker="", key="", **evidence):
        logged.append((kind, ticker, evidence.get("open")))
        return True

    monkeypatch.setattr(consistency, "report", report)

    def open_(book: Book, residence: str | None = None) -> TestClient:
        paths.prefs.write_text(json.dumps({
            "currency": book.currency,
            "tax_residence": residence or book.residence,
        }))
        if book.rows and not paths.db.exists():
            ledger.add_many(list(book.rows), path=paths.db)
        else:
            paths.db.touch()
        monkeypatch.setattr(data_fetch, "fetch_many", _download(book))
        _clear_memos()
        return TestClient(app, raise_server_exceptions=False)

    _clear_memos()
    yield open_, logged
    _clear_memos()


def get(client: TestClient, path: str, **params) -> dict:
    response = client.get(path, params={**WHO, **params}, headers=AUTH)
    assert response.status_code == 200, (
        f"{path}: {response.status_code} {response.text[:300]}")
    return response.json()


BOOK_IDS = [b.name for b in BOOKS]


# ------------------------------------------------------------- no page breaks

def _expected(book: Book, path: str) -> int:
    """200, except an export with nothing in it, which is a 404 that says so."""
    if path == "/v1/portfolio/transactions.csv" and not book.rows:
        return 404
    if path == "/v1/portfolio/tax.csv" and not (book.realized or book.dividends):
        return 404
    return 200


@pytest.mark.parametrize("book", BOOKS, ids=BOOK_IDS)
def test_every_page_answers(account, book):
    open_, _ = account
    client = open_(book)
    broken = []
    for path in PER_BOOK:
        r = client.get(path, params=WHO, headers=AUTH)
        if r.status_code != _expected(book, path):
            broken.append(f"{r.status_code} {path}: {r.text[:160]}")
    for ticker in book.held:
        for template in PER_NAME | (PER_COIN if "-" in ticker else set()):
            path = template.format(symbol=ticker)
            r = client.get(path, params=WHO, headers=AUTH)
            if r.status_code != 200:
                broken.append(f"{r.status_code} {path}: {r.text[:160]}")
    assert broken == []


# ------------------------------------------------------------- the figures

@pytest.mark.parametrize("book", BOOKS, ids=BOOK_IDS)
def test_positions_are_the_rows(account, book):
    open_, _ = account
    body = get(open_(book), "/v1/portfolio/positions")
    assert body["base"] == book.currency
    got = {p["ticker"]: (p["shares"], p["cost"]) for p in body["positions"]}
    want = {t: (pytest.approx(h.shares), pytest.approx(h.cost, rel=1e-6))
            for t, h in book.held.items()}
    assert got == want


@pytest.mark.parametrize("book", BOOKS, ids=BOOK_IDS)
def test_every_listed_price_reaches_the_position(account, book):
    """The canary: a name the download prices must not read n/a — else every
    figure below is checked on a book carried at cost."""
    open_, _ = account
    body = get(open_(book), "/v1/portfolio/positions")
    for p in body["positions"]:
        if p["ticker"] in book.unpriced:
            assert p["value"] is None, p["ticker"]
        else:
            assert p["price"] == pytest.approx(book.prices[p["ticker"]]), p["ticker"]


@pytest.mark.parametrize("book", BOOKS, ids=BOOK_IDS)
def test_summary_is_shares_at_the_price(account, book):
    open_, _ = account
    body = get(open_(book), "/v1/portfolio/summary")
    assert body["value"] == pytest.approx(book.value, rel=1e-6)
    assert body["unpriced"] == len(book.unpriced)
    unpriced_cost = sum(book.held[t].cost for t in book.unpriced)
    assert body["unpriced_cost"] == pytest.approx(unpriced_cost, rel=1e-6)


@pytest.mark.parametrize("book", [b for b in BOOKS if b.rows], ids=lambda b: b.name)
def test_the_value_path_ends_where_the_book_stands(account, book):
    open_, _ = account
    client = open_(book)
    points = get(client, "/v1/portfolio/history")["points"]
    unpriced_cost = sum(book.held[t].cost for t in book.unpriced)
    # the path carries an unpriced name at cost; the summary leaves it out
    assert points[-1]["value"] == pytest.approx(book.value + unpriced_cost, rel=1e-6)
    # `missing` is every name the path carried at cost at any point, held
    # today or not: a merged-away name walked at cost until its merger.
    performance = get(client, "/v1/portfolio/performance")
    assert sorted(performance["missing"]) == sorted(book.at_cost)


def _realized(report: dict) -> dict[str, float]:
    return {y["period"]: y["realized_gain"] - y["realized_loss"]
            for y in report["years"] if y["sales"]}


@pytest.mark.parametrize("book", BOOKS, ids=BOOK_IDS)
def test_tax_years_hold_what_the_rows_realized(account, book):
    open_, _ = account
    report = get(open_(book), "/v1/portfolio/tax")
    assert report["jurisdiction"] == book.residence
    assert _realized(report) == {y: pytest.approx(v, rel=1e-6)
                                 for y, v in book.realized.items()}
    dividends = {y["period"]: y["dividends"] for y in report["years"] if y["dividends"]}
    assert dividends == {y: pytest.approx(v, rel=1e-6)
                         for y, v in book.dividends.items()}


@pytest.mark.parametrize("book", [b for b in BOOKS if b.elsewhere], ids=lambda b: b.name)
def test_tax_elsewhere_reads_the_same_rows_its_own_way(account, book):
    open_, _ = account
    country, realized = book.elsewhere
    report = get(open_(book, residence=country), "/v1/portfolio/tax")
    assert report["jurisdiction"] == country
    assert _realized(report) == {y: pytest.approx(v, rel=1e-6)
                                 for y, v in realized.items()}


@pytest.mark.parametrize("book", BOOKS, ids=BOOK_IDS)
def test_the_log_carries_what_the_book_has(account, book):
    open_, logged = account
    client = open_(book)
    for path in PER_BOOK:
        client.get(path, params=WHO, headers=AUTH)
    assert set(logged) == set(book.logs)


def test_the_books_are_priced_in_the_currencies_the_truth_assumes():
    """`to_base` and conftest's rates must be the same table."""
    from tests import conftest

    for ccy, rate in conftest._FX_PER_EUR.items():
        if ccy in ("EUR", "USD", "GBP", "CHF"):
            assert to_base("EUR", ccy) == pytest.approx(rate)
