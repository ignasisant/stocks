"""This device's Web Push subscription, and the heartbeat that holds pushes back.

The browser does the subscribing (`Notification.requestPermission` +
`pushManager.subscribe`) with the key `GET /push` hands it; these routes keep
the result (`notify/webpush.py`). A finished answer pushes to every device
kept here — unless `POST /push/presence` says the app is on screen somewhere —
and so do the daily briefing, the price alerts and the reminder (the
crons in `notify/`).
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from stocks import obs
from stocks.api.deps import Account, PushTest, Writer
from stocks.config import public_origin
from stocks.notify import webpush

router = APIRouter(prefix="/push", tags=["notify"])


class PushSent(BaseModel):
    """One notification this account's devices were sent (`webpush.log`)."""

    at: int = Field(description="When it went out, epoch seconds.")
    topic: str = Field(description="What it was: alert, briefing, test…")
    title: str
    body: str
    url: str = Field(description="The app path it opens; may be empty.")
    devices: int = Field(description="Devices it was sent to.")
    took: int = Field(description="Devices whose push service accepted it.")


HISTORY_SHOWN = 20


class Push(BaseModel):
    configured: bool = Field(
        description="Whether this deployment can push at all. False is not an error."
    )
    key: str | None = Field(
        default=None,
        description="The VAPID public key, base64url: the applicationServerKey.",
    )
    subscribed: bool = Field(
        default=False, description="Whether `endpoint` (when given) is kept here."
    )
    devices: int = Field(
        default=0,
        description="Devices this account has subscribed, this one included: "
        "where the briefing, the alerts and the reminders arrive.",
    )
    recent: list[PushSent] = Field(
        default_factory=list,
        description="What this account was last sent, newest first.",
    )


class Keys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class Subscription(BaseModel):
    """`PushSubscription.toJSON()`, plus the language to write in."""

    endpoint: str = Field(max_length=1000)
    keys: Keys
    lang: Literal["en", "es", "it"] = "en"


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=1000)


class Claim(Endpoint):
    """A device signed in, and the language the app is read in on it."""

    lang: Literal["en", "es", "it"] | None = None


class Presence(BaseModel):
    client: str = Field(min_length=1, max_length=64)
    visible: bool


def _subject(request: Request) -> str:
    """Who sends: the VAPID `sub`, an https origin push services can reach."""
    origin = public_origin() or request.headers.get("origin", "")
    return origin if origin.startswith("https://") else "mailto:push@mybrainstock.invalid"


def _sent(row: dict) -> PushSent:
    return PushSent(
        at=int(float(row.get("at") or 0)),
        topic=str(row.get("topic") or ""),
        title=str(row.get("title") or ""),
        body=str(row.get("body") or ""),
        url=str(row.get("url") or ""),
        devices=int(row.get("devices") or 0),
        took=int(row.get("took") or 0),
    )


@router.get("", response_model=Push)
def state(paths: Account, endpoint: str = "") -> Push:
    key = webpush.public_key()
    return Push(
        configured=key is not None,
        key=key,
        subscribed=bool(endpoint) and webpush.subscribed(paths.push, endpoint),
        devices=webpush.devices(paths.push),
        recent=[_sent(r) for r in webpush.history(paths.push)[:HISTORY_SHOWN]],
    )


@router.post("/subscription", response_model=Push)
def subscribe(body: Subscription, paths: Writer, request: Request) -> Push:
    if not webpush.configured():
        raise HTTPException(status.HTTP_409_CONFLICT, "Push is not configured here.")
    if not webpush.subscribe(
        paths.push, endpoint=body.endpoint, p256dh=body.keys.p256dh,
        auth=body.keys.auth, origin=_subject(request), lang=body.lang,
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Not a usable subscription."
        )
    return Push(
        configured=True, key=webpush.public_key(), subscribed=True,
        devices=webpush.devices(paths.push),
    )


@router.post("/unsubscribe", status_code=status.HTTP_204_NO_CONTENT)
def unsubscribe(body: Endpoint, paths: Writer) -> None:
    webpush.unsubscribe(paths.push, body.endpoint)


@router.post("/claim", status_code=status.HTTP_204_NO_CONTENT)
def claim(body: Claim, paths: Writer) -> None:
    """This device is signed in to this account: the app says so each time it
    opens. A browser has one subscription whoever is signed in, so without
    this the account that subscribed it last month keeps notifying a phone
    that now opens somebody else's book."""
    webpush.claim(paths.push, body.endpoint, body.lang)


@router.post("/release", status_code=status.HTTP_204_NO_CONTENT)
def release(body: Endpoint, paths: Writer) -> None:
    """This account is signing out on this device: nothing more is sent to it
    until an account signs in there."""
    webpush.release(paths.push, body.endpoint)


@router.post("/test", status_code=status.HTTP_204_NO_CONTENT)
def test(body: Endpoint, paths: PushTest, request: Request) -> None:
    """A notification to this device now: the Profile's "Send a test"."""
    from stocks.i18n import translate

    row = webpush.row(paths.push, body.endpoint)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This device is not subscribed.")
    lang = row.get("lang") or "en"
    message = {
        "title": translate("notify.push_test_title", lang),
        "body": translate("notify.push_test_body", lang),
        "url": "/profile?tab=notify",
        "tag": "test",
    }
    sent = webpush.send(paths.push, row, message)
    webpush.log(paths.push, message, topic="test", devices=1,
                took=int(200 <= sent < 300))
    if not 200 <= sent < 300:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"The push service said {sent}.")


@router.post("/presence", status_code=status.HTTP_204_NO_CONTENT)
def presence(body: Presence, paths: Writer) -> None:
    webpush.seen(str(paths.chat), body.client, body.visible)


class Opened(BaseModel):
    """How a pressed notification reached its page (`sw.js`, `shell/push.ts`).

    The worker says what it did — `window` (told an open window to move),
    `opened` (opened a new one) — and the page what it heard: `message` (the
    worker's word, on screen) or `pending` (the note the worker left, read
    when the app came back to the front)."""

    via: Literal["window", "opened", "message", "pending"]


@router.post("/opened", status_code=status.HTTP_204_NO_CONTENT)
def opened(body: Opened, paths: Writer) -> None:
    """File `push.opened`: an iPhone app woken from the background gives no
    other sign of whether the tap reached the thread."""
    obs.event("push.opened", via=body.via)
