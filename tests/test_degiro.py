"""Tests for the DEGIRO Transactions.csv parser (strict-shape import)."""

from __future__ import annotations

from datetime import date

from stocks.portfolio import degiro, edits, heal, positions, validate
from stocks.portfolio.ledger import Transaction, add_many, all_transactions

# English export: unnamed currency columns follow each money column.
EN_CSV = (
    "Date,Time,Product,ISIN,Exchange,Venue,Quantity,Price,,Local value,,"
    "Value,,Exchange rate,Transaction costs,,Total,,Order ID\n"
    "03-01-2024,14:30,APPLE INC. - COMMON ST,US0378331005,NDQ,XNAS,"
    "10,125.00,USD,-1250.00,USD,-1151.65,EUR,1.0854,-2.50,EUR,-1154.15,EUR,a1\n"
    "05-03-2024,10:00,APPLE INC. - COMMON ST,US0378331005,NDQ,XNAS,"
    "-4,170.00,USD,680.00,USD,630.21,EUR,1.0790,-2.50,EUR,627.71,EUR,a2\n"
)

# Spanish export: same positions, localised headers and comma decimals.
ES_CSV = (
    "Fecha,Hora,Producto,ISIN,Bolsa de,Centro de ejecución,Número,Precio,,"
    "Valor local,,Valor,,Tipo de cambio,Costes de transacción,,Total,,ID Orden\n"
    "03-01-2024,14:30,APPLE INC. - COMMON ST,US0378331005,NDQ,XNAS,"
    '10,"125,00",USD,"-1250,00",USD,"-1151,65",EUR,"1,0854","-2,50",EUR,'
    '"-1154,15",EUR,a1\n'
)


def test_english_export_buy_and_sell():
    result = degiro.parse_csv(EN_CSV)
    assert result.skipped == []
    buy, sell = result.transactions
    assert (buy.action, buy.ticker, buy.quantity, buy.price) == (
        "buy", "US0378331005", 10, 125.0,
    )
    assert buy.currency == "USD" and buy.date == "2024-01-03"
    # Costs are billed in EUR on a USD trade: converted at the row's own rate.
    assert buy.fee == round(2.50 * 1.0854, 4)
    assert "APPLE" in buy.note
    assert (sell.action, sell.quantity) == ("sell", 4)


def test_spanish_export_with_comma_decimals():
    result = degiro.parse_csv(ES_CSV)
    assert result.skipped == []
    (buy,) = result.transactions
    assert (buy.quantity, buy.price, buy.currency) == (10, 125.0, "USD")
    assert buy.date == "2024-01-03"


def test_fee_kept_when_charged_in_trade_currency():
    text = (
        "Date,Time,Product,ISIN,Exchange,Venue,Quantity,Price,,Local value,,"
        "Value,,Exchange rate,Transaction costs,,Total,,Order ID\n"
        "03-01-2024,14:30,AIRBUS SE,NL0000235190,EPA,XPAR,"
        "5,140.00,EUR,-700.00,EUR,-700.00,EUR,,-2.50,EUR,-702.50,EUR,b1\n"
    )
    (buy,) = degiro.parse_csv(text).transactions
    assert buy.fee == 2.50


def test_inconsistent_row_quarantined():
    text = (
        "Date,Time,Product,ISIN,Exchange,Venue,Quantity,Price,,Local value,,"
        "Value,,Exchange rate,Transaction costs,,Total,,Order ID\n"
        "03-01-2024,14:30,APPLE,US0378331005,NDQ,XNAS,"
        "10,125.00,USD,-500.00,USD,-460.00,EUR,1.0854,,,-462.50,EUR,c1\n"
    )
    result = degiro.parse_csv(text)
    assert result.transactions == []
    assert "inconsistent" in result.skipped[0]["reason"]


def test_refuses_foreign_shape():
    result = degiro.parse_csv(
        "date,ticker,action,quantity,price\n2024-01-02,AAPL,buy,10,180\n"
    )
    assert result.transactions == []
    assert "not a DEGIRO" in result.skipped[0]["reason"]

    # A Ticker column is an explicit tell that this is another broker's file.
    t212ish = (
        "Action,Time,ISIN,Ticker,Name,No. of shares,Price / share\n"
        "Market buy,2024-01-03,US0378331005,AAPL,Apple,10,125.00\n"
    )
    result = degiro.parse_csv(t212ish)
    assert result.transactions == []
    assert "Ticker column" in result.skipped[0]["reason"]


# DEGIRO's other two CSVs, which people upload by mistake. The Spanish
# Portfolio.csv is the 7-column shape seen in production.
PORTFOLIO_ES = (
    "Producto,Symbol/ISIN,Cantidad,Precio de cierre,Valor local,,Valor en EUR\n"
    'APPLE INC. - COMMON ST,US0378331005,10,"170,00",USD,"1700,00","1575,30"\n'
)
PORTFOLIO_EN = (
    "Product,Symbol/ISIN,Amount,Closing,Local value,,Value in EUR\n"
    "APPLE INC. - COMMON ST,US0378331005,10,170.00,USD,1700.00,1575.30\n"
)
ACCOUNT_ES = (
    "Fecha,Hora,Fecha valor,Producto,ISIN,Descripción,Tipo,Variación,,Saldo,,"
    "ID Orden\n"
    '03-01-2024,14:30,03-01-2024,APPLE INC.,US0378331005,Compra 10 Apple,,USD,'
    '"-1250,00",EUR,"500,00",a1\n'
)
ACCOUNT_EN = (
    "Date,Time,Value date,Product,ISIN,Description,FX,Change,,Balance,,Order Id\n"
    "03-01-2024,14:30,03-01-2024,APPLE INC.,US0378331005,Buy 10 Apple,,USD,"
    "-1250.00,EUR,500.00,a1\n"
)


def test_portfolio_export_is_refused_by_name():
    for text in (PORTFOLIO_ES, PORTFOLIO_EN):
        result = degiro.parse_csv(text)
        assert result.transactions == []
        assert [s["reason"] for s in result.skipped] == [degiro.WRONG_PORTFOLIO]


def test_account_export_is_refused_by_name():
    for text in (ACCOUNT_ES, ACCOUNT_EN):
        result = degiro.parse_csv(text)
        assert result.transactions == []
        assert [s["reason"] for s in result.skipped] == [degiro.WRONG_ACCOUNT]
        assert result.final  # nor may a model book its running balance


ACCOUNT_HEAD = (
    "Fecha,Hora,Fecha valor,Producto,ISIN,Descripción,Tipo,Variación,,Saldo,,"
    "ID Orden\n"
)
ACCOUNT_DIVIDENDS = ACCOUNT_HEAD + (
    '03-01-2024,10:00,03-01-2024,,,"Transferir a su Cuenta de Efectivo en '
    'flatexDEGIRO Bank: 7,8 EUR",,,,EUR,"50,00",\n'
    '03-01-2024,10:00,03-01-2024,,,Degiro Cash Sweep Transfer,,EUR,"-7,80",EUR,"42,20",\n'
    '03-01-2024,09:30,02-01-2024,,,Ingreso Cambio de Divisa,,EUR,"7,80",EUR,"50,00",\n'
    '03-01-2024,09:30,02-01-2024,,,Retirada Cambio de Divisa,"1,0900",'
    'USD,"-8,50",USD,"0,00",\n'
    '02-01-2024,09:00,29-12-2023,APPLE INC,US0378331005,Retención del dividendo,,'
    'USD,"-1,50",USD,"8,50",\n'
    '02-01-2024,09:00,29-12-2023,APPLE INC,US0378331005,Dividendo,,'
    'USD,"10,00",USD,"10,00",\n'
)


def test_account_export_books_its_dividends():
    result = degiro.parse_csv(ACCOUNT_DIVIDENDS)
    (tx,) = result.transactions
    # The change, never the running balance beside it; the day it was paid,
    # which is the tax year it belongs to.
    assert (tx.action, tx.ticker, tx.price, tx.fee, tx.currency, tx.date) == (
        "dividend", "US0378331005", 10.0, 1.5, "USD", "2023-12-29")
    assert tx.note == "degiro APPLE INC"
    assert result.final
    from stocks.portfolio.diagnostics import ROUTINE_SKIPS

    assert len(result.skipped) == 4
    assert {s["reason"] for s in result.skipped} <= ROUTINE_SKIPS


def test_account_export_in_english():
    (tx,) = degiro.parse_csv(
        "Date,Time,Value date,Product,ISIN,Description,FX,Change,,Balance,,Order Id\n"
        "02-01-2024,09:00,02-01-2024,APPLE,US0378331005,Dividend Tax,,"
        "USD,-1.50,USD,8.50,\n"
        "02-01-2024,09:00,02-01-2024,APPLE,US0378331005,Dividend,,USD,10.00,USD,10.00,\n"
    ).transactions
    assert (tx.price, tx.fee) == (10.0, 1.5)


def _account(*rows):
    """(description, amount) lines of one ISIN on one day."""
    return degiro.parse_csv(ACCOUNT_HEAD + "".join(
        f'02-01-2024,09:00,02-01-2024,APPLE,US0378331005,{what},,USD,"{amount}",'
        'USD,"999,00",\n' for what, amount in rows
    ))


def test_a_corrected_dividend_nets_to_what_was_paid():
    (tx,) = _account(
        ("Dividendo", "12,00"), ("Retención del dividendo", "-3,60"),
        ("Dividendo", "-12,00"), ("Retención del dividendo", "3,60"),
        ("Dividendo", "10,00"), ("Retención del dividendo", "-1,50"),
    ).transactions
    assert (tx.price, tx.fee) == (10.0, 1.5)


def test_account_lines_that_are_no_payment_stay_out():
    from stocks.web import tx_text

    undone = _account(("Dividendo", "12,00"), ("Dividendo", "-12,00"))
    assert undone.transactions == []
    assert {s["reason"] for s in undone.skipped} == {degiro.DIVIDEND_UNSETTLED}

    result = _account(
        ("Retención del dividendo", "-1,50"),
        ("Compra 10 Apple@125 USD (US0378331005)", "-1250,00"),
        ("Costes de transacción y/o externos de DEGIRO", "-2,00"),
        ("DEGIRO Exchange Connection Fee 2024", "-2,50"),
        ("STOCK DIVIDEND: Compra 9 @ 0 EUR", "0,00"),
    )
    assert result.transactions == []
    reasons = [s["reason"] for s in result.skipped]
    assert reasons.count(degiro.ACCOUNT_TRADE) == 2
    assert "unrecognised type — not imported" in reasons
    assert all(tx_text.skip_reason(r)[0] for r in reasons)


def test_no_model_reads_an_account_export(monkeypatch):
    from stocks.portfolio import autodetect

    def asked(*_a, **_k):
        raise AssertionError("the model was asked")

    monkeypatch.setattr(autodetect, "_model_read", asked)
    for prefer in (None, "revolut", "degiro"):
        found = autodetect.read("Account.csv", ACCOUNT_DIVIDENDS.encode(), prefer=prefer)
        assert found.platform == "degiro"
        assert len(found.result.transactions) == 1


def test_wrong_export_reads_in_the_readers_language():
    from stocks.web import tx_text

    for reason in (degiro.WRONG_PORTFOLIO, degiro.WRONG_ACCOUNT):
        stem, manual = tx_text.skip_reason(reason)
        assert stem is not None and manual
    assert "Transacciones" in tx_text.skip_text(degiro.WRONG_PORTFOLIO, "es")
    assert "Transactions" in tx_text.skip_text(degiro.WRONG_ACCOUNT, "en")


def test_number_locale_heuristics():
    assert degiro._num("1.234,56") == 1234.56
    assert degiro._num("1,234.56") == 1234.56
    assert degiro._num("-2,5") == -2.5
    assert degiro._num("0,123") == 0.123
    assert degiro._num("10") == 10.0
    assert degiro._num("1,234,567") == 1234567.0


def test_empty_input():
    assert degiro.parse_csv("").transactions == []


# The shape DEGIRO exports today: no unnamed currency column after the money
# columns — the currency is a suffix on the header instead ("Total EUR") — and
# the charge is split over two columns.
ES_CURRENT_CSV = (
    "Fecha,Hora,Producto,ISIN,Bolsa de referencia,Centro de ejecución,Número,"
    "Precio,,Valor local,,Valor EUR,Tipo de cambio,Comisión AutoFX,"
    "Costes de transacción y/o externos EUR,Total EUR,ID Orden\n"
    "10-08-2026,21:13,ADR ON PDD HOLDINGS INC.,US7223041028,NDQ,CDED,"
    '-15,"92,8550",USD,"1392,82",USD,"1206,86","1,1541","-3,02","-2,00",'
    '"1201,84",71c6a81b\n'
    "14-05-2026,16:36,TELEPERFORMANCE SE,FR0000051807,EPA,XPAR,"
    '-18,"66,0000",EUR,"1188,00",EUR,"1188,00",,"0,00","-4,90","1183,10",e6a4\n'
)


def test_current_export_splits_the_charge_and_converts_it():
    """Both cost columns count, and an EUR charge lands on a USD trade."""
    pdd, tlp = degiro.parse_csv(ES_CURRENT_CSV).transactions
    assert (pdd.action, pdd.quantity, pdd.currency) == ("sell", 15, "USD")
    assert pdd.fee == round((3.02 + 2.00) * 1.1541, 4)
    # An EUR trade needs no conversion: the charge is already in its currency.
    assert (tlp.currency, tlp.fee) == ("EUR", 4.90)


def test_total_column_wins_over_the_parts():
    """An unrecognised cost column still reaches the cost basis via Total."""
    text = (
        "Fecha,Hora,Producto,ISIN,Bolsa,Centro,Número,Precio,,Valor local,,"
        "Valor EUR,Tipo de cambio,Recargo raro,Total EUR,ID Orden\n"
        "14-05-2026,16:36,TELEPERFORMANCE SE,FR0000051807,EPA,XPAR,"
        '-18,"66,0000",EUR,"1188,00",EUR,"1188,00",,"-4,90","1183,10",e6a4\n'
    )
    (sell,) = degiro.parse_csv(text).transactions
    assert sell.fee == 4.90


def test_zero_value_bookkeeping_pair_is_not_a_skip():
    """Tradeable/NON TRADEABLE transfers net to nothing — dropped silently."""
    text = (
        "Fecha,Hora,Producto,ISIN,Bolsa,Centro,Número,Precio,,Valor local,,"
        "Valor EUR,Tipo de cambio,Comisión AutoFX,Costes EUR,Total EUR,ID\n"
        "06-08-2026,09:48,ASML HOLDING - NON TRADEABLE,NL0010273215,DEG,,"
        '-1,"0,0000",EUR,"0,00",EUR,"0,00",,"0,00",,"0,00",-1\n'
        "06-08-2026,09:48,ASML HOLDING N.V.,NL0010273215,EAM,,"
        '1,"0,0000",EUR,"0,00",EUR,"0,00",,"0,00",,"0,00",-1\n'
    )
    result = degiro.parse_csv(text)
    assert (result.transactions, result.skipped) == ([], [])


def test_wrapped_product_name_is_not_a_broken_row():
    """DEGIRO wraps a long product name onto a line with no date and no ISIN."""
    text = (
        "Fecha,Hora,Producto,ISIN,Bolsa,Centro,Número,Precio,,Valor local,,"
        "Valor EUR,Tipo de cambio,Comisión AutoFX,Costes EUR,Total EUR,ID\n"
        '20-08-2024,21:40,"CHARTER COMMUNICATIONS, INC.",US16119P1084,NDQ,SOHO,'
        '-2,"349,2500",USD,"698,50",USD,"627,81","1,1126","-1,57","-2,00",'
        '"624,24",038d\n'
        ",,CLASS A,,,,,,,,,,,,,,\n"
    )
    result = degiro.parse_csv(text)
    assert result.skipped == []
    assert len(result.transactions) == 1


# A real DEGIRO row for shares leaving for another broker: priced at the day's
# market close, but with no order id, no execution venue and no charge.
TRANSFER_CSV = (
    "Fecha,Hora,Producto,ISIN,Bolsa de,Centro de ejecución,Número,Precio,,"
    "Valor local,,Valor EUR,Tipo de cambio,Comisión AutoFX,"
    "Costes de transacción y/o externos EUR,Total EUR,ID Orden\n"
    "18-07-2025,17:08,ASML HOLDING N.V.,NL0010273215,EAM,MESI,"
    '1,"633,9000",EUR,"-633,90",EUR,"-633,90",,"0,00","-4,90","-638,80",c0b9\n'
    "06-08-2026,00:00,ASML HOLDING N.V.,NL0010273215,EAM,,"
    '-1,"1465,8000",EUR,"1465,80",EUR,"1465,80",,"0,00",,"1465,80",\n'
)


def test_shares_leaving_for_another_broker_are_not_a_sale():
    """DEGIRO prints the move at the market price. Booking it as a sale would
    realize a gain nobody made — the missing order id says nobody traded."""
    buy, moved = degiro.parse_csv(TRANSFER_CSV).transactions
    assert buy.action == "buy"
    assert moved.action == "transfer_out"
    assert (moved.quantity, moved.price) == (1.0, 1465.8)


def test_a_transfer_realizes_no_gain():
    from stocks.portfolio import positions

    _, realized = positions.build(
        degiro.parse_csv(TRANSFER_CSV).transactions,
        to_base=lambda amount, currency, day: amount,
    )
    assert realized == []


def test_an_ordinary_sale_is_still_a_sale():
    """Same shape, one order id: a trade DEGIRO actually sent to a market."""
    text = TRANSFER_CSV.replace('"1465,80",\n', '"1465,80",7eb679c3\n')
    assert [t.action for t in degiro.parse_csv(text).transactions] == ["buy", "sell"]


def test_a_charge_means_somebody_traded():
    text = TRANSFER_CSV.replace('"1465,80",EUR,"1465,80",,"0,00",,', 
                                '"1465,80",EUR,"1465,80",,"0,00","-2,00",')
    assert [t.action for t in degiro.parse_csv(text).transactions] == ["buy", "sell"]


def test_an_export_without_an_order_id_column_reads_every_row_as_a_trade():
    """Older exports have no order-id column at all; absence of evidence there
    is not evidence that a whole statement is transfers."""
    text = (
        "Fecha,Hora,Producto,ISIN,Bolsa de,Centro de ejecución,Número,Precio,,"
        "Valor local,,Valor EUR,Tipo de cambio,Comisión AutoFX,Total EUR\n"
        "06-08-2026,00:00,ASML HOLDING N.V.,NL0010273215,EAM,,"
        '-1,"1465,8000",EUR,"1465,80",EUR,"1465,80",,"0,00","1465,80"\n'
    )
    (row,) = degiro.parse_csv(text).transactions
    assert row.action == "sell"


# A corporate action is two untraded rows at the same minute and value: the
# old holding out, the new one in. The listing move is a real export's
# (FISERV, NYSE to Nasdaq); the split and the ISIN change have its shape.
_CA_HEAD = TRANSFER_CSV.splitlines()[0] + "\n"
_NVDA_BUY = (
    "02-01-2024,15:30,NVIDIA CORP,US67066G1040,NDQ,XNAS,4,\"500,00\",USD,"
    '"-2000,00",USD,"-1840,00","1,0870","-0,50","-2,00","-1842,50",o1\n'
)


def _ca_row(isin: str, qty: int, price: str, value: str, *, exchange: str = "NDQ") -> str:
    sign = "" if qty < 0 else "-"
    return (
        f"10-06-2024,15:05,NVIDIA CORP,{isin},{exchange},,{qty},\"{price}\",USD,"
        f'"{sign}{value}",USD,"{sign}4450,00","1,0786","0,00",,"{sign}4450,00",\n'
    )


def test_a_split_printed_as_an_untraded_pair_imports_as_a_split():
    """Before, the halves did not pair: 4 shares split 10:1 kept the old lot
    and bought 36 more at the market, so the cost was counted twice."""
    from stocks.portfolio import positions

    out = _ca_row("US67066G1040", -4, "1200,00", "4800,00")
    text = _CA_HEAD + _NVDA_BUY + out + _ca_row(
        "US67066G1040", 40, "120,00", "4800,00"
    )
    txs = degiro.parse_csv(text).transactions
    assert [(t.action, t.quantity) for t in txs] == [("buy", 4), ("split", 10)]
    (held,), realized = positions.build(txs, to_base=lambda amount, currency, day: amount)
    # 2000 paid plus the 2.50 EUR charge at 1.087.
    assert (held.quantity, round(held.cost_native, 2)) == (40, 2002.72)
    assert realized == []


def test_an_isin_change_carries_the_holding_to_the_new_isin():
    """Before, the old ISIN stayed open for ever beside the new one."""
    from stocks.portfolio import positions

    out = _ca_row("US67066G1040", -4, "1200,00", "4800,00")
    text = _CA_HEAD + _NVDA_BUY + out + _ca_row(
        "US67066G1057", 1, "4800,00", "4800,00"
    )
    txs = degiro.parse_csv(text).transactions
    assert [(t.ticker, t.action, t.quantity) for t in txs][1:] == [
        ("US67066G1040", "merger_out", 0.25),
        ("US67066G1057", "merger_in", 0.25),
    ]
    assert txs[1].note.startswith("degiro NVIDIA CORP")
    (held,), realized = positions.build(txs, to_base=lambda amount, currency, day: amount)
    assert (held.ticker, held.quantity, round(held.cost_native, 2)) == (
        "US67066G1057", 1, 2002.72,
    )
    assert realized == []


def test_a_listing_move_still_nets_out_as_a_transfer():
    text = _CA_HEAD + _NVDA_BUY + _ca_row(
        "US67066G1040", -4, "1200,00", "4800,00", exchange="NSY"
    ) + _ca_row("US67066G1040", 4, "1200,00", "4800,00")
    actions = [t.action for t in degiro.parse_csv(text).transactions]
    assert actions == ["buy", "transfer_out", "transfer_in"]


def test_legs_of_different_worth_are_not_one_corporate_action():
    """Shares leaving for one broker while others arrive from another, the
    same minute, are two moves: only an equal valuation makes it one event."""
    out = _ca_row("US67066G1040", -4, "1200,00", "4800,00")
    text = _CA_HEAD + _NVDA_BUY + out + _ca_row(
        "US67066G1057", 1, "2400,00", "2400,00"
    ).replace('"-4450,00"', '"-2225,00"')
    actions = [t.action for t in degiro.parse_csv(text).transactions]
    assert actions == ["buy", "transfer_out", "transfer_in"]


def test_two_holdings_leaving_at_once_stay_transfers():
    """The real August export: several names out at 00:00, none in."""
    text = _CA_HEAD + _ca_row("US67066G1040", -4, "1200,00", "4800,00") + _ca_row(
        "US0378331005", -4, "1200,00", "4800,00"
    )
    actions = [t.action for t in degiro.parse_csv(text).transactions]
    assert actions == ["transfer_out", "transfer_out"]


def test_legs_worth_nothing_stay_transfers():
    """No value printed on either leg: nothing says they are one action."""
    out = _ca_row("US67066G1040", -4, "1200,00", "0,00").replace('"4450,00"', '"0,00"')
    into = _ca_row("US67066G1057", 1, "4800,00", "0,00").replace('"-4450,00"', '"0,00"')
    txs = degiro.parse_csv(_CA_HEAD + _NVDA_BUY + out + into).transactions
    assert [t.action for t in txs] == ["buy", "transfer_out", "transfer_in"]


# ------------------------------------------- books imported before the pairing
def _old_book(in_isin: str, in_qty: float, in_price: float) -> list[Transaction]:
    """What the importer booked before it paired the legs."""
    buy = degiro.parse_csv(_CA_HEAD + _NVDA_BUY).transactions[0]
    leg = Transaction(date="2024-06-10", ticker="US67066G1040", action="transfer_out",
                      quantity=4, price=1200.0, currency="USD", note="degiro NVIDIA CORP")
    came = Transaction(date="2024-06-10", ticker=in_isin, action="transfer_in",
                       quantity=in_qty, price=in_price, currency="USD",
                       note="degiro NVIDIA CORP")
    return [buy, leg, came]


def test_an_old_split_pair_is_healed_once(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many(_old_book("US67066G1040", 40, 120.0), db)
    done = heal.degiro_actions(db)
    assert done is not None and done.source == "doctor"
    assert [t.action for t in all_transactions(db)] == ["buy", "split"]
    [held] = _held(db)
    assert (held.quantity, round(held.cost_native, 2)) == (40, 2002.72)
    assert heal.degiro_actions(db) is None
    edits.undo(done.id, path=db)
    assert heal.degiro_actions(db) is None  # undone stays undone


def test_an_old_isin_change_pair_is_healed(tmp_path):
    db = tmp_path / "portfolio.db"
    add_many(_old_book("US67066G1057", 1, 4800.0), db)
    assert heal.degiro_actions(db) is not None
    [held] = _held(db)
    assert (held.ticker, held.quantity, round(held.cost_native, 2)) == (
        "US67066G1057", 1, 2002.72,
    )


def test_a_real_transfer_day_is_left_alone(tmp_path):
    db = tmp_path / "portfolio.db"
    book = _old_book("US67066G1040", 4, 1200.0)  # same count: a listing move
    add_many(book, db)
    assert heal.degiro_actions(db) is None
    assert [t.action for t in all_transactions(db)][1:] == ["transfer_out", "transfer_in"]


def test_reimporting_over_an_old_pair_does_not_split_twice():
    text = _CA_HEAD + _NVDA_BUY + _ca_row("US67066G1040", -4, "1200,00", "4800,00") + (
        _ca_row("US67066G1040", 40, "120,00", "4800,00")
    )
    prior = _old_book("US67066G1040", 40, 120.0)
    checked = validate.validate(degiro.parse_csv(text), prior, known=set(),
                                lookup=None, today=date(2026, 12, 1)).checked
    assert [(c.tx.action, c.duplicate) for c in checked] == [
        ("buy", True), ("split", True),
    ]


def _held(db):
    held, _ = positions.build(all_transactions(db), to_base=lambda a, c, d: a)
    return held


# --------------------------------------- a lone comma before three digits

_ES_HEAD = (
    "Fecha,Hora,Producto,ISIN,Bolsa de,Centro de ejecución,Número,Precio,,"
    "Valor local,,Valor,,Tipo de cambio,Costes de transacción,,Total,,ID Orden\n"
)
_EN_HEAD = (
    "Date,Time,Product,ISIN,Exchange,Venue,Quantity,Price,,Local value,,"
    "Value,,Exchange rate,Transaction costs,,Total,,Order ID\n"
)


def _only(text: str) -> tuple[float, float]:
    parsed = degiro.parse_csv(text)
    assert parsed.skipped == []
    (tx,) = parsed.transactions
    return tx.quantity, tx.price


def test_the_decimal_mark_is_what_the_files_numbers_prove():
    assert degiro.decimal_mark(["12,375", "-990,00"]) == ","
    assert degiro.decimal_mark(["1,200", "140.00"]) == "."
    assert degiro.decimal_mark(["1.234,56"]) == ","
    assert degiro.decimal_mark(["1,234,567"]) == "."
    # Three digits after the only separator read both ways: no proof.
    assert degiro.decimal_mark(["12,375", "80", "1.200"]) == ""
    assert degiro.decimal_mark(["990,00", "140.5"]) == ""
    assert degiro.decimal_mark(["02-02-2024", "IBERDROLA", ""]) == ""


def test_a_lone_comma_follows_the_mark_the_file_proves():
    assert degiro._num("12,375", ",") == 12.375
    assert degiro._num("12,375", ".") == 12375.0
    assert degiro._num("1,200", ".") == 1200.0
    assert degiro._num("12,375") == 12375.0  # no proof: the old guess
    assert degiro._num("1.200", ",") == 1200.0
    assert degiro._num("1.200", ".") == degiro._num("1.200") == 1.2
    assert degiro._num("1.234.567") == 1234567.0
    assert degiro._num("140.5", ",") == 140.5


def test_a_spanish_price_with_three_decimals_is_not_thousands():
    """Iberdrola at 12,375: eighty shares cost 990 euros, not 990,000."""
    row = ('02-02-2024,10:15,IBERDROLA,ES0144580Y14,MAD,XMAD,80,"12,375",EUR,'
           '"-990,00",EUR,"-990,00",EUR,,"-2,00",EUR,"-992,00",EUR,ab1\n')
    assert _only(_ES_HEAD + row) == (80.0, 12.375)


def test_a_spanish_file_with_no_local_value_still_reads_three_decimals():
    """Nothing on the row to check against: the other cells' commas say it."""
    head = "Fecha,Hora,Producto,ISIN,Número,Precio,,Valor,,Total,\n"
    row = ('02-02-2024,10:15,IBERDROLA,ES0144580Y14,80,"12,375",EUR,'
           '"-990,00",EUR,"-992,00",EUR\n')
    assert _only(head + row) == (80.0, 12.375)


def test_an_english_file_keeps_its_thousands():
    row = ('02-02-2024,10:15,NIPPON CO,JP3735400008,TSE,XTKS,"1,200","12,375",JPY,'
           '"-14,850,000.00",JPY,"-90,000.00",EUR,165.0,-2.00,EUR,"-90,002.00",EUR,ab1\n')
    assert _only(_EN_HEAD + row) == (1200.0, 12375.0)


def test_a_price_no_other_number_settles_is_settled_by_the_row():
    """Every amount whole: only quantity times price against the local value
    says which reading of 12,375 is the trade."""
    spanish = ("02-02-2024,10:15,IBERDROLA,ES0144580Y14,MAD,XMAD,80,\"12,375\",EUR,"
               "-990,EUR,-990,EUR,,-2,EUR,-992,EUR,ab1\n")
    english = ("02-02-2024,10:15,NIPPON CO,JP3735400008,TSE,XTKS,80,\"12,375\",JPY,"
               "-990000,JPY,-6000,EUR,165,-2,EUR,-6002,EUR,ab1\n")
    assert _only(_ES_HEAD + spanish) == (80.0, 12.375)
    assert _only(_EN_HEAD + english) == (80.0, 12375.0)


def test_a_row_neither_reading_explains_is_still_refused():
    row = ('02-02-2024,10:15,IBERDROLA,ES0144580Y14,MAD,XMAD,80,"12,375",EUR,'
           '"-5000,00",EUR,"-5000,00",EUR,,"-2,00",EUR,"-5002,00",EUR,ab1\n')
    parsed = degiro.parse_csv(_ES_HEAD + row)
    assert parsed.transactions == []
    assert "row inconsistent" in parsed.skipped[0]["reason"]
