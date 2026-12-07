from datetime import date

import pandas as pd

from stocks.analysis import targets


def _frame(rows):
    return pd.DataFrame(
        rows, columns=["GradeDate", "Firm", "currentPriceTarget"]
    ).set_index("GradeDate")


def test_median_of_each_firms_latest_target():
    days = pd.bdate_range("2025-10-01", "2026-12-01")
    closes = pd.Series(100.0, index=days)
    frame = _frame(
        [
            (pd.Timestamp("2026-01-05"), "A", 100),
            (pd.Timestamp("2026-01-06"), "B", 120),
            (pd.Timestamp("2026-01-07"), "C", 140),
            (pd.Timestamp("2026-02-10"), "A", 200),
        ]
    )
    got = {p.day.month: p for p in targets.read(frame, closes, date(2026, 11, 30))}
    assert got[1].target == 120 and got[1].firms == 3
    assert got[2].target == 140  # A raised to 200: median of 200, 120, 140
    assert 12 not in got or got[12].firms == 3


def test_too_few_firms_is_no_point():
    days = pd.bdate_range("2025-10-01", "2026-12-01")
    closes = pd.Series(100.0, index=days)
    frame = _frame(
        [(pd.Timestamp("2026-01-05"), "A", 100), (pd.Timestamp("2026-01-06"), "B", 90)]
    )
    assert targets.read(frame, closes, date(2026, 11, 30)) == []
    assert targets.read(None, closes, date(2026, 11, 30)) == []
