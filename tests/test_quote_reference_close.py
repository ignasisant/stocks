"""The close a day move starts from, and whether the reader must be told."""

from __future__ import annotations

from datetime import UTC, datetime

from stocks.analysis.portfolio import quote_snapshot


def _at(text: str) -> datetime:
    """A New York wall-clock moment, as UTC (November: EST, UTC-5)."""
    naive = datetime.fromisoformat(text)
    return naive.replace(tzinfo=UTC).replace(hour=naive.hour + 5)


def _row(state: str, traded: str, **extra) -> dict:
    stamp = _at(f"{traded}T15:30:00").timestamp()
    return {
        "symbol": "NVDA",
        "marketState": state,
        "regularMarketPrice": 125.53,
        "regularMarketPreviousClose": 120.0,
        "regularMarketTime": stamp,
        "exchangeTimezoneName": "America/New_York",
        **extra,
    }


def test_a_normal_day_is_not_noted():
    snap = quote_snapshot(_row("REGULAR", "2026-11-24"), _at("2026-11-24T14:00:00"))
    assert snap["ref_close"] == "2026-11-23"
    assert snap["ref_close_note"] is False


def test_monday_premarket_starts_from_friday_and_says_nothing():
    row = _row("PRE", "2026-11-20", preMarketPrice=167.82)
    snap = quote_snapshot(row, _at("2026-11-23T08:00:00"))
    assert snap["session"] == "pre"
    assert snap["ref_close"] == "2026-11-20"
    assert snap["ref_close_note"] is False


def test_a_premarket_from_a_close_weeks_back_is_noted():
    row = _row("PRE", "2026-11-12", preMarketPrice=167.82)
    snap = quote_snapshot(row, _at("2026-11-23T08:00:00"))
    assert snap["ref_close"] == "2026-11-12"
    assert snap["ref_close_note"] is True


def test_the_weekend_reads_fridays_move_from_the_close_before_it():
    # Thanksgiving week: Friday's session started from Wednesday's close.
    snap = quote_snapshot(_row("CLOSED", "2026-11-27"), _at("2026-11-28T11:00:00"))
    assert snap["ref_close"] == "2026-11-25"
    assert snap["ref_close_note"] is True


def test_a_holiday_is_skipped_and_the_session_after_it_is_normal():
    snap = quote_snapshot(_row("REGULAR", "2026-11-27"), _at("2026-11-27T11:00:00"))
    assert snap["ref_close"] == "2026-11-25"
    assert snap["ref_close_note"] is False


def test_a_plain_weekend_is_noted():
    snap = quote_snapshot(_row("CLOSED", "2026-11-20"), _at("2026-11-22T11:00:00"))
    assert snap["ref_close"] == "2026-11-19"
    assert snap["ref_close_note"] is True


def test_a_coin_has_no_reference_close():
    row = _row("REGULAR", "2026-11-24", symbol="BTC-USD")
    snap = quote_snapshot(row, _at("2026-11-24T14:00:00"))
    assert snap["ref_close"] is None
    assert snap["ref_close_note"] is False


def test_the_exchange_calendar_is_the_listings_own():
    row = _row(
        "CLOSED", "2026-12-24", symbol="SAN.MC", exchangeTimezoneName="Europe/Madrid"
    )
    row["regularMarketTime"] = datetime(2026, 12, 24, 12, 0, tzinfo=UTC).timestamp()
    snap = quote_snapshot(row, datetime(2026, 12, 24, 17, 0, tzinfo=UTC))
    assert snap["ref_close"] == "2026-12-23"
    assert snap["ref_close_note"] is False


def test_close_at_is_the_venue_s_own_close_instant():
    """When a move begins, in time: a page out after it can explain the move."""
    from stocks.analysis.portfolio.clock import close_at

    assert close_at("NVDA", "2026-12-02") == "2026-12-02T16:00:00-05:00"
    assert close_at("SAN.MC", "2026-12-02") == "2026-12-02T17:30:00+01:00"
    # The day after Thanksgiving is a half session.
    assert close_at("NVDA", "2026-11-27") == "2026-11-27T13:00:00-05:00"
    assert close_at("NVDA", "") == ""


def test_after_hours_keeps_the_day_s_own_pages():
    """At night the move on screen is the whole day plus after-hours, so the
    close it runs from is yesterday's: a page from today's session explains it."""
    from stocks.analysis.portfolio.clock import close_at
    from stocks.chat.websearch import Result, for_the_day

    evening = (("POST", "2026-12-02T17:30:00"), ("CLOSED", "2026-12-02T18:50:00"))
    for state, now in evening:
        row = _row(state, "2026-12-02", postMarketPrice=126.0)
        snap = quote_snapshot(row, _at(now))
        assert snap["basis"] == "post"
        assert snap["ref_close"] == "2026-12-01"
        since = close_at("NVDA", snap["ref_close"])
        assert since == "2026-12-01T16:00:00-05:00"
        today = Result("NVDA falls", "https://ex.com/a", "", published="2026-12-02",
                       at="2026-12-02T20:00:00+00:00")
        undated_today = Result("NVDA falls", "https://ex.com/b", "",
                               published="2026-12-02")
        before = Result("NVDA falls", "https://ex.com/c", "", published="2026-12-01",
                        at="2026-12-01T18:00:00+00:00")
        kept = for_the_day([today, undated_today, before],
                           "¿Por qué ha caído NVDA hoy?", since)
        assert [r.url for r in kept] == ["https://ex.com/a", "https://ex.com/b"]
