"""Per-account walls on the calls a loop would make expensive (API-06).

The per-client limit in front of the API knows an address, not an account,
and not what a call costs: an import mapped by a model, the account zipped,
a card written, a push sent. Each of these spends its own per-account budget
and says how much is left.
"""

# Fixtures come in by import, and a fixture named as a parameter reads to
# ruff as redefining the import.
# ruff: noqa: F811

from __future__ import annotations

import pytest

from stocks import ratelimit

from .test_api_account import (  # noqa: F401 — fixtures
    EMAIL,
    account,
    client,
    no_bucket,
    signed_in,
    token,
)

WALLS = [
    ("post", "/v1/import/preview", "import", 30),
    ("post", "/v1/import/commit", "import", 30),
    ("get", "/v1/account/export", "export", 6),
    ("post", "/v1/daily", "card", 20),
    ("post", "/v1/today", "card", 20),
    ("post", "/v1/sectors/tech/verdict", "verdict", 10),
    ("post", "/v1/push/test", "push_test", 5),
]


@pytest.fixture(autouse=True)
def _fresh_budgets():
    ratelimit._events.clear()
    yield
    ratelimit._events.clear()


@pytest.mark.parametrize(("method", "path", "scope", "most"), WALLS)
def test_a_loop_on_an_expensive_call_hits_a_wall_of_its_own(
    client, account, signed_in, method, path, scope, most
):
    key = f"{scope}::{account.root}"
    for _ in range(most):
        assert ratelimit.allow(key, max_events=most, window_s=3600)
    refused = getattr(signed_in, method)(path)
    assert refused.status_code == 429, refused.text
    assert int(refused.headers["Retry-After"]) >= 1
    assert refused.headers["X-RateLimit-Limit"] == str(most)
    assert refused.headers["X-RateLimit-Remaining"] == "0"
    assert int(refused.headers["X-RateLimit-Reset"]) >= 1


def test_the_budget_left_rides_on_every_answer(client, account, signed_in, monkeypatch):
    from stocks.notify import webpush

    monkeypatch.setattr(webpush, "row", lambda path, endpoint: {"lang": "en"})
    monkeypatch.setattr(webpush, "send", lambda path, row, message: 201)
    monkeypatch.setattr(webpush, "log", lambda *a, **k: None)
    body = {"endpoint": "https://push.example/abc"}
    left = [
        signed_in.post("/v1/push/test", json=body).headers["X-RateLimit-Remaining"]
        for _ in range(5)
    ]
    assert left == ["4", "3", "2", "1", "0"]
    assert signed_in.post("/v1/push/test", json=body).status_code == 429


def test_one_account_spending_its_budget_leaves_the_next_one_alone(
    client, account, signed_in
):
    for _ in range(6):
        ratelimit.allow("export::/somebody/else", max_events=6, window_s=3600)
    assert signed_in.get("/v1/account/export").status_code == 200
