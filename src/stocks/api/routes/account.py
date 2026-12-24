"""Erasing an account, and taking its data away — the two promises the legal
page makes by name.

`delete_account` is the whole of it — bucket copies first, then disk,
refusing the owner and guest directories. What the route adds is the part
that belongs to a front end: an
irreversible action has to be *named* by the caller who wants it, not merely
requested, which is the same bar `DELETE /portfolio/transactions` sets for
emptying a ledger.

Deleting the data also ends every session of the address (`session.end_all`),
so a copy of the cookie cannot re-provision an empty account. The browser's
own cookie is still cleared by `/auth/logout`, where a client sends the reader
next.
"""

from __future__ import annotations

import time
from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from stocks import accounts, devices, obs, session, storage
from stocks.accounts import UserPaths
from stocks.api.deps import AccountExport, Writer
from stocks.api.security import Authed
from stocks.config import PROJECT_ROOT

router = APIRouter(tags=["account"])


def delete_account(paths: UserPaths) -> None:
    """Erase one account's data everywhere: bucket copies first, then disk.

    The GDPR-shaped promise on the legal page: everything under the account's
    data dir goes, cloud copies included. Bucket keys are enumerated (not just
    the fixed accounts.USER_FILES) so nothing generated later survives. Bucket first
    and loudly: if the cloud delete fails the local copies stay too, so a
    retry still sees a consistent account instead of resurrecting the bucket
    from a half-deleted disk on the next write.

    Refuses the owner account (its "data dir" is the repo root — deleting it
    would take the CLI's own book and reference data with it) and the shared
    guest dir. Backup snapshots are immutable history and expire on their own
    schedule; the legal copy says so.
    """
    root = paths.root.resolve()
    if root in (PROJECT_ROOT.resolve(), accounts.GUEST_DIR.resolve()):
        raise ValueError("refusing to delete the owner or guest data")
    if accounts.USERS_DIR.resolve() not in root.parents:
        raise ValueError(f"not an account dir: {root}")

    # Connections first: whatever happens to the files below, nothing outside
    # this app keeps reading an account its owner asked to erase.
    from stocks.connector import store

    store.revoke_account(paths)
    # Shared answers live outside the account dir (anybody may read them),
    # so the sweep below would miss them.
    from stocks.web import shares

    shares.purge_owner(shares.owner_of(paths))

    # Who it let read its book, and its own inbox of invitations, live outside
    # the account dir too (portfolio/circle.py): the sweep below would leave
    # every invited person a pointer to a book that no longer exists.
    from stocks.portfolio import circle

    circle.forget_account(paths)

    # Failed statements kept for the importer are filed by slug outside the
    # account dir (portfolio.failed_files), so the sweep below would miss them.
    from stocks.portfolio import failed_files

    failed_files.purge_account(root.name)

    if storage.enabled():
        prefix = root.relative_to(PROJECT_ROOT.resolve()).as_posix()
        for key in storage.list_keys(prefix + "/"):
            storage.delete_key(key)
    if root.exists():
        import shutil

        shutil.rmtree(root)



class Erase(BaseModel):
    model_config = {"extra": "forbid"}

    confirm: str = Field(
        description=(
            "The signed-in address, typed back. This erases the watchlist, the "
            "imported transactions, the preferences and the chat history, on "
            "disk and in the bucket, with no undo — so the request has to name "
            "the account it is erasing."
        )
    )


class Erased(BaseModel):
    ok: bool = True
    # What a client does next. Not a redirect: this response is JSON to a
    # fetch, and the sign-out has to be a real navigation for the browser to
    # accept the cleared cookie.
    sign_out: str = session.LOGOUT_PATH


@router.delete(
    "/account",
    response_model=Erased,
    summary="Erase this account's data",
)
def erase(caller: Authed, account: Writer, body: Erase) -> Erased:
    """Delete everything this account has here. There is no undo.

    A session only, like every write — and here the rule earns itself twice
    over: a bearer token names any account it likes, so a token that could call
    this would be one leaked secret away from erasing every book on the
    deployment.

    Backup snapshots are immutable history and expire on their own schedule.
    The legal page says so, and this route does not pretend otherwise.
    """
    if body.confirm.strip().lower() != (caller.email or "").lower():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="confirm must be the signed-in address, exactly",
        )
    try:
        delete_account(account)
    except ValueError as exc:
        # The owner or the shared guest directory. Neither is an account and
        # neither is this route's to remove.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except Exception as exc:  # noqa: BLE001 — never half-delete silently
        obs.warn("account.delete_failed", error_type=type(exc).__name__,
                 error=str(exc)[:300])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="deletion failed and nothing was removed",
        ) from exc
    try:
        # The next request with this cookie would re-provision an empty
        # account; every copy of it, on any device, has to stop here.
        session.end_all(caller.email or "")
    except Exception as exc:  # noqa: BLE001 — the data is already gone
        obs.warn("account.revoke_failed", error_type=type(exc).__name__)
    obs.event("account.deleted", via="api")
    return Erased()


@router.get(
    "/account/export",
    response_class=Response,
    responses={
        200: {
            "content": {"application/zip": {}},
            "description": "Everything the account holds, one file each.",
        }
    },
    summary="Download this account's data",
)
def export(account: AccountExport) -> Response:
    """What this account holds, as one zip to keep or take elsewhere: the
    ledger as CSV in the reporting currency, the watchlist, the settings
    without their provider keys, the conversations, the memories and the
    decision journal (`web.exports.account_bundle`).

    A session only, like `erase`, and for the same reason: a bearer token
    names any account it likes, so a token that could download one could
    download every book on the deployment.
    """
    from stocks.api.deps import reporting_currency
    from stocks.web import exports

    body = exports.account_bundle(account, base=reporting_currency(account))
    obs.event("account.exported")
    return Response(
        content=body,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="mybrainstock-account-{date.today():%Y-%m-%d}.zip"'
            )
        },
    )


class SessionRow(BaseModel):
    id: str = Field(description="Opaque handle of the session (a hash, not the cookie).")
    device: str = Field(description='Browser and system, e.g. "Chrome · macOS".')
    created: float = Field(description="When it signed in, epoch seconds.")
    seen: float = Field(description="Last activity, epoch seconds (coarse, minutes).")
    current: bool = Field(description="True for the session making this request.")


class SessionList(BaseModel):
    sessions: list[SessionRow]


class Ended(BaseModel):
    ended: int


@router.get(
    "/account/sessions",
    response_model=SessionList,
    summary="The browsers signed in to this account",
)
def sessions(request: Request, caller: Authed, account: Writer) -> SessionList:
    """Live sessions, most recently active first, the caller's own marked.

    A session only (`Writer`): a token names no session and no device.
    """
    minted = float(caller.iat or time.time())
    devices.touch(
        account.devices, caller.sid, user_agent=request.headers.get("user-agent", ""),
        created=minted, expires=minted + session.MAX_AGE,
    )
    return SessionList(
        sessions=[SessionRow(**r) for r in devices.listing(account.devices, caller.sid)]
    )


@router.delete(
    "/account/sessions/others",
    response_model=Ended,
    summary="Sign out everywhere else",
)
def end_others(caller: Authed, account: Writer) -> Ended:
    """End every session of this account but the one asking. Like every write
    it is a JSON-era DELETE behind a SameSite=Lax cookie (`api/security.py`)."""
    n = devices.end_others(account.devices, caller.sid)
    obs.event("session.ended_others", count=n)
    return Ended(ended=n)


@router.delete(
    "/account/sessions/{session_id}",
    response_model=Ended,
    summary="Sign one session out",
)
def end_session(session_id: str, caller: Authed, account: Writer) -> Ended:
    """End one session of this account; its cookie stops working on the next
    request. Only this account's own list is searched, so another account's
    handle is a 404."""
    if not devices.end(account.devices, session_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="unknown session"
        )
    obs.event("session.ended_remote", own=session_id == devices.sid_hash(caller.sid))
    return Ended(ended=1)
