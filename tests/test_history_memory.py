"""What the book's history memo keeps: the figures, never the per-name legs.

`injected_vs_value` leaves every name's daily shares, value, price and rate in
`attrs["legs"]`. Kept for eight load-test books they held about 35 MB, for
the one route that reads them.
"""

from __future__ import annotations

import pandas as pd
import pytest

from stocks import cache, loaders
from stocks.portfolio import ledger
from stocks.portfolio.ledger import Transaction
from tests.patching import patch_loaders


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "portfolio.db"
    names = [f"N{i}" for i in range(20)]
    ledger.add_many(
        [Transaction("2020-01-02", t, "buy", 10, 100.0, "EUR", 1.0) for t in names],
        path,
    )
    days = pd.date_range("2020-01-02", pd.Timestamp.today().normalize(), freq="B")
    closes = {t: pd.Series(100.0, index=days) for t in names}
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: closes)
    loaders.history.cache_clear()
    yield str(path)
    loaders.history.cache_clear()


def _memo(name: str):
    return next(m for m in cache._MEMOS if m.name == name)


def test_history_is_the_replay_without_its_legs(db):
    hist, twr, missing = loaders.history(db, 1.0, "EUR")
    full, full_twr, full_missing = loaders.replay(db, 1.0, "EUR")

    assert "legs" not in hist.attrs and "legs" not in twr.attrs
    assert len(full.attrs["legs"]) == 20, "stripping history emptied the replay"
    pd.testing.assert_frame_equal(hist, full)
    pd.testing.assert_series_equal(twr, full_twr)
    assert missing == full_missing
    # What other readers take from attrs is still there.
    assert hist.attrs["carried_at_cost"] == full.attrs["carried_at_cost"]
    assert twr.attrs["dropped_days"] == full_twr.attrs["dropped_days"]


def test_only_the_last_book_keeps_its_legs(db):
    for mtime in (1.0, 2.0, 3.0, 4.0):
        loaders.history(db, mtime, "EUR")
    slim, full = _memo("book.history"), _memo("book.replay")
    assert len(slim.store) == 4
    assert len(full.store) == 1
    kept = max(cache._bytes(e[1], set()) for e in slim.store.values())
    legged = cache._bytes(next(iter(full.store.values()))[1], set())
    assert kept * 10 < legged, "history is holding the per-name series again"


def test_one_page_load_replays_the_book_once(db, monkeypatch):
    calls = []
    real = loaders.book.book_history
    monkeypatch.setattr(
        loaders.book, "book_history",
        lambda *a, **k: calls.append(1) or real(*a, **k),
    )
    loaders.history(db, 1.0, "EUR")
    loaders.replay(db, 1.0, "EUR")
    loaders.history(db, 1.0, "EUR")
    assert len(calls) == 1


def test_clearing_history_clears_the_replay(db):
    loaders.history(db, 1.0, "EUR")
    loaders.history.cache_clear()
    assert not _memo("book.history").store
    assert not _memo("book.replay").store
