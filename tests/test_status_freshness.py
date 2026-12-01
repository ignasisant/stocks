"""`/status` freshness: whether storage, the cron and quotes are *working*.

`storage: true` only says a bucket is configured — expired keys still read
true while every write is lost on the next restart. `freshness` says when
this instance last saved, failed to save, ticked and quoted.
"""

from __future__ import annotations

import time

import pytest
from starlette.testclient import TestClient

from stocks import storage
from stocks.data import quotes
from stocks.notify import schedule


@pytest.fixture
def status(monkeypatch):
    from stocks.web.server import app

    monkeypatch.setattr(storage, "_saves", {})
    monkeypatch.setattr(schedule, "last_tick", {})
    monkeypatch.setattr(quotes, "last_fill", {})
    client = TestClient(app, base_url="https://topstocks.example")
    return lambda: client.get("/status").json()


def test_nothing_yet_is_null_not_zero(status):
    assert status()["freshness"] == {
        "save_ok_s": None,
        "save_failed_s": None,
        "save_error": None,
        "tick_s": None,
        "quote_s": None,
    }


def test_ages_of_the_last_save_failure_tick_and_quote(status, monkeypatch):
    now = time.time()
    monkeypatch.setattr(
        storage,
        "_saves",
        {"ok_at": now - 600, "failed_at": now - 30, "error_type": "ClientError"},
    )
    schedule.last_tick["at"] = now - 300
    quotes.last_fill["at"] = now - 45
    fresh = status()["freshness"]
    # A failure newer than the last success: the bucket is refusing writes.
    assert 599 <= fresh["save_ok_s"] <= 605
    assert 29 <= fresh["save_failed_s"] <= 35
    assert fresh["save_error"] == "ClientError"
    assert 299 <= fresh["tick_s"] <= 305
    assert 44 <= fresh["quote_s"] <= 50
    assert status()["storage"] is False  # the old flag keeps its shape


def test_a_tick_and_a_quote_fill_stamp_themselves(monkeypatch):
    monkeypatch.setattr(schedule, "last_tick", {})
    monkeypatch.setattr(schedule, "plan", lambda now: [])
    schedule.tick()
    assert schedule.last_tick["at"] == pytest.approx(time.time(), abs=5)

    monkeypatch.setattr(quotes, "last_fill", {})
    monkeypatch.setattr(quotes.kraken, "quotes", lambda coins, timeout: {})
    monkeypatch.setattr(quotes.finnhub, "quotes", lambda missing, timeout: {})
    monkeypatch.setattr(quotes, "throttle_remaining", lambda: 0.0)
    monkeypatch.setattr(quotes, "unlisted", lambda tickers: set())
    monkeypatch.setattr(quotes, "_ask", lambda chunk, deadline: [])
    quotes._fill(["AAPL"], ["AAPL"], time.monotonic() + 5)
    assert quotes.last_fill == {}  # nobody answered with a row: not fresh

    monkeypatch.setattr(
        quotes, "_ask", lambda chunk, deadline: [{"symbol": "AAPL", "price": 1.0}]
    )
    quotes._fill(["AAPL"], ["AAPL"], time.monotonic() + 5)
    assert quotes.last_fill["at"] == pytest.approx(time.time(), abs=5)
