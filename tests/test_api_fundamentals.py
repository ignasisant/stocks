"""KPIs, statements, valuation history, moat, insiders, funds and comps.

The arithmetic behind each of these has its own suite in `tests/` already, and
repeating it here would test `analysis/` twice. What is tested is the promise
the HTTP layer adds: that provenance travels with the number, that "we could not
compute this" is null rather than zero, and that "nobody covers this name" is
told apart from "nothing happened".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import loaders
from stocks.api.app import app as fastapi_app
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@dataclass
class FakeRaw:
    """What `fetch_fundamentals` hands back, reduced to what these routes read."""

    ticker: str = "AAPL"
    info: dict | None = None
    income: pd.DataFrame | None = None
    income_q: pd.DataFrame | None = None

    def __post_init__(self):
        if self.info is None:
            self.info = {"currency": "USD", "longName": "Apple Inc"}


# ------------------------------------------------------------------- the KPI grid


def test_every_kpi_carries_where_it_came_from(client, monkeypatch):
    """`level` is the difference between a filed number and a forecast. A grid
    that prints them alike is how consensus wears a filing's authority."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"ticker": "AAPL", "currency": "USD", "pe_ttm": 28.4},
    )
    kpis = client.get("/v1/ticker/AAPL/metrics", headers=AUTH).json()["kpis"]
    assert kpis, "the grid is the whole KPI_SOURCES order, not just what was found"
    assert all(k["level"] in {"fact", "consensus", "derived"} for k in kpis)
    by_key = {k["key"]: k for k in kpis}
    assert by_key["pe_ttm"]["value"] == 28.4
    assert by_key["pe_ttm"]["formatted"] == "28.4x", "units baked in, once"


def test_a_missing_kpi_is_null_and_says_so_in_words(client, monkeypatch):
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"ticker": "AAPL", "pe_ttm": None},
    )
    body = client.get("/v1/ticker/AAPL/metrics", headers=AUTH).json()
    by_key = {k["key"]: k for k in body["kpis"]}
    assert by_key["pe_ttm"]["value"] is None
    assert by_key["pe_ttm"]["formatted"] == "n/a"


def test_a_kpi_with_no_band_gets_no_verdict(client, monkeypatch):
    """Absent, not "fair" — a neutral default reads as a judgement nobody made."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"ticker": "AAPL", "market_cap": 3.1e12},
    )
    body = client.get("/v1/ticker/AAPL/metrics", headers=AUTH).json()
    by_key = {k["key"]: k for k in body["kpis"]}
    assert by_key["market_cap"]["verdict"] is None


def test_a_label_kpi_survives_as_a_string(client, monkeypatch):
    """Not every KPI is a number; coercing a sector to a float would drop it."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"ticker": "AAPL", "currency": "USD", "quote_type": "EQUITY"},
    )
    body = client.get("/v1/ticker/AAPL/metrics", headers=AUTH).json()
    assert body["currency"] == "USD" and body["quote_type"] == "EQUITY"


# ------------------------------------------------------------------- statements


def test_reported_years_and_the_consensus_path_stay_separate(client, monkeypatch):
    """Two fields, not one series with a flag: a caller cannot draw a forecast
    as a reported figure by forgetting to look at the flag."""
    annual = pd.DataFrame(
        {"Revenue": [383.0, 391.0], "Net Income": [97.0, 93.0], "EPS": [6.13, 6.08]},
        index=[2023, 2024],
    )
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr("stocks.api.routes.ticker.annual_financials", lambda raw: annual)
    monkeypatch.setattr(
        "stocks.api.routes.ticker.quarterly_eps", lambda raw: pd.DataFrame()
    )
    patch_loaders(
        monkeypatch, "estimates",
        lambda t: SimpleNamespace(
            earnings_estimate=pd.DataFrame(), revenue_estimate=pd.DataFrame()
        ),
    )
    monkeypatch.setattr("stocks.api.routes.ticker.estimate_currency", lambda df: "USD")
    monkeypatch.setattr(
        "stocks.api.routes.ticker.projection",
        lambda raw, last_fy, **kw: pd.DataFrame(
            {"Revenue": [410.0], "EPS": [7.1]}, index=["2025E"]
        ),
    )
    body = client.get("/v1/ticker/AAPL/financials", headers=AUTH).json()
    assert [r["year"] for r in body["annual"]] == ["2023", "2024"]
    assert [r["period"] for r in body["projection"]] == ["2025E"]
    assert body["estimate_currency"] == "USD"


def test_an_adr_whose_consensus_is_in_another_currency_gets_no_projection(
    client, monkeypatch
):
    """TSMC files in TWD and its analysts quote per USD ADS: the forecast bar
    would land thirty-odd times short of the reported ones. The route drops
    the whole path — on the server, where no client can forget the check."""
    annual = pd.DataFrame({"Revenue": [2.2e12, 2.9e12]}, index=[2023, 2024])
    patch_loaders(
        monkeypatch, "fundamentals",
        lambda t: FakeRaw(info={"currency": "USD", "financialCurrency": "TWD"}),
    )
    monkeypatch.setattr("stocks.api.routes.ticker.annual_financials", lambda raw: annual)
    monkeypatch.setattr(
        "stocks.api.routes.ticker.quarterly_eps", lambda raw: pd.DataFrame()
    )
    patch_loaders(
        monkeypatch, "estimates",
        lambda t: SimpleNamespace(
            earnings_estimate=pd.DataFrame(), revenue_estimate=pd.DataFrame()
        ),
    )
    monkeypatch.setattr("stocks.api.routes.ticker.estimate_currency", lambda df: "USD")
    monkeypatch.setattr(
        "stocks.api.routes.ticker.projection",
        lambda raw, last_fy, **kw: pd.DataFrame({"Revenue": [120e9]}, index=["2025E"]),
    )
    body = client.get("/v1/ticker/TSM/financials", headers=AUTH).json()
    assert body["projection"] == []
    assert [r["year"] for r in body["annual"]] == ["2023", "2024"]


def test_the_consensus_band_and_the_extrapolation_flag_both_travel(
    client, monkeypatch
):
    """The page shades a min-max band around the consensus EPS line and draws
    extrapolated periods differently from polled ones. Both need the columns
    `data.estimates.projection` actually emits — `RevenueLow`, not
    `Revenue Low`, which is how they silently arrived as null.
    """
    annual = pd.DataFrame({"Revenue": [391.0], "EPS": [6.08]}, index=[2024])
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr("stocks.api.routes.ticker.annual_financials", lambda raw: annual)
    monkeypatch.setattr(
        "stocks.api.routes.ticker.quarterly_eps", lambda raw: pd.DataFrame()
    )
    patch_loaders(
        monkeypatch, "estimates",
        lambda t: SimpleNamespace(
            earnings_estimate=pd.DataFrame(), revenue_estimate=pd.DataFrame()
        ),
    )
    monkeypatch.setattr("stocks.api.routes.ticker.estimate_currency", lambda df: "USD")
    monkeypatch.setattr(
        "stocks.api.routes.ticker.projection",
        lambda raw, last_fy, **kw: pd.DataFrame(
            {
                "Revenue": [410.0, 440.0],
                "RevenueLow": [400.0, float("nan")],
                "RevenueHigh": [420.0, float("nan")],
                "RevenueExt": [False, True],
                "EPS": [7.1, 7.9],
                "EPSLow": [6.8, float("nan")],
                "EPSHigh": [7.4, float("nan")],
                "EPSExt": [False, True],
            },
            index=["2025E", "2026E"],
        ),
    )
    polled, carried = client.get(
        "/v1/ticker/AAPL/financials", headers=AUTH
    ).json()["projection"]
    assert (polled["eps_low"], polled["eps_high"]) == (6.8, 7.4)
    assert polled["revenue_low"] == 400.0
    assert polled["eps_extrapolated"] is False
    # Past the last published estimate: a growth rate carried forward, and no
    # range — nobody polled it, so there is nothing to shade.
    assert carried["eps_extrapolated"] is True
    assert (carried["eps_low"], carried["revenue_high"]) == (None, None)


def test_a_company_with_no_statements_still_answers(client, monkeypatch):
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.api.routes.ticker.annual_financials", lambda raw: pd.DataFrame()
    )
    monkeypatch.setattr(
        "stocks.api.routes.ticker.quarterly_eps", lambda raw: pd.DataFrame()
    )
    body = client.get("/v1/ticker/NOSUCH/financials", headers=AUTH).json()
    assert body["annual"] == [] and body["projection"] == []


# ------------------------------------------------------------ valuation history


def test_the_multiple_says_which_feed_reconstructed_it(client, monkeypatch):
    """A P/E with no provenance is a number somebody will act on."""
    pe = pd.Series([25.0, 28.0], index=pd.to_datetime(["2024-01-01", "2024-06-30"]))
    stats = pd.DataFrame(
        {"mean": [26.0], "median": [25.5], "low": [20.0], "high": [31.0],
         "percentile": [72.0], "premium": [0.077]},
        index=["5y"],
    )
    patch_loaders(
        monkeypatch, "valuation",
        lambda t: {"source": "SEC EDGAR", "pe": pe, "stats": stats, "current": 28.0},
    )
    body = client.get("/v1/ticker/AAPL/valuation", headers=AUTH).json()
    assert body["source"] == "SEC EDGAR"
    assert body["dates"] == ["2024-01-01", "2024-06-30"]
    # Today's multiple on the KPI grid's own P/E bands, for the tile's chip.
    assert (body["current_verdict"], body["current_tone"]) == ('expensive', 'red')


def test_the_windows_offered_are_the_ones_the_page_can_select(client, monkeypatch):
    """The selector's options are a domain table, not a page's constant: two
    different option sets are two different questions wearing the same
    label. Each window carries its own span so a client can trim the series
    without a second copy of the table."""
    from stocks.analysis.pe_history import DISPLAY_WINDOWS

    days = pd.date_range("2016-01-01", periods=2600, freq="D")
    pe = pd.Series(range(len(days)), index=days, dtype=float)
    patch_loaders(
        monkeypatch, "valuation",
        lambda t: {"source": "SEC EDGAR", "pe": pe, "stats": None, "current": 28.0},
    )
    windows = client.get("/v1/ticker/AAPL/valuation", headers=AUTH).json()["windows"]
    assert [w["window"] for w in windows] == list(DISPLAY_WINDOWS)
    assert {w["window"]: w["days"] for w in windows} == DISPLAY_WINDOWS
    # A 1y mean over a rising series has to sit above the 5y one, or the
    # windows are all being computed over the same slice.
    by_window = {w["window"]: w["mean"] for w in windows}
    assert by_window["1y"] > by_window["5y"]


def test_a_name_no_feed_covers_reads_as_no_source(client, monkeypatch):
    """Null source, not a silently empty chart that looks like a flat P/E."""
    patch_loaders(
        monkeypatch, "valuation",
        lambda t: {"source": None, "pe": None, "stats": None, "current": None},
    )
    body = client.get("/v1/ticker/XYZ.PA/valuation", headers=AUTH).json()
    assert body["source"] is None and body["pe"] == [] and body["windows"] == []


# ------------------------------------------------------------------------- moat


@dataclass
class FakePillar:
    key: str
    label: str
    score: float | None
    detail: str
    kind: str = "missing"
    facts: dict = field(default_factory=dict)


@dataclass
class FakeMoat:
    ticker: str
    pillars: tuple
    score: float | None
    rating: str | None
    years: int


def test_an_unscored_pillar_is_null_not_zero(client, monkeypatch):
    """Zero is a verdict — "no advantage". Null is the absence of one."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.api.routes.ticker.moat_score",
        lambda raw: FakeMoat(
            "AAPL",
            (
                FakePillar(
                    "roic", "ROIC", 88.0, "10y mean 42%", "roic", {"roic": 0.42}
                ),
                FakePillar("dilution", "Dilution", None, "no share count"),
            ),
            83.5,
            "wide",
            10,
        ),
    )
    body = client.get("/v1/ticker/AAPL/moat", headers=AUTH).json()
    by_key = {p["key"]: p for p in body["pillars"]}
    assert by_key["roic"]["score"] == 88.0
    assert by_key["dilution"]["score"] is None
    assert body["rating"] == "wide" and body["years"] == 10
    # The chip's colour off the domain's band, not a client's copy of it.
    assert body["rating_tone"] == "green"


def test_moat_names_keys_so_a_client_words_it(client, monkeypatch):
    """The API has no language: it names catalog keys and hands the numbers
    over raw, with the English words kept as the fallback."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.api.routes.ticker.moat_score",
        lambda raw: FakeMoat(
            "AAPL",
            (
                FakePillar(
                    "roic",
                    "ROIC",
                    88.0,
                    "median ROIC 42%, ≥10% in 4/4 years",
                    "roic",
                    {"roic": 0.42, "above": 4, "years": 4},
                ),
                FakePillar("dilution", "Dilution", None, "no share count"),
            ),
            40.0,
            "no moat",
            4,
        ),
    )
    body = client.get("/v1/ticker/AAPL/moat", headers=AUTH).json()
    roic, dilution = body["pillars"]
    assert roic["label_key"] == "ticker.moat_pillar_roic"
    assert roic["detail_key"] == "ticker.moat_detail_roic"
    assert roic["facts"] == {"roic": 0.42, "above": 4, "years": 4}
    assert roic["tone"] == "green" and dilution["tone"] is None
    assert roic["detail"].startswith("median ROIC")
    assert dilution["detail_key"] == "ticker.moat_detail_missing"
    assert dilution["facts"] == {}
    assert body["rating_key"] == "ticker.moat_rating_no_moat"


def test_too_few_pillars_means_no_composite(client, monkeypatch):
    """A rating assembled from two pillars is a guess with a number on it."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.api.routes.ticker.moat_score",
        lambda raw: FakeMoat("X", (FakePillar("roic", "ROIC", None, ""),), None, None, 2),
    )
    body = client.get("/v1/ticker/X/moat", headers=AUTH).json()
    assert body["score"] is None and body["rating"] is None
    assert body["rating_tone"] is None


# --------------------------------------------------------------------- insiders


@dataclass
class FakeTx:
    date: date | None
    insider: str
    relationship: str
    code: str
    acquired: bool
    shares: float
    price: float | None
    currency: str | None = "USD"
    filed: date | None = None
    held_after: float | None = None

    @property
    def is_open_market(self) -> bool:
        """P/S only — what `summarize` counts. Grants, exercises and tax
        withholding are excluded so the net is discretionary, not grant noise."""
        return self.code in ("P", "S")

    @property
    def value(self) -> float | None:
        """Notional in `currency`; None without a price. A property here for
        the same reason it is one on `InsiderTx` — a stub that carries fewer
        of them than the real row tests a route nobody ships."""
        return None if self.price is None else self.shares * self.price


def test_a_disposal_comes_back_signed(client, monkeypatch):
    """So a table can sort and sum without re-deriving direction from a flag."""
    txs = [
        FakeTx(date(2024, 5, 1), "tim cook", "CEO", "S", False, 500.0, 190.0),
        FakeTx(date(2024, 4, 1), "luca maestri", "CFO", "P", True, 100.0, 170.0),
    ]
    patch_loaders(monkeypatch, "insiders", lambda t: txs)
    body = client.get("/v1/ticker/AAPL/insiders", headers=AUTH).json()
    shares = {t["insider"]: t["shares"] for t in body["trades"]}
    assert shares["Tim Cook"] == -500.0
    assert shares["Luca Maestri"] == 100.0
    assert body["source"] == "SEC"


def test_the_net_and_the_cluster_signal_actually_travel(client, monkeypatch):
    """`asdict` on the domain's summary drops its properties in silence, which
    shipped a net of 0.00 for every company on earth — and a payload that
    defaults a field to zero cannot be told from one that computed it."""
    # Dated from today: the summary is a trailing window, and a fixture pinned
    # to a calendar date silently ages out of it.
    recent = date.today() - timedelta(days=7)
    txs = [
        FakeTx(recent, "a director", "Director", "P", True, 100.0, 10.0),
        FakeTx(recent, "b director", "Director", "P", True, 100.0, 10.0),
        FakeTx(recent, "c officer", "CFO", "S", False, 50.0, 10.0),
    ]
    patch_loaders(monkeypatch, "insiders", lambda t: txs)
    summary = client.get("/v1/ticker/AAPL/insiders", headers=AUTH).json()["summary"]
    assert summary["net_value"] == pytest.approx(1500.0), "2000 bought, 500 sold"
    # Two distinct buyers outweighing the sells: the signal the page calls out.
    assert summary["cluster_buy"] is True


def test_a_row_carries_its_own_notional_and_whether_it_was_a_real_trade(
    client, monkeypatch
):
    """A grant is not a purchase. Both ride the row so a chart of conviction
    does not have to re-derive either from the raw Form 4 code."""
    txs = [
        FakeTx(date(2024, 5, 1), "tim cook", "CEO", "S", False, 500.0, 190.0),
        FakeTx(date(2024, 4, 1), "tim cook", "CEO", "A", True, 1000.0, None),
    ]
    patch_loaders(monkeypatch, "insiders", lambda t: txs)
    rows = client.get("/v1/ticker/AAPL/insiders", headers=AUTH).json()["trades"]
    sale, grant = rows[0], rows[1]
    assert sale["value"] == pytest.approx(-95_000.0), "signed, like the shares"
    assert sale["is_open_market"] is True
    assert grant["value"] is None and grant["is_open_market"] is False


def test_a_name_nobody_files_for_says_so(client, monkeypatch):
    """Null source rather than an empty list — "no coverage" and "no trades"
    are different claims and the page words them differently."""
    patch_loaders(monkeypatch, "insiders", lambda t: [])
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw(info={"longName": ""}))
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: False)
    monkeypatch.setattr("stocks.api.routes.ticker._issuer_name", lambda t: None)
    body = client.get("/v1/ticker/XYZ/insiders", headers=AUTH).json()
    assert body["source"] is None and body["summary"] is None and body["trades"] == []


def test_a_german_issuer_falls_through_to_bafin(client, monkeypatch):
    """The same disclosure, published by a different regulator in EUR."""
    patch_loaders(monkeypatch, "insiders", lambda t: [])
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: False)
    patch_loaders(
        monkeypatch, "fundamentals", lambda t: FakeRaw(info={"longName": "Nemetschek SE"})
    )
    monkeypatch.setattr(
        "stocks.api.routes.ticker.bafin_transactions",
        lambda ticker, issuer: [
            FakeTx(date(2024, 3, 1), "a holder", "Director", "P", True, 10.0, 90.0, "EUR")
        ],
    )
    body = client.get("/v1/ticker/NEM.DE/insiders", headers=AUTH).json()
    assert body["source"] == "BaFin"
    assert body["trades"][0]["currency"] == "EUR"


def test_a_spanish_issuer_falls_through_to_the_cnmv(client, monkeypatch):
    """A .MC listing is read from the CNMV's register, never sent to BaFin."""
    patch_loaders(monkeypatch, "insiders", lambda t: [])
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: False)
    patch_loaders(
        monkeypatch, "fundamentals",
        lambda t: FakeRaw(info={"longName": "Banco Santander, S.A."}),
    )

    def never(*a, **k):
        raise AssertionError("BaFin asked about a Spanish issuer")

    monkeypatch.setattr("stocks.api.routes.ticker.bafin_transactions", never)
    monkeypatch.setattr(
        "stocks.api.routes.ticker.cnmv_transactions",
        lambda ticker, issuer: [
            FakeTx(date(2026, 9, 16), "holder", "Director", "S", False, 10.0, 12.7, "EUR")
        ],
    )
    body = client.get("/v1/ticker/SAN.MC/insiders", headers=AUTH).json()
    assert body["source"] == "CNMV"
    assert body["trades"][0]["currency"] == "EUR"


def test_a_quiet_us_filer_is_not_sent_to_bafin(client, monkeypatch):
    """BaFin is asked only when the SEC map has no CIK. A US filer whose
    insiders did not trade this quarter is an empty Form 4 list, not a German
    issuer — asking BaFin by its name spends a request and can match a
    stranger."""
    asked = []
    patch_loaders(monkeypatch, "insiders", lambda t: [])
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: True)
    monkeypatch.setattr(
        "stocks.api.routes.ticker.bafin_transactions",
        lambda ticker, issuer: asked.append(issuer) or [],
    )
    body = client.get("/v1/ticker/AAPL/insiders", headers=AUTH).json()
    assert asked == []
    assert body["source"] is None and body["sec_filer"] is True


def test_an_empty_foreign_filer_is_flagged_and_a_trading_one_never_asked(
    client, monkeypatch
):
    """A foreign private issuer whose insiders report at home has no Form 4:
    the page says they cannot be seen, not that they were quiet. A name with
    trades is not asked — the answer could not change what it shows."""
    asked = []
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: True)
    monkeypatch.setattr(
        "stocks.api.routes.ticker.foreign_issuer", lambda t: asked.append(t) or True
    )
    patch_loaders(monkeypatch, "insiders", lambda t: [])
    body = client.get("/v1/ticker/TD/insiders", headers=AUTH).json()
    assert body["source"] is None and body["foreign_issuer"] is True
    assert asked == ["TD"]

    asked.clear()
    sale = FakeTx(date.today(), "Boss", "CEO", "S", False, 10, 10.0)
    patch_loaders(monkeypatch, "insiders", lambda t: [sale])
    body = client.get("/v1/ticker/SPOT/insiders", headers=AUTH).json()
    assert body["foreign_issuer"] is None and asked == []


def test_a_planned_sale_is_reported_and_kept_out_of_the_sells(client, monkeypatch):
    from stocks.data.insiders import InsiderTx

    today = date.today()

    def sale(shares, basis):
        return InsiderTx(insider="Boss", relationship="CEO", date=today, code="S",
                         shares=shares, price=10.0, acquired=False, basis=basis)

    patch_loaders(monkeypatch, "insiders",
                  lambda t: [sale(100, "plan"), sale(30, "cover"), sale(5, "own")])
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: True)
    body = client.get("/v1/ticker/EXPL/insiders", headers=AUTH).json()
    summary = body["summary"]
    assert (summary["sell_count"], summary["sell_value"]) == (1, 50.0)
    assert (summary["planned_sell_count"], summary["planned_sell_value"]) == (2, 1300.0)
    assert sorted(r["basis"] for r in body["trades"]) == ["cover", "own", "plan"]


def test_no_long_name_falls_back_to_the_catalog_name(client, monkeypatch):
    """Yahoo throttled → no `longName`. The route then searches BaFin by
    `company_name()`, through its account-free legs."""
    asked = []
    patch_loaders(monkeypatch, "insiders", lambda t: [])
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: False)
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw(info={}))
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    patch_loaders(monkeypatch, "sec_title", lambda t: None)
    monkeypatch.setattr("stocks.data.funds.fund_name", lambda t: "iShares Core DAX")
    monkeypatch.setattr(
        "stocks.api.routes.ticker.bafin_transactions",
        lambda ticker, issuer: asked.append(issuer) or [],
    )
    client.get("/v1/ticker/EXS1.DE/insiders", headers=AUTH)
    assert asked == ["iShares Core DAX"]


def test_rows_come_newest_first_with_undated_last(client, monkeypatch):
    """The table shows thirty rows; the feed's order must not pick which."""
    txs = [
        FakeTx(date(2024, 1, 1), "old", "CEO", "S", False, 1.0, 10.0),
        FakeTx(None, "undated", "CEO", "S", False, 1.0, 10.0),
        FakeTx(date(2024, 6, 1), "new", "CEO", "S", False, 1.0, 10.0),
    ]
    patch_loaders(monkeypatch, "insiders", lambda t: txs)
    rows = client.get("/v1/ticker/AAPL/insiders", headers=AUTH).json()["trades"]
    assert [r["insider"] for r in rows] == ["New", "Old", "Undated"]


def test_a_row_names_its_code_and_a_priceless_sale_has_no_value(client, monkeypatch):
    """The English label rides as the client's fallback, and a disposal with
    no notional is null — never the signed zero that reads "worth nothing"."""
    txs = [FakeTx(date(2024, 5, 1), "tim cook", "CEO", "F", False, 50.0, None)]
    patch_loaders(monkeypatch, "insiders", lambda t: txs)
    row = client.get("/v1/ticker/AAPL/insiders", headers=AUTH).json()["trades"][0]
    assert row["code"] == "F" and row["label"] == "Tax withholding"
    assert row["value"] is None


# ------------------------------------------------------------------------ funds


@pytest.fixture
def fund_offline(monkeypatch):
    """The fund routes' own lookups, answered here: a quoteType from the
    learned cache only, no bars unless a test serves some, no central bank."""
    from stocks.data import funds

    def no_bars(ticker, label):
        raise RuntimeError("offline")

    monkeypatch.setattr(
        funds, "quote_type", lambda t, fetch=True: funds._known_types().get(t.upper())
    )
    patch_loaders(monkeypatch, "price_bars", no_bars)
    patch_loaders(monkeypatch, "policy_rate", lambda ccy: None)
    loaders._fund_kind.cache_clear()
    yield
    loaders._fund_kind.cache_clear()


def _serve_fund(monkeypatch, ticker, name, *, quote_type="ETF", **fields):
    from stocks.data import funds
    from stocks.data.funds import FundProfile

    funds.remember(ticker, quote_type)
    patch_loaders(
        monkeypatch, "fund_profile",
        lambda t: FundProfile(ticker=t, name=name, quote_type=quote_type, **fields),
    )


def _drift(days: int, rate: float, start: float = 100.0) -> pd.DataFrame:
    """Daily closes of an accumulating fund compounding at `rate` a year."""
    index = pd.bdate_range(end="2026-09-29", periods=days)
    elapsed = (index - index[0]).days.to_numpy()
    return pd.DataFrame({"Close": start * (1 + rate) ** (elapsed / 365)}, index=index)


def test_a_money_market_fund_reports_its_yield_beside_its_banks_rate(
    client, monkeypatch, fund_offline
):
    """What XEON is held for: the gain its price folds in, as a yearly rate,
    next to the ECB's — not an RSI."""
    from datetime import date

    _serve_fund(
        monkeypatch,
        "XEON.DE",
        "Xtrackers II EUR Overnight Rate Swap UCITS ETF 1C",
        currency="EUR",
        expense_ratio=0.001,
    )
    patch_loaders(monkeypatch, "price_bars", lambda t, label: _drift(300, 0.021))
    patch_loaders(
        monkeypatch, "policy_rate", lambda ccy: ("ecb", 0.02, date(2026, 9, 17))
    )
    cash = client.get("/v1/ticker/XEON.DE/fund", headers=AUTH).json()["cash"]
    assert cash["source"] == "price"
    assert cash["yield_3m"] == pytest.approx(0.021, abs=1e-4)
    assert cash["yield_1y"] == pytest.approx(0.021, abs=1e-4)
    assert cash["as_of"] == "2026-09-29"
    assert (cash["bank"], cash["policy_rate"], cash["policy_as_of"]) == (
        "ecb", 0.02, "2026-09-17",
    )


def test_a_pinned_nav_fund_yields_what_it_pays_out(client, monkeypatch, fund_offline):
    """A dollar fund held at 1.00 says nothing through its price."""
    _serve_fund(
        monkeypatch,
        "VMFXX",
        "Vanguard Federal Money Market Fund",
        quote_type="MUTUALFUND",
        currency="USD",
        dividend_yield=0.042,
    )
    patch_loaders(monkeypatch, "price_bars", lambda t, label: _drift(300, 0.0, 1.0))
    cash = client.get("/v1/ticker/VMFXX/fund", headers=AUTH).json()["cash"]
    assert (cash["source"], cash["yield_1y"], cash["yield_3m"]) == (
        "distribution", 0.042, None,
    )


def test_only_a_money_market_fund_carries_a_cash_yield(client, monkeypatch, fund_offline):
    _serve_fund(monkeypatch, "IWDA.AS", "iShares Core MSCI World UCITS ETF")
    body = client.get("/v1/ticker/IWDA.AS/fund", headers=AUTH).json()
    assert body["cash"] is None and body["is_bond_fund"] is False


def test_a_bond_fund_is_known_by_its_name_when_yahoo_has_no_mix(
    client, monkeypatch, fund_offline
):
    """AGGH publishes no asset classes; its name is the evidence."""
    _serve_fund(monkeypatch, "AGGH.AS", "iShares Core Global Aggregate Bond UCITS ETF")
    body = client.get("/v1/ticker/AGGH.AS/fund", headers=AUTH).json()
    assert body["is_bond_fund"] is True and body["cash"] is None


def test_a_company_is_not_a_fund_and_that_is_an_answer(client, monkeypatch):
    patch_loaders(monkeypatch, "fund_profile", lambda t: None)
    patch_loaders(monkeypatch, "closed_end", lambda t: None)
    body = client.get("/v1/ticker/AAPL/fund", headers=AUTH).json()
    assert body["is_fund"] is False and body["holdings"] == []


def test_a_funds_basket_comes_back_as_fractions(client, monkeypatch, fund_offline):
    """0.075 is 7.5%. Percent-scaling on the wire is how a weight gets
    multiplied by a hundred twice."""
    from stocks.data.funds import FundHolding, FundProfile

    patch_loaders(
        monkeypatch, "fund_profile",
        lambda t: FundProfile(
            ticker="SPY", name="SPDR S&P 500", quote_type="ETF", currency="USD",
            expense_ratio=0.000945,
            holdings=(FundHolding("AAPL", "Apple Inc", 0.0704),),
            sectors=(("Technology", 0.4),),
        ),
    )
    body = client.get("/v1/ticker/SPY/fund", headers=AUTH).json()
    assert body["is_fund"] is True
    assert body["expense_ratio"] == 0.000945
    assert body["holdings"][0]["weight"] == 0.0704
    assert body["sectors"] == [["Technology", 0.4]]


# ------------------------------------------------------------------ comparables


def test_the_subject_keeps_its_place_at_the_front(client, monkeypatch):
    """Order is the caller's — the subject leads, the peers follow."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw(ticker=t))
    monkeypatch.setattr(
        "stocks.api.routes.comparables.compute_metrics",
        lambda raw: {"ticker": raw.ticker, "pe_ttm": 20.0},
    )
    body = client.get(
        "/v1/comparables", params={"tickers": "aapl,msft,aapl"}, headers=AUTH
    ).json()
    assert body["tickers"] == ["AAPL", "MSFT"], "deduped in place, order kept"
    assert set(body["rows"]) == {"AAPL", "MSFT"}
    assert len(body["rows"]["AAPL"]) == len(body["labels"])


def test_a_two_horse_race_has_no_podium(client, monkeypatch):
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw(ticker=t))
    monkeypatch.setattr(
        "stocks.api.routes.comparables.compute_metrics",
        lambda raw: {"ticker": raw.ticker, "pe_ttm": 20.0},
    )
    body = client.get("/v1/comparables", params={"tickers": "A,B"}, headers=AUTH).json()
    assert body["medals"] == {}


def test_the_rivals_median_and_outliers_ride_along(client, monkeypatch):
    pes = {"S": 60.0, "A": 18.0, "B": 20.0, "C": 22.0}
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw(ticker=t))
    monkeypatch.setattr(
        "stocks.api.routes.comparables.compute_metrics",
        lambda raw: {"ticker": raw.ticker, "pe_ttm": pes[raw.ticker]},
    )
    body = client.get(
        "/v1/comparables", params={"tickers": "S,A,B,C"}, headers=AUTH
    ).json()
    row = body["labels"].index("P/E (TTM)")
    assert body["peer_median"][row] == "20.0x"
    assert body["peer_range"][row] == "19.0x – 21.0x"
    assert body["outliers"] == {"S": [row]}
    assert len(body["peer_median"]) == len(body["labels"])
    # Which way is better rides along, so a client can colour a bar without
    # guessing from a label.
    assert body["keys"][row] == "pe_ttm"
    assert body["lower_better"][row] is True
    assert body["lower_better"][body["keys"].index("roic")] is False
    assert len(body["keys"]) == len(body["lower_better"]) == len(body["labels"])


def test_the_fan_out_is_bounded(client):
    """Each name is a fundamentals pull, and Yahoo throttles cloud IPs hard."""
    many = ",".join(f"T{i}" for i in range(20))
    response = client.get("/v1/comparables", params={"tickers": many}, headers=AUTH)
    assert response.status_code == 422


def test_an_empty_list_is_refused(client):
    response = client.get("/v1/comparables", params={"tickers": " , "}, headers=AUTH)
    assert response.status_code == 422


# ------------------------------------------------- when the upstream says no


def test_a_throttled_upstream_is_a_503_with_a_reason_not_a_500(
    client, monkeypatch
):
    """Yahoo throttling this deployment is weather, not a fault in this service.

    It has to be distinguishable too: a client that gets 500 has no idea
    whether retrying is pointless or the whole answer.
    """
    from yfinance.exceptions import YFRateLimitError

    def throttled(_ticker):
        raise YFRateLimitError()

    patch_loaders(monkeypatch, "fundamentals", throttled)
    response = client.get("/v1/ticker/AAPL/financials", headers=AUTH)
    assert response.status_code == 503
    assert response.json()["reason"] == "rate_limited"
    assert response.headers["retry-after"] == "60"


def test_an_unreachable_upstream_says_offline_instead(client, monkeypatch):
    from urllib.error import URLError

    def dropped(_ticker):
        raise URLError("no route to host")

    patch_loaders(monkeypatch, "fundamentals", dropped)
    response = client.get("/v1/ticker/AAPL/metrics", headers=AUTH)
    assert response.status_code == 503
    assert response.json()["reason"] == "offline"


@pytest.mark.parametrize(
    "dropped",
    [
        "curl_cffi.requests.exceptions.DNSError",
        "curl_cffi.requests.exceptions.Timeout",
        "requests.exceptions.ConnectionError",
    ],
)
def test_a_dropped_network_on_any_http_stack_says_offline(client, monkeypatch, dropped):
    """yfinance fetches through curl_cffi: a DNS failure there is no URLError,
    and it reached the page as a bare 500."""
    import importlib

    module, _, name = dropped.rpartition(".")
    error = getattr(importlib.import_module(module), name)

    def raises(_ticker):
        raise error("could not resolve host")

    patch_loaders(monkeypatch, "fundamentals", raises)
    response = client.get("/v1/ticker/AAPL/metrics", headers=AUTH)
    assert response.status_code == 503
    assert response.json()["reason"] == "offline"


def test_a_verdict_ships_the_tone_its_band_carries(client, monkeypatch):
    """The labels are a growing set — "net cash", "buybacks", "heavy dilution".
    A client colouring by label shows every band it has not heard of as
    neutral, which is the one reading a verdict must never have."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    monkeypatch.setattr(
        "stocks.views.ticker.compute_metrics",
        lambda raw: {"ticker": "AAPL", "pe_ttm": 9.0, "net_debt_ebitda": -0.4},
    )
    body = client.get("/v1/ticker/AAPL/metrics", headers=AUTH).json()
    kpis = {k["key"]: k for k in body["kpis"]}
    assert (kpis["pe_ttm"]["verdict"], kpis["pe_ttm"]["verdict_tone"]) == (
        "cheap",
        "green",
    )
    assert kpis["net_debt_ebitda"]["verdict"] == "net cash"
    assert kpis["net_debt_ebitda"]["verdict_tone"] == "green"



# --------------------------------------------------------------------- analysts


def _estimates(counts: dict[str, int], targets: dict | None = None):
    from stocks.data.estimates import RawEstimates

    recs = pd.DataFrame([{"period": "0m", **counts}])
    return RawEstimates(ticker="AAPL", price_targets=targets or {}, recommendations=recs)


def test_analysts_carry_targets_against_the_price_and_the_split(client, monkeypatch):
    raw = _estimates(
        {"strongBuy": 5, "buy": 10, "hold": 4, "sell": 1, "strongSell": 0},
        {"current": 100.0, "low": 80.0, "high": 160.0, "mean": 120.0, "median": 110.0},
    )
    patch_loaders(monkeypatch, "estimates", lambda t: raw)
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    body = client.get("/v1/ticker/AAPL/analysts", headers=AUTH).json()
    assert body["covered"] is True and body["analysts"] == 20
    assert body["currency"] == "USD"
    assert body["months"][-1]["buy"] == 10
    targets = body["targets"]
    assert targets["upside_mean"] == pytest.approx(0.20)
    assert targets["upside_median"] == pytest.approx(0.10)
    assert targets["dispersion"] == pytest.approx(80.0 / 120.0)


def test_too_few_analysts_is_not_a_consensus(client, monkeypatch):
    """One rating drawn as a 100% buy bar reads as a unanimous street."""
    raw = _estimates({"strongBuy": 0, "buy": 2, "hold": 0, "sell": 0, "strongSell": 0})
    patch_loaders(monkeypatch, "estimates", lambda t: raw)
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw())
    body = client.get("/v1/ticker/AAPL/analysts", headers=AUTH).json()
    assert body["covered"] is False and body["analysts"] == 2
    assert body["targets"] is None


def test_no_coverage_is_an_empty_view_not_an_error(client, monkeypatch):
    from stocks.data.estimates import RawEstimates

    patch_loaders(monkeypatch, "estimates", lambda t: RawEstimates(ticker="AAPL"))

    def _down(t):
        raise RuntimeError("throttled")

    patch_loaders(monkeypatch, "fundamentals", _down)
    body = client.get("/v1/ticker/AAPL/analysts", headers=AUTH).json()
    assert body["analysts"] == 0 and body["covered"] is False
    assert body["months"] == [] and body["revisions"] == []
    assert body["currency"] is None


def test_a_buy_says_whether_it_was_routine_and_how_much_it_grew_the_stake(
    client, monkeypatch
):
    """The page reads the pattern and the stake off each buy, and the summary
    counts deliberate buyers — the classification runs on the whole feed."""
    today = date.today()
    past = [
        FakeTx(date(today.year - back, 1, 15), "Boss", "CEO", "S", False, 50, 10.0)
        for back in (1, 2, 3)
    ]
    buy = FakeTx(today, "Boss", "CEO", "P", True, 100, 10.0,
                 filed=today, held_after=500)
    patch_loaders(monkeypatch, "insiders", lambda t: [buy, *past])
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: True)
    body = client.get("/v1/ticker/EXPL/insiders", headers=AUTH).json()
    (row,) = [r for r in body["trades"] if r["code"] == "P"]
    assert row["pattern"] == "not_routine" and row["stake_pct"] == 25.0
    assert row["filed"] == str(today)
    assert body["summary"]["deliberate_buyers"] == 1


def test_a_finnhub_line_shows_the_role_edgar_taught(client, monkeypatch):
    """Finnhub sends no role; what the background pass learnt fills it in."""
    from stocks.data import insiders

    today = date.today()
    insiders._roles_cache()["EXPL"] = {
        "at": today.isoformat(), "roles": {"BOSS": "Chief Financial Officer"}
    }
    buy = FakeTx(today, "Boss", "", "P", True, 100, 10.0)
    patch_loaders(monkeypatch, "insiders", lambda t: [buy])
    monkeypatch.setattr("stocks.api.routes.ticker._sec_filer", lambda t: True)
    body = client.get("/v1/ticker/EXPL/insiders", headers=AUTH).json()
    assert [r["role"] for r in body["trades"]] == ["Chief Financial Officer"]


def test_the_rivals_are_priced_at_their_live_quotes(client, monkeypatch):
    """Prod 2026-11-23: NVDA's row read P/E at 125.53 while the header showed
    167.82. Each row moves to its own quote; a name with none keeps its pull."""
    patch_loaders(monkeypatch, "fundamentals", lambda t: FakeRaw(ticker=t))
    patch_loaders(monkeypatch, "quotes", lambda tickers: {"A": {"price": 150.0}})
    monkeypatch.setattr(
        "stocks.api.routes.comparables.compute_metrics",
        lambda raw: {"ticker": raw.ticker, "price": 100.0, "pe_ttm": 20.0},
    )
    body = client.get("/v1/comparables", params={"tickers": "A,B"}, headers=AUTH).json()
    row = body["labels"].index("P/E (TTM)")
    assert body["rows"]["A"][row] == "30.0x"
    assert body["rows"]["B"][row] == "20.0x"
