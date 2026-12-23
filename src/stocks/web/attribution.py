"""Where a visitor came from — read off the URL, logged, never stored in a cookie.

Promotion without measurement is guessing: a post on one forum and a post on
another both produce "some traffic", and nothing says which one produced an
account. This module is the smallest thing that answers it.

What it is, and what it deliberately is not:

* **First-party only.** No third-party script, no pixel, no analytics vendor —
  the facts land in this app's own structured log (`stocks.obs`), next to every
  other event, and `stocks logs funnel` reads them back. The privacy copy in
  `web.legal` promises no tracking cookies and no third-party analytics, and
  this keeps that promise literally.
* **No identifier of any kind.** Nothing here sets a cookie, reads one, or
  fingerprints a browser. What is recorded is a campaign token the *link* was
  built with (`?utm_source=rankia`) plus the referrer's **host** — never its
  path, never the query string it carried.
* **Normalised to a short opaque token.** `_token` keeps `[a-z0-9._+-]`, lower
  cases and truncates: a source is a label to group by in a report, and a log
  field is the last place a stray `?utm_source=<script>` should be able to
  reach. The landing's CTA script only ever forwards what came back out of
  here, so the round trip cannot smuggle anything either.

The chain a click travels, in order:

1. `?utm_source=X` lands on the landing (`server.landing_response` logs
   `landing.view`).
2. The landing's own script copies the token onto its CTA links, so the click
   into the app carries `?src=X` (`landing.source_script`).
3. Crossing into the app logs `landing.cta`; a sign-in click carries the token
   through the OIDC round trip inside `next` (`server.LandingGate`, `oidc`).
4. The account's first `auth.signup` carries `src=X`, and `first_source` is
   written once into its prefs — the logs are kept 30 days, an account is kept
   for as long as it exists.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

#: Query parameters a source can arrive under, in order of precedence. `utm_*`
#: is what an ad or a newsletter builder writes; `src` is what this app's own
#: links use (shorter, and already past normalisation); `ref` is what a human
#: hand-writes when sharing a link in a forum post.
SOURCE_KEYS = ("utm_source", "src", "ref")
MEDIUM_KEYS = ("utm_medium", "medium")
CAMPAIGN_KEYS = ("utm_campaign", "campaign")

#: The parameter the app's own links carry — the one `carry()` writes and the
#: one the sign-in round trip keeps.
PARAM_SRC = "src"

#: Referrer hosts the funnel report names when a landing view carried no tag.
#: Product Hunt links should carry `?utm_source=producthunt`; this covers the
#: visits that arrive with only the referrer. Report-side only: the browser
#: script does not forward it, so a signup from an untagged visit still lands
#: under "-".
REFERRER_SOURCES = {"producthunt.com": "producthunt"}


def referrer_source(host: str | None) -> str:
    """The source token a referrer host stands for, or "" (subdomains count)."""
    host = (host or "").strip().lower()
    for known, token in REFERRER_SOURCES.items():
        if host == known or host.endswith("." + known):
            return token
    return ""

#: The token a TikTok referrer stands for when the link carried none (the
#: landing script does the same in the browser), and the host it is read from.
TIKTOK_SOURCE = "tiktok"
TIKTOK_HOST = "tiktok.com"

#: Long enough for "spainfire-weekly", short enough that a log field cannot be
#: used as a smuggling channel.
MAX_LEN = 32

_UNSAFE = re.compile(r"[^a-z0-9._+-]+")

#: Substrings that mean "not a reader". Deliberately crude: the point is a
#: denominator that is not three quarters crawler, not a bot taxonomy.
_BOTS = (
    "bot", "crawl", "spider", "slurp", "curl", "wget", "python-requests",
    "httpx", "http-client", "headlesschrome", "phantomjs", "lighthouse",
    "pagespeed", "googlehc", "uptime", "pingdom", "monitor", "probe",
    "facebookexternalhit", "preview", "scan", "fetcher", "feed",
    # WhatsApp's link unfurler ("WhatsApp/2.x"). Its readers open links in the
    # phone's own browser, whose User-Agent never names WhatsApp.
    "whatsapp",
)


def _token(raw: str | None) -> str:
    """One query value as a log field: lower case, safe characters, truncated."""
    cleaned = _UNSAFE.sub("-", (raw or "").strip().lower()).strip("-")
    return cleaned[:MAX_LEN]


def _pick(params: Mapping[str, str], keys: tuple[str, ...]) -> str:
    for key in keys:
        if token := _token(params.get(key)):
            return token
    return ""


def source(params: Mapping[str, str]) -> str:
    """The campaign token this URL carries, or "" — `utm_source`, `src`, `ref`."""
    return _pick(params, SOURCE_KEYS)


def medium(params: Mapping[str, str]) -> str:
    return _pick(params, MEDIUM_KEYS)


def campaign(params: Mapping[str, str]) -> str:
    return _pick(params, CAMPAIGN_KEYS)


def ref_host(referer: str | None) -> str:
    """The referring site's host, without the path or query it came with.

    A referrer path is somebody else's page address and can carry their
    reader's state in it; the host is the whole of what a funnel needs.
    """
    if not referer:
        return ""
    host = urlsplit(referer.strip()).hostname or ""
    return _token(host.removeprefix("www."))


# Every browser engine in use names itself: WebKit and Blink as "AppleWebKit",
# Firefox as "Gecko/<date>" ("like Gecko" alone is WebKit's). What has neither
# is Internet Explorer, retired years ago, or a scanner that wrote "Mozilla/5.0
# (compatible)" and stopped there.
_ENGINES = ("applewebkit", "gecko/")
# Chromium from 80 and Firefox from 90 send Sec-Fetch-* on every navigation;
# a request claiming one of them without it was written by a script. Their iOS
# builds (CriOS, FxiOS) are WebKit underneath and send it only on newer iOS.
_FETCH_METADATA = re.compile(r"\b(chrome|firefox)/(\d+)")
_FETCH_METADATA_SINCE = {"chrome": 80, "firefox": 90}


# Meta's own network (AS32934). When a link is shared or sits in an Instagram
# bio, Meta loads it from here with an ordinary browser's User-Agent and
# headers, so only the address tells it apart. A reader who taps the link in
# Instagram arrives from their own connection. The routes, to refresh the list:
# `whois -h whois.radb.net -- '-i origin AS32934'`.
_META_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in (
        "31.13.24.0/21", "31.13.64.0/18", "45.64.40.0/22", "57.141.0.0/19",
        "57.141.32.0/22", "57.144.0.0/14", "66.220.144.0/20", "69.63.176.0/20",
        "69.171.224.0/19", "74.119.76.0/22", "102.132.96.0/20", "103.4.96.0/22",
        "129.134.0.0/16", "157.240.0.0/16", "163.70.128.0/17", "163.77.128.0/17",
        "173.252.64.0/18", "179.60.192.0/22", "185.60.216.0/22", "185.89.216.0/22",
        "204.15.20.0/22", "2401:db00::/32", "2620:0:1c00::/40", "2a03:2880::/32",
    )
)


def from_meta(ip: str | None) -> bool:
    """Whether this address belongs to Meta, i.e. is its link checker."""
    try:
        address = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False
    return any(address in net for net in _META_NETWORKS)


def is_bot(
    user_agent: str | None,
    headers: Mapping[str, str] | None = None,
    ip: str | None = None,
) -> bool:
    """Whether this request is a crawler, a probe or a script.

    An empty User-Agent counts as one: browsers always send it, and a funnel
    that counts scripted requests as readers reports a conversion rate that is
    wrong in the flattering direction. So does a User-Agent no engine wrote.

    With the request's `headers`, a browser's User-Agent also has to come with
    what that browser sends on a page load — an Accept-Language, and fetch
    metadata from the engines that have it. Scanners on datacenter addresses
    copy the User-Agent and little else.

    With the client's `ip`, Meta's link checker counts too (`from_meta`). The
    address is only compared, never logged.
    """
    if from_meta(ip):
        return True
    agent = (user_agent or "").strip().lower()
    if not agent:
        return True
    if any(mark in agent for mark in _BOTS):
        return True
    if not any(engine in agent for engine in _ENGINES):
        return True
    if headers is None:
        return False
    if not headers.get("accept-language"):
        return True
    for name, version in _FETCH_METADATA.findall(agent):
        recent = int(version) >= _FETCH_METADATA_SINCE[name]
        if recent and not headers.get("sec-fetch-mode"):
            return True
    return False


def fields(
    params: Mapping[str, str],
    *,
    referer: str | None = None,
    user_agent: str | None = None,
    headers: Mapping[str, str] | None = None,
    ip: str | None = None,
) -> dict:
    """The attribution fields for one request, ready to splat into `obs.event`.

    Empty values are left out rather than logged as "": a log query filters on
    presence, and a field that is always there says nothing.
    """
    out: dict[str, str | bool] = {}
    if src := source(params):
        out["src"] = src
    if med := medium(params):
        out["medium"] = med
    if camp := campaign(params):
        out["campaign"] = camp
    if host := ref_host(referer):
        out["ref"] = host
    if is_bot(user_agent, headers, ip):
        out["bot"] = True
    return out


#: Parameters that say where a visitor came from and nothing else — this app's
#: own vocabulary plus what ad networks and share buttons staple onto a URL.
#: They must not change which document a request gets: a campaign link is still
#: a first visit, and a reader who arrives on `?utm_source=rankia` has to see
#: the pitch rather than be dropped into the app (`server._wants_landing`).
PASSIVE_KEYS = frozenset(
    SOURCE_KEYS + MEDIUM_KEYS + CAMPAIGN_KEYS
    + ("gclid", "fbclid", "mc_cid", "mc_eid", "igshid")
)
PASSIVE_PREFIX = "utm_"


def is_passive(key: str) -> bool:
    """Whether this query parameter is attribution rather than a request."""
    return key.startswith(PASSIVE_PREFIX) or key in PASSIVE_KEYS


def clean_target(target: str) -> str:
    """`target` without its campaign parameters, still site-relative.

    Once the token is on the event and on the account, leaving it in the
    address bar only invites it to be copied into a share of a share and
    re-attributed to the wrong post.
    """
    parts = urlsplit(target)
    kept = [(k, v) for k, v in parse_qsl(parts.query) if not is_passive(k)]
    return urlunsplit(("", "", parts.path or "/", urlencode(kept), parts.fragment))


def carry(params: Mapping[str, str]) -> str:
    """`src=<token>` for an internal redirect that must not lose the source.

    Returns "" when there is nothing to carry, so callers can concatenate it
    without a conditional of their own.
    """
    src = source(params)
    return f"{PARAM_SRC}={src}" if src else ""
