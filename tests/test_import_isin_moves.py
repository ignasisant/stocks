"""A broker's code is not one company: the shared map holds one line per code,
and the statement's ISIN or its fills say when that line is somebody else's."""

from __future__ import annotations

import pytest

from stocks.api.routes.import_statement import validation
from stocks.data import fetch, fx, openfigi, symbols
from stocks.portfolio import venue
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult, printed_names
from stocks.portfolio.validate import Checked, validate

SANTANDER = "ES0113900J37"
# Santander closes near 6 euros in Madrid, Sanofi near 100 in Paris.
CLOSES = {"SAN.MC": 6.2, "SAN.PA": 104.0}

_real_pick = venue.pick


def buy(ticker: str, price: float, **kw) -> Transaction:
    return Transaction(date="2025-02-27", ticker=ticker, action="buy",
                       quantity=10, price=price, currency="EUR", **kw)


@pytest.fixture
def mapped(monkeypatch):
    """Another account imported Sanofi first: SAN is SAN.PA for everyone."""
    monkeypatch.setattr(venue, "pick", _real_pick)
    monkeypatch.setattr(symbols, "code_symbol", {"SAN": "SAN.PA"}.get)
    monkeypatch.setattr(fetch, "resolve", lambda t: {"SAN": "SAN.PA"}.get(t, t))
    monkeypatch.setattr(fetch, "throttle_remaining", lambda: 0.0)
    monkeypatch.setattr(fetch, "close_on", lambda s, day: CLOSES.get(s))
    monkeypatch.setattr(symbols, "listings_for_code",
                        lambda code, currency, limit=6: ["SAN.PA", "SAN.MC"])
    monkeypatch.setattr(symbols, "symbol_for_isin", {SANTANDER: "SAN.MC"}.get)
    monkeypatch.setattr(openfigi, "candidates", lambda isin, venues: ["SAN.MC"])


def test_the_isin_overrules_the_shared_map(mapped):
    moved = validation._isin_moves([buy("SAN", 6.2)], {"SAN": SANTANDER})
    assert moved == {("SAN", "EUR"): "SAN.MC"}


def test_the_books_own_rows_move_only_when_their_fills_agree(mapped):
    moved = {("SAN", "EUR"): "SAN.MC"}
    assert validation._same_shares(moved, [buy("SAN", 6.1)]) == moved
    assert validation._same_shares(moved, [buy("SAN", 103.0)]) == {}
    assert validation._same_shares(moved, []) == {}


def test_without_an_isin_the_fills_overrule_the_map(mapped):
    assert validation._relabels([buy("SAN", 6.2)], []) == {("SAN", "EUR"): "SAN.MC"}


def test_a_map_the_fills_back_is_left_alone(mapped):
    assert validation._relabels([buy("SAN", 103.0)], []) == {}


def test_rates_are_asked_for_once_per_currency_not_once_per_day(monkeypatch):
    """137 rows on as many days spent the money budget and lost the totals."""
    asked = []
    monkeypatch.setattr(fx, "prefetch", lambda pairs, quote: asked.append(set(pairs)))
    monkeypatch.setattr(fx, "rate_on", lambda day, cur, base: 0.9)
    rows = [
        Checked(Transaction(date=f"2025-01-{d:02d}", ticker="KO", action="buy",
                            quantity=1, price=60.0, currency="USD"), [])
        for d in range(1, 29)
    ]
    validation._money(rows, {}, "EUR")
    assert len(asked) == 1 and len(asked[0]) == 28


def test_a_name_printed_in_the_note_is_the_rows_name():
    result = ParseResult(transactions=[
        buy("IE00B4L5Y983", 100, note="degiro iShares Core MSCI World"),
        buy("KO", 60, note="revolut"),
    ])
    assert printed_names(result) == {"IE00B4L5Y983": "iShares Core MSCI World"}


def test_a_name_that_was_never_bought_is_not_asked_for_splits():
    """Fifteen sales with no purchase cost fifteen downloads, 22 s in a row."""
    asked: list[str] = []

    def splits(ticker):
        asked.append(ticker)
        return []

    def trade(ticker, action, quantity, day):
        return Transaction(date=day, ticker=ticker, action=action,
                           quantity=quantity, price=10.0, currency="USD")

    result = ParseResult(transactions=[
        trade("KO", "sell", 5, "2025-05-29"),
        trade("PEP", "buy", 1, "2025-01-10"),
        trade("PEP", "sell", 5, "2025-05-29"),
    ])
    checked = validate(result, [], known={"KO", "PEP"}, splits=splits)
    assert len(checked.rejected) == 2
    assert asked == ["PEP"]
