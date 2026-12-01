"""Concurrent watchlist edits: none of them may drop another's write.

Every mutator in `stocks.watchlist` reads the whole YAML, changes one entry and
writes it all back. Two of those at once (two tabs, the chat and a page, a
POST's add followed by its fields) used to interleave: both read the same
file, the later write won and the earlier edit was gone.
"""

from __future__ import annotations

import threading
import time

from stocks import watchlist as wl
from stocks.config import load_watchlist


def _slow_reads(monkeypatch) -> None:
    """Widen the read-to-write window so an unlocked race always loses."""
    real = wl.yaml_load

    def slow(text):
        out = real(text)
        time.sleep(0.02)
        return out

    monkeypatch.setattr(wl, "yaml_load", slow)


def _together(*calls) -> None:
    start = threading.Barrier(len(calls))

    def run(call):
        start.wait()
        call()

    threads = [threading.Thread(target=run, args=(c,)) for c in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def test_concurrent_edits_to_different_tickers_all_land(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.yaml"
    path.write_text("watchlist:\n- ticker: AAPL\n")
    _slow_reads(monkeypatch)
    keep = lambda p: None  # noqa: E731 — no bucket in this test

    _together(
        lambda: wl.set_favorite(path, "AAPL", True, persist=keep),
        lambda: wl.set_tags(path, "MSFT", ["tech"], persist=keep),
        lambda: wl.add_entries(path, ["NVDA", "ASML"], persist=keep),
        lambda: wl.set_name(path, "SAN.MC", "Santander", persist=keep),
    )

    rows = {h.ticker: h for h in load_watchlist(path)}
    assert set(rows) == {"AAPL", "MSFT", "NVDA", "ASML", "SAN.MC"}
    assert rows["AAPL"].favorite
    assert rows["MSFT"].tags == ["tech"]
    assert rows["SAN.MC"].name == "Santander"


def test_a_group_rename_does_not_lose_a_concurrent_add(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.yaml"
    path.write_text(
        "watchlist:\n- ticker: AAPL\n  tags: [semis]\n- ticker: NVDA\n  tags: [semis]\n"
    )
    _slow_reads(monkeypatch)
    keep = lambda p: None  # noqa: E731

    _together(
        lambda: wl.rename_tag(path, "semis", "chips", persist=keep),
        lambda: wl.add_entries(path, ["TSM"], persist=keep),
    )

    rows = {h.ticker: h for h in load_watchlist(path)}
    assert set(rows) == {"AAPL", "NVDA", "TSM"}
    assert rows["AAPL"].tags == ["chips"] and rows["NVDA"].tags == ["chips"]
