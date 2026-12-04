from __future__ import annotations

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
