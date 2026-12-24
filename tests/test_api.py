"""The read-only HTTP API: who gets in, whose book they get, and what it says.

The arithmetic these endpoints return is already covered by test_portfolio.py
and test_book_invariants.py, and duplicating it here would only test pandas
twice. What is tested here is everything the API layer adds on top: the token
gate, resolving an address to a directory, refusing one that has no book,
paging, and the serialization rules the schemas promise — a number that could
not be computed comes out `null`, and a partial price pass says so.

Nothing here touches the network. The loaders are cached, so every test that
feeds them data clears those caches first — otherwise one test's book answers
the next one's request.
"""

from __future__ import annotations

import json
import sqlite3

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts, loaders
from stocks.api.app import app as fastapi_app
from stocks.portfolio import ledger
from stocks.portfolio.ledger import Transaction
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def _cold_caches():
    """Every loader starts empty, and leaves empty.

    They are process-wide TTL memos keyed on (db path, mtime, base) — which is
    the right key in production and the wrong one across tests, where two books
    can land on the same tmp path within the same mtime resolution.
    """
    for fn in (
        loaders.ledger_state,
        loaders.held_closes,
        loaders.positions_table,
        loaders.history,
        loaders.quotes,
    ):
        fn.cache_clear()
    yield
    for fn in (
        loaders.ledger_state,
        loaders.held_closes,
        loaders.positions_table,
        loaders.history,
        loaders.quotes,
    ):
        fn.cache_clear()


@pytest.fixture
def account(monkeypatch, tmp_path):
    """A real account directory with a ledger and a watchlist in it."""
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text(
        "watchlist:\n"
        "  - ticker: AAPL\n"
        "    name: Apple\n"
        "    favorite: true\n"
        "    tags: [Tech]\n"
        "  - ticker: MSFT\n"
    )
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    ledger.add_many(
        [
            Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 1.0),
            Transaction("2024-02-01", "MSFT", "buy", 5, 200.0, "EUR", 1.0),
            Transaction("2024-03-01", "AAPL", "sell", 4, 130.0, "EUR", 1.0),
        ],
        path=paths.db,
    )
    monkeypatch.setattr(accounts, "USERS_DIR", users)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    return paths


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


# --------------------------------------------------------------------- the gate

#: The route the gate tests knock on. Deliberately one a guest may *not* read:
#: `/v1/watchlist` used to serve here and is now guest-open, so knocking on it
#: with no credential answers 200 with the demo book and proves nothing about
#: the gate. Every claim below is about a caller who has presented nothing and
#: is asking for somebody's own data — so the route has to be somebody's own.
GATED = "/v1/search/recent"


def test_health_needs_no_token(client):
    """A liveness probe holds no credentials, so this one route is open."""
    response = client.get("/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_says_nothing_about_the_deployment(client, token):
    """Open routes leak nothing: a version and a boot time, and that is all."""
    assert set(client.get("/v1/health").json()) == {"status", "version", "booted"}


def test_an_unconfigured_api_refuses_rather_than_running_open(client, monkeypatch):
    """The failure mode of a missing secret must not be "no authentication"."""
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr("stocks.api.security.configured_token", lambda: "")
    response = client.get(GATED, params={"account": EMAIL})
    assert response.status_code == 401


def test_a_deployment_with_no_token_still_offers_a_sign_in(client, monkeypatch):
    """No API token is an ordinary state — the token is only for headless jobs.

    It has to read as "sign in", not as a server error: 503 here is what put a
    raw failure message on an anonymous visitor's screen where the page means
    to show them a login button.
    """
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr("stocks.api.security.configured_token", lambda: "")
    response = client.get(GATED, params={"account": EMAIL})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_a_missing_token_is_refused(client, token):
    response = client.get(GATED, params={"account": EMAIL})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_a_wrong_token_is_refused(client, token):
    response = client.get(
        GATED, params={"account": EMAIL}, headers={"Authorization": "Bearer x"}
    )
    assert response.status_code == 401


def test_a_guest_naming_an_account_is_refused_too(client, token):
    """Anonymous callers reach no data route at all, named account or not."""
    response = client.get("/v1/watchlist", params={"account": EMAIL})
    assert response.status_code in (401, 403)


def test_the_scheme_is_matched_case_insensitively(client, token, account):
    """Clients disagree about "Bearer"; the token itself is exact."""
    response = client.get(
        "/v1/watchlist", params={"account": EMAIL},
        headers={"Authorization": f"bearer {TOKEN}"},
    )
    assert response.status_code == 200


# ----------------------------------------------------------------- the account


def test_an_account_with_no_book_is_404_and_leaves_no_trace(
    client, token, monkeypatch, tmp_path
):
    """Reading an account must never call one into existence.

    The restore has to mkdir before it can pull from the bucket, so the naive
    version leaves a directory behind for every address anyone asks about — and
    the next real sign-in finds a book it did not make. Nothing came back, so
    nothing stays.
    """
    users = tmp_path / "users"
    real = accounts.paths_for
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: real(
            email, None, users_dir=users
        )
    )
    response = client.get(
        "/v1/watchlist", params={"account": "nobody@example.com"}, headers=AUTH
    )
    assert response.status_code == 404
    assert not users.exists() or not list(users.iterdir())


def test_an_account_that_is_not_an_address_is_refused(client, token):
    response = client.get("/v1/watchlist", params={"account": "../etc"}, headers=AUTH)
    assert response.status_code == 422


def test_the_account_parameter_is_required(client, token):
    assert client.get("/v1/watchlist", headers=AUTH).status_code == 422


# -------------------------------------------------------------------- the book


def test_the_watchlist_comes_back_as_stored(client, token, account):
    entries = client.get(
        "/v1/watchlist", params={"account": EMAIL}, headers=AUTH
    ).json()["entries"]
    assert [e["ticker"] for e in entries] == ["AAPL", "MSFT"]
    assert entries[0] == {
        "ticker": "AAPL",
        "name": "Apple",
        "favorite": True,
        "tags": ["Tech"],
        # No position typed in: null, not 0 — an empty cell, not "sold".
        "shares": None,
        "cost": None,
        "is_crypto": False,
    }


def test_a_coin_pair_says_it_is_one(client, token, account):
    """The comps table ranks on KPIs a coin has none of, so a client has to be
    able to leave them out without re-deriving it from the symbol's shape."""
    account.watchlist.write_text("watchlist:\n  - ticker: BTC-EUR\n")
    entries = client.get(
        "/v1/watchlist", params={"account": EMAIL}, headers=AUTH
    ).json()["entries"]
    assert entries[0]["is_crypto"] is True


def test_transactions_are_newest_first_and_paged(client, token, account):
    body = client.get(
        "/v1/portfolio/transactions",
        params={"account": EMAIL, "limit": 2},
        headers=AUTH,
    ).json()
    assert body["total"] == 3, "total counts the ledger, not the page"
    assert [t["date"] for t in body["transactions"]] == ["2024-03-01", "2024-02-01"]

    second = client.get(
        "/v1/portfolio/transactions",
        params={"account": EMAIL, "limit": 2, "offset": 2},
        headers=AUTH,
    ).json()
    assert [t["date"] for t in second["transactions"]] == ["2024-01-02"]


def test_a_ticker_page_lists_its_position_and_no_other_listing(
    client, token, account
):
    """`exact` is the ticker page's filter: the rows its own position holds.

    The default match is generous on purpose (`AAPL.MX` answers to `AAPL`), and
    on a page for one listing that would list another venue's buys as this
    one's.
    """
    ledger.add_many(
        [Transaction("2024-04-01", "AAPL.MX", "buy", 2, 3000.0, "MXN", 0.0)],
        path=account.db,
    )
    loaders.ledger_state.cache_clear()

    def rows(**params):
        return client.get(
            "/v1/portfolio/transactions",
            params={"account": EMAIL, "ticker": "AAPL", **params},
            headers=AUTH,
        ).json()

    generous = rows()
    assert {t["ticker"] for t in generous["transactions"]} == {"AAPL", "AAPL.MX"}

    exact = rows(exact=True)
    assert exact["total"] == 2
    assert [(t["date"], t["action"]) for t in exact["transactions"]] == [
        ("2024-03-01", "sell"),
        ("2024-01-02", "buy"),
    ]


def test_a_merger_row_on_the_target_page_says_what_crossed(client, token, account):
    """The target's page lists only its own rows, yet the cost it inherited is
    the source's: the route reads it off the whole book."""
    ledger.add_many(
        [
            Transaction("2024-05-01", "CTRA", "buy", 50, 20.0, "EUR", 0.0),
            Transaction("2024-06-03", "CTRA", "merger_out", 0.7, 0.0, "EUR", 0.0),
            Transaction("2024-06-03", "DVN", "merger_in", 0.7, 0.0, "EUR", 0.0),
            Transaction("2024-07-01", "DVN", "sell", 35, 40.0, "EUR", 0.0),
        ],
        path=account.db,
    )
    loaders.ledger_state.cache_clear()

    def rows(ticker):
        return client.get(
            "/v1/portfolio/transactions",
            params={"account": EMAIL, "ticker": ticker, "exact": True},
            headers=AUTH,
        ).json()["transactions"]

    arrived = next(t for t in rows("DVN") if t["action"] == "merger_in")
    assert arrived["moved"] == pytest.approx(35)
    assert arrived["basis"] == pytest.approx(1000)
    assert arrived["basis_amount"] == pytest.approx(1000)
    left = next(t for t in rows("CTRA") if t["action"] == "merger_out")
    assert left["moved"] == pytest.approx(50)
    assert left["basis"] == pytest.approx(1000)
    plain = next(t for t in rows("DVN") if t["action"] == "sell")
    assert plain["moved"] is None and plain["basis"] is None


def test_an_unpriced_position_reads_null_and_is_counted(
    client, token, account, monkeypatch
):
    """A price pass that missed a name must not print it as worth zero."""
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
    # Today's move is a basket read and a quote burst; offline here.
    patch_loaders(monkeypatch, "basket_values", lambda *a, **k: pd.DataFrame())
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})

    body = client.get(
        "/v1/portfolio/positions", params={"account": EMAIL}, headers=AUTH
    ).json()
    rows = {r["ticker"]: r for r in body["positions"]}
    assert body["unpriced"] == 1
    assert rows["MSFT"]["value"] is None
    assert rows["MSFT"]["weight"] is None
    # The unpriced row still stands in the denominator at its cost, so the
    # priced one is not handed its share: 900 / (900 + 1000).
    assert rows["AAPL"]["weight"] == pytest.approx(900 / 1900)


def test_a_share_price_is_reported_in_the_currency_it_trades_in(
    client, token, account, monkeypatch
):
    """Value is in the reporting currency; a share price is not.

    A US name quoted at $200 must not read "€100" because the book is kept in
    euros — no screen anywhere shows that number. Backed out of the value the
    price pass already fetched, so printing it costs no second quote.
    """
    table = pd.DataFrame(
        {
            "shares": [10.0],
            "ccy": ["USD"],
            "cost": [800.0],
            "value": [1000.0],  # EUR
            "pnl": [200.0],
            "pnl_pct": [0.25],
        },
        index=pd.Index(["AAPL"], name="ticker"),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    patch_loaders(monkeypatch, "spot_rates", lambda ccys, base="EUR": {"USD": 0.5})
    patch_loaders(monkeypatch, "basket_values", lambda *a, **k: pd.DataFrame())
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})

    body = client.get(
        "/v1/portfolio/positions", params={"account": EMAIL}, headers=AUTH
    ).json()
    row = body["positions"][0]
    assert row["currency"] == "USD"
    assert row["price"] == pytest.approx(200.0)  # 1000 EUR / 10 shares / 0.5
    assert row["value"] == pytest.approx(1000.0)


def test_a_price_with_no_rate_to_convert_it_reads_null(
    client, token, account, monkeypatch
):
    """A pair that could not be fetched leaves the price out rather than
    printing the reporting-currency figure under a foreign symbol."""
    table = pd.DataFrame(
        {
            "shares": [10.0],
            "ccy": ["USD"],
            "cost": [800.0],
            "value": [1000.0],
            "pnl": [200.0],
            "pnl_pct": [0.25],
        },
        index=pd.Index(["AAPL"], name="ticker"),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    patch_loaders(monkeypatch, "spot_rates", lambda ccys, base="EUR": {})
    patch_loaders(monkeypatch, "basket_values", lambda *a, **k: pd.DataFrame())
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})

    body = client.get(
        "/v1/portfolio/positions", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["positions"][0]["price"] is None


def test_the_summary_sums_the_same_rows_on_both_sides(
    client, token, account, monkeypatch
):
    """Cost over priced rows only — the whole basis against a partial value is
    how an intact book renders at -60%."""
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

    body = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert (body["cost"], body["value"]) == (600.0, 900.0)
    assert body["pnl_pct"] == pytest.approx(0.5)
    assert (body["positions"], body["unpriced"]) == (2, 1)
    assert body["unlisted"] == []  # unpriced, but nobody said it is unknown


def test_the_summary_names_the_unpriced_yahoo_does_not_list(
    client, token, account, monkeypatch
):
    """A bare broker code will not price by waiting: the page has to say which
    rows need an alias, not only how many are missing a price."""
    from stocks.data import fetch

    table = pd.DataFrame(
        {
            "shares": [6.0, 5.0, 3.0],
            "ccy": ["EUR", "EUR", "EUR"],
            "cost": [600.0, 1000.0, 300.0],
            "value": [900.0, float("nan"), float("nan")],
            "pnl": [300.0, float("nan"), float("nan")],
            "pnl_pct": [0.5, float("nan"), float("nan")],
        },
        index=pd.Index(["AAPL", "SAN", "MSFT"], name="ticker"),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    # AAPL priced after all, so a stale verdict on it must not be repeated.
    fetch.mark_unlisted("SAN", "AAPL")

    body = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["unpriced"] == 2
    assert body["unlisted"] == ["SAN"]


def test_an_empty_book_summarises_to_zero_without_dividing(
    client, token, account, monkeypatch
):
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: pd.DataFrame())
    body = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["pnl_pct"] is None, "no basis means no percentage, not a crash"
    assert body["positions"] == 0


def test_performance_reports_both_returns_and_what_it_could_not_price(
    client, token, account, monkeypatch
):
    index = pd.date_range("2024-01-02", periods=3, freq="D")
    hist = pd.DataFrame(
        {"injected": [100.0, 100.0, 100.0], "value": [100.0, 110.0, 121.0],
         "pnl_pct": [0.0, 0.1, 0.21]},
        index=index,
    )
    twr = pd.Series([0.1, 0.1], index=index[1:])
    patch_loaders(monkeypatch, "history", lambda *a, **k: (hist, twr, ["ORGN"]))

    body = client.get(
        "/v1/portfolio/performance", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["twr_cumulative"] == pytest.approx(0.21)
    assert body["start"] == "2024-01-02" and body["end"] == "2024-01-04"
    assert body["missing"] == ["ORGN"], "names carried at cost are disclosed"
    assert body["base"] == "EUR"
    # Risk over the flow-adjusted path, which is the only series either reading
    # can be taken over: the book's own value jumps every time money goes in,
    # and a deposit is not a return. A steady +10% has neither dispersion nor a
    # drawdown, so both are 0 here — and null, never 0, when there is nothing
    # to measure.
    assert body["twr_volatility"] == pytest.approx(0.0)
    assert body["twr_max_drawdown"] == pytest.approx(0.0)
    # Two days have no tail to read a VaR off: null, never the worse of them.
    assert body["twr_var_95"] is None
    assert body["dropped_days"] == []


def test_performance_var_is_the_fifth_percentile_day_once_there_are_enough_days(
    client, token, account, monkeypatch
):
    """Historical, one day, 95%: the daily flow-adjusted return that nineteen
    days in twenty beat, read straight off the days rather than a normal fit."""
    index = pd.date_range("2024-01-02", periods=101, freq="D")
    # Mostly flat with one bad day in ten; the 5th percentile sits in the bad
    # tail, not on the mean, which is what distinguishes it from volatility.
    daily = pd.Series([-0.03 if i % 10 == 0 else 0.002 for i in range(100)],
                      index=index[1:])
    value = 100.0 * (1 + daily).cumprod()
    hist = pd.DataFrame(
        {"injected": 100.0, "value": [100.0, *value],
         "pnl_pct": [0.0, *(value / 100.0 - 1)]},
        index=index,
    )
    patch_loaders(monkeypatch, "history", lambda *a, **k: (hist, daily, []))

    body = client.get(
        "/v1/portfolio/performance", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["twr_var_95"] == pytest.approx(float(daily.quantile(0.05)))
    assert body["twr_var_95"] < 0


def test_performance_window_buy_in_and_young_spans_are_cumulative(
    client, token, account, monkeypatch
):
    """The chip's buy-in follows the window; a span under a year is not annualised."""
    from stocks.api.routes.portfolio import returns as route

    index = pd.date_range("2024-01-02", periods=4, freq="D")
    hist = pd.DataFrame(
        {"injected": [100.0, 100.0, 150.0, 150.0],
         "value": [100.0, 110.0, 170.0, 180.0],
         "pnl_pct": [0.0, 0.1, 0.13, 0.2]},
        index=index,
    )
    twr = pd.Series([0.1, 0.0, 0.0], index=index[1:])
    patch_loaders(monkeypatch, "history", lambda *a, **k: (hist, twr, []))
    flows = pd.Series([100.0, 50.0], index=[index[0], index[2]])
    monkeypatch.setattr(route, "flow_series", lambda *a, **k: flows)

    body = client.get(
        "/v1/portfolio/performance", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["injected_window"] == body["injected"] == 150.0
    assert body["irr_annualised"] is False and body["twr_is_annual"] is False
    assert body["twr_annualised"] == pytest.approx(body["twr_cumulative"])

    # Windowed: the value on the first day inside it, plus the flows after it.
    days = pd.date_range(end=pd.Timestamp.today().normalize(), periods=300, freq="D")
    long = pd.DataFrame(
        {"injected": 500.0, "value": [100.0 + i for i in range(300)], "pnl_pct": 0.0},
        index=days,
    )
    patch_loaders(
        monkeypatch, "history",
        lambda *a, **k: (long, pd.Series(0.001, index=days[1:]), []),
    )
    inside = days[days >= pd.Timestamp.today().normalize() - pd.Timedelta(days=182)]
    monkeypatch.setattr(
        route, "flow_series",
        lambda *a, **k: pd.Series([40.0, 60.0], index=[days[10], inside[5]]),
    )
    body = client.get(
        "/v1/portfolio/performance",
        params={"account": EMAIL, "window": "6mo"},
        headers=AUTH,
    ).json()
    first = long["value"][inside[0]]
    assert body["injected_window"] == pytest.approx(first + 60.0)
    assert body["injected"] == 500.0


def test_a_year_of_span_is_annualised(client, token, account, monkeypatch):
    index = pd.date_range("2022-01-03", periods=800, freq="D")
    hist = pd.DataFrame(
        {"injected": 100.0, "value": [100.0 + i / 10 for i in range(800)],
         "pnl_pct": 0.0},
        index=index,
    )
    twr = pd.Series(0.0005, index=index[1:])
    patch_loaders(monkeypatch, "history", lambda *a, **k: (hist, twr, []))
    body = client.get(
        "/v1/portfolio/performance", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["irr_annualised"] is True and body["twr_is_annual"] is True
    assert body["injected_window"] == body["injected"]


def test_performance_names_the_days_it_threw_out(
    client, token, account, monkeypatch
):
    """A flow the value path cannot price is excluded, not absorbed.

    Left in, an unrecorded split reads as a one-day collapse and drags the
    compounded return with it. The day comes out — and the reader is told
    which one, because a figure quietly taken over less than it claims is the
    worse failure.
    """
    index = pd.date_range("2024-01-02", periods=3, freq="D")
    hist = pd.DataFrame(
        {"injected": [100.0, 100.0, 100.0], "value": [100.0, 110.0, 121.0],
         "pnl_pct": [0.0, 0.1, 0.21]},
        index=index,
    )
    twr = pd.Series([0.1, 0.1], index=index[1:])
    twr.attrs["dropped_days"] = [pd.Timestamp("2024-01-03")]
    patch_loaders(monkeypatch, "history", lambda *a, **k: (hist, twr, []))

    body = client.get(
        "/v1/portfolio/performance", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["dropped_days"] == ["2024-01-03"]


def test_a_book_with_no_history_still_answers(client, token, account, monkeypatch):
    patch_loaders(
        monkeypatch, "history",
        lambda *a, **k: (pd.DataFrame(), pd.Series(dtype=float), []),
    )
    body = client.get(
        "/v1/portfolio/performance", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["twr_cumulative"] is None and body["irr"] is None


# --------------------------------------------------------------- the currency


def test_the_base_defaults_to_the_accounts_preference(client, token, account):
    account.prefs.write_text(json.dumps({"currency": "USD"}))
    body = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["base"] == "USD"


def test_an_explicit_base_wins(client, token, account):
    body = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL, "base": "gbp"}, headers=AUTH
    ).json()
    assert body["base"] == "GBP"


def test_a_currency_the_app_cannot_reckon_in_is_refused(client, token, account):
    response = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL, "base": "XYZ"}, headers=AUTH
    )
    assert response.status_code == 422


def test_unreadable_prefs_fall_back_to_eur(client, token, account):
    account.prefs.write_text("{ not json")
    body = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["base"] == "EUR"


# ------------------------------------------------------------------- quotes


def test_a_batch_quote_carries_what_its_row_already_knows(client, token, monkeypatch):
    row = {"price": 150.26, "pct": -0.069, "session": "post", "as_of": "2026-12-04",
           "ref_close": "2026-12-03", "ref_close_note": False, "currency": "USD",
           "high_52w": 329.88, "low_52w": 70.69}
    patch_loaders(monkeypatch, "quotes", lambda tickers: {"MRVL": row})
    quote = client.get(
        "/v1/market/quotes", params={"tickers": "mrvl"}, headers=AUTH
    ).json()["quotes"][0]
    assert (quote["ref_close"], quote["currency"]) == ("2026-12-03", "USD")
    assert (quote["high_52w"], quote["low_52w"]) == (329.88, 70.69)
    assert quote["market_open"] is None, "a clock per name is the single route's"


def test_quotes_separate_what_priced_from_what_did_not(client, token, monkeypatch):
    patch_loaders(
        monkeypatch, "quotes",
        lambda tickers: {"AAPL": {"price": 190.0, "pct": 0.012, "session": None,
                                  "as_of": "2024-03-01"}},
    )
    body = client.get(
        "/v1/market/quotes", params={"tickers": "aapl,nosuch"}, headers=AUTH
    ).json()
    assert [q["ticker"] for q in body["quotes"]] == ["AAPL"]
    assert body["unavailable"] == ["NOSUCH"], "no quote is absent, never a zero"


def test_an_empty_ticker_list_is_refused(client, token):
    response = client.get("/v1/market/quotes", params={"tickers": " , "}, headers=AUTH)
    assert response.status_code == 422


def test_the_batch_is_bounded(client, token):
    many = ",".join(f"T{i}" for i in range(80))
    response = client.get("/v1/market/quotes", params={"tickers": many}, headers=AUTH)
    assert response.status_code == 422


# -------------------------------------------------------------- the API is read-only


# Every route that changes something. The list is written out rather than
# derived so that adding a write is a deliberate edit to this file: the
# question "should this be writable over HTTP, by whom, and what happens if a
# client half-completes it" is not one to answer by accident.
WRITES = {
    # Recent searches: a list that never grows is worse than none, because the
    # reader would see five names frozen at whatever was stored last.
    ("/v1/search/recent", "post"),
    ("/v1/prefs", "patch"),
    # One scheduled run's time and days (digest, weekly, …), merged into prefs.
    ("/v1/schedules/{job}", "put"),
    # The investor profile, replaced whole. A write because it is what the
    # assistant's persona is built from — this is text that reaches the model's
    # system prompt, which is precisely why a token may not set it.
    ("/v1/profile", "put"),
    # The investor plan, replaced whole: the caps Review trims to and the
    # daily card measures against.
    ("/v1/plan", "put"),
    # Only the contribution block: the Projection tab's "use in my plan".
    ("/v1/plan/contribution", "put"),
    # Only the goal: Mi plan's goal card and the projection's "save as goal".
    ("/v1/plan/goal", "put"),
    # The entry checklist, replaced whole: Review and the ticker page read it.
    ("/v1/plan/entry", "put"),
    ("/v1/watchlist", "post"),
    ("/v1/watchlist/{symbol}", "patch"),
    ("/v1/watchlist/{symbol}", "delete"),
    ("/v1/watchlist/tags/{tag}", "patch"),
    ("/v1/watchlist/tags/{tag}", "delete"),
    ("/v1/import/commit", "post"),
    # What the import page did (override, replace, guide…): action names only.
    ("/v1/import/event", "post"),
    # The onboarding wizard's answers (language, residence) and step events.
    ("/v1/onboarding/wizard", "post"),
    # A statement attached to a conversation. The preview writes no ledger rows
    # — but it files the assistant's note on the thread and, for an export no
    # parser owns, spends a model call, so it is a write like the commit that
    # follows it.
    ("/v1/chat/attachments", "post"),
    ("/v1/chat/attachments/commit", "post"),
    # A voice note. It writes nothing — not the audio, not a turn — but it
    # spends the operator's transcription key, which is exactly what a bearer
    # token must never do on somebody else's account.
    ("/v1/chat/voice", "post"),
    # A pasted screenshot, read into words. The voice note's twin: nothing is
    # written — not the picture, not a turn — but a model call is spent on the
    # account's key or the operator's.
    ("/v1/chat/screenshots", "post"),
    # What the browser did with a paste (refused it, took it back, opened
    # it): a line in the log and nothing else, from a browser session only.
    ("/v1/chat/screenshots/events", "post"),
    # A PDF read into text to ask about. Nothing is written and no model is
    # called, but it spends the account's burst budget and this worker's CPU.
    ("/v1/chat/documents", "post"),
    # The sector screen's written read. It spends a unit of the account's
    # allowance and stores the answer beside its prefs, so a token may not.
    ("/v1/sectors/{sector}/verdict", "post"),
    # The daily card, written. It spends a unit of the allowance and stores
    # the card beside the prefs — the sector read's twin, and refused to a
    # token for the same reason.
    ("/v1/daily", "post"),
    # The Today page asking for the same card: one job shared with `/daily`,
    # so the same allowance and the same store.
    ("/v1/today", "post"),
    # Its "see more": the same allowance spent the first time, and the
    # paragraphs stored onto the same card.
    ("/v1/daily/analysis", "post"),
    # The card's brief editor. Each save is a memory written and, usually, a
    # model call planning it — the chat memory's twin, refused for the same
    # reason.
    ("/v1/daily/brief", "put"),
    ("/v1/daily/brief", "delete"),
    # Home's "Refresh prices". It writes nothing, but it drops process-wide
    # price caches — every account's downloads — so it is a pressed button,
    # and only a signed-in reader presses buttons.
    ("/v1/home/refresh", "post"),
    # The live rescan. It writes no file, but it spends a minute of Yahoo's
    # patience from this deployment's IP and one of the account's hourly
    # budget — a token naming somebody must not spend either in their name.
    ("/v1/sectors/{sector}/rescan", "post"),
    # The walkthrough. Each moves stored state — the marker, the spent
    # automatic opens, the cards on the guide's thread — so none is a token's.
    ("/v1/guide/start", "post"),
    ("/v1/guide/sync", "post"),
    ("/v1/guide/advance", "post"),
    ("/v1/guide/finish", "post"),
    ("/v1/import/last", "delete"),
    # Forgetting the last-import note. A write because it is stored state, and
    # because losing it loses the undo for a batch that is still in the ledger
    # — the rows survive, the offer to take them back out does not.
    ("/v1/import/record", "delete"),
    # The two repairs the Import page carries. Both write ledger rows — one
    # adds the split rows a statement never printed, the other restates a sale
    # as the transfer it was — and both are proposed from evidence first, so
    # the body names which of the proposals it accepts and never what they are.
    ("/v1/import/splits/apply", "post"),
    ("/v1/import/moves/apply", "post"),
    # The book checkup: a held sale written, one forgotten, a re-upload hint
    # waved off, a doctor finding's fix applied (tests/test_book_checkup.py).
    ("/v1/import/held/apply", "post"),
    ("/v1/import/held/{held_id}", "delete"),
    ("/v1/import/reupload/dismiss", "post"),
    ("/v1/import/fix", "post"),
    # The same split repair, from the Ticker page that shows the gap: the page
    # writes it unasked, so the scan proposes and the body only names its days.
    ("/v1/ticker/{symbol}/splits", "post"),
    # The line a code nobody can place trades on. The pick writes the code map,
    # which is every account's: it is checked against the fills before it is
    # kept, and a token may not make one. The offer only reads, and is here for
    # the reason the preview is.
    ("/v1/import/venues", "post"),
    ("/v1/import/venue", "post"),
    # Which ticker a row really is. It writes nothing (the corrected rows
    # travel with the commit) but prices a symbol against fills, the way the
    # offer above does, and its answer is logged as the account's.
    ("/v1/import/ticker", "post"),
    # The demo book: fabricated rows, in an app that also files tax reports.
    # Writable because an empty account can otherwise see none of the ledger
    # half of it, and safe only while every row stays marked `demo` and the
    # first real import clears them — which is why a token may not do this:
    # invented lots must only ever be invited in by the account itself.
    ("/v1/portfolio/demo", "post"),
    ("/v1/portfolio/demo", "delete"),
    # The calendar feed's secret link. Minting or rotating one is stored state,
    # and the link reads the account's dates with no cookie at all, so only the
    # account itself may make one — never a token naming it.
    ("/v1/earnings/feed", "post"),
    ("/v1/earnings/feed/rotate", "post"),
    # Changes nothing — it parses and validates and throws the answer away.
    # It is here because "every non-GET needs a session" is a rule that can be
    # checked, and "every non-GET except the ones that happen not to write" is
    # not.
    ("/v1/import/preview", "post"),
    # Read Trading 212's history with a key the reader pastes: nothing of ours
    # is written and the key is not kept, but the secret opens an account that
    # is not ours, so it is a session's like the preview it feeds.
    ("/v1/import/trading212/report", "post"),
    ("/v1/import/trading212/report/status", "post"),
    # Writes no book, only an anonymised diagnostic under data/imports/ for a
    # file the browser could not read — still a session's, so nobody who could
    # not import can fill that directory.
    ("/v1/import/client-failure", "post"),
    ("/v1/watchlist/{symbol}/alerts", "put"),
    ("/v1/portfolio/transactions", "delete"),
    # Hand edits to the ledger. The plan writes nothing, but it is the first
    # half of a write and hands out the token the second half needs; the
    # commit and the undo rewrite rows (`stocks.portfolio.edits`).
    ("/v1/portfolio/changes/plan", "post"),
    ("/v1/portfolio/changes", "post"),
    ("/v1/portfolio/changes/{change_id}", "delete"),
    # Removing a holding imported by mistake, from its ticker page: a plan
    # like the one above, over every row the page shows it with. The commit
    # and its undo go through the two routes above.
    ("/v1/portfolio/positions/{symbol}/removal", "post"),
    # The assistant. A turn is a write twice over: it appends the completed
    # pair to chat.json, and it spends the account's free allowance on the
    # operator's shared keys — which is the one a leaked token would be worth
    # stealing for.
    ("/v1/chat/runs", "post"),
    # Stops that turn: closing the stream no longer does, so it is its own
    # write, and a token may no more stop one than start one.
    ("/v1/chat/runs/{rid}/stop", "post"),
    ("/v1/chat/actions", "post"),
    # Undoes a ledger edit the chat made: rewrites rows like the undo above.
    ("/v1/chat/proposals/{pid}/undo", "post"),
    ("/v1/chat/conversations", "post"),
    ("/v1/chat/conversations/{cid}", "patch"),
    ("/v1/chat/conversations/{cid}", "delete"),
    # A verdict on a whole thread copies its last messages to the operator.
    ("/v1/chat/conversations/{cid}/rating", "put"),
    ("/v1/chat/settings", "patch"),
    # A thumbs on an answer copies the question and answer to the operator.
    ("/v1/chat/turns/{tid}/rating", "put"),
    # Taking the offer to report an answer copies the question, the answer and
    # the reader's message to the operator.
    ("/v1/chat/turns/{tid}/report", "post"),
    # A shared answer is a public file: publishing one, and taking it down.
    ("/v1/chat/turns/{tid}/share", "post"),
    ("/v1/chat/shares/{share_id}", "delete"),
    ("/v1/shares", "post"),
    ("/v1/shares/{share_id}/follow", "post"),
    # The saved memories. They ride in every system prompt, so a token that
    # could add one could tell the account's assistant what to believe about
    # its user.
    ("/v1/chat/memories", "post"),
    ("/v1/chat/memories", "delete"),
    ("/v1/chat/memories/{lid}", "patch"),
    ("/v1/chat/memories/{lid}", "delete"),
    # One memory taking another's place, and the weekly tidy-up's proposals
    # applied or dismissed: the same list, rewritten.
    ("/v1/chat/memories/{lid}/replace", "post"),
    ("/v1/chat/memories/suggestions/{sid}", "post"),
    # Bringing memories over from another assistant: the preview saves nothing
    # (it is here for the reason /v1/import/preview is), the import writes each
    # reviewed statement as its own memory.
    ("/v1/chat/memories/import/preview", "post"),
    ("/v1/chat/memories/import", "post"),
    # Marking the what's-new modal as read. A write because that is exactly
    # what it is: the stamp is what stops the card interrupting this account
    # again, and a token that could set it would retire an announcement the
    # account never saw.
    ("/v1/onboarding/seen", "post"),
    # Which app an account with no book sees: "I don't invest yet" opens the
    # smaller one. Refuses anything but that, and a book overrules it.
    ("/v1/onboarding/start", "post"),
    # The rows of a preview as the reader corrected them, judged again. Writes
    # nothing: a POST because the rows are its body.
    ("/v1/import/recheck", "post"),
    # One mail, to the account's own address, with the link back to the import.
    ("/v1/import/reminder", "post"),
    # A page's first-visit tip marked read: gone on every device, so a token
    # that could set it would clear a newcomer's guide they never read.
    ("/v1/onboarding/tips/{screen}", "post"),
    # A page's spotlight walk marked done: the same, for the page's one-time
    # guide, and a token has no screen to have walked.
    ("/v1/onboarding/page-tours/{screen}", "post"),
    # This device's Web Push subscription, its test, and the on-screen beat
    # that holds a push back. A token has no device, and one that could
    # subscribe would read every finished answer's question.
    ("/v1/push/subscription", "post"),
    ("/v1/push/unsubscribe", "post"),
    ("/v1/push/test", "post"),
    ("/v1/push/presence", "post"),
    # Only files how a pressed notification reached its page (`push.opened`):
    # a token has no device that could have been tapped.
    ("/v1/push/opened", "post"),
    # Whose device this is: the account signed in on it claims it when the app
    # opens and lets it go on sign-out. A token that could claim would silence
    # the phone's real owner, or take over its notifications.
    ("/v1/push/claim", "post"),
    ("/v1/push/release", "post"),
    # The app was opened: dates the visit and says what is unread. A token
    # visits nothing, and one that could would keep a dormant account "active".
    ("/v1/visit", "post"),
    # Feedback. A write because it stores a file. The one a guest may make too —
    # see `guest.OPEN_WRITES`.
    ("/v1/feedback", "post"),
    # The one-time score of the app. Session-only: a guest is never asked.
    ("/v1/feedback/rating", "post"),
    # Marking the operator's answers to this account's reports as shown.
    ("/v1/feedback/replies/seen", "post"),
    # A browser error, logged. A guest may report one too, and a token has no
    # browser to report from.
    ("/v1/client-error", "post"),
    ("/v1/client-health", "post"),
    ("/v1/missing-strings", "post"),
    # A page's timings (LCP, INP, CLS…): the same shape as a client error, one
    # log line and nothing on disk — metered per address for the same reason.
    ("/v1/vitals", "post"),
    # The app opened from a Home Screen: one log line, the same shape again.
    ("/v1/launch", "post"),
    # Its window left short by iOS after a keyboard: one log line again.
    ("/v1/viewport-stuck", "post"),
    # Erasing the account. The most destructive route here, and the clearest
    # case for the session-only rule: a token names any account it likes.
    ("/v1/account", "delete"),
    # Ending a browser's sign-in from Profile, one or all the others.
    ("/v1/account/sessions/{session_id}", "delete"),
    ("/v1/account/sessions/others", "delete"),
    # The invite link: the first call writes the account's code into prefs.
    ("/v1/invite", "post"),
    # Sharing the book with named people: a session's own list (invite, change
    # what one sees, stop) and its own inbox (accept, decline). A token names
    # nobody, so it may do none of it.
    ("/v1/sharing/grants", "post"),
    ("/v1/sharing/links", "post"),
    ("/v1/sharing/links/preview", "post"),
    ("/v1/sharing/links/redeem", "post"),
    ("/v1/sharing/grants/{grant_id}", "patch"),
    ("/v1/sharing/grants/{grant_id}", "delete"),
    ("/v1/sharing/with-me/{grant_id}/accept", "post"),
    ("/v1/sharing/with-me/{grant_id}", "delete"),
    # A provider key of your own, which is what lifts the free chain's daily
    # cap. Stored encrypted; a token must not be able to plant or remove one.
    ("/v1/chat/keys/{provider}", "put"),
    ("/v1/chat/keys/{provider}", "delete"),
    # Reading the stored key back in full. A POST that writes nothing, and on
    # this list for the rule the list enforces: a token names nobody, and a
    # provider key is the one secret this API would otherwise hand to it.
    ("/v1/chat/keys/{provider}/reveal", "post"),
    # The bank consent, in three writes and a delete. None of them touches the
    # ledger — this is PSD2 account *information*, read-only at the bank — but
    # all four change stored state: the `state` that a redirect will be matched
    # against, the session that comes back from it, the balances cached against
    # the bank's own daily budget, and the consent closed at the far end. A
    # token is refused on every one of them, and on the reads too, because the
    # feature's gate is an allowlist of people and a token names nobody.
    ("/v1/bank/auth", "post"),
    ("/v1/bank/session", "post"),
    ("/v1/bank/connections/{session_id}/refresh", "post"),
    ("/v1/bank/connections/{session_id}", "delete"),
    # Revoking an app connected to the Claude connector. A token is exactly
    # what could not be allowed here: the global one is never a grant, and if
    # it could revoke grants it could cut off any account's Claude.
    ("/v1/connections/{grant}", "delete"),
    # Noting that the Profile's Claude card had its address or command copied:
    # one log line for the connector funnel, nothing on disk.
    ("/v1/connections/copied", "post"),
    ("/v1/connections/outcome", "post"),
    # Retiring one of the reader's exit rules in the decision journal: the
    # only journal entries that are theirs. Written by the chat (set_criteria,
    # after a confirm), taken down from the ticker page's journal panel.
    ("/v1/journal/criteria/{entry_id}", "delete"),
    # Undoing that retire from the panel's Undo: the same entry put back as
    # it stood, refused when a newer rule has taken its place.
    ("/v1/journal/criteria/{entry_id}/restore", "post"),
    # Ticking a lesson read on the Learn page: a list of ids in prefs.json,
    # nothing anyone else reads.
    ("/v1/learn/progress", "post"),
}


def test_the_writes_are_the_ones_we_meant_to_ship(client):
    """Every route that changes state is on the list on purpose: a new one is
    added there, with its reason, before it ships."""
    writing = {
        (path, method)
        for path, item in fastapi_app.openapi()["paths"].items()
        for method in item
        if method != "get"
    }
    assert writing == WRITES


def test_no_write_will_answer_a_bearer_token(client, token, account):
    """A token names nobody and any holder can name any account. Reading under
    that rule is a decision already taken; writing under it is not the same bet,
    so every write refuses a token — and 403, not 401: the caller authenticated
    fine, it simply may not do this.
    """
    # A body that every write would accept if it got that far, so a 403 can
    # only be the gate and never a validation error on the way to it.
    body = {
        "ticker": "AAPL",
        "currency": "USD",
        "name": "Tech",
        "platform": "revolut",
        "filename": "statement.csv",
        "content": "",
        "alerts": [],
        "confirm": EMAIL,
        "via": "window",
    }
    for path, method in sorted(WRITES):
        url = (
            path.replace("{ticker}", "AAPL")
            .replace("{symbol}", "AAPL")
            .replace("{tag}", "Tech")
            .replace("{change_id}", "1")
            .replace("{session_id}", "abc")
        )
        # `request` rather than the per-verb helpers: DELETE carries a body on
        # the one route that demands a typed confirmation, and httpx's
        # `client.delete` will not send one.
        response = client.request(
            method.upper(),
            url,
            params={"account": EMAIL},
            headers=AUTH,
            json=body,
        )
        assert response.status_code == 403, f"{method} {path}"


def test_a_write_to_a_read_route_is_refused(client, token, account):
    assert client.post(
        "/v1/portfolio/transactions", params={"account": EMAIL}, headers=AUTH
    ).status_code == 405


def test_the_ledger_file_is_untouched_by_a_read(client, token, account):
    before = account.db.read_bytes()
    client.get("/v1/portfolio/transactions", params={"account": EMAIL}, headers=AUTH)
    assert account.db.read_bytes() == before


def test_reading_does_not_leave_a_sqlite_journal_behind(client, token, account):
    client.get("/v1/portfolio/transactions", params={"account": EMAIL}, headers=AUTH)
    assert not list(account.root.glob("*.db-journal"))
    with sqlite3.connect(account.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 3


def test_each_api_call_logs_its_route_template_and_how_long_it_took(client):
    """Per-route latency for `stocks logs stats --by route`: the template, so a
    path parameter (a ticker, a share id, a feed token) never splits a route
    into thousands of rows or lands in the log."""
    import logging

    seen: list[logging.LogRecord] = []

    class Sink(logging.Handler):
        def emit(self, record):
            if getattr(record, "event", None) == "http.request":
                seen.append(record)

    sink = Sink(level=logging.DEBUG)
    logger = logging.getLogger("stocks")
    logger.addHandler(sink)
    old = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        client.get("/v1/i18n/es")
        client.get("/v1/no-such-route/secret-token-123")
    finally:
        logger.removeHandler(sink)
        logger.setLevel(old)
    routes = [(r.route, r.method, r.status) for r in seen]
    assert routes == [("/v1/i18n/{lang}", "GET", 200), ("unmatched", "GET", 404)]
    assert all(isinstance(r.duration_ms, int) and r.duration_ms >= 0 for r in seen)
    assert not any("secret-token" in str(r.__dict__) for r in seen)


def test_a_crash_is_one_error_line_with_its_route_and_never_its_text_in_the_body(
    client, monkeypatch
):
    """A handler that raises answers the 500 envelope, and says so in the log
    as `http.crashed` at ERROR with the route's template, the account and the
    stack, plus the `http.request` line every other call gets. Without it the
    only trace was uvicorn's bare "Exception in ASGI application"."""
    import logging

    import stocks.i18n
    from stocks import obs

    def boom():
        raise RuntimeError("/home/someone/secret.db is locked")

    monkeypatch.setattr(stocks.i18n, "version", boom)
    seen: list[logging.LogRecord] = []
    bound: list[dict] = []

    class Sink(logging.Handler):
        def emit(self, record):
            if getattr(record, "event", None) in ("http.crashed", "http.request"):
                seen.append(record)
                bound.append(obs.current())

    sink = Sink(level=logging.DEBUG)
    logger = logging.getLogger("stocks")
    logger.addHandler(sink)
    old = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        r = TestClient(fastapi_app, raise_server_exceptions=False).get("/v1/i18n/es")
    finally:
        logger.removeHandler(sink)
        logger.setLevel(old)
    assert r.status_code == 500
    assert r.json()["error"]["message"] == "internal error"
    assert "secret.db" not in r.text
    crashed = [x for x in seen if x.event == "http.crashed"]
    assert len(crashed) == 1, seen
    line = crashed[0]
    assert line.levelno == logging.ERROR
    assert (line.route, line.method, line.error_type) == (
        "/v1/i18n/{lang}", "GET", "RuntimeError",
    )
    assert line.exc_info and line.exc_info[0] is RuntimeError
    assert bound[seen.index(line)].get("user")  # joined to the line when written
    access = [(x.route, x.status) for x in seen if x.event == "http.request"]
    assert access == [("/v1/i18n/{lang}", 500)]


def test_a_private_answer_is_never_kept_by_a_cache(client, account, token):
    r = client.get("/v1/portfolio/transactions", params={"account": EMAIL},
                   headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "private, no-store"
    # A route with its own lease keeps it.
    catalog = client.get("/v1/i18n/es")
    assert "no-store" not in catalog.headers["cache-control"]


def test_every_line_an_api_call_writes_names_its_trace(client):
    """Cloud Run's trace header reaches every line of the call (the access line
    here), so Logs Explorer reads a request and what it logged as one."""
    import logging

    from stocks import obs

    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    bound: list[dict] = []

    class Sink(logging.Handler):
        def emit(self, record):
            if getattr(record, "event", None) == "http.request":
                bound.append(obs.current())

    sink = Sink(level=logging.DEBUG)
    logger = logging.getLogger("stocks")
    logger.addHandler(sink)
    old = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        client.get("/v1/i18n/es", headers={"x-cloud-trace-context": f"{trace}/7;o=1"})
        client.get("/v1/i18n/es")
    finally:
        logger.removeHandler(sink)
        logger.setLevel(old)
    assert bound[0]["trace"] == trace
    assert bound[1]["trace"] != trace and len(bound[1]["trace"]) == 32
