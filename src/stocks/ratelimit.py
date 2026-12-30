"""Process-wide sliding-window rate limiter for expensive interactions.

The free LLM chain already has a per-account *daily* cap (engine.
spend_free_quota); this is the other half — burst protection. A script
posting a chat turn every 200ms would otherwise fan out into web searches,
routing calls and provider requests (spending real money on BYOK keys and
shared free-tier quota) as fast as the event loop allows.

In-memory on purpose: the app is a single Cloud Run container (the storage
consistency model already assumes that), so a process dict with a lock is
exact, free, and needs no schema. A restart forgets the counters, which for
burst control is fine.
"""

from __future__ import annotations

import ipaddress
import os
import threading
import time
from collections import deque
from collections.abc import Mapping
from typing import Protocol

_lock = threading.Lock()
_events: dict[str, deque[float]] = {}

# One chat turn every few seconds sustained, with room for a quick exchange.
CHAT_MAX_TURNS = 20
CHAT_WINDOW_S = 300


def allow(key: str, *, max_events: int = CHAT_MAX_TURNS,
          window_s: float = CHAT_WINDOW_S) -> bool:
    """Record one event for `key`; False when the window is already full.

    `key` scopes the limit — use something account-stable (the user's data
    dir), not a session id, so reconnecting doesn't reset it.
    """
    now = time.monotonic()
    with _lock:
        q = _events.setdefault(key, deque())
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= max_events:
            return False
        q.append(now)
        return True


def retry_after(key: str, *, window_s: float = CHAT_WINDOW_S) -> int:
    """Seconds until the oldest event for `key` leaves the window (>= 0)."""
    now = time.monotonic()
    with _lock:
        q = _events.get(key)
        if not q:
            return 0
        return max(0, round(window_s - (now - q[0])))



def remaining(key: str, *, max_events: int = CHAT_MAX_TURNS,
              window_s: float = CHAT_WINDOW_S) -> int:
    """Events `key` may still spend in the current window (>= 0)."""
    now = time.monotonic()
    with _lock:
        q = _events.get(key) or ()
        return max(0, max_events - sum(1 for t in q if now - t <= window_s))

# ------------------------------------------------------------ who is knocking
# Here rather than in `web/server.py`, which is where it grew, because the API
# needs the same answer for its one unauthenticated write (`POST /v1/feedback`
# from a guest) and cannot import the server that mounts it. `server.client_ip`
# re-exports this, so there is still one definition of the word.

# How many proxies sit in front of this process, each appending the address it
# was reached from to X-Forwarded-For. Cloud Run's frontend is one, and it
# appends the caller and nothing of its own (measured in prod, 2026-12-02), so
# the client is the last entry. With no proxy at all it is the socket peer.
# Leave it at 1 with Cloudflare in front too: `client_ip` recognises
# Cloudflare by its address, because the run.app URL stays reachable without it
# and one hop count cannot be right for both roads.
TRUSTED_PROXY_HOPS = 1

# Cloudflare's published edge ranges (https://www.cloudflare.com/ips/, read
# 2026-12-30). A range missing here only costs precision: its visitors share
# the edge's address, as they would with no Cloudflare handling at all.
_CLOUDFLARE = tuple(ipaddress.ip_network(net) for net in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
    "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20",
    "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17",
    "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13",
    "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
    "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
))


class _Peer(Protocol):
    # A property, not an attribute: Starlette's peer is a NamedTuple, whose
    # fields are read-only, and a Protocol asking for a writable one excludes
    # exactly the type it was written to describe.
    @property
    def host(self) -> str: ...


class _Addressed(Protocol):
    """The part of a request this needs — headers and a peer.

    Structural rather than `starlette.requests.Request` so this module keeps
    importing nothing: both front ends hand it the real thing.

    Read-only members, and typed rather than `object`: a Protocol that declares
    a plain attribute demands one that can be *written*, which Starlette's own
    `Request.client` (a property) is not — so the real request stopped matching
    the shape describing it.
    """

    # `Mapping`, not a hand-written shape: Starlette's `Headers` *is* one, and
    # spelling its `get` out by hand only invents a signature to disagree with.
    @property
    def headers(self) -> Mapping[str, str]: ...

    @property
    def client(self) -> _Peer | None: ...


def _trusted_hops() -> int:
    try:
        return max(0, int(os.environ.get("TRUSTED_PROXY_HOPS", TRUSTED_PROXY_HOPS)))
    except ValueError:
        return TRUSTED_PROXY_HOPS


def _is_cloudflare(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in net for net in _CLOUDFLARE)


def _visitor(request: _Addressed) -> str | None:
    """Who Cloudflare says it is speaking for, or None when that is no address."""
    try:
        return str(ipaddress.ip_address(
            request.headers.get("cf-connecting-ip", "").strip()))
    except ValueError:
        return None


def client_ip(request: _Addressed) -> str:
    """The caller's address as far as it can be trusted.

    X-Forwarded-For is client-supplied up to the first proxy that appends to
    it, so only the entries our own infrastructure wrote mean anything: with
    one trusted hop, the last entry is what Cloud Run's frontend saw.
    Everything to the left of that a client can write itself. Not the socket
    peer either when a header is there: uvicorn runs with --proxy-headers, and
    its peer is the header's leftmost entry, the one a client chooses.

    When that trusted entry is a Cloudflare edge, the visitor is in
    CF-Connecting-IP, which Cloudflare overwrites on every request. From any
    other address the header is something the client typed, and is ignored.

    A determined attacker still has as many "addresses" as it has real ones,
    which is why this is a speed bump in front of the account-level limits,
    not the thing keeping anyone honest.
    """
    parts = [
        p.strip()
        for p in request.headers.get("x-forwarded-for", "").split(",")
        if p.strip()
    ]
    hops = _trusted_hops()
    if hops and len(parts) >= hops:
        seen = parts[-hops]
        return (_visitor(request) or seen) if _is_cloudflare(seen) else seen
    return request.client.host if request.client else "unknown"
