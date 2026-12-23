"""The app was opened: date the visit, and say what is waiting unread.

The shell calls this on every opening and each time the app comes back to the
front. Two things need it. The scheduled runs go to accounts that use the app
(`notify/schedule.py`), and a session outlives its sign-in by weeks, so the
visit is what dates them. And a pressed notification does not always reach its
thread — an iPhone app may be launched on its start page instead — so the app
asks what the reader was last told about and has not opened.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from stocks import accounts, obs
from stocks.api.deps import Writer

router = APIRouter(tags=["account"])


class Visit(BaseModel):
    """`reading` is the thread on screen, if the assistant is open on one:
    it is read, whatever was sent about it."""

    model_config = {"extra": "forbid"}

    reading: str | None = Field(default=None, max_length=64)


class Unread(BaseModel):
    id: str = Field(description="The thread.")
    title: str
    # The question was left without an answer (`mark_unanswered`).
    failed: bool = False
    summary: bool = Field(
        description="The daily summary; an answer to the reader otherwise."
    )
    at: int = Field(description="When the reader was notified, epoch seconds.")


class Waiting(BaseModel):
    unread: Unread | None = Field(
        default=None,
        description="The newest thread the reader was notified of in the last "
        "day and has not opened.",
    )


@router.post("/visit", response_model=Waiting, summary="The app was opened")
def visit(body: Visit, paths: Writer) -> Waiting:
    from stocks.chat import conversations

    with obs.swallow("visit.stamp"):
        accounts.stamp_visit(paths)
    if not paths.chat.exists():
        return Waiting()
    if body.reading:
        conversations.mark_read(body.reading, paths.chat)
    found = conversations.latest_unread(paths.chat)
    return Waiting(unread=Unread(**found) if found else None)
