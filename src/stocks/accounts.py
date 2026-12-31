"""Account identity and per-account data paths.

Nothing here has to do with a browser session: given an email, where does that
account's watchlist, ledger, prefs and chat memory live, and how is a brand-new
account seeded from the bucket.

It lives here rather than in `web/` because more than one runtime needs it:

* the web app (`stocks.web.oidc`, whose callback provisions the account, and
  `stocks.userprefs` / `stocks.chat.conversations`, which read and write the
  files under it),
* the internal HTTP API (`stocks.api`), which authenticates with a bearer
  token and is handed an account address,
* headless jobs — the scheduled runs, the CLI — which have a prefs.json and
  no session at all.

Nothing here talks to a user. `restore_account` raises `StorageUnavailable`
instead of painting an error, and each caller decides what that means: the
OIDC callback logs it and lets the sign-in through, the API answers 503.
"""

from __future__ import annotations

import copy
import hashlib
import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from stocks import atomic, storage, userstore
from stocks.config import CURRENCIES, DATA_DIR, PROJECT_ROOT, WATCHLIST_FILE
from stocks.secrets_env import secret

USERS_DIR = DATA_DIR / "users"
GUEST_DIR = USERS_DIR / "_guest"

# The chat's own files, named here because this module owns the account dir's
# layout: the conversation index (chat/memory.py), the memories it keeps about
# the user (chat/learnings.py), the proposals it has made them (chat/journal.py).
MEMORY_FILE = "chat_memory.db"
LEARNINGS_FILE = "chat_learnings.json"
JOURNAL_FILE = "decisions.json"

# The files that make up one account, used by the legacy-dir migration and by
# the bucket restore.
USER_FILES = (
    "watchlist.yaml", "portfolio.db", "last_import.json", "prefs.json", "chat.json",
    "bank.json", "daily_action.json", "sector_verdict.json", MEMORY_FILE,
    LEARNINGS_FILE, JOURNAL_FILE, "devices.json", "push.json", "push_log.json",
    "shares.json", "alerts_state.json", "grants.json", "import_formats.json",
)


class StorageUnavailable(RuntimeError):
    """The bucket could not be read, so this account's data is unknown.

    Deliberately fatal for the caller. Falling through to the seeding path
    would hand back an empty book whose next save overwrites the account's
    real cloud data — the outage has to fail closed.
    """


@dataclass(frozen=True)
class UserPaths:
    """Where one account's data lives."""

    root: Path
    watchlist: Path
    db: Path
    last_import: Path
    prefs: Path
    chat: Path
    bank: Path
    action: Path  # the dashboard's daily AI card (chat/daily/)

    @property
    def verdicts(self) -> Path:
        """Per-sector AI reads of the screen (chat/sector_ai.py).

        Derived rather than stored: it is always the daily card's neighbour,
        and a field would be one more thing every caller that builds a
        UserPaths has to get right and can get wrong.
        """
        return self.action.with_name("sector_verdict.json")

    @property
    def memory_index(self) -> Path:
        """The chat's conversation index (chat/memory.py), beside chat.json."""
        return self.chat.with_name(MEMORY_FILE)

    @property
    def devices(self) -> Path:
        """The browsers signed in to this account (stocks/devices.py), beside
        the daily card like `verdicts`."""
        return self.action.with_name("devices.json")

    @property
    def import_formats(self) -> Path:
        """How this account's statement formats are read (portfolio/formats.py)."""
        return self.action.with_name("import_formats.json")

    @property
    def push(self) -> Path:
        """This account's Web Push subscriptions (stocks/notify/webpush.py)."""
        return self.action.with_name("push.json")

    @property
    def push_log(self) -> Path:
        """What this account was pushed, newest last (webpush.log)."""
        return self.action.with_name("push_log.json")

    @property
    def shares(self) -> Path:
        """The links this account shared answers under (web/shares.py): the
        shares themselves live outside the account, this is its list of them."""
        return self.action.with_name("shares.json")

    @property
    def grants(self) -> Path:
        """Who this account lets read its book, and what each may see
        (portfolio/circle.py), beside the daily card like `shares`."""
        return self.action.with_name("grants.json")

    @property
    def alerts_state(self) -> Path:
        """Which alert rules already fired, and when (notify/state.py) —
        beside prefs.json, which the hourly cron finds accounts by."""
        return self.prefs.with_name("alerts_state.json")

    @property
    def learnings(self) -> Path:
        """What the chat keeps about the user (chat/learnings.py)."""
        return self.chat.with_name(LEARNINGS_FILE)

    @property
    def journal(self) -> Path:
        """What the assistant has proposed, and what became of it
        (chat/journal.py)."""
        return self.chat.with_name(JOURNAL_FILE)


def slug(email: str) -> str:
    """Filesystem-safe, collision-proof directory name for an account email.

    The readable base maps every non-alphanumeric run to "_", so distinct
    addresses can collide ("a.b@c.com" and "a@b.c.com" both give
    "a_b_c_com"). The digest suffix ties the directory to the exact address,
    so the second account to sign in can never land in the first one's data.
    """
    e = email.strip().lower()
    base = re.sub(r"[^a-z0-9]+", "_", e).strip("_")
    return f"{base}_{hashlib.sha256(e.encode()).hexdigest()[:8]}"


def legacy_slug(email: str) -> str:
    """slug() as it was before the digest suffix — kept only so existing
    account dirs (local or in the bucket) can be migrated on next login."""
    return re.sub(r"[^a-z0-9]+", "_", email.lower()).strip("_")


def configured_owner() -> str | None:
    """The account that maps to the repo-root files, if one is configured.

    `[app] owner_email`, read through `secrets_env` so the web app and the
    cron jobs resolve the same owner.
    """
    return secret("APP_OWNER_EMAIL", "app", "owner_email").strip().lower() or None


def paths_for(
    email: str, owner_email: str | None = None, users_dir: Path | None = None
) -> UserPaths:
    """Resolve an account's data paths.

    The owner account maps to the repo-root watchlist and data/portfolio.db
    so the single-user CLI and the owner's web session share one book; every
    other account lives under data/users/<slug>/.

    `USERS_DIR` is read at call time, not bound as the default: a test that
    moves it must move every caller with it, or a sign-in test writes its
    sessions into the checkout's real data/users/.
    """
    if owner_email and email.strip().lower() == owner_email.strip().lower():
        return owner_paths()
    return paths_in((users_dir or USERS_DIR) / slug(email))


def owner_paths() -> UserPaths:
    """The owner account's paths: the repo-root book, data/ for the rest."""
    return UserPaths(
        root=PROJECT_ROOT,
        watchlist=WATCHLIST_FILE,
        db=DATA_DIR / "portfolio.db",
        last_import=DATA_DIR / "last_import.json",
        prefs=DATA_DIR / "prefs.json",
        chat=DATA_DIR / "chat.json",
        bank=DATA_DIR / "bank.json",
        action=DATA_DIR / "daily_action.json",
    )


def paths_in(d: Path) -> UserPaths:
    """A non-owner account's paths, from its folder (data/users/<slug>/) —
    for the jobs that find accounts by listing folders, with no address."""
    return UserPaths(
        root=d,
        watchlist=d / "watchlist.yaml",
        db=d / "portfolio.db",
        last_import=d / "last_import.json",
        prefs=d / "prefs.json",
        chat=d / "chat.json",
        bank=d / "bank.json",
        action=d / "daily_action.json",
    )


def guest_paths() -> UserPaths:
    """The anonymous visitors' shared data dir.

    Read-only through the UI: every write path (favorites, tags, watchlist
    editor, imports, prefs) sits behind require_login()/is_logged_in(), so
    guests only ever read the starter watchlist and the demo ledger
    seed_guest_demo() puts here — one book, identical for every visitor,
    which is what makes sharing one dir safe.
    """
    return UserPaths(
        root=GUEST_DIR,
        watchlist=GUEST_DIR / "watchlist.yaml",
        db=GUEST_DIR / "portfolio.db",
        last_import=GUEST_DIR / "last_import.json",
        prefs=GUEST_DIR / "prefs.json",
        chat=GUEST_DIR / "chat.json",
        bank=GUEST_DIR / "bank.json",
        action=GUEST_DIR / "daily_action.json",
    )


def migrate_legacy(paths: UserPaths, legacy_root: Path) -> None:
    """Move an account dir named with the pre-digest slug to its new name.

    Runs once per account: a no-op as soon as paths.root exists. Covers both
    a dir still on local disk and one that only survives in the bucket (an
    ephemeral host after a redeploy) — bucket objects are re-keyed to the new
    dir so the next boot restores from there directly.
    """
    if paths.root.exists() or legacy_root == paths.root:
        return
    if not legacy_root.exists() and storage.enabled():
        # restore() only writes (and creates the dir) when the key exists,
        # so after this loop legacy_root exists iff the bucket had the account.
        for name in USER_FILES:
            storage.restore(legacy_root / name)
    if not legacy_root.exists():
        return
    legacy_root.rename(paths.root)
    # A failed push must abort (restore_account fails closed) before the old
    # key is deleted, or the bucket could end up holding neither copy.
    for name in USER_FILES:
        storage.persist(paths.root / name)  # push under the new key
        storage.persist(legacy_root / name)  # gone locally -> delete old key


def restore_account(
    paths: UserPaths,
    legacy_root: Path | None = None,
    persist: Callable[[Path], None] = storage.persist,
    seed: bool = True,
) -> bool:
    """Create the account's folder and seed a starter watchlist if it is new.

    Returns True when this call seeded a brand-new account — the one moment a
    signup can be dated exactly, which `stamp_login` records.

    With [storage] configured, the account's files are pulled from the bucket
    first (once per process), so an ephemeral redeploy starts from the
    persisted copies instead of re-seeding. `legacy_root` is the account's
    pre-digest-slug dir; when it still exists (locally or in the bucket) it is
    renamed and re-keyed before anything is restored or seeded.

    Raises `StorageUnavailable` when the bucket round trip fails — see the
    exception's own note for why that must not be swallowed here. Pushing the
    freshly seeded watchlist is the one write that may fail harmlessly (the
    local copy is already good), so it goes through `persist`, which a caller
    can swap for one that logs instead of raising.

    `seed=False` restores and stops there. Reading an account is not the same
    act as creating one, and the API reads: without this, a bearer token could
    call an address into existence by asking about it.
    """
    try:
        if legacy_root is not None:
            migrate_legacy(paths, legacy_root)
        paths.root.mkdir(parents=True, exist_ok=True)
        storage.restore_once(
            paths.root,
            (
                paths.watchlist,
                paths.db,
                paths.last_import,
                paths.prefs,
                paths.chat,
                paths.bank,
                paths.action,
                # Beside chat.json, not under `root`: the two differ for the
                # owner (repo root vs data/), and restoring the index from the
                # root's key pulled a file nothing ever wrote or read.
                paths.memory_index,
                paths.learnings,
                # Derived like the two above, and as easy to leave out: the
                # devices and push lists were, so after a reboot the server
                # pushed to nobody and the next subscribe wrote a list of one
                # over the bucket's.
                paths.journal,
                paths.verdicts,
                paths.devices,
                paths.push,
                paths.push_log,
                paths.alerts_state,
                paths.grants,
                paths.import_formats,
            ),
        )
    except Exception as exc:
        raise StorageUnavailable(str(exc)) from exc
    if not seed or paths.watchlist.exists():
        return False
    atomic.write_text(paths.watchlist, STARTER_WATCHLIST)
    persist(paths.watchlist)
    return True


def provision(
    email: str,
    owner: str | None = None,
    persist: Callable[[Path], None] = storage.persist,
) -> tuple[UserPaths, bool]:
    """Create (or restore) the account a *verified* sign-in names.

    Returns `(paths, seeded)` — `seeded` is `restore_account`'s verdict, which
    `stamp_login` turns into an exact signup date.

    The one door through which an account comes into existence, shared by the
    OIDC callback and the API's signed-in path. Only ever call it with an
    address a verified identity carries: a bearer token or a `?account=` guess
    must never reach it, which is why the API's read path calls
    `restore_account(seed=False)` instead.

    `USERS_DIR` is read at call time rather than bound as `paths_for`'s default,
    so a test that points it at a temporary directory really does keep every
    provisioned account out of the checkout's `data/users/`.
    """
    paths = paths_for(email, owner, users_dir=USERS_DIR)
    # The owner's book is the repo-root files — no slug, so nothing to migrate.
    legacy = None if paths.root == PROJECT_ROOT else USERS_DIR / legacy_slug(email)
    seeded = restore_account(paths, legacy, persist=persist, seed=True)
    return paths, seeded


def stamp_login(
    paths: UserPaths,
    *,
    seeded: bool = False,
    email: str = "",
    source: str = "",
    share: str = "",
    persist: Callable[[Path], None] | None = None,
) -> str:
    """Stamp this account's first/last login; return "signup" or "login".

    Cloud Logging keeps 30 days, so "how many accounts exist" is not a question
    the logs can answer — the account's own prefs.json carries the two dates
    that can, and `stocks users` reads them straight out of the bucket.

    `seeded` is `restore_account`'s verdict: True only when this run created the
    account's dir, so only then is the stamp an exact signup date. An account
    that predates this bookkeeping gets first_seen backfilled to now with
    first_seen_estimated=True and counts as a plain login — the roster never
    claims a precision it doesn't have.

    prefs.json is mirrored to the bucket on every save, so this writes at most
    once per account per day: a PUT on each sign-in would cost more than the
    metric is worth, and last_seen is only ever read at day granularity.

    `source` is the campaign token the sign-in arrived with (`web.attribution`),
    written once, on the signup itself, and never rewritten: the question it
    answers is "where did this account come from", and a later visit through a
    different link does not change that. Logs are kept 30 days and an account
    is kept for as long as it exists, so this is the only durable half.
    `share` is the same for the shared answer the signup started from
    (`first_share`).

    Headless on purpose: the OIDC callback and the API both stamp through here,
    so the two cannot disagree about what a signup is.
    """
    from datetime import UTC, datetime

    prefs = load_prefs(paths.prefs)
    now = datetime.now(UTC)
    today = now.date().isoformat()
    kind = "login"
    changed = False
    # The address, written into the account's own file so headless jobs can
    # identify it — a headless job has a prefs.json and no session. The
    # free-chain allowlist (engine.free_eligible) is the caller that needs it.
    if email and prefs.get("email") != email:
        prefs["email"] = email
        changed = True
    if not prefs.get("first_seen"):
        prefs["first_seen"] = now.isoformat(timespec="seconds")
        prefs["first_seen_estimated"] = not seeded
        kind = "signup" if seeded else "login"
        if seeded:
            # A new account opens on "bring your portfolio" and nothing else
            # until it has a book (`web.onboarding.start`).
            prefs["start"] = "gate"
        if source and not prefs.get("first_source"):
            prefs["first_source"] = source
        if share and not prefs.get("first_share"):
            prefs["first_share"] = share
        changed = True
    if prefs.get("last_seen") != today:
        prefs["last_seen"] = today
        changed = True
    if changed:
        save_prefs(paths.prefs, prefs, persist)
    return kind


def stamp_visit(
    paths: UserPaths, persist: Callable[[Path], None] | None = None
) -> bool:
    """Date a visit: `last_seen` is today. True when that was news.

    The session outlives the sign-in by weeks, so a reader who opens the app
    every morning signs in once a month; dating only the sign-in made them
    look gone after three days, and their daily summary stopped. The shell
    says each opening (`POST /visit`); the file is written once a day."""
    from datetime import UTC, datetime

    today = datetime.now(UTC).date().isoformat()
    if str(stored_prefs(paths.prefs).get("last_seen") or "") >= today:
        return False
    update_prefs(paths.prefs, {"last_seen": today}, persist)
    return True


# ------------------------------------------------------------------- invites
# An invite is a link with a source token of its own, `?src=inv-<code>`: the
# landing, the sign-in round trip and the signup already carry a source
# (`web.attribution`), so the account it brings records the code as its
# `first_source` with nothing new on the way. The code is random and kept in
# the inviter's prefs — never the slug or the address, which would put who
# sent it into every forward of the link and every log line it lands in.

INVITE_PREFIX = "inv-"
_INVITE_CHARS = "abcdefghijkmnpqrstuvwxyz23456789"
_INVITE_LEN = 10
INVITE_RE = re.compile(rf"[{_INVITE_CHARS}]{{{_INVITE_LEN}}}")


def invite_code(paths: UserPaths, persist: Callable[[Path], None] | None = None) -> str:
    """This account's invite code, made and saved the first time it is asked.

    One per account and kept: a link already sent keeps counting for its
    sender. Checked and written under the prefs lock, so two tabs asking at
    once get the same code."""
    with _prefs_lock(paths.prefs):
        held = str(stored_prefs(paths.prefs).get("invite_code") or "")
        if INVITE_RE.fullmatch(held):
            return held
        code = "".join(secrets.choice(_INVITE_CHARS) for _ in range(_INVITE_LEN))
        update_prefs(paths.prefs, {"invite_code": code}, persist)
        return code


# A starter watchlist wide enough that every list-shaped page has something to
# show on a brand-new account: the sector screen's P/E table, the earnings calendar,
# the 52-week extremes scan, the sentiment pass, the daily AI card. Two US
# mega-caps gave all of them one row and nothing to compare. The tags seed the
# dashboard's group expanders and the earnings filter pills; the untagged rows
# keep the plain "Watchlist" group populated too.
# ------------------------------------------------------------------ preferences
# Every per-account setting lives in one prefs.json, read and written by path:
# the API, the cron and the CLI have no session to resolve one from. `web.auth`
# memoizes the read; the defaults and the file format live here so every
# caller agrees on them.

DEFAULT_PREFS: dict = {  # language None = auto (browser)
    "currency": "EUR",
    "language": None,
    "recent_searches": [],  # tickers clicked from the top-bar search, newest first
    # Registration accounting, stamped by stamp_login(). first_seen is the
    # signup moment (ISO, UTC); last_seen is a date, rewritten once a day.
    "first_seen": None,
    "last_seen": None,
    # Where the account came from, if its signup link said so (web.attribution).
    "first_source": None,
    # What the first-run wizard was told: "how did you hear of us".
    "heard_from": None,
    # What they asked to be called, and their birth date (YYYY-MM-DD).
    "display_name": None,
    "birth_date": None,
    # The shared answer (`/?share=<id>`) the signup started from, if any.
    "first_share": None,
    # The account's invite link's code (`invite_code()`), made on first ask.
    "invite_code": None,
    "first_seen_estimated": False,
    # The signed-in address, for the jobs that have a prefs.json and no
    # session (and for the free-chain allowlist). None until the next login.
    "email": None,
    # The Friday review by email (notify/weekly_email.py): on for every account
    # that imported a book, off by its one-click unsubscribe or the Profile
    # toggle. Needs no device, unlike the push toggles.
    "notify_weekly_email": True,
    # The assistant's answers read by an automated reviewer (chat/review.py),
    # scores only; off by the Profile toggle. The privacy policy says so.
    "review_answers": True,
    # Push notifications: the toggles only take effect once a device has
    # subscribed (push.json). The cron (notify/fanout.py) reads them headless
    # straight from prefs.json.
    "notify_alerts": True,
    # Tax residence drives which jurisdiction's rules the Realized & tax tab
    # applies and which currency the ledger is replayed in (see
    # stocks.portfolio.tax). None = auto, resolved from the browser region.
    # The rest are bracket inputs only some jurisdictions read.
    "tax_residence": None,
    "tax_filing_status": "single",
    "tax_other_income": 0.0,
    "tax_niit": False,
    "tax_subnational_rate": 0.0,
    # Whether the assistant drawer was open when the tab was last rendered, so
    # a reload puts the reader back in the conversation instead of behind the
    # launcher icon. Written by the chat drawer through `PATCH /prefs`.
    "chat_panel_open": False,
    # The Home cards in the reader's order, as [{"id", "hidden"}]. None = the
    # default layout; the client's registry resolves ids it no longer knows.
    "home_layout": None,
    # The assistant's memory (chat/learnings.py): whether it keeps what the
    # user tells it to remember and reads it into every conversation, and
    # whether it may search the account's earlier conversations (chat/memory.py).
    "chat_memory": True,
    "chat_recall": True,
    # The scheduled run (notify/schedule.py): the AI briefing, the one summary
    # a day, switched by its own `notify_` key; `schedules` holds its time,
    # days and morning-or-close mode, None = the defaults, and
    # `timezone` the zone they are read in (the browser's, sent by the shell).
    # `schedule_last` is the server's: the local day each run last went out.
    "notify_briefing": True,
    "schedules": None,
    "timezone": None,
    "schedule_last": {},
}


def stored_prefs(prefs: Path) -> dict:
    """The stored half of a prefs file — no defaults merged in.

    Anything unreadable reads as {}. A corrupt settings file must not stop an
    account being served: it means "nothing was expressed", which is where a
    brand-new account starts anyway.
    """
    return userstore.read(prefs)


def reporting_currency(paths: UserPaths) -> str:
    """The currency this account reckons its money in: its preference, else EUR.

    A guest never has one. One file serves every anonymous visitor, so nothing
    in it is this reader's preference; EUR is what a brand-new account gets.
    """
    if paths.root == GUEST_DIR:
        return "EUR"
    code = str(stored_prefs(paths.prefs).get("currency") or "EUR").upper()
    return code if code in CURRENCIES else "EUR"


class LoadedPrefs(dict):
    """A prefs dict that remembers what it was when it was read.

    Callers load prefs, mutate the dict and hand it back to `save_prefs` —
    sometimes much later: a chat turn saves the dict it read before calling a
    model, the walkthrough after its narration. Written back whole, that dict
    undoes whatever landed in the file meanwhile, and the value it most often
    undid was a provider key saved from the settings screen in another request.
    So the read is kept beside the dict, and `save_prefs` writes only what this
    holder changed, onto the file as it is now.

    A plain dict (a copy, a literal) still saves whole, as it always did.
    """

    __slots__ = ("base",)

    def __init__(self, values: dict) -> None:
        super().__init__(values)
        self.base = copy.deepcopy(values)


def load_prefs(prefs: Path) -> dict:
    """This account's preferences with the defaults filled in.

    A fresh dict every call: callers mutate what they get back and hand it to
    `save_prefs`, so sharing one would let one caller's half-made edit surface
    in another's. It is a `LoadedPrefs`, so that save writes only the edit.
    """
    return LoadedPrefs({**DEFAULT_PREFS, **stored_prefs(prefs)})


class GuestIsReadOnly(RuntimeError):
    """A write was aimed at the shared guest directory."""


def writable(path: Path) -> Path:
    """`path`, unless it sits inside the shared guest dir.

    One directory serves every anonymous visitor on the deployment, so a write
    there is a write into everybody's session at once — and prefs.json is where
    exactly that has already happened once (a recent-search push wrote a
    guest's searches into the file the next guest reads).

    The guard lives here rather than in every caller because the callers *are*
    the problem: a helper that saves a setting is easy to reach from a code path
    that never asked who is asking, and "every write path sits behind a login
    check" is a rule people have to remember. This one they cannot forget.

    Provisioning is exempt by construction rather than by a flag — it writes the
    watchlist through `restore_account` and the ledger through `demo.seed`,
    neither of which comes through here.
    """
    resolved = path.resolve()
    if GUEST_DIR.resolve() in (resolved, *resolved.parents):
        raise GuestIsReadOnly(f"the guest directory is read-only: {path}")
    return path


# Keys that count rather than hold a setting. A `LoadedPrefs` saves them as the
# difference from what it read, so two turns that each spent one unit leave
# the file two higher — saved as plain values, both would write N+1 and the
# daily allowance would lose a unit per overlap.
COUNTER_PREFIXES = ("free_msgs::",)


def prefs_lock(prefs: Path) -> threading.RLock:
    """The lock `save_prefs` takes; hold it to check-and-spend in one step.

    `userstore.lock`, so anything editing prefs.json through `userstore` queues
    behind the same one — and the bucket receives the writes in the order the
    disk took them."""
    return userstore.lock(prefs)


_prefs_lock = prefs_lock


def _counter(key: str, value: object) -> bool:
    return (key.startswith(COUNTER_PREFIXES) and isinstance(value, int)
            and not isinstance(value, bool))


def save_prefs(
    prefs: Path, values: dict, persist: Callable[[Path], None] | None = None
) -> None:
    """Write the prefs file, then mirror it to the bucket.

    A `LoadedPrefs` writes only the keys it changed since it was read (set,
    changed or removed), merged onto the file as it is now; nothing changed,
    nothing written. A counter key (`COUNTER_PREFIXES`) merges as the change
    this holder made, and the holder reads back the merged count. Anything
    else replaces the file whole.
    """
    with _prefs_lock(prefs):
        if isinstance(values, LoadedPrefs):
            base = values.base
            changed = {k: v for k, v in values.items()
                       if k not in base or base[k] != v}
            removed = [k for k in base if k not in values]
            if not changed and not removed:
                return
            stored = stored_prefs(prefs)
            for k, v in changed.items():
                if _counter(k, v):
                    held = stored.get(k, 0)
                    held = held if _counter(k, held) else 0
                    was = base.get(k, 0)
                    was = was if _counter(k, was) else 0
                    stored[k] = values[k] = max(0, held + v - was)
                else:
                    stored[k] = v
            for k in removed:
                stored.pop(k, None)
            userstore.write(prefs, stored, mirror=persist or storage.persist)
            values.base = copy.deepcopy(dict(values))
        else:
            userstore.write(prefs, values, mirror=persist or storage.persist)


def update_prefs(
    prefs: Path, changes: dict, persist: Callable[[Path], None] | None = None
) -> dict:
    """Merge `changes` into the stored file and write it back. Returns the whole.

    Read-modify-write over the file rather than a write of the changed keys
    alone, because the file is the unit the app stores: rewriting one key would
    drop whatever a concurrent request had just saved beside it. The read
    happens here, immediately before the write, to keep that window as short as
    this design allows — two writers racing is still last-write-wins, which is
    what a settings screen has always been.
    """
    with _prefs_lock(prefs):
        stored = stored_prefs(prefs)
        stored.update(changes)
        save_prefs(prefs, stored, persist)
    return {**DEFAULT_PREFS, **stored}


# ------------------------------------------------------------ recent searches
# The last few tickers this account opened from the search box. Stored in
# prefs.json like every other per-account setting.

RECENT_SEARCHES_MAX = 5


def load_recent_searches(prefs: Path) -> list[str]:
    """The account's recent tickers, newest first; [] for anything unreadable.

    A corrupt or missing prefs file reads as "no history", which is the same
    thing the search box shows a brand-new account.
    """
    stored = stored_prefs(prefs).get("recent_searches", [])
    if not isinstance(stored, list):
        return []
    return [str(t) for t in stored][:RECENT_SEARCHES_MAX]


def load_recent_names(prefs: Path) -> dict[str, str]:
    """Company names remembered alongside the recent list; {} when none.

    Kept in a key of its own, not folded into `recent_searches`, because that
    list is bare strings in every prefs.json already written.
    """
    stored = stored_prefs(prefs).get("recent_names", {})
    if not isinstance(stored, dict):
        return {}
    return {str(k): str(v) for k, v in stored.items() if v}


def push_recent_search(
    prefs: Path,
    ticker: str,
    persist: Callable[[Path], None] | None = None,
    name: str = "",
) -> list[str]:
    """Move `ticker` to the front of the recent list, deduped and capped.

    Read-modify-write over the whole prefs file, because that is the unit the
    app stores: rewriting only this key would drop every setting a concurrent
    request had just saved. Returns the new list.

    `name` is what the search row that was picked called the ticker. Remembered
    because the row knew it — a Korean or Frankfurt listing the SEC map has
    never heard of included — and nothing cheap can rebuild it later.
    """
    t = ticker.strip().upper()
    if not t:
        return load_recent_searches(prefs)
    # Under the prefs lock and through save_prefs, like every other prefs
    # write: on its own it raced a settings save and could put back the value
    # that save had just replaced.
    with prefs_lock(prefs):
        stored = stored_prefs(prefs)
        rest = [x for x in load_recent_searches(prefs) if x != t]
        recent = [t, *rest][:RECENT_SEARCHES_MAX]
        stored["recent_searches"] = recent
        names = {k: v for k, v in load_recent_names(prefs).items() if k in recent}
        if name.strip():
            names[t] = name.strip()
        stored["recent_names"] = names
        save_prefs(prefs, stored, persist)
    return recent


STARTER_WATCHLIST = """\
# Personal watchlist — managed from the Profile page.
#
# These are examples to explore with, not holdings: replace them with the
# tickers you actually follow. Nothing here counts as a position.
#
# Per-entry fields:
#   favorite: true   -> pinned to top of the dashboard + quick-access buttons
#   tags: [Tech]     -> groups the dashboard expanders and the earnings filters
#   shares: 12       -> makes it a real position (portfolio weights by value)
#   cost: 145.30     -> average buy price/share, for unrealised P/L
watchlist:
  - ticker: AAPL
    name: Apple
    favorite: true
    tags: [Tech]
  - ticker: MSFT
    name: Microsoft
    tags: [Tech]
  - ticker: NVDA
    name: Nvidia
    favorite: true
    tags: [Tech]
  - ticker: ASML
    name: ASML Holding
    tags: [Europe]
  - ticker: NVO
    name: Novo Nordisk
    tags: [Europe]
  - ticker: ITX.MC
    name: Inditex
    tags: [Europe]
  - ticker: TSM
    name: Taiwan Semiconductor
  - ticker: JPM
    name: JPMorgan Chase
  - ticker: XOM
    name: Exxon Mobil
  - ticker: BTC-EUR
    name: Bitcoin
"""
