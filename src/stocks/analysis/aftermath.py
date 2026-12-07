"""What the price did after insiders' open-market trades.

A buy is read as right when the price is higher today than on the day, a sale
as right when it is lower. That is hindsight on a handful of trades, not a
signal: the card says so and never scores an insider.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

# Days after the trade the early read is taken at.
EARLY_DAYS = 90
SHOWN = 12


@dataclass(frozen=True)
class Trade:
    day: date
    insider: str
    role: str
    value: float | None  # signed: negative is a sale
    open_market: bool


@dataclass(frozen=True)
class After:
    day: date
    insider: str
    role: str
    side: str  # "buy" | "sell"
    value: float | None
    move_pct: float  # trade day's close to the latest
    early_pct: float | None  # to EARLY_DAYS later, once that has passed
    right: bool


def _close_on(closes: pd.Series, day: date) -> tuple[date, float] | None:
    """First close on or after `day`."""
    at = closes.index.searchsorted(pd.Timestamp(day))  # ty: ignore[no-matching-overload]
    if at >= len(closes):
        return None
    return closes.index[at].date(), float(closes.iloc[at])


def follow(trades: list[Trade], closes: pd.Series) -> list[After]:
    """Every open-market trade, one row per insider, day and side, newest first.

    A trade with no close at or after it, or made on the last session, has no
    "after" yet and is left out.
    """
    closes = closes.dropna()
    if closes.empty:
        return []
    closes = closes.sort_index()
    last_day, last = closes.index[-1].date(), float(closes.iloc[-1])
    merged: dict[tuple[date, str, str], Trade] = {}
    for t in trades:
        if not t.open_market or not t.value:
            continue
        key = (t.day, t.insider, "buy" if t.value > 0 else "sell")
        prior = merged.get(key)
        merged[key] = (
            t
            if prior is None
            else Trade(t.day, t.insider, t.role, (prior.value or 0.0) + t.value, True)
        )
    rows: list[After] = []
    for (day, _, side), t in merged.items():
        start = _close_on(closes, day)
        if start is None or start[0] >= last_day or start[1] <= 0:
            continue
        move = (last / start[1] - 1) * 100
        later = _close_on(closes, day + timedelta(days=EARLY_DAYS))
        early = (
            (later[1] / start[1] - 1) * 100
            if later is not None and day + timedelta(days=EARLY_DAYS) <= last_day
            else None
        )
        right = (move > 0) == (side == "buy")
        rows.append(After(day, t.insider, t.role, side, t.value, move, early, right))
    rows.sort(key=lambda r: r.day, reverse=True)
    return rows
