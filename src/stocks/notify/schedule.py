"""Scheduled runs: the AI briefing, once a day at the account's own time and
filed in its chat.

One summary a day and no more: the evening numbers and the Sunday review that
used to ride beside it were retired (2026-11-10) — they told the same session
again in less detail, and a reader pushed three summaries learns to swipe all
of them away. The job is switched by `notify_briefing` and timed by
`schedules["briefing"]` ({"time": "HH:MM", "days": [0-6, Monday = 0],
"close": bool}) in the account's `timezone`. Its run is the daily card's
thread, marked, pushed to the account's devices with that thread as the tap's
target, so the notification opens what it said and the rest it folded away.

**Two ways to read it.** By default the card is written after the US
after-hours session (`daily.BRIEF_AT`) and pushed at the reader's morning
time. With `close` the reader takes it the same evening: the account's card
turns over at `daily.CLOSE_AT` instead (`turnover`), and the run is pushed as
soon as that card is written — at whatever local hour the US close falls, so
no time to keep.

**Inside the app, not a cron.** A run writes chat.json, and the app's live
instance owns that file (`storage`: single container, the local copy is the
current one); a GitHub runner writing it would be overwritten by the next
save, or overwrite one. So Cloud Scheduler calls `POST /v1/schedule/tick`
with the API token every quarter of an hour (infra/cron.tf), and the tick
runs whatever came due since — the request is the CPU, as for the warm.

One more is the market's, not the reader's: the next day's card (`CARD`) is
written after the US close, when the account's `daily.action_day` turns over,
so the morning's briefing files and pushes a card already written instead of
waiting on a model at 08:30. It pushes nothing by itself and is not a setting.

**Due** is a local wall-clock time on a listed weekday, not yet run that
local day, and at most `CATCH_UP` late: a tick missed by an outage still
delivers this morning's briefing at nine, not at midnight.

**Who**: accounts with a device to push to, or seen in the last
`ACTIVE_DAYS` — a run spends a model call, and an account nobody opens has
nobody to read it. Everyone else gets the card when they open Home
(`POST /daily` writes it then, the computed card standing in meanwhile): in
prod (week of 2026-11-16) two of three cards written at night for accounts
with no device were never opened before the next one replaced them. The
Friday email is the exception (`email_due`): it spends no model call and is
how an account that has not come back hears from its book, so it goes to
every account with an address and an import. So is the win-back email
(`winback_due`), for the reader who left before there was a book. The test
accounts (`synthetic`: the e2e suite's and the prod eval's) get nothing:
nobody reads them.

"Seen" is the last day the app was opened (`accounts.stamp_visit`), not the
last sign-in: a session lasts weeks.

A lapsed account (`lapsed`: not opened for a week, or never) gets no card and no
briefing, even one with a device: the push would announce a day nobody reads.
The Friday email and the dormant nudge still go.

**Paced**: the runs that write with a model (`_spends`) go one at a time,
`MODEL_GAP_S` apart, accounts with a device first: the free chain's
per-minute token limit is what ten cards started together hit, and what
sent them on to the next provider's daily allowance. An account whose
model calls start on a key of its own (`_on_free_chain`) is not held
back: its key's limits are its own.
"""

from __future__ import annotations

import contextvars
import re
import threading
import time as clock
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from stocks import courtesy, memstat, obs
from stocks.notify import links
from stocks.schemas.prefs import parse_time

if TYPE_CHECKING:
    from stocks.accounts import UserPaths

JOBS = ("briefing",)
CARD = "card"
# The Friday email (`notify/weekly_email.py`): not one of the reader's chat
# runs, so not in JOBS, and read in one zone for everyone — 23:00 in Madrid is
# after the US close in every week of the year, DST gap weeks included, so it
# always reports a finished week.
EMAIL = "weekly_email"
# The thesis round (`briefing.read_theses`): alone on the tick the card is
# due (or a morning briefing that will write it), the card on the next one, so
# the round has the tick's time to itself and the card finds the theses read.
# Marked run with the action day it read for.
THESES = "theses"
EMAIL_ZONE = "Europe/Madrid"
# The win-back email (`notify/winback_email.py`): one message, once ever, in
# the reader's own morning. Its "sent" mark is its own; `LAST_KEY` only keeps a
# refused send from being tried again before the next day.
WINBACK = "winback_email"
WINBACK_SLOT = {"on": True, "time": "10:00", "days": [0, 1, 2, 3, 4, 5, 6]}
DEFAULTS: dict[str, dict] = {
    "briefing": {"time": "08:30", "days": [0, 1, 2, 3, 4], "close": False},
    EMAIL: {"time": "23:00", "days": [4]},
}
PREFS_KEY = "schedules"
LAST_KEY = "schedule_last"
# A briefing that did not get out — no card, nothing filed, no device took it,
# an exception — is left due for the next ticks, this many goes in all. Each
# may cost a model call, so not until the catch-up window closes.
TRIES_KEY = "schedule_tries"
MAX_TRIES = 3
FAILED = "failed: "
ZONE_KEY = "timezone"
DEFAULT_ZONE = "Europe/Madrid"
# How late a run may still go out after its time.
CATCH_UP = timedelta(hours=6)
# A visit this recent and the card is written ahead at night: the accounts
# that opened theirs in prod came every day or two.
ACTIVE_DAYS = 3
WORKERS = 4
# Seconds between the starts of two runs that write with a model (`_spends`).
MODEL_GAP_S = 60.0
# Those same runs are built one at a time, whatever lane they came from: each
# holds a whole book and its closes (a lone `/api/v1/daily` steps RSS 60-118
# MB), and three at once took the instance to 953.6 of 1024 MB (2026-11-28
# 01:32, PERF-16). The memory each leaves is handed back before the next.
_BUILDING = threading.Lock()
# The e2e suite's accounts (tests/e2e/conftest.py) and the prod eval's
# (scripts/eval_prod.py), by address or, before a login stamped one, by slug.
_SYNTHETIC_EMAIL = re.compile(r"e2e-[\w.-]+@example\.com|[^@\s]+@topstocks\.eval")
_SYNTHETIC_SLUG = re.compile(
    r"e2e_\d+_\d+_example_com_[0-9a-f]+|\w+_topstocks_eval_[0-9a-f]+")
# How long the tick keeps starting runs. Under Cloud Run's 300 s request
# timeout with a briefing's wait (`BRIEFING_WAIT_S`) to spare: a run not
# started by then waits for the next tick, a quarter of an hour later.
TICK_BUDGET_S = 120.0
# Wall-clock time this process last finished a tick (/status).
last_tick: dict[str, float] = {}
# How long the briefing's generation is waited on before its stand-in is
# what gets filed.
BRIEFING_WAIT_S = 150.0


# ------------------------------------------------------------------ settings


def valid_zone(name: object) -> bool:
    if not isinstance(name, str) or not name.strip():
        return False
    try:
        ZoneInfo(name.strip())
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def zone(prefs: dict) -> ZoneInfo:
    """The account's zone, `DEFAULT_ZONE` until the browser has sent one."""
    name = prefs.get(ZONE_KEY)
    ok = isinstance(name, str) and valid_zone(name)
    return ZoneInfo(name.strip() if ok and name else DEFAULT_ZONE)


def clean_days(days: object) -> list[int]:
    """Weekday numbers, Monday = 0, sorted and once each."""
    if not isinstance(days, list):
        return []
    return sorted({d for d in days if isinstance(d, int) and 0 <= d <= 6})


def slot(prefs: dict, job: str) -> dict:
    """One job as the app applies it: {"on", "time", "days", "close"}. A stored
    time or day list that does not parse is the default's — a settings read
    must not stop a run over one bad key."""
    stored = prefs.get(PREFS_KEY)
    mine = stored.get(job) if isinstance(stored, dict) else None
    mine = mine if isinstance(mine, dict) else {}
    default = DEFAULTS[job]
    at = mine.get("time") if parse_time(mine.get("time")) else default["time"]
    days = clean_days(mine.get("days")) if "days" in mine else default["days"]
    out = {"on": bool(prefs.get(f"notify_{job}", True)), "time": at, "days": days}
    if "close" in default:
        out["close"] = mine.get("close") is True
    return out


def slots(prefs: dict) -> dict[str, dict]:
    return {job: slot(prefs, job) for job in JOBS}


def turnover(prefs: dict) -> time:
    """When the account's card turns over, New York time: at the close for a
    reader who takes the briefing that evening, after the after-hours session
    otherwise. Read off the slot whether or not it is switched on: Home's card
    keeps the day its reader chose to read it on."""
    from stocks.chat import daily

    return daily.CLOSE_AT if slot(prefs, "briefing")["close"] else daily.BRIEF_AT


# ------------------------------------------------------------------ due


def due(job_slot: dict, tz: ZoneInfo, now: datetime, last: object) -> date | None:
    """The local day a run comes due for at `now`, or None.

    Today's run, or yesterday's for a late slot whose catch-up crosses
    midnight; never one already run (`last`, the local day it last went out).
    """
    at = parse_time(job_slot.get("time"))
    # A `close` slot keeps no clock of its own: it goes out with the card.
    if not job_slot.get("on") or job_slot.get("close") or at is None:
        return None
    local = now.astimezone(tz)
    for day in (local.date(), local.date() - timedelta(days=1)):
        if day.weekday() not in job_slot.get("days", []):
            continue
        when = datetime.combine(day, at, tzinfo=tz)
        if when <= local <= when + CATCH_UP and str(last or "") < day.isoformat():
            return day
    return None


def card_due(now: datetime, last: object, at: time | None = None) -> date | None:
    """The US session whose close the card build is due for at `now`, or None:
    the account's turnover (`at`, `daily.BRIEF_AT` by default) New York time
    on a weekday the market traded."""
    from stocks.chat import daily
    from stocks.data import market_holidays as mh

    clock_at = (at or daily.BRIEF_AT).strftime("%H:%M")
    day = due({"on": True, "time": clock_at, "days": [0, 1, 2, 3, 4]},
              daily.CLOSE_ZONE, now, last)
    if day is None or mh.DAYS.get(mh.US, {}).get(day) == mh.CLOSED:
        return None
    return day


def close_due(prefs: dict, session: date, last: object) -> date | None:
    """The session an evening briefing goes out for, right after its card:
    switched on, in `close` mode, on a listed weekday (the session's, New York
    date) and not already sent that day — a reader who moved from morning to
    evening after this morning's push is not pushed twice the same day."""
    job_slot = slot(prefs, "briefing")
    if not (job_slot["on"] and job_slot["close"]):
        return None
    if session.weekday() not in job_slot["days"]:
        return None
    return session if str(last or "") < session.isoformat() else None


def theses_due(paths, prefs: dict, now: datetime, last: object) -> date | None:
    """The action day the night's thesis round reads for, before the card is
    written: not read for it yet, no card standing for it (a round after the
    card would stamp breaks no card tells), and a thesis rule owed a reading.
    A journal that cannot be read goes straight to the card."""
    from stocks.chat import daily, journal
    from stocks.views import daily_card

    try:
        day = daily.action_day(now.astimezone(zone(prefs)), turnover(prefs))
        if str(last or "") >= day.isoformat():
            return None
        card = daily_card.stored(paths)
        if card is not None and card.day == day.isoformat():
            return None
        return day if journal.thesis_reads(paths.journal, day) else None
    except Exception:  # noqa: BLE001 — the card's own round reads them
        return None


def eligible(prefs: dict, devices: int, today: date) -> bool:
    """Whether runs are worth spending on this account (see the module note)."""
    if devices > 0:
        return True
    try:
        seen = date.fromisoformat(str(prefs.get("last_seen") or "")[:10])
    except ValueError:
        return False
    return today - seen <= timedelta(days=ACTIVE_DAYS)


def lapsed(prefs: dict, today: date) -> bool:
    """Not opened for `nudge.AWAY_DAYS` or more: no daily card or briefing
    is written for it until it comes back (Home writes the card then). No
    `last_seen` at all counts as lapsed too: an account that never came back
    through the web is an old one, not one to write for."""
    from stocks.notify.nudge import AWAY_DAYS, days_away

    away = days_away(prefs, today)
    return away is None or away >= AWAY_DAYS


def synthetic(label: str, prefs: dict) -> bool:
    """A test account: no run, no email."""
    email = str(prefs.get("email") or "").strip().lower()
    return bool(_SYNTHETIC_EMAIL.fullmatch(email) or _SYNTHETIC_SLUG.fullmatch(label))


def email_due(prefs: dict, paths, now: datetime, last: object) -> date | None:
    """The Friday the weekly email is due for at `now`, or None.

    Switched by `notify_weekly_email` (on by default), for an account with an
    address and a book it imported — the onboarding sample is not one. No
    device and no recent visit needed. The ledger is read only once the slot
    is due, not on every tick."""
    if not prefs.get("email"):
        return None
    day = due(slot(prefs, EMAIL), ZoneInfo(EMAIL_ZONE), now, last)
    if day is None:
        return None
    from stocks.portfolio import demo

    try:
        return day if demo.has_real(paths.db) else None
    except Exception:  # noqa: BLE001 — unreadable ledger: nothing to report
        return None


def winback_due(label: str, prefs: dict, paths, now: datetime,
                last: object) -> date | None:
    """The local day the one win-back email is due for at `now`, or None."""
    from stocks.notify import mail, winback_email

    day = due(WINBACK_SLOT, zone(prefs), now, last)
    if day is None or not mail.configured():
        return None
    try:
        return day if winback_email.due(label, prefs, paths, day) else None
    except Exception as exc:  # noqa: BLE001 — unreadable: not this tick
        obs.warn("winback.unreadable", account=label, error_type=type(exc).__name__)
        return None


def close_owed(prefs: dict, now: datetime, last: dict) -> date | None:
    """The session whose evening briefing is still owed, its card run done:
    the tick ran out of time between the two, or the briefing failed. Within
    `CATCH_UP` of the turnover, like any other late run."""
    from stocks.chat import daily

    try:
        session = date.fromisoformat(str(last.get(CARD) or ""))
    except ValueError:
        return None
    turned = datetime.combine(session, turnover(prefs), tzinfo=daily.CLOSE_ZONE)
    if not turned <= now <= turned + CATCH_UP:
        return None
    return close_due(prefs, session, last.get("briefing"))


# ------------------------------------------------------------------ the tick


@dataclass
class Account:
    label: str
    paths: UserPaths
    prefs: dict
    runs: list[tuple[str, date]] = field(default_factory=list)
    devices: int = 0

    @property
    def lang(self) -> str:
        from stocks.notify import webpush

        return self.prefs.get("language") or webpush.lang_of(self.paths.push) or "en"


def _roster() -> list[tuple[str, UserPaths]]:
    """(label, UserPaths) for every account, the owner labelled "owner" — the
    crons' discovery (`fanout._slugs`), as paths this process serves."""
    from stocks import accounts
    from stocks.notify.fanout import USERS_DIR, _slugs

    found = [(s, accounts.paths_in(USERS_DIR / s)) for s in sorted(_slugs())]
    if accounts.configured_owner():
        found.append(("owner", accounts.owner_paths()))
    return found


def plan(now: datetime) -> list[Account]:
    """Every eligible account with the runs due at `now`."""
    from stocks import accounts
    from stocks.notify import webpush

    out: list[Account] = []
    for label, paths in _roster():
        try:
            # Once per process, like a request's: from then on this
            # process's files are the current ones.
            accounts.restore_account(paths, seed=False)
            prefs = accounts.load_prefs(paths.prefs)
        except Exception as exc:  # noqa: BLE001 — one account, not the tick
            obs.warn("schedule.account_unreadable", account=label,
                     error_type=type(exc).__name__)
            continue
        if synthetic(label, prefs):
            continue
        tz = zone(prefs)
        stored = prefs.get(LAST_KEY)
        last: dict = stored if isinstance(stored, dict) else {}
        runs: list[tuple[str, date]] = []
        devices = webpush.devices(paths.push)
        today = now.astimezone(tz).date()
        if eligible(prefs, devices, today) and not lapsed(prefs, today):
            runs = [
                (job, day)
                for job in JOBS
                if (day := due(slot(prefs, job), tz, now, last.get(job))) is not None
            ]
            session = card_due(now, last.get(CARD), turnover(prefs))
            # Ahead of whatever writes the card: the evening's card run, or
            # a morning briefing with no card standing (Monday's, a
            # holiday's: no session closed the evening before).
            if (session is not None or runs) and (
                    read := theses_due(paths, prefs, now, last.get(THESES))) is not None:
                runs = [(THESES, read)]
            elif session is not None:
                runs.insert(0, (CARD, session))
                if (after := close_due(prefs, session, last.get("briefing"))) is not None:
                    runs.insert(1, ("briefing", after))
            elif (owed := close_owed(prefs, now, last)) is not None:
                runs.append(("briefing", owed))
        if (friday := email_due(prefs, paths, now, last.get(EMAIL))) is not None:
            runs.append((EMAIL, friday))
        if (day := winback_due(label, prefs, paths, now, last.get(WINBACK))) is not None:
            runs.append((WINBACK, day))
        if runs:
            out.append(Account(label, paths, prefs, runs, devices))
    return out


def tick(now: datetime | None = None, budget_s: float = TICK_BUDGET_S) -> dict:
    """Run every job due at `now`; what ran, what was left for the next tick.

    One account's runs one after the other (they share its prefs file), up to
    `WORKERS` accounts at a time. An account with a run that writes with a
    model goes instead to one lane of its own, those runs `MODEL_GAP_S`
    apart (see the module note). A run not started within `budget_s` is left
    due. Never raises: one broken account is logged and the rest go out.
    `failed` counts the runs that ran and failed; `error` says the tick could
    not read who is due at all (`api/scheduled.py` answers both as a failure
    the scheduler records).
    """
    now = now or datetime.now(UTC)
    started = clock.monotonic()
    try:
        work = plan(now)
    except Exception as exc:  # noqa: BLE001 — the roster is the bucket's
        obs.warn("schedule.roster_failed", error_type=type(exc).__name__,
                 error=str(exc)[:200])
        return {"due": 0, "ran": 0, "deferred": 0, "failed": 0, "error": "roster"}
    ran: list[str] = []
    deferred: list[str] = []
    failed: list[str] = []

    def done(account: Account, job: str, status: object) -> None:
        ran.append(f"{account.label}:{job}")
        # Not `FAILED`: a phone that went away is no fault of the tick's.
        if str(status).startswith("error"):
            failed.append(f"{account.label}:{job}")

    def build(account: Account, job: str, day: date, spends: bool) -> None:
        if not spends:
            done(account, job, run(account, job, day))
            return
        with _BUILDING:
            # The wait for the one before counts against the budget too.
            if clock.monotonic() - started > budget_s:
                deferred.append(f"{account.label}:{job}")
                return
            try:
                done(account, job, run(account, job, day))
            finally:
                with obs.swallow("schedule.trim"):
                    memstat.trim()

    def one(account: Account) -> None:
        for job, day in account.runs:
            courtesy.step()
            if clock.monotonic() - started > budget_s:
                deferred.append(f"{account.label}:{job}")
                continue
            build(account, job, day, _spends(account, job))

    def lane(queue: list[Account]) -> None:
        next_at = started
        for account in queue:
            for job, day in account.runs:
                # Asked as each run comes up: a card just written by this
                # account's run before leaves its briefing nothing to write.
                courtesy.step()
                spends = _spends(account, job)
                start_at = max(clock.monotonic(), next_at if spends else started)
                if start_at - started > budget_s:
                    deferred.append(f"{account.label}:{job}")
                    continue
                if spends:
                    _pause(start_at - clock.monotonic())
                    next_at = start_at + MODEL_GAP_S
                build(account, job, day, spends)

    paced: list[Account] = []
    free: list[Account] = []
    for account in work:
        writes = any(_spends(account, job) for job, _ in account.runs)
        (paced if writes and _on_free_chain(account) else free).append(account)
    # The pushed first: theirs is read in the morning's notification.
    paced.sort(key=lambda a: a.devices == 0)
    with ThreadPoolExecutor(WORKERS + 1, thread_name_prefix="schedule") as pool:
        # In the request's context: the warm's `cache.SYNC` and the CPU hold's
        # base URL ride along into the workers.
        if paced:
            pool.submit(contextvars.copy_context().run, lane, paced)
        for account in free:
            pool.submit(contextvars.copy_context().run, one, account)
    total = sum(len(a.runs) for a in work)
    last_tick["at"] = clock.time()
    obs.event("schedule.tick", due=total, ran=len(ran), deferred=len(deferred),
              failed=len(failed), seconds=round(clock.monotonic() - started, 1))
    return {"due": total, "ran": len(ran), "deferred": len(deferred),
            "failed": len(failed)}


def _spends(account: Account, job: str) -> bool:
    """Whether this run writes with a model: the card and the thesis round
    always; the briefing when no card stands for the action day (a Monday's,
    a holiday's, a card run that missed), as it then writes one itself."""
    if job in (CARD, THESES):
        return True
    if job != "briefing":
        return False
    from stocks.views import briefing, daily_card

    try:
        card = daily_card.stored(account.paths)
        _, day = briefing.now_day(account.paths)
    except Exception:  # noqa: BLE001 — unreadable: count it as writing
        return True
    return card is None or card.day != day.isoformat()


def _on_free_chain(account: Account) -> bool:
    """Whether this account's model calls start on the shared free chain: no
    key of its own, or the free chain picked first. One that starts on its
    own key reaches the free chain only when that key fails (prod 2026-11-16
    to 23: Gemini timeouts and server errors, 18 runs), too seldom to queue
    every run of it behind the others."""
    from stocks.chat.engine import providers

    try:
        first = providers.attempts(account.prefs)[:1]
    except Exception:  # noqa: BLE001 — unreadable keys: count it as free
        return True
    return not first or first[0][0].id == "free"


def _pause(seconds: float) -> None:
    if seconds > 0:
        clock.sleep(seconds)


def run(account: Account, job: str, day: date) -> str:
    """One job for one account: write it, file it, push it, mark it run.

    Marked run whatever came of it, a failure included: the next tick would
    otherwise pay a model call every quarter of an hour until the catch-up
    window closed, for the same failure. The briefing, the one run a reader
    waits for, gets `MAX_TRIES` goes before that.
    """
    from stocks import accounts

    began = clock.monotonic()
    rss_before, peak_before = memstat.rss_mb(), memstat.peak_mb()
    try:
        # Under the account's name: the job's own events and those of the
        # threads it starts (`obs.carried`) say whose run they are.
        with obs.context(user=account.label):
            status = RUNNERS[job](account, day)
    except Exception as exc:  # noqa: BLE001 — per-run isolation
        status = f"error: {type(exc).__name__}"
        obs.warn("schedule.run_failed", account=account.label, job=job,
                 error_type=type(exc).__name__, error=str(exc)[:200])
    try:
        last = account.prefs.get(LAST_KEY)
        last = dict(last) if isinstance(last, dict) else {}
        tries = _tries(account.prefs, job, day) + 1
        if job in JOBS and tries < MAX_TRIES and status.startswith(("error", FAILED)):
            changes = {TRIES_KEY: {job: [day.isoformat(), tries]}}
        else:
            last[job] = day.isoformat()
            changes = {LAST_KEY: last}
        account.prefs.update(changes)
        accounts.update_prefs(account.paths.prefs, changes)
    except Exception as exc:  # noqa: BLE001
        obs.warn("schedule.mark_failed", account=account.label, job=job,
                 error_type=type(exc).__name__)
    # What the job cost the process: resident growth and how far it pushed the
    # high-water mark. Runs of other accounts share the process, so a tick
    # with several at once blurs the figures; a lone run reads cleanly.
    rss_after = memstat.rss_mb()
    grew = (
        {"rss_mb": rss_after, "rss_delta_mb": round(rss_after - rss_before, 1)}
        if rss_before is not None and rss_after is not None
        else {}
    )
    obs.event("schedule.run", account=account.label, job=job, day=day.isoformat(),
              status=status, seconds=round(clock.monotonic() - began, 1),
              peak_delta_mb=round(memstat.peak_mb() - peak_before, 1),
              **grew)  # ty: ignore[invalid-argument-type]
    return status


def _tries(prefs: dict, job: str, day: date) -> int:
    """How many times `job` already failed for `day`."""
    stored = prefs.get(TRIES_KEY)
    held = stored.get(job) if isinstance(stored, dict) else None
    if isinstance(held, list) and len(held) == 2 and held[0] == day.isoformat():
        return int(held[1]) if isinstance(held[1], int) else 0
    return 0


# ------------------------------------------------------------------ the jobs


# Where the briefing's "change" button lands: the switch and its clock.
SETTINGS_URL = links.path(links.PROFILE, tab="notify", edit="briefing")


def thread_url(cid: str, page: str = links.HOME) -> str:
    """Where a run's notification lands: its thread, opened in the drawer over
    `page` (the shell reads `?thread=` on any of them)."""
    return f"/{page}?thread={quote(cid, safe='')}"


def _landing(account: Account) -> str:
    """The page under the briefing's thread. With a book it is "Sell or add":
    the briefing says what moved, that page says what to do about it, and it
    is the one the accounts that keep coming back open (prod 2026-11-11).
    Without one there is nothing to review, so Home and its start card."""
    from stocks.portfolio import ledger

    with obs.swallow("briefing.landing"):
        if ledger.has_transactions(account.paths.db):
            return links.REVIEW
    return links.HOME


def _push(account: Account, message: dict, job: str) -> int:
    from stocks.notify import webpush

    return webpush.send_all(account.paths.push, message, topic=job)


def _missed(account: Account, why: str) -> str:
    """Nothing to deliver. Worth another go only where somebody is notified:
    an account with no device has the next evening's card on Today anyway."""
    return (FAILED if account.devices else "skipped: ") + why


def _status(took: int, devices: int) -> str:
    if took:
        return f"filed, pushed {took}"
    return FAILED + "no device took it" if devices else "filed"


def _current_card(account: Account, *, stand_in: bool = False):
    """Home's daily card for the action day now, asked for as Home asks for it
    (`daily_card.request`: a card that already stands costs nothing) and
    waited on; None when none was stored for that day.

    With `stand_in`, a generation still out when the wait ends answers with
    its computed card (`briefing.Job.computed`), which is what Home is showing
    meanwhile. The morning every account's card is written at once (a Monday:
    no session closed the evening before) the models take longer than the
    wait, and a briefing that waited for nothing was never filed nor pushed."""
    from stocks.views import briefing, daily_card

    daily_card.request(account.paths, account.lang, force=False)
    deadline = clock.monotonic() + BRIEFING_WAIT_S
    while (job := briefing.running(account.paths)) is not None and not job.done:
        if clock.monotonic() > deadline:
            break
        clock.sleep(1.0)
    # Read before the stored card: a job that ends in between has stored it.
    late = job.computed if stand_in and job is not None else None
    _, day = briefing.now_day(account.paths)
    for card in (daily_card.stored(account.paths), late):
        if card is not None and card.day == day.isoformat():
            return card
    return None


def _written(account: Account, day: str):
    """The card stored for `day` and filed in a thread, or None."""
    from stocks.views import daily_card

    card = daily_card.stored(account.paths)
    return card if card is not None and card.day == day and card.thread else None


def _card(account: Account, session: date) -> str:
    """The next day's card, written once `session` has closed."""
    card = _current_card(account)
    return f"{card.source}: {card.day}" if card is not None else "skipped: no card"


def _briefing(account: Account, day: date) -> str:
    """The current card — written the evening before (`_card`), or now if
    that run missed it — with its thread marked as this run's and pushed."""
    from stocks.chat import conversations, daily
    from stocks.i18n import translate
    from stocks.notify import render

    card = _current_card(account, stand_in=True)
    if card is None:
        return _missed(account, "no card")
    cid = card.thread or daily.record(account.paths.chat, card)
    if not card.thread:
        # The stand-in was filed just now. A generation that landed while it
        # was replaces it in the same thread (`save_card_thread`) — unless it
        # landed first, and then its card is the one to file and to push.
        written = _written(account, card.day)
        if written is not None:
            card, cid = written, daily.record(account.paths.chat, written) or cid
    # Named by the run's day: the reader's own date in the morning, the
    # session's in the evening. The card's is the day it stands for, which in
    # the evening is already tomorrow's (Friday's, a Saturday).
    title = daily.thread_title(day.isoformat(), card.lang)
    if not cid or not conversations.mark_scheduled(
        cid, "briefing", card.day, account.paths.chat, title
    ):
        return _missed(account, "not filed")
    lines = [i.get("line") for i in card.items] or [e.get("line") for e in card.entries]
    # What the card could not check rides near the top, after the first
    # line (a rule met beats it): a push that reads all clear while a
    # thesis went unread is the one the reader trusts and skips.
    gap = daily.gaps_line(card.gaps, card.lang)
    if gap:
        lines = [*lines[:1], gap, *lines[1:]]
    # The way out is on the notification itself: one press to the switch and
    # the clock, never a hunt through the settings.
    change = {"action": "schedule", "url": SETTINGS_URL,
              "title": translate("notify.briefing_change", card.lang)}
    message = render.message(
        title,
        [card.headline, *lines], thread_url(cid, _landing(account)), "briefing",
        [change],
    )
    from stocks.notify import webpush

    devices = account.devices if webpush.configured() else 0
    return _status(_push(account, message, "briefing"), devices)


def _weekly_email(account: Account, day: date) -> str:
    """Send the Friday email."""
    from stocks.notify import weekly_email

    return weekly_email.send_for(account.label, account.paths, account.prefs, day)


def _winback(account: Account, day: date) -> str:
    """Send the one win-back email."""
    from stocks.notify import winback_email

    return winback_email.send_for(account.label, account.paths, account.prefs)


def _theses(account: Account, day: date) -> str:
    """The theses read before `day`'s card (`briefing.read_theses`)."""
    from stocks.views import briefing

    return briefing.read_theses(account.paths)


RUNNERS = {CARD: _card, "briefing": _briefing, EMAIL: _weekly_email,
           WINBACK: _winback, THESES: _theses}
