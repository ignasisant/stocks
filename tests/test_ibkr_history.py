"""IBKR "Transaction History" report: one flat section, base-currency amounts."""

from __future__ import annotations

from stocks.portfolio import autodetect, ibkr

HISTORY = (
    "Statement,Header,Nombre del campo,Valor del campo\n"
    "Statement,Data,Title,Transaction History\n"
    "Summary,Header,Nombre del campo,Valor del campo\n"
    "Summary,Data,Divisa base,EUR\n"
    "Transaction History,Header,Date,Account,Description,Transaction Type,"
    "Symbol,Quantity,Price,Price Currency,Gross Amount,Commission,Net Amount\n"
    "Transaction History,Data,2026-12-09,U***1,NVIDIA CORP,Buy,NVDA,7,129.99,"
    "USD,-835.31574,-0.918019278,-836.2337593\n"
    "Transaction History,Data,2026-12-08,U***1,X EUR OVERNIGHT,Sell,XEON,-6,"
    "151.025,EUR,906.15,-3,903.15\n"
    # An amount IBKR prints in scientific notation.
    "Transaction History,Data,2026-07-30,U***1,NVIDIA CORP,Buy,NVDA,4,192.156,"
    "USD,-833.43,-1.30E-05,-833.43\n"
    # A conversion: five of these per trade, none an event in a position.
    "Transaction History,Data,2026-12-09,U***1,Forex: -836.28 EUR.USD,"
    "Forex Trade Component,EUR.USD,-836.28,1.08788,USD,-1.109041,-,-1.109041\n"
    "Transaction History,Data,2026-11-20,U***1,Transferencia de Fondos "
    "ElectrÃ³nica,Deposit,-,-,-,-,1000.44,-,1000.44\n"
    "Transaction History,Data,2026-10-01,U***1,NVDA(US67066G1040) Dividendo "
    "en efectivo USD 0.25 por acción,Dividend,NVDA,-,-,-,2.00,-,2.00\n"
    "Transaction History,Data,2026-10-01,U***1,NVDA(US67066G1040) Dividendo "
    "en efectivo USD 0.25 por acción - US Impuestos,Foreign Tax Withholding,"
    "NVDA,-,-,-,-0.30,-,-0.30\n"
)


def test_history_imports_trades_dividends_and_nothing_invented():
    r = ibkr.parse_csv(HISTORY)
    by = {(t.date, t.ticker, t.action): t for t in r.transactions}
    assert len(r.transactions) == 4
    nvda = by[("2026-12-09", "NVDA", "buy")]
    assert (nvda.quantity, nvda.price, nvda.currency) == (7, 129.99, "USD")
    assert by[("2026-12-08", "XEON", "sell")].quantity == 6
    # No conversion row became a fee on EUR.USD.
    assert not [t for t in r.transactions if "." in t.ticker]
    assert not [t for t in r.transactions if t.action == "fee"]


def test_commission_comes_back_to_the_trade_currency():
    """The report prints it in EUR; the ledger keeps it in the trade's USD."""
    nvda = next(
        t for t in ibkr.parse_csv(HISTORY).transactions if t.date == "2026-12-09"
    )
    assert abs(nvda.fee - 1.0) < 1e-3


def test_scientific_notation_does_not_drop_the_row():
    r = ibkr.parse_csv(HISTORY)
    assert any(t.date == "2026-07-30" and t.ticker == "NVDA" for t in r.transactions)
    assert not [s for s in r.skipped if s["type"] == "buy"]


def test_dividend_is_in_the_base_currency_with_its_withholding_as_fee():
    div = next(t for t in ibkr.parse_csv(HISTORY).transactions if t.action == "dividend")
    assert (div.price, div.currency, round(div.fee, 2)) == (2.0, "EUR", 0.3)


def test_cash_movements_are_listed_not_imported():
    kinds = {s["type"] for s in ibkr.parse_csv(HISTORY).skipped}
    assert "deposit" in kinds


def test_history_is_claimed_by_the_ibkr_parser_without_the_model():
    found = autodetect.detect("history.csv", HISTORY.encode())
    assert found is not None and found.platform == "ibkr"
    assert len(found.result.transactions) == 4


def test_activity_statement_is_unaffected():
    assert not ibkr.parse_csv(
        "Statement,Header,Field Name,Field Value\nStatement,Data,X,Y\n"
    ).transactions
