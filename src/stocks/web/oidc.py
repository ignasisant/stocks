"""The app's own Google sign-in: three routes, one cookie.

These routes run the authorization-code flow themselves and mint the cookie
`stocks.session` defines, which the API reads on every request.

They answer at the paths sign-in has always had (`/auth/login`,
`/auth/logout`, `/oauth2callback`). Keeping the names keeps them invisible
from outside: the same redirect URI is registered with Google, the same
`[auth] redirect_uri` is deployed, and old sign-out links still point at a
route that exists.

The one thing worth knowing before editing: **the session cookie is written
exactly once, at the end of the callback, after every check has passed.** Never
"set it now and clear it if validation fails" — every failure path here has to
converge on leaving no cookie behind, because the alternative to failing closed
is not an error page, it is somebody signed in as the wrong person.
"""

from __future__ import annotations

import hmac
import re
import time
from functools import lru_cache
from string import Template
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Route

from stocks import accounts, devices, obs, session
from stocks.secrets_env import secret
from stocks.web import attribution, csp, ds

#: Google signs with RS256 today. The metadata says which algorithms it offers,
#: and we intersect that list with this one rather than trusting it: a document
#: that offered HS256 would invite a JWKS public key to be used as an HMAC
#: secret, which is the classic way an ID token check is turned inside out.
_ALGS = ("RS256", "ES256")

_SCOPE = "openid email profile"


def _conf(key: str) -> str:
    return secret(f"AUTH_{key.upper()}", "auth", key)


def configured() -> bool:
    """Whether sign-in can work at all on this deployment.

    The question itself lives in `stocks.session`, because `GET /me` has to
    answer it too and the API may not import this package to do so.
    """
    return session.sign_in_configured()


@lru_cache(maxsize=1)
def _client() -> Any:
    """The OIDC client, built once.

    Authlib caches the discovery document on the client for the life of the
    process and re-fetches the JWKS by itself when Google rotates a key and an
    unknown `kid` shows up — which is the handling we want. The cost is that a
    change to the discovery document itself needs a restart; on Cloud Run, where
    instances recycle on their own, that is a price worth naming and paying.

    PKCE is opt-in in authlib: without `code_challenge_method` it is silently
    skipped, which is why it is stated here and asserted in a test.
    """
    from authlib.integrations.starlette_client import OAuth

    oauth = OAuth()
    oauth.register(
        name="google",
        client_id=_conf("client_id"),
        client_secret=_conf("client_secret"),
        server_metadata_url=_conf("server_metadata_url")
        or "https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": _SCOPE, "code_challenge_method": "S256"},
    )
    return oauth.google


def _secure(request: Request) -> bool:
    """Whether this deployment's cookies may carry the Secure flag.

    Mirrors the rule `SecurityHeaders` uses for HSTS, and deliberately trusts
    `[app] public_url` over the forwarded header: that header is client-supplied,
    so a request that lied `http` to a TLS deployment would otherwise be handed
    a cookie without Secure.

    One helper, used by the mint *and* the clear. They must not drift: Chrome
    refuses to set a Secure deletion cookie over plain HTTP, so a mismatch shows
    up as sign-out silently failing on localhost while working in production.
    """
    if (secret("APP_PUBLIC_URL", "app", "public_url") or "").startswith("https://"):
        return True
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return (proto or request.url.scheme) == "https"


def _set(response: Response, name: str, value: str, max_age: int, request: Request):
    response.set_cookie(
        name, value, max_age=max_age, path="/", httponly=True,
        samesite="lax", secure=_secure(request),
    )


def _clear(response: Response, name: str, request: Request) -> None:
    response.delete_cookie(
        name, path="/", httponly=True, samesite="lax", secure=_secure(request)
    )


def _safe_next(raw: str) -> str:
    """A site-relative path we are willing to send a browser back to.

    `?next=https://evil` must not survive a sign-in. Anything that is not a
    plain single-slash path becomes "/" — including `//host`, which a browser
    reads as an absolute URL, and a backslash, which some of them normalise
    into one.
    """
    if raw.startswith("/") and not raw.startswith("//") and "\\" not in raw:
        return raw
    return "/"


def _home(request: Request, target: str = "/") -> Response:
    """Back to the app, with nothing cached: the answer depends on a cookie."""
    response = RedirectResponse(target, status_code=302)
    response.headers["Cache-Control"] = "no-store"
    return response


async def login(request: Request) -> Response:
    """Start the round trip: stash state, nonce and verifier, leave for Google."""
    target = _safe_next(request.query_params.get("next", "/"))
    wall = _wall(request.query_params.get("wall"))
    if not configured():
        obs.warn("auth.not_configured")
        return _home(request, target)
    try:
        started = await _client().create_authorization_url(
            _conf("redirect_uri"), prompt="select_account"
        )
    except Exception as exc:  # noqa: BLE001 — discovery down is not a 500
        obs.error("auth.discovery_failed", exc)
        return _home(request, target)

    flow = session.seal_flow({
        "state": started["state"],
        "nonce": started.get("nonce", ""),
        "code_verifier": started.get("code_verifier", ""),
        "next": target,
        "wall": wall,
    })
    if flow is None:
        return _home(request, target)
    response = _home(request, started["url"])
    _set(response, session.FLOW_COOKIE, flow, session.FLOW_MAX_AGE, request)
    return response


async def callback(request: Request) -> Response:
    """Come back from Google, and mint a session only if everything checks out.

    Every `return` before the last one leaves without a session cookie. The flow
    cookie is cleared on all of them, successful or not: it is single-use by
    construction, and a dangling one is ten minutes of usable code verifier.
    """
    flow = session.open_flow(request.cookies) or {}
    target = _safe_next(str(flow.get("next") or "/"))
    source = _source(target)
    share = _share(target)
    wall = _wall(str(flow.get("wall") or ""))
    # The browser goes home to a clean URL: the token is recorded on the event
    # and on the account, and a campaign parameter left in the address bar is
    # one re-share away from attributing somebody else to this post.
    response = _home(request, attribution.clean_target(target))
    _clear(response, session.FLOW_COOKIE, request)

    # Pressing Cancel at Google is the normal way not to sign in, not an error.
    if request.query_params.get("error"):
        return response

    state = request.query_params.get("state", "")
    if not flow or not hmac.compare_digest(state, str(flow.get("state") or "")):
        # No flow cookie, a stale one, or a callback that did not start here.
        obs.warn("auth.state_mismatch")
        return response

    try:
        token = await _client().fetch_access_token(
            redirect_uri=_conf("redirect_uri"),
            code=request.query_params.get("code", ""),
            code_verifier=str(flow.get("code_verifier") or ""),
            grant_type="authorization_code",
        )
        # Authlib validates an ID token when there is one and quietly skips the
        # whole check when there is not, so its presence is ours to require.
        if "id_token" not in token:
            obs.warn("auth.no_id_token")
            return response
        claims = await _client().parse_id_token(
            token,
            nonce=str(flow.get("nonce") or ""),
            claims_options=_claims_options(),
            leeway=60,
        )
    except Exception as exc:  # noqa: BLE001 — the catch-all IS the guarantee
        obs.error("auth.callback_failed", exc)
        return response

    if not _audience_is_ours(claims.get("aud")):
        obs.warn("auth.wrong_audience")
        return response
    if not str(claims.get("email") or "").strip():
        obs.warn("auth.no_email")
        return response

    cookie = session.mint(claims)
    if cookie is None:
        return response
    if session.verified(claims.get("email_verified")):
        email = str(claims["email"]).strip().lower()
        await run_in_threadpool(_provision, email, source, wall, share)
        await run_in_threadpool(
            _record_device, cookie, email, request.headers.get("user-agent", "")
        )
    _set(response, session.COOKIE, cookie, session.MAX_AGE, request)
    return response


def _record_device(cookie: str, email: str, user_agent: str) -> None:
    """Add this sign-in to the account's list of live sessions (Profile).

    Never a reason to refuse the sign-in: the list also heals on the session's
    first API request (`api.deps.account`).
    """
    payload = session.verified_claims({session.COOKIE: cookie})
    if not payload:
        return
    try:
        paths = accounts.paths_for(email, accounts.configured_owner())
        devices.record(
            paths.devices,
            str(payload.get("sid") or ""),
            user_agent=user_agent,
            created=float(payload.get("iat") or time.time()),
            expires=session.expiry(payload),
        )
    except Exception as exc:  # noqa: BLE001 — see the docstring
        obs.warn("session.devices_record_failed", error_type=type(exc).__name__)


def _source(target: str) -> str:
    """The campaign token that rode the round trip home inside `next`.

    A sign-in leaves this origin for Google and comes back with Google as the
    referrer, so the token the landing put on the CTA link would be lost here
    if `server.LandingGate` had not folded it into `next` on the way out.
    """
    return attribution.source(dict(parse_qsl(urlsplit(target).query)))


def _share(target: str) -> str:
    """The shared answer the sign-in started from (`/?share=<id>`), or "".

    Unlike `src` it is not a campaign token and stays on the URL home: the
    reader came to read that answer. Kept on the signup too, so a share that
    brought an account can be told from one that only brought readers.
    """
    from stocks.web import shares

    value = dict(parse_qsl(urlsplit(target).query)).get("share", "")
    return value if shares.ID_RE.match(value) else ""


#: A prompt's name as the app writes it (`shell/guest.tsx` `signInHref`): a
#: page slug, or "chat" / "nav" / "tour". Anything else is dropped rather than
#: cleaned — it is a label to group signups by, and a query parameter is the
#: last thing that should reach a log field unchecked.
_WALL = re.compile(r"[a-z][a-z0-9-]{0,23}")


def _wall(raw: str | None) -> str:
    """Which sign-in prompt was pressed, or "" for none worth recording."""
    value = (raw or "").strip()
    return value if _WALL.fullmatch(value) else ""


def _provision(
    email: str, source: str = "", wall: str = "", share: str = ""
) -> None:
    """Create the account this sign-in names, and date the sign-in.

    Done here, at the one moment a new address is known to be real: without
    it, a brand-new address signs in, asks the API for its book, gets "unknown
    account" and sees the offline screen forever.

    Only for a verified address — the same rule `session.signed_in_email` uses
    to turn a cookie into an account, so nothing is created here that the
    session could not later read. And never a reason to refuse the sign-in: the
    identity checks all passed, and the API's signed-in path provisions again
    by itself (`api.deps._session_account`), so a bucket outage now is a 503 on
    the next request — which the shell can say — rather than a login that
    silently did nothing.
    """
    try:
        paths, seeded = accounts.provision(email, accounts.configured_owner())
        kind = accounts.stamp_login(
            paths, seeded=seeded, email=email, source=source, share=share
        )
    except Exception as exc:  # noqa: BLE001 — see the docstring
        obs.error("auth.provision_failed", exc)
        return
    # `auth.signup` is the funnel's signup step (`logs_query.FUNNEL_STEPS`)
    # and carries the campaign token, the in-app prompt that was pressed
    # (`wall`) and the shared answer it started from (`share`); `auth.login`
    # dates a returning visit.
    user = accounts.slug(email)
    obs.event("session.start", logged_in=True, user=user, via="oidc")
    extra: dict[str, Any] = {"src": source} if source else {}
    if wall:
        extra["wall"] = wall
    if share:
        extra["share"] = share
    obs.event(f"auth.{kind}", user=user, via="oidc", **extra)


def _same_site(request: Request) -> bool:
    """Whether a POST came from this site rather than from a page elsewhere.

    `Sec-Fetch-Site` is the browser's own word on it and cannot be set by a
    page: `same-origin` is our form or our fetch, `none` is the address bar.
    A browser too old to send it is judged on its Origin (or Referer) against
    the host, and one that sends neither is let through — the session cookie
    is SameSite=Lax, so a cross-site POST would arrive without it anyway and
    end nothing; this check is what turns that quiet no-op into a refusal.
    """
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True
    return urlsplit(origin).netloc.lower() == request.headers.get("host", "").lower()


async def logout_page(request: Request) -> Response:
    """`GET /auth/logout`: ask, never act.

    A sign-out that a GET could perform can be aimed from any page on the web
    — an `<img src>` is enough — and a reader whose session kept vanishing
    would never learn why. The link in the app's own menu fetches the POST
    below; this page is for the bookmark, the typed address and the browser
    without JavaScript. Nobody signed in has nothing to confirm and goes home.
    """
    if not session.signed_in_email(request.cookies):
        return _home(request)
    from stocks.i18n import negotiated, translate
    from stocks.web.markup import esc

    lang = negotiated(
        request.query_params.get("lang"), request.headers.get("accept-language")
    )
    say = {
        key: esc(translate(f"auth.sign_out_{key}", lang))
        for key in ("title", "body", "confirm", "cancel")
    }
    html = (
        "<!doctype html>"
        f'<html lang="{lang}"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" '
        'content="width=device-width, initial-scale=1, viewport-fit=cover">'
        f'<meta name="theme-color" content="{ds.SURFACE_PAGE}">'
        '<meta name="robots" content="noindex">'
        f"<title>{say['title']} — MyBrainStock</title>"
        f"<style>{_SIGN_OUT_CSS}</style>"
        "</head><body><main>"
        f"<h1>{say['title']}</h1>"
        f"<p>{say['body']}</p>"
        f'<form method="post" action="{session.LOGOUT_PATH}">'
        f'<button type="submit">{say["confirm"]}</button>'
        f'<a href="/">{say["cancel"]}</a>'
        "</form>"
        "</main></body></html>"
    )
    return Response(html, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-store",
                             "Content-Security-Policy": csp.policy(
                                 styles=[csp.source(_SIGN_OUT_CSS)])})


_SIGN_OUT_CSS = Template("""
:root { color-scheme: dark; }
body { margin: 0; background: $page; color: $text;
       font: 16px/1.65 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 28rem; margin: 0 auto; padding: 4rem 1.25rem; }
h1 { font-size: 1.5rem; line-height: 1.25; margin: 0 0 0.4rem; }
p { margin: 0.6rem 0 1.5rem; color: $secondary; }
form { display: flex; gap: 1rem; align-items: center; flex-wrap: wrap; }
button { font: inherit; font-weight: 600; color: $page; background: $text;
         border: 0; border-radius: 10px; padding: 0.6rem 1.1rem; min-height: 44px;
         cursor: pointer; }
a { color: $accent; min-height: 44px; display: inline-flex; align-items: center; }
button:focus-visible, a:focus-visible { outline: 2px solid $accent; outline-offset: 2px; }
""").substitute(
    page=ds.SURFACE_PAGE,
    text=ds.TEXT_PRIMARY,
    secondary=ds.TEXT_SECONDARY,
    accent=ds.BRAND_ACCENT,
)


async def logout(request: Request) -> Response:
    """`POST /auth/logout`: clear the session and come back as a guest.

    No trip to Google. We asked for `openid email profile`, kept no token and
    have no Google API to call, so there is nothing at Google that outlives this
    cookie — and sending somebody to Google's global sign-out would sign them
    out of Gmail, which is a hostile surprise from a portfolio app.

    POST only, from this site only (`_same_site`): see `logout_page` for why a
    GET must not do this.
    """
    if not _same_site(request):
        obs.warn("session.logout_cross_site", site=request.headers.get("sec-fetch-site"))
        return Response("sign-out must come from the app\n", status_code=403,
                        media_type="text/plain", headers={"Cache-Control": "no-store"})
    try:
        session.end(request.cookies)
    except Exception as exc:  # noqa: BLE001 — still clear this browser
        obs.warn("session.end_failed", error_type=type(exc).__name__)
    response = _home(request)
    _clear(response, session.COOKIE, request)
    _clear(response, session.FLOW_COOKIE, request)
    # A signed-out reader is back on the landing like anybody else; leaving the
    # guest mark would drop them on the sample book instead.
    _clear(response, session.GUEST_COOKIE, request)
    return response


def _claims_options() -> dict:
    """What `parse_id_token` must check beyond the signature.

    Authlib pins the issuer for us and leaves the audience alone — `aud` is
    required to be *present* and is never compared to our client id. That is the
    one check we would miss by taking the defaults, so it is stated here (and
    again, for the list-valued form, in `_audience_is_ours`).
    """
    return {"aud": {"essential": True, "value": _conf("client_id")}}


def _audience_is_ours(aud: object) -> bool:
    """An ID token minted for another client is not a sign-in here."""
    ours = _conf("client_id")
    if isinstance(aud, str):
        return hmac.compare_digest(aud, ours)
    if isinstance(aud, (list, tuple)):
        return len(aud) == 1 and hmac.compare_digest(str(aud[0]), ours)
    return False


def routes() -> list[Route]:
    """The three routes, for `server.py`'s table."""
    return [
        Route(session.LOGIN_PATH, login, methods=["GET"]),
        Route(session.CALLBACK_PATH, callback, methods=["GET"]),
        Route(session.LOGOUT_PATH, logout_page, methods=["GET"]),
        Route(session.LOGOUT_PATH, logout, methods=["POST"]),
    ]
