"""Tests for the IBKR activity-statement CSV parser (strict-shape import)."""

from __future__ import annotations

import csv
import io

from stocks.portfolio import ibkr

IBKR_CSV = (
    "Statement,Header,Field Name,Field Value\n"
    "Statement,Data,BrokerName,Interactive Brokers\n"
    "Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,"
    "Date/Time,Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Basis,"
    "Realized P/L,MTM P/L,Code\n"
    'Trades,Data,Order,Stocks,USD,AAPL,"2024-01-03, 09:30:00",10,125.00,'
    "125.50,-1250,-1,1251,0,5,O\n"
    'Trades,Data,ClosedLot,Stocks,USD,AAPL,"2024-01-03, 09:30:00",10,120,'
    ",,,,,,\n"
    'Trades,Data,Order,Stocks,USD,AAPL,"2024-03-05, 10:00:00",-4,170.00,'
    "170.10,680,-1.02,-500,178.98,0,C\n"
    "Trades,SubTotal,,Stocks,USD,AAPL,,6,,,-570,-2.02,751,178.98,5,\n"
    'Trades,Data,Order,Forex,USD,EUR.USD,"2024-01-02, 09:00:00",1000,1.0854,'
    ",,-2,,,,\n"
    "Dividends,Header,Currency,Date,Description,Amount\n"
    "Dividends,Data,USD,2024-02-16,AAPL(US0378331005) Cash Dividend USD 0.24"
    " per Share (Ordinary Dividend),2.40\n"
    "Dividends,Data,Total,,,2.40\n"
    "Withholding Tax,Header,Currency,Date,Description,Amount,Code\n"
    "Withholding Tax,Data,USD,2024-02-16,AAPL(US0378331005) Cash Dividend"
    " USD 0.24 per Share - US Tax,-0.36,\n"
)


def test_orders_import_with_commission_as_fee():
    result = ibkr.parse_csv(IBKR_CSV)
    trades = [t for t in result.transactions if t.action in ("buy", "sell")]
    buy, sell = trades
    assert (buy.action, buy.ticker, buy.quantity, buy.price) == ("buy", "AAPL", 10, 125.0)
    assert buy.fee == 1.0 and buy.currency == "USD" and buy.date == "2024-01-03"
    assert (sell.action, sell.quantity, sell.fee) == ("sell", 4, 1.02)


def test_dividend_from_description_and_withholding_listed():
    result = ibkr.parse_csv(IBKR_CSV)
    (div,) = [t for t in result.transactions if t.action == "dividend"]
    assert (div.ticker, div.price, div.currency, div.date) == (
        "AAPL", 2.40, "USD", "2024-02-16",
    )
    # One dividend, one tax line, same day and currency: the tax goes on the
    # dividend as its fee, which is where dividends.by_year reads it from.
    assert div.fee == 0.36
    wht = [s for s in result.skipped if s["type"] == "withholding tax"]
    assert len(wht) == 1 and wht[0]["ticker"] == "AAPL"
    assert "applied as the fee" in wht[0]["reason"]


def test_forex_skipped_closedlot_and_subtotals_dropped():
    result = ibkr.parse_csv(IBKR_CSV)
    forex = [s for s in result.skipped if "Forex" in s.get("type", "")]
    assert len(forex) == 1 and "not auto-imported" in forex[0]["reason"]
    # 2 stock orders + 1 dividend; ClosedLot/SubTotal/Total left no trace
    assert len(result.transactions) == 3
    assert len(result.skipped) == 2  # forex + withholding


def test_refuses_foreign_shape():
    result = ibkr.parse_csv(
        "date,ticker,action,quantity,price\n2024-01-02,AAPL,buy,10,180\n"
    )
    assert result.transactions == []
    assert "not an IBKR activity statement" in result.skipped[0]["reason"]

    result = ibkr.parse_csv("")
    assert result.transactions == []
    assert "not an IBKR activity statement" in result.skipped[0]["reason"]


# A Spanish (es-ES) statement for a single day: IBKR translates the section
# and column names, leaves the row kinds and DataDiscriminator alone, and —
# because nothing traded that day — ships no Trades section at all. The open
# positions block is the only thing in it that names what is held.
IBKR_ES_CSV = (
    "Statement,Header,Nombre del campo,Valor del campo\n"
    "Statement,Data,BrokerName,Interactive Brokers Ireland Limited\n"
    'Statement,Data,Period,"Septiembre 14, 2026"\n'
    'Statement,Data,WhenGenerated,"2026-09-15, 05:54:54 EDT"\n'
    "Valor liquidativo,Header,Clase de activo,Total previo,Cambio\n"
    "Valor liquidativo,Data,Efectivo,3148.001906094,0.0230268\n"
    "Posiciones abiertas,Header,DataDiscriminator,Categoría de activo,Divisa,"
    "Símbolo,Cantidad,Mult.,Precio de coste,Base de coste,Precio de cierre,"
    "Valor,PyG no realizadas,Código\n"
    "Posiciones abiertas,Data,Summary,Acciones,EUR,ASML,1,1,633.9,633.9,"
    "1387.8,1387.8,753.9,\n"
    "Posiciones abiertas,Data,Summary,Acciones,EUR,EMXC,96.9398,1,"
    "26.733268307,2591.517683,40.375,3913.94,1322.422317,\n"
    "Posiciones abiertas,Total,,Acciones,EUR,,,,,24287.116663,,28609.47,"
    "4322.353337,\n"
    "Posiciones abiertas,Data,Summary,Acciones,USD,MSFT,8,1,389.8359405,"
    "3118.687524,505.41,4043.28,924.592476,\n"
    "Posiciones abiertas,Data,Summary,Fórex,USD,EUR.USD,6.19,1,0.861,5.33,"
    "0.865,5.36,0.02,\n"
    "Saldos en fórex,Header,Categoría de activo,Divisa,Descripción,Cantidad,"
    "Precio de coste,Base de coste en EUR,Precio de cierre,Valor en EUR,"
    "PyG no realizadas en EUR,Código\n"
    "Saldos en fórex,Data,Fórex,EUR,USD,6.19,0.861229887,-5.331013,0.86584,"
    "5.35955,0.028536,\n"
    "Modificación en los dividendos devengados,Header,Categoría de activo,"
    "Divisa,Símbolo,Fecha,Fecha exdividendo,Fecha de pago,Cantidad,Impuestos,"
    "Tarifa,Tasa bruta,Cantidad bruta,Cantidad neta,Código\n"
    "Modificación en los dividendos devengados,Data,Dividendos devengados "
    "iniciales enEUR,,,,,,,,,,,5.0347808,\n"
    "Modificación en los dividendos devengados,Data,Acciones,USD,UNH,"
    "2026-09-11,2026-09-14,2026-09-22,10,3.48,0,2.32,23.2,19.72,Po\n"
    "Modificación en los dividendos devengados,Data,Total,,,,,,,3.48,0,,23.2,"
    "19.72,\n"
)


def test_spanish_open_positions_import_as_arriving_shares():
    result = ibkr.parse_csv(IBKR_ES_CSV)
    held = {t.ticker: t for t in result.transactions}
    assert set(held) == {"ASML", "EMXC", "MSFT"}
    # A balance is shares already owned, not a purchase made on the statement
    # date — so they arrive, and a book that already holds them nets them out.
    assert all(t.action == "transfer_in" for t in held.values())
    # The average cost the broker itself reports, in the holding's currency.
    assert (held["EMXC"].quantity, held["EMXC"].currency) == (96.9398, "EUR")
    assert round(held["EMXC"].price, 6) == 26.733268
    assert held["MSFT"].currency == "USD" and held["MSFT"].quantity == 8
    # The period the statement covers, not the day the file was generated.
    assert all(t.date == "2026-09-14" for t in held.values())
    assert all(t.note.startswith("ibkr snapshot") for t in held.values())


def test_an_arriving_balance_with_no_departure_still_opens_the_position():
    """First-ever import: nothing to pair with, so the lots are the book."""
    from stocks.portfolio import positions

    result = ibkr.parse_csv(IBKR_ES_CSV)
    open_lots, realized = positions.build(
        result.transactions, to_base=lambda amount, ccy, day: amount
    )
    assert not realized
    assert {p.ticker: p.quantity for p in open_lots} == {
        "ASML": 1.0, "EMXC": 96.9398, "MSFT": 8.0
    }


def test_instrument_table_puts_each_holdings_isin_in_its_note():
    """The ISIN is how a holding IBKR calls ASML is recognised as the one
    DEGIRO booked under NL0010273215."""
    result = ibkr.parse_csv(IBKR_ES_CSV + _INSTRUMENTS_ES)
    notes = {t.ticker: t.note for t in result.transactions}
    assert notes["ASML.AS"] == "ibkr snapshot NL0010273215"
    assert notes["MSFT"] == "ibkr snapshot US5949181045"
    # A holding the table never names keeps the bare note rather than a blank.
    assert notes["EMXC"] == "ibkr snapshot"


def test_the_listing_venue_qualifies_a_symbol_yahoo_would_read_as_the_adr():
    """`ASML` on Yahoo is the Nasdaq ADR in dollars; the statement is
    reporting the Amsterdam share in euros. Booked bare, that holding prices
    off the ADR and is read as EUR."""
    result = ibkr.parse_csv(IBKR_ES_CSV + _INSTRUMENTS_ES)
    held = {t.ticker: t for t in result.transactions}
    assert held["ASML.AS"].currency == "EUR"  # AEB -> .AS
    assert "MSFT" in held  # NASDAQ: the bare symbol is already the right one
    # A holding the instrument table never names is left exactly as IBKR
    # wrote it — guessing a venue is how a position starts pricing off the
    # wrong listing, which is the failure this map exists to stop.
    assert "EMXC" in held


def test_an_unknown_listing_venue_leaves_the_symbol_alone():
    table = _INSTRUMENTS_ES.replace("NL0010273215,ASML,AEB", "NL0010273215,ASML,XXX")
    held = {t.ticker for t in ibkr.parse_csv(IBKR_ES_CSV + table).transactions}
    assert "ASML" in held and "ASML.AS" not in held


_INSTRUMENTS_ES = (
    "Información de instrumento financiero,Header,Categoría de activo,Símbolo,"
    "Descripción,Conid,Id. de seguridad,Underlying,Merc. de cotización,"
    "Multiplicador,Tipo,Código\n"
    "Información de instrumento financiero,Data,Acciones,ASML,ASML HOLDING NV,"
    "117589399,NL0010273215,ASML,AEB,1,COMMON,\n"
    "Información de instrumento financiero,Data,Acciones,MSFT,MICROSOFT CORP,"
    "272093,US5949181045,MSFT,NASDAQ,1,COMMON,\n"
)


def test_spanish_forex_holding_and_total_rows_left_out():
    result = ibkr.parse_csv(IBKR_ES_CSV)
    assert "EUR.USD" not in {t.ticker for t in result.transactions}
    forex = [s for s in result.skipped if "rex" in s.get("type", "")]
    assert len(forex) == 1 and "not auto-imported" in forex[0]["reason"]


def test_accrued_dividend_is_listed_not_imported():
    result = ibkr.parse_csv(IBKR_ES_CSV)
    assert "dividend" not in {t.action for t in result.transactions}
    (accrual,) = [s for s in result.skipped if s["type"] == "accrued dividend"]
    assert (accrual["ticker"], accrual["amount"]) == ("UNH", 23.2)
    assert accrual["date"] == "2026-09-22" and accrual["currency"] == "USD"


def test_positions_are_ignored_when_the_file_carries_trades():
    """The closing balance of trades just imported is not a second purchase."""
    both = IBKR_CSV + (
        "Open Positions,Header,DataDiscriminator,Asset Category,Currency,"
        "Symbol,Quantity,Mult,Cost Price,Cost Basis,Close Price,Value,"
        "Unrealized P/L,Code\n"
        "Open Positions,Data,Summary,Stocks,USD,AAPL,6,1,125,750,170,1020,"
        "270,\n"
    )
    result = ibkr.parse_csv(both)
    assert [t.quantity for t in result.transactions if t.ticker == "AAPL"
            and t.action == "buy"] == [10]
    (note,) = [s for s in result.skipped if s["type"] == "open positions"]
    assert "closing balance" in note["reason"]


def test_spanish_trades_section_wins_over_the_snapshot():
    """A Spanish statement with movements imports them, not the holdings."""
    with_trades = IBKR_ES_CSV + (
        "Operaciones,Header,DataDiscriminator,Categoría de activo,Divisa,"
        "Símbolo,Fecha/Hora,Cantidad,T. Precio,C. Precio,Productos,"
        "Tarifa/com.,Base,Realizado P/G,MTM P/G,Código\n"
        'Operaciones,Data,Order,Acciones,EUR,ASML,"2026-09-14, 09:30:00",1,'
        "633.9,640,-633.9,-1.25,635.15,0,6.1,O\n"
    )
    result = ibkr.parse_csv(with_trades)
    (trade,) = result.transactions
    assert (trade.ticker, trade.action, trade.quantity) == ("ASML", "buy", 1)
    assert (trade.price, trade.currency, trade.fee) == (633.9, "EUR", 1.25)
    assert trade.date == "2026-09-14" and trade.note == "ibkr"


def test_a_statement_resaved_with_semicolons_imports_like_the_original():
    # What Excel writes back on an es-ES machine: the same cells, ";" between
    # them, and the timestamps no longer need their quotes.
    out = io.StringIO()
    csv.writer(out, delimiter=";", lineterminator="\n").writerows(
        csv.reader(io.StringIO(IBKR_CSV))
    )
    original = ibkr.parse_csv(IBKR_CSV)
    resaved = ibkr.parse_csv(out.getvalue())
    assert resaved.transactions == original.transactions
    assert resaved.skipped == original.skipped


# ------------------------------------------------- what the audit found wrong
_TRADES = (
    "Statement,Header,Field Name,Field Value\n"
    "Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,"
    "Date/Time,Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Basis,"
    "Realized P/L,MTM P/L,Code\n"
)
_DIVIDENDS = "Dividends,Header,Currency,Date,Description,Amount\n"
_TAX = "Withholding Tax,Header,Currency,Date,Description,Amount,Code\n"
_NAMES = (
    "Financial Instrument Information,Header,Asset Category,Symbol,"
    "Description,Conid,Security ID,Listing Exch,Multiplier,Type,Code\n"
)


def _order(symbol: str, currency: str = "USD", fee: str = "-1") -> str:
    return (
        f'Trades,Data,Order,Stocks,{currency},{symbol},"2025-03-03, 09:30:00",'
        f"10,50,50,-500,{fee},501,0,0,O\n"
    )


def _paid(day: str, amount: str, what: str = "(Ordinary Dividend)") -> str:
    return (
        f"Dividends,Data,USD,{day},AAPL(US0378331005) Cash Dividend USD 0.26"
        f" per Share {what},{amount}\n"
    )


def _taxed(day: str, amount: str) -> str:
    return (
        f"Withholding Tax,Data,USD,{day},AAPL(US0378331005) Cash Dividend USD"
        f" 0.26 per Share - US Tax,{amount},\n"
    )


def test_symbols_are_spelled_the_way_yahoo_lists_them():
    """IBKR writes a class with a space or a dot and ends London lines in a
    dot; with the venue on top the row was a name nobody quotes."""
    names = "".join(
        f"Financial Instrument Information,Data,Stocks,{symbol},x,1,,{venue},1,COMMON,\n"
        for symbol, venue in [
            ("BP.", "LSE"), ("700", "SEHK"), ("BRK B", "NYSE"),
            ("RCI.B", "TSE"), ("VOLV.B", "SFB"),
        ]
    )
    text = _TRADES + "".join(
        _order(s, c) for s, c in [
            ("BP.", "GBP"), ("700", "HKD"), ("BRK B", "USD"), ("RCI.B", "CAD"),
            ("VOLV.B", "SEK"),
        ]
    ) + _NAMES + names
    booked = [t.ticker for t in ibkr.parse_csv(text).transactions]
    assert booked == ["BP.L", "0700.HK", "BRK-B", "RCI-B.TO", "VOLV-B.ST"]


def test_a_commission_in_scientific_notation_is_the_number_it_is():
    result = ibkr.parse_csv(_TRADES + _order("AAPL", fee="-1.3E-05"))
    (trade,) = result.transactions
    assert trade.fee == 1.3e-05 and result.skipped == []


def test_a_reversed_dividend_cancels_the_payment_it_takes_back():
    """Paid 2.60, taken back, paid again as 2.50: the year earned 2.50."""
    text = (
        _DIVIDENDS + _paid("2025-05-15", "2.6")
        + _paid("2025-05-20", "-2.6", "- Reversal (Ordinary Dividend)")
        + _paid("2025-05-20", "2.5")
        + _TAX + _taxed("2025-05-15", "-0.39") + _taxed("2025-05-20", "0.39")
        + _taxed("2025-05-20", "-0.38")
    )
    result = ibkr.parse_csv(text)
    (paid,) = result.transactions
    assert (paid.date, paid.price, paid.fee) == ("2025-05-20", 2.5, 0.38)
    reasons = [s["reason"] for s in result.skipped]
    assert reasons.count(ibkr.REVERSAL_NETTED) == 1
    assert reasons.count(ibkr.TAX_REVERSED) == 2


def test_a_reversal_of_a_payment_in_another_file_is_left_to_the_reader():
    result = ibkr.parse_csv(
        _DIVIDENDS + _paid("2025-05-20", "-2.6", "- Reversal (Ordinary Dividend)")
        + _paid("2025-05-20", "2.5")
    )
    assert [t.price for t in result.transactions] == [2.5]
    assert [s["reason"] for s in result.skipped] == [ibkr.REVERSAL_ALONE]


_RESTATED = (
    _DIVIDENDS + _paid("2025-05-15", "2.6")
    + _paid("2025-05-20", "-2.6", "- Reversal (Ordinary Dividend)")
    + _paid("2025-05-20", "2.5")
)


def _before() -> list:
    """The book an import made before reversals were read: both payments."""
    return ibkr.parse_csv(
        _DIVIDENDS + _paid("2025-05-15", "2.6") + _paid("2025-05-20", "2.5")
    ).transactions


def test_a_cancelled_payment_the_book_still_holds_is_named_for_deletion():
    result = ibkr.parse_csv(_RESTATED)
    assert ibkr.still_booked(result, _before()) == 1
    (said,) = result.skipped
    assert said["reason"] == ibkr.REVERSAL_IN_BOOK
    # The row to delete, not the reversal's own line: paid 2.60 on the 15th.
    assert (said["date"], said["amount"]) == ("2025-05-15", 2.6)
    assert [t.price for t in result.transactions] == [2.5]


def test_a_cancelled_payment_is_found_under_the_listing_it_was_booked_on():
    """BP. is booked as BP.L and 700 as 0700.HK: the payment the reversal took
    out never reached the rows the instrument table relabels."""
    names = (
        _NAMES
        + "Financial Instrument Information,Data,Stocks,BP.,BP PLC,1,GB0007980591,LSE\n"
        + "Financial Instrument Information,Data,Stocks,700,TENCENT,2,KYG875721634,SEHK\n"
    )

    def paid(symbol, day, amount, what="(Ordinary Dividend)"):
        return (f"Dividends,Data,GBP,{day},{symbol}(XX0000000000) Cash Dividend "
                f"GBP 0.26 per Share {what},{amount}\n")

    for symbol, booked in (("BP.", "BP.L"), ("700", "0700.HK")):
        old = ibkr.parse_csv(
            _DIVIDENDS + paid(symbol, "2025-05-15", "2.6")
            + paid(symbol, "2025-05-20", "2.5") + names
        ).transactions
        assert {t.ticker for t in old} == {booked}
        restated = ibkr.parse_csv(
            _DIVIDENDS + paid(symbol, "2025-05-15", "2.6")
            + paid(symbol, "2025-05-20", "-2.6", "- Reversal (Ordinary Dividend)")
            + paid(symbol, "2025-05-20", "2.5") + names
        )
        assert ibkr.still_booked(restated, old) == 1, symbol
        alone = ibkr.parse_csv(
            _DIVIDENDS
            + paid(symbol, "2025-05-15", "-2.6", "- Reversal (Ordinary Dividend)")
            + names
        )
        assert ibkr.still_booked(alone, old) == 1, symbol


def test_a_book_without_the_cancelled_payment_is_told_nothing():
    result = ibkr.parse_csv(_RESTATED)
    clean = [t for t in _before() if t.price == 2.5]
    assert ibkr.still_booked(result, clean) == 0
    assert ibkr.still_booked(result, []) == 0
    assert [s["reason"] for s in result.skipped] == [ibkr.REVERSAL_NETTED]


def test_a_payment_reposted_as_it_was_is_not_taken_for_the_cancelled_one():
    """Taken back and paid again the same day for the same amount: the one row
    the book holds is the payment that stands."""
    text = (
        _DIVIDENDS + _paid("2025-05-15", "2.6")
        + _paid("2025-05-15", "-2.6", "- Reversal (Ordinary Dividend)")
        + _paid("2025-05-15", "2.6")
    )
    result = ibkr.parse_csv(text)
    book = ibkr.parse_csv(_DIVIDENDS + _paid("2025-05-15", "2.6")).transactions
    assert ibkr.still_booked(result, book) == 0
    assert ibkr.still_booked(result, book * 2) == 1


def test_a_reversal_alone_finds_its_payment_in_the_book_on_its_own_day():
    alone = _DIVIDENDS + _paid("2025-05-15", "-2.6", "- Reversal (Ordinary Dividend)")
    result = ibkr.parse_csv(alone)
    assert ibkr.still_booked(result, _before()) == 1
    assert [s["reason"] for s in result.skipped] == [ibkr.REVERSAL_IN_BOOK]
    later = ibkr.parse_csv(alone.replace("2025-05-15", "2025-06-02"))
    assert ibkr.still_booked(later, _before()) == 0
    assert [s["reason"] for s in later.skipped] == [ibkr.REVERSAL_ALONE]


def test_another_brokers_dividend_is_never_the_cancelled_one():
    from dataclasses import replace

    theirs = [replace(t, note="degiro dividend") for t in _before()]
    result = ibkr.parse_csv(_RESTATED)
    assert ibkr.still_booked(result, theirs) == 0


def test_a_refunded_tax_is_never_read_as_tax_paid():
    result = ibkr.parse_csv(
        _DIVIDENDS + _paid("2025-05-15", "2.6") + _TAX + _taxed("2025-05-15", "0.39")
    )
    assert result.transactions[0].fee == 0


_ACTIONS = (
    "Corporate Actions,Header,Asset Category,Currency,Report Date,Date/Time,"
    "Description,Quantity,Proceeds,Value,Realized P/L,Code\n"
)


def _action(desc: str, qty: str, proceeds: str = "0", report: str = "2025-06-10") -> str:
    return (
        f'Corporate Actions,Data,Stocks,USD,{report},"2025-06-09, 20:25:00",'
        f'"{desc}",{qty},{proceeds},0,0,\n'
    )


def test_a_split_reaches_validation_as_a_split_row():
    from datetime import date

    from stocks.portfolio.validate import validate

    text = (
        _TRADES + _order("NVDA") + _ACTIONS
        + _action("NVDA(US67066G1040) Split 10 for 1 (NVDA, NVIDIA CORP, "
                  "US67066G1040)", "90")
        + _action("Total", "0").replace("Stocks,USD", "Total,")
    )
    result = ibkr.parse_csv(text)
    (row,) = [s for s in result.skipped if s["type"] == "stock split"]
    assert (row["ticker"], row["date"], row["quantity"]) == ("NVDA", "2025-06-09", 90)
    checked = validate(result, [], known={"NVDA"}, today=date(2026, 1, 5))
    (split,) = [t for t in checked.importable if t.action == "split"]
    assert (split.quantity, split.note[:10]) == (10.0, "ibkr split")


def test_a_split_the_book_already_holds_is_not_written_twice():
    from datetime import date

    from stocks.portfolio.ledger import Transaction
    from stocks.portfolio.validate import validate

    book = [
        Transaction("2025-03-03", "NVDA", "buy", 10, 50.0, "USD"),
        Transaction("2025-06-10", "NVDA", "split", 10, 0.0, "USD"),
    ]
    text = _DIVIDENDS + _paid("2025-07-01", "1") + _ACTIONS + _action(
        "NVDA(US67066G1040) Split 10 for 1 (NVDA, NVIDIA CORP, US67066G1040)", "90"
    )
    checked = validate(
        ibkr.parse_csv(text), book, known={"NVDA", "AAPL"}, today=date(2026, 1, 5)
    )
    assert [t for t in checked.importable if t.action == "split"] == []


def test_the_two_lines_of_an_uneven_split_are_one_event():
    text = _TRADES + _ACTIONS + _action(
        "VISL(US92836Y2019) Split 1 for 6 (VISL, VISLINK, US92836Y2019)", "-60"
    ) + _action(
        "VISL(US92836Y2019) Split 1 for 6 (VISL, VISLINK, US92836Y3009)", "10"
    )
    (row,) = [s for s in ibkr.parse_csv(text).skipped if s["type"] == "stock split"]
    assert row["quantity"] == -50


def test_a_merger_paid_in_cash_is_the_sale_it_is():
    text = _TRADES + _ACTIONS + _action(
        "CHL(US16941M1099) Merged(Liquidation) FOR USD 30.20446 PER SHARE "
        "(CHL, CHINA MOBILE LTD-SPON ADR, US16941M1099)", "-10", "302.0446",
    ) + _action(
        "CHL(US16941M1099) Merged(Liquidation) FOR USD 30.20446 PER SHARE "
        "(CHL, CHINA MOBILE LTD-SPON ADR, US16941M1099)", "-10", "302.0446",
        report="Closed Lot:",
    )
    (sale,) = ibkr.parse_csv(text).transactions
    assert (sale.action, sale.ticker, sale.quantity) == ("sell", "CHL", 10)
    assert sale.price == 30.20446 and sale.date == "2025-06-09"


def test_any_other_corporate_action_is_listed_never_guessed():
    text = _TRADES + _ACTIONS + _action(
        "PFE(US7170811035) Spinoff  124079 for 1000000 (VTRS, VIATRIS INC-W/I, "
        "US92556V1061)", "12",
    )
    result = ibkr.parse_csv(text)
    assert result.transactions == []
    assert [s["reason"] for s in result.skipped] == [ibkr.CORPORATE_ACTION]


def test_an_adr_fee_is_a_cost_of_its_position_and_other_fees_are_listed():
    text = (
        _TRADES
        + "Fees,Header,Subtitle,Currency,Date,Description,Amount\n"
        "Fees,Data,Other Fees,USD,2025-05-05,TSM(US8740391003) ADR Fee USD 0.02"
        " per Share,-2\n"
        "Fees,Data,Other Fees,USD,2025-05-06,Market data subscription,-4.5\n"
        "Fees,Data,Total,,,,-6.5\n"
    )
    result = ibkr.parse_csv(text)
    (fee,) = result.transactions
    assert (fee.action, fee.ticker, fee.price, fee.note) == (
        "fee", "TSM", 2.0, "ibkr ADR custody")
    assert [s["reason"] for s in result.skipped] == [ibkr.ACCOUNT_FEE]


def test_shares_moved_in_are_listed_not_booked_at_the_day_s_price():
    """The row values them at the market the day they moved, not at cost."""
    text = (
        _TRADES
        + "Transfers,Header,Asset Category,Currency,Symbol,Date,Type,Direction,"
        "Xfer Company,Xfer Account,Qty,Xfer Price,Market Value,Realized P/L,"
        "Cash Amount,Code\n"
        "Transfers,Data,Stocks,USD,MSFT,2025-02-01,ACATS,In,X,1,10,0,4000,0,0,\n"
        "Transfers,Data,Total,,,,,,,,,,4000,0,0,\n"
    )
    result = ibkr.parse_csv(text)
    assert result.transactions == []
    (row,) = result.skipped
    assert (row["ticker"], row["quantity"], row["reason"]) == (
        "MSFT", 10, ibkr.SHARE_TRANSFER)


def test_a_fee_does_not_stop_a_quiet_statement_from_opening_its_holdings():
    """A statement with no trades books its positions; one ADR fee in it is
    not a trade."""
    fees = (
        "Fees,Header,Subtitle,Currency,Date,Description,Amount\n"
        "Fees,Data,Other Fees,USD,2026-09-10,MSFT(US5949181045) ADR Fee USD 0.02"
        " per Share,-2\n"
    )
    quiet = ibkr.parse_csv(IBKR_ES_CSV)
    with_fee = ibkr.parse_csv(fees + IBKR_ES_CSV)
    arrived = [t for t in with_fee.transactions if t.action == "transfer_in"]
    assert len(arrived) == len(quiet.transactions) > 0


def test_every_new_reason_has_its_words_in_the_catalog():
    from stocks.web.tx_text import skip_reason

    for reason in (ibkr.CORPORATE_ACTION, ibkr.SHARE_TRANSFER, ibkr.ACCOUNT_FEE,
                   ibkr.REVERSAL_NETTED, ibkr.REVERSAL_ALONE, ibkr.TAX_REVERSED,
                   ibkr.REVERSAL_IN_BOOK,
                   ibkr.SPLIT_ROW):
        assert skip_reason(reason)[0], reason
