"""PERF-03: the scheduled work steps aside while a person's request runs."""

from __future__ import annotations

import contextvars
import threading
import time

import pytest
from fastapi.testclient import TestClient

from stocks import courtesy


@pytest.fixture(autouse=True)
def short_steps(monkeypatch):
    monkeypatch.setattr(courtesy, "STEP_S", 0.5)
    assert courtesy.busy() == 0


def test_a_step_with_nobody_waiting_is_free():
    with courtesy.allowance(5):
        assert courtesy.step() == 0.0


def test_a_step_outside_a_run_never_waits():
    with courtesy.serving():
        started = time.monotonic()
        assert courtesy.step() == 0.0
        assert time.monotonic() - started < 0.05


def test_a_step_waits_for_the_request_to_finish():
    answered = threading.Event()

    def request():
        with courtesy.serving():
            answered.wait()

    t = threading.Thread(target=request)
    t.start()
    while courtesy.busy() == 0:
        time.sleep(0.001)
    threading.Timer(0.15, answered.set).start()
    with courtesy.allowance(5) as left:
        waited = courtesy.step()
    t.join()
    assert 0.1 < waited < 0.45  # back as soon as it was answered, not at STEP_S
    assert left[0] == pytest.approx(5 - waited)


def test_one_step_is_bounded_and_the_run_allowance_runs_out():
    with courtesy.serving(), courtesy.allowance(0.7) as left:
        first = courtesy.step()
        second = courtesy.step()
        third = courtesy.step()
    assert first == pytest.approx(0.5, abs=0.1)
    assert second == pytest.approx(0.2, abs=0.1)
    assert third == 0.0 and left[0] == 0.0


def test_workers_share_the_run_allowance():
    with courtesy.serving(), courtesy.allowance(0.6) as left:
        ctx = contextvars.copy_context()
        waits: list[float] = []
        threads = [threading.Thread(target=lambda: waits.append(ctx.run(courtesy.step)))]
        threads.append(threading.Thread(
            target=lambda: waits.append(contextvars.copy_context().run(courtesy.step))))
        # The second copy is taken on its own thread, outside the run: free.
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert left[0] == pytest.approx(0.1, abs=0.1)
    assert sorted(waits)[0] == 0.0


def test_the_machinery_is_not_someone_waiting():
    for path in ("/api/v1/hold", "/api/v1/chat/runs/r1/hold",
                 "/api/v1/schedule/tick", "/api/v1/warm"):
        assert not courtesy.counts(path)
    for path in ("/api/v1/me", "/api/v1/i18n/es", "/api/v1/progress", "/"):
        assert courtesy.counts(path)


def test_the_service_counts_people_not_its_machinery(monkeypatch):
    from contextlib import contextmanager

    from stocks.api.app import app

    entered: list[int] = []

    @contextmanager
    def serving():
        entered.append(1)
        yield

    monkeypatch.setattr(courtesy, "serving", serving)
    client = TestClient(app)
    client.get("/v1/health")
    assert entered == [1]
    client.post("/v1/warm")  # refused (no token), but never counted
    assert entered == [1]


def test_the_tick_yields_between_runs(monkeypatch):
    """The tick opens an allowance and every run asks first."""
    from stocks.notify import schedule

    asked: list[bool] = []
    monkeypatch.setattr(schedule.courtesy, "step",
                        lambda: asked.append(courtesy._left.get() is not None) or 0.0)
    account = schedule.Account("a", None, {}, [("briefing", None), ("alerts", None)], 0)
    monkeypatch.setattr(schedule, "plan", lambda now: [account])
    monkeypatch.setattr(schedule, "_spends", lambda a, j: False)
    monkeypatch.setattr(schedule, "run", lambda a, j, d: "ok")
    with courtesy.allowance(1):
        out = schedule.tick()
    assert out["ran"] == 2
    assert asked == [True, True]
