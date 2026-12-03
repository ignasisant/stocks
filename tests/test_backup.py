"""Bucket snapshots and their restore path (stocks.backup).

Everything runs against an in-memory stand-in for the S3 client — the point
is the key arithmetic (what gets copied where, what prune removes, what a
scoped restore touches), not boto3.
"""

from __future__ import annotations

import calendar
import io
import json

import pytest

from stocks import backup, storage


class NoSuchKey(Exception):
    pass


class FakeExceptions:
    NoSuchKey = NoSuchKey


class FakeClient:
    exceptions = FakeExceptions

    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def put_object(self, Bucket, Key, Body, Metadata=None):
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise NoSuchKey(Key)
        return {"Body": io.BytesIO(self.objects[Key])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def copy_object(self, Bucket, Key, CopySource):
        src = CopySource["Key"]
        if src not in self.objects:
            raise NoSuchKey(src)
        self.objects[Key] = self.objects[src]

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        client = self

        class Paginator:
            def paginate(self, Bucket, Prefix):
                keys = sorted(k for k in client.objects if k.startswith(Prefix))
                yield {"Contents": [{"Key": k} for k in keys]} if keys else {}

        return Paginator()


@pytest.fixture
def bucket(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(
        storage,
        "_cached",
        {
            "config": {
                "bucket": "b",
                "access_key_id": "k",
                "secret_access_key": "s",
                "endpoint_url": "",
                "region": "auto",
            },
            "client": client,
        },
    )
    client.objects = {
        "watchlist.yaml": b"root",
        "data/users/jane_x/portfolio.db": b"jane-db",
        "data/users/jane_x/prefs.json": b"jane-prefs",
        "data/users/bob_y/portfolio.db": b"bob-db",
    }
    return client


@pytest.fixture
def disabled(monkeypatch):
    monkeypatch.setattr(storage, "_cached", {"config": None})


def test_run_snapshots_every_live_key(bucket):
    stamp, count = backup.run()
    assert count == 4
    assert bucket.objects[f"backups/{stamp}/watchlist.yaml"] == b"root"
    assert (
        bucket.objects[f"backups/{stamp}/data/users/jane_x/portfolio.db"] == b"jane-db"
    )
    assert backup.snapshots() == [stamp]


def test_a_second_run_does_not_snapshot_the_snapshots(bucket):
    s1, c1 = backup.run()
    s2, c2 = backup.run()
    assert c1 == c2 == 4  # backups/ excluded from the live tree
    assert f"backups/{s2}/backups/{s1}/watchlist.yaml" not in bucket.objects


def test_prune_keeps_the_newest_and_drops_whole_snapshots(bucket):
    for i in range(3):
        bucket.objects[f"backups/2026-0{i + 1}-01T00-00-00Z/watchlist.yaml"] = b"old"
    removed = backup.prune(keep=2)
    assert removed == ["2026-01-01T00-00-00Z"]
    assert "backups/2026-01-01T00-00-00Z/watchlist.yaml" not in bucket.objects
    assert "backups/2026-03-01T00-00-00Z/watchlist.yaml" in bucket.objects


def test_prune_refuses_to_delete_everything(bucket):
    with pytest.raises(ValueError):
        backup.prune(keep=0)


def test_restore_copies_a_snapshot_back_over_the_live_keys(bucket):
    stamp, _ = backup.run()
    bucket.objects["data/users/jane_x/portfolio.db"] = b"corrupted"
    restored = backup.restore(stamp)
    assert restored == 4
    assert bucket.objects["data/users/jane_x/portfolio.db"] == b"jane-db"


def test_restore_can_be_scoped_to_one_account(bucket):
    stamp, _ = backup.run()
    bucket.objects["data/users/jane_x/portfolio.db"] = b"corrupted"
    bucket.objects["data/users/bob_y/portfolio.db"] = b"bob-new"
    restored = backup.restore(stamp, only="data/users/jane_x/")
    assert restored == 2  # jane's two files, nothing else
    assert bucket.objects["data/users/jane_x/portfolio.db"] == b"jane-db"
    assert bucket.objects["data/users/bob_y/portfolio.db"] == b"bob-new"


def test_restore_never_deletes_live_keys_the_snapshot_lacks(bucket):
    stamp, _ = backup.run()
    bucket.objects["data/users/new_z/prefs.json"] = b"newer-account"
    backup.restore(stamp)
    assert bucket.objects["data/users/new_z/prefs.json"] == b"newer-account"


def test_restore_of_an_unknown_stamp_refuses(bucket):
    with pytest.raises(ValueError, match="no snapshot"):
        backup.restore("2020-01-01T00-00-00Z")


def test_everything_refuses_without_storage(disabled):
    for call in (backup.run, backup.prune, lambda: backup.restore("x")):
        with pytest.raises(RuntimeError, match="not configured"):
            call()


# ------------------------------------------------------- marker, drill, watch


def _sqlite_bytes(tmp_path) -> bytes:
    import sqlite3

    path = tmp_path / f"ok{len(list(tmp_path.iterdir()))}.db"
    con = sqlite3.connect(path)
    con.execute("create table t (x)")
    con.execute("insert into t values (1)")
    con.commit()
    con.close()
    return path.read_bytes()


def _loadable(bucket, tmp_path) -> None:
    """The fixture's tree with real files where the drill opens them."""
    db = _sqlite_bytes(tmp_path)
    bucket.objects["data/users/jane_x/portfolio.db"] = db
    bucket.objects["data/users/bob_y/portfolio.db"] = db
    bucket.objects["data/users/jane_x/prefs.json"] = b'{"lang": "es"}'


def test_run_leaves_a_marker_that_is_not_a_snapshot(bucket):
    stamp, count = backup.run()
    marker = json.loads(bucket.objects[backup.MARKER])
    assert marker["stamp"] == stamp and marker["objects"] == count == 4
    assert backup.snapshots() == [stamp]  # latest.json is not a stamp
    s2, _ = backup.run()
    assert f"backups/{s2}/backups/latest.json" not in bucket.objects


def test_the_drill_loads_every_file_of_the_newest_snapshot(bucket, tmp_path):
    _loadable(bucket, tmp_path)
    stamp, _ = backup.run()
    out = backup.drill()
    assert out["stamp"] == stamp and out["objects"] == 4 and out["ok"]
    assert json.loads(bucket.objects[backup.DRILL])["ok"] is True


def test_a_corrupt_database_fails_the_drill_loudly(bucket, tmp_path):
    _loadable(bucket, tmp_path)
    good = _sqlite_bytes(tmp_path)
    broken = good[:100] + b"\0" * (len(good) - 100)
    bucket.objects["data/users/jane_x/portfolio.db"] = broken
    bucket.objects["data/users/jane_x/prefs.json"] = b"{not json"
    backup.run()
    with pytest.raises(RuntimeError, match="restore drill") as failed:
        backup.drill()
    # The workflow log is public: no key (it names an account) in the message.
    assert "jane_x" not in str(failed.value) and "2 of 4" in str(failed.value)
    record = json.loads(bucket.objects[backup.DRILL])
    assert record["ok"] is False
    assert set(record["bad"]) == {"data/users/jane_x/portfolio.db",
                                  "data/users/jane_x/prefs.json"}


def test_an_empty_snapshot_is_not_a_passing_drill(bucket):
    bucket.objects["backups/2026-01-01T00-00-00Z/x"] = b""
    bucket.objects.pop("backups/2026-01-01T00-00-00Z/x")
    with pytest.raises(ValueError, match="no snapshot"):
        backup.drill()


@pytest.fixture
def logged(monkeypatch):
    errors = []
    monkeypatch.setattr(backup.obs, "error",
                        lambda name, exc=None, **f: errors.append((name, f)))
    backup.last_watch.clear()
    yield errors
    backup.last_watch.clear()


def test_a_fresh_snapshot_and_drill_are_quiet(bucket, logged, tmp_path):
    _loadable(bucket, tmp_path)
    backup.run()
    backup.drill()
    seen = backup.watch()
    assert logged == []
    assert seen["drill_ok"] is True and seen["snapshot_at"] is not None


def test_a_late_snapshot_pages(bucket, logged):
    now = 1_800_000_000.0
    bucket.objects[backup.MARKER] = json.dumps(
        {"stamp": "s", "at": now - backup.SNAPSHOT_STALE_S - 60}).encode()
    bucket.objects[backup.DRILL] = json.dumps(
        {"stamp": "s", "at": now - 86400, "ok": True}).encode()
    backup.watch(now)
    assert logged == [
        ("backup.stale", {"late": "snapshot", "snapshot": "s", "drill": "s"})
    ]


def test_a_missing_or_failed_drill_pages(bucket, logged):
    now = 1_800_000_000.0
    bucket.objects[backup.MARKER] = json.dumps({"stamp": "s", "at": now - 60}).encode()
    backup.watch(now)
    assert logged[-1][1]["late"] == "drill"
    bucket.objects[backup.DRILL] = json.dumps(
        {"stamp": "s", "at": now - 60, "ok": False}).encode()
    backup.watch(now)
    assert logged[-1][1]["late"] == "drill_failed"


def test_without_a_marker_the_newest_stamp_dates_the_snapshot(bucket, logged):
    # The first night after the marker shipped: snapshots exist, no marker.
    bucket.objects["backups/2026-12-01T04-17-02Z/watchlist.yaml"] = b"root"
    at = calendar.timegm((2026, 12, 1, 4, 17, 2, 0, 0, 0))
    seen = backup.watch(now=at + 3600)
    assert seen["snapshot"] == "2026-12-01T04-17-02Z"
    assert seen["snapshot_at"] == at
    assert "snapshot" not in logged[-1][1]["late"]


def test_the_watch_reads_the_bucket_once_a_day(bucket, logged, monkeypatch):
    reads = []
    real = backup.storage.read_key
    monkeypatch.setattr(backup.storage, "read_key", lambda k: reads.append(k) or real(k))
    day = 1_800_000_000.0
    backup.watch_daily(day)
    backup.watch_daily(day + 900)
    assert len(reads) == 2  # marker + drill, once
    backup.watch_daily(day + 86400)
    assert len(reads) == 4


def test_an_unreachable_bucket_never_breaks_the_watch(bucket, logged, monkeypatch):
    def boom(key):
        raise OSError("down")

    monkeypatch.setattr(backup.storage, "read_key", boom)
    assert backup.watch() == {}
    assert logged == []


# SEC-11: the snapshots share the bucket and the token with the live data, so
# a bucket lock (infra/main.tf) keeps them. These pin the lock to this module.
def test_the_bucket_lock_covers_every_snapshot_and_no_marker():
    import re
    from pathlib import Path

    tf = (Path(__file__).parents[1] / "infra" / "main.tf").read_text()
    block = tf[tf.index('resource "cloudflare_r2_bucket_lock" "snapshots"'):]
    block = block[:block.index("\n}\n")]
    prefix = re.search(r'prefix\s*=\s*"([^"]*)"', block).group(1)
    age = int(re.search(r"max_age_seconds\s*=\s*(\d+)", block).group(1))
    assert age == backup.LOCKED_DAYS * 86400
    stamp = backup._stamp()
    assert f"{backup.PREFIX}{stamp}/data/users/x/portfolio.db".startswith(prefix)
    assert not backup.MARKER.startswith(prefix)
    assert not backup.DRILL.startswith(prefix)


def test_prune_never_reaches_a_locked_snapshot():
    # Daily snapshots: the oldest one prune deletes is KEEP_DEFAULT days old,
    # with a week's margin for runs by hand.
    assert backup.KEEP_DEFAULT - 7 >= backup.LOCKED_DAYS
