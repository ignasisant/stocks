from stocks.analysis import aftermath


def _closes():
    import pandas as pd

    idx = pd.bdate_range("2026-01-01", periods=200)
    return pd.Series([100 + i for i in range(len(idx))], index=idx)


def test_buy_into_a_rise_is_right_and_sale_is_wrong():
    closes = _closes()
    day = closes.index[10].date()
    rows = aftermath.follow(
        [
            aftermath.Trade(day, "A", "CEO", 1000.0, True),
            aftermath.Trade(day, "B", "CFO", -1000.0, True),
        ],
        closes,
    )
    by = {r.insider: r for r in rows}
    assert by["A"].side == "buy" and by["A"].right
    assert by["B"].side == "sell" and not by["B"].right
    assert by["A"].early_pct is not None


def test_trade_without_later_close_is_skipped():
    closes = _closes()
    last = closes.index[-1].date()
    assert aftermath.follow([aftermath.Trade(last, "A", "CEO", 1.0, True)], closes) == []
