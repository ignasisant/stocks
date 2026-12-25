"""One misread number in a statement, held to that day's close.

The verdict is pure: closes and splits are handed in. A question asked of a
correct row costs trust in every other one, so most of what is tested here is
silence."""

from __future__ import annotations

import pandas as pd
import pytest

from stocks.api.routes.import_statement import price_doubts
from stocks.api.routes.import_statement.price_doubts import PriceDoubt, verdicts
from stocks.data import fetch, fx
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.validate import Checked

_real_find = price_doubts.find

GOOD = [("2024-01-10", 383.0), ("2024-02-12", 415.0)]
CLOSES = {"2024-01-10": 382.8, "2024-02-12": 415.3, "2024-03-11": 404.5}


def asked(fills, closes=CLOSES, splits=()):
    return verdicts(fills, lambda day, price: closes.get(day), lambda: list(splits))


def test_a_misread_comma_among_good_fills_is_asked_about():
    said = asked([*GOOD, ("2024-03-11", 4045.0)])
    assert said == [None, None, PriceDoubt(close=404.5, fixed=404.5)]


def test_a_single_fill_ten_times_its_close_is_asked_about():
    assert asked([("2024-01-10", 3833.0)]) == [PriceDoubt(close=382.8, fixed=383.3)]


def test_a_gap_that_is_no_comma_needs_the_other_fills_to_agree():
    odd = ("2024-03-11", 90.0)
    assert asked([odd]) == [None]
    assert asked([*GOOD, odd])[2] == PriceDoubt(close=404.5, fixed=None)


@pytest.mark.parametrize("price", [300.0, 383.0, 520.0, 1000.0])
def test_an_ugly_session_is_not_a_misread(price):
    assert asked([("2024-01-10", price)]) == [None]


def test_a_later_split_explains_its_own_gap():
    raw = [("2024-01-10", 3828.0)]
    assert asked(raw, splits=[("2024-06-10", 10.0)]) == [None]
    assert asked(raw, splits=[("2023-06-10", 10.0)]) != [None]


def test_a_name_off_on_every_day_is_not_one_bad_number():
    assert asked([("2024-01-10", 3828.0), ("2024-02-12", 4153.0)]) == [None, None]


def test_a_day_nobody_priced_is_not_doubted():
    assert asked([("2020-01-10", 3828.0)]) == [None]


# ------------------------------------------------------------ over a statement


def row(price, day="2024-01-10", ticker="MSFT", currency="USD", action="buy"):
    return Checked(tx=Transaction(day, ticker, action, 3, price, currency, 0.0))


@pytest.fixture
def market(monkeypatch):
    asks: list[list[str]] = []

    def fetch_many(tickers, **_):
        asks.append(tickers)
        index = pd.to_datetime(list(CLOSES))
        return {t: pd.DataFrame({"Close": list(CLOSES.values())}, index=index)
                for t in tickers if t != "NOPE"}

    monkeypatch.setattr(price_doubts, "find", _real_find)
    monkeypatch.setattr(fetch, "fetch_many", fetch_many)
    monkeypatch.setattr(fetch, "splits", lambda ticker: [])
    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 0)
    monkeypatch.setattr(fx, "rate_on", lambda day, base, quote: 0.9)
    return asks


def test_the_row_carries_the_question_and_the_likely_price(market):
    rows = [row(3833.0), row(404.0, "2024-03-11"), row(5.0, ticker="NOPE")]
    assert price_doubts.flag(rows, []) == 1
    (issue,) = rows[0].issues
    assert (issue.severity, issue.field, issue.key) == (
        "warning", "price", "validate.price_doubt")
    assert issue.params == {
        "ticker": "MSFT", "date": "2024-01-10", "price": "3833.00",
        "close": "382.80", "currency": "USD", "fixed": 383.3,
    }
    assert "383" in issue.message or "382" in issue.message
    assert not rows[1].issues and not rows[2].issues
    assert len(market) == 1  # one request for the whole statement


def test_a_weekend_trade_reads_the_session_before(market):
    rows = [row(3833.0, "2024-01-13")]
    assert price_doubts.flag(rows, []) == 1


def test_a_dollar_line_is_read_in_the_rows_currency(market):
    fine, wrong = row(345.0, currency="EUR"), row(3450.0, currency="EUR")
    assert price_doubts.flag([fine], []) == 0
    assert price_doubts.flag([wrong], []) == 1


def test_a_name_already_in_doubt_is_asked_about_once(market):
    assert price_doubts.flag([row(3833.0)], ["MSFT"]) == 0


def test_nothing_is_asked_into_a_throttled_yahoo(market, monkeypatch):
    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 60)
    assert price_doubts.flag([row(3833.0)], []) == 0
    assert market == []


def test_a_failed_check_never_costs_the_preview(market, monkeypatch):
    def boom(*_, **__):
        raise RuntimeError("yahoo")

    monkeypatch.setattr(fetch, "fetch_many", boom)
    rows = [row(3833.0)]
    assert price_doubts.flag(rows, []) == 0
    assert not rows[0].issues


def test_a_market_that_could_not_be_asked_is_said_not_passed(market, monkeypatch):
    """A throttled or timed-out check is not a clean bill: the page tells the
    reader the prices were not held to the market."""
    assert price_doubts.review([row(3833.0)], []) == price_doubts.Reviewed(1, False)
    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 60)
    assert price_doubts.review([row(3833.0)], []) == price_doubts.Reviewed(0, True)
    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 0)
    monkeypatch.setattr(fetch, "fetch_many", lambda *_, **__: {})
    assert price_doubts.review([row(3833.0)], []) == price_doubts.Reviewed(0, True)


def test_a_statement_with_no_prices_has_nothing_unasked(market):
    assert price_doubts.review([], []) == price_doubts.Reviewed(0, False)
