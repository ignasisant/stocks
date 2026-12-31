"""The book's cost, income, tax and risk over HTTP.

The arithmetic behind these four is already covered — test_fees.py,
test_ledger.py, the twelve test_tax_*.py files and test_portfolio.py. What is
tested here is what the API layer promises on top of it:

* a fetch that failed degrades the answer instead of replacing it, and says
  which half is missing rather than reporting a zero;
* an estimate never merges into a figure the ledger booked;
* the tax endpoint follows the account's own jurisdiction — its currency and
  its share-matching rule — and not the caller's `?base=`.

Nothing here touches the network: the ledgers are single-currency so no rate is
ever looked up, and every loader that would fetch is replaced.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from yfinance.exceptions import YFRateLimitError

from stocks import accounts, loaders
from stocks.api.app import app as fastapi_app
from stocks.data.dividends import DividendHistory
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
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def _cold_caches():
    """Process-wide TTL memos keyed on (db path, mtime, base) — the right key in
    production and the wrong one across tests, where two books land on the same
    tmp path inside one mtime tick.

    Swept off the module rather than listed by name: a hand-written list is one
    a new loader is forgotten from, and the failure that causes is a test that
    passes alone and reads the previous test's book in the suite — the most
    expensive kind to chase.
    """
    memos = [
        fn
        for fn in vars(loaders).values()
        if callable(fn) and hasattr(fn, "cache_clear")
    ]
    for fn in memos:
        fn.cache_clear()
    yield
    for fn in memos:
        fn.cache_clear()


@pytest.fixture(autouse=True)
def _offline_prices(monkeypatch):
    """The two price loads the tax and positions routes reach for on the side.

    The tax report prices the open book for its foreign-asset lines and the
    positions table asks the basket for today's move; both would go to Yahoo
    from here. An unpriced book and no quotes is the offline answer — tests
    that care about either replace them again.
    """
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: pd.DataFrame())
    patch_loaders(monkeypatch, "basket_values", lambda *a, **k: pd.DataFrame())
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})


@pytest.fixture
def book(monkeypatch, tmp_path):
    """An account whose ledger can be written per test, in one currency."""
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n")
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)

    def write(transactions, prefs: dict | None = None):
        paths.prefs.write_text(json.dumps(prefs or {"currency": "EUR"}))
        ledger.add_many(transactions, path=paths.db)
        return paths

    return write


def trades(note: str = "revolut apple") -> list[Transaction]:
    """Two buys and a sale, all EUR, all with a commission on them."""
    return [
        Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 2.0, note=note),
        Transaction("2024-02-01", "AAPL", "buy", 5, 110.0, "EUR", 1.0, note=note),
        Transaction("2024-03-01", "AAPL", "sell", 4, 130.0, "EUR", 1.5, note=note),
    ]


def bars() -> dict[str, pd.DataFrame]:
    """A daily high/low for each of those trade dates, mid = the traded price.

    Mid equal to the execution makes the spread exactly zero, so any figure the
    endpoint reports other than 0.0 is the endpoint's own arithmetic and not
    the fixture's.
    """
    index = pd.to_datetime(["2024-01-02", "2024-02-01", "2024-03-01"])
    return {
        "AAPL": pd.DataFrame(
            {"High": [101.0, 111.0, 131.0], "Low": [99.0, 109.0, 129.0]}, index=index
        )
    }


# ------------------------------------------------------------------------ fees


def test_fees_report_commission_and_spread_apart(client, book, monkeypatch):
    """Two different kinds of cost, never added up into one figure."""
    book(trades())
    patch_loaders(monkeypatch, "trade_bars", lambda db, mtime: bars())

    body = client.get("/v1/portfolio/fees", params={"account": EMAIL}, headers=AUTH)
    assert body.status_code == 200
    payload = body.json()
    assert payload["spread_measured"] is True
    assert payload["explicit"] == pytest.approx(4.5)  # 2.00 + 1.00 + 1.50
    assert payload["spread"] == pytest.approx(0.0)  # every fill at the mid
    broker = payload["brokers"][0]
    assert broker["broker"] == "revolut"
    assert broker["trades"] == 3
    assert broker["measured"] == 3 and broker["skipped"] == 0


def test_one_year_of_fees_is_measured_past_a_later_split(client, book, monkeypatch):
    """`?year=` keeps that year's fills, on the scale a later split left the
    bars on: a 2023 fill at 300 against a 2023 bar the 2024 split shows at 30."""
    import pandas as pd

    book(
        [
            Transaction("2023-05-02", "NVDA", "buy", 10, 300.0, "EUR", 2.0,
                        note="degiro"),
            Transaction("2024-06-10", "NVDA", "split", 10, 0.0, "EUR", 0.0),
        ]
    )
    day = pd.DataFrame(
        {"High": [31.0], "Low": [29.0]}, index=pd.to_datetime(["2023-05-02"])
    )
    patch_loaders(monkeypatch, "trade_bars", lambda db, mtime: {"NVDA": day})

    payload = client.get(
        "/v1/portfolio/fees", params={"account": EMAIL, "year": 2023}, headers=AUTH
    ).json()
    broker = payload["brokers"][0]
    assert (broker["measured"], broker["skipped"]) == (1, 0)
    assert payload["spread"] == pytest.approx(0.0)
    assert payload["explicit"] == pytest.approx(2.0)


def test_a_spread_that_beat_the_mid_never_lowers_the_cost(client, book, monkeypatch):
    """Fills better than the day's mid are reported, not netted off commission."""
    from stocks.portfolio import fees

    book(trades())
    patch_loaders(monkeypatch, "trade_bars", lambda db, mtime: bars())
    beat = fees.SpreadStats(
        "revolut", measured=3, measured_volume=1000.0, spread=-99.66
    )
    monkeypatch.setattr(
        fees, "spread_by_broker", lambda txs, bars, base, year: {"revolut": beat}
    )

    payload = client.get(
        "/v1/portfolio/fees", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["spread"] == pytest.approx(-99.66)  # still reported, signed
    assert payload["cost"] == pytest.approx(4.5)  # commission is the floor
    broker = payload["brokers"][0]
    assert broker["spread"] == pytest.approx(-99.66)
    assert broker["total"] == pytest.approx(4.5)
    assert payload["cost_pct"] >= payload["explicit"] / payload["volume"]


def test_an_unreachable_yahoo_leaves_the_spread_null_not_zero(
    client, book, monkeypatch
):
    """A spread nobody could measure is not a spread of zero.

    Zero would read as "this book traded at the midpoint", which is a claim
    about execution quality that no data was gathered to support.
    """
    book(trades())

    def throttled(db, mtime):
        raise YFRateLimitError

    patch_loaders(monkeypatch, "trade_bars", throttled)

    payload = client.get(
        "/v1/portfolio/fees", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["spread_measured"] is False
    assert payload["spread"] is None
    assert payload["brokers"][0]["spread"] is None
    assert payload["brokers"][0]["total"] is None
    # The half the ledger knows on its own survives the failed fetch.
    assert payload["explicit"] == pytest.approx(4.5)


def test_any_spread_failure_degrades_to_the_ledger_half(client, book, monkeypatch):
    """Not just a throttle: whatever breaks the estimate (a malformed frame, an
    FX gap) leaves the commissions standing rather than 500-ing the whole
    tab."""
    book(trades())

    def broken(db, mtime):
        raise KeyError("High")

    patch_loaders(monkeypatch, "trade_bars", broken)
    body = client.get("/v1/portfolio/fees", params={"account": EMAIL}, headers=AUTH)
    assert body.status_code == 200
    payload = body.json()
    assert payload["spread_measured"] is False and payload["spread"] is None
    assert payload["explicit"] == pytest.approx(4.5)


def test_a_book_that_never_traded_reports_no_brokers(client, book, monkeypatch):
    book([Transaction("2024-01-02", "AAPL", "dividend", 0, 12.0, "EUR", 1.8)])
    patch_loaders(monkeypatch, "trade_bars", lambda db, mtime: {})
    payload = client.get(
        "/v1/portfolio/fees", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["brokers"] == []
    assert payload["cost_pct"] is None


# ------------------------------------------------------------------- dividends


def test_an_estimate_never_adds_into_what_the_ledger_booked(
    client, book, monkeypatch
):
    """The receipt and the entitlement ride side by side, in separate fields."""
    from stocks.portfolio.dividends import EstimatedYear

    book(
        [
            Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 1.0),
            Transaction("2024-06-01", "AAPL", "dividend", 0, 20.0, "EUR", 3.0),
        ]
    )
    patch_loaders(
        monkeypatch, "dividend_estimates",
        lambda db, mtime, base: (
            {2024: EstimatedYear(year=2024, gross=26.0)},
            [],
            {},
            {2024: 6.0},
        ),
    )

    payload = client.get(
        "/v1/portfolio/dividends", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["booked_total"] == pytest.approx(20.0)
    assert payload["estimated_total"] == pytest.approx(26.0)
    year = payload["years"][0]
    assert year["gross"] == pytest.approx(20.0)
    assert year["withheld"] == pytest.approx(3.0)
    assert year["estimated_gross"] == pytest.approx(26.0)
    assert year["unrecorded"] == pytest.approx(6.0)


def test_a_year_the_ledger_missed_still_gets_a_row(client, book, monkeypatch):
    """An import that carried no dividend row must not read as a year with none.

    The shares were paid whether or not the statement said so; leaving the year
    out entirely is how a broker whose dividends never import stays invisible.
    """
    from stocks.portfolio.dividends import EstimatedYear

    book([Transaction("2023-01-02", "AAPL", "buy", 10, 100.0, "EUR", 1.0)])
    patch_loaders(
        monkeypatch, "dividend_estimates",
        lambda db, mtime, base: (
            {2023: EstimatedYear(year=2023, gross=9.0)},
            [],
            {},
            {2023: 9.0},
        ),
    )

    payload = client.get(
        "/v1/portfolio/dividends", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert [row["year"] for row in payload["years"]] == [2023]
    row = payload["years"][0]
    assert row["gross"] == 0.0  # nothing was booked…
    assert row["estimated_gross"] == pytest.approx(9.0)  # …and something was owed


def test_a_throttled_estimate_is_null_rather_than_nothing_owed(
    client, book, monkeypatch
):
    def throttled(db, mtime, base):
        raise YFRateLimitError

    book(
        [
            Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 1.0),
            Transaction("2024-06-01", "AAPL", "dividend", 0, 20.0, "EUR", 0.0),
        ]
    )
    patch_loaders(monkeypatch, "dividend_estimates", throttled)

    payload = client.get(
        "/v1/portfolio/dividends", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["estimates_available"] is False
    assert payload["estimated_total"] is None
    assert payload["forward_annual"] is None
    assert payload["years"][0]["estimated_gross"] is None
    assert payload["booked_total"] == pytest.approx(20.0)  # the receipt stands


def test_unbooked_dividends_are_listed_newest_first_and_marked_by_shape(
    client, book, monkeypatch
):
    """What the strip slots beside the ledger: estimates, in their own route."""
    from stocks.portfolio.dividends import EstimatedPayment

    book([Transaction("2026-01-02", "KO", "buy", 100, 60.0, "USD", 1.0)])
    patch_loaders(
        monkeypatch, "unbooked_dividends",
        lambda db, mtime, base: [
            (EstimatedPayment("KO", "2026-09-12", 0.53, 100.0, "USD"), 45.0),
            (EstimatedPayment("KO", "2026-06-13", 0.53, 100.0, "USD"), None),
        ],
    )

    payload = client.get(
        "/v1/portfolio/dividends/unbooked",
        params={"account": EMAIL, "limit": 1},
        headers=AUTH,
    ).json()
    assert payload["available"] is True
    assert payload["total"] == 2
    (row,) = payload["payments"]
    assert row["ex_date"] == "2026-09-12"
    assert row["gross"] == pytest.approx(53.0)
    assert row["amount"] == pytest.approx(45.0)


def test_a_throttled_unbooked_pass_is_unavailable_rather_than_empty(
    client, book, monkeypatch
):
    def throttled(db, mtime, base):
        raise YFRateLimitError

    book([Transaction("2026-01-02", "KO", "buy", 100, 60.0, "USD", 1.0)])
    patch_loaders(monkeypatch, "unbooked_dividends", throttled)

    payload = client.get(
        "/v1/portfolio/dividends/unbooked", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["available"] is False
    assert payload["payments"] == []


# ------------------------------------------------------------------------- tax


def test_tax_follows_the_account_and_not_the_query_string(client, book):
    """`?base=` reports money; it does not move anyone's tax residence.

    The ledger is replayed *at* the jurisdiction's currency, so letting a query
    parameter change it would hand back a basis computed under the wrong rules.
    """
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 10, 10.0, "GBP", 0.0),
            Transaction("2024-05-02", "AAPL", "sell", 10, 15.0, "GBP", 0.0),
        ],
        prefs={"currency": "EUR", "tax_residence": "UK"},
    )

    payload = client.get(
        "/v1/portfolio/tax",
        params={"account": EMAIL, "base": "USD"},
        headers=AUTH,
    ).json()
    assert payload["jurisdiction"] == "UK"
    assert payload["resolved"] == "chosen"
    assert payload["currency"] == "GBP"
    assert payload["matching"] == "s104"  # pooled, not the FIFO the rest reports
    # The UK tax year opens on 6 April: a 2 May 2024 disposal is 2024/25.
    assert [p["period"] for p in payload["years"]] == ["2024"]
    assert payload["years"][0]["realized_gain"] == pytest.approx(50.0)
    assert payload["sales"][0]["matched"] in {"s104", "pool", "average"}


def test_an_account_that_named_no_country_is_told_the_rules_are_borrowed(
    client, book
):
    """Spain is the fallback, and a caller has to be able to see that it is one."""
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 10, 10.0, "EUR", 0.0),
            Transaction("2024-05-02", "AAPL", "sell", 10, 15.0, "EUR", 0.0),
        ],
        prefs={"currency": "EUR"},
    )
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["jurisdiction"] == "ES"
    assert payload["resolved"] == "unknown"
    assert payload["currency"] == "EUR"


def test_several_years_come_with_their_total_and_one_year_does_not(client, book):
    """The aggregate the page offers and the API could not serve.

    Summed year by year, never replayed as one long period: brackets restart
    and allowances reset, so a decade run up a single scale would invent a tax
    nobody owes. A book with one tax year gets no aggregate at all — it would
    repeat the view beside it.
    """
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 20, 10.0, "EUR", 0.0),
            Transaction("2023-06-15", "AAPL", "sell", 5, 15.0, "EUR", 0.0),
            Transaction("2024-06-15", "AAPL", "sell", 5, 20.0, "EUR", 0.0),
        ],
        prefs={"currency": "EUR", "tax_residence": "ES"},
    )
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert [p["period"] for p in payload["years"]] == ["2023", "2024"]
    total = payload["all_years"]
    assert total["years"] == [2023, 2024]
    # 5 × (15 − 10) in 2023, 5 × (20 − 10) in 2024.
    assert total["realized_gain"] == pytest.approx(75.0)
    assert total["sales"] == 2
    assert [k["name"] for k in total["kpis"]] == [
        k["name"] for k in payload["years"][0]["kpis"]
    ]


@pytest.mark.parametrize("residence, realized", [("ES", 0.0), ("DE", 500.0)])
def test_a_marked_fund_switch_waits_only_where_the_law_defers_it(
    client, book, residence, realized
):
    """Art. 94 LIRPF: a traspaso between funds books no gain in Spain. The very
    same two rows are a sale and a buy anywhere else."""
    book(
        [
            Transaction("2020-01-02", "0PCOBAS.F", "buy", 100, 10.0, "EUR", 0.0),
            Transaction("2024-03-01", "0PCOBAS.F", "sell", 100, 15.0, "EUR", 0.0,
                        note="myinvestor #traspaso:1"),
            Transaction("2024-03-05", "0PMAGAL.F", "buy", 50, 30.0, "EUR", 0.0,
                        note="myinvestor #traspaso:1"),
        ],
        prefs={"currency": "EUR", "tax_residence": residence},
    )
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["jurisdiction"] == residence
    booked = sum(y["realized_gain"] for y in payload["years"])
    assert booked == pytest.approx(realized)


def test_one_tax_year_is_already_all_of_them(client, book):
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 20, 10.0, "EUR", 0.0),
            Transaction("2024-06-15", "AAPL", "sell", 5, 20.0, "EUR", 0.0),
        ],
        prefs={"currency": "EUR", "tax_residence": "ES"},
    )
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["all_years"] is None


def test_spanish_dividends_join_the_savings_base(client, book):
    """Base del ahorro: dividends are taxed with the gains, year and month."""
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 20, 10.0, "EUR", 0.0),
            Transaction("2024-03-15", "AAPL", "sell", 5, 20.0, "EUR", 0.0),
            Transaction("2024-05-10", "AAPL", "dividend", 0, 30.0, "EUR", 4.5),
            Transaction("2025-05-10", "AAPL", "dividend", 0, 40.0, "EUR", 6.0),
        ],
        prefs={"currency": "EUR", "tax_residence": "ES"},
    )
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    # A year that only collected dividends is a taxable year too.
    assert [p["period"] for p in payload["years"]] == ["2024", "2025"]
    first, second = payload["years"]
    assert first["dividends"] == pytest.approx(30.0)
    assert first["net_taxable"] == pytest.approx(80.0)  # 5 × (20 − 10) + 30
    assert second["net_taxable"] == pytest.approx(40.0)
    may = next(m for m in payload["months"] if m["period"] == "2024-05")
    assert may["dividends"] == pytest.approx(30.0)
    assert payload["all_years"]["dividends"] == pytest.approx(70.0)


def test_months_cover_the_quiet_ones_between_two_sales(client, book):
    """A client charting the monthly view should not have to invent the gaps."""
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 20, 10.0, "EUR", 0.0),
            Transaction("2024-01-15", "AAPL", "sell", 5, 15.0, "EUR", 0.0),
            Transaction("2024-04-15", "AAPL", "sell", 5, 16.0, "EUR", 0.0),
        ],
        prefs={"currency": "EUR", "tax_residence": "ES"},
    )
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert [p["period"] for p in payload["months"]] == [
        "2024-01",
        "2024-02",
        "2024-03",
        "2024-04",
    ]


def test_a_book_with_no_sale_owes_nothing_and_says_so_without_periods(client, book):
    book([Transaction("2024-01-02", "AAPL", "buy", 10, 10.0, "EUR", 0.0)])
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["years"] == [] and payload["months"] == []
    assert payload["sales"] == []


# ------------------------------------------------------------------------ risk


@dataclass
class _Report:
    """Enough of a PortfolioReport for the route; the real one needs a fetch."""

    weights: dict[str, float]
    meta: dict[str, dict]
    returns: pd.DataFrame
    port_returns: pd.Series
    prices: dict[str, float] = field(default_factory=dict)
    bench_returns: dict[str, pd.Series] = field(default_factory=dict)
    volatility: float = 0.2
    max_drawdown: float = -0.1

    def beta_vs(self, benchmark: str) -> float:
        return 1.25

    def allocation(self, key: str) -> pd.Series:
        from stocks.analysis.portfolio import allocation

        return allocation(self.weights, self.meta, key)


def report() -> _Report:
    index = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    returns = pd.DataFrame(
        {"AAPL": [0.01, -0.02, 0.03], "MSFT": [0.02, -0.01, 0.01]}, index=index
    )
    return _Report(
        weights={"AAPL": 0.75, "MSFT": 0.25},
        meta={
            "AAPL": {"sector": "Technology", "country": "United States",
                     "currency": "USD"},
            "MSFT": {"sector": "Technology", "country": "United States",
                     "currency": "USD"},
        },
        returns=returns,
        port_returns=returns.mean(axis=1),
        bench_returns={"^GSPC": returns["AAPL"]},
    )


def test_risk_draws_the_book_the_basket_and_the_benchmarks_on_one_axis(
    client, book, monkeypatch
):
    """What the account's money became, and what the same money would have
    become in today's basket and in the index — every line over the one
    amount the book had in, so they share a zero and a denominator.
    """
    book(trades())
    index = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    hist = pd.DataFrame({"value": [1010.0, 1020.1, 1030.301]}, index=index)
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    patch_loaders(monkeypatch, "custody", lambda db, mtime: {})
    patch_loaders(
        monkeypatch, "history",
        lambda db, mtime, base="EUR": (hist, pd.Series(dtype=float), ["ORGN"]),
    )

    curves = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()["curves"]
    assert curves["dates"] == ["2024-01-02", "2024-01-03", "2024-01-04"]
    # Opens at the book's own value; the next buy lands after the window.
    assert curves["invested"] == pytest.approx([1010.0] * 3)
    assert curves["portfolio"] == pytest.approx([0.0, 0.01, 0.0201])
    # The basket is the weighted mean of the two names, compounded from day 1.
    assert curves["basket"] == pytest.approx([0.0, -0.015, -0.015 + 0.985 * 0.02])
    assert set(curves["benchmarks"]) == {"^GSPC"}
    assert curves["benchmarks"]["^GSPC"] == pytest.approx([0.0, -0.02, 0.98 * 1.03 - 1])
    # The names the book could not price ride with the line that hides them.
    assert client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()["missing"] == ["ORGN"]


def test_a_window_with_no_returns_has_no_curves(client, book, monkeypatch):
    """Null, not three empty arrays: a chart with nothing to draw should not be
    drawn, and the client can only know that if the field says so."""
    book(trades())
    empty = report()
    empty.returns = pd.DataFrame()
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: empty
    )
    patch_loaders(monkeypatch, "custody", lambda db, mtime: {})
    patch_loaders(
        monkeypatch, "history",
        lambda db, mtime, base="EUR": (pd.DataFrame(), pd.Series(dtype=float), []),
    )
    payload = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["curves"] is None


def test_risk_reports_the_shape_of_the_basket(client, book, monkeypatch):
    book(trades())
    # 3-day fixture
    monkeypatch.setattr("stocks.analysis.portfolio.stats.MIN_CORR_DAYS", 1)
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    patch_loaders(monkeypatch, "custody", lambda db, mtime: {})

    payload = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()
    # Since inception by default, as the page opens on it.
    assert payload["period"] == "inception"
    assert payload["top5_weight"] == pytest.approx(1.0)
    # 1 / (0.75^2 + 0.25^2) — a two-name book that behaves like 1.6 equal ones.
    assert payload["effective_names"] == pytest.approx(1.6)
    assert payload["betas"] == {"^GSPC": pytest.approx(1.25)}
    # Three days of returns cannot carry a VaR: null, as every other figure
    # that has nothing to measure.
    assert payload["var_95"] is None
    assert payload["allocation"]["sector"] == [
        {
            "label": "Technology",
            "weight": pytest.approx(1.0),
            # Nothing priced (the autouse table is empty): no euros to show.
            "value": None,
            "cost": None,
            "holdings": [],
        }
    ]
    assert payload["correlation"]["AAPL"]["AAPL"] == pytest.approx(1.0)
    # Each name's own risk, for the grid's hover: the benchmark here is AAPL
    # itself, so AAPL's beta is exactly one; the shares split the variance.
    aapl = payload["names"]["AAPL"]
    assert aapl["betas"] == {"^GSPC": pytest.approx(1.0)}
    assert aapl["volatility"] > 0
    shares = [one["risk_share"] for one in payload["names"].values()]
    assert sum(shares) == pytest.approx(1.0)


def test_each_slice_says_what_it_is_worth_and_what_it_cost(
    client, book, monkeypatch
):
    """The hover box's figures: a slice's value against its own cost, off the
    same priced rows, with the holdings it is made of. An unpriced name stays
    out of both sums rather than leaving its whole basis against no value."""
    from stocks.portfolio.custody import Custody

    book(trades())
    basket = report()
    basket.weights = {"AAPL": 0.5, "MSFT": 0.25, "SPY": 0.25}
    basket.meta = {
        **basket.meta,
        "SPY": {"sector_weights": {"Technology": 0.4, "Energy": 0.6},
                "country": "United States", "currency": "USD"},
    }
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: basket
    )
    table = pd.DataFrame(
        {
            "cost": [1_000.0, 800.0, 500.0, 300.0],
            "value": [2_000.0, 1_000.0, 1_000.0, float("nan")],
        },
        index=pd.Index(["AAPL", "MSFT", "SPY", "ORGN"], name="ticker"),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    patch_loaders(
        monkeypatch, "custody",
        lambda db, mtime: {
            "AAPL": {
                "revolut": Custody("AAPL", "revolut", quantity=5.0),
                "clicktrade": Custody("AAPL", "clicktrade", quantity=5.0),
            },
            "MSFT": {"revolut": Custody("MSFT", "revolut", quantity=5.0)},
        },
    )

    alloc = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()["allocation"]
    tech, energy = alloc["sector"]
    assert tech["label"] == "Technology"
    # AAPL and MSFT whole, plus the fund's 40% look-through on both sides.
    assert tech["value"] == pytest.approx(2_000 + 1_000 + 400)
    assert tech["cost"] == pytest.approx(1_000 + 800 + 200)
    assert [h["ticker"] for h in tech["holdings"]] == ["AAPL", "MSFT", "SPY"]
    assert tech["holdings"][2] == {
        "ticker": "SPY", "value": pytest.approx(400.0), "cost": pytest.approx(200.0)
    }
    assert energy["value"] == pytest.approx(600.0)
    assert energy["cost"] == pytest.approx(300.0)

    brokers = {row["label"]: row for row in alloc["broker"]}
    # AAPL halves by shares; SPY has no custody row and lands in unknown.
    assert brokers["revolut"]["value"] == pytest.approx(1_000 + 1_000)
    assert brokers["clicktrade"]["cost"] == pytest.approx(500.0)
    assert brokers["unknown"]["holdings"] == [
        {"ticker": "SPY", "value": pytest.approx(1_000.0),
         "cost": pytest.approx(500.0)}
    ]


def test_a_single_broker_book_gets_no_broker_split(client, book, monkeypatch):
    """One broker is a 100% slice, which says nothing and costs a whole donut."""
    from stocks.portfolio.custody import Custody

    book(trades())
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    patch_loaders(
        monkeypatch, "custody",
        lambda db, mtime: {
            "AAPL": {"revolut": Custody("AAPL", "revolut", quantity=10.0)},
            "MSFT": {"revolut": Custody("MSFT", "revolut", quantity=5.0)},
        },
    )
    payload = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert "broker" not in payload["allocation"]


def test_a_multi_broker_book_gets_the_split_it_earns(client, book, monkeypatch):
    """Two custodians is the case the donut exists for: one name, two homes."""
    from stocks.portfolio.custody import Custody

    book(trades())
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    patch_loaders(
        monkeypatch, "custody",
        lambda db, mtime: {
            "AAPL": {
                "revolut": Custody("AAPL", "revolut", quantity=5.0),
                "clicktrade": Custody("AAPL", "clicktrade", quantity=5.0),
            },
            "MSFT": {"revolut": Custody("MSFT", "revolut", quantity=5.0)},
        },
    )
    payload = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()
    split = {row["label"]: row["weight"] for row in payload["allocation"]["broker"]}
    # AAPL's 0.75 halves between the two; MSFT's 0.25 is Revolut's alone.
    assert split["revolut"] == pytest.approx(0.625)
    assert split["clicktrade"] == pytest.approx(0.375)


def test_the_broker_donut_reads_the_priced_values_the_other_donuts_do(
    client, book, monkeypatch
):
    """A backtest's last-close weights are not the tiles' euros: the broker
    split is weighed on the same priced rows as its own slice values."""
    from stocks.portfolio.custody import Custody

    book(trades())
    basket = report()
    basket.weights = {"AAPL": 0.8, "MSFT": 0.1, "SPY": 0.1}  # deliberately off
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: basket
    )
    table = pd.DataFrame(
        {"cost": [1_000.0, 800.0], "value": [2_000.0, 1_000.0]},
        index=pd.Index(["AAPL", "MSFT"], name="ticker"),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    patch_loaders(
        monkeypatch, "custody",
        lambda db, mtime: {
            "AAPL": {
                "revolut": Custody("AAPL", "revolut", quantity=5.0),
                "clicktrade": Custody("AAPL", "clicktrade", quantity=5.0),
            },
            "MSFT": {"revolut": Custody("MSFT", "revolut", quantity=5.0)},
        },
    )
    alloc = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()["allocation"]
    rows = {row["label"]: row for row in alloc["broker"]}
    assert rows["revolut"]["weight"] == pytest.approx(2_000 / 3_000)
    assert rows["clicktrade"]["weight"] == pytest.approx(1_000 / 3_000)
    for row in rows.values():
        assert row["weight"] == pytest.approx(row["value"] / 3_000)


def test_a_window_nobody_defined_is_refused_rather_than_guessed_at(
    client, book, monkeypatch
):
    """yfinance takes any string and answers an unknown one with an empty frame,
    which would cross the wire as a book with no risk at all."""
    book(trades())
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    response = client.get(
        "/v1/portfolio/risk",
        params={"account": EMAIL, "period": "3w"},
        headers=AUTH,
    )
    assert response.status_code == 422


def test_an_empty_book_has_no_risk_figures_rather_than_zeroed_ones(
    client, book, monkeypatch
):
    book([Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 1.0)])
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: None
    )
    payload = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["volatility"] is None
    assert payload["effective_names"] is None
    assert payload["weights"] == {}


# ------------------------------------------------------------ the tabs' details


def test_tax_years_carry_their_label_and_their_notes(client, book):
    """The UK writes a tax year as "2024/25", and a deferred loss is a sentence
    under the figures — both travel with the year."""
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 10, 10.0, "GBP", 0.0),
            Transaction("2024-05-02", "AAPL", "sell", 10, 15.0, "GBP", 0.0),
        ],
        prefs={"currency": "GBP", "tax_residence": "UK"},
    )
    year = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()["years"][0]
    assert year["year_label"] == "2024/25"
    assert all(set(n) == {"key", "kwargs", "amounts"} for n in year["notes"])


def test_a_loss_bought_back_inside_two_months_comes_with_its_note(client, book):
    book(
        [
            Transaction("2024-01-02", "AAPL", "buy", 10, 20.0, "EUR", 0.0),
            Transaction("2024-03-01", "AAPL", "sell", 10, 10.0, "EUR", 0.0),
            Transaction("2024-03-15", "AAPL", "buy", 10, 11.0, "EUR", 0.0),
        ],
        prefs={"currency": "EUR", "tax_residence": "ES"},
    )
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    notes = payload["years"][0]["notes"]
    assert notes[0]["key"] == "deferred_note"
    assert notes[0]["amounts"] == {"deferred": 100} and notes[0]["kwargs"] == {}
    # A month is a breakdown, not a year: no notes of its own.
    assert all(m["notes"] == [] and m["year_label"] == "" for m in payload["months"])
    # Spain taxes both holding periods alike, so no term on a sale.
    assert payload["sales"][0]["term"] is None


def test_a_jurisdiction_that_splits_the_holding_period_marks_each_sale(client, book):
    book(
        [
            Transaction("2022-01-03", "AAPL", "buy", 10, 10.0, "USD", 0.0),
            Transaction("2024-01-02", "AAPL", "buy", 10, 10.0, "USD", 0.0),
            Transaction("2024-06-03", "AAPL", "sell", 20, 12.0, "USD", 0.0),
        ],
        prefs={"currency": "USD", "tax_residence": "US"},
    )
    sales = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()["sales"]
    assert sorted(s["term"] for s in sales) == ["long", "short"]


def test_foreign_asset_lines_price_the_open_book_cost_where_unpriced(
    client, book, monkeypatch
):
    """Modelo 720 against today's book: a name with no price counts at cost,
    because a threshold measured on half the holdings is the wrong answer."""
    book(trades(), prefs={"currency": "EUR", "tax_residence": "ES"})
    table = pd.DataFrame(
        {"cost": [30_000.0, 25_000.0], "value": [40_000.0, float("nan")]},
        index=pd.Index(["AAPL", "MSFT"], name="ticker"),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    flags = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()["flags"]
    assert flags == [
        {
            "name": "modelo_720",
            "reportable": True,
            "total_value": pytest.approx(65_000.0),
            "threshold": pytest.approx(50_000.0),
        }
    ]


def test_a_rate_that_failed_leaves_no_foreign_asset_line(client, book, monkeypatch):
    book(trades(), prefs={"currency": "USD", "tax_residence": "ES"})
    table = pd.DataFrame(
        {"cost": [1.0], "value": [2.0]}, index=pd.Index(["AAPL"], name="ticker")
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    patch_loaders(monkeypatch, "spot_rates", lambda ccys, base="EUR": {})
    payload = client.get(
        "/v1/portfolio/tax", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["flags"] == []


def _history(start: str, days: int):
    index = pd.date_range(start, periods=days, freq="D")
    hist = pd.DataFrame(
        {"injected": 1000.0, "value": 1000.0, "pnl_pct": 0.0}, index=index
    )
    twr = pd.Series(0.001, index=index)
    return hist, twr


def test_performance_is_retaken_from_the_window_start(client, book, monkeypatch):
    """The "real performance" tiles follow the window selector — a one-year
    TWR compounds a year of days, not the book's whole life."""
    book(trades())
    today = pd.Timestamp.today().normalize()
    hist, twr = _history(str((today - pd.Timedelta(days=799)).date()), 800)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (hist, twr, [])
    )
    whole = client.get(
        "/v1/portfolio/performance", params={"account": EMAIL}, headers=AUTH
    ).json()
    year = client.get(
        "/v1/portfolio/performance",
        params={"account": EMAIL, "window": "1y"},
        headers=AUTH,
    ).json()
    assert whole["window"] == "inception" and year["window"] == "1y"
    assert whole["twr_cumulative"] == pytest.approx(1.001**800 - 1)
    # 365 days of returns from the start day's close, not 366: the start
    # day's own return belongs to the day before, as on the Today chart.
    assert year["twr_cumulative"] == pytest.approx(1.001**365 - 1)
    assert year["start"] > whole["start"]
    # Where the book stands is not a return over anything: same either way.
    assert year["value"] == whole["value"]


def test_a_performance_window_nobody_defined_is_refused(client, book):
    book(trades())
    response = client.get(
        "/v1/portfolio/performance",
        params={"account": EMAIL, "window": "3w"},
        headers=AUTH,
    )
    assert response.status_code == 422


def test_risk_since_inception_starts_at_the_first_trade(client, book, monkeypatch):
    """Returns before the book existed are clipped off the basket, the
    benchmarks and the correlation input alike — and the cached report the
    other windows share is not the one that gets shortened."""
    book(
        [Transaction("2024-01-03", "AAPL", "buy", 10, 100.0, "EUR", 0.0)]
    )
    full = report()
    asked: list[str] = []

    def basket(db, mtime, base, period):
        asked.append(period)
        return full

    patch_loaders(monkeypatch, "basket_report", basket)
    patch_loaders(monkeypatch, "custody", lambda db, mtime: {})
    patch_loaders(
        monkeypatch, "history",
        lambda db, mtime, base="EUR": (pd.DataFrame(), pd.Series(dtype=float), []),
    )
    payload = client.get(
        "/v1/portfolio/risk", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["curves"]["dates"] == ["2024-01-03", "2024-01-04"]
    # Fetched over the shortest named window that reaches back that far.
    assert asked and asked[0] in {"2y", "5y", "max"}
    assert len(full.returns) == 3  # the shared report is untouched


def _indices(client, book, monkeypatch, txs, values, index_returns):
    """/portfolio/indices over a hand-made book: `values` is the book's worth on
    2024-01-02..04 (price flat at 100, so only deposits move it) and
    `index_returns` the one index's daily return on the days after the first."""
    book(txs)
    days = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    hist = pd.DataFrame({"value": values}, index=days)
    twr = pd.Series([0.0, 0.0, 0.0], index=days)
    rep = report()
    rep.returns = pd.DataFrame({"AAPL": [0.0, 0.0, 0.0]}, index=days)
    rep.bench_returns = {"^GSPC": pd.Series([0.0, *index_returns], index=days)}
    patch_loaders(monkeypatch, "basket_report_since", lambda db, mtime, base: rep)
    patch_loaders(
        monkeypatch, "history",
        lambda db, mtime, base="EUR": (hist, twr, []),
    )
    return client.get(
        "/v1/portfolio/indices", params={"account": EMAIL}, headers=AUTH
    ).json()


def _buy(day: str) -> Transaction:
    return Transaction(day, "AAPL", "buy", 10, 100.0, "EUR", 0.0)


def test_indices_a_flat_index_gains_nothing(client, book, monkeypatch):
    body = _indices(
        client, book, monkeypatch, [_buy("2024-01-02")], [1000.0] * 3, [0.0, 0.0]
    )
    inception = body["windows"][0]
    assert inception["window"] == "inception"
    assert inception["start"] == "2024-01-02" and inception["end"] == "2024-01-04"
    # Two days is not a year: the figures are what the window made, not a pace.
    assert inception["annual"] is False
    idx = inception["indices"][0]
    assert idx["bench"] == "^GSPC"
    assert idx["gain"] == pytest.approx(0.0)
    assert idx["irr"] == pytest.approx(0.0, abs=1e-9)
    assert idx["twr"] == pytest.approx(0.0)
    # Only the book's whole life is on offer: the 1y and 6m windows end in 2024
    # but count back from today.
    assert [w["window"] for w in body["windows"]] == ["inception"]


def test_indices_one_deposit_that_doubles(client, book, monkeypatch):
    """1000 in, the index doubles: the same money is worth 2000 — gain 1000,
    and with one deposit the money-weighted and time-weighted return agree."""
    body = _indices(
        client, book, monkeypatch, [_buy("2024-01-02")], [1000.0] * 3, [0.0, 1.0]
    )
    idx = body["windows"][0]["indices"][0]
    assert idx["gain"] == pytest.approx(1000.0)
    assert idx["irr"] == pytest.approx(1.0, abs=1e-6)
    assert idx["twr"] == pytest.approx(1.0)
    book_row = body["windows"][0]["book"]
    assert book_row["gain"] == pytest.approx(0.0)
    assert book_row["twr"] == pytest.approx(0.0)


def test_indices_a_second_deposit_splits_irr_from_twr(client, book, monkeypatch):
    """1000 on day one, 1000 more on day two, the index +50 % on day three.
    The shadow holds 1000, then 2000, then 3000: gain 3000 - 2000 = 1000 and
    TWR 50 %. The IRR prices the second 1000 as having sat there for half the
    window: 3x^2 - x - 1 = 0 with x = (1+r)^-0.5, so 1 + r = 36/(1+sqrt 13)^2
    and r = 69.7 %, not 50 %."""
    body = _indices(
        client,
        book,
        monkeypatch,
        [_buy("2024-01-02"), _buy("2024-01-03")],
        [1000.0, 2000.0, 2000.0],
        [0.0, 0.5],
    )
    idx = body["windows"][0]["indices"][0]
    assert idx["gain"] == pytest.approx(1000.0)
    assert idx["twr"] == pytest.approx(0.5)
    assert idx["irr"] == pytest.approx(36 / (1 + 13**0.5) ** 2 - 1, abs=1e-6)
    assert idx["irr"] != pytest.approx(idx["twr"], abs=0.1)


def test_indices_the_book_row_is_the_books_own_twr(client, book, monkeypatch):
    """The "you" row takes the TWR the performance card does, not a rebuild."""
    book([_buy("2024-01-02")])
    days = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    hist = pd.DataFrame({"value": [1000.0, 1100.0, 1210.0]}, index=days)
    twr = pd.Series([0.0, 0.1, 0.1], index=days)
    rep = report()
    rep.returns = pd.DataFrame({"AAPL": [0.0, 0.1, 0.1]}, index=days)
    rep.bench_returns = {"^GSPC": pd.Series([0.0, 0.0, 0.0], index=days)}
    patch_loaders(monkeypatch, "basket_report_since", lambda db, mtime, base: rep)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (hist, twr, [])
    )
    body = client.get(
        "/v1/portfolio/indices", params={"account": EMAIL}, headers=AUTH
    ).json()
    row = body["windows"][0]["book"]
    assert row["twr"] == pytest.approx(1.1 * 1.1 - 1)
    assert row["gain"] == pytest.approx(210.0)
    assert row["irr"] == pytest.approx(0.21, abs=1e-6)


def test_indices_without_an_index_in_the_readers_currency_has_none(
    client, book, monkeypatch
):
    """A dollar index the book's currency cannot be converted to is absent."""
    book([_buy("2024-01-02")])
    rep = report()
    rep.bench_returns = {}
    patch_loaders(monkeypatch, "basket_report_since", lambda db, mtime, base: rep)
    patch_loaders(
        monkeypatch, "history",
        lambda db, mtime, base="EUR": (
            pd.DataFrame({"value": [1000.0]}, index=pd.to_datetime(["2024-01-02"])),
            pd.Series(dtype=float),
            [],
        ),
    )
    response = client.get(
        "/v1/portfolio/indices", params={"account": EMAIL}, headers=AUTH
    )
    assert response.status_code == 200
    assert response.json()["windows"] == []


def test_indices_of_an_empty_book(client, book, monkeypatch):
    book([])
    patch_loaders(monkeypatch, "basket_report_since", lambda db, mtime, base: None)
    patch_loaders(
        monkeypatch, "history",
        lambda db, mtime, base="EUR": (pd.DataFrame(), pd.Series(dtype=float), []),
    )
    response = client.get(
        "/v1/portfolio/indices", params={"account": EMAIL}, headers=AUTH
    )
    assert response.status_code == 200
    assert response.json()["windows"] == []


def test_a_dollar_index_with_no_rate_is_dropped_not_passed_through(monkeypatch):
    """`rebase_report`: no USD rate into a euro reader leaves no index — never
    the dollar series labelled as euros."""
    from types import SimpleNamespace

    from stocks.analysis import portfolio

    days = pd.to_datetime(["2024-01-02", "2024-01-03"])
    values = pd.DataFrame({"AAPL": [100.0, 110.0]}, index=days)
    monkeypatch.setattr(
        portfolio, "position_value_frames", lambda *a, **k: (values, values)
    )
    monkeypatch.setattr(portfolio, "fx_frame", lambda *a, **k: {})
    monkeypatch.setattr(
        portfolio, "market_value_weights_base", lambda *a, **k: {"AAPL": 1.0}
    )
    rep = SimpleNamespace(
        closes={},
        returns=pd.DataFrame(),
        bench_returns={"^GSPC": pd.Series([0.0, 0.01], index=days)},
        prices={},
        meta={},
        weights={},
        port_returns=pd.Series(dtype=float),
    )
    out = portfolio.rebase_report(rep, [], base="EUR")  # ty: ignore[invalid-argument-type]
    assert out.bench_returns == {}
    # A dollar reader needs no conversion and keeps it.
    rep.bench_returns = {"^GSPC": pd.Series([0.0, 0.01], index=days)}
    kept = portfolio.rebase_report(rep, [], base="USD")  # ty: ignore[invalid-argument-type]
    assert set(kept.bench_returns) == {"^GSPC"}


def test_positions_carry_todays_move_and_their_custody(client, book, monkeypatch):
    """The Hoy and Bróker columns: the basket's last two closes while the
    exchange is open, the session quote once it shuts — and which accounts
    hold the shares, off the ledger."""
    from stocks.api.routes.portfolio import holdings as route
    from stocks.portfolio.custody import Custody

    book(trades())
    table = pd.DataFrame(
        {
            "shares": [10.0, 5.0],
            "ccy": ["EUR", "EUR"],
            "cost": [1000.0, 500.0],
            "value": [1100.0, 600.0],
            "pnl": [100.0, 100.0],
            "pnl_pct": [0.1, 0.2],
        },
        index=pd.Index(["AAPL", "SAN.MC"], name="ticker"),
    )
    frame = pd.DataFrame(
        {"AAPL": [1000.0, 1100.0], "SAN.MC": [500.0, 600.0]},
        index=pd.to_datetime(["2024-01-02", "2024-01-03"]),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    patch_loaders(monkeypatch, "spot_rates", lambda ccys, base="EUR": {"EUR": 1.0})
    patch_loaders(monkeypatch, "basket_values", lambda *a, **k: frame)
    # AAPL's exchange is shut; SAN.MC's is trading.
    monkeypatch.setattr(route, "market_live", lambda t: t == "SAN.MC")
    monkeypatch.setattr(route, "market_active", lambda t: t == "SAN.MC")
    patch_loaders(
        monkeypatch, "quotes", lambda tickers: {"AAPL": {"pct": 0.1, "as_of": "x"}}
    )
    patch_loaders(
        monkeypatch, "custody",
        lambda db, mtime: {
            "AAPL": {
                "revolut": Custody("AAPL", "revolut", quantity=6.0),
                "clicktrade": Custody("AAPL", "clicktrade", quantity=4.0),
            },
            "SAN.MC": {"manual": Custody("SAN.MC", "manual", quantity=5.0)},
        },
    )
    rows = {
        r["ticker"]: r
        for r in client.get(
            "/v1/portfolio/positions", params={"account": EMAIL}, headers=AUTH
        ).json()["positions"]
    }
    # Shut: the quote's 10%, the money backed out of today's value.
    assert rows["AAPL"]["day_pct"] == pytest.approx(0.1)
    assert rows["AAPL"]["day"] == pytest.approx(100.0)
    assert rows["AAPL"]["market_active"] is False
    # Open: close to close on the basket.
    assert rows["SAN.MC"]["day"] == pytest.approx(100.0)
    assert rows["SAN.MC"]["day_pct"] == pytest.approx(0.2)
    assert rows["SAN.MC"]["market_active"] is True
    assert [(c["broker"], c["share"]) for c in rows["AAPL"]["custody"]] == [
        ("revolut", pytest.approx(0.6)),
        ("clicktrade", pytest.approx(0.4)),
    ]
    assert rows["AAPL"]["custody"][0]["name"] == "Revolut"
    # The generic bucket is the client's to word.
    assert rows["SAN.MC"]["custody"][0]["name"] == ""


def test_a_throttled_basket_leaves_todays_move_null_not_the_table(
    client, book, monkeypatch
):
    book(trades())
    table = pd.DataFrame(
        {
            "shares": [10.0],
            "ccy": ["EUR"],
            "cost": [1000.0],
            "value": [1100.0],
            "pnl": [100.0],
            "pnl_pct": [0.1],
        },
        index=pd.Index(["AAPL"], name="ticker"),
    )

    def throttled(*a, **k):
        raise YFRateLimitError()

    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    patch_loaders(monkeypatch, "spot_rates", lambda ccys, base="EUR": {"EUR": 1.0})
    patch_loaders(monkeypatch, "basket_values", throttled)
    response = client.get(
        "/v1/portfolio/positions", params={"account": EMAIL}, headers=AUTH
    )
    assert response.status_code == 200
    row = response.json()["positions"][0]
    assert row["day"] is None and row["day_pct"] is None
    assert row["value"] == pytest.approx(1100.0)


def test_positions_carry_week_and_month_moves(client, book, monkeypatch):
    book(trades())
    table = pd.DataFrame(
        {
            "shares": [10.0],
            "ccy": ["EUR"],
            "cost": [1000.0],
            "value": [1200.0],
            "pnl": [200.0],
            "pnl_pct": [0.2],
        },
        index=pd.Index(["AAPL"], name="ticker"),
    )
    frame = pd.DataFrame(
        {"AAPL": [1000.0, 1100.0, 1200.0]},
        index=pd.to_datetime(["2023-12-01", "2023-12-24", "2024-01-01"]),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: table)
    patch_loaders(monkeypatch, "spot_rates", lambda ccys, base="EUR": {"EUR": 1.0})
    patch_loaders(monkeypatch, "basket_values", lambda *a, **k: frame)
    row = client.get(
        "/v1/portfolio/positions", params={"account": EMAIL}, headers=AUTH
    ).json()["positions"][0]
    assert row["week_pct"] == pytest.approx(1200 / 1100 - 1)
    assert row["month_pct"] == pytest.approx(0.2)


def test_the_suggested_saving_leaves_out_shares_that_only_moved_in(
    client, book, monkeypatch
):
    """An opening balance or a transfer from another broker is not money the
    reader saved this year: 50,000 of it suggested 4,170 a month."""
    today = pd.Timestamp(date.today())
    recent = str((today - pd.Timedelta(days=40)).date())
    book([
        Transaction(recent, "AAPL", "buy", 12, 100.0, "EUR"),
        Transaction(recent, "MSFT", "transfer_in", 500, 100.0, "EUR",
                    note="ibkr snapshot"),
    ])
    index = pd.date_range(end=today, periods=3, freq="D")
    hist = pd.DataFrame({"value": [51200.0] * 3, "injected": [51200.0] * 3},
                        index=index)
    empty = pd.Series(dtype=float)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (hist, empty, [])
    )
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    payload = client.get(
        "/v1/portfolio/projection", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["monthly_suggested"] == 100


def test_projection_fans_out_from_todays_value(client, book, monkeypatch):
    """Today's value, the stock sleeve's own volatility, the default 8% median
    growth unless told otherwise, the contribution asked for, and the share of
    paths that reach a target."""
    book(trades())
    # Two years of month ends: only the last twelve before this month draw.
    month = pd.Timestamp(date.today()).replace(day=1)
    index = pd.date_range(end=month - pd.Timedelta(days=1), periods=24, freq="ME")
    hist = pd.DataFrame(
        {"value": [1000.0] * 23 + [1200.0], "injected": [1000.0] * 24}, index=index
    )
    empty = pd.Series(dtype=float)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (hist, empty, [])
    )
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    payload = client.get(
        "/v1/portfolio/projection",
        params={"account": EMAIL, "monthly": 50, "target": 1_000_000},
        headers=AUTH,
    ).json()
    assert payload["start_value"] == 1200.0
    (stocks,) = payload["sleeves"]  # no crypto held, none contributed
    assert stocks["key"] == "stocks" and stocks["growth"] == 0.08
    assert payload["crypto_weight"] == 0.0
    assert len(payload["dates"]) == 61 and len(payload["p50"]) == 61
    assert payload["p10"][0] == payload["p90"][0] == 1200.0
    assert payload["contributed"][-1] == pytest.approx(1200 + 50 * 60)
    assert payload["p10"][-1] < payload["p50"][-1] < payload["p90"][-1]
    assert payload["target_probability"] == 0.0
    # The past, one point per month end over the last year, before the fan.
    assert payload["history_dates"] == [str(d.date()) for d in index[-12:]]
    assert payload["history_value"][-1] == 1200.0
    assert payload["history_invested"] == [1000.0] * 12

    real = client.get(
        "/v1/portfolio/projection",
        params={"account": EMAIL, "monthly": 50, "real": "true"},
        headers=AUTH,
    ).json()
    assert real["real"] is True
    assert real["contributed"][-1] < payload["contributed"][-1]


def test_projection_splits_by_what_is_held_not_by_what_priced(
    client, book, monkeypatch
):
    """A throttled risk download that only priced one coin renormalises its
    weights onto that coin. The split must still come off the book, and the
    coin's volatility must not stand for a sleeve it barely covers."""
    book(trades())
    index = pd.to_datetime(["2024-01-02", "2024-01-03"])
    hist = pd.DataFrame(
        {"value": [1000.0, 1200.0], "injected": [1000.0, 1000.0]}, index=index
    )
    empty = pd.Series(dtype=float)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (hist, empty, [])
    )
    days = pd.date_range("2024-01-02", periods=30)
    wild = report()
    wild.weights = {"BTC-EUR": 1.0}
    wild.returns = pd.DataFrame({"BTC-EUR": [0.3, -0.3] * 15}, index=days)
    patch_loaders(monkeypatch, "basket_report", lambda db, mtime, base, period: wild)
    held = pd.DataFrame(
        {"cost": [1000.0, 50.0], "value": [1200.0, None]},
        index=pd.Index(["AAPL", "BTC-EUR"], name="ticker"),
    )
    patch_loaders(monkeypatch, "positions_table", lambda *a, **k: held)
    payload = client.get(
        "/v1/portfolio/projection", params={"account": EMAIL}, headers=AUTH
    ).json()
    # The coin held at cost when unpriced: 50 of 1250, not the whole book.
    assert payload["crypto_weight"] == pytest.approx(0.04)
    stocks, crypto = payload["sleeves"]
    assert stocks["weight"] == pytest.approx(0.96)
    # The coin measures its own sleeve; stocks, which the download missed,
    # take the preset rather than borrow the coin's swings.
    assert crypto["volatility_measured"] is True
    assert stocks["volatility_measured"] is False


def test_projection_grows_a_sleeve_at_its_own_rate_only_when_asked(
    client, book, monkeypatch
):
    """`stock_own` swaps the preset for what today's stocks compounded at;
    the rate is echoed either way, and a book under a year old has none, so
    the ask falls back to the preset instead of annualising three months."""
    book(trades())
    index = pd.to_datetime(["2024-01-02", "2024-01-03"])
    hist = pd.DataFrame(
        {"value": [1000.0, 1200.0], "injected": [1000.0, 1000.0]}, index=index
    )
    empty = pd.Series(dtype=float)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (hist, empty, [])
    )
    days = pd.bdate_range("2023-01-02", "2025-01-02")
    daily = 1.21 ** (1 / (len(days) - 1)) - 1  # +21% over two years: 10% a year
    long = report()
    long.returns = pd.DataFrame({"AAPL": daily, "MSFT": daily}, index=days)
    patch_loaders(monkeypatch, "basket_report", lambda db, mtime, base, period: long)

    def ask(**params):
        return client.get(
            "/v1/portfolio/projection",
            params={"account": EMAIL, **params},
            headers=AUTH,
        ).json()["sleeves"][0]

    preset = ask(stock_growth=0.13)
    assert preset["growth"] == 0.13 and preset["growth_own"] is False
    assert preset["own_growth"] == pytest.approx(0.10, abs=0.005)
    own = ask(stock_growth=0.13, stock_own="true")
    assert own["growth_own"] is True
    assert own["growth"] == pytest.approx(0.10, abs=0.005)

    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    short = ask(stock_own="true")
    assert short["own_growth"] is None
    assert short["growth"] == 0.08 and short["growth_own"] is False


def test_projection_starts_from_the_plan_when_asked(client, book, monkeypatch):
    """`from_plan` fills what the reader did not type from their plan: the
    contribution spread per month (a quarterly one is a third a month), the
    profile's horizon as the span. A typed figure still wins; without the flag
    the page keeps the history hint, and the plan is echoed either way."""
    from stocks.data import fx

    month = pd.Timestamp(date.today()).replace(day=1)
    index = pd.date_range(end=month - pd.Timedelta(days=1), periods=24, freq="ME")
    hist = pd.DataFrame({"value": [1000.0] * 24, "injected": [1000.0] * 24}, index=index)
    empty = pd.Series(dtype=float)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (hist, empty, [])
    )
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )

    def ask(**params):
        return client.get(
            "/v1/portfolio/projection",
            params={"account": EMAIL, **params},
            headers=AUTH,
        ).json()

    book(trades())
    bare = ask(from_plan="true")
    assert bare["monthly"] == 0 and bare["years"] == 5
    assert bare["plan"] == {
        "currency": "EUR", "monthly": None, "amount": None, "every": None,
        "day": None, "crypto_share": None, "years": None,
        "goal_amount": None, "goal_year": None,
    }

    book(
        trades(),
        prefs={
            "currency": "EUR",
            "investor_profile": {"horizon": "1_3y", "set": True},
            "investor_plan": {
                "set": True,
                "mix": {"targets": {"stocks": 90, "crypto": 10}},
                "contribution": {"amount": 600, "every": "quarterly", "day": 5},
            },
        },
    )
    planned = ask(from_plan="true")
    assert planned["monthly"] == pytest.approx(200.0)
    assert planned["years"] == 3 and len(planned["dates"]) == 37
    assert planned["plan"]["amount"] == 600 and planned["plan"]["every"] == "quarterly"
    assert planned["plan"]["crypto_share"] == pytest.approx(0.1)
    assert planned["plan"]["years"] == 3
    typed = ask(from_plan="true", monthly=50, years=10)
    assert typed["monthly"] == 50 and typed["years"] == 10
    history = ask()
    assert history["monthly"] == history["monthly_suggested"]
    assert history["years"] == 5 and history["plan"]["monthly"] == pytest.approx(200.0)

    # Read in another currency, the plan's amount is converted, and left out
    # rather than guessed when no rate comes back.
    monkeypatch.setattr(fx, "spot", lambda source, target: (1.1, None))
    assert ask(from_plan="true", base="USD")["monthly"] == pytest.approx(220.0)

    def down(source, target):
        raise OSError("offline")

    monkeypatch.setattr(fx, "spot", down)
    offline = ask(from_plan="true", base="USD")
    assert offline["monthly"] == 0 and offline["plan"]["amount"] == 600


def test_projection_aims_at_the_plan_goal(client, book, monkeypatch):
    """The goal stored in Mi plan is the target `from_plan` measures, and its
    year the span; a typed target or span still wins, and without the flag
    the goal is only echoed."""
    month = pd.Timestamp(date.today()).replace(day=1)
    index = pd.date_range(end=month - pd.Timedelta(days=1), periods=24, freq="ME")
    hist = pd.DataFrame({"value": [1000.0] * 24, "injected": [1000.0] * 24}, index=index)
    empty = pd.Series(dtype=float)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (hist, empty, [])
    )
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )

    def ask(**params):
        return client.get(
            "/v1/portfolio/projection",
            params={"account": EMAIL, **params},
            headers=AUTH,
        ).json()

    year = date.today().year
    book(
        trades(),
        prefs={
            "currency": "EUR",
            "investor_goal": {"amount": 50000, "year": year + 8},
        },
    )
    aimed = ask(from_plan="true")
    assert aimed["target"] == 50000 and aimed["years"] == 8
    assert aimed["plan"]["goal_amount"] == 50000
    assert aimed["plan"]["goal_year"] == year + 8
    assert aimed["target_probability"] is not None
    assert aimed["target_date"] == aimed["dates"][-1]
    typed = ask(from_plan="true", target=1000, years=2)
    assert typed["target"] == 1000 and typed["years"] == 2
    plain = ask()
    assert plain["target"] is None and plain["plan"]["goal_amount"] == 50000


def test_projection_measures_a_goal_for_this_year_at_its_december(
    client, book, monkeypatch
):
    """In the goal's own year the fan still draws a year, but the odds are of
    being there by December of it — not by the same month of the next."""
    from stocks.api.routes.portfolio import forecast

    class March(date):
        @classmethod
        def today(cls):
            return cls(2027, 3, 15)

    monkeypatch.setattr(forecast, "date", March)
    index = pd.date_range(end="2027-02-28", periods=24, freq="ME")
    hist = pd.DataFrame({"value": [1000.0] * 24, "injected": [1000.0] * 24}, index=index)
    patch_loaders(
        monkeypatch,
        "history",
        lambda db, mtime, base="EUR": (hist, pd.Series(dtype=float), []),
    )
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )
    book(
        trades(),
        prefs={"currency": "EUR", "investor_goal": {"amount": 1100, "year": 2027}},
    )
    got = client.get(
        "/v1/portfolio/projection",
        params={"account": EMAIL, "from_plan": "true"},
        headers=AUTH,
    ).json()
    assert got["plan"]["goal_year"] == 2027 and got["years"] == 1
    assert got["dates"][-1] == "2028-03-15"
    assert got["target_date"] == "2027-12-15"
    assert got["target_probability"] is not None


def test_unpriced_positions_answer_from_the_ledger_alone(client, book, monkeypatch):
    """`?priced=false` is what a table draws first: every row, no price, no
    network — the quote and download loaders must not be touched."""
    book(trades())

    def boom(*a, **k):
        raise AssertionError("priced=false must not price")

    for name in (
        "positions_table", "spot_rates", "quotes", "basket_values", "held_closes",
    ):
        patch_loaders(monkeypatch, name, boom)
    answer = client.get(
        "/v1/portfolio/positions",
        params={"account": EMAIL, "priced": "false"},
        headers=AUTH,
    )
    assert answer.status_code == 200, answer.text
    rows = answer.json()["positions"]
    assert [r["ticker"] for r in rows] == ["AAPL"]
    assert rows[0]["shares"] > 0 and rows[0]["cost"] > 0
    assert rows[0]["value"] is None and rows[0]["day"] is None


# ------------------------------------------------------------- the tax file


def _rows(text: str) -> list[dict[str, str]]:
    import csv
    import io

    return list(csv.DictReader(io.StringIO(text)))


def test_the_tax_file_lists_each_lot_sold_and_each_dividend(client, book):
    """The Realized & tax tab as a file: the same FIFO parcel the tab shows,
    and the dividend gross and withheld beside it — the figures a return asks
    for, in the jurisdiction's currency."""
    book(
        trades() + [Transaction("2024-06-01", "AAPL", "dividend", 0, 20.0, "EUR", 3.0)],
        prefs={"currency": "EUR", "tax_residence": "ES"},
    )
    response = client.get(
        "/v1/portfolio/tax.csv", params={"account": EMAIL}, headers=AUTH
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="mybrainstock-tax-es-all-')
    assert disposition.endswith('.csv"')

    sale, dividend = _rows(response.text)
    assert sale["kind"] == "sale" and sale["tax_year"] == "2024"
    assert (sale["ticker"], sale["acquired"], sale["date"]) == (
        "AAPL", "2024-01-02", "2024-03-01")
    # 4 of the first lot's 10 at 100, carrying 4/10 of its 2.00 fee; the sale
    # at 130 less its own 1.50.
    assert float(sale["quantity"]) == 4.0
    assert float(sale["cost"]) == pytest.approx(400.8)
    assert float(sale["proceeds"]) == pytest.approx(518.5)
    assert float(sale["gain"]) == pytest.approx(117.7)
    assert (sale["currency"], sale["matched"]) == ("EUR", "fifo")
    assert sale["gross"] == "" and sale["withheld"] == ""

    assert dividend["kind"] == "dividend" and dividend["date"] == "2024-06-01"
    assert float(dividend["gross"]) == 20.0 and float(dividend["withheld"]) == 3.0
    assert dividend["cost"] == "" and dividend["acquired"] == ""


def test_the_tax_file_reconciles_with_the_tab(client, book):
    """Same replay, same currency, same matching: the file's gains add up to
    the year the tab reports, so the two can be checked against each other."""
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 20, 10.0, "EUR", 0.0),
            Transaction("2023-06-15", "AAPL", "sell", 5, 15.0, "EUR", 0.0),
            Transaction("2024-06-15", "AAPL", "sell", 5, 20.0, "EUR", 0.0),
        ],
        prefs={"currency": "EUR", "tax_residence": "ES"},
    )
    who = {"account": EMAIL}
    tab = client.get("/v1/portfolio/tax", params=who, headers=AUTH).json()
    rows = _rows(client.get("/v1/portfolio/tax.csv", params=who, headers=AUTH).text)
    by_year: dict[str, float] = {}
    for row in rows:
        by_year[row["tax_year"]] = by_year.get(row["tax_year"], 0.0) + float(row["gain"])
    assert by_year == {
        period["period"]: pytest.approx(period["realized_gain"])
        for period in tab["years"]
    }


def test_the_tax_file_prints_a_split_lot_without_a_binary_tail():
    """A sale matched across lots leaves 0.3 - 0.1 behind: the file says 0.2."""
    from stocks.portfolio.positions import build
    from stocks.web.exports import tax_csv

    rows = [
        Transaction("2025-01-10", "BTC-EUR", "buy", 0.1, 30000.0, "EUR", 0.0),
        Transaction("2025-02-10", "BTC-EUR", "buy", 0.2, 32000.0, "EUR", 0.0),
        Transaction("2025-06-10", "BTC-EUR", "sell", 0.3, 40000.0, "EUR", 0.0),
        Transaction("2025-07-01", "SHIB-EUR", "buy", 123456789.123, 0.00001, "EUR", 0.0),
        Transaction("2025-07-02", "SHIB-EUR", "sell", 123456789.123, 0.00002, "EUR", 0.0),
    ]
    _, realized = build(rows, to_base=lambda amount, ccy, day: amount, base="EUR")
    out = tax_csv(realized, rows, currency="EUR", tax_year_of=lambda d: int(d[:4]))
    sold = [row["quantity"] for row in _rows(out.decode())]
    assert sold == ["0.1", "0.2", "123456789.123"]

    many = [
        Transaction("2025-01-10", "X-EUR", "buy", 15234.56789012, 1.0, "EUR", 0.0),
        Transaction("2025-06-10", "X-EUR", "sell", 15234.56789012, 2.0, "EUR", 0.0),
    ]
    _, realized = build(many, to_base=lambda amount, ccy, day: amount, base="EUR")
    out = tax_csv(realized, many, currency="EUR", tax_year_of=lambda d: int(d[:4]))
    assert _rows(out.decode())[0]["quantity"] == "15234.56789012"


def test_the_tax_file_keeps_one_year_by_the_jurisdictions_own_calendar(client, book):
    """`?year=` is a tax year, not a calendar year: a UK disposal on 2 May 2024
    files under 2024/25 and one on 15 March 2024 under 2023/24."""
    book(
        [
            Transaction("2023-01-02", "AAPL", "buy", 10, 10.0, "GBP", 0.0),
            Transaction("2024-03-15", "AAPL", "sell", 5, 12.0, "GBP", 0.0),
            Transaction("2024-05-02", "AAPL", "sell", 5, 15.0, "GBP", 0.0),
        ],
        prefs={"currency": "EUR", "tax_residence": "UK"},
    )
    for year, sold_on in (("2024", "2024-05-02"), ("2023", "2024-03-15")):
        response = client.get(
            "/v1/portfolio/tax.csv",
            params={"account": EMAIL, "year": year},
            headers=AUTH,
        )
        assert response.status_code == 200
        disposition = response.headers["content-disposition"]
        assert f'filename="mybrainstock-tax-uk-{year}-' in disposition
        [row] = _rows(response.text)
        assert (row["date"], row["tax_year"], row["currency"]) == (sold_on, year, "GBP")
        assert row["matched"] in {"s104", "pool", "average"}


@pytest.mark.parametrize("residence", ["ES", "US", "IE", "CA"])
def test_the_tax_file_marks_what_a_buy_back_defers(client, book, residence):
    """Gain, less what is deferred, plus what comes back: the tab's years."""
    ccy = {"US": "USD", "CA": "CAD"}.get(residence, "EUR")
    book(
        [
            Transaction("2024-01-02", "AAPL", "buy", 10, 20.0, ccy, 0.0),
            Transaction("2024-12-02", "AAPL", "sell", 10, 10.0, ccy, 0.0),
            Transaction("2024-12-10", "AAPL", "buy", 4, 11.0, ccy, 0.0),
            Transaction("2025-06-02", "AAPL", "sell", 4, 15.0, ccy, 0.0),
        ],
        prefs={"currency": ccy, "tax_residence": residence},
    )
    who = {"account": EMAIL}
    tab = client.get("/v1/portfolio/tax", params=who, headers=AUTH).json()
    first, second = _rows(
        client.get("/v1/portfolio/tax.csv", params=who, headers=AUTH).text
    )
    # Four of the ten shares were bought back: 40 of the 100 lost waits.
    assert (float(first["loss_deferred"]), first["loss_recovered"]) == (40, "")
    assert (second["loss_deferred"], float(second["loss_recovered"])) == ("", 40)
    years = {y["period"]: y for y in tab["years"]}
    assert years["2024"]["disallowed_loss"] == pytest.approx(40)
    assert years["2025"]["recovered_loss"] == pytest.approx(40)


def test_a_year_with_nothing_taxable_has_no_file(client, book):
    """404, not a zero-byte attachment — the ledger export's rule."""
    book(trades())
    response = client.get(
        "/v1/portfolio/tax.csv",
        params={"account": EMAIL, "year": 2030},
        headers=AUTH,
    )
    assert response.status_code == 404
    assert "2030" in response.json()["detail"]


def test_an_empty_book_has_no_tax_file(client, book):
    book([])
    response = client.get(
        "/v1/portfolio/tax.csv", params={"account": EMAIL}, headers=AUTH
    )
    assert response.status_code == 404


def test_attribution_splits_the_window_and_adds_up(client, book, monkeypatch):
    """/portfolio/attribution: bars off the same frame /performance reads."""
    from stocks.analysis.portfolio import injected_vs_value

    txs = [Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 0.0)]
    book(txs)
    idx = pd.to_datetime(["2024-01-02", "2024-01-03"])
    hist = injected_vs_value(
        txs, {"AAPL": pd.Series([100.0, 110.0], index=idx)}, to_base=lambda a, c, d: a
    )
    patch_loaders(
        monkeypatch, "replay",
        lambda db, mtime, base="EUR": (hist, pd.Series(dtype=float), []),
    )
    body = client.get(
        "/v1/portfolio/attribution", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["contributions"] == pytest.approx(1000.0)
    assert body["price"] == pytest.approx(100.0)
    assert body["start_value"] == 0
    assert body["end_value"] == pytest.approx(
        body["start_value"]
        + sum(
            body[k]
            for k in ("contributions", "price", "fx", "dividends", "fees", "other")
        )
    )
    assert [m["ticker"] for m in body["contributors"]] == ["AAPL"]
    assert body["detractors"] == []


def test_summary_carries_what_the_tab_badges_read(client, book):
    """Fees: 2 + 1 + 1.5 = 4.5 over the ledger. Realized is net of them: the
    buy's 2 spreads over 20 shares at 0.10 each. The 2024 sale of 4 is 519 -
    400.4 = 118.6; this year's sale of 10 is 1298.5 - 1001 = 297.5, and only
    that one is `realized_ytd`."""
    year = date.today().year
    book(
        [
            Transaction("2024-01-02", "AAPL", "buy", 20, 100.0, "EUR", 2.0),
            Transaction("2024-03-01", "AAPL", "sell", 4, 130.0, "EUR", 1.0),
            Transaction(f"{year}-01-02", "AAPL", "sell", 10, 130.0, "EUR", 1.5),
        ]
    )
    body = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["fees_total"] == pytest.approx(4.5)
    assert body["realized"] == pytest.approx(118.6 + 297.5)
    assert body["realized_ytd"] == pytest.approx(297.5)


def test_summary_badges_are_null_when_there_is_nothing_to_say(client, book):
    book([Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 0.0)])
    body = client.get(
        "/v1/portfolio/summary", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["fees_total"] is None
    assert body["realized_ytd"] is None


def _attribution_book(client, book, monkeypatch, moves: dict[str, float]):
    """Ten shares of each name at 100, each ending at 100 + move/10 — so a name's
    contribution is exactly its `move`, whatever the others do."""
    from stocks.analysis.portfolio import injected_vs_value

    txs = [
        Transaction("2024-01-02", t, "buy", 10, 100.0, "EUR", 0.0) for t in moves
    ]
    book(txs)
    idx = pd.to_datetime(["2024-01-02", "2024-01-03"])
    closes = {t: pd.Series([100.0, 100.0 + m / 10], index=idx) for t, m in moves.items()}
    hist = injected_vs_value(txs, closes, to_base=lambda a, c, d: a)
    patch_loaders(
        monkeypatch, "replay",
        lambda db, mtime, base="EUR": (hist, pd.Series(dtype=float), []),
    )
    return client.get(
        "/v1/portfolio/attribution", params={"account": EMAIL}, headers=AUTH
    ).json()


def test_attribution_lists_every_name_with_its_share_of_the_result(
    client, book, monkeypatch
):
    """AAPL +100, MSFT -50: the result is 50, so AAPL carries 200 % of it and
    MSFT -100 % — the shares add to the whole result."""
    body = _attribution_book(
        client, book, monkeypatch, {"AAPL": 100.0, "MSFT": -50.0}
    )
    assert body["result"] == pytest.approx(50.0)
    movers = {m["ticker"]: m for m in body["movers"]}
    assert movers["AAPL"]["amount"] == pytest.approx(100.0)
    assert movers["AAPL"]["share"] == pytest.approx(2.0)
    assert movers["MSFT"]["amount"] == pytest.approx(-50.0)
    assert movers["MSFT"]["share"] == pytest.approx(-1.0)
    assert sum(m["share"] for m in body["movers"]) == pytest.approx(1.0)
    # Best first, so the panel reads top to bottom.
    assert [m["ticker"] for m in body["movers"]] == ["AAPL", "MSFT"]


def test_attribution_keeps_three_a_side_but_lists_all(client, book, monkeypatch):
    body = _attribution_book(
        client,
        book,
        monkeypatch,
        {"AAPL": 100.0, "MSFT": 40.0, "NVDA": 30.0, "TSLA": 10.0, "KO": -20.0},
    )
    assert [m["ticker"] for m in body["contributors"]] == ["AAPL", "MSFT", "NVDA"]
    assert [m["ticker"] for m in body["detractors"]] == ["KO"]
    assert [m["ticker"] for m in body["movers"]] == [
        "AAPL", "MSFT", "NVDA", "TSLA", "KO",
    ]
    assert body["result"] == pytest.approx(160.0)
    assert body["movers"][3]["share"] == pytest.approx(10.0 / 160.0)


def test_attribution_has_no_share_when_the_result_is_nothing(
    client, book, monkeypatch
):
    """+10 and -10 net to zero: a share of nothing is not a number."""
    body = _attribution_book(client, book, monkeypatch, {"AAPL": 10.0, "MSFT": -10.0})
    assert body["result"] == pytest.approx(0.0)
    assert [m["share"] for m in body["movers"]] == [None, None]


def test_attribution_shares_of_a_losing_window_add_to_one(client, book, monkeypatch):
    """Result -30: the loser MSFT (-40) carries 133 %, the winner (+10) -33 %."""
    body = _attribution_book(client, book, monkeypatch, {"AAPL": 10.0, "MSFT": -40.0})
    movers = {m["ticker"]: m["share"] for m in body["movers"]}
    assert movers["MSFT"] == pytest.approx(40.0 / 30.0)
    assert movers["AAPL"] == pytest.approx(-10.0 / 30.0)


def test_an_attribution_window_nobody_defined_is_refused(client, book):
    book(trades())
    response = client.get(
        "/v1/portfolio/attribution",
        params={"account": EMAIL, "window": "3w"},
        headers=AUTH,
    )
    assert response.status_code == 422


def test_tax_harvest_serves_the_chats_harvest(client, book, monkeypatch):
    """The Fiscal tab's "before 31 Dec" section reads the same engine as the
    chat's harvest skill, behind its own lazy route."""
    from types import SimpleNamespace

    from stocks.chat import engine, harvest, whatif

    book(trades())
    found = harvest.Harvest(
        candidates=(harvest.Candidate("AAPL", 3.0, -500.0, 95.0, 0.0, True),),
        gains=1000.0, losses=0.0, tax=190.0, tax_all=95.0, carry=0.0, offset=0.0,
        carry_years=None, currency="EUR", jurisdiction="es", year="2024",
        window="2m", clear="2025-01-01",
    )
    monkeypatch.setattr(whatif, "replay", lambda **k: SimpleNamespace(currency="EUR"))
    monkeypatch.setattr(engine, "enriched_frame", lambda db, ccy: None)
    monkeypatch.setattr(harvest, "build", lambda b, t: found)
    body = client.get(
        "/v1/portfolio/tax/harvest", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["saving"] == pytest.approx(95.0)
    assert body["candidates"][0]["ticker"] == "AAPL"
    assert body["clear"] == "2025-01-01"


def test_projection_goal_odds_are_read_off_the_fan_it_draws(client, book, monkeypatch):
    book(trades())
    month = pd.Timestamp(date.today()).replace(day=1)
    index = pd.date_range(end=month - pd.Timedelta(days=1), periods=24, freq="ME")
    hist = pd.DataFrame(
        {"value": [1000.0] * 23 + [1200.0], "injected": [1000.0] * 24}, index=index
    )
    patch_loaders(
        monkeypatch,
        "history",
        lambda db, mtime, base="EUR": (hist, pd.Series(dtype=float), []),
    )
    patch_loaders(
        monkeypatch, "basket_report", lambda db, mtime, base, period: report()
    )

    def ask(**params):
        return client.get(
            "/v1/portfolio/projection",
            params={"account": EMAIL, "monthly": 100, **params},
            headers=AUTH,
        ).json()

    fan = ask()
    assert fan["target"] is None and fan["target_probability"] is None
    odds = ask(target=fan["p10"][-1])["target_probability"]
    assert odds == pytest.approx(0.9, abs=0.01)
    odds = ask(target=fan["p50"][-1])["target_probability"]
    assert odds == pytest.approx(0.5, abs=0.01)
    odds = ask(target=fan["p90"][-1])["target_probability"]
    assert odds == pytest.approx(0.1, abs=0.01)
    # The what-if moves the answer and stores nothing: a plan never changes.
    more = ask(target=fan["p50"][-1], monthly=400)
    assert more["target_probability"] > 0.5
    assert more["plan"]["monthly"] == fan["plan"]["monthly"]


def test_dividends_calendar_comes_from_the_estimate_and_sums_to_it(
    client, book, monkeypatch
):
    from stocks.portfolio import dividends as dv

    txs = [Transaction("2024-01-02", "KO", "buy", 100, 50.0, "EUR", 1.0, id=1)]
    book(txs)
    today = date.today()
    ex = [(today - pd.Timedelta(days=d)).isoformat() for d in (250, 160, 70)]
    history = DividendHistory("KO", tuple((d, 0.5) for d in ex), "EUR")
    forward = dv.forward_income(txs, {"KO": history})
    totals = {"KO": forward[0].gross}
    patch_loaders(
        monkeypatch,
        "dividend_estimates",
        lambda db, mtime, base: ({}, forward, totals, {}),
    )
    patch_loaders(monkeypatch, "ex_dividends", lambda tickers: [])
    payload = client.get(
        "/v1/portfolio/dividends", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["calendar_source"] == "estimate"
    months = payload["calendar"]
    assert sum(m["total"] for m in months) == pytest.approx(payload["forward_annual"])
    assert all(m["estimated"] for m in months if m["payers"])
    assert {p["ticker"] for m in months for p in m["payers"]} == {"KO"}


def test_dividends_calendar_falls_back_to_the_receipts_when_nothing_was_checked(
    client, book, monkeypatch
):
    paid = (date.today() - pd.Timedelta(days=60)).isoformat()
    book(
        [
            Transaction("2023-01-02", "KO", "buy", 10, 100.0, "EUR", 1.0, id=1),
            Transaction(paid, "KO", "dividend", 0, 20.0, "EUR", 0.0, id=2),
        ]
    )

    def offline(db, mtime, base):
        raise YFRateLimitError

    patch_loaders(monkeypatch, "dividend_estimates", offline)
    payload = client.get(
        "/v1/portfolio/dividends", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert payload["estimates_available"] is False
    assert payload["calendar_source"] == "ledger"
    (month,) = [m for m in payload["calendar"] if m["payers"]]
    assert month["total"] == pytest.approx(20.0) and month["estimated"] is True
    assert month["month"][5:] == paid[5:7]
