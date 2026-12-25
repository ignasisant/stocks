"""A split Yahoo stamps on the chart and never applies to the bars before it.

Measured on LYP5.DE (2026-12-25): 100:1 stamped on 2026-10-27, the daily bars
running 497.92 on the 23rd and 5.00 on the 26th. The book holding it lost 99 %
overnight, and the missing-split scan read a raw fill against a raw close and
answered "restated".
"""

from __future__ import annotations

import pandas as pd
import pytest

from stocks.data import fetch, split_fold
from stocks.portfolio import corporate, split_sweep, validate
from stocks.portfolio.ledger import Transaction, add_many, all_transactions
from stocks.portfolio.statement import ParseResult

NAME = "LATE.DE"
DAYS = pd.bdate_range("2026-02-17", "2026-12-23")
STEP, STAMP = pd.Timestamp("2026-10-26"), pd.Timestamp("2026-10-27")


def _bars(old: float, new: float, ratio: float, *, step=STEP, stamp=STAMP):
    close = pd.Series([old if d < step else new for d in DAYS], index=DAYS)
    return pd.DataFrame(
        {
            "Open": close,
            "High": close * 1.01,
            "Low": close * 0.99,
            "Close": close,
            "Adj Close": close,
            "Volume": [1000] * len(DAYS),
            "Dividends": 0.0,
            "Stock Splits": [ratio if d == stamp else 0.0 for d in DAYS],
        }
    )


RAW = _bars(500.0, 5.0, 100.0)
ADJUSTED = _bars(5.0, 5.0, 100.0)


def test_the_bars_before_an_unapplied_split_are_put_on_the_new_scale():
    out, found = split_fold.fold(RAW)
    assert found == {STAMP: STEP}
    for column in ("Open", "High", "Low", "Close", "Adj Close"):
        assert out[column].max() < 5.2, column
    assert out["Volume"].iloc[0] == 100_000
    assert out["Volume"].iloc[-1] == 1000
    assert RAW["Close"].iloc[0] == 500.0, "the caller's frame is its own"


def test_a_series_yahoo_adjusted_comes_back_as_it_was():
    out, found = split_fold.fold(ADJUSTED)
    assert out is ADJUSTED
    assert found == {}


def test_a_reverse_split_folds_the_other_way():
    out, found = split_fold.fold(_bars(1.0, 30.0, 1 / 30))
    assert found
    assert out["Close"].min() == pytest.approx(30.0)


@pytest.mark.parametrize(
    "bars",
    [
        # A fifth off in the week of an adjusted 3:2: a bad day, not the split.
        _bars(100.0, 80.0, 1.5),
        # A halving nowhere near the stamp.
        _bars(100.0, 50.0, 2.0, step=pd.Timestamp("2026-06-01")),
        # Too small a split to tell from a day's move.
        _bars(105.0, 100.0, 1.05),
    ],
)
def test_a_move_that_is_not_the_split_is_left_alone(bars):
    assert split_fold.fold(bars)[1] == {}


def test_one_misprinted_bar_is_not_a_split():
    bars = _bars(5.0, 5.0, 100.0)
    bars.loc[STEP, "Close"] = 0.05
    assert split_fold.fold(bars)[1] == {}


@pytest.fixture
def yahoo(monkeypatch):
    """Yahoo answering `served[NAME]`, whole or by window."""
    served = {NAME: RAW}

    class Ticker:
        history_metadata: dict = {}

        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, start=None, end=None, **_):
            bars = served[self.symbol]
            if start:
                last = pd.Timestamp(end) - pd.Timedelta(days=1)
                bars = bars[pd.Timestamp(start) : last]
            return bars.copy()

    def download(names, actions=False, **_):
        hidden = [] if actions else ["Dividends", "Stock Splits"]
        return pd.concat({s: served[s].drop(columns=hidden) for s in names}, axis=1)

    monkeypatch.setattr(fetch.yf, "Ticker", Ticker)
    monkeypatch.setattr(fetch.yf, "download", download)
    monkeypatch.setattr(fetch, "ticker_aliases", lambda: {})
    for memo in ("_splits_memo", "_close_memo", "_range_memo", "_unapplied"):
        monkeypatch.setattr(fetch, memo, {})
    return served


def test_every_download_hands_over_one_scale(yahoo):
    book = fetch.fetch_many([NAME], period="1y", auto_adjust=False)[NAME]
    assert book["Close"].max() == pytest.approx(5.0)
    assert list(book.columns) == ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
    assert fetch.fetch_history(NAME)["Close"].max() == pytest.approx(5.0)


def test_a_past_close_is_on_the_scale_its_splits_say(yahoo):
    # Asked before anybody asked for the splits: the window cannot know.
    assert fetch.close_on(NAME, "2026-03-02") == 500.0
    assert fetch.splits(NAME) == [("2026-10-26", 100.0)], "dated where the bars step"
    assert fetch.close_on(NAME, "2026-03-02") == pytest.approx(5.0)
    assert fetch.range_on(NAME, "2026-03-02") == pytest.approx((4.95, 5.05))
    assert fetch.close_on(NAME, "2026-10-26") == pytest.approx(5.0)
    assert fetch.close_on(NAME, "2026-12-01") == pytest.approx(5.0)


def test_a_series_yahoo_mends_later_is_not_folded_twice(yahoo):
    fetch.splits(NAME)
    yahoo[NAME] = ADJUSTED
    assert fetch.close_on(NAME, "2026-03-02") == pytest.approx(5.0)


def _trade(day: str, action: str, quantity: float, price: float) -> Transaction:
    return Transaction(
        date=day,
        ticker=NAME,
        action=action,
        quantity=quantity,
        price=price,
        currency="EUR",
    )


@pytest.mark.parametrize("bars", [RAW, ADJUSTED])
def test_the_sweep_writes_the_split_the_book_is_missing(yahoo, tmp_path, bars):
    """Whether or not Yahoo restated the bars."""
    yahoo[NAME] = bars
    db = tmp_path / "book.db"
    rows = [_trade("2026-03-02", "buy", 2, 499.0), _trade("2026-11-09", "buy", 10, 4.9)]
    add_many(rows, db)
    wrote = split_sweep.repair(
        db, splits=fetch.splits, close_on=fetch.close_on, range_on=fetch.range_on
    )
    assert wrote == 1
    [split] = [t for t in all_transactions(db) if t.action == "split"]
    assert split.quantity == 100.0


def test_a_fill_on_the_day_the_bars_stepped_is_already_in_new_shares(yahoo):
    rows = [_trade("2026-03-02", "buy", 2, 499.0), _trade("2026-10-26", "buy", 10, 5.0)]
    [gap] = corporate.missing_splits(
        rows, splits=fetch.splits, close_on=fetch.close_on, range_on=fetch.range_on
    )
    assert gap.tx.date == "2026-10-26"
    assert gap.held_before == 2


def _sweep(db) -> int:
    return split_sweep.repair(
        db, splits=fetch.splits, close_on=fetch.close_on, range_on=fetch.range_on
    )


def test_the_statement_imported_after_the_sweep_adds_no_second_split(yahoo, tmp_path):
    """The broker's row is dated on Yahoo's day, the sweep's on the bars'."""
    db = tmp_path / "book.db"
    add_many([_trade("2026-03-02", "buy", 2, 499.0)], db)
    assert _sweep(db) == 1
    row = {
        "row": 9,
        "type": "STOCK SPLIT",
        "reason": "stock split",
        "date": "2026-10-28",
        "ticker": NAME,
        "quantity": 198.0,
    }
    result = ParseResult(transactions=[], skipped=[row])
    assert validate.resolve_splits(result, all_transactions(db)) == []


def test_a_book_holding_the_brokers_split_row_is_left_alone(yahoo, tmp_path):
    db = tmp_path / "book.db"
    split = Transaction(
        date="2026-10-28", ticker=NAME, action="split", quantity=100.0, currency="EUR"
    )
    add_many([_trade("2026-03-02", "buy", 2, 499.0), split], db)
    assert _sweep(db) == 0


def test_a_book_stamped_under_the_old_rule_is_scanned_again(yahoo, tmp_path, monkeypatch):
    db = tmp_path / "book.db"
    add_many([_trade("2026-03-02", "buy", 2, 499.0)], db)
    with monkeypatch.context() as old:
        old.setattr(split_sweep, "RULE", split_sweep.RULE - 1)
        old.setattr(corporate, "missing_splits", lambda *a, **k: [])
        assert _sweep(db) == 0
    assert _sweep(db) == 1
