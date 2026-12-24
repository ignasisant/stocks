from dataclasses import replace

import pandas as pd
import pytest

from stocks.data import fetch
from stocks.portfolio import transfers
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.positions import build


def tx(ticker, qty=1.0, day="2026-01-05", note=""):
    return Transaction(
        date=day, ticker=ticker, action="buy", quantity=qty, price=100.0,
        currency="EUR", fee=0.0, note=note,
    )


def test_a_broker_code_and_its_symbol_are_one_position(monkeypatch):
    monkeypatch.setattr(fetch, "ticker_aliases", lambda *a, **k: {"HMI": "RMS.PA"})
    monkeypatch.setattr(fetch, "code_symbol", lambda key: None)
    monkeypatch.setattr(fetch, "cached_isin_symbol", lambda key: None)
    rows = transfers.relabel([tx("HMI"), tx("RMS.PA", 2.0)])
    assert {row.ticker for row in rows} == {"RMS.PA"}


def test_unrelated_symbols_stay_apart(monkeypatch):
    monkeypatch.setattr(fetch, "ticker_aliases", lambda *a, **k: {"HMI": "RMS.PA"})
    monkeypatch.setattr(fetch, "code_symbol", lambda key: None)
    monkeypatch.setattr(fetch, "cached_isin_symbol", lambda key: None)
    rows = transfers.relabel([tx("HMI"), tx("SAN.MC")])
    assert {row.ticker for row in rows} == {"HMI", "SAN.MC"}


def test_a_long_book_asks_for_each_name_once(monkeypatch):
    """Each lookup re-reads the alias files; per row it was ~40 % of a cold
    history build (PERF-06). One answer per name for the pass."""
    monkeypatch.setattr(fetch, "ticker_aliases", lambda *a, **k: {"HMI": "RMS.PA"})
    monkeypatch.setattr(fetch, "code_symbol", lambda key: None)
    monkeypatch.setattr(fetch, "cached_isin_symbol", lambda key: None)
    asked: list[str] = []
    real = fetch.resolve
    monkeypatch.setattr(fetch, "resolve", lambda t: asked.append(t) or real(t))
    book = [tx(name, day=f"2026-01-{d:02d}") for d in range(1, 29)
            for name in ("HMI", "RMS.PA", "SAN.MC")]
    rows = transfers.relabel(book)
    assert {row.ticker for row in rows} == {"RMS.PA", "SAN.MC"}
    assert sorted(set(asked)) == sorted(asked)


CAT = "US1491231015"


def _placed(monkeypatch, isins, codes=None):
    monkeypatch.setattr(fetch, "ticker_aliases", lambda *a, **k: {})
    monkeypatch.setattr(fetch, "code_symbol", (codes or {}).get)
    monkeypatch.setattr(fetch, "cached_isin_symbol", isins.get)


def _in(currency, row):
    return replace(row, currency=currency)


def _labels(rows):
    return [row.ticker for row in transfers.relabel(rows)]


def test_an_isin_and_its_symbol_are_one_position(monkeypatch):
    """Feedback 2026-12-17: Caterpillar at Revolut (CAT, dollars, no ISIN on
    the row) and at Trade Republic (the ISIN, euros) showed as two positions,
    each told to grow to 5 % of the book."""
    _placed(monkeypatch, {CAT: "CAT"})
    assert _labels([_in("USD", tx("CAT")), tx(CAT, 2.0)]) == ["CAT", "CAT"]
    # A third broker that writes both lands on the same one.
    rows = [_in("USD", tx("CAT")), tx(CAT), _in("USD", tx("CAT", note=f"ibkr {CAT}"))]
    assert _labels(rows) == ["CAT"] * 3


def test_an_isin_nothing_placed_joins_nothing(monkeypatch):
    _placed(monkeypatch, {})
    assert _labels([_in("USD", tx("CAT")), tx(CAT)]) == ["CAT", CAT]


def test_a_bare_code_traded_in_euros_is_not_the_us_listing(monkeypatch):
    """Revolut's euro "ALV" is Allianz; Autoliv's ISIN is placed on ALV."""
    autoliv = "US0528001094"
    _placed(monkeypatch, {autoliv: "ALV"})
    assert _labels([tx("ALV"), _in("USD", tx(autoliv))]) == ["ALV", autoliv]


def test_two_isins_on_one_symbol_stay_apart(monkeypatch):
    other = "US1491231999"
    _placed(monkeypatch, {CAT: "CAT", other: "CAT"})
    rows = [_in("USD", tx("CAT")), tx(CAT), tx(other)]
    assert _labels(rows) == ["CAT", CAT, other]


def test_a_borrowed_fund_line_joins_nothing(monkeypatch):
    fund = "LU0171293177"
    _placed(monkeypatch, {fund: "0P00000S3C.F"})
    assert _labels([tx("0P00000S3C.F"), tx(fund)]) == ["0P00000S3C.F", fund]


def test_one_position_paid_in_two_currencies_adds_up(monkeypatch):
    """10 at $100 and 10 at 110 € with the dollar at 0.90: 2,000 € for 20
    shares, 100 € each — never 1,000 + 1,100 of nothing in particular."""
    _placed(monkeypatch, {CAT: "CAT"})
    rows = [_in("USD", tx("CAT", 10.0)), replace(tx(CAT, 10.0), price=110.0)]
    for matching in ("fifo", "lifo", "average", "s104"):
        (held,), _ = build(
            rows, lambda amount, ccy, day: amount * (0.9 if ccy == "USD" else 1.0),
            base="EUR", matching=matching,
        )
        assert (held.ticker, held.quantity) == ("CAT", 20.0)
        assert held.cost == pytest.approx(2000.0)
        assert (held.currency, held.avg_cost_native) == ("EUR", pytest.approx(100.0))
        if matching in ("fifo", "lifo"):
            assert held.paid_in == {"USD": 1000.0, "EUR": 1100.0}


def test_a_sale_across_both_brokers_is_taxed_oldest_first(monkeypatch):
    """Spain's FIFO is per security, not per broker: selling 4 of 2 bought in
    dollars and 3 in euros uses up the dollar ones first, each at its own cost."""
    _placed(monkeypatch, {CAT: "CAT"})
    rows = [
        replace(tx("CAT", 2.0, "2026-01-05"), price=340.0, currency="USD"),
        replace(tx(CAT, 3.0, "2026-02-05"), price=290.0),
        replace(tx("CAT", 4.0, "2026-03-05"), action="sell", price=400.0,
                currency="USD"),
    ]
    (left,), sales = build(
        rows, lambda amount, ccy, day: amount * (0.9 if ccy == "USD" else 1.0),
        base="EUR", matching="fifo",
    )
    assert [(s.buy_date, s.quantity) for s in sales] == [
        ("2026-01-05", 2.0), ("2026-02-05", 2.0)]
    assert [s.cost for s in sales] == pytest.approx([612.0, 580.0])
    assert sum(s.gain for s in sales) == pytest.approx(1440.0 - 1192.0)
    assert (left.quantity, left.cost, left.currency) == (1.0, 290.0, "EUR")


def test_capital_returned_in_dollars_lowers_each_lot_in_its_own_money(monkeypatch):
    _placed(monkeypatch, {CAT: "CAT"})
    rows = [
        _in("USD", tx("CAT", 1.0)), tx(CAT, 1.0),
        replace(tx("CAT", 0.0, "2026-02-05"), action="capital", price=20.0,
                currency="USD"),
    ]
    (held,), _ = build(
        rows, lambda amount, ccy, day: amount * (0.9 if ccy == "USD" else 1.0),
        base="EUR", matching="fifo",
    )
    # 10 dollars off each share: 90 dollars left, and 100 - 9 euros.
    assert held.paid_in == pytest.approx({"USD": 90.0, "EUR": 91.0})


def test_a_us_share_partly_paid_in_euros_is_still_priced_in_dollars(monkeypatch):
    """Seen on 2026-12-24 before its profile was known: $590 a share read as
    590 euros, in the value, the weight and the gain."""
    from stocks.analysis import portfolio
    from stocks.data import fx, listing

    _placed(monkeypatch, {CAT: "CAT"})
    monkeypatch.setattr(listing, "listing_currencies", lambda names: {})
    monkeypatch.setattr(fx, "spot", lambda ccy, base: (0.9, "2026-12-24"))
    monkeypatch.setattr(portfolio, "load_closes",
                        lambda *a, **k: {"CAT": pd.Series([600.0])})
    rows = [_in("USD", tx("CAT", 1.0)), tx(CAT, 1.0, "2026-02-05")]
    sold = replace(tx("CAT", 1.0, "2026-03-05"), action="sell", currency="USD")
    rate = lambda amount, ccy, day: amount * (0.9 if ccy == "USD" else 1.0)  # noqa: E731
    for matching in ("fifo", "average", "s104"):
        # The dollar shares sold, what is left was paid in euros alone.
        for ledger, shares in ((rows, 2.0), ([*rows, sold], 1.0)):
            (held,), _ = build(ledger, rate, base="EUR", matching=matching)
            assert held.price_currency == "USD"
            assert portfolio.market_values([held], base="EUR") == {
                "CAT": pytest.approx(shares * 540.0)}
