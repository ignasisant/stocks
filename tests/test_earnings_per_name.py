"""The calendar's memo keeps each name, not only each set of names (PERF-07).

`loaders.earnings_calendar` is keyed on the whole ticker tuple, which is right
for the page and wrong underneath it: one name added to a watchlist was a new
key, and every name in it went back to Yahoo. Two accounts sharing all but one
name shared nothing.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stocks import loaders
from stocks.data import earnings as data_earnings
from stocks.data import finnhub
from stocks.data.earnings import EarningsResult


@pytest.fixture
def asked(monkeypatch):
    calls: list[str] = []
    soon = date.today() + timedelta(days=5)
    past = date.today() - timedelta(days=80)

    def fetch(ticker):
        calls.append(ticker)
        return [past, soon], [EarningsResult(ticker, past, 1.0, 1.1, 10.0)]

    monkeypatch.setattr(data_earnings, "fetch_earnings", fetch)
    monkeypatch.setattr(finnhub, "earnings_window", lambda ref=None: None)
    _clear()
    yield calls
    _clear()


def _clear():
    loaders.earnings_calendar.cache_clear()
    if (memo := getattr(loaders, "one_earnings", None)) is not None:
        memo.cache_clear()


def test_one_name_more_asks_about_that_name_alone(asked):
    loaders.earnings_calendar(("AAPL", "MSFT"))
    events, results = loaders.earnings_calendar(("AAPL", "MSFT", "NVDA"))
    assert sorted(asked) == ["AAPL", "MSFT", "NVDA"]
    assert {e.ticker for e in events} == {"AAPL", "MSFT", "NVDA"}
    assert {r.ticker for r in results} == {"AAPL", "MSFT", "NVDA"}


def test_two_sets_that_overlap_share_the_names_they_have_in_common(asked):
    loaders.earnings_calendar(("AAPL", "MSFT", "NVDA"))
    loaders.earnings_calendar(("ASML", "MSFT"))
    assert sorted(asked) == ["AAPL", "ASML", "MSFT", "NVDA"]


def test_a_rate_limit_is_not_kept_as_a_name_with_no_prints(asked, monkeypatch):
    from yfinance.exceptions import YFRateLimitError

    def throttled(ticker):
        raise YFRateLimitError()

    monkeypatch.setattr(data_earnings, "fetch_earnings", throttled)
    with pytest.raises(YFRateLimitError):
        loaders.one_earnings("AAPL")
    monkeypatch.setattr(
        data_earnings, "fetch_earnings", lambda t: ([date.today()], [])
    )
    assert loaders.one_earnings("AAPL") == ([date.today()], [])
