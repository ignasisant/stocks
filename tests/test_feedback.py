"""The feedback store (stocks.web.feedback) — submission files and read-back.

The route in front of it is held by test_api.py; what must not break
silently is the storage contract: a submission survives as a JSON file (mirrored to the
bucket) that `stocks feedback` can read back, including bucket-only copies a
fresh checkout has never seen.
"""

from __future__ import annotations

import io
import json

import pytest

from stocks import storage
from stocks.web import feedback


@pytest.fixture
def sandbox(monkeypatch, tmp_path):
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", tmp_path / "feedback")
    monkeypatch.setattr(storage, "_cached", {"config": None})  # bucket off
    monkeypatch.setattr(feedback, "REPLIES_DIR", tmp_path / "feedback" / "replies")
    monkeypatch.setattr(feedback, "_memo", {})
    return tmp_path / "feedback"


def test_submit_writes_one_json_file_per_submission(sandbox):
    p = feedback.submit("The chart is upside down", "bug", page="Cartera")
    data = json.loads(p.read_text())
    assert data["kind"] == "bug"
    assert data["text"] == "The chart is upside down"
    assert data["page"] == "Cartera"
    assert data["user"] == "guest"  # no session -> anonymous
    assert p.parent == sandbox


def test_a_report_names_the_statement_it_came_with(sandbox):
    """The id `stocks imports fetch` takes — and nothing when none came."""
    rel = "jane_example_com_1a2b3c4d/20261124T100000Z-0123456789abcdef.csv.enc"
    with_file = json.loads(feedback.submit("wrong", "bug", statement=rel).read_text())
    assert with_file["statement"] == rel
    without = json.loads(feedback.submit("wrong", "bug").read_text())
    assert "statement" not in without


def test_submit_clamps_kind_and_length(sandbox):
    p = feedback.submit("x" * (feedback.MAX_CHARS + 500), "exploit")
    data = json.loads(p.read_text())
    assert data["kind"] == "other"
    assert len(data["text"]) == feedback.MAX_CHARS


def test_stored_merges_local_and_bucket_and_sorts(sandbox, monkeypatch):
    feedback.submit("local one", "idea")
    bucket = {
        "data/feedback/2020-01-01T00-00-00Z-aaaaaa.json": json.dumps(
            {"ts": "2020-01-01T00-00-00Z", "kind": "bug", "text": "old, bucket-only"}
        ).encode(),
        "data/feedback/not-json.txt": b"ignored",
    }
    monkeypatch.setattr(
        storage, "list_keys",
        lambda prefix="": sorted(k for k in bucket if k.startswith(prefix)),
    )
    monkeypatch.setattr(storage, "read_key", bucket.get)
    items = feedback.stored()
    assert len(items) == 2
    assert items[0]["text"] == "old, bucket-only"  # oldest first
    assert items[1]["text"] == "local one"


def test_stored_is_empty_when_nothing_anywhere(sandbox):
    assert feedback.stored() == []


# ------------------------------------------ the screenshot attachment (shot)


def _jpeg(width: int = 8, height: int = 8) -> bytes:
    """A real, tiny JPEG, the bytes the route hands over once decoded."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(buf, format="JPEG")
    return buf.getvalue()


def test_submit_keeps_the_picture_beside_the_comment(sandbox):
    raw = _jpeg()
    path = feedback.submit("the chart is upside down", "bug", "Cartera", shot=raw)
    data = json.loads(path.read_text())
    image = sandbox / data["shot"]
    assert image.read_bytes() == raw
    assert image.stem == path.stem  # same submission, same name
    assert image.suffix == ".jpg"


def test_submit_without_a_picture_names_none(sandbox):
    path = feedback.submit("no screenshot here", "idea")
    assert "shot" not in json.loads(path.read_text())
    assert not list(sandbox.glob("*.jpg"))


def test_a_picture_that_cannot_be_stored_never_costs_the_comment(
    sandbox, monkeypatch
):
    """The text is the report; the image is an extra. A bucket that refuses
    the upload must not take the submission down with it — and must not leave
    a local orphan the JSON does not name."""
    def _boom(path):
        if path.suffix == ".jpg":
            raise OSError("bucket said no")

    monkeypatch.setattr(feedback.storage, "persist", _boom)
    path = feedback.submit("the chart is upside down", "bug", shot=_jpeg())
    assert json.loads(path.read_text())["text"] == "the chart is upside down"
    assert "shot" not in json.loads(path.read_text())
    assert not list(sandbox.glob("*.jpg"))


def test_shot_path_finds_the_local_file_and_refuses_a_traversal(sandbox):
    path = feedback.submit("with a picture", "bug", shot=_jpeg())
    name = json.loads(path.read_text())["shot"]
    assert feedback.shot_path(name) == sandbox / name
    assert feedback.shot_path("../../etc/passwd.jpg") is None
    assert feedback.shot_path("data/feedback/x.jpg") is None
    assert feedback.shot_path("") is None
    assert feedback.shot_path("nothing-stored-here.jpg") is None


def test_shot_path_pulls_a_bucket_only_picture_down(sandbox, monkeypatch):
    """`stocks feedback` on a fresh checkout has the JSON from the bucket but
    none of the images; asking for one fetches it."""
    raw = _jpeg()

    def _restore(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return True

    monkeypatch.setattr(feedback.storage, "restore", _restore)
    got = feedback.shot_path("2020-01-01T00-00-00Z-aaaaaa.jpg")
    assert got is not None and got.read_bytes() == raw


def test_each_answer_keeps_its_own_last_thumbs():
    """Prod triage 2026-11-02: a thread with three answers voted down showed
    one, because ratings were reduced per conversation."""
    rating = {"kind": "rating", "user": "u1", "thread": "t1"}
    items = [
        {**rating, "turn": "a1", "vote": "down"},
        {**rating, "turn": "a1", "vote": "down", "reason": "wrong"},
        {**rating, "turn": "a2", "vote": "down"},
        {**rating, "turn": "a3", "vote": "up"},
        {"kind": "bug", "user": "u1", "text": "x"},
    ]
    kept = feedback.latest_ratings(items)
    assert [(it.get("turn"), it.get("reason")) for it in kept] == [
        ("a1", "wrong"), ("a2", None), ("a3", None), (None, None)]


def test_the_feedback_command_says_which_bucket_it_read(sandbox, capsys):
    from argparse import Namespace

    from stocks import cli

    cli.cmd_feedback(Namespace(kind=[], user=""))
    assert "local data/feedback only" in capsys.readouterr().out


# ------------------------------------------- the one-time app rating prompt


def test_an_app_rating_is_kept_with_or_without_a_comment(sandbox):
    bare = json.loads(feedback.rate_app(4, page="home").read_text())
    assert (bare["kind"], bare["stars"], bare["text"]) == ("app_rating", 4, "")
    said = json.loads(feedback.rate_app(2, "  the charts are slow ").read_text())
    assert (said["stars"], said["text"]) == (2, "the charts are slow")


def test_an_app_rating_outside_one_to_five_is_refused(sandbox):
    for stars in (0, 6, -1):
        with pytest.raises(ValueError):
            feedback.rate_app(stars)
    assert not sandbox.exists() or not list(sandbox.iterdir())


def test_the_feedback_command_averages_the_app_ratings(sandbox, capsys):
    from argparse import Namespace

    from stocks import cli

    feedback.rate_app(5)
    feedback.rate_app(2, "missing my broker")
    cli.cmd_feedback(Namespace(kind=[], user=""))
    out = capsys.readouterr().out
    assert "★★" in out and "missing my broker" in out
    assert "app rating: 3.5★ from 2" in out


def test_the_feedback_command_counts_the_conversation_verdicts(sandbox, capsys):
    from argparse import Namespace

    from stocks import cli

    history = [{"role": "user", "content": "why is NVDA down"},
               {"role": "assistant", "content": "export curbs"}]
    feedback.rate_thread("bad", history, thread="c1", turns=1)
    feedback.rate_thread("good", history, thread="c2", turns=4)
    assert feedback.rate_thread("dismissed", history, thread="c3") is None
    cli.cmd_feedback(Namespace(kind=["thread_rating"], user=""))
    out = capsys.readouterr().out
    assert "U: why is NVDA down" in out and "A: export curbs" in out
    assert "conversations: 1 good, 1 bad" in out


def test_the_command_reads_one_kind_at_a_time(sandbox, capsys):
    # A week of thumbs on answers used to bury the one bug report.
    from argparse import Namespace

    from stocks import cli

    feedback.submit("the chart is upside down", "bug", "Cartera", sender="a_b_com_1")
    feedback.submit("a dark mode", "idea", sender="c_d_com_2")
    cli.cmd_feedback(Namespace(kind=["bug"], user=""))
    out = capsys.readouterr().out
    assert "upside down" in out and "dark mode" not in out
    assert "1 submissions" in out

    cli.cmd_feedback(Namespace(kind=[], user="c_d"))
    out = capsys.readouterr().out
    assert "dark mode" in out and "upside down" not in out

    cli.cmd_feedback(Namespace(kind=["other"], user=""))
    assert "(nothing of that kind)" in capsys.readouterr().out


# ------------------------------------------- the operator's answer, shown once


def _filed(sandbox, sender="a_b_com_1", kind="bug") -> str:
    return feedback.submit("the import read AMT", kind, sender=sender, lang="es").stem


def test_a_reply_is_filed_for_the_writer_and_the_last_one_counts(sandbox):
    first = _filed(sandbox)
    feedback.reply(first, "  Fixed:   upload it again. ")
    feedback.reply(first, "Fixed: upload the statement again.")
    rows = feedback.replies_for("a_b_com_1", now=0.0)
    assert [(r["id"], r["text"], r["kind"]) for r in rows] == [
        (first, "Fixed: upload the statement again.", "bug")
    ]
    assert rows[0]["about"] == json.loads((sandbox / f"{first}.json").read_text())["ts"]
    assert feedback.replies_for("c_d_com_2", now=0.0) == []


def test_what_is_not_done_stays_on_the_open_list(sandbox, capsys):
    """An idea of 8 December was still unread on the 17th, when its writer
    sent another: a fix or a silence looked the same from here."""
    from argparse import Namespace

    from stocks import cli

    replied = _filed(sandbox, kind="idea")
    fixed = feedback.submit("merge my two lines", "idea", sender="c_d_com_2").stem
    ask = Namespace(kind=[], user="", open=True)
    cli.cmd_feedback(ask)
    out = capsys.readouterr().out
    assert out.count("<pending>") == 2

    feedback.reply(replied, "done")
    cli.cmd_feedback_status(Namespace(id=fixed, status="doing"))
    capsys.readouterr()
    cli.cmd_feedback(ask)
    out = capsys.readouterr().out
    assert "import read AMT" not in out and "<doing>" in out

    feedback.set_status(fixed, "done")
    cli.cmd_feedback(ask)
    assert "submissions" not in capsys.readouterr().out
    # A mark outranks the reply: answered, and still being worked on.
    feedback.set_status(replied, "doing")
    now = {i["id"]: i["status"] for i in feedback.with_status(feedback.stored())}
    assert now == {replied: "doing", fixed: "done"}


def test_a_status_is_never_filed_under_an_unknown_id_or_name(sandbox):
    from argparse import Namespace

    from stocks import cli

    fid = _filed(sandbox)
    with pytest.raises(ValueError):
        feedback.set_status(fid, "someday")
    with pytest.raises(feedback.NoSuchFeedback):
        feedback.set_status("../../x", "done")
    with pytest.raises(SystemExit):
        cli.cmd_feedback_status(
            Namespace(id="2026-01-01T00-00-00Z-aaaaaa", status="done"))
    assert feedback.marks() == {}


def test_nobody_is_answered_who_cannot_be_shown_it(sandbox):
    guest = _filed(sandbox, sender="guest")
    for bad in (guest, "2026-01-01T00-00-00Z-ffffff", "../../prefs", ""):
        with pytest.raises(feedback.NoSuchFeedback):
            feedback.reply(bad, "hello")
    with pytest.raises(ValueError):
        feedback.reply(_filed(sandbox), "   ")


def test_replies_are_not_read_back_as_submissions(sandbox, monkeypatch):
    feedback.reply(_filed(sandbox), "Fixed.")
    bucket = {"data/feedback/replies/a_b_com_1.json": b"[]"}
    monkeypatch.setattr(
        storage, "list_keys",
        lambda prefix="": sorted(k for k in bucket if k.startswith(prefix)),
    )
    monkeypatch.setattr(storage, "read_key", bucket.get)
    items = feedback.stored()
    assert [it["text"] for it in items] == ["the import read AMT"]
    assert items[0]["id"] == next(sandbox.glob("*.json")).stem


def test_an_account_asks_for_its_replies_once_per_while(sandbox):
    first = _filed(sandbox)
    assert feedback.replies_for("a_b_com_1", now=1000.0) == []
    (sandbox / "replies").mkdir()
    (sandbox / "replies" / "a_b_com_1.json").write_text(
        json.dumps([{"id": first, "text": "Fixed."}])
    )
    assert feedback.replies_for("a_b_com_1", now=1001.0) == []  # still held
    later = 1000.0 + feedback.REPLIES_TTL_S
    assert [r["text"] for r in feedback.replies_for("a_b_com_1", now=later)] == ["Fixed."]


def test_the_reply_command_files_it_and_says_the_push_did_not_go(
    sandbox, capsys, monkeypatch
):
    from argparse import Namespace

    from stocks import cli
    from stocks.notify import webpush

    monkeypatch.setattr(webpush, "configured", lambda: False)
    first = _filed(sandbox)
    cli.cmd_feedback_reply(Namespace(id=first, text="Fixed.", page=""))
    out = capsys.readouterr().out
    assert "filed for a_b_com_1" in out and "push: not sent" in out
    with pytest.raises(SystemExit):
        cli.cmd_feedback_reply(Namespace(id="nope", text="x", page=""))

    cli.cmd_feedback(Namespace(kind=[], user=""))
    assert f"id {first}" in capsys.readouterr().out



# ------------------------------------------- ratings expire with the chat


def _kept(sandbox, stamp: str, kind: str, rid: str = "abcdef"):
    sandbox.mkdir(parents=True, exist_ok=True)
    p = sandbox / f"{stamp}-{rid}.json"
    p.write_text(json.dumps({"ts": stamp, "kind": kind, "text": "q"}))
    return p


_NOW = 1_800_000_000.0  # 2027-01-15
_OLD = "2026-11-01T10-00-00Z"  # 75 days before _NOW
_NEW = "2027-01-10T10-00-00Z"  # 5 days before


def test_old_ratings_expire_and_nothing_else_does(sandbox):
    old_rating = _kept(sandbox, _OLD, "rating", "aaaaaa")
    new_rating = _kept(sandbox, _NEW, "rating", "bbbbbb")
    old_bug = _kept(sandbox, _OLD, "bug", "cccccc")
    old_stars = _kept(sandbox, _OLD, "app_rating", "dddddd")
    old_thread = _kept(sandbox, _OLD, "thread_rating", "eeeeee")
    gone = feedback.expire_ratings(30, now=_NOW)
    assert gone == [f"{_OLD}-aaaaaa", f"{_OLD}-eeeeee"]
    assert not old_thread.exists()
    assert not old_rating.exists()
    assert new_rating.exists() and old_bug.exists() and old_stars.exists()


def test_a_dry_run_names_them_and_deletes_nothing(sandbox):
    old_rating = _kept(sandbox, _OLD, "rating")
    assert feedback.expire_ratings(30, dry_run=True, now=_NOW) == [
        f"{_OLD}-abcdef"]
    assert old_rating.exists()


def test_a_bucket_only_rating_is_deleted_in_the_bucket(sandbox, monkeypatch):
    bucket = {
        f"data/feedback/{_OLD}-eeeeee.json": json.dumps(
            {"kind": "rating"}).encode(),
        f"data/feedback/{_OLD}-ffffff.json": json.dumps(
            {"kind": "idea"}).encode(),
        f"data/feedback/replies/{_OLD}-gggggg.json": b'{"kind": "rating"}',
    }
    monkeypatch.setattr(
        storage, "list_keys",
        lambda prefix="": sorted(k for k in bucket if k.startswith(prefix)))
    monkeypatch.setattr(storage, "read_key", bucket.get)
    monkeypatch.setattr(storage, "delete_key", bucket.pop)
    assert feedback.expire_ratings(30, now=_NOW) == [f"{_OLD}-eeeeee"]
    assert sorted(bucket) == [f"data/feedback/{_OLD}-ffffff.json",
                              f"data/feedback/replies/{_OLD}-gggggg.json"]


def test_a_name_without_a_stamp_is_never_guessed_at(sandbox):
    sandbox.mkdir(parents=True)
    odd = sandbox / "notes.json"
    odd.write_text('{"kind": "rating"}')
    assert feedback.expire_ratings(0, now=_NOW) == []
    assert odd.exists()


def test_the_expire_command_says_what_it_would_delete(sandbox, capsys):
    from argparse import Namespace

    from stocks import cli

    _kept(sandbox, "2020-01-01T00-00-00Z", "rating")
    cli.cmd_feedback_expire(Namespace(days=None, dry_run=True))
    out = capsys.readouterr().out
    assert "2020-01-01T00-00-00Z-abcdef" in out
    assert "would delete 1 rating(s) older than 30 days" in out
    assert list(sandbox.iterdir())
