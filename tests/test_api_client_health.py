"""`POST /v1/client-health`: freezes, tab health and failed calls become log lines."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from stocks.api.app import app as fastapi_app
from stocks.api.routes import client_health as route


@pytest.fixture(autouse=True)
def _fresh_limiter():
    from stocks import ratelimit

    ratelimit._events.clear()
    yield
    ratelimit._events.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


def _by_event(caplog) -> dict[str, list[logging.LogRecord]]:
    out: dict[str, list[logging.LogRecord]] = {}
    for r in caplog.records:
        name = getattr(r, "event", "")
        if name.startswith("client.") and name != "client.error":
            out.setdefault(name, []).append(r)
    return out


def test_a_guest_batch_is_logged_per_entry(client, caplog):
    caplog.set_level(logging.INFO)
    response = client.post(
        "/v1/client-health",
        json={
            "bundle": "app-D9hJOWqq.js",
            "events": [
                {
                    "kind": "freeze",
                    "where": "portfolio",
                    "ms": 2310.6,
                    "blocking_ms": 2260,
                    "scripts": ["event-listener → sort (1900ms)"],
                    "dom_nodes": 14000,
                    "heap_mb": 180,
                },
                {
                    "kind": "session",
                    "where": "home",
                    "milestone_min": 30,
                    "visible_ms": 1_500_000,
                    "heap_mb": 310,
                    "long_frames": 4,
                    "freezes": 1,
                },
                {
                    "kind": "request",
                    "where": "ticker",
                    "path": "/v1/ticker/AAPL1234567/fees?account=ana@x.com",
                    "ms": 31000,
                    "outcome": "timeout",
                },
            ],
        },
        headers={"user-agent": "Mozilla/5.0 (iPhone) CriOS/120 Safari/604.1"},
    )
    assert response.status_code == 204
    logged = _by_event(caplog)
    freeze = logged["client.freeze"][0]
    assert freeze.duration_ms == 2311
    assert freeze.where == "portfolio"
    assert freeze.heap_mb == 180
    assert freeze.bundle == "app-D9hJOWqq.js"
    assert freeze.ua == "chrome/ios"
    assert not hasattr(freeze, "cores")
    session = logged["client.session"][0]
    assert (session.milestone_min, session.heap_mb, session.freezes) == (30, 310, 1)
    request = logged["client.request"][0]
    assert request.outcome == "timeout"
    # No query, no id: the route, not the reader's ticker or account.
    assert request.path == "/v1/ticker/:id/fees"
    assert "ana@x.com" not in str(request.__dict__)


def test_an_unknown_field_or_kind_is_refused(client):
    bad = {"events": [{"kind": "freeze", "ms": 1500, "email": "a@b.co"}]}
    assert client.post("/v1/client-health", json=bad).status_code == 422
    other = {"events": [{"kind": "keystroke", "ms": 1}]}
    assert client.post("/v1/client-health", json=other).status_code == 422


def test_a_batch_is_capped(client):
    one = {"kind": "freeze", "ms": 1200}
    full = client.post(
        "/v1/client-health", json={"events": [one] * route.MAX_BATCH}
    )
    over = client.post(
        "/v1/client-health", json={"events": [one] * (route.MAX_BATCH + 1)}
    )
    assert (full.status_code, over.status_code) == (204, 422)


def test_a_flood_is_dropped_quietly(client, caplog):
    caplog.set_level(logging.INFO)
    one = {"events": [{"kind": "freeze", "ms": 1200}]}
    for _ in range(route.MAX_PER_HOUR + 5):
        assert client.post("/v1/client-health", json=one).status_code == 204
    assert len(_by_event(caplog)["client.freeze"]) == route.MAX_PER_HOUR
