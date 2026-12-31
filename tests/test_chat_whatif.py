"""A sale that has not happened, run through the tax engine.

The figures are the Tax tab's own — the ledger replayed under the account's
jurisdiction, with and without one more sale today — so what is tested here
is that the scenario is that difference and nothing invented: the gain of the
lots the rule says go first, and this year's estimate moving by the tax on it.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from stocks.chat import a2ui, whatif
from stocks.portfolio import positions, transfers
from stocks.portfolio.ledger import Transaction, add_many

TODAY = date(2026, 9, 29)
PRICE = (150.0, "EUR")


@pytest.fixture
def book(tmp_path):
    db = tmp_path / "portfolio.db"
    prefs = tmp_path / "prefs.json"
    prefs.write_text(json.dumps({"tax_residence": "ES"}))
    add_many([
        Transaction("2025-01-02", "AAPL", "buy", 10, 100.0, "EUR"),
        Transaction("2025-06-02", "AAPL", "buy", 10, 120.0, "EUR"),
    ], db)
    return db, prefs


def _sale(book, **kw):
    db, prefs = book
    return whatif.simulate(db=db, prefs_path=prefs, ticker="aapl", price=PRICE,
                           today=TODAY, **kw)


def test_selling_everything_is_the_whole_holding_at_today_s_price(book):
    sale = _sale(book)
    assert (sale.ticker, sale.held, sale.shares) == ("AAPL", 20.0, 20.0)
    assert sale.proceeds == pytest.approx(3000.0)
    assert sale.gain == pytest.approx(3000.0 - 2200.0)
    assert sale.tax_before == 0
    # Spain's savings base: 19% on the first 6,000.
    assert sale.extra_tax == pytest.approx(800.0 * 0.19)
    assert (sale.currency, sale.jurisdiction, sale.year) == ("EUR", "ES", "2026")


def test_part_of_a_holding_sells_the_lots_the_rule_says_go_first(book):
    """Spain is FIFO: ten shares sold are the ten bought at 100."""
    sale = _sale(book, shares=10)
    assert sale.gain == pytest.approx(500.0)
    assert sale.extra_tax == pytest.approx(95.0)


def test_a_buy_booked_today_is_held_when_today_s_sale_replays(book):
    """Prod 2026-11-16: a trade added the same day, then the harvest card.
    The simulated sale carried no ledger id, sorted first among today's rows
    and met only the shares held before the buy: ValueError, a 500."""
    db, prefs = book
    add_many([Transaction(TODAY.isoformat(), "AAPL", "buy", 5, 140.0, "EUR")], db)
    sale = _sale(book)
    assert (sale.held, sale.shares) == (25.0, 25.0)
    assert sale.gain == pytest.approx(25 * 150.0 - 2200.0 - 700.0)


@pytest.fixture
def two_brokers(tmp_path, monkeypatch):
    """One share under two names: a symbol in dollars at one broker, the bare
    ISIN in euros at the other. The replay joins them into one position."""
    monkeypatch.setattr(
        transfers, "_yahoo", lambda t: {"US67066G1040": "NVDA"}.get(t, t.upper()))
    monkeypatch.setattr(positions, "prefetch", lambda *a, **kw: None)
    monkeypatch.setattr(
        positions, "converter", lambda base="EUR": lambda amount, ccy, day: amount)
    db = tmp_path / "portfolio.db"
    prefs = tmp_path / "prefs.json"
    prefs.write_text(json.dumps({"tax_residence": "ES"}))
    add_many([
        Transaction("2025-01-02", "US67066G1040", "buy", 6, 200.0, "EUR"),
        Transaction("2025-02-03", "NVDA", "buy", 2, 300.0, "USD"),
        Transaction("2026-09-22", "US67066G1040", "buy", 1, 160.0, "EUR"),
    ], db)
    return whatif.replay(db=db, prefs_path=prefs, today=TODAY)


@pytest.mark.parametrize("currency", ["EUR", "USD"])
def test_a_sale_in_another_currency_keeps_the_two_brokers_shares_joined(
    two_brokers, currency
):
    """Prod 2026-12-25: the harvest sells in the book's euros, and a euro row
    under a bare US symbol read as another company's own code, which split
    the position back in two: "sell of 8.69 exceeds held 2.35", a 500."""
    sale = two_brokers.scenario("NVDA", 9, 150.0, currency)
    assert (sale.held, sale.shares) == (9.0, 9.0)
    assert sale.gain == pytest.approx(9 * 150.0 - (6 * 200 + 2 * 300 + 160))


def test_part_of_a_joined_holding_sells_the_oldest_lot_of_either_broker(two_brokers):
    """No error gave this one away: two shares fit in the dollar lot alone,
    so the split position sold those (-300) and not the older ones."""
    sale = two_brokers.scenario("NVDA", 2, 150.0, "EUR")
    assert sale.gain == pytest.approx(-100.0)
    # The share bought last week under the ISIN defers the loss of one of them.
    assert sale.blocked == pytest.approx(50.0)


def test_a_count_is_asked_with_the_holding_s_size(book):
    sale = _sale(book, shares=lambda held: whatif.shares_asked("vendo la mitad", held))
    assert sale.shares == 10.0


def test_nothing_held_is_nothing_to_simulate(book):
    db, prefs = book
    assert whatif.simulate(db=db, prefs_path=prefs, ticker="MSFT", price=PRICE) is None


def test_more_than_is_held_sells_what_is_held(book):
    assert _sale(book, shares=500).shares == 20.0


@pytest.mark.parametrize(("said", "wants"), [
    ("¿Cuánto pagaría si vendo mis AAPL?", True),
    ("y si vendiera la mitad", True),
    ("what if I sell half my NVDA", True),
    ("should I trim Apple?", True),
    ("¿cómo va AAPL hoy?", False),
    ("the vendor reported earnings", False),
])
def test_only_a_sale_being_contemplated_opens_one(said, wants):
    assert whatif.wants(said) is wants


@pytest.mark.parametrize(("said", "shares"), [
    ("vendo 5 acciones", 5.0),
    ("sell 2.5 shares", 2.5),
    ("vendo la mitad", 10.0),
    ("vendo 400 acciones", 20.0),
    ("vendo todo", 20.0),
])
def test_how_many_is_read_off_the_message(said, shares):
    assert whatif.shares_asked(said, 20.0) == shares


def test_the_surface_is_a_slider_over_the_holding_with_three_figures(book):
    messages = whatif.surface(_sale(book, shares=10), lambda key, **kw: key)
    a2ui.check(messages)
    parts = {c["id"]: c for c in messages[1]["updateComponents"]["components"]}
    slider = parts["shares"]
    assert (slider["min"], slider["max"], slider["step"]) == (0, 20.0, 1)
    assert slider["action"]["event"]["name"] == whatif.ACTION
    assert slider["action"]["event"]["context"]["shares"] == {"path": "/shares"}
    assert parts["ticker"] == {"id": "ticker", "component": "Ticker", "symbol": "AAPL"}
    data = messages[-1]["updateDataModel"]["value"]
    assert data["shares"] == 10.0
    assert data["view"]["gain"] == "+€500" and data["view"]["tax"] == "+€95"


def test_the_prompt_line_carries_the_engine_s_figures(book):
    line = _sale(book, shares=10).line()
    assert "tax engine" in line
    assert "+500.00 EUR" in line and "+95.00 EUR" in line


def test_a_london_quote_in_pence_is_sold_in_pounds(book, monkeypatch):
    """Yahoo quotes London in pence ("GBp"); the book holds pounds. A hundred
    shares at 460p are worth 460 pounds, not 46,000."""
    from stocks.chat.market import Quote

    monkeypatch.setattr(
        whatif.market, "quotes",
        lambda tickers: [Quote(ticker="BP.L", price=460.0, currency="GBp")],
    )
    assert whatif._price("BP.L") == (pytest.approx(4.6), "GBP")


def test_a_quote_with_no_currency_takes_its_listing_s_unit(monkeypatch):
    from stocks.chat.market import Quote

    monkeypatch.setattr(
        whatif.market, "quotes",
        lambda tickers: [Quote(ticker="BP.L", price=460.0, currency="")],
    )
    monkeypatch.setattr(
        whatif, "price_units", lambda tickers, fallback: {"BP.L": ("GBP", 0.01)}
    )
    assert whatif._price("BP.L") == (pytest.approx(4.6), "GBP")


def test_money_is_written_the_way_the_language_writes_it():
    """Spanish puts the sign of the currency after the figure."""
    assert whatif._money(2920, "EUR") == "€2,920"
    assert whatif._money(2920, "EUR", lang="es") == "2.920 €"
    assert whatif._money(-48, "CHF", signed=True, lang="es") == "-48 CHF"
    assert whatif._money(500, "USD", signed=True, lang="it") == "+500 $"


@pytest.mark.parametrize(("said", "held", "sells"), [
    # A separator before three digits groups thousands: this sold one share.
    ("vender 1.000 acciones de AMC", 2000, 1000.0),
    ("sell 1,000 shares", 2000, 1000.0),
    ("sell 1,000,000 shares", 5_000_000, 1_000_000.0),
    ("vender 1.500,5 participaciones", 2000, 1500.5),
    ("vender 0,5 acciones", 3, 0.5),
    # Of two and a half coins it can only be one of them.
    ("vender 1.000 unidades", 2.5, 1.0),
    # More than there is, of whole shares: all of them, never one.
    ("vender 1.000 acciones", 500, 500),
    ("vender 500 acciones", 300, 300),
])
def test_a_typed_count_is_read_the_way_it_was_written(said, held, sells):
    assert whatif.shares_asked(said, held) == sells


def test_asking_for_more_than_is_held_is_said_to_the_model(book):
    said = "vendo 500 acciones"
    sale = _sale(book, shares=lambda held: whatif.shares_asked(said, held))
    assert sale.shares == 20.0
    note = whatif.oversize("vendo 500 acciones", sale)
    assert "500 shares" in note and "20 held" in note
    assert whatif.oversize("vendo 5 acciones", sale) == ""
    assert whatif.oversize("vendo la mitad", sale) == ""
    # The model's own tool call is told the same, by the count it passed.
    assert "1.500 shares" in whatif.oversize(1500.0, sale, "es")
    assert whatif.oversize(None, sale) == whatif.oversize(20.0, sale) == ""


def test_a_large_holding_is_printed_whole_for_the_model():
    big = whatif.Scenario("AMC", 123456.78, 1234567.0, 1.0, "EUR", 1.0, 0.0, 0.0,
                          0.0, "EUR", "es", "2026")
    # `{:g}` wrote "1.23457e+06 of 123457". Grouped as the money beside it is.
    assert "- selling 1.234.567 of 123.456,78 AMC shares" in big.line("es")
    assert "- selling 1,234,567 of 123,456.78 AMC shares" in big.line("en")


def test_a_loss_too_small_to_print_has_no_sign():
    assert whatif._money(-0.3, "EUR", signed=True, lang="en") == "€0"
    assert whatif._money(-0.3, "EUR", lang="es") == "0 €"
    assert whatif._money(-12, "EUR", lang="en") == "-€12"
    assert whatif._money(5, "EUR", signed=True, lang="es") == "+5 €"
