"""Positions typed from memory, and the statement that takes their place."""

from __future__ import annotations

from stocks.portfolio import starter
from stocks.portfolio.fees import broker_of
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.platforms import stamp_broker


def tx(ticker, qty, action="buy", day="2024-01-02", note="revolut"):
    return Transaction(day, ticker, action, qty, 100.0, "USD", note=note)


def typed(ticker, qty):
    return stamp_broker([tx(ticker, qty, note=starter.TAG)], "manual")[0]


def test_a_typed_row_has_no_broker_of_its_own():
    row = typed("AAPL", 10)
    assert starter.typed(row)
    assert broker_of(row) == "manual"


def test_a_statement_that_covers_the_shares_replaces_the_typed_row():
    book = [typed("AAPL", 10), typed("MSFT", 5)]
    assert starter.superseded(book, [tx("AAPL", 6), tx("AAPL", 4)]) == [book[0]]


def test_a_statement_that_covers_less_replaces_nothing():
    assert starter.superseded([typed("AAPL", 10)], [tx("AAPL", 3)]) == []


def test_a_split_in_the_statement_counts():
    rows = [tx("AAPL", 1), tx("AAPL", 10, "split", "2024-05-01")]
    assert len(starter.superseded([typed("AAPL", 10)], rows)) == 1


def test_a_real_row_is_never_taken_out():
    assert starter.superseded([tx("AAPL", 10)], [tx("AAPL", 10)]) == []


def test_typing_a_second_time_replaces_nothing():
    assert starter.superseded([typed("AAPL", 10)], [typed("AAPL", 10)]) == []
