"""Fund switches (traspasos, art. 94 LIRPF): a marked sale of one fund and
the buy its money went into carry the lots across under Spain's tax replay
only; every other replay reads the sale and the buy they are."""

from __future__ import annotations

import pytest

from stocks.portfolio import edits, ledger, tax, traspasos
from stocks.portfolio.fees import broker_of
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.positions import build, open_lots
from stocks.portfolio.tax import buy_dates
from stocks.portfolio.tax.base import Acquisition

FUNDS = {"0PCOBAS.F", "0PMAGAL.F", "0PAZVAL.F"}


def flat(amount: float, currency: str, day: str) -> float:
    return amount


@pytest.fixture(autouse=True)
def funds(monkeypatch):
    monkeypatch.setattr(traspasos, "kind",
                        lambda t, fetch=False: t.upper() in FUNDS)


def row(day, action, ticker, qty, price, note="myinvestor", rid=None, ccy="EUR"):
    return Transaction(day, ticker, action, qty, price, ccy, 0.0, note, rid)


A, B, C = "0PCOBAS.F", "0PMAGAL.F", "0PAZVAL.F"

SWITCH = [
    row("2020-01-02", "buy", A, 100, 10, rid=1),
    row("2024-03-01", "sell", A, 100, 15, "myinvestor #traspaso:1", rid=2),
    row("2024-03-05", "buy", B, 50, 30, "myinvestor #traspaso:1", rid=3),
]


def unmarked(txs):
    return [Transaction(t.date, t.ticker, t.action, t.quantity, t.price, t.currency,
                        t.fee, t.note.replace("#traspaso:1", "").strip(), t.id)
            for t in txs]


def test_spain_carries_the_cost_and_date_and_books_no_gain():
    [pos], realized = build(SWITCH, flat, switches=True)
    assert realized == []
    assert pos.ticker == B
    assert (pos.quantity, pos.cost) == (pytest.approx(50), pytest.approx(1000))
    [lot] = open_lots(SWITCH, flat, switches=True)
    assert (lot.date, lot.quantity) == ("2020-01-02", pytest.approx(50))


def test_every_other_replay_reads_the_sale_and_the_buy():
    for txs in (SWITCH, unmarked(SWITCH)):
        [pos], [sale] = build(txs, flat)
        assert sale.gain == pytest.approx(500)
        assert pos.cost == pytest.approx(1500)
    assert build(SWITCH, flat) == build(unmarked(SWITCH), flat)


def test_only_spain_defers():
    assert [c for c in tax.codes() if tax.get(c).defers_fund_switches] == ["ES"]


def test_a_loss_waits_too():
    book = [row("2020-01-02", "buy", A, 100, 10, rid=1),
            row("2022-06-01", "sell", A, 100, 7, "#traspaso:x", rid=2),
            row("2022-06-03", "buy", B, 35, 20, "#traspaso:x", rid=3)]
    [pos], realized = build(book, flat, switches=True)
    assert realized == []
    assert pos.cost == pytest.approx(1000)


def test_a_partial_switch_moves_the_oldest_parcels():
    book = [row("2019-01-02", "buy", A, 60, 10, rid=1),
            row("2021-01-04", "buy", A, 40, 20, rid=2),
            row("2024-03-01", "sell", A, 80, 25, "#traspaso:1", rid=3),
            row("2024-03-04", "buy", B, 100, 20, "#traspaso:1", rid=4)]
    lots = open_lots(book, flat, switches=True)
    assert [(lot.ticker, lot.date, lot.quantity, lot.cost) for lot in lots] == [
        (B, "2019-01-02", pytest.approx(75), pytest.approx(600)),
        (A, "2021-01-04", pytest.approx(20), pytest.approx(400)),
        (B, "2021-01-04", pytest.approx(25), pytest.approx(400)),
    ]


def test_a_chain_keeps_the_first_purchase():
    book = [*SWITCH,
            row("2025-02-03", "sell", B, 50, 40, "#traspaso:2", rid=4),
            row("2025-02-06", "buy", C, 200, 10, "#traspaso:2", rid=5),
            row("2026-01-05", "sell", C, 200, 12, rid=6)]
    _, [sale] = build(book, flat, switches=True)
    assert (sale.ticker, sale.buy_date) == (C, "2020-01-02")
    assert sale.gain == pytest.approx(2400 - 1000)


def test_a_year_end_between_the_legs_realizes_nothing():
    book = [row("2020-01-02", "buy", A, 100, 10, rid=1),
            row("2024-12-30", "sell", A, 100, 15, "#traspaso:1", rid=2),
            row("2025-01-03", "buy", B, 50, 30, "#traspaso:1", rid=3)]
    _, realized = build(book, flat, switches=True)
    assert realized == []


def test_the_target_already_held_takes_them_in_date_order():
    book = [row("2018-05-02", "buy", B, 10, 20, rid=1),
            *SWITCH,
            row("2024-06-03", "buy", B, 10, 32, rid=9)]
    lots = open_lots(book, flat, switches=True)
    assert [lot.date for lot in lots] == ["2018-05-02", "2020-01-02", "2024-06-03"]
    _, [first, second] = build([*book, row("2025-01-02", "sell", B, 30, 35)], flat,
                               switches=True)
    assert (first.buy_date, first.cost) == ("2018-05-02", pytest.approx(200))
    assert (second.buy_date, second.cost) == ("2020-01-02", pytest.approx(400))


def test_a_buy_written_before_its_same_day_sale_still_lands():
    book = [row("2020-01-02", "buy", A, 100, 10, rid=1),
            row("2024-03-01", "buy", B, 50, 30, "#traspaso:1", rid=2),
            row("2024-03-01", "sell", A, 100, 15, "#traspaso:1", rid=3)]
    [pos], realized = build(book, flat, switches=True)
    assert realized == [] and pos.cost == pytest.approx(1000)


def test_one_sale_into_two_funds_splits_the_cost_by_the_money():
    book = [row("2020-01-02", "buy", A, 100, 10, rid=1),
            row("2024-03-01", "sell", A, 100, 15, "#traspaso:k", rid=2),
            row("2024-03-05", "buy", B, 25, 30, "#traspaso:k", rid=3),   # 750
            row("2024-03-05", "buy", C, 75, 10, "#traspaso:k", rid=4)]   # 750
    positions, realized = build(book, flat, switches=True)
    assert realized == []
    assert {p.ticker: round(p.cost, 6) for p in positions} == {B: 500, C: 500}


@pytest.mark.parametrize("book, why", [
    ([row("2020-01-02", "buy", A, 100, 10, rid=1),
      row("2024-03-01", "sell", A, 100, 15, "#traspaso:1", rid=2),
      row("2024-03-05", "buy", "VWCE.DE", 15, 100, "#traspaso:1", rid=3)], "not_fund"),
    ([row("2020-01-02", "buy", A, 100, 10, rid=1),
      row("2024-03-01", "sell", A, 100, 15, "#traspaso:1", rid=2),
      row("2024-03-05", "buy", B, 50, 30, rid=3)], "no_buy"),
    ([row("2020-01-02", "buy", A, 100, 10, rid=1),
      row("2024-03-01", "sell", A, 100, 15, "#traspaso:1", rid=2),
      row("2024-03-05", "buy", B, 40, 30, "#traspaso:1", rid=3)], "amount"),
    ([row("2020-01-02", "buy", A, 100, 10, rid=1),
      row("2024-03-01", "sell", A, 100, 15, "#traspaso:1", rid=2),
      row("2024-02-20", "buy", B, 50, 30, "#traspaso:1", rid=3)], "buy_first"),
])
def test_a_mark_that_makes_no_switch_realizes_as_written(book, why):
    _, bad = traspasos.pairs(book)
    assert bad == {"1": why}
    _, realized = build(book, flat, switches=True)
    assert [s.ticker for s in realized] == [A]
    assert realized[0].gain == pytest.approx(500)


def test_the_mark_is_never_the_broker():
    assert broker_of(SWITCH[1]) == "myinvestor"
    assert broker_of(row("2024-03-01", "sell", A, 1, 1, "#traspaso:1")) == "manual"


def test_eligible_reads_only_known_open_end_funds(monkeypatch):
    monkeypatch.undo()
    from stocks.data import funds, openfigi

    types = {"VWCE.DE": "ETF", "VFIAX": "MUTUALFUND"}
    monkeypatch.setattr(funds, "quote_type", lambda t, fetch=True: types.get(t))
    monkeypatch.setattr(openfigi, "known", lambda isin: None)
    monkeypatch.setattr(openfigi, "security", lambda isin: None)
    assert traspasos.eligible("0P0000XMWU.F")
    assert traspasos.eligible("VFIAX")
    assert not traspasos.eligible("VWCE.DE")
    assert not traspasos.eligible("ES0119199000")  # nothing known: not a fund
    assert traspasos.kind("ES0119199000") is None
    assert traspasos.kind("VWCE.DE") is False


UNKNOWN = "ES0119199000"


def test_a_written_mark_survives_a_forgotten_fund_type(monkeypatch):
    # The edit confirmed both were funds; a memo that expired since must not
    # turn the switch back into a taxed sale.
    known = {A: True, B: True}
    monkeypatch.setattr(traspasos, "kind", lambda t, fetch=False: known.get(t))
    book = [*SWITCH[:2], row("2024-03-05", "buy", UNKNOWN, 50, 30,
                             "myinvestor #traspaso:1", rid=3)]
    _, realized = build(book, flat, switches=True)
    assert realized == []


def test_marking_a_name_the_app_cannot_place_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(traspasos, "kind",
                        lambda t, fetch=False: True if t == A else None)
    db = tmp_path / "book.db"
    for tx in [*unmarked(SWITCH[:2]), row("2024-03-05", "buy", UNKNOWN, 50, 30)]:
        ledger.add(tx, db)
    plan = edits.plan(_mark([2, 3]), db)
    assert plan.problems == [
        "traspaso 1: the app cannot confirm both sides are investment funds "
        "bought at NAV"]


def _book(tmp_path):
    db = tmp_path / "book.db"
    for tx in unmarked(SWITCH):
        ledger.add(tx, db)
    return db


def _mark(ids, key="1"):
    return [{"op": "update", "id": i, "fields": {"note": f"myinvestor #traspaso:{key}"}}
            for i in ids]


def test_an_edit_writes_the_mark_and_undo_takes_it_back(tmp_path):
    db = _book(tmp_path)
    plan = edits.plan(_mark([2, 3]), db)
    assert plan.ok, plan.problems
    done = edits.commit(plan.ops, plan.token, source="chat", path=db)
    _, realized = build(ledger.all_transactions(db), flat, switches=True)
    assert realized == []
    edits.undo(done.id, path=db)
    _, realized = build(ledger.all_transactions(db), flat, switches=True)
    assert [s.ticker for s in realized] == [A]


def test_an_edit_that_marks_one_leg_is_refused_with_why(tmp_path):
    db = _book(tmp_path)
    plan = edits.plan(_mark([2]), db)
    assert plan.problems == ["traspaso 1: no buy carries its mark"]


def test_taking_a_mark_off_is_always_allowed(tmp_path):
    db = _book(tmp_path)
    plan = edits.plan(_mark([2, 3]), db)
    edits.commit(plan.ops, plan.token, source="chat", path=db)
    off = [{"op": "update", "id": 2, "fields": {"note": "myinvestor"}}]
    assert edits.plan(off, db).ok


def test_the_switch_buy_still_counts_as_a_repurchase():
    # Conservative, like free shares: a loss on other units of the fund the
    # money went into may wait, never be declared when it is not deductible.
    assert Acquisition("2024-03-05", 50) in buy_dates(SWITCH)[B]


def test_the_cached_replay_keys_on_the_switch(tmp_path):
    from stocks.loaders.keys import ledger_state

    db = _book(tmp_path)
    plan = edits.plan(_mark([2, 3]), db)
    edits.commit(plan.ops, plan.token, source="chat", path=db)
    mtime = db.stat().st_mtime
    assert ledger_state(str(db), mtime, "EUR", "fifo", True).realized == []
    assert len(ledger_state(str(db), mtime, "EUR", "fifo", False).realized) == 1


# ------------------------------------------------- marking one, by asking


def test_find_takes_the_buy_that_took_the_money_inside_the_window():
    book = [row("2024-03-01", "sell", A, 100, 15, rid=2),           # 1500 out
            row("2024-03-02", "buy", B, 10, 30, rid=3),             # 300: not it
            row("2024-03-06", "buy", B, 50, 30.2, rid=4),           # 1510: it
            row("2024-05-01", "buy", B, 50, 30, rid=5)]             # too late
    sale, [buy] = traspasos.find(book[:1], book[1:])
    assert (sale.id, buy.id) == (2, 4)
    assert traspasos.find(book[:1], book[1:], "2024-02-01") is None
    assert traspasos.find(book[:1], [book[3]]) is None


def test_find_skips_legs_already_marked():
    sales = [SWITCH[1], row("2025-01-10", "sell", A, 10, 20, rid=7)]
    buys = [SWITCH[2], row("2025-01-14", "buy", B, 5, 40, rid=8)]
    sale, [buy] = traspasos.find(sales, buys)
    assert (sale.id, buy.id) == (7, 8)


def test_a_new_mark_takes_the_first_free_number():
    later = [row("2025-01-10", "sell", A, 10, 20, rid=7),
             row("2025-01-14", "buy", B, 5, 40, rid=8)]
    ops = traspasos.mark_ops(later[0], [later[1]], [*SWITCH, *later])
    assert [op["fields"]["note"] for op in ops] == [
        "myinvestor #traspaso:2", "myinvestor #traspaso:2"]


def _en(key, **kw):
    from stocks.i18n import translate

    return translate(key, "en", **kw)


def _ask(db, **args):
    from stocks.chat import book as chat_book
    from stocks.chat.tools import Action

    return chat_book.draft(Action("mark_fund_switch", A, args), db=db,
                           translate=_en, resolve=lambda s: s)


def test_the_assistant_proposes_the_mark_and_it_defers_the_gain(tmp_path):
    db = _book(tmp_path)
    drafted = _ask(db, to=B)
    assert drafted.book, drafted.text
    assert "fund switch" in drafted.book["summary"]
    assert [op["fields"]["note"] for op in drafted.book["ops"]] == [
        "myinvestor #traspaso:1", "myinvestor #traspaso:1"]
    edits.commit(drafted.book["ops"], drafted.book["token"], source="chat", path=db)
    _, realized = build(ledger.all_transactions(db), flat, switches=True)
    assert realized == []


def test_the_assistant_takes_the_rows_by_number_too(tmp_path):
    db = _book(tmp_path)
    assert _ask(db, ids=[2, 3]).book


def test_the_assistant_says_when_there_is_no_such_pair(tmp_path):
    db = _book(tmp_path)
    assert not _ask(db, to=C).book
    assert "I don't see" in _ask(db, to=C).text
    assert "Which fund" in _ask(db).text


def test_the_assistant_refuses_a_switch_into_an_etf_with_why(tmp_path):
    db = tmp_path / "book.db"
    for tx in [*unmarked(SWITCH[:2]), row("2024-03-05", "buy", "VWCE.DE", 15, 100)]:
        ledger.add(tx, db)
    drafted = _ask(db, to="VWCE.DE")
    assert not drafted.book
    assert "not ETFs" in drafted.text
