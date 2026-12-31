"""The per-ticker routes: bars, quote, calendar, and this account's holding.

The shaping of a price frame — how much history a range downloads, where it is
trimmed, which indicator columns come with it — is `analysis.history`'s job and
is tested with the rest of the analysis. What is tested here is what the HTTP
layer promises on top: that an absent value crosses the wire as null and not as
zero, that a range nobody defined is refused rather than guessed at, and that a
holding reads as "not held" instead of as a position worth nothing.

Nothing here touches the network — every loader is replaced.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts, loaders
from stocks.api.app import app as fastapi_app
from stocks.loaders.keys import LedgerState
from stocks.portfolio.custody import Custody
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
def not_closed_end(monkeypatch):
    """Nothing here is a closed-end fund unless a test says so — the real
    check asks EDGAR, and these run offline."""
    patch_loaders(monkeypatch, "is_closed_end", lambda t, fetch=True: False)


@pytest.fixture(autouse=True)
def quote_types_from_the_cache(monkeypatch):
    """Yahoo's quoteType is read from the learned cache only — a test that
    needs one says so with `funds.remember`. The fund-kind memo starts empty."""
    from stocks.data import funds

    monkeypatch.setattr(
        funds, "quote_type", lambda t, fetch=True: funds._known_types().get(t.upper())
    )
    loaders._fund_kind.cache_clear()
    yield
    loaders._fund_kind.cache_clear()


@pytest.fixture
def account(monkeypatch, tmp_path):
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
    return paths


def frame() -> pd.DataFrame:
    """Three daily bars, with the slower averages still in their warm-up."""
    return pd.DataFrame(
        {
            "Open": [10.0, 11.0, 12.0],
            "High": [11.0, 12.0, 13.0],
            "Low": [9.0, 10.0, 11.0],
            "Close": [10.5, 11.5, 12.5],
            "Volume": [100.0, 200.0, 300.0],
            "SMA20": [float("nan"), 11.0, 12.0],
            "SMA50": [float("nan")] * 3,
            "SMA200": [float("nan")] * 3,
            "RSI14": [float("nan"), 55.0, 60.0],
            "Dividends": [0.0, 0.25, 0.0],
        },
        index=pd.to_datetime(["2024-03-01", "2024-03-04", "2024-03-05"]),
    )


# ------------------------------------------------------------------------ bars


def test_bars_carry_the_series_a_chart_needs(client, monkeypatch):
    patch_loaders(monkeypatch, "price_bars", lambda t, label: frame())
    body = client.get("/v1/ticker/aapl/bars", params={"range": "1y"}, headers=AUTH).json()
    assert body["ticker"] == "AAPL" and body["range"] == "1y"
    assert body["interval"] == "1d"
    assert body["dates"][0].startswith("2024-03-01")
    assert body["series"]["Close"] == [10.5, 11.5, 12.5]


def test_an_indicators_warmup_is_null_not_zero(client, monkeypatch):
    """SMA50 has no value for its first 49 bars. Plotted as 0 it draws a cliff
    through the middle of the chart."""
    patch_loaders(monkeypatch, "price_bars", lambda t, label: frame())
    body = client.get("/v1/ticker/AAPL/bars", headers=AUTH).json()
    assert body["series"]["SMA50"] == [None, None, None]
    assert body["series"]["SMA200"] == [None, None, None]
    assert body["series"]["SMA20"] == [None, 11.0, 12.0]


def test_dividends_ride_with_the_bars(client, monkeypatch):
    """They come out of the history frame, so there is no second round trip and
    no way for the two to disagree."""
    patch_loaders(monkeypatch, "price_bars", lambda t, label: frame())
    body = client.get("/v1/ticker/AAPL/bars", headers=AUTH).json()
    assert body["dividends"] == [0.0, 0.25, 0.0]


def test_the_axis_breaks_come_with_the_bars(client, monkeypatch):
    """Without them a weekend renders as a flat gap in the candles."""
    patch_loaders(monkeypatch, "price_bars", lambda t, label: frame())
    body = client.get("/v1/ticker/AAPL/bars", headers=AUTH).json()
    assert {"bounds": ["sat", "mon"]} in body["rangebreaks"]


def test_timestamps_carry_no_zone(client, monkeypatch):
    """Exchange-local wall time: stamping them UTC slides every session by its
    own offset, and the hour-based breaks stop lining up with the axis."""
    patch_loaders(monkeypatch, "price_bars", lambda t, label: frame())
    body = client.get("/v1/ticker/AAPL/bars", headers=AUTH).json()
    assert not any(s.endswith("Z") or "+" in s for s in body["dates"])


def test_a_young_listing_is_offered_only_the_ranges_it_fills(client, monkeypatch):
    """Three months of trading: 6M and longer would draw what "max" draws under
    a label that overstates it."""
    young = frame()
    young.attrs["first_trade"] = "2023-12-01"
    patch_loaders(monkeypatch, "price_bars", lambda t, label: young)
    body = client.get("/v1/ticker/AAPL/bars", headers=AUTH).json()
    assert body["listed"] == "2023-12-01"
    assert body["ranges"] == ["1d", "1w", "1m", "3m", "max"]


def test_an_unknown_listing_date_offers_every_range(client, monkeypatch):
    patch_loaders(monkeypatch, "price_bars", lambda t, label: frame())
    body = client.get("/v1/ticker/AAPL/bars", params={"range": "1y"}, headers=AUTH).json()
    assert body["listed"] is None
    assert body["ranges"][-1] == "max" and "5y" in body["ranges"]


def test_max_is_a_range(client, monkeypatch):
    patch_loaders(monkeypatch, "price_bars", lambda t, label: frame())
    params = {"range": "max"}
    body = client.get("/v1/ticker/AAPL/bars", params=params, headers=AUTH).json()
    assert body["range"] == "max" and body["listed"] == "2024-03-01"


def test_a_long_max_reports_the_bar_size_it_is_drawn_at(client, monkeypatch):
    """The page drops its day-change fallback and ex-dates on weekly bars —
    it can only know from what the API says they are."""
    from stocks.analysis.history import shape

    index = pd.bdate_range("2004-01-05", "2024-06-28")
    close = pd.Series(range(1, len(index) + 1), index=index, dtype=float)
    long = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close,
                         "Volume": 1.0, "Dividends": 0.0})
    patch_loaders(monkeypatch, "price_bars", lambda t, label: shape(long, label))
    params = {"range": "max"}
    body = client.get("/v1/ticker/AAPL/bars", params=params, headers=AUTH).json()
    assert body["interval"] == "1wk" and body["rangebreaks"] == []
    assert body["listed"] == "2004-01-05" and body["dates"][0].startswith("2004-01-05")


def test_a_range_nobody_defined_is_refused(client, monkeypatch):
    patch_loaders(monkeypatch, "price_bars", lambda t, label: frame())
    response = client.get("/v1/ticker/AAPL/bars", params={"range": "7y"}, headers=AUTH)
    assert response.status_code == 422


def test_a_ticker_with_no_history_still_answers(client, monkeypatch):
    patch_loaders(monkeypatch, "price_bars", lambda t, label: pd.DataFrame())
    body = client.get("/v1/ticker/NOSUCH/bars", headers=AUTH).json()
    assert body["dates"] == [] and body["series"] == {}


# ----------------------------------------------------------------------- trend


def _rising(n: int, daily: float = 0.001) -> pd.Series:
    index = pd.date_range("2023-01-02", periods=n, freq="B")
    return pd.Series([100.0 * (1 + daily) ** i for i in range(n)], index=index)


def _ohlc(close: pd.Series) -> pd.DataFrame:
    return pd.DataFrame(
        {"High": close * 1.01, "Low": close * 0.99, "Close": close}, index=close.index
    )


def test_trend_reads_against_the_home_index(client, monkeypatch):
    asked: list[tuple[str, str]] = []
    patch_loaders(monkeypatch, "asset_kind", lambda t: "stock")
    patch_loaders(monkeypatch, "daily_bars", lambda t: _ohlc(_rising(400, 0.002)))

    def closes(t, period="max"):
        asked.append((t, period))
        return _rising(400, 0.0005)

    patch_loaders(monkeypatch, "daily_closes", closes)
    body = client.get("/v1/ticker/san.mc/trend", headers=AUTH).json()
    assert asked == [("^IBEX", "2y")]
    assert body["ticker"] == "SAN.MC"
    assert body["state"] == "up" and body["sma200_rising"] is True
    assert body["bench"] == "^IBEX" and body["bench_name"] == "IBEX 35"
    assert body["mom_12_1"] > 0 and body["rs_12m"] > 0
    assert body["sessions"] == 400


def test_trend_on_a_german_floor_asks_the_company_country(client, monkeypatch):
    patch_loaders(monkeypatch, "asset_kind", lambda t: "stock")
    patch_loaders(monkeypatch, "listing_country", lambda t: "United States")
    patch_loaders(monkeypatch, "daily_bars", lambda t: _ohlc(_rising(300)))
    patch_loaders(monkeypatch, "daily_closes", lambda t, period="max": _rising(300))
    assert client.get("/v1/ticker/APC.DE/trend", headers=AUTH).json()["bench"] == "^GSPC"


def test_trend_for_a_coin_has_no_index(client, monkeypatch):
    patch_loaders(monkeypatch, "asset_kind", lambda t: "crypto")
    patch_loaders(monkeypatch, "daily_bars", lambda t: _ohlc(_rising(300)))

    def no_index(*a, **k):
        raise AssertionError("a coin pair has no home index")

    patch_loaders(monkeypatch, "daily_closes", no_index)
    body = client.get("/v1/ticker/BTC-EUR/trend", headers=AUTH).json()
    assert body["bench"] is None and body["rs_6m"] is None
    assert body["state"] == "up"


def test_trend_is_empty_for_a_money_market_fund(client, monkeypatch):
    patch_loaders(monkeypatch, "asset_kind", lambda t: "money_market")

    def no_bars(t):
        raise AssertionError("a yield line has no trend to read")

    patch_loaders(monkeypatch, "daily_bars", no_bars)
    body = client.get("/v1/ticker/XEON.DE/trend", headers=AUTH).json()
    assert body["state"] is None and body["price"] is None and body["sessions"] == 0


def test_trend_with_short_history_is_null_not_zero(client, monkeypatch):
    patch_loaders(monkeypatch, "asset_kind", lambda t: "stock")
    patch_loaders(monkeypatch, "daily_bars", lambda t: _ohlc(_rising(60)))
    patch_loaders(monkeypatch, "daily_closes", lambda t, period="max": _rising(400))
    body = client.get("/v1/ticker/NEWCO/trend", headers=AUTH).json()
    assert body["price"] is not None
    assert body["state"] is None and body["sma200"] is None and body["mom_12_1"] is None


# ----------------------------------------------------------------------- quote


def test_the_quote_says_whether_the_market_is_open(client, monkeypatch):
    """The page overrides the last bar only off-session; inside it, the bars
    already track the live price."""
    monkeypatch.setattr(
        "stocks.views.ticker.session_quote",
        lambda t: {"price": 190.0, "pct": 0.012, "session": "post",
                   "as_of": "2024-03-05"},
    )
    monkeypatch.setattr("stocks.views.ticker.market_live", lambda t: False)
    body = client.get("/v1/ticker/AAPL/quote", headers=AUTH).json()
    assert body["market_open"] is False
    assert body["session"] == "post" and body["pct"] == 0.012


def test_the_quote_says_which_close_its_move_starts_from(client, monkeypatch):
    monkeypatch.setattr("stocks.views.ticker.market_live", lambda t: False)
    monkeypatch.setattr(
        "stocks.views.ticker.session_quote",
        lambda t: {"price": 167.82, "pct": 0.337, "session": None,
                   "as_of": "2026-11-27", "ref_close": "2026-11-25",
                   "ref_close_note": True},
    )
    body = client.get("/v1/ticker/NVDA/quote", headers=AUTH).json()
    assert (body["ref_close"], body["ref_close_note"]) == ("2026-11-25", True)
    monkeypatch.setattr(
        "stocks.views.ticker.session_quote",
        lambda t: {"price": 1.0, "pct": 0.0, "session": None, "as_of": None},
    )
    body = client.get("/v1/ticker/NVDA/quote", headers=AUTH).json()
    assert (body["ref_close"], body["ref_close_note"]) == (None, False)


def test_the_quote_carries_the_years_range_when_the_feed_has_one(client, monkeypatch):
    """The price card's range tile reads the year off the quote row already
    fetched — no second request — and a fallback row without one leaves it
    null rather than inventing a range."""
    monkeypatch.setattr("stocks.views.ticker.market_live", lambda t: True)
    monkeypatch.setattr(
        "stocks.views.ticker.session_quote",
        lambda t: {"price": 190.0, "pct": 0.012, "session": None, "as_of": None,
                   "high_52w": 260.1, "low_52w": 164.08},
    )
    body = client.get("/v1/ticker/AAPL/quote", headers=AUTH).json()
    assert (body["high_52w"], body["low_52w"]) == (260.1, 164.08)

    monkeypatch.setattr(
        "stocks.views.ticker.session_quote",
        lambda t: {"price": 190.0, "pct": 0.012, "session": None, "as_of": None},
    )
    body = client.get("/v1/ticker/AAPL/quote", headers=AUTH).json()
    assert body["high_52w"] is None and body["low_52w"] is None


def test_an_unquotable_ticker_reads_null_not_zero(client, monkeypatch):
    monkeypatch.setattr("stocks.views.ticker.session_quote", lambda t: None)
    monkeypatch.setattr("stocks.views.ticker.market_live", lambda t: True)
    body = client.get("/v1/ticker/NOSUCH/quote", headers=AUTH).json()
    assert body["price"] is None and body["pct"] is None


def test_a_native_price_is_restated_only_when_a_base_is_asked_for(client, monkeypatch):
    """A KRW listing read by a euro account: the header must not print a bare
    number that reads as the reader's own money. Same rule as `/metrics` — no
    account dependency, and no fundamentals pull, until `?base=` asks for it."""
    monkeypatch.setattr(
        "stocks.views.ticker.session_quote",
        lambda t: {"price": 285_500.0, "pct": 0.0325, "session": None, "as_of": None},
    )
    monkeypatch.setattr("stocks.views.ticker.market_live", lambda t: True)
    fetched = []
    patch_loaders(
        monkeypatch, "fundamentals",
        lambda t: fetched.append(t) or type("F", (), {"info": {"currency": "KRW"}})(),
    )
    monkeypatch.setattr("stocks.data.fx.spot", lambda a, b: (0.00068, "2026-09-18"))

    plain = client.get("/v1/ticker/005930.KS/quote", headers=AUTH).json()
    assert plain["currency"] is None and plain["price_base"] is None
    assert fetched == [], "no base asked, no fundamentals pull either"

    body = client.get(
        "/v1/ticker/005930.KS/quote", params={"base": "eur"}, headers=AUTH
    ).json()
    assert body["currency"] == "KRW"
    assert body["price_base"] == pytest.approx(285_500.0 * 0.00068)
    assert (body["fx_rate"], body["fx_as_of"], body["base"]) == (
        0.00068, "2026-09-18", "EUR",
    )

    # Already quoted in the reader's own money: nothing to restate.
    patch_loaders(
        monkeypatch, "fundamentals",
        lambda t: type("F", (), {"info": {"currency": "USD"}})(),
    )
    same = client.get(
        "/v1/ticker/AAPL/quote", params={"base": "usd"}, headers=AUTH
    ).json()
    assert same["price_base"] is None


def test_a_quote_that_names_its_currency_needs_no_fundamentals(client, monkeypatch):
    """The quote row already says what money it is in; the fundamentals pull
    (seconds, cold) is only for a row that does not."""
    monkeypatch.setattr(
        "stocks.views.ticker.session_quote",
        lambda t: {
            "price": 285_500.0, "pct": 0.0325, "session": None, "as_of": None,
            "currency": "KRW",
        },
    )
    monkeypatch.setattr("stocks.views.ticker.market_live", lambda t: True)
    fetched = []
    patch_loaders(
        monkeypatch, "fundamentals",
        lambda t: fetched.append(t) or type("F", (), {"info": {"currency": "USD"}})(),
    )
    monkeypatch.setattr("stocks.data.fx.spot", lambda a, b: (0.00068, "2026-09-18"))

    body = client.get(
        "/v1/ticker/005930.KS/quote", params={"base": "eur"}, headers=AUTH
    ).json()
    assert body["currency"] == "KRW"
    assert body["price_base"] == pytest.approx(285_500.0 * 0.00068)
    assert fetched == []


def test_a_coin_pair_is_never_sent_to_fundamentals_for_its_currency(
    client, monkeypatch
):
    """The pair's own symbol already names its quote leg (BTC-EUR), so the
    quote route must not spend a fundamentals pull asking Yahoo what a coin's
    currency is."""
    monkeypatch.setattr(
        "stocks.views.ticker.session_quote",
        lambda t: {"price": 50_000.0, "pct": 0.01, "session": None, "as_of": None},
    )
    monkeypatch.setattr("stocks.views.ticker.market_live", lambda t: True)
    monkeypatch.setattr("stocks.views.ticker.is_crypto", lambda t: True)
    fetched = []
    patch_loaders(
        monkeypatch, "fundamentals", lambda t: fetched.append(t) or object()
    )
    body = client.get(
        "/v1/ticker/BTC-EUR/quote", params={"base": "eur"}, headers=AUTH
    ).json()
    assert body["currency"] is None and fetched == []


# ---------------------------------------------------------------------- events


@dataclass
class FakeResult:
    date: date
    eps_estimate: float | None = None
    reported_eps: float | None = None
    surprise_pct: float | None = None
    mixed_basis: bool = False

    @property
    def beat(self) -> bool | None:
        return None if self.surprise_pct is None else self.surprise_pct >= 0


def test_reported_and_upcoming_dates_are_told_apart(client, monkeypatch):
    dates = [date(2024, 2, 1), date(2024, 5, 1)]
    results = [FakeResult(date(2024, 2, 1), 1.0, 1.2, 20.0)]
    patch_loaders(monkeypatch, "earnings", lambda t: (dates, results))
    monkeypatch.setattr("stocks.api.routes.ticker.is_crypto", lambda t: False)
    monkeypatch.setattr("stocks.api.routes.ticker.is_fund", lambda t: False)

    rows = client.get("/v1/ticker/AAPL/events", headers=AUTH).json()["earnings"]
    assert [r["date"] for r in rows] == ["2024-02-01", "2024-05-01"]
    assert rows[0]["reported_eps"] == 1.2 and rows[0]["beat"] is True
    assert rows[1]["reported_eps"] is None, "a date that has not reported yet"


def test_a_fund_is_not_asked_for_a_calendar(client, monkeypatch):
    """It pays distributions and never reports, so the round trip only ever
    comes back with "no earnings dates found"."""
    called = []
    patch_loaders(monkeypatch, "earnings", lambda t: called.append(t) or ([], []))
    monkeypatch.setattr("stocks.api.routes.ticker.is_crypto", lambda t: False)
    monkeypatch.setattr("stocks.api.routes.ticker.is_fund", lambda t: True)

    assert client.get("/v1/ticker/SPY/events", headers=AUTH).json()["earnings"] == []
    assert called == []


def test_a_closed_end_fund_is_not_asked_either(client, monkeypatch):
    """Yahoo files MUA as an ordinary share, so `is_fund` says no; the
    closed-end verdict already on disk is what spares the round trip."""
    called = []
    patch_loaders(monkeypatch, "earnings", lambda t: called.append(t) or ([], []))
    monkeypatch.setattr("stocks.api.routes.ticker.is_crypto", lambda t: False)
    monkeypatch.setattr("stocks.api.routes.ticker.is_fund", lambda t: False)
    patch_loaders(monkeypatch, "is_closed_end", lambda t, fetch=True: t == "MUA")

    assert client.get("/v1/ticker/MUA/events", headers=AUTH).json()["earnings"] == []
    assert called == []


def test_a_coin_is_not_asked_either(client, monkeypatch):
    called = []
    patch_loaders(monkeypatch, "earnings", lambda t: called.append(t) or ([], []))
    monkeypatch.setattr("stocks.api.routes.ticker.is_crypto", lambda t: True)

    assert client.get("/v1/ticker/BTC-EUR/events", headers=AUTH).json()["earnings"] == []
    assert called == []


# -------------------------------------------------------------------- position


@dataclass
class FakePosition:
    ticker: str
    quantity: float
    cost_native: float
    currency: str

    @property
    def avg_cost_native(self) -> float:
        return self.cost_native / self.quantity


def test_a_ticker_this_account_does_not_hold(client, account, monkeypatch):
    """"Not held" is a different answer from "held, worth nothing"."""
    patch_loaders(monkeypatch, "native_positions", lambda db, m: {})
    body = client.get(
        "/v1/ticker/AAPL/position", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body == {
        "ticker": "AAPL", "held": False, "shares": None, "currency": None,
        "cost_native": None, "avg_cost_native": None, "base": None,
        "value": None, "weight": None, "cost_base": None, "trades": [],
        "brokers": {}, "custody": [],
    }


FILLS = (
    Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "USD", 1.0),
    Transaction("2024-03-01", "AAPL", "sell", 4, 130.0, "USD", 1.0),
    Transaction("2024-02-01", "MSFT", "buy", 5, 200.0, "USD", 1.0),
)


@pytest.fixture
def ledger(monkeypatch):
    patch_loaders(
        monkeypatch, "ledger_state", lambda *a, **k: LedgerState(list(FILLS), [], [])
    )


def test_a_closed_position_still_reports_where_it_was_entered(
    client, account, ledger, monkeypatch
):
    """The fills are the only part of a chart that was ever the reader's. A
    sold-out name keeps its markers."""
    patch_loaders(monkeypatch, "native_positions", lambda db, m: {})
    body = client.get(
        "/v1/ticker/AAPL/position", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["held"] is False
    assert [(t["action"], t["date"]) for t in body["trades"]] == [
        ("buy", "2024-01-02"),
        ("sell", "2024-03-01"),
    ]


def test_fills_are_scaled_to_todays_shares(client, account, ledger, monkeypatch):
    """Ledger prices are as-traded, Yahoo's bars are split-adjusted. Raw, a
    pre-split buy plots twenty times above the candles it belongs on."""
    patch_loaders(monkeypatch, "native_positions", lambda db, m: {})
    monkeypatch.setattr(
        "stocks.portfolio.corporate.split_factors",
        lambda txs: {"AAPL": [("2024-02-01", 4.0)]},
    )
    body = client.get(
        "/v1/ticker/AAPL/position", params={"account": EMAIL}, headers=AUTH
    ).json()
    buy = body["trades"][0]
    # Bought at 100 for 10 before a 4:1 split; today that is 25 for 40.
    assert (buy["price"], buy["quantity"]) == (25.0, 40.0)
    # The split is not after the sell, so that row is untouched.
    assert body["trades"][1]["price"] == 130.0


# An owner-shaped book: one security under two spellings across two brokers
# (DEGIRO books the ISIN, IBKR the symbol with the ISIN in its note), bought in
# lots and sold down in parts, still partly held.
ASML_ISIN = "NL0010273215"
TWO_BROKER_BOOK = (
    Transaction("2024-01-10", ASML_ISIN, "buy", 5, 600.0, "EUR", 1.0, note="degiro"),
    Transaction("2024-02-12", "ASML", "buy", 3, 650.0, "EUR", 1.0,
                note=f"ibkr {ASML_ISIN}"),
    Transaction("2024-03-15", ASML_ISIN, "sell", 2, 700.0, "EUR", 1.0, note="degiro"),
    Transaction("2024-04-02", "ASML", "sell", 1, 720.0, "EUR", 1.0,
                note=f"ibkr {ASML_ISIN}"),
    Transaction("2024-02-01", "MSFT", "buy", 5, 200.0, "USD", 1.0),
)


def test_every_buy_and_sell_reaches_the_chart_across_brokers_and_spellings(
    client, account, monkeypatch
):
    """The chart draws what this route sends, so it must send every fill of
    the security — both sides, partial sells included, whichever broker booked
    it and however that broker spelled it — and keep sending them when the
    book's pricing pass fails: a 5xx there once took every marker with it."""
    patch_loaders(
        monkeypatch, "ledger_state",
        lambda *a, **k: LedgerState(list(TWO_BROKER_BOOK), [], []),
    )
    patch_loaders(
        monkeypatch, "native_positions",
        lambda db, m: {"ASML": FakePosition("ASML", 5.0, 3150.0, "EUR")},
    )
    patch_loaders(monkeypatch, "custody", lambda db, m: {})

    def throttled(*a, **k):
        raise RuntimeError("Too Many Requests")

    patch_loaders(monkeypatch, "positions_table", throttled)
    monkeypatch.setattr(
        "stocks.portfolio.corporate.split_factors", lambda txs: {}
    )
    response = client.get(
        "/v1/ticker/ASML/position", params={"account": EMAIL}, headers=AUTH
    )
    assert response.status_code == 200
    body = response.json()
    assert body["held"] is True and body["shares"] == 5.0
    # Priced nothing, and says so with nulls rather than failing or a zero.
    assert (body["value"], body["weight"]) == (None, None)
    assert [
        (t["date"], t["action"], t["quantity"], t["price"]) for t in body["trades"]
    ] == [
        ("2024-01-10", "buy", 5.0, 600.0),
        ("2024-02-12", "buy", 3.0, 650.0),
        ("2024-03-15", "sell", 2.0, 700.0),
        ("2024-04-02", "sell", 1.0, 720.0),
    ]


def test_a_held_position_reports_native_cost_and_the_broker_split(
    client, account, monkeypatch
):
    patch_loaders(
        monkeypatch, "native_positions",
        lambda db, m: {"AAPL": FakePosition("AAPL", 10.0, 1000.0, "USD")},
    )
    patch_loaders(
        monkeypatch, "custody",
        lambda db, m: {"AAPL": {
            "Revolut": Custody("AAPL", "Revolut", 6.0, 600.0),
            "IBKR": Custody("AAPL", "IBKR", 4.0, 400.0),
        }},
    )
    patch_loaders(
        monkeypatch, "positions_table",
        lambda db, m, base: pd.DataFrame(
            {"shares": [10.0], "ccy": ["USD"], "cost": [900.0], "value": [1200.0]},
            index=pd.Index(["AAPL"], name="ticker"),
        ),
    )
    body = client.get(
        "/v1/ticker/AAPL/position", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["held"] is True
    assert (body["shares"], body["currency"]) == (10.0, "USD")
    assert body["avg_cost_native"] == 100.0, "in USD, not converted to the base"
    assert body["value"] == 1200.0 and body["weight"] == pytest.approx(1.0)
    assert body["cost_base"] == 900.0, "the basis in the base, off the same pass as value"
    assert body["brokers"] == {"Revolut": 6.0, "IBKR": 4.0}


def test_custody_marks_are_ready_to_draw_and_largest_first(
    client, account, monkeypatch
):
    """The header prints a brand mark per custodian, so the split travels
    resolved: a front end re-deriving key -> brand keeps its own copy of a
    table that changes when a broker is renamed."""
    patch_loaders(
        monkeypatch, "native_positions",
        lambda db, m: {"AAPL": FakePosition("AAPL", 10.0, 1000.0, "USD")},
    )
    patch_loaders(
        monkeypatch, "custody",
        lambda db, m: {"AAPL": {
            "manual": Custody("AAPL", "manual", 2.0, 200.0),
            "revolut": Custody("AAPL", "revolut", 8.0, 800.0),
        }},
    )
    patch_loaders(monkeypatch, "positions_table", lambda db, m, base: pd.DataFrame())
    patch_loaders(monkeypatch, "brand_logo", lambda key: f"/logo/{key}.png")
    marks = client.get(
        "/v1/ticker/AAPL/position", params={"account": EMAIL}, headers=AUTH
    ).json()["custody"]

    assert [m["broker"] for m in marks] == ["revolut", "manual"], "largest first"
    assert marks[0]["share"] == pytest.approx(0.8)
    assert marks[0]["name"] == "Revolut" and marks[0]["shares"] == 8.0
    # A hand-entered row is not a brand: its name is a translated string, and a
    # language-neutral payload has no business picking one.
    assert marks[1]["name"] == ""


@pytest.fixture
def no_fetch(monkeypatch):
    """Nothing in this file may reach Yahoo.

    Both metrics tests stub `compute_metrics`, which is the second half of the
    route — the first half still asks `loaders.fundamentals` for the raw
    payload, and that fetches. They passed only while some earlier test left
    that memo warm; the day the memo was cold the suite hung for fifteen
    minutes on a curl timeout, which is how this fixture came to exist.
    """
    patch_loaders(monkeypatch, "fundamentals", lambda ticker: object())


def test_the_grid_is_the_domain_s_nine_tiles_and_names_its_strings(
    client, monkeypatch, no_fetch
):
    """The page draws a handful of KPIs, not all 23. Which handful is a domain
    decision, served from here, and the labels travel as i18n key NAMES —
    translating here would give this API a language."""
    from stocks.analysis.fundamentals import FUNDAMENTAL_TILES

    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"currency": "USD", "pe_ttm": 30.0},
    )
    body = client.get("/v1/ticker/AAPL/metrics", headers=AUTH).json()
    assert [tile["key"] for tile in body["grid"]] == [t.key for t in FUNDAMENTAL_TILES]
    assert body["grid"][0]["label_key"].startswith("ticker.kpi_")
    assert len(body["kpis"]) > len(body["grid"]), "kpis is the whole table"
    # Nothing translated, and nothing converted until somebody asks.
    assert body["market_cap_base"] is None and body["base"] is None


def test_the_grid_is_read_at_the_price_the_caller_quotes(monkeypatch, no_fetch):
    """Prod 2026-11-09: ticker_details quoted NVDA at 178.25 over a grid priced
    at 173.97, the cached fundamentals pull's price. Given the quote, every
    price-bound KPI moves to it; the business figures stay."""
    from stocks.api.routes import ticker as routes

    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"currency": "USD", "price": 100.0, "pe_ttm": 30.0,
                     "roe": 0.25},
    )
    kpis = {k.key: k.value for k in routes.metrics_at("AAPL", price=110.0).kpis}
    assert kpis["price"] == 110.0
    assert kpis["pe_ttm"] == pytest.approx(33.0)
    assert kpis["roe"] == 0.25
    # No price given: the pull's own.
    assert {k.key: k.value for k in routes.metrics_at("AAPL").kpis}["price"] == 100.0


def test_a_dollar_market_cap_is_restated_only_when_a_base_is_asked_for(
    client, monkeypatch, no_fetch
):
    """The one figure on that grid that belongs to the reader rather than the
    company. It is a query parameter and not an account dependency: every other
    number here is the company's, and a token-holding script names nobody."""
    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"currency": "USD", "market_cap": 2_000_000_000.0},
    )
    monkeypatch.setattr("stocks.data.fx.spot", lambda a, b: (0.9, "2026-09-18"))

    plain = client.get("/v1/ticker/AAPL/metrics", headers=AUTH).json()
    assert plain["market_cap_base"] is None, "no base asked, no conversion"

    body = client.get(
        "/v1/ticker/AAPL/metrics", params={"base": "eur"}, headers=AUTH
    ).json()
    assert body["market_cap_base"] == pytest.approx(1_800_000_000.0)
    assert (body["fx_rate"], body["fx_as_of"], body["base"]) == (0.9, "2026-09-18", "EUR")
    assert body["market_cap_base_formatted"], "formatted server-side, printed as-is"

    # A company already quoting in the reader's money is not converted twice.
    same = client.get(
        "/v1/ticker/AAPL/metrics", params={"base": "usd"}, headers=AUTH
    ).json()
    assert same["market_cap_base"] is None

    assert client.get(
        "/v1/ticker/AAPL/metrics", params={"base": "XYZ"}, headers=AUTH
    ).status_code == 422


def test_the_alert_editor_is_offered_the_domain_s_own_field_table(client):
    """`/alert-types` is what stops a client inventing a rule shape. A type
    added to the domain has to reach both editors without either being
    edited, and a field list copied into one of them does not."""
    from stocks.config import ALERT_FORMS

    forms = client.get("/v1/alert-types", headers=AUTH).json()["forms"]
    assert [f["type"] for f in forms] == [f.type for f in ALERT_FORMS]
    by_type = {f["type"]: f for f in forms}
    assert by_type["above"]["field"] == "price"
    assert by_type["drawdown"] == {
        "type": "drawdown", "field": "pct", "default": 5.0, "window": None,
    }
    # The ones that ask for no number at all still carry their lookback.
    assert by_type["sma_cross"]["field"] is None
    assert by_type["sma_cross"]["window"] == 50


def test_an_unpriced_holding_keeps_its_shares_and_loses_only_its_value(
    client, account, monkeypatch
):
    """A throttled price pass must not turn a real position into a zero."""
    patch_loaders(
        monkeypatch, "native_positions",
        lambda db, m: {"AAPL": FakePosition("AAPL", 10.0, 1000.0, "USD")},
    )
    patch_loaders(monkeypatch, "custody", lambda db, m: {})
    patch_loaders(
        monkeypatch, "positions_table",
        lambda db, m, base: pd.DataFrame(
            {"shares": [10.0], "ccy": ["USD"], "cost": [900.0],
             "value": [float("nan")]},
            index=pd.Index(["AAPL"], name="ticker"),
        ),
    )
    body = client.get(
        "/v1/ticker/AAPL/position", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["shares"] == 10.0 and body["cost_native"] == 1000.0
    assert body["value"] is None and body["weight"] is None


# ------------------------------------------------------------ comps suggestions


def test_peers_are_suggestions_with_names_where_the_sec_map_has_them(
    client, monkeypatch
):
    from stocks.data import spark

    patch_loaders(monkeypatch, "peer_groups", lambda t: (("MSFT", "NOKIA.HE"), ()))
    patch_loaders(
        monkeypatch, "sec_title", lambda t: "Microsoft Corp" if t == "MSFT" else None
    )
    monkeypatch.setattr(spark, "names", lambda symbols: {})
    body = client.get("/v1/ticker/AAPL/peers", headers=AUTH).json()
    assert body["related"] == [
        {"ticker": "MSFT", "name": "Microsoft Corp", "source": "rival"},
        # Not a US filer and Yahoo would not say: a bare symbol, never a guess.
        {"ticker": "NOKIA.HE", "name": "", "source": "rival"},
    ]


def test_a_peer_only_yahoo_names_is_named_in_one_request(client, monkeypatch):
    """Sony's peers are Tokyo listings no SEC map knows. Bare, the list read
    "7974.T", "8306.T"; spark names twenty in one request."""
    from stocks.data import profiles, spark

    asked: list[list[str]] = []

    def names(symbols):
        asked.append(list(symbols))
        return {"7974.T": "Nintendo Co., Ltd.", "8306.T": "Mitsubishi UFJ"}

    patch_loaders(
        monkeypatch, "peer_groups", lambda t: (("7974.T",), ("8306.T", "ZZ.T"))
    )
    patch_loaders(monkeypatch, "sec_title", lambda t: None)
    monkeypatch.setattr(profiles, "known", lambda t: None)
    monkeypatch.setattr(spark, "names", names)
    body = client.get("/v1/ticker/6758.T/peers", headers=AUTH).json()
    assert body["related"] == [
        {"ticker": "7974.T", "name": "Nintendo Co., Ltd.", "source": "rival"},
        {"ticker": "8306.T", "name": "Mitsubishi UFJ", "source": "watched"},
        {"ticker": "ZZ.T", "name": "", "source": "watched"},
    ]
    assert asked == [["7974.T", "8306.T", "ZZ.T"]]
    # Learned once: asked again, only the one nobody named goes back out.
    client.get("/v1/ticker/6758.T/peers", headers=AUTH)
    assert asked[-1] == ["ZZ.T"]
    assert loaders.learned_name("7974.T") == "Nintendo Co., Ltd."


def test_a_coin_is_never_suggested_as_a_comparable(client, monkeypatch):
    """The comps table ranks on KPIs a coin has none of."""
    patch_loaders(monkeypatch, "peer_groups", lambda t: ((), ("BTC-EUR", "MSFT")))
    patch_loaders(monkeypatch, "sec_title", lambda t: None)
    body = client.get("/v1/ticker/AAPL/peers", headers=AUTH).json()
    assert [p["ticker"] for p in body["related"]] == ["MSFT"]


def test_no_suggestions_is_an_empty_list_not_a_failure(client, monkeypatch):
    patch_loaders(monkeypatch, "peer_groups", lambda t: ((), ()))
    assert client.get("/v1/ticker/ZZQQ/peers", headers=AUTH).json()["related"] == []


# ------------------------------------------------------ identity and reference


def test_the_profile_prints_the_resolved_symbol_not_the_stored_label(
    client, account, monkeypatch
):
    """A holding the ledger keeps as an ISIN has to read as its ticker in the
    header. The ledger and every link keep the original string."""
    patch_loaders(monkeypatch, "display_symbol", lambda t: "NOW")
    patch_loaders(monkeypatch, "company_name", lambda t, w: "ServiceNow, Inc.")
    patch_loaders(monkeypatch, "logo", lambda t: "/app/static/logos/NOW.png")
    body = client.get(
        "/v1/ticker/US81762P1021/profile", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["ticker"] == "US81762P1021"
    assert body["symbol"] == "NOW"
    assert body["name"] == "ServiceNow, Inc."


def test_a_name_no_source_knows_comes_back_empty_never_invented(
    client, account, monkeypatch
):
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    patch_loaders(monkeypatch, "company_name", lambda t, w: None)
    patch_loaders(monkeypatch, "listing_name", lambda t: None)
    patch_loaders(monkeypatch, "logo", lambda t: None)
    body = client.get(
        "/v1/ticker/ZZQQ/profile", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert (body["name"], body["logo"]) == ("", None)


def test_a_listing_only_yahoo_names_still_gets_its_name(
    client, account, monkeypatch
):
    """"005930.KS" alone does not say Samsung: no local source names a non-US
    listing nobody holds, so the header asks Yahoo for it."""
    from stocks.data import fetch, profiles

    monkeypatch.setattr(profiles, "known", lambda t: None)
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    patch_loaders(monkeypatch, "company_name", lambda t, w: None)
    patch_loaders(monkeypatch, "logo", lambda t: None)
    monkeypatch.setattr(
        fetch,
        "info",
        lambda t: {"quoteType": "EQUITY", "longName": "Samsung Electronics Co., Ltd."},
    )
    body = _profile(client, "005930.KS")
    assert (body["name"], body["found"]) == ("Samsung Electronics Co., Ltd.", True)


def test_a_refused_name_lookup_leaves_the_header_on_its_symbol(
    client, account, monkeypatch
):
    from stocks.data import fetch, profiles

    def refused(t):
        raise RuntimeError("Too Many Requests")

    monkeypatch.setattr(profiles, "known", lambda t: None)
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    patch_loaders(monkeypatch, "company_name", lambda t, w: None)
    patch_loaders(monkeypatch, "logo", lambda t: None)
    monkeypatch.setattr(fetch, "info", refused)
    assert _profile(client, "2330.TW")["name"] == ""


def test_a_closed_end_fund_profiles_as_a_fund(client, account, monkeypatch):
    """What sends the page to the fund layout instead of empty company
    fundamentals — MUA's quote type says EQUITY."""
    from stocks.data import funds

    funds.remember("MUA", "EQUITY")
    funds.remember("AAPL", "EQUITY")
    patch_loaders(monkeypatch, "is_closed_end", lambda t, fetch=True: t == "MUA")
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    patch_loaders(monkeypatch, "company_name", lambda t, w: "BlackRock MuniAssets")
    patch_loaders(monkeypatch, "logo", lambda t: None)
    fund = client.get(
        "/v1/ticker/MUA/profile", params={"account": EMAIL}, headers=AUTH
    ).json()
    company = client.get(
        "/v1/ticker/AAPL/profile", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert (fund["is_fund"], fund["asset"]) == (True, "closed_end")
    assert (company["is_fund"], company["asset"]) == (False, "stock")


def _profile(client, ticker):
    return client.get(
        f"/v1/ticker/{ticker}/profile", params={"account": EMAIL}, headers=AUTH
    ).json()


@pytest.fixture
def bare_header(monkeypatch):
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    patch_loaders(monkeypatch, "company_name", lambda t, w: "")
    patch_loaders(monkeypatch, "listing_name", lambda t: None)
    patch_loaders(monkeypatch, "logo", lambda t: None)


def test_the_profile_says_what_kind_of_asset_the_page_is_about(
    client, account, bare_header, monkeypatch
):
    """The header's label and the layout under it both read `asset`; an
    index and a coin are told apart without asking anyone."""
    from stocks.data import funds
    from stocks.data.funds import FundProfile

    funds.remember("XEON.DE", "ETF")
    patch_loaders(
        monkeypatch, "fund_profile",
        lambda t: FundProfile(
            ticker=t,
            name="Xtrackers II EUR Overnight Rate Swap UCITS ETF 1C",
            quote_type="ETF",
        ),
    )
    xeon = _profile(client, "XEON.DE")
    assert (xeon["asset"], xeon["is_fund"]) == ("money_market", True)
    index = _profile(client, "^GSPC")
    assert (index["asset"], index["is_fund"], index["is_crypto"]) == (
        "index",
        False,
        False,
    )
    coin = _profile(client, "BTC-EUR")
    assert (coin["asset"], coin["is_crypto"]) == ("crypto", True)


def test_an_unknown_quote_type_keeps_the_company_layout(client, account, bare_header):
    """A failed lookup must never cost a company its fundamentals."""
    body = _profile(client, "ZZQQ")
    assert (body["asset"], body["is_fund"]) == ("stock", False)


def test_a_symbol_yahoo_has_never_heard_of_is_not_found(
    client, account, bare_header, monkeypatch
):
    """What stops the page drawing a column of empty cards for a typo."""
    patch_loaders(monkeypatch, "listed", lambda t: False)
    body = _profile(client, "DIGITALOCE")
    assert (body["found"], body["asset"]) == (False, None)


def test_a_feed_that_could_not_tell_is_not_a_missing_company(
    client, account, bare_header, monkeypatch
):
    """A throttled Yahoo answers None, and a real company must still get its
    page — only a sure "no" counts."""
    patch_loaders(monkeypatch, "listed", lambda t: None)
    assert _profile(client, "AAPL")["found"] is True


def test_a_name_or_a_row_in_the_book_keeps_an_unquoted_symbol_found(
    client, account, bare_header, monkeypatch
):
    """A delisted line held at cost is still somebody's position."""
    from stocks.portfolio import ledger
    from stocks.portfolio.ledger import Transaction

    patch_loaders(monkeypatch, "listed", lambda t: False)
    ledger.add(Transaction("2024-01-02", "GONE", "buy", 1, 10.0), path=account.db)
    assert _profile(client, "GONE")["found"] is True
    patch_loaders(monkeypatch, "company_name", lambda t, w: "Named Corp")
    assert _profile(client, "NAMED")["found"] is True


def test_listed_needs_both_a_clean_empty_profile_and_no_bars(monkeypatch):
    from stocks.data import fetch

    monkeypatch.setattr(fetch, "info", lambda t: {"trailingPegRatio": None})
    patch_loaders(monkeypatch, "price_bars", lambda t, label: pd.DataFrame())
    assert loaders.listed("ZZZZQQ") is False

    def throttled(t):
        raise RuntimeError("Too Many Requests")

    monkeypatch.setattr(fetch, "info", throttled)
    assert loaders.listed("ZZZZQQ") is None
    monkeypatch.setattr(fetch, "info", lambda t: {"quoteType": "EQUITY"})
    assert loaders.listed("ZZZZQQ") is True


def test_the_profile_is_keyed_to_the_asking_account(client, account, monkeypatch):
    """A name someone set by hand on their own list must not render for
    another account, so the watchlist path is an argument, not a lookup."""
    asked = []
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    patch_loaders(monkeypatch, "logo", lambda t: None)
    patch_loaders(
        monkeypatch, "company_name", lambda t, w: asked.append(w) or "Apple"
    )
    client.get("/v1/ticker/AAPL/profile", params={"account": EMAIL}, headers=AUTH)
    assert asked == [str(account.watchlist)]


def test_a_coin_gets_asset_stats_instead_of_fundamentals(client, monkeypatch):
    patch_loaders(
        monkeypatch, "crypto_info",
        lambda t: {
            "marketCap": 1.2e12,
            "volume24Hr": 3.4e10,
            "circulatingSupply": 19_700_000,
            "fiftyTwoWeekHigh": 108000.0,
            "fiftyTwoWeekLow": 49000.0,
        },
    )
    body = client.get("/v1/ticker/BTC-EUR/crypto", headers=AUTH).json()
    assert body["quote"] == "EUR"
    assert body["market_cap"] == 1.2e12
    assert body["circulating_supply"] == 19_700_000


def test_asking_a_share_for_coin_stats_is_empty_rather_than_an_error(client):
    """A client that asks is not making a mistake it should be punished for."""
    body = client.get("/v1/ticker/AAPL/crypto", headers=AUTH).json()
    assert body["market_cap"] is None and body["ticker"] == "AAPL"


def test_every_kpi_says_where_it_loads_from_and_where_to_verify_it(client):
    """The verification hierarchy is a claim this project makes about its own
    numbers; a client repeating it from memory is how it goes stale."""
    kpis = client.get("/v1/kpi-sources", headers=AUTH).json()["kpis"]
    assert len(kpis) > 10
    assert all(row["loader"] and row["verify"] for row in kpis)
    assert {row["level"] for row in kpis} <= {"fact", "consensus", "derived"}


def test_fills_are_found_under_the_label_the_position_is_built_on(
    client, account, monkeypatch
):
    """A book fed by two brokers spells one holding two ways — DEGIRO books
    under the ISIN, IBKR under the symbol. Positions already unify them, so a
    chart keyed on the raw ledger shows no entry for a position you hold."""
    patch_loaders(monkeypatch, "native_positions", lambda db, m: {})
    patch_loaders(
        monkeypatch, "ledger_state",
        lambda *a, **k: LedgerState(
            [
                Transaction(
                    "2024-01-02", "US00724F1012", "buy", 5, 500.0, "USD", 1.0,
                    note="ISIN US00724F1012",
                ),
                Transaction(
                    "2024-06-01", "ADBE", "buy", 3, 450.0, "USD", 1.0,
                    note="ISIN US00724F1012",
                ),
            ],
            [],
            [],
        ),
    )
    body = client.get(
        "/v1/ticker/ADBE/position", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert [t["date"] for t in body["trades"]] == ["2024-01-02", "2024-06-01"]


def test_a_dollar_buy_charted_off_a_euro_listing_is_restated_onto_its_axis(
    client, account, monkeypatch
):
    """Revolut's ASML is the dollar ADR, aliased to the euro ASML.AS whose bars
    the chart draws. Basis, average and fills come back in euros — each at its
    own trade date's rate — so the average-cost line and the buy markers sit on
    the chart instead of an FX gap away from it."""
    book = [
        Transaction("2024-10-24", "ASML", "buy", 2, 720.0, "USD", 0.0),
        Transaction("2025-11-13", "ASML", "buy", 1, 690.0, "USD", 0.0),
    ]
    rates = {"2024-10-24": 0.9, "2025-11-13": 0.86}
    patch_loaders(monkeypatch, "ledger_state", lambda *a, **k: LedgerState(book, [], []))
    patch_loaders(
        monkeypatch, "native_positions",
        lambda db, m: {"ASML": FakePosition("ASML", 3.0, 2130.0, "USD")},
    )
    patch_loaders(monkeypatch, "custody", lambda db, m: {})
    patch_loaders(monkeypatch, "positions_table", lambda db, m, base: pd.DataFrame())
    monkeypatch.setattr("stocks.portfolio.corporate.split_factors", lambda txs: {})
    monkeypatch.setattr(
        "stocks.data.listing._lookup", lambda t: {"ASML": "EUR"}.get(t)
    )
    monkeypatch.setattr(
        "stocks.data.fx.rate_on", lambda day, ccy, base: rates[str(day)]
    )
    body = client.get(
        "/v1/ticker/ASML/position", params={"account": EMAIL}, headers=AUTH
    ).json()
    assert body["currency"] == "EUR"
    assert body["cost_native"] == pytest.approx(1440 * 0.9 + 690 * 0.86)
    assert body["avg_cost_native"] == pytest.approx((1440 * 0.9 + 690 * 0.86) / 3)
    assert [t["price"] for t in body["trades"]] == pytest.approx(
        [720 * 0.9, 690 * 0.86]
    )


def test_a_bank_gets_the_bank_grid_with_its_rivals_middle(client, monkeypatch):
    """The grid follows the lens, and each tile carries the scan's middle."""
    from types import SimpleNamespace

    from stocks.analysis import sectors

    bank = {"currency": "USD", "quote_type": "EQUITY",
            "industry": "Banks - Diversified", "pe_ttm": 14.0, "pb": 2.5}
    rivals = [
        {"ticker": f"B{i}", "industry": "Banks - Diversified", "pe_ttm": pe, "pb": pb}
        for i, (pe, pb) in enumerate([(10, 1.0), (12, 1.4), (13, 1.6), (11, 1.2),
                                      (12.5, 1.5)])
    ]
    scan = sectors.SectorScan("Financial Services", "2026-10-19",
                              tuple(r["ticker"] for r in rivals), tuple(rivals), {}, ())
    monkeypatch.setattr("stocks.views.ticker.compute_metrics", lambda raw: bank)
    patch_loaders(monkeypatch, "sector_scans", lambda: {scan.sector: scan})
    patch_loaders(
        monkeypatch, "fundamentals",
        lambda ticker: SimpleNamespace(info={"sector": "Financial Services"}),
    )
    body = client.get("/v1/ticker/JPM/metrics", headers=AUTH).json()

    assert body["lens"] == "financial"
    keys = [tile["key"] for tile in body["grid"]]
    assert "ptbv" in keys and "ev_ebitda" not in keys
    assert body["peers"] == {"kind": "industry", "name": "Banks - Diversified",
                             "count": 5}
    by = {kpi["key"]: kpi for kpi in body["kpis"]}
    assert by["pe_ttm"]["peer_band"][1] == pytest.approx(12.0)
    assert by["ptbv"]["peer_band"] is None, "no rival reports it"
    assert body["cautions"] == [] and body["normal_pe"] is None


def test_the_grid_carries_the_reviews_verdict_and_the_reported_pe(client, monkeypatch):
    """The ticker page reads the company as the Review page's outside rows do,
    and a P/E taken off normalized income keeps the reported one beside it."""
    from types import SimpleNamespace

    from stocks.analysis import review

    alphabet = {"currency": "USD", "quote_type": "EQUITY",
                "industry": "Internet Content & Information", "pe_ttm": 31.6,
                "pe_ttm_reported": 16.1, "pe_fwd": 20.8, "roic": 0.3,
                "op_margin": 0.33, "fcf_yield": 0.02, "moat": 80.0}
    monkeypatch.setattr("stocks.views.ticker.compute_metrics", lambda raw: alphabet)
    patch_loaders(monkeypatch, "sector_scans", lambda: {})
    patch_loaders(
        monkeypatch, "fundamentals",
        lambda ticker: SimpleNamespace(info={"sector": "Communication Services"}),
    )
    body = client.get("/v1/ticker/GOOGL/metrics", headers=AUTH).json()

    want = review.judge_candidate(alphabet, kind="stock")
    assert body["judged"]["verdict"] == want.verdict
    assert body["judged"]["reasons"] == list(want.reasons)
    assert body["judged"]["quality"] == pytest.approx(want.quality)
    assert body["reported_pe"] == pytest.approx(16.1)

    fund = {"currency": "USD", "quote_type": "ETF", "pe_ttm": 25.0}
    monkeypatch.setattr("stocks.views.ticker.compute_metrics", lambda raw: fund)
    body = client.get("/v1/ticker/SPY/metrics", headers=AUTH).json()
    assert body["judged"] is None and body["reported_pe"] is None


# ---------------------------------------------------------------- entry fit


def _entry(account, rules):
    import json

    account.prefs.write_text(json.dumps({"entry_criteria": {"rules": rules}}))


def test_entry_fit_reads_the_checklist_on_the_company(client, account, monkeypatch):
    monkeypatch.setattr("stocks.api.routes.ticker.is_fund", lambda t: False)
    patch_loaders(monkeypatch, "review_metrics",
                  lambda t: {"op_margin": 0.30, "pe_fwd": 35.0})
    _entry(account, [{"rule": "op_margin_min", "level": 20},
                     {"rule": "pe_fwd_max", "level": 25},
                     {"rule": "fcf_yield_min", "level": 3}])
    r = client.get("/v1/ticker/aapl/entry", params={"account": EMAIL}, headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["ticker"], body["set"]) == ("AAPL", True)
    assert (body["met"], body["failed"], body["unknown"], body["total"]) == (1, 1, 1, 3)
    # The catalog's order, whatever order they were written in.
    assert [(line["rule"], line["state"]) for line in body["lines"]] == [
        ("op_margin_min", "pass"), ("fcf_yield_min", "unknown"), ("pe_fwd_max", "fail")]


def test_entry_fit_reads_the_multiples_at_the_headers_price(
    client, account, monkeypatch
):
    """A forward P/E of 25 at last night's 100 is 27.5 at the 110 the header
    prints: the checklist fails on the price the reader sees."""
    monkeypatch.setattr("stocks.api.routes.ticker.is_fund", lambda t: False)
    patch_loaders(monkeypatch, "review_metrics",
                  lambda t: {"price": 100.0, "pe_fwd": 25.0})
    patch_loaders(monkeypatch, "quotes", lambda tickers: {"AAPL": {"price": 110.0}})
    _entry(account, [{"rule": "pe_fwd_max", "level": 26}])
    body = client.get("/v1/ticker/aapl/entry", params={"account": EMAIL},
                      headers=AUTH).json()
    assert [(line["rule"], line["state"]) for line in body["lines"]] == [
        ("pe_fwd_max", "fail")]
    assert body["lines"][0]["value"] == pytest.approx(27.5)


def test_entry_fit_is_unset_without_a_checklist(client, account):
    r = client.get("/v1/ticker/AAPL/entry", params={"account": EMAIL}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["set"] is False and r.json()["lines"] == []


def test_a_fund_has_no_fundamentals_to_check(client, account, monkeypatch):
    monkeypatch.setattr("stocks.api.routes.ticker.is_fund", lambda t: True)
    _entry(account, [{"rule": "op_margin_min", "level": 20}])
    r = client.get("/v1/ticker/VWCE.DE/entry", params={"account": EMAIL}, headers=AUTH)
    assert r.json()["set"] is True and r.json()["total"] == 0


def _closes(monkeypatch, quote):
    """`chat.book.market_close` answering `quote` for every name and day."""
    asked = []

    def market_close(ticker, day, currency):
        asked.append((ticker, day, currency))
        return quote

    monkeypatch.setattr("stocks.chat.book.market_close", market_close)
    return asked


def test_a_price_the_name_never_traded_near_does_not_fit(client, monkeypatch):
    """70.004 typed for a 75 stock: the hand-entry form is told before booking."""
    asked = _closes(monkeypatch, (74.68, 1.0))
    body = client.get(
        "/v1/ticker/BYD/price-check",
        params={"day": "2026-11-20", "price": 70004.68, "currency": "usd"},
        headers=AUTH,
    ).json()
    assert body == {"fits": False, "close": 74.68}
    assert asked == [("BYD", "2026-11-20", "USD")]


def test_a_price_near_the_close_fits_and_a_pre_split_one_too(client, monkeypatch):
    _closes(monkeypatch, (74.68, 1.0))
    params = {"day": "2026-11-20", "price": 76.1, "currency": "USD"}
    assert client.get("/v1/ticker/BYD/price-check", params=params, headers=AUTH).json()[
        "fits"
    ] is True
    # A 4:1 split since: the fill was four times today's scale, and that fits.
    _closes(monkeypatch, (50.0, 4.0))
    body = client.get(
        "/v1/ticker/AAPL/price-check",
        params={"day": "2020-01-02", "price": 300, "currency": "USD"},
        headers=AUTH,
    ).json()
    assert body == {"fits": True, "close": 200.0}


def test_a_market_that_cannot_say_lets_any_price_through(client, monkeypatch):
    _closes(monkeypatch, None)
    params = {"day": "2026-11-20", "price": 70004.68, "currency": "USD"}
    body = client.get("/v1/ticker/BYD/price-check", params=params, headers=AUTH).json()
    assert body == {"fits": None, "close": None}

    def broken(ticker, day, currency):
        raise RuntimeError("offline")

    monkeypatch.setattr("stocks.chat.book.market_close", broken)
    body = client.get("/v1/ticker/BYD/price-check", params=params, headers=AUTH).json()
    assert body["fits"] is None


def test_without_a_price_only_the_close_comes_back(client, monkeypatch):
    """The form fills a past day's price in with it, splits undone."""
    _closes(monkeypatch, (50.0, 4.0))
    r = client.get("/v1/ticker/AAPL/price-check",
                   params={"day": "2020-01-02", "currency": "USD"}, headers=AUTH)
    assert r.json() == {"fits": None, "close": 200.0}


def test_a_price_check_needs_a_real_price_a_day_and_a_currency(client):
    bad = [
        {"day": "2026-11-20", "price": 0, "currency": "USD"},
        {"day": "yesterday", "price": 10, "currency": "USD"},
        {"day": "2026-11-20", "price": 10, "currency": "dollars"},
    ]
    for params in bad:
        r = client.get("/v1/ticker/BYD/price-check", params=params, headers=AUTH)
        assert r.status_code == 422, params


# ------------------------------------------------- the live price on every card


def test_at_live_rescales_the_priced_figures_to_the_quote():
    """Prod 2026-11-23: NVDA header 167.82, DCF/analysts/comparables 125.53 —
    the hours-old fundamentals pull's price. `at_live` moves the price-bound
    figures to the quote and leaves the business ones."""
    from stocks.views.ticker import at_live

    got = at_live({"price": 100.0, "pe_ttm": 30.0, "roe": 0.25}, 110.0)
    assert got["price"] == 110.0
    assert got["pe_ttm"] == pytest.approx(33.0)
    assert got["roe"] == 0.25


def test_at_live_keeps_the_pull_when_the_quote_is_missing_or_a_unit_slip():
    from stocks.views.ticker import at_live

    pulled = {"price": 100.0, "pe_ttm": 30.0}
    assert at_live(pulled, None) is pulled, "no quote, the pull's own"
    assert at_live(pulled, 0.0) is pulled
    assert at_live({"pe_ttm": 30.0}, 110.0) == {"pe_ttm": 30.0}, "nothing to scale"
    # Pence against pounds: ~100x apart is a unit, not a move.
    assert at_live(pulled, 10_000.0) is pulled


def test_the_dcf_upside_is_read_against_the_live_quote(monkeypatch, no_fetch):
    from stocks.analysis.dcf import Dcf
    from stocks.views import ticker as view

    seen = {}

    def fake_compute(raw, metrics):
        seen.update(metrics)
        return Dcf(ticker="NVDA", price=metrics["price"], value=150.0,
                   upside=150.0 / metrics["price"] - 1)

    monkeypatch.setattr("stocks.views.ticker.dcf_model.compute", fake_compute)
    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"currency": "USD", "price": 125.53, "pe_ttm": 40.0},
    )
    patch_loaders(monkeypatch, "quotes", lambda tickers: {"NVDA": {"price": 167.82}})
    out = view.dcf("nvda")
    assert seen["price"] == 167.82
    assert out.price == 167.82
    assert out.upside == pytest.approx(150.0 / 167.82 - 1)


def test_the_analysts_targets_are_measured_from_the_live_quote(monkeypatch):
    from stocks.data.estimates import Consensus
    from stocks.views import ticker as view

    patch_loaders(monkeypatch, "estimates", lambda t: object())
    patch_loaders(monkeypatch, "quotes", lambda tickers: {"NVDA": {"price": 168.0}})
    monkeypatch.setattr(
        "stocks.views.ticker.consensus",
        lambda raw: Consensus(ticker="NVDA", price=125.53, target_mean=210.0,
                              target_median=200.0),
    )
    monkeypatch.setattr("stocks.views.ticker.rating_trend", lambda raw, today: [])
    monkeypatch.setattr("stocks.views.ticker.eps_revisions", lambda raw: [])
    monkeypatch.setattr("stocks.views.ticker.target_dispersion", lambda c: None)
    monkeypatch.setattr("stocks.views.ticker._rating_changes_or_none", lambda t: [])
    monkeypatch.setattr("stocks.views.ticker._quote_currency", lambda t: "USD")
    out = view.analysts("NVDA")
    assert out.price == 168.0
    assert out.targets is not None
    assert out.targets.upside_mean == pytest.approx(210.0 / 168.0 - 1)
    assert out.targets.upside_median == pytest.approx(200.0 / 168.0 - 1)


# ------------------------------------------- compare: from the book's first day


def _daily(start: str, end: str) -> pd.Series:
    days = pd.bdate_range(start, end)
    return pd.Series(range(1, len(days) + 1), index=days, dtype=float)


def test_compare_opens_on_the_book_s_first_day_for_an_old_listing():
    """Prod 2026-11-23: NVDA (listed 1999) said "Cotiza desde el jun 21,
    después de tu primer día" — the max history was coarsened to weeks before
    the cut, so the first bucket sat after the book's first day."""
    from stocks.api.routes.ticker import _since_axis

    df, later = _since_axis(
        _daily("1999-01-22", "2026-11-20"), pd.Timestamp("2021-06-14")
    )
    assert later is False
    assert df.index[0].normalize() == pd.Timestamp("2021-06-14")


def test_a_weekend_first_buy_is_not_a_late_listing():
    from stocks.api.routes.ticker import _since_axis

    df, later = _since_axis(
        _daily("2010-01-04", "2026-11-20"), pd.Timestamp("2021-06-12")
    )
    assert later is False
    assert df.index[0].normalize() == pd.Timestamp("2021-06-14"), "the Monday"


def test_a_name_listed_after_the_book_started_says_so():
    from stocks.api.routes.ticker import _since_axis

    df, later = _since_axis(
        _daily("2023-03-01", "2026-11-20"), pd.Timestamp("2021-06-14")
    )
    assert later is True
    assert df.index[0].normalize() == pd.Timestamp("2023-03-01")
    empty, none_later = _since_axis(None, pd.Timestamp("2021-06-14"))
    assert empty.empty and none_later is False


# -------------------------------------------------------------------- reaction


def test_reaction_pairs_each_report_with_its_move(client, monkeypatch):
    """Newest first, the future date left out, and a mixed-basis surprise null."""
    results = [
        FakeResult(date(2024, 2, 1), 1.0, 1.2, 20.0),
        FakeResult(date(2024, 5, 1), 1.0, 0.9, -10.0),
        FakeResult(date(2099, 1, 1)),
        FakeResult(date(2024, 8, 1), 1.0, 3.0, 200.0, mixed_basis=True),
    ]
    patch_loaders(monkeypatch, "earnings", lambda t: ([], results))
    patch_loaders(
        monkeypatch,
        "earnings_reactions",
        lambda t, days: {date(2024, 2, 1): (4.0, 6.0), date(2024, 5, 1): (-3.0, None)},
    )
    monkeypatch.setattr("stocks.api.routes.ticker.is_fund", lambda t: False)

    rows = client.get("/v1/ticker/AAPL/reaction", headers=AUTH).json()["rows"]
    assert [r["date"] for r in rows] == ["2024-08-01", "2024-05-01", "2024-02-01"]
    assert rows[0]["surprise_pct"] is None and rows[0]["move_pct"] is None
    assert rows[1]["move_pct"] == -3.0 and rows[1]["kept_pct"] is None
    assert rows[2]["move_pct"] == 4.0 and rows[2]["kept_pct"] == 6.0


def test_a_fund_has_no_reaction(client, monkeypatch):
    patch_loaders(monkeypatch, "earnings", lambda t: pytest.fail("asked"))
    monkeypatch.setattr("stocks.api.routes.ticker.is_fund", lambda t: True)
    assert client.get("/v1/ticker/SPY/reaction", headers=AUTH).json()["rows"] == []


def test_a_london_yield_is_pounds_over_pounds(client, monkeypatch):
    """The price is quoted in pence and the payments are kept in pounds: 14.8p
    a year on a 530p share yields 2.79%, not 0.03% and not nothing."""
    from types import SimpleNamespace

    from stocks.data.dividends import DividendHistory

    last = date.today().replace(day=1).isoformat()
    history = DividendHistory("TSCO.L", ((last, 0.148),), "GBP")
    patch_loaders(monkeypatch, "dividend_histories", lambda t: {"TSCO.L": history})
    patch_loaders(
        monkeypatch, "fundamentals",
        lambda t: SimpleNamespace(info={"currentPrice": 530.0, "currency": "GBp"}),
    )
    body = client.get("/v1/ticker/TSCO.L/dividend", headers=AUTH).json()
    assert body["currency"] == "GBP" and body["ttm"] == 0.148
    assert body["yield_pct"] == pytest.approx(0.148 / 5.30 * 100)
