"""Sharing the book with named people.

The owner side (`/sharing/grants`) lists, invites, re-sets and revokes. The
viewer side (`/sharing/with-me`, `/sharing/view/{id}`) lists what was offered,
accepts or leaves, and reads. Signed-in sessions only, both sides: a bearer
token names nobody, and "who is looking" is the whole question here.

What a viewer receives is built in `project` and nowhere else, from the
owner's own route functions (`positions`, `summary`, `performance`) so a figure
printed to a viewer is the figure the owner reads, and then cut down to the
whitelist `schemas.circle.SharedBook`. A route that reused the owner's
endpoints under another account would be one forgotten field away from a
leak; this one copies out only what a facet allows.

The doors are quiet on purpose. Whatever the address, inviting answers the
same; whatever is wrong with a grant id (not theirs, revoked, not accepted,
the owner's book gone), viewing answers the same 404.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from stocks import accounts, obs
from stocks.api import deps
from stocks.api.deps import Base, Writer, reporting_currency
from stocks.api.routes.portfolio import holdings, returns
from stocks.api.security import Who
from stocks.portfolio import circle
from stocks.schemas.circle import (
    Facets,
    Grant,
    GrantIn,
    GrantPatch,
    LinkIn,
    LinkMade,
    LinkPreview,
    LinkToken,
    Offer,
    PositionAmounts,
    SharedAmounts,
    SharedBook,
    SharedPerformance,
    SharedPosition,
)

router = APIRouter(prefix="/sharing", tags=["sharing"])

_REFUSALS = {
    "address": "that is not an email address",
    "preset": "unknown preset",
    "self": "that is your own address",
    "full": f"at most {circle.MAX_GRANTS} people",
}


def _me(caller: Who) -> str:
    """The signed-in address. `Writer` already refused guests and tokens."""
    assert caller.kind == "session" and caller.email
    return caller.email


Me = Annotated[str, Depends(_me)]


def _custom(facets: Facets | None) -> dict | None:
    return facets.model_dump() if facets is not None else None


def _row(row: dict) -> Grant:
    return Grant(
        id=row["id"], viewer=row.get("viewer"), preset=row["preset"],
        facets=Facets(**row["facets"]),
        status="expired" if circle.expired(row) else row["status"],
        created=row["created"], accepted=row.get("accepted"),
        expires=row.get("link_expires"),
    )


def _refused(error: circle.Refused) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=_REFUSALS.get(error.reason, "refused"),
    )


# ------------------------------------------------------------------- owner


@router.get("/grants", response_model=list[Grant], summary="Who may see my book")
def grants(paths: Writer) -> list[Grant]:
    return [_row(r) for r in circle.grants(paths)]


@router.post(
    "/grants", response_model=Grant, status_code=status.HTTP_201_CREATED,
    summary="Invite someone by email",
)
def invite(body: GrantIn, paths: deps.CircleInvite, me: Me) -> Grant:
    """Invite an address. The answer is the same whether or not the address
    has an account here: nothing in it says who uses the app. The invited
    person sees it in their inbox and has to accept before they see anything."""
    try:
        row, fresh = circle.invite(paths, me, body.email, body.preset,
                                   _custom(body.facets))
    except circle.Refused as error:
        raise _refused(error) from error
    if fresh:
        obs.event("circle.invited", preset=row["preset"])
        _announce(me, row["viewer"])
    return _row(row)


@router.post(
    "/links", response_model=LinkMade, status_code=status.HTTP_201_CREATED,
    summary="Make a one-use invitation link",
)
def make_link(body: LinkIn, paths: deps.CircleInvite, me: Me) -> LinkMade:
    """An invitation for whoever opens it first, signed in and accepting. The
    token is in this answer and nowhere else; lose it and make another."""
    try:
        row, token = circle.make_link(paths, me, body.preset, _custom(body.facets))
    except circle.Refused as error:
        raise _refused(error) from error
    obs.event("circle.link_made", preset=row["preset"])
    return LinkMade(grant=_row(row), token=token)


@router.patch("/grants/{grant_id}", response_model=Grant, summary="Change what one sees")
def change(grant_id: str, body: GrantPatch, paths: Writer) -> Grant:
    try:
        row = circle.change(paths, grant_id, body.preset, _custom(body.facets))
    except circle.Refused as error:
        raise _refused(error) from error
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such grant")
    return _row(row)


@router.delete(
    "/grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT,
    summary="Stop sharing with one person",
)
def revoke(grant_id: str, paths: Writer) -> Response:
    if not circle.revoke(paths, grant_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such grant")
    obs.event("circle.revoked")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ viewer


def _offer(item: dict) -> Offer:
    row = item["grant"]
    return Offer(id=row["id"], owner=item["owner"], preset=row["preset"],
                 facets=Facets(**row["facets"]), status=row["status"],
                 created=row["created"], accepted=row.get("accepted"))


@router.get("/with-me", response_model=list[Offer], summary="Books shared with me")
def with_me(_: Writer, me: Me) -> list[Offer]:
    return [_offer(i) for i in circle.offered(me)]


@router.post(
    "/with-me/{grant_id}/accept", response_model=Offer,
    summary="Accept an invitation",
)
def accept(grant_id: str, _: Writer, me: Me) -> Offer:
    if not circle.accept(me, grant_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such invitation")
    obs.event("circle.accepted")
    return next(_offer(i) for i in circle.offered(me) if i["grant"]["id"] == grant_id)


@router.delete(
    "/with-me/{grant_id}", status_code=status.HTTP_204_NO_CONTENT,
    summary="Decline an invitation or stop looking",
)
def leave(grant_id: str, _: Writer, me: Me) -> Response:
    if not circle.leave(me, grant_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such invitation")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/links/preview", response_model=LinkPreview,
    summary="What a link would let me see",
)
def preview_link(body: LinkToken, _: deps.LinkTry, me: Me) -> LinkPreview:
    hit = circle.peek(body.token, me)
    if hit is None:
        raise _gone()
    row = hit["row"]
    return LinkPreview(owner=hit["owner"], preset=row["preset"],
                       facets=Facets(**row["facets"]))


@router.post(
    "/links/redeem", response_model=Offer, summary="Accept an invitation link",
)
def redeem_link(body: LinkToken, _: deps.LinkTry, me: Me) -> Offer:
    """Bind the link to the signed-in address and accept it in one step; the
    link is spent either way."""
    row = circle.redeem(body.token, me)
    if row is None:
        raise _gone()
    obs.event("circle.accepted", via="link")
    return next(_offer(i) for i in circle.offered(me) if i["grant"]["id"] == row["id"])


@router.get("/view/{grant_id}", response_model=SharedBook, summary="Read a shared book")
def view(grant_id: str, mine: Writer, me: Me, base: Base = None) -> SharedBook:
    """The owner's book as the grant allows, in the reader's own currency."""
    hit = circle.resolve(me, grant_id)
    if hit is None:
        raise _gone()
    owner, row = hit
    try:
        theirs = deps.resolve_account(owner)
    except HTTPException as error:
        if error.status_code == status.HTTP_404_NOT_FOUND:
            raise _gone() from error
        raise
    return project(theirs, owner, row, reporting_currency(mine, base))


def _gone() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="not available")


# -------------------------------------------------------------- projection


def project(paths: accounts.UserPaths, owner: str, row: dict, ccy: str) -> SharedBook:
    """`paths`'s book cut down to what `row`'s facets allow.

    Each field is copied by name into the whitelist model; nothing is dropped
    from a bigger object, so a field added to `Position` tomorrow reaches no
    viewer until it is named here. The rules the cut keeps:

    * `weight` plus any one absolute amount reveals the total, so amounts are
      all-or-nothing (`amounts`), and `day` — an amount — is never sent
      without it, only `day_pct`.
    * Custody (which broker) is never sent: it names an account.
    * `shares` times a public price is a value, so `shares` is an amount too.
    """
    facets = Facets(**row["facets"])
    table = holdings.positions(paths, ccy)
    book = SharedBook(
        grant=row["id"], owner=owner, facets=facets, base=ccy,
        count=len(table.positions), unpriced=table.unpriced,
    )
    if facets.composition == "count":
        return book
    for p in table.positions:
        shown = SharedPosition(ticker=p.ticker, weight=p.weight)
        if facets.performance:
            shown.pnl_pct, shown.day_pct = p.pnl_pct, p.day_pct
            shown.week_pct, shown.month_pct = p.week_pct, p.month_pct
        if facets.amounts:
            shown.amounts = PositionAmounts(
                shares=p.shares, cost=p.cost, value=p.value, pnl=p.pnl)
        book.positions.append(shown)
    if facets.performance or facets.amounts:
        total = holdings.summary(paths, ccy)
        perf = returns.performance(paths, ccy)
        if facets.performance:
            book.performance = SharedPerformance(
                start=perf.start, end=perf.end,
                twr_cumulative=perf.twr_cumulative,
                twr_annualised=perf.twr_annualised, twr_is_annual=perf.twr_is_annual,
                twr_volatility=perf.twr_volatility,
                twr_max_drawdown=perf.twr_max_drawdown,
                irr=perf.irr, irr_annualised=perf.irr_annualised,
                pnl_pct=total.pnl_pct,
            )
        if facets.amounts:
            book.amounts = SharedAmounts(
                value=total.value, cost=total.cost, pnl=total.pnl,
                injected=perf.injected,
            )
    return book


# ----------------------------------------------------------------- invites


def _announce(owner: str, viewer: str) -> None:
    """Tell the invited address, once. An account that exists hears on its own
    devices; one that does not gets an email, if the deployment sends any."""
    from stocks.i18n import translate
    from stocks.notify import links, mail, webpush

    with obs.swallow("circle.announce"):
        theirs = circle.account(viewer, "prefs", "push")
        if not circle.may_notify(viewer):
            obs.event("circle.notice_held")
            return
        if theirs.prefs.exists():
            lang = accounts.load_prefs(theirs.prefs).get("language")
            webpush.send_all(theirs.push, {
                "title": translate("notify.circle_title", lang),
                "body": translate("notify.circle_body", lang, owner=owner),
                "url": "/shared", "tag": "circle",
            }, topic="circle")
            return
        if not mail.configured():
            return
        url = links.page_url("") or ""
        subject = translate("email.circle_subject", None, owner=owner)
        text = translate("email.circle_text", None, owner=owner, url=url)
        import html

        mail.send(viewer, subject, f"<p>{html.escape(text)}</p>", text, tag="circle")

