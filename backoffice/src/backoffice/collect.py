"""One snapshot of who uses MyBrainStock and how, for the owner's eyes only.

Two sources, read and never written:

* **Accounts** — every account folder, from the bucket when its keys are
  configured (`[storage]` / `STOCKS_STORAGE_*`), else this checkout's
  `data/users/`. Each account's few small files are copied into
  `data/backoffice/cache/<label>/` and read from there, so nothing here can
  touch the app's own copies: `storage.restore` would overwrite them, and the
  ledger opens its database read-write.
* **Logs** — 30 days of the service's own lines that name an account (the
  request middleware stamps `user` on every one), fetched with `gcloud` and
  kept in `data/backoffice/logs.jsonl` (landing views and health lines beside
  it); a refresh only asks for what is newer.

`snapshot()` folds both into one dict the web page renders as is.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import math
import re
import shutil
import sqlite3
import subprocess
import threading
import zoneinfo
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import stocks
from stocks import atomic, storage
from stocks.accounts import UserPaths, configured_owner, owner_paths, paths_in, slug
from stocks.chat import journal
from stocks.config import DATA_DIR
from stocks.logs_query import PROJECT, SERVICE, LogsError
from stocks.portfolio import entry as entry_rules

OUT_DIR = DATA_DIR / "backoffice"
CACHE_DIR = OUT_DIR / "cache"
SNAPSHOT_FILE = OUT_DIR / "snapshot.json"
LOG_FILE = OUT_DIR / "logs.jsonl"
# What the owner wrote here: the one file a refresh cannot rebuild.
FOLLOWUP_FILE = OUT_DIR / "followups.json"

DAYS = 30
# A snapshot older than this is rebuilt on its own the next time it is read.
STALE_S = 3600
#: Accounts read from the bucket at once (`accounts`).
FETCH_WORKERS = 24
OWNER = "owner"
# A month of these lines is ~12k (2026-12); far above that, the oldest days
# would silently fall off, so hitting it is reported rather than trusted.
LOG_LIMIT = 200_000
# Two lines from one account on one page closer than this are one visit
# (logs_query.VIEW_WINDOW_S: a page fans out into several API calls).
VISIT_GAP_S = 300
TIMELINE = 150
RATINGS = 40

# Addresses no person reads: the tests', the demo videos', the evals'. Their
# accounts are listed apart and left out of every total.
TEST_DOMAINS = frozenset({"example.com", "example.org", "example.net"})
TEST_TLDS = frozenset({"test", "example", "invalid", "localhost", "local", "eval"})
# Guessing an address back from its folder name tries every separator at
# every "_": cheap for real addresses (a handful of parts), not for a long one.
_SEPS = (".", "_", "-", "+")
MAX_GUESSES = 50_000

# The middleware's stand-ins for "no account" (logs_query._NOBODY), excluded
# in the query itself so the month fits in one read.
_NOBODY = ("", "-", "?", "anon", "guest", "session", "token")
_FIELDS = (
    "event",
    "user",
    "page",
    "tokens",
    "usd",
    "broker",
    "platform",
    "first",
    "device",
    "kind",
    "vote",
    # Where a signup came from (web.attribution), a token, never a person.
    "src",
    # How reading a statement went (`diagnostics.report`), and why one was refused.
    "ok",
    "imported",
    "flagged",
    "rejected",
    "skipped",
    "why",
    # A screen of the first-run wizard and what was done on it. Not `value`: the
    # answer is not needed to say where someone stopped.
    "step",
    "action",
    # What was done on the way to a book: `import.ui` and `start.chosen`.
    "detail",
    "stage",
    "to",
)
# A refused upload that is a file nobody could use. The other reasons (all
# duplicates, no broker chosen yet…) are the page asking, not failing.
REFUSED_FILE = frozenset({"unreadable", "nothing_importable"})
# What the timeline shows.
TIMELINE_EVENTS = frozenset(
    {
        "auth.signup",
        "auth.login",
        "session.start",
        "app.launch",
        "chat.answered",
        "import.committed",
        "feedback",
        "chat.rated",
        "share.created",
        "push.opened",
        "mcp.tool",
    }
)
# Only these make a day active: the nightly jobs, the morning brief and the
# Friday e-mail stamp the account on their own lines (quotes, email.sent…)
# while nobody is there. A line the request middleware gave a device is a
# person too.
PERSON_EVENTS = TIMELINE_EVENTS | {
    "http.request",
    "client.vital",
    "import.upload",
    "import.preview",
}


# ------------------------------------------------------------------ read-only


class ReadOnly(RuntimeError):
    """Something in this process tried to write to, or restore from, the bucket."""


_WRITERS = (
    "persist",
    "write_key",
    "delete_key",
    "copy_key",
    "restore",
    "restore_stem",
    "restore_once",
)


def guard() -> None:
    """Make every bucket write — and every restore over a local file — raise.

    The bucket is production. This process holds its keys only to read, and a
    helper from the app that persists as a side effect must fail loudly here,
    not save over an account. Idempotent; installed for the process's life.
    """
    for name in _WRITERS:
        current = getattr(storage, name)
        if getattr(current, "_refuses", False):
            continue

        def refuse(*_a: Any, _name: str = name, **_k: Any) -> None:
            raise ReadOnly(f"backoffice is read-only: storage.{_name} refused")

        refuse._refuses = True  # type: ignore[attr-defined]
        setattr(storage, name, refuse)


# ------------------------------------------------------------------- accounts


def source() -> str:
    """Where accounts are read from: "bucket" (production) or "local"."""
    return "bucket" if storage.enabled() else "local"


def _listing(prefix: str) -> dict[str, str]:
    """Every bucket key under `prefix` and its ETag, which changes with its body.

    `storage.list_keys` drops the ETags; with them a refresh downloads only what
    changed since the last one, and never asks for a file an account lacks.
    """
    pages = storage._client().get_paginator("list_objects_v2").paginate(
        Bucket=storage.bucket(), Prefix=prefix
    )
    return {o["Key"]: o["ETag"] for page in pages for o in page.get("Contents", [])}


def _mirror(key: str, etag: str, dst: Path) -> bool:
    """Bring one bucket object to `dst` unless that version is there already.

    The ETag sits beside the copy and is written after it: a run cut in between
    downloads the file again. False when the object is gone from the bucket.
    """
    mark = dst.with_name(f"{dst.name}.etag")
    if dst.is_file() and mark.is_file() and mark.read_text() == etag:
        return True
    body = storage.read_key(key)
    if body is None:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    mark.unlink(missing_ok=True)
    atomic.write_bytes(dst, body)
    atomic.write_text(mark, etag)
    return True


def _labels(listed: dict[str, str] | None = None) -> list[str]:
    """Account folder names, bucket first (as `notify.fanout._slugs`)."""
    users = DATA_DIR / "users"
    if listed is not None:
        found = {
            key.split("/")[2]
            for key in listed
            if key.endswith("/prefs.json") and len(key.split("/")) == 4
        }
    else:
        found = {p.parent.name for p in users.glob("*/prefs.json")}
    return sorted(found - {"_guest"})


def _files(paths: UserPaths) -> dict[str, Path]:
    return {
        "prefs.json": paths.prefs,
        "push.json": paths.push,
        "devices.json": paths.devices,
        "last_import.json": paths.last_import,
        "portfolio.db": paths.db,
        journal.FILE: paths.chat.with_name(journal.FILE),
    }


def _fetch(label: str, paths: UserPaths, listed: dict[str, str] | None = None) -> Path:
    """Copy one account's files into its cache folder; return the folder.

    From the bucket (never touching the local file), only the ones `listed`
    shows as new; else from the checkout. A file the source lacks is removed
    from the cache, so a deleted ledger does not live on here.
    """
    folder = CACHE_DIR / label
    folder.mkdir(parents=True, exist_ok=True)
    for name, src in _files(paths).items():
        dst = folder / name
        if listed is not None and src.is_relative_to(DATA_DIR / "users"):
            key = f"data/{src.relative_to(DATA_DIR).as_posix()}"
            if key not in listed or not _mirror(key, listed[key], dst):
                dst.unlink(missing_ok=True)
            continue
        # The owner's files may sit outside data/users, where nothing is listed.
        dst.with_name(f"{name}.etag").unlink(missing_ok=True)
        if storage.enabled():
            body = storage.read(src)
        else:
            body = src.read_bytes() if src.is_file() else None
        if body is None:
            dst.unlink(missing_ok=True)
        else:
            atomic.write_bytes(dst, body)
    return folder


def _json(path: Path, key: str | None = None) -> dict:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    if key is None:
        return value
    inner = value.get(key)
    return inner if isinstance(inner, dict) else {}


def _book(db: Path) -> dict:
    """Transactions and open positions in a cached ledger, or zeros.

    The app's own replay (`positions.build`) decides what is held — splits,
    mergers and broker transfers included — with amounts left unconverted:
    only the count of open tickers is wanted, and converting would fetch FX.
    Runs on the cache copy, which the ledger may migrate in place.
    """
    empty = {"transactions": 0, "positions": 0, "tickers": []}
    if not db.is_file():
        return empty
    from stocks.portfolio import ledger, positions

    try:
        txs = ledger.all_transactions(db)
        held, _ = positions.build(txs, to_base=lambda amount, _ccy, _day: amount)
    except ReadOnly:
        raise
    except Exception:  # noqa: BLE001 — one odd ledger must not blank the page
        return {**empty, "transactions": _count(db), "error": True}
    tickers = sorted(p.ticker for p in held)
    return {"transactions": len(txs), "positions": len(tickers), "tickers": tickers}


def _count(db: Path) -> int:
    try:
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0])
    except sqlite3.Error:
        return 0


@cache
def _zone_countries() -> dict[str, str]:
    """ "Europe/Madrid" -> "ES", from the system's own table; {} without one."""
    for root in zoneinfo.TZPATH:
        try:
            text = (Path(root) / "zone.tab").read_text(encoding="utf-8")
        except OSError:
            continue
        cells = (ln.split("\t") for ln in text.splitlines() if not ln.startswith("#"))
        return {c[2]: c[0] for c in cells if len(c) > 2}
    return {}


def _country(prefs: dict) -> tuple[str, str]:
    """The account's country code and what says so: its tax residence, which the
    reader chose ("tax"), else its browser's time zone, a guess ("zone")."""
    if residence := str(prefs.get("tax_residence") or ""):
        return residence.upper(), "tax"
    guess = _zone_countries().get(str(prefs.get("timezone") or ""), "")
    return guess, "zone" if guess else ""


def _account(label: str, folder: Path) -> dict:
    prefs = _json(folder / "prefs.json")
    push = _json(folder / "push.json", "subscriptions")
    devices = _json(folder / "devices.json", "sessions")
    now = datetime.now(UTC).timestamp()
    # One row per device: a phone signed in five times is one phone with five
    # live sessions, not five devices.
    by_device: dict[str, dict] = {}
    for v in devices.values():
        if not isinstance(v, dict) or float(v.get("expires") or 0) <= now:
            continue
        name = str(v.get("device") or "")
        row = by_device.setdefault(
            name, {"device": name, "sessions": 0, "created": float("inf"), "seen": 0.0}
        )
        row["sessions"] += 1
        row["created"] = min(row["created"], float(v.get("created") or 0))
        row["seen"] = max(row["seen"], float(v.get("seen") or 0))
    live = sorted(by_device.values(), key=lambda r: -r["seen"])
    record = _json(folder / "last_import.json")
    checklist = entry_rules.load(prefs)
    decisions = journal.load(folder / journal.FILE)
    buys = journal.criteria(decisions, side="buy")
    exits = journal.criteria(decisions, side="exit")
    country, country_from = _country(prefs)
    return {
        "id": label,
        "email": str(prefs.get("email") or ""),
        "first_seen": str(prefs.get("first_seen") or ""),
        "estimated": bool(prefs.get("first_seen_estimated")),
        "source": str(prefs.get("first_source") or ""),
        "heard": str(prefs.get("heard_from") or ""),
        "name": str(prefs.get("display_name") or ""),
        "birth": str(prefs.get("birth_date") or ""),
        "country": country,
        "country_from": country_from,
        "timezone": str(prefs.get("timezone") or ""),
        "currency": str(prefs.get("currency") or ""),
        "language": str(prefs.get("language") or ""),
        "last_login": str(prefs.get("last_seen") or ""),
        "devices": live,
        "push": len(push),
        "import": {
            "at": str(record.get("imported_at") or ""),
            # Positions typed on the import page leave a record too, named so.
            "broker": "manual"
            if record.get("filename") == "typed"
            else str(record.get("platform") or ""),
            "rows": len(record.get("tx_ids") or []),
        }
        if record
        else None,
        "book": _book(folder / "portfolio.db"),
        # What the reader set up: buy zones and the entry checklist, the exit
        # rules, both still armed or hit; the saved plan; the daily summary.
        "setup": {
            "buy_zones": len(buys),
            "checklist": len(checklist.rules) if checklist else 0,
            "exit_rules": len(exits),
            "plan": bool((prefs.get("investor_plan") or {}).get("set")),
            "briefing": bool(prefs.get("notify_briefing", True)),
        },
    }


def accounts() -> tuple[list[dict], str | None]:
    """Every account's own files, read; and the owner's log id (its slug)."""
    owner = configured_owner()
    owner_label = slug(owner) if owner else None
    listed = _listing("data/users/") if storage.enabled() else None
    labels = _labels(listed)
    # The owner's own folder is the owner's account: one row ("tú"), not two.
    others = [label for label in labels if label != owner_label]
    # Up to six small bucket reads per account, each a round trip: accounts in
    # parallel rather than a hundred-odd waits in a row. The replay
    # of each ledger stays serial, it is CPU and takes a second in all.
    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        folders = list(
            pool.map(
                lambda label: _fetch(
                    label, paths_in(DATA_DIR / "users" / label), listed
                ),
                others,
            )
        )
    rows = [
        _account(label, folder)
        for label, folder in zip(others, folders, strict=True)
    ]
    owner_paths_ = (
        paths_in(DATA_DIR / "users" / owner_label)
        if owner_label in labels
        else owner_paths()
    )
    has_owner = (
        storage.read(owner_paths_.prefs) is not None
        if storage.enabled()
        else owner_paths_.prefs.is_file()
    )
    if has_owner:
        row = _account(OWNER, _fetch(OWNER, owner_paths_, listed))
        if owner and not row["email"]:
            row["email"] = owner
        rows.append(row)
    return rows, (slug(owner) if owner else None)


# ----------------------------------------------------------------------- logs


def log_filter(since: str | None = None) -> str:
    nobody = " OR ".join(f'"{n}"' for n in _NOBODY)
    parts = [
        'resource.type="cloud_run_revision"',
        f'resource.labels.service_name="{SERVICE}"',
        f'logName!="projects/{PROJECT}/logs/run.googleapis.com%2Frequests"',
        "jsonPayload.user:*",
        f"NOT jsonPayload.user=({nobody})",
    ]
    if since:
        parts.append(f'timestamp>"{since}"')
    return " AND ".join(parts)


Runner = Callable[[list[str]], str]


def _gcloud(cmd: list[str]) -> str:
    if shutil.which("gcloud") is None:
        raise LogsError("gcloud is not installed; the logs cannot be read")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise LogsError((proc.stderr or proc.stdout).strip()[:1000])
    return proc.stdout


def fetch_logs(since: str | None, days: int = DAYS, run: Runner = _gcloud) -> list[dict]:
    """Lines newer than `since` (or the whole window), flattened, oldest first."""
    fields = ",".join(f"jsonPayload.{f}" for f in _FIELDS)
    cmd = [
        "gcloud",
        "logging",
        "read",
        log_filter(since),
        "--project",
        PROJECT,
        "--freshness",
        f"{days}d",
        "--limit",
        str(LOG_LIMIT),
        "--order",
        "desc",
        "--format",
        f"json(timestamp,{fields})",
    ]
    raw = json.loads(run(cmd) or "[]")
    out = []
    for e in raw:
        body = e.get("jsonPayload") or {}
        line = {"ts": str(e.get("timestamp") or "")}
        line.update({k: body[k] for k in _FIELDS if k in body})
        if line["ts"] and line.get("user"):
            out.append(line)
    out.sort(key=lambda r: r["ts"])
    return out


def _read_log_file() -> list[dict]:
    if not LOG_FILE.is_file():
        return []
    out = []
    for line in LOG_FILE.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _outdated(lines: list[dict]) -> bool:
    """Whether the cache was written before `_FIELDS` asked how imports went, or
    which screen of the wizard a line is about."""
    return any(
        (r.get("event") == "import.parse" and "ok" not in r)
        or (r.get("event") == "import.refused" and "why" not in r)
        or (r.get("event") == "wizard.step" and "step" not in r)
        for r in lines
    )


def logs(days: int = DAYS, run: Runner = _gcloud) -> tuple[list[dict], dict]:
    """The window's lines, topped up from Cloud Logging; and how that went.

    status: "ok", "truncated" (the read hit LOG_LIMIT: days before `oldest`
    are missing) or "error" (nothing new could be read; `error` says why and
    the lines are whatever was cached).
    """
    cached = _read_log_file()
    cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    outdated = _outdated(cached)
    since = cached[-1]["ts"] if cached and not outdated else None
    status: dict = {"status": "ok", "error": "", "oldest": "", "fetched": 0}
    try:
        fresh = fetch_logs(since, days, run)
        status["fetched"] = len(fresh)
        if len(fresh) >= LOG_LIMIT:
            status["status"] = "truncated"
            cached = []  # a gap between the cache and the new lines is worse
        elif outdated:
            cached = []  # the whole window was just read again
    except (LogsError, ValueError) as exc:
        fresh = []
        status.update(status="error", error=str(exc)[:500])
    seen = {(r["ts"], r.get("user"), r.get("event")) for r in cached}
    lines = cached + [
        r for r in fresh if (r["ts"], r.get("user"), r.get("event")) not in seen
    ]
    lines = [r for r in lines if r["ts"] >= cutoff]
    lines.sort(key=lambda r: r["ts"])
    if status["status"] != "error" or lines:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        atomic.write_text(LOG_FILE, "".join(json.dumps(r) + "\n" for r in lines))
    status["oldest"] = lines[0]["ts"] if lines else ""
    status["lines"] = len(lines)
    return lines, status


# How far a top-up reads back over what is kept: a line can reach Cloud Logging
# some time after the moment it is stamped with.
OVERLAP = timedelta(hours=1)
Fetch = Callable[..., tuple[list[dict], bool]]


def _since(since: str | None) -> str:
    return f' AND timestamp>="{since}"' if since else ""


def kept_lines(
    name: str, asks: object, fetch: Fetch, days: int, run: Runner
) -> tuple[list[dict], bool]:
    """`fetch`'s lines for the window, reading only what is newer than the last
    time; and whether the read was cut.

    Kept in OUT_DIR/<name>.jsonl under a first line that says what was asked
    (`asks`, the days): a change of query or fields reads the whole window
    again. A failed read raises and leaves the file as it was.
    """
    file = OUT_DIR / f"{name}.jsonl"
    asked = json.dumps({"asks": asks, "days": days})
    old: list[dict] = []
    try:
        head, *body = file.read_text().splitlines()
        if head == asked:
            old = [json.loads(ln) for ln in body]
    except (OSError, ValueError):
        old = []
    since = None
    if old:
        newest = datetime.fromisoformat(old[-1]["ts"])
        since = (newest.astimezone(UTC) - OVERLAP).strftime("%Y-%m-%dT%H:%M:%SZ")
    fresh, cut = fetch(days, run, since) if since else fetch(days, run)
    if since and not cut:
        # To the second: what `since` asks for again replaces what was kept.
        fresh = [r for r in old if r["ts"][:19] < since[:19]] + fresh
    first = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    lines = [r for r in fresh if r["ts"][:19] >= first]
    if cut:
        file.unlink(missing_ok=True)  # half a window is no base to add to
    else:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        rows = (json.dumps(r) for r in lines)
        atomic.write_text(file, "\n".join([asked, *rows]) + "\n")
    return lines, cut


# ------------------------------------------------------------------- feedback


# A mark and a refresh both write the snapshot.
_snapshot_lock = threading.Lock()


def feedback() -> list[dict]:
    """Every submission, each chat answer's thumbs reduced to its last vote."""
    from stocks.web import feedback as store  # web layer: only needed here

    return store.with_status(store.latest_ratings(_submissions()))


def _submissions() -> list[dict]:
    """`feedback.stored()`, with the bucket's records read at once and kept."""
    from stocks.web import feedback as store

    if not storage.enabled():
        return store.stored()
    prefix, folder = "data/feedback/", CACHE_DIR / "_feedback"
    items: dict[str, dict] = {}
    for f in store.FEEDBACK_DIR.glob("*.json"):
        with suppress(OSError, ValueError):
            items[f.name] = json.loads(f.read_text())
    # The .jpg siblings and what sits in folders (replies) are no submissions.
    wanted = {
        name: (key, etag)
        for key, etag in _listing(prefix).items()
        if (name := key.removeprefix(prefix)).endswith(".json")
        and "/" not in name
        and name not in items
    }
    with ThreadPoolExecutor(max_workers=8) as pool:
        got = pool.map(lambda n: _mirror(*wanted[n], folder / n), wanted)
        there = [n for n, ok in zip(wanted, got, strict=True) if ok]
    for name in there:
        with suppress(ValueError):
            items[name] = json.loads((folder / name).read_text())
    return [{**items[k], "id": k.removesuffix(".json")} for k in sorted(items)]


def set_feedback_status(feedback_id: str, status: str) -> bool:
    """Mark a message of the cached snapshot; False when it holds none by that
    id. The mark is a file on this machine (`feedback.set_status`), never the
    bucket's; the snapshot is patched too, or a reload would undo it on screen
    until the next refresh."""
    from stocks.web import feedback as store

    with _snapshot_lock:
        data = cached()
        notes = [
            note
            for user in (data or {}).get("users", [])
            for note in user.get("feedback", [])
            if note.get("id") == feedback_id and note.get("status")
        ]
        if not notes:
            return False
        store.set_status(feedback_id, status)
        for note in notes:
            note["status"] = status
        atomic.write_json(SNAPSHOT_FILE, data)
    return True


# ---------------------------------------------------------------- follow-up

# Kept on this machine, never in the bucket: when each account was last looked
# after and a note on it, and how far the owner has read the news.
NOTE_MAX = 2000
_followup_lock = threading.Lock()


def followups() -> dict:
    """{"seen": iso, "accounts": {id: {"handled": iso, "note": text}}}"""
    try:
        data = json.loads(FOLLOWUP_FILE.read_text())
    except FileNotFoundError:
        data = {}
    # Anything else (a damaged file) raises: read as empty, the next mark would
    # write over every note.
    return {"seen": data.get("seen", ""), "accounts": data.get("accounts", {})}


def _write_followups(data: dict) -> None:
    FOLLOWUP_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_json(FOLLOWUP_FILE, data, indent=2, ensure_ascii=False)


def set_followup(
    uid: str,
    *,
    handled: bool | None = None,
    note: str | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Mark an account looked after (or not) and/or keep a note on it. None
    leaves that part as it was; the answer is None when no such account is in
    the snapshot."""
    if not any(u.get("id") == uid for u in (cached() or {}).get("users", [])):
        return None
    with _followup_lock:
        data = followups()
        row = {"handled": "", "note": "", **data["accounts"].get(uid, {})}
        if handled is not None:
            row["handled"] = (now or datetime.now(UTC)).isoformat() if handled else ""
        if note is not None:
            row["note"] = note.strip()[:NOTE_MAX]
        if row["handled"] or row["note"]:
            data["accounts"][uid] = row
        else:
            data["accounts"].pop(uid, None)
        _write_followups(data)
    return row


def set_seen(at: str) -> None:
    with _followup_lock:
        _write_followups({**followups(), "seen": at})


# ------------------------------------------------------------------- snapshot


def _epoch(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat() if epoch else ""


def _blank(uid: str) -> dict:
    return {
        "id": uid,
        "email": "",
        "first_seen": "",
        "estimated": False,
        "source": "",
        "heard": "",
        "name": "",
        "birth": "",
        "country": "",
        "country_from": "",
        "timezone": "",
        "currency": "",
        "language": "",
        "last_login": "",
        "devices": [],
        "push": 0,
        "import": None,
        "book": {"transactions": 0, "positions": 0, "tickers": []},
        "setup": None,  # no folder read: nothing known about what they set up
    }


# Paths that open the same page (frontend/app/src/shell/pages.ts `aliases`).
_ALIASES = {"/": "/home", "/import_transactions": "/import"}


def section(page: object) -> str:
    """ "/ticker?ticker=X", "ticker" and "/ticker" are one section: "/ticker";
    "/" is Inicio, so it is "/home"."""
    raw = str(page or "").split("?", 1)[0].split("#", 1)[0].strip()
    if not raw:
        return ""
    path = "/" + raw.strip("/")
    return _ALIASES.get(path, path)


def section_names() -> dict[str, str]:
    """Each section's name as the app's own menu prints it in Spanish."""
    nav = Path(stocks.__file__).parent / "web" / "locales" / "es" / "common.json"
    try:
        labels = json.loads(nav.read_text())
    except (OSError, ValueError):
        return {}
    return {
        "/" + k.removeprefix("nav."): v
        for k, v in labels.items()
        if k.startswith("nav.") and isinstance(v, str)
    }


def email_from_slug(uid: str) -> str:
    """The address an account folder was named after, or "".

    `accounts.slug` keeps the address's letters and digits, joins the rest
    with "_" and appends 8 hex of its SHA-256. Trying ".", "_", "-", "+" and
    one "@" at each "_" and keeping the one whose hash matches gives back the
    exact address: a wrong guess matching 8 hex digits is a 1-in-4-billion
    event per try. Folders made from addresses with odd runs ("a..b") stay "".
    """
    m = re.fullmatch(r"([a-z0-9]+(?:_[a-z0-9]+)+)_([0-9a-f]{8})", uid)
    if not m:
        return ""
    base, digest = m.groups()
    parts = base.split("_")
    gaps = len(parts) - 1
    if gaps * len(_SEPS) ** (gaps - 1) > MAX_GUESSES:
        return ""
    for at in range(gaps - 1, -1, -1):  # the domain is short: "@" sits late
        others = [i for i in range(gaps) if i != at]
        for seps in itertools.product(_SEPS, repeat=len(others)):
            joins = {**dict(zip(others, seps, strict=True)), at: "@"}
            email = parts[0] + "".join(joins[i] + parts[i + 1] for i in range(gaps))
            if hashlib.sha256(email.encode()).hexdigest()[:8] == digest:
                return email
    return ""


def is_test(email: str, uid: str = "") -> bool:
    """An address at a domain no person uses (example.com, *.test, *.eval…)."""
    domain = email.rpartition("@")[2].lower() if "@" in email else ""
    if domain:
        return domain in TEST_DOMAINS or domain.rsplit(".", 1)[-1] in TEST_TLDS
    return bool(re.search(r"_example_(?:com|org|net)_[0-9a-f]{8}$", uid))


def stamp_iso(ts: object) -> str:
    """Feedback files stamp "2026-10-29T13-37-59Z" (a file name); as ISO."""
    raw = str(ts or "")
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})Z", raw)
    return f"{m[1]}T{m[2]}:{m[3]}:{m[4]}+00:00" if m else raw


def imported(u: dict) -> bool:
    """Has a book: a ledger with rows, an import on file, or one in the logs."""
    return bool(u["book"]["transactions"] or u["import"] or u.get("imports"))


# Since SEC-12 production names an account in its logs by a keyed pseudonym
# (`stocks.obs.pseudonym`): "u_" + HMAC(key, slug)[:12], the key derived from
# the app's cookie secret. Same recipe here, so lines join their account again
# when that secret is at hand; without it a "u_…" stays a stranger.
PSEUDONYM = re.compile(r"u_[0-9a-f]{12}")
_PSEUDONYM_INFO = b"stocks.obs.user/v1"


def pseudonym_key() -> bytes | None:
    """The key production's log pseudonyms are made with, if this machine has
    its cookie secret (`AUTH_COOKIE_SECRET`, or `[auth] cookie_secret`)."""
    from stocks.secrets_env import secret

    root = secret("AUTH_COOKIE_SECRET", "auth", "cookie_secret")
    return (
        hmac.new(root.encode(), _PSEUDONYM_INFO, hashlib.sha256).digest()
        if root
        else None
    )


def pseudonym(slug: str, key: bytes) -> str:
    return "u_" + hmac.new(key, slug.encode(), hashlib.sha256).hexdigest()[:12]


def unmask(lines: list[dict], slugs: Iterable[str], key: bytes | None) -> list[dict]:
    """`lines` with each pseudonym a known slug makes put back to that slug.

    The candidates are the account folders plus every slug older lines still
    name, so a deleted account's later lines join its earlier ones too.
    """
    if not key:
        return lines
    named = {str(ln.get("user") or "") for ln in lines}
    names = {
        pseudonym(s, key): s
        for s in {*slugs, *(n for n in named if n and not PSEUDONYM.fullmatch(n))}
    }
    return [
        {**ln, "user": names[u]} if (u := str(ln.get("user") or "")) in names else ln
        for ln in lines
    ]


def import_failure(line: dict) -> dict | None:
    """What an import line says went wrong, or None when nothing did."""
    event = line.get("event")
    failed = (
        (event == "import.parse" and line.get("ok") is False)
        or (event == "import.refused" and line.get("why") in REFUSED_FILE)
        or event == "import.crashed"
    )
    if not failed:
        return None
    return {
        "ts": str(line["ts"]),
        "broker": str(line.get("platform") or ""),
        **{
            k: int(line.get(k) or 0)
            for k in ("imported", "flagged", "rejected", "skipped")
        },
    }


def fold(
    rows: list[dict],
    owner_slug: str | None,
    lines: Iterable[dict],
    items: Iterable[dict],
    *,
    today: date | None = None,
    days: int = DAYS,
    source: str = "local",
) -> dict:
    """Accounts + log lines + feedback → the page's data. Pure, for the tests.

    `source` says what an account seen in the logs but without a folder is:
    deleted when the folders are the bucket's, merely missing from an old
    copy when they are local — counted as an account then.
    """
    today = today or datetime.now(UTC).date()
    window = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    first_day = window[0]

    def key(user: str) -> str:
        return OWNER if owner_slug and user == owner_slug else user

    users = {r["id"]: {**r, "gone": False} for r in rows}
    per: dict[str, dict] = defaultdict(
        lambda: {
            "days": set(),
            "chats": 0,
            "tokens": 0,
            "usd": 0.0,
            "unpriced": 0,
            "imports": [],
            "import_error": None,
            "pages": Counter(),
            "last": 0.0,
            "first": "",
            "timeline": [],
            "launches": 0,
            "uploads": 0,
            "entry": [],
            "wizard": None,
            "by_day": defaultdict(lambda: {"chats": 0, "tokens": 0}),
        }
    )
    last_visit: dict[tuple[str, str], float] = {}

    # What each account did on each day of the window before this one too,
    # so the KPIs can say how the period compared with the one before it.
    def blank_hist() -> dict:
        return {"days": set(), "chats": Counter(), "tokens": Counter(), "imports": set()}

    hist: dict[str, dict] = defaultdict(blank_hist)
    lo2 = (today - timedelta(days=2 * days - 1)).isoformat()
    # The log's signup is production's word; a stale local copy lacks the
    # newer accounts' folders, so their first_seen cannot be the only source.
    signed_up: dict[str, str] = {}
    # The tag the earliest signup in the window carried, if any.
    signup_src: dict[str, str] = {}

    for line in lines:
        uid = key(str(line.get("user") or ""))
        if not uid:
            continue
        ts = str(line["ts"])
        day = ts[:10]
        event = str(line.get("event") or "")
        if day >= lo2:
            h = hist[uid]
            if event in PERSON_EVENTS or line.get("device"):
                h["days"].add(day)
            if event == "chat.answered":
                h["chats"][day] += 1
            elif event == "chat.cost":
                h["tokens"][day] += int(line.get("tokens") or 0)
            elif event == "import.committed":
                h["imports"].add(day)
        if day < first_day:
            continue
        p = per[uid]
        at = _epoch(ts)
        if event in PERSON_EVENTS or line.get("device"):
            p["days"].add(day)
            p["last"] = max(p["last"], at)
        # The account existed by then, whoever wrote the line.
        p["first"] = min(p["first"] or ts, ts)
        page = section(line.get("page"))
        if page and at - last_visit.get((uid, page), float("-inf")) >= VISIT_GAP_S:
            last_visit[(uid, page)] = at
            p["pages"][page] += 1
        if event == "chat.answered":
            p["chats"] += 1
            p["by_day"][day]["chats"] += 1
        elif event == "chat.cost":
            tokens = int(line.get("tokens") or 0)
            p["tokens"] += tokens
            p["by_day"][day]["tokens"] += tokens
            if line.get("usd") is None:
                p["unpriced"] += 1
            else:
                p["usd"] += float(line["usd"])
        elif event == "import.committed":
            p["imports"].append(
                {
                    "ts": ts,
                    "broker": str(line.get("broker") or ""),
                    "first": bool(line.get("first")),
                }
            )
        elif failure := import_failure(line):
            p["import_error"] = failure
        elif event == "import.parse":
            # A file read cleanly since: whatever failed before is solved.
            p["import_error"] = None
        elif event == "import.upload":
            # The commit is logged as one too: its file was already counted.
            if line.get("stage") != "commit":
                p["uploads"] += 1
        elif event in ("import.ui", "start.chosen"):
            mark = entry_mark(line)
            if mark and mark not in p["entry"]:
                p["entry"].append(mark)
        elif event == "wizard.step":
            p["wizard"] = wizard_step(p["wizard"], line)
        elif event == "app.launch":
            p["launches"] += 1
        elif event == "auth.signup":
            if uid not in signed_up or ts < signed_up[uid]:
                signed_up[uid] = ts
                signup_src[uid] = str(line.get("src") or "")
        if event in TIMELINE_EVENTS:
            p["timeline"].append(
                {
                    "ts": ts,
                    "event": event,
                    "page": page,
                    **{
                        k: line[k]
                        for k in ("broker", "device", "kind", "vote")
                        if line.get(k) not in (None, "")
                    },
                }
            )

    fb: dict[str, dict] = defaultdict(
        lambda: {"up": 0, "down": 0, "notes": [], "ratings": []}
    )
    for it in items:
        uid = str(it.get("user") or "")
        if not uid or uid == "guest":
            continue
        uid = key(uid)
        ts = stamp_iso(it.get("ts"))
        if it.get("kind") == "rating":
            vote = "up" if it.get("vote") == "up" else "down"
            fb[uid][vote] += 1
            fb[uid]["ratings"].append(
                {
                    "ts": ts,
                    "vote": vote,
                    "reason": str(it.get("reason") or ""),
                    "text": str(it.get("text") or "")[:400],
                    "question": str(it.get("question") or "")[:300],
                    "answer": str(it.get("answer") or "")[:1500],
                    "provider": str(it.get("provider") or ""),
                }
            )
        else:
            fb[uid]["notes"].append(
                {
                    "ts": ts,
                    "kind": str(it.get("kind") or ""),
                    # Whole: the ask is often in the last sentence.
                    "text": str(it.get("text") or ""),
                    "id": str(it.get("id") or ""),
                    "status": it.get("status"),
                    "stars": it.get("stars"),
                    "page": section(it.get("page")),
                }
            )

    for uid in set(per) | set(fb):
        if uid not in users:
            users[uid] = {**_blank(uid), "gone": True}
    for uid, u in users.items():
        # A pseudonym nobody resolved: someone, but not known to be anyone.
        u["pseudonym"] = bool(PSEUDONYM.fullmatch(uid))
        if u["pseudonym"]:
            u["gone"] = False
        u["guessed"] = False
        if not u["email"] and uid != OWNER and (email := email_from_slug(uid)):
            u.update(email=email, guessed=True)
        u["test"] = is_test(u["email"], uid)
        if uid in signed_up:
            u.update(first_seen=signed_up[uid], estimated=False)
        elif (first := per[uid]["first"] if uid in per else "") and (
            not u["first_seen"] or first < u["first_seen"]
        ):
            # Used before the date its folder gives: the folder was made again
            # (a local copy), so the real signup is older than anything known.
            u.update(first_seen=first, estimated=True)
        # The account's own record wins; the log only fills an account whose
        # signup is in the window but whose prefs were not read (a local copy).
        if not u["source"] and signup_src.get(uid):
            u["source"] = signup_src[uid]

    def signup_day(u: dict) -> str:
        return "" if u["estimated"] else u["first_seen"][:10]

    week = (today - timedelta(days=6)).isoformat()
    out = []
    for uid, u in users.items():
        p = per.get(uid)
        seen = max((d["seen"] for d in u["devices"]), default=0.0)
        last = max(seen, p["last"] if p else 0.0)
        f = fb.get(uid, {"up": 0, "down": 0, "notes": [], "ratings": []})
        out.append(
            {
                **u,
                "label": u["email"] or uid,
                "last_active": _iso(last),
                "active_days_7": sum(1 for d in (p["days"] if p else ()) if d >= week),
                "active_days_30": len(p["days"]) if p else 0,
                "active_days": sorted(p["days"]) if p else [],
                "launches": p["launches"] if p else 0,
                "uploads": p["uploads"] if p else 0,
                "entry": p["entry"] if p else [],
                "wizard": p["wizard"] if p else None,
                "chats": p["chats"] if p else 0,
                "tokens": p["tokens"] if p else 0,
                "usd": round(p["usd"], 4) if p else 0.0,
                "unpriced": p["unpriced"] if p else 0,
                "imports": p["imports"] if p else [],
                "import_error": p["import_error"] if p else None,
                "pages": dict(p["pages"].most_common()) if p else {},
                "ai_by_day": [{"day": d, **v} for d, v in sorted(p["by_day"].items())]
                if p
                else [],
                "timeline": sorted(p["timeline"], key=lambda r: r["ts"], reverse=True)[
                    :TIMELINE
                ]
                if p
                else [],
                "thumbs_up": f["up"],
                "thumbs_down": f["down"],
                "ratings": sorted(f["ratings"], key=lambda r: r["ts"], reverse=True)[
                    :RATINGS
                ],
                "feedback": sorted(f["notes"], key=lambda r: r["ts"], reverse=True),
            }
        )
    out.sort(key=lambda r: r["last_active"], reverse=True)

    # Every figure below is people's: test accounts are listed, never counted.
    real = [r for r in out if not r["test"]]
    # A pseudonym is activity, not an account: likely one already listed.
    known = [r for r in real if not r["pseudonym"]]
    # No folder in the bucket is a deleted account; in a local copy it is only
    # an account the copy has not caught up with.
    for r in out:
        r["deleted"] = r["gone"] and source == "bucket"
        r["joined"] = not r["test"] and signup_day(r) >= first_day
    kept = [r for r in known if not r["deleted"]]

    daily = {
        d: {"day": d, "active": 0, "signups": 0, "chats": 0, "tokens": 0, "imports": 0}
        for d in window
    }
    for r in real:
        for d in r["active_days"]:
            if d in daily:
                daily[d]["active"] += 1
        for v in r["ai_by_day"]:
            if v["day"] in daily:
                daily[v["day"]]["chats"] += v["chats"]
                daily[v["day"]]["tokens"] += v["tokens"]
        for imp in r["imports"]:
            if imp["ts"][:10] in daily:
                daily[imp["ts"][:10]]["imports"] += 1
        if signup_day(r) in daily:
            daily[signup_day(r)]["signups"] += 1

    def active_since(n: int) -> int:
        start = (today - timedelta(days=n - 1)).isoformat()
        return sum(1 for r in real if any(d >= start for d in r["active_days"]))

    month = (today - timedelta(days=days - 1)).isoformat()
    # Where the window's signups said they came from (`first_source`, written
    # once at signup by web.attribution). An account with no tag is not
    # "direct": a shared link or a typed address carries none either.
    origins = Counter(r["source"] for r in real if signup_day(r) >= month)

    def period(lo: date, hi: date) -> dict:
        """What the real accounts did between lo and hi, both days included."""
        a, b = lo.isoformat(), hi.isoformat()
        got = {"active": 0, "chats": 0, "tokens": 0, "imported": 0, "signups": 0}
        for r in real:
            h = hist.get(r["id"]) or blank_hist()
            got["active"] += any(a <= d <= b for d in h["days"])
            got["chats"] += sum(n for d, n in h["chats"].items() if a <= d <= b)
            got["tokens"] += sum(n for d, n in h["tokens"].items() if a <= d <= b)
            got["imported"] += any(a <= d <= b for d in h["imports"])
            got["signups"] += bool(s := signup_day(r)) and a <= s <= b
        return got

    # The window before this one, same length: the comparison the KPIs show.
    before = period(today - timedelta(days=2 * days - 1), today - timedelta(days=days))
    week_before = period(today - timedelta(days=13), today - timedelta(days=7))
    yesterday = period(today - timedelta(days=1), today - timedelta(days=1))
    # Accounts before this window: today's, less the ones that signed up in it.
    # Accounts with no known signup day count as before, as the total does.
    accounts_before = len(kept) - sum(1 for r in kept if signup_day(r) >= first_day)
    return {
        "today": today.isoformat(),
        "origins": [
            {"source": s, "signups": n}
            for s, n in sorted(origins.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "days": days,
        "totals": {
            "accounts": len(kept),
            "with_files": sum(1 for r in known if not r["gone"]),
            "deleted": len(known) - len(kept),
            "tests": len(out) - len(real),
            "pseudonyms": len(real) - len(known),
            "dau": active_since(1),
            "wau": active_since(7),
            "mau": active_since(days),
            # Signups counted as the daily series does, deleted accounts too.
            "new_7d": sum(1 for r in real if signup_day(r) >= week),
            "new_30d": sum(1 for r in real if signup_day(r) >= month),
            "imported": sum(1 for r in kept if imported(r)),
            "chats": sum(r["chats"] for r in real),
            "tokens": sum(r["tokens"] for r in real),
            "usd": round(sum(r["usd"] for r in real), 4),
            "unpriced": sum(r["unpriced"] for r in real),
            # The same measures over the period before, for the KPI deltas.
            "prev": {
                "accounts": accounts_before,
                "dau": yesterday["active"],
                "wau": week_before["active"],
                "mau": before["active"],
                "new_7d": week_before["signups"],
                "new_30d": before["signups"],
                "imported": before["imported"],
                "chats": before["chats"],
                "tokens": before["tokens"],
            },
            # Accounts whose imports landed in this window, to compare with prev.imported.
            "imported_period": period(today - timedelta(days=days - 1), today)[
                "imported"
            ],
        },
        "daily": list(daily.values()),
        **activation([r for r in out if r["joined"]], signup_day, today),
        "users": out,
    }


def entry_mark(line: dict) -> str:
    """What a line says was done on the way to a book, "" for anything else.

    gate: a new account's first screen, "bring your portfolio"; type: the form
    to type positions; later: "I don't have it here"; lite: "I don't invest yet";
    look: "I want to look around first".
    """
    if line.get("event") == "start.chosen":
        return str(line["to"]) if line.get("to") in ("lite", "look") else ""
    action = line.get("action")
    if action == "guide" and line.get("detail") == "later":
        return "later"
    return {"gate": "gate", "type_open": "type"}.get(str(action), "")


def wizard_step(so_far: dict | None, line: dict) -> dict:
    """An account's way through the first-run wizard, one more line in.

    state: "done" (reached the last screen), "skipped" (left by the header's
    "skip setup") or "left" (neither: it stopped at `at`, the last screen it
    was shown). Skipping lands on the last screen too, so it wins over "done",
    in whatever order the two lines arrive. Finishing is final: reading the
    wizard again later does not undo it.
    """
    w = so_far or {"state": "left", "at": "", "shown": [], "skipped": []}
    step, action = str(line.get("step") or ""), str(line.get("action") or "")
    if step == "all":
        if action == "skipped":
            w["state"] = "skipped"
    elif step == "done":
        if w["state"] == "left":
            w["state"] = "done"
    elif action == "shown":
        if w["state"] == "left":
            w["at"] = step
        if step not in w["shown"]:
            w["shown"].append(step)
    elif action == "skipped" and step not in w["skipped"]:
        w["skipped"].append(step)
    # Went back and answered it after all.
    elif action == "answered" and step in w["skipped"]:
        w["skipped"].remove(step)
    return w


def activation(
    cohort: list[dict], signup_day: Callable[[dict], str], today: date
) -> dict:
    """What the window's signups went on to do, and week by week who came back.

    funnel: of the signups, how many finished the first-run wizard, reached the
    import (its page, or the screen a new account opens on; a book in counts,
    however it got there), have a book, asked the
    AI, and — among those whose first week is over — used the app again after it.
    cohorts: signups grouped by the week (Monday) they joined; cell k is how
    many were active in their own k-th week, of those who have reached it.
    """

    def start(r: dict) -> date:
        return date.fromisoformat(signup_day(r))

    def active_between(r: dict, lo: date, hi: date) -> bool:
        a, b = lo.isoformat(), hi.isoformat()
        return any(a <= d <= b for d in r["active_days"])

    ripe = [r for r in cohort if start(r) + timedelta(days=7) <= today]
    funnel = {
        "signups": len(cohort),
        "wizard": sum(1 for r in cohort if (r["wizard"] or {}).get("state") == "done"),
        "opened": sum(
            1
            for r in cohort
            if imported(r) or r["uploads"] or r["entry"] or r["pages"].get("/import")
        ),
        "imported": sum(1 for r in cohort if imported(r)),
        "asked": sum(1 for r in cohort if r["chats"] > 0),
        "eligible": len(ripe),
        "returned": sum(
            1 for r in ripe if active_between(r, start(r) + timedelta(days=7), today)
        ),
    }
    weeks: dict[str, list[dict]] = defaultdict(list)
    for r in cohort:
        s = start(r)
        weeks[(s - timedelta(days=s.weekday())).isoformat()].append(r)
    cohorts = []
    for monday, members in sorted(weeks.items()):
        cells = []
        for k in itertools.count():
            reached = [r for r in members if start(r) + timedelta(days=7 * k) <= today]
            if not reached:
                break
            cells.append(
                {
                    "eligible": len(reached),
                    "active": sum(
                        1
                        for r in reached
                        if active_between(
                            r,
                            start(r) + timedelta(days=7 * k),
                            start(r) + timedelta(days=7 * k + 6),
                        )
                    ),
                    # Someone's week still running: the cell can only go up.
                    "open": any(
                        start(r) + timedelta(days=7 * k + 6) >= today for r in reached
                    ),
                }
            )
        cohorts.append({"week": monday, "size": len(members), "weeks": cells})
    return {"funnel": funnel, "cohorts": cohorts}


# ----------------------------------------------------------------- visits

# The landing's page views: one `landing.view` line per response
# (web.server.landing_response). They carry no user, so the account read above
# never sees them. Two thousand lines a month: read whole on every snapshot,
# no cache of their own.
VISIT_LIMIT = 200_000
# Hosts of a search engine's results page: the organic share of the views.
# accounts.google.com is the sign-in redirect, not a search, and is not here.
SEARCH_HOSTS = frozenset(
    {
        "google.com",
        "bing.com",
        "duckduckgo.com",
        "yahoo.com",
        "baidu.com",
        "yandex.ru",
        "ecosia.org",
        "search.brave.com",
    }
)


_GOOGLE_TLD = re.compile(r"google\.([a-z]{2,3}\.)?[a-z]{2,3}")


def _is_search(ref: str) -> bool:
    """A referrer host (web.attribution.ref_host) that is a results page."""
    return ref in SEARCH_HOSTS or _GOOGLE_TLD.fullmatch(ref) is not None


# The app sending its own visitors back to the landing: the site itself, and
# the Cloud Run address the app is served from (ref_host cuts it short, so the
# prefix is what survives). These are not acquisition.
APP_HOSTS = frozenset({"mybrainstock.com"})
APP_HOST_PREFIXES = ("topstocks-",)


def _is_app(ref: str) -> bool:
    return ref in APP_HOSTS or ref.startswith(APP_HOST_PREFIXES)


def _is_tiktok(src: str, ref: str) -> bool:
    """A view TikTok brought: its campaign token (`tiktok`, `tiktok-dia3`) or a
    referrer on its own hosts (tiktok.com, vm.tiktok.com)."""
    return src.startswith("tiktok") or ref == "tiktok.com" or ref.endswith(".tiktok.com")


def visit_filter() -> str:
    return " AND ".join(
        [
            'resource.type="cloud_run_revision"',
            f'resource.labels.service_name="{SERVICE}"',
            'jsonPayload.event="landing.view"',
        ]
    )


def fetch_visits(
    days: int = DAYS, run: Runner = _gcloud, since: str | None = None
) -> tuple[list[dict], bool]:
    """The window's landing views, oldest first; and whether the read was cut."""
    cmd = [
        "gcloud",
        "logging",
        "read",
        visit_filter() + _since(since),
        "--project",
        PROJECT,
        "--freshness",
        f"{days}d",
        "--limit",
        str(VISIT_LIMIT),
        "--order",
        "desc",
        "--format",
        "json(timestamp,jsonPayload.bot,jsonPayload.src,jsonPayload.ref)",
    ]
    raw = json.loads(run(cmd) or "[]")
    out = []
    for e in raw:
        body = e.get("jsonPayload") or {}
        ts = str(e.get("timestamp") or "")
        if ts:
            out.append(
                {
                    "ts": ts,
                    "bot": bool(body.get("bot")),
                    "src": str(body.get("src") or ""),
                    "ref": str(body.get("ref") or ""),
                }
            )
    out.sort(key=lambda r: r["ts"])
    return out, len(raw) >= VISIT_LIMIT


def visits(
    lines: Iterable[dict],
    *,
    today: date | None = None,
    days: int = DAYS,
) -> dict:
    """Landing views for the page: people and automated fetches apart.

    `human` is what a browser did from outside the app (`bot` is
    web.attribution's guess, not a proof, so the page says "automáticas", never
    "rastreadores"). `from_app` are the human views the app sent back to the
    landing (own referrer): kept apart so `human` measures acquisition. `search`
    is the external human views whose referrer is a results page: the organic
    share. `by_source` is the external human views per campaign token, the same
    key the signups use (`first_source`), so the two can sit side by side.
    `by_source_daily` is those same views per day, one list per token aligned to
    `daily`.
    `tiktok` is the external human views from TikTok, by tag or by referrer
    host; `tiktok_tagged` is the part that carried the tag (the rest came with
    no link tag, only a TikTok referrer).
    """
    today = today or datetime.now(UTC).date()
    window = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    daily = {d: {"day": d, "human": 0, "automated": 0} for d in window}
    at = {d: i for i, d in enumerate(window)}
    sources: Counter = Counter()
    per_day: dict[str, list[int]] = {}
    tiktok = tiktok_tagged = 0
    human = automated = from_app = search = 0
    for line in lines:
        day = line["ts"][:10]
        if day not in daily:
            continue
        if line["bot"]:
            automated += 1
            daily[day]["automated"] += 1
            continue
        if _is_app(line["ref"]):
            from_app += 1
            continue
        human += 1
        daily[day]["human"] += 1
        sources[line["src"]] += 1
        per_day.setdefault(line["src"], [0] * days)[at[day]] += 1
        search += _is_search(line["ref"])
        if _is_tiktok(line["src"], line["ref"]):
            tiktok += 1
            tiktok_tagged += line["src"].startswith("tiktok")
    return {
        "status": "ok",
        "error": "",
        "days": days,
        "human": human,
        "from_app": from_app,
        "automated": automated,
        "search": search,
        "tiktok": tiktok,
        "tiktok_tagged": tiktok_tagged,
        "daily": list(daily.values()),
        "by_source": [
            {"source": s, "views": n}
            for s, n in sorted(sources.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "by_source_daily": per_day,
    }


# ------------------------------------------------------------------- health

# How the app held up: what the browsers reported (`client.*`, see
# `stocks.api.routes.client_health`, `vitals`, `client_error`) and what the
# server said of its own memory (`mem.sample`). Aggregated here, never per
# account: the page answers "is it healthy, and where is it not", not "who".
HEALTH_EVENTS = (
    "client.freeze",
    "client.request",
    "client.session",
    "client.error",
    "client.vital",
    "mem.sample",
)
HEALTH_FIELDS = (
    "event",
    "user",
    "where",
    "ua",
    "metric",
    "rating",
    "duration_ms",
    "score",
    "scripts",
    "heap_mb",
    "dom_nodes",
    "milestone_min",
    "outcome",
    "path",
    "exc",
    "error",
    "kind",
    "stale_bundle",
    "rss_mb",
    "cgroup_mb",
    "limit_mb",
)
HEALTH_LIMIT = 200_000
# A freeze, a slow call or a tab heap are only worth naming from here up.
HEALTH_TOP = 5
#: Errors count only this recent: a bug fixed three weeks ago is not news.
ERROR_DAYS = 7
VITALS = ("LCP", "INP", "CLS", "TTFB")
# What an account can run into, and how many of them its row keeps.
FAULTS = ("slow", "timeout", "network", "error", "freeze")
FAULTS_KEPT = 50


def health_filter() -> str:
    names = " OR ".join(f'"{e}"' for e in HEALTH_EVENTS)
    return " AND ".join(
        [
            'resource.type="cloud_run_revision"',
            f'resource.labels.service_name="{SERVICE}"',
            f"jsonPayload.event=({names})",
        ]
    )


def fetch_health(
    days: int = DAYS, run: Runner = _gcloud, since: str | None = None
) -> tuple[list[dict], bool]:
    """The window's health lines, oldest first; and whether the read was cut."""
    fields = ",".join(f"jsonPayload.{f}" for f in HEALTH_FIELDS)
    cmd = [
        "gcloud",
        "logging",
        "read",
        health_filter() + _since(since),
        "--project",
        PROJECT,
        "--freshness",
        f"{days}d",
        "--limit",
        str(HEALTH_LIMIT),
        "--order",
        "desc",
        "--format",
        f"json(timestamp,{fields})",
    ]
    raw = json.loads(run(cmd) or "[]")
    out = []
    for e in raw:
        body = e.get("jsonPayload") or {}
        ts = str(e.get("timestamp") or "")
        if ts and body.get("event"):
            out.append({"ts": ts, **{k: body[k] for k in HEALTH_FIELDS if k in body}})
    out.sort(key=lambda r: r["ts"])
    return out, len(raw) >= HEALTH_LIMIT


def _pct(values: list[float], q: float) -> float | None:
    """The q-th percentile by nearest rank; None for nothing."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def _num(value: object) -> float | None:
    return (
        float(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        else None
    )


def _rounded(value: float | None, digits: int = 0) -> float | int | None:
    if value is None:
        return None
    return round(value) if digits == 0 else round(value, digits)


def health(
    lines: Iterable[dict],
    *,
    today: date | None = None,
    days: int = DAYS,
) -> dict:
    """The window's health for the page: browsers, tabs, calls and the server.

    Vitals are per metric with the share rated "good" (web.dev's own cut, as
    the browser rated it). Freezes and failed calls are counted per day and
    named by page and by path; `users` is how many accounts met at least one,
    so a single bad tab is not mistaken for a trend. `tabs` is the heap and the
    DOM by tab age, the way a leak shows. `server` is the container's memory
    against its limit, the daily peak and the latest sample.
    """
    today = today or datetime.now(UTC).date()
    window = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    daily = {
        d: {"day": d, "freezes": 0, "failed": 0, "errors": 0, "mem_peak_mb": None}
        for d in window
    }
    recent = set(window[-ERROR_DAYS:])
    vitals: dict[str, list[dict]] = defaultdict(list)
    freeze_ms: list[float] = []
    freeze_pages: dict[str, list[float]] = defaultdict(list)
    freeze_users: set[str] = set()
    freeze_blame: Counter = Counter()
    ua_freezes: Counter = Counter()
    calls: Counter = Counter()
    by_outcome: Counter = Counter()
    call_users: set[str] = set()
    lost_users: set[str] = set()
    errors: Counter = Counter()
    old_build = 0
    error_users: set[str] = set()
    tabs: dict[int, dict[str, list[float]]] = defaultdict(lambda: {"heap": [], "dom": []})
    server_last: dict | None = None
    for line in lines:
        day = line["ts"][:10]
        if day not in daily:
            continue
        event = line.get("event")
        user = str(line.get("user") or "")
        # `client.error` names the screen with its query; the page is the part
        # before it, so one screen is one row and no search term is shown.
        page = str(line.get("where") or "home").split("?", 1)[0] or "home"
        if event == "client.vital":
            metric = line.get("metric")
            value = _num(
                line.get("score") if metric == "CLS" else line.get("duration_ms")
            )
            if metric in VITALS and value is not None:
                vitals[metric].append({"v": value, "good": line.get("rating") == "good"})
        elif event == "client.freeze":
            ms = _num(line.get("duration_ms")) or 0
            freeze_ms.append(ms)
            freeze_pages[page].append(ms)
            daily[day]["freezes"] += 1
            ua_freezes[str(line.get("ua") or "other")] += 1
            if user:
                freeze_users.add(user)
            scripts = line.get("scripts")
            if isinstance(scripts, list) and scripts:
                # The longest blamed script, without its timing: it names a place.
                freeze_blame[re.sub(r"\s*\(\d+ms\)$", "", str(scripts[0]))] += 1
        elif event == "client.request":
            outcome = str(line.get("outcome") or "")
            calls[(str(line.get("path") or "?"), outcome)] += 1
            by_outcome[outcome] += 1
            # A slow call did answer: it is told apart, not as a failure.
            daily[day]["failed"] += outcome != "slow"
            if user:
                call_users.add(user)
                if outcome != "slow":
                    lost_users.add(user)
        elif event == "client.error":
            if day not in recent:
                continue
            if line.get("stale_bundle"):
                # A tab opened before a deploy runs the code the deploy
                # replaced: the bug may be fixed already, so it is not counted.
                old_build += 1
                continue
            key = (str(line.get("exc") or "Error"), str(line.get("error") or ""), page)
            errors[key] += 1
            daily[day]["errors"] += 1
            if user:
                error_users.add(user)
        elif event == "client.session":
            age, heap = _num(line.get("milestone_min")), _num(line.get("heap_mb"))
            dom = _num(line.get("dom_nodes"))
            if age is not None:
                if heap is not None:
                    tabs[int(age)]["heap"].append(heap)
                if dom is not None:
                    tabs[int(age)]["dom"].append(dom)
        elif event == "mem.sample":
            used = _num(line.get("cgroup_mb")) or _num(line.get("rss_mb"))
            if used is not None:
                peak = daily[day]["mem_peak_mb"]
                daily[day]["mem_peak_mb"] = used if peak is None else max(peak, used)
                server_last = {
                    "at": line["ts"],
                    "used_mb": round(used),
                    "limit_mb": _rounded(_num(line.get("limit_mb"))),
                }
    return {
        "status": "ok",
        "error": "",
        "days": days,
        "vitals": [
            {
                "metric": m,
                "n": len(vitals[m]),
                "p50": _rounded(
                    _pct([r["v"] for r in vitals[m]], 0.5), 3 if m == "CLS" else 0
                ),
                "p75": _rounded(
                    _pct([r["v"] for r in vitals[m]], 0.75), 3 if m == "CLS" else 0
                ),
                "p95": _rounded(
                    _pct([r["v"] for r in vitals[m]], 0.95), 3 if m == "CLS" else 0
                ),
                "good": round(100 * sum(r["good"] for r in vitals[m]) / len(vitals[m])),
            }
            for m in VITALS
            if vitals[m]
        ],
        "freezes": {
            "total": len(freeze_ms),
            "users": len(freeze_users),
            "p50_ms": _rounded(_pct(freeze_ms, 0.5)),
            "p95_ms": _rounded(_pct(freeze_ms, 0.95)),
            "by_page": [
                {"page": pg, "n": len(v), "p95_ms": _rounded(_pct(v, 0.95))}
                for pg, v in sorted(
                    freeze_pages.items(), key=lambda kv: (-len(kv[1]), kv[0])
                )[:HEALTH_TOP]
            ],
            "by_ua": [{"ua": u, "n": n} for u, n in ua_freezes.most_common(HEALTH_TOP)],
            "blamed": [
                {"where": w, "n": n} for w, n in freeze_blame.most_common(HEALTH_TOP)
            ],
        },
        "calls": {
            "total": sum(by_outcome.values()),
            "users": len(call_users),
            "lost_users": len(lost_users),
            "by_outcome": {
                k: by_outcome.get(k, 0) for k in ("slow", "timeout", "network")
            },
            "top": [
                {"path": p, "outcome": o, "n": n}
                # Calls that never answered come before slow ones: a slow
                # route is seen dozens of times and would bury them.
                for (p, o), n in sorted(
                    calls.items(),
                    key=lambda kv: (kv[0][1] == "slow", -kv[1], kv[0]),
                )[:HEALTH_TOP]
            ],
        },
        "errors": {
            "total": sum(errors.values()),
            "users": len(error_users),
            "days": min(ERROR_DAYS, days),
            "old_build": old_build,
            "top": [
                {
                    "exc": e,
                    "error": m,
                    "page": pg,
                    "n": n,
                }
                for (e, m, pg), n in sorted(
                    errors.items(), key=lambda kv: (-kv[1], kv[0])
                )[:HEALTH_TOP]
            ],
        },
        "tabs": [
            {
                "minutes": age,
                "n": len(v["heap"]) or len(v["dom"]),
                "heap_p50": _rounded(_pct(v["heap"], 0.5)),
                "heap_p95": _rounded(_pct(v["heap"], 0.95)),
                "dom_p95": _rounded(_pct(v["dom"], 0.95)),
            }
            for age, v in sorted(tabs.items())
        ],
        "server": {"last": server_last},
        "daily": list(daily.values()),
    }


def faults(
    lines: Iterable[dict],
    *,
    today: date | None = None,
    days: int = DAYS,
) -> dict[str, dict]:
    """The same failures `health` totals, by the account that met them.

    `slow` is counted but never listed: the answer came. `recent` holds the
    ones that broke something, newest first: a call that got no answer
    ("network", "timeout"), a script error or a freeze.
    """
    today = today or datetime.now(UTC).date()
    first_day = (today - timedelta(days=days - 1)).isoformat()
    errors_from = (today - timedelta(days=min(ERROR_DAYS, days) - 1)).isoformat()
    last_day = today.isoformat()
    out: dict[str, dict] = {}
    for line in lines:
        user, day = str(line.get("user") or ""), str(line["ts"])[:10]
        if not user or not first_day <= day <= last_day:
            continue
        event = line.get("event")
        what = str(line.get("where") or "home").split("?", 1)[0] or "home"
        if event == "client.request":
            kind, what = str(line.get("outcome") or ""), str(line.get("path") or "?")
        elif event == "client.freeze":
            kind = "freeze"
        elif (
            event == "client.error"
            and day >= errors_from
            and not line.get("stale_bundle")
        ):
            kind = "error"
        else:
            continue
        if kind not in FAULTS:
            continue
        row = out.setdefault(user, {**dict.fromkeys(FAULTS, 0), "recent": []})
        row[kind] += 1
        if kind != "slow":
            row["recent"].append({"ts": line["ts"], "kind": kind, "what": what})
    for row in out.values():
        row["recent"].sort(key=lambda r: r["ts"], reverse=True)
        del row["recent"][FAULTS_KEPT:]
    return out


def snapshot(
    days: int = DAYS,
    run: Runner = _gcloud,
    progress: Callable[[str], None] = lambda _s: None,
) -> dict:
    """Read everything, fold it, keep it in SNAPSHOT_FILE; return it."""
    guard()
    if storage.enabled():
        storage._client()  # built once here: two threads must not race to it
    # No read depends on another: all go at once, and each is collected where
    # its part of the page is built.
    pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="read")
    reads = Reads(
        accounts=pool.submit(accounts),
        logs=pool.submit(logs, days, run),
        feedback=pool.submit(feedback),
        visits=pool.submit(
            kept_lines, "visits", visit_filter(), fetch_visits, days, run
        ),
        health=pool.submit(
            kept_lines,
            "health",
            [health_filter(), HEALTH_FIELDS],
            fetch_health,
            days,
            run,
        ),
    )
    try:
        return _snapshot(days, progress, reads)
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


@dataclass
class Reads:
    accounts: Future
    logs: Future
    feedback: Future
    visits: Future
    health: Future


def _snapshot(days: int, progress: Callable[[str], None], reads: Reads) -> dict:
    progress("accounts")
    rows, owner_slug = reads.accounts.result()
    progress("logs")
    lines, log_status = reads.logs.result()
    key = pseudonym_key()
    slugs = [r["id"] for r in rows] + ([owner_slug] if owner_slug else [])
    # A deleted account has no folder: only its older lines still name it.
    slugs += [str(ln["user"]) for ln in lines if ln.get("user")]
    lines = unmask(lines, slugs, key)
    progress("feedback")
    try:
        items, fb_error = reads.feedback.result(), ""
    except ReadOnly:
        raise
    except Exception as exc:  # noqa: BLE001 — a page without thumbs beats none
        items, fb_error = [], f"{type(exc).__name__}: {exc}"[:300]
    progress("visits")
    try:
        seen, cut = reads.visits.result()
        vis = visits(seen, days=days)
        vis["status"] = "truncated" if cut else "ok"
    except ReadOnly:
        raise
    except Exception as exc:  # noqa: BLE001 — the page without visits beats none
        vis = {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}
    progress("health")
    try:
        seen_health, cut_health = reads.health.result()
        seen_health = unmask(seen_health, slugs, key)
        hl = health(seen_health, days=days)
        broke = faults(seen_health, days=days)
        if owner_slug in broke:
            broke[OWNER] = broke.pop(owner_slug)
        hl["status"] = "truncated" if cut_health else "ok"
    except ReadOnly:
        raise
    except Exception as exc:  # noqa: BLE001 — the page without health beats none
        hl = {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}
        broke = None
    src = source()
    data = fold(rows, owner_slug, lines, items, days=days, source=src)
    for u in data["users"]:
        # None: not read. {}: read, and nothing went wrong.
        u["faults"] = None if broke is None else broke.get(u["id"], {})
    data.update(
        sections=section_names(),
        generated_at=datetime.now(UTC).isoformat(),
        source=src,
        unmasked=key is not None,
        logs=log_status,
        feedback_error=fb_error,
        visits=vis,
        health=hl,
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with _snapshot_lock:
        _remark(data)
        atomic.write_json(SNAPSHOT_FILE, data)
    return data


def _remark(data: dict) -> None:
    """The marks set while this snapshot was being built, over what it read."""
    from stocks.web import feedback as store

    marked = store.marks()
    for user in data.get("users", []):
        for note in user.get("feedback", []):
            if note.get("status"):
                note["status"] = marked.get(note.get("id"), note["status"])


def stale(data: dict, now: datetime | None = None) -> bool:
    """Built more than STALE_S ago, or with no date to tell."""
    try:
        built = datetime.fromisoformat(data["generated_at"])
    except (KeyError, TypeError, ValueError):
        return True
    return ((now or datetime.now(UTC)) - built).total_seconds() > STALE_S


def cached() -> dict | None:
    try:
        return json.loads(SNAPSHOT_FILE.read_text())
    except (OSError, ValueError):
        return None
