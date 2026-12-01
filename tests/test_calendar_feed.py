"""The calendar feed: a link a calendar app reads without a cookie.

What is tested is the credential and the content: the URL's token is the only
way in, a replaced or invented one is a 404, a guest or a token caller cannot
mint one, the text is valid iCalendar, and nothing in it is an amount.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts, loaders, session
from stocks.api import calendar_feed as feed
from stocks.api.app import app as fastapi_app
from stocks.data.dividends import DividendEvent
from stocks.data.earnings import EarningsEvent
from stocks.portfolio import ledger
from stocks.portfolio.ledger import Transaction
from tests.patching import patch_loaders

EMAIL = "holder@example.com"


@pytest.fixture(autouse=True)
def _secret(cookie_secret):
    """Sessions in this file are signed with the suite's known secret."""


@pytest.fixture(autouse=True)
def _cold():
    for fn in (
        loaders.earnings_calendar,
        loaders.ledger_state,
        loaders.held,
        loaders.ex_dividends,
    ):
        fn.cache_clear()
    yield


@pytest.fixture
def book(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n  - ticker: MSFT\n")
    ledger.add_many(
        [Transaction("2024-01-02", "MSFT", "buy", 5, 200.0, "EUR", 1.0)],
        path=paths.db,
    )
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    monkeypatch.setattr(feed, "DIR", tmp_path / "calendar")
    monkeypatch.setattr(feed, "INDEX", tmp_path / "calendar" / "feeds.json")
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    patch_loaders(
        monkeypatch, "positions_table", lambda db, mtime, base="EUR": pd.DataFrame()
    )
    patch_loaders(monkeypatch, "dividend_payments", lambda db, mtime, base: [])
    patch_loaders(monkeypatch, "dividend_histories", lambda tickers: {})
    soon = date.today() + timedelta(days=6)
    patch_loaders(
        monkeypatch,
        "earnings_calendar",
        lambda tickers: ([EarningsEvent("AAPL", soon, 6)], []),
    )
    patch_loaders(
        monkeypatch,
        "ex_dividends",
        lambda tickers: [
            DividendEvent("MSFT", date.today() + timedelta(days=9), 9, 0.83, "EUR")
        ],
    )
    return paths


@pytest.fixture
def client(book) -> TestClient:
    return TestClient(fastapi_app)


def signed_in(client: TestClient, email: str = EMAIL) -> TestClient:
    client.cookies.set(
        session.COOKIE,
        session.mint({"email": email, "email_verified": True, "name": "T"}),
    )
    return client


def mint(client: TestClient) -> str:
    r = signed_in(client).post("/v1/earnings/feed")
    path = r.json()["path"]
    assert path.endswith(".ics")
    return "/v1" + path


def anonymous(path: str) -> TestClient:
    return TestClient(fastapi_app).get(path)


def unfold(text: str) -> list[str]:
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    return text.replace("\r\n ", "").split("\r\n")[:-1]


def test_the_link_is_made_once_and_is_not_the_address(client):
    first = mint(client)
    assert first == mint(client)
    assert "holder" not in first and accounts.slug(EMAIL) not in first
    assert len(first.rsplit("/", 2)[1]) == 43


def test_the_feed_answers_without_a_cookie(client):
    path = mint(client)
    response = anonymous(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")


def test_an_invented_token_is_a_404(client):
    mint(client)
    assert anonymous("/v1/earnings/feed/" + "a" * 43 + "/calendar.ics").status_code == 404
    assert anonymous("/v1/earnings/feed/short/calendar.ics").status_code == 404
    assert anonymous("/v1/earnings/feed//calendar.ics").status_code in (404, 405)


def test_rotating_ends_the_old_link(client):
    old = mint(client)
    new = "/v1" + signed_in(client).post("/v1/earnings/feed/rotate").json()["path"]
    assert new != old
    assert anonymous(old).status_code == 404
    assert anonymous(new).status_code == 200
    assert mint(client) == new


def test_a_guest_and_a_bearer_token_cannot_make_one(client, monkeypatch):
    assert TestClient(fastapi_app).post("/v1/earnings/feed").status_code in (401, 403)
    monkeypatch.setenv("API_TOKEN", "t")
    response = TestClient(fastapi_app).post(
        "/v1/earnings/feed?account=" + EMAIL,
        headers={"Authorization": "Bearer t"},
    )
    assert response.status_code == 403


def test_a_hand_edited_index_grants_nothing(client, book):
    path = mint(client)
    token = path.rsplit("/", 1)[1][:-4]
    (book.prefs.with_name(feed.FILE)).write_text('{"token": "x"}')
    assert feed.account_for(token) is None
    assert anonymous(path).status_code == 404


def test_the_text_is_valid_icalendar_with_stable_ids(client):
    path = mint(client)
    body = anonymous(path).text
    lines = unfold(body)
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-1] == "END:VCALENDAR"
    assert "VERSION:2.0" in lines
    assert any(line.startswith("PRODID:") for line in lines)
    assert any(line.startswith("X-WR-CALNAME:") for line in lines)
    # The two names' days, plus whatever filing dates the default residence has.
    assert lines.count("BEGIN:VEVENT") >= 2
    assert lines.count("BEGIN:VEVENT") == lines.count("END:VEVENT")
    soon = (date.today() + timedelta(days=6)).strftime("%Y%m%d")
    assert f"DTSTART;VALUE=DATE:{soon}" in lines
    assert "SUMMARY:AAPL · earnings" in lines
    assert "SUMMARY:MSFT · ex-dividend" in lines
    for line in lines:
        assert not line.startswith("DTSTART:") or "T" not in line
    again = unfold(anonymous(path).text)
    uids = [line for line in lines if line.startswith("UID:")]
    assert uids == [line for line in again if line.startswith("UID:")]
    assert len(set(uids)) == len(uids) >= 2
    for raw in body.split("\r\n"):
        assert len(raw.encode()) <= 75


# Fields a machine writes (the stamp's clock time, the dates, the hashed id):
# "200" turns up in them by chance, e.g. a DTSTAMP at 22:00:09 is T220009Z.
_MACHINE = ("UID:", "DTSTAMP:", "DTSTART", "DTEND")


def test_no_amount_or_size_leaks(client):
    lines = unfold(anonymous(mint(client)).text)
    text = [line for line in lines if not line.startswith(_MACHINE)]
    assert any(line.startswith("SUMMARY:") for line in text)
    for secret in ("0.83", "200", "EUR", "quantity", "shares"):
        assert not any(secret in line for line in text), secret


def test_long_lines_fold_on_character_boundaries():
    item = feed.Item("print", date(2026, 1, 2), "é" * 100, "X")
    text = feed.render([item], "t" * 43, "en", datetime(2026, 1, 1, tzinfo=UTC))
    for raw in text.split("\r\n"):
        assert len(raw.encode()) <= 75
    assert "SUMMARY:" + "é" * 100 in text.replace("\r\n ", "")


def test_text_is_escaped():
    item = feed.Item("print", date(2026, 1, 2), "a,b;c\\d", "X")
    text = feed.render([item], "t" * 43, "en", datetime(2026, 1, 1, tzinfo=UTC))
    assert r"SUMMARY:a\,b\;c\\d" in text


def test_a_cold_instance_restores_before_it_reads_or_writes(client, monkeypatch):
    """With a bucket, the first touch pulls the index and the account's file; a
    write from an empty local copy would replace everyone else's entries."""
    from stocks import storage

    other = {"0" * 64: "someone@else.test"}
    bucket = {feed.INDEX: other}
    pulled: list[object] = []

    def restore(path):
        pulled.append(path)
        if path in bucket:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(bucket[path]))
        return path in bucket

    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage, "restore", restore)
    monkeypatch.setattr(storage, "persist", lambda path: None)
    monkeypatch.setattr(storage, "_restored", set())
    mint(client)
    assert feed.INDEX in pulled
    assert "0" * 64 in json.loads(feed.INDEX.read_text())
