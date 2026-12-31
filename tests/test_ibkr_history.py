"""IBKR "Transaction History" report: one flat section, base-currency amounts."""

from __future__ import annotations

import pytest

from stocks.chat import knowledge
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


def test_a_history_the_parser_read_is_never_handed_to_the_model(monkeypatch):
    """The conversions it drops and the report's own preamble are lines no row
    or skip answers for, so the read never counted as complete: the model was
    asked, booked each withholding as a fee of its own in the wrong currency,
    and won on row count."""
    from stocks.portfolio import llm_map
    from stocks.portfolio.ledger import Transaction
    from stocks.portfolio.statement import ParseResult

    text = _history(
        "2025-03-14,U***1,KO(US1912161007) Dividendo en efectivo USD 0.50 por "
        "acción,Dividend,KO,-,-,-,4.60,-,4.60",
        "2025-03-14,U***1,KO(US1912161007) Dividendo en efectivo USD 0.50 por "
        "acción - US Impuestos,Foreign Tax Withholding,KO,-,-,-,-0.69,-,-0.69",
        "2025-03-11,U***1,Forex: -250 EUR.USD,Forex Trade Component,EUR.USD,"
        "-250,1.05,USD,-0.4,-,-0.4",
        "2025-03-10,U***1,Transferencia,Deposit,-,-,-,-,300,-,300",
    )
    made_up = [
        Transaction("2025-03-14", "KO", "dividend", 0, 4.6, "USD"),
        Transaction("2025-03-14", "KO", "fee", 0, 0.69, "USD"),
        Transaction("2025-03-11", "EUR.USD", "fee", 0, 0.4, "USD"),
    ]
    asked = []

    def model(*args, **_):
        asked.append(args)
        return llm_map.Extraction(
            ParseResult(transactions=made_up), kind=llm_map.KIND_TRADES)

    monkeypatch.setattr(autodetect, "_model_read", model)
    found = autodetect.read("history.csv", text.encode(), object(), "k")
    assert found.platform == "ibkr"
    assert asked == []
    paid, = found.result.transactions
    assert (paid.action, paid.price, paid.fee, paid.currency) == (
        "dividend", 4.6, 0.69, "EUR")


def test_a_history_with_nothing_to_book_is_not_handed_to_the_model(monkeypatch):
    """Conversions and a deposit only: the answer is the deposit's own reason,
    not whatever a free-form reader makes of the exchange rates."""
    text = _history(
        "2025-03-11,U***1,Forex: -250 EUR.USD,Forex Trade Component,EUR.USD,"
        "-250,1.05,USD,-0.4,-,-0.4",
        "2025-03-10,U***1,Transferencia,Deposit,-,-,-,-,300,-,300",
    )
    asked = []
    monkeypatch.setattr(autodetect, "_model_read", lambda *a, **_: asked.append(a))
    found = autodetect.read("history.csv", text.encode(), object(), "k")
    assert found.platform == "ibkr"
    assert asked == []
    assert found.result.transactions == []
    assert [s["type"] for s in found.result.skipped] == ["deposit"]


def test_the_import_doc_sends_a_semicolon_file_back_to_ibkr():
    """Prod eval 2026-12-25: the answer had the reader replace every ";" by
    hand in a file Excel had already saved again. Its decimals may be commas
    too, so when the app refuses it the way out is a fresh export."""
    text = " ".join(p.text for p in knowledge.passages() if p.doc == "importing")
    assert "comma-only" not in text
    assert "never replace the semicolons by hand" in text


def test_activity_statement_is_unaffected():
    assert not ibkr.parse_csv(
        "Statement,Header,Field Name,Field Value\nStatement,Data,X,Y\n"
    ).transactions


# --- the 2026-12 incident: what a Transaction History import must never do ---

HEAD = (
    "Statement,Header,Nombre del campo,Valor del campo\n"
    "Statement,Data,Title,Transaction History\n"
    "Summary,Header,Nombre del campo,Valor del campo\n"
    "Summary,Data,{base_key},{base}\n"
    "Transaction History,Header,Date,Account,Description,Transaction Type,"
    "Symbol,Quantity,Price,Price Currency,Gross Amount,Commission,Net Amount\n"
)


def _history(*rows: str, base: str = "EUR", base_key: str = "Divisa base") -> str:
    head = HEAD.format(base=base, base_key=base_key)
    return head + "".join(f"Transaction History,Data,{r}\n" for r in rows)


def test_a_file_of_only_conversions_imports_nothing():
    """83 Forex rows once became 83 fees (and ~85 € of cost) through the model."""
    forex = [
        f"2026-11-{d:02d},U***1,Forex: -{d} EUR.USD,Forex Trade Component,"
        f"EUR.USD,-{d},1.09,USD,-0.5,-,-0.5"
        for d in range(1, 21)
    ]
    r = ibkr.parse_csv(_history(*forex))
    assert r.transactions == []
    assert r.skipped == []  # dropped as noise, not listed as problems


def test_other_fee_is_a_fee_in_the_base_currency():
    r = ibkr.parse_csv(_history(
        "2026-10-13,U***1,PDD market data,Other Fee,PDD,-,-,-,-,-,-0.27,-,-0.27",
    ))
    (fee,) = r.transactions
    assert (fee.action, fee.ticker, fee.price, fee.currency) == (
        "fee", "PDD", 0.27, "EUR"
    )


def test_unreadable_rows_are_listed_never_guessed():
    r = ibkr.parse_csv(_history(
        # a fee that is a credit, a dividend with no symbol, a zero-size trade
        "2026-10-13,U***1,odd,Other Fee,PDD,-,-,-,-,-,0.27,-,0.27",
        "2026-10-14,U***1,odd,Dividend,-,-,-,-,-,-,2.00,-,2.00",
        "2026-10-15,U***1,odd,Buy,NVDA,0,129.99,USD,0,0,0,0,0",
    ))
    assert r.transactions == []
    assert len(r.skipped) == 3


def test_base_currency_follows_the_summary_in_either_language():
    row = "2026-10-01,U***1,NVDA dividend,Dividend,NVDA,-,-,-,-,-,2.00,-,2.00"
    es = ibkr.parse_csv(_history(row, base="USD", base_key="Divisa base"))
    en = ibkr.parse_csv(_history(row, base="USD", base_key="Base Currency"))
    assert es.transactions[0].currency == en.transactions[0].currency == "USD"
    eur = ibkr.parse_csv(_history(row))
    assert eur.transactions[0].currency == "EUR"


def test_withholding_is_listed_and_paired_onto_its_dividend():
    r = ibkr.parse_csv(HISTORY)
    assert [s["type"] for s in r.skipped if s["type"] == "withholding tax"]
    (div,) = [t for t in r.transactions if t.action == "dividend"]
    assert div.fee == 0.30 and div.price == 2.00


def test_a_history_missing_its_columns_is_refused_not_misread():
    bad = (
        "Transaction History,Header,Date,Description\n"
        "Transaction History,Data,2026-10-01,whatever\n"
    )
    r = ibkr.parse_csv(
        "Statement,Data,Title,Transaction History\n" + bad
    )
    assert r.transactions == []
    assert r.skipped


def test_mojibake_in_a_description_is_repaired_and_clean_text_is_kept():
    from stocks.portfolio import ibkr_history

    assert ibkr_history._repair("ElectrÃ³nica") == "Electrónica"
    assert ibkr_history._repair("Electrónica") == "Electrónica"
    assert ibkr_history._repair("plain ascii") == "plain ascii"


def test_money_reads_scientific_notation_and_dashes():
    from stocks.portfolio import ibkr_history

    assert ibkr_history.money("-1.30E-05") == -1.3e-05
    assert ibkr_history.money("1,234.50") == 1234.5
    assert ibkr_history.money("-") == 0.0


# --- imported twice, or on top of a book that was patched by hand ---


def _prior(*rows):
    from stocks.portfolio.ledger import Transaction

    return [
        Transaction(
            id=i, date=d, ticker=t, action=a, quantity=q, price=p,
            currency=c, fee=f, note=n,
        )
        for i, (d, t, a, q, p, c, f, n) in enumerate(rows, start=1)
    ]


def test_importing_the_same_history_twice_adds_nothing_the_second_time():
    from stocks.portfolio import validate

    first = validate.validate(ibkr.parse_csv(HISTORY), [])
    booked = list(first.fresh)
    assert booked
    again = validate.validate(ibkr.parse_csv(HISTORY), booked)
    assert again.fresh == []
    assert len(again.duplicates) == len(booked)


def test_buys_relabelled_as_transfers_are_not_bought_again():
    """Incident: 7 buys became `transfer_in`; the next import re-booked them."""
    from stocks.portfolio import validate

    prior = _prior(
        ("2026-12-09", "NVDA", "transfer_in", 7, 129.99, "USD", 0.0, "ibkr"),
        ("2026-07-30", "NVDA", "transfer_in", 4, 192.156, "USD", 0.0, "ibkr"),
    )
    v = validate.validate(ibkr.parse_csv(HISTORY), prior)
    bought = [t for t in v.fresh if t.action == "buy" and t.ticker == "NVDA"]
    assert bought == []


def test_a_sale_beyond_what_the_book_holds_stays_rejected():
    """Incident: NOW showed 3 fewer shares; the 3-share sale must not be forced."""
    from stocks.portfolio import validate

    prior = _prior(("2026-01-05", "NOW", "buy", 30, 900.0, "USD", 0.0, ""))
    sale = ibkr.parse_csv(_history(
        "2026-08-24,U***1,SERVICENOW,Sell,NOW,-33,950,USD,31350,-1,31349"
    ))
    v = validate.validate(sale, prior)
    assert v.fresh == []
    assert len(v.rejected) == 1


# --- an account whose report IBKR writes in Spanish -------------------------
# The names are IBKR's translation of the English headers; no real Spanish
# file has been seen, so these pin the aliases, not a captured sample.

ES = (
    "Statement,Header,Nombre del campo,Valor del campo\n"
    "Summary,Data,Divisa base,EUR\n"
    "Historial de transacciones,Header,Fecha,Cuenta,Descripción,"
    "Tipo de transacción,Símbolo,Cantidad,Precio,Divisa del precio,"
    "Importe bruto,Comisión,Importe neto\n"
    "Historial de transacciones,Data,2026-12-09,U***1,NVIDIA CORP,Compra,"
    "NVDA,7,129.99,USD,-835.31574,-0.918019278,-836.2337593\n"
    "Historial de transacciones,Data,2026-12-08,U***1,X EUR,Venta,XEON,-6,"
    "151.025,EUR,906.15,-3,903.15\n"
    "Historial de transacciones,Data,2026-12-09,U***1,Forex,"
    "Componente de operación de divisas,EUR.USD,-836.28,1.08788,USD,-1.1,-,-1.1\n"
    "Historial de transacciones,Data,2026-11-20,U***1,Transferencia,Depósito,"
    "-,-,-,-,1000.44,-,1000.44\n"
    "Historial de transacciones,Data,2026-10-13,U***1,custodia,Otra comisión,"
    "PDD,-,-,-,-,-,-0.27\n"
    "Historial de transacciones,Data,2026-10-14,U***1,algo nuevo,Tipo nuevo,"
    "PDD,-,-,-,-,-,-5.00\n"
)


def test_a_spanish_report_reads_like_the_english_one():
    r = ibkr.parse_csv(ES)
    by = {(t.date, t.ticker, t.action): t for t in r.transactions}
    assert by[("2026-12-09", "NVDA", "buy")].quantity == 7
    assert by[("2026-12-08", "XEON", "sell")].quantity == 6
    assert by[("2026-10-13", "PDD", "fee")].price == 0.27
    assert len(r.transactions) == 3


def test_spanish_conversions_are_dropped_and_cash_is_listed():
    r = ibkr.parse_csv(ES)
    assert not [t for t in r.transactions if "." in t.ticker]
    assert [s["type"] for s in r.skipped if s["type"] == "deposit"]
    # dropped as noise, not listed as a row the user has to look at
    assert not [s for s in r.skipped if "divisas" in s["type"]]


def test_a_transaction_type_nobody_listed_is_shown_never_booked():
    """Unknown words must not turn into fees: that is how the incident began."""
    r = ibkr.parse_csv(ES)
    assert not [t for t in r.transactions if t.ticker == "PDD" and t.price == 5]
    assert [s for s in r.skipped if "tipo nuevo" in s["type"]]


def test_a_spanish_report_is_claimed_without_the_model():
    assert autodetect.detect("historial.csv", ES.encode()).platform == "ibkr"


def test_a_table_with_the_columns_is_found_under_any_section_title():
    text = ES.replace("Historial de transacciones", "Movimientos")
    assert ibkr.parse_csv(text).transactions[0].ticker == "NVDA"


def test_the_activity_statement_trades_table_is_not_taken_for_a_history():
    from stocks.portfolio import ibkr_history

    trades = (
        "Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,"
        "Date/Time,Quantity,T. Price,Proceeds,Comm/Fee\n"
        "Trades,Data,Order,Stocks,USD,NVDA,2026-12-09,7,129.99,-910,-1\n"
    )
    assert not ibkr_history.is_history(trades)


# --- shapes a file can arrive in --------------------------------------------


def test_a_gross_of_zero_keeps_the_commission_as_printed():
    r = ibkr.parse_csv(_history(
        "2026-12-09,U***1,NVIDIA,Buy,NVDA,7,129.99,USD,0,-1.5,-1.5"
    ))
    assert r.transactions[0].fee == 1.5


def test_a_negative_dividend_is_a_reversal_listed_not_booked():
    r = ibkr.parse_csv(_history(
        "2026-10-01,U***1,NVDA reversal,Dividend,NVDA,-,-,-,-,-,-2.00,-,-2.00"
    ))
    assert r.transactions == []
    assert len(r.skipped) == 1


def test_a_reversal_cancels_the_payment_it_takes_back():
    """Paid 2.00, taken back, paid again as 1.90: only the last one counts."""
    r = ibkr.parse_csv(_history(
        "2026-09-28,U***1,NVDA dividend,Dividend,NVDA,-,-,-,-,-,2.00,-,2.00",
        "2026-10-01,U***1,NVDA reversal,Dividend,NVDA,-,-,-,-,-,-2.00,-,-2.00",
        "2026-10-01,U***1,NVDA dividend,Dividend,NVDA,-,-,-,-,-,1.90,-,1.90",
    ))
    assert [(t.date, t.price) for t in r.transactions] == [("2026-10-01", 1.9)]
    assert [s["reason"] for s in r.skipped] == [ibkr.REVERSAL_NETTED]


def test_a_withholding_with_no_dividend_stays_listed_and_books_nothing():
    r = ibkr.parse_csv(_history(
        "2026-10-01,U***1,NVDA tax,Foreign Tax Withholding,NVDA,-,-,-,-,-,-0.30,-,-0.30"
    ))
    assert r.transactions == []
    assert [s["type"] for s in r.skipped] == ["withholding tax"]


def test_two_dividends_the_same_day_each_take_their_own_withholding():
    r = ibkr.parse_csv(_history(
        "2026-10-01,U***1,A div,Dividend,AAA,-,-,-,-,-,10.00,-,10.00",
        "2026-10-01,U***1,B div,Dividend,BBB,-,-,-,-,-,20.00,-,20.00",
        "2026-10-01,U***1,A tax,Foreign Tax Withholding,AAA,-,-,-,-,-,-1.50,-,-1.50",
        "2026-10-01,U***1,B tax,Foreign Tax Withholding,BBB,-,-,-,-,-,-3.00,-,-3.00",
    ))
    fees = {t.ticker: t.fee for t in r.transactions}
    assert fees == {"AAA": 1.5, "BBB": 3.0}


def test_a_byte_order_mark_and_windows_line_endings_still_parse():
    text = "﻿" + HISTORY.replace("\n", "\r\n")
    assert len(ibkr.parse_csv(text).transactions) == 4


def test_an_empty_file_and_a_header_only_file_import_nothing():
    for text in ("", HEAD.format(base="EUR", base_key="Divisa base")):
        r = ibkr.parse_csv(text)
        assert r.transactions == []


# --- the duplicate checks at their edges ------------------------------------


def test_a_bare_symbol_takes_the_listing_only_when_it_is_unambiguous():
    from stocks.portfolio import validate

    sale = ibkr.parse_csv(_history(
        "2026-12-08,U***1,X EUR,Sell,XEON,-6,151.025,EUR,906.15,-3,903.15"
    ))
    one = _prior(("2026-01-02", "XEON.DE", "buy", 70, 150.0, "EUR", 0.0, ""))
    two = one + _prior(("2026-01-02", "XEON.MI", "buy", 5, 150.0, "EUR", 0.0, ""))
    assert validate.validate(sale, one).fresh[0].ticker == "XEON.DE"
    assert [c.tx.ticker for c in validate.validate(sale, two).checked] == ["XEON"]


def test_a_symbol_already_held_bare_is_left_alone():
    from stocks.portfolio import validate

    buy = ibkr.parse_csv(_history(
        "2026-12-09,U***1,NVIDIA,Buy,NVDA,7,129.99,USD,-835.3,-1,-836.3"
    ))
    prior = _prior(
        ("2026-01-02", "NVDA", "buy", 10, 100.0, "USD", 0.0, ""),
        ("2026-01-03", "NVDA.MI", "buy", 1, 100.0, "EUR", 0.0, ""),
    )
    assert validate.validate(buy, prior).fresh[0].ticker == "NVDA"


def test_a_transfer_in_of_another_size_or_day_does_not_hide_a_buy():
    from stocks.portfolio import validate

    buy = ibkr.parse_csv(_history(
        "2026-12-09,U***1,NVIDIA,Buy,NVDA,7,129.99,USD,-835.3,-1,-836.3"
    ))
    for row in (
        ("2026-12-09", "NVDA", "transfer_in", 6, 129.99, "USD", 0.0, "x"),
        ("2026-12-08", "NVDA", "transfer_in", 7, 129.99, "USD", 0.0, "x"),
        ("2026-12-09", "AMD", "transfer_in", 7, 129.99, "USD", 0.0, "x"),
    ):
        v = validate.validate(buy, _prior(row))
        assert [t.action for t in v.fresh] == ["buy"], row


@pytest.mark.xfail(
    strict=True,
    reason="validate treats a repeat inside one batch as a re-read page (built "
    "for LLM-mapped PDFs); a structured IBKR report can list two identical fills",
)
def test_two_real_fills_of_the_same_size_in_one_file_are_both_kept():
    from stocks.portfolio import validate

    two = ibkr.parse_csv(_history(
        "2026-12-09,U***1,NVIDIA,Buy,NVDA,5,129.99,USD,-650,-1,-651",
        "2026-12-09,U***1,NVIDIA,Buy,NVDA,5,129.99,USD,-650,-1,-651",
    ))
    assert len(validate.validate(two, []).fresh) == 2


def test_a_history_that_left_out_only_cash_and_applied_tax_is_not_a_failure():
    """Every trade read, and beside them only rows with nothing to do: it was
    filed as a failed import, so the account was flagged for no reason."""
    from stocks.portfolio import diagnostics
    from stocks.web.tx_text import skip_reason

    text = HISTORY + (
        "Transaction History,Data,2026-11-21,U***1,FX Translations P&L,"
        "Adjustment,-,-,-,-,1.5,-,1.5\n"
        "Transaction History,Data,2026-11-22,U***1,Funds,Withdrawal,-,-,-,-,"
        "-50,-,-50\n"
        "Transaction History,Data,2026-11-23,U***1,Interest,Credit Interest,"
        "-,-,-,-,0.75,-,0.75\n"
    )
    result = ibkr.parse_csv(text)
    assert {s["type"] for s in result.skipped} == {
        "adjustment", "deposit", "withdrawal", "credit interest", "withholding tax"}
    # Each is named in the reader's language, with no step left for them.
    for row in result.skipped:
        stem, by_hand = skip_reason(row["reason"])
        assert stem and not by_hand, row["reason"]
    fp = diagnostics.fingerprint("ibkr", "h.csv", text.encode(), result)
    assert fp["routine"] == fp["skipped"] == 5
    assert not diagnostics.failed(fp)


def test_a_history_with_a_tax_left_to_set_by_hand_is_still_a_failure():
    from stocks.portfolio import diagnostics

    text = HISTORY + (
        "Transaction History,Data,2026-10-05,U***1,KO(US1912161007) Dividendo "
        "en efectivo - US Impuestos,Foreign Tax Withholding,KO,-,-,-,-0.40,-,"
        "-0.40\n"
    )
    result = ibkr.parse_csv(text)
    assert diagnostics.failed(
        diagnostics.fingerprint("ibkr", "h.csv", text.encode(), result))
