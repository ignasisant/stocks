"""One account's assistant conversations: the chat book in chat.json.

Several threads per account, one of them active, the daily cards and the
scheduled runs filed as threads of their own. Every write is a locked
read-modify-write of the whole book, mirrored to the bucket.
"""

from __future__ import annotations

import functools
import inspect
import json
import uuid
from collections.abc import Container, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from stocks import obs, userstore
from stocks.chat import memory

# The bucket mirror every write here goes through: a failure is logged, never
# raised into a request whose local write already landed. A name of its own
# so the tests that count mirrored files patch one place.
_persist = userstore.persist


# ------------------------------------------------------------- chat threads
# The assistant keeps several conversations per account — each with an id, a
# title and timestamps, one of them active — persisted like prefs so they
# survive a reload, a new session or an ephemeral redeploy, and mirrored to
# the bucket.
#
# All of them live in a single chat.json ({"version", "active",
# "conversations"}) rather than one file per thread: the whole per-account
# sync path (accounts.USER_FILES, storage.restore_once, _persist) is built on a fixed
# tuple of paths, so a directory of threads would need its own bucket keying
# and orphan cleanup for nothing the user can see.
#
# load_chat/save_chat keep their original list-of-turns signature and act on
# the active conversation, so the headless engine never
# had to learn about threads.

CHAT_VERSION = 2
MAX_CONVERSATIONS = 50  # oldest by last use pruned first; never the active one
# A thread nobody has written in for this long is dropped — on read, so every
# reader agrees (`load_book`), and from the file on the next write. Never the
# active one: it is the thread the next turn lands in, however old. "Written
# in" is `updated`: opening, rating or renaming a thread is not a use.
KEEP_DAYS = 30
# Home's daily cards are filed as threads of their own (save_card_thread), one
# a day. The ones nobody wrote in are kept on a budget of their own: a month of
# cards must not push the reader's conversations out of MAX_CONVERSATIONS. Nor
# out of sight: the panel's list leaves them out (`list_conversations`, cards=
# False) until the reader opens one or writes in it — the list is what they
# said, not what they were told. A card the briefing pushed (mark_scheduled),
# and the evening and weekly runs filed before they were retired on
# 2026-11-10, are the exception to "out of sight": they are listed in a section
# of their own, which is how a pushed one is found again.
MAX_CARD_THREADS = 60
# How long a thread the reader was told about is still offered when the app
# opens (`latest_unread`); its dot in the list stays until it is opened.
UNREAD_FOR = timedelta(hours=24)
# What a daily card's thread was called before the summary had one name
# everywhere (2026-12-23): the threads filed until then are read with the new
# one. Droppable once KEEP_DAYS have passed.
_OLD_CARD_TITLES = {
    "Acción diaria · ": "Resumen diario · ",
    "Daily action · ": "Daily summary · ",
    "Azione del giorno · ": "Riepilogo giornaliero · ",
}
_TITLE_MAX = 80
# An unnamed thread's stand-in title: its first question, cut this short.
_STAND_IN_MAX = 60

# Every write is a read-modify-write of the whole book, and since the daily
# card files its thread from a background job, two can now overlap inside one
# process: a card filed while a chat turn is being saved. Each writer holds
# its book's lock (`userstore.lock`, re-entrant so a writer may call another);
# two accounts' books no longer queue behind each other.
# Threads deleted by this process, as (book, id): a turn still being answered
# on one must not be saved anywhere (`save_chat`).
_deleted: set[tuple[str, str]] = set()


def _locked(fn):
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        path = signature.bind(*args, **kwargs).arguments["path"]
        with userstore.lock(path):
            return fn(*args, **kwargs)

    return wrapper


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _blank_conversation(title: str = "") -> dict:
    now = _now()
    return {
        "id": f"c_{uuid.uuid4().hex[:8]}",
        "title": title,
        # False once the user renames it, so auto-titling stops overwriting.
        "title_auto": True,
        "created": now,
        "updated": now,
        "messages": [],
    }


def _empty_book() -> dict:
    conv = _blank_conversation()
    return {"version": CHAT_VERSION, "active": conv["id"], "conversations": [conv]}


def load_book(path: Path) -> dict:
    """Every conversation for the account, in the current shape.

    Never writes — a turn that fails must leave chat.json untouched (and
    absent when it never existed). A v1 file (the bare list of turns the
    single-thread assistant wrote) migrates to one conversation; anything
    missing or corrupt yields a fresh empty book.

    Threads idle beyond KEEP_DAYS are left out here rather than on write, so
    the list a returning reader opens the drawer on and the book their first
    turn is saved into agree. The file loses them on that write (`save_book`),
    and the memory index with it.
    """
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        data = None

    if isinstance(data, list):  # v1: one unnamed thread
        conv = _blank_conversation()
        conv["messages"] = [m for m in data if isinstance(m, dict)]
        return {"version": CHAT_VERSION, "active": conv["id"],
                "conversations": [conv]}
    if not isinstance(data, dict):
        return _empty_book()

    convs = [
        c for c in (data.get("conversations") or [])
        if isinstance(c, dict) and c.get("id")
    ]
    for c in convs:  # tolerate records written by an older/partial writer
        c.setdefault("title", "")
        c.setdefault("title_auto", True)
        c.setdefault("created", _now())
        c.setdefault("updated", c["created"])
        if c.get("daily"):
            for old, new in _OLD_CARD_TITLES.items():
                if str(c["title"]).startswith(old):
                    c["title"] = c["named"] = new + c["title"][len(old):]
            # Filed before `named` was kept: a title the app gives is its own,
            # any other is the reader's and stays.
            ours = str(c["title"]).startswith(tuple(_OLD_CARD_TITLES.values()))
            c.setdefault("named", c["title"] if ours else "")
        c["messages"] = [m for m in (c.get("messages") or []) if isinstance(m, dict)]
        # A daily card or scheduled run filed before those turns had ids: one
        # derived from its place, the same on every read, so it can be rated.
        for i, m in enumerate(c["messages"]):
            if (m.get("role") == "assistant" and not m.get("id")
                    and (m.get("daily") or m.get("scheduled"))):
                m["id"] = f"{c['id']}-{i}"
    if not convs:
        return _empty_book()

    active = data.get("active")
    if active not in {c["id"] for c in convs}:
        active = convs[0]["id"]
    cutoff = datetime.now(UTC) - timedelta(days=KEEP_DAYS)
    convs = [c for c in convs if c["id"] == active or not _idle_since(c, cutoff)]
    return {"version": CHAT_VERSION, "active": active, "conversations": convs}


def _idle_since(conv: dict, cutoff: datetime) -> bool:
    """Whether nothing was written in `conv` since `cutoff`. A stamp that does
    not parse keeps its thread: an unreadable date is no reason to lose one."""
    try:
        when = datetime.fromisoformat(str(conv.get("updated") or ""))
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when < cutoff


def _unread_card(conv: dict) -> bool:
    """A daily card's or a scheduled run's thread the reader never wrote in.
    Once they have, it is a conversation like any other, and is kept like one."""
    return bool(conv.get("daily") or conv.get("scheduled")) and not any(
        m.get("role") == "user" for m in conv["messages"]
    )


def _pruned(book: dict) -> dict:
    """The book capped at MAX_CONVERSATIONS, dropping least-recently-used
    threads first and never the active one — and the cards nobody answered
    capped apart, at MAX_CARD_THREADS."""
    convs = book["conversations"]

    def card(c: dict) -> bool:
        return _unread_card(c) and c["id"] != book["active"]

    cards = [c for c in convs if card(c)]
    talk = [c for c in convs if not card(c)]
    if len(cards) <= MAX_CARD_THREADS and len(talk) <= MAX_CONVERSATIONS:
        return book

    def newest(group: list[dict], n: int) -> list[dict]:
        return sorted(group, key=lambda c: c.get("updated") or "", reverse=True)[:n]

    active = [c for c in talk if c["id"] == book["active"]][:1]
    others = [c for c in talk if c["id"] != book["active"]]
    keep = {
        c["id"]
        for c in active
        + newest(others, MAX_CONVERSATIONS - len(active))
        + newest(cards, MAX_CARD_THREADS)
    }
    return {**book, "conversations": [c for c in convs if c["id"] in keep]}


def save_book(book: dict, path: Path) -> None:
    kept = _pruned(book)
    userstore.write(path, kept, mirror=_persist)
    # A thread that is gone must not keep answering questions through the
    # memory index — whether the reader deleted it, KEEP_DAYS ran out on it or
    # a cap let it go. Swept here, where every one of those lands.
    index = memory_path(path)
    if memory.forget_except(index, {c["id"] for c in kept["conversations"]}):
        _persist(index)


def _active(book: dict) -> dict:
    """The active conversation — load_book guarantees one exists."""
    for c in book["conversations"]:
        if c["id"] == book["active"]:
            return c
    return book["conversations"][0]


def _pinned(book: dict, cid: str | None) -> dict:
    """Conversation `cid`, or the active one when none is named or it is gone.

    A turn names the thread it was asked in because the active pointer can
    move while it is being answered: a chat run outlives its request
    (`api/runs.py`), and the reader may open another thread before it lands.
    `cid` missing from the book is a first thread that had no durable id yet
    (`load_book` synthesizes one per read) or one deleted mid-turn."""
    if cid:
        for c in book["conversations"]:
            if c["id"] == cid:
                return c
    return _active(book)


def load_chat(path: Path, cid: str | None = None) -> list[dict]:
    """The turns of conversation `cid`, or of the active one (the historical
    single-thread API)."""
    return _pinned(load_book(path), cid)["messages"]


def thread_of_proposal(pid: str, path: Path) -> str | None:
    """The thread whose card is `pid`, wherever the reader is now."""
    for c in load_book(path)["conversations"]:
        for m in c["messages"]:
            offer = m.get("proposal")
            if isinstance(offer, dict) and offer.get("id") == pid:
                return c["id"]
    return None


def memory_path(path: Path) -> Path:
    """The account's long-term chat index, beside its chat history."""
    return path.parent / memory.FILE


@_locked
def save_chat(history: list[dict], path: Path, cid: str | None = None) -> None:
    """Replace a conversation's turns and stamp it as just used: `cid`'s when
    it is named, the active one's otherwise.

    A named thread that is not in the book falls back to the active one only
    when both are a first thread that only now gets its id: nothing in that
    one yet, and nothing in `history` before the question just answered. Any
    other is a thread deleted while it was being answered, and the save is
    dropped: it would replace the turns of the thread the reader moved to, or
    bring the deleted one back inside a blank.

    Indexing rides along here rather than at the two call sites: every turn
    that reaches disk is a turn the assistant may need to recall later, and
    every surface already comes through this
    one function. It is idempotent and best-effort — a failed index costs a
    worse search, never a lost message."""
    book = load_book(path)
    conv = _pinned(book, cid)
    asked = sum(m.get("role") == "user" for m in history)
    if cid and conv["id"] != cid and (
        conv["messages"] or asked > 1 or (str(path), cid) in _deleted
    ):
        obs.warn("chat.thread_gone", conversation=cid)
        return
    conv["messages"] = list(history)
    conv["updated"] = _now()
    save_book(book, path)
    index = memory_path(path)
    if memory.remember(index, history, conv["id"]):
        _persist(index)  # only when it actually grew — most saves add nothing


def _stand_in(c: dict) -> str:
    """What an unnamed thread is listed as: its opening question, trimmed.

    The model names a thread after its first answer (`engine.titles`), but a
    turn the app answers itself — an import nudge, a memory command, a
    refusal — saves without one, and every such thread listed as the same
    "New conversation". The reader's own first line tells them apart. Not
    stored, so the model's title still lands when an answer comes."""
    first = next((m for m in c["messages"] if m.get("role") == "user"), None)
    if first is None and c.get("unanswered"):
        first = {"content": c["unanswered"].get("question")}
    text = " ".join(str((first or {}).get("content") or "").split())
    if len(text) <= _STAND_IN_MAX:
        return text
    head, sep, _ = text[:_STAND_IN_MAX].rpartition(" ")
    cut = head if sep and len(head) >= _STAND_IN_MAX // 2 else text[:_STAND_IN_MAX]
    return cut.rstrip(" ,;:-") + "\u2026"


def list_conversations(path: Path, cards: bool = True) -> list[dict]:
    """Conversation metadata (no message bodies), most recently used first.
    `daily` is the card day of a daily card's thread, "" for any other;
    `scheduled` the job a scheduled run's thread came from (`notify/schedule.py`).

    `cards=False` is the panel's list: it leaves out the card threads nobody
    wrote in (`_unread_card`) unless one is the active thread — the card's
    "Ask" just opened it. A month of cards would otherwise bury the reader's
    own conversations, and nothing in them was theirs to find. A scheduled
    run's thread is listed all the same: it was pushed to the reader, and the
    panel files it under its own section. Every lookup
    by id keeps the default: the threads exist, they are only not listed."""
    book = load_book(path)
    metas = [
        {
            "id": c["id"], "title": c["title"] or _stand_in(c),
            "title_auto": c["title_auto"],
            "created": c["created"], "updated": c["updated"],
            "messages": len(c["messages"]), "active": c["id"] == book["active"],
            "daily": str(c.get("daily") or ""),
            "scheduled": str(c.get("scheduled") or ""),
            "unread": bool(c.get("unread")),
            "unanswered": bool(c.get("unanswered")),
            "topics": list(c.get("topics") or []),
            "rated": str(c.get("rated") or ""),
        }
        for c in book["conversations"]
        if cards or c["id"] == book["active"] or c.get("scheduled")
        or not _unread_card(c)
    ]
    return sorted(metas, key=lambda m: m["updated"], reverse=True)


def active_conversation(path: Path, cid: str | None = None) -> dict:
    """Metadata of the conversation the next turn will land in — or of `cid`,
    the one a turn already in flight was asked in (`_pinned`)."""
    c = _pinned(load_book(path), cid)
    return {k: v for k, v in c.items() if k != "messages"}


@_locked
def new_conversation(path: Path, title: str = "", busy: Container[str] = ()) -> str:
    """Start (and activate) an empty conversation; returns its id.

    An empty conversation is reused — the active one first, else one left
    behind — so pressing New repeatedly can't stack blank threads, and nor can
    the drawer opening on a new one after a long absence and the reader going
    back to an old one instead. Never one in `busy`: a first question still
    being answered has not been written yet, and reusing its thread would hand
    the reader the one they meant to leave. Any other blank thread goes
    (`_sweep_blanks`)."""
    book = load_book(path)
    active = _active(book)
    blank = [c for c in book["conversations"]
             if _empty(c) and c["id"] not in busy]
    conv = next((c for c in blank if c is active), blank[0] if blank else None)
    if conv is None:
        conv = _blank_conversation(title)
        book["conversations"].append(conv)
    else:
        if conv is not active:
            conv["updated"] = _now()  # picked up again: not the oldest to prune
        # A question that never landed may have named a subject here; the
        # thread is starting over, and so is what it is about.
        conv.pop("topics", None)
        if title:
            conv["title"] = title[:_TITLE_MAX]
    book["active"] = conv["id"]
    _sweep_blanks(book, busy)
    save_book(book, path)
    return conv["id"]


def _sweep_blanks(book: dict, busy: Container[str]) -> None:
    """Drop every thread nobody wrote in but the active one: a blank thread is
    only ever the page the next question lands on, never a conversation to
    keep. Not one in `busy` either — its first question is being answered and
    is not on disk until the answer lands (`save_chat`)."""
    book["conversations"] = [
        c for c in book["conversations"]
        if not _empty(c) or c["id"] == book["active"] or c["id"] in busy
    ]


def _empty(conv: dict) -> bool:
    """Nothing in it to keep: no turns, and no question left unanswered."""
    return not conv["messages"] and not conv.get("unanswered")


@_locked
def mark_unanswered(cid: str, asked: dict, path: Path) -> None:
    """Keep on `cid` the question a run could not answer: {"question",
    "error"} and what else asking it again needs. A refused turn is not in
    `messages`, so without this it was gone once the run was forgotten, and a
    reader who had put the phone away never saw it again. The first thread of
    a book never written gets its id here, as a first answer's would."""
    if (str(path), cid) in _deleted:
        return
    book = load_book(path)
    conv = _pinned(book, cid)
    if conv["id"] != cid:
        if not _empty(conv) or path.exists():
            return
        conv["id"] = book["active"] = cid
    conv["unanswered"] = {**asked, "at": _now()}
    save_book(book, path)


@_locked
def clear_unanswered(cid: str, path: Path) -> None:
    """The question is being asked again, or the reader discarded it. Writes
    only when there was one."""
    book = load_book(path)
    for conv in book["conversations"]:
        if conv["id"] == cid and conv.pop("unanswered", None):
            save_book(book, path)
            return


@_locked
def set_active_conversation(cid: str, path: Path,
                            busy: Container[str] | None = None) -> None:
    """Make `cid` the active thread, and read. With `busy` (the threads a run is still
    answering), the blank ones left behind go (`_sweep_blanks`); without it
    nothing is swept, since a caller that cannot tell which blank thread holds
    a first question in flight would lose its answer."""
    book = load_book(path)
    conv = next((c for c in book["conversations"] if c["id"] == cid), None)
    if conv is not None:
        book["active"] = cid
        conv.pop("unread", None)
        if busy is not None:
            _sweep_blanks(book, busy)
        save_book(book, path)


MAX_TOPICS = 12


@_locked
def add_topics(cid: str, topics: Iterable[str], path: Path) -> None:
    """Note what thread `cid` is about: the subject a page's "Ask the AI"
    named ("ticker:NVDA", "plan") and the tickers its questions named. The
    drawer sends the next button press on the same subject here rather than
    to a new thread (`chat/fresh.ts` `sameTopic`). Newest kept when full.

    Only a thread on disk: the first thread of a book never written has no
    durable id yet, and writing one here would leave chat.json behind for a
    turn that may fail (`load_book`). The drawer starts a thread before asking
    on a new subject, so the threads that matter are always there."""
    book = load_book(path)
    for c in book["conversations"]:
        if c["id"] != cid:
            continue
        had = list(c.get("topics") or [])
        new = [t for t in dict.fromkeys(topics) if t and t not in had]
        if new:
            c["topics"] = (had + new)[-MAX_TOPICS:]
            save_book(book, path)
        return


@_locked
def rename_conversation(cid: str, title: str, path: Path) -> None:
    """User-set title — pins it, so auto-titling never overwrites it again."""
    book = load_book(path)
    for c in book["conversations"]:
        if c["id"] == cid:
            c["title"] = title.strip()[:_TITLE_MAX]
            c["title_auto"] = False
            save_book(book, path)
            return


@_locked
def autotitle_conversation(cid: str, title: str, path: Path) -> None:
    """Title derived from the opening exchange; a no-op on a renamed thread."""
    book = load_book(path)
    for c in book["conversations"]:
        if c["id"] == cid and c.get("title_auto", True):
            c["title"] = title.strip()[:_TITLE_MAX]
            save_book(book, path)
            return


@_locked
def delete_conversation(cid: str, path: Path) -> None:
    """Drop a conversation. Deleting the active one falls back to the most
    recently used survivor — or a fresh empty thread when it was the last."""
    book = load_book(path)
    kept = [c for c in book["conversations"] if c["id"] != cid]
    _deleted.add((str(path), cid))
    if len(kept) == len(book["conversations"]):
        return
    if not kept:
        kept = [_blank_conversation()]
    if book["active"] == cid:
        book["active"] = max(kept, key=lambda c: c["updated"])["id"]
    book["conversations"] = kept
    save_book(book, path)  # forgets its memories too


@_locked
def rate_turn(tid: str, vote: str | None, path: Path) -> dict | None:
    """Set (or, with None, clear) the reader's thumbs on one answer.

    Found by the id `_record` gave it, in whichever thread holds it (the
    reader may have switched threads since). Every answer keeps its own: a
    follow-up is an answer too, and a good first one says nothing of it.

    Returns {"answer": entry, "question": text, "thread": id, "history":
    the turns above that question}, or None for an id no thread holds. `updated` is left
    alone: a thumbs is not a use, and it must not lift an old thread to the
    top of the list.
    """
    if not tid:
        return None
    book = load_book(path)
    for conv in book["conversations"]:
        msgs = conv["messages"]
        for i, m in enumerate(msgs):
            if m.get("role") != "assistant" or m.get("id") != tid:
                continue
            m.pop("rating", None)
            if vote is not None:
                m["rating"] = vote
            save_book(book, path)
            at = next((j for j in range(i - 1, -1, -1)
                       if msgs[j].get("role") == "user"), None)
            asked = str(msgs[at].get("content") or "") if at is not None else ""
            return {"answer": dict(m), "question": asked, "thread": conv["id"],
                    "history": [{"role": str(q.get("role") or ""),
                                 "content": str(q.get("content") or "")}
                                for q in msgs[:at or 0]]}
    return None


# How the reader found a whole conversation, asked above the field once it has
# run a few turns (chat/ThreadRate.tsx). "dismissed" is the close button: the
# thread is not asked again, and nothing is copied for the operator.
THREAD_SCORES = ("good", "fine", "bad", "dismissed")


@_locked
def rate_thread(cid: str, score: str, path: Path) -> dict | None:
    """Keep the reader's verdict on conversation `cid` as its `rated`.

    Returns {"thread": id, "turns": n, "history": the messages, oldest first},
    or None for an id no thread holds. `updated` is left alone, as a thumbs
    leaves it: a verdict is not a use."""
    if score not in THREAD_SCORES:
        raise ValueError(f"unknown score {score!r}")
    book = load_book(path)
    conv = next((c for c in book["conversations"] if c["id"] == cid), None)
    if conv is None:
        return None
    conv["rated"] = score
    save_book(book, path)
    msgs = conv["messages"]
    return {"thread": cid,
            "turns": sum(1 for m in msgs if m.get("role") == "user"),
            "history": [{"role": str(m.get("role") or ""),
                         "content": str(m.get("content") or "")} for m in msgs]}


@_locked
def settle_report(tid: str, path: Path) -> dict | None:
    """Close the offer to report answer `tid` (the card under the answer that
    followed the reader's complaint), taken or declined.

    Returns what a report is made of — {"answer": entry, "question": the
    question it answered, "said": the reader's next message, "thread": id,
    "history": the turns above the question} — or None for an id no thread
    holds. The offer's `done` is kept on the answer that carries it, so a
    reload does not ask again. `updated` is left alone: it is not a use."""
    if not tid:
        return None
    book = load_book(path)
    for conv in book["conversations"]:
        msgs = conv["messages"]
        for i, m in enumerate(msgs):
            if m.get("role") != "assistant" or m.get("id") != tid:
                continue
            at = next((j for j in range(i - 1, -1, -1)
                       if msgs[j].get("role") == "user"), None)
            said = next((str(q.get("content") or "") for q in msgs[i + 1:]
                         if q.get("role") == "user"), "")
            for q in msgs[i + 1:]:
                offer = q.get("report")
                if (q.get("role") == "assistant" and isinstance(offer, dict)
                        and offer.get("answer") == tid):
                    offer["done"] = True
                    break
            save_book(book, path)
            return {"answer": dict(m), "thread": conv["id"], "said": said,
                    "question": (str(msgs[at].get("content") or "")
                                 if at is not None else ""),
                    "history": [{"role": str(q.get("role") or ""),
                                 "content": str(q.get("content") or "")}
                                for q in msgs[:at or 0]]}
    return None


def find_answer(tid: str, path: Path) -> dict | None:
    """The answer `tid` names, the question above it and the thread before
    that, read only: {"answer": entry, "question": text, "thread": id,
    "earlier": [message, …]}, or None."""
    if not tid:
        return None
    for conv in load_book(path)["conversations"]:
        msgs = conv["messages"]
        for i, m in enumerate(msgs):
            if m.get("role") != "assistant" or m.get("id") != tid:
                continue
            at = next((j for j in range(i - 1, -1, -1)
                       if msgs[j].get("role") == "user"), None)
            asked = str(msgs[at].get("content") or "") if at is not None else ""
            return {"answer": dict(m), "question": asked, "thread": conv["id"],
                    "earlier": [dict(q) for q in msgs[:at if at is not None else i]]}
    return None


@_locked
def stamp_share(tid: str, links: list[dict], path: Path) -> None:
    """Note on the answer the links it was shared under (`web/shares.py`);
    an empty list takes them off. `updated` is left alone, as a rating leaves
    it: sharing an answer is not writing in its thread."""
    book = load_book(path)
    for conv in book["conversations"]:
        for m in conv["messages"]:
            if m.get("role") == "assistant" and m.get("id") == tid:
                m.pop("shares", None)
                if links:
                    m["shares"] = links
                save_book(book, path)
                return


@_locked
def seed_conversation(title: str, messages: list[dict], path: Path) -> str:
    """A new active thread that starts with `messages`; returns its id. How a
    shared answer becomes the reader's own to carry on (`web/shares.py`)."""
    book = load_book(path)
    conv = _blank_conversation(title[:_TITLE_MAX])
    conv["title_auto"] = False
    conv["messages"] = list(messages)
    book["conversations"].append(conv)
    book["active"] = conv["id"]
    save_book(book, path)
    index = memory_path(path)
    if memory.remember(index, conv["messages"], conv["id"]):
        _persist(index)
    return conv["id"]


def _filed() -> dict:
    """What a turn written in the background carries: the id a thumbs names
    it by, and when it was written — no session watched it arrive."""
    return {"id": uuid.uuid4().hex[:12], "at": _now()}


@_locked
def save_card_thread(day: str, title: str, text: str, path: Path) -> str:
    """File a daily card in the chat as a thread of its own; returns its id.

    One thread per card day, titled once ("Daily summary · 3 Oct") and never
    made active: the card is written in the background, and a reader halfway
    through a conversation must not find it carrying on somewhere else.
    Opening it is the card's "Ask" button, and the reader then asks with the
    card in the thread above the question. Until then it is not in the
    panel's list either (`list_conversations`, cards=False).

    A card rewritten the same day (the computed stand-in, then the model's)
    replaces its turn while nobody was told it, and lands after it once the
    reader answered or was sent it (`mark_scheduled`) — the thread is what the
    reader was told, in order, and a notification opens on its own words.
    Indexed like any turn, which is how the chat can recall what a card said."""
    book = load_book(path)
    conv = next((c for c in book["conversations"] if c.get("daily") == day), None)
    if conv is None:
        conv = _blank_conversation(title[:_TITLE_MAX])
        conv["title_auto"] = False
        conv["daily"] = day
        book["conversations"].append(conv)
    elif conv.get("named") == conv["title"] and not conv.get("scheduled"):
        # Rewritten in another language: its name follows, unless the reader
        # gave it one of their own.
        conv["title"] = title[:_TITLE_MAX]
    if not conv.get("scheduled"):
        conv["named"] = title[:_TITLE_MAX]
    turn = {"role": "assistant", "content": text, "daily": day, **_filed()}
    msgs = conv["messages"]
    if msgs and msgs[-1].get("daily") == day:
        if msgs[-1].get("content") == text:
            return conv["id"]  # the same card again: nothing to file
        if msgs[-1].get("pushed"):
            msgs.append(turn)
        else:
            msgs[-1] = turn
    else:
        msgs.append(turn)
    conv["updated"] = _now()
    save_book(book, path)
    index = memory_path(path)
    if memory.remember(index, msgs, conv["id"]):
        _persist(index)
    return conv["id"]


@_locked
def mark_scheduled(cid: str, job: str, run: str, path: Path,
                   title: str = "") -> bool:
    """Mark an existing thread as a scheduled run's — the daily card's, which
    `save_card_thread` filed, when the briefing job delivered it. False when
    the thread is gone.

    It is unread from now until the reader opens it, and the only summary that
    is: yesterday's is old news once today's is in. `title` names it by the day
    it was delivered, unless the reader renamed it."""
    book = load_book(path)
    conv = next((c for c in book["conversations"] if c["id"] == cid), None)
    if conv is None:
        return False
    if conv.get("scheduled") == job and conv.get("run") == run:
        return True
    conv["scheduled"] = job
    conv["run"] = run
    if title and conv.get("named", conv["title"]) == conv["title"]:
        conv["title"] = conv["named"] = title[:_TITLE_MAX]
    if conv["messages"]:
        conv["messages"][-1]["pushed"] = True
    for other in book["conversations"]:
        if other.get("scheduled"):
            other.pop("unread", None)
    # One the reader already wrote in is not news to them.
    if _unread_card(conv):
        conv["unread"] = _now()
    save_book(book, path)
    return True


@_locked
def mark_unread(cid: str, path: Path) -> None:
    """An answer landed on `cid` with nobody reading: unread until opened."""
    book = load_book(path)
    for conv in book["conversations"]:
        if conv["id"] == cid:
            conv["unread"] = _now()
            save_book(book, path)
            return


@_locked
def mark_read(cid: str, path: Path) -> None:
    """The reader has `cid` on screen. Writes only when it was unread."""
    book = load_book(path)
    for conv in book["conversations"]:
        if conv["id"] == cid and conv.pop("unread", None):
            save_book(book, path)
            return


def latest_unread(path: Path, now: datetime | None = None) -> dict | None:
    """The newest thread the reader was notified of and has not opened, while
    it is recent (`UNREAD_FOR`): {"id", "title", "summary", "at"}, or None."""
    now = now or datetime.now(UTC)
    found = []
    for conv in load_book(path)["conversations"]:
        try:
            at = datetime.fromisoformat(str(conv.get("unread") or ""))
        except ValueError:
            continue
        if now - at <= UNREAD_FOR:
            found.append((at, conv))
    if not found:
        return None
    at, conv = max(found, key=lambda pair: pair[0])
    return {"id": conv["id"], "title": conv["title"] or _stand_in(conv),
            "summary": bool(conv.get("scheduled")),
            "failed": bool(conv.get("unanswered")), "at": int(at.timestamp())}
