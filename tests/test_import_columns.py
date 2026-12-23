"""A statement whose broker renamed a column, or whose price was misread.

Trading 212 renamed `Time` to `Time (UTC)` in December 2026. Its parser refused
the file, the model read it with the total's currency on the price, and 777
dollar, pence and Canadian prices were booked as euros.
"""

from __future__ import annotations

import csv
import io
from types import SimpleNamespace

import pytest

from stocks.notify import import_alert
from stocks.portfolio import autodetect, llm_map, statement, trading212
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult
from stocks.portfolio.validate import validate

HEADERS = ["Action", "Time", "ISIN", "Ticker", "Name", "ID", "No. of shares",
           "Price / share", "Currency (Price / share)", "Exchange rate",
           "Result", "Currency (Result)", "Total", "Currency (Total)"]


def row(ident="EOF1", *, action="Market buy", day="2025-03-03", isin="US0378331005",
        ticker="AAPL", shares="2", price="110", ccy="USD", rate="1.1", total="200"):
    return [action, f"{day} 10:00:00", isin, ticker, "Apple Inc", ident, shares, price,
            ccy, rate, "", "", total, "EUR"]


def sheet(*rows, **renames) -> str:
    out = io.StringIO()
    names = {k.replace("_", " "): v for k, v in renames.items()}
    csv.writer(out).writerows([[names.get(h, h) for h in HEADERS], *rows])
    return out.getvalue()


# ------------------------------------------------------------- column names
@pytest.mark.parametrize("header", ["Time (UTC)", "TIME (GMT)", "time [UTC+1]", "Time:"])
def test_a_column_is_found_whatever_its_timezone(header):
    result = trading212.parse_csv(sheet(row(), Time=header))
    assert [t.ticker for t in result.transactions] == ["AAPL"]
    assert not result.linked  # the same name, not a likeness


def test_brackets_that_mean_something_are_kept():
    names = ["Currency (Total)", "Currency (Result)"]
    assert statement.resolve_columns(names, {"c": ("currency (price / share)",)}) == {}


def test_two_columns_under_one_plain_name_are_not_chosen_between():
    names = ["Time (UTC)", "Time (CET)"]
    assert statement.resolve_columns(names, {"time": ("time",)}) == {}


def test_a_likely_name_needs_the_right_cells():
    """Letter by letter "Ticker" is closer to "Time" than "Time (UTC)" is."""
    result = trading212.parse_csv(sheet(row(), Time="Time of trade"))
    assert result.linked == {"time": "Time of trade"}
    assert result.transactions[0].date == "2025-03-03"


def test_two_equally_likely_columns_link_neither():
    headers = ["Time placed", "Time filled"]
    rows = [{h: "2025-03-03" for h in headers}]
    assert statement.link_columns(headers, rows, {"time": ("time",)},
                                  {"time": statement.is_date}, {}) == {}


def test_a_money_column_is_never_linked_by_likeness():
    result = trading212.parse_csv(sheet(row(), **{"Price_/_share": "Price per share"}))
    assert not result.transactions
    assert result.missing == {"price": "price / share"}


def test_another_brokers_file_is_not_this_one_renamed():
    result = trading212.parse_csv("Date,Symbol,Side,Qty\n2025-03-03,AAPL,Buy,1\n")
    assert not result.transactions and not result.missing


# --------------------------------------------------------------- the money
@pytest.mark.parametrize("ccy, price, rate", [
    ("USD", "110", "1.1"), ("GBX", "8700", "87"), ("EUR", "100", "1"),
    ("EUR", "100", ""),
])
def test_a_trade_that_is_its_total_is_read(ccy, price, rate):
    result = trading212.parse_csv(sheet(row(ccy=ccy, price=price, rate=rate)))
    assert len(result.transactions) == 1


def test_a_trade_that_is_not_its_total_is_left_out():
    result = trading212.parse_csv(sheet(row(ccy="EUR", rate="1")))
    assert not result.transactions
    assert "inconsistent" in result.skipped[0]["reason"]


def test_a_converted_price_with_no_currency_is_left_out():
    result = trading212.parse_csv(sheet(row(ccy="")))
    assert not result.transactions


def mapped(rows, **columns):
    grid = [["Date", "Symbol", "Side", "Qty", "Price", "Total", "Ccy"], *rows]
    names = {"date": 0, "ticker": 1, "action": 2, "quantity": 3, "price": 4,
             "amount": 5, "currency": 6, "fee": None, "note": None, **columns}
    return llm_map.apply_mapping(grid, {
        "header_row": 0, "columns": names, "date_format": "%Y-%m-%d",
        "decimal": ".", "thousands": "", "action_map": {"buy": "buy"},
        "asset_class": "securities", "debit": None, "credit": None,
        "dayfirst": None, "pence": False, "sentence": False, "isin": None})


def line(symbol, price, total, ccy="EUR"):
    return ["2025-03-03", symbol, "buy", "10", str(price), str(total), ccy]


GOOD = [line("SAN", 100, 1000), line("BBVA", 50, 500), line("IBE", 20, 200)]


def test_a_mapped_price_in_another_currency_is_left_out():
    result = mapped([*GOOD, line("AAPL", 117, 1000)])
    assert [t.ticker for t in result.transactions] == ["SAN", "BBVA", "IBE"]
    assert result.skipped[0]["reason"] == llm_map.NOT_THE_TOTAL


def test_a_commission_is_not_another_currency():
    result = mapped([*GOOD, line("AAPL", 10, 109.95)])
    assert len(result.transactions) == 4


def test_small_trades_in_another_currency_are_not_taken_for_commissions():
    """Five-euro orders: the whole gap is under any commission."""
    dollars = [line(s, 0.585, 5) for s in ("AAPL", "MSFT", "KO")]
    pounds = line("VOD.L", 0.43, 5)  # reads as a purchase with a commission
    result = mapped([*GOOD, *dollars, pounds])
    assert [t.ticker for t in result.transactions] == ["SAN", "BBVA", "IBE"]


def test_a_total_in_the_accounts_currency_leaves_the_rows_and_asks():
    dollars = [line(s, 117, 1000, "USD") for s in ("AAPL", "MSFT", "KO")]
    result = mapped([*GOOD, *dollars])
    assert len(result.transactions) == 6
    keys = [i.key for c in validate(result, [], known=set()).checked for i in c.warnings]
    assert keys.count("validate.total_mismatch") == 1


# ------------------------------------------------------------- duplicates
def fill(ref="", price=10.0, qty=5.0):
    return Transaction("2025-03-03", "AAPL", "buy", qty, price, "USD", ref=ref)


def fresh(rows, prior=()):
    return len(validate(ParseResult(list(rows)), list(prior), known={"AAPL"}).fresh)


def test_equal_fills_with_their_own_numbers_are_two_trades():
    assert fresh([fill("A"), fill("B")]) == 2
    assert fresh([fill("A"), fill("B", price=10.1)]) == 2
    assert fresh([fill(), fill()]) == 1  # no numbers: as before


def test_one_number_printed_twice_is_one_trade():
    assert fresh([fill("A"), fill("A")]) == 1


def test_the_same_file_again_brings_nothing():
    both = [fill("A"), fill("B")]
    assert fresh(both, prior=[fill(), fill()]) == 0


def test_a_fill_an_older_import_dropped_comes_back():
    assert fresh([fill("A"), fill("B")], prior=[fill()]) == 1
    assert fresh([fill("B", price=10.1), fill("A")], prior=[fill()]) == 1


def test_a_row_booked_at_another_price_is_still_flagged():
    assert fresh([fill("A", price=10.1)], prior=[fill()]) == 0


# ------------------------------------------------- the model fills the gaps
def model_says(monkeypatch, **columns):
    fields = dict.fromkeys(llm_map.FIELDS)
    mapping = {"header_row": 0, "columns": {**fields, **columns}}
    monkeypatch.setattr(autodetect, "_model_read", lambda *a, **k: llm_map.Extraction(
        ParseResult(), mapping=mapping))


def test_the_model_only_names_the_column_that_moved(monkeypatch):
    model_says(monkeypatch, date=1)
    data = sheet(row(), Time="Executed at").encode()
    found = autodetect.read("export.csv", data, SimpleNamespace(id="x"))
    assert found.platform == "trading212"
    assert found.result.transactions[0].currency == "USD"
    assert found.drift == {"platform": "trading212", "missing": "time",
                           "linked": "time:Executed at"}


def test_a_column_the_model_got_wrong_fails_the_total(monkeypatch):
    model_says(monkeypatch, price=HEADERS.index("Exchange rate"))
    data = sheet(row(), **{"Price_/_share": "Unit cost"}).encode()
    found = autodetect.read("export.csv", data, SimpleNamespace(id="x"))
    assert not found.result.transactions
    assert found.drift["missing"] == "price / share"


def test_a_file_that_reads_as_it_should_has_not_drifted():
    found = autodetect.read("export.csv", sheet(row(), Time="Time (UTC)").encode())
    assert found.platform == "trading212" and found.drift is None


# ------------------------------------------------------------- the alert
def test_a_changed_format_is_told_once_whoever_uploads(monkeypatch, tmp_path):
    monkeypatch.setattr(import_alert, "STATE", tmp_path / "watch.json")
    told = []
    monkeypatch.setattr(import_alert.obs, "warn", lambda e, **f: told.append((e, f)))
    for user in ("u_one", "u_two"):
        import_alert.format_changed({"user": user}, platform="trading212",
                                    missing="time", linked="time:Executed at")
    assert [(e, f["kind"], f["stage"]) for e, f in told] == [
        ("import.stuck", "format", "columns_linked")]


def test_a_total_with_no_currency_is_still_held_to_the_rate():
    text = sheet(row(), row("EOF2", total="220"))
    text = text.replace(",EUR", ",")
    assert len(trading212.parse_csv(text).transactions) == 1
