"""Every request line names the book version it read.

A user's book is a file the bucket restores and the requests read. When the
two disagree (a fix pushed to the bucket, a stale local copy) the request
lines are what say which one a request saw, so each one carries `book`:
the file's mtime and size, and nothing that names the account.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from stocks import accounts, obs
from stocks.api.app import app as fastapi_app

EMAIL = "holder@example.com"


@pytest.fixture
def book(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist: []\n")
    paths.db.write_bytes(b"x" * 4096)
    os.utime(paths.db, (1_765_000_000.0, 1_765_000_000.0))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    return paths


@pytest.fixture
def bound(monkeypatch):
    """What `_bind_user` binds around each request, in order."""
    seen: list[dict] = []

    @contextmanager
    def context(**fields):
        seen.append(fields)
        yield

    monkeypatch.setattr(obs, "context", context)
    return seen


def test_signed_in_request_binds_the_book_version(book, bound, sign_in):
    client = sign_in(TestClient(fastapi_app), EMAIL)
    client.get("/v1/watchlist")
    [fields] = [f for f in bound if "book" in f]
    assert fields["book"] == "1765000000:4096"
    assert "holder" not in fields["book"]


def test_anonymous_request_binds_no_book(bound):
    TestClient(fastapi_app).get("/v1/watchlist")
    [fields] = bound
    assert fields["book"] is None
