"""Errors the browser hit, filed into the production log.

A JavaScript error never reaches the server on its own: an exception in a
render, a promise nobody awaited, a handler that threw. Before this route the
only trace was a reader who bothered to write in, so a screen that went blank
for everybody on one phone could go unseen for a week. The shell
(`shell/errors.ts`) posts each one here and this route writes it as one
`client.error` event, next to whatever the server logged for the same account.

Fire and forget, like the import's `/client-failure`: a 204 whatever happens,
because a reader whose page just broke must not also see a failed report.

Open to guests, as feedback is, because a guest's screen breaks the same way.
Tokens are refused: they are API clients with no browser behind them. Every
caller is metered per client address, quietly — a page stuck in a render loop
throws hundreds of times a second, and one line says as much as a thousand.

What is kept is the error, not the reader's data. The message is masked (an
email, a long number) and URLs lose their query, so `?account=` or a search
term never lands in the log; the stack keeps its `file:line:col`, which is
the bundle's coordinates and nobody's business.

Each report names the bundle it came from (`bundle`, the entry script's file
name), and the line says whether that is the bundle this revision serves
(`stale_bundle`): a tab opened before a deploy runs the old code against the
new server, and the server's revision alone pins its error to the wrong
build. There are no sourcemaps in production; the build is committed, so the
commit that added `bundle` to `static/app/.vite/manifest.json` is the one to
rebuild with `--sourcemap` to read a stack.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from stocks import obs, ratelimit
from stocks.api.security import Who

router = APIRouter(tags=["client"])

# Per client address and hour. Generous enough for a bad afternoon on one
# screen (the shell itself sends at most a handful per page load), low enough
# that a loop or a script fills nothing.
MAX_PER_HOUR = 30
WINDOW_S = 3600

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# Four digits or more, or any decimal: an amount, a quantity, an account
# number. "Minified React error #185" keeps its code.
_NUMBER = re.compile(r"\d+[.,]\d+|\d{4,}")
_QUERY = re.compile(r"(https?://[^\s?#)]+|/[\w./-]+)[?#][^\s):]*")
# A built file's name, as Vite writes it: `app-D9hJOWqq.js`.
_BUNDLE = re.compile(r"[\w.-]{1,80}")
_MANIFEST = Path(__file__).resolve().parents[2] / "web/static/app/.vite/manifest.json"


def scrub(text: str) -> str:
    """Mask what could be a reader's data in an error message or stack."""
    text = _QUERY.sub(lambda m: m.group(1), text)
    text = _EMAIL.sub("<email>", text)
    return text


def scrub_message(text: str) -> str:
    """`scrub`, plus numbers — a message carries values, a stack only offsets."""
    return _NUMBER.sub(lambda m: re.sub(r"\d", "9", m.group(0)), scrub(text))


class ClientError(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["error", "rejection", "render"] = "error"
    name: str = Field(default="Error", max_length=64)
    message: str = Field(default="", max_length=500)
    # The screen, as feedback names it: `ticker?symbol=AAPL&tab=fees`.
    where: str = Field(default="", max_length=120)
    # The top frame, `file:line:col` in the bundle.
    src: str = Field(default="", max_length=300)
    stack: str = Field(default="", max_length=4000)
    # React's component stack, for an error a render threw.
    component: str = Field(default="", max_length=2000)
    # The entry script the tab loaded, `app-D9hJOWqq.js`.
    bundle: str = Field(default="", max_length=80)


@lru_cache(maxsize=2)
def _served(mtime: float) -> str:  # noqa: ARG001 — mtime keys the cache
    try:
        manifest = json.loads(_MANIFEST.read_text("utf-8"))
    except (OSError, ValueError):
        return ""
    entry = manifest.get("index.html") if isinstance(manifest, dict) else None
    if not isinstance(entry, dict):
        return ""
    return str(entry.get("file", "")).rsplit("/", 1)[-1]


def served_bundle() -> str:
    """The entry script this revision serves, or "" without a build."""
    try:
        return _served(_MANIFEST.stat().st_mtime)
    except OSError:
        return ""


def stale(bundle: str) -> bool | None:
    """Whether a report came from a bundle older than the one served; None
    when either side is unknown."""
    served = served_bundle()
    if not bundle or not served:
        return None
    return bundle != served


def admitted(request: Request, who: Who) -> bool:
    """Whether this report is logged, or a refusal — as a dependency.

    A dependency so a token is refused before its body is validated (a 403,
    not a 422 about a field it was never going to be allowed to send), and so a
    flood is metered before anything is parsed. Over the limit is `False`, not
    a 429: the page that sent it cannot do anything useful with one.
    """
    if who.kind == "token":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="browser errors come from a browser session, not a token",
        )
    key = f"client_error::{ratelimit.client_ip(request)}"
    if ratelimit.allow(key, max_events=MAX_PER_HOUR, window_s=WINDOW_S):
        return True
    obs.warn_once("client.error_throttled", key)
    return False


@router.post(
    "/client-error",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="An error the browser hit",
)
def client_error(
    body: ClientError,
    logged: Annotated[bool, Depends(admitted)],
    request: Request,
) -> None:
    """Log one browser error as `client.error`. Always 204 to a browser."""
    if not logged:
        return
    stack = "\n".join(
        part for part in (scrub(body.stack), scrub(body.component)) if part
    )
    bundle = body.bundle if _BUNDLE.fullmatch(body.bundle) else ""
    obs.warn(
        "client.error",
        # `name` and `message` are LogRecord's own attributes, which `extra`
        # may not overwrite: the exception's are logged as `exc` and `error`.
        kind=body.kind,
        exc=body.name,
        error=scrub_message(body.message),
        where=scrub(body.where),
        src=scrub(body.src),
        ua=_browser(request.headers.get("user-agent", "")),
        bundle=bundle or None,
        stale_bundle=stale(bundle),
        stack_trace=stack or None,
    )


# A catalog key: dotted words. Anything else is not one of ours and is not
# written to the log, whatever the browser sent. Checked per key rather than
# by the model: one odd key must not cost the batch it came in.
_KEY = re.compile(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_-]+)+")
MAX_KEY = 120
MAX_KEYS = 50
# New keys a signed-out caller may have logged per hour, all of them together.
# Signed out there is no reader to see a raw key; the route is open, so past a
# handful it is someone inventing keys, and each would be a line of its own.
MAX_NEW_KEYS_PER_HOUR = 20


class MissingStrings(BaseModel):
    model_config = {"extra": "forbid"}

    lang: str = Field(default="en", max_length=8)
    keys: list[Annotated[str, Field(max_length=500)]] = Field(
        default_factory=list, max_length=MAX_KEYS
    )
    # The screen, as `/client-error` names it.
    where: str = Field(default="", max_length=120)


@router.post(
    "/missing-strings",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Catalog keys the browser drew as their own dotted name",
)
def missing_strings(
    body: MissingStrings,
    logged: Annotated[bool, Depends(admitted)],
    who: Who,
) -> None:
    """Log each key no catalog has as `i18n.missing`.

    The shell (`shell/i18n.tsx`) sends the keys a render asked for and the
    catalog it loaded did not have. A key the server's catalog does have is
    dropped: a tab opened before the deploy that added it, not a gap.
    Always 204, like `/client-error`.

    An ERROR only when a signed-in reader sent it. Signed out, the route is
    open and the keys are whatever the caller made up: a WARNING, which never
    pages, and at most `MAX_NEW_KEYS_PER_HOUR` of them per hour in all, so a
    script cannot fill the log. A reader's report never counts against that.
    """
    from stocks.i18n import has, missing, supported

    if not logged:
        return
    lang = supported(body.lang) or "en"
    signed_in = who.kind == "session"
    for key in dict.fromkeys(body.keys):
        if len(key) > MAX_KEY or not _KEY.fullmatch(key) or has(key):
            continue
        if not signed_in and not _anonymous_slot(key):
            return
        missing(key, lang, source="browser", where=scrub(body.where), error=signed_in)


def _anonymous_slot(key: str) -> bool:
    """Whether one more signed-out key may be logged this hour.

    A key already logged this window takes no slot (`missing` drops it anyway).
    """
    if not obs.first_sighting("i18n.reported", key):
        return True
    if ratelimit.allow(
        "missing_strings::anonymous",
        max_events=MAX_NEW_KEYS_PER_HOUR,
        window_s=WINDOW_S,
    ):
        return True
    obs.warn_once("i18n.missing_throttled")
    return False


def _browser(ua: str) -> str:
    """Family and platform, not the full string: enough to group by."""
    family = next(
        (name for token, name in (
            ("Edg/", "edge"), ("OPR/", "opera"), ("SamsungBrowser", "samsung"),
            ("Firefox/", "firefox"), ("CriOS", "chrome"), ("Chrome/", "chrome"),
            ("Safari/", "safari"),
        ) if token in ua),
        "other",
    )
    platform = next(
        (name for token, name in (
            ("iPhone", "ios"), ("iPad", "ios"), ("Android", "android"),
            ("Mac OS X", "mac"), ("Windows", "windows"), ("Linux", "linux"),
        ) if token in ua),
        "other",
    )
    return f"{family}/{platform}"
