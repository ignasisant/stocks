"""Dividends in the book's returns, whenever its shares were bought.

The value path used to mark shares bought at a printed price on closes
adjusted for every later dividend: each buy opened with a loss of the
dividends still to come. A flat stock paying 10 % a year read +10.7 % bought on
one day and -1.1 % bought on two.
"""

from __future__ import annotations

import pandas as pd
import pytest

from stocks.analysis.portfolio import (
    cash_flows,
    flow_matched_curves,
    flow_series,
    index_change,
    injected_vs_value,
    money_change,
    money_weighted_return,
    printed_factors,
    same_money,
    time_weighted_returns,
)
from stocks.analysis.return_attribution import attribution
from stocks.portfolio.ledger import Transaction

DAYS = pd.bdate_range("2025-01-02", "2026-01-02")
EX = [DAYS[i] for i in (60, 120, 170, 240)]
PAID = 2.5
# Yahoo's adjusted return on an ex-date is P/(P0 - D), the stock's own is
# (P + D)/P0: apart by the day's move times the yield, four times a year here.
TIE = 3e-3


def _same(amount, ccy, day):
    return amount


def _prices(level: pd.Series) -> tuple[pd.Series, pd.Series]:
    """(printed, adjusted) closes of a stock paying `PAID` on each of `EX`,
    adjusted the way Yahoo does it."""
    adjusted = level.copy()
    for day in EX:
        before = level[level.index < day].iloc[-1]
        adjusted[adjusted.index < day] *= 1 - PAID / before
    return level, adjusted


def _book(buys, printed, adjusted):
    txs = [
        Transaction(f"{DAYS[i]:%Y-%m-%d}", "X", "buy", q, float(printed.iloc[i]), "EUR")
        for i, q in buys
    ]
    factors = printed_factors({"X": printed}, {"X": adjusted})
    hist = injected_vs_value(txs, {"X": adjusted}, to_base=_same, factors=factors)
    hist = hist.loc[: DAYS[-1]]
    flows = cash_flows(flow_series(txs, to_base=_same), hist)
    return txs, hist, flows


ONCE, TWICE, SPREAD = [(0, 100)], [(0, 50), (1, 50)], [(0, 25), (70, 25), (130, 50)]
FLAT = _prices(pd.Series(100.0, index=DAYS))
MOVING = _prices(pd.Series([100 + 20 * ((i % 90) / 90) for i in range(len(DAYS))], DAYS))


@pytest.mark.parametrize("buys", [ONCE, TWICE, SPREAD])
@pytest.mark.parametrize("prices", [FLAT, MOVING], ids=["flat", "moving"])
def test_the_twr_is_the_stocks_own_total_return(buys, prices):
    printed, adjusted = prices
    _txs, hist, flows = _book(buys, printed, adjusted)
    twr = float((1 + time_weighted_returns(hist["value"], flows)).prod() - 1)
    own = float((printed / printed.shift(1)).iloc[1:].add(
        pd.Series(PAID, index=EX) / printed.shift(1), fill_value=0).prod() - 1)
    assert twr == pytest.approx(own, abs=1e-6)


def test_the_irr_does_not_depend_on_splitting_a_buy_over_two_days():
    rates = []
    for buys in (ONCE, TWICE):
        _txs, hist, flows = _book(buys, *FLAT)
        rates.append(money_weighted_return(hist["value"], flows))
    assert rates[0] == pytest.approx(0.104, abs=0.004)
    assert rates[1] == pytest.approx(rates[0], abs=0.002)


@pytest.mark.parametrize("buys", [ONCE, TWICE, SPREAD])
@pytest.mark.parametrize("prices", [FLAT, MOVING], ids=["flat", "moving"])
def test_a_book_of_one_stock_ties_with_that_stock_as_the_index(buys, prices):
    printed, adjusted = prices
    _txs, hist, _flows = _book(buys, printed, adjusted)
    shadow = same_money(hist, adjusted)
    assert shadow is not None
    assert float(shadow.iloc[-1]) == pytest.approx(hist["value"].iloc[-1], rel=TIE)
    days = (DAYS[-1] - DAYS[0]).days
    own, index = money_change(hist, days), index_change(hist, adjusted, days)
    assert own is not None and index is not None
    assert index[0] == pytest.approx(own[0], abs=TIE * hist["value"].iloc[-1])


def test_against_a_price_index_both_sides_are_prices():
    printed, adjusted = MOVING
    _txs, hist, _flows = _book(SPREAD, printed, adjusted)
    shadow = same_money(hist, printed, dividends=False)
    assert shadow is not None
    assert list(shadow) == pytest.approx(list(hist["value"]))


def test_the_index_curves_tie_too():
    printed, adjusted = MOVING
    txs, hist, _flows = _book(SPREAD, printed, adjusted)
    trades = flow_series(txs, to_base=_same)
    _inv, book, shadows = flow_matched_curves(
        hist["value"], trades, DAYS, {"x": adjusted.pct_change()}, hist["paid"]
    )
    assert float(shadows["x"].iloc[-1]) == pytest.approx(float(book.iloc[-1]), abs=TIE)


def test_the_value_is_what_the_shares_traded_at():
    _txs, hist, _flows = _book(TWICE, *FLAT)
    assert hist["value"].iloc[-1] == pytest.approx(10_000)
    assert hist["value"].loc[DAYS[1]] == pytest.approx(10_000), "not a loss on day one"
    assert hist["paid"].sum() == pytest.approx(1_000)


def test_what_moved_a_flat_payer_is_its_dividends():
    txs, hist, _flows = _book(TWICE, *FLAT)
    a = attribution(hist, txs, to_base=_same)
    assert a is not None
    assert (a.price, a.dividends, a.paid_out) == pytest.approx((0, 1000, -1000), abs=1e-6)
    assert a.result == pytest.approx(1000)
    assert a.residual == pytest.approx(0, abs=1e-6)


def test_shares_bought_on_the_ex_date_are_not_paid():
    at = DAYS.get_loc(EX[0])
    _txs, hist, _flows = _book([(at, 100)], *FLAT)
    assert hist["paid"].sum() == pytest.approx(750)


def test_a_rounding_digit_is_not_a_dividend():
    printed = pd.Series(100.0, index=DAYS)
    noisy = printed * (1 + pd.Series([1e-7 * (i % 2) for i in range(len(DAYS))], DAYS))
    assert printed_factors({"X": printed}, {"X": noisy}) == {}
