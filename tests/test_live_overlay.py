"""The live layer over a book's closes (stocks.loaders._overlay_live).

What matters: the last bar is the live regular price when the quote is newer
or of the same session; pre/after-hours and older quotes leave the bars
alone; another unit (pence for pounds) is refused; no quotes is the bars as
they were; and an overlay that has not moved hands back the very same object,
so nothing keyed on it rebuilds.
"""

from __future__ import annotations

import pandas as pd
import pytest

from stocks import loaders
from stocks.analysis.portfolio import quote_snapshot
from tests.patching import patch_loaders


def _closes(**last: float) -> dict[str, pd.Series]:
    days = pd.DatetimeIndex(["2026-10-08", "2026-10-09"], name="Date")
    return {
        t: pd.Series([price * 0.98, price], index=days, name=t)
        for t, price in last.items()
    }


@pytest.fixture
def live(monkeypatch):
    """Set `snaps[ticker] = (regular, as_of)`; `asks` counts quote requests."""
    snaps: dict[str, tuple[float, str]] = {}
    asks: list[tuple] = []

    def quotes(tickers):
        asks.append(tickers)
        return {
            t: {"regular": p, "regular_as_of": d, "price": p, "pct": 0.0}
            for t, (p, d) in snaps.items()
            if t in tickers
        }

    patch_loaders(monkeypatch, "quotes", quotes)
    loaders._READINGS.clear()
    yield snaps, asks
    loaders._READINGS.clear()


def test_a_later_session_adds_its_bar(live):
    snaps, _ = live
    snaps["AAPL"] = (110.0, "2026-10-12")
    out = loaders._overlay_live(_closes(AAPL=100.0), ("db", "Close"))
    assert out["AAPL"].index[-1] == pd.Timestamp("2026-10-12")
    assert list(out["AAPL"])[-2:] == [100.0, 110.0]


def test_a_stale_series_does_not_grow_a_bar_for_today(live, monkeypatch):
    snaps, _ = live
    # Bars stop on 10-09; the quote is weeks later: the gap is not a day's move.
    snaps["AAPL"] = (110.0, "2026-11-02")
    closes = _closes(AAPL=100.0)
    said: list[dict] = []
    monkeypatch.setattr(
        loaders.closes.consistency,
        "report",
        lambda kind, **ev: said.append({"kind": kind, **ev}),
    )
    assert loaders._overlay_live(closes, ("db", "Close")) is closes
    assert said == [
        {
            "kind": "stale_series",
            "source": "feed",
            "ticker": "AAPL",
            "last_bar": "2026-10-09",
            "quote_day": "2026-11-02",
            "gap_days": 24,
        }
    ]


def test_a_long_weekend_still_adds_its_bar(live):
    snaps, _ = live
    snaps["AAPL"] = (110.0, "2026-10-14")  # five days on: a holiday weekend
    out = loaders._overlay_live(_closes(AAPL=100.0), ("db", "Close"))
    assert out["AAPL"].index[-1] == pd.Timestamp("2026-10-14")


def test_the_same_session_replaces_its_close(live):
    snaps, _ = live
    snaps["AAPL"] = (101.5, "2026-10-09")
    closes = _closes(AAPL=100.0)
    out = loaders._overlay_live(closes, ("db", "Close"))
    assert len(out["AAPL"]) == 2 and out["AAPL"].iloc[-1] == 101.5
    assert closes["AAPL"].iloc[-1] == 100.0  # the input is never written to


def test_an_older_quote_or_none_leaves_the_bars(live):
    snaps, _ = live
    snaps["AAPL"] = (90.0, "2026-10-08")
    closes = _closes(AAPL=100.0, MSFT=50.0)
    assert loaders._overlay_live(closes, ("db", "Close")) is closes


def test_another_unit_is_refused(live):
    snaps, _ = live
    snaps["VOD.L"] = (7200.0, "2026-10-12")  # pence, against bars in pounds
    closes = _closes(**{"VOD.L": 72.0})
    assert loaders._overlay_live(closes, ("db", "Close")) is closes


def test_a_big_real_move_is_kept(live):
    snaps, _ = live
    snaps["AB9.DE"] = (5.99, "2026-10-12")  # a small cap more than doubling
    out = loaders._overlay_live(_closes(**{"AB9.DE": 2.6}), ("db", "Close"))
    assert out["AB9.DE"].iloc[-1] == 5.99


def test_pounds_against_pence_are_refused(live):
    snaps, _ = live
    snaps["VOD.L"] = (0.72, "2026-10-12")  # pounds, against bars in pence
    closes = _closes(**{"VOD.L": 72.0})
    assert loaders._overlay_live(closes, ("db", "Close")) is closes


def test_quotes_failing_is_the_bars_as_they_were(monkeypatch):
    def boom(tickers):
        raise RuntimeError("yahoo down")

    patch_loaders(monkeypatch, "quotes", boom)
    closes = _closes(AAPL=100.0)
    assert loaders._overlay_live(closes, ("db", "Close")) is closes


def test_an_unmoved_overlay_is_the_same_object(live):
    snaps, _ = live
    snaps["AAPL"] = (101.0, "2026-10-09")
    closes = _closes(AAPL=100.0)
    first = loaders._overlay_live(closes, ("db", "Close"))
    assert loaders._overlay_live(closes, ("db", "Close")) is first
    snaps["AAPL"] = (102.0, "2026-10-09")
    moved = loaders._overlay_live(closes, ("db", "Close"))
    assert moved is not first and moved["AAPL"].iloc[-1] == 102.0


def test_the_snapshot_carries_the_regular_close_through_extended_hours():
    quote = {
        "marketState": "POST",
        "regularMarketPrice": 100.0,
        "regularMarketPreviousClose": 98.0,
        "postMarketPrice": 103.0,
        "regularMarketTime": 1791576000,  # 2026-10-09 16:00 New York
        "exchangeTimezoneName": "America/New_York",
        "currency": "USD",
    }
    snap = quote_snapshot(quote)
    assert snap["price"] == 103.0 and snap["session"] == "post"
    assert snap["regular"] == 100.0 and snap["regular_as_of"] == "2026-10-09"


def test_held_closes_hand_the_same_object_until_something_moves(live, monkeypatch):
    """Recomputed every five minutes for the live layer, `held_closes` must not
    look new to `_on_download` while neither the frames nor the quotes moved."""
    snaps, asks = live
    days = pd.DatetimeIndex(["2026-10-08", "2026-10-09"], name="Date")
    bars = {"Close": [99.0, 100.0], "Adj Close": [98.0, 99.0]}
    frames = {"AAPL": pd.DataFrame(bars, index=days)}
    patch_loaders(monkeypatch, "_held", lambda db: ([], ["AAPL"]))
    patch_loaders(monkeypatch, "_held_frames", lambda db, mtime: frames)
    patch_loaders(monkeypatch, "plausible_closes", lambda closes, txs: closes)
    compute = loaders.held_closes.__wrapped__
    snaps["AAPL"] = (101.0, "2026-10-12")
    first = compute("book.db", 1.0)
    assert first is compute("book.db", 1.0)
    assert first["AAPL"].iloc[-1] == 101.0
    snaps.clear()
    bare = compute("book.db", 1.0)
    assert bare is compute("book.db", 1.0)
    assert bare["AAPL"].iloc[-1] == 99.0
    assert len(asks) == 4
