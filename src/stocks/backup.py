"""Point-in-time snapshots of the persistence bucket, and their restore path.

The bucket behind stocks.storage is a mirror, not a backup: every write —
including a corrupt portfolio.db or a bad migration — syncs to it immediately
and replaces the only copy. R2 has no bucket versioning, so this module keeps
history the plain way: a daily (cron) or on-demand server-side copy of every
live object under a stamped prefix,

    backups/2026-08-31T04-17-02Z/data/users/<slug>/portfolio.db
    backups/2026-08-31T04-17-02Z/watchlist.yaml
    ...

and a restore that copies one stamp's tree back over the live keys. Copies are
CopyObject calls — no object bytes travel through the job runner. The one
exception is the monthly restore drill (`drill`), which reads a snapshot down
to a scratch directory to prove it loads, and reports only counts.

Run from the CLI (`stocks backup run|list|restore|drill`) and from the
scheduled workflow (.github/workflows/backup.yml), which also runs the monthly
restore drill. The app reads the two markers those leave (`watch`) and logs an
ERROR, which pages, when either is late. Everything here needs [storage]
configured; without it the commands refuse rather than silently do nothing.
"""

from __future__ import annotations

import calendar
import json
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

from stocks import obs, storage

PREFIX = "backups/"
KEEP_DEFAULT = 30  # snapshots retained by prune (roughly a month of dailies)
# The bucket lock (infra/main.tf, `cloudflare_r2_bucket_lock.snapshots`): no
# key deletes or overwrites a snapshot object younger than this, so a leaked
# token cannot take the history with the live data. Well under KEEP_DEFAULT
# dailies, so prune never reaches a stamp still locked.
LOCKED_DAYS = 21

# What the last snapshot and the last restore drill were, one small object
# each, so the app can tell they happened without listing a month of
# snapshots. Directly under PREFIX: snapshots() only counts keys with a stamp
# directory, so neither is ever mistaken for one.
MARKER = f"{PREFIX}latest.json"
DRILL = f"{PREFIX}drill.json"

# Past these the app logs `backup.stale` (an ERROR, so it pages). The snapshot
# is daily and GitHub's cron runs up to an hour or two late; the drill is
# monthly (on the 1st), so a missed one shows well before a second is due.
SNAPSHOT_STALE_S = 36 * 3600
DRILL_STALE_S = 40 * 86400

# CopyObject calls in flight at once. Each is one round trip to R2 for a
# server-side copy, so the job is latency-bound: a serial loop over every
# live object outgrew the cron's timeout as accounts grew. Below
# storage.MAX_POOL so the client never queues on its own connections.
WORKERS = 16


def _each(fn: Callable[[str], None], keys: Iterable[str]) -> int:
    """Apply `fn` to every key, WORKERS at a time; returns the count.

    The first failure propagates (the map re-raises when it reaches it), so a
    run that could not copy something ends loud rather than with a snapshot
    that quietly misses an account.
    """
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return sum(1 for _ in pool.map(fn, keys))


def _require_storage() -> None:
    if not storage.enabled():
        raise RuntimeError(
            "[storage] is not configured — backups snapshot the persistence "
            "bucket, so there is nothing to back up (set STOCKS_STORAGE_* or "
            "the [storage] secrets)."
        )


def _stamp(now: float | None = None) -> str:
    """UTC timestamp usable as a key segment (no colons: S3 keys allow them,
    but every shell/urls quoting problem starts there)."""
    return time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime(now))


# The API's persisted memos (stocks.cache): price frames that refetch
# themselves, mirrored so a fresh host can answer while Yahoo says no. Not
# user data — a snapshot that carried them would grow by megabytes a day for
# nothing anyone would ever restore.
MEMO_PREFIX = "data/memo/"
# Failed statements kept encrypted for fifteen days (portfolio.failed_files).
# A month of snapshots would keep each one for a month and a half.
KEPT_IMPORTS_PREFIX = "data/imports/raw/"
_NOT_SNAPSHOTTED = (PREFIX, MEMO_PREFIX, KEPT_IMPORTS_PREFIX)


def live_keys() -> list[str]:
    """Every key that belongs to the live tree (i.e. not a snapshot)."""
    return [k for k in storage.list_keys() if not k.startswith(_NOT_SNAPSHOTTED)]


def snapshots() -> list[str]:
    """Existing snapshot stamps, oldest first."""
    stamps = {
        k.removeprefix(PREFIX).split("/", 1)[0]
        for k in storage.list_keys(PREFIX)
        if "/" in k.removeprefix(PREFIX)
    }
    return sorted(stamps)


def run(keep: int = KEEP_DEFAULT) -> tuple[str, int]:
    """Snapshot every live object under a new stamp; prune to `keep` stamps.

    Returns (stamp, object count). The snapshot is written before anything is
    pruned, so an interrupted run can only ever leave an extra snapshot, never
    fewer than `keep`.
    """
    _require_storage()
    stamp = _stamp()
    keys = live_keys()
    with obs.timed("backup.run", stamp=stamp, objects=len(keys)):
        _each(lambda key: storage.copy_key(key, f"{PREFIX}{stamp}/{key}"), keys)
    # Only once every copy landed: a marker is a claim the snapshot is whole.
    _put(MARKER, {"stamp": stamp, "objects": len(keys), "at": time.time()})
    prune(keep)
    return stamp, len(keys)


def _put(key: str, body: dict) -> None:
    storage.write_key(key, json.dumps(body).encode())


def _get(key: str) -> dict | None:
    raw = storage.read_key(key)
    if raw is None:
        return None
    try:
        out = json.loads(raw)
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


def _stamp_at(stamp: str) -> float | None:
    try:
        return float(calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H-%M-%SZ")))
    except ValueError:
        return None


def prune(keep: int = KEEP_DEFAULT) -> list[str]:
    """Drop the oldest snapshots beyond `keep`; returns the stamps removed."""
    _require_storage()
    if keep < 1:
        raise ValueError("keep must be >= 1 — pruning everything is deletion")
    doomed = snapshots()[:-keep]
    for stamp in doomed:
        _each(storage.delete_key, storage.list_keys(f"{PREFIX}{stamp}/"))
        obs.event("backup.prune", stamp=stamp)
    return doomed


def restore(stamp: str, only: str = "") -> int:
    """Copy one snapshot's objects back over the live keys; returns the count.

    `only` narrows the restore to live keys under that prefix (e.g.
    "data/users/jane_example_com_1a2b3c4d/" for a single account). Keys the
    snapshot holds are overwritten; live keys the snapshot lacks are left
    alone — a restore never deletes.

    A running app process keeps its local files (which it treats as
    authoritative) until it restarts, so restore + redeploy/restart is the
    full procedure — see README "Backups".
    """
    _require_storage()
    if stamp not in snapshots():
        raise ValueError(
            f"no snapshot {stamp!r} — `stocks backup list` shows what exists"
        )
    src_prefix = f"{PREFIX}{stamp}/{only}"
    fields: dict[str, Any] = {"only": only} if only else {}
    with obs.timed("backup.restore", stamp=stamp, **fields):
        return _each(
            lambda key: storage.copy_key(key, key.removeprefix(f"{PREFIX}{stamp}/")),
            storage.list_keys(src_prefix),
        )


# ------------------------------------------------------------- restore drill
# A snapshot nobody ever restored is a hope. Once a month the workflow pulls
# the newest snapshot down to a scratch directory, the way a restore would
# read it, and opens every file the app would: each SQLite database passes
# `PRAGMA integrity_check`, each JSON and YAML file parses. Nothing is written
# back over the live tree.


def _check(name: str, body: bytes, scratch: Path) -> str | None:
    """Why this file would not load after a restore, or None when it would."""
    suffix = Path(name).suffix.lower()
    try:
        if suffix in (".db", ".sqlite", ".sqlite3"):
            path = scratch / name.replace("/", "__")
            path.write_bytes(body)
            con = sqlite3.connect(path)
            try:
                verdict = con.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                con.close()
            return None if verdict == "ok" else f"integrity_check: {verdict}"
        if suffix == ".json":
            json.loads(body)
        elif suffix in (".yaml", ".yml"):
            yaml.safe_load(body)
    except (sqlite3.DatabaseError, ValueError, yaml.YAMLError) as exc:
        return f"{type(exc).__name__}: {str(exc)[:120]}"
    return None


def drill(stamp: str = "") -> dict:
    """Restore the newest (or `stamp`) snapshot to a scratch dir and check it.

    Writes DRILL with the outcome either way, and raises when the snapshot is
    empty, an object could not be read, or a file would not load — so the
    workflow goes red as well as the app's watch.
    """
    _require_storage()
    stamps = snapshots()
    stamp = stamp or (stamps[-1] if stamps else "")
    if stamp not in stamps:
        raise ValueError(
            f"no snapshot {stamp!r} — `stocks backup list` shows what exists"
        )
    prefix = f"{PREFIX}{stamp}/"
    keys = storage.list_keys(prefix)
    bad: dict[str, str] = {}
    lock = threading.Lock()
    with tempfile.TemporaryDirectory(prefix="backup-drill-") as tmp:
        scratch = Path(tmp)

        def one(key: str) -> None:
            name = key.removeprefix(prefix)
            body = storage.read_key(key)
            why = "unreadable" if body is None else _check(name, body, scratch)
            if why:
                with lock:
                    bad[name] = why

        with obs.timed("backup.drill", stamp=stamp, objects=len(keys)):
            _each(one, keys)
    ok = bool(keys) and not bad
    out = {"stamp": stamp, "at": time.time(), "objects": len(keys),
           "failed": len(bad), "ok": ok}
    _put(DRILL, {**out, "bad": dict(sorted(bad.items())[:20])})
    if not ok:
        # Counts only: the workflow's log is public, and a key names an
        # account. Which files and why are in DRILL, inside the bucket.
        raise RuntimeError(
            f"restore drill of {stamp} failed: "
            + ("the snapshot is empty" if not keys else
               f"{len(bad)} of {len(keys)} files would not load (see {DRILL})")
        )
    return out


# ------------------------------------------------------------------ the watch
# What the app last read of the two markers, for `/status` (zero round trips
# there: this is filled by the cron tick, at most once a day per instance).
last_watch: dict[str, Any] = {}


def watch(now: float | None = None) -> dict[str, Any]:
    """Read both markers; ERROR `backup.stale` when either is late or failed.

    A missing marker falls back to the snapshot listing (the first night after
    this shipped had snapshots but no marker yet). Never raises: an
    unreachable bucket is `backup.watch_failed`, a warning, since storage has
    its own alarm.
    """
    now = time.time() if now is None else now
    if not storage.enabled():
        return {}
    try:
        marker = _get(MARKER)
        if marker is None:
            stamps = snapshots()
            at = _stamp_at(stamps[-1]) if stamps else None
            marker = {"stamp": stamps[-1], "at": at} if stamps else {}
        drilled = _get(DRILL) or {}
    except Exception as exc:  # noqa: BLE001 — the bucket's, reported, never the tick's
        obs.warn("backup.watch_failed", error_type=type(exc).__name__)
        last_watch.clear()
        last_watch["checked_at"] = now  # once a day, not every tick
        return {}
    seen = {
        "snapshot": marker.get("stamp"),
        "snapshot_at": marker.get("at"),
        "drill": drilled.get("stamp"),
        "drill_at": drilled.get("at"),
        "drill_ok": drilled.get("ok"),
        "checked_at": now,
    }
    late = []
    if _older(seen["snapshot_at"], now, SNAPSHOT_STALE_S):
        late.append("snapshot")
    if _older(seen["drill_at"], now, DRILL_STALE_S):
        late.append("drill")
    elif seen["drill_ok"] is not True:
        late.append("drill_failed")
    if late:
        obs.error("backup.stale", late=",".join(late), snapshot=seen["snapshot"],
                  drill=seen["drill"])
    last_watch.clear()
    last_watch.update(seen)
    return seen


def _older(at: object, now: float, limit: float) -> bool:
    return not isinstance(at, int | float) or now - at > limit


def watch_daily(now: float | None = None) -> None:
    """`watch` at most once a UTC day per instance; for the 15-minute tick."""
    now = time.time() if now is None else now
    checked = last_watch.get("checked_at")
    day = time.gmtime(now)[:3]
    if isinstance(checked, int | float) and time.gmtime(checked)[:3] == day:
        return
    watch(now)
