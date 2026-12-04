"""Erasing an account, exporting it, and filing feedback.

Small routers with one thing in common: each is a call that a bearer token
must never reach. A token names nobody and any holder can name any account,
so a token that could call these could erase every book on the deployment,
download a stranger's or file text against one.

What each *does* belongs to the modules underneath — `auth.delete_account`,
`web/exports.py`, `web/feedback.py` — and is tested with them. What is tested
here is the binding: the confirmation an irreversible action demands, and that
nothing happens on the way to a refusal.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api.app import app as fastapi_app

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
def no_bucket(monkeypatch):
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    monkeypatch.setattr("stocks.storage.enabled", lambda: False)


@pytest.fixture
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


@pytest.fixture
def signed_in(client, sign_in):
    """A browser session for EMAIL — what a write needs, since a token cannot."""
    return sign_in(client, EMAIL)


def prefs_of(account) -> dict:
    return json.loads(account.prefs.read_text())


# ------------------------------------------------------------------ erasure


def test_erasing_needs_the_address_typed_back(client, account, signed_in):
    """A mistyped confirmation is a 422 and nothing is removed — the point of
    the confirmation is that this cannot happen by accident."""
    response = signed_in.request(
        "DELETE", "/v1/account", json={"confirm": "someone@else.com"}
    )
    assert response.status_code == 422
    assert account.watchlist.exists()


def test_erasing_removes_the_account(client, account, signed_in, monkeypatch):
    gone: list = []
    monkeypatch.setattr(
        "stocks.api.routes.account.delete_account", lambda paths: gone.append(paths.root)
    )
    response = signed_in.request("DELETE", "/v1/account", json={"confirm": EMAIL})
    assert response.status_code == 200
    assert gone == [account.root]
    # The browser still holds the session cookie, so the client is told where
    # to go next rather than left signed in to an account that is not there.
    assert response.json()["sign_out"] == "/auth/logout"


def test_the_address_is_matched_case_insensitively(
    client, account, signed_in, monkeypatch
):
    monkeypatch.setattr("stocks.api.routes.account.delete_account", lambda paths: None)
    assert (
        signed_in.request(
            "DELETE", "/v1/account", json={"confirm": EMAIL.upper()}
        ).status_code
        == 200
    )


def test_a_refused_deletion_says_so_and_removes_nothing(
    client, account, signed_in, monkeypatch
):
    """`delete_account` refuses the owner and guest directories by raising.
    That is a 403 about what was asked, not a 500 about a crash."""

    def refuse(paths):
        raise ValueError("refusing to delete the owner or guest data")

    monkeypatch.setattr("stocks.api.routes.account.delete_account", refuse)
    response = signed_in.request("DELETE", "/v1/account", json={"confirm": EMAIL})
    assert response.status_code == 403
    assert account.watchlist.exists()


def test_a_token_cannot_erase_an_account(client, account):
    response = client.request(
        "DELETE",
        "/v1/account",
        params={"account": EMAIL},
        headers=AUTH,
        json={"confirm": EMAIL},
    )
    assert response.status_code == 403
    assert account.watchlist.exists()


# ------------------------------------------------------------------- invite


def test_the_invite_link_is_made_once_and_kept(signed_in, account):
    first = signed_in.post("/v1/invite")
    assert first.status_code == 200
    code = first.json()["code"]
    assert accounts.INVITE_RE.fullmatch(code)
    assert first.json()["path"] == f"/?src=inv-{code}"
    assert prefs_of(account)["invite_code"] == code
    # A link already sent keeps counting for its sender.
    assert signed_in.post("/v1/invite").json()["code"] == code
    # Nothing in it names the account.
    assert accounts.slug(EMAIL) not in first.json()["path"]


def test_a_token_gets_no_invite(client, account):
    response = client.post("/v1/invite", params={"account": EMAIL}, headers=AUTH)
    assert response.status_code == 403
    assert "invite_code" not in prefs_of(account)


def test_the_invite_code_is_not_a_setting(signed_in, account):
    response = signed_in.patch("/v1/prefs", json={"invite_code": "aaaaaaaaaa"})
    assert response.status_code == 422


# ------------------------------------------------------------------- export


def _bundle(response) -> zipfile.ZipFile:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="mybrainstock-account-'
    )
    return zipfile.ZipFile(io.BytesIO(response.content))


def test_the_export_bundles_what_the_account_holds_without_its_keys(
    client, account, signed_in
):
    """Every file the account has, as it is — except the settings, which go
    without the provider key typed in (and the dates around it): an export is
    a file people forward."""
    account.prefs.write_text(json.dumps({
        "currency": "EUR",
        "anthropic_key_enc": "gAAAAABn-not-for-export",
        "anthropic_key_saved_at": 1.0,
        "anthropic_key_first_at": 1.0,
        "notify_alerts": False,
    }))
    account.chat.write_text(json.dumps({"conversations": []}))
    account.learnings.write_text("[]")
    bundle = _bundle(signed_in.get("/v1/account/export"))
    assert bundle.namelist() == [
        "README.txt", "watchlist.yaml", "prefs.json", "chat.json", "chat_learnings.json",
    ]
    assert json.loads(bundle.read("prefs.json")) == {
        "currency": "EUR", "notify_alerts": False,
    }
    assert bundle.read("watchlist.yaml") == account.watchlist.read_bytes()
    assert bundle.read("chat.json") == account.chat.read_bytes()
    readme = bundle.read("README.txt").decode()
    assert "chat_learnings.json" in readme and "ledger.csv" not in readme


def test_the_export_carries_the_ledger_as_csv_not_as_a_database(
    client, account, signed_in
):
    from stocks.portfolio import ledger
    from stocks.portfolio.ledger import Transaction

    ledger.add(Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 2.0),
               path=account.db)
    bundle = _bundle(signed_in.get("/v1/account/export"))
    assert "ledger.csv" in bundle.namelist()
    assert "portfolio.db" not in bundle.namelist()
    [row] = csv.DictReader(io.StringIO(bundle.read("ledger.csv").decode()))
    assert (row["ticker"], row["action"], row["quantity"]) == ("AAPL", "buy", "10.0")
    assert "amount_eur" in row


def test_a_token_cannot_export_an_account(client, account):
    response = client.get("/v1/account/export", params={"account": EMAIL}, headers=AUTH)
    assert response.status_code == 403


def test_every_user_file_is_bundled_or_deliberately_left_out(account):
    """A file the app starts keeping for an account has to be in the export
    or named in `NOT_BUNDLED` with its reason — never silently missing."""
    from stocks.chat import memory
    from stocks.web import exports

    assert set(exports.bundled(account)) | exports.NOT_BUNDLED == set(accounts.USER_FILES)
    assert "devices.json" in exports.bundled(account)
    assert exports.NOT_BUNDLED == {"portfolio.db", memory.FILE, "push.json"}


# ----------------------------------------------------------------- feedback


def test_feedback_is_stored_against_this_account(
    client, account, signed_in, monkeypatch
):
    filed: list = []
    monkeypatch.setattr(
        "stocks.web.feedback.submit",
        lambda text, kind, page="", shot=None, sender=None, lang="": filed.append(
            (text, kind, page, sender, lang)
        ),
    )
    response = signed_in.post(
        "/v1/feedback",
        json={"text": "the chart is wrong", "kind": "bug", "page": "portfolio",
              "lang": "es"},
    )
    assert response.status_code == 201
    text, kind, page, sender, lang = filed[0]
    assert (text, kind, page, lang) == ("the chart is wrong", "bug", "portfolio", "es")
    # The account, not "guest": the sender is whoever the request signed in as.
    assert sender == account.root.name


def test_an_unreadable_screenshot_is_refused_not_stored(
    client, account, signed_in, monkeypatch
):
    monkeypatch.setattr(
        "stocks.web.feedback.submit",
        lambda *a, **k: pytest.fail("nothing should be stored"),
    )
    assert (
        signed_in.post(
            "/v1/feedback", json={"text": "hi", "shot": "not base64!!"}
        ).status_code
        == 422
    )


def test_a_screenshot_that_is_not_a_jpeg_is_refused(
    client, account, signed_in, monkeypatch
):
    import base64

    monkeypatch.setattr(
        "stocks.web.feedback.submit",
        lambda *a, **k: pytest.fail("nothing should be stored"),
    )
    html = base64.b64encode(b"<html><script>alert(1)</script>").decode()
    response = signed_in.post("/v1/feedback", json={"text": "hi", "shot": html})
    assert response.status_code == 422


def test_a_report_keeps_the_statement_it_was_sent_with(
    client, account, signed_in, monkeypatch
):
    """The chat's "report a problem" on an import: the file goes to the
    encrypted fifteen-day store under this account, and the comment names it
    so `stocks imports fetch` finds it."""
    import base64

    kept: list = []
    filed: list = []
    monkeypatch.setattr(
        "stocks.portfolio.failed_files.keep",
        lambda user, filename, data: kept.append((user, filename, data))
        or f"{user}/20261124T100000Z-0123456789abcdef.csv.enc",
    )
    monkeypatch.setattr(
        "stocks.web.feedback.submit",
        lambda *a, **k: filed.append(k),
    )
    response = signed_in.post(
        "/v1/feedback",
        json={
            "text": "the quantities are wrong",
            "kind": "bug",
            "page": "chat/import?platform=llm",
            "statement": {
                "filename": "finizens.csv",
                "content": base64.b64encode(b"date,isin\n").decode(),
            },
        },
    )
    assert response.status_code == 201
    assert response.json()["statement"] is True
    assert kept == [(account.root.name, "finizens.csv", b"date,isin\n")]
    assert filed[0]["statement"].startswith(f"{account.root.name}/")


def test_a_statement_that_could_not_be_kept_is_said_not_sent(
    client, account, signed_in, monkeypatch
):
    """No key, too big, a test account: the comment still goes, and the answer
    does not pretend the file went with it."""
    import base64

    filed: list = []
    monkeypatch.setattr("stocks.portfolio.failed_files.keep", lambda *a: None)
    monkeypatch.setattr(
        "stocks.web.feedback.submit", lambda *a, **k: filed.append(k)
    )
    response = signed_in.post(
        "/v1/feedback",
        json={
            "text": "wrong",
            "statement": {
                "filename": "a.csv",
                "content": base64.b64encode(b"x").decode(),
            },
        },
    )
    assert response.status_code == 201
    assert response.json()["statement"] is False
    assert "statement" not in filed[0]


def test_a_statement_that_is_not_base64_is_refused(
    client, account, signed_in, monkeypatch
):
    monkeypatch.setattr(
        "stocks.web.feedback.submit",
        lambda *a, **k: pytest.fail("nothing should be stored"),
    )
    response = signed_in.post(
        "/v1/feedback",
        json={"text": "hi", "statement": {"filename": "a.csv", "content": "no!!"}},
    )
    assert response.status_code == 422


def test_a_statement_already_kept_is_linked_not_sent_again(
    client, account, signed_in, monkeypatch
):
    """A read that failed kept the file already: the dialog asks by digest,
    and the report names that copy with no upload."""
    digest = "0123456789abcdef"
    file_id = f"{account.root.name}/20261124T100000Z-{digest}.csv.enc"
    filed: list = []
    monkeypatch.setattr(
        "stocks.portfolio.failed_files.held",
        lambda user, d: file_id if (user, d) == (account.root.name, digest) else None,
    )
    monkeypatch.setattr(
        "stocks.portfolio.failed_files.keep",
        lambda *a: pytest.fail("a held file is not kept again"),
    )
    monkeypatch.setattr(
        "stocks.web.feedback.submit", lambda *a, **k: filed.append(k)
    )
    assert signed_in.get(f"/v1/feedback/statement/{digest}").json() == {"held": True}
    assert signed_in.get("/v1/feedback/statement/fedcba9876543210").json() == {
        "held": False
    }
    response = signed_in.post(
        "/v1/feedback", json={"text": "wrong", "statement_digest": digest}
    )
    assert response.status_code == 201
    assert response.json()["statement"] is True
    assert filed[0]["statement"] == file_id
    assert (
        signed_in.post(
            "/v1/feedback", json={"text": "x", "statement_digest": "../etc"}
        ).status_code
        == 422
    )


def test_a_guest_cannot_ask_after_a_statement(client, monkeypatch):
    monkeypatch.setattr(
        "stocks.portfolio.failed_files.held",
        lambda *a: pytest.fail("a guest's files are never looked up"),
    )
    # Not on the guest list: the gate turns a visitor away before the route.
    assert client.get("/v1/feedback/statement/0123456789abcdef").status_code == 401


def test_empty_feedback_is_not_a_submission(client, account, signed_in):
    assert signed_in.post("/v1/feedback", json={"text": ""}).status_code == 422


def test_an_app_rating_is_stored_against_this_account(
    client, account, signed_in, monkeypatch
):
    filed: list = []
    monkeypatch.setattr(
        "stocks.web.feedback.rate_app",
        lambda stars, text="", page="", sender=None, lang="": filed.append(
            (stars, text, page, sender, lang)
        ),
    )
    response = signed_in.post(
        "/v1/feedback/rating",
        json={"stars": 4, "text": "", "page": "home", "lang": "es"},
    )
    assert response.status_code == 201
    assert filed == [(4, "", "home", account.root.name, "es")]


@pytest.mark.parametrize("stars", [0, 6])
def test_an_app_rating_outside_one_to_five_is_refused(
    client, account, signed_in, stars
):
    response = signed_in.post("/v1/feedback/rating", json={"stars": stars})
    assert response.status_code == 422


def test_a_token_cannot_file_feedback_for_somebody_else(client, account):
    response = client.post(
        "/v1/feedback", params={"account": EMAIL}, headers=AUTH,
        json={"text": "hello"},
    )
    assert response.status_code == 403


def test_an_answer_to_what_this_account_sent_is_shown_once(
    client, account, signed_in, monkeypatch
):
    monkeypatch.setattr(
        "stocks.web.feedback.replies_for",
        lambda slug: [{"id": "f1", "about": "2026-11-10T09-00-00Z", "kind": "bug",
                       "text": "Fixed."}] if slug == account.root.name else [],
    )
    shown = signed_in.get("/v1/feedback/replies")
    assert shown.status_code == 200
    assert [(r["id"], r["text"]) for r in shown.json()] == [("f1", "Fixed.")]
    assert signed_in.post(
        "/v1/feedback/replies/seen", json={"ids": ["f1"]}
    ).status_code == 200
    assert signed_in.get("/v1/feedback/replies").json() == []
    assert prefs_of(account)["feedback_replies_seen"] == ["f1"]
    assert prefs_of(account)["currency"] == "EUR"  # the rest of the file kept


def test_a_token_is_shown_nobodys_answers(client, account):
    response = client.get(
        "/v1/feedback/replies", params={"account": EMAIL}, headers=AUTH
    )
    assert response.status_code == 403

