"""ClickTrade / Saxo "Transacciones" report → ledger rows
(stocks.portfolio.saxo_transactions, read through clicktrade.parse)."""

from __future__ import annotations

import io
from datetime import datetime

import openpyxl
import pytest

from stocks.portfolio import autodetect, clicktrade, platforms
from stocks.portfolio import saxo_transactions as saxo
from stocks.web.tx_text import skip_reason

ES = ["Cliente ID", "Fecha de transacción", "Fecha valor", "Tipo", "Instrumento",
      "Instrument ISIN", "Divisa del instrumento", "Centro de negociación",
      "Símbolo\xa0del\xa0instrumento", "Evento", "Importe\xa0liquidado",
      "ID de orden", "Tipo de cambio", "De Derivative", "Tipo de activo subyacente"]
EN = ["Client ID", "Trade Date", "Value Date", "Type", "Instrument",
      "Instrument ISIN", "Instrument currency", "Exchange Description",
      "Instrument Symbol", "Event", "Booked Amount", "Order ID",
      "Conversion Rate", "From Derivative", "Underlying asset type"]

MOLI = ("Molino NV", "NL0000000010", "EUR", "Euronext", "MOLI:xams")
SOFT = ("Faro Software", "US0000000020", "USD", "NASDAQ", "FARO:xnas")
PENCE = ("Harbour plc", "GB0000000030", "GBX", "LSE", "HARB:xlon")
NONE = ("", "", "EUR", "", "")


def _row(kind, event, amount, who=MOLI, rate=1, day=datetime(2026, 3, 2), derived="No"):
    name, isin, currency, venue, symbol = who
    return ["1", day, day, kind, name, isin, currency, venue, symbol, event,
            amount, "", rate, derived, ""]


def _xlsx(*rows, head=ES, more=()):
    wb = openpyxl.Workbook()
    wb.active.title = "Transacciones"
    for row in (head, *rows):
        wb.active.append(row)
    for title, lines in more:
        sheet = wb.create_sheet(title)
        for line in lines:
            sheet.append(line)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse(*rows, **kw):
    return clicktrade.parse("Transactions_1_2026.xlsx", _xlsx(*rows, **kw))


def test_a_trade_is_read_from_the_events_text():
    result = _parse(
        _row("Operar", "Venta -6 @ 31.00 EUR", 182.0, day=datetime(2026, 4, 2)),
        _row("Operar", "Compra 15 @ 28.00 EUR", -424.0),
    )
    assert result.skipped == []
    buy, sell = result.transactions  # oldest first, whatever the file's order
    assert (buy.date, buy.ticker, buy.action, buy.quantity, buy.price,
            buy.currency, buy.fee) == (
        "2026-03-02", "MOLI.AS", "buy", 15.0, 28.0, "EUR", 4.0)
    assert (sell.action, sell.quantity, sell.price, sell.fee) == (
        "sell", 6.0, 31.0, 4.0)
    assert platforms.detected_broker(result.transactions) == "clicktrade"


def test_another_currency_stays_the_instruments_and_pence_become_pounds():
    result = _parse(
        _row("Trade", "Buy 8 @ 50.00 USD", -360.0, SOFT, 0.9),
        _row("Trade", "Buy 8 @ 50.00 USD", -369.0, SOFT, 0.9),
        _row("Trade", "Buy 40 @ 320.00 GBX", -147.2, PENCE, 0.0115),
        head=EN,
    )
    assert result.skipped == []
    got = {(t.ticker, t.price, t.currency, t.fee) for t in result.transactions}
    assert got == {("FARO", 50.0, "USD", 0.0), ("FARO", 50.0, "USD", 10.0),
                   ("HARB.L", 3.2, "GBP", 0.0)}


def test_a_small_charge_on_a_large_order_is_still_a_fee():
    (tx,) = _parse(_row("Operar", "Compra 100 @ 90.00 USD", -7666.36, SOFT,
                        0.85123456)).transactions
    assert tx.fee == pytest.approx(6.17, abs=0.02)  # 0.07% of the order


def test_a_small_order_keeps_its_minimum_commission():
    (tx,) = _parse(_row("Operar", "Compra 1 @ 50.00 EUR", -58)).transactions
    assert tx.fee == 8.0


@pytest.mark.parametrize("event, amount", [
    ("Compra 1000 @ 99.50 EUR", -995.0),  # a bond, quoted in percent
    ("Compra 10 @ 100.00 EUR", -100.0),
    ("Venta -10 @ 100.00 EUR", 1100.0),   # a sale cannot pay more than it made
])
def test_a_trade_that_does_not_add_up_is_left_out(event, amount):
    result = _parse(_row("Operar", event, amount))
    assert result.transactions == []
    assert "inconsistent" in result.skipped[0]["reason"]


def test_a_thousand_in_the_text_is_settled_by_the_amount():
    rows = [_row("Operar", "Compra 2,000 @ 7.00 EUR", -14009.0),
            _row("Operar", "Compra 80 @ 12,375 EUR", -990)]
    got = {(t.quantity, t.price) for t in _parse(*rows).transactions}
    assert got == {(2000.0, 7.0), (80.0, 12.375)}


def test_a_dividend_books_gross_with_its_tax_as_the_fee():
    result = _parse(
        _row("Acción corporativa", "Retención de impuestos", -1.35, SOFT, 0.9),
        _row("Acción corporativa", "Dividendo en efectivo", 9.0, SOFT, 0.9),
    )
    (tx,) = result.transactions
    assert (tx.action, tx.ticker, tx.currency) == ("dividend", "FARO", "USD")
    assert tx.price == pytest.approx(10.0)
    assert tx.fee == pytest.approx(1.5)
    assert [s["reason"] for s in result.skipped] == [saxo.TAX_APPLIED]


def test_a_tax_with_two_dividends_that_day_is_not_guessed():
    paid = _row("Corporate action", "Dividend", 12)
    result = _parse(paid, paid, _row("Corporate action", "Withholding tax", -2), head=EN)
    assert [t.fee for t in result.transactions] == [0.0, 0.0]
    assert [s["reason"] for s in result.skipped] == [saxo.WITHHOLDING]


def test_a_reversed_dividend_cancels_and_the_rebooking_imports():
    result = _parse(
        _row("Acción corporativa", "Dividendo en efectivo", 118,
             day=datetime(2026, 3, 9)),
        _row("Acción corporativa", "Dividendo en efectivo - Reversal", -120),
        _row("Acción corporativa", "Dividendo en efectivo", 120),
    )
    (tx,) = result.transactions
    assert (tx.date, tx.price) == ("2026-03-09", 118.0)
    assert [s["reason"] for s in result.skipped] == [saxo.REVERSED] * 2


def test_everything_else_is_left_out_with_a_reason_the_page_can_say():
    result = _parse(
        _row("Transferencia de efectivo", "Depósito", 5000, NONE),
        _row("Transferencia de efectivo", "Retirada", -500, NONE),
        _row("Importe en efectivo", "Interés", 0.85, NONE),
        _row("Importe en efectivo", "Comisión de custodia", -1.25, NONE),
        _row("Acción corporativa", "Split", 0),
        _row("Acción corporativa", "Dividendo opcional", 0),
        _row("Operar", "Compra 1 @ 2.00 USD", -200,
             ("Option", "", "USD", "", "MOLI/26H26C100:xcbf")),
        _row("Operar", "Compra 1000 @ 1.09 USD", -1090,
             ("EURUSD", "", "USD", "", "EURUSD")),
        _row("Operar", "Compra 10 @ 100.00 EUR", -1000, derived="Yes"),
    )
    assert result.transactions == []
    reasons = [s["reason"] for s in result.skipped]
    assert reasons == [saxo.CASH, saxo.CASH, saxo.INTEREST, saxo.ACCOUNT_FEE,
                       saxo.CORPORATE, saxo.CORPORATE, *[saxo.NOT_STOCK] * 3]
    assert all(skip_reason(r)[0] for r in reasons)
    # The log keeps what a skipped row is called: never a trade's figures.
    assert not any(ch.isdigit() for s in result.skipped for ch in s["type"])


def test_without_a_rate_nothing_is_checked_and_no_fee_is_read():
    head = [h for h in ES if h != "Tipo de cambio"]
    row = _row("Operar", "Compra 8 @ 50.00 USD", -369.0, SOFT)
    del row[12]
    (tx,) = _parse(row, head=head).transactions
    assert (tx.quantity, tx.price, tx.currency, tx.fee) == (8.0, 50.0, "USD", 0.0)


def test_detail_sheets_are_not_read_twice():
    trade = _row("Operar", "Compra 15 @ 28.00 EUR", -424.0)
    result = _parse(trade, more=[("_Transacciones", [ES, trade]),
                                 ("Bookings", [ES, trade])])
    assert len(result.transactions) == 1


def test_the_semicolon_csv_with_decimal_commas_reads_the_same():
    text = ";".join(EN) + "\n" + ";".join([
        "1", "11-may-2026", "13-may-2026", "Trade", *MOLI, "Buy 3 @ 41.00 EUR",
        "-127,50", "5", "1", "No", ""]) + "\n"
    (tx,) = clicktrade.parse("t.csv", text.encode()).transactions
    assert (tx.date, tx.quantity, tx.price, tx.fee) == ("2026-05-11", 3.0, 41.0, 4.5)


def test_an_empty_report_says_so_and_closes_the_file():
    found = autodetect.read("Transactions_1_2026.xlsx", _xlsx())
    assert found.platform == "clicktrade"
    assert [s["reason"] for s in found.result.skipped] == [clicktrade.EMPTY]
    assert skip_reason(clicktrade.EMPTY) == ("import.skip_empty_report", True)


def test_the_model_never_gets_the_rows_this_report_leaves_out():
    data = _xlsx(_row("Transferencia de efectivo", "Depósito", 5000, NONE))
    found = autodetect.read("Transactions_1_2026.xlsx", data)
    assert (found.platform, found.result.transactions) == ("clicktrade", [])
