"""Sector cohorts — who gets into the comparison, and who is kept out.

The ranking itself is `test_fundamentals.py`'s subject. What is tested here is
the half that is new: assembling a cohort from an ETF basket plus names a
language model proposed, and refusing the ones Yahoo will not vouch for.
"""

import json

import pandas as pd
import pytest
from yfinance.exceptions import YFRateLimitError

from stocks.analysis import sectors
from stocks.chat import sector_ai
from stocks.data.funds import FundHolding, FundProfile

# Six higher-is-better KPIs per row, so every ticker clears comp_scores' own
# floor of five ranked metrics. A is the best company, D the worst.
_QUALITY = ("roe", "roic", "gross_margin", "op_margin", "net_margin", "fcf_yield")


def _row(ticker: str, grade: float) -> dict:
    return {"ticker": ticker, "quote_type": "EQUITY",
            **{k: grade for k in _QUALITY}}


@pytest.fixture
def cohort(monkeypatch, tmp_path):
    """A fake Yahoo that knows one ETF basket and one set of company profiles."""
    from stocks.data import fetch, funds, symbols

    state = {
        "holdings": ["AAPL", "MSFT", "NVDA"],
        "sectors": {"AAPL": "Technology", "MSFT": "Technology",
                    "NVDA": "Technology", "ASML.AS": "Technology",
                    "XOM": "Energy"},
        "quoted": {"AAPL", "MSFT", "NVDA", "ASML.AS", "XOM", "TSM"},
        # The growth screener's answers, by market: none unless a test says.
        "screen": {"us": [], "eu": []},
        "countries": {},
    }

    def profile(ticker, info=None):
        return FundProfile(
            ticker=ticker,
            name=f"{ticker} Select Sector SPDR",
            quote_type="ETF",
            holdings=tuple(
                FundHolding(symbol=s, name=s, weight=0.1)
                for s in state["holdings"]
            ),
        )

    monkeypatch.setattr(funds, "fetch_profile", profile)
    monkeypatch.setattr(
        symbols, "search_symbols",
        lambda q, limit=6: [(q.upper(), q, "NMS")] if q.upper() in state["quoted"]
        else [],
    )
    monkeypatch.setattr(
        fetch, "info", lambda s: {"sector": state["sectors"].get(s.upper(), ""),
                                  "country": state["countries"].get(s.upper(), "")}
    )
    monkeypatch.setattr(
        sectors, "_screen",
        lambda sector, exchanges, cap, size: list(
            state["screen"]["us" if exchanges == sectors._US_EXCHANGES else "eu"]
        ),
    )
    monkeypatch.setattr(
        sectors, "fetch_metrics_many",
        lambda ts, **kw: [_row(t, 1.0 - i * 0.1) for i, t in enumerate(ts)],
    )
    # No OHLC by default: the technical podium is this module's own subject
    # below, and every other test here is about the fundamentals half.
    monkeypatch.setattr(sectors, "fetch_many", lambda ts, **kw: {})
    monkeypatch.setattr(sectors, "SCAN_FILE", tmp_path / "sector_scan.json")
    monkeypatch.setattr(sectors.storage, "enabled", lambda: False)
    return state


# ------------------------------------------------------------- the ETF basket


def test_the_basket_is_the_starting_cohort(cohort):
    assert sectors.etf_candidates("Technology") == ["AAPL", "MSFT", "NVDA"]


def test_the_basket_is_capped(cohort):
    cohort["holdings"] = [f"T{i}" for i in range(20)]
    assert len(sectors.etf_candidates("Technology")) == sectors.ETF_TOP


def test_a_sector_yahoo_dropped_the_basket_for_is_skipped_not_fatal(cohort):
    cohort["holdings"] = []
    assert sectors.etf_candidates("Technology") == []


def test_an_unknown_sector_is_a_programming_error(cohort):
    with pytest.raises(ValueError, match="unknown sector"):
        sectors.etf_candidates("Tech Stocks")


def test_every_sector_has_an_etf():
    """SECTORS is derived from the ETF map; a sector with no ETF has no cohort."""
    from stocks.analysis.sentiment import SECTOR_ETFS

    assert len(sectors.SECTORS) == 11
    assert all(SECTOR_ETFS.get(s) for s in sectors.SECTORS)


# ---------------------------------------------------------- the model's names


def test_a_confirmed_non_us_name_gets_in(cohort):
    assert sectors.validate_symbols(["ASML.AS"], "Technology") == ["ASML.AS"]


def test_an_invented_ticker_never_reaches_the_podium(cohort):
    # Yahoo has never heard of it: the first gate.
    assert sectors.validate_symbols(["NVDIA", "ASML.AS"], "Technology") == ["ASML.AS"]


def test_a_real_name_filed_under_another_sector_is_dropped(cohort):
    # The dangerous one — it exists, so it would otherwise rank against
    # companies it does not compete with.
    assert sectors.validate_symbols(["XOM"], "Technology") == []


def test_a_name_already_in_the_cohort_is_not_added_twice(cohort):
    kept = sectors.validate_symbols(["AAPL", "ASML.AS"], "Technology",
                                    known=("AAPL",))
    assert kept == ["ASML.AS"]


def test_repeats_within_one_proposal_collapse(cohort):
    assert sectors.validate_symbols(["ASML.AS", "asml.as"], "Technology") == [
        "ASML.AS"
    ]


def test_a_throttle_stops_validation_rather_than_emptying_the_sector(cohort,
                                                                    monkeypatch):
    """Mid-throttle every candidate would 'fail validation' and the sector
    would silently shrink to its ETF. Better to raise and keep yesterday's."""
    from stocks.data import fetch

    def refused(_symbol):
        raise YFRateLimitError()

    monkeypatch.setattr(fetch, "info", refused)
    with pytest.raises(YFRateLimitError):
        sectors.validate_symbols(["ASML.AS"], "Technology")


# ------------------------------------------------------------------ the scan


def test_the_scan_merges_the_basket_with_the_extras(cohort):
    scan = sectors.scan_sector("Technology", extra=("ASML.AS",))
    assert scan.tickers == ("AAPL", "MSFT", "NVDA", "ASML.AS")
    assert scan.sector == "Technology"


def test_an_extra_already_in_the_basket_is_not_scanned_twice(cohort):
    scan = sectors.scan_sector("Technology", extra=("AAPL",))
    assert scan.tickers == ("AAPL", "MSFT", "NVDA")


def test_the_podium_is_three_deep_and_best_first(cohort):
    scan = sectors.scan_sector("Technology", extra=("ASML.AS",))
    assert scan.podium == ("AAPL", "MSFT", "NVDA")  # _row grades them descending
    assert list(scan.medals.values()) == ["🥇", "🥈", "🥉"]


def test_a_cohort_too_thin_to_rank_has_no_podium(cohort):
    """comp_medals' rule, inherited rather than restated: a 2-horse race has
    no podium."""
    cohort["holdings"] = ["AAPL", "MSFT"]
    assert sectors.scan_sector("Technology").podium == ()


def test_an_empty_basket_scans_to_an_empty_sector(cohort):
    cohort["holdings"] = []
    scan = sectors.scan_sector("Technology")
    assert scan.tickers == () and scan.podium == ()


def test_the_scan_does_not_revalidate_its_extras(cohort):
    """scan_sector takes names that are already vetted — passing a bad one is
    the caller's bug, and it must not cost a silent Yahoo round trip here."""
    scan = sectors.scan_sector("Technology", extra=("XOM",))
    assert "XOM" in scan.tickers


# -------------------------------------------------------------- the technicals


def _prices(drift: float, n: int = 260) -> pd.DataFrame:
    """A synthetic daily OHLCV series compounding at `drift` a day."""
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    closes = [100.0 * (1 + drift) ** i for i in range(n)]
    return pd.DataFrame({"Close": closes, "Volume": [1_000_000.0] * n}, index=idx)


def test_a_strong_uptrend_tops_the_technical_podium(cohort, monkeypatch):
    monkeypatch.setattr(
        sectors, "fetch_many",
        lambda ts, **kw: {
            "AAPL": _prices(0.01), "MSFT": _prices(0.001), "NVDA": _prices(-0.004),
        },
    )
    scan = sectors.scan_sector("Technology")
    assert scan.tech_podium == ("AAPL", "MSFT", "NVDA")
    assert scan.tech_scores["AAPL"] > scan.tech_scores["NVDA"]
    # The fundamentals podium is untouched by any of this.
    assert scan.podium == ("AAPL", "MSFT", "NVDA")


def test_a_failed_ohlc_pull_loses_only_the_technical_podium(cohort, monkeypatch):
    def refused(*a, **kw):
        raise YFRateLimitError()

    monkeypatch.setattr(sectors, "fetch_many", refused)
    scan = sectors.scan_sector("Technology")
    assert scan.tech_podium == () and scan.tech_scores == {}
    assert scan.podium == ("AAPL", "MSFT", "NVDA")  # fundamentals unaffected


def test_a_scan_from_before_technicals_existed_still_loads(cohort):
    """A stored scan.json written before tech_* existed has no such keys."""
    old = {
        "sector": "Technology", "as_of": "2026-09-01",
        "tickers": ["AAPL"], "metrics": [], "scores": {}, "podium": [],
    }
    scan = sectors.SectorScan.from_dict(old)
    assert scan.tech_podium == () and scan.tech_scores == {} and scan.tech_metrics == ()


# --------------------------------------------------------------- persistence


def test_a_scan_survives_a_round_trip(cohort):
    scan = sectors.scan_sector("Technology", extra=("ASML.AS",))
    sectors.save_scan({"Technology": scan})
    back = sectors.load_scan()["Technology"]
    assert back.tickers == scan.tickers
    assert back.podium == scan.podium
    assert back.scores == pytest.approx(scan.scores)
    assert back.as_of == scan.as_of


def test_the_scan_carries_each_company_name_through_the_stored_file(cohort, monkeypatch):
    """The public stock pages are built from the stored scan on a host whose
    profile memo starts empty: the name the fetch learned travels in the row."""
    known = {"AAPL": {"name": "Apple Inc.", "country": "United States"},
             "MSFT": {"name": "Microsoft Corporation"}}
    monkeypatch.setattr(sectors.profiles, "known", lambda s: known.get(s.upper()))
    sectors.save_scan({"Technology": sectors.scan_sector("Technology")})
    rows = {r["ticker"]: r for r in sectors.load_scan()["Technology"].metrics}
    assert rows["AAPL"]["name"] == "Apple Inc."
    assert rows["AAPL"]["country"] == "United States"
    assert rows["MSFT"]["name"] == "Microsoft Corporation"
    assert "country" not in rows["MSFT"]
    assert "name" not in rows["NVDA"]


def test_pandas_numbers_are_written_as_json_not_as_nan(cohort, monkeypatch):
    """compute_metrics reads half its numbers out of pandas. `NaN` is not JSON
    and no other reader parses it."""
    import numpy as np

    monkeypatch.setattr(
        sectors, "fetch_metrics_many",
        lambda ts, **kw: [{"ticker": t, "pe_ttm": np.float64(21.5),
                           "peg": float("nan"), "currency": "USD"} for t in ts],
    )
    sectors.save_scan({"Technology": sectors.scan_sector("Technology")})
    raw = sectors.SCAN_FILE.read_text()
    assert "NaN" not in raw
    row = json.loads(raw)["sectors"]["Technology"]["metrics"][0]
    assert row["pe_ttm"] == 21.5 and row["peg"] is None


def test_nothing_stored_yet_is_an_empty_map_not_a_crash(cohort):
    assert sectors.load_scan() == {}


def test_a_corrupt_file_reads_as_no_scan(cohort):
    sectors.SCAN_FILE.write_text("{not json")
    assert sectors.load_scan() == {}


def test_saving_one_sector_keeps_the_others(cohort):
    """The cron merges into what load_scan gave it — a sector Yahoo refused
    tonight keeps yesterday's cohort."""
    first = sectors.scan_sector("Technology")
    sectors.save_scan({"Technology": first})
    stored = sectors.load_scan()
    cohort["holdings"] = ["XOM", "CVX", "SHEL"]
    cohort["sectors"] |= {"CVX": "Energy", "SHEL": "Energy"}
    stored["Energy"] = sectors.scan_sector("Energy")
    sectors.save_scan(stored)
    back = sectors.load_scan()
    assert set(back) == {"Technology", "Energy"}
    assert back["Technology"].tickers == first.tickers


# -------------------------------------------------------------- the nightly run


@pytest.fixture
def cron(cohort, monkeypatch):
    """The scan runner with the model stubbed out and the pause removed."""
    from stocks.chat import sector_ai

    proposals = {"Technology": ["ASML.AS"], "Energy": []}
    monkeypatch.setattr(
        sector_ai, "propose_peers",
        lambda prefs, sector, known, count, **kw: list(proposals.get(sector, [])),
    )
    cohort["proposals"] = proposals
    return cohort


def test_a_run_widens_the_cohort_and_stores_it(cron):
    status = sectors.run_scan(("Technology",), pause_s=0, propose=sector_ai.widen)
    assert status == {"Technology": "scanned 4"}
    assert sectors.load_scan()["Technology"].tickers[-1] == "ASML.AS"


def _on(monkeypatch, day):
    real = sectors.scan_sector
    monkeypatch.setattr(sectors, "scan_sector",
                        lambda *a, **kw: real(*a, **{**kw, "as_of": day}))
    sectors.run_scan(("Technology",), pause_s=0, propose=sector_ai.widen)
    monkeypatch.setattr(sectors, "scan_sector", real)
    return sectors.load_scan()["Technology"]


def test_a_name_that_leaves_the_cohort_keeps_its_last_row(cron, monkeypatch):
    """The assistant proposes other names each night; the public page of one it
    skipped must not 404 (prod 2026-12-28, 25 of 182 names in three days)."""
    _on(monkeypatch, "2026-12-01")
    cron["proposals"]["Technology"] = []
    scan = _on(monkeypatch, "2026-12-02")
    assert "ASML.AS" not in scan.tickers  # the cohort and its scores are tonight's
    assert "ASML.AS" not in scan.scores
    assert [(r["ticker"], r["as_of"]) for r in scan.past] == [("ASML.AS", "2026-12-01")]
    # Still dated the day it was read, however many scans later.
    scan = _on(monkeypatch, "2026-12-20")
    assert [r["as_of"] for r in scan.past] == ["2026-12-01"]


def test_a_name_that_comes_back_is_no_longer_past(cron, monkeypatch):
    _on(monkeypatch, "2026-12-01")
    cron["proposals"]["Technology"] = []
    _on(monkeypatch, "2026-12-02")
    cron["proposals"]["Technology"] = ["ASML.AS"]
    scan = _on(monkeypatch, "2026-12-03")
    assert "ASML.AS" in scan.tickers
    assert scan.past == ()


def test_a_past_row_goes_after_ninety_days(cron, monkeypatch):
    _on(monkeypatch, "2026-09-01")
    cron["proposals"]["Technology"] = []
    assert _on(monkeypatch, "2026-11-30").past
    assert _on(monkeypatch, "2026-12-01").past == ()


def test_a_past_row_holds_what_the_stock_page_prints():
    from stocks.web import stock_page

    assert {key for key, _ in stock_page.METRICS} <= set(sectors.PAST_FIELDS)


def test_a_sector_yahoo_refuses_keeps_yesterdays_cohort(cron, monkeypatch):
    sectors.run_scan(("Technology",), pause_s=0, propose=sector_ai.widen)
    yesterday = sectors.load_scan()["Technology"]

    def refused(*a, **kw):
        raise YFRateLimitError()

    monkeypatch.setattr(sectors, "scan_sector", refused)
    status = sectors.run_scan(("Technology",), pause_s=0, propose=sector_ai.widen)
    assert status == {"Technology": "kept"}
    assert sectors.load_scan()["Technology"].tickers == yesterday.tickers


def test_a_failed_widening_still_scans_the_etf_basket(cron, monkeypatch):
    from stocks.chat import sector_ai

    def dead(*a, **kw):
        raise RuntimeError("every provider down")

    monkeypatch.setattr(sector_ai, "propose_peers", dead)
    status = sectors.run_scan(("Technology",), pause_s=0, propose=sector_ai.widen)
    assert status == {"Technology": "scanned 3"}  # the basket, unwidened


def test_no_widen_never_asks_a_model(cron, monkeypatch):
    from stocks.chat import sector_ai

    asked = []
    monkeypatch.setattr(sector_ai, "propose_peers",
                        lambda *a, **kw: asked.append(1) or [])
    sectors.run_scan(("Technology",), pause_s=0)
    assert asked == []


def test_one_sector_failing_does_not_lose_the_others(cron, monkeypatch):
    real = sectors.scan_sector

    def flaky(sector, extra=(), **kw):
        if sector == "Energy":
            raise YFRateLimitError()
        return real(sector, extra, **kw)

    monkeypatch.setattr(sectors, "scan_sector", flaky)
    status = sectors.run_scan(
        ("Technology", "Energy"), pause_s=0, propose=sector_ai.widen
    )
    assert status["Technology"].startswith("scanned")
    assert status["Energy"] == "failed"  # never stored, so nothing to keep
    assert set(sectors.load_scan()) == {"Technology"}


def test_a_dry_run_scans_without_publishing(cron):
    status = sectors.run_scan(
        ("Technology",), pause_s=0, dry_run=True, propose=sector_ai.widen
    )
    assert status["Technology"].startswith("scanned")
    assert sectors.load_scan() == {}


def test_the_default_run_is_every_sector(cron, monkeypatch):
    seen = []
    monkeypatch.setattr(sectors, "scan_sector",
                        lambda s, extra=(), **kw: seen.append(s) or
                        sectors.SectorScan(s, "2026-09-18", ("X",), (), {}, ()))
    monkeypatch.setattr(sectors, "etf_candidates", lambda s, limit=10: ["X"])
    sectors.run_scan(pause_s=0)
    assert seen == list(sectors.SECTORS)


def _scan(sector, rows):
    return sectors.SectorScan(
        sector, "2026-10-17", tuple(t for t, _ in rows),
        tuple({"ticker": t, "industry": i} for t, i in rows), {}, (),
    )


def test_rivals_are_the_same_industry_not_the_whole_sector():
    scans = {
        "Technology": _scan("Technology", [
            ("NVDA", "Semiconductors"), ("AAPL", "Consumer Electronics"),
            ("AMD", "Semiconductors"), ("ASML", "Semiconductor Equipment & Materials"),
            ("AVGO", "Semiconductors"),
        ]),
    }
    assert sectors.industry_rivals(scans, "NVDA") == ["AMD", "AVGO"]
    # A name outside every cohort: its industry is passed in.
    assert sectors.industry_rivals(scans, "MRVL", "Semiconductors") == [
        "NVDA", "AMD", "AVGO",
    ]
    assert sectors.industry_rivals(scans, "MRVL") == []


def test_peer_rows_read_the_industry_across_cohorts_when_it_is_deep_enough():
    semis = [(f"S{i}", "Semiconductors") for i in range(5)]
    scans = {
        "Technology": _scan("Technology", [("NVDA", "Semiconductors"), *semis[:3],
                                           ("AAPL", "Consumer Electronics")]),
        # The same industry filed in another cohort still counts, once.
        "Industrials": _scan("Industrials", [*semis[2:]]),
    }
    kind, name, rows = sectors.peer_rows(scans, "NVDA", "Semiconductors", "Technology")
    assert (kind, name) == ("industry", "Semiconductors")
    assert [r["ticker"] for r in rows] == ["S0", "S1", "S2", "S3", "S4"]


def test_a_thin_industry_falls_back_to_the_sector_cohort_without_the_subject():
    scans = {
        "Technology": _scan("Technology", [
            ("NVDA", "Semiconductors"), ("AMD", "Semiconductors"),
            ("AAPL", "Consumer Electronics"), ("MSFT", "Software - Infrastructure"),
        ]),
    }
    kind, name, rows = sectors.peer_rows(scans, "NVDA", "Semiconductors", "Technology")
    assert (kind, name) == ("sector", "Technology")
    assert [r["ticker"] for r in rows] == ["AMD", "AAPL", "MSFT"]
    assert sectors.peer_rows(scans, "XOM", "Oil & Gas Integrated", "Energy") is None


def test_a_second_share_class_takes_no_place_of_its_own():
    """GOOG and GOOGL file one set of accounts; the ETF lists both."""
    filed = {"roic": 0.31, "op_margin": 0.32, "gross_margin": 0.59,
             "net_margin": 0.29, "revenue_cagr": 0.13, "moat": 88.0}
    rows = [{"ticker": "GOOGL", **filed, "market_cap": 4.33e12},
            {"ticker": "GOOG", **filed, "market_cap": 4.27e12},
            {"ticker": "META", **filed, "roic": 0.29}]
    assert [r["ticker"] for r in sectors._one_class(rows)] == ["GOOGL", "META"]
    sparse = [{"ticker": "A", "roic": 0.1}, {"ticker": "B", "roic": 0.1}]
    assert sectors._one_class(sparse) == sparse, "too few figures to call it one"


def test_a_trailing_pe_on_a_year_that_will_not_repeat_is_not_ranked():
    from stocks.analysis.fundamentals import _rankable

    once = _rankable({"ticker": "LEG.DE", "pe_ttm": 3.3, "pe_fwd": 8.8})
    assert once["pe_ttm"] is None and once["pe_fwd"] == 8.8
    steady = _rankable({"ticker": "UBER", "pe_ttm": 15.6, "pe_fwd": 16.2})
    assert steady["pe_ttm"] == 15.6


# ------------------------------------------------- small and growing fast


def _quote(symbol: str, cap: float, currency: str = "USD") -> dict:
    return {"symbol": symbol, "marketCap": cap, "currency": currency}


@pytest.fixture
def growth(cohort, monkeypatch):
    """Rows that carry a cap in dollars, and fixed rates."""
    caps: dict[str, float] = {}
    monkeypatch.setattr(
        sectors, "fetch_metrics_many",
        lambda ts, **kw: [
            {**_row(t, 1.0 - i * 0.1), "market_cap": caps.get(t, 1e12),
             "currency": "USD"}
            for i, t in enumerate(ts)
        ],
    )
    monkeypatch.setattr(
        sectors, "_usd_rate", lambda c: {"USD": 1.0, "EUR": 1.1, "SEK": 0.1}.get(c)
    )
    cohort["caps"] = caps
    return cohort


def test_growth_names_come_from_the_us_first_then_europe(growth):
    growth["screen"]["us"] = [_quote(f"US{i}", 1e9) for i in range(7)]
    growth["screen"]["eu"] = [_quote("MIDS.ST", 6e9, "SEK"),
                              _quote("ENO.MC", 2.6e9, "EUR")]
    growth["countries"].update({"MIDS.ST": "Sweden", "ENO.MC": "Spain"})
    picks = sectors.growth_candidates("Technology")
    assert picks == ["US0", "US1", "US2", "US3", "US4", "MIDS.ST", "ENO.MC", "US5"]


def test_a_european_line_of_a_us_company_is_not_a_european_name(growth):
    growth["screen"]["eu"] = [_quote("I1V.DE", 3e9, "EUR"),
                              _quote("ENO.MC", 2.6e9, "EUR")]
    growth["countries"].update({"I1V.DE": "United States", "ENO.MC": "Spain"})
    assert sectors.growth_candidates("Technology") == ["ENO.MC"]


def test_the_size_band_is_in_dollars_not_the_listings_currency(growth):
    # 2B SEK is $200M: under the floor however big the number looks.
    growth["screen"]["eu"] = [_quote("TINY.ST", 2e9, "SEK"),
                              _quote("BIG.PA", 12e9, "EUR")]
    growth["countries"].update({"TINY.ST": "Sweden", "BIG.PA": "France"})
    assert sectors.growth_candidates("Technology") == []


def test_a_preferred_share_and_a_cohort_name_are_not_growth_names(growth):
    growth["screen"]["us"] = [_quote("SLG-PI", 1e9), _quote("AAPL", 1e9),
                              _quote("STRL", 5e9)]
    assert sectors.growth_candidates("Technology", known=("AAPL",)) == ["STRL"]


def test_growth_names_sit_beside_the_cohort_and_never_in_its_scores(growth):
    plain = sectors.scan_sector("Technology")
    growth["caps"].update({"STRL": 5e9, "AAPL": 3e9})
    scan = sectors.scan_sector("Technology", growth=("STRL", "AAPL"))
    assert scan.tickers == plain.tickers
    assert scan.podium == plain.podium
    assert scan.scores == plain.scores
    # AAPL is in the cohort already: listed once, as itself.
    assert scan.growth_tickers == ("STRL",)


def test_a_growth_name_that_outgrew_the_band_is_dropped(growth):
    growth["caps"].update({"STRL": 5e9, "GONE": 40e9, "NOCAP": None})
    scan = sectors.scan_sector("Technology", growth=("STRL", "GONE", "NOCAP"))
    assert scan.growth_tickers == ("STRL",)


def test_growth_names_survive_a_round_trip(growth):
    growth["caps"]["STRL"] = 5e9
    scan = sectors.scan_sector("Technology", growth=("STRL",))
    sectors.save_scan({"Technology": scan})
    assert sectors.load_scan()["Technology"].growth_tickers == ("STRL",)


def test_a_failed_growth_screen_refetches_last_nights_names(growth, monkeypatch):
    growth["caps"]["STRL"] = 5e9
    growth["screen"]["us"] = [_quote("STRL", 5e9)]
    sectors.run_scan(("Technology",), pause_s=0)
    assert sectors.load_scan()["Technology"].growth_tickers == ("STRL",)

    def refused(*a, **kw):
        raise YFRateLimitError()

    monkeypatch.setattr(sectors, "_screen", refused)
    sectors.run_scan(("Technology",), pause_s=0)
    assert sectors.load_scan()["Technology"].growth_tickers == ("STRL",)


def test_dollar_cap_reads_a_pence_line_in_pounds(monkeypatch):
    """Yahoo states a GBp line's cap in pounds: the rate applies, not the 1/100."""
    from stocks.data import fx

    monkeypatch.setattr(fx, "spot", lambda iso, to: ({"GBP": 1.3}[iso], "2026-11-20"))
    rows = [
        {"ticker": "RPI.L", "market_cap": 1e9, "currency": "GBp"},
        {"ticker": "AXTI", "market_cap": 5e8, "currency": "USD"},
        {"ticker": "ODD", "market_cap": 5e8, "currency": None},
    ]
    out = sectors.with_cap_usd(rows)
    assert [r["market_cap_usd"] for r in out] == [1.3e9, 5e8, None]
    assert "market_cap_usd" not in rows[0]  # the fetched rows stay untouched
