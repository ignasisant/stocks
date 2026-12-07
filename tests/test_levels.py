import pandas as pd

from stocks.analysis import levels


def _series(values):
    idx = pd.bdate_range(end="2026-12-01", periods=len(values))
    return pd.Series(values, index=idx)


def test_short_history_has_no_read():
    assert levels.read(_series([10.0] * 30)) is None


def test_levels_split_around_price_and_checks():
    closes = [100 + i * 0.5 for i in range(300)] + [250 - i for i in range(10)]
    got = levels.read(_series(closes))
    assert got is not None
    by = {lv.kind: lv for lv in got.levels}
    assert by["high_52w"].dist_pct > 0 > by["low_52w"].dist_pct
    assert by["high_52w"].day is not None
    assert [lv.price for lv in got.levels] == sorted(
        (lv.price for lv in got.levels), reverse=True
    )
    kinds = {c.kind: c for c in got.checks}
    assert kinds["above_sma20"].ok is False
    assert kinds["above_sma200"].ok is True
    assert kinds["golden"].ok is True
    assert len(got.checks) == 5


def test_swing_low_dropped_when_it_is_the_year_low():
    got = levels.read(_series([100.0] * 100 + [100.0 - i * 0.4 for i in range(100)]))
    assert got is not None
    assert "swing_low" not in {lv.kind for lv in got.levels}
