"""What a fall costs one holding: the day's value at risk, the distance from
the year's high, and a ladder of prices (round falls, the year's low and the
holder's own exit rules) each with the money it would take off the position.

A cost of a hypothetical, not a forecast. Every loss is the position's value
times the fall, so it sits in the reader's currency at today's rate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from stocks.analysis.portfolio.stats import MIN_VAR_DAYS, historical_var

SESSIONS = 250
FALLS = (10, 20, 30)


@dataclass(frozen=True)
class Reading:
    price: float
    high: float
    low: float
    from_high_pct: float
    var_pct: float | None
    cvar_pct: float | None


@dataclass(frozen=True)
class Step:
    kind: str  # "fall" | "low" | "rule"
    price: float
    drop_pct: float  # negative
    rule: str | None = None
    level: float | None = None


def read(closes: pd.Series) -> Reading | None:
    """The last close against the last year, and the 95 % one-day tail."""
    closes = closes.dropna().sort_index().tail(SESSIONS + 1)
    if len(closes) < 2 or float(closes.iloc[-1]) <= 0:
        return None
    price = float(closes.iloc[-1])
    high, low = float(closes.max()), float(closes.min())
    returns = closes.pct_change().dropna()
    var = historical_var(returns)
    var_pct = None if math.isnan(var) else var * 100
    cvar_pct = None
    if var_pct is not None:
        tail = returns[returns <= var]
        cvar_pct = float(tail.mean()) * 100 if len(tail) else None
    return Reading(price, high, low, (price / high - 1) * 100, var_pct, cvar_pct)


def loss(value: float, drop_pct: float) -> float:
    """Money lost on a position worth `value` if the price falls `drop_pct` (< 0)."""
    return value * drop_pct / 100


def ladder(reading: Reading, rules: list[dict], avg_cost: float | None) -> list[Step]:
    """Prices below today's, nearest first: the round falls, the year's low and
    each exit rule that names a price. A rule already met or one with no price
    (a weight cap) has no step."""
    steps = [Step("fall", reading.price * (1 - n / 100), -float(n)) for n in FALLS]
    if reading.low < reading.price:
        steps.append(Step("low", reading.low, (reading.low / reading.price - 1) * 100))
    for rule in rules:
        kind, level = rule.get("rule"), rule.get("level")
        if not isinstance(level, int | float) or level <= 0:
            continue
        if kind == "below":
            target = float(level)
        elif kind == "drawdown_high":
            target = reading.high * (1 - level / 100)
        elif kind == "drawdown_cost" and avg_cost:
            target = avg_cost * (1 - level / 100)
        else:
            continue
        if 0 < target < reading.price:
            drop = (target / reading.price - 1) * 100
            steps.append(Step("rule", target, drop, kind, float(level)))
    return sorted(steps, key=lambda s: -s.drop_pct)


__all__ = ["FALLS", "MIN_VAR_DAYS", "Reading", "Step", "ladder", "loss", "read"]
