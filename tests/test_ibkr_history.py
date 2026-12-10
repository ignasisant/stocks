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
