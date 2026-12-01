"""Mergers end to end: CTRA shares exchanged for DVN at 0.70 (2026-05-07).

The exchange is no disposal: every lot moves to the target with its cost and
its acquisition date, scaled by the ratio, under every matching rule. The
counters that never see lots (value path, dividends, oversell checks) see the
shares that arrived. Half a pair moves nothing.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from stocks.portfolio import mergers
from stocks.portfolio.ledger import MERGER_IN, MERGER_OUT, Transaction
from stocks.portfolio.positions import build, open_lots
from stocks.portfolio.transfers import normalize

DAY = "2026-05-07"
RATIO = 0.70


def _id():
    n = 0
    while True:
        n += 1
        yield n


def tx(day, ticker, action, qty, price=0.0, fee=0.0, *, id, ccy="USD"):
    return Transaction(day, ticker, action, qty, price, ccy, fee, "", id)


def ident(amount, ccy, day):
    return amount


def book(*extra):
    """CTRA bought in two lots, then exchanged; nothing in DVN of its own."""
    rows = [
        tx("2024-09-11", "CTRA", "buy", 40, 25.0, id=1),
        tx("2025-01-15", "CTRA", "buy", 10, 30.0, 1.0, id=2),
        tx(DAY, "CTRA", MERGER_OUT, RATIO, id=3),
        tx(DAY, "DVN", MERGER_IN, RATIO, id=4),
    ]
    return rows + list(extra)


@pytest.mark.parametrize("matching", ["fifo", "lifo", "average", "s104"])
def test_the_target_holds_the_source_shares_at_their_cost(matching):
    positions, realized = build(book(), ident, base="USD", matching=matching)
    assert [p.ticker for p in positions] == ["DVN"]
    dvn = positions[0]
    assert dvn.quantity == pytest.approx(50 * RATIO)
    assert dvn.cost == pytest.approx(40 * 25.0 + 10 * 30.0 + 1.0)
    assert realized == []  # an exchange, not a sale


def test_each_lot_keeps_its_acquisition_date():
    lots = open_lots(book(), ident)
    assert [(lot.ticker, lot.date, round(lot.quantity, 9)) for lot in lots] == [
        ("DVN", "2024-09-11", 28.0),
        ("DVN", "2025-01-15", 7.0),
    ]


@pytest.mark.parametrize(
    "matching, cost, buy_date",
    [
        ("fifo", 1000.0, "2024-09-11"),  # the whole first lot
        ("lifo", 301 + 750.0, "2024-09-11"),  # the 2025 lot, then 21 of the first
        ("average", 1301 * 28 / 35, None),
        ("s104", 1301 * 28 / 35, None),
    ],
)
def test_a_later_sale_of_the_target_matches_the_carried_basis(matching, cost, buy_date):
    sell = tx("2026-06-01", "DVN", "sell", 28, 45.0, id=5)
    positions, realized = build(book(sell), ident, base="USD", matching=matching)
    assert sum(r.quantity for r in realized) == pytest.approx(28)
    assert sum(r.cost for r in realized) == pytest.approx(cost)
    assert sum(r.proceeds for r in realized) == pytest.approx(28 * 45.0)
    if buy_date:
        assert min(r.buy_date for r in realized) == buy_date
    assert positions[0].quantity == pytest.approx(7)


def test_s104_sale_within_thirty_days_takes_pool_cost_not_a_fresh_buy():
    """The carried pool is no acquisition: the 30-day rule must not reach it
    as if DVN had been bought on the merger day."""
    sell = tx("2026-05-20", "DVN", "sell", 7, 45.0, id=5)
    _, realized = build(book(sell), ident, base="USD", matching="s104")
    assert [r.matched for r in realized] == ["pool"]
    assert realized[0].cost == pytest.approx(1301 * 7 / 35)


def test_a_target_already_held_joins_the_carried_lots_in_date_order():
    own = tx("2025-06-01", "DVN", "buy", 5, 40.0, id=0)
    sell = tx("2026-06-01", "DVN", "sell", 36, 45.0, id=5)
    _, realized = build(book(own, sell), ident, base="USD", matching="fifo")
    assert [r.buy_date for r in realized] == ["2024-09-11", "2025-01-15", "2025-06-01"]
    assert [r.quantity for r in realized] == pytest.approx([28, 7, 1])


def test_a_dvn_sale_before_the_merger_never_takes_ctra_lots():
    own = tx("2025-06-01", "DVN", "buy", 5, 40.0, id=0)
    early = tx("2026-01-10", "DVN", "sell", 5, 42.0, id=6)
    _, realized = build(book(own, early), ident, base="USD", matching="fifo")
    assert [r.buy_date for r in realized] == ["2025-06-01"]


def test_a_merger_after_a_split_scales_the_split_shares():
    split = tx("2025-03-01", "CTRA", "split", 2.0, id=0)
    positions, _ = build(book(split), ident, base="USD")
    assert positions[0].quantity == pytest.approx(100 * RATIO)


@pytest.mark.parametrize("keep", [MERGER_OUT, MERGER_IN])
def test_half_a_pair_moves_nothing(keep):
    drop = {MERGER_OUT, MERGER_IN} - {keep}
    rows = [t for t in book() if t.action not in drop]
    positions, realized = build(rows, ident, base="USD")
    assert [(p.ticker, p.quantity) for p in positions] == [("CTRA", 50)]
    assert realized == []


def test_resolve_rewrites_the_arrival_once():
    once = mergers.resolve(book())
    twice = mergers.resolve(once)
    arrival = [t for t in twice if t.action == MERGER_IN]
    assert [(t.quantity, t.price) for t in arrival] == [(pytest.approx(35.0), RATIO)]
    assert twice == once


def test_normalize_hands_back_the_shares_that_arrived():
    rows = normalize(book())
    assert [t.quantity for t in rows if t.action == MERGER_IN] == [pytest.approx(35.0)]


def test_two_mergers_one_day_with_one_ratio_are_left_out():
    rows = book(
        tx(DAY, "XA", MERGER_OUT, RATIO, id=7),
        tx(DAY, "XB", MERGER_IN, RATIO, id=8),
    )
    assert mergers.pairs(rows) == []


def test_a_chain_of_mergers_carries_through():
    rows = book(
        tx("2026-09-01", "DVN", MERGER_OUT, 2.0, id=5),
        tx("2026-09-01", "NEWCO", MERGER_IN, 2.0, id=6),
    )
    for matching in ("fifo", "average", "s104"):
        positions, realized = build(rows, ident, base="USD", matching=matching)
        assert [(p.ticker, round(p.quantity, 9)) for p in positions] == [("NEWCO", 70.0)]
        assert positions[0].cost == pytest.approx(1301)
        assert realized == []


# ----------------------------------------------------------------- the sweep
def test_missing_needs_the_source_held_going_in():
    assert mergers.missing(book()[:2]) == [mergers.REGISTRY[0]]
    sold = [*book()[:2], tx("2025-04-01", "CTRA", "sell", 50, 28.84, id=9)]
    assert mergers.missing(sold) == []
    assert mergers.missing(book()) == []  # already booked


def test_a_merger_not_yet_closed_is_not_due():
    from datetime import date

    assert mergers.missing(book()[:2], today=date(2026, 5, 6)) == []


# ------------------------------------- what counts shares without any lots
def test_the_value_path_swaps_holdings_on_the_merger_day():
    from stocks.analysis.portfolio.flows import shares_frame

    frame = shares_frame(book(), end="2026-05-10")
    assert frame.loc["2026-05-06", "CTRA"] == pytest.approx(50)
    assert frame.loc["2026-05-07", "CTRA"] == 0
    assert frame.loc["2026-05-07", "DVN"] == pytest.approx(35)
    assert frame.loc["2026-05-06", "DVN"] == 0


def test_a_merger_puts_no_money_in():
    from stocks.analysis.portfolio.flows import injected_series

    plain = injected_series(book()[:2], ident, base="USD")
    merged = injected_series(book(), ident, base="USD")
    assert merged.iloc[-1] == pytest.approx(plain.iloc[-1])
    assert list(merged.index) == list(plain.index)


def test_dividends_follow_the_holding_across_the_merger():
    from stocks.portfolio.dividends import share_timeline, shares_before

    timeline = share_timeline(book())
    assert shares_before(timeline, "CTRA", "2026-05-01") == pytest.approx(50)
    assert shares_before(timeline, "CTRA", "2026-06-01") == 0
    assert shares_before(timeline, "DVN", "2026-05-01") == 0
    assert shares_before(timeline, "DVN", "2026-06-01") == pytest.approx(35)


def test_custody_moves_the_shares_where_they_sat():
    from stocks.portfolio.custody import by_position

    held = by_position(book(), ident, base="USD")
    assert list(held) == ["DVN"]
    (row,) = held["DVN"].values()
    assert row.quantity == pytest.approx(35)
    assert row.cost == pytest.approx(1301)


def test_importing_a_later_target_sale_is_no_oversell():
    from stocks.portfolio.statement import ParseResult
    from stocks.portfolio.validate import validate

    sale = Transaction("2026-06-01", "DVN", "sell", 30, 45.0, "USD", 0.0, "", None)
    checked = validate(ParseResult(transactions=[sale]), book(), known={"DVN", "CTRA"})
    assert not [c for c in checked.checked if c.errors], [
        i.message for c in checked.checked for i in c.errors
    ]


def test_an_edit_selling_the_target_after_the_merger_is_no_oversell(tmp_path):
    """The edit preview replays each security on its own; the target alone
    holds nothing, so it must be replayed with the source it came from."""
    from stocks.portfolio import edits
    from stocks.portfolio.ledger import add_many

    db = tmp_path / "book.db"
    add_many([replace(t, id=None) for t in book()], db)
    sale = {"date": "2026-06-01", "ticker": "DVN", "action": "sell", "quantity": 20.0,
            "price": 45.0, "currency": "USD", "fee": 0.0, "note": ""}
    planned = edits.plan([{"op": "add", "row": sale}], db)
    assert not planned.problems, planned.problems
    (dvn,) = [e for e in planned.effects if e.ticker == "DVN"]
    assert dvn.held_before == pytest.approx(35)
    assert dvn.held_after == pytest.approx(15)


@pytest.mark.parametrize(
    "after",
    [
        tx("2026-05-07", "CTRA", "sell", 50, 40.0, id=9),  # broker booked a sale
        tx("2026-05-08", "CTRA", "transfer_out", 50, id=9),
    ],
)
def test_a_book_that_booked_the_exchange_itself_gets_no_pair(after):
    assert mergers.missing([*book()[:2], after]) == []


def test_a_dividend_paid_after_the_merger_does_not_block_it():
    late = tx("2026-05-28", "CTRA", "dividend", 0, 11.0, id=9)
    assert mergers.missing([*book()[:2], late]) == [mergers.REGISTRY[0]]


# ------------------------------------------------- the sweep on a real ledger
def _ledger(tmp_path, rows):
    from stocks.portfolio.ledger import add_many

    db = tmp_path / "book.db"
    add_many([replace(t, id=None) for t in rows], db)
    return db


def test_the_sweep_writes_the_pair_once_and_never_after_an_undo(tmp_path):
    from datetime import date

    from stocks.portfolio import edits
    from stocks.portfolio.ledger import all_transactions

    db = _ledger(tmp_path, book()[:2])
    today = date(2026, 12, 1)
    assert mergers.sweep(db, today=today) == 1
    assert mergers.sweep(db, today=today) == 0
    positions, _ = build(all_transactions(db), ident, base="USD")
    assert [(p.ticker, round(p.quantity, 9)) for p in positions] == [("DVN", 35.0)]
    (change,) = edits.history(db)
    edits.undo(change.id, path=db)
    assert mergers.sweep(db, today=today) == 0
    assert not mergers.has_mergers(all_transactions(db))


def test_the_sweep_leaves_a_book_that_sold_out_before(tmp_path):
    sold = tx("2025-04-01", "CTRA", "sell", 50, 28.84, id=9)
    db = _ledger(tmp_path, [*book()[:2], sold])
    assert mergers.sweep(db) == 0


def test_the_chat_sale_form_sees_the_target_lots():
    """The trade form's estimate replays one security; the target's lots are
    the source's, so they have to ride along."""
    from types import SimpleNamespace

    from stocks.chat.book import _lots

    lots = _lots("DVN", "USD", book(), SimpleNamespace(resolve=None))
    assert lots == [[28.0, pytest.approx(1000 / 28)], [7.0, pytest.approx(301 / 7)]]
    assert _lots("CTRA", "USD", book(), SimpleNamespace(resolve=None)) == []


def test_linked_follows_a_chain_both_ways():
    rows = book(
        tx("2026-09-01", "DVN", MERGER_OUT, 2.0, id=5),
        tx("2026-09-01", "NEWCO", MERGER_IN, 2.0, id=6),
    )
    assert mergers.linked(rows, {"newco"}) == {"CTRA", "DVN", "NEWCO"}
    assert mergers.linked(rows, {"AAPL"}) == {"AAPL"}


def test_a_target_without_a_price_is_carried_at_its_sources_cost():
    """DVN with no closes yet: the value path carries it at what CTRA cost,
    not at zero, and no half-pair is reported for the per-name cost proxy."""
    from unittest import mock

    from stocks.analysis.portfolio import injected_vs_value
    from stocks.portfolio import consistency

    txs = [
        Transaction("2024-01-02", "CTRA", "buy", 100, 10.0, "EUR"),
        Transaction("2024-01-04", "CTRA", MERGER_OUT, 0.7, 0.0, "EUR"),
        Transaction("2024-01-04", "DVN", MERGER_IN, 0.7, 0.0, "EUR"),
        Transaction("2024-01-05", "DVN", "buy", 10, 20.0, "EUR"),
    ]
    with mock.patch.object(consistency, "report") as report:
        hist = injected_vs_value(txs, {}, {}, to_base=lambda a, c, d: a)
    assert not report.called
    value = hist["value"]
    assert value[:"2024-01-04"].tolist() == pytest.approx([1000.0] * 3)
    assert value.iloc[-1] == pytest.approx(1200.0)  # 1000 carried + 200 bought
    assert hist["injected"].iloc[-1] == pytest.approx(1200.0)


def test_mergers_that_go_back_and_forth_do_not_loop():
    from stocks.analysis.portfolio import injected_vs_value

    txs = [
        Transaction("2024-01-02", "AAA", "buy", 10, 10.0, "EUR"),
        Transaction("2024-01-04", "AAA", MERGER_OUT, 2.0, 0.0, "EUR"),
        Transaction("2024-01-04", "BBB", MERGER_IN, 2.0, 0.0, "EUR"),
        Transaction("2024-01-08", "BBB", MERGER_OUT, 0.5, 0.0, "EUR"),
        Transaction("2024-01-08", "AAA", MERGER_IN, 0.5, 0.0, "EUR"),
    ]
    hist = injected_vs_value(txs, {}, {}, to_base=lambda a, c, d: a)
    assert hist["value"].iloc[-1] > 0


def test_each_merger_row_says_the_shares_and_cost_it_carried():
    """A reader of raw rows (the ticker page) gets what crossed, not the ratio."""
    eur = {"USD": 0.5}
    moved = mergers.carried(
        book(), to_base=lambda a, c, d: a * eur.get(c, 1.0), base="EUR"
    )
    cost = 40 * 25.0 + 10 * 30.0 + 1.0
    assert moved[3] == mergers.Carried(50, pytest.approx(cost), pytest.approx(cost / 2))
    assert moved[4].shares == pytest.approx(50 * RATIO)
    assert moved[4].basis == pytest.approx(cost)
    assert set(moved) == {3, 4}


def test_a_book_without_mergers_carries_nothing():
    rows = [tx("2024-09-11", "CTRA", "buy", 40, 25.0, id=1)]
    assert mergers.carried(rows) == {}


def test_a_merger_whose_source_was_never_held_carries_nothing():
    rows = [
        tx(DAY, "CTRA", MERGER_OUT, RATIO, id=3),
        tx(DAY, "DVN", MERGER_IN, RATIO, id=4),
    ]
    assert mergers.carried(rows) == {}


def _engine_carry(rows, merger_day, target):
    """What the engine itself moved into `target` on `merger_day`."""

    def held(upto):
        positions, _ = build(upto, ident, base="USD", matching="average")
        hit = next((p for p in positions if p.ticker == target), None)
        return (hit.quantity, hit.cost_native) if hit else (0.0, 0.0)

    first = [t for t in rows if t.date < merger_day or (
        t.date == merger_day and mergers.order(t) < mergers.order(mergers._OUT_PROBE))]
    through = first + [
        t for t in rows if t.date == merger_day and t.action in (MERGER_OUT, MERGER_IN)
    ]
    (q0, c0), (q1, c1) = held(first), held(through)
    return q1 - q0, c1 - c0


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param([tx("2026-01-05", "DVN", "buy", 10, 40.0, id=10)], id="target-held"),
        pytest.param([tx(DAY, "CTRA", "split", 2, id=11)], id="same-day-split"),
        pytest.param([tx(DAY, "DVN", "sell", 5, 45.0, id=12)], id="same-day-sale"),
        pytest.param([tx("2025-03-01", "CTRA", "sell", 15, 28.0, id=13)], id="part-sold"),
    ],
)
def test_carried_matches_what_the_engine_moved(extra):
    rows = book(*extra)
    moved = mergers.carried(rows)
    shares, cost = _engine_carry(rows, DAY, "DVN")
    assert moved[4].shares == pytest.approx(shares)
    assert moved[4].basis == pytest.approx(cost)


def test_carried_follows_a_chain():
    """A -> B, then B -> C: the second exchange carries the first one's cost."""
    rows = [
        tx("2024-01-02", "AAA", "buy", 10, 50.0, id=1),
        tx("2025-06-02", "AAA", MERGER_OUT, 2.0, id=2),
        tx("2025-06-02", "BBB", MERGER_IN, 2.0, id=3),
        tx("2025-09-01", "BBB", "buy", 4, 30.0, id=4),
        tx(DAY, "BBB", MERGER_OUT, 0.5, id=5),
        tx(DAY, "CCC", MERGER_IN, 0.5, id=6),
    ]
    moved = mergers.carried(rows)
    assert moved[3] == mergers.Carried(20, pytest.approx(500), None)
    shares, cost = _engine_carry(rows, DAY, "CCC")
    assert moved[6].shares == pytest.approx(shares) == pytest.approx(12)
    assert moved[6].basis == pytest.approx(cost) == pytest.approx(620)


def test_a_row_in_another_currency_carries_no_figure():
    """The cost is the source's; under another currency's symbol it would lie."""
    rows = book()
    rows[-1] = tx(DAY, "DVN", MERGER_IN, RATIO, id=4, ccy="EUR")
    assert 4 not in mergers.carried(rows)
