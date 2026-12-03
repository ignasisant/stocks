"""The OpenAPI document says how to get in and what a refusal looks like
(API-07): the facts a client codes against that FastAPI cannot derive."""

from __future__ import annotations

import json

import pytest

from stocks import session
from stocks.api.app import app

DOC = app.openapi()
OPS = [
    (path, method, op)
    for path, item in DOC["paths"].items()
    for method, op in item.items()
]


def test_both_ways_in_are_schemes():
    schemes = DOC["components"]["securitySchemes"]
    assert schemes["session"] == {
        **schemes["session"], "type": "apiKey", "in": "cookie", "name": session.COOKIE,
    }
    assert schemes["token"]["type"] == "http"
    assert schemes["token"]["scheme"] == "bearer"


@pytest.mark.parametrize(("path", "method", "needs"), [
    # A read takes either; the write beside it a session only.
    ("/v1/plan", "get", [{"session": []}, {"token": []}]),
    ("/v1/plan", "put", [{"session": []}]),
    ("/v1/watchlist", "post", [{"session": []}]),
    # Read before signing in, so nothing is required.
    ("/v1/me", "get", [{}, {"session": []}, {"token": []}]),
])
def test_each_operation_names_what_it_takes(path, method, needs):
    assert DOC["paths"][path][method]["security"] == needs


def test_a_public_route_requires_nothing():
    assert "security" not in DOC["paths"]["/v1/i18n/{lang}"]["get"]


def test_no_write_is_documented_as_open_to_the_token():
    # Every write refuses a bearer (`deps.writer`, `_admitted`, `sender`…),
    # visitor-open ones included; a client that read the token off one would
    # meet a 403.
    for path, method, op in OPS:
        if method != "get":
            assert {"token": []} not in op.get("security", []), (method, path)


def test_a_token_on_a_documented_write_is_refused(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("API_TOKEN", "t")
    client = TestClient(app, raise_server_exceptions=False)
    for path in ("/v1/feedback/rating", "/v1/chat/screenshots/events"):
        answer = client.post(path, json={}, headers={"Authorization": "Bearer t"})
        assert answer.status_code in (401, 403), (path, answer.status_code)


def test_every_operation_documents_the_error_envelope():
    ref = {"$ref": "#/components/schemas/Error"}
    for path, method, op in OPS:
        responses = op["responses"]
        assert {"4XX", "5XX"} <= set(responses), (method, path)
        for status, answer in responses.items():
            if status[0] in "45":
                assert answer["content"]["application/json"]["schema"] == ref, (
                    method, path, status,
                )


def test_the_documented_envelope_is_the_one_the_api_sends(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("API_TOKEN", "t")
    body = TestClient(app).get("/v1/no-such-route").json()
    schema = DOC["components"]["schemas"]["Error"]
    assert set(schema["required"]) <= set(body)
    assert set(body) <= set(schema["properties"])
    assert set(body["error"]) == set(schema["properties"]["error"]["properties"])


def test_every_reference_resolves():
    text = json.dumps(DOC)
    schemas = DOC["components"]["schemas"]
    for name in {
        part.split('"')[0] for part in text.split('"#/components/schemas/')[1:]
    }:
        assert name in schemas, name


def test_no_schema_name_is_a_module_path():
    # Two response models sharing a class name come out as
    # `stocks__api__routes__x__Name`, which every generated client then spells.
    assert [n for n in DOC["components"]["schemas"] if n.startswith("stocks__")] == []


def test_the_description_owns_up_to_the_writes():
    assert "Read-only" not in DOC["info"]["description"]
