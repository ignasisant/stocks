from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backoffice import collect, server


def _snap(age_s: float) -> dict:
    built = datetime.now(UTC) - timedelta(seconds=age_s)
    return {"generated_at": built.isoformat(), "users": []}


@pytest.fixture
def started(monkeypatch) -> list[int]:
    """Refreshes started; the snapshot itself is never rebuilt here."""
    runs: list[int] = []
    monkeypatch.setattr(server.Refresh, "start", lambda self: runs.append(1) or True)
    return runs


def _client(tmp_path) -> TestClient:
    return TestClient(server.create(dist=tmp_path))


def test_a_fresh_snapshot_is_served_without_a_refresh(tmp_path, monkeypatch, started):
    monkeypatch.setattr(collect, "cached", lambda: _snap(30 * 60))
    res = _client(tmp_path).get("/api/snapshot")
    assert res.status_code == 200
    assert started == []


def test_an_hour_old_snapshot_is_served_and_refreshed(tmp_path, monkeypatch, started):
    data = _snap(collect.STALE_S + 60)
    monkeypatch.setattr(collect, "cached", lambda: data)
    res = _client(tmp_path).get("/api/snapshot")
    assert res.status_code == 200
    assert res.json()["generated_at"] == data["generated_at"]
    assert started == [1]


def test_a_failing_refresh_is_not_retried_on_every_read(tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "cached", lambda: _snap(2 * collect.STALE_S))
    runs: list[int] = []

    def fail(days, progress):
        runs.append(1)
        raise RuntimeError("gcloud signed out")

    monkeypatch.setattr(collect, "snapshot", fail)
    app = server.create(dist=tmp_path)
    client = TestClient(app)
    client.get("/api/snapshot")
    app.state.refresh._thread.join(timeout=5)
    client.get("/api/snapshot")
    client.get("/api/snapshot")
    assert runs == [1]
    assert "gcloud signed out" in client.get("/api/status").json()["error"]


def test_no_snapshot_starts_the_first_one(tmp_path, monkeypatch, started):
    monkeypatch.setattr(collect, "cached", lambda: None)
    assert _client(tmp_path).get("/api/snapshot").status_code == 404
    assert started == [1]


@pytest.mark.parametrize("data", [{}, {"generated_at": "not a date"}])
def test_a_snapshot_with_no_date_is_stale(data):
    assert collect.stale(data)


def test_a_message_is_marked_on_this_machine_and_on_screen(tmp_path, monkeypatch):
    from stocks.web import feedback

    fid = "2026-12-08T11-56-46Z-628f4f"
    note = {"id": fid, "kind": "idea", "text": "add banks", "status": "pending"}
    monkeypatch.setattr(collect, "SNAPSHOT_FILE", tmp_path / "snapshot.json")
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", tmp_path / "feedback")
    data = {**_snap(0), "users": [{"feedback": [note]}]}
    collect.SNAPSHOT_FILE.write_text(json.dumps(data))
    client = _client(tmp_path)

    where = f"/api/feedback/{fid}/status"
    assert client.post(where, json={"status": "doing"}).status_code == 200
    shown = client.get("/api/snapshot").json()["users"][0]["feedback"][0]
    assert shown["status"] == "doing"
    assert feedback.marks() == {fid: "doing"}

    assert client.post(where, json={"status": "someday"}).status_code == 422
    unknown = "/api/feedback/2026-01-01T00-00-00Z-aaaaaa/status"
    assert client.post(unknown, json={"status": "done"}).status_code == 404
    assert feedback.marks() == {fid: "doing"}


@pytest.fixture
def kept(tmp_path, monkeypatch) -> TestClient:
    """A client over a snapshot of two accounts and an empty follow-up file."""
    monkeypatch.setattr(collect, "SNAPSHOT_FILE", tmp_path / "snapshot.json")
    monkeypatch.setattr(collect, "FOLLOWUP_FILE", tmp_path / "followups.json")
    data = {**_snap(0), "users": [{"id": "ana"}, {"id": "leo"}]}
    collect.SNAPSHOT_FILE.write_text(json.dumps(data))
    return _client(tmp_path)


def _followup(client: TestClient, i: int = 0) -> dict | None:
    return client.get("/api/snapshot").json()["users"][i]["followup"]


def test_an_account_is_marked_handled_and_noted(kept):
    where = "/api/accounts/ana/followup"
    assert _followup(kept) is None
    assert kept.post(where, json={"handled": True}).status_code == 200
    at = _followup(kept)["handled"]
    assert datetime.fromisoformat(at)
    # The note does not touch the mark, nor the mark the note.
    kept.post(where, json={"note": "  le escribí  "})
    assert _followup(kept) == {"handled": at, "note": "le escribí"}
    kept.post(where, json={"handled": False})
    assert _followup(kept) == {"handled": "", "note": "le escribí"}
    kept.post(where, json={"note": ""})
    assert _followup(kept) is None
    assert _followup(kept, 1) is None


def test_a_followup_outlives_the_snapshot(kept):
    kept.post("/api/accounts/ana/followup", json={"handled": True})
    data = {**_snap(0), "users": [{"id": "ana", "chats": 3}]}
    collect.SNAPSHOT_FILE.write_text(json.dumps(data))
    assert _followup(kept)["handled"]


def test_a_followup_needs_a_known_account_and_a_short_note(kept):
    body = {"handled": True}
    assert kept.post("/api/accounts/eva/followup", json=body).status_code == 404
    long = {"note": "x" * (collect.NOTE_MAX + 1)}
    assert kept.post("/api/accounts/ana/followup", json=long).status_code == 422
    assert not collect.FOLLOWUP_FILE.exists()


def test_a_damaged_followup_file_is_not_written_over(kept):
    collect.FOLLOWUP_FILE.write_text('{"accounts": {"ana"')
    with pytest.raises(ValueError):
        collect.set_followup("ana", handled=True)
    assert collect.FOLLOWUP_FILE.read_text() == '{"accounts": {"ana"'


def test_the_news_are_read_up_to_a_moment(kept):
    assert kept.get("/api/snapshot").json()["seen"] == ""
    at = "2026-12-24T18:54:21+00:00"
    assert kept.post("/api/seen", json={"at": at}).status_code == 200
    assert kept.get("/api/snapshot").json()["seen"] == at
    assert kept.post("/api/seen", json={"at": "ayer"}).status_code == 422
    # Marking an account keeps it.
    kept.post("/api/accounts/ana/followup", json={"handled": True})
    assert kept.get("/api/snapshot").json()["seen"] == at
