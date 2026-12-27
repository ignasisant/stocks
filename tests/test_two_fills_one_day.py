"""Two buys of one size on one day, at two prices, are two trades.

An IBKR PDF listed 2 TSLA at 390.83 and 2 at 390.705 on one day. The second was
taken for the first read twice, and the book ended two shares short.
"""

import json

import pytest

from stocks.portfolio import autodetect, llm_map
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult
from stocks.portfolio.validate import validate
from tests.test_llm_map import _batches, _StubProvider

PAGE = """Trades
Symbol | Date/Time | Quantity | T. Price | C. Price | Proceeds | Comm/Fee
TSLA | 2026-05-04,
10:12:13 | 2 | 390.8300 | 392.5100 | -781.66 | -0.35
TSLA | 2026-05-04,
10:14:40 | 2 | 390.7050 | 392.5100 | -781.41 | -0.35
"""


def _record(price, day="2026-05-04"):
    return {"date": day, "ticker": "TSLA", "action": "buy", "quantity": 2,
            "price": price, "currency": "USD", "fee": 0.35}


def _read(monkeypatch, *prices, page=PAGE):
    _batches(monkeypatch, [page])
    reply = json.dumps({"kind": "trades", "transactions": [_record(p) for p in prices]})
    return llm_map.extract("s.pdf", b"%PDF", _StubProvider(reply), "k").result


def _booked(price):
    return Transaction("2026-05-04", "TSLA", "buy", 2, price, "USD", 0.35, "ibkr")


def _fresh(result, prior=()):
    return [t.price for t in validate(result, list(prior), known={"TSLA"}).fresh]


def test_a_pdf_that_prints_two_fills_keeps_both(monkeypatch):
    other = Transaction("2022-10-31", "TSLA", "buy", 2.67, 225, "USD", 0, "revolut")
    assert _fresh(_read(monkeypatch, 390.83, 390.705), [other]) == [390.83, 390.705]


def test_one_line_read_at_two_of_its_prices_is_one_trade(monkeypatch):
    assert _fresh(_read(monkeypatch, 390.83, 392.51)) == [390.83]


def test_a_price_the_page_never_prints_proves_nothing(monkeypatch):
    assert _fresh(_read(monkeypatch, 390.83, 391.2)) == [390.83]


def test_the_same_trade_in_two_tables_is_still_one(monkeypatch):
    page = PAGE + "TSLA | 2026-05-04 | 2 | 390.8300\n"
    assert _fresh(_read(monkeypatch, 390.83, 390.83, page=page)) == [390.83]


@pytest.mark.parametrize("day", ["04/05/2026", "4 May 2026", "04.05.26", "2026-05-04"])
def test_the_day_is_found_however_it_is_written(monkeypatch, day):
    page = f"TSLA {day} 2 390,83\nTSLA {day} 2 390,705\n"
    assert _fresh(_read(monkeypatch, 390.83, 390.705, page=page)) == [390.83, 390.705]


@pytest.mark.parametrize("booked", [
    (390.83, 390.705), (390.83, 390.70), (391.0, 392.0)])
def test_importing_it_again_adds_nothing(monkeypatch, booked):
    """Also when a fill was booked at another price, by hand or by a misread."""
    assert _fresh(_read(monkeypatch, 390.83, 390.705), map(_booked, booked)) == []


def test_importing_it_again_brings_back_the_fill_that_was_lost(monkeypatch):
    assert _fresh(_read(monkeypatch, 390.83, 390.705), [_booked(390.83)]) == [390.705]


def test_a_broker_csv_keeps_both():
    text = ("date,ticker,action,quantity,price,currency,fee,note\n"
            "2026-05-04,TSLA,buy,2,390.83,USD,0.35,\n"
            "2026-05-04,TSLA,buy,2,390.705,USD,0.35,\n")
    result = autodetect.detect("ledger.csv", text.encode()).result
    assert _fresh(result) == [390.83, 390.705]


def test_rows_that_say_nothing_of_their_line_are_still_held():
    result = ParseResult(transactions=[_booked(390.83), _booked(390.705)])
    assert _fresh(result) == [390.83]
