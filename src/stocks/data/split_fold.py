"""Bars Yahoo stamped a split on and never restated.

Yahoo's prices are split-adjusted: every bar before a split is divided by it,
and the whole app reads them that way. Not always. LYP5.DE split 100:1 in
October 2026; the event is on the chart, and the daily bars still run 497.92
one session and 5.00 the next (its hourly ones are adjusted). Read as they
come, the book loses 99 % overnight, and the missing-split scan compares a
raw fill with a raw close, sees 1 and concludes the ledger is right.

The bars themselves say which case it is: an adjusted series crosses the
split without a step, a raw one steps by the ratio. The stamp can sit a
session or so off the step (one late, here), so the step is looked for around
it, never assumed on it. No step, nothing touched: a series Yahoo restates
tomorrow stops being folded by itself.
"""

from __future__ import annotations

import math

import pandas as pd

PRICES = ("Open", "High", "Low", "Close", "Adj Close")
# What `actions=True` adds to a download, and nothing downstream reads.
ACTIONS = ("Dividends", "Stock Splits", "Capital Gains")

# Sessions around the stamp the step is looked for in.
_REACH = 5
# Closer to 1 than this a split's step is a bad day's move
# (`portfolio.corporate` believes the same splits).
_MIN_RATIO = 1.5
# How far, in log, the step may sit from the ratio: that session's own move.
# A quarter of a small ratio, so a 3:2 is not read into a fall of a fifth.
_SLACK = 0.12


def stamped(bars: pd.DataFrame) -> list[tuple[pd.Timestamp, float]]:
    """The splits a chart frame carries, oldest first."""
    if "Stock Splits" not in bars:
        return []
    column = bars["Stock Splits"]
    return [(day, float(r)) for day, r in column.items() if r > 0]


def _step(closes: pd.Series, stamp: pd.Timestamp, ratio: float) -> int | None:
    """Position in `closes` of the first bar on the new scale, or None when
    the series crosses the split without a step."""
    if not ratio > 0 or 1 / _MIN_RATIO < ratio < _MIN_RATIO:
        return None
    wanted = math.log(ratio)
    slack = min(_SLACK, abs(wanted) / 4)
    at = len(closes[closes.index < stamp])
    best: tuple[float, int] | None = None
    for i in range(max(1, at - _REACH), min(len(closes), at + _REACH + 1)):
        off = abs(math.log(closes.iloc[i - 1] / closes.iloc[i]) - wanted)
        # And it stays there: one misprinted bar steps down and back up.
        before = closes.iloc[max(0, i - _REACH) : i].median()
        after = closes.iloc[i : i + _REACH].median()
        held = abs(math.log(before / after) - wanted)
        if off <= slack and held <= 2 * slack and (best is None or off < best[0]):
            best = (off, i)
    return best[1] if best else None


def fold(bars: pd.DataFrame) -> tuple[pd.DataFrame, dict[pd.Timestamp, pd.Timestamp]]:
    """`bars` with every stamped-but-unapplied split applied to the bars
    before it, and {stamp: first bar on the new scale} for each one applied.

    The same frame back, untouched, when Yahoo did its part.
    """
    found: dict[pd.Timestamp, pd.Timestamp] = {}
    if bars is None or bars.empty or "Close" not in bars:
        return bars, found
    for stamp, ratio in stamped(bars):
        closes = bars["Close"].dropna()
        closes = closes[closes > 0]
        i = _step(closes, stamp, ratio)
        if i is None:
            continue
        first = closes.index[i]
        if not found:
            bars = bars.copy()
        old = bars.index < first
        for column in PRICES:
            if column in bars:
                bars[column] = bars[column].where(~old, bars[column] / ratio)
        if "Volume" in bars:
            bars["Volume"] = bars["Volume"].where(~old, bars["Volume"] * ratio)
        found[stamp] = first
    return bars, found
