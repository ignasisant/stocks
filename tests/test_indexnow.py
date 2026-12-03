"""IndexNow: the key the site serves, and which sitemap URLs a push sends."""

import re

import pytest
from starlette.testclient import TestClient

from stocks.web import indexnow, seo, server

BASE = "https://mybrainstock.com"

SITEMAP = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    f"<url><loc>{BASE}/</loc><lastmod>2026-12-03</lastmod></url>"
    f"<url><loc>{BASE}/guides/old</loc><lastmod>2026-10-25</lastmod></url>"
    f"<url><loc>{BASE}/guides/new</loc><lastmod>2026-12-01</lastmod></url>"
    f"<url><loc>{BASE}/stocks/AAPL</loc></url>"
    "</urlset>"
)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "")
    return TestClient(server.app, base_url=BASE)


def test_the_key_is_what_the_protocol_accepts():
    # 8-128 characters of a-z, A-Z, 0-9 and dashes (indexnow.org/documentation).
    assert re.fullmatch(r"[A-Za-z0-9-]{8,128}", indexnow.KEY)
    assert indexnow.KEY_PATH == f"/{indexnow.KEY}.txt"


def test_the_site_serves_its_key_at_the_root(client):
    reply = client.get(indexnow.KEY_PATH)
    assert reply.status_code == 200
    assert reply.text == indexnow.KEY
    assert reply.headers["content-type"].startswith("text/plain")
    assert "noindex" not in reply.headers.get("x-robots-tag", "")


def test_a_search_crawler_may_fetch_the_key():
    # Bing checks the key file itself; a Disallow over it would fail the push.
    star = seo.robots_txt(BASE).split("User-agent: *", 1)[1]
    disallowed = [
        line.split(": ", 1)[1]
        for line in star.splitlines()
        if line.startswith("Disallow: ")
    ]
    assert not any(indexnow.KEY_PATH.startswith(p.rstrip("$")) for p in disallowed)


def test_changed_urls_keeps_what_moved_since_the_date():
    assert indexnow.changed_urls(SITEMAP, "2026-12-01") == [
        f"{BASE}/",
        f"{BASE}/guides/new",
        f"{BASE}/stocks/AAPL",
    ]


def test_changed_urls_without_a_date_is_the_whole_sitemap():
    assert len(indexnow.changed_urls(SITEMAP, None)) == 4


def test_payloads_name_the_key_and_only_this_host():
    urls = [f"{BASE}/", "https://elsewhere.example/x", f"{BASE}/guides/new"]
    (body,) = indexnow.payloads(BASE, urls)
    assert body == {
        "host": "mybrainstock.com",
        "key": indexnow.KEY,
        "keyLocation": f"{BASE}{indexnow.KEY_PATH}",
        "urlList": [f"{BASE}/", f"{BASE}/guides/new"],
    }


def test_payloads_split_at_the_protocol_ceiling():
    urls = [f"{BASE}/p{i}" for i in range(indexnow.MAX_URLS + 1)]
    sizes = [len(b["urlList"]) for b in indexnow.payloads(BASE, urls)]
    assert sizes == [indexnow.MAX_URLS, 1]


def test_nothing_changed_sends_nothing():
    assert indexnow.payloads(BASE, []) == []
