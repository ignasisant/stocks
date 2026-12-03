"""`POST /v1/client-error`: a browser error becomes one masked log line."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from stocks.api.app import app as fastapi_app
from stocks.api.routes import client_error as route


@pytest.fixture(autouse=True)
def _fresh_limiter():
    from stocks import ratelimit

    ratelimit._events.clear()
    yield
    ratelimit._events.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


def _logged(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", "") == "client.error"]


def test_a_guest_error_is_logged_once_and_answered_204(client, caplog):
    caplog.set_level(logging.WARNING)
    response = client.post(
        "/v1/client-error",
        json={
            "kind": "render",
            "name": "TypeError",
            "message": "Cannot read properties of undefined (reading 'price')",
            "where": "ticker?symbol=AAPL&tab=fees",
            "src": "https://x.run.app/next-assets/ticker-AbC1.js:3:1840",
            "stack": "at q (https://x.run.app/next-assets/ticker-AbC1.js?v=1:3:1840)",
            "component": "at Fees\nat Ticker",
        },
        headers={"user-agent": "Mozilla/5.0 (iPhone) CriOS/120 Safari/604.1"},
    )
    assert response.status_code == 204
    [record] = _logged(caplog)
    assert record.levelno == logging.WARNING
    assert record.kind == "render"
    assert record.exc == "TypeError"
    assert record.error == "Cannot read properties of undefined (reading 'price')"
    assert record.src.endswith("ticker-AbC1.js:3:1840")
    assert "?v=1" not in record.stack_trace
    assert "at Fees" in record.stack_trace
    assert record.ua == "chrome/ios"


def test_values_in_the_message_are_masked():
    text = route.scrub_message(
        "no row for ana@example.com at 1234.56 in https://h/p?account=x#y, error #185"
    )
    assert "ana@example.com" not in text and "<email>" in text
    assert "1234.56" not in text and "9999.99" in text
    assert "account=x" not in text and "https://h/p" in text
    assert "#185" in text  # a React error code is not a reader's data


def test_a_flood_is_dropped_quietly(client, caplog):
    caplog.set_level(logging.WARNING)
    for _ in range(route.MAX_PER_HOUR + 5):
        response = client.post("/v1/client-error", json={"message": "loop"})
        assert response.status_code == 204
    assert len(_logged(caplog)) == route.MAX_PER_HOUR


def test_extra_fields_are_refused(client):
    response = client.post("/v1/client-error", json={"message": "x", "book": [1]})
    assert response.status_code == 422


# OBS-08: the server's revision says which server answered, not which code
# threw. A tab opened before a deploy runs the old bundle against the new
# revision, so each report names its bundle and the line says if it is stale.


def test_a_report_names_its_bundle_and_whether_it_is_the_one_served(
    client, caplog, monkeypatch
):
    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(route, "served_bundle", lambda: "app-NEW1.js")
    for bundle in ("app-NEW1.js", "app-OLD1.js"):
        client.post("/v1/client-error", json={"message": bundle, "bundle": bundle})
    current, old = _logged(caplog)
    assert (current.bundle, current.stale_bundle) == ("app-NEW1.js", False)
    assert (old.bundle, old.stale_bundle) == ("app-OLD1.js", True)


def test_a_report_without_a_bundle_says_nothing_about_staleness(client, caplog):
    caplog.set_level(logging.WARNING)
    client.post("/v1/client-error", json={"message": "x"})
    [record] = _logged(caplog)
    assert record.bundle is None and record.stale_bundle is None


def test_a_bundle_that_is_not_a_file_name_is_not_logged(client, caplog):
    caplog.set_level(logging.WARNING)
    client.post("/v1/client-error", json={"message": "x", "bundle": "<script>a b"})
    [record] = _logged(caplog)
    assert record.bundle is None


def test_the_served_bundle_is_the_builds_entry():
    import json

    manifest = json.loads(route._MANIFEST.read_text())
    assert route.served_bundle() == manifest["index.html"]["file"].rsplit("/", 1)[-1]
    assert route.served_bundle().endswith(".js")
