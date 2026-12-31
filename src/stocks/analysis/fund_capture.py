"""Upside and downside capture: how much of an index's up and down months a fund kept.

Read per month, on month-end closes. In the months the index rose, the fund's
geometric average monthly return over the index's is its upside capture; in
the months it fell, the same ratio is its downside capture. Above 100 % on the
upside and below 100 % on the downside is what a fund that beat its index
looks like; the reverse is what one that lagged looks like.

Both series must be in one currency before this runs: a ratio of two returns
in different currencies is the exchange rate's, not the fund's. `in_currency`
does that conversion and returns None rather than a series the rate cannot
reach, so the caller shows a gap instead of a wrong number.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

# Fewer months than this and the ratio is one good or bad stretch, not a habit.
MIN_MONTHS = 24
# The short window beside the full history: three years of month-ends.
SHORT_WINDOW = 36
# Each side needs this many months: a fund with three up months has no
# upside capture worth printing.
MIN_SIDE = 3

# An index's currency where it is not dollars. Everything else in the page's
# benchmark table (S&P 500, ACWI, EEM, Nasdaq) is quoted in dollars.
INDEX_CURRENCY = {"^STOXX50E": "EUR", "^N225": "JPY", "^HSI": "HKD"}


@dataclass(frozen=True)
class Capture:
    up: float  # fraction: 1.05 == 105 % of the index's up-month return
    down: float  # fraction: 0.92 == 92 % of the index's down-month loss
    months: int  # months both series were in
    since: str  # ISO date of the first month the ratio counts, month-end


def monthly_returns(closes: pd.Series) -> pd.Series:
    """Month-end return of a daily close series, indexed by month-end date.
    Only months whose own end and the one before both have a close."""
    s = closes.dropna().sort_index()
    if s.empty:
        return pd.Series(dtype=float)
    # A month with no close stays in as a gap, so the return after it is no
    # return at all: dropped first, the next month's change spanned two months
    # and was set against one month of the index.
    month_end = s.resample("ME").last()
    return month_end.pct_change(fill_method=None).dropna()


def in_currency(
    series: pd.Series, native: str | None, base: str, rate
) -> pd.Series | None:
    """`series` from `native` into `base` at the daily rate `rate` gives.

    `rate` is a callable from (currency, index) to a rate series, so the FX
    source stays at the edge and this stays a pure function. None when there
    is no native currency or no rate to be had.
    """
    if native == base:
        return series
    if not native:
        return None  # a series of unknown currency is a gap, not a guess
    fx = rate(native, series.index, base)
    if fx is None:
        return None
    converted = (series * fx.reindex(series.index).ffill()).dropna()
    return converted if len(converted) >= 2 else None


def _geometric(returns: pd.Series) -> float:
    return float(np.prod(1.0 + returns.to_numpy()) ** (1.0 / len(returns)) - 1.0)


def capture(
    fund: pd.Series, index: pd.Series, window: int | None = None
) -> Capture | None:
    """Upside and downside capture of `fund` against `index`, or None.

    Both series are daily closes in the same currency. Months are matched on
    month-end; a month only one of them has is dropped, so the ratio is always
    over the same calendar. `window` keeps only the last that many of those
    common months, or None when there are fewer (a short window beside the full
    history, never instead of it).
    """
    both = pd.concat(
        [monthly_returns(fund).rename("fund"), monthly_returns(index).rename("index")],
        axis=1,
        join="inner",
    ).dropna()
    if window is not None:
        # A window is only a window when the months are there: 30 months is
        # the full history again, under a label that says three years.
        if len(both) < window:
            return None
        both = both.tail(window)
    if len(both) < MIN_MONTHS:
        return None
    up = both[both["index"] > 0]
    down = both[both["index"] < 0]
    if len(up) < MIN_SIDE or len(down) < MIN_SIDE:
        return None
    up_ratio = _geometric(up["fund"]) / _geometric(up["index"])
    down_ratio = _geometric(down["fund"]) / _geometric(down["index"])
    if not (np.isfinite(up_ratio) and np.isfinite(down_ratio)):
        return None
    return Capture(
        up=float(up_ratio),
        down=float(down_ratio),
        months=len(both),
        since=f"{both.index[0]:%Y-%m-%d}",
    )
