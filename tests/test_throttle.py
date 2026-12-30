"""The per-client burst limit in front of the app."""

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from stocks import ratelimit
from stocks.web import server


@pytest.fixture(autouse=True)
def empty_counters():
    ratelimit._events.clear()
    yield
    ratelimit._events.clear()


@pytest.fixture
def client():
    async def stub(request):
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/{path:path}", stub)],
                    middleware=[Middleware(server.ClientThrottle)])
    return TestClient(app, base_url="https://mybrainstock.example")


def _request(headers=None, client=("10.0.0.1", 1234), path="/"):
    scope = {"type": "http", "method": "GET", "path": path, "client": client,
             "headers": [(k.lower().encode(), v.encode())
                         for k, v in (headers or {}).items()],
             "query_string": b"", "scheme": "https",
             "server": ("mybrainstock.example", 443)}
    return Request(scope)


# ------------------------------------------------------------------ the ip


def test_the_client_is_the_address_cloud_run_appended(monkeypatch):
    # Measured in prod (2026-12-02): Cloud Run's frontend appends the address
    # it was reached from and nothing of its own, so a caller that sends no
    # header arrives as one entry, and that entry is the caller.
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    r = _request({"x-forwarded-for": "203.0.113.7"})
    assert server.client_ip(r) == "203.0.113.7"


def test_a_forged_prefix_cannot_move_the_client(monkeypatch):
    # A caller writing its own X-Forwarded-For only adds entries to the left
    # of the one the frontend appended. In prod a fresh forged entry per
    # request walked straight past the 120/min guest budget while the same
    # burst without the header was cut at 120.
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    forged = _request({"x-forwarded-for": "198.51.100.1, 203.0.113.7"})
    assert server.client_ip(forged) == "203.0.113.7"
    forged = _request({"x-forwarded-for": "1.1.1.1, 2.2.2.2, 203.0.113.7"})
    assert server.client_ip(forged) == "203.0.113.7"


def test_two_proxies_are_configurable(monkeypatch):
    # A CDN in front of Cloud Run appends the caller, then Cloud Run appends
    # the CDN: the caller is the second entry from the right.
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    r = _request({"x-forwarded-for": "1.1.1.1, 203.0.113.7, 198.51.100.9"})
    assert server.client_ip(r) == "203.0.113.7"


def test_without_a_proxy_the_socket_peer_is_the_client(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "0")
    assert server.client_ip(_request()) == "10.0.0.1"
    forged = _request({"x-forwarded-for": "203.0.113.7"})
    assert server.client_ip(forged) == "10.0.0.1"


def test_a_short_header_falls_back_to_the_peer(monkeypatch):
    # Fewer entries than trusted hops: the header did not come through all of
    # our proxies, so none of it is theirs.
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    assert server.client_ip(_request({"x-forwarded-for": "203.0.113.7"})) == "10.0.0.1"


def test_a_nonsense_hop_count_does_not_break_the_read(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "not a number")
    r = _request({"x-forwarded-for": "198.51.100.1, 203.0.113.7"})
    assert server.client_ip(r) == "203.0.113.7"


def test_behind_cloudflare_the_client_is_the_visitor_it_names(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    for edge in ("172.68.10.20", "2400:cb00:12::1"):
        for visitor in ("203.0.113.7", "2001:db8::7"):
            r = _request({"x-forwarded-for": f"{visitor}, {edge}",
                          "cf-connecting-ip": visitor})
            assert server.client_ip(r) == visitor


def test_a_cloudflare_header_from_anywhere_else_is_ignored(monkeypatch):
    # The run.app URL answers without Cloudflare, so anyone can type both the
    # header and an edge address in front of the entry the frontend appends.
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    r = _request({"x-forwarded-for": "172.68.10.20, 203.0.113.7",
                  "cf-connecting-ip": "198.51.100.1"})
    assert server.client_ip(r) == "203.0.113.7"


def test_an_edge_that_names_nobody_is_counted_as_itself(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    edge = "172.68.10.20"
    for headers in ({}, {"cf-connecting-ip": ""}, {"cf-connecting-ip": "junk"}):
        r = _request({"x-forwarded-for": edge, **headers})
        assert server.client_ip(r) == edge


# ---------------------------------------------------------------- throttling


def _get(client, path="/", ip="203.0.113.7"):
    return client.get(path, headers={"x-forwarded-for": ip})


def test_a_normal_visit_is_never_touched(client):
    for _ in range(server.CLIENT_MAX_DOCS):
        assert _get(client).status_code == 200


def test_a_flood_is_turned_away_with_a_retry_after(client):
    for _ in range(server.CLIENT_MAX_DOCS):
        _get(client)
    r = _get(client)
    assert r.status_code == 429
    assert 1 <= int(r.headers["Retry-After"]) <= server.CLIENT_WINDOW_S
    assert r.headers["X-RateLimit-Limit"] == str(server.CLIENT_MAX_DOCS)
    assert r.headers["X-RateLimit-Remaining"] == "0"
    assert r.headers["X-RateLimit-Reset"] == r.headers["Retry-After"]


def test_one_flooder_does_not_lock_out_everyone_else(client):
    for _ in range(server.CLIENT_MAX_DOCS + 5):
        _get(client, ip="203.0.113.7")
    assert _get(client, ip="198.51.100.4").status_code == 200


def test_assets_are_not_metered(client):
    for _ in range(server.CLIENT_MAX_DOCS * 2):
        assert _get(client, path="/app/static/logo.png").status_code == 200


def test_probes_are_not_metered(client):
    for _ in range(server.CLIENT_MAX_DOCS * 2):
        assert _get(client, path="/livez").status_code == 200


def test_a_broken_limiter_lets_traffic_through(client, monkeypatch):
    # Fail open: a limiter refusing traffic because of its own bug is worse
    # than the flood it was added to stop.
    monkeypatch.setattr(ratelimit, "allow",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    assert _get(client).status_code == 200


def test_visitors_sharing_a_cloudflare_edge_do_not_share_a_budget(client):
    def visit(visitor):
        return client.get("/", headers={
            "x-forwarded-for": f"{visitor}, 172.68.10.20",
            "cf-connecting-ip": visitor})

    for _ in range(server.CLIENT_MAX_DOCS):
        visit("203.0.113.7")
    assert visit("203.0.113.7").status_code == 429
    assert visit("203.0.113.8").status_code == 200
