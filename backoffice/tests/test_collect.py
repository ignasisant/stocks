"""The collector: what it counts, what it says when logs fail, what it never writes."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from backoffice import collect
from stocks import storage
from stocks.accounts import paths_in
from stocks.logs_query import LogsError

TODAY = date(2026, 12, 3)
NOW = time.time()


def row(uid: str, **over) -> dict:
    return {**collect._blank(uid), **over}


def line(ts: str, user: str, event: str = "client.vital", **extra) -> dict:
    return {"ts": ts, "user": user, "event": event, **extra}


def fold(rows, lines=(), items=(), owner_slug=None, days=30, source="local"):
    return collect.fold(
        rows, owner_slug, lines, items, today=TODAY, days=days, source=source
    )


def by_id(data: dict) -> dict[str, dict]:
    return {u["id"]: u for u in data["users"]}


# ----------------------------------------------------------------- fold


def test_active_days_count_distinct_days_in_each_window():
    lines = [
        line("2026-12-03T09:00:00Z", "ana"),
        line("2026-12-03T18:00:00Z", "ana"),  # same day: one active day
        line("2026-11-30T10:00:00Z", "ana"),
        line("2026-11-10T10:00:00Z", "ana"),  # in 30 d, not in 7 d
        line("2026-10-01T10:00:00Z", "ana"),  # before the window: ignored
    ]
    ana = by_id(fold([row("ana", email="ana@x.com")], lines))["ana"]
    assert ana["active_days_30"] == 3
    assert ana["active_days_7"] == 2
    assert ana["active_days"] == ["2026-11-10", "2026-11-30", "2026-12-03"]
    assert ana["label"] == "ana@x.com"
    assert ana["last_active"].startswith("2026-12-03T18:00")


def test_tokens_and_cost_keep_unpriced_answers_apart():
    lines = [
        line("2026-12-02T10:00:00Z", "ana", "chat.answered"),
        line("2026-12-02T10:00:01Z", "ana", "chat.cost", tokens=1000, usd=0.002),
        line("2026-12-03T10:00:00Z", "ana", "chat.answered"),
        line("2026-12-03T10:00:01Z", "ana", "chat.cost", tokens=500, usd=None),
        line("2026-12-03T10:00:02Z", "ana", "chat.cost", tokens=None),
    ]
    data = fold([row("ana")], lines)
    ana = by_id(data)["ana"]
    assert (ana["chats"], ana["tokens"], ana["usd"], ana["unpriced"]) == (
        2,
        1500,
        0.002,
        2,
    )
    assert ana["ai_by_day"] == [
        {"day": "2026-12-02", "chats": 1, "tokens": 1000},
        {"day": "2026-12-03", "chats": 1, "tokens": 500},
    ]
    t = data["totals"]
    assert (t["chats"], t["tokens"], t["usd"], t["unpriced"]) == (2, 1500, 0.002, 2)
    assert data["daily"][-1]["chats"] == 1 and data["daily"][-1]["tokens"] == 500


def test_imports_and_book_feed_the_portfolio_figures():
    lines = [
        line(
            "2026-12-01T10:00:00Z", "ana", "import.committed", broker="degiro", first=True
        )
    ]
    rows = [
        row("ana", book={"transactions": 12, "positions": 4, "tickers": ["A"]}),
        row("bob"),
    ]
    data = fold(rows, lines)
    ana = by_id(data)["ana"]
    assert ana["imports"] == [
        {"ts": "2026-12-01T10:00:00Z", "broker": "degiro", "first": True}
    ]
    assert data["totals"]["imported"] == 1
    assert data["daily"][-3]["imports"] == 1


def test_a_failed_import_shows_until_a_file_is_read_cleanly():
    bad = line(
        "2026-12-01T10:00:00Z",
        "ana",
        "import.parse",
        ok=False,
        platform="llm",
        imported=1467,
        flagged=186,
        rejected=0,
        skipped=89,
    )
    done = line("2026-12-01T10:05:00Z", "ana", "import.committed", broker="trading212")
    clean = line("2026-12-02T10:00:00Z", "ana", "import.parse", ok=True)
    assert by_id(fold([row("ana")], [bad, done]))["ana"]["import_error"] == {
        "ts": "2026-12-01T10:00:00Z",
        "broker": "llm",
        "imported": 1467,
        "flagged": 186,
        "rejected": 0,
        "skipped": 89,
    }
    assert by_id(fold([row("ana")], [bad, done, clean]))["ana"]["import_error"] is None
    assert by_id(fold([row("bob")]))["bob"]["import_error"] is None


@pytest.mark.parametrize(
    ("event", "extra", "failed"),
    [
        ("import.crashed", {}, True),
        ("import.refused", {"why": "unreadable"}, True),
        ("import.refused", {"why": "all_duplicates"}, False),
        ("import.refused", {"why": "no_broker"}, False),
    ],
)
def test_only_a_refusal_of_the_file_itself_is_an_import_error(event, extra, failed):
    got = by_id(fold([row("ana")], [line("2026-12-01T10:00:00Z", "ana", event, **extra)]))
    assert bool(got["ana"]["import_error"]) is failed


def test_owner_logs_land_on_the_owner_row():
    rows = [row(collect.OWNER, email="me@x.com")]
    lines = [line("2026-12-03T08:00:00Z", "me_x_com_abc", "chat.answered")]
    items = [{"user": "me_x_com_abc", "kind": "rating", "vote": "up"}]
    users = by_id(fold(rows, lines, items, owner_slug="me_x_com_abc"))
    assert set(users) == {collect.OWNER}
    assert users[collect.OWNER]["chats"] == 1
    assert users[collect.OWNER]["thumbs_up"] == 1


def test_account_without_logs_is_listed_with_zeros_not_dropped():
    users = by_id(fold([row("quiet", email="q@x.com")]))
    q = users["quiet"]
    assert (q["active_days_30"], q["chats"], q["last_active"], q["gone"]) == (
        0,
        0,
        "",
        False,
    )


def test_an_account_only_in_the_logs_is_deleted_when_the_folders_are_the_buckets():
    lines = [line("2026-12-03T08:00:00Z", "deleted_one")]
    data = fold([row("ana")], lines, source="bucket")
    gone = by_id(data)["deleted_one"]
    assert (gone["gone"], gone["deleted"]) == (True, True)
    assert (data["totals"]["accounts"], data["totals"]["deleted"]) == (1, 1)
    assert data["totals"]["dau"] == 1  # it was active: the logs say so


def test_an_account_only_in_the_logs_still_counts_when_the_folders_are_an_old_copy():
    data = fold([row("ana")], [line("2026-12-03T08:00:00Z", "missing_one")])
    t = data["totals"]
    assert (t["accounts"], t["with_files"], t["deleted"]) == (2, 1, 0)
    missing = by_id(data)["missing_one"]
    assert (missing["gone"], missing["deleted"]) == (True, False)


def test_jobs_writing_for_an_account_are_not_its_use():
    # The Friday e-mail and the nightly quotes name the account; nobody came.
    lines = [
        line("2026-11-27T22:00:31Z", "quiet", "email.sent", kind="weekly"),
        line("2026-12-02T01:10:00Z", "quiet", "yahoo.quotes"),
        line("2026-12-02T01:10:00Z", "busy", "yahoo.quotes"),
        line("2026-12-03T09:00:00Z", "busy", "app.launch"),
        line("2026-12-01T09:00:00Z", "busy", "today.gather", device="iPhone · Safari"),
    ]
    data = fold([row("quiet"), row("busy")], lines)
    users = by_id(data)
    assert (users["quiet"]["active_days_30"], users["quiet"]["last_active"]) == (0, "")
    assert users["busy"]["active_days"] == ["2026-12-01", "2026-12-03"]
    assert data["totals"]["mau"] == 1


def test_devices_seen_counts_as_last_use():
    seen = time.mktime((2026, 12, 3, 11, 0, 0, 0, 0, 0))
    r = row(
        "ana", devices=[{"device": "Safari", "sessions": 1, "created": 0, "seen": seen}]
    )
    assert by_id(fold([r], [line("2026-11-20T08:00:00Z", "ana")]))["ana"][
        "last_active"
    ].startswith("2026-12-03")


def test_signups_count_only_known_dates_in_the_window():
    rows = [
        row("new", first_seen="2026-12-01T10:00:00+00:00"),
        row("old", first_seen="2026-12-01T10:00:00+00:00", estimated=True),
        row("older", first_seen="2026-09-01T10:00:00+00:00"),
    ]
    data = fold(rows)
    assert data["daily"][-3]["signups"] == 1
    assert data["totals"]["new_7d"] == 1  # an estimated date is not a signup
    assert data["totals"]["new_30d"] == 1


def test_signups_come_from_the_log_when_the_local_copy_lacks_the_account():
    rows = [row("ana", first_seen="2026-11-20T10:00:00+00:00")]
    lines = [
        line("2026-11-28T19:03:41Z", "newcomer", "auth.signup"),
        line("2026-11-28T19:05:00Z", "newcomer", "chat.answered"),
        line("2026-11-20T10:00:01Z", "ana", "auth.signup"),  # same signup, once
    ]
    data = fold(rows, lines)
    signups = {d["day"]: d["signups"] for d in data["daily"] if d["signups"]}
    assert signups == {"2026-11-20": 1, "2026-11-28": 1}
    assert data["totals"]["new_30d"] == 2
    newcomer = by_id(data)["newcomer"]
    assert (newcomer["first_seen"], newcomer["gone"]) == ("2026-11-28T19:03:41Z", True)


def test_use_before_the_folders_date_makes_the_signup_estimated():
    # The local folder was made again on 11-27; the account was in use on 11-04.
    rows = [row("ana", first_seen="2026-11-27T10:00:00+00:00")]
    data = fold(rows, [line("2026-11-04T09:00:00Z", "ana")])
    ana = by_id(data)["ana"]
    assert (ana["first_seen"], ana["estimated"]) == ("2026-11-04T09:00:00Z", True)
    assert data["totals"]["new_30d"] == 0
    assert not any(d["signups"] for d in data["daily"])


def test_daily_series_cover_the_window_oldest_first():
    data = fold([], days=30)
    assert len(data["daily"]) == 30
    assert data["daily"][0]["day"] == "2026-11-04"
    assert data["daily"][-1]["day"] == "2026-12-03"


def test_a_page_fanning_out_into_calls_is_one_visit():
    lines = [
        line("2026-12-03T08:00:00Z", "ana", page="/ticker?ticker=AAPL"),
        line("2026-12-03T08:00:02Z", "ana", page="ticker"),
        line("2026-12-03T08:20:00Z", "ana", page="/ticker/"),
        line("2026-12-03T08:20:01Z", "ana", page="/"),
    ]
    assert by_id(fold([row("ana")], lines))["ana"]["pages"] == {"/ticker": 2, "/home": 1}


@pytest.mark.parametrize(
    ("page", "want"),
    [
        ("/ticker?ticker=X", "/ticker"),
        ("ticker", "/ticker"),
        ("/ticker/", "/ticker"),
        ("/#top", "/home"),
        ("/", "/home"),
        ("/home", "/home"),
        ("/import_transactions", "/import"),
        ("", ""),
        (None, ""),
    ],
)
def test_section(page, want):
    assert collect.section(page) == want


def test_feedback_notes_and_votes_per_account_guests_left_out():
    items = [
        {"user": "ana", "kind": "rating", "vote": "down"},
        {
            "user": "ana",
            "kind": "bug",
            "text": "x" * 900,
            "ts": "2026-12-02",
            "stars": None,
            "id": "2026-12-02T10-00-00Z-abc123",
            "status": "pending",
        },
        {"user": "guest", "kind": "idea", "text": "hi"},
    ]
    users = by_id(fold([row("ana")], items=items))
    assert set(users) == {"ana"}
    assert users["ana"]["thumbs_down"] == 1
    note = users["ana"]["feedback"][0]
    assert len(note["text"]) == 900 and note["status"] == "pending"


# ------------------------------------------------------------ accounts


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A data dir with one account folder, the bucket off, outputs in tmp."""
    data = tmp_path / "data"
    monkeypatch.setattr(collect, "DATA_DIR", data)
    monkeypatch.setattr(collect, "OUT_DIR", data / "backoffice")
    monkeypatch.setattr(collect, "CACHE_DIR", data / "backoffice" / "cache")
    monkeypatch.setattr(collect, "LOG_FILE", data / "backoffice" / "logs.jsonl")
    monkeypatch.setattr(storage, "enabled", lambda: False)
    monkeypatch.setattr(collect, "configured_owner", lambda: None)
    monkeypatch.setattr(collect, "owner_paths", lambda: paths_in(data / "no_owner"))
    folder = data / "users" / "ana_x_com_1"
    folder.mkdir(parents=True)
    (folder / "prefs.json").write_text(
        json.dumps({"email": "ana@x.com", "first_seen": "2026-11-01T00:00:00+00:00"})
    )
    session = {"expires": NOW + 3600, "created": NOW - 100, "seen": NOW - 10}
    (folder / "devices.json").write_text(
        json.dumps(
            {
                "sessions": {
                    "a": {**session, "device": "Safari · iOS"},
                    "b": {**session, "device": "Safari · iOS", "seen": NOW - 5},
                    "c": {**session, "device": ""},
                    "d": {**session, "device": "Old", "expires": NOW - 1},
                }
            }
        )
    )
    (folder / "push.json").write_text(json.dumps({"subscriptions": {"x": {}, "y": {}}}))
    (folder / "last_import.json").write_text(
        json.dumps(
            {
                "imported_at": "2026-11-02T00:00:00+00:00",
                "platform": "revolut",
                "tx_ids": [1, 2, 3],
            }
        )
    )
    (data / "users" / "_guest").mkdir()
    (data / "users" / "_guest" / "prefs.json").write_text("{}")
    return data


def test_accounts_read_the_account_files_through_the_cache(tree: Path):
    rows, owner_slug = collect.accounts()
    assert owner_slug is None
    assert [r["id"] for r in rows] == ["ana_x_com_1"]  # _guest is not an account
    ana = rows[0]
    assert ana["email"] == "ana@x.com"
    assert ana["push"] == 2
    assert ana["import"] == {
        "at": "2026-11-02T00:00:00+00:00",
        "broker": "revolut",
        "rows": 3,
    }
    assert ana["book"] == {"transactions": 0, "positions": 0, "tickers": []}
    # One phone with two live sessions, one unnamed device; the expired one is gone.
    assert [(d["device"], d["sessions"]) for d in ana["devices"]] == [
        ("Safari · iOS", 2),
        ("", 1),
    ]
    assert (tree / "backoffice" / "cache" / "ana_x_com_1" / "prefs.json").is_file()


def test_the_country_is_the_tax_residence_else_a_guess_from_the_zone(monkeypatch):
    monkeypatch.setattr(collect, "_zone_countries", lambda: {"Europe/Rome": "IT"})
    rome = {"timezone": "Europe/Rome"}
    assert collect._country({**rome, "tax_residence": "ES"}) == ("ES", "tax")
    assert collect._country(rome) == ("IT", "zone")
    assert collect._country({"timezone": "Etc/UTC"}) == ("", "")
    assert collect._country({}) == ("", "")


def test_the_profile_an_account_saved_is_read(tree: Path):
    prefs = {"birth_date": "1983-05-01", "timezone": "Europe/Rome", "currency": "USD"}
    folder = tree / "users" / "ana_x_com_1"
    (folder / "prefs.json").write_text(json.dumps({"email": "ana@x.com", **prefs}))
    ana = collect.accounts()[0][0]
    assert (ana["birth"], ana["timezone"], ana["currency"], ana["language"]) == (
        "1983-05-01",
        "Europe/Rome",
        "USD",
        "",
    )


def test_an_account_only_in_the_logs_has_every_field_of_one_with_a_folder(tree: Path):
    folder = collect.accounts()[0][0]
    assert set(collect._blank("x")) == set(folder)


def test_a_file_the_account_lost_is_dropped_from_the_cache(tree: Path):
    collect.accounts()
    (tree / "users" / "ana_x_com_1" / "last_import.json").unlink()
    rows, _ = collect.accounts()
    assert rows[0]["import"] is None
    assert not (
        tree / "backoffice" / "cache" / "ana_x_com_1" / "last_import.json"
    ).exists()


def test_accounts_never_change_the_account_folder(tree: Path):
    folder = tree / "users" / "ana_x_com_1"
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}
    collect.accounts()
    after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}
    assert after == before


# ---------------------------------------------------------------- logs


def entry(ts: str, user: str, **body) -> dict:
    return {"timestamp": ts, "jsonPayload": {"user": user, **body}}


def runner(entries: list[dict]):
    calls: list[list[str]] = []

    def run(cmd: list[str]) -> str:
        calls.append(cmd)
        return json.dumps(entries)

    run.calls = calls  # type: ignore[attr-defined]
    return run


def recent(hours: float) -> str:
    from datetime import UTC, datetime, timedelta

    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat()


def test_logs_top_up_from_the_newest_cached_line(tree: Path):
    old = recent(5)
    first = runner([entry(old, "ana", event="http"), entry(recent(4), "", event="x")])
    lines, status = collect.logs(run=first)
    assert status["status"] == "ok" and status["lines"] == 1  # no-user line dropped
    assert first.calls[0][first.calls[0].index("read") + 1].count("timestamp>") == 0

    second = runner(
        [
            entry(old, "ana", event="http"),  # already cached
            entry(recent(1), "bob", event="chat.answered"),
        ]
    )
    lines, status = collect.logs(run=second)
    query = second.calls[0][second.calls[0].index("read") + 1]
    assert f'timestamp>"{lines[0]["ts"]}"' in query
    assert [r["user"] for r in lines] == ["ana", "bob"]
    assert status["oldest"] == lines[0]["ts"]


def test_a_cache_from_before_import_outcomes_is_read_again_whole(tree: Path):
    at = recent(5)
    collect.logs(run=runner([entry(at, "ana", event="import.parse")]))
    again = runner([entry(at, "ana", event="import.parse", ok=False)])
    lines, _ = collect.logs(run=again)
    assert "timestamp>" not in again.calls[0][again.calls[0].index("read") + 1]
    assert [r["ok"] for r in lines] == [False]


def test_a_cache_from_before_wizard_steps_is_read_again_whole(tree: Path):
    at = recent(5)
    collect.logs(run=runner([entry(at, "ana", event="wizard.step")]))
    again = runner([entry(at, "ana", event="wizard.step", step="lang", action="shown")])
    lines, _ = collect.logs(run=again)
    assert "timestamp>" not in again.calls[0][again.calls[0].index("read") + 1]
    assert [r["step"] for r in lines] == ["lang"]


def test_logs_failure_is_reported_and_keeps_the_cache(tree: Path):
    collect.logs(run=runner([entry(recent(2), "ana")]))

    def broken(_cmd):
        raise LogsError("auth expired")

    lines, status = collect.logs(run=broken)
    assert status["status"] == "error" and "auth expired" in status["error"]
    assert [r["user"] for r in lines] == ["ana"]


def test_logs_failure_with_no_cache_writes_nothing(tree: Path):
    def broken(_cmd):
        raise LogsError("no gcloud")

    lines, status = collect.logs(run=broken)
    assert (lines, status["status"]) == ([], "error")
    assert not (tree / "backoffice" / "logs.jsonl").exists()


def test_logs_at_the_limit_are_flagged_truncated(tree: Path, monkeypatch):
    monkeypatch.setattr(collect, "LOG_LIMIT", 2)
    collect.logs(run=runner([entry(recent(30), "old")]))
    lines, status = collect.logs(
        run=runner([entry(recent(2), "a"), entry(recent(1), "b")])
    )
    assert status["status"] == "truncated"
    assert [r["user"] for r in lines] == ["a", "b"]  # the cache before the gap is dropped


def test_logs_older_than_the_window_fall_off(tree: Path):
    lines, _ = collect.logs(
        days=1, run=runner([entry(recent(30), "a"), entry(recent(2), "b")])
    )
    assert [r["user"] for r in lines] == ["b"]


def kept(fetched: list[tuple[list[dict], bool]], asks: str = "q", days: int = 30):
    """`kept_lines` over canned reads; the lines, the cut and each `since`."""
    since: list[str | None] = []

    def fetch(_days, _run, at=None):
        since.append(at)
        return fetched.pop(0)

    lines, cut = collect.kept_lines("visits", asks, fetch, days, lambda _c: "[]")
    return lines, cut, since[0]


def test_kept_lines_read_only_the_last_hour_again(tree: Path):
    old, edge, new = ({"ts": recent(h)} for h in (30, 2, 0.1))
    assert kept([([old, edge], False)]) == ([old, edge], False, None)
    # What the overlap brings again replaces the kept copy: nothing twice, and
    # a line that arrived late is in.
    late = {"ts": recent(2.5)}
    lines, _, since = kept([([late, edge, new], False)])
    assert since is not None and since < late["ts"]
    assert lines == [old, late, edge, new]


def test_kept_lines_start_over_when_the_question_changes(tree: Path):
    line = {"ts": recent(3)}
    kept([([line], False)])
    assert kept([([line], False)], asks="other")[2] is None
    assert kept([([line], False)], asks="other", days=7)[2] is None
    assert kept([([line], False)], asks="other", days=7)[2] is not None


def test_kept_lines_survive_a_failed_read_and_a_cut_one_is_no_base(tree: Path):
    line = {"ts": recent(3)}
    kept([([line], False)])

    def broken(*_a):
        raise LogsError("auth expired")

    with pytest.raises(LogsError):
        collect.kept_lines("visits", "q", broken, 30, lambda _c: "[]")
    _, cut, since = kept([([line], True)])
    assert cut and since is not None  # the file had outlived the failure
    assert kept([([line], False)])[2] is None


def test_kept_lines_older_than_the_window_fall_off(tree: Path):
    old, new = {"ts": recent(47)}, {"ts": recent(1)}
    assert kept([([old, new], False)], days=1)[0] == [new]


def test_the_log_query_leaves_out_lines_with_no_account():
    q = collect.log_filter()
    assert "jsonPayload.user:*" in q and "NOT jsonPayload.user=(" in q and '"guest"' in q


# ------------------------------------------------------------ read-only


def test_guard_makes_every_bucket_writer_raise(monkeypatch):
    for name in collect._WRITERS:
        monkeypatch.setattr(storage, name, getattr(storage, name))  # restored after
    collect.guard()
    collect.guard()  # idempotent
    for name in collect._WRITERS:
        with pytest.raises(collect.ReadOnly):
            getattr(storage, name)(Path("x"))
    assert storage.read is not None  # reading stays allowed


# ---------------------------------------------------------------- bucket


@pytest.fixture
def bucket(tree: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    """The bucket on (a dict keyed like the real one), every writer refused,
    one account that only the bucket has — with a real ledger."""
    from stocks.portfolio import ledger
    from stocks.portfolio.ledger import Transaction
    from stocks.web import feedback as store

    root = tree.parent
    db = root / "built.db"
    monkeypatch.setattr(storage, "persist", lambda _p: None)
    ledger.add_many(
        [
            Transaction("2026-11-02", "AAPL", "buy", 10, 200.0, "USD", 0.0, "revolut"),
            Transaction("2026-11-03", "MSFT", "buy", 5, 400.0, "USD", 0.0, "revolut"),
            Transaction("2026-11-20", "MSFT", "sell", 5, 420.0, "USD", 0.0, "revolut"),
        ],
        db,
    )
    folder = "data/users/bob_y_com_2"
    keys = {
        f"{folder}/prefs.json": json.dumps({"email": "bob@y.com"}).encode(),
        f"{folder}/portfolio.db": db.read_bytes(),
        "data/feedback/20261201-1.json": json.dumps(
            {"kind": "rating", "vote": "up", "user": "bob_y_com_2", "turn": "t1"}
        ).encode(),
    }

    def read(path: Path) -> bytes | None:
        try:
            return keys.get(path.resolve().relative_to(root.resolve()).as_posix())
        except ValueError:
            return None

    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage, "read", read)
    monkeypatch.setattr(storage, "read_key", keys.get)
    monkeypatch.setattr(
        storage, "list_keys", lambda prefix="": [k for k in keys if k.startswith(prefix)]
    )
    monkeypatch.setattr(
        collect,
        "_listing",
        lambda prefix: {
            k: hashlib.md5(v).hexdigest() for k, v in keys.items() if k.startswith(prefix)
        },
    )
    monkeypatch.setattr(store, "FEEDBACK_DIR", root / "no_local_feedback")
    for name in collect._WRITERS:
        monkeypatch.setattr(storage, name, getattr(storage, name))  # restored after
    collect.guard()
    return keys


def test_bucket_accounts_read_with_every_writer_refused(bucket, tree: Path):
    rows, _ = collect.accounts()
    assert [r["id"] for r in rows] == ["bob_y_com_2"]  # the bucket's, not the folder's
    bob = rows[0]
    assert bob["email"] == "bob@y.com"
    assert bob["book"] == {"transactions": 3, "positions": 1, "tickers": ["AAPL"]}
    assert not (tree / "users" / "bob_y_com_2").exists()  # nothing restored locally


def test_bucket_feedback_reads_with_every_writer_refused(bucket):
    items = collect.feedback()
    assert [(i["user"], i["vote"]) for i in items] == [("bob_y_com_2", "up")]


def test_a_refresh_downloads_only_what_changed_in_the_bucket(bucket, monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(
        storage, "read_key", lambda key: asked.append(key) or bucket.get(key)
    )
    folder = "data/users/bob_y_com_2"
    first, _ = collect.accounts()
    notes = collect.feedback()
    assert sorted(asked) == sorted(bucket)  # never one the listing does not show

    asked.clear()
    assert collect.accounts()[0] == first
    assert collect.feedback() == notes
    assert asked == []

    bucket[f"{folder}/prefs.json"] = json.dumps({"email": "new@y.com"}).encode()
    del bucket[f"{folder}/portfolio.db"]
    (bob,), _ = collect.accounts()
    assert asked == [f"{folder}/prefs.json"]
    assert (bob["email"], bob["book"]["transactions"]) == ("new@y.com", 0)


def test_a_refused_write_is_never_swallowed(bucket, monkeypatch):
    from stocks.portfolio import ledger

    def sneaky(_db):
        storage.persist(Path("x"))

    monkeypatch.setattr(ledger, "all_transactions", sneaky)
    with pytest.raises(collect.ReadOnly):
        collect.accounts()


# ------------------------------------------------- who an account is


@pytest.mark.parametrize(
    "email",
    [
        "ana.ruiz@gmail.com",
        "joan_puig-vidal@gmail.com",
        "e2e+4242.1@example.com",
        "a@b.co.uk",
    ],
)
def test_an_address_comes_back_from_its_folder_name(email):
    from stocks.accounts import slug

    assert collect.email_from_slug(slug(email)) == email


@pytest.mark.parametrize(
    "uid", ["owner", "ana", "no_digest_here", "x_gmail_com_00000000"]
)
def test_a_folder_name_that_is_not_a_slug_gives_no_address(uid):
    assert collect.email_from_slug(uid) == ""


def test_a_logs_only_account_is_labelled_with_its_guessed_address():
    from stocks.accounts import slug

    uid = slug("ana.ruiz@gmail.com")
    u = by_id(fold([], [line("2026-12-03T08:00:00Z", uid)]))[uid]
    assert (u["label"], u["guessed"], u["test"]) == ("ana.ruiz@gmail.com", True, False)


@pytest.mark.parametrize(
    ("email", "uid", "want"),
    [
        ("jane@example.com", "", True),
        ("ai_eval@topstocks.eval", "", True),
        ("qa@shop.test", "", True),
        ("ana@gmail.com", "", False),
        ("", "jane_example_com_8c87b489", True),
        ("", "ana_gmail_com_8c87b489", False),
    ],
)
def test_test_accounts(email, uid, want):
    assert collect.is_test(email, uid) is want


def test_test_accounts_are_listed_but_never_counted():
    rows = [
        row("ana", email="ana@x.com"),
        row(
            "jane",
            email="jane@example.com",
            first_seen="2026-12-02T10:00:00+00:00",
            book={"transactions": 3, "positions": 1, "tickers": ["A"]},
        ),
    ]
    lines = [
        line("2026-12-03T08:00:00Z", "jane", "chat.answered"),
        line("2026-12-03T08:00:01Z", "jane", "chat.cost", tokens=900),
        line("2026-12-03T09:00:00Z", "ana"),
    ]
    data = fold(rows, lines)
    assert by_id(data)["jane"]["test"] is True
    t = data["totals"]
    assert (t["accounts"], t["tests"], t["dau"], t["chats"], t["tokens"]) == (
        1,
        1,
        1,
        0,
        0,
    )
    assert (t["new_30d"], t["imported"]) == (0, 0)
    assert data["daily"][-1]["active"] == 1 and data["daily"][-1]["chats"] == 0
    assert data["funnel"]["signups"] == 0


# ---------------------------------------------------- activation


def test_the_funnel_follows_the_windows_signups():
    rows = [
        # Joined 20 days ago, imported, asked, came back after its first week.
        row(
            "a",
            first_seen="2026-11-13T10:00:00+00:00",
            book={"transactions": 5, "positions": 2, "tickers": []},
        ),
        # Joined 10 days ago, never came back.
        row("b", first_seen="2026-11-23T10:00:00+00:00"),
        # Joined 2 days ago: its first week is not over, so it is not judged.
        row("c", first_seen="2026-12-01T10:00:00+00:00"),
        # Joined before the window: not part of it.
        row("d", first_seen="2026-09-01T10:00:00+00:00"),
    ]
    lines = [
        line("2026-11-13T10:05:00Z", "a", "chat.answered"),
        line("2026-11-25T10:00:00Z", "a"),
        line("2026-11-23T10:05:00Z", "b"),
        line("2026-12-01T10:05:00Z", "c", "chat.answered"),
    ]
    f = fold(rows, lines)["funnel"]
    assert f == {
        "signups": 3,
        "wizard": 0,
        "opened": 1,
        "imported": 1,
        "asked": 2,
        "eligible": 2,
        "returned": 1,
    }


def wizard(uid: str, *steps: str) -> list[dict]:
    """ "lang:shown" → its log line, a second apart, on the day `uid` joined."""
    return [
        line(
            f"2026-12-01T10:00:{i:02}Z",
            uid,
            "wizard.step",
            **dict(zip(("step", "action"), s.split(":"), strict=True)),
        )
        for i, s in enumerate(steps)
    ]


def test_the_wizard_says_who_finished_who_skipped_and_where_the_rest_stopped():
    rows = [row(u, first_seen="2026-12-01T09:00:00+00:00") for u in "abcd"]
    lines = [
        *wizard("a", "lang:shown", "lang:answered", "notes:shown", "notes:skipped")
        + [line("2026-12-01T10:01:00Z", "a", "wizard.step", step="done", action="shown")],
        # The skip and the last screen it lands on, logged the other way round.
        *wizard("b", "lang:shown", "you:shown", "done:shown", "all:skipped"),
        *wizard("c", "lang:shown", "lang:answered", "risk:shown"),
    ]
    data = fold(rows, lines)
    users = by_id(data)
    assert (users["a"]["wizard"]["state"], users["a"]["wizard"]["skipped"]) == (
        "done",
        ["notes"],
    )
    assert (users["b"]["wizard"]["state"], users["b"]["wizard"]["at"]) == (
        "skipped",
        "you",
    )
    assert (users["c"]["wizard"]["state"], users["c"]["wizard"]["at"]) == ("left", "risk")
    assert users["d"]["wizard"] is None
    assert data["funnel"]["wizard"] == 1


def test_a_question_skipped_then_answered_is_answered_and_a_replay_undoes_nothing():
    steps = ("you:shown", "you:skipped", "you:shown", "you:answered", "done:shown")
    lines = wizard("a", *steps, "lang:shown")
    a = by_id(fold([row("a")], lines))["a"]["wizard"]
    assert (a["state"], a["skipped"]) == ("done", [])


def test_opening_import_counts_with_or_without_a_file():
    rows = [row(u, first_seen="2026-12-01T09:00:00+00:00") for u in "abc"]
    lines = [
        line("2026-12-01T10:00:00Z", "a", page="/import"),
        line("2026-12-01T10:00:00Z", "b", "import.upload"),
        line("2026-12-01T10:00:00Z", "c", page="/home"),
    ]
    data = fold(rows, lines)
    assert data["funnel"]["opened"] == 2
    assert by_id(data)["b"]["uploads"] == 1


def test_the_first_screen_counts_as_reaching_the_import_wherever_it_opened():
    rows = [row(u, first_seen="2026-12-01T09:00:00+00:00") for u in "abcd"]
    at = "2026-12-01T10:00:00Z"
    lines = [
        line(at, "a", "import.ui", page="/", action="gate"),
        line(at, "a", "import.ui", page="/", action="gate"),
        line(at, "a", "import.ui", page="/", action="type_open"),
        line(at, "a", "import.ui", page="/", action="guide", detail="later"),
        line(at, "a", "start.chosen", page="/", to="lite"),
        line(at, "d", "start.chosen", page="/", to="look"),
        # Opening the help, or going back to the gate, is neither.
        line(at, "b", "import.ui", page="/", action="guide"),
        line(at, "b", "start.chosen", page="/", to="gate"),
        # A commit alone is no file sent: typed positions log one too.
        line(at, "c", "import.upload", page="/", stage="commit"),
    ]
    data = fold(rows, lines)
    users = by_id(data)
    assert users["a"]["entry"] == ["gate", "type", "later", "lite"]
    assert users["d"]["entry"] == ["look"]
    assert (users["b"]["entry"], users["c"]["uploads"]) == ([], 0)
    assert data["funnel"]["opened"] == 2


def test_only_the_windows_real_signups_have_joined():
    rows = [
        row("new", first_seen="2026-12-01T09:00:00+00:00"),
        row("old", first_seen="2026-09-01T09:00:00+00:00"),
        row("t", email="t@example.com", first_seen="2026-12-01T09:00:00+00:00"),
    ]
    users = by_id(fold(rows))
    assert [u for u in users if users[u]["joined"]] == ["new"]


def test_cohorts_count_each_signups_own_weeks():
    rows = [
        row("a", first_seen="2026-11-13T10:00:00+00:00"),  # Fri, week of Mon 11-09
        row("b", first_seen="2026-11-11T10:00:00+00:00"),
    ]  # Wed, same week
    lines = [
        line("2026-11-13T10:00:00Z", "a"),
        line("2026-11-11T10:00:00Z", "b"),
        line("2026-11-21T10:00:00Z", "a"),  # a's week 1
        line("2026-12-02T10:00:00Z", "b"),
    ]  # b's week 3
    (c,) = fold(rows, lines)["cohorts"]
    assert (c["week"], c["size"]) == ("2026-11-09", 2)
    # a reached weeks 0-2 by 12-03; b reached weeks 0-3.
    assert [(w["eligible"], w["active"], w["open"]) for w in c["weeks"]] == [
        (2, 2, False),
        (2, 1, False),
        (2, 0, True),
        (1, 1, True),
    ]


# ------------------------------------------------------ feedback detail


def test_ratings_keep_question_answer_and_an_iso_date():
    items = [
        {
            "user": "ana",
            "kind": "rating",
            "vote": "down",
            "reason": "wrong",
            "ts": "2026-11-29T13-37-59Z",
            "question": "¿PER de Meta?",
            "answer": "y" * 3000,
            "provider": "groq",
        },
        {
            "user": "ana",
            "kind": "bug",
            "ts": "2026-11-30T08-00-00Z",
            "text": "x",
            "page": "/ticker?ticker=META",
        },
    ]
    ana = by_id(fold([row("ana")], items=items))["ana"]
    (r,) = ana["ratings"]
    assert (r["ts"], r["vote"], r["reason"], r["question"]) == (
        "2026-11-29T13:37:59+00:00",
        "down",
        "wrong",
        "¿PER de Meta?",
    )
    assert len(r["answer"]) == 1500
    assert ana["feedback"][0]["ts"] == "2026-11-30T08:00:00+00:00"
    assert ana["feedback"][0]["page"] == "/ticker"


def test_section_names_come_from_the_apps_menu():
    names = collect.section_names()
    assert names["/home"] == "Inicio"
    assert names["/review"] == "Vender o reforzar"


# ------------------------------------------------------ log pseudonyms


KEY = b"k" * 32


def test_pseudonyms_go_back_to_their_slug_with_the_key():
    ana = "ana_gmail_com_8c87b489"
    lines = [
        line("2026-12-01T08:00:00Z", ana),  # before SEC-12
        line("2026-12-03T08:00:00Z", collect.pseudonym(ana, KEY)),
        line("2026-12-03T09:00:00Z", collect.pseudonym("bea_x_com_00000000", KEY)),
        line("2026-12-03T09:00:00Z", "owner"),
    ]
    users = [ln["user"] for ln in collect.unmask(lines, ["bea_x_com_00000000"], KEY)]
    assert users == [ana, ana, "bea_x_com_00000000", "owner"]
    assert collect.unmask(lines, [ana], None) == lines


def test_the_recipe_is_productions():
    from stocks import obs

    if not hasattr(obs, "pseudonym"):
        pytest.skip("this checkout's stocks predates SEC-12")
    key = obs._pseudonym_key()
    assert collect.pseudonym("ana_gmail_com_8c87b489", key) == obs.pseudonym(
        "ana_gmail_com_8c87b489"
    )


def test_an_unresolved_pseudonym_is_activity_but_not_an_account():
    lines = [
        line("2026-12-03T08:00:00Z", "ana"),
        line("2026-12-03T09:00:00Z", "u_3a89668e8226"),
    ]
    data = fold([row("ana")], lines, source="bucket")
    u = by_id(data)["u_3a89668e8226"]
    assert (u["pseudonym"], u["gone"], u["guessed"], u["test"]) == (
        True,
        False,
        False,
        False,
    )
    t = data["totals"]
    assert (t["accounts"], t["deleted"], t["pseudonyms"], t["dau"]) == (1, 0, 1, 2)


def test_signups_by_where_they_came_from_in_the_window():
    rows = [
        row("ig1", first_seen="2026-12-01T10:00:00+00:00", source="instagram"),
        row("ig2", first_seen="2026-12-02T10:00:00+00:00", source="instagram"),
        row("tt", first_seen="2026-12-02T10:00:00+00:00", source="tiktok"),
        row("none", first_seen="2026-12-02T10:00:00+00:00"),
        row("old", first_seen="2026-09-01T10:00:00+00:00", source="rankia"),
        row("guess", first_seen="2026-12-01T10:00:00+00:00", source="x", estimated=True),
        row(
            "test",
            first_seen="2026-12-01T10:00:00+00:00",
            source="ig",
            email="ana@test.local",
        ),
    ]
    data = fold(rows)
    assert data["origins"] == [
        {"source": "instagram", "signups": 2},
        {"source": "", "signups": 1},
        {"source": "tiktok", "signups": 1},
    ]
    # Agrees with the window's signup count: nothing is tallied twice or dropped.
    assert sum(o["signups"] for o in data["origins"]) == data["totals"]["new_30d"]


def test_a_signup_tag_from_the_log_fills_an_account_with_no_prefs_tag():
    rows = [row("ana", first_seen="2026-12-01T10:00:00+00:00")]
    lines = [
        line("2026-12-01T10:00:00Z", "ana", "auth.signup", src="instagram"),
        line("2026-12-02T10:00:00Z", "ana", "auth.signup", src="tiktok"),
    ]
    data = fold(rows, lines)
    assert data["origins"] == [{"source": "instagram", "signups": 1}]


def test_the_prefs_tag_wins_over_the_log_tag():
    rows = [row("ana", first_seen="2026-12-01T10:00:00+00:00", source="rankia")]
    lines = [line("2026-12-01T10:00:00Z", "ana", "auth.signup", src="instagram")]
    assert fold(rows, lines)["origins"] == [{"source": "rankia", "signups": 1}]


def test_a_signup_in_the_window_is_not_estimated_by_earlier_use():
    # The folder is older than the log's first line and the account was used
    # before its signup line: the signup still stands, and its tag counts.
    rows = [row("ana", first_seen="2026-11-01T10:00:00+00:00")]
    lines = [
        line("2026-11-20T10:00:00Z", "ana", "session.start"),
        line("2026-11-25T10:00:00Z", "ana", "auth.signup"),
    ]
    data = fold(rows, lines)
    u = data["users"][0]
    assert u["first_seen"].startswith("2026-11-25") and not u["estimated"]
    assert data["totals"]["new_30d"] == 1
    assert data["origins"] == [{"source": "", "signups": 1}]


def test_setup_counts_the_rules_and_plan_the_reader_saved(tree: Path):
    folder = tree / "users" / "ana_x_com_1"
    (folder / "prefs.json").write_text(
        json.dumps(
            {
                "email": "ana@x.com",
                "entry_criteria": {
                    "rules": [{"rule": "revenue_growth_min", "level": 5}],
                    "note": "",
                },
                "investor_plan": {"set": True},
                "notify_briefing": False,
            }
        )
    )
    exit_rule = {
        "id": "e1",
        "type": "criterion",
        "source": "chat",
        "action": "sell",
        "subject": "criterion:below:ACME",
        "ticker": "ACME",
        "snapshot": {"rule": "below", "level": 40},
        "state": "open",
    }
    settled = {**exit_rule, "id": "e2", "state": "followed"}
    buy_zone = {
        "id": "b1",
        "type": "criterion",
        "source": "chat",
        "action": "buy",
        "subject": "criterion:buy_below:ACME",
        "ticker": "ACME",
        "snapshot": {"rule": "buy_below", "level": 30},
        "state": "hit",
    }
    (folder / "decisions.json").write_text(
        json.dumps({"version": 1, "entries": [exit_rule, settled, buy_zone]})
    )
    rows, _ = collect.accounts()
    assert rows[0]["setup"] == {
        "buy_zones": 1,
        "checklist": 1,
        "exit_rules": 1,
        "plan": True,
        "briefing": False,
    }


def test_setup_is_empty_for_an_account_with_nothing_set(tree: Path):
    rows, _ = collect.accounts()
    assert rows[0]["setup"] == {
        "buy_zones": 0,
        "checklist": 0,
        "exit_rules": 0,
        "plan": False,
        "briefing": True,
    }


def test_the_owners_folder_is_the_owners_one_row(tree: Path, monkeypatch):
    from stocks.accounts import slug

    email = "owner@x.com"
    folder = tree / "users" / slug(email)
    folder.mkdir()
    (folder / "prefs.json").write_text(
        json.dumps({"email": email, "entry_criteria": {"rules": [], "note": ""}})
    )
    monkeypatch.setattr(collect, "configured_owner", lambda: email)
    rows, owner_slug = collect.accounts()
    assert owner_slug == slug(email)
    assert [r["id"] for r in rows] == ["ana_x_com_1", "owner"]
    owner = rows[1]
    assert owner["email"] == email
    assert owner["setup"]["buy_zones"] == 0


def test_totals_compare_with_the_window_before():
    """Each KPI's previous-period figure counts the same way over the window before."""
    ago = lambda n: (TODAY - timedelta(days=n)).isoformat()  # noqa: E731
    rows = [row("ana"), row("bob")]
    lines = [
        line(f"{ago(40)}T10:00:00Z", "ana", "chat.answered"),  # prev 30-day window
        line(f"{ago(40)}T10:00:00Z", "ana", "client.vital"),
        line(f"{ago(1)}T10:00:00Z", "bob", "client.vital"),  # yesterday
        line(f"{ago(0)}T10:00:00Z", "ana", "client.vital"),
        line(f"{ago(0)}T10:00:00Z", "ana", "chat.answered"),
    ]
    prev = fold(rows, lines, days=30)["totals"]["prev"]
    assert prev["mau"] == 1  # ana, last window only
    assert prev["chats"] == 1
    assert prev["dau"] == 1  # bob yesterday
    assert prev["wau"] == 0  # nobody in days 7-13 back
