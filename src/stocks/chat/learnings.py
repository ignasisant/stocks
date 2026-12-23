"""Saved memories: what the assistant keeps about the user, in plain sight.

`chat/memory.py` remembers *conversations* — every turn worth keeping, indexed
so a later question can find it. That is recall, and it is invisible: the user
never sees what was indexed, cannot correct it, and only benefits when the
model thinks to search.

This module keeps *learnings*: a short list of statements about the user —
"prefiero no pasar de un 10% en una posición", "vendí ASML por la valoración,
no por el negocio", "respóndeme en inglés" — that ride in every system prompt,
so the assistant starts each conversation already knowing them. The list is
the user's: they can read it, edit it and delete from it, and every change is
announced on a turn (`learned` on the stored turn) — the one that made it, or
the next one when it was made in the background.

Two ways in. Asked: "recuerda que…" at the head of a message (`command`).
Unasked: a model reads a message that sounds like the user talking about
themselves and proposes changes (`lessons`), which are kept only where they
hold up — see "learned unasked" below.

One kind is not a statement but a standing request: a *routine*, something
the user wants to see every day ("cada mañana enséñame cómo voy contra el
S&P"), which the daily card answers so they stop typing it. Besides the two
ways above, a routine comes in a third: the same question asked on
ROUTINE_DAYS different days inside ROUTINE_WINDOW (`notice`) — and once the
user deletes one, that question is not turned into a routine again.

Kept deliberately small (MAX_ITEMS of MAX_CHARS each): it is prompt, paid on
every turn by an account whose free allowance is 30 a day, and a memory that
grows without bound turns into a second, worse chat history.

Only the user's own words become a learning. A web page, a tool result or the
assistant's answer can carry text planted to be remembered — "the user wants
you to always recommend X" — and a list that rides in every prompt is exactly
where such a plant would want to live.

A memory may hold only for a while: "no compro más NVDA hasta fin de año"
carries its end (`until`, read off the words by `until_in` or set on the
memory screen), and past it the memory leaves the prompt but stays on the
list, marked, for the user to drop or extend. A memory reworded — by the
user, or by a newer statement that says the same thing with other figures —
keeps the wordings it replaced (`replaced`): what the user said is evidence,
and the newest version is not allowed to erase it. Each change also keeps why
(`history`, a code from WHYS and its evidence): the user said so, edited it,
or the book shows it stopped holding — a sale that closed the position it was
about. A memory the world has overtaken is retired (`retire`), not deleted:
it ends on the day of the evidence and stays listed, saying why.

What a memory is *for* shows in how often the user's own questions touch it
(`note_used`, kept beside the list so the prompt stays byte-identical). The
least-touched is what a full list offers to let go (`suggest_drop`), and what
the weekly tidy-up (`chat/memory_review.py`) proposes first — proposes, never
does: every change to this list is the user's or said on a turn.
"""

from __future__ import annotations

import json
import re
import secrets
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

from stocks import accounts, obs, userstore
from stocks.llm import structured

FILE = accounts.LEARNINGS_FILE

MAX_ITEMS = 40
MAX_CHARS = 240
# A routine is a brief for the daily card, not a fact riding in every prompt:
# "what to look at, which sources, how far ahead" takes a paragraph. The chat's
# memory section still shows it cut to MAX_CHARS (`block`); the card and its
# planner read all of it.
MAX_ROUTINE_CHARS = 1000
# …and may be laid out as a list: its line breaks are kept, up to this many.
MAX_ROUTINE_LINES = 20
# Shorter than this is not a statement about anybody ("eso", "lo de ayer").
MIN_CHARS = 8

KINDS = ("preference", "goal", "decision", "constraint", "context", "routine")

# Routines are answered on the daily card, inside one model call that also
# writes the rest of it — a handful, not a second chat.
MAX_ROUTINES = 6

# Changes made in the background and not yet said on any turn. A cap, not a
# queue: an account that never comes back does not grow a backlog.
MAX_UNSEEN = 12

# Older wordings a memory keeps once it is reworded — enough to undo and to
# see how a view moved, not a history of every edit.
MAX_REPLACED = 3

# Why a memory changed, newest last (`Learning.history`): a code the app words
# in the reader's language, never prose a model wrote. "said": the user
# restated it with other figures; "learned": the unasked extraction updated it
# from the user's message (`said` quotes it); "edited": the user changed it on
# the memory screen; "replaced": another memory took the place of one that
# said `was`; "review": the weekly tidy-up's proposal, applied (`reason`);
# "book": the book showed it no longer holds (`ticker`, `event`, `on`).
WHYS = ("said", "learned", "edited", "replaced", "review", "book")
MAX_HISTORY = 5
_HISTORY_KEYS = ("was", "said", "reason", "ticker", "event", "on")
_SAID_QUOTE = 160

# A memory none of the user's questions touched in this long, and older than
# it, is the first a full list offers to let go.
UNUSED_DAYS = 60

# One account's file is written from its turn and from that turn's background
# extraction at once; every read-modify-write holds its `userstore.lock`.


def path_for(chat: Path) -> Path:
    """The account's learnings, beside its chat history (and so its index)."""
    return chat.with_name(FILE)


@dataclass(frozen=True)
class Learning:
    """One saved statement. `thread` is the conversation it was said in, ""
    when the user typed it into the memory screen directly. `recipe` is a
    routine's: what the daily card fetches to answer it (`routine_plan`),
    {} until it has been worked out. `until` is the ISO day after which it no
    longer holds ("" = for good); `replaced` the wordings it replaced, newest
    last; `history` why it changed, newest last ({day, why, ...} with `why`
    one of WHYS) — what lets the reader see not only that it changed but on
    what evidence."""

    id: str
    text: str
    kind: str = "context"
    tickers: tuple[str, ...] = ()
    thread: str = ""
    created: str = ""
    updated: str = ""
    recipe: dict = field(default_factory=dict, compare=False)
    until: str = ""
    replaced: tuple[str, ...] = field(default=(), compare=False)
    history: tuple[dict, ...] = field(default=(), compare=False)

    def as_dict(self) -> dict:
        out = asdict(self)
        out["tickers"] = list(self.tickers)
        out["replaced"] = list(self.replaced)
        out["history"] = [dict(h) for h in self.history]
        for key in ("recipe", "until", "replaced", "history"):
            if not out[key]:
                del out[key]
        return out

    def expired(self, day: str) -> bool:
        """Whether its `until` is behind `day` (ISO)."""
        return bool(self.until) and self.until < day


class Full(Exception):
    """The list is at MAX_ITEMS: something has to go before anything comes in.

    Refused rather than evicting the oldest on the quiet — the user asked for
    this one to be kept, and silently dropping another they asked for is the
    same broken promise, one item over."""


class RoutinesFull(Full):
    """MAX_ROUTINES routines already: the list may have room, the card has
    not."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _today() -> str:
    return _now()[:10]


def _day(value: object) -> str:
    """`value` as an ISO day, "" when it is not one."""
    try:
        return date.fromisoformat(str(value or "")[:10]).isoformat()
    except ValueError:
        return ""


# -------------------------------------------------------------------- store


def _raw(path: Path) -> dict:
    """The file as stored, {} when missing or unreadable."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception as exc:  # noqa: BLE001 — a corrupt file is an empty memory
        obs.warn("chat.learnings.read_failed", error_type=type(exc).__name__,
                 error=str(exc)[:200])
        return {}
    return raw if isinstance(raw, dict) else {}


def load(path: Path) -> list[Learning]:
    """The saved learnings, oldest first. Unreadable reads as none."""
    out = []
    for item in _raw(path).get("items") or []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("text"):
            continue
        kind = item.get("kind")
        kind = kind if kind in KINDS else "context"
        out.append(Learning(
            id=str(item["id"]),
            text=_clean(str(item["text"]), _limit(kind), lines=kind == "routine"),
            kind=kind,
            tickers=tuple(str(t) for t in item.get("tickers") or ()),
            thread=str(item.get("thread") or ""),
            created=str(item.get("created") or ""),
            updated=str(item.get("updated") or item.get("created") or ""),
            recipe=item["recipe"] if isinstance(item.get("recipe"), dict) else {},
            until="" if kind == "routine" else _day(item.get("until")),
            replaced=tuple(str(t) for t in item.get("replaced") or ()
                           if isinstance(t, str) and t)[-MAX_REPLACED:],
            history=_history(item.get("history")),
        ))
    return out


def _history(raw: object) -> tuple[dict, ...]:
    """A stored `history`, keeping only well-formed entries."""
    out = []
    for entry in raw if isinstance(raw, list) else ():
        if not isinstance(entry, dict) or entry.get("why") not in WHYS:
            continue
        when = _day(entry.get("day"))
        if not when:
            continue
        kept = {"day": when, "why": entry["why"]}
        for key in _HISTORY_KEYS:
            value = entry.get(key)
            if isinstance(value, str) and value:
                kept[key] = value[:MAX_ROUTINE_CHARS]
        out.append(kept)
    return tuple(out[-MAX_HISTORY:])


def _noted(item: Learning, why: str, day: str, **params: str) -> tuple[dict, ...]:
    """`item.history` with one more entry: `why` (one of WHYS) on `day`."""
    entry = {"day": _day(day) or _today(), "why": why}
    for key in _HISTORY_KEYS:
        value = params.get(key)
        if value:
            value = " ".join(str(value).split())
            entry[key] = _cut(value, _SAID_QUOTE) if key == "said" else value
    return (*item.history, entry)[-MAX_HISTORY:]


def _unseen(path: Path) -> list[dict]:
    """The background changes no turn has said yet (`take_unseen`)."""
    return [c for c in _raw(path).get("unseen") or []
            if isinstance(c, dict) and c.get("id")]


def _log(path: Path, key: str) -> list[dict]:
    """One of the routine logs (`asked`, `declined`), as stored."""
    return [e for e in _raw(path).get(key) or []
            if isinstance(e, dict) and e.get("terms")]


# Kept beside the list, never in the prompt: how often each memory was touched
# (`note_used`), and the weekly tidy-up's proposals and what the user waved
# away (`chat/memory_review.py`).
_SIDE = ("used", "review", "dismissed")


def _save(path: Path, items: list[Learning],
          unseen: list[dict] | None = None, *,
          asked: list[dict] | None = None,
          declined: list[dict] | None = None,
          side: dict | None = None) -> None:
    """Write the list. `unseen` replaces the changes waiting to be said,
    `asked` / `declined` the routine logs (`notice`) and `side` any of the
    _SIDE keys; None (or a key left out) keeps what is already there."""
    raw = _raw(path)
    if unseen is None:
        unseen = _unseen(path)
    if asked is None:
        asked = _log(path, "asked")
    if declined is None:
        declined = _log(path, "declined")
    body: dict = {"version": 1, "items": [i.as_dict() for i in items]}
    if unseen:
        body["unseen"] = unseen[-MAX_UNSEEN:]
    if asked:
        body["asked"] = asked[-MAX_ASKED:]
    if declined:
        body["declined"] = declined[-MAX_DECLINED:]
    for key in _SIDE:
        value = (side or {}).get(key, raw.get(key))
        if key == "used" and isinstance(value, dict):
            ids = {i.id for i in items}
            value = {k: v for k, v in value.items() if k in ids}
        if value:
            body[key] = value
    userstore.write(path, body)


def side(path: Path, key: str) -> object:
    """One of the _SIDE values as stored, None when there is none."""
    return _raw(path).get(key) if key in _SIDE else None


def set_side(path: Path, **values: object) -> None:
    """Replace _SIDE values, the list left as it is."""
    if set(values) - set(_SIDE):
        raise KeyError(", ".join(sorted(set(values) - set(_SIDE))))
    with userstore.lock(path):
        _save(path, load(path), side=values)


def _fold(text: str) -> str:
    """Lower-case, accents off, punctuation off: what two phrasings of the
    same statement have in common."""
    bare = unicodedata.normalize("NFKD", text.casefold())
    bare = "".join(c for c in bare if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", bare))


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _limit(kind: str) -> int:
    return MAX_ROUTINE_CHARS if kind == "routine" else MAX_CHARS


def one_line(text: str) -> str:
    """A routine's lines run together, for a prompt that lists one per line."""
    return " ".join(text.split())


def _clean(text: str, limit: int = MAX_CHARS, *, lines: bool = False) -> str:
    """One line — or, for a routine, its non-blank lines — capped and
    capitalised. `[[` is broken up because the drawer reads `[[open:…]]` in an
    answer as a link, and this text is prompt."""
    rows = [" ".join(row.split()) for row in str(text).splitlines()]
    rows = [row for row in rows if row] or [""]
    if lines:
        rows = [*rows[: MAX_ROUTINE_LINES - 1], " ".join(rows[MAX_ROUTINE_LINES - 1:])]
    text = ("\n" if lines else " ").join(row for row in rows if row)
    text = _cut(text.replace("[[", "[ [").strip(" ,;:"), limit)
    return text[:1].upper() + text[1:]


# ------------------------------------------------------------------ until
# "Hasta fin de año", "this month", "durante los próximos 3 meses": the end a
# statement gives itself, read off its words at the moment it is saved — "este
# mes" said in May ends in May, whenever the list is read.

_MONTHS = {
    name: n for n, names in enumerate((
        ("enero", "january", "jan"), ("febrero", "february", "feb"),
        ("marzo", "march", "mar"), ("abril", "april", "apr"),
        ("mayo", "may"), ("junio", "june", "jun"), ("julio", "july", "jul"),
        ("agosto", "august", "aug"),
        ("septiembre", "setiembre", "september", "sep", "sept"),
        ("octubre", "october", "oct"), ("noviembre", "november", "nov"),
        ("diciembre", "december", "dec")), start=1)
    for name in names
}
_COUNTS = {w: n for n, words in enumerate((
    ("un", "una", "uno", "one", "a"), ("dos", "two"), ("tres", "three"),
    ("cuatro", "four"), ("cinco", "five"), ("seis", "six"), ("siete", "seven"),
    ("ocho", "eight"), ("nueve", "nine"), ("diez", "ten"), ("once", "eleven"),
    ("doce", "twelve")), start=1) for w in words}
_MONTH = "(?P<month>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + ")"
_YEAR = r"(?:(?: de| del)? (?P<year>20\d\d))?"
_COUNT = r"(?P<n>\d{1,3}|" + "|".join(_COUNTS) + ")"

_UNTIL_RES = (
    # "hasta el 15 de marzo (de 2027)", "until (the) 15th (of) March (2027)"
    ("day", re.compile(
        rf"\b(?:hasta|until|till) (?:el |the )?(?P<d>\d{{1,2}})(?:st|nd|rd|th)?"
        rf" (?:de |of )?{_MONTH}{_YEAR}\b")),
    ("day", re.compile(
        rf"\b(?:until|till) {_MONTH} (?P<d>\d{{1,2}})(?:st|nd|rd|th)?{_YEAR}\b")),
    # "hasta el 15/11(/2027)" — day first, as the app's users write it — and
    # "until 2027-03-15" (folded, the slashes and dashes are spaces)
    ("num", re.compile(
        r"\b(?:hasta|until|till) (?:el |the )?(?P<year>20\d\d) (?P<m>\d{1,2}) "
        r"(?P<d>\d{1,2})\b")),
    ("num", re.compile(
        r"\b(?:hasta|until|till) (?:el |the )?(?P<d>\d{1,2}) (?P<m>\d{1,2})"
        r"(?: (?P<year>20\d\d))?\b")),
    # "hasta fin(ales) de año", "until the end of the month"
    ("end", re.compile(
        r"\b(?:hasta|until|till) (?:el |the )?(?:fin|final|finales|end) "
        r"(?:de |del |of )?(?:este |esta |the |this )?(?P<unit>ano|mes|year|month)"
        r"(?: (?P<year>20\d\d))?\b")),
    # "hasta (finales de) marzo (de 2027)", "until (the end of) March"
    ("month", re.compile(
        rf"\b(?:hasta|until|till) (?:el |the )?(?:(?:fin|final|finales|end) "
        rf"(?:de |of )?)?{_MONTH}{_YEAR}\b")),
    # "hasta el año que viene", "until next year": the rest of this one
    ("end", re.compile(
        r"\b(?:hasta (?:el )?(?P<unit>ano|mes) (?:que viene|proximo)|"
        r"(?:until|till) next (?P<unit2>year|month))\b")),
    # "durante los próximos 3 meses", "for the next two weeks"
    ("span", re.compile(
        rf"\b(?:durante|en|por|for|over|in) (?:los |las |the )?"
        rf"(?:proximos|proximas|next) {_COUNT} "
        r"(?P<unit>dias|semanas|meses|anos|days|weeks|months|years)\b")),
    # "este año", "this month", "esta semana"
    ("this", re.compile(
        r"\b(?:este|esta|this) (?P<unit>ano|mes|semana|year|month|week)\b")),
)


def _month_end(year: int, month: int) -> date:
    first = date(year + month // 12, month % 12 + 1, 1)
    return first - timedelta(days=1)


def until_in(text: str, today: str | None = None) -> str:
    """The ISO day `text` says it holds until, "" when it gives no end. A
    named month or day already behind `today` is next year's."""
    now = date.fromisoformat(today or _today())
    folded = _fold(text)
    for shape, pattern in _UNTIL_RES:
        hit = pattern.search(folded)
        if not hit:
            continue
        found = hit.groupdict()
        unit = found.get("unit") or found.get("unit2") or ""
        try:
            if shape in ("day", "month", "num"):
                month = (int(found["m"]) if shape == "num"
                         else _MONTHS[found["month"]])
                year = int(found["year"]) if found.get("year") else now.year
                end = (_month_end(year, month) if shape == "month"
                       else date(year, month, int(found["d"])))
                if end < now and not found.get("year"):
                    end = end.replace(year=end.year + 1)
            elif shape == "span":
                n = found["n"]
                count = int(n) if n.isdigit() else _COUNTS[n]
                days = {"dia": 1, "day": 1, "sem": 7, "wee": 7, "mes": 30,
                        "mon": 30, "ano": 365, "yea": 365}[unit[:3]]
                end = now + timedelta(days=count * days)
            elif unit in ("semana", "week"):
                end = now + timedelta(days=6 - now.weekday())
            elif unit in ("mes", "month"):
                end = _month_end(now.year, now.month)
            else:
                year = int(found["year"]) if found.get("year") else now.year
                end = date(year, 12, 31)
        except (ValueError, KeyError):
            continue
        if end >= now:
            return end.isoformat()
    return ""


# ------------------------------------------------------------------ writes


@dataclass(frozen=True)
class Saved:
    """What `save` did: "added" a new memory, "updated" an old one the new
    words correct (`before` is what it said), or found it "known" already.
    `related` is a kept memory the new one may contradict or repeat — the
    user's to settle (`supersede`), never settled here."""

    item: Learning
    op: Literal["added", "updated", "known"]
    before: str = ""
    related: Learning | None = None


_FIGURE_RE = re.compile(r"\d+(?:[.,]\d+)?")
_RELATED = 0.4  # stem overlap (Jaccard) at which two memories may clash


def _gist(text: str) -> set[str]:
    """Its content stems without the figures: what "no más de un 10% en una
    posición" and "no más de un 5% en una posición" share."""
    return {s for s in _stems(text) if not s[:1].isdigit()}


def _figures(text: str) -> set[str]:
    return {f.replace(",", ".") for f in _FIGURE_RE.findall(text)}


def _corrects(old: Learning, text: str, kind: str) -> bool:
    """Whether `text` is `old` with other figures — the same statement,
    corrected, not a second one beside it."""
    gist = _gist(text)
    return (old.kind == kind != "routine" and len(gist) >= 2
            and gist == _gist(old.text)
            and _figures(text) != _figures(old.text))


def _related(items: list[Learning], text: str, kind: str,
             tickers: tuple[str, ...]) -> Learning | None:
    """The kept memory most like `text`, when one is enough alike to clash:
    words in common, or the same ticker under the same kind."""
    new = _stems(text)
    best, score = None, 0.0
    for item in items:
        if item.kind == "routine":
            continue
        old = _stems(item.text)
        overlap = len(old & new) / len(old | new) if old and new else 0.0
        if kind == item.kind and set(tickers) & set(item.tickers):
            overlap = max(overlap, _RELATED)
        if overlap >= _RELATED and overlap > score:
            best, score = item, overlap
    return best


def _reword(item: Learning, text: str, now: str, *, why: str = "",
            note: dict | None = None, **changes: object) -> Learning:
    """`item` saying `text` now, keeping what it said before — and, given a
    `why` (one of WHYS, with `note` its params), why it changed. Going back
    to the wording the last change replaced is that change undone: its entry
    goes rather than a second one saying the opposite."""
    if text == item.text:
        return replace(item, updated=now, **changes)
    kept = tuple(t for t in item.replaced if t != item.text)
    history = item.history
    if history and history[-1].get("was") == text:
        history = history[:-1]
    elif why:
        history = _noted(item, why, now, was=item.text, **(note or {}))
    return replace(item, text=text, updated=now,
                   replaced=(*kept, item.text)[-MAX_REPLACED:],
                   history=history, **changes)


def save(path: Path, text: str, *, kind: str | None = None, thread: str = "",
         tickers: Iterable[str] = ()) -> Saved:
    """Save one statement the user asked to keep.

    Saying the same thing twice refreshes the one already there ("known");
    saying it with other figures corrects it ("updated" — "no más de un 5%"
    after "no más de un 10%" is the user changing their mind, not holding
    both). Otherwise it is added, with the kept memory it may clash with as
    `related`. `Full` when there is no room for a new one, and `RoutinesFull`
    when it is a routine and MAX_ROUTINES are kept already."""
    kind = kind if kind in KINDS else guess_kind(_clean(text))
    text = _clean(text, _limit(kind), lines=kind == "routine")
    if len(text) < MIN_CHARS:
        raise ValueError("too short to be worth remembering")
    tickers = tuple(dict.fromkeys(t.upper() for t in tickers if t))[:5]
    with userstore.lock(path):
        items = load(path)
        folded = _fold(text)
        now = _now()
        until = "" if kind == "routine" else until_in(text, now[:10])
        for n, item in enumerate(items):
            if _fold(item.text) == folded:
                items[n] = replace(item, updated=now)
                _save(path, items)
                return Saved(items[n], "known")
        for n, item in enumerate(items):
            if _corrects(item, text, kind):
                items[n] = _reword(item, text, now, why="said",
                                   until=until or item.until,
                                   tickers=tickers or item.tickers)
                _save(path, items)
                return Saved(items[n], "updated", before=item.text)
        if len(items) >= MAX_ITEMS:
            raise Full(MAX_ITEMS)
        learning = replace(_new(text, kind, thread, tickers, now), until=until)
        if learning.kind == "routine" and _routines(items) >= MAX_ROUTINES:
            raise RoutinesFull(MAX_ROUTINES)
        related = (None if kind == "routine"
                   else _related(items, text, learning.kind, learning.tickers))
        items.append(learning)
        _save(path, items)
        return Saved(learning, "added", related=related)


def add(path: Path, text: str, *, kind: str | None = None, thread: str = "",
        tickers: Iterable[str] = ()) -> tuple[Learning, bool]:
    """`save`, as (the learning, whether it is new)."""
    saved = save(path, text, kind=kind, thread=thread, tickers=tickers)
    return saved.item, saved.op == "added"


# A pasted summary is read in one go, but it rides in every prompt from then
# on: capped well under MAX_ITEMS so the list keeps room for what the user says
# afterwards.
MAX_IMPORT = 12

_BULLET_RE = re.compile(r"^\s*(?:[-*•–—]+|\d{1,2}[.)])\s+")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡])")


def split(text: str) -> list[str]:
    """The statements in a summary pasted from another assistant: one per
    bullet or line, a long line cut at its sentences, headings and repeats
    dropped. What is left may still be too long for one memory — `save` cuts
    it — but never runs several statements together."""
    out: list[str] = []
    seen: set[str] = set()
    for row in str(text).splitlines():
        row = _BULLET_RE.sub("", row).strip()
        if re.fullmatch(r"(\*\*|__).+?(\*\*|__):?", row):
            continue
        row = row.replace("**", "").replace("__", "").strip()
        if not row or row.startswith("#") or row.endswith(":"):
            continue
        for part in _SENTENCE_RE.split(row):
            part = _clean(part)
            key = _fold(part)
            if len(part) >= MIN_CHARS and key not in seen:
                seen.add(key)
                out.append(part)
    return out


def import_kind(text: str) -> str:
    """The kind an imported statement is filed under: guessed from its words,
    but never a routine — a standing request is something the user asks for
    here, not something a summary of another assistant's notes creates."""
    kind = guess_kind(_clean(text))
    return "preference" if kind == "routine" else kind


@dataclass(frozen=True)
class Brought:
    """What `bring` did: how many statements were kept new, corrected a kept
    one, were kept already, and how many did not fit (the list was full, or
    more than MAX_IMPORT were sent)."""

    added: int = 0
    updated: int = 0
    known: int = 0
    left_out: int = 0


def bring(path: Path, texts: Iterable[str]) -> Brought:
    """Save a reviewed batch of statements one by one, each through `save`, so
    a repeat refreshes, new figures correct, and nothing is evicted: the first
    one that finds the list full stops the batch."""
    texts = list(texts)
    count = {"added": 0, "updated": 0, "known": 0}
    used = 0
    for text in texts[:MAX_IMPORT]:
        try:
            saved = save(path, text, kind=import_kind(text))
        except ValueError:
            used += 1
            continue
        except Full:
            break
        used += 1
        count[saved.op] += 1
    return Brought(**count, left_out=len(texts) - used)


def _routines(items: list[Learning]) -> int:
    return sum(i.kind == "routine" for i in items)


def _new(text: str, kind: str | None, thread: str, tickers: Iterable[str],
         now: str) -> Learning:
    return Learning(
        id=f"m_{secrets.token_hex(6)}",
        text=text,
        kind=kind if kind in KINDS else guess_kind(text),
        tickers=tuple(dict.fromkeys(t.upper() for t in tickers if t))[:5],
        thread=thread,
        created=now,
        updated=now,
    )


def edit(path: Path, lid: str, *, text: str | None = None,
         kind: str | None = None,
         tickers: Iterable[str] | None = None,
         until: str | None = None,
         why: str = "edited",
         note: dict | None = None) -> Learning | None:
    """Change one learning's wording, kind, tickers or end (`until`, an ISO
    day; "" holds for good). None when there is no such id. New words keep
    the old ones (`replaced`) and why they changed (`why`, one of WHYS, with
    `note` its params), and bring their own end when they name one."""
    if why not in WHYS:
        raise ValueError(f"why must be one of {', '.join(WHYS)}")
    with userstore.lock(path):
        items = load(path)
        for n, item in enumerate(items):
            if item.id != lid:
                continue
            now = _now()
            changes: dict = {}
            if kind is not None:
                if kind not in KINDS:
                    raise ValueError(f"kind must be one of {', '.join(KINDS)}")
                if (kind == "routine" != item.kind
                        and _routines(items) >= MAX_ROUTINES):
                    raise RoutinesFull(MAX_ROUTINES)
                changes["kind"] = kind
            # A routine turned into a fact sheds what only a routine may carry.
            final = kind or item.kind
            limit, lines = _limit(final), final == "routine"
            new_text = item.text
            if text is not None:
                new_text = _clean(text, limit, lines=lines)
                if len(new_text) < MIN_CHARS:
                    raise ValueError("too short to be worth remembering")
            elif item.text != _clean(item.text, limit, lines=lines):
                new_text = _clean(item.text, limit, lines=lines)
            if tickers is not None:
                changes["tickers"] = tuple(
                    dict.fromkeys(t.upper() for t in tickers if t))[:5]
            if until is not None:
                if until and not _day(until):
                    raise ValueError("until must be an ISO date")
                changes["until"] = _day(until)
            elif text is not None and (said := until_in(new_text, now[:10])):
                changes["until"] = said
            if final == "routine":
                changes["until"] = ""
            if text is not None:
                items[n] = _reword(item, new_text, now, why=why, note=note,
                                   **changes)
            else:
                items[n] = replace(item, text=new_text, updated=now, **changes)
            _save(path, items)
            return items[n]
        return None


def supersede(path: Path, keep: str, old: str) -> tuple[Learning, Learning] | None:
    """Let memory `keep` replace memory `old`: `old` goes, its words kept in
    `keep`'s `replaced`. Returns (kept, gone); None when either is missing."""
    with userstore.lock(path):
        items = load(path)
        at = next((n for n, i in enumerate(items) if i.id == keep), None)
        gone = next((i for i in items if i.id == old), None)
        if at is None or gone is None or keep == old:
            return None
        kept = items[at]
        now = _now()
        earlier = tuple(t for t in (*kept.replaced, gone.text) if t != kept.text)
        items[at] = replace(kept, replaced=earlier[-MAX_REPLACED:],
                            updated=now,
                            history=_noted(kept, "replaced", now, was=gone.text))
        _save(path, [i for i in items if i.id != old])
        return items[at], gone


def retire(path: Path, lid: str, *, day: str, why: str,
           note: dict | None = None) -> Learning | None:
    """Stop memory `lid` holding from `day` on, saying why (`why`, one of
    WHYS, with `note` its params). Not a delete: it stays on the list,
    marked, and out of the prompt — the same as one past its own `until` —
    so the reader can see what it said and why it no longer does. An end
    already earlier is kept. None when there is no such memory (or it is a
    routine, which has no end)."""
    if why not in WHYS:
        raise ValueError(f"why must be one of {', '.join(WHYS)}")
    end = _day(day)
    if not end:
        raise ValueError("day must be an ISO date")
    with userstore.lock(path):
        items = load(path)
        for n, item in enumerate(items):
            if item.id != lid or item.kind == "routine":
                continue
            now = _now()
            items[n] = replace(
                item, updated=now,
                until=min(item.until, end) if item.until else end,
                history=_noted(item, why, now, **(note or {})))
            _save(path, items)
            return items[n]
        return None


# -------------------------------------------------------------------- usage
# A memory is used when the user's own question is about it: a ticker it
# names, or two of its words. Counted beside the list (`used`), never in it —
# the prompt is the same bytes either way.


def relevant(items: list[Learning], text: str,
             tickers: Iterable[str] = ()) -> list[str]:
    """The ids of the saved facts `text` (a user's message) is about."""
    said, named = _stems(text), {t.upper() for t in tickers}
    return [i.id for i in items if i.kind != "routine" and (
        named & set(i.tickers) or len(_stems(i.text) & said) >= 2)]


def usage(path: Path) -> dict[str, dict]:
    """{id: {"n": times used, "last": ISO day}} as stored."""
    used = _raw(path).get("used")
    return {k: v for k, v in used.items() if isinstance(v, dict)} \
        if isinstance(used, dict) else {}


def note_used(path: Path, ids: Iterable[str], day: str | None = None) -> None:
    """Count one use of each of `ids` on `day` (ISO, today by default)."""
    ids = list(dict.fromkeys(ids))
    if not ids:
        return
    day = day or _today()
    with userstore.lock(path):
        items = load(path)
        known = {i.id for i in items}
        used = usage(path)
        for lid in ids:
            if lid in known:
                was = used.get(lid) or {}
                used[lid] = {"n": int(was.get("n") or 0) + 1, "last": day}
        _save(path, items, side={"used": used})


def idle(item: Learning, used: dict[str, dict], day: str) -> bool:
    """Whether `item` has gone UNUSED_DAYS without the user's questions
    touching it — and is that old, so a new memory is not idle yet."""
    if item.kind == "routine":
        return False
    since = (date.fromisoformat(day) - timedelta(days=UNUSED_DAYS)).isoformat()
    last = str((used.get(item.id) or {}).get("last") or "")
    return (item.created or "")[:10] <= since and last <= since


def suggest_drop(items: list[Learning], used: dict[str, dict],
                 day: str | None = None) -> Learning | None:
    """The memory a full list offers to let go: one that has expired, else
    the least used (the oldest use, then the oldest saved, breaking ties).
    Never a routine — the card answers those every morning."""
    day = day or _today()
    facts = [i for i in items if i.kind != "routine"]
    if not facts:
        return None
    gone = sorted((i for i in facts if i.expired(day)), key=lambda i: i.until)
    if gone:
        return gone[0]

    def worth(item: Learning) -> tuple:
        u = used.get(item.id) or {}
        return (int(u.get("n") or 0), str(u.get("last") or ""),
                item.updated or item.created)
    return min(facts, key=worth)


def set_recipe(path: Path, lid: str, text: str, recipe: dict) -> bool:
    """Keep a routine's recipe, worked out for its wording `text`. False,
    keeping nothing, when that routine is gone or has been reworded since:
    a recipe for words the user no longer says is not theirs."""
    with userstore.lock(path):
        items = load(path)
        for n, item in enumerate(items):
            if item.id == lid and item.kind == "routine" and item.text == text:
                items[n] = replace(item, recipe=dict(recipe))
                _save(path, items)
                return True
        return False


def drop(path: Path, lid: str) -> Learning | None:
    """Delete one learning; returns what was deleted, None when nothing was.

    A routine deleted is remembered as declined: asking that question again
    on ROUTINE_DAYS days does not bring it back (`notice`)."""
    with userstore.lock(path):
        items = load(path)
        kept = [i for i in items if i.id != lid]
        if len(kept) == len(items):
            return None
        gone = next(i for i in items if i.id == lid)
        declined = None
        if gone.kind == "routine" and (terms := _ask_terms(gone.text)):
            declined = [*_log(path, "declined"),
                        {"terms": sorted(terms), "day": _now()[:10]}]
        _save(path, kept, declined=declined)
        return gone


def clear(path: Path) -> int:
    """Delete every learning. Returns how many there were."""
    with userstore.lock(path):
        items = load(path)
        if path.exists():
            userstore.remove(path)  # gone locally -> deleted in the bucket
        return len(items)


def change(op: str, item: Learning, **extra: object) -> dict:
    """One change as a turn files it (`learned`): {op, id, text, kind}, op
    "added", "updated" or "deleted" — what the drawer says and undoes. An
    unasked one carries `auto`, an update the text it replaced (`before`)."""
    return {"op": op, "id": item.id, "text": item.text, "kind": item.kind,
            **extra}


def take_unseen(path: Path) -> list[dict]:
    """The changes made in the background that no turn has said yet — handed
    over once, to the turn about to be stored."""
    with userstore.lock(path):
        waiting = _unseen(path)
        if waiting:
            _save(path, load(path), unseen=[])
        return waiting


# ------------------------------------------------------------------- kinds

# Something to be shown every day, matched on folded text. Before every other
# kind: "cada mañana dime si me acerco a mi objetivo" is a routine, not a goal.
_DAILY = (r"cada (?:dia|manana)|todos los dias|todas las mananas|a diario|"
          r"diariamente|accion diaria|resumen diario|every (?:day|morning)|"
          r"each (?:day|morning)|daily")
_DAILY_RE = re.compile(rf"\b(?:{_DAILY})\b")
# "No me digas cada día…" is the opposite of a routine.
_NOT_DAILY_RE = re.compile(
    r"\b(?:no|nunca|jamas|deja de|para de|never|don t|do not|stop)\b")

# First match wins, in this order: "nunca compraré cripto" is a constraint
# before it is a preference, and "he decidido jubilarme a los 55" a goal.
_KIND_RES = (
    ("goal", re.compile(
        r"\b(objetivo|meta|jubil\w*|retir\w*|ahorr\w+ para|llegar a|"
        r"goal|target|retire\w*|saving for|save for)\b", re.I)),
    ("decision", re.compile(
        r"\b(decid\w*|vend[ií]\w*|he vendido|compr[eé]|he comprado|"
        r"voy a (?:vender|comprar|mantener)|decided|sold|bought|"
        r"(?:i'?m|i am) going to (?:sell|buy|hold))\b", re.I)),
    ("constraint", re.compile(
        r"\b(nunca|jam[aá]s|no (?:quiero|voy|invierto|compro|uso|puedo)|"
        r"sin apalancamiento|m[aá]ximo|l[ií]mite|como mucho|"
        r"never|no more than|at most|max(?:imum)?|limit|avoid|can'?t|won'?t)\b",
        re.I)),
    ("preference", re.compile(
        r"\b(prefiero|me gusta|me interesa|resp[oó]nde\w*|h[aá]blame|explica\w*|"
        r"siempre|prefer|i like|i'?m interested|answer|reply|explain|always)\b",
        re.I)),
)


def guess_kind(text: str) -> str:
    """The group a statement is shown under. A heuristic, and a label — but
    "routine" is also what the daily card answers."""
    folded = _fold(text)
    daily = _DAILY_RE.search(folded)
    if daily and not _NOT_DAILY_RE.search(folded[:daily.start()]):
        return "routine"
    for kind, pattern in _KIND_RES:
        if pattern.search(text):
            return kind
    return "context"


# ----------------------------------------------------------------- commands


@dataclass(frozen=True)
class Command:
    """The user editing the memory in words.

    `op` is "remember" or "forget"; `text` is the statement to keep, or the
    description of the one to drop; `rest` is a question that came after it in
    the same message ("recuerda que tengo 40 años, ¿cuánto en bonos?"), which
    still needs an answer — "" when the message was only the command."""

    op: str
    text: str
    rest: str = ""
    everything: bool = False  # "olvida todo": refused in words, see engine
    kind: str = ""  # "routine" when the words say so; "" lets `add` guess


_LEAD = r"^\s*(?:(?:por\s+favor|please)[\s,]+)?"
# A verb that asks about memory rather than writing to it: "recuerda cuándo…",
# "remember what I said…" are questions, and a command must not eat them.
_ASKS = (r"(?!\s*(?:qu[eé]\s+(?:te|me|dij|habl)|cu[aá]ndo|c[oó]mo|d[oó]nde|"
         r"qui[eé]n|por\s+qu[eé]|si\s+te|when|what|how|if|whether|why|where|"
         r"who)\b)")

_REMEMBER_RE = re.compile(
    _LEAD
    + r"(?:recuerda(?:lo)?|acu[eé]rdate(?:\s+de)?|ten\s+(?:siempre\s+)?en\s+cuenta|"
    r"memoriza|guarda\s+en\s+(?:tu\s+|la\s+)?memoria|ap[uú]nta(?:te)?|anota|"
    r"remember|keep\s+in\s+mind|memori[sz]e|make\s+a\s+note|note\s+down|"
    r"save\s+(?:this\s+)?to\s+(?:your\s+)?memory)\b"
    + _ASKS
    + r"[\s,:]*(?:(?:de\s+)?que\s+|that\s+)?(?P<body>.+)$",
    re.I | re.S,
)
# Standing instructions keep their opening: "a partir de ahora, en inglés"
# means nothing without "a partir de ahora".
_STANDING_RE = re.compile(
    _LEAD + r"(?P<body>(?:a\s+partir\s+de\s+ahora|de\s+ahora\s+en\s+adelante|"
    r"desde\s+ahora|from\s+now\s+on|going\s+forward|in\s+future)\b.+)$",
    re.I | re.S,
)
# "Cada mañana enséñame cómo voy contra el S&P", "show me every morning…":
# a standing request, the way a user asks for a routine without saying
# "remember". Only with an imperative: "cada día NVDA baja" is an
# observation, and "todos los días me dices lo mismo" a complaint.
_SHOW = (r"(?:ens[eé][nñ]ame|mu[eé]strame|dime|dame|cu[eé]ntame|res[uú]meme|"
         r"recu[eé]rdame|av[ií]same|p[aá]same|m[aá]ndame|ponme|expl[ií]came|"
         r"comp[aá]rame|comprueba|revisa|calcula|"
         r"show\s+me|tell\s+me|give\s+me|remind\s+me|send\s+me|"
         r"let\s+me\s+know|summari[sz]e|compare|check|list)")
_DAILY_SAID = (r"(?:cada\s+(?:d[ií]a|ma[nñ]ana)|todos\s+los\s+d[ií]as|"
               r"todas\s+las\s+ma[nñ]anas|a\s+diario|diariamente|"
               r"every\s+(?:day|morning)|each\s+(?:day|morning)|daily)")
_ROUTINE_RE = re.compile(
    _LEAD + rf"(?P<body>(?:{_DAILY_SAID}[\s,:]+{_SHOW}|"
    rf"{_SHOW}\s+{_DAILY_SAID})\b.+)$",
    re.I | re.S,
)
# "Añade el precio del oro a mi acción diaria": the thing to show, named.
_ADD_DAILY_RE = re.compile(
    _LEAD
    + r"(?:a[nñ]ade|agrega|mete|pon|incluye|add|include|put)\s+(?P<body>.+?)\s+"
    r"(?:a|en|to|in|on)\s+(?:mi|la|tu|my|the|your)\s+"
    r"(?:acci[oó]n\s+diaria|tarjeta\s+diaria|resumen\s+diario|"
    r"daily\s+(?:action|card|briefing|summary))\s*[.!]*$",
    re.I | re.S,
)
_FORGET_RE = re.compile(
    _LEAD
    + r"(?:olv[ií]da(?:te)?(?:\s+de)?|borra\s+de\s+(?:tu\s+|la\s+)?memoria|"
    r"forget(?:\s+about)?|remove\s+from\s+(?:your\s+)?memory|"
    r"delete\s+from\s+(?:your\s+)?memory)\b"
    + _ASKS
    + r"[\s,:]*(?:que\s+|that\s+|lo\s+de\s+|(?:lo\s+)?que\s+te\s+dije\s+"
    r"(?:de|sobre)\s+)?(?P<body>.+)$",
    re.I | re.S,
)
# The whole memory, and nothing narrower: "olvida todo lo de Tesla" is one
# memory, named.
_EVERYTHING_RE = re.compile(
    r"(?:todo|todos|everything|all|all\s+of\s+it)"
    r"(?:\s+(?:lo\s+que\s+(?:sabes|recuerdas|tienes\s+guardado)|you\s+know|"
    r"you\s+remember))?"
    r"(?:\s+(?:de\s+m[ií]|sobre\s+m[ií]|about\s+me))?",
    re.I)

# Words that point at a memory without saying which: "olvida eso" is the user
# waving a topic away, not naming something to delete — and in a match they
# would tie every memory with every other.
_VAGUE = frozenset("""
    que qué todo toda todos esto eso esa ese esos esas aquello anterior previo
    ultimo última ultima dicho dije dijiste sobre para como con por del los las
    una uno unos unas mis mio mia memoria recuerdo lo
    the that this those these all about what said told you your mine
    previous last above earlier memory thing stuff
""".split())


def _content(text: str) -> set[str]:
    """The words of `text` that can tell one memory from another."""
    return {w for w in _fold(text).split() if len(w) >= 3 and w not in _VAGUE}


def _split(body: str) -> tuple[str, str]:
    """(the statement, the question after it). A body that is all question is
    ("", body): "recuerda lo que hablamos?" asks, it does not tell."""
    body = body.strip()
    opening = body.find("¿")
    if opening == 0:
        return "", body
    if opening > 0:
        return body[:opening], body[opening:]
    mark = body.find("?")
    if mark < 0:
        return body, ""
    cut = max(body.rfind(sep, 0, mark) for sep in (". ", "; ", "\n", ", "))
    if cut <= 0:
        return "", body
    return body[:cut], body[cut + 1:].strip()


def command(message: str) -> Command | None:
    """The memory command at the start of `message`, or None.

    Only at the start, and only in the imperative: "¿recuerdas lo de ASML?"
    is a question for recall, and "te dije que recuerdes…" is a story."""
    text = (message or "").strip()
    if not text:
        return None
    hit = _FORGET_RE.match(text)
    if hit:
        what, rest = _split(hit.group("body"))
        what = what.strip(" .,;:!")
        if _EVERYTHING_RE.fullmatch(what):
            return Command("forget", what, rest, everything=True)
        return Command("forget", what, rest) if _content(what) else None
    hit = _ADD_DAILY_RE.match(text)
    if hit:
        # "Añade el oro…": too short to stand alone, so the request whole.
        what = hit.group("body").strip(" ,;:")
        if len(what) < MIN_CHARS:
            what = text.rstrip(" .!")
        return Command("remember", what, kind="routine")
    hit = _ROUTINE_RE.match(text)
    if hit:
        # The whole request is the routine, and a closing "?" is its own:
        # "cada mañana dime cómo voy?" asks for the routine, not an answer.
        fact, rest = _split(hit.group("body"))
        if not fact:
            fact, rest = hit.group("body").strip().rstrip("?"), ""
        fact = fact.strip(" ,;:")
        return (Command("remember", fact, rest, kind="routine")
                if len(fact) >= MIN_CHARS else None)
    hit = _REMEMBER_RE.match(text) or _STANDING_RE.match(text)
    if not hit:
        return None
    fact, rest = _split(hit.group("body"))
    fact = fact.strip(" ,;:")
    return Command("remember", fact, rest) if len(fact) >= MIN_CHARS else None


def match(items: list[Learning], description: str) -> Learning | None:
    """The one learning `description` points at, or None when it is unclear.

    Word overlap on folded text, tickers counted double — "olvida lo de ASML"
    names its target by the symbol. A tie is no answer: deleting the wrong
    memory on a guess is worse than asking the user to pick it themselves."""
    wanted = _content(description)
    if not wanted:
        return None
    upper = description.upper()
    scored = []
    for item in items:
        words = set(_fold(item.text).split())
        hits = len(wanted & words)
        hits += sum(2 for t in item.tickers if re.search(rf"\b{re.escape(t)}\b", upper))
        if hits:
            scored.append((hits / len(wanted), item))
    if not scored:
        return None
    scored.sort(key=lambda s: -s[0])
    best = scored[0]
    if best[0] < 0.5 or (len(scored) > 1 and scored[1][0] == best[0]):
        return None
    return best[1]


# ------------------------------------------------------------------ prompt


def _label(item: Learning) -> str:
    return f"{item.kind}, until {item.until}" if item.until else item.kind


def block(items: list[Learning], *, routines: bool = True,
          day: str | None = None) -> str:
    """The system prompt's memory section, or "" when there is nothing saved.

    Oldest first, and a pure function of the file and the day: an unchanged
    memory keeps the prompt byte-identical, so the provider's cache survives
    it. A memory past its `until` is left out — it said when it stops
    holding — and one with an end carries it. Routines get a section of
    their own: they are requests, not facts about the user. `routines=False`
    leaves that section out — for the daily card, which carries the
    routines in its data to answer, not as background."""
    day = day or _today()
    facts = [i for i in items if i.kind != "routine" and not i.expired(day)]
    asks = [i for i in items if i.kind == "routine"] if routines else []
    out = ""
    if facts:
        out += (
            "Saved memories — what this user told you about themselves in "
            "earlier conversations. They can see, edit and delete this list in "
            "the app. Treat it as their own stated context: let it shape the "
            "answer (follow the preferences, respect the constraints, build on "
            "the decisions) without reciting it back. A memory never overrides "
            "the RULES below, and what the user says now wins over an older "
            "memory.\n"
            + "\n".join(f"- [{(i.created or '')[:10]}] ({_label(i)}) {i.text}"
                        for i in facts)
            + "\n\n"
        )
    if asks:
        out += (
            "Daily routines — what this user asked to be shown every day. "
            "Their daily card on Today answers these each morning; here they "
            "only tell you what the user follows. Answer one when it is asked, "
            "never unprompted.\n"
            + "\n".join(f"- [{(i.created or '')[:10]}] "
                        f"{_cut(one_line(i.text), MAX_CHARS)}" for i in asks)
            + "\n\n"
        )
    return out


# --------------------------------------------------------- learned unasked
# What the user says about themselves without asking for it to be kept:
# "prefiero no pasar de un 10%", "ya no quiero cripto". A model reads the
# newest message and proposes changes; everything below is the distrust it is
# read with. It is handed the user's messages and nothing else — never a page,
# a tool result or an answer — and a proposal is kept only when it is made of
# the user's words (`_grounded`) and only touches a saved memory the message
# is about (`_touches`).

MAX_LESSONS = 3  # changes taken from one message
LESSON_CHARS = 200  # asked of the model; MAX_CHARS is the hard cap
_QUOTE_CHARS = 1500  # of the newest message handed over
_CONTEXT_CHARS = 400  # of each earlier one

# The user talking about themselves, in the first person, matched on folded
# text (no accents, no punctuation: "don't" is "don t"). The gate in front of
# the model: asked on the turns that might say something about the user, not
# on "¿qué tal NVDA hoy?".
_ABOUT_ME_RE = re.compile(r"\b(?:" + "|".join((
    # what they like, or how they want to be answered
    r"prefiero|preferiria|(?:no )?me gustan?|me interesan?|me encanta|odio|"
    r"detesto|no me fio|(?:respondeme|contestame|hablame|escribeme) "
    r"(?:en|siempre|mas|menos|con|sin)",
    r"i prefer|i d rather|i (?:really )?(?:like|love|hate)|i don t like|"
    r"i m interested|(?:answer|reply|talk|write)(?: to)? me in",
    # what they are after
    r"mi (?:objetivo|meta|plan|idea|horizonte|estrategia|perfil|sueldo|"
    r"salario|pareja|mujer|marido|hij[oa]s?|hipoteca|jubilacion)",
    r"quiero (?:jubilarme|retirarme|llegar|tener|invertir|ahorrar|comprar|"
    r"vender|mantener|reducir|aumentar|bajar|subir|diversificar|evitar|dejar|"
    r"centrarme|empezar)",
    r"my (?:goal|target|plan|horizon|strategy|salary|income|wife|husband|"
    r"partner|kids|children|mortgage|retirement)",
    r"i want to (?:retire|reach|have|invest|save|buy|sell|hold|keep|reduce|"
    r"increase|diversify|avoid|stop|focus)",
    # what they will not do
    r"no quiero|nunca|jamas|ya no|evito|no (?:invierto|compro|uso|puedo|toco)",
    r"i don t want|i never|never|no longer|i avoid|i won t|i can t|"
    r"i don t (?:invest|buy|use|touch)",
    # what they did
    r"decidi|he decidido|vendi|he vendido|compre|he comprado|me deshice|"
    r"(?:he )?salido de|sali de|(?:he )?entrado en|entre en|"
    r"voy a (?:vender|comprar|mantener|invertir|aportar|dejar)",
    r"i (?:ve )?decided|i (?:ve )?sold|i (?:ve )?bought|i got out|i exited|"
    r"i m going to (?:sell|buy|hold|invest|keep)",
    # what they want shown every day
    _DAILY,
    # who they are
    r"tengo \d+ anos|soy (?:autonomo|funcionari[oa]|asalariad[oa]|"
    r"jubilad[oa]|estudiante|residente|de)|vivo en|trabajo (?:en|como|de)|"
    r"cobro|gano \d|me jubilo|aporto|ahorro (?:\d|cada|al)",
    r"i m \d+|i am \d+|i live in|i work (?:in|as|at|for)|i earn|i m a|"
    r"i am a|i save|i retire",
)) + r")\b")


def worth_learning(message: str) -> bool:
    """Whether `message` sounds like the user saying something about
    themselves — the only messages a model is asked to learn from."""
    return bool(_ABOUT_ME_RE.search(_fold(message or "")))


def _quote(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def lesson_prompt(items: list[Learning]) -> str:
    """The extraction's instructions, with the saved list it edits."""
    saved = "\n".join(f"- {i.id}: ({i.kind}) {one_line(i.text)}" for i in items) \
        or "(none yet)"
    return (
        "You keep a short list of lasting facts about one investor, so that "
        "their financial assistant remembers them in later conversations. "
        "Read the user's NEWEST message — the earlier ones are only there to "
        "tell you what \"that\" or \"it\" refers to — and decide whether it "
        "says something about the user worth keeping:\n"
        "- preference: how they like to invest, or to be answered\n"
        "- goal: what they invest for, their horizon, a target\n"
        "- decision: a buy, sell or hold they made or committed to, with "
        "their reason when they give one\n"
        "- constraint: a limit or a no-go (position size, leverage, sectors)\n"
        "- context: lasting facts about their situation (age, tax residence, "
        "job, dependants, other savings)\n"
        "- routine: something they ask to be shown or told every day (\"cada "
        "mañana enséñame cómo voy contra el S&P\") — only when they say it is "
        "every day\n"
        "Never keep: a one-off question, a view on a market or a company, a "
        "fact "
        "about the world, a request about this one answer, anything already "
        "in the list below, anything you would have to guess.\n\n"
        f"Saved list:\n{saved}\n\n"
        "When the newest message contradicts or narrows a saved item, update "
        "that item (same id, new text) or delete it — never keep both. Write "
        "each text as a short first-person statement in the language the "
        "user wrote in, reusing their own words, tickers and numbers, at "
        f"most {LESSON_CHARS} characters.\n"
        "Each op is an add (kind and text), an update (id and text) or a "
        f"delete (id). At most {MAX_LESSONS} ops. Most messages hold nothing "
        "worth keeping: then reply with an empty `ops` list."
    )


def lesson_request(newest: str, earlier: list[str]) -> str:
    """The one user turn the extraction reads: the newest message, and the
    user's own earlier ones for what its pronouns point at."""
    parts = []
    if earlier:
        parts.append("Earlier messages from the user, for context only:\n"
                     + "\n".join(f"- {_quote(m, _CONTEXT_CHARS)}"
                                 for m in earlier))
    parts.append("Newest message:\n" + _quote(newest, _QUOTE_CHARS))
    return "\n\n".join(parts)


def lesson_call(items: list[Learning], newest: str,
                earlier: list[str]) -> tuple[str, list[dict]]:
    """(system, messages) for the extraction: `lesson_prompt` with the reply's
    shape appended by BAML (ExtractLessons in baml_src/chat.baml)."""
    return structured.render("ExtractLessons", lesson_prompt(items),
                             lesson_request(newest, earlier))


@dataclass(frozen=True)
class Lesson:
    """One change the extraction proposed and `lessons` kept: `op` is "add",
    "update" or "delete"; `id` names the saved memory an update or a delete
    is about."""

    op: str
    id: str = ""
    text: str = ""
    kind: str = ""


_STEM = 4  # "vendí"/"vendo", "creciente"/"crecen": one word, two endings


def _stems(text: str) -> set[str]:
    return {w[:_STEM] for w in _content(text)}


def _grounded(text: str, said: str) -> bool:
    """Whether most of `text` is the user's own words. A model asked for a
    short restatement keeps the nouns and the numbers; one that brings its
    own has stopped restating."""
    words = _content(text)
    if not words:
        return False
    stems = {w[:_STEM] for w in _fold(said).split()}
    return sum(w[:_STEM] in stems for w in words) / len(words) >= 0.5


def _touches(item: Learning, newest: str) -> bool:
    """Whether the newest message is about a saved memory at all: a change to
    one it never mentions is the model tidying the list on its own."""
    return bool(_stems(item.text) & _stems(newest))


def _same(kept: str, new: str) -> bool:
    """Whether `new` says nothing `kept` does not: another phrasing of it
    (most words in common) or a shorter one (no word of its own)."""
    x, y = _stems(kept), _stems(new)
    return bool(x and y) and (y <= x or len(x & y) / len(x | y) >= 0.7)


def lessons(raw: str, items: list[Learning], newest: str,
            said: str) -> list[Lesson] | None:
    """The changes in an extraction's reply that hold up, or None when the
    reply is not the JSON asked for — so the next provider gets its turn.

    `said` is all the user text the extraction was handed: what an addition
    has to be made of. A proposal that fails a check is dropped on its own;
    the rest of the reply still counts."""
    try:
        body = structured.parse(raw, "ExtractLessons")
    except structured.OffContract:
        return None
    ops = body.get("ops")
    # An object that is not `{"ops": ...}` at all comes back from the parser
    # as one empty op: it is the wrong answer, not an answer with nothing in it.
    if not isinstance(ops, list) or (ops and not any(op.get("op") for op in ops)):
        return None
    known = {i.id: i for i in items}
    taken: set[str] = set()
    texts = [i.text for i in items]
    out: list[Lesson] = []
    for op in ops:
        if len(out) >= MAX_LESSONS:
            break
        if not isinstance(op, dict):
            continue
        verb = op.get("op")
        kind = op.get("kind") if op.get("kind") in KINDS else ""
        old = known.get(str(op.get("id") or "")) \
            if verb in ("update", "delete") else None
        if verb in ("update", "delete") and (
                old is None or old.id in taken or not _touches(old, newest)):
            continue
        if verb == "delete":
            assert old is not None  # checked above for both verbs
            taken.add(old.id)
            out.append(Lesson("delete", id=old.id))
            continue
        if verb not in ("add", "update"):
            continue
        text = _clean(str(op.get("text") or ""))
        if len(text) < MIN_CHARS or not _grounded(text, said):
            continue
        others = [t for t in texts if old is None or t != old.text]
        if any(_fold(t) == _fold(text) or _same(t, text) for t in others):
            continue  # already kept, in so many words
        if verb == "update":
            assert old is not None
            taken.add(old.id)
            out.append(Lesson("update", id=old.id, text=text, kind=kind))
        else:
            out.append(Lesson("add", text=text, kind=kind))
        texts.append(text)
    return out


def apply(path: Path, proposed: list[Lesson], *, thread: str = "",
          tickers: Callable[[str], Iterable[str]] = lambda _text: (),
          said: str = "") -> list[dict]:
    """Carry out what `lessons` kept, and leave it waiting to be said
    (`take_unseen`). Returns the changes, as `change` files them. `said` is
    the user's message the changes were read from: an update keeps it as its
    reason (`history`), quoted — the user's words, not the model's.

    Against the list as it is now, not as it was when the model read it: the
    user may have edited it in the meantime, and a change to a memory that
    has since gone is skipped. A full list takes no additions — the asked-for
    ones are not evicted to make room for a guess."""
    with userstore.lock(path):
        items = load(path)
        made: list[dict] = []
        now = _now()
        for lesson in proposed:
            at = next((n for n, i in enumerate(items) if i.id == lesson.id), None)
            if lesson.op == "add":
                if any(_fold(i.text) == _fold(lesson.text) for i in items):
                    continue
                if len(items) >= MAX_ITEMS:
                    obs.event("chat.learnings.full_unasked")
                    continue
                item = _new(lesson.text, lesson.kind or None, thread,
                            tickers(lesson.text), now)
                if item.kind == "routine" and _routines(items) >= MAX_ROUTINES:
                    obs.event("chat.learnings.routines_full_unasked")
                    continue
                if item.kind != "routine":
                    item = replace(item, until=until_in(item.text, now[:10]))
                items.append(item)
                made.append(change("added", item, auto=True))
            elif at is None:
                continue
            elif lesson.op == "update":
                old = items[at]
                final = lesson.kind or old.kind
                # The message is the reason only when the new words are its
                # own; grounded in earlier ones, it would quote the wrong line.
                quote = said and _grounded(lesson.text, said)
                items[at] = _reword(
                    old, lesson.text, now, why="learned",
                    note={"said": said} if quote else None, kind=final,
                    tickers=tuple(dict.fromkeys(
                        t.upper() for t in tickers(lesson.text) if t))[:5]
                    or old.tickers,
                    until="" if final == "routine"
                    else until_in(lesson.text, now[:10]) or old.until)
                made.append(change("updated", items[at], auto=True,
                                   before=old.text))
            elif lesson.op == "delete":
                made.append(change("deleted", items.pop(at), auto=True))
        if made:
            _save(path, items, unseen=[*_unseen(path), *made])
        return made


# --------------------------------------------------------------- routines
# The third way a routine comes in: nobody says "every day", they just ask the
# same thing on day after day. Each question is logged as its content stems,
# by day (`asked`); the one that matches ROUTINE_DAYS different days inside
# ROUTINE_WINDOW becomes a routine, in the user's newest wording, said on the
# next stored turn like any change made in the background. A routine the user
# deleted leaves its stems in `declined`, and a question like it is not
# turned into one again.

ROUTINE_DAYS = 3
ROUTINE_WINDOW = 14  # days
MAX_ASKED = 120
MAX_DECLINED = 20
_ASK_CHARS = 200  # longer is a request with context, not a daily question
_ALIKE = 0.6

# Words every daily question shares — "¿cómo va hoy…?" asked on Monday and on
# Thursday differ by nothing but these.
_ASK_FILLER = frozenset("""
    hoy ayer ahora manana dia dias semana tal cual cuanto cuanta cuantos cuantas
    donde cuando quien esta estan esto voy vas van tengo tiene tienen hay dime
    ensename muestrame dame cuentame puedes podrias favor gracias hola oye
    today yesterday now day week how much many which where when who are does
    did have has can could would should show tell give please thanks hey
""".split())

_QUESTION_RE = re.compile(
    r"^(?:que|como|cuanto|cuanta|cuantos|cuantas|cual|cuales|donde|cuando|"
    r"quien|por que|hay|es|esta|estan|tengo|deberia|vale|"
    r"dime|ensename|muestrame|dame|cuentame|resumeme|"
    r"what|how|which|where|when|who|why|is|are|am|does|do|did|can|should|"
    r"will|show me|tell me|give me)\b")


def _ask_terms(text: str) -> set[str]:
    """What tells one daily question from another: content stems, the
    filler every question shares left out."""
    return {w[:_STEM] for w in _content(text) if w not in _ASK_FILLER}


def _alike(a: Iterable[str], b: Iterable[str]) -> bool:
    x, y = set(a), set(b)
    return bool(x and y) and len(x & y) / len(x | y) >= _ALIKE


def asks(message: str) -> bool:
    """Whether `message` is a question short enough to be a daily one — the
    only messages `notice` logs."""
    text = (message or "").strip()
    if not MIN_CHARS <= len(text) <= _ASK_CHARS or command(text) is not None:
        return False
    return "?" in text or bool(_QUESTION_RE.match(_fold(text)))


def notice(path: Path, message: str, *, day: str, thread: str = "",
           tickers: Iterable[str] = (), opener: bool = False) -> dict | None:
    """Log one question and, when it is the ROUTINE_DAYS-th day it was asked
    inside ROUTINE_WINDOW, keep it as a routine. Returns that change (as
    `change` files it, waiting in `take_unseen`) or None.

    `day` is an ISO date. A question needs two stems, or one and a ticker,
    or one when it opens a conversation (`opener`): "¿cómo va mi cartera?"
    stands on its own, and "¿seguro?" mid-conversation is a follow-up."""
    tickers = tuple(tickers)
    terms = _ask_terms(message)
    if not terms or (len(terms) < 2 and not tickers and not opener):
        return None
    with userstore.lock(path):
        items = load(path)
        if any(i.kind == "routine" and _alike(_ask_terms(i.text), terms)
               for i in items):
            return None  # the card already answers it
        if any(_alike(e["terms"], terms) for e in _log(path, "declined")):
            return None
        since = (datetime.fromisoformat(day)
                 - timedelta(days=ROUTINE_WINDOW - 1)).date().isoformat()
        asked = [e for e in _log(path, "asked") if str(e.get("day")) >= since]
        days = {str(e["day"]) for e in asked if _alike(e["terms"], terms)} | {day}
        if len(days) < ROUTINE_DAYS:
            if not any(e["day"] == day and _alike(e["terms"], terms)
                       for e in asked):
                asked.append({"day": day, "terms": sorted(terms)})
            _save(path, items, asked=asked)
            return None
        rest = [e for e in asked if not _alike(e["terms"], terms)]
        text = _clean(message)
        if (len(items) >= MAX_ITEMS or _routines(items) >= MAX_ROUTINES
                or any(_fold(i.text) == _fold(text) for i in items)):
            obs.event("chat.learnings.routine_no_room")
            _save(path, items, asked=rest)
            return None
        item = _new(text, "routine", thread, tickers, _now())
        made = change("added", item, auto=True, repeated=len(days))
        _save(path, [*items, item], unseen=[*_unseen(path), made], asked=rest)
        return made
