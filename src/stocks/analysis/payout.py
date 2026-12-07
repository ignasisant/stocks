"""A company's dividend record: what it paid each year and how steadily.

Read off the per-share payment history (`data.dividends`), so every figure is
what was paid, not what was announced or projected.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from stocks.data.dividends import DividendHistory

# Years shown, and the span the growth rate is taken over.
YEARS = 10
CAGR_YEARS = 5


@dataclass(frozen=True)
class PayoutYear:
    year: int
    paid: float
    count: int
    change_pct: float | None


@dataclass(frozen=True)
class Record:
    years: list[PayoutYear] = field(default_factory=list)
    ttm: float = 0.0
    ttm_count: int = 0
    last_ex: str | None = None
    last_amount: float | None = None
    streak: int = 0
    cagr_pct: float | None = None


def record(history: DividendHistory, today: date) -> Record:
    """Yearly totals (complete calendar years, newest first), the TTM rate, the
    run of years in a row that paid more than the one before, and the growth
    rate over the last `CAGR_YEARS`.

    The year in progress is left out of the totals and the streak: it is
    partial, and a half year would read as a cut.
    """
    if not history.payments:
        return Record()
    totals: dict[int, float] = {}
    counts: dict[int, int] = {}
    for day, amount in history.payments:
        year = int(day[:4])
        totals[year] = totals.get(year, 0.0) + amount
        counts[year] = counts.get(year, 0) + 1
    done = sorted(y for y in totals if y < today.year)
    rows: list[PayoutYear] = []
    for i, year in enumerate(done):
        prev = totals[done[i - 1]] if i and done[i - 1] == year - 1 else None
        change = (totals[year] / prev - 1) * 100 if prev else None
        rows.append(PayoutYear(year, totals[year], counts[year], change))
    streak = 0
    for row in reversed(rows):
        if row.change_pct is None or row.change_pct <= 0.5:
            break
        streak += 1
    cagr = None
    if len(rows) > CAGR_YEARS:
        first, last = rows[-1 - CAGR_YEARS], rows[-1]
        if first.paid > 0 and last.year - first.year == CAGR_YEARS:
            cagr = ((last.paid / first.paid) ** (1 / CAGR_YEARS) - 1) * 100
    last_ex, last_amount = history.payments[-1]
    return Record(
        years=rows[-YEARS:][::-1],
        ttm=history.trailing(today),
        ttm_count=history.trailing_count(today),
        last_ex=last_ex,
        last_amount=last_amount,
        streak=streak,
        cagr_pct=cagr,
    )
