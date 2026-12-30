"""Rounding dust (stocks.portfolio.dust): a sale that sold everything, read so.

A broker's rounded quantities leave a residue worth cents, or sell a hair more
than the book holds. Both read as selling what is held, for the same money,
under every matching rule, in the value path and in an import's oversell check;
a deliberate small position or a real leftover stays exactly as it was.
"""

from __future__ import annotations

import pytest

from stocks.analysis.portfolio.flows import shares_frame
from stocks.portfolio import dust, traspasos
from stocks.portfolio.ledger import MERGER_IN, MERGER_OUT, Transaction
from stocks.portfolio.positions import build, open_lots
from stocks.portfolio.statement import ParseResult
from stocks.portfolio.transfers import normalize
from stocks.portfolio.validate import validate

MODES = ("fifo", "lifo", "average", "s104")


def flat(amount: float, currency: str, day: str) -> float:
    return amount


def tx(day, action, qty, price=100.0, *, ticker="ACME", ccy="EUR", fee=0.0, id=None,
       note=""):
    return Transaction(day, ticker, action, qty, price, ccy, fee, note, id)


def held(rows, mode="fifo"):
    positions, _ = build(rows, flat, matching=mode)
    return {p.ticker: p.quantity for p in positions}


# The case that started it: bought 1.23456789, "sold it all" as 1.2345.
ROUNDED = [
    tx("2025-01-02", "buy", 1.23456789, 100, id=1),
    tx("2025-03-01", "sell", 1.2345, 120, id=2),
]


@pytest.mark.parametrize("mode", MODES)
def test_a_residue_worth_cents_is_a_full_sale(mode):
    assert held(ROUNDED, mode) == {}


@pytest.mark.parametrize("mode", MODES)
def test_the_residues_cost_goes_into_the_realized_gain(mode):
    _, realized = build(ROUNDED, flat, matching=mode)
    cost = 1.23456789 * 100
    assert sum(r.cost for r in realized) == pytest.approx(cost)
    assert sum(r.proceeds for r in realized) == pytest.approx(1.2345 * 120)


def test_the_money_received_never_changes():
    [_, sale] = normalize(ROUNDED)
    assert sale.quantity == pytest.approx(1.23456789)
    assert sale.quantity * sale.price == pytest.approx(1.2345 * 120)
    assert (sale.fee, sale.id, sale.date) == (0.0, 2, "2025-03-01")


def test_the_fee_stays_the_fee():
    rows = [ROUNDED[0], tx("2025-03-01", "sell", 1.2345, 120, fee=1.5, id=2)]
    [_, sale] = normalize(rows)
    assert sale.fee == 1.5
    _, [realized] = build(rows, flat)
    assert realized.proceeds == pytest.approx(1.2345 * 120 - 1.5)


def test_the_ledger_rows_are_never_rewritten():
    before = [tx("2025-01-02", "buy", 1.23456789, 100, id=1), ROUNDED[1]]
    normalize(before)
    assert before[1].quantity == 1.2345 and before[1].price == 120


def test_nothing_to_settle_hands_the_same_list_back():
    rows = [tx("2025-01-02", "buy", 10, id=1), tx("2025-02-01", "sell", 4, id=2)]
    assert dust.settle(rows) is rows
    assert normalize(rows) is rows


@pytest.mark.parametrize("mode", MODES)
def test_a_sale_a_hair_over_is_the_sale_of_what_is_held(mode):
    rows = [tx("2025-01-02", "buy", 1.2345, 100, id=1),
            tx("2025-03-01", "sell", 1.23456789, 120, id=2)]
    assert held(rows, mode) == {}  # no oversell raised
    _, [sale] = build(rows, flat, matching=mode)
    assert sale.quantity == pytest.approx(1.2345)
    assert sale.proceeds == pytest.approx(1.23456789 * 120)


def test_a_real_oversell_still_raises():
    rows = [tx("2025-01-02", "buy", 1, id=1), tx("2025-03-01", "sell", 1.5, id=2)]
    with pytest.raises(ValueError, match="exceeds held"):
        build(rows, flat)


def test_a_sale_over_a_position_that_is_not_there_still_raises():
    with pytest.raises(ValueError, match="exceeds held"):
        build([tx("2025-03-01", "sell", 0.00001, id=1)], flat)


@pytest.mark.parametrize("mode", MODES)
def test_a_rebuy_after_the_residue_starts_a_clean_position(mode):
    rows = [*ROUNDED, tx("2025-05-01", "buy", 2, 130, id=3),
            tx("2025-06-01", "sell", 2, 140, id=4)]
    assert held(rows, mode) == {}
    rows = [*ROUNDED, tx("2025-05-01", "buy", 2, 130, id=3)]
    assert held(rows, mode) == {"ACME": pytest.approx(2)}


def test_the_rebuy_does_not_carry_the_residues_cost():
    rows = [*ROUNDED, tx("2025-05-01", "buy", 2, 130, id=3)]
    [pos], _ = build(rows, flat)
    assert pos.cost == pytest.approx(260)


def test_five_percent_left_stays_open():
    rows = [tx("2025-01-02", "buy", 100, 0.1, id=1),
            tx("2025-03-01", "sell", 95, 0.1, id=2)]
    assert held(rows) == {"ACME": pytest.approx(5)}  # worth 0.50 but 5% of the shares


def test_a_real_leftover_stays_open_even_when_tiny_in_share():
    # 1% of the shares but 1,000 euros: real money.
    rows = [tx("2025-01-02", "buy", 100, 1000, id=1),
            tx("2025-03-01", "sell", 99, 1000, id=2)]
    assert held(rows) == {"ACME": pytest.approx(1)}


def test_a_tiny_whole_position_stays_open():
    # A first 0.50 EUR buy is the position, not rounding.
    rows = [tx("2025-01-02", "buy", 0.5, 1, id=1)]
    assert held(rows) == {"ACME": pytest.approx(0.5)}
    # ... and half of it sold is not "everything".
    rows.append(tx("2025-02-01", "sell", 0.25, 1, id=2))
    assert held(rows) == {"ACME": pytest.approx(0.25)}


def test_one_unit_of_value_is_the_edge():
    buy = tx("2025-01-02", "buy", 1000, 1, id=1)
    under = [buy, tx("2025-02-01", "sell", 999.2, 1, id=2)]  # 0.80 left, 0.08%
    over = [buy, tx("2025-02-01", "sell", 998.5, 1, id=2)]  # 1.50 left
    assert held(under) == {}
    assert held(over) == {"ACME": pytest.approx(1.5)}


@pytest.mark.parametrize("currency", ["GBX", "ZAC", "ILA"])
def test_minor_units_are_a_hundredth(currency):
    # Price 1,000 pence = 10 pounds. 0.05 shares left = 0.50 pounds: dust.
    # (read as 50 "units", a minor-unit-blind rule would keep it open.)
    rows = [tx("2025-01-02", "buy", 10.05, 1000, ccy=currency, id=1),
            tx("2025-02-01", "sell", 10, 1000, ccy=currency, id=2)]
    assert held(rows) == {}
    # 0.25 shares of 12.5: 2.50 pounds, 2% of the shares, real money.
    rows = [tx("2025-01-02", "buy", 12.5, 1000, ccy=currency, id=1),
            tx("2025-02-01", "sell", 12.25, 1000, ccy=currency, id=2)]
    assert held(rows) == {"ACME": pytest.approx(0.25)}


def test_crypto_with_many_decimals_and_a_small_unit_price():
    rows = [tx("2025-01-02", "buy", 0.12345678, 40000, ticker="BTC-EUR", id=1),
            tx("2025-02-01", "sell", 0.12345, 42000, ticker="BTC-EUR", id=2)]
    # 0.00000678 BTC = 0.28 EUR and 0.005% of the coin.
    assert held(rows) == {}
    # A coin priced in fractions of a cent: 1,000 coins of 0.0005 is the
    # whole position's worth less than a euro, but 10% left is no rounding.
    rows = [tx("2025-01-02", "buy", 1000, 0.0005, ticker="PEPE-EUR", id=1),
            tx("2025-02-01", "sell", 900, 0.0005, ticker="PEPE-EUR", id=2)]
    assert held(rows) == {"PEPE-EUR": pytest.approx(100)}


def test_a_split_between_counts_the_shares_the_split_made():
    rows = [tx("2025-01-02", "buy", 1.23456789, 400, id=1),
            tx("2025-02-01", "split", 4, 0, id=2),
            tx("2025-03-01", "sell", 4.9382, 110, id=3)]
    # 4.93827156 held after the split; 0.00007156 left is dust.
    assert held(rows) == {}
    rows = [tx("2025-01-02", "buy", 1.23456789, 400, id=1),
            tx("2025-03-01", "sell", 4.9382, 110, id=3),
            tx("2025-02-01", "split", 4, 0, id=2)]
    assert held(rows) == {}


def test_a_split_after_the_sale_leaves_the_residue_alone_until_it_is_closed():
    # The residue is judged at the sale, in the shares of that day.
    rows = [tx("2025-01-02", "buy", 100, 10, id=1),
            tx("2025-02-01", "sell", 99.999, 10, id=2),
            tx("2025-03-01", "split", 4, 0, id=3)]
    assert held(rows) == {}


def test_the_broker_selling_the_residue_on_its_own_is_not_a_second_oversell():
    rows = [tx("2025-01-02", "buy", 3.8255547, 65, id=1),
            tx("2025-06-23", "sell", 3.82, 72, id=2),
            tx("2025-09-03", "sell", 0.0055547, 74, id=3)]
    out = normalize(rows)
    assert out == rows  # both sales stand as printed: nothing to close
    assert held(rows) == {}
    _, realized = build(rows, flat)
    assert sum(r.quantity for r in realized) == pytest.approx(3.8255547)


def test_transfers_between_brokers_do_not_count_as_a_sale():
    rows = [tx("2025-01-02", "buy", 1.23456789, 100, id=1, note="degiro"),
            tx("2025-02-01", "transfer_out", 1.23456789, 100, id=2, note="degiro"),
            tx("2025-02-03", "transfer_in", 1.23456789, 100, id=3, note="ibkr"),
            tx("2025-03-01", "sell", 1.2345, 120, id=4, note="ibkr")]
    assert held(rows) == {}


def test_two_brokers_on_one_name_share_one_count():
    rows = [tx("2025-01-02", "buy", 1.5, 100, id=1, note="degiro"),
            tx("2025-01-03", "buy", 1.23456789, 100, id=2, note="ibkr"),
            tx("2025-03-01", "sell", 1.2345, 120, id=3, note="ibkr")]
    # 1.5 are still held at the other broker: the sale leaves a real 1.5.
    assert held(rows) == {"ACME": pytest.approx(1.5 + 1.23456789 - 1.2345)}


def test_a_merger_moves_the_count_to_the_target():
    rows = [tx("2026-01-02", "buy", 10.123456, 50, ticker="CTRA", id=1),
            tx("2026-05-07", MERGER_OUT, 0.7, 0, ticker="CTRA", id=2),
            tx("2026-05-07", MERGER_IN, 0.7, 0, ticker="DVN", id=3),
            tx("2026-06-01", "sell", 7.0864, 40, ticker="DVN", id=4)]
    # 10.123456 * 0.7 = 7.0864192 arrived; 0.0000192 left is dust.
    assert held(rows) == {}


def test_negative_and_odd_rows_are_left_alone():
    rows = [tx("2025-01-02", "buy", 1, 100, id=1),
            tx("2025-02-01", "sell", 0.99999, 0, id=2)]  # a free "sale": no price
    assert normalize(rows) is rows
    assert held(rows) == {"ACME": pytest.approx(0.00001)}


def test_the_rule_is_idempotent():
    once = normalize(ROUNDED)
    assert normalize(once) == once


def test_the_value_path_ends_at_zero():
    frame = shares_frame(ROUNDED, end="2025-04-01")
    assert frame["ACME"].iloc[-1] == 0.0
    assert frame["ACME"].iloc[0] == pytest.approx(1.23456789)


def test_the_value_path_of_the_hair_over_sale_ends_at_zero():
    rows = [tx("2025-01-02", "buy", 1.2345, 100, id=1),
            tx("2025-03-01", "sell", 1.23456789, 120, id=2)]
    assert shares_frame(rows, end="2025-04-01")["ACME"].iloc[-1] == 0.0


def test_open_lots_agree():
    assert open_lots(ROUNDED, flat) == []
    assert open_lots(ROUNDED, flat, matching="lifo") == []


# --------------------------------------------------------------- the import

KNOWN = {"ACME"}
TODAY = __import__("datetime").date(2026, 8, 2)


def _checked(prior, batch):
    return validate(ParseResult(transactions=list(batch), skipped=[]), prior,
                    known=KNOWN, today=TODAY)


def test_validate_accepts_the_hair_over_sale():
    prior = [tx("2025-01-02", "buy", 1.2345, 100, id=1)]
    v = _checked(prior, [tx("2025-03-01", "sell", 1.23456789, 120)])
    assert not v.rejected and len(v.importable) == 1


def test_validate_still_refuses_a_real_oversell():
    prior = [tx("2025-01-02", "buy", 1.2345, 100, id=1)]
    v = _checked(prior, [tx("2025-03-01", "sell", 1.5, 120)])
    assert len(v.rejected) == 1


def test_validate_accepts_a_rounded_batch_in_one_file():
    v = _checked([], [tx("2025-01-02", "buy", 1.2345, 100),
                      tx("2025-03-01", "sell", 1.23456789, 120)])
    assert not v.rejected


# ------------------------------------------------------------- fund switch

FUNDS = {"0PCOBAS.F", "0PMAGAL.F"}


def test_a_fund_switch_sale_keeps_its_money_and_its_pairing(monkeypatch):
    monkeypatch.setattr(traspasos, "kind",
                        lambda t, fetch=False: t.upper() in FUNDS)
    rows = [
        tx("2020-01-02", "buy", 100.0004, 10, ticker="0PCOBAS.F", id=1,
           note="myinvestor"),
        tx("2024-03-01", "sell", 100, 15.00006, ticker="0PCOBAS.F", id=2,
           note="myinvestor #traspaso:1"),
        tx("2024-03-05", "buy", 50, 30, ticker="0PMAGAL.F", id=3,
           note="myinvestor #traspaso:1"),
    ]
    positions, realized = build(rows, flat, switches=True)
    assert realized == []
    assert [p.ticker for p in positions] == ["0PMAGAL.F"]
    [_, sale, _] = normalize(rows)
    assert sale.quantity * sale.price == pytest.approx(100 * 15.00006)
