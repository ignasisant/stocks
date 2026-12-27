"""A tiny TTL memo for the page loaders.

The loaders in `stocks.loaders` are memoised for good reason: a ledger
replay plus a price burst for a whole book is seconds of work and a pile of
Yahoo requests.

Kept deliberately small: one dict, one lock, a TTL and a cap. Keying follows
one convention — `(db path, ledger mtime, base currency)` — so an import
invalidates a book's entries the moment the file changes rather than when a
timer runs out.

Three things a plain TTL memo does not solve:

* The shell opens a page as a dozen concurrent requests, and on a cold
  process every one of them misses the same key at the same moment. A memo
  that only *stores* results lets each of them compute its own — measured
  2026-09-27 as nine bulk downloads of one book (523 Yahoo requests for 76
  distinct URLs) behind a single cold Home, which is also the burst that
  trips Yahoo's throttle and the memory spike that has the container killed.
  So a miss is single-flight: the first caller computes, the rest wait for
  that result and share it, exception included.

* An entry that has just expired is not worthless. The reader who lands on
  minute sixteen used to pay the whole download in their request; now they
  get the fifteen-minute-old figure at once and the refresh lands in the
  background for whoever asks next (stale-while-revalidate). How long past
  its ttl an entry may still stand in is `stale_s`, three ttls by default.

* The source says no. Yahoo throttles a host for minutes at a time, and a
  memo that only lives in memory has nothing to offer when that lands on a
  fresh process — which is when it lands, because the cooldown and the
  restart are both what a burst produces. A memo declared `persist=<name>`
  lands every entry on disk under `data/memo/<name>/` and mirrors it to the
  storage bucket, and a new process reads it back. Past the stale window the
  fetch is still attempted first; only when it *fails* does the old entry
  come back, for up to `keep_s`, and the request is marked (`STALE`) so the
  response can say how old the figure is rather than pass it off as today's.

Two marks, because they ask different things of the reader. `since` is the
source refusing: the last good figure stood in after a fetch failed. `old` is
only the memo being slow: a figure from last night answers at once while
today's downloads behind it (`quiet_s`), and nothing has failed. Both say how
old the figure is; only the first may say the source is down. A figure from
last night told the reader "the price source is not answering" every morning
until a refresh landed — while Yahoo answered every request.
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import os
import pickle
import queue
import sys
import threading
import time
import zlib
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple, TypeVar, cast

from stocks import atomic, obs
from stocks.config import DATA_DIR
from stocks.secrets_env import secret

F = TypeVar("F", bound=Callable[..., Any])

# `(stamp, value)` or `(stamp, value, wall[, since[, old, settled]])`: the
# stamp is whatever `fresh` reads (a monotonic clock here, an object identity
# in `loaders._on_download`); the wall time is what a persisted entry's age is
# measured by across processes; `since` is set on an entry that was *built
# from* a salvaged one — a book priced off frames the source refused to
# refresh — so serving it marks the request just as serving the salvaged
# frames did. Staleness is a property of the figure, not of the request that
# first noticed it.
#
# `old` is the same for an entry built from one that was merely old (the
# quiet window, `mark_old`), with `settled` the monotonic time it landed. Such
# an entry is fresh for `SETTLE_S` only, not for its ttl: the refresh behind
# the old figure lands within the minute, and an entry that went on calling
# itself old for fifteen more had the shell's re-asks come back old every time.
Entry = tuple

# How long an entry built from an old one answers before it is rebuilt.
SETTLE_S = 20.0

MEMO_DIR = DATA_DIR / "memo"
# Per memo. On Cloud Run the filesystem is memory — every file here counts
# against the instance's 1GiB exactly like a live object does — so a memo
# whose entries are big (a whole book's frames, a ticker's bars) declares a
# tighter `disk_max` of its own.
DISK_MAX_FILES = 256
# Every file is zlib'd at the fastest level: a book's closes shrink 5x, its
# frames 2.5x, for a few milliseconds a write and two a read — memory on Cloud
# Run, so the held_* memos keep more books for what four cost raw.
_ZLEVEL = 1

# Every file is also signed, and nothing unsigned is unpickled. The files come
# back from the bucket, the bucket's write key is held by every cron job too,
# and unpickling runs whatever the file says to run: without the signature,
# anyone who could write one object there ran code in production.
#
# The key derives from the app's cookie secret, which the crons do not have. A
# process without it signs with a key of its own that dies with it, and keeps
# its memo off the bucket entirely: a copy nobody else can verify would only
# overwrite the app's good one at the same path. Rotating the secret, like the
# deploy that introduced this, starts every memo cold (old files are misses).
_SEAL = b"MS1"
_SEAL_LEN = len(_SEAL) + hashlib.sha256().digest_size
_PROCESS_KEY = os.urandom(32)
_derived: dict[str, bytes] = {}


def _memo_key() -> tuple[bytes, bool]:
    """The signing key, and whether other processes share it (the bucket)."""
    root = secret("AUTH_COOKIE_SECRET", "auth", "cookie_secret")
    if not root:
        return _PROCESS_KEY, False
    key = _derived.get(root)
    if key is None:
        key = hmac.new(root.encode(), b"stocks.cache.memo/v1", hashlib.sha256).digest()
        _derived.clear()
        _derived[root] = key
    return key, True


def _seal(body: bytes, key: bytes) -> bytes:
    return _SEAL + hmac.new(key, body, hashlib.sha256).digest() + body


def _unseal(raw: bytes, key: bytes) -> bytes | None:
    """The body a file was sealed with, or None: unsigned, or not by us."""
    if len(raw) < _SEAL_LEN or not raw.startswith(_SEAL):
        return None
    tag, body = raw[len(_SEAL) : _SEAL_LEN], raw[_SEAL_LEN:]
    good = hmac.new(key, body, hashlib.sha256).digest()
    return body if hmac.compare_digest(tag, good) else None


KEEP_DEFAULT_S = 3 * 86400.0

# The marker. The API middleware sets a fresh holder per request; a memo that
# serves a salvaged entry writes its wall time into it (`since`), and the
# response goes out with `X-Data-Stale-Since`; one that serves an old entry
# while its refresh runs writes `old`, and the response says
# `X-Data-Updating-Since` instead. A holder rather than a value because the
# sync routes run on a worker thread under a *copy* of the context: the
# reference is shared, a rebinding would not be.
STALE: ContextVar[dict[str, float] | None] = ContextVar("stale", default=None)

# Keys whose last background refresh failed, per store, with when: an old entry
# served while one did says the source is refusing (`since`), not that it is
# merely on its way (`old`). Cleared by the key's next landing.
_refused: dict[tuple[int, tuple], float] = {}

# Set by a caller nobody is waiting on — the warm-up route (`api.warm`) — that
# would rather run a refresh on its own thread than be answered with the entry
# it replaces: that thread has the CPU a background refresh would not, and a
# warm that started one refresh per account would be the burst against Yahoo
# it exists to avoid.
SYNC: ContextVar[bool] = ContextVar("sync_refresh", default=False)

# Told about every background refresh as it starts, with the event its landing
# sets. The API wires it to `cpu_hold.keep`: on Cloud Run a thread no request
# is waiting for runs on a throttled CPU, and stalls there.
on_background: Callable[[threading.Event], None] | None = None


def mark_stale(wall: float) -> None:
    holder = STALE.get()
    if holder is not None:
        holder["since"] = min(holder.get("since", wall), wall)


def mark_old(wall: float) -> None:
    """The request was answered with a figure past its quiet window while the
    refresh runs: old, but nothing has failed (`X-Data-Updating-Since`)."""
    holder = STALE.get()
    if holder is not None:
        holder["old"] = min(holder.get("old", wall), wall)


def mark_refreshing() -> None:
    """The request was answered from the grace window while a refresh runs:
    the response says so (`X-Data-Refreshing`), and the shell asks again a
    little later for the figures that refresh lands."""
    holder = STALE.get()
    if holder is not None:
        holder["refreshing"] = 1.0


# At most this many memo computations at once in the process, in total, for
# the whole of the page's burst. Single-flight stops one key being built twice;
# it does not stop a cold Home asking a dozen different keys together, each
# a book's worth of frames, which is the +60..150 MB step `mem.step` logs on a
# 1 GiB instance (prod 2026-12-10..13). Off (0) unless `STOCKS_MEMO_SLOTS` says
# otherwise: a local burst of the demo book (13 calls) peaks at +21 MB with or
# without it, so only prod's real books can show whether the queue buys memory
# for more than it costs in cold-Home latency.
SLOTS = int(os.environ.get("STOCKS_MEMO_SLOTS", "0"))
# A computation that cannot get a slot in this long goes ahead anyway: a
# compute that waits on a worker thread which is itself queued for a slot
# must slow down, never deadlock.
SLOT_WAIT_S = 20.0
_SLOTS = threading.BoundedSemaphore(max(SLOTS, 1))
_HOLDING: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "memo_slot", default=False
)


class _Slot:
    """The right to compute one memo entry now. A compute that runs inside
    another's (a loader built on a loader) rides the slot already held."""

    def __enter__(self) -> None:
        self.got = False
        self.token = None
        if SLOTS <= 0 or _HOLDING.get():
            return
        self.got = _SLOTS.acquire(timeout=SLOT_WAIT_S)
        self.token = _HOLDING.set(True)

    def __exit__(self, *exc: object) -> None:
        if self.token is not None:
            _HOLDING.reset(self.token)
        if self.got:
            _SLOTS.release()


def carried[T](fn: Callable[..., T]) -> Callable[..., T]:
    """`fn` run under a copy of the calling request's context, on whichever
    thread: a memo that serves a salvaged figure marks the response through
    it (`STALE`), and a worker thread starts with no context at all."""
    ctx = contextvars.copy_context()
    return lambda *args, **kwargs: ctx.copy().run(fn, *args, **kwargs)


class Flight:
    """One in-progress computation: what the followers of a miss wait on."""

    __slots__ = ("done", "error", "value")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.value: Any = None
        self.error: BaseException | None = None


def coalesced(
    store: dict[tuple, Entry],
    flights: dict[tuple, Flight],
    lock: threading.Lock,
    key: tuple,
    *,
    fresh: Callable[[Entry], bool],
    compute: Callable[[], Entry],
    max_entries: int,
    usable: Callable[[Entry], bool] | None = None,
    load: Callable[[], Entry | None] | None = None,
    salvage: Callable[[Entry], bool] | None = None,
    landed: Callable[[Entry], None] | None = None,
    expired: Callable[[Entry], bool] | None = None,
    marked: Callable[[Entry], bool] | None = None,
    name: str = "",
) -> Any:
    """The value for `key`: from `store` while `fresh(entry)`, else computed once.

    Concurrent misses on one key share the first caller's outcome, value or
    exception, so a throttled download costs one attempt and not one per
    waiter. A failure is not stored: the next caller after the flight tries
    again. The miss and the flight's registration happen under one lock,
    which is what makes "computed once" a guarantee rather than a likelihood.

    `usable(entry)` says an entry past `fresh` may still be served at once
    while the refresh runs on a background thread. `load()` supplies an entry
    for a key the store has never seen (the disk). `salvage(entry)` says an
    entry too old even for `usable` may stand in when — and only when — the
    computation fails; that is the one path that marks the request stale.
    `landed(entry)` is told about every entry that lands. `expired(entry)`
    says an entry can never answer again, and every landing sweeps those out.
    `marked(entry)` says a `usable` entry is old enough that answering with it
    marks the request old (`mark_old`) — or stale, while the key's last
    refresh failed. `name` is the memo, for the log.
    """
    if load is not None:
        with lock:
            missing = key not in store
        if missing and (loaded := load()) is not None:
            with lock:
                store.setdefault(key, loaded)
    with lock:
        entry = store.get(key)
        if entry is not None and fresh(entry) and not _unsettled(entry):
            _remark(entry)
            return entry[1]
        flight = flights.get(key)
        leader = flight is None
        if flight is None:
            flight = flights[key] = Flight()
        stale = (
            entry is not None
            and usable is not None
            and usable(entry)
            and not SYNC.get()
        )
    if stale:
        _remark(entry)
        mark_refreshing()
        old = marked is not None and len(entry) > 2 and marked(entry)
        if old:
            refused = (id(store), key) in _refused
            (mark_stale if refused else mark_old)(entry[2])
        if leader:
            if old:
                obs.event(
                    "cache.marked",
                    memo=name,
                    age_s=round(time.time() - entry[2]),
                    refused=refused,
                )
            threading.Thread(
                target=_land,
                args=(store, flights, lock, key, flight, compute, max_entries),
                kwargs={
                    "background": True,
                    "landed": landed,
                    "expired": expired,
                    "name": name,
                },
                name="cache-refresh",
                daemon=True,
            ).start()
            if on_background is not None:
                with obs.swallow("cache.hold"):
                    on_background(flight.done)
        return entry[1]
    if not leader:
        flight.done.wait()
        if flight.error is None:
            return flight.value
        return _fallback(entry, salvage, flight.error, name)
    try:
        return _land(
            store,
            flights,
            lock,
            key,
            flight,
            compute,
            max_entries,
            landed=landed,
            expired=expired,
            name=name,
        )
    except Exception as exc:
        return _fallback(entry, salvage, exc, name)


def _remark(entry: Entry) -> None:
    """An entry built from a salvaged (or old) one marks every request it
    answers."""
    if len(entry) > 3 and entry[3] is not None:
        mark_stale(entry[3])
    if len(entry) > 4 and entry[4] is not None:
        mark_old(entry[4])


def _unsettled(entry: Entry) -> bool:
    """Built from an old figure, and past `SETTLE_S`: rebuilt in the
    background, since what it was built from has likely landed by now."""
    return len(entry) > 5 and time.monotonic() - entry[5] >= SETTLE_S


def _fallback(
    entry: Entry | None, salvage, exc: BaseException, name: str = ""
) -> Any:
    """The old entry when the source refused and it may still stand in; else
    the failure, unchanged."""
    if (
        entry is not None
        and salvage is not None
        and isinstance(exc, Exception)
        and salvage(entry)
    ):
        wall = entry[2] if len(entry) > 2 else time.time()
        mark_stale(wall)
        obs.warn(
            "cache.served_stale",
            memo=name,
            age_s=round(time.time() - wall),
            error_type=type(exc).__name__,
        )
        return entry[1]
    raise exc


def _land(
    store: dict[tuple, Entry],
    flights: dict[tuple, Flight],
    lock: threading.Lock,
    key: tuple,
    flight: Flight,
    compute: Callable[[], Entry],
    max_entries: int,
    background: bool = False,
    landed: Callable[[Entry], None] | None = None,
    expired: Callable[[Entry], bool] | None = None,
    name: str = "",
) -> Any:
    """Run a flight to the ground: compute, store, release the waiters.

    In the background the exception is logged and swallowed — the stale entry
    stays, and nobody is on the stack to raise to — but the waiters that
    joined the flight without an entry of their own still get it raised.
    """
    # The compute runs under a holder of its own, so a salvage anywhere
    # beneath it (a frame this figure is built from) is caught here and
    # travels on the entry — and from there to every request it answers,
    # including the ones a background refresh never sees.
    token = STALE.set({})
    try:
        with _Slot():
            entry = compute()
    except BaseException as exc:
        flight.error = exc
        with lock:
            flights.pop(key, None)
        flight.done.set()
        if background:
            _refused[(id(store), key)] = time.time()
            # A key that never lands again stays here; a cap keeps that small.
            while len(_refused) > 256:
                _refused.pop(next(iter(_refused)))
            obs.warn(
                "cache.refresh_failed",
                memo=name,
                error_type=type(exc).__name__,
                error=str(exc)[:200],
            )
            return None
        raise
    finally:
        inner = STALE.get() or {}
        since, old = inner.get("since"), inner.get("old")
        STALE.reset(token)
    if len(entry) >= 3:
        if old is not None:
            entry = (*entry[:3], since, old, time.monotonic())
            mark_old(old)
        elif since is not None:
            entry = (*entry[:3], since)
        if since is not None:
            mark_stale(since)
    _refused.pop((id(store), key), None)
    with lock:
        # Re-inserted rather than updated so a refreshed key moves to the
        # young end of the dict: eviction is oldest-inserted-first, and a hot
        # entry that kept its original slot would be the first one dropped.
        store.pop(key, None)
        store[key] = entry
        # The cap alone never frees anything below it, and most keys here
        # carry the ledger's mtime: every import or edit strands the book's
        # previous entries — whole frames — where no reader will ask for them
        # again, until enough new keys push them out. Past the point where
        # they could answer, they go now.
        if expired is not None:
            for old in [k for k, e in store.items() if k != key and expired(e)]:
                del store[old]
        while len(store) > max_entries:
            store.pop(next(iter(store)))
        flights.pop(key, None)
    flight.value = entry[1]
    flight.done.set()
    if landed is not None:
        with obs.swallow("cache.persist"):
            landed(entry)
    return entry[1]


# --------------------------------------------------------------- the registry
# Every memo in the process, so `/status` can say which one holds the memory
# and an idle moment can sweep them all. `mem.step` names the request that grew
# the process; this names what is still holding it afterwards.
class _Memo(NamedTuple):
    name: str
    store: dict[tuple, Entry]
    lock: threading.Lock
    expired: Callable[[Entry], bool] | None


_MEMOS: list[_Memo] = []


def register(
    name: str,
    store: dict[tuple, Entry],
    lock: threading.Lock,
    expired: Callable[[Entry], bool] | None = None,
) -> None:
    """List a memo's store for `footprint` and `sweep`."""
    _MEMOS.append(_Memo(name, store, lock, expired))


def sweep() -> int:
    """Drop every entry that can never answer again, in every memo; how many.

    A landing sweeps its own memo, but a memo nobody calls again keeps its
    dead entries — whole frames — until the process ends.
    """
    dropped = 0
    for memo in _MEMOS:
        if memo.expired is None:
            continue
        with memo.lock:
            dead = [k for k, e in memo.store.items() if memo.expired(e)]
            for key in dead:
                del memo.store[key]
        dropped += len(dead)
    return dropped


def footprint(top: int = 10) -> dict:
    """What the memos hold: entries and an estimate in MB, biggest `top` named.

    The estimate is the arrays' buffers plus the containers around them, not
    an allocator figure: objects shared between memos (a book's closes inside
    the frames built from them) count once, for the first memo that holds them.
    """
    seen: set[int] = set()
    rows = []
    for memo in _MEMOS:
        with memo.lock:
            values = [entry[1] for entry in memo.store.values()]
        if not values:
            continue
        size = sum(_bytes(value, seen) for value in values)
        rows.append((size, memo.name, len(values)))
    rows.sort(reverse=True)
    mb = 1024 * 1024
    return {
        "cache_mb": round(sum(row[0] for row in rows) / mb, 1),
        "cache_entries": sum(row[2] for row in rows),
        "caches": [
            {"memo": name, "entries": n, "mb": round(size / mb, 1)}
            for size, name, n in rows[:top]
        ],
    }


def _bytes(obj: object, seen: set[int], depth: int = 0) -> int:
    if id(obj) in seen or depth > 6:
        return 0
    seen.add(id(obj))
    import numpy as np
    import pandas as pd

    if isinstance(obj, pd.DataFrame | pd.Series):
        size = int(np.sum(obj.memory_usage(index=False)))
        # `attrs` too: a frame can carry far more there than in its columns.
        return (
            size
            + _bytes(obj.index, seen, depth + 1)
            + _bytes(obj.attrs, seen, depth + 1)
        )
    if isinstance(obj, pd.Index):
        return int(obj.memory_usage())
    if isinstance(obj, np.ndarray):
        return int(obj.nbytes)
    size = sys.getsizeof(obj, 0)
    if isinstance(obj, dict):
        for key, value in obj.items():
            size += _bytes(key, seen, depth + 1) + _bytes(value, seen, depth + 1)
    elif isinstance(obj, list | tuple | set | frozenset):
        size += sum(_bytes(item, seen, depth + 1) for item in obj)
    # A record's fields, never a module's or a function's namespace: those are
    # the process's, not the memo's.
    elif hasattr(obj, "__dict__") and not (
        isinstance(obj, type | ModuleType) or callable(obj)
    ):
        size += _bytes(vars(obj), seen, depth + 1)
    return size


# ------------------------------------------------------------------- the disk
def disk_path(name: str, key: tuple) -> Path:
    digest = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()[:24]
    return MEMO_DIR / name / f"{digest}.pkl"


def write_entry(path: Path, entry: Entry, disk_max: int = DISK_MAX_FILES) -> None:
    """Land one entry on disk (atomically) and mirror it to the bucket.

    The mirror runs on its own thread: an upload is network time the reader
    who caused the refresh should not sit through, and a copy that arrives a
    moment late is still there for the next process.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = {
        "wall": entry[2],
        "value": entry[1],
        "since": entry[3] if len(entry) > 3 else None,
    }
    raw = pickle.dumps(blob, protocol=pickle.HIGHEST_PROTOCOL)
    key, shared = _memo_key()
    atomic.write_bytes(path, _seal(zlib.compress(raw, _ZLEVEL), key))
    _trim(path.parent, disk_max)
    if shared:
        _enqueue_mirror(path)


# One uploader for every memo, not a thread per write. A page refresh lands a
# dozen entries at once, and a thread each overran boto's connection pool of
# ten ("Connection pool is full, discarding connection" in the prod log) and
# held every pickle's upload buffer in memory at the same moment. A path
# written again while it waits is uploaded once, with its latest bytes.
# Unbounded: it holds paths, not bytes, and each path at most once, so it
# never outgrows the memo files on disk. A cap of 64 dropped copies whenever
# the held-ticker refresh landed ~80 entries at once (2026-10-20 triage,
# ERR-03), and a dropped copy waited for that entry's next write.
_mirror_queue: queue.Queue[Path] = queue.Queue()
_mirror_waiting: set[Path] = set()
_mirror_lock = threading.Lock()
_mirror_worker: threading.Thread | None = None


def _enqueue_mirror(path: Path) -> None:
    global _mirror_worker
    with _mirror_lock:
        if path in _mirror_waiting:
            return
        _mirror_queue.put_nowait(path)
        _mirror_waiting.add(path)
        if _mirror_worker is None or not _mirror_worker.is_alive():
            _mirror_worker = threading.Thread(
                target=_mirror_loop, name="cache-mirror", daemon=True
            )
            _mirror_worker.start()


def _mirror_loop() -> None:
    while True:
        path = _mirror_queue.get()
        with _mirror_lock:
            _mirror_waiting.discard(path)
        try:
            _mirror(path)
        finally:
            _mirror_queue.task_done()


def _mirror_flush(timeout: float = 5.0) -> bool:
    """Wait until every queued mirror has run — tests only. True when drained."""
    deadline = time.monotonic() + timeout
    while _mirror_queue.unfinished_tasks:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def _mirror(path: Path) -> None:
    with obs.swallow("cache.mirror", path=path.name):
        from stocks import storage

        storage.persist(path)


def _trim(directory: Path, disk_max: int = DISK_MAX_FILES) -> None:
    """Keep a memo's directory to `disk_max` files, oldest written first out."""
    # Two writers trim the same directory at once; a file the other one has
    # already removed is skipped rather than raised out of the write.
    stamped = []
    for file in directory.glob("*.pkl"):
        try:
            stamped.append((file.stat().st_mtime, file))
        except FileNotFoundError:
            continue
    stamped.sort(key=lambda item: item[0])
    for _, old in stamped[: max(0, len(stamped) - disk_max)]:
        old.unlink(missing_ok=True)


def read_entry(
    path: Path, not_before: float, disk_max: int = DISK_MAX_FILES
) -> Entry | None:
    """The entry on disk (the bucket's copy first on a fresh host), as a store
    entry whose age is what it was when it landed, or None.

    `not_before` is the memo's last `cache_clear`: a copy written before it
    was cleared on purpose and may only stand in for a failed fetch, never
    answer one — the bucket must not undo a refresh. Anything unreadable or
    unsigned is dropped rather than retried.
    """
    key, shared = _memo_key()
    if shared and not path.exists():
        with obs.swallow("cache.restore", path=path.name):
            from stocks import storage

            storage.restore(path)
        # The bucket keeps every copy ever written; the directory must not
        # grow back past its cap one restore at a time.
        if path.exists():
            _trim(path.parent, disk_max)
    if not path.exists():
        return None
    try:
        body = _unseal(path.read_bytes(), key)
        if body is None:
            raise ValueError("unsigned memo file")  # never unpickled
        blob = pickle.loads(zlib.decompress(body))
        wall = float(blob["wall"])
        value = blob["value"]
        since = blob.get("since")
    except Exception:  # noqa: BLE001 — a stale format is a miss, not a fault
        path.unlink(missing_ok=True)
        return None
    age = max(0.0, time.time() - wall)
    # Written before the memo was last cleared on purpose: never fresh and
    # never within grace, so the next reader fetches — but still there to
    # stand in if that fetch is refused. A stamp of -inf is exactly that.
    stamp = float("-inf") if wall <= not_before else time.monotonic() - age
    entry: Entry = (stamp, value, wall)
    return (*entry, since) if since is not None else entry


def ttl_cache(
    ttl_s: float,
    max_entries: int = 32,
    stale_s: float | None = None,
    persist: str | None = None,
    keep_s: float | None = None,
    disk_max: int = DISK_MAX_FILES,
    quiet_s: float | None = None,
) -> Callable[[F], F]:
    """Memoize a function on its arguments for `ttl_s` seconds.

    Arguments must be hashable — pass paths as strings and ticker lists as
    tuples, which is what the callers here do anyway.

    Past `ttl_s` an entry is served stale for another `stale_s` (three ttls
    unless said otherwise; 0 for a strict expiry) while a background refresh
    replaces it. With `persist`, entries also land under `data/memo/<name>/`
    and stand in for a failed fetch for up to `keep_s` (three days unless
    said otherwise) — see the module docstring. `disk_max` caps the files
    kept there.

    `quiet_s` is how far past `ttl_s` a stale answer goes unremarked; past it
    the request is marked old (`mark_old`), or stale while the last refresh
    failed. Unset, never: a long
    `stale_s` is what wants it, so a figure from last night that answers at
    once while today's downloads still says how old it is.

    Eviction is oldest-inserted-first once `max_entries` is reached, and an
    entry past `ttl_s + stale_s` goes at the next landing whatever the count:
    it can no longer answer, and a persisted one is back from disk if a failed
    fetch needs it. A book's worth of cached frames is a few MB on a 1GiB
    instance, so the cap matters more than the hit rate.
    """
    grace = 3 * ttl_s if stale_s is None else stale_s
    keep = (KEEP_DEFAULT_S if persist else 0.0) if keep_s is None else keep_s

    def decorate(fn: F) -> F:
        store: dict[tuple, Entry] = {}
        flights: dict[tuple, Flight] = {}
        lock = threading.Lock()
        cleared_at = [0.0]
        name = getattr(fn, "__qualname__", "")

        def expired(entry: Entry) -> bool:
            return time.monotonic() - entry[0] >= ttl_s + grace

        register(f"{fn.__module__.rsplit('.', 1)[-1]}.{name}", store, lock, expired)

        @wraps(fn)
        def wrapper(*args, **kwargs):
            key = (args, tuple(sorted(kwargs.items())))
            # The stamp is taken before the call, so an entry's life is
            # counted from when its computation started, not when it landed.
            return coalesced(
                store,
                flights,
                lock,
                key,
                fresh=lambda entry: time.monotonic() - entry[0] < ttl_s,
                usable=lambda entry: time.monotonic() - entry[0] < ttl_s + grace,
                compute=lambda: (time.monotonic(), fn(*args, **kwargs), time.time()),
                max_entries=max_entries,
                load=(
                    lambda: read_entry(disk_path(persist, key), cleared_at[0], disk_max)
                )
                if persist
                else None,
                salvage=(lambda entry: time.time() - entry[2] < keep)
                if keep > 0
                else None,
                landed=(
                    lambda entry: write_entry(disk_path(persist, key), entry, disk_max)
                )
                if persist
                else None,
                expired=expired,
                marked=(lambda entry: time.monotonic() - entry[0] >= ttl_s + quiet_s)
                if quiet_s is not None
                else None,
                name=name,
            )

        def cache_clear(expire: bool = True) -> None:
            """Drop the entries. With `expire` (the default, and what a forced
            refresh means) the disk copies written so far stop answering
            reads — the next one fetches — but stay as the fallback for a
            fetch that is refused: a reader pressing "refresh" during a
            throttle must not turn the last good figures into nothing.
            `expire=False` is memory alone, which is what a restart loses."""
            store.clear()
            if expire and persist:
                cleared_at[0] = time.time()

        # `cache_clear` hangs off the wrapper the way functools' caches do it,
        # so a test (or a forced refresh) can drop the entries without reaching
        # into this module. Assigned through an untyped alias because a
        # signature-preserving decorator has nowhere to declare the extra
        # attribute, and `cast` is what hands the caller back its own type.
        clearable: Any = wrapper
        clearable.cache_clear = cache_clear
        return cast(F, wrapper)

    return decorate
