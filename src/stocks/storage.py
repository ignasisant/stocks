"""Optional S3-compatible persistence for user data (Cloudflare R2, S3, MinIO).

Deploy targets with ephemeral filesystems (containers, Cloud Run) lose
data/users/ and the imported ledgers on every restart or redeploy. When a
bucket is configured, every user-data write is mirrored to it (persist) and
each account's files are pulled back on first access after a boot
(restore_once). Unconfigured, every function is a no-op, so local dev, tests
and the CLI keep working on the plain filesystem.

Configuration — [storage] in secrets.toml, or the equivalent
STOCKS_STORAGE_* environment variables (env wins):

    [storage]
    endpoint_url      = "https://<account-id>.r2.cloudflarestorage.com"
    bucket            = "aguait-user-data"
    access_key_id     = "..."
    secret_access_key = "..."
    # region = "auto"        # default; use e.g. "eu-west-1" for AWS S3

Object keys are the file paths relative to the repo root (e.g.
"data/users/jane_example_com/portfolio.db", or "watchlist.yaml" for the
owner account), so one bucket mirrors both the per-user dirs and the
owner's repo-root book.

A restored file keeps the mtime it had when it was persisted (object
metadata, else the object's LastModified): caches key on a file's mtime, and
a restore that stamped "now" made every boot look like a fresh write — the
persisted memos keyed on it never hit again.

Consistency model: single app container. On the first touch of an account
per process the bucket copy wins (the local checkout only has git-seeded or
no files); from then on the local file is authoritative and every write
pushes, so the bucket is always current for the next boot.

Two things reach in from outside that container, an operator's repair and the
scheduled jobs, and each has its answer:

* `ask_refresh(root)` leaves a mark the running app looks for (`REFRESH_S`), and
  the account's next visit after it pulls the bucket's files again.
* The files in `_GUARDED` are pushed only over the version this process last
  saw. When the bucket's is another one, it is kept, brought down, and the
  write fails with `Conflict`: the reader repeats it on the current book.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from stocks import atomic, obs, secrets_env
from stocks.config import PROJECT_ROOT

_ENV_PREFIX = "STOCKS_STORAGE_"
# Object metadata key carrying the file's mtime at persist time.
_MTIME = "mtime"
_lock = threading.Lock()
_restored: set[str] = set()
# One lock per restore group, held for the whole download. A group is marked
# restored only once its files are on disk, so a second request for the same
# account waits for the first one's restore instead of running against an
# empty directory — where it read prefs as {} and could write that back over
# the bucket copy, provider keys and all.
_group_locks: dict[str, threading.Lock] = {}
_cached: dict[str, object] = {}
# Connections the one client keeps open to the bucket (see `_client`).
MAX_POOL = 32
# How long the bucket gets to answer before the call fails. botocore's own
# defaults (60 s to connect, 5 attempts) turned an unreachable R2 — a VPN, a
# blocked network — into minutes at every boot and every shutdown flush.
CONNECT_TIMEOUT_S = 3
READ_TIMEOUT_S = 20
MAX_ATTEMPTS = 2
# The reader's own record, where writing over someone else's change loses money
# facts. The rest (prefs, push log, alert edges…) is written by the app and the
# jobs alike and stays last-writer-wins: refusing those would fail requests
# that lose nothing worth a failure.
_GUARDED = frozenset({"portfolio.db", "watchlist.yaml"})
# The bucket's version of each guarded key as this process last read or wrote
# it: its ETag, "" when the bucket had none. A key not here was never read.
_seen: dict[str, str] = {}
# When each group came down, against the marks `ask_refresh` leaves, and the
# last mark each has answered.
_restored_at: dict[str, float] = {}
_answered: dict[str, float] = {}
REFRESH_PREFIX = "refresh/"
# How often the marks are looked at: one listing, and only on a visit. It is
# also how long a repair can take to show.
REFRESH_S = 60.0
# A mark this much older than the restore still counts: two clocks.
_SKEW_S = 5.0
_marks: dict[str, float] = {}
_marks_at = 0.0
_marks_lock = threading.Lock()
# Per-process bucket listings of flat file pools (restore_stem).
_listings: dict[str, frozenset[str]] = {}


class Conflict(RuntimeError):
    """The bucket's copy of a guarded file changed since this process read it.

    Raised by `persist` once the bucket's version is back on disk: what was
    being written is not saved, and doing it again starts from the current one.
    """


def _secrets_section() -> dict:
    """[storage] from secrets.toml, {} when unavailable."""
    return secrets_env.section("storage")


def _config() -> dict | None:
    """Resolved storage settings, or None when persistence is off."""
    if "config" not in _cached:
        section = {
            k: str(os.environ.get(_ENV_PREFIX + k.upper()) or v).strip()
            for k, v in (
                {
                    "endpoint_url": "",
                    "bucket": "",
                    "access_key_id": "",
                    "secret_access_key": "",
                    "region": "auto",
                }
                | _secrets_section()
            ).items()
        }
        needed = ("bucket", "access_key_id", "secret_access_key")
        _cached["config"] = section if all(section.get(k) for k in needed) else None
    return _cached["config"]  # ty: ignore[invalid-explicit-return]


def _group_lock(tag: str) -> threading.Lock:
    with _lock:
        return _group_locks.setdefault(tag, threading.Lock())


def enabled() -> bool:
    return _config() is not None


def bucket() -> str:
    """The bucket this process mirrors to, "" when persistence is off."""
    return (_config() or {}).get("bucket", "")


def _client():
    """One boto3 S3 client per process."""
    if "client" not in _cached:
        try:
            import boto3
        except ImportError as e:  # configured but dependency missing: fail loud
            raise RuntimeError(
                "[storage] is configured but boto3 is not installed — "
                "run `uv sync` (boto3 is a main dependency)."
            ) from e
        from botocore.config import Config

        cfg = _config() or {}
        _cached["client"] = boto3.client(
            "s3",
            endpoint_url=cfg.get("endpoint_url") or None,
            region_name=cfg.get("region") or "auto",
            aws_access_key_id=cfg["access_key_id"],
            aws_secret_access_key=cfg["secret_access_key"],
            # Shared by every thread of the process: a logo or price restore
            # fans out wider than botocore's default 10, and each connection
            # past it was opened, used once and thrown away (with a warning).
            config=Config(
                max_pool_connections=MAX_POOL,
                connect_timeout=CONNECT_TIMEOUT_S,
                read_timeout=READ_TIMEOUT_S,
                retries={"max_attempts": MAX_ATTEMPTS, "mode": "standard"},
            ),
        )
    return _cached["client"]


def _key(path: Path) -> str | None:
    """Bucket key for a local file: its path relative to the repo root.

    None (skip) for paths outside the repo — nothing personal lives there.
    """
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return None


def persist(path: Path) -> None:
    """Mirror one local write to the bucket (delete when the file is gone).

    Call after the local write has fully committed (file closed / connection
    committed). No-op when storage is unconfigured. Errors propagate: a
    silent persist failure would look saved and still vanish on restart.
    A guarded file changed from outside raises `Conflict`.
    """
    if not enabled():
        return
    key = _key(path)
    if key is None:
        return
    cfg = _config() or {}
    if path.name in _GUARDED:
        # Pushes of one file queue, so each is held to the version the one
        # before it left, not to its own neighbour's.
        with _group_lock(f"push:{key}"):
            _mirror(path, key, cfg, guarded=True)
    else:
        _mirror(path, key, cfg)


def _mirror(path: Path, key: str, cfg: dict, *, guarded: bool = False) -> None:
    # A queued mirror can lose its file to the memo trimmer while it reads it
    # (bytes read, then the stat finds nothing): a file gone mid-mirror is a
    # delete, not a bucket failure.
    try:
        try:
            body, mtime = path.read_bytes(), path.stat().st_mtime
        except FileNotFoundError:
            body = mtime = None
        if body is not None:
            put = {"Bucket": cfg["bucket"], "Key": key, "Body": body,
                   "Metadata": {_MTIME: repr(mtime)}}
            seen = _seen.get(key) if guarded else None
            if seen is not None:
                put |= {"IfMatch": seen} if seen else {"IfNoneMatch": "*"}
            try:
                done = _client().put_object(**put)
            except Exception as exc:
                if seen is None or not _refused(exc):
                    raise
                _yield(path, key, body)
            else:
                if guarded:
                    _saw(key, done)
        else:
            _client().delete_object(Bucket=cfg["bucket"], Key=key)
            if guarded:
                _seen[key] = ""
    except Conflict:
        raise
    except Exception as exc:
        _failed(key, exc)
        raise
    _saves["ok_at"] = time.time()


def _saw(key: str, answer: dict | None) -> None:
    """Remember the version `answer` names; one without an ETag is unknown."""
    etag = (answer or {}).get("ETag")
    if etag:
        _seen[key] = etag
    else:
        _seen.pop(key, None)


def _refused(exc: Exception) -> bool:
    """Whether the bucket turned a conditional write down: not the version it
    has (412), or another write to the key under way (409)."""
    answer = getattr(exc, "response", None) or {}
    return (answer.get("ResponseMetadata") or {}).get("HTTPStatusCode") in (409, 412)


def _yield(path: Path, key: str, body: bytes) -> None:
    """The bucket holds another version than the one `body` was made from:
    bring it down and raise `Conflict`.

    Unless it is `body` itself: a push whose answer was lost is sent again by
    the client, and the second try meets the first.
    """
    _seen.pop(key, None)
    found = restore(path)
    if found and path.read_bytes() == body:
        return
    parts = key.split("/")
    obs.warn("storage.conflict", file=path.name, found=found,
             **({"account": parts[2]} if parts[:2] == ["data", "users"] else {}))
    raise Conflict(f"{path.name} changed in the bucket")


# Last mirror outcomes in this process, for /status (wall-clock seconds).
_saves: dict[str, object] = {}


def _failed(key: str, exc: Exception) -> None:
    """Record one failed mirror; the first of its kind per window is an ERROR.

    Many callers keep the local copy and only warn (userstore, the MCP store,
    the FX cache…), each under its own event name: expired credentials then
    looked like scattered warnings while every write vanished on the next
    restart. One ERROR per error type per window (obs.first_sighting, 6 h)
    pages through the ERROR-logs alert without one line per write.
    """
    _saves["failed_at"] = time.time()
    _saves["error_type"] = type(exc).__name__
    if obs.first_sighting("storage.bucket_failing", type(exc).__name__):
        obs.error("storage.bucket_failing", exc, file=key.rsplit("/", 1)[-1])


def saves() -> dict:
    """When this process last mirrored a write, and last failed to.

    `ok_at` / `failed_at` are epoch seconds or None; `error_type` names the
    last failure. Empty-handed until the first write after a boot.
    """
    return {
        "ok_at": _saves.get("ok_at"),
        "failed_at": _saves.get("failed_at"),
        "error_type": _saves.get("error_type"),
    }


def restore(path: Path) -> bool:
    """Pull one file from the bucket, overwriting local. True when it existed."""
    if not enabled():
        return False
    key = _key(path)
    if key is None:
        return False
    cfg = _config() or {}
    client = _client()
    try:
        obj = client.get_object(Bucket=cfg["bucket"], Key=key)
    except client.exceptions.NoSuchKey:
        if path.name in _GUARDED:
            _seen[key] = ""
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    body = obj["Body"].read()
    atomic.write_bytes(path, body)
    _stamp(path, obj)
    if path.name in _GUARDED:
        _saw(key, obj)
    _log_restore(key, body)
    return True


def _log_restore(key: str, body: bytes) -> None:
    """Log which version of a file this process just pulled, and for whom.

    A user's files sit under data/users/<slug>/: the slug spells the email
    out, so it goes in the `account` field (pseudonymised by the formatter)
    and the file is named without it. The sha is the bytes' own, so two
    restores of the same book read as the same version.
    """
    parts = key.split("/")
    fields: dict[str, Any] = {}
    if len(parts) > 3 and parts[:2] == ["data", "users"]:
        fields["account"] = parts[2]
        parts = parts[3:]
    fields["file"] = "/".join(parts)
    fields["bytes"] = len(body)
    fields["sha"] = hashlib.sha256(body).hexdigest()[:12]
    obs.event("storage.restore", **fields)


def _stamp(path: Path, obj: dict) -> None:
    """Give a restored file the mtime it was persisted with.

    Falls back to the object's LastModified for objects written before the
    metadata existed — not the original mtime, but stable from one boot to
    the next, which is what a cache key needs. Neither: left as written.
    """
    when = None
    try:
        when = float((obj.get("Metadata") or {})[_MTIME])
    except (KeyError, TypeError, ValueError):
        modified = obj.get("LastModified")
        if modified is not None:
            when = modified.timestamp()
    if when is not None:
        os.utime(path, (when, when))


def _listing(directory: Path, prefix: str) -> frozenset[str]:
    """Names of the bucket objects directly under `directory`, listed once per
    process (one LIST page per thousand names, no bodies). Nested keys are
    skipped. A failure raises before anything is kept, so the next touch
    lists again."""
    tag = f"list:{directory.resolve()}"
    with _group_lock(tag):
        names = _listings.get(tag)
        if names is None:
            cfg = _config() or {}
            pages = _client().get_paginator("list_objects_v2").paginate(
                Bucket=cfg["bucket"], Prefix=prefix + "/"
            )
            names = frozenset(
                name
                for page in pages
                for obj in page.get("Contents", [])
                if (name := obj["Key"].removeprefix(prefix + "/"))
                and "/" not in name
                and name not in (".", "..")
            )
            _listings[tag] = names
    return names


def restore_stem(directory: Path, stem: str) -> str | None:
    """Pull the bucket's `stem.<ext>` back into `directory`; its name, or None.

    For flat pools of generated files whose extension isn't known up front
    (mirrored logos: it depends on what the host served); fixed-name user data
    uses restore_once. Only the one file asked for is downloaded: pulling the
    whole pool on first touch held every caller behind a thousand sequential
    GETs after each boot. A local file wins — a running process has fresher
    mirrors than the bucket.
    """
    if not enabled():
        return None
    prefix = _key(directory)
    if prefix is None:
        return None
    # Exact stem: "BRK.png" is not BRK.B's logo, nor "BRK.B.png" BRK's.
    name = next(
        (n for n in sorted(_listing(directory, prefix)) if n.rpartition(".")[0] == stem),
        None,
    )
    if name is None:
        return None
    dest = directory / name
    with _group_lock(f"file:{dest.resolve()}"):
        if not dest.exists():
            cfg = _config() or {}
            body = _client().get_object(Bucket=cfg["bucket"], Key=f"{prefix}/{name}")
            directory.mkdir(parents=True, exist_ok=True)
            atomic.write_bytes(dest, body["Body"].read())
            _stamp(dest, body)
    return name


def published(path: Path) -> str:
    """Prove the bucket holds exactly the local `path`; its key when it does.

    For jobs whose whole product is one shared file (the nightly scans): their
    write mirrors to the bucket inside `obs.swallow`, and a job with storage
    unconfigured skips the mirror without a word — either way the run ends
    green while every reader keeps last month's file. Raises RuntimeError
    when storage is off, the key is missing, or the bytes differ.
    """
    if not enabled():
        raise RuntimeError(
            "storage is not configured (STOCKS_STORAGE_* or [storage]): "
            f"{path.name} was written locally only and no reader will see it"
        )
    key = _key(path)
    if key is None:
        raise RuntimeError(f"{path} is outside the project root: no bucket key")
    remote = read_key(key)
    if remote is None:
        raise RuntimeError(f"bucket {bucket()} has no {key}")
    if remote != path.read_bytes():
        raise RuntimeError(f"bucket {bucket()} holds a different {key}")
    return key


def read(path: Path) -> bytes | None:
    """The bucket's copy of a local file, leaving the local one alone; None
    when missing, outside the repo, or storage is off. For files the caller
    merges rather than replaces (a cache shipped in the image that the
    running host also adds to)."""
    key = _key(path)
    return read_key(key) if key is not None else None


def read_key(key: str) -> bytes | None:
    """One object's bytes by bucket key, or None (missing / storage off).

    For bucket-only data with no local mirror (feedback and diagnostics records);
    file-backed data goes through restore().
    """
    if not enabled():
        return None
    cfg = _config() or {}
    client = _client()
    try:
        return client.get_object(Bucket=cfg["bucket"], Key=key)["Body"].read()
    except client.exceptions.NoSuchKey:
        return None


def write_key(key: str, body: bytes) -> None:
    """Write one object by bucket key, with no local file behind it.

    For data that must never sit on the instance disk (the encrypted failed
    statements). No-op when storage is unconfigured; errors propagate.
    """
    if not enabled():
        return
    cfg = _config() or {}
    _client().put_object(Bucket=cfg["bucket"], Key=key, Body=body)


def delete_key(key: str) -> None:
    """Delete one object by bucket key. No-op when storage is unconfigured."""
    if not enabled():
        return
    cfg = _config() or {}
    _client().delete_object(Bucket=cfg["bucket"], Key=key)


def copy_key(src: str, dst: str) -> None:
    """Server-side copy of one object (no download). No-op when storage is off.

    Used by stocks.backup to snapshot and restore whole key trees without
    pulling user data through the machine running the job.
    """
    if not enabled():
        return
    cfg = _config() or {}
    _client().copy_object(
        Bucket=cfg["bucket"], Key=dst,
        CopySource={"Bucket": cfg["bucket"], "Key": src},
    )


def list_keys(prefix: str = "") -> list[str]:
    """All bucket keys under `prefix` ([] when storage is unconfigured).

    Used by headless jobs to enumerate accounts (data/users/<slug>/...)
    without a local checkout of the user data.
    """
    if not enabled():
        return []
    cfg = _config() or {}
    keys: list[str] = []
    pages = _client().get_paginator("list_objects_v2").paginate(
        Bucket=cfg["bucket"], Prefix=prefix
    )
    for page in pages:
        keys.extend(obj["Key"] for obj in page.get("Contents", []))
    return keys


# GETs in flight at once when a group comes down. An account's first touch
# pulls ten-odd small files and each is one round trip to the bucket, so a
# serial loop paid every latency in turn on the request that was waiting.
RESTORE_WORKERS = 8


def restore_once(group: Path, files: tuple[Path, ...]) -> None:
    """Restore a group of files the first time `group` is touched this process.

    After that the local copies are authoritative (every write persists), so
    later requests skip the bucket round-trips. A request arriving while the
    restore runs waits for it: the group counts as restored only once every
    file is down. A failure leaves it unmarked, so the next touch retries
    instead of caching a half-restore. The files come down RESTORE_WORKERS
    at a time.

    Again, too, when an operator asked for it since (`ask_refresh`).
    """
    if not enabled():
        return
    tag = str(group.resolve())
    if tag in _restored and _outdated(group, tag):
        with _lock:
            _restored.discard(tag)
    if tag in _restored:
        return
    with _group_lock(tag):
        if tag in _restored:
            return
        # Before the first byte: a mark left while the files come down asks
        # for another round rather than being taken as already seen.
        started = time.time()
        if len(files) > 1:
            # The map re-raises the first failure, so a half-restore is
            # never marked as done.
            pool = ThreadPoolExecutor(
                max_workers=min(RESTORE_WORKERS, len(files)),
                thread_name_prefix="restore",
            )
            try:
                list(pool.map(restore, files))
            finally:
                # On a failure the files still queued are dropped, not run
                # one timeout each: an unreachable bucket costs one round of
                # timeouts, not one per file.
                pool.shutdown(wait=True, cancel_futures=True)
        else:
            for f in files:
                restore(f)
        with _lock:
            _restored.add(tag)
            _restored_at[tag] = started


def _mark(group: Path) -> str:
    """The mark's key for an account's folder. The owner's book is the repo
    root itself, whose name is the checkout's and not the account's."""
    root = group.resolve()
    name = "owner" if root == PROJECT_ROOT.resolve() else root.name
    return f"{REFRESH_PREFIX}{name}"


def ask_refresh(group: Path) -> None:
    """Have the running app pull this account's files again, within `REFRESH_S`.

    For after a change made straight to the bucket. The file's own version
    says nothing here: the app only learns of the change by asking, and it
    does not ask for what it already holds.
    """
    write_key(_mark(group), str(time.time()).encode())


def _outdated(group: Path, tag: str) -> bool:
    """Whether a refresh was asked for since `group` came down.

    One caller at a time looks at the bucket; the others go by the last look.
    A bucket that does not answer leaves things as they are until the next.
    """
    global _marks, _marks_at
    if time.monotonic() - _marks_at >= REFRESH_S and _marks_lock.acquire(
            blocking=False):
        try:
            _marks_at = time.monotonic()
            _marks = _asked()
        except Exception as exc:  # noqa: BLE001 — a repair waits, a visit does not
            obs.warn("storage.refresh_unread", error_type=type(exc).__name__)
        finally:
            _marks_lock.release()
    asked = _marks.get(_mark(group))
    if asked is None or asked == _answered.get(tag):
        return False
    _answered[tag] = asked
    return asked + _SKEW_S > _restored_at.get(tag, 0.0)


def _asked() -> dict[str, float]:
    """Every mark's key and when it was left, by the bucket's clock."""
    pages = _client().get_paginator("list_objects_v2").paginate(
        Bucket=bucket(), Prefix=REFRESH_PREFIX)
    return {obj["Key"]: obj["LastModified"].timestamp()
            for page in pages for obj in page.get("Contents", [])}
