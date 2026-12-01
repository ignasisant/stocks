"""Add the calendar to Google or Apple Calendar: a link that keeps itself current.

Two halves with different callers. The signed-in half hands the account its
link and replaces it (`Writer`, so never a token and never a guest). The feed
itself answers to nobody but the secret in its URL — a calendar app sends no
cookie — so it sits on the open router and says 404 to anything it cannot place,
the same 404 for a malformed, an unknown and a replaced token.

What goes in it is deliberately thin: earnings dates, ex-dividend dates, the
tax residence's filing dates and the day a buy-back window clears. Never an
amount or a share count (`api.calendar_feed`).
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from stocks import accounts, i18n, obs
from stocks.accounts import UserPaths
from stocks.api import calendar_feed as feed
from stocks.api.deps import Writer
from stocks.api.routes.earnings import earnings
from stocks.api.security import Who
from stocks.schemas import EarningsCalendar

router = APIRouter(tags=["earnings"])
public = APIRouter(tags=["earnings"])


class CalendarLink(BaseModel):
    #: Under the API's root (`/api/v1` in front); the client adds its origin.
    path: str


def _link(token: str) -> CalendarLink:
    return CalendarLink(path=f"/earnings/feed/{token}/calendar.ics")


@router.post(
    "/earnings/feed", response_model=CalendarLink, summary="This account's calendar link"
)
def link(who: Who, paths: Writer, request: Request) -> CalendarLink:
    """The link to subscribe with, made on the first call and the same after.
    A POST because the first call writes the token."""
    return _link(feed.token_for(paths, _email(who), _lang(request, paths)))


@router.post(
    "/earnings/feed/rotate",
    response_model=CalendarLink,
    summary="Replace the calendar link",
)
def rotate(who: Who, paths: Writer, request: Request) -> CalendarLink:
    """A new link. The old one stops answering at once."""
    token = feed.rotate(paths, _email(who), _lang(request, paths))
    obs.event("calendar_feed.rotated", user=accounts.slug(_email(who)))
    return _link(token)


def _lang(request: Request, paths: UserPaths) -> str:
    """The language the feed will speak: the account's choice, else the one this
    request negotiated (a calendar app sends neither a cookie nor a header)."""
    chosen = accounts.load_prefs(paths.prefs).get("language")
    return i18n.negotiated(chosen, request.headers.get("accept-language"))


def _email(who: Who) -> str:
    # `Writer` is a session and a session always carries one.
    assert who.email is not None
    return who.email


def items(data: EarningsCalendar, lang: str | None) -> list[feed.Item]:
    """What the calendar page shows that is still ahead, as bare days."""

    def t(key: str, **slots: object) -> str:
        return i18n.translate(key, lang, **slots)

    out: list[feed.Item] = []
    for event in data.upcoming:
        if event.date and event.days_until is not None and event.days_until >= 0:
            out.append(
                feed.Item(
                    "print",
                    datetime.fromisoformat(event.date).date(),
                    t("earnings.feed_print", ticker=event.ticker),
                    event.ticker,
                )
            )
    for div in data.dividends:
        if div.days_until >= 0:
            out.append(
                feed.Item(
                    "exdiv",
                    datetime.fromisoformat(div.date).date(),
                    t(
                        "earnings.feed_exdiv_est"
                        if div.projected
                        else "earnings.feed_exdiv",
                        ticker=div.ticker,
                    ),
                    div.ticker,
                )
            )
    for deadline in data.tax_deadlines:
        if deadline.days_until >= 0:
            out.append(
                feed.Item(
                    "tax",
                    datetime.fromisoformat(deadline.date).date(),
                    t(f"earnings.tax_{deadline.key}", year=deadline.year),
                    f"{deadline.key}-{deadline.year}",
                )
            )
    for window in data.repurchase_windows:
        if window.days_until >= 0:
            out.append(
                feed.Item(
                    "rebuy",
                    datetime.fromisoformat(window.date).date(),
                    t("earnings.feed_rebuy", ticker=window.ticker),
                    window.ticker,
                )
            )
    return out


@public.get(
    "/earnings/feed/{token}/calendar.ics",
    name="calendar_feed",
    summary="The calendar feed",
    response_class=Response,
    responses={200: {"content": {"text/calendar": {}}}},
)
def calendar(token: str) -> Response:
    """iCalendar for the account that owns `token`; 404 for anything else."""
    paths = feed.account_for(token)
    if paths is None:
        raise HTTPException(status_code=404)
    lang = accounts.load_prefs(paths.prefs).get("language") or feed.lang_of(paths)
    body = feed.render(items(earnings(paths), lang), token, lang, datetime.now(UTC))
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Cache-Control": "private, max-age=900",
            "Referrer-Policy": "no-referrer",
        },
    )
