"""The calendar as a subscribable iCalendar feed.

Google and Apple Calendar fetch a feed URL with no cookie and no header, so the
URL itself has to be the credential: a random per-account token, read-only,
that the reader can replace to cut off anyone who has it. It is never the
address or the account's directory name.

Two stores, like the MCP connector's: the account keeps its own token (so the
panel can show the link again), and one global index keeps only each token's
sha256 mapped to the account, because the request arrives before anybody knows
whose it is. The index only finds a candidate; the stored token is then
compared in constant time, so a stale or hand-edited index entry grants
nothing.

The feed says the least it can: a name, what kind of day it is, and the day.
No amounts, no share counts, no position sizes.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from stocks import atomic, i18n, obs, storage
from stocks.accounts import UserPaths
from stocks.api.deps import resolve_account
from stocks.config import DATA_DIR

DIR = DATA_DIR / "calendar"
INDEX = DIR / "feeds.json"
FILE = "calendar_feed.json"

TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
PRODID = "-//MyBrainStock//Calendar//EN"
DOMAIN = "mybrainstock.com"

_lock = threading.RLock()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _own(paths: UserPaths) -> Path:
    return paths.prefs.with_name(FILE)


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_json(path, data, indent=1, sort_keys=True)
    try:
        storage.persist(path)
    except Exception as exc:  # noqa: BLE001 — still works on this instance
        obs.warn("calendar_feed.persist_failed", error_type=type(exc).__name__)


def _restore(paths: UserPaths | None = None) -> None:
    """Pull the index (and the account's own file) from the bucket before any
    read or write: on a fresh instance the local copies are empty, and a write
    from there would replace every other account's entry in the bucket."""
    storage.restore_once(DIR, (INDEX,))
    if paths is not None:
        own = _own(paths)
        storage.restore_once(own, (own,))


def token_for(paths: UserPaths, email: str, lang: str | None = None) -> str:
    """This account's feed token, made on the first ask and the same after.
    `lang` is the language the feed speaks, kept beside the token."""
    with _lock:
        _restore(paths)
        held = _read(_own(paths))
        if TOKEN_RE.fullmatch(str(held.get("token") or "")):
            if lang and held.get("lang") != lang:
                _write(_own(paths), {**held, "lang": lang})
            return str(held["token"])
        return _issue(paths, email, lang)


def rotate(paths: UserPaths, email: str, lang: str | None = None) -> str:
    """A new token; the old link stops working at once."""
    with _lock:
        _restore(paths)
        return _issue(paths, email, lang)


def lang_of(paths: UserPaths) -> str | None:
    """The language stored when the link was made, if any."""
    lang = _read(_own(paths)).get("lang")
    return lang if isinstance(lang, str) else None


def _issue(paths: UserPaths, email: str, lang: str | None) -> str:
    old = str(_read(_own(paths)).get("token") or "")
    token = secrets.token_urlsafe(32)
    index = _read(INDEX)
    index.pop(_digest(old), None)
    index[_digest(token)] = email.strip().lower()
    _write(_own(paths), {"token": token, **({"lang": lang} if lang else {})})
    _write(INDEX, index)
    return token


def account_for(token: str) -> UserPaths | None:
    """The account a feed token belongs to, or None for any other string."""
    if not TOKEN_RE.fullmatch(token):
        return None
    with _lock:
        _restore()
        email = _read(INDEX).get(_digest(token))
    if not isinstance(email, str):
        return None
    try:
        # Restores the account's book from the bucket, creates nothing.
        paths = resolve_account(email)
    except Exception:  # noqa: BLE001 — a bad entry is just an unknown token
        return None
    with _lock:
        _restore(paths)
    held = str(_read(_own(paths)).get("token") or "")
    if not secrets.compare_digest(held.encode(), token.encode()):
        return None
    return paths


# ------------------------------------------------------------------ the text


@dataclass(frozen=True)
class Item:
    kind: str  # "print" | "exdiv" | "tax" | "rebuy"
    day: date
    summary: str
    name: str  # what the UID is made of: the ticker or the deadline's key


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next, after one space."""
    out: list[str] = []
    current = b""
    limit = 75
    for char in line:
        piece = char.encode()
        if len(current) + len(piece) > limit:
            out.append(current.decode())
            current, limit = b"", 74
        current += piece
    out.append(current.decode())
    return "\r\n ".join(out)


def _uid(feed: str, item: Item) -> str:
    key = f"{feed}|{item.kind}|{item.name}|{item.day.isoformat()}"
    return f"{hashlib.sha256(key.encode()).hexdigest()[:32]}@{DOMAIN}"


def render(items: Iterable[Item], token: str, lang: str | None, now: datetime) -> str:
    """The feed as RFC 5545 text, CRLF-terminated, all-day events."""
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    feed = _digest(token)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape(i18n.translate('earnings.feed_name', lang))}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
        "X-PUBLISHED-TTL:PT12H",
    ]
    for item in sorted(items, key=lambda i: (i.day, i.kind, i.name)):
        lines += [
            "BEGIN:VEVENT",
            f"UID:{_uid(feed, item)}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{item.day:%Y%m%d}",
            f"DTEND;VALUE=DATE:{item.day + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{_escape(item.summary)}",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)
