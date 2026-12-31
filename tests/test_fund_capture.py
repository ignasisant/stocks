"""Upside/downside capture: the ratio against hand-worked months, and the gaps.

The fixtures use constant monthly returns so the expected ratio is exact:
index +2 % in up months and -4 % in down months, fund +3 % and -2 % gives an
upside capture of 0.03 / 0.02 = 1.5 and a downside capture of 0.02 / 0.04 = 0.5.
"""

import pandas as pd
import pytest

from stocks.analysis.fund_capture import (
    MIN_MONTHS,
    capture,
    in_currency,
    monthly_returns,
)


def closes_from(monthly: list[float], start: float = 100.0) -> pd.Series:
    """Month-end closes compounding `monthly` returns, from a start price."""
    dates = pd.date_range("2020-01-31", periods=len(monthly) + 1, freq="ME")
    values = [start]
    for r in monthly:
        values.append(values[-1] * (1 + r))
    return pd.Series(values, index=dates)


def alternating(up: float, down: float, pairs: int) -> list[float]:
    return [up, down] * pairs


def test_hand_worked_ratio_is_exact():
    index = closes_from(alternating(0.02, -0.04, 18))
    fund = closes_from(alternating(0.03, -0.02, 18))
    got = capture(fund, index)
    assert got is not None
    assert got.up == pytest.approx(1.5)
    assert got.down == pytest.approx(0.5)
    assert got.months == 36  # 37 month-end closes give 36 monthly returns


def test_since_is_the_first_month_both_are_in():
    index = closes_from(alternating(0.02, -0.04, 18))
    fund = closes_from(alternating(0.03, -0.02, 18))
    got = capture(fund, index)
    # The first return is the second month-end: 2020-02-29.
    assert got.since == "2020-02-29"


def test_a_fund_that_is_its_index_captures_one_hundred_percent():
    index = closes_from(alternating(0.02, -0.04, 18))
    got = capture(index, index)
    assert got.up == pytest.approx(1.0)
    assert got.down == pytest.approx(1.0)


def test_too_few_months_is_a_gap_not_a_ratio():
    index = closes_from(alternating(0.02, -0.04, 10))  # 20 returns
    assert 20 < MIN_MONTHS
    assert capture(index, index) is None


def test_a_side_with_too_few_months_is_a_gap():
    index = closes_from([0.02] * 30 + [-0.04] * 2)  # only two down months
    fund = closes_from([0.03] * 30 + [-0.02] * 2)
    assert capture(fund, index) is None


def test_months_only_one_series_has_are_dropped():
    index = closes_from(alternating(0.02, -0.04, 18))
    # The fund skips its last two month-ends: the ratio counts the common months.
    fund = index.iloc[:-2] * 1.0
    got = capture(fund, index)
    assert got is not None
    assert got.months == 34  # 36 returns, the fund has 34 of them
    assert got.up == pytest.approx(1.0)


def test_monthly_returns_uses_month_end_not_every_day():
    days = pd.date_range("2020-01-01", "2020-03-31", freq="D")
    closes = pd.Series(range(1, len(days) + 1), index=days, dtype=float)
    rets = monthly_returns(closes)
    assert len(rets) == 2
    assert rets.index[0] == pd.Timestamp("2020-02-29")


def test_monthly_returns_of_nothing_is_empty():
    assert monthly_returns(pd.Series(dtype=float)).empty


def test_same_currency_passes_through_untouched():
    series = closes_from([0.01, 0.02])
    assert in_currency(series, "EUR", "EUR", lambda *a: None) is series


def test_unknown_native_currency_is_a_gap_not_the_raw_series():
    series = closes_from([0.01, 0.02])
    assert in_currency(series, None, "EUR", lambda *a: None) is None


def test_missing_rate_is_a_gap():
    series = closes_from([0.01, 0.02])
    assert in_currency(series, "USD", "EUR", lambda *a: None) is None


def test_series_is_multiplied_by_the_daily_rate():
    series = closes_from([0.0, 0.0, 0.0])
    rate = pd.Series(2.0, index=series.index)
    out = in_currency(series, "USD", "EUR", lambda *a: rate)
    assert out is not None
    assert out.iloc[0] == pytest.approx(series.iloc[0] * 2.0)


# ----------------------------------------------------------------- the route
from stocks import loaders  # noqa: E402
from stocks.analysis.fund_capture import Capture  # noqa: E402
from tests.test_api_fundamentals import (  # noqa: E402
    AUTH,
    _serve_fund,
    client,  # noqa: F401 — the fixture
    fund_offline,  # noqa: F401 — the fixture
    token,  # noqa: F401 — the fixture
)


def test_a_short_window_is_the_last_months_of_the_full_history():
    index = closes_from(alternating(0.02, -0.04, 30))  # 60 returns
    fund = closes_from(alternating(0.03, -0.02, 30))
    full = capture(fund, index)
    short = capture(fund, index, window=36)
    assert full.months == 60
    assert short.months == 36
    assert short.up == pytest.approx(1.5)
    # 60 returns end at close 60; 36 of them start at close 25: 2022-02-28.
    assert short.since == "2022-02-28"


def test_a_window_the_history_cannot_fill_is_a_gap_not_the_full_history():
    index = closes_from(alternating(0.02, -0.04, 18))  # 36 returns
    fund = closes_from(alternating(0.03, -0.02, 15))  # 30 returns in common
    assert capture(fund, index) is not None
    assert capture(fund, index, window=36) is None


def test_the_fund_route_carries_its_capture_against_the_index_its_name_reads(
    request, monkeypatch
):
    """IWDA's name reads as world exposure, so the capture is against ACWI."""
    api = request.getfixturevalue("client")
    request.getfixturevalue("fund_offline")
    _serve_fund(
        monkeypatch, "IWDA.AS", "iShares Core MSCI World UCITS ETF", currency="USD"
    )
    seen = {}

    def fake(ticker, native, benchmark, base, window=None):
        seen.setdefault(window, {}).update(
            ticker=ticker, native=native, benchmark=benchmark, base=base
        )
        if window is None:
            return Capture(up=1.05, down=0.92, months=60, since="2021-06-30")
        return Capture(up=1.2, down=0.8, months=36, since="2023-06-30")

    monkeypatch.setattr(loaders, "fund_capture", fake)
    body = api.get("/v1/ticker/IWDA.AS/fund?base=EUR", headers=AUTH).json()
    expected = {
        "ticker": "IWDA.AS",
        "native": "USD",
        "benchmark": "ACWI",
        "base": "EUR",
    }
    assert seen == {None: expected, 36: expected}
    assert body["capture"] == {
        "up": 1.05,
        "down": 0.92,
        "months": 60,
        "since": "2021-06-30",
        "benchmark": "MSCI ACWI",
        "currency": "EUR",
    }
    assert body["capture_3y"] == {
        "up": 1.2,
        "down": 0.8,
        "months": 36,
        "since": "2023-06-30",
        "benchmark": "MSCI ACWI",
        "currency": "EUR",
    }


def test_a_fund_with_no_gap_free_capture_says_null(request, monkeypatch):
    api = request.getfixturevalue("client")
    request.getfixturevalue("fund_offline")
    _serve_fund(
        monkeypatch, "IWDA.AS", "iShares Core MSCI World UCITS ETF", currency="USD"
    )
    monkeypatch.setattr(loaders, "fund_capture", lambda *a: None)
    body = api.get("/v1/ticker/IWDA.AS/fund", headers=AUTH).json()
    assert body["capture"] is None


def test_the_loader_converts_both_series_and_keeps_a_constant_rate_out_of_the_ratio(
    monkeypatch,
):
    """A constant FX rate scales both prices and leaves every monthly return alone."""
    from stocks.analysis import portfolio
    from stocks.loaders import bars

    fund = closes_from(alternating(0.03, -0.02, 18), start=50.0)
    index = closes_from(alternating(0.02, -0.04, 18), start=3000.0)
    series = {"IWDA.AS": fund, "ACWI": index}
    monkeypatch.setattr(bars, "daily_closes", lambda t, period="max": series[t])
    rates = {}

    def fx(currencies, idx, base="EUR"):
        rates.update(currencies=list(currencies), base=base)
        return {c: pd.Series(0.5, index=idx) for c in currencies}

    monkeypatch.setattr(portfolio, "fx_frame", fx)
    # The ttl memo: a previous test's answer must not stand in for this one.
    loaders.fund_capture.cache_clear()
    got = loaders.fund_capture("IWDA.AS", "USD", "ACWI", "EUR")
    assert rates == {"currencies": ["USD"], "base": "EUR"}
    assert got is not None
    assert got.up == pytest.approx(1.5)
    assert got.down == pytest.approx(0.5)


def test_the_loader_is_a_gap_when_the_fund_has_no_currency():
    from stocks import loaders

    loaders.fund_capture.cache_clear()
    assert loaders.fund_capture("IWDA.AS", None, "ACWI", "EUR") is None


def test_a_month_with_no_close_is_not_bridged_into_one_return():
    index = closes_from(alternating(0.02, -0.04, 24))
    # The fund is its index, with one month's NAV missing in the middle.
    gone = index.index.to_period("M") == index.index.to_period("M").unique()[20]
    fund = index[~gone]
    got = capture(fund, index)
    assert got is not None
    # The month after the gap spanned two months and was set against one of
    # the index's: a fund that is its index no longer captured 100 %.
    assert got.up == pytest.approx(1.0)
    assert got.down == pytest.approx(1.0)
    # The missing month and the one after it are out.
    assert got.months == capture(index, index).months - 2
