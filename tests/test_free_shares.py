"""Free shares — scrip dividend taken in shares, bonus issue, acciones
liberadas — booked as a buy at price 0 of a name already held.

They spread the holding's cost over more shares and keep each share's date
(art. 37.1.a LIRPF, TCGA s.126-128), under every matching rule. A buy at 0 of
a name not held stays a parcel that cost nothing: rights sold in the market
are a gain of the whole proceeds.
"""

from __future__ import annotations

import pytest

from stocks.portfolio.custody import by_position
from stocks.portfolio.dividends import share_timeline
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.positions import build, open_lots
from stocks.portfolio.tax import buy_dates
from stocks.portfolio.tax.base import Acquisition


def flat(amount: float, currency: str, day: str) -> float:
    return amount


def buy(day, qty, price, ticker="IBE.MC", fee=0.0, note=""):
    return Transaction(day, ticker, "buy", qty, price, "EUR", fee, note)


def sell(day, qty, price, ticker="IBE.MC", note=""):
    return Transaction(day, ticker, "sell", qty, price, "EUR", 0.0, note)


BOOK = [
    buy("2020-03-01", 100, 10),
    buy("2022-03-01", 50, 12),
    buy("2023-07-01", 15, 0),  # 1 new share per 10 held
]


def test_fifo_spreads_the_cost_and_keeps_the_dates():
    lots = open_lots(BOOK, flat)
    assert [(lot.date, lot.quantity, lot.cost) for lot in lots] == [
        ("2020-03-01", pytest.approx(110), pytest.approx(1000)),
        ("2022-03-01", pytest.approx(55), pytest.approx(600)),
    ]


def test_a_later_sale_takes_the_old_shares_at_their_spread_cost():
    _, realized = build([*BOOK, sell("2024-05-01", 110, 11)], flat, matching="fifo")
    [sale] = realized
    assert sale.buy_date == "2020-03-01"
    assert sale.quantity == pytest.approx(110)
    assert sale.cost == pytest.approx(1000)
    assert sale.proceeds - sale.cost == pytest.approx(210)


def test_lifo_does_not_sell_the_free_shares_first_at_zero_cost():
    _, realized = build([*BOOK, sell("2024-05-01", 15, 11)], flat, matching="lifo")
    [sale] = realized
    assert sale.buy_date == "2022-03-01"
    assert sale.cost == pytest.approx(15 * 600 / 55)


@pytest.mark.parametrize("matching", ["fifo", "lifo", "average", "s104"])
def test_every_rule_holds_the_same_shares_on_the_same_cost(matching):
    [pos], _ = build(BOOK, flat, matching=matching)
    assert pos.quantity == pytest.approx(165)
    assert pos.cost == pytest.approx(1600)


def test_s104_never_matches_a_sale_to_free_shares_in_the_next_30_days():
    book = [
        buy("2020-03-01", 100, 10),
        sell("2023-06-20", 10, 12),
        buy("2023-07-01", 9, 0),  # bonus on the 90 left, eleven days later
    ]
    [pos], [sale] = build(book, flat, matching="s104")
    assert sale.matched != "30day"
    assert sale.cost == pytest.approx(100)  # pool average, not zero
    assert pos.quantity == pytest.approx(99)
    assert pos.cost == pytest.approx(900)


def test_a_fee_charged_on_free_shares_joins_the_cost():
    book = [buy("2020-03-01", 100, 10), buy("2023-07-01", 10, 0, fee=2)]
    for matching in ("fifo", "average", "s104"):
        [pos], _ = build(book, flat, matching=matching)
        assert pos.cost == pytest.approx(1002), matching
    [lot] = open_lots(book, flat)
    assert lot.cost_native == pytest.approx(1002)


def test_rights_sold_in_the_market_are_a_gain_of_the_proceeds():
    book = [
        buy("2020-03-01", 100, 10),
        buy("2023-07-01", 100, 0, ticker="IBE-D.MC"),  # rights, never held before
        sell("2023-07-10", 100, 0.45, ticker="IBE-D.MC"),
    ]
    _, [sale] = build(book, flat, matching="fifo")
    assert sale.ticker == "IBE-D.MC"
    assert sale.buy_date == "2023-07-01"
    assert sale.cost == 0
    assert sale.proceeds == pytest.approx(45)


def test_a_zero_price_buy_of_a_name_not_held_stays_its_own_lot():
    book = [buy("2023-07-01", 5, 0), buy("2024-01-01", 5, 20)]
    lots = open_lots(book, flat)
    assert [(lot.date, lot.quantity, lot.cost) for lot in lots] == [
        ("2023-07-01", 5, 0), ("2024-01-01", 5, 100)]


def test_custody_lands_them_at_the_broker_holding_the_shares():
    book = [
        buy("2020-03-01", 100, 10, note="degiro"),
        buy("2021-03-01", 100, 20, note="ibkr"),
        buy("2023-07-01", 10, 0, note="degiro"),
        sell("2024-01-01", 55, 15, note="degiro"),
    ]
    held = by_position(book, flat)["IBE.MC"]
    assert held["degiro"].quantity == pytest.approx(55)
    assert held["degiro"].cost == pytest.approx(500)  # half of 110 on 1000
    assert held["ibkr"].quantity == pytest.approx(100)
    assert held["ibkr"].cost == pytest.approx(2000)


def test_free_shares_still_count_as_a_repurchase_for_the_loss_rules():
    # Conservative: no ruling says scrip is outside art. 33.5.f, and counting
    # it can only defer a loss, never declare one that is not deductible.
    book = [buy("2020-03-01", 100, 10), sell("2023-06-20", 50, 8),
            buy("2023-07-01", 5, 0)]
    assert Acquisition("2023-07-01", 5) in buy_dates(book)["IBE.MC"]


def test_they_are_held_from_their_day_on():
    timeline = share_timeline(BOOK)["IBE.MC"]
    assert timeline[-1] == ("2023-07-01", pytest.approx(165))


def test_s104_split_does_not_scale_shares_bought_after_it():
    book = [
        buy("2024-01-01", 10, 10),
        Transaction("2024-06-01", "IBE.MC", "split", 2, 0, "EUR"),
        buy("2024-07-01", 10, 6),
    ]
    [pos], _ = build(book, flat, matching="s104")
    assert pos.quantity == pytest.approx(30)
    assert pos.cost == pytest.approx(160)


def test_an_arrival_with_no_reported_basis_is_no_free_share():
    book = [
        buy("2020-03-01", 100, 10, note="degiro"),
        Transaction("2023-06-01", "IBE.MC", "transfer_in", 20, 0, "EUR", 0, "ibkr"),
        sell("2023-05-20", 50, 8, note="degiro"),
    ]
    lots = open_lots(book, flat)
    assert [(lot.date, lot.quantity) for lot in lots] == [
        ("2020-03-01", 50), ("2023-06-01", 20)]
    assert Acquisition("2023-06-01", 20) in buy_dates(book)["IBE.MC"]
