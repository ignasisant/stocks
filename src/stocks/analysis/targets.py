"""How the analysts' price target moved against the price, month by month.

Pure over the raw upgrades/downgrades frame: at each month-end, every firm's
latest target set in the previous year counts, and the median of them is set
beside that month's last close. A month with fewer than `MIN_FIRMS` firms is
left out rather than drawn from one desk's opinion.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

MIN_FIRMS = 3
MONTHS = 13
STALE_DAYS = 365


@dataclass(frozen=True)
class TargetPoint:
    day: date
    target: float
    price: float
    firms: int


def read(frame: pd.DataFrame | None, closes: pd.Series, today: date) -> list[TargetPoint]:
    """Oldest-first month-end points; empty without enough coverage."""
    if (
        frame is None
        or frame.empty
        or "currentPriceTarget" not in frame.columns
        or closes is None
        or closes.empty
    ):
        return []
    rows = frame.copy()
    rows.index = pd.to_datetime(rows.index).tz_localize(None)
    rows = rows[rows["currentPriceTarget"].fillna(0) > 0].sort_index()
    rows = rows[rows["Firm"].astype(str).str.strip() != ""]
    series = closes.dropna().copy()
    series.index = pd.to_datetime(series.index).tz_localize(None)
    if rows.empty or series.empty:
        return []
    ends = pd.date_range(end=pd.Timestamp(today), periods=MONTHS, freq="ME")
    out: list[TargetPoint] = []
    for end in ends:
        seen = series[series.index <= end]
        if seen.empty or (end - seen.index[-1]).days > 10:
            continue
        stamp = seen.index[-1]
        window = rows[
            (rows.index <= end + pd.Timedelta(days=1))
            & (rows.index > end - pd.Timedelta(days=STALE_DAYS))
        ]
        latest = window.groupby("Firm")["currentPriceTarget"].last()
        if len(latest) < MIN_FIRMS:
            continue
        out.append(
            TargetPoint(
                day=stamp.date(),
                target=float(latest.median()),
                price=float(seen.iloc[-1]),
                firms=int(len(latest)),
            )
        )
    return out
