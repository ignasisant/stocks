"""Price levels around the quote and five trend checks, off daily closes.

Levels are the averages a chart reader watches (20, 50 and 200 sessions), the
year's closing extremes and the lowest close of the last quarter. Each sits
above the price (resistance) or below it (support) and carries its distance.
Context for timing, never a forecast and never a reason to buy.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from stocks.analysis.indicators import rsi, sma
from stocks.analysis.trend import momentum_12_1

SWING_SESSIONS = 60
# A swing low this close to the year's low is the same level, said once.
_SAME = 0.02
MIN_SESSIONS = 50


@dataclass(frozen=True)
class Level:
    kind: str  # high_52w | low_52w | swing_low | sma20 | sma50 | sma200
    price: float
    dist_pct: float  # level over price, minus one, in %
    day: date | None = None


@dataclass(frozen=True)
class Check:
    kind: str  # above_sma20 | above_sma50 | above_sma200 | golden | momentum
    ok: bool
    a: float
    b: float | None = None


@dataclass(frozen=True)
class Reading:
    price: float
    levels: list[Level]
    checks: list[Check]
    rsi14: float | None


def _last(s: pd.Series) -> float | None:
    s = s.dropna()
    return float(s.iloc[-1]) if len(s) else None


def read(closes: pd.Series) -> Reading | None:
    s = pd.to_numeric(closes, errors="coerce").dropna()
    if len(s) < MIN_SESSIONS:
        return None
    price = float(s.iloc[-1])
    if price <= 0:
        return None
    year = s[s.index > s.index[-1] - pd.DateOffset(years=1)]
    avgs = {n: _last(sma(s, n)) for n in (20, 50, 200)}

    def level(kind: str, value: float, day: date | None = None) -> Level:
        return Level(kind, value, (value / price - 1) * 100, day)

    out = [
        level("high_52w", float(year.max()), year.idxmax().date()),
        level("low_52w", float(year.min()), year.idxmin().date()),
    ]
    recent = s.iloc[-SWING_SESSIONS:]
    low = float(recent.min())
    if abs(low / float(year.min()) - 1) > _SAME and low < price:
        out.append(level("swing_low", low, recent.idxmin().date()))
    out += [level(f"sma{n}", v) for n, v in avgs.items() if v is not None]
    out.sort(key=lambda lv: lv.price, reverse=True)

    checks = [
        Check(f"above_sma{n}", price > v, price, v)
        for n, v in avgs.items()
        if v is not None
    ]
    if avgs[50] is not None and avgs[200] is not None:
        checks.append(Check("golden", avgs[50] > avgs[200], avgs[50], avgs[200]))
    mom = momentum_12_1(s)
    if mom is not None:
        checks.append(Check("momentum", mom > 0, mom * 100))
    return Reading(price, out, checks, _last(rsi(s, 14)))
