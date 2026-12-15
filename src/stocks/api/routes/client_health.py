"""How the app held up in the reader's browser, filed into the production log.

`/client-error` says a script threw and `/vitals` says how a page load felt.
Neither sees the afflictions that make a reader close the tab without a word:
a page that froze under their finger, a tab left open for hours that grew
until the phone killed it, a request that hung or never arrived. The shell
(`shell/health.ts`) measures those in the browser and posts them here in small
batches, one `client.*` event each, so

    stocks logs stats --event client.freeze --by where
    stocks logs stats --event client.request --by outcome

read off the same log as everything else:

- `client.freeze`  the main thread blocked for a second or more
  (`duration_ms`), with the scripts the browser blames and the heap and DOM
  size at that moment.
- `client.session` a tab's health as it ages (5, 15, 30 … minutes): heap, DOM
  nodes, visible time, long frames and freezes. A leak shows as heap growing
  with `milestone_min`.
- `client.request` a call that took too long, timed out or never connected.
  The server logs the 5xx it sent; this is what it cannot see.
- `client.layout`  a page that overflows the phone (`what=overflow`, with the
  element and how far it sticks out) or the biggest layout shift of a visit
  (`what=shift`, with the visit's CLS). Only measured: it says where, so the
  fixes can be aimed. `stocks logs stats --event client.layout --by where`;
  p75 of `cls` per `where` is the shift read.

Fire and forget and open to guests, like `/vitals`: a 204 whatever happens,
tokens refused, metered per client address. Nothing that identifies the
reader is kept: the page is its first path segment, a request is its path with
numbers and long ids masked and no query, and script frames are function and
file names only.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from stocks import obs, ratelimit
from stocks.api.routes.client_error import _browser, scrub
from stocks.api.security import Who

router = APIRouter(tags=["client"])

# A tab sends a batch per freeze burst and a row per milestone: a few dozen an
# hour is a bad afternoon, hundreds is a script.
MAX_PER_HOUR = 240
WINDOW_S = 3600
MAX_BATCH = 10

_WHERE = r"^[\w-]*$"
_ID = re.compile(r"/(?=[^/]*\d)[^/]{6,}|/\d+")


class Freeze(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["freeze"]
    where: str = Field(default="", max_length=40, pattern=_WHERE)
    ms: float = Field(ge=0, le=600_000)
    blocking_ms: float | None = Field(default=None, ge=0, le=600_000)
    since_load_ms: float | None = Field(default=None, ge=0)
    index: int | None = Field(default=None, ge=1, le=100)
    visible: bool = True
    scripts: list[Annotated[str, Field(max_length=200)]] = Field(
        default_factory=list, max_length=3
    )
    script_ms: float | None = Field(default=None, ge=0, le=600_000)
    render_ms: float | None = Field(default=None, ge=0, le=600_000)
    layout_ms: float | None = Field(default=None, ge=0, le=600_000)
    dom_nodes: int | None = Field(default=None, ge=0, le=10_000_000)
    heap_mb: float | None = Field(default=None, ge=0, le=100_000)
    cores: int | None = Field(default=None, ge=0, le=1024)
    device_gb: float | None = Field(default=None, ge=0, le=1024)


class Session(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["session"]
    where: str = Field(default="", max_length=40, pattern=_WHERE)
    milestone_min: int = Field(ge=0, le=100_000)
    visible_ms: float = Field(ge=0)
    url_changes: int | None = Field(default=None, ge=0)
    dom_nodes: int | None = Field(default=None, ge=0, le=10_000_000)
    heap_mb: float | None = Field(default=None, ge=0, le=100_000)
    heap_limit_mb: float | None = Field(default=None, ge=0, le=100_000)
    long_frames: int = Field(default=0, ge=0)
    freezes: int = Field(default=0, ge=0)
    blocking_ms: float = Field(default=0, ge=0)
    window_long_frames: int = Field(default=0, ge=0)
    window_freezes: int = Field(default=0, ge=0)
    window_blocking_ms: float = Field(default=0, ge=0)


class Request_(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["request"]
    where: str = Field(default="", max_length=40, pattern=_WHERE)
    method: Literal["GET", "POST", "PATCH", "PUT", "DELETE"] = "GET"
    path: str = Field(max_length=200)
    ms: float = Field(ge=0, le=3_600_000)
    outcome: Literal["slow", "timeout", "network"]


class Layout(BaseModel):
    """A page that overflows the phone, or shifts under the reader's thumb.

    The element is a short selector and the length of its text, never the text:
    what does not fit is a reader's name, email or address.
    """

    model_config = {"extra": "forbid"}

    kind: Literal["layout"]
    what: Literal["overflow", "shift"]
    where: str = Field(default="", max_length=40, pattern=_WHERE)
    vw: int = Field(ge=0, le=20_000)
    vh: int = Field(ge=0, le=20_000)
    selector: str | None = Field(default=None, max_length=120)
    px: float | None = Field(default=None, ge=0, le=100_000)
    html_px: float | None = Field(default=None, ge=0, le=100_000)
    cls: float | None = Field(default=None, ge=0, le=1_000)
    largest: float | None = Field(default=None, ge=0, le=1_000)
    shifts: int | None = Field(default=None, ge=0, le=100_000)
    text_len: int | None = Field(default=None, ge=0, le=10_000_000)
    long_text: bool | None = None


Entry = Annotated[Freeze | Session | Request_ | Layout, Field(discriminator="kind")]


class Health(BaseModel):
    model_config = {"extra": "forbid"}

    events: list[Entry] = Field(max_length=MAX_BATCH)
    # The shell's own build, `app-D9hJOWqq.js`: a freeze in an old tab is not
    # a regression in the new bundle.
    bundle: str = Field(default="", max_length=80, pattern=r"^[\w.-]*$")


def _route(path: str) -> str:
    """A request's path, as a route: query gone, ids and numbers masked."""
    return _ID.sub("/:id", scrub(path.split("?", 1)[0]))[:120]


def admitted(request: Request, who: Who) -> bool:
    """Logged, or quietly dropped — the same rule as `vitals.admitted`."""
    if who.kind == "token":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="client health comes from a browser session, not a token",
        )
    key = f"client_health::{ratelimit.client_ip(request)}"
    if ratelimit.allow(key, max_events=MAX_PER_HOUR, window_s=WINDOW_S):
        return True
    obs.warn_once("client.health_throttled", key)
    return False


def _kept(**fields: Any) -> dict[str, Any]:
    return {k: v for k, v in fields.items() if v is not None}


@router.post(
    "/client-health",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Freezes, tab health and failed calls the browser saw",
)
def client_health(
    body: Health,
    logged: Annotated[bool, Depends(admitted)],
    request: Request,
) -> None:
    """Log each entry as a `client.*` event: freeze, session, request or layout."""
    if not logged:
        return
    ua = _browser(request.headers.get("user-agent", ""))
    common: dict[str, Any] = {"ua": ua, "bundle": body.bundle or None}
    for e in body.events:
        where = e.where or "home"
        if isinstance(e, Freeze):
            obs.warn(
                "client.freeze",
                **common,
                **_kept(
                    where=where,
                    duration_ms=round(e.ms),
                    blocking_ms=None if e.blocking_ms is None else round(e.blocking_ms),
                    since_load_ms=None
                    if e.since_load_ms is None
                    else round(e.since_load_ms),
                    freeze_index=e.index,
                    visible=e.visible,
                    scripts=[scrub(s) for s in e.scripts] or None,
                    script_ms=None if e.script_ms is None else round(e.script_ms),
                    render_ms=None if e.render_ms is None else round(e.render_ms),
                    layout_ms=None if e.layout_ms is None else round(e.layout_ms),
                    dom_nodes=e.dom_nodes,
                    heap_mb=e.heap_mb,
                    cores=e.cores,
                    device_gb=e.device_gb,
                ),
            )
        elif isinstance(e, Session):
            obs.event(
                "client.session",
                **common,
                **_kept(
                    where=where,
                    milestone_min=e.milestone_min,
                    visible_ms=round(e.visible_ms),
                    url_changes=e.url_changes,
                    dom_nodes=e.dom_nodes,
                    heap_mb=e.heap_mb,
                    heap_limit_mb=e.heap_limit_mb,
                    long_frames=e.long_frames,
                    freezes=e.freezes,
                    blocking_ms=round(e.blocking_ms),
                    window_long_frames=e.window_long_frames,
                    window_freezes=e.window_freezes,
                    window_blocking_ms=round(e.window_blocking_ms),
                ),
            )
        elif isinstance(e, Layout):
            obs.event(
                "client.layout",
                **common,
                **_kept(
                    where=where,
                    what=e.what,
                    viewport=f"{e.vw}x{e.vh}",
                    viewport_w=e.vw,
                    selector=None if e.selector is None else scrub(e.selector),
                    overflow_px=None if e.px is None else round(e.px),
                    html_overflow_px=None if e.html_px is None else round(e.html_px),
                    cls=e.cls,
                    largest_shift=e.largest,
                    shifts=e.shifts,
                    text_len=e.text_len,
                    long_text=e.long_text,
                ),
            )
        else:
            obs.warn(
                "client.request",
                **common,
                where=where,
                method=e.method,
                path=_route(e.path),
                duration_ms=round(e.ms),
                outcome=e.outcome,
            )
