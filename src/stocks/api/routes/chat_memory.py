"""The assistant's saved memories, for the reader to see and correct.

What the chat keeps about an account (`chat/learnings.py`) rides in every
system prompt, so it is the one piece of the assistant's state a reader most
needs to be able to read — and the one they must be able to change without
asking the assistant nicely. This router is that screen's backend: the list,
an edit, a delete, a "forget everything", and an add for a reader who would
rather type a memory than say it.

A chat turn files the same changes itself ("recuerda que…", `engine.remember`)
and says so on the turn (`learned`); an undo on that line is a call here, and
so is "replace" — letting a new memory take the place of one it clashes with.

The weekly tidy-up's proposals (`chat/memory_review.py`) are listed here too,
and applied or dismissed here: they are only ever proposals.

Reads are `Account` (a guest reads the empty list of the shared demo book),
writes `Writer`: a session, never a token — a bearer that could edit this list
could edit what every account's assistant believes about its user.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from stocks import accounts
from stocks.accounts import UserPaths
from stocks.api.deps import Account, Writer
from stocks.chat import engine, learnings, market, memory_review

router = APIRouter(prefix="/chat/memories", tags=["chat"])


class MemoryChange(BaseModel):
    """Why a memory changed, as `learnings.history` keeps it. `why` is
    "said" (restated with other figures), "learned" (read from the user's
    message, quoted in `said`), "edited" (by hand), "replaced" (another
    memory took the place of one that said `was`), "review" (a tidy-up
    proposal, `reason`) or "book" (a trade: `ticker`, `event` "closed" or
    "opened", on day `on`). `was` is what it said before, when it was
    reworded."""

    day: str
    why: Literal["said", "learned", "edited", "replaced", "review", "book"]
    was: str | None = None
    said: str | None = None
    reason: str | None = None
    ticker: str | None = None
    event: str | None = None
    on: str | None = None


class Memory(BaseModel):
    """One saved memory.

    `source` says where it came from: "chat" when it was said in a
    conversation that still exists (`thread`, `thread_title`), "deleted" when
    that conversation has since been deleted — the memory outlives it — and
    "manual" when it was typed into the memory screen."""

    id: str
    text: str
    kind: str
    tickers: list[str]
    source: Literal["chat", "deleted", "manual"]
    thread: str | None
    thread_title: str | None
    created: str
    updated: str
    # The ISO day it stops holding (None = for good), and whether that is
    # behind us: an expired memory is kept on the list and out of the prompt.
    until: str | None = None
    expired: bool = False
    # How often the reader's own questions touched it (`learnings.note_used`).
    uses: int = 0
    last_used: str | None = None
    # What it said before it was reworded, newest last.
    replaced: list[str] = []
    # Why it changed, oldest first (at most `learnings.MAX_HISTORY`).
    history: list[MemoryChange] = []


class SavedMemory(Memory):
    """An add's outcome: "added", "updated" when the words corrected a kept
    memory (`before` is what it said), "known" when it was kept already.
    `related` is a kept memory the new one may clash with."""

    op: Literal["added", "updated", "known"] = "added"
    before: str | None = None
    related: Memory | None = None


class TidySuggestion(BaseModel):
    """One change the weekly tidy-up proposes (`memory_review.Proposal`):
    drop the memories in `ids`, merge them into `text`, reword the one in
    `ids` to `text`, or retire it (it ends, and stays listed). `reason` is
    "expired", "idle", "same", "model" — with the model's own `note` — or
    "book": a trade in `ticker` that `event` ("closed" or "opened") the
    position on day `on`, after the memory was said."""

    sid: str
    action: Literal["drop", "merge", "reword", "retire"]
    ids: list[str]
    reason: str
    text: str = ""
    note: str = ""
    ticker: str = ""
    event: str = ""
    on: str = ""


class Memories(BaseModel):
    memories: list[Memory]
    # The account's switches (`PATCH /chat/settings`), so the screen can say
    # "memory is off" above a list that is no longer read.
    enabled: bool
    recall: bool
    max: int = learnings.MAX_ITEMS
    max_chars: int = learnings.MAX_CHARS
    kinds: list[str] = list(learnings.KINDS)
    # The memory a full list offers to let go (`learnings.suggest_drop`);
    # None while there is room.
    suggest_drop: str | None = None
    suggestions: list[TidySuggestion] = []


class _Kinded(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Guessed from the wording when absent (`learnings.guess_kind`).
    kind: str | None = None

    @field_validator("kind")
    @classmethod
    def _known(cls, value: str | None) -> str | None:
        if value is not None and value not in learnings.KINDS:
            raise ValueError(f"kind must be one of {', '.join(learnings.KINDS)}")
        return value


# The routine ceiling: a routine may be that long, and anything else is cut to
# MAX_CHARS by `learnings` itself rather than refused.
class NewMemory(_Kinded):
    text: str = Field(min_length=1, max_length=learnings.MAX_ROUTINE_CHARS)


class EditMemory(_Kinded):
    """Only the fields sent are changed."""

    text: str | None = Field(default=None, min_length=1,
                             max_length=learnings.MAX_ROUTINE_CHARS)
    # An ISO day; "" or null makes it hold for good.
    until: str | None = Field(default=None, max_length=10)


class Replace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    old: str = Field(min_length=1, max_length=64)


class Settle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["apply", "dismiss"]


class Settled(BaseModel):
    op: Literal["apply", "dismiss"]
    changes: list[dict]


def _titles(paths: UserPaths) -> dict[str, str]:
    from stocks.chat import conversations

    if not paths.chat.exists():
        return {}
    return {c["id"]: c["title"] for c in conversations.list_conversations(paths.chat)}


def _out(item: learnings.Learning, titles: dict[str, str],
         used: dict[str, dict] | None = None, day: str = "") -> Memory:
    if not item.thread:
        source = "manual"
    else:
        source = "chat" if item.thread in titles else "deleted"
    use = (used or {}).get(item.id) or {}
    return Memory(
        id=item.id, text=item.text, kind=item.kind, tickers=list(item.tickers),
        source=source, thread=item.thread or None,
        thread_title=titles.get(item.thread) if item.thread else None,
        created=item.created, updated=item.updated,
        until=item.until or None,
        expired=item.expired(day or learnings._today()),
        uses=int(use.get("n") or 0), last_used=use.get("last") or None,
        replaced=list(item.replaced),
        history=[MemoryChange(**h) for h in item.history],
    )


def _missing(lid: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                         detail=f"no memory {lid}")


def _unfit(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                         detail=str(exc))


@router.get("", response_model=Memories, summary="What the assistant remembers")
def memories(paths: Account) -> Memories:
    """Every saved memory, oldest first — the order they ride in the prompt."""
    prefs = accounts.load_prefs(paths.prefs)
    titles = _titles(paths)
    items = learnings.load(paths.learnings)
    used = learnings.usage(paths.learnings)
    least = (learnings.suggest_drop(items, used)
             if len(items) >= learnings.MAX_ITEMS else None)
    return Memories(
        memories=[_out(i, titles, used) for i in items],
        enabled=engine.memory_on(prefs),
        recall=engine.recall_on(prefs),
        suggest_drop=least.id if least else None,
        suggestions=[TidySuggestion(**p.as_dict())
                     for p in memory_review.pending(paths.learnings)],
    )


@router.post("", response_model=SavedMemory,
             status_code=status.HTTP_201_CREATED, summary="Add a memory")
def add(body: NewMemory, paths: Writer) -> SavedMemory:
    """Save one statement, typed rather than said. The same statement twice is
    one memory, refreshed; the same with other figures corrects the one kept
    (`op` "updated"); a full list is a 409 the reader resolves by deleting
    one — nothing is evicted behind their back."""
    tickers = market.mentioned(body.text, market.watchlist_names(paths.watchlist),
                               lookup=lambda _name: "")
    try:
        done = learnings.save(paths.learnings, body.text, kind=body.kind,
                              tickers=tickers)
    except learnings.Full as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"memory is full ({learnings.MAX_ITEMS}); delete one first",
        ) from exc
    except ValueError as exc:
        raise _unfit(exc) from exc
    titles = _titles(paths)
    return SavedMemory(
        **_out(done.item, titles).model_dump(), op=done.op,
        before=done.before or None,
        related=_out(done.related, titles) if done.related else None)


class Summary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # What another assistant wrote about the user, pasted whole.
    text: str = Field(min_length=1, max_length=20_000)


class Statements(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The reviewed lines, as the reader left them; at most MAX_IMPORT are kept.
    statements: list[str] = Field(min_length=1, max_length=50)


class Statement(BaseModel):
    text: str
    kind: str


class MemoryPreview(BaseModel):
    statements: list[Statement]
    # How many more the summary held than one import keeps.
    over: int
    room: int


class Brought(BaseModel):
    added: int
    updated: int
    known: int
    left_out: int


@router.post("/import/preview", response_model=MemoryPreview,
             summary="Split a pasted summary into memories, saving nothing")
def import_preview(body: Summary, paths: Writer) -> MemoryPreview:
    """The statements `import` would keep, for the reader to review first:
    every memory rides in every prompt, so what is saved is chosen, never
    poured in. Nothing is written."""
    found = learnings.split(body.text)
    room = max(0, learnings.MAX_ITEMS - len(learnings.load(paths.learnings)))
    return MemoryPreview(
        statements=[Statement(text=t, kind=learnings.import_kind(t))
                    for t in found[:learnings.MAX_IMPORT]],
        over=max(0, len(found) - learnings.MAX_IMPORT), room=room)


@router.post("/import", response_model=Brought,
             summary="Save reviewed statements as separate memories")
def import_statements(body: Statements, paths: Writer) -> Brought:
    """Each statement becomes its own memory through the same path as a typed
    one: repeats refresh, corrected figures update, nothing is evicted, and
    none becomes a routine."""
    done = learnings.bring(paths.learnings, body.statements)
    return Brought(added=done.added, updated=done.updated, known=done.known,
                   left_out=done.left_out)


@router.patch("/{lid}", response_model=Memory, summary="Reword a memory")
def edit(lid: str, body: EditMemory, paths: Writer) -> Memory:
    until = (body.until or "") if "until" in body.model_fields_set else None
    try:
        item = learnings.edit(paths.learnings, lid, text=body.text,
                              kind=body.kind, until=until)
    except ValueError as exc:
        raise _unfit(exc) from exc
    if item is None:
        raise _missing(lid)
    return _out(item, _titles(paths), learnings.usage(paths.learnings))


@router.post("/{lid}/replace", response_model=Memory,
             summary="Let a memory replace another")
def supersede(lid: str, body: Replace, paths: Writer) -> Memory:
    """Memory `lid` takes the place of `old`: `old` is deleted, its words
    kept as what `lid` replaced. 404 when either is gone."""
    done = learnings.supersede(paths.learnings, lid, body.old)
    if done is None:
        raise _missing(body.old if lid != body.old else lid)
    return _out(done[0], _titles(paths), learnings.usage(paths.learnings))


@router.post("/suggestions/{sid}", response_model=Settled,
             summary="Apply or dismiss a tidy-up proposal")
def settle(sid: str, body: Settle, paths: Writer) -> Settled:
    """404 when the proposal is not open any more — settled already, or
    about a memory deleted since."""
    done = memory_review.settle(paths.learnings, sid, body.action)
    if done is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"no open suggestion {sid}")
    return Settled(**done)


@router.delete("/{lid}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Forget one memory")
def drop(lid: str, paths: Writer) -> None:
    """404 on an unknown id rather than a silent 204, like a thread's delete:
    an undo that removed nothing must not look like one that worked."""
    if learnings.drop(paths.learnings, lid) is None:
        raise _missing(lid)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT,
               summary="Forget every memory")
def clear(paths: Writer) -> None:
    """The whole list, gone. Conversations are not touched: they are the
    threads list, deleted one by one, and whether answers may search them is
    the `recall` switch."""
    learnings.clear(paths.learnings)
