"""POST /v1/visit: the visit is dated, and what is unread is said."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stocks import accounts
from stocks.chat import conversations
from stocks.notify import schedule

from .test_api_prefs import (  # noqa: F401 — fixtures
    account,
    client,
    signed_in,
    token,
)


@pytest.fixture
def paths(account):  # noqa: F811
    old = (datetime.now(UTC).date() - timedelta(days=20)).isoformat()
    account.prefs.write_text(json.dumps({"language": "es", "last_seen": old}))
    return account


@pytest.fixture
def visit(signed_in):  # noqa: F811
    def ask(**body) -> dict:
        res = signed_in.post("/v1/visit", json=body)
        assert res.status_code == 200, res.text
        return res.json()

    return ask


def test_opening_the_app_keeps_the_summary_coming(paths, visit):
    """Signed in three weeks ago and here every day since: that account was
    written nothing after the first week."""
    today = datetime.now(UTC).date()
    assert schedule.lapsed(accounts.load_prefs(paths.prefs), today)
    assert visit() == {"unread": None}
    prefs = accounts.load_prefs(paths.prefs)
    assert not schedule.lapsed(prefs, today) and schedule.eligible(prefs, 0, today)
    assert prefs["language"] == "es"


def test_it_writes_once_a_day(paths, visit, monkeypatch):
    visit()
    wrote: list = []
    monkeypatch.setattr(accounts, "save_prefs", lambda *a, **k: wrote.append(a))
    visit()
    assert wrote == []


def test_an_unopened_summary_is_said_until_it_is_on_screen(paths, visit):
    cid = conversations.save_card_thread("2026-12-23", "Resumen diario · 23 dic",
                                         "Hoy", paths.chat)
    assert visit()["unread"] is None, "written, not sent"
    conversations.mark_scheduled(cid, "briefing", "2026-12-23", paths.chat)
    said = visit()["unread"]
    assert (said["id"], said["summary"]) == (cid, True)
    assert said["title"] == "Resumen diario · 23 dic"
    assert visit(reading=cid)["unread"] is None
