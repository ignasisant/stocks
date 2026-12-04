"""The landing at a shared link's address stays out of the index.

Signed out, `/?share=<id>` and `/?to=<page>` answer with the landing (carrying
that link's card), so every shared answer and deep link was one more URL with
the landing's text on it for a search engine to weigh against `/` itself.
"""

from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.testclient import TestClient

from stocks import session
from stocks.web import landing_static, server, shares


@pytest.fixture
def anonymous(monkeypatch):
    landing_static.document.cache_clear()
    server._gzipped.cache_clear()
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "")
    monkeypatch.setattr(session, "signed_in_email", lambda cookies: None)
    stored = {"id": "AbCdEfGh123", "question": "¿Vendo NVDA?", "content": "Sí."}
    monkeypatch.setattr(
        shares, "load", lambda sid: stored if sid == stored["id"] else None
    )
    app = Starlette(
        routes=server.routes,
        middleware=[Middleware(server.SecurityHeaders), Middleware(server.LandingGate)],
    )
    return TestClient(app, base_url="https://mybrainstock.example")


@pytest.mark.parametrize(
    "url",
    [
        "/?share=AbCdEfGh123",  # a shared answer, with its card
        "/?share=missing1234",  # one that is gone: the bare landing
        "/?to=%2Fticker%3Fticker%3DNVDA",  # a ticker deep link, with its card
        "/?to=%2Fportfolio",  # a private page's address
    ],
)
def test_a_shared_link_shows_the_landing_but_is_not_indexed(anonymous, url):
    response = anonymous.get(url, headers={"User-Agent": "Googlebot/2.1"})
    assert response.status_code == 200
    assert 'rel="canonical"' in response.text
    assert response.headers.get("X-Robots-Tag") == "noindex"


def test_the_landing_itself_stays_indexable(anonymous):
    for url in ("/", "/es/", "/?utm_source=newsletter"):
        response = anonymous.get(url)
        assert response.status_code == 200
        assert "X-Robots-Tag" not in response.headers, url
