"""The apps a person let into their account through the MCP connector.

Profile lists them and offers "Revoke"; this is the read and the revoke. Both
are a session's only, like a write: the list names which assistants can read
the book, and a bearer token — which can name any account — has no business
asking that about somebody else, let alone ending it.

What a connection is lives in `connector/store.py`; nothing here sees a token
or a hash, only the row Profile draws.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, status
from pydantic import BaseModel, Field

from stocks import obs
from stocks.api.deps import Writer
from stocks.api.security import Authed
from stocks.config import PROJECT_ROOT

router = APIRouter(tags=["connections"])


class Connection(BaseModel):
    id: str
    client_name: str = Field(description="What the app called itself.")
    verified: bool = Field(
        description=(
            "True when the app identified itself by a metadata document at its "
            "own https address; false for a self-registered name, which anyone "
            "can choose."
        )
    )
    redirect_host: str = Field(description="Where the approval was sent back to.")
    can_write: bool = Field(
        default=False,
        description=(
            "True when the person also ticked editing on the consent screen: "
            "the app may change the book, the watchlist and the memory."
        ),
    )
    created: datetime
    used: datetime = Field(description="The last time it was issued a token.")
    expires: datetime = Field(description="When it lapses unless used again.")


class Connections(BaseModel):
    url: str | None = Field(
        description=(
            "The MCP server address to add to Claude; null while the "
            "connector is not running on this deployment."
        )
    )
    connections: list[Connection]
    logos: dict[str, str | None] = Field(
        default_factory=dict,
        description=(
            "Each app the card explains, by id, to its same-origin brand mark; "
            "null for one with no brand (\"other\") or whose mark could not "
            "be fetched."
        ),
    )


#: The apps the card explains — `ConnectorCard.APPS`.
App = Literal["claude", "claude_code", "chatgpt", "codex", "gemini", "cursor",
              "vscode", "windsurf", "lechat", "other"]

#: Where each app's mark is fetched from, once, then served from this host.
#: Claude Code wears Claude's, Codex OpenAI's: those are the marks they show.
_DOMAINS: dict[str, str | None] = {
    "claude": "claude.ai",
    "claude_code": "claude.ai",
    "chatgpt": "chatgpt.com",
    "codex": "openai.com",
    "gemini": "gemini.google.com",
    "cursor": "cursor.com",
    "vscode": "code.visualstudio.com",
    "windsurf": "windsurf.com",
    "lechat": "chat.mistral.ai",
    "other": None,
}


def _logos() -> dict[str, str | None]:
    from stocks import loaders

    return {app: loaders.app_logo(app, domain) for app, domain in _DOMAINS.items()}


def _when(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, tz=UTC)


#: Where a reader was sent to the Claude tab from. Closed, so a log field is
#: never whatever a URL said: "profile" is the tab picked by hand.
Source = Literal["profile", "chat", "news", "tour"]


@router.get("/connections", response_model=Connections,
            summary="Apps connected to this account")
def connections(
    caller: Authed,
    _account: Writer,
    seen_from: Annotated[Source | None, Query(
        alias="from",
        description=(
            "Set on the card's first read only, naming what sent the reader "
            "there; logged as `connector.card`. A refresh leaves it off."
        ),
    )] = None,
) -> Connections:
    from stocks.connector import store
    from stocks.connector.server import door

    assert caller.email is not None  # `Writer` let only a session through
    rows = store.ledger().grants_for(caller.email)
    if seen_from is not None:
        obs.event("connector.card", src=seen_from, connected=len(rows),
                  open=door.url is not None)
    return Connections(
        url=door.url,
        connections=[
            Connection(
                id=r["id"],
                client_name=r["client_name"] or r["redirect_host"],
                verified=r["client_kind"] == "cimd",
                redirect_host=r["redirect_host"],
                can_write=bool(r.get("write")),
                created=_when(r["created"]),
                used=_when(r["used"]),
                expires=_when(r["expires"]),
            )
            for r in rows
        ],
        logos=_logos(),
    )


@router.delete("/connections/{grant}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Revoke one connected app")
def revoke(
    caller: Authed,
    _account: Writer,
    grant: str = Path(max_length=64, pattern=r"^g_[0-9a-f]+$"),
) -> None:
    """End one connection now: its tokens stop working on their next call.

    404 for a connection that is not this account's, gone or never was — the
    same answer for all three, so the id of somebody else's connection is
    not something this can confirm.
    """
    from stocks.connector import store

    assert caller.email is not None
    if not store.ledger().revoke(grant, email=caller.email):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="no such connection")




class Copied(BaseModel):
    what: Literal["url", "command"]
    app: App | None = Field(None, description="The app the card was explaining.")


#: Why it did not work, as the card offers it — `shell/ConnectorOutcome.tsx`.
Reason = Literal["not_found", "error", "plan", "no_answer", "other"]


class Outcome(BaseModel):
    app: App = Field(description="The app whose steps the reader followed.")
    worked: bool
    reason: Reason | None = Field(
        None, description="Only with `worked: false`: what went wrong."
    )
    note: str = Field(
        "",
        max_length=500,
        description=(
            "The reader's own words, filed with the in-app feedback, never logged."
        ),
    )
    src: Literal["profile", "tour"] = Field(
        "profile", description="Where the steps were: Profile's MCP tab or the wizard."
    )
    copied: bool = Field(
        False, description="Whether the address or command was copied on that screen."
    )
    lang: str = Field("", max_length=8, description="The reader's language.")


@router.post("/connections/outcome", status_code=status.HTTP_204_NO_CONTENT,
             summary="Say whether connecting an app worked")
def outcome(caller: Authed, account: Writer, body: Outcome) -> None:
    """The reader's answer under an app's steps, set beside what the server saw.

    Logged as `connector.outcome` with the account's connections as they stand
    (how many, the newest one's app and age), so "it did not work" can be told
    apart from "it worked but they never got as far as Allow", and "it worked"
    with no connection behind it is visible too. A "no" is also filed as a bug
    report with the in-app feedback (page `connector:<app>`), so triage sees it
    and `stocks feedback-reply` can answer it; the note only goes there.
    """
    from stocks.connector import store
    from stocks.connector.server import door
    from stocks.web import feedback

    assert caller.email is not None
    rows = store.ledger().grants_for(caller.email)
    newest = max(rows, key=lambda r: r["created"], default=None)
    now = int(datetime.now(UTC).timestamp())
    reason = None if body.worked else (body.reason or "other")
    newest_app = (
        (newest["client_name"] or newest["redirect_host"])[:40] if newest else "-"
    )
    newest_s = now - int(newest["created"]) if newest else -1
    obs.event("connector.outcome", app=body.app, worked=body.worked,
              reason=reason or "-", src=body.src, copied=body.copied,
              note=len(body.note.strip()), open=door.url is not None,
              grants=len(rows), newest_app=newest_app, newest_s=newest_s)
    if body.worked:
        return
    lines = [
        f"MCP {body.app}: did not work ({reason}).",
        body.note.strip(),
        f"[src={body.src} copied={body.copied} grants={len(rows)} "
        f"newest={newest_app} {newest_s}s ago]",
    ]
    feedback.submit(
        "\n".join(line for line in lines if line),
        "bug",
        page=f"connector:{body.app}",
        sender="owner" if account.root == PROJECT_ROOT else account.root.name,
        lang=body.lang,
    )


@router.post("/connections/copied", status_code=status.HTTP_204_NO_CONTENT,
             summary="Note that the connector address was copied")
def copied(caller: Authed, _account: Writer, body: Copied) -> None:
    """The step between seeing the card and the app registering: nothing else
    tells a reader who never got as far as the app from one who never tried."""
    obs.event("connector.copy", what=body.what, app=body.app or "-")
