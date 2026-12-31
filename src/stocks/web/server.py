"""ASGI entry point: the marketing site, the React app and the API.

Run: uv run stocks dashboard   (or: uv run uvicorn stocks.web.server:app)

One process on one port, one Starlette app in front of everything:

    /              the landing (English), or the app for an account or a guest
    /es/           the landing (Spanish)
    /lp/*          the landing's own assets — brand mark, share card
    /robots.txt    crawl rules, generated for whatever host we answer on
    /sitemap.xml   the landing URLs and the guides, cross-linked by hreflang
    /livez         liveness probe for uptime checks (infra/monitoring.tf)
    /healthz       the same probe, for local runs and the Docker HEALTHCHECK
    /status        which revision answers, from which commit (scripts/deploy.sh)
    /legal/*       privacy policy and terms of use (static, bilingual)
    /guides/*, /es/guias/*   the Spanish-tax lessons as public pages
                   (web/guides.py), in the sitemap
    /auth/login, /oauth2callback, /auth/logout   sign-in (web/oidc.py)
    /email/unsubscribe                          weekly email stop (web/unsubscribe.py)
    /api/v1/*      the HTTP API (stocks.api) every screen reads through
    /portfolio, /ticker, …   the app: the React shell (frontend/app), one
                   document for every page its router answers
    /next-assets/* that shell's bundle
    /app/static/*  the mirrored logos (same-origin, see stocks.identity)
    /next/*        the shell's address while it was being built, redirected
    /legacy/*      the Streamlit app's address after the shell replaced it,
                   redirected the same way

`/` is shared: the app answers it for a signed-in account and for a guest — a
visitor who pressed the landing's sample-data button, remembered by
`session.GUEST_COOKIE` — and the landing answers it for everyone else. Every
other page of the app sends that same everyone else to the landing, except a
link somebody shared, which opens as sent. Crawlers never sign in, so the pages
Google sees at `/` and `/es/` are the pages a first-time human sees. The app
routes are marked `noindex` on the way out, because they are a JavaScript shell
over somebody's positions.

The Streamlit app the shell replaced stayed mounted at `/legacy` for a while,
for side-by-side checks, and is gone now. The last commit where it was the app
is tagged `streamlit-final`.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import mimetypes
import os
import re
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Mount, Route

from stocks import api, navigation, obs, ratelimit, session
from stocks.api import security as api_security
from stocks.config import public_origin
from stocks.connector import oauth as connector_oauth
from stocks.connector.server import door as connector_door
from stocks.i18n import LANGUAGES
from stocks.web import (
    attribution,
    calculator,
    csp,
    glossary,
    guides,
    indexnow,
    landing,
    landing_static,
    legal,
    oidc,
    old_host,
    precompress,
    seo,
    shortlinks,
    stock_page,
    unsubscribe,
    upstream,
)
from stocks.web.landing import (
    ASSET_BASE,
    LANDING_PATHS,
    PATH_EN,
    PATH_ES,
    PATH_IT,
    variant_for,
    variant_path,
)

_HERE = Path(__file__).parent
_ASSETS = _HERE / "assets"

# What `session.GUEST_COOKIE` replaced: set on any visit to the app, back when
# having been once was enough to skip the landing for good. Nothing reads it;
# it is expired wherever it is still sent, so a browser holds no cookie the
# privacy page does not name.
_RETIRED_APP_COOKIE = "ts_app"

# Forces the landing at `/` even for an account: `/?landing=1`.
PARAM_LANDING = "landing"

# The app: the React shell (frontend/app), served as one document for every
# page its client router answers (`navigation.SHELL_PATHS`), with its bundle
# under `/next-assets/`. Not under `/app/`: the logo mirror answers
# `/app/static/`, and the API hands those URLs out absolute.
APP_ASSETS = "/next-assets/"
_APP_BUILD = _HERE / "static" / "app"

# `stocks dashboard --reload` runs Vite beside this server and names it here.
# The shell's document then loads its modules from that dev server — the
# source as it is on disk, hot-reloaded — instead of the committed build,
# which only `npm run build` changes: a local run that served the build drew
# yesterday's frontend under today's API until somebody remembered to rebuild.
# Unset everywhere else, deploys included.
_VITE = os.environ.get("STOCKS_VITE", "").rstrip("/")
_APP_SOURCE = _HERE.parents[2] / "frontend" / "app" / "index.html"

# Where the shell lived while it was being built beside the Streamlit app.
# Redirected rather than dropped: it was linked from the "what's new" card and
# from Profile, and it is the bank's registered return address
# (`bank.access.APP_PATH`), which is changed in the Enable Banking panel, not
# here.
NEXT_PATH = "/next"

# Where the Streamlit app answered once the shell had replaced it. Redirected
# like `/next`: the "what's new" card and old bookmarks pointed at it, and
# `/legacy/portfolio` is a page the shell has under its own name.
LEGACY_PATH = "/legacy"

# The mirrored logos, at the path they have always had: the API hands it out
# absolute (`api.loaders.logo`).
STATIC_PATH = "/app/static/"
_STATIC = _HERE / "static"


# Where the read-only HTTP API is mounted (stocks.api). Not the marketing site
# and not the app shell either: its clients are cron jobs and scripts, so it is
# exempt from the app cookie below, and the gate has to be told it exists or
# every request under it is answered as a 404.
API_PREFIX = f"{api.MOUNT_PATH}/"

# The marketing site's own paths — deliberately excluding `/`, which is only
# the landing when the gate says so. Anything not listed here is the app, and
# gets stamped noindex on the way out. The probes and the legal pages ride
# along: they are public documents that must not set the app cookie (an uptime
# probe or a privacy-page reader has not "been to the app").
_MARKETING_PREFIXES = (
    *(p for p in LANDING_PATHS if p != PATH_EN),
    ASSET_BASE, "/robots.txt", "/sitemap.xml", "/llms.txt", "/favicon.ico",
    indexnow.KEY_PATH, "/livez", "/healthz",
    "/status", "/legal/", landing.PATH_GUIDES_EN, seo.OG_PREFIX,
    *stock_page.PATHS.values(),
)

# A Host header ends up inside canonical and Open Graph URLs, so it is checked
# before it is echoed: hostname characters and an optional port, nothing else.
_HOST_RE = re.compile(r"^[A-Za-z0-9.\-]+(:\d+)?$")

_HTML = "text/html; charset=utf-8"

# Paths the canonical-host redirect must leave alone: the OIDC return (the
# hostname is registered with Google and is not ours to change mid-flight), the
# API (a fetch that is redirected breaks the page that made it rather than
# moving it), and the health probes. Those three answer *about the container
# handling the request*, so sending them to the canonical host defeats their
# whole purpose:
# a canary lives at a tagged hostname (candidate---<service>…), and redirecting
# its /status hands back the revision already serving 100% of traffic, so
# scripts/deploy.sh would smoke-test the old revision and refuse a healthy
# candidate.
# The MCP connector's machine paths join them: an MCP client fetches its
# metadata and posts its calls where it was told to, and follows no redirect.
# `/authorize` and the consent page are left out on purpose — a browser goes
# there, and a browser should land on the canonical host its session is on.
_NEVER_REDIRECT = ("/oauth2callback", "/livez", "/healthz", "/status",
                   API_PREFIX, connector_oauth.MCP_PATH, "/.well-known/oauth-")
_NEVER_REDIRECT_EXACT = frozenset({"/token", "/register", "/revoke"})
_SLASHES = re.compile(r"/{2,}")


def _is_marketing_path(path: str) -> bool:
    """True for a path that only ever serves the marketing site.

    `/` is not one of them: the gate answers it with the landing directly, so
    anything that reaches this check for `/` came back from the app and is
    treated as such — which is what marks the browser as a returning visitor.
    """
    return any(path.startswith(p) for p in _MARKETING_PREFIXES)


def connector_open() -> bool:
    """Whether this deploy serves the Claude connector, which names itself to
    Claude by the public origin (`connector/server.py`) and is off without
    one. Profile's Claude tab, its tour step and the chat's nudge all ask."""
    return public_origin() is not None


def base_url(request: Request) -> str:
    """Absolute origin for this request, e.g. `https://mybrainstock.example`.

    Canonical, hreflang, Open Graph and the sitemap all need absolute URLs, and
    this service is deployed at whatever hostname it is given (a `*.run.app`
    URL today), so the origin is derived per request rather than configured.
    Cloud Run terminates TLS and forwards the original scheme and host, which
    is why the forwarded headers win over the socket's own view.

    `[app] public_url` (or `APP_PUBLIC_URL`) overrides the lot — set it once a
    real domain is in front, so a request that reaches the container by its
    internal hostname still emits the public one.
    """
    if origin := public_origin():
        return origin

    forwarded = request.headers.get("x-forwarded-proto", "")
    scheme = forwarded.split(",")[0].strip() or request.url.scheme
    host = (
        request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        or request.headers.get("host", "").strip()
    )
    if not _HOST_RE.match(host or ""):
        host = request.url.netloc
    return f"{scheme}://{host}"


@lru_cache(maxsize=16)
def _gzipped(lang: str, origin: str, jurisdiction: str) -> bytes:
    """The landing document, pre-compressed once per variant and host.

    Compressed here rather than by the GZip middleware so a ~90KB document is
    compressed once per variant and host, at the highest level, instead of on
    every request; the middleware passes a response that already carries a
    Content-Encoding through untouched. mtime is zeroed to keep the bytes
    reproducible.
    """
    body = landing_static.document(lang, origin, jurisdiction).encode("utf-8")
    return gzip.compress(body, compresslevel=9, mtime=0)


@lru_cache(maxsize=16)
def _landing_etag(lang: str, origin: str, jurisdiction: str) -> str:
    """The variant's validator: `/` is revalidated on every visit, and without
    one each revalidation downloaded the whole page again (PERF-10). Weak, as
    the gzipped and plain bodies are one document."""
    body = landing_static.document(lang, origin, jurisdiction).encode("utf-8")
    return f'W/"{hashlib.blake2b(body, digest_size=12).hexdigest()}"'


@lru_cache(maxsize=16)
def _landing_csp(lang: str, origin: str, jurisdiction: str) -> str:
    """The landing's policy: its inline blocks, by hash (see `web.csp`)."""
    return csp.for_document(landing_static.document(lang, origin, jurisdiction))


def landing_response(
    request: Request, lang: str, jurisdiction: str | None = None
) -> Response:
    """The landing document for one variant, gzipped when the client takes it."""
    origin = base_url(request)
    obs.event(
        "landing.view",
        lang=lang,
        path=request.url.path,
        **_attribution(request),
    )
    accepts_gzip = "gzip" in request.headers.get("accept-encoding", "").lower()
    jur = jurisdiction or landing.jurisdiction_for(lang)
    root = request.url.path == PATH_EN

    headers = {
        "Vary": "Accept-Encoding" + (", Cookie" if root else ""),
        "Content-Security-Policy": _landing_csp(lang, origin, jur),
    }
    if root:
        # `/` answers with two different documents depending on the cookie, so
        # it must be revalidated rather than reused from the browser cache —
        # otherwise the click that sets the cookie would still land on the
        # landing. Every other variant has a path of its own, no cookie split,
        # and can simply be cached.
        headers["Cache-Control"] = "no-cache"
    else:
        headers["Cache-Control"] = "public, max-age=300"
    params = request.query_params
    if seo.SHARE_PARAM in params or landing.PARAM_TO in params:
        # The landing standing in for one reader's link: crawlable, so preview
        # bots read its card, but not a page of its own for the index.
        headers["X-Robots-Tag"] = "noindex"

    if (card := _landing_card(request, lang)) is not None:
        # One reader's link, so neither cached nor pre-compressed: the variant
        # caches are keyed on what the site has, not on what a stranger types.
        return Response(
            _with_head(landing_static.document(lang, origin, jur), *card),
            media_type=_HTML,
            headers=headers,
        )
    headers["ETag"] = _landing_etag(lang, origin, jur)
    if headers["ETag"] in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=headers)
    if accepts_gzip:
        headers["Content-Encoding"] = "gzip"
        return Response(
            _gzipped(lang, origin, jur), media_type=_HTML, headers=headers
        )
    return Response(
        landing_static.document(lang, origin, jur),
        media_type=_HTML,
        headers=headers,
    )


# The landing's own link preview, everything `_with_head` replaces: a crawler
# reads the first of each tag, so a card added after them would never show.
_PREVIEW_TAG = re.compile(
    r'<meta (?:property="og:[^"]*"|name="(?:description|twitter:[^"]*)") [^>]*>'
)


def _with_head(document: str, title: str, tags: str) -> str:
    """`document` with `title` and `tags` for its link preview instead of its own."""
    from stocks.web.markup import esc

    head, sep, body = document.partition("</head>")
    head = re.sub(r"<title>[^<]*</title>", f"<title>{esc(title)}</title>", head, count=1)
    return _PREVIEW_TAG.sub("", head) + tags + sep + body


def _landing_card(request: Request, lang: str) -> tuple[str, str] | None:
    """(title, tags) of the link the landing stands in for, or None.

    Signed out, a shared ticker page or answer is the landing (`_to_landing`),
    and the preview bots that unfurl those links are never signed in: without
    this every such link unfurls as the pitch. The ticker is its symbol and the
    name the memo already holds; the answer is the stored copy, cut before it
    was published and drawn into its own public image (`/og/share/<id>.png`)
    already. Not a reader opening it (`share.opened`): they have not yet.
    """
    from stocks.web import shares

    params = request.query_params
    if seo.SHARE_PARAM in params:
        share = shares.load(params.get(seo.SHARE_PARAM, ""))
        if share is None:
            return None
        return seo.share_head(share, base_url(request), lang)
    page = _deep_link(params.get(landing.PARAM_TO, ""))
    if page is None:
        return None
    parts = urlsplit(page)
    if parts.path != seo.TICKER_PATH:
        return None
    symbol = seo.ticker_symbol(dict(parse_qsl(parts.query)).get("ticker"))
    if symbol is None:
        return None
    from stocks.data import profiles

    known = profiles.known(symbol) or {}
    return seo.ticker_head(
        symbol, base_url(request), lang, name=known.get("name")
    )


def _is_app_document(path: str) -> bool:
    """`/` or a page the shell answers: the documents the landing gate rules on."""
    return path == PATH_EN or path in seo.app_page_paths()


def _wants_landing(request: Request) -> bool:
    """True when this request for a page of the app should get the pitch instead.

    The app is for an account only. Everyone else — a first visit, a
    signed-out account, a crawler, a browser still holding the old demo's
    `session.GUEST_COOKIE` — gets the landing, whichever page of the app they
    asked for.

    `?landing=1` asks for it explicitly, at `/`, from anyone.
    """
    if request.method not in ("GET", "HEAD"):
        return False
    path = request.url.path
    if not _is_app_document(path):
        return False
    params = request.query_params
    if path == PATH_EN and PARAM_LANDING in params:
        return True
    return not session.signed_in_email(request.cookies)


# Query parameters that are not the page's own: re-attached by whoever builds
# the next URL (the language, a shared answer), or attribution.
_NOT_THE_PAGE = ("lang", seo.SHARE_PARAM, landing.PARAM_TO)
# Past this a "page" is not one somebody was sent, and it would not fit a URL
# that carries it twice (in `to`, then inside `next`).
_DEEP_LINK_MAX = 512


def _page_of(request: Request) -> str:
    """The app page `request` asks for, with its own query and nothing else."""
    kept = urlencode(
        [
            (k, v)
            for k, v in request.query_params.multi_items()
            if k not in _NOT_THE_PAGE and not attribution.is_passive(k)
        ]
    )
    path = request.url.path
    return f"{path}?{kept}" if kept else path


def _deep_link(raw: str) -> str | None:
    """`raw` as a page of the app to send a browser to, or None.

    It arrives in the query string, so it is anybody's to write: only a bare
    path the shell serves passes (never `/` — that is where the reader already
    is — never a host, scheme or backslash), and its query is rebuilt rather
    than copied through.
    """
    if not raw or len(raw) > _DEEP_LINK_MAX or "\\" in raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc or parts.path not in seo.app_page_paths():
        return None
    kept = urlencode(
        [
            (k, v)
            for k, v in parse_qsl(parts.query)
            if k not in _NOT_THE_PAGE and not attribution.is_passive(k)
        ]
    )
    return f"{parts.path}?{kept}" if kept else parts.path


def _to_landing(request: Request) -> Response:
    """A page of the app, asked for by somebody it is not open to: the pitch.

    Redirected rather than served in place, so the address the reader sees and
    passes on is the landing's. A `?lang=` picks that language's page, and the
    campaign tokens ride along: the visit still came from where it came from.
    """
    params = request.query_params
    lang = params.get("lang", "")
    target = variant_path(lang) if lang in LANGUAGES else PATH_EN
    pairs = [(k, v) for k, v in params.multi_items() if attribution.is_passive(k)]
    # The page itself rides along too, so the sign-in can end on it: a shared
    # `/ticker?ticker=NVDA` otherwise signs its reader in to Home.
    if (page := _deep_link(_page_of(request))) is not None:
        pairs.append((landing.PARAM_TO, page))
    kept = urlencode(pairs)
    response = RedirectResponse(
        f"{target}?{kept}" if kept else target, status_code=302
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _request_origin(request: Request) -> str:
    """The origin this request actually arrived on, ignoring the override."""
    scheme = (
        request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
        or request.url.scheme
    )
    host = (
        request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        or request.headers.get("host", "").strip()
    )
    if not _HOST_RE.match(host or ""):
        host = request.url.netloc
    return f"{scheme}://{host}"


def canonical_redirect(request: Request) -> str | None:
    """Where this request should have gone, when it arrived on a stray host.

    One site, one hostname: without this, every alias Cloud Run answers on
    serves a full copy of the landing that canonicalizes to itself, which is
    duplicate content in the most literal sense. GET/HEAD only, and never for
    the API — redirecting a fetch would break the page a visitor is already on
    rather than move it. The OIDC callback is exempt for the same reason from
    the other end: Google sends the browser to
    the exact URI registered with it, and bouncing that response to another
    hostname lands the login on an origin the round trip did not start on.
    """
    if request.method not in ("GET", "HEAD"):
        return None
    origin = public_origin()
    if origin is None or origin == _request_origin(request):
        return None
    path = _SLASHES.sub("/", request.url.path)
    if path.startswith(_NEVER_REDIRECT) or path in _NEVER_REDIRECT_EXACT:
        return None
    query = f"?{request.url.query}" if request.url.query else ""
    return f"{origin}{path}{query}"


def slash_redirect(request: Request) -> str | None:
    """The single-slash path, when this one carries `//` anywhere.

    Every page otherwise answered at `//es/` and `/es//` too — a second URL
    for each, served 200. The result is root-relative and starts with exactly
    one slash: a Location of `//host/...` would send the browser to another
    site. Same exemptions as the host move, for the same reasons.
    """
    if request.method not in ("GET", "HEAD") or "//" not in request.url.path:
        return None
    path = _SLASHES.sub("/", request.url.path)
    if path.startswith(_NEVER_REDIRECT) or path in _NEVER_REDIRECT_EXACT:
        return None
    query = f"?{request.url.query}" if request.url.query else ""
    return f"{path}{query}"


def _is_known_path(path: str) -> bool:
    """True for a path something actually serves.

    The shell's router answers any slug with a page — Home, for one it does not
    know — which would make every typo and every stale link a soft 404:
    indexed as nothing, reported in Search Console as a problem, and crawled
    forever. The set below is the whole surface: this module's own pages, the
    shell's pages (`navigation.SHELL_PATHS`), and the machinery prefixes.
    """
    path = path.rstrip("/") or "/"
    if path == PATH_EN or _is_marketing_path(path + "/") or _is_marketing_path(path):
        return True
    if path in shortlinks.PATHS:
        return True
    if path.startswith(API_PREFIX) or path + "/" == API_PREFIX:
        return True
    if path in connector_oauth.PATHS:
        return True
    if path.startswith(APP_ASSETS) or path.startswith(STATIC_PATH):
        return True
    if path in (NEXT_PATH, LEGACY_PATH) or path.startswith(
        (NEXT_PATH + "/", LEGACY_PATH + "/")
    ):
        return True
    if path in seo.app_page_paths() or path in seo.APP_PATHS:
        return True
    return any(path.startswith(pre) or path + "/" == pre for pre in seo.APP_PREFIXES)


_NOT_FOUND_CSS = (
    f"body{{background:{seo.THEME_COLOR};color:#fff;font:16px/1.6 "
    "system-ui,sans-serif;display:grid;place-content:center;height:100vh;"
    "margin:0;text-align:center}a{color:#fff}"
)
_NOT_FOUND_POLICY = csp.policy(styles=[csp.source(_NOT_FOUND_CSS)])


def not_found(request: Request) -> Response:
    """A real 404, with just enough page to be worth landing on."""
    home = next(
        (p for p in (PATH_ES, PATH_IT) if request.url.path.startswith(p)), PATH_EN
    )
    body = (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        '<meta name="robots" content="noindex">'
        "<title>404 — MyBrainStock</title>"
        f"<style>{_NOT_FOUND_CSS}</style></head><body>"
        f'<h1>404</h1><p>Nothing at this address. <a href="{home}">MyBrainStock</a></p>'
        "</body></html>"
    )
    return Response(body, status_code=404, media_type=_HTML,
                    headers={"X-Robots-Tag": "noindex",
                             "Content-Security-Policy": _NOT_FOUND_POLICY})


# Requests one client may make per window before it is turned away. Counted
# per document, not per asset: one page load pulls a dozen bundle chunks, so
# metering those would either lock out a normal first visit or have to be set
# so high it meters nothing.
# Documents are the expensive part anyway — a landing render, an app shell.
CLIENT_MAX_DOCS = 60
CLIENT_WINDOW_S = 60

# Not metered: the mirrored logos, the shell's bundle and the landing's
# assets, and the probes an uptime monitor hits on a schedule. And the string
# catalog, which is a shipped file like the bundle: it costs a memoized dict
# merge, and a 429 on it left every label in the app as its dotted key.
I18N_PATH = f"{API_PREFIX}v1/i18n/"
_UNMETERED = (ASSET_BASE, "/livez", "/healthz", STATIC_PATH, APP_ASSETS, I18N_PATH)

# The API gets its own budget, on its own key. A document and an API call are
# not the same unit of work: the shell's ticker page asks for its price bars,
# quote, calendar, position, KPIs, financials, valuation, moat, insiders, fund
# and peers separately, so one page view is around twenty requests here where
# it is one on the document path. Metered against CLIENT_MAX_DOCS, three
# tickers in a minute would 429 a reader doing nothing unusual.
#
# Separate keys, not just a bigger number: a burst of API calls must not be
# able to lock somebody out of the app shell, and a reload loop on the shell
# must not take the data with it.
API_MAX_REQUESTS = 300

# The share of that an anonymous caller gets, on a key of its own. Guests reach
# the open data routes (ticker pages, search, sectors, bulk profiles), each a
# possible upstream fetch from the one IP Yahoo throttles for everybody; a
# signed-in reader is also metered per account (`deps._burst`), a guest only
# here. Six ticker pages a minute is a person reading, not a script.
GUEST_API_MAX_REQUESTS = 120

# The MCP connector, on two more keys. `/mcp` is one request per tool call and
# arrives from Claude's servers, which many people share, so this is only a
# floor against a flood — each account has its own budget (connector/tools.py).
# The OAuth paths are a handful of requests per connection.
MCP_MAX_REQUESTS = 600
OAUTH_MAX_REQUESTS = 120


def _bucket(path: str) -> tuple[str, int]:
    """The key prefix and the budget a path is metered on."""
    if path == connector_oauth.MCP_PATH:
        return "mcp", MCP_MAX_REQUESTS
    if path in connector_oauth.PATHS:
        return "oauth", OAUTH_MAX_REQUESTS
    if path.startswith(API_PREFIX):
        return "api", API_MAX_REQUESTS
    return "http", CLIENT_MAX_DOCS


# Both moved to `stocks/ratelimit.py`, beside the limiter they key, because the
# API needs the same answer for `POST /v1/feedback` from a guest and cannot
# import this module — it is the one that mounts the API. Re-exported under the
# names they have always had here: this is where a reader looks for them, and
# `tests/test_throttle.py` asks for them by this path.
TRUSTED_PROXY_HOPS = ratelimit.TRUSTED_PROXY_HOPS
client_ip = ratelimit.client_ip


def _anonymous(request: Request) -> bool:
    """Whether an API request names nobody: no session, no valid token. A
    bogus Authorization header does not count as one, or it would be the way
    around the guest budget."""
    if session.signed_in_email(request.cookies):
        return False
    authorization = request.headers.get("authorization", "")
    return not (authorization and api_security._token_matches(authorization))


class ClientThrottle(BaseHTTPMiddleware):
    """Per-client burst limit on document requests, outermost in the stack.

    The service runs at --max-instances 1, so one container answers everyone:
    a script hammering `/` does not just cost egress, it takes the app away
    from real users. The app's own limiter (stocks/ratelimit.py) only starts
    after a Google sign-in, which leaves everything before the login unmetered
    — this is that half.

    Fails open. A limiter that starts refusing traffic because of a bug in
    itself is worse than the flood it was added to stop.
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if any(path.startswith(prefix) for prefix in _UNMETERED):
            return await call_next(request)
        kind, budget = _bucket(path)
        machine = kind != "http"
        try:
            key = f"{kind}::{client_ip(request)}"
            allowed = ratelimit.allow(
                key, max_events=budget, window_s=CLIENT_WINDOW_S
            )
            if allowed and kind == "api" and _anonymous(request):
                key = f"guest_api::{client_ip(request)}"
                allowed = ratelimit.allow(
                    key, max_events=GUEST_API_MAX_REQUESTS,
                    window_s=CLIENT_WINDOW_S,
                )
        except Exception:
            return await call_next(request)
        if not allowed:
            wait = ratelimit.retry_after(key, window_s=CLIENT_WINDOW_S)
            obs.warn("http.throttled", path=path, retry_after=wait)
            most = GUEST_API_MAX_REQUESTS if key.startswith("guest_api::") else budget
            headers = {
                "Retry-After": str(max(1, wait)),
                "X-RateLimit-Limit": str(most),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(max(1, wait)),
            }
            if machine:
                # The API answers in JSON everywhere else, including its own
                # 503 for an upstream that is rate limiting us. A caller that
                # parses every other refusal should not have to special-case
                # this one into a text body, and `reason` is the field it
                # already switches on.
                from stocks.api import errors

                return errors.respond(
                    429, "too many requests from this client",
                    reason="throttled", headers=headers,
                )
            return Response("Too many requests\n", status_code=429,
                            media_type="text/plain; charset=utf-8",
                            headers=headers)
        return await call_next(request)


# Cloud Run turns away an HTTP/1 request over 32 MiB before it gets here;
# the same cap here makes a local run and any other front end agree, and
# keeps a body nobody can use from being read into memory at all. The
# largest real one is a statement upload: 50 MB decoded is the route's own
# limit, but its base64 at 4/3 stops here first.
MAX_BODY_BYTES = 32 * 1024 * 1024


class BodyCap:
    """413 for a request body over `MAX_BODY_BYTES`, before any route reads it.

    A declared Content-Length is checked up front. A body sent without one
    (chunked) is read here, up to the cap and no further, and handed on."""

    def __init__(self, app, limit: int | None = None) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        limit = self.limit if self.limit is not None else MAX_BODY_BYTES
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > limit
            except ValueError:
                too_big = True
            if too_big:
                await self._refuse(scope, receive, send, limit)
                return
            await self.app(scope, receive, send)
            return
        chunks, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                await self.app(scope, _replay([message]), send)
                return
            body = message.get("body", b"")
            size += len(body)
            if size > limit:
                await self._refuse(scope, receive, send, limit)
                return
            chunks.append(body)
            more = message.get("more_body", False)
        whole = {"type": "http.request", "body": b"".join(chunks), "more_body": False}
        await self.app(scope, _replay([whole], then=receive), send)

    @staticmethod
    async def _refuse(scope, receive, send, limit: int) -> None:
        obs.warn("http.body_too_large", limit_mb=limit // (1024 * 1024))
        message = f"request body over {limit // (1024 * 1024)} MB"
        if scope["path"].startswith("/api/"):
            from stocks.api import errors

            response: Response = errors.respond(413, message)
        else:
            response = PlainTextResponse(message + "\n", status_code=413)
        response.headers["Connection"] = "close"
        await response(scope, receive, send)


def _replay(messages: list, then=None):
    queue = list(messages)

    async def receive():
        if queue:
            return queue.pop(0)
        if then is not None:
            return await then()
        return {"type": "http.disconnect"}

    return receive


class SecurityHeaders(BaseHTTPMiddleware):
    """Baseline hardening headers on every response, marketing and app alike.

    The full Content-Security-Policy is per document (`web.csp`: the landing,
    the shell, legal, 404, sign-out, the consent page), because its inline
    allowances differ. What is set here for every other response:

    * `nosniff` — responses execute as their declared type only.
    * `frame-ancestors 'none'` (+ the legacy X-Frame-Options) — nobody frames
      the app to clickjack a logged-in session.
    * a tight Referrer-Policy — app URLs can carry tickers and view state;
      other origins get the origin, not the path.
    * HSTS, only when the request already arrived on TLS (Cloud Run
      terminates it and forwards the scheme): a plain-HTTP local dev run
      must not teach the browser to refuse http://localhost. With `preload`
      (owner's call, 2026-12-03): mybrainstock.com is on the browsers' list,
      so even a first visit never goes out over plain http — the one hop
      HSTS alone leaves open, and the one Cloud Run answers with a 302 the
      app cannot touch. Leaving the list takes months: every subdomain must
      keep serving HTTPS.
    * COOP `same-origin` — no other site keeps a handle on an app window
      (XS-Leaks). Not on the sign-in and MCP authorization pages: a
      connector opens those in a popup from its own site and waits for the
      popup to report back to its opener, which COOP would cut.
    * CORP `same-origin` on the API — another site's page cannot pull a
      signed-in reader's JSON into its process. Not on images and the like,
      which link previews and emails load from other origins.
    """

    _OPENED_BY_OTHERS = ("/auth/", "/authorize", "/oauth/", "/register", "/token")

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        # Documents carry their own, full policy (`web.csp`); this is the
        # floor for everything else (JSON, files, redirects).
        h.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("Permissions-Policy",
                     "camera=(), microphone=(self), geolocation=()")
        path = request.url.path
        if not path.startswith(self._OPENED_BY_OTHERS):
            h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if path.startswith("/api/"):
            h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
        if (proto or request.url.scheme) == "https":
            h.setdefault("Strict-Transport-Security",
                         "max-age=31536000; includeSubDomains; preload")
        return response


def _attribution(request: Request) -> dict:
    """Where this request came from, as log fields (see `web.attribution`)."""
    return attribution.fields(
        request.query_params,
        referer=request.headers.get("referer"),
        user_agent=request.headers.get("user-agent"),
        headers=request.headers,
        ip=client_ip(request),
    )


class LandingGate(BaseHTTPMiddleware):
    """Serves the landing at `/`, and keeps the app out of search indexes.

    Middleware rather than a route because `/` has two owners: the landing for
    a first visit, the app shell for everyone else, and the shell's route is
    the one that answers once the gate lets a request through.
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if (target := canonical_redirect(request)) is not None:
            # An installed app cannot follow its address to a new host: it
            # gets told how to move instead (`old_host`).
            if old_host.is_app_launch(request):
                return old_host.page(request, target)
            return RedirectResponse(target, status_code=301)
        if (target := slash_redirect(request)) is not None:
            return RedirectResponse(target, status_code=301)
        # `?signin=1` on the landing is a request to sign in, and this is the
        # first place that can answer it with a real redirect. Guarded on the
        # session so a stale parameter cannot bounce somebody who is already
        # signed in back out to Google.
        if (
            path == PATH_EN
            and landing.PARAM_SIGNIN in request.query_params
            and not session.signed_in_email(request.cookies)
        ):
            obs.event("landing.cta", kind="signin", **_attribution(request))
            # `next` is where the callback sends the browser once Google is
            # done, so it is also the only place a source token can wait out
            # the round trip — there is no cookie of ours to park it in, and
            # the referrer is Google by then.
            # A shared answer's id rides along the same way, so whoever was
            # sent one lands on it once signed in (`chat/Drawer.tsx` opens it).
            from stocks.web import shares

            lang = request.query_params.get("lang")
            share = request.query_params.get(seo.SHARE_PARAM, "")
            carried = "&".join(
                part
                for part in (
                    f"lang={lang}" if lang else "",
                    f"{seo.SHARE_PARAM}={share}" if shares.ID_RE.match(share) else "",
                    attribution.carry(request.query_params),
                )
                if part
            )
            page = _deep_link(request.query_params.get(landing.PARAM_TO, "")) or "/"
            if carried:
                page += ("&" if "?" in page else "?") + carried
            return RedirectResponse(
                f"{session.LOGIN_PATH}?next={quote(page)}", status_code=302
            )
        # The landing's address with a page in it is what a signed-out reader
        # sees, so it is what they copy: for an account it opens that page.
        if (
            path == PATH_EN
            and landing.PARAM_TO in request.query_params
            and (page := _deep_link(request.query_params[landing.PARAM_TO]))
            and session.signed_in_email(request.cookies)
        ):
            response = RedirectResponse(page, status_code=302)
            response.headers["Cache-Control"] = "no-store"
            return response

        if _wants_landing(request):
            if path == PATH_EN:
                return landing_response(request, "en")
            return _to_landing(request)
        if not _is_known_path(path):
            return not_found(request)

        response = await call_next(request)

        if not _is_marketing_path(path):
            # Everything that is not the marketing site is the app: a shell
            # over private positions, or transport. Out of the index.
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
            # Only a page of the app touches the cookies: an API client is not
            # a browser, and a Set-Cookie on its responses would be noise at
            # best and a stored credential it never asked for at worst.
            if _is_app_document(path):
                if _RETIRED_APP_COOKIE in request.cookies:
                    response.delete_cookie(_RETIRED_APP_COOKIE, path="/")
                if session.GUEST_COOKIE in request.cookies:
                    response.delete_cookie(session.GUEST_COOKIE, path="/")
        return response


async def variant_landing(request: Request) -> Response:
    """Any landing path but `/`: the language and jurisdiction it stands for.

    One handler for all of them — the path *is* the variant (landing.VARIANTS),
    so another pair needs a route and no new code.
    """
    lang, jur = variant_for(request.url.path) or ("es", "ES")
    return landing_response(request, lang, jur)


async def short_link(request: Request) -> Response:
    """`/ig` and its siblings: the landing, carrying the network's campaign."""
    where = shortlinks.target(request.url.path)
    if where is None:
        return not_found(request)
    return RedirectResponse(where, status_code=302,
                            headers={"Cache-Control": "no-store"})


async def variant_redirect(request: Request) -> Response:
    """`/es` -> `/es/`: one canonical address per variant, permanently."""
    path = request.url.path
    target = next(
        (p for p in LANDING_PATHS if p.rstrip("/") == path.rstrip("/")), PATH_ES
    )
    return RedirectResponse(target, status_code=301)


def _landing_sources() -> list[Path]:
    """The files whose content *is* the landing page."""
    sources = [_HERE / "landing.py", _HERE / "landing_static.py", _HERE / "seo.py"]
    return sources + sorted(_HERE.glob("locales/*/landing.json"))


def _git_lastmod(sources: list[Path]) -> str | None:
    """The newest commit date among `sources`, when this is a git checkout.

    Preferred over mtime because mtime is a property of the filesystem, not of
    the content: a fresh clone (or any CI build) stamps every file with the
    checkout time and would have the sitemap claim the copy changed today.
    Deployed images carry no `.git`, so this returns None there and the mtime
    path below takes over — correct, because the source upload preserves the
    times the files really had.
    """
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cs", "--", *[str(p) for p in sources]],
            cwd=_HERE, capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    date = out.stdout.strip()
    if out.returncode != 0 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return None
    return date


@lru_cache(maxsize=1)
def _lastmod() -> str:
    """The landing's own modification date, for the sitemap.

    The markup, the copy and the metadata are the page, so their newest change
    is the honest answer — and it beats a build timestamp (which would claim a
    change on every redeploy) or a hard-coded date (which would go stale
    silently). Git first, mtime second; see `_git_lastmod`.
    """
    sources = _landing_sources()
    if (from_git := _git_lastmod(sources)) is not None:
        return from_git
    stamps = [p.stat().st_mtime for p in sources if p.exists()]
    newest = max(stamps) if stamps else 0
    return datetime.fromtimestamp(newest, UTC).strftime("%Y-%m-%d")


async def robots(request: Request) -> Response:
    return Response(
        seo.robots_txt(base_url(request)),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )


async def llms(request: Request) -> Response:
    return Response(
        seo.llms_txt(base_url(request),
                     [*guides.llms_lessons(), glossary.llms_entry(),
                      *filter(None, [stock_page.llms_entry()])]),
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )


async def indexnow_key(request: Request) -> Response:
    """`/<key>.txt` — the IndexNow key, served where the protocol looks for it
    to prove a submission came from this site's owner (`web/indexnow.py`)."""
    return Response(
        indexnow.KEY,
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def favicon(request: Request) -> Response:
    """`/favicon.ico` — what a browser, a feed reader or a search result asks
    the root for when a page names no icon (the JSON API, a PDF, a bookmark
    import). The dark-plated mark, as the 16/32/48 px icon file."""
    return FileResponse(
        _ASSETS / "favicon.ico",
        media_type="image/x-icon",
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def service_worker(request: Request) -> Response:
    """`/sw.js` — Web Push's worker (`assets/sw.js`), served from the root so
    its scope is the whole app. Revalidated every time: a worker cached past a
    deploy keeps the old one handling pushes."""
    return FileResponse(
        _ASSETS / "sw.js",
        media_type="text/javascript; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


async def sitemap(request: Request) -> Response:
    return Response(
        seo.sitemap_xml(base_url(request), lastmod=_lastmod(),
                        pages=[*guides.sitemap_pages(), *calculator.sitemap_pages(),
                               *glossary.sitemap_pages(),
                               *stock_page.sitemap_pages()]),
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=3600"},
    )


async def healthz(request: Request) -> Response:
    """Liveness for uptime checks: the ASGI stack answers, nothing deeper.

    Served at both /livez and /healthz. /livez is the one to probe from
    outside: on Cloud Run a request for /healthz is answered by Google's
    frontend with its own 404 and never reaches the container (no
    x-cloud-trace-context on the response, no entry in the request log),
    so the route below is unreachable in production. /healthz is kept
    because it does work everywhere else — local runs, the Docker
    HEALTHCHECK, any other host.

    Deliberately no storage or market-data round trip — this runs once a
    minute from several regions, and a dependency blip should page through
    the error-rate alert (which sees the real user impact), not by taking
    the whole service "down" in the uptime check.
    """
    return Response(
        '{"status":"ok"}',
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


_BOOTED = datetime.now(UTC)


async def status(request: Request) -> Response:
    """`/status` — a shade more than liveness, still zero round trips.

    What it adds over `/healthz`: which revision is answering and the commit it
    was built from, how long this container has been up (a suspiciously young
    uptime during an incident means crash-looping), and whether persistence is
    configured, and where memory stands (`stocks.memstat`: the process, the
    container against its limit, the disk memo; `api.cache.footprint`: the
    memos holding the most). Deliberately
    no storage or market-data probe — this must stay cheap enough to curl in
    a loop mid-incident. See docs/RUNBOOK.md.
    """
    from stocks import cache, memstat, storage

    body = {
        "status": "ok",
        "revision": os.getenv("K_REVISION", "dev"),
        # The commit the revision was built from — scripts/deploy.sh sets it.
        # Without it, "is prod running the last version?" is archaeology on
        # build timestamps; with it, it is one curl against one `git log`.
        "commit": os.getenv("STOCKS_COMMIT", "dev"),
        "uptime_s": int((datetime.now(UTC) - _BOOTED).total_seconds()),
        "storage": storage.enabled(),
        "freshness": _freshness(storage.saves()),
        "memory": {**memstat.snapshot(), **cache.footprint()},
    }
    return Response(
        json.dumps(body),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


def _freshness(saves: dict) -> dict:
    """Seconds since this instance last did each thing, None = not yet.

    `storage: true` only says the bucket is configured; expired keys still
    read true while every write is lost. These say whether it is *working*:
    the last mirrored write and the last refused one (`save_error` names the
    failure), the last cron tick, the last quote a source answered, the last
    bucket snapshot and restore drill. Per
    instance and still zero round trips: a module this process never loaded
    has never ticked or quoted, so it is not imported just to say so.
    """
    now = time.time()

    def ago(at: object) -> int | None:
        return max(int(now - at), 0) if isinstance(at, int | float) else None

    schedule = sys.modules.get("stocks.notify.schedule")
    quotes = sys.modules.get("stocks.data.quotes")
    backup = sys.modules.get("stocks.backup")
    seen = backup.last_watch if backup else {}
    return {
        "save_ok_s": ago(saves.get("ok_at")),
        "save_failed_s": ago(saves.get("failed_at")),
        "save_error": saves.get("error_type"),
        "tick_s": ago(schedule.last_tick.get("at")) if schedule else None,
        "quote_s": ago(quotes.last_fill.get("at")) if quotes else None,
        # As of the last daily read of the markers (`backup.watch`).
        "backup_s": ago(seen.get("snapshot_at")),
        "drill_s": ago(seen.get("drill_at")),
    }


async def legal_page(request: Request) -> Response:
    doc = request.path_params["doc"]
    if doc not in ("privacy", "terms"):
        return not_found(request)
    lang = request.query_params.get("lang", "en")
    return Response(
        legal.document(doc, lang),
        media_type=_HTML,
        headers={
            "Cache-Control": "public, max-age=3600",
            "Vary": "Accept-Encoding",
            "Content-Security-Policy": legal.POLICY,
        },
    )


async def guide_page(request: Request) -> Response:
    """A public guide (`web/guides.py`), or a language's index of them."""
    lang = next(
        (code for code, p in guides.PATHS.items()
         if code != "en" and request.url.path.startswith(p)),
        "en",
    )
    base = base_url(request)
    slug = request.path_params.get("slug")
    if slug is None:
        lesson_id, document = "", guides.index(lang, base)
    elif calculator.find(slug, lang):
        lesson_id, document = "tool-fifo", calculator.page(lang, base)
    elif glossary.find(slug, lang):
        lesson_id, document = "glossary", glossary.page(lang, base)
    elif (lesson := guides.find(slug, lang)) is not None:
        lesson_id, document = lesson.id, guides.page(lesson.id, lang, base)
    else:
        return not_found(request)
    if request.method == "GET":
        obs.event("guide.view", lesson=lesson_id, lang=lang, **_attribution(request))
    return Response(
        document,
        media_type=_HTML,
        headers={
            "Cache-Control": "public, max-age=3600",
            "Vary": "Accept-Encoding",
            "Content-Security-Policy": guides.policy(document),
        },
    )


async def stock_view(request: Request) -> Response:
    """A screened stock's public page (`web/stock_page.py`), or the hub of
    them all. A symbol in another case is sent to its one address."""
    lang = next(
        (code for code, p in stock_page.PATHS.items()
         if code != "en" and request.url.path.startswith(p)),
        "en",
    )
    base = base_url(request)
    raw = request.path_params.get("symbol")
    if raw is None:
        document, view = stock_page.hub(lang, base), "stocks"
    else:
        symbol = seo.ticker_symbol(raw)
        if symbol is None or not stock_page.find(symbol):
            return not_found(request)
        if symbol != raw:
            return RedirectResponse(stock_page.path(symbol, lang), status_code=301)
        document, view = stock_page.page(symbol, lang, base), f"stock:{symbol}"
    if document is None:
        return not_found(request)
    if request.method == "GET":
        obs.event("guide.view", lesson=view, lang=lang, **_attribution(request))
    return Response(
        document,
        media_type=_HTML,
        headers={
            "Cache-Control": "public, max-age=3600",
            "Vary": "Accept-Encoding",
            "Content-Security-Policy": guides.policy(document),
        },
    )


@lru_cache(maxsize=1)
def _app_document(mtime: float) -> bytes:  # noqa: ARG001 — mtime keys the cache
    """The shell's index.html with the design tokens inlined.

    `ds_vars_css()` replaces the `<!--AG-TOKENS-->` marker so the page paints in
    the right colours on its first frame and the charts read their palette back
    out of those custom properties instead of fetching them, and `_faces()`
    replaces `<!--AG-FONTS-->` with the stylesheet that makes it the app's
    typeface rather than the system's — and the tab its icon, which the
    landing's own mark is.
    """
    return _filled((_APP_BUILD / "index.html").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _app_policy(mtime: float) -> str:
    """The shell's policy, hashed from the document before any request's
    values (a ticker's link card) are written into it."""
    return csp.for_document(_app_document(mtime).decode("utf-8"), app=True)


def _filled(html: str) -> bytes:
    """`html` with the token and font markers replaced (see `_app_document`)."""
    from stocks.web.ds import ds_vars_css

    html = html.replace("<!--AG-TOKENS-->", ds_vars_css(themed=True))
    icon = (
        f'<link rel="icon" type="image/svg+xml" href="{ASSET_BASE}favicon.svg">'
        # Dark-plated, for a home-screen shortcut made without the manifest.
        f'<link rel="icon" type="image/png" sizes="192x192"'
        f' href="{ASSET_BASE}icon-192.png">'
        f'<link rel="apple-touch-icon" href="{ASSET_BASE}apple-touch-icon.png">'
        f'<link rel="manifest" href="{ASSET_BASE}manifest.webmanifest">'
        '<meta name="apple-mobile-web-app-title" content="MyBrainStock">'
    )
    return html.replace("<!--AG-FONTS-->", _faces() + icon).encode("utf-8")


def _dev_document(vite: str) -> bytes:
    """The source index.html with its modules served by the Vite at `vite`.

    What Vite's own `transformIndexHtml` would add, written out because this
    server, not Vite, sends the document: the HMR client, and the React
    refresh preamble that `@vitejs/plugin-react` refuses to run without. Every
    module URL is absolute to the dev server — the document is on this origin,
    so a relative one would ask this server for source it does not have. The
    API, the logos and sign-in stay same-origin, exactly as in production.
    """
    base = f"{vite}{APP_ASSETS}"
    head = (
        '<script type="module">'
        f'import {{ injectIntoGlobalHook }} from "{base}@react-refresh";'
        "injectIntoGlobalHook(window);"
        "window.$RefreshReg$ = () => {};"
        "window.$RefreshSig$ = () => (type) => type;"
        "</script>"
        f'<script type="module" src="{base}@vite/client"></script>'
    )
    html = _APP_SOURCE.read_text(encoding="utf-8")
    html = html.replace('src="/src/', f'src="{base}src/')
    html = html.replace("</head>", head + "</head>")
    return _filled(html)


def _faces() -> str:
    """The DS typefaces, the landing's own `seo.font_links()`.

    A document that does not declare them names Instrument Sans in its CSS
    and paints in system-ui — which reads as nothing being wrong. The
    `@font-face` block sits in the build-constant document, where
    `_app_policy` hashes it.
    """
    return seo.font_links()


def _shell_lang(request: Request) -> str:
    """The language a shell document's own metadata is written in.

    `?lang=`, else the browser's first preference, else English — the same
    answer the client router reaches once it runs, taken one step earlier for
    the one reader that never runs it: the unfurler fetching a pasted link.
    """
    from stocks.i18n import DEFAULT_LANG, supported

    asked = supported(request.query_params.get("lang"))
    if asked:
        return asked
    first = request.headers.get("accept-language", "").split(",")[0].split(";")[0]
    return supported(first.strip()) or DEFAULT_LANG


def _with_card(request: Request, document: bytes) -> bytes:
    """`document` with a link preview for the ticker it names, if it names one.

    The shell is one document for every page, and the ticker page is the one a
    reader pastes into a chat: an unfurl that says only "MyBrainStock" loses the
    link's whole point. The symbol comes from the query string, so it is
    validated before it is written anywhere, and the company name is the
    profiles memo's or nothing — never a fetch on a document request.
    """
    if seo.SHARE_PARAM in request.query_params:
        return _with_share_card(request, document)
    if request.url.path.rstrip("/") != seo.TICKER_PATH:
        return document
    symbol = seo.ticker_symbol(request.query_params.get("ticker"))
    if symbol is None:
        return document
    from stocks.data import profiles
    from stocks.web.markup import esc

    known = profiles.known(symbol) or {}
    title, tags = seo.ticker_head(
        symbol, base_url(request), _shell_lang(request), name=known.get("name")
    )
    html = document.decode("utf-8")
    html = html.replace("<title>MyBrainStock</title>", f"<title>{esc(title)}</title>", 1)
    return html.replace("</head>", tags + "</head>", 1).encode("utf-8")


def _with_share_card(request: Request, document: bytes) -> bytes:
    """`document` with the link preview of the chat answer `?share=` names.

    Read from the stored copy (`web/shares.py`), which was cut before it was
    published, so the card can quote nothing the page does not. A link taken
    down, or an id that is not one, keeps the shell's own card. Opening one is
    logged here, the only request every reader of the link makes; the preview
    bots that unfurl it are not readers."""
    from stocks.web import shares
    from stocks.web.markup import esc

    share = shares.load(request.query_params.get(seo.SHARE_PARAM, ""))
    if share is None:
        return document
    if not attribution.is_bot(
        request.headers.get("user-agent"), request.headers, client_ip(request)
    ):
        obs.event("share.opened", share=share["id"], **_attribution(request))
    title, tags = seo.share_head(share, base_url(request), _shell_lang(request))
    html = document.decode("utf-8")
    html = html.replace("<title>MyBrainStock</title>", f"<title>{esc(title)}</title>", 1)
    return html.replace("</head>", tags + "</head>", 1).encode("utf-8")


def _boot(request: Request) -> dict | None:
    """What the shell used to fetch before it could draw anything: who is
    asking (`/me`) and what they have set (`/prefs`), as those routes answer.

    Written into the document (`_boot_tag`) so the first paint waits on no
    round trip for them — and the kept figures from the last visit, which are
    keyed on who is asking, can be drawn at once. The same code the routes
    run, so the two cannot drift; a session's account is provisioned or
    restored here exactly as its first `/prefs` used to.

    None when anything in it fails: the shell then fetches the pair itself,
    which is what it did before.
    """
    from stocks import i18n
    from stocks.api import deps
    from stocks.api.routes import me as identity
    from stocks.api.routes import prefs as settings

    if upstream.BASE:
        # The account is production's (`web/upstream.py`): the shell asks it.
        return None
    try:
        who = api_security.visitor(request, request.headers.get("authorization", ""))
        if who.kind == "token":
            # A bearer header on a document request names nobody's book; the
            # routes would 422 it. The page reads as a guest's.
            who = api_security.Caller(kind="guest")
        agent = request.headers.get("user-agent", "")
        me = identity.describe(who, request.cookies, agent)
        prefs = settings.current(deps.account(who, None), who)
    except Exception as error:  # noqa: BLE001 — the shell fetches these itself
        obs.warn("web.boot_failed", error_type=type(error).__name__)
        return None
    return {
        "me": me.model_dump(mode="json"),
        "prefs": prefs.model_dump(mode="json"),
        "i18n": i18n.version(),
    }


BOOT_ID = "ag-boot"


def _boot_tag(boot: dict) -> str:
    """`boot` as a data block the shell reads (`shell/boot.ts`).

    JSON in a `type="application/json"` script never runs, so the policy
    never hashes it (`csp._DATA_SCRIPT`) and it can be written per request.
    `<`, `>` and `&` are escaped as JSON, not HTML: a value that spelled
    `</script>` would otherwise end the block early.
    """
    text = json.dumps(boot, separators=(",", ":"), ensure_ascii=False)
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f'<script type="application/json" id="{BOOT_ID}">{text}</script>'


def _catalog_lang(request: Request, boot: dict) -> str:
    """The catalog the shell is about to ask for — `App.tsx`'s choice, taken
    one step earlier so the document can start the request.

    A signed-in account's stored language, else `?lang=` for a guest (the
    landing's call to action pins it), else the browser's list walked down
    exactly as `shell/i18n.browserLang` walks it. A wrong guess costs one
    unused preload and nothing else.
    """
    from stocks.i18n import supported

    guest = boot["me"].get("kind") == "guest"
    if not guest and (stored := supported(boot["prefs"].get("language"))):
        return stored
    if guest and (asked := supported(request.query_params.get("lang"))):
        return asked
    codes = [
        part.split(";")[0].strip().split("-")[0].lower()
        for part in request.headers.get("accept-language", "").split(",")
        if part.strip()
    ]
    for code in codes:
        if code in LANGUAGES:
            return code
    return "es" if any(code in ("ca", "gl", "eu") for code in codes) else "en"


def _catalog_hint(request: Request, boot: dict) -> str:
    """A preload for the catalog, so it travels beside the bundle rather
    than after it. `crossorigin` matches the shell's own fetch (same-origin
    credentials); without it the browser fetches twice."""
    href = f"{I18N_PATH}{_catalog_lang(request, boot)}?v={boot['i18n']}"
    return f'<link rel="preload" as="fetch" crossorigin href="{href}">'


@lru_cache(maxsize=1)
def _manifest(mtime: float) -> dict:  # noqa: ARG001 — mtime keys the cache
    """Vite's build manifest: source module → built file, imports, css."""
    try:
        loaded = json.loads((_APP_BUILD / ".vite" / "manifest.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


# The shell's aliases for a page's slug (`pages.ts`), the two the router keeps.
_SLUG_ALIASES = {"": "home", "import_transactions": "import"}


def _page_hints(mtime: float, path: str) -> str:
    """Preloads for the chunk the page at `path` will lazy-load, so it
    downloads beside the shell's bundle instead of after it has run.

    The chunk, the chunks it imports that are not the entry (the entry is the
    document's own module script), and its stylesheet. Nothing for a path
    that is not a page, or a build without a manifest.
    """
    manifest = _manifest(mtime)
    if not manifest:
        return ""
    slug = path.strip("/").split("/")[0]
    slug = _SLUG_ALIASES.get(slug, slug)
    if not slug.isalpha():
        return ""
    # A page's own entry module, as `shell/pages.ts` lazy-loads it: the
    # directory is the slug, the file is the page (`pages/home/Home.tsx`). Not
    # a scan: a page folder holds other lazy modules too (`home/Editor.tsx`).
    chunk = manifest.get(f"src/pages/{slug}/{slug.capitalize()}.tsx")
    if not isinstance(chunk, dict) or not chunk.get("file"):
        return ""
    files = [chunk["file"]]
    for dep in chunk.get("imports", ()):
        entry = manifest.get(dep) or {}
        if entry.get("file") and not entry.get("isEntry"):
            files.append(entry["file"])
    return "".join(
        f'<link rel="modulepreload" href="{APP_ASSETS}{name}">' for name in files
    ) + "".join(
        f'<link rel="preload" as="style" href="{APP_ASSETS}{name}">'
        for name in chunk.get("css", ())
    )


def _finished(
    request: Request, document: bytes, boot: dict | None, mtime: float | None
) -> bytes:
    """`document` with this request's values written in: the ticker's link
    card, the boot block, and the preloads for what the page will ask for
    next. All after `_app_policy` hashed the document, none of it code."""
    html = _with_card(request, document).decode("utf-8")
    extra = ""
    if boot is not None:
        extra += _boot_tag(boot) + _catalog_hint(request, boot)
    if mtime is not None:
        extra += _page_hints(mtime, request.url.path)
    if extra:
        html = html.replace("</head>", extra + "</head>", 1)
    return html.encode("utf-8")


async def app_shell(request: Request) -> Response:
    """Every page of the app — the client router reads the path.

    Serving one document for every page is what makes a deep link work:
    /portfolio?tab=fees has to survive a reload, and the page it names is
    drawn in the browser.
    """
    if _VITE:
        boot = await run_in_threadpool(_boot, request)
        return Response(_finished(request, _dev_document(_VITE), boot, None),
                        media_type=_HTML, headers={"Cache-Control": "no-store"})
    index = _APP_BUILD / "index.html"
    if not index.is_file():
        # A checkout that never ran `npm run build`. CI refuses to merge one
        # (the bundle is committed and checked), so this is a local run.
        return Response("The app is not built: cd frontend/app && npm run build\n",
                        status_code=503, media_type="text/plain")
    mtime = index.stat().st_mtime
    # In a thread: a session's first document may restore its account from
    # the bucket, and this handler shares the event loop with every stream.
    boot = await run_in_threadpool(_boot, request)
    return Response(
        _finished(request, _app_document(mtime), boot, mtime),
        media_type=_HTML,
        # A shell over somebody's book, with the tokens inlined into it: never
        # a cacheable file.
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": _app_policy(mtime),
        },
    )


async def moved(request: Request) -> Response:
    """`/next/<page>` and `/legacy/<page>` → `/<page>`, query and all, permanently."""
    rest = request.path_params.get("path", "").strip("/")
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"/{rest}{query}", status_code=301)


async def static_file(request: Request) -> Response:
    """`/app/static/<file>` — the mirrored logos, from the directory they land in."""
    name = request.path_params.get("path", "")
    target = (_STATIC / name).resolve()
    if _STATIC.resolve() not in target.parents or not target.is_file():
        return Response("Not found", status_code=404, media_type="text/plain")
    return FileResponse(target, headers={
        # A mark changes about never, and a table of forty names asks for
        # forty of them: a week in the browser's cache, and a day past it the
        # old one is drawn while the fresh one is fetched behind it.
        "Cache-Control": "public, max-age=604800, stale-while-revalidate=86400",
        # Mirrored from third-party hosts; an SVG opened directly on our origin
        # must not run script against a signed-in session.
        "Content-Security-Policy": _STATIC_CSP,
    })


_STATIC_CSP = (
    "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"
)


# A Vite content hash in a built file's name: `app-Ck2h9Xw1.js`,
# `Home-B3ml_q7a.css`. Such a file never changes under its name — a rebuild
# that changes it renames it — so it can be cached for as long as a browser
# will hold it. Anything else under the build dir gets the short lease.
# The build's content-hashed names, shared with the image step that packs them.
_HASHED = precompress.HASHED
_IMMUTABLE = "public, max-age=31536000, immutable"
_BRIEF = "public, max-age=300"
# The build writes a `.br` and a `.gz` next to every hashed file
# (`vite.config.ts`), compressed once at the highest level; a request takes
# the one its client names rather than having the gzip middleware compress the
# same bytes again on the one throttled CPU. The middleware leaves a response
# that already names an encoding alone.
_PACKED = (("br", ".br"), ("gzip", ".gz"))
_REFUSED = re.compile(r"q\s*=\s*0(?:\.0*)?\s*$")


def _accepted(header: str) -> set[str]:
    """The codings an `Accept-Encoding` header takes, `q=0` ones left out."""
    out: set[str] = set()
    for part in header.split(","):
        coding, _, params = part.strip().partition(";")
        if coding and not _REFUSED.search(params):
            out.add(coding.strip().lower())
    return out


async def app_asset(request: Request) -> Response:
    """`/next-assets/<file>` — the shell's own bundle, stylesheet and chunks.

    A content-hashed name is immutable for a year; the document that links it
    is never cached (`app_shell`), so a release is picked up on the next load
    and its unchanged chunks are not downloaded again. A name without a hash
    gets five minutes, the old rule, for whatever a build leaves unhashed.
    """
    name = request.path_params.get("path", "")
    target = (_APP_BUILD / name).resolve()
    if _APP_BUILD.resolve() not in target.parents or not target.is_file():
        return Response("Not found", status_code=404, media_type="text/plain")
    if not _HASHED.search(target.name):
        return FileResponse(target, headers={"Cache-Control": _BRIEF})
    headers = {"Cache-Control": _IMMUTABLE, "Vary": "Accept-Encoding"}
    accepted = _accepted(request.headers.get("accept-encoding", ""))
    for coding, suffix in _PACKED:
        packed = target.with_name(target.name + suffix)
        if coding in accepted and packed.is_file():
            headers["Content-Encoding"] = coding
            # The chunk's own type, not the sibling's: a module script must
            # arrive as JavaScript or the browser refuses to run it.
            media_type, _ = mimetypes.guess_type(target.name)
            return FileResponse(packed, media_type=media_type, headers=headers)
    return FileResponse(target, headers=headers)


async def asset(request: Request) -> Response:
    """`/lp/<file>` — the landing's brand mark and share card.

    Apart from `/app/static/`: these ship with the code, the logos there are
    mirrored at runtime.
    """
    name = request.path_params.get("path", "")
    target = (_ASSETS / name).resolve()
    if _ASSETS.resolve() not in target.parents or not target.is_file():
        return Response("Not found", status_code=404, media_type="text/plain")
    if target.suffix == ".webmanifest":
        return _install_manifest(request, target)
    return FileResponse(
        target,
        # A content-hashed name (the webfonts) never changes under it; the
        # brand mark and share card keep their names and so the short lease.
        headers={
            "Cache-Control": _IMMUTABLE if _HASHED.search(target.name)
            else "public, max-age=3600"
        },
    )


def _install_manifest(request: Request, target: Path) -> Response:
    """The app's manifest, its icon shortcuts named in the browser's language.

    The file names them by catalog key. The language is the browser's and not
    the account's: a phone fetches a manifest without the session.
    """
    from stocks.i18n import negotiated, translate

    lang = negotiated(None, request.headers.get("accept-language"))
    manifest = json.loads(target.read_text(encoding="utf-8"))
    for shortcut in manifest["shortcuts"]:
        shortcut["name"] = translate(shortcut["name"], lang)
    return Response(
        json.dumps(manifest, ensure_ascii=False),
        # Starlette guesses nothing for it; Chrome only installs a manifest
        # it was told is one.
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=3600", "Vary": "Accept-Language"},
    )


def _png(png: bytes, max_age: int) -> Response:
    return Response(png, media_type="image/png", headers={
        "Cache-Control": f"public, max-age={max_age}",
        # The page it previews is out of the index; so is its picture.
        "X-Robots-Tag": "noindex",
    })


async def og_share(request: Request) -> Response:
    """`/og/share/<id>.png` — the preview image of a shared answer.

    Looked up before every serve, the drawn one kept or not: a link taken
    down has no picture either. An hour of caching is how long a browser may
    still show it after; the apps that unfurled it keep theirs regardless.
    """
    from stocks.web import og_image, shares

    share = await run_in_threadpool(shares.load, request.path_params["id"])
    if share is None:
        return Response("Not found", status_code=404, media_type="text/plain")
    return _png(await run_in_threadpool(og_image.share_image, share), 3600)


async def og_guide(request: Request) -> Response:
    """`/og/guide/<lang>/<id>.png` — a public guide's preview card. Unlike
    the other previews it is indexable: it is the image of a page that is."""
    png = await run_in_threadpool(
        guides.image, request.path_params["id"], request.path_params["lang"]
    )
    if png is None:
        return Response("Not found", status_code=404, media_type="text/plain")
    return Response(png, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


async def og_ticker(request: Request) -> Response:
    """`/og/ticker/<SYMBOL>.png` — a ticker's preview image, for a symbol
    the profiles memo names (`seo.ticker_head` links no other); any other
    valid symbol gets the landing's card rather than a drawing of a string
    a stranger chose."""
    from stocks.data import profiles
    from stocks.web import og_image

    symbol = seo.ticker_symbol(request.path_params["symbol"])
    if symbol is None:
        return Response("Not found", status_code=404, media_type="text/plain")
    name = str((profiles.known(symbol) or {}).get("name") or "")
    if not name:
        return FileResponse(_ASSETS / "og.png",
                            headers={"Cache-Control": "public, max-age=3600"})
    png = await run_in_threadpool(og_image.ticker_image, symbol, name)
    return _png(png, 86400)


routes = [
    *(
        Route(p, variant_landing, methods=["GET", "HEAD"])
        for p in LANDING_PATHS
        if p != PATH_EN
    ),
    *(
        Route(p.rstrip("/"), variant_redirect, methods=["GET", "HEAD"])
        for p in LANDING_PATHS
        if p != PATH_EN
    ),
    *(Route(p, short_link, methods=["GET", "HEAD"]) for p in shortlinks.PATHS),
    Route("/robots.txt", robots, methods=["GET", "HEAD"]),
    Route("/sitemap.xml", sitemap, methods=["GET", "HEAD"]),
    Route("/llms.txt", llms, methods=["GET", "HEAD"]),
    Route(indexnow.KEY_PATH, indexnow_key, methods=["GET", "HEAD"]),
    Route("/favicon.ico", favicon, methods=["GET", "HEAD"]),
    Route("/sw.js", service_worker, methods=["GET", "HEAD"]),
    Route("/livez", healthz, methods=["GET", "HEAD"]),
    Route("/healthz", healthz, methods=["GET", "HEAD"]),
    Route("/status", status, methods=["GET", "HEAD"]),
    Route("/legal/{doc:str}", legal_page, methods=["GET", "HEAD"]),
    *(Route(p, guide_page, methods=["GET", "HEAD"]) for p in guides.PATHS.values()),
    *(Route(p, stock_view, methods=["GET", "HEAD"]) for p in stock_page.PATHS.values()),
    *(Route(f"{p}{{symbol:str}}", stock_view, methods=["GET", "HEAD"])
      for p in stock_page.PATHS.values()),
    *(Route(f"{p}{{slug:str}}", guide_page, methods=["GET", "HEAD"])
      for p in guides.PATHS.values()),
    Route(f"{ASSET_BASE}{{path:path}}", asset, methods=["GET", "HEAD"]),
    Route(f"{seo.OG_PREFIX}share/{{id:str}}.png", og_share, methods=["GET", "HEAD"]),
    Route(f"{seo.OG_PREFIX}guide/{{lang:str}}/{{id:str}}.png", og_guide,
          methods=["GET", "HEAD"]),
    Route(f"{seo.OG_PREFIX}ticker/{{symbol:str}}.png", og_ticker,
          methods=["GET", "HEAD"]),
    Route(f"{APP_ASSETS}{{path:path}}", app_asset, methods=["GET", "HEAD"]),
    Route(f"{STATIC_PATH}{{path:path}}", static_file, methods=["GET", "HEAD"]),
    *oidc.routes(),
    *unsubscribe.routes(),
    # The MCP connector: the authorization server, the consent page and `/mcp`
    # itself, all behind one door that is open only inside the lifespan.
    *(Route(p, connector_door) for p in connector_oauth.PATHS),
    Mount(api.MOUNT_PATH, app=api.app),
    # `/` is the shell for whoever the gate lets through (see LandingGate).
    Route("/", app_shell, methods=["GET", "HEAD"]),
    *(Route(f"/{slug}", app_shell, methods=["GET", "HEAD"])
      for slug in navigation.SHELL_PATHS),
    *(Route(old, moved, methods=["GET", "HEAD"]) for old in (NEXT_PATH, LEGACY_PATH)),
    *(Route(f"{old}/{{path:path}}", moved, methods=["GET", "HEAD"])
      for old in (NEXT_PATH, LEGACY_PATH)),
]


@asynccontextmanager
async def lifespan(app: Starlette):
    """Run the API's boot work, which its own lifespan cannot do from here.

    Starlette does not run a mounted sub-application's lifespan, so without
    this `api.app`'s — the one that provisions the shared guest book — never
    runs in the deployed process, and every anonymous request reads a ledger
    that does not exist. The MCP connector's door opens inside it too: its
    session manager is per lifespan, not per import.
    """
    async with api.app.router.lifespan_context(api.app), connector_door.lifespan():
        yield


app = Starlette(
    routes=routes,
    lifespan=lifespan,
    # First is outermost: the security headers wrap everything, including the
    # gate's own short-circuit responses (landing, redirects, 404s). Compression
    # sits inside them and skips what is already compressed (the landing) and
    # what must not be buffered (the chat's stream).
    middleware=[
        # A local dashboard on the production account: its paths leave first,
        # before anything here touches them. Never in a deploy.
        *([Middleware(upstream.Upstream, base=upstream.BASE)] if upstream.BASE else []),
        Middleware(ClientThrottle),
        Middleware(SecurityHeaders),
        Middleware(BodyCap),
        # Level 6: within a few percent of level 9's size at about half its
        # CPU, on the one throttled vCPU that also has to answer the request.
        # The bundle's chunks skip this altogether (`app_asset`).
        Middleware(GZipMiddleware, minimum_size=1024, compresslevel=6),
        Middleware(LandingGate),
    ],
)
