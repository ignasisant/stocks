"""Import with no broker to pick: the file says whose it is.

Synthetic statements only (the reader's own are tried by
`test_import_real_files.py`). The server here has no model, so an unknown
layout is read by the column heuristic, which is the path that must not lie.
"""
# ruff: noqa: E501

from __future__ import annotations

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

SAMPLE = Path(__file__).parents[2] / "src/stocks/web/assets/sample-statement-revolut.csv"

LISTING = (
    "When,What,Did,Units,Each,Money\n"
    "2025-03-03,NVDA,buy,2,114,USD\n"
    "2025-03-05,AAPL,buy,1,235.5,USD\n"
)


def _drop(page: Page, name: str, body: bytes | Path):
    payload = body.read_bytes() if isinstance(body, Path) else body
    page.locator("#im-file").set_input_files(
        files=[{"name": name, "mimeType": "text/csv", "buffer": payload}]
    )


def test_there_is_no_broker_to_pick_before_the_file(page: Page, sign_in):
    sign_in()
    page.goto("/import")
    expect(page.locator("#im-file")).to_be_attached()
    # The chips live folded under "where do I get my statement".
    expect(page.get_by_text("Where do I get my statement?")).to_be_visible()
    expect(page.locator(".im-where .im-chip").first).not_to_be_visible()
    expect(page.get_by_text("Platform", exact=True)).to_have_count(0)


def test_a_revolut_file_is_named_and_can_be_overruled(page: Page, sign_in):
    sign_in()
    page.goto("/import")
    _drop(page, "revolut.csv", SAMPLE)
    expect(page.get_by_text("Read as Revolut.")).to_be_visible(timeout=20_000)
    page.get_by_role("button", name="Not it? Change").click()
    page.get_by_label("Read as").select_option(label="Detect automatically")
    expect(page.get_by_text("Read as Revolut.")).to_be_visible(timeout=20_000)
    expect(page.get_by_role("button", name="Yes, save")).to_be_enabled()


def test_an_unknown_layout_shows_which_column_fed_which_field(page: Page, sign_in):
    sign_in()
    page.goto("/import")
    _drop(page, "mine.csv", LISTING.encode())
    # It names no broker either, and that is asked before anything is shown.
    page.get_by_label("Which broker is this from?").select_option(label="Other broker")
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_text("New format, read by the AI.")).to_be_visible(timeout=20_000)
    cols = page.locator(".im-readas-cols")
    for field, column in (("Date", "When"), ("Price", "Each"), ("Action", "Did")):
        expect(cols).to_contain_text(field)
        expect(cols).to_contain_text(column)


def test_a_file_that_is_not_a_statement_is_refused_in_words(page: Page, sign_in):
    sign_in()
    page.goto("/import")
    _drop(page, "ship.csv", b"order,sku,qty,address\n1001,ABC,2,Calle 1\n1002,DEF,1,Calle 2\n")
    expect(page.get_by_text("No trades found in this file.")).to_be_visible(timeout=20_000)
    expect(page.get_by_role("button", name="Yes, save")).to_have_count(0)


def test_the_same_file_twice_is_all_duplicates(page: Page, sign_in):
    sign_in()
    page.goto("/import")
    # The shipped example is known by its bytes and replaces itself; one byte
    # more and it is a statement like any other.
    statement = SAMPLE.read_bytes() + b"\n"
    _drop(page, "revolut.csv", statement)
    commit = page.get_by_role("button", name="Yes, save")
    expect(commit).to_be_enabled(timeout=20_000)
    commit.click()
    expect(page.get_by_text(re.compile(r"^(Imported \d+;|\d+ trades? saved\.)"))).to_be_visible()
    page.get_by_role("button", name="Import another").click()
    _drop(page, "revolut.csv", statement)
    expect(page.get_by_text(re.compile("already in your portfolio", re.I)).first).to_be_visible(timeout=20_000)
    expect(page.get_by_role("button", name="Yes, save")).to_have_count(0)


def test_a_phone_sees_the_drop_zone_and_no_sideways_scroll(page: Page, sign_in):
    page.set_viewport_size({"width": 390, "height": 800})
    sign_in()
    page.goto("/import")
    expect(page.locator(".im-drop")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


REVOLUT = "Date,Ticker,Type,Quantity,Price per share,Total Amount,Currency,FX Rate\n"


def _traded(ticker: str) -> str:
    """An invented buy and its sale, as a statement prints them for `ticker`."""
    return (
        f"2025-02-03T15:00:00.000Z,{ticker},BUY - MARKET,7.654321,USD 12.34,USD 94.45,USD,1.1\n"
        f"2025-05-06T15:00:00.000Z,{ticker},SELL - MARKET,7.654321,USD 9.87,USD 75.55,USD,1.1\n"
    )


def test_trades_known_under_an_old_ticker_are_shown_not_saved(page: Page, sign_in):
    sign_in()
    page.goto("/import")
    _drop(page, "first.csv", (REVOLUT + _traded("OLDX")).encode())
    commit = page.get_by_role("button", name="Yes, save")
    expect(commit).to_be_enabled(timeout=20_000)
    commit.click()
    page.get_by_role("button", name="Import another").click()

    bought = "2025-09-01T15:00:00.000Z,NEWX,BUY - MARKET,1.234567,USD 11,USD 13.58,USD,1.1\n"
    _drop(page, "second.csv", (REVOLUT + _traded("NEWX") + bought).encode())
    expect(commit).to_be_enabled(timeout=20_000)
    expect(page.get_by_text(
        "NEWX is probably OLDX under a new ticker: you already have 2 of these operations."
    )).to_be_visible()
    commit.click()
    expect(page.get_by_text(re.compile(r"^(Imported 1;|1 trade saved\.)"))).to_be_visible()


def test_a_book_doubled_by_a_new_ticker_offers_its_fix(page: Page, sign_in):
    from stocks.portfolio import ledger

    trades = [
        ledger.Transaction("2025-02-03", "OLDX", "buy", 7.654321, 12.34, "USD", 0, "revolut"),
        ledger.Transaction("2025-05-06", "OLDX", "sell", 7.654321, 9.87, "USD", 0, "revolut"),
    ]
    db = sign_in() / "portfolio.db"
    ledger.add_many(trades, db)
    ledger.add_many([ledger.Transaction(t.date, "NEWX", t.action, t.quantity, t.price,
                                        t.currency, t.fee, t.note) for t in trades], db)
    page.goto("/import")
    expect(page.get_by_text("OLDX and NEWX look like the same company")).to_be_visible(timeout=20_000)
    page.get_by_role("button", name="Fix", exact=True).click()
    expect(page.get_by_text("OLDX and NEWX look like the same company")).to_have_count(0)
    assert [t.ticker for t in ledger.all_transactions(db)] == ["NEWX", "NEWX"]
