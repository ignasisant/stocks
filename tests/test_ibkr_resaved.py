"""IBKR reports saved again by a spreadsheet: ";" between the cells, and maybe
"125,00" in them. A number that cannot be read for certain is never booked."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable

import pytest

from stocks.api.routes.import_statement.upload import _unreadable
from stocks.portfolio import autodetect, diagnostics, ibkr
from stocks.web import tx_text
from tests.test_ibkr import IBKR_CSV, IBKR_ES_CSV
from tests.test_ibkr_history import ES, HISTORY

_DECIMAL = re.compile(r"[+-]?\d*\.\d+(E[+-]?\d+)?")


def same(cell: str) -> str:
    return cell


def comma(cell: str) -> str:
    return cell.replace(".", ",") if _DECIMAL.fullmatch(cell) else cell


def lost(cell: str) -> str:
    """Excel on an es-ES machine reads "151.025" as a grouped 151025."""
    return cell.replace(".", "") if re.fullmatch(r"-?[1-9]\d{0,2}\.\d{3}", cell) else cell


def dayfirst(cell: str) -> str:
    iso = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", cell)
    return f"{iso[3]}/{iso[2]}/{iso[1]}" if iso else comma(cell)


def resave(text: str, cell: Callable[[str], str] = comma, sep: str = ";") -> str:
    out = io.StringIO()
    csv.writer(out, delimiter=sep, lineterminator="\n").writerows(
        [cell(c) for c in row] for row in csv.reader(io.StringIO(text))
    )
    return out.getvalue()


def read(text: str, prefer: str | None = None) -> autodetect.Detected:
    return autodetect.read("report.csv", text.encode(), prefer=prefer)


def trades(*rows: str) -> str:
    return (
        "Trades;Header;DataDiscriminator;Asset Category;Currency;Symbol;"
        "Date/Time;Quantity;T. Price;Proceeds;Comm/Fee\n"
        + "".join(f"Trades;Data;Order;Stocks;USD;{r}\n" for r in rows)
    )


def history(*rows: str, base: str = "EUR") -> str:
    return (
        f"Statement;Header;Field Name;Field Value\nSummary;Data;Base Currency;{base}\n"
        "Transaction History;Header;Date;Description;Transaction Type;Symbol;"
        "Quantity;Price;Price Currency;Gross Amount;Commission;Net Amount\n"
        + "".join(f"Transaction History;Data;{r}\n" for r in rows)
    )


REPORTS = [IBKR_CSV, IBKR_ES_CSV, HISTORY, ES]


# ------------------------------------------------ the same rows as the original


@pytest.mark.parametrize("sep", [";", "\t"])
@pytest.mark.parametrize("cell", [same, comma])
@pytest.mark.parametrize("text", REPORTS)
def test_a_resaved_report_reads_like_the_original(text, cell, sep):
    original = ibkr.parse_csv(text)
    resaved = ibkr.parse_csv(resave(text, cell, sep))
    assert original.transactions
    assert resaved.transactions == original.transactions
    assert resaved.skipped == original.skipped


@pytest.mark.parametrize("prefer", [None, "ibkr"])
@pytest.mark.parametrize("text", REPORTS)
def test_the_ibkr_parser_keeps_a_resaved_report(text, prefer):
    found = read(resave(text), prefer)
    assert found.platform == "ibkr"
    assert found.result.transactions == ibkr.parse_csv(text).transactions


def test_the_model_is_not_asked_about_a_resaved_report(monkeypatch):
    """It would find the rows the parser left out, outnumber it and win."""
    def asked(*_, **__):
        raise AssertionError("the model was asked")

    monkeypatch.setattr(autodetect, "_model_read", asked)
    for text in (resave(HISTORY, lost), trades("AAA;2024-01-03;1,234;100;-123,400;-1")):
        assert autodetect.read(
            "report.csv", text.encode(), object(), "key").platform == "ibkr"


# ------------------------------------------------------------- "1,234" and kin


def test_an_ambiguous_quantity_follows_the_rest_of_the_file():
    fractional = trades("AAA;2024-01-03;1,234;125,50;-154,87;-1,02")
    thousands = trades("AAA;2024-01-03;1,234;125.50;-154867.00;-1.02")
    assert ibkr.parse_csv(fractional).transactions[0].quantity == 1.234
    assert ibkr.parse_csv(thousands).transactions[0].quantity == 1234


def test_both_marks_in_one_number_are_told_apart():
    (t,) = ibkr.parse_csv(
        trades("AAA;2024-01-03;10;1.234,50;-12.345,00;-1,00")).transactions
    assert t.price == 1234.5


@pytest.mark.parametrize(("text", "why"), [
    (trades("AAA;2024-01-03;10;125,50;-1255.00;-1"), "both decimal commas"),
    (trades("AAA;2024-01-03;1,234;100;-123,400;-1"), "decimals or thousands"),
    (history("2024-01-03;A;Buy;AAA;10;125,50;EUR;-1255.00;-1;-1256"),
     "both decimal commas"),
    (history("2024-01-03;A;Buy;AAA;1,234;100;EUR;-123,400;-1;-124,400"),
     "decimals or thousands"),
])
def test_a_file_whose_decimals_cannot_be_told_is_refused_by_every_reader(text, why):
    for prefer in (None, "ibkr"):
        found = read(text, prefer)
        assert found.platform == "ibkr" and not found.result.transactions
        (skip,) = found.result.skipped
        assert skip["type"] == "header" and why in skip["reason"]
        assert "without opening it in Excel" in skip["reason"]
        # The page and the chat both say it in the reader's language, and the
        # failure is filed under IBKR.
        assert _unreadable(found) is None
        assert "sin abrirlo" in tx_text.skip_text(skip["reason"], "es")
        assert diagnostics.attributed(
            "ibkr", "report.csv", text.encode(), found.result) == ("ibkr", "")


# ------------------------------------- numbers the spreadsheet already destroyed


def test_a_price_that_lost_its_point_is_listed_not_booked():
    # XEON at 151.025 comes back as 151025; its total still says 906.15.
    found = read(resave(HISTORY, lost))
    assert found.platform == "ibkr"
    assert "XEON" not in {t.ticker for t in found.result.transactions}
    (skip,) = [s for s in found.result.skipped if s["ticker"] == "XEON"]
    assert "inconsistent" in skip["reason"]


def test_a_foreign_currency_price_that_lost_its_point_is_listed():
    # 192.156 USD against a total in EUR: a thousand times off is no exchange rate.
    found = read(resave(HISTORY, lost))
    assert "2026-07-30" not in {t.date for t in found.result.transactions}
    assert any(s["date"] == "2026-07-30" for s in found.result.skipped)


def test_a_statement_whose_only_trade_does_not_add_up_goes_to_no_other_reader():
    found = read(trades("AAA;2024-01-03;1;125.50;-125500.00;-1.02"))
    assert found.platform == "ibkr" and not found.result.transactions
    assert "inconsistent" in found.result.skipped[0]["reason"]


@pytest.mark.parametrize("text", [
    trades("AAA;2024-01-03;4;192156;-768624;-1.02"),
    history("2024-01-03;A;Buy;AAA;4;192156;EUR;-768624;-1.02;-769644"),
    history("2024-01-03;A;Buy;AAA;4;192156;USD;-700123;-1.02;-701143"),
    trades("AAA;2024-01-03;1234;100.5;-124017;-1.02"),
])
def test_a_price_and_total_that_lost_their_points_together_are_listed(text):
    # 4 x 192.156 = 768.624 still adds up a thousand times too big.
    found = read(text)
    assert found.platform == "ibkr" and not found.result.transactions
    assert "decimal point" in found.result.skipped[0]["reason"]


def test_a_large_round_trade_with_its_total_intact_is_booked():
    (t,) = ibkr.parse_csv(
        trades("AAA;2024-01-03;1500;12.35;-18525.00;-1.02")).transactions
    assert (t.quantity, t.price) == (1500, 12.35)


def test_the_balance_does_not_stand_in_for_refused_trades():
    # Imported as holdings, the clean export would then buy them all again.
    r = ibkr.parse_csv(
        'Statement;Header;Field Name;Field Value\n'
        "Statement;Data;Period;January 31, 2024\n"
        + trades("AAA;2024-01-03;1;125.50;-125500.00;-1.02")
        + "Open Positions;Header;DataDiscriminator;Asset Category;Currency;Symbol;"
        "Quantity;Cost Price;Cost Basis\n"
        "Open Positions;Data;Summary;Stocks;USD;AAA;10;125.50;1255.00\n")
    assert not r.transactions
    assert [s["type"] for s in r.skipped] == ["Stocks", "open positions"]


def test_a_trade_with_no_total_to_check_is_listed():
    r = ibkr.parse_csv(trades("AAA;2024-01-03;10;125.50;;-1.02"))
    assert not r.transactions and "no total" in r.skipped[0]["reason"]


def test_a_fee_or_dividend_that_lost_its_point_is_listed():
    fee = ibkr.parse_csv(trades("AAA;2024-01-03;10;125.50;-1255.00;-1018"))
    assert not fee.transactions and "decimal point" in fee.skipped[0]["reason"]
    paid = ibkr.parse_csv(history(
        "2024-01-03;A;Dividend;AAA;-;-;-;2405;-;2405",
        "2024-01-04;A;Dividend;AAA;-;-;-;2.40;-;2.40"))
    assert [t.price for t in paid.transactions] == [2.4]


def test_a_withholding_that_lost_its_point_is_not_put_on_the_dividend():
    r = ibkr.parse_csv(history(
        "2024-01-04;A;Dividend;AAA;-;-;-;12.40;-;12.40",
        "2024-01-04;A;Foreign Tax Withholding;AAA;-;-;-;-1234;-;-1234"))
    assert [t.fee for t in r.transactions] == [0.0]
    assert "decimal point" in r.skipped[0]["reason"]


def test_ibkrs_own_file_keeps_its_own_rules():
    # Commas between the cells: nothing was saved again, nothing extra is asked.
    r = ibkr.parse_csv(
        trades("AAA;2024-01-03;1;1250;-99;-1018",
               "AAA;2024-01-03;1;1250;-1.30E-05;-1018").replace(";", ","))
    assert [(t.price, t.fee) for t in r.transactions] == [(1250, 1018)] * 2


# ------------------------------------------------------------------------ dates


@pytest.mark.parametrize("text", [IBKR_CSV, HISTORY])
def test_dates_rewritten_day_first_are_read_when_the_file_proves_the_order(text):
    assert (ibkr.parse_csv(resave(text, dayfirst)).transactions
            == ibkr.parse_csv(text).transactions)


@pytest.mark.parametrize("day", ["03/04/2024", "04/13/2024", "31/02/2024"])
def test_a_date_that_could_be_two_days_is_listed_not_guessed(day):
    found = read(history(f"{day};A;Buy;AAA;10;125,50;EUR;-1255,00;-1;-1256"))
    assert found.platform == "ibkr" and not found.result.transactions
    assert day in found.result.skipped[0]["reason"]
