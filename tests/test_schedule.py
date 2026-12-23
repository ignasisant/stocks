"""Scheduled runs: the one summary a day (the AI briefing) at the account's own
time or after the US close, filed as a chat thread and pushed to open it; and
the Friday email.

What is tested here:

* when a run comes due — the account's local wall clock and weekdays, a
  catch-up window that stops a missed run going out at midnight, never twice
  the same local day, and across a daylight-saving change;
* the settings as the app applies them, a bad stored value read as the
  default; the next day's card built after each US close, whoever reads it,
  and pushed right then to a reader who takes it in the evening;
* the tick: runs marked done even when they fail, and the ones it could not
  start left for the next tick;
* each run's thread: listed with its job, rated, and opened for the model
  with what it was — the retired runs' threads too;
* the route: the API token alone, one tick at a time; the settings: a zone
  that does not exist and a job that does not exist are refused.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api import scheduled
from stocks.api.app import app as fastapi_app
from stocks.chat import conversations, daily, engine
from stocks.notify import schedule
from tests.patching import patch_loaders

MADRID = ZoneInfo("Europe/Madrid")
WEEKDAYS = [0, 1, 2, 3, 4]


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


# ------------------------------------------------------------------ due


def test_a_run_is_due_from_its_local_time_on_a_listed_day():
    morning = {"on": True, "time": "08:30", "days": WEEKDAYS}
    # Monday 2 Nov 2026, Madrid on winter time (UTC+1).
    assert schedule.due(morning, MADRID, at("2026-11-02T07:29"), None) is None
    assert schedule.due(morning, MADRID, at("2026-11-02T07:31"), None) == date(
        2026, 11, 2
    )


def test_summer_time_moves_the_utc_instant_not_the_local_one():
    morning = {"on": True, "time": "08:30", "days": WEEKDAYS}
    # Wednesday 1 Jul 2026, UTC+2: 06:31 UTC is 08:31 in Madrid.
    assert schedule.due(morning, MADRID, at("2026-07-01T06:31"), None) == date(2026, 7, 1)
    assert schedule.due(morning, MADRID, at("2026-07-01T06:29"), None) is None


def test_not_on_a_day_left_out_nor_switched_off():
    morning = {"on": True, "time": "08:30", "days": WEEKDAYS}
    saturday = at("2026-10-31T09:00")
    assert schedule.due(morning, MADRID, saturday, None) is None
    off = {**morning, "on": False}
    assert schedule.due(off, MADRID, at("2026-11-02T09:00"), None) is None


def test_never_twice_the_same_local_day():
    morning = {"on": True, "time": "08:30", "days": WEEKDAYS}
    now = at("2026-11-02T09:00")
    assert schedule.due(morning, MADRID, now, "2026-11-02") is None
    assert schedule.due(morning, MADRID, now, "2026-10-30") == date(2026, 11, 2)


def test_a_missed_run_goes_out_late_but_not_past_the_catch_up():
    morning = {"on": True, "time": "08:30", "days": WEEKDAYS}
    assert schedule.due(morning, MADRID, at("2026-11-02T13:00"), None) == date(
        2026, 11, 2
    )
    assert schedule.due(morning, MADRID, at("2026-11-02T14:00"), None) is None


def test_a_late_slot_catches_up_across_midnight_as_its_own_day():
    evening = {"on": True, "time": "22:30", "days": WEEKDAYS}
    # Friday 22:30 Madrid missed; 00:30 Saturday local still delivers Friday's.
    assert schedule.due(evening, MADRID, at("2026-10-30T23:30"), None) == date(
        2026, 10, 30
    )
    assert schedule.due(evening, MADRID, at("2026-10-30T23:30"), "2026-10-30") is None


# ------------------------------------------------------------------ settings


def test_defaults_until_set_and_a_bad_value_reads_as_the_default():
    assert schedule.slots({}) == {
        job: {"on": True, **schedule.DEFAULTS[job]} for job in schedule.JOBS
    }
    prefs = {
        "notify_briefing": False,
        "schedules": {"briefing": {"time": "25:99", "days": [5, 5, 9, 1], "close": 1}},
    }
    briefing = schedule.slot(prefs, "briefing")
    assert briefing == {"on": False, "time": "08:30", "days": [1, 5], "close": False}


def test_one_summary_a_day_is_all_that_is_scheduled():
    """The evening numbers and the Sunday review were retired: one push a
    day, the briefing, and a stored setting for either is ignored."""
    assert schedule.JOBS == ("briefing",)
    prefs = {"notify_digest": True, "schedules": {"weekly": {"time": "18:00"}}}
    assert set(schedule.slots(prefs)) == {"briefing"}


def test_an_unknown_zone_is_the_default_one():
    assert schedule.zone({"timezone": "Mars/Olympus"}) == MADRID
    assert schedule.zone({"timezone": "America/New_York"}) == ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        ("2026-11-02T21:47", None),  # Monday 16:47 New York: after hours still on
        ("2026-11-03T01:10", None),  # 20:10: the window shut, the prints land
        ("2026-11-03T01:15", date(2026, 11, 2)),  # 20:15: Monday's session
        ("2026-11-03T07:20", None),  # past the catch-up
        ("2026-11-01T01:15", None),  # Saturday: no session
        ("2026-11-27T01:15", None),  # Thanksgiving: no session
        ("2026-07-07T00:15", date(2026, 7, 6)),  # summer time, same 20:15
    ],
)
def test_the_card_is_built_after_each_us_close(utc, expected):
    assert schedule.card_due(at(utc), None) == expected
    assert schedule.card_due(at(utc), expected) is None  # once a session


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        ("2026-11-02T21:29", None),  # Monday 16:29 New York
        ("2026-11-02T21:30", date(2026, 11, 2)),  # 16:30: the session closed
        ("2026-07-06T20:30", date(2026, 7, 6)),  # summer time, same 16:30
    ],
)
def test_an_evening_readers_card_is_built_at_the_close(utc, expected):
    evening = {"schedules": {"briefing": {"close": True}}}
    assert schedule.turnover(evening) == daily.CLOSE_AT
    assert schedule.turnover({}) == daily.BRIEF_AT
    assert schedule.card_due(at(utc), None, schedule.turnover(evening)) == expected


def test_an_evening_slot_keeps_no_clock_and_goes_with_its_card():
    evening = {
        "schedules": {"briefing": {"time": "08:30", "days": WEEKDAYS, "close": True}}
    }
    # Its kept 08:30 never fires on its own.
    assert schedule.due(schedule.slot(evening, "briefing"), MADRID,
                        at("2026-11-02T07:31"), None) is None
    monday = date(2026, 11, 2)
    assert schedule.close_due(evening, monday, None) == monday
    assert schedule.close_due(evening, monday, "2026-11-02") is None  # once a day
    assert schedule.close_due({**evening, "notify_briefing": False}, monday, None) is None
    assert schedule.close_due({}, monday, None) is None  # a morning reader
    friday_off = {"schedules": {"briefing": {"days": [0], "close": True}}}
    assert schedule.close_due(friday_off, date(2026, 11, 6), None) is None


def test_switching_to_the_evening_does_not_send_a_second_one_that_day():
    """The morning one went out today; tonight's close would be a second."""
    evening = {"schedules": {"briefing": {"close": True}}}
    assert schedule.close_due(evening, date(2026, 11, 3), "2026-11-03") is None


def test_runs_are_spent_on_accounts_somebody_reads():
    """A device reads it in the push; a reader who came in the last days
    opens it. Anyone else gets theirs written when they open Home."""
    today = date(2026, 10, 31)
    assert schedule.eligible({}, devices=1, today=today)
    assert schedule.eligible({"last_seen": "2026-10-28T10:00:00Z"}, 0, today)
    assert not schedule.eligible({"last_seen": "2026-10-20"}, 0, today)
    assert not schedule.eligible({}, 0, today)


def test_a_week_away_gets_no_daily_card_even_with_a_device():
    """Away seven days or more, or never seen through the web: no card and
    no briefing, device or not."""
    today = date(2026, 10, 31)
    assert not schedule.lapsed({"last_seen": "2026-10-25"}, today)
    assert schedule.lapsed({"last_seen": "2026-10-24"}, today)
    assert schedule.lapsed({}, today)


def test_the_plan_writes_no_card_for_a_lapsed_account_with_a_device(
    account, monkeypatch
):
    account.paths.prefs.write_text(json.dumps(
        {"language": "en", "last_seen": "2026-10-25", "email": "a@example.com"}))
    monkeypatch.setattr(schedule, "_roster", lambda: [("jane", account.paths)])
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    monkeypatch.setattr("stocks.notify.webpush.devices", lambda path: 1)
    # Monday 08:45 Madrid, the briefing's slot: nothing, a week after the visit.
    assert schedule.plan(at("2026-11-02T07:45")) == []


def test_the_test_accounts_are_told_apart_by_address_or_slug():
    assert schedule.synthetic("x", {"email": "e2e-4242-1@example.com"})
    assert schedule.synthetic("x", {"email": "ai-eval@topstocks.eval"})
    assert schedule.synthetic("e2e_4242_1_example_com_e1969156", {})
    assert schedule.synthetic("ai_eval_topstocks_eval_ed4a2b42", {})
    assert not schedule.synthetic("jane_example_com_1a2b3c4d",
                                  {"email": "jane@example.com"})
    assert not schedule.synthetic("ignasi484_gmail_com_764f11fe",
                                  {"email": "ignasi484@gmail.com"})


# ------------------------------------------------------------------ the tick


@pytest.fixture(autouse=True)
def _no_trim(monkeypatch):
    """A real `memstat.trim` is a full collection of the test process: on a
    loaded run it takes long enough to move the pacing these tests read."""
    from stocks import memstat

    monkeypatch.setattr(memstat, "trim", lambda: {})


@pytest.fixture
def account(tmp_path, monkeypatch) -> schedule.Account:
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    paths = accounts.paths_in(tmp_path / "jane")
    paths.root.mkdir(parents=True)
    paths.prefs.write_text(json.dumps({"language": "en"}))
    return schedule.Account("jane", paths, {"language": "en"})


def test_a_briefing_that_fails_gets_three_goes_and_is_then_marked_run(
        account, monkeypatch):
    """A morning whose first try failed used to be a morning with no summary;
    a try every tick until the catch-up closed would pay for the same failure
    each time."""

    def broken(acc, day):
        raise RuntimeError("model down")

    monkeypatch.setitem(schedule.RUNNERS, "briefing", broken)
    for _ in range(schedule.MAX_TRIES - 1):
        status = schedule.run(account, "briefing", date(2026, 11, 2))
        assert status == "error: RuntimeError"
        assert "schedule_last" not in json.loads(account.paths.prefs.read_text())
    schedule.run(account, "briefing", date(2026, 11, 2))
    stored = json.loads(account.paths.prefs.read_text())
    assert stored["schedule_last"] == {"briefing": "2026-11-02"}
    assert stored["language"] == "en"


def test_runs_past_the_budget_wait_for_the_next_tick(account, monkeypatch):
    account.runs = [("card", date(2026, 11, 2)), ("briefing", date(2026, 11, 2))]
    monkeypatch.setattr(schedule, "plan", lambda now: [account])
    monkeypatch.setattr(schedule, "MODEL_GAP_S", 0.0)
    ran: list[str] = []
    monkeypatch.setitem(
        schedule.RUNNERS, "card", lambda a, d: ran.append("card") or "filed"
    )
    monkeypatch.setitem(
        schedule.RUNNERS, "briefing", lambda a, d: ran.append("briefing") or "filed"
    )

    assert schedule.tick(at("2026-11-02T22:00"), budget_s=-1) == {
        "due": 2,
        "ran": 0,
        "deferred": 2,
        "failed": 0,
    }
    assert ran == []
    assert schedule.tick(at("2026-11-02T22:00")) == {
        "due": 2, "ran": 2, "deferred": 0, "failed": 0,
    }
    assert ran == ["card", "briefing"]


def _named(account: schedule.Account, label: str, devices: int = 0) -> schedule.Account:
    return dataclasses.replace(account, label=label, devices=devices,
                               runs=[("card", date(2026, 11, 2))])


def test_runs_that_write_with_a_model_go_a_minute_apart_pushed_first(
        account, monkeypatch):
    """Ten cards started together hit the free chain's per-minute limit
    and spilled onto the next provider's daily allowance."""
    work = [_named(account, "ann"), _named(account, "bob"),
            _named(account, "cat", devices=1)]
    monkeypatch.setattr(schedule, "plan", lambda now: work)
    ran: list[str] = []
    monkeypatch.setattr(schedule, "run",
                        lambda a, job, day: ran.append(a.label) or "filed")
    pauses: list[float] = []
    monkeypatch.setattr(schedule, "_pause", pauses.append)

    out = schedule.tick(at("2026-11-03T01:15"), budget_s=100)

    assert ran == ["cat", "ann"]
    assert out == {"due": 3, "ran": 2, "deferred": 1, "failed": 0}
    assert [round(p) for p in pauses] == [0, 60]


def test_an_account_on_its_own_key_is_not_queued_behind_the_others(
        account, monkeypatch):
    """Its key's per-minute limit is its own: the pacing is for the free
    chain the others share."""
    from types import SimpleNamespace

    from stocks.chat.engine import providers

    own = dataclasses.replace(_named(account, "own"), prefs={"own": True})
    work = [_named(account, "ann"), _named(account, "bob"), own]
    monkeypatch.setattr(schedule, "plan", lambda now: work)
    monkeypatch.setattr(providers, "attempts", lambda prefs: [
        (SimpleNamespace(id="gemini" if prefs.get("own") else "free"), "", "")])
    ran: list[str] = []
    monkeypatch.setattr(schedule, "run",
                        lambda a, job, day: ran.append(a.label) or "filed")
    pauses: list[float] = []
    monkeypatch.setattr(schedule, "_pause", pauses.append)

    out = schedule.tick(at("2026-11-03T01:15"), budget_s=100)

    # Queued third it would start at 120 s, past the budget.
    assert sorted(ran) == ["ann", "bob", "own"]
    assert out == {"due": 3, "ran": 3, "deferred": 0, "failed": 0}
    assert [round(p) for p in pauses] == [0, 60]


def test_cards_are_built_one_at_a_time_and_hand_their_memory_back(
        account, monkeypatch):
    """Each card holds a whole book and its closes (~100 MB); three built at
    once took prod to 953.6 of 1024 MB (2026-11-28 01:32, PERF-16)."""
    import threading
    import time
    from types import SimpleNamespace

    from stocks import memstat
    from stocks.chat.engine import providers

    work = [dataclasses.replace(_named(account, n), prefs={"own": True})
            for n in ("ann", "bob", "cat", "dan", "eve")]
    monkeypatch.setattr(schedule, "plan", lambda now: work)
    monkeypatch.setattr(providers, "attempts", lambda prefs: [
        (SimpleNamespace(id="gemini"), "", "")])
    lock = threading.Lock()
    building = [0]
    most = [0]

    def build(a, job, day):
        with lock:
            building[0] += 1
            most[0] = max(most[0], building[0])
        time.sleep(0.02)
        with lock:
            building[0] -= 1
        return "filed"

    monkeypatch.setattr(schedule, "run", build)
    trims: list[int] = []
    monkeypatch.setattr(memstat, "trim", lambda: trims.append(1) or {})

    out = schedule.tick(at("2026-11-03T01:15"), budget_s=100)

    assert out == {"due": 5, "ran": 5, "deferred": 0, "failed": 0}
    assert most[0] == 1
    assert len(trims) == 5


def test_a_run_and_the_threads_it_starts_log_under_the_account(
        account, monkeypatch):
    """The night's key fallbacks came in without a name: the card's
    generation runs on a thread of its own."""
    import threading

    from stocks import cpu_hold, obs

    seen: list[str | None] = []

    def job(a, day):
        seen.append(obs.current().get("user"))
        cpu_hold.spawn("t", lambda: seen.append(obs.current().get("user"))).join()
        return "filed"

    monkeypatch.setitem(schedule.RUNNERS, "card", job)
    monkeypatch.setattr(cpu_hold, "keep", lambda done: None)
    monkeypatch.setattr(accounts, "update_prefs", lambda *a, **k: None)
    schedule.run(_named(account, "jane"), "card", date(2026, 11, 2))
    assert seen == ["jane", "jane"]
    assert threading.current_thread() is threading.main_thread()
    assert obs.current().get("user") is None


def test_a_briefing_with_its_card_written_is_not_held_back(account, monkeypatch):
    from stocks.views import briefing, daily_card

    monday = date(2026, 11, 2)
    monkeypatch.setattr(briefing, "now_day", lambda paths: (None, monday))
    monkeypatch.setattr(daily_card, "stored",
                        lambda paths: dataclasses.make_dataclass("C", ["day"])(
                            monday.isoformat()))
    assert not schedule._spends(account, "briefing")
    assert schedule._spends(account, "card")
    monkeypatch.setattr(daily_card, "stored", lambda paths: None)
    assert schedule._spends(account, "briefing")


def test_the_plan_skips_the_test_accounts(account, monkeypatch):
    account.paths.prefs.write_text(json.dumps(
        {"language": "en", "last_seen": "2026-11-02", "email": "ai-eval@topstocks.eval"}))
    monkeypatch.setattr(schedule, "_roster", lambda: [("jane", account.paths)])
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    assert schedule.plan(at("2026-11-03T01:15")) == []


def test_the_plan_takes_only_whats_due(account, monkeypatch):
    account.paths.prefs.write_text(
        json.dumps(
            {
                "language": "en",
                "last_seen": "2026-11-01",
                "schedule_last": {"briefing": "2026-11-02"},
            }
        )
    )
    monkeypatch.setattr(schedule, "_roster", lambda: [("jane", account.paths)])
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    # Monday 08:45 Madrid: the briefing already went out, nothing else is due.
    assert schedule.plan(at("2026-11-02T07:45")) == []
    # 02:15: the next day's card, after the US after-hours — and nothing
    # else: there is no evening push any more.
    (due,) = schedule.plan(at("2026-11-03T01:15"))
    assert due.runs == [("card", date(2026, 11, 2))]


def test_an_evening_reader_gets_the_card_pushed_as_it_is_written(account, monkeypatch):
    account.paths.prefs.write_text(
        json.dumps(
            {
                "language": "en",
                "last_seen": "2026-11-01",
                "schedules": {"briefing": {"time": "08:30", "close": True}},
            }
        )
    )
    monkeypatch.setattr(schedule, "_roster", lambda: [("jane", account.paths)])
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    # Monday 08:45 Madrid: the kept morning time sends nothing.
    assert schedule.plan(at("2026-11-02T07:45")) == []
    # 16:30 New York: the card, then its push, in the one tick.
    monday = date(2026, 11, 2)
    (due,) = schedule.plan(at("2026-11-02T21:30"))
    assert due.runs == [("card", monday), ("briefing", monday)]


# ------------------------------------------------------------------ the email

FRIDAY = date(2026, 11, 6)


class _Paths:
    db = Path("portfolio.db")


@pytest.fixture
def imported(monkeypatch):
    from stocks.portfolio import demo

    monkeypatch.setattr(demo, "has_real", lambda db: True)


def test_the_email_goes_out_friday_night_after_the_us_close(imported):
    prefs = {"email": "a@example.com"}
    # 23:00 Madrid on winter time is 22:00 UTC.
    assert schedule.email_due(prefs, _Paths, at("2026-11-06T21:59"), None) is None
    assert schedule.email_due(prefs, _Paths, at("2026-11-06T22:01"), None) == FRIDAY
    assert schedule.email_due(prefs, _Paths, at("2026-11-06T22:01"), "2026-11-06") is None
    assert schedule.email_due(prefs, _Paths, at("2026-11-05T22:01"), None) is None


def test_no_email_without_an_address_or_once_switched_off(imported):
    now = at("2026-11-06T22:01")
    assert schedule.email_due({}, _Paths, now, None) is None
    off = {"email": "a@example.com", "notify_weekly_email": False}
    assert schedule.email_due(off, _Paths, now, None) is None


def test_the_onboarding_sample_is_not_a_book_to_report(monkeypatch):
    from stocks.portfolio import demo

    monkeypatch.setattr(demo, "has_real", lambda db: False)
    prefs = {"email": "a@example.com"}
    assert schedule.email_due(prefs, _Paths, at("2026-11-06T22:01"), None) is None


def test_an_account_with_no_device_and_no_visit_still_gets_the_email(
    account, monkeypatch, imported
):
    account.paths.prefs.write_text(json.dumps({"email": "a@example.com"}))
    monkeypatch.setattr(schedule, "_roster", lambda: [("jane", account.paths)])
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    (due,) = schedule.plan(at("2026-11-06T22:01"))
    assert due.runs == [("weekly_email", FRIDAY)]


# ------------------------------------------------------------------ the thread


@pytest.fixture
def chat(tmp_path) -> Path:
    return tmp_path / "chat.json"


def test_a_retired_runs_thread_still_opens_for_the_model():
    """Threads the evening numbers filed before they were retired stay in
    readers' books, and can still be written in."""
    history = [
        {
            "role": "assistant",
            "content": "**€48,230**",
            "scheduled": "digest",
            "run": "2026-11-02",
        },
        {"role": "user", "content": "why did NVDA move?"},
    ]
    opener, said, asked = engine.recent(history)
    assert opener["role"] == "user" and "2026-11-02" in opener["content"]
    assert said["content"] == "**€48,230**" and asked["role"] == "user"


def test_the_briefing_thread_is_the_cards_marked(chat, monkeypatch):
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    card = daily.DailyAction(
        day="2026-11-02",
        headline="h",
        bullets=["x"],
        lang="en",
        as_of="2026-10-30",
        items=[{"key": "k", "kind": "", "line": "x", "tickers": []}],
    )
    cid = daily.record(chat, card)
    assert conversations.mark_scheduled(cid, "briefing", "2026-11-02", chat)
    listed = conversations.list_conversations(chat, cards=False)
    meta = next(c for c in listed if c["id"] == cid)
    assert meta["scheduled"] == "briefing" and meta["daily"] == "2026-11-02"
    assert not conversations.mark_scheduled("nope", "briefing", "2026-11-02", chat)
    (turn,) = conversations.load_chat(chat, cid)
    assert conversations.rate_turn(turn["id"], "up", chat)["thread"] == cid


def test_the_briefing_notification_carries_the_way_to_its_clock(account, monkeypatch):
    from stocks.views import briefing, daily_card

    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    card = daily.DailyAction(day="2026-11-03", headline="Trim NVDA", bullets=["x"],
                             lang="en", as_of="2026-11-02",
                             items=[{"key": "k", "kind": "", "line": "x", "tickers": []}])
    monkeypatch.setattr(daily_card, "request", lambda paths, lang, force: None)
    monkeypatch.setattr(daily_card, "stored", lambda paths: card)
    monkeypatch.setattr(briefing, "running", lambda paths: None)
    now = datetime(2026, 11, 3, 8, 30, tzinfo=MADRID)
    monkeypatch.setattr(briefing, "now_day", lambda paths=None: (now, date(2026, 11, 3)))
    sent: list[dict] = []
    monkeypatch.setattr(
        schedule, "_push", lambda acc, message, job: sent.append(message) or 1
    )

    assert schedule._briefing(account, date(2026, 11, 3)) == "filed, pushed 1"
    (message,) = sent
    (change,) = message["actions"]
    assert change["url"] == "/profile?tab=notify&edit=briefing"
    assert change["title"] == "Change time"


def test_the_notification_opens_the_thread():
    assert schedule.thread_url("a b/c") == "/?thread=a%20b%2Fc"
    assert schedule.thread_url("c_1", "review") == "/review?thread=c_1"


def test_the_briefing_lands_on_the_review_once_there_is_a_book(account, monkeypatch):
    from stocks.portfolio import ledger

    held: list[bool] = [False]
    monkeypatch.setattr(ledger, "has_transactions", lambda path: held[0])
    assert schedule._landing(account) == ""
    held[0] = True
    assert schedule._landing(account) == "review"

    def broken(path):
        raise OSError("no ledger")

    monkeypatch.setattr(ledger, "has_transactions", broken)
    assert schedule._landing(account) == ""


# ------------------------------------------------------------------ the route

TOKEN = "s3cret-token"


@pytest.fixture
def client(monkeypatch) -> TestClient:
    monkeypatch.setenv("API_TOKEN", TOKEN)
    return TestClient(fastapi_app)


@pytest.fixture
def ticked(monkeypatch):
    from stocks import cache

    calls: list[bool] = []

    def fake(now=None, budget_s=schedule.TICK_BUDGET_S):
        calls.append(cache.SYNC.get())
        return {"due": 1, "ran": 1, "deferred": 0}

    monkeypatch.setattr(schedule, "tick", fake)
    return calls


def test_the_tick_wants_the_api_token(client, ticked, monkeypatch):
    from stocks import session

    assert client.post("/v1/schedule/tick").status_code == 401
    monkeypatch.setattr(session, "signed_in_email", lambda cookies: "a@example.com")
    assert client.post("/v1/schedule/tick").status_code == 401
    assert ticked == []


def test_the_tick_runs_in_place_and_once_at_a_time(client, ticked):
    res = client.post("/v1/schedule/tick", headers={"Authorization": f"Bearer {TOKEN}"})
    assert res.json() == {"due": 1, "ran": 1, "deferred": 0}
    assert ticked == [True]
    assert scheduled._running.acquire(blocking=False)
    try:
        busy = client.post(
            "/v1/schedule/tick", headers={"Authorization": f"Bearer {TOKEN}"}
        )
    finally:
        scheduled._running.release()
    assert busy.json() == {"busy": True}
    assert ticked == [True]


def test_failed_runs_are_counted_and_a_tick_with_only_failures_is_a_503(
        account, monkeypatch, client):
    """A 200 whatever happened meant Cloud Scheduler never saw a failed tick.
    Every run failing, or no roster to run from, is a 503 it records; some
    failing among others that went out stays a 200, with the count."""
    account.runs = [("card", date(2026, 11, 2)), ("briefing", date(2026, 11, 2))]
    monkeypatch.setattr(schedule, "plan", lambda now: [account])
    monkeypatch.setattr(schedule, "MODEL_GAP_S", 0.0)
    monkeypatch.setattr(schedule, "_pause", lambda s: None)
    status = {"card": "error: RuntimeError", "briefing": "filed"}
    monkeypatch.setattr(schedule, "run", lambda a, job, day: status[job])
    auth = {"Authorization": f"Bearer {TOKEN}"}

    some = client.post("/v1/schedule/tick", headers=auth)
    assert some.status_code == 200
    assert some.json() == {"due": 2, "ran": 2, "deferred": 0, "failed": 1}

    status["briefing"] = "error: TimeoutError"
    every = client.post("/v1/schedule/tick", headers=auth)
    assert every.status_code == 503
    assert every.json()["detail"] == {"due": 2, "ran": 2, "deferred": 0, "failed": 2}

    def down(now):
        raise OSError("bucket down")

    monkeypatch.setattr(schedule, "plan", down)
    roster = client.post("/v1/schedule/tick", headers=auth)
    assert roster.status_code == 503
    assert roster.json()["detail"]["error"] == "roster"

    monkeypatch.setattr(schedule, "plan", lambda now: [])
    idle = client.post("/v1/schedule/tick", headers=auth)
    assert idle.status_code == 200, "nothing due is not a failure"


# ------------------------------------------------------------------ the settings

EMAIL = "holder@example.com"


@pytest.fixture
def signed_in(client, sign_in, tmp_path, monkeypatch):

    paths = accounts.paths_for(EMAIL, None, users_dir=tmp_path / "users")
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n")
    paths.prefs.write_text(json.dumps({"currency": "EUR", "notify_briefing": True}))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=None: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    session = sign_in(client, EMAIL)
    session.paths = paths
    return session


def test_a_run_is_timed_and_switched_whole(signed_in):
    res = signed_in.put(
        "/v1/schedules/briefing", json={"on": False, "time": "7:05", "days": [6, 5, 5]}
    )
    assert res.status_code == 200
    assert res.json()["schedules"] == {
        "briefing": {"on": False, "time": "07:05", "days": [5, 6], "close": False}
    }
    assert res.json()["notify_briefing"] is False
    stored = json.loads(signed_in.paths.prefs.read_text())
    assert stored["schedules"] == {
        "briefing": {"time": "07:05", "days": [5, 6], "close": False}
    }


def test_timing_a_run_keeps_a_schedule_saved_while_it_waited(signed_in):
    """The route merges into `schedules`; reading it outside the prefs lock
    let an edit that held the lock at that moment be written over."""
    import threading

    prefs = signed_in.paths.prefs
    holding, release = threading.Event(), threading.Event()

    def other_writer():
        with accounts.prefs_lock(prefs):
            holding.set()
            release.wait(5)
            accounts.update_prefs(prefs, {"schedules": {"other": {"time": "09:00"}}})

    writer = threading.Thread(target=other_writer)
    writer.start()
    holding.wait(5)
    threading.Timer(0.2, release.set).start()
    res = signed_in.put(
        "/v1/schedules/briefing", json={"on": True, "time": "8:00", "days": [0]}
    )
    writer.join()
    assert res.status_code == 200
    stored = json.loads(prefs.read_text())["schedules"]
    assert stored["other"] == {"time": "09:00"}
    assert stored["briefing"]["time"] == "08:00"


def test_the_summary_moves_to_the_evening_keeping_its_time(signed_in):
    res = signed_in.put(
        "/v1/schedules/briefing",
        json={"on": True, "time": "08:30", "days": [0, 1, 2, 3, 4], "close": True},
    )
    slot = res.json()["schedules"]["briefing"]
    assert slot["close"] is True and slot["time"] == "08:30"


@pytest.mark.parametrize(
    "job, body",
    [
        ("lunch", {"on": True, "time": "12:00", "days": [0]}),
        ("digest", {"on": True, "time": "12:00", "days": [0]}),  # retired
        ("briefing", {"on": True, "time": "noon", "days": [0]}),
        ("briefing", {"on": True, "time": "12:00", "days": [7]}),
    ],
)
def test_a_run_the_app_cannot_keep_is_refused(signed_in, job, body):
    assert signed_in.put(f"/v1/schedules/{job}", json=body).status_code in (404, 422)


def test_the_browser_sends_its_zone_and_a_made_up_one_is_refused(signed_in):
    assert (
        signed_in.patch("/v1/prefs", json={"timezone": "Mars/Olympus"}).status_code == 422
    )
    res = signed_in.patch("/v1/prefs", json={"timezone": "America/New_York"})
    assert res.json()["timezone"] == "America/New_York"


def test_a_token_cannot_time_anybodys_runs(signed_in):
    res = TestClient(fastapi_app).put(
        "/v1/schedules/briefing",
        params={"account": EMAIL},
        headers={"Authorization": f"Bearer {TOKEN}"},
        json={"on": True, "time": "12:00", "days": [0]},
    )
    assert res.status_code == 403


# ------------------------------------------------------------------ restore


def test_a_reboot_restores_the_devices_it_pushes_to(tmp_path, monkeypatch):
    """The push and device lists were left out of the restore, so after a
    reboot the server pushed to nobody."""
    from stocks import storage

    restored: list[Path] = []
    monkeypatch.setattr(
        storage, "restore_once", lambda group, files: restored.extend(files)
    )
    paths = accounts.paths_in(tmp_path / "jane")
    accounts.restore_account(paths, seed=False)
    assert {paths.push, paths.devices, paths.journal, paths.verdicts} <= set(restored)


def test_the_briefing_files_the_card_the_evening_wrote(account, monkeypatch):
    """The card job wrote Tuesday's card on Monday night; Tuesday's briefing
    files it without asking a model again, and a card left from an older day
    is not pushed as this one."""
    from stocks.views import briefing, daily_card

    card = daily.DailyAction(day="2026-11-03", headline="h", bullets=["x"],
                             lang="en", as_of="2026-11-02")
    asked: list[bool] = []
    monkeypatch.setattr(daily_card, "request",
                        lambda paths, lang, force: asked.append(force))
    monkeypatch.setattr(daily_card, "stored", lambda paths: card)
    monkeypatch.setattr(briefing, "running", lambda paths: None)
    now = datetime(2026, 11, 3, 8, 30, tzinfo=MADRID)
    day = {"d": date(2026, 11, 3)}
    monkeypatch.setattr(briefing, "now_day", lambda paths=None: (now, day["d"]))
    assert schedule._card(account, date(2026, 11, 2)) == "llm: 2026-11-03"
    assert asked == [False]

    day["d"] = date(2026, 11, 4)
    assert schedule._briefing(account, date(2026, 11, 4)) == "skipped: no card"


def _card_threads(chat) -> list[dict]:
    """The card threads the panel lists (beside the reader's own)."""
    return [c for c in conversations.list_conversations(chat, cards=False)
            if c.get("daily")]


def _late_generation(account, monkeypatch, *, stored=None):
    """A generation that outlasts the briefing's wait: its job is still out,
    with the computed card Home shows meanwhile."""
    from stocks.views import briefing, daily_card

    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    stand_in = daily.DailyAction(
        day="2026-11-16", headline="Book +0.4 % on Friday", bullets=["x"], lang="en",
        as_of="2026-11-13", source="computed",
        items=[{"key": "k", "kind": "", "line": "NVDA led", "tickers": []}])
    job = briefing.Job(key=("k",), forced=False, computed=stand_in)
    monkeypatch.setattr(daily_card, "request", lambda paths, lang, force: None)
    monkeypatch.setattr(daily_card, "stored", lambda paths: stored)
    monkeypatch.setattr(briefing, "running", lambda paths: job)
    now = datetime(2026, 11, 16, 8, 30, tzinfo=MADRID)
    monkeypatch.setattr(briefing, "now_day", lambda paths=None: (now, date(2026, 11, 16)))
    monkeypatch.setattr(schedule, "BRIEFING_WAIT_S", 0.0)
    monkeypatch.setattr(schedule.clock, "sleep", lambda s: None)
    sent: list[dict] = []
    monkeypatch.setattr(
        schedule, "_push", lambda acc, message, job: sent.append(message) or 1
    )
    return stand_in, sent


def test_a_late_card_briefing_files_and_pushes_the_stand_in(account, monkeypatch):
    """A Monday at 08:30: no session closed the evening before, so every
    account's card is written at once and the models outlast the wait. The
    run ended "skipped: no card" and was marked run: no push that day, and
    the card that landed minutes later sat in a thread the list never showed."""
    stand_in, sent = _late_generation(account, monkeypatch)
    chat = account.paths.chat

    assert schedule._briefing(account, date(2026, 11, 16)) == "filed, pushed 1"
    (message,) = sent
    (thread,) = _card_threads(chat)
    assert thread["scheduled"] == "briefing" and thread["daily"] == "2026-11-16"
    assert message["url"] == f"/?thread={thread['id']}"
    assert "Book +0.4 % on Friday" in message["body"]

    # The model's card, when it lands, goes under the one the notification
    # said: the reader opens it on the words they pressed.
    written = daily.DailyAction(day="2026-11-16", headline="Trim NVDA into strength",
                                bullets=["x"], lang="en", as_of="2026-11-13")
    assert daily.filed(None, written, chat) == thread["id"]
    (listed,) = _card_threads(chat)
    assert listed["id"] == thread["id"] and listed["scheduled"] == "briefing"
    told, better = conversations.load_chat(chat, thread["id"])
    assert "Book +0.4 % on Friday" in told["content"]
    assert "Trim NVDA into strength" in better["content"]
    # A third version takes the second's place, never the pushed one's.
    daily.filed(None, dataclasses.replace(written, headline="Hold"), chat)
    told, better = conversations.load_chat(chat, thread["id"])
    assert "Friday" in told["content"] and "Hold" in better["content"]


def test_an_evening_summary_is_named_by_its_session(account, monkeypatch):
    """Friday's, pushed on Friday evening, stands for Saturday's card: it was
    titled with the Saturday."""
    from stocks.views import briefing, daily_card

    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    card = daily.DailyAction(day="2026-11-14", headline="h", bullets=["x"],
                             lang="es", as_of="2026-11-13")
    monkeypatch.setattr(daily_card, "request", lambda paths, lang, force: None)
    monkeypatch.setattr(daily_card, "stored", lambda paths: card)
    monkeypatch.setattr(briefing, "running", lambda paths: None)
    now = datetime(2026, 11, 13, 22, 35, tzinfo=MADRID)
    monkeypatch.setattr(briefing, "now_day", lambda paths=None: (now, date(2026, 11, 14)))
    sent: list[dict] = []
    monkeypatch.setattr(
        schedule, "_push", lambda acc, message, job: sent.append(message) or 1
    )
    schedule._briefing(account, date(2026, 11, 13))
    assert sent[0]["title"] == "Resumen diario · 13 nov"
    (thread,) = _card_threads(account.paths.chat)
    assert thread["title"] == "Resumen diario · 13 nov"
    assert thread["unread"]


def test_an_evening_summary_the_tick_had_no_time_for_goes_out_on_the_next():
    """The card's run ended past the tick's budget and its briefing was left
    for a next tick that never looked: the card was marked run."""
    prefs = {"schedules": {"briefing": {"close": True}}}
    last = {"card": "2026-11-13"}
    ny = daily.CLOSE_ZONE

    def owed(hour, last=last, day=13):
        return schedule.close_owed(
            prefs, datetime(2026, 11, day, hour, 45, tzinfo=ny), last)

    assert owed(16) == owed(21) == date(2026, 11, 13)
    assert owed(23) is None, "past the catch-up"
    assert owed(16, {**last, "briefing": "2026-11-13"}) is None, "it went out"
    assert owed(16, {}) is None, "its card is still to be written"
    assert schedule.close_owed({}, datetime(2026, 11, 13, 21, 0, tzinfo=ny), last) is None


def test_a_push_no_device_took_is_tried_again(account, monkeypatch):
    assert schedule._status(0, 2) == "failed: no device took it"
    assert schedule._status(1, 2) == "filed, pushed 1"
    assert schedule._status(0, 0) == "filed"


def test_a_card_that_landed_while_the_stand_in_was_filed_is_the_one_pushed(
    account, monkeypatch
):
    from stocks.views import daily_card

    stand_in, sent = _late_generation(account, monkeypatch)
    chat = account.paths.chat
    written = daily.DailyAction(day="2026-11-16", headline="Trim NVDA into strength",
                                bullets=["x"], lang="en", as_of="2026-11-13")
    reads: list[int] = []

    def stored(paths):
        # Nothing stored when the wait ends; the generation's card by the
        # time the stand-in has been filed.
        reads.append(1)
        if len(reads) == 1:
            return None
        return dataclasses.replace(written, thread=daily.record(chat, written))

    monkeypatch.setattr(daily_card, "stored", stored)
    assert schedule._briefing(account, date(2026, 11, 16)) == "filed, pushed 1"
    (message,) = sent
    assert "Trim NVDA into strength" in message["body"]
    (thread,) = _card_threads(chat)
    (turn,) = conversations.load_chat(chat, thread["id"])
    assert "Trim NVDA into strength" in turn["content"]


def test_the_evening_card_never_stores_a_stand_in_for_a_late_one(account, monkeypatch):
    """The evening run pushes nothing: a generation still out is left to
    finish, and what it says is that there is no card yet."""
    _, sent = _late_generation(account, monkeypatch)
    assert schedule._card(account, date(2026, 11, 13)) == "skipped: no card"
    assert sent == [] and _card_threads(account.paths.chat) == []


def test_a_stand_in_for_another_day_is_not_this_mornings(account, monkeypatch):
    from stocks.views import briefing

    _, sent = _late_generation(account, monkeypatch)
    now = datetime(2026, 11, 17, 8, 30, tzinfo=MADRID)
    monkeypatch.setattr(briefing, "now_day", lambda paths=None: (now, date(2026, 11, 17)))
    assert schedule._briefing(account, date(2026, 11, 17)) == "skipped: no card"
    assert sent == []


def test_nothing_to_deliver_is_tried_again_only_where_somebody_is_notified(account):
    assert schedule._missed(account, "no card") == "skipped: no card"
    account.devices = 1
    assert schedule._missed(account, "no card") == "failed: no card"
