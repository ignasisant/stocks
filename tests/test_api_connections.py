"""Profile's list of connected apps, and its "Revoke".

A session's only, both of them: the list says which assistants can read a
book, and a bearer token can name any account. What a grant *is* — hashes,
rotation, reuse — is `test_connector_store.py`'s; here is the binding.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api.app import app as fastapi_app
from stocks.connector import store

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def account(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n")
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    return paths


def grant(email: str = EMAIL, kind: str = "cimd", name: str = "Claude") -> str:
    return store.ledger().issue(
        email=email, client_id="c", client_name=name, client_kind=kind,
        redirect_host="claude.ai",
    ).grant


def test_a_session_sees_its_own_connections(client, sign_in):
    mine = grant()
    grant(kind="dcr", name="Someone's script")
    grant("other@example.com")
    sign_in(client, EMAIL)
    body = client.get("/v1/connections").json()
    rows = {r["client_name"]: r for r in body["connections"]}
    assert set(rows) == {"Claude", "Someone's script"}
    assert rows["Claude"]["id"] == mine
    assert rows["Claude"]["verified"] is True
    assert rows["Someone's script"]["verified"] is False
    assert "token" not in json.dumps(body).lower()


def test_the_address_to_paste_is_null_while_the_connector_is_closed(client, sign_in):
    sign_in(client, EMAIL)
    assert client.get("/v1/connections").json()["url"] is None


def test_every_app_the_card_explains_gets_a_mark(client, sign_in, monkeypatch):
    from typing import get_args

    from stocks import loaders
    from stocks.api.routes.connections import App

    asked = {}

    def logo(app, domain):
        asked[app] = domain
        return f"/app/static/logos/brand-mcp-{app}.png" if domain else None

    monkeypatch.setattr(loaders, "app_logo", logo)
    sign_in(client, EMAIL)
    logos = client.get("/v1/connections").json()["logos"]
    assert set(logos) == set(get_args(App))
    assert logos["gemini"] == "/app/static/logos/brand-mcp-gemini.png"
    # "Other" is no brand: its chip draws no mark rather than someone's.
    assert asked["other"] is None and logos["other"] is None


def test_revoking_ends_the_connection(client, sign_in):
    gid = grant()
    sign_in(client, EMAIL)
    assert client.delete(f"/v1/connections/{gid}").status_code == 204
    assert client.get("/v1/connections").json()["connections"] == []


def test_somebody_elses_connection_is_not_found(client, sign_in):
    theirs = grant("other@example.com")
    sign_in(client, EMAIL)
    assert client.delete(f"/v1/connections/{theirs}").status_code == 404
    assert len(store.ledger().grants_for("other@example.com")) == 1


def test_a_malformed_id_never_reaches_the_ledger(client, sign_in):
    sign_in(client, EMAIL)
    assert client.delete("/v1/connections/..%2F..%2Fgrants").status_code in (404, 422)


@pytest.mark.parametrize("method, path", [
    ("GET", "/v1/connections"), ("DELETE", "/v1/connections/g_00"),
])
def test_a_token_can_neither_list_nor_revoke(client, method, path):
    r = client.request(method, path, params={"account": EMAIL}, headers=AUTH)
    assert r.status_code == 403


@pytest.mark.parametrize("method, path", [
    ("GET", "/v1/connections"), ("DELETE", "/v1/connections/g_00"),
])
def test_an_anonymous_caller_is_turned_away(client, method, path):
    assert client.request(method, path).status_code == 401


@pytest.fixture
def events(monkeypatch):
    from stocks import obs

    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(obs, "event", lambda name, **f: seen.append((name, f)))
    return seen


def test_the_first_read_names_where_the_reader_came_from(client, sign_in, events):
    """`connector.card` is the funnel's first step; a refresh is not a view."""
    grant()
    sign_in(client, EMAIL)
    client.get("/v1/connections", params={"from": "chat"})
    client.get("/v1/connections")
    cards = [f for name, f in events if name == "connector.card"]
    assert cards == [{"src": "chat", "connected": 1, "open": False}]


def test_a_source_outside_the_list_is_refused(client, sign_in):
    sign_in(client, EMAIL)
    assert client.get("/v1/connections", params={"from": "x"}).status_code == 422


def test_copying_the_address_is_noted(client, sign_in, events):
    sign_in(client, EMAIL)
    response = client.post("/v1/connections/copied", json={"what": "command"})
    assert response.status_code == 204
    assert ("connector.copy", {"what": "command", "app": "-"}) in events
    assert client.post("/v1/connections/copied", json={"what": "x"}).status_code == 422


def test_the_copy_names_the_app_the_card_explained(client, sign_in, events):
    sign_in(client, EMAIL)
    body = {"what": "command", "app": "codex"}
    assert client.post("/v1/connections/copied", json=body).status_code == 204
    assert ("connector.copy", {"what": "command", "app": "codex"}) in events
    body = {"what": "url", "app": "elsewhere"}
    assert client.post("/v1/connections/copied", json=body).status_code == 422


# ------------------------------------------------------------------- outcome


@pytest.fixture
def filed(monkeypatch):
    """What `feedback.submit` was handed, instead of a file on disk."""
    from stocks.web import feedback

    got: list[dict] = []
    monkeypatch.setattr(
        feedback, "submit",
        lambda text, kind, **kw: got.append({"text": text, "kind": kind, **kw}),
    )
    return got


def test_it_worked_is_logged_beside_the_connections_the_server_holds(
    client, sign_in, events, filed
):
    grant(name="Claude")
    sign_in(client, EMAIL)
    body = {"app": "claude", "worked": True, "src": "tour", "copied": True}
    assert client.post("/v1/connections/outcome", json=body).status_code == 204
    [said] = [f for name, f in events if name == "connector.outcome"]
    assert said["app"] == "claude" and said["worked"] is True
    assert said["reason"] == "-" and said["src"] == "tour" and said["copied"] is True
    assert said["grants"] == 1 and said["newest_app"] == "Claude"
    assert 0 <= said["newest_s"] < 60
    assert filed == []  # a yes is a log line, not a report


def test_it_did_not_work_is_filed_for_triage_and_the_note_never_logged(
    client, sign_in, events, filed
):
    sign_in(client, EMAIL)
    body = {"app": "chatgpt", "worked": False, "reason": "plan",
            "note": "No veo Complementos", "lang": "es"}
    assert client.post("/v1/connections/outcome", json=body).status_code == 204
    [said] = [f for name, f in events if name == "connector.outcome"]
    assert said["reason"] == "plan" and said["grants"] == 0
    assert said["newest_app"] == "-" and said["newest_s"] == -1
    assert said["note"] == len("No veo Complementos")
    assert "No veo" not in json.dumps(said)
    [report] = filed
    assert report["kind"] == "bug" and report["page"] == "connector:chatgpt"
    assert "No veo Complementos" in report["text"] and "(plan)" in report["text"]
    assert "grants=0" in report["text"] and report["lang"] == "es"


def test_a_no_without_a_reason_counts_as_other(client, sign_in, events, filed):
    sign_in(client, EMAIL)
    client.post("/v1/connections/outcome", json={"app": "codex", "worked": False})
    [said] = [f for name, f in events if name == "connector.outcome"]
    assert said["reason"] == "other"


@pytest.mark.parametrize("body", [
    {"app": "elsewhere", "worked": True},
    {"app": "claude", "worked": False, "reason": "because"},
    {"app": "claude", "worked": False, "note": "x" * 501},
    {"app": "claude", "worked": True, "src": "chat"},
])
def test_an_outcome_outside_the_card_is_refused(client, sign_in, body):
    sign_in(client, EMAIL)
    assert client.post("/v1/connections/outcome", json=body).status_code == 422


def test_a_token_cannot_answer_for_an_account(client):
    body = {"app": "claude", "worked": True}
    r = client.post("/v1/connections/outcome", json=body, params={"account": EMAIL},
                    headers=AUTH)
    assert r.status_code == 403
    assert client.post("/v1/connections/outcome", json=body).status_code == 401
