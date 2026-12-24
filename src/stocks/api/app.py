"""The ASGI application, and where it hangs off the server.

Mounted at `/api` by `stocks.web.server`, so every path below is reachable as
`/api/v1/…` on the same hostname the app answers on. Versioned from the first
commit: a client pinned to `/api/v1` must keep working while a `/api/v2` is
being shaped beside it.

The token gate is declared on the router that carries the data, not per route,
so a new endpoint is authenticated by default. `/health` sits outside it on
purpose — a probe has no token, and the answer tells nobody anything.
"""

from __future__ import annotations

import os
import re
import time
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, datetime
from urllib.error import URLError
from urllib.parse import urlsplit

import anyio.to_thread
import requests
from curl_cffi.requests import exceptions as curl
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from yfinance.exceptions import YFRateLimitError

from stocks import accounts, cache, courtesy, cpu_hold, loadtest, memstat, obs, storage
from stocks.api import (
    errors,
    guest,
    guestbook,
    holds,
    openapi_doc,
    scheduled,
    security,
    warm,
)
from stocks.api.routes import (
    account,
    bank,
    brief,
    calendar_feed,
    chat,
    chat_attach,
    chat_document,
    chat_memory,
    chat_screenshot,
    chat_voice,
    circle,
    client_error,
    client_health,
    comparables,
    connections,
    crypto,
    design,
    earnings,
    feedback,
    glance,
    guide,
    health,
    home,
    i18n,
    import_statement,
    invite,
    journal,
    launch,
    learn,
    market,
    me,
    onboarding,
    portfolio,
    prefs,
    progress,
    pulse,
    push,
    reference,
    review,
    search,
    sector,
    ticker,
    today,
    visit,
    vitals,
    watchlist,
    watchlist_edit,
)
from stocks.api.security import Caller, Who

MOUNT_PATH = "/api"
API_VERSION = "v1"

DESCRIPTION = """\
HTTP access to a MyBrainStock book: positions, totals, the ledger, time- and
money-weighted returns, the watchlist and live quotes to read, and the imports,
edits and settings the app itself writes with.

Two ways in. A browser signed into the app carries the session cookie and is
read as that account — `?account=` may only repeat its own address. A headless
job sends `Authorization: Bearer <token>` (`[api] token`, or `API_TOKEN`); that
token names nobody, so it has to pass `?account=`, and any holder of it can read
every account on the deployment.

Writes take a session only. Imports, preferences, watchlist edits, the chat
and the guide all write through this API — it is the app's one way into an
account — but every route that changes state answers a bearer token 403: the
token names nobody, and a change in somebody's name has to come from their own
signed-in browser.
"""


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """Boot work: logging, then the shared guest book.

    The guest book at boot rather than on the first anonymous request, so
    that no request path can write the guest directory — see `api.guestbook`.
    """
    # At boot: without it every event goes out through logging's last resort —
    # bare text, fields lost, yfinance's misses still at ERROR.
    obs.setup()
    # Every route here is sync, so each runs on anyio's default threadpool —
    # forty threads, shared with every sync dependency. On a cold instance a
    # dozen slow loaders took them all and `/me` or `/prefs`, which cost
    # nothing, queued behind for half a minute. More threads than that, within
    # what the instance's memory holds; an env override for a smaller box.
    anyio.to_thread.current_default_thread_limiter().total_tokens = THREADPOOL_TOKENS
    # Before anything can fetch: the mode swaps every upstream for fakes.
    if loadtest.active():
        loadtest.install()
    guestbook.provision()
    # The price memos for the accounts seen lately, on a thread of its own,
    # given the startup window to run in — see `api.warm`. Off unless the
    # deploy says otherwise.
    warm.start()
    yield


#: How many requests may be on the threadpool at once (see `_lifespan`).
THREADPOOL_TOKENS = int(os.environ.get("STOCKS_THREADPOOL_TOKENS", "64"))

#: The interactive docs and the schema list every route, guest-visible or
#: not, so a deployment does not publish them unless it opts in. Cloud Run sets
#: K_SERVICE on every instance; a local run keeps them.
_PUBLISH_DOCS = not os.environ.get("K_SERVICE") or os.environ.get(
    "STOCKS_API_DOCS", ""
).lower() in ("1", "true", "yes")

app = FastAPI(
    title="MyBrainStock API",
    version=API_VERSION,
    description=DESCRIPTION,
    docs_url="/docs" if _PUBLISH_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _PUBLISH_DOCS else None,
    lifespan=_lifespan,
)


# One error envelope for every 4xx/5xx, including the ones no route raises
# (unknown path, bad body, a bug): see `api/errors.py` and docs/API.md.
errors.install(app)


# ------------------------------------------------------ when the data is old
# A memo that answered with a salvaged entry — the source refused, the last
# good figure stood in — marks the request (`cache.STALE`), and the response
# says so in a header rather than in every schema: the shell reads it once
# and tells the reader how old the figures are, instead of passing them off
# as today's.
STALE_HEADER = "X-Data-Stale-Since"
# Answered with a figure past its memo's quiet window while the refresh runs:
# old, but the source has not refused — the shell says "updating", not "down".
UPDATING_HEADER = "X-Data-Updating-Since"
# Answered from the grace window while a refresh runs behind it: the figures
# are not old enough to call stale, but newer ones are on the way.
REFRESHING_HEADER = "X-Data-Refreshing"


def _iso(wall: float) -> str:
    return datetime.fromtimestamp(wall, tz=UTC).isoformat(timespec="seconds")


@app.middleware("http")
async def _stale_since(request: Request, call_next):
    token = cache.STALE.set({})
    # Where a refresh this request leaves behind can reach this service to keep
    # its CPU while it runs (`stocks.cpu_hold`).
    hold = cpu_hold.BASE.set(
        cpu_hold.pinned(cpu_hold.base_of(request.scope, str(request.base_url)))
    )
    # Someone is waiting on this one: the scheduled work steps aside until
    # it is answered (`stocks.courtesy`). Counted until the response starts,
    # so a stream's body never holds the cron back.
    waiting = courtesy.serving() if courtesy.counts(request.url.path) else nullcontext()
    try:
        with waiting:
            response = await call_next(request)
        holder = cache.STALE.get() or {}
        if (since := holder.get("since")) is not None:
            response.headers[STALE_HEADER] = _iso(since)
        if (old := holder.get("old")) is not None:
            response.headers[UPDATING_HEADER] = _iso(old)
        if holder.get("refreshing"):
            response.headers[REFRESHING_HEADER] = "1"
        # An answer here is one account's book unless its route says
        # otherwise (the string catalog's ETag lease): no proxy keeps it and
        # no browser cache outlives a sign-out with it. The shell keeps what
        # it wants to show at once in its own shelf (`keptAnswers`).
        response.headers.setdefault("Cache-Control", "private, no-store")
        return response
    finally:
        cpu_hold.BASE.reset(hold)
        cache.STALE.reset(token)


cache.on_background = cpu_hold.keep


# ------------------------------------------------------ whose request this is
# Every record a request writes carries its account. Without it every event —
# the import diagnostics among them — logged `user="-"`, and a "this user could
# not import" report could only be traced by IP. Here and not in a dependency: a
# sync dependency runs on a copy of the context, so what it binds is gone
# before the endpoint runs, while what is bound around `call_next` reaches the
# endpoint, its threadpool work and a streamed body alike.
LOG_USER = os.getenv("STOCKS_LOG_USER", "1") != "0"


def _log_user(request: Request) -> str:
    """The account's slug (`accounts.slug`), or what stands in for one."""
    if not LOG_USER:
        return "anon"
    try:
        who = security.visitor(request, request.headers.get("authorization", ""))
        return accounts.slug(who.email) if who.email else who.kind
    except Exception:  # noqa: BLE001 — a log field never fails a request
        return "?"


# A screen's slug as the app's router writes it; anything else in a Referer is
# somebody else's URL.
_PAGE_RE = re.compile(r"/[a-z0-9_/-]{0,63}")


def _log_page(request: Request) -> str | None:
    """The app screen the request was made from: the path of a Referer on this
    host. Never its query (a ticker, a share id) and never another site's URL —
    so an event says where in the app it happened, and nothing about where the
    reader came from."""
    try:
        referer = urlsplit(request.headers.get("referer", ""))
        if not referer.path or referer.netloc != request.headers.get("host", ""):
            return None
        return referer.path if _PAGE_RE.fullmatch(referer.path) else None
    except Exception:  # noqa: BLE001 — a log field never fails a request
        return None


# ------------------------------------------------------ how long each route took
# Cloud Run's access log has the latency of every request, but by raw URL: a
# ticker, a share id or a feed token in the path splits one route into
# thousands of rows, and puts the token in the log. One `http.request` line
# per API call carries the route's template instead (`/v1/ticker/{symbol}`),
# so `stocks logs stats --by route` reads p50/p95 per route. Registered before
# `_bind_user`, so it runs inside it and the line carries the account too. A
# streamed answer is timed to its last byte, like `_mem_step`.


def _route(request: Request) -> str:
    """The matched route's template, never the path a caller typed.

    In the form `guest.OPEN` and the OpenAPI document use: a route included
    through a versioned router can name itself without the prefix (see
    `gate`), so it is put back."""
    template = getattr(request.scope.get("route"), "path", None)
    if not template:
        return "unmatched"
    if not template.startswith(f"/{API_VERSION}/"):
        template = f"/{API_VERSION}{template}"
    return template


@app.middleware("http")
async def _timed(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:  # noqa: BLE001 — answered and logged right here
        # Caught here, inside `_bind_user`, so the line carries the account;
        # left to `errors._crashed` it would only reach uvicorn's bare
        # "Exception in ASGI application", with no route and no user.
        route = _route(request)
        obs.error("http.crashed", exc, route=route, method=request.method)
        obs.access(
            route=route,
            method=request.method,
            status=500,
            duration_ms=round((time.perf_counter() - start) * 1000),
        )
        return errors.respond(500, "internal error")
    route, method = _route(request), request.method

    def report() -> None:
        obs.access(
            route=route,
            method=method,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - start) * 1000),
        )

    body = getattr(response, "body_iterator", None)
    if body is None:
        report()
        return response

    async def timed():
        try:
            async for chunk in body:
                yield chunk
        finally:
            report()

    response.body_iterator = timed()
    return response


def _log_book(request: Request) -> str | None:
    """Which version of the account's book this request reads: its file's
    mtime and size. A restore stamps the bucket's mtime (`storage._stamp`), so
    the same book reads the same stamp on every boot and a changed one shows.
    None for a request with no account, or no book yet."""
    if not LOG_USER:
        return None
    try:
        who = security.visitor(request, request.headers.get("authorization", ""))
        if not who.email:
            return None
        db = accounts.paths_for(who.email, accounts.configured_owner()).db
        st = db.stat()
        return f"{int(st.st_mtime)}:{st.st_size}"
    except Exception:  # noqa: BLE001 — a log field never fails a request
        return None


@app.middleware("http")
async def _bind_user(request: Request, call_next):
    fields = {
        "user": _log_user(request),
        "book": _log_book(request),
        "trace": obs.trace_id(request.headers),
    }
    page = _log_page(request)
    if page:
        fields["page"] = page
    with obs.context(**fields):
        return await call_next(request)


# ----------------------------------------------------- what filled the memory
# The instance has 1GiB and the platform's metric says how full it is, never
# which request filled it. A request that grows the process by more than
# `memstat.STEP_MB` says so, by path (no query, so no account), so a
# climb towards an OOM can be read back as the requests that made it.
# Overlapping requests share one resident set, so they report as one burst
# (`memstat.Steps`): one line, every path in it, `concurrent` > 1.
#
# Two more readings ride on the same requests. `mem.sample` is the level every
# `memstat.SAMPLE_EVERY_S` — the process, the container and what the memos
# hold (`cache.footprint`) — so the climb between steps is visible too. And a
# burst that closes with the process grown past the last trim gets one
# (`memstat.trim` after `cache.sweep`): the dead entries go, the garbage is
# collected and glibc's free pages go back to the kernel. It runs on a worker
# thread while the closing request is still open, which is when Cloud Run
# gives the CPU, and after its body has gone out, so nobody waits for it.
_steps = memstat.Steps()
# The calendar feed's secret is its path: a log line says the route, not it.
_FEED_RE = re.compile(r"(/earnings/feed/)[^/]+(/calendar\.ics)$")
_trims = memstat.Trims()
_samples = memstat.Every(memstat.SAMPLE_EVERY_S)


def _trim() -> None:
    try:
        swept = cache.sweep()
        done = memstat.trim()
    except Exception as exc:  # noqa: BLE001 — upkeep never fails a request
        _trims.done(None)
        obs.warn("mem.trim_failed", error_type=type(exc).__name__)
        return
    _trims.done(done["rss_mb"])
    obs.event("mem.trim", swept=swept, **done)


def _sample() -> None:
    with obs.swallow("mem.sample"):
        footprint = cache.footprint(top=5)
        top = ", ".join(f"{c['memo']} {c['mb']}" for c in footprint.pop("caches"))
        obs.event("mem.sample", **memstat.snapshot(), **footprint, top=top)


@app.middleware("http")
async def _mem_step(request: Request, call_next):
    before = memstat.rss_mb()
    if before is None:  # no /proc: not Linux, nothing to measure
        return await call_next(request)
    _steps.start(_FEED_RE.sub(r"\1<token>\2", request.url.path), before)
    try:
        response = await call_next(request)
    except BaseException:
        _steps.end(None)
        raise

    async def report() -> None:
        rss = memstat.rss_mb()
        closed, step = _steps.end(rss)
        if step is not None:
            used, limit = memstat.cgroup_mb()
            obs.warn("mem.step", **step, cgroup_mb=used, limit_mb=limit)
        if _samples.due():
            await anyio.to_thread.run_sync(_sample)
        if closed and _trims.due(rss):
            await anyio.to_thread.run_sync(_trim)

    # A streamed answer (the chat) does its work after the headers go out,
    # which is when `call_next` returns — so the reading waits for the body.
    body = getattr(response, "body_iterator", None)
    if body is None:
        await report()
        return response

    async def measured():
        try:
            async for chunk in body:
                yield chunk
        finally:
            await report()

    response.body_iterator = measured()
    return response


# ------------------------------------------------- when the upstream says no
# Yahoo throttles datacenter egress IPs routinely, and a plain urllib fetcher
# dies on a dropped network. Both are ordinary weather, not a fault in this
# service, and neither is something the caller can fix by changing its request
# — so they are 503 with a reason the client can branch on, never a 500.

_UPSTREAM = {
    "rate_limited": "the upstream data provider is rate limiting this deployment",
    "offline": "the upstream data provider could not be reached",
}


def _unavailable(request: Request, reason: str) -> JSONResponse:
    obs.warn("api.upstream_unavailable", reason=reason, path=request.url.path)
    return errors.respond(
        503,
        _UPSTREAM[reason],
        reason=reason,
        # Advisory only, and deliberately short: `fetch.retry` has already
        # backed off by the time this is raised, so the next attempt is not
        # far away.
        headers={"Retry-After": "60"},
    )


@app.exception_handler(YFRateLimitError)
def _throttled(request: Request, exc: YFRateLimitError) -> JSONResponse:
    return _unavailable(request, "rate_limited")


@app.exception_handler(URLError)
def _unreachable(request: Request, exc: URLError) -> JSONResponse:
    return _unavailable(request, "offline")


@app.exception_handler(storage.Conflict)
def _changed_outside(request: Request, exc: storage.Conflict) -> JSONResponse:
    """The write was not saved: the account's file had been changed from
    outside (a repair, a job), and that version is on disk now."""
    return errors.respond(409, "common.storage_conflict", reason="conflict")


def _dropped_offline(request: Request, exc: Exception) -> JSONResponse:
    return _unavailable(request, "offline")


# The same drop through the other two HTTP stacks: yfinance rides curl_cffi and
# the SEC/news fetchers ride requests. A DNS failure there raised past the
# urllib handler above and reached the page as a bare 500.
for _dropped in (
    curl.ConnectionError,
    curl.Timeout,
    requests.ConnectionError,
    requests.Timeout,
):
    app.add_exception_handler(_dropped, _dropped_offline)


# Open: a liveness probe carries no credentials, and the design tokens and
# translated strings are shipped files the landing already publishes in plain
# HTML — a sign-in screen needs them before anyone is signed in. A chat run's
# hold is this service calling itself, authenticated by the run's own token
# rather than an account (`api/runs.py`), and so is a background refresh's
# (`api/holds.py`). The warm-up and the scheduled runs' tick answer to the API
# token alone, which they check themselves (`api/warm.py`, `api/scheduled.py`).
_public = APIRouter(prefix=f"/{API_VERSION}")
_public.include_router(health.router)
_public.include_router(design.router)
_public.include_router(i18n.router)
_public.include_router(chat.holds)
_public.include_router(holds.router)
_public.include_router(warm.router)
_public.include_router(scheduled.router)
# A calendar app sends no cookie: the secret in the feed's URL is the credential.
_public.include_router(calendar_feed.public)


def gate(request: Request, who: Who) -> Caller:
    """The token gate, with a third answer.

    Still declared on the router that carries the data rather than per route, so
    a new endpoint is authenticated by default. A guest reaches a route only by
    being named in `guest.OPEN`, so a new endpoint is shut to a guest by default
    too — the same property, stated twice, and neither half depends on anyone
    remembering it.

    `guest.OPEN` is keyed on the OpenAPI paths, which carry the version prefix.
    This dependency is declared *on* the versioned router, so the route it is
    handed names itself relative to that router — "/market/status", not
    "/v1/market/status". Putting the prefix back is what makes the two strings
    the same string, and `test_a_guest_reads_every_route_the_list_opens` is what
    stops that reasoning from rotting.
    """
    if who.kind != "guest":
        return who
    path = getattr(request.scope.get("route"), "path", None)
    if path is not None and not path.startswith(f"/{API_VERSION}/"):
        path = f"/{API_VERSION}{path}"
    if (path, request.method) in guest.OPEN:
        return who
    security.refuse()


# Gated: everything that reads somebody's data. The dependency is on the router
# so that adding a route cannot accidentally add an open one.
_private = APIRouter(prefix=f"/{API_VERSION}", dependencies=[Depends(gate)])
_private.include_router(me.router)
_private.include_router(progress.router)
_private.include_router(portfolio.router)
_private.include_router(watchlist.router)
_private.include_router(market.router)
_private.include_router(ticker.router)
_private.include_router(crypto.router)
_private.include_router(comparables.router)
_private.include_router(search.router)
_private.include_router(sector.router)
_private.include_router(review.router)
_private.include_router(earnings.router)
_private.include_router(calendar_feed.router)
_private.include_router(pulse.router)
_private.include_router(prefs.router)
_private.include_router(watchlist_edit.router)
_private.include_router(import_statement.router)
_private.include_router(glance.router)
_private.include_router(today.router)
_private.include_router(home.router)
_private.include_router(guide.router)
_private.include_router(reference.router)
_private.include_router(chat.router)
# A shared answer is read outside /chat: guests open the link (`api/guest.py`).
_private.include_router(chat.shared)
_private.include_router(chat_attach.router)
_private.include_router(chat_voice.router)
_private.include_router(chat_screenshot.router)
_private.include_router(chat_document.router)
_private.include_router(chat_memory.router)
_private.include_router(journal.router)
_private.include_router(learn.router)
_private.include_router(brief.router)
_private.include_router(onboarding.router)
_private.include_router(push.router)
_private.include_router(feedback.router)
_private.include_router(client_error.router)
_private.include_router(client_health.router)
_private.include_router(vitals.router)
_private.include_router(launch.router)
_private.include_router(visit.router)
_private.include_router(account.router)
_private.include_router(invite.router)
_private.include_router(circle.router)
_private.include_router(connections.router)
_private.include_router(bank.router)

app.include_router(_public)
app.include_router(_private)


def _openapi() -> dict:
    """FastAPI's document plus what it cannot derive (`api.openapi_doc`)."""
    if app.openapi_schema is None:
        app.openapi_schema = openapi_doc.document(
            get_openapi(title=app.title, version=app.version,
                        description=app.description, routes=app.routes),
            app.routes, gate,
        )
    return app.openapi_schema


app.openapi = _openapi


def _guest_surface_is_real() -> None:
    """Every route a guest may read exists, and every one of them is a read.

    At import rather than in a test alone: `guest.OPEN` is keyed on path
    strings, so a typo opens nothing and a *rename* silently closes a page the
    shell needs. Both should be a failed boot rather than a screen that will
    not paint.
    """
    declared = {
        (path, method.upper())
        for path, item in app.openapi()["paths"].items()
        for method in item
    }
    if missing := guest.OPEN - declared:
        raise RuntimeError(
            f"guest.OPEN names routes that do not exist: {sorted(missing)}"
        )
    if writes := {entry for entry in guest.OPEN if entry[1] != "GET"} - guest.OPEN_WRITES:
        raise RuntimeError(f"a guest may only read: {sorted(writes)}")


_guest_surface_is_real()
