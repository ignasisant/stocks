"""`portfolio.split_sweep`: the warm writes a book's missing splits, once.

The 2026-10-20 triage (APP-01) found a book holding one AMZN bought at $2050
before the 2022 20-for-1 — weeks after import, because the only repair ran
when its reader opened AMZN, and they never had. Yahoo is replaced with the
answers it gives for the real split.
"""

from __future__ import annotations

from datetime import date

import pytest

from stocks.api import warm
from stocks.portfolio import edits, split_sweep
from stocks.portfolio.ledger import Transaction, add_many, all_transactions
from tests.books import BOOKS

SPLITS = {"AMZN": [("1999-09-02", 2.0), ("2022-06-06", 20.0)]}
CLOSES = {("AMZN", "2022-05-24"): 104.10}
TODAY = date(2026, 10, 20)

BOOK = [
    Transaction("2022-05-24", "AMZN", "buy", 1.0, 2050.0, "USD", 0.0, "clicktrade"),
    Transaction("2026-02-18", "AMZN", "buy", 9.72545587, 205.65, "USD", 0.0, "revolut"),
    Transaction("2025-01-10", "BTC-EUR", "buy", 0.01, 90000.0, "EUR", 0.0, "revolut"),
]


@pytest.fixture(autouse=True)
def no_bucket(monkeypatch):
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    monkeypatch.setattr("stocks.storage.restore", lambda path: False)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "portfolio.db"
    add_many(BOOK, path)
    return path


@pytest.fixture
def yahoo():
    asked: list[str] = []

    def splits(ticker):
        asked.append(ticker)
        return list(SPLITS.get(ticker, []))

    return asked, splits, lambda ticker, day: CLOSES.get((ticker, day))


def run(db, yahoo, **kw):
    _, splits, close_on = yahoo
    return split_sweep.repair(db, splits=splits, close_on=close_on, today=TODAY, **kw)


def split_rows(db):
    return [
        (t.ticker, t.date, t.quantity)
        for t in all_transactions(db)
        if t.action == "split"
    ]


def test_writes_the_missing_split_as_one_undoable_edit(db, yahoo):
    assert run(db, yahoo) == 1
    assert split_rows(db) == [("AMZN", "2022-06-06", 20.0)]
    [change] = edits.history(db)
    assert "AMZN 20:1 split 2022-06-06" in change.summary


def test_never_asks_yahoo_about_a_coin(db, yahoo):
    run(db, yahoo)
    assert yahoo[0] == ["AMZN"]


def test_an_unchanged_book_is_not_scanned_again(db, yahoo):
    run(db, yahoo)
    yahoo[0].clear()
    assert run(db, yahoo) == 0
    assert yahoo[0] == []


def test_a_split_the_reader_undid_is_never_written_again(db, yahoo):
    run(db, yahoo)
    [change] = edits.history(db)
    edits.undo(change.id, path=db)
    assert split_rows(db) == []
    assert run(db, yahoo) == 0
    assert split_rows(db) == []


def test_a_throttled_scan_is_asked_again(db, yahoo):
    asked, _, close_on = yahoo
    split_sweep.repair(
        db, splits=lambda t: [], close_on=close_on, throttled=lambda: True, today=TODAY
    )
    assert split_rows(db) == []
    assert run(db, yahoo) == 1


def test_a_week_old_stamp_is_scanned_again(db, yahoo):
    _, _, close_on = yahoo
    split_sweep.repair(
        db, splits=lambda t: [], close_on=close_on, today=date(2026, 10, 1)
    )
    assert run(db, yahoo) == 1


def test_the_warm_repairs_before_it_prices(monkeypatch, db, yahoo):
    _, splits, close_on = yahoo
    monkeypatch.setattr("stocks.data.fetch.splits", splits)
    monkeypatch.setattr("stocks.data.fetch.close_on", close_on)
    warm.repair_splits(str(db))
    assert split_rows(db) == [("AMZN", "2022-06-06", 20.0)]


def test_a_failing_scan_never_stops_the_warm(monkeypatch, db):
    def boom(*a, **k):
        raise RuntimeError("bucket down")

    monkeypatch.setattr(split_sweep, "repair", boom)
    warm.repair_splits(str(db))  # no raise


def test_a_scan_yahoo_left_blank_is_asked_again(monkeypatch, db, yahoo):
    """ERR-05 (triage 2026-10-24): Yahoo answering with no bars at all is not
    "no splits". The warm stamped a book after one such answer, and a split
    it never saw stayed missing for a week."""
    from stocks.data import fetch

    _, splits, close_on = yahoo

    def blank(ticker):
        fetch._not_answered()  # what fetch.splits does on a blank answer
        return []

    monkeypatch.setattr("stocks.data.fetch.splits", blank)
    monkeypatch.setattr("stocks.data.fetch.close_on", close_on)
    warm.repair_splits(str(db))
    assert split_rows(db) == []
    monkeypatch.setattr("stocks.data.fetch.splits", splits)
    warm.repair_splits(str(db))
    assert split_rows(db) == [("AMZN", "2022-06-06", 20.0)]


# ---------------------------------- bare broker codes in a book nobody opens
CODES = [
    Transaction("2025-09-08", "IUSA", "buy", 2.0, 55.0, "EUR", 0.0, "revolut"),
    Transaction("2026-06-23", "IUSA", "sell", 2.0, 64.49, "EUR", 0.0, "revolut"),
    Transaction("2026-06-25", "OM3E", "buy", 49.87, 8.02, "EUR", 0.0, "revolut"),
]


@pytest.fixture
def bare(monkeypatch, tmp_path):
    """Yahoo as it answers bare European codes: no bars, "No data found" for
    the bulk ask. `venues` is what its search knows; returns (asked, alerts)."""
    import pandas as pd

    from stocks import obs
    from stocks.data import fetch, symbols

    asked: list[str] = []
    alerts: list[list[str]] = []
    bars = pd.DataFrame(
        {"Close": [1.0], "Stock Splits": [0.0]}, index=pd.DatetimeIndex(["2026-01-02"])
    )

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **_):
            asked.append(self.symbol)
            return bars if "." in self.symbol else pd.DataFrame()

    def download(names, **_):
        for s in names:
            fetch._download_log.sink[s.upper()] = "No data found, symbol may be delisted"
        return pd.DataFrame()

    def warn(name, **fields):
        if name == "yahoo.unlisted":
            alerts.append(fields["tickers"])

    monkeypatch.setattr(fetch.yf, "Ticker", Ticker)
    monkeypatch.setattr(fetch.yf, "download", download)
    monkeypatch.setattr(fetch, "ticker_aliases", lambda: {})
    monkeypatch.setattr(fetch, "_splits_memo", {})
    monkeypatch.setattr(symbols, "CODE_CACHE", tmp_path / "code_symbols.json")
    monkeypatch.setattr(symbols, "_code_memo", None)
    monkeypatch.setattr(symbols, "_code_misses", set())
    monkeypatch.setattr(obs, "warn", warn)
    fetch.clear_unlisted()
    obs._once.clear()
    yield asked, alerts
    fetch.clear_unlisted()


def _search(monkeypatch, known: dict[str, str]):
    from stocks.data import symbols

    monkeypatch.setattr(
        symbols,
        "_quotes",
        lambda q, n, min_len=0: [
            {"symbol": s, "quoteType": "ETF"}
            for code, s in known.items()
            if q.split(".")[0] == code
        ],
    )


def test_the_sweep_places_bare_codes_and_asks_their_line_next(
    bare, monkeypatch, tmp_path
):
    """Prod 2026-12-16 and 12-23: a dormant book's eight European codes paged
    `yahoo.unlisted` each week, though the search knows every one of them."""
    from stocks.data import fetch

    asked, alerts = bare
    _search(monkeypatch, {"IUSA": "IUSA.DE", "OM3E": "OM3E.MU"})
    path = tmp_path / "codes.db"
    add_many(CODES, path)

    warm.repair_splits(str(path))
    assert fetch.resolve("IUSA") == "IUSA.DE"
    assert fetch.resolve("OM3E") == "OM3E.MU"
    warm.repair_splits(str(path))
    assert asked == ["IUSA", "OM3E", "IUSA.DE", "OM3E.MU"]
    warm.repair_splits(str(path))
    assert len(asked) == 4, "stamped once every line has answered"
    assert alerts == []


def test_only_a_code_still_held_and_nowhere_to_be_found_pages(
    bare, monkeypatch, tmp_path
):
    _, alerts = bare
    _search(monkeypatch, {})
    path = tmp_path / "codes.db"
    add_many(CODES, path)
    warm.repair_splits(str(path))
    assert alerts == [["OM3E"]], "IUSA is sold: nothing to map"


def _restart():
    """What a cold instance remembers of the last one: only what is on disk."""
    from stocks import obs
    from stocks.data import fetch

    fetch._forget_unlisted_in_memory()
    fetch._probed.clear()
    fetch._shells.clear()
    fetch._splits_memo.clear()
    obs._once.clear()


def test_a_restart_after_the_verdict_does_not_lose_the_page(
    bare, monkeypatch, tmp_path
):
    """An import or a chat may be what asked first, on an instance long gone."""
    from stocks.data import fetch

    _, alerts = bare
    _search(monkeypatch, {})
    path = tmp_path / "codes.db"
    add_many(CODES, path)
    assert fetch.splits("OM3E") == []
    assert alerts == [], "asked by name: nobody said it is held"
    _restart()
    warm.repair_splits(str(path))
    assert alerts == [["OM3E"]]


def test_a_code_paged_once_is_not_paged_by_the_next_scan(bare, monkeypatch, tmp_path):
    _, alerts = bare
    _search(monkeypatch, {})
    path = tmp_path / "codes.db"
    add_many(CODES, path)
    warm.repair_splits(str(path))
    _restart()
    add_many(
        [Transaction("2026-07-01", "OM3E", "buy", 1.0, 8.1, "EUR", 0.0, "revolut")], path
    )
    warm.repair_splits(str(path))
    assert alerts == [["OM3E"]]


@pytest.mark.parametrize("book", BOOKS, ids=lambda b: b.name)
def test_what_is_held_reads_every_kind_of_book(book, monkeypatch):
    """It runs before the stamp: raising would leave the book asked again on
    every tick, and a new inconsistency line would be the sweep's own noise."""
    from stocks import obs
    from stocks.portfolio.positions import build

    lines: list[str] = []
    monkeypatch.setattr(obs, "warn", lambda name, **_: lines.append(name))
    monkeypatch.setattr(obs, "warn_once", lambda name, *a, **_: lines.append(name))
    rows = split_sweep.transfers.relabel(list(book.rows))
    held = split_sweep._still_held(rows)
    ours = list(lines)
    lines.clear()
    positions, *_ = build(rows)
    assert held == {p.ticker for p in positions if p.quantity > 1e-9}
    assert set(ours) <= set(lines)


def test_the_warm_reads_a_london_close_in_the_ledgers_pounds(monkeypatch, tmp_path):
    """Pounds on the ledger, pence from Yahoo: a hundred times off every
    close, so the sweep never wrote a London split."""
    path = tmp_path / "london.db"
    add_many(
        [Transaction("2025-01-10", "AAA.L", "buy", 100, 10.0, "GBP", 0.0, "ibkr")], path
    )
    monkeypatch.setattr("stocks.data.fetch.splits", lambda t: [("2025-06-01", 2.0)])
    monkeypatch.setattr("stocks.data.fetch.close_on", lambda t, day: 500.0)
    monkeypatch.setattr("stocks.data.fetch.range_on", lambda t, day: None)
    monkeypatch.setattr("stocks.data.listing._lookup", lambda t: "GBp")
    warm.repair_splits(str(path))
    assert split_rows(path) == [("AAA.L", "2025-06-01", 2.0)]
