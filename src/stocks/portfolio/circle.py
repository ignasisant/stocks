"""Who may read an account's book, and how much of it.

The owner invites people by exact email address and decides what each sees.
There is no directory of accounts to search: an address is either known to
the inviter or it is not, so the app never tells anyone who else uses it.

Two files hold the state, and only one of them is the truth:

* `grants.json`, in the owner's account (`UserPaths.grants`): one row per
  person invited — the address, the facets, the status. Every check reads
  this file, so revoking here ends the access whatever else is lying around.
* `data/circle/<viewer slug>.json`, outside any account: the viewer's inbox of
  pointers (grant id, owner address). It exists because accounts cannot be
  searched by who invited them, and because the invited address may not have
  an account yet — the pointer is waiting when it signs up. A pointer opens
  nothing by itself; `resolve` follows it back to the owner's row.

A link is the same invitation without an address: a row with no viewer and a
token's hash (`data/circle/links/<hash>.json` points back at the owner, since
a token cannot be searched for). Opening it asks the reader to accept; doing so
binds the row to their address and burns the token. It is single use and short
lived, and the owner sees who took it and can revoke like any other row.

What a viewer sees is not decided here but by `api/routes/circle.py`, which
projects the owner's own figures through a whitelist. This module only says
what was granted.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from stocks import storage, userstore
from stocks.accounts import UserPaths, slug
from stocks.config import DATA_DIR

INBOX_DIR = DATA_DIR / "circle"
ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}$")

# Enough for a family and a few friends; a book is not a feed.
MAX_GRANTS = 20
MAX_EMAIL = 254

PENDING, ACCEPTED, OPEN = "pending", "accepted", "open"

# A link nobody opened for a week is a link that was pasted somewhere it should
# not have been; the owner can make another.
LINK_TTL_S = 7 * 86400
# An address is told about an invitation at most this often, whoever invites:
# the cap on invitations is per sender, and a stranger's inbox is not theirs to
# fill. Past it the invitation still stands (and the sender is told nothing
# different) but nothing is sent.
NOTIFY_GAP_S = 86400
NOTIFY_WEEK_MAX = 3
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")

# What each preset shows. The two facets that matter for a leak are `amounts`
# (any figure in money: value, cost, gain, shares, what was put in) and
# `composition`; `performance` is percentages only.
PRESETS: dict[str, dict] = {
    "percent": {"composition": "weights", "performance": True, "amounts": False},
    "all": {"composition": "weights", "performance": True, "amounts": True},
}
CUSTOM = "custom"
COMPOSITIONS = ("count", "weights")


@dataclass(frozen=True)
class Facets:
    composition: str
    performance: bool
    amounts: bool

    def stored(self) -> dict:
        return {"composition": self.composition, "performance": self.performance,
                "amounts": self.amounts}


def facets_of(preset: str, custom: dict | None = None) -> Facets | None:
    """The facets a preset (or a hand-made set) names; None when it names
    nothing the app knows — a typo must never widen what is shown."""
    if preset in PRESETS:
        return Facets(**PRESETS[preset])
    if preset != CUSTOM or not isinstance(custom, dict):
        return None
    composition = custom.get("composition")
    if composition not in COMPOSITIONS:
        return None
    # "Only how many" is the whole answer: nothing else goes with it.
    named = composition == "weights"
    return Facets(
        composition=composition,
        performance=custom.get("performance") is True and named,
        amounts=custom.get("amounts") is True and named,
    )


# Practical, not RFC-complete: a dotted local part of letters, digits and the
# usual `._%+-`, and a domain of dot-separated labels ending in a 2+ letter TLD.
# Anything else (spaces, quotes, angle brackets, `a@b.`, `a@.com`, `a@b..c`,
# `a..b@c.com`, a leading or trailing hyphen in a label) is not an address.
_ADDRESS = re.compile(
    r"[a-z0-9!#$%&'*+=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+=?^_`{|}~-]+)*"
    r"@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
    re.ASCII,
)


def address(raw: str) -> str | None:
    """The address as it is keyed, or None when it is not one."""
    email = (raw or "").strip().lower()
    if len(email) > MAX_EMAIL or len(email.split("@")[0]) > 64:
        return None
    return email if _ADDRESS.fullmatch(email) else None


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _inbox(viewer: str) -> Path:
    return INBOX_DIR / f"{slug(viewer)}.json"


def _fetched(path: Path) -> Path:
    """`path`, pulled from the bucket first when this host has not got it."""
    if not path.exists() and storage.enabled():
        storage.restore(path)
    return path


def account(email: str, *files: str):
    """Another account's paths, with the named files on disk.

    Only a sign-in restores an account, and this host may have booted since
    theirs: the reader is then the first to ask, and a file not pulled reads as
    "no grant" (or, for the notice, as "no account")."""
    from stocks import accounts

    paths = accounts.paths_for(email, accounts.configured_owner())
    for name in files:
        _fetched(getattr(paths, name))
    return paths


# ------------------------------------------------------------------- owner

def grants(paths: UserPaths) -> list[dict]:
    """The owner's rows, oldest first."""
    rows = userstore.read(paths.grants, list)
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


def find(paths: UserPaths, grant_id: str) -> dict | None:
    return next((g for g in grants(paths) if g["id"] == grant_id), None)


class Refused(Exception):
    """A change the rules do not allow; `reason` is an i18n-free token."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def invite(paths: UserPaths, owner: str, viewer: str, preset: str,
           custom: dict | None = None) -> tuple[dict, bool]:
    """Let `viewer` see this book, pending their acceptance.

    Returns the row and whether it is a new one. Inviting an address that is
    already on the list changes nothing and does not announce itself again, so
    a double click is not two emails. Raises `Refused`.
    """
    email = address(viewer)
    facets = facets_of(preset, custom)
    if email is None:
        raise Refused("address")
    if facets is None:
        raise Refused("preset")
    if email == owner.strip().lower():
        raise Refused("self")
    with userstore.edit(paths.grants, list) as rows:
        for row in rows:
            if row.get("viewer") == email:
                return dict(row), False
        if len(rows) >= MAX_GRANTS:
            raise Refused("full")
        row = {"id": secrets.token_urlsafe(12), "viewer": email,
               "preset": preset, "facets": facets.stored(),
               "status": PENDING, "created": _now()}
        rows.append(row)
    with userstore.edit(_fetched(_inbox(email)), list) as inbox:
        inbox.append({"id": row["id"], "owner": owner.strip().lower()})
    return dict(row), True


def change(paths: UserPaths, grant_id: str, preset: str,
           custom: dict | None = None) -> dict | None:
    """Re-set what an existing row shows. None when there is no such row;
    `Refused("preset")` for a preset the app does not know."""
    facets = facets_of(preset, custom)
    if facets is None:
        raise Refused("preset")
    with userstore.edit(paths.grants, list) as rows:
        for row in rows:
            if row.get("id") == grant_id:
                row["preset"], row["facets"] = preset, facets.stored()
                return dict(row)
    return None


def revoke(paths: UserPaths, grant_id: str) -> bool:
    """Take the row out. The access ends in the same step: `resolve` reads
    this file. The viewer's pointer goes with it, best effort."""
    with userstore.edit(paths.grants, list) as rows:
        row = next((r for r in rows if r.get("id") == grant_id), None)
        if row is None:
            return False
        rows.remove(row)
    _spend_link(row)
    _unpoint(str(row.get("viewer") or ""), grant_id)
    return True


def _unpoint(viewer: str, grant_id: str) -> None:
    if not viewer:
        return
    path = _fetched(_inbox(viewer))
    if not path.exists():
        return
    with userstore.edit(path, list) as inbox:
        inbox[:] = [p for p in inbox if p.get("id") != grant_id]


# ------------------------------------------------------------------- links

def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def may_notify(viewer: str, now: float | None = None) -> bool:
    """Whether `viewer` may be sent an invitation notice now; records it when so.

    One a day and three a week per address, across every owner. Kept in its own
    file beside the inbox, apart from the pointers, so revoking and inviting
    again does not reset it.
    """
    email = address(viewer)
    if email is None:
        return False
    now = time.time() if now is None else now
    path = INBOX_DIR / "notified" / f"{slug(email)}.json"
    with userstore.edit(_fetched(path), list) as sent:
        sent[:] = [t for t in sent if isinstance(t, (int, float)) and now - t < 7 * 86400]
        if sent and now - max(sent) < NOTIFY_GAP_S:
            return False
        if len(sent) >= NOTIFY_WEEK_MAX:
            return False
        sent.append(now)
    return True


def _link_file(token: str) -> Path:
    return INBOX_DIR / "links" / f"{_digest(token)}.json"


def _expiry(row: dict) -> float:
    try:
        return datetime.strptime(
            str(row["link_expires"]), "%Y-%m-%dT%H:%M:%SZ"
        ).replace(tzinfo=UTC).timestamp()
    except (KeyError, ValueError):
        return 0.0


def expired(row: dict) -> bool:
    """An open row whose link has run out of time."""
    return row.get("status") == OPEN and _expiry(row) <= time.time()


def make_link(paths: UserPaths, owner: str, preset: str,
              custom: dict | None = None) -> tuple[dict, str]:
    """Open an invitation with no address. Returns the row and the token — the
    only moment the token exists in the clear; what is stored is its hash."""
    facets = facets_of(preset, custom)
    if facets is None:
        raise Refused("preset")
    token = secrets.token_urlsafe(24)
    expires = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + LINK_TTL_S))
    with userstore.edit(paths.grants, list) as rows:
        if len(rows) >= MAX_GRANTS:
            raise Refused("full")
        row = {"id": secrets.token_urlsafe(12), "viewer": None,
               "preset": preset, "facets": facets.stored(), "status": OPEN,
               "created": _now(), "link": _digest(token), "link_expires": expires}
        rows.append(row)
    with userstore.edit(_link_file(token), dict) as pointer:
        pointer.update({"owner": owner.strip().lower(), "id": row["id"]})
    return dict(row), token


def _link_row(token: str) -> tuple[str, UserPaths, dict] | None:
    """The owner, their files and the open row a token names; None for a token
    that is unknown, spent, expired or revoked — callers answer all four alike."""

    if not TOKEN_RE.match(token or ""):
        return None
    pointer = userstore.read(_fetched(_link_file(token)), dict)
    owner = str(pointer.get("owner") or "")
    if not owner:
        return None
    paths = account(owner, "grants")
    row = find(paths, str(pointer.get("id") or ""))
    if (row is None or row.get("status") != OPEN
            or row.get("link") != _digest(token) or expired(row)):
        return None
    return owner, paths, row


def peek(token: str, viewer: str) -> dict | None:
    """What opening a link would grant `viewer`: the owner and the facets, for
    the screen that asks them to accept. None when it cannot be used by them."""
    hit = _link_row(token)
    if hit is None or hit[0] == viewer.strip().lower():
        return None
    return {"owner": hit[0], "row": hit[2]}


def redeem(token: str, viewer: str) -> dict | None:
    """`viewer` accepts a link: the row becomes theirs, accepted, and the token
    is spent in the same locked write, so two readers cannot both take it."""
    email = address(viewer)
    hit = _link_row(token)
    if email is None or hit is None or hit[0] == email:
        return None
    owner, paths, row = hit
    taken = None
    with userstore.edit(paths.grants, list) as rows:
        mine = next((r for r in rows if r.get("id") == row["id"]), None)
        if (mine is None or mine.get("status") != OPEN
                or mine.get("link") != _digest(token)):
            return None
        # Already invited by address: the link settles that row instead of
        # leaving two for one person.
        earlier = next((r for r in rows if r.get("viewer") == email), None)
        target = earlier if earlier is not None else mine
        target.update(viewer=email, preset=mine["preset"], facets=mine["facets"],
                      status=ACCEPTED, accepted=_now())
        if earlier is not None:
            rows.remove(mine)
        for key in ("link", "link_expires"):
            target.pop(key, None)
        taken = dict(target)
    userstore.remove(_link_file(token))
    with userstore.edit(_fetched(_inbox(email)), list) as inbox:
        if not any(p.get("id") == taken["id"] for p in inbox):
            inbox.append({"id": taken["id"], "owner": owner})
    return taken


def _spend_link(row: dict) -> None:
    """Drop a revoked row's token, which would find nothing anyway."""
    if row.get("link"):
        userstore.remove(INBOX_DIR / "links" / f"{row['link']}.json")


# ------------------------------------------------------------------ viewer

def offered(viewer: str) -> list[dict]:
    """What `viewer` has been offered or been given: pointer plus the owner's
    current row, joined. A pointer whose row is gone (revoked, account
    deleted) is dropped from the answer. `owner_row` is the row itself."""
    out = []
    for pointer in userstore.read(_fetched(_inbox(viewer)), list):
        if not isinstance(pointer, dict) or not ID_RE.match(str(pointer.get("id"))):
            continue
        owner = str(pointer.get("owner") or "")
        row = _owner_row(owner, str(pointer["id"]), viewer)
        if row is not None:
            out.append({"owner": owner, "grant": row,
                        "paths": account(owner)})
    return out


def _owner_row(owner: str, grant_id: str, viewer: str) -> dict | None:
    """The owner's row for `grant_id`, if it names `viewer`."""
    row = find(account(owner, "grants"), grant_id)
    return row if row is not None and row.get("viewer") == viewer else None


def accept(viewer: str, grant_id: str) -> bool:
    """`viewer` takes up an invitation. False when it is not theirs."""
    for item in offered(viewer):
        if item["grant"]["id"] == grant_id:
            with userstore.edit(item["paths"].grants, list) as rows:
                for row in rows:
                    if row.get("id") == grant_id:
                        row["status"], row["accepted"] = ACCEPTED, _now()
            return True
    return False


def leave(viewer: str, grant_id: str) -> bool:
    """`viewer` declines or stops looking: the owner's row goes too, so the
    owner sees the person is no longer on the list."""
    for item in offered(viewer):
        if item["grant"]["id"] == grant_id:
            return revoke(item["paths"], grant_id)
    return False


def resolve(viewer: str, grant_id: str) -> tuple[str, dict] | None:
    """The owner's address and row when `viewer` may look right now: the
    pointer is theirs, the owner's row names them, and they accepted. None
    otherwise — the caller answers every None the same way."""
    if not ID_RE.match(grant_id or ""):
        return None
    for item in offered(viewer):
        if item["grant"]["id"] == grant_id and item["grant"]["status"] == ACCEPTED:
            return item["owner"], item["grant"]
    return None


# ----------------------------------------------------------------- erasing

def forget_account(paths: UserPaths) -> None:
    """An account is being erased: the people it invited lose their pointers,
    it leaves every book it was invited to, and its own inbox goes.

    Leaving matters: a row left in an owner's file would go on saying this
    person can see the book, hold their address, and swallow a re-invitation
    (`invite` answers with the row it has, writing no new pointer)."""
    for row in grants(paths):
        _spend_link(row)
        _unpoint(str(row.get("viewer") or ""), str(row["id"]))
    # The account's directory is named by its slug, which is how the inbox is
    # keyed — so the address itself is not needed to find it.
    inbox = INBOX_DIR / f"{paths.root.name}.json"
    for pointer in userstore.read(_fetched(inbox), list):
        if not isinstance(pointer, dict):
            continue
        owner = account(str(pointer.get("owner") or ""), "grants")
        row = find(owner, str(pointer.get("id") or ""))
        if row is not None and slug(str(row.get("viewer") or "")) == paths.root.name:
            revoke(owner, row["id"])
    userstore.remove(inbox)
    userstore.remove(INBOX_DIR / "notified" / f"{paths.root.name}.json")
