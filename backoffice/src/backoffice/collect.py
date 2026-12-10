"""One snapshot of who uses MyBrainStock and how, for the owner's eyes only.

Two sources, read and never written:

* **Accounts** — every account folder, from the bucket when its keys are
  configured (`[storage]` / `STOCKS_STORAGE_*`), else this checkout's
  `data/users/`. Each account's few small files are copied into
  `data/backoffice/cache/<label>/` and read from there, so nothing here can
  touch the app's own copies: `storage.restore` would overwrite them, and the
  ledger opens its database read-write.
* **Logs** — 30 days of the service's own lines that name an account (the
  request middleware stamps `user` on every one), fetched with `gcloud` and
  kept in `data/backoffice/logs.jsonl`; a refresh only asks for what is newer.

`snapshot()` folds both into one dict the web page renders as is.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import re
import shutil
import sqlite3
import subprocess
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import stocks
from stocks import atomic, storage
from stocks.accounts import UserPaths, configured_owner, owner_paths, paths_in, slug
from stocks.config import DATA_DIR
from stocks.logs_query import PROJECT, SERVICE, LogsError

OUT_DIR = DATA_DIR / "backoffice"
CACHE_DIR = OUT_DIR / "cache"
SNAPSHOT_FILE = OUT_DIR / "snapshot.json"
LOG_FILE = OUT_DIR / "logs.jsonl"

DAYS = 30
# A snapshot older than this is rebuilt on its own the next time it is read.
STALE_S = 3600
OWNER = "owner"
# A month of these lines is ~12k (2026-12); far above that, the oldest days
# would silently fall off, so hitting it is reported rather than trusted.
LOG_LIMIT = 200_000
# Two lines from one account on one page closer than this are one visit
# (logs_query.VIEW_WINDOW_S: a page fans out into several API calls).
VISIT_GAP_S = 300
TIMELINE = 150
RATINGS = 40

# Addresses no person reads: the tests', the demo videos', the evals'. Their
# accounts are listed apart and left out of every total.
TEST_DOMAINS = frozenset({"example.com", "example.org", "example.net"})
TEST_TLDS = frozenset({"test", "example", "invalid", "localhost", "local", "eval"})
# Guessing an address back from its folder name tries every separator at
# every "_": cheap for real addresses (a handful of parts), not for a long one.
_SEPS = (".", "_", "-", "+")
MAX_GUESSES = 50_000

# The middleware's stand-ins for "no account" (logs_query._NOBODY), excluded
# in the query itself so the month fits in one read.
_NOBODY = ("", "-", "?", "anon", "guest", "session", "token")
_FIELDS = (
    "event",
    "user",
    "page",
    "tokens",
    "usd",
    "broker",
    "platform",
    "first",
    "device",
    "kind",
    "vote",
    # Where a signup came from (web.attribution), a token, never a person.
    "src",
)
# What the timeline shows.
TIMELINE_EVENTS = frozenset(
    {
        "auth.signup",
        "auth.login",
        "session.start",
        "app.launch",
        "chat.answered",
        "import.committed",
        "feedback",
        "chat.rated",
        "share.created",
        "push.opened",
        "mcp.tool",
    }
)
# Only these make a day active: the nightly jobs, the morning brief and the
# Friday e-mail stamp the account on their own lines (quotes, email.sent…)
# while nobody is there. A line the request middleware gave a device is a
# person too.
PERSON_EVENTS = TIMELINE_EVENTS | {
    "http.request",
    "client.vital",
    "import.upload",
    "import.preview",
}


# ------------------------------------------------------------------ read-only


class ReadOnly(RuntimeError):
    """Something in this process tried to write to, or restore from, the bucket."""


_WRITERS = (
    "persist",
    "write_key",
    "delete_key",
    "copy_key",
    "restore",
    "restore_stem",
    "restore_once",
)


def guard() -> None:
    """Make every bucket write — and every restore over a local file — raise.

    The bucket is production. This process holds its keys only to read, and a
    helper from the app that persists as a side effect must fail loudly here,
    not save over an account. Idempotent; installed for the process's life.
    """
    for name in _WRITERS:
        current = getattr(storage, name)
        if getattr(current, "_refuses", False):
            continue

        def refuse(*_a: Any, _name: str = name, **_k: Any) -> None:
            raise ReadOnly(f"backoffice is read-only: storage.{_name} refused")

        refuse._refuses = True  # type: ignore[attr-defined]
        setattr(storage, name, refuse)


# ------------------------------------------------------------------- accounts


def source() -> str:
    """Where accounts are read from: "bucket" (production) or "local"."""
    return "bucket" if storage.enabled() else "local"


def _labels() -> list[str]:
    """Account folder names, bucket first (as `notify.fanout._slugs`)."""
    users = DATA_DIR / "users"
    if storage.enabled():
        found = {
            key.split("/")[2]
            for key in storage.list_keys("data/users/")
            if key.endswith("/prefs.json") and len(key.split("/")) == 4
        }
    else:
        found = {p.parent.name for p in users.glob("*/prefs.json")}
    return sorted(found - {"_guest"})


def _files(paths: UserPaths) -> dict[str, Path]:
    return {
        "prefs.json": paths.prefs,
        "push.json": paths.push,
        "devices.json": paths.devices,
        "last_import.json": paths.last_import,
        "portfolio.db": paths.db,
    }


def _fetch(label: str, paths: UserPaths) -> Path:
    """Copy one account's files into its cache folder; return the folder.

    From the bucket with `storage.read` (which never touches the local file),
    else from the checkout. A file the source lacks is removed from the cache,
    so a deleted ledger does not live on here.
    """
    folder = CACHE_DIR / label
    folder.mkdir(parents=True, exist_ok=True)
    for name, src in _files(paths).items():
        dst = folder / name
        if storage.enabled():
            body = storage.read(src)
        else:
            body = src.read_bytes() if src.is_file() else None
        if body is None:
            dst.unlink(missing_ok=True)
        else:
            atomic.write_bytes(dst, body)
    return folder


def _json(path: Path, key: str | None = None) -> dict:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    if key is None:
        return value
    inner = value.get(key)
    return inner if isinstance(inner, dict) else {}


def _book(db: Path) -> dict:
    """Transactions and open positions in a cached ledger, or zeros.

    The app's own replay (`positions.build`) decides what is held — splits,
    mergers and broker transfers included — with amounts left unconverted:
    only the count of open tickers is wanted, and converting would fetch FX.
    Runs on the cache copy, which the ledger may migrate in place.
    """
    empty = {"transactions": 0, "positions": 0, "tickers": []}
    if not db.is_file():
        return empty
    from stocks.portfolio import ledger, positions

    try:
        txs = ledger.all_transactions(db)
        held, _ = positions.build(txs, to_base=lambda amount, _ccy, _day: amount)
    except ReadOnly:
        raise
    except Exception:  # noqa: BLE001 — one odd ledger must not blank the page
        return {**empty, "transactions": _count(db), "error": True}
    tickers = sorted(p.ticker for p in held)
    return {"transactions": len(txs), "positions": len(tickers), "tickers": tickers}


def _count(db: Path) -> int:
    try:
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0])
    except sqlite3.Error:
        return 0


def _account(label: str, folder: Path) -> dict:
    prefs = _json(folder / "prefs.json")
    push = _json(folder / "push.json", "subscriptions")
    devices = _json(folder / "devices.json", "sessions")
    now = datetime.now(UTC).timestamp()
    # One row per device: a phone signed in five times is one phone with five
    # live sessions, not five devices.
    by_device: dict[str, dict] = {}
    for v in devices.values():
        if not isinstance(v, dict) or float(v.get("expires") or 0) <= now:
            continue
        name = str(v.get("device") or "")
        row = by_device.setdefault(
            name, {"device": name, "sessions": 0, "created": float("inf"), "seen": 0.0}
        )
        row["sessions"] += 1
        row["created"] = min(row["created"], float(v.get("created") or 0))
        row["seen"] = max(row["seen"], float(v.get("seen") or 0))
    live = sorted(by_device.values(), key=lambda r: -r["seen"])
    record = _json(folder / "last_import.json")
    return {
        "id": label,
        "email": str(prefs.get("email") or ""),
        "first_seen": str(prefs.get("first_seen") or ""),
        "estimated": bool(prefs.get("first_seen_estimated")),
        "source": str(prefs.get("first_source") or ""),
        "last_login": str(prefs.get("last_seen") or ""),
        "devices": live,
        "push": len(push),
        "import": {
            "at": str(record.get("imported_at") or ""),
            "broker": str(record.get("platform") or ""),
            "rows": len(record.get("tx_ids") or []),
        }
        if record
        else None,
        "book": _book(folder / "portfolio.db"),
    }


def accounts() -> tuple[list[dict], str | None]:
    """Every account's own files, read; and the owner's log id (its slug)."""
    rows = [
        _account(label, _fetch(label, paths_in(DATA_DIR / "users" / label)))
        for label in _labels()
    ]
    owner = configured_owner()
    owner_paths_ = owner_paths()
    has_owner = (
        storage.read(owner_paths_.prefs) is not None
        if storage.enabled()
        else owner_paths_.prefs.is_file()
    )
    if has_owner:
        row = _account(OWNER, _fetch(OWNER, owner_paths_))
        if owner and not row["email"]:
            row["email"] = owner
        rows.append(row)
    return rows, (slug(owner) if owner else None)


# ----------------------------------------------------------------------- logs


def log_filter(since: str | None = None) -> str:
    nobody = " OR ".join(f'"{n}"' for n in _NOBODY)
    parts = [
        'resource.type="cloud_run_revision"',
        f'resource.labels.service_name="{SERVICE}"',
        f'logName!="projects/{PROJECT}/logs/run.googleapis.com%2Frequests"',
        "jsonPayload.user:*",
        f"NOT jsonPayload.user=({nobody})",
    ]
    if since:
        parts.append(f'timestamp>"{since}"')
    return " AND ".join(parts)


Runner = Callable[[list[str]], str]


def _gcloud(cmd: list[str]) -> str:
    if shutil.which("gcloud") is None:
        raise LogsError("gcloud is not installed; the logs cannot be read")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise LogsError((proc.stderr or proc.stdout).strip()[:1000])
    return proc.stdout


def fetch_logs(since: str | None, days: int = DAYS, run: Runner = _gcloud) -> list[dict]:
    """Lines newer than `since` (or the whole window), flattened, oldest first."""
    fields = ",".join(f"jsonPayload.{f}" for f in _FIELDS)
    cmd = [
        "gcloud",
        "logging",
        "read",
        log_filter(since),
        "--project",
        PROJECT,
        "--freshness",
        f"{days}d",
        "--limit",
        str(LOG_LIMIT),
        "--order",
        "desc",
        "--format",
        f"json(timestamp,{fields})",
    ]
    raw = json.loads(run(cmd) or "[]")
    out = []
    for e in raw:
        body = e.get("jsonPayload") or {}
        line = {"ts": str(e.get("timestamp") or "")}
        line.update({k: body[k] for k in _FIELDS if k in body})
        if line["ts"] and line.get("user"):
            out.append(line)
    out.sort(key=lambda r: r["ts"])
    return out


def _read_log_file() -> list[dict]:
    if not LOG_FILE.is_file():
        return []
    out = []
    for line in LOG_FILE.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def logs(days: int = DAYS, run: Runner = _gcloud) -> tuple[list[dict], dict]:
    """The window's lines, topped up from Cloud Logging; and how that went.

    status: "ok", "truncated" (the read hit LOG_LIMIT: days before `oldest`
    are missing) or "error" (nothing new could be read; `error` says why and
    the lines are whatever was cached).
    """
    cached = _read_log_file()
    cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    since = cached[-1]["ts"] if cached else None
    status: dict = {"status": "ok", "error": "", "oldest": "", "fetched": 0}
    try:
        fresh = fetch_logs(since, days, run)
        status["fetched"] = len(fresh)
        if len(fresh) >= LOG_LIMIT:
            status["status"] = "truncated"
            cached = []  # a gap between the cache and the new lines is worse
    except (LogsError, ValueError) as exc:
        fresh = []
        status.update(status="error", error=str(exc)[:500])
    seen = {(r["ts"], r.get("user"), r.get("event")) for r in cached}
    lines = cached + [
        r for r in fresh if (r["ts"], r.get("user"), r.get("event")) not in seen
    ]
    lines = [r for r in lines if r["ts"] >= cutoff]
    lines.sort(key=lambda r: r["ts"])
    if status["status"] != "error" or lines:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        atomic.write_text(LOG_FILE, "".join(json.dumps(r) + "\n" for r in lines))
    status["oldest"] = lines[0]["ts"] if lines else ""
    status["lines"] = len(lines)
    return lines, status


# ------------------------------------------------------------------- feedback


def feedback() -> list[dict]:
    """Every submission, each chat answer's thumbs reduced to its last vote."""
    from stocks.web import feedback as store  # web layer: only needed here

    return store.latest_ratings(store.stored())


# ------------------------------------------------------------------- snapshot


def _epoch(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat() if epoch else ""


def _blank(uid: str) -> dict:
    return {
        "id": uid,
        "email": "",
        "first_seen": "",
        "estimated": False,
        "source": "",
        "last_login": "",
        "devices": [],
        "push": 0,
        "import": None,
        "book": {"transactions": 0, "positions": 0, "tickers": []},
    }


# Paths that open the same page (frontend/app/src/shell/pages.ts `aliases`).
_ALIASES = {"/": "/home", "/import_transactions": "/import"}


def section(page: object) -> str:
    """ "/ticker?ticker=X", "ticker" and "/ticker" are one section: "/ticker";
    "/" is Inicio, so it is "/home"."""
    raw = str(page or "").split("?", 1)[0].split("#", 1)[0].strip()
    if not raw:
        return ""
    path = "/" + raw.strip("/")
    return _ALIASES.get(path, path)


def section_names() -> dict[str, str]:
    """Each section's name as the app's own menu prints it in Spanish."""
    nav = Path(stocks.__file__).parent / "web" / "locales" / "es" / "common.json"
    try:
        labels = json.loads(nav.read_text())
    except (OSError, ValueError):
        return {}
    return {
        "/" + k.removeprefix("nav."): v
        for k, v in labels.items()
        if k.startswith("nav.") and isinstance(v, str)
    }


def email_from_slug(uid: str) -> str:
    """The address an account folder was named after, or "".

    `accounts.slug` keeps the address's letters and digits, joins the rest
    with "_" and appends 8 hex of its SHA-256. Trying ".", "_", "-", "+" and
    one "@" at each "_" and keeping the one whose hash matches gives back the
    exact address: a wrong guess matching 8 hex digits is a 1-in-4-billion
    event per try. Folders made from addresses with odd runs ("a..b") stay "".
    """
    m = re.fullmatch(r"([a-z0-9]+(?:_[a-z0-9]+)+)_([0-9a-f]{8})", uid)
    if not m:
        return ""
    base, digest = m.groups()
    parts = base.split("_")
    gaps = len(parts) - 1
    if gaps * len(_SEPS) ** (gaps - 1) > MAX_GUESSES:
        return ""
    for at in range(gaps - 1, -1, -1):  # the domain is short: "@" sits late
        others = [i for i in range(gaps) if i != at]
        for seps in itertools.product(_SEPS, repeat=len(others)):
            joins = {**dict(zip(others, seps, strict=True)), at: "@"}
            email = parts[0] + "".join(joins[i] + parts[i + 1] for i in range(gaps))
            if hashlib.sha256(email.encode()).hexdigest()[:8] == digest:
                return email
    return ""


def is_test(email: str, uid: str = "") -> bool:
    """An address at a domain no person uses (example.com, *.test, *.eval…)."""
    domain = email.rpartition("@")[2].lower() if "@" in email else ""
    if domain:
        return domain in TEST_DOMAINS or domain.rsplit(".", 1)[-1] in TEST_TLDS
    return bool(re.search(r"_example_(?:com|org|net)_[0-9a-f]{8}$", uid))


def stamp_iso(ts: object) -> str:
    """Feedback files stamp "2026-10-29T13-37-59Z" (a file name); as ISO."""
    raw = str(ts or "")
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})Z", raw)
    return f"{m[1]}T{m[2]}:{m[3]}:{m[4]}+00:00" if m else raw


def imported(u: dict) -> bool:
    """Has a book: a ledger with rows, an import on file, or one in the logs."""
    return bool(u["book"]["transactions"] or u["import"] or u.get("imports"))


# Since SEC-12 production names an account in its logs by a keyed pseudonym
# (`stocks.obs.pseudonym`): "u_" + HMAC(key, slug)[:12], the key derived from
# the app's cookie secret. Same recipe here, so lines join their account again
# when that secret is at hand; without it a "u_…" stays a stranger.
PSEUDONYM = re.compile(r"u_[0-9a-f]{12}")
_PSEUDONYM_INFO = b"stocks.obs.user/v1"


def pseudonym_key() -> bytes | None:
    """The key production's log pseudonyms are made with, if this machine has
    its cookie secret (`AUTH_COOKIE_SECRET`, or `[auth] cookie_secret`)."""
    from stocks.secrets_env import secret

    root = secret("AUTH_COOKIE_SECRET", "auth", "cookie_secret")
    return (
        hmac.new(root.encode(), _PSEUDONYM_INFO, hashlib.sha256).digest()
        if root
        else None
    )


def pseudonym(slug: str, key: bytes) -> str:
    return "u_" + hmac.new(key, slug.encode(), hashlib.sha256).hexdigest()[:12]


def unmask(lines: list[dict], slugs: Iterable[str], key: bytes | None) -> list[dict]:
    """`lines` with each pseudonym a known slug makes put back to that slug.

    The candidates are the account folders plus every slug older lines still
    name, so a deleted account's later lines join its earlier ones too.
    """
    if not key:
        return lines
    named = {str(ln.get("user") or "") for ln in lines}
    names = {
        pseudonym(s, key): s
        for s in {*slugs, *(n for n in named if n and not PSEUDONYM.fullmatch(n))}
    }
    return [
        {**ln, "user": names[u]} if (u := str(ln.get("user") or "")) in names else ln
        for ln in lines
    ]


def fold(
    rows: list[dict],
    owner_slug: str | None,
    lines: Iterable[dict],
    items: Iterable[dict],
    *,
    today: date | None = None,
    days: int = DAYS,
    source: str = "local",
) -> dict:
    """Accounts + log lines + feedback → the page's data. Pure, for the tests.

    `source` says what an account seen in the logs but without a folder is:
    deleted when the folders are the bucket's, merely missing from an old
    copy when they are local — counted as an account then.
    """
    today = today or datetime.now(UTC).date()
    window = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    first_day = window[0]

    def key(user: str) -> str:
        return OWNER if owner_slug and user == owner_slug else user

    users = {r["id"]: {**r, "gone": False} for r in rows}
    per: dict[str, dict] = defaultdict(
        lambda: {
            "days": set(),
            "chats": 0,
            "tokens": 0,
            "usd": 0.0,
            "unpriced": 0,
            "imports": [],
            "pages": Counter(),
            "last": 0.0,
            "first": "",
            "timeline": [],
            "launches": 0,
            "by_day": defaultdict(lambda: {"chats": 0, "tokens": 0}),
        }
    )
    last_visit: dict[tuple[str, str], float] = {}
    # What each account did on each day of the window before this one too,
    # so the KPIs can say how the period compared with the one before it.
    def blank_hist() -> dict:
        return {"days": set(), "chats": Counter(), "tokens": Counter(), "imports": set()}

    hist: dict[str, dict] = defaultdict(blank_hist)
    lo2 = (today - timedelta(days=2 * days - 1)).isoformat()
    # The log's signup is production's word; a stale local copy lacks the
    # newer accounts' folders, so their first_seen cannot be the only source.
    signed_up: dict[str, str] = {}
    # The tag the earliest signup in the window carried, if any.
    signup_src: dict[str, str] = {}

    for line in lines:
        uid = key(str(line.get("user") or ""))
        if not uid:
            continue
        ts = str(line["ts"])
        day = ts[:10]
        event = str(line.get("event") or "")
        if day >= lo2:
            h = hist[uid]
            if event in PERSON_EVENTS or line.get("device"):
                h["days"].add(day)
            if event == "chat.answered":
                h["chats"][day] += 1
            elif event == "chat.cost":
                h["tokens"][day] += int(line.get("tokens") or 0)
            elif event == "import.committed":
                h["imports"].add(day)
        if day < first_day:
            continue
        p = per[uid]
        at = _epoch(ts)
        if event in PERSON_EVENTS or line.get("device"):
            p["days"].add(day)
            p["last"] = max(p["last"], at)
        # The account existed by then, whoever wrote the line.
        p["first"] = min(p["first"] or ts, ts)
        page = section(line.get("page"))
        if page and at - last_visit.get((uid, page), float("-inf")) >= VISIT_GAP_S:
            last_visit[(uid, page)] = at
            p["pages"][page] += 1
        if event == "chat.answered":
            p["chats"] += 1
            p["by_day"][day]["chats"] += 1
        elif event == "chat.cost":
            tokens = int(line.get("tokens") or 0)
            p["tokens"] += tokens
            p["by_day"][day]["tokens"] += tokens
            if line.get("usd") is None:
                p["unpriced"] += 1
            else:
                p["usd"] += float(line["usd"])
        elif event == "import.committed":
            p["imports"].append(
                {
                    "ts": ts,
                    "broker": str(line.get("broker") or ""),
                    "first": bool(line.get("first")),
                }
            )
        elif event == "app.launch":
            p["launches"] += 1
        elif event == "auth.signup":
            if uid not in signed_up or ts < signed_up[uid]:
                signed_up[uid] = ts
                signup_src[uid] = str(line.get("src") or "")
        if event in TIMELINE_EVENTS:
            p["timeline"].append(
                {
                    "ts": ts,
                    "event": event,
                    "page": page,
                    **{
                        k: line[k]
                        for k in ("broker", "device", "kind", "vote")
                        if line.get(k) not in (None, "")
                    },
                }
            )

    fb: dict[str, dict] = defaultdict(
        lambda: {"up": 0, "down": 0, "notes": [], "ratings": []}
    )
    for it in items:
        uid = str(it.get("user") or "")
        if not uid or uid == "guest":
            continue
        uid = key(uid)
        ts = stamp_iso(it.get("ts"))
        if it.get("kind") == "rating":
            vote = "up" if it.get("vote") == "up" else "down"
            fb[uid][vote] += 1
            fb[uid]["ratings"].append(
                {
                    "ts": ts,
                    "vote": vote,
                    "reason": str(it.get("reason") or ""),
                    "text": str(it.get("text") or "")[:400],
                    "question": str(it.get("question") or "")[:300],
                    "answer": str(it.get("answer") or "")[:1500],
                    "provider": str(it.get("provider") or ""),
                }
            )
        else:
            fb[uid]["notes"].append(
                {
                    "ts": ts,
                    "kind": str(it.get("kind") or ""),
                    "text": str(it.get("text") or "")[:400],
                    "stars": it.get("stars"),
                    "page": section(it.get("page")),
                }
            )

    for uid in set(per) | set(fb):
        if uid not in users:
            users[uid] = {**_blank(uid), "gone": True}
    for uid, u in users.items():
        # A pseudonym nobody resolved: someone, but not known to be anyone.
        u["pseudonym"] = bool(PSEUDONYM.fullmatch(uid))
        if u["pseudonym"]:
            u["gone"] = False
        u["guessed"] = False
        if not u["email"] and uid != OWNER and (email := email_from_slug(uid)):
            u.update(email=email, guessed=True)
        u["test"] = is_test(u["email"], uid)
        if uid in signed_up:
            u.update(first_seen=signed_up[uid], estimated=False)
        elif (first := per[uid]["first"] if uid in per else "") and (
            not u["first_seen"] or first < u["first_seen"]
        ):
            # Used before the date its folder gives: the folder was made again
            # (a local copy), so the real signup is older than anything known.
            u.update(first_seen=first, estimated=True)
        # The account's own record wins; the log only fills an account whose
        # signup is in the window but whose prefs were not read (a local copy).
        if not u["source"] and signup_src.get(uid):
            u["source"] = signup_src[uid]

    def signup_day(u: dict) -> str:
        return "" if u["estimated"] else u["first_seen"][:10]

    week = (today - timedelta(days=6)).isoformat()
    out = []
    for uid, u in users.items():
        p = per.get(uid)
        seen = max((d["seen"] for d in u["devices"]), default=0.0)
        last = max(seen, p["last"] if p else 0.0)
        f = fb.get(uid, {"up": 0, "down": 0, "notes": [], "ratings": []})
        out.append(
            {
                **u,
                "label": u["email"] or uid,
                "last_active": _iso(last),
                "active_days_7": sum(1 for d in (p["days"] if p else ()) if d >= week),
                "active_days_30": len(p["days"]) if p else 0,
                "active_days": sorted(p["days"]) if p else [],
                "launches": p["launches"] if p else 0,
                "chats": p["chats"] if p else 0,
                "tokens": p["tokens"] if p else 0,
                "usd": round(p["usd"], 4) if p else 0.0,
                "unpriced": p["unpriced"] if p else 0,
                "imports": p["imports"] if p else [],
                "pages": dict(p["pages"].most_common()) if p else {},
                "ai_by_day": [{"day": d, **v} for d, v in sorted(p["by_day"].items())]
                if p
                else [],
                "timeline": sorted(p["timeline"], key=lambda r: r["ts"], reverse=True)[
                    :TIMELINE
                ]
                if p
                else [],
                "thumbs_up": f["up"],
                "thumbs_down": f["down"],
                "ratings": sorted(f["ratings"], key=lambda r: r["ts"], reverse=True)[
                    :RATINGS
                ],
                "feedback": sorted(f["notes"], key=lambda r: r["ts"], reverse=True),
            }
        )
    out.sort(key=lambda r: r["last_active"], reverse=True)

    # Every figure below is people's: test accounts are listed, never counted.
    real = [r for r in out if not r["test"]]
    # A pseudonym is activity, not an account: likely one already listed.
    known = [r for r in real if not r["pseudonym"]]
    # No folder in the bucket is a deleted account; in a local copy it is only
    # an account the copy has not caught up with.
    for r in out:
        r["deleted"] = r["gone"] and source == "bucket"
    kept = [r for r in known if not r["deleted"]]

    daily = {
        d: {"day": d, "active": 0, "signups": 0, "chats": 0, "tokens": 0, "imports": 0}
        for d in window
    }
    for r in real:
        for d in r["active_days"]:
            if d in daily:
                daily[d]["active"] += 1
        for v in r["ai_by_day"]:
            if v["day"] in daily:
                daily[v["day"]]["chats"] += v["chats"]
                daily[v["day"]]["tokens"] += v["tokens"]
        for imp in r["imports"]:
            if imp["ts"][:10] in daily:
                daily[imp["ts"][:10]]["imports"] += 1
        if signup_day(r) in daily:
            daily[signup_day(r)]["signups"] += 1

    def active_since(n: int) -> int:
        start = (today - timedelta(days=n - 1)).isoformat()
        return sum(1 for r in real if any(d >= start for d in r["active_days"]))

    month = (today - timedelta(days=days - 1)).isoformat()
    # Where the window's signups said they came from (`first_source`, written
    # once at signup by web.attribution). An account with no tag is not
    # "direct": a shared link or a typed address carries none either.
    origins = Counter(
        r["source"] for r in real if signup_day(r) >= month
    )

    def period(lo: date, hi: date) -> dict:
        """What the real accounts did between lo and hi, both days included."""
        a, b = lo.isoformat(), hi.isoformat()
        got = {"active": 0, "chats": 0, "tokens": 0, "imported": 0, "signups": 0}
        for r in real:
            h = hist.get(r["id"]) or blank_hist()
            got["active"] += any(a <= d <= b for d in h["days"])
            got["chats"] += sum(n for d, n in h["chats"].items() if a <= d <= b)
            got["tokens"] += sum(n for d, n in h["tokens"].items() if a <= d <= b)
            got["imported"] += any(a <= d <= b for d in h["imports"])
            got["signups"] += bool(s := signup_day(r)) and a <= s <= b
        return got

    # The window before this one, same length: the comparison the KPIs show.
    before = period(today - timedelta(days=2 * days - 1), today - timedelta(days=days))
    week_before = period(today - timedelta(days=13), today - timedelta(days=7))
    yesterday = period(today - timedelta(days=1), today - timedelta(days=1))
    # Accounts before this window: today's, less the ones that signed up in it.
    # Accounts with no known signup day count as before, as the total does.
    accounts_before = len(kept) - sum(1 for r in kept if signup_day(r) >= first_day)
    return {
        "today": today.isoformat(),
        "origins": [
            {"source": s, "signups": n}
            for s, n in sorted(origins.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "days": days,
        "totals": {
            "accounts": len(kept),
            "with_files": sum(1 for r in known if not r["gone"]),
            "deleted": len(known) - len(kept),
            "tests": len(out) - len(real),
            "pseudonyms": len(real) - len(known),
            "dau": active_since(1),
            "wau": active_since(7),
            "mau": active_since(days),
            # Signups counted as the daily series does, deleted accounts too.
            "new_7d": sum(1 for r in real if signup_day(r) >= week),
            "new_30d": sum(1 for r in real if signup_day(r) >= month),
            "imported": sum(1 for r in kept if imported(r)),
            "chats": sum(r["chats"] for r in real),
            "tokens": sum(r["tokens"] for r in real),
            "usd": round(sum(r["usd"] for r in real), 4),
            "unpriced": sum(r["unpriced"] for r in real),
            # The same measures over the period before, for the KPI deltas.
            "prev": {
                "accounts": accounts_before,
                "dau": yesterday["active"],
                "wau": week_before["active"],
                "mau": before["active"],
                "new_7d": week_before["signups"],
                "new_30d": before["signups"],
                "imported": before["imported"],
                "chats": before["chats"],
                "tokens": before["tokens"],
            },
            # Accounts whose imports landed in this window, to compare with prev.imported.
            "imported_period": period(
                today - timedelta(days=days - 1), today
            )["imported"],
        },
        "daily": list(daily.values()),
        **activation([r for r in real if signup_day(r) >= first_day], signup_day, today),
        "users": out,
    }


def activation(
    cohort: list[dict], signup_day: Callable[[dict], str], today: date
) -> dict:
    """What the window's signups went on to do, and week by week who came back.

    funnel: of the signups, how many imported, asked the AI, and — among
    those whose first week is over — used the app again after it.
    cohorts: signups grouped by the week (Monday) they joined; cell k is how
    many were active in their own k-th week, of those who have reached it.
    """

    def start(r: dict) -> date:
        return date.fromisoformat(signup_day(r))

    def active_between(r: dict, lo: date, hi: date) -> bool:
        a, b = lo.isoformat(), hi.isoformat()
        return any(a <= d <= b for d in r["active_days"])

    ripe = [r for r in cohort if start(r) + timedelta(days=7) <= today]
    funnel = {
        "signups": len(cohort),
        "imported": sum(1 for r in cohort if imported(r)),
        "asked": sum(1 for r in cohort if r["chats"] > 0),
        "eligible": len(ripe),
        "returned": sum(
            1 for r in ripe if active_between(r, start(r) + timedelta(days=7), today)
        ),
    }
    weeks: dict[str, list[dict]] = defaultdict(list)
    for r in cohort:
        s = start(r)
        weeks[(s - timedelta(days=s.weekday())).isoformat()].append(r)
    cohorts = []
    for monday, members in sorted(weeks.items()):
        cells = []
        for k in itertools.count():
            reached = [r for r in members if start(r) + timedelta(days=7 * k) <= today]
            if not reached:
                break
            cells.append(
                {
                    "eligible": len(reached),
                    "active": sum(
                        1
                        for r in reached
                        if active_between(
                            r,
                            start(r) + timedelta(days=7 * k),
                            start(r) + timedelta(days=7 * k + 6),
                        )
                    ),
                    # Someone's week still running: the cell can only go up.
                    "open": any(
                        start(r) + timedelta(days=7 * k + 6) >= today for r in reached
                    ),
                }
            )
        cohorts.append({"week": monday, "size": len(members), "weeks": cells})
    return {"funnel": funnel, "cohorts": cohorts}


# The landing's page views: one `landing.view` line per response
# (web.server.landing_response). They carry no user, so the account read above
# never sees them. Two thousand lines a month: read whole on every snapshot,
# no cache of their own.
VISIT_LIMIT = 200_000
# Hosts of a search engine's results page: the organic share of the views.
# accounts.google.com is the sign-in redirect, not a search, and is not here.
SEARCH_HOSTS = frozenset(
    {
        "google.com",
        "bing.com",
        "duckduckgo.com",
        "yahoo.com",
        "baidu.com",
        "yandex.ru",
        "ecosia.org",
        "search.brave.com",
    }
)


_GOOGLE_TLD = re.compile(r"google\.([a-z]{2,3}\.)?[a-z]{2,3}")


def _is_search(ref: str) -> bool:
    """A referrer host (web.attribution.ref_host) that is a results page."""
    return ref in SEARCH_HOSTS or _GOOGLE_TLD.fullmatch(ref) is not None


# The app sending its own visitors back to the landing: the site itself, and
# the Cloud Run address the app is served from (ref_host cuts it short, so the
# prefix is what survives). These are not acquisition.
APP_HOSTS = frozenset({"mybrainstock.com"})
APP_HOST_PREFIXES = ("topstocks-",)


def _is_app(ref: str) -> bool:
    return ref in APP_HOSTS or ref.startswith(APP_HOST_PREFIXES)


def visit_filter() -> str:
    return " AND ".join(
        [
            'resource.type="cloud_run_revision"',
            f'resource.labels.service_name="{SERVICE}"',
            'jsonPayload.event="landing.view"',
        ]
    )


def fetch_visits(days: int = DAYS, run: Runner = _gcloud) -> tuple[list[dict], bool]:
    """The window's landing views, oldest first; and whether the read was cut."""
    cmd = [
        "gcloud",
        "logging",
        "read",
        visit_filter(),
        "--project",
        PROJECT,
        "--freshness",
        f"{days}d",
        "--limit",
        str(VISIT_LIMIT),
        "--order",
        "desc",
        "--format",
        "json(timestamp,jsonPayload.bot,jsonPayload.src,jsonPayload.ref)",
    ]
    raw = json.loads(run(cmd) or "[]")
    out = []
    for e in raw:
        body = e.get("jsonPayload") or {}
        ts = str(e.get("timestamp") or "")
        if ts:
            out.append(
                {
                    "ts": ts,
                    "bot": bool(body.get("bot")),
                    "src": str(body.get("src") or ""),
                    "ref": str(body.get("ref") or ""),
                }
            )
    out.sort(key=lambda r: r["ts"])
    return out, len(raw) >= VISIT_LIMIT


def visits(
    lines: Iterable[dict],
    *,
    today: date | None = None,
    days: int = DAYS,
) -> dict:
    """Landing views for the page: people and automated fetches apart.

    `human` is what a browser did from outside the app (`bot` is
    web.attribution's guess, not a proof, so the page says "automáticas", never
    "rastreadores"). `from_app` are the human views the app sent back to the
    landing (own referrer): kept apart so `human` measures acquisition. `search`
    is the external human views whose referrer is a results page: the organic
    share. `by_source` is the external human views per campaign token, the same
    key the signups use (`first_source`), so the two can sit side by side.
    """
    today = today or datetime.now(UTC).date()
    window = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    daily = {d: {"day": d, "human": 0, "automated": 0} for d in window}
    sources: Counter = Counter()
    human = automated = from_app = search = 0
    for line in lines:
        day = line["ts"][:10]
        if day not in daily:
            continue
        if line["bot"]:
            automated += 1
            daily[day]["automated"] += 1
            continue
        if _is_app(line["ref"]):
            from_app += 1
            continue
        human += 1
        daily[day]["human"] += 1
        sources[line["src"]] += 1
        search += _is_search(line["ref"])
    return {
        "status": "ok",
        "error": "",
        "days": days,
        "human": human,
        "from_app": from_app,
        "automated": automated,
        "search": search,
        "daily": list(daily.values()),
        "by_source": [
            {"source": s, "views": n}
            for s, n in sorted(sources.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
    }


def snapshot(
    days: int = DAYS,
    run: Runner = _gcloud,
    progress: Callable[[str], None] = lambda _s: None,
) -> dict:
    """Read everything, fold it, keep it in SNAPSHOT_FILE; return it."""
    guard()
    progress("accounts")
    rows, owner_slug = accounts()
    progress("logs")
    lines, log_status = logs(days, run)
    key = pseudonym_key()
    lines = unmask(
        lines, [r["id"] for r in rows] + ([owner_slug] if owner_slug else []), key
    )
    progress("feedback")
    try:
        items, fb_error = feedback(), ""
    except ReadOnly:
        raise
    except Exception as exc:  # noqa: BLE001 — a page without thumbs beats none
        items, fb_error = [], f"{type(exc).__name__}: {exc}"[:300]
    progress("visits")
    try:
        seen, cut = fetch_visits(days, run)
        vis = visits(seen, days=days)
        vis["status"] = "truncated" if cut else "ok"
    except ReadOnly:
        raise
    except Exception as exc:  # noqa: BLE001 — the page without visits beats none
        vis = {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}
    src = source()
    data = fold(rows, owner_slug, lines, items, days=days, source=src)
    data.update(
        sections=section_names(),
        generated_at=datetime.now(UTC).isoformat(),
        source=src,
        unmasked=key is not None,
        logs=log_status,
        feedback_error=fb_error,
        visits=vis,
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    atomic.write_json(SNAPSHOT_FILE, data)
    return data


def stale(data: dict, now: datetime | None = None) -> bool:
    """Built more than STALE_S ago, or with no date to tell."""
    try:
        built = datetime.fromisoformat(data["generated_at"])
    except (KeyError, TypeError, ValueError):
        return True
    return ((now or datetime.now(UTC)) - built).total_seconds() > STALE_S


def cached() -> dict | None:
    try:
        return json.loads(SNAPSHOT_FILE.read_text())
    except (OSError, ValueError):
        return None
