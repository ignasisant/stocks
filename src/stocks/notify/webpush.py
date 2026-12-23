"""Web Push: the app's one way to reach a person who is not looking at it.

Two kinds of sender share it. A reader asks something, puts the phone away,
and the answer is written on a detached run (`api/runs.py`) that finishes
whether or not anyone is reading: `answer_ready` sends "Your answer is ready"
and the tap opens the thread. And the crons in this package — the price
alerts, the dormant reminder, the AI briefing (`schedule.py`) — compute
one short message per account and `send_all` it to every device the account
switched on; the tap opens the page that tells the rest.

No vendor and no dependency: the browser hands us a push service URL (Google's,
Mozilla's, Apple's) and two keys, and the protocol is two RFCs on top of
`cryptography`:

* RFC 8291 — the payload is encrypted to the browser's key (ECDH P-256 +
  HKDF + AES-128-GCM, `aes128gcm` content coding), so the push service carries
  bytes it cannot read;
* RFC 8292 — VAPID: each request carries an ES256 JWT signed with this app's
  key, so the service knows the sender is the one the subscription was made
  for. The public half goes to the browser at subscribe time.

The key is `[webpush] private_key` (or `WEBPUSH_PRIVATE_KEY`): a PEM, or the
raw 32-byte scalar in base64url. Without one, `configured()` is False and the
Profile offers nothing.

Subscriptions live in one JSON file per account (`UserPaths.push`, in
`accounts.USER_FILES`), one row per device keyed by a hash of its endpoint. A
push service answering 404/410 means the subscription is gone (app removed,
permission revoked) and the row goes with it.

A browser holds one subscription per site, whoever is signed in, so the same
device can end up in two accounts' files: sign in as A, switch push on, sign
in as B, switch it on again. Both accounts then notify the one phone, and a
tap on A's briefing opens the app signed in as B, where that thread does not
exist. `OWNERS` settles it: one device, one account — the one signed in on it
(`claim`, sent by the app when it opens; `release` when it signs out). A row
whose device another account holds is kept but not sent to, and comes back
when its account signs in there again.

What was sent is kept beside them, in its own file (`UserPaths.push_log`):
the last `LOG_ROWS` messages an account was pushed, with how many devices
took each, so the reader (and Claude, through the connector) can see what
reached them. Its own file because the crons write it from another process:
a stale copy written back there loses a log line, never a subscription.

Whether someone is looking is `seen`/`present`: an open, visible app posts a
heartbeat, and a finished answer skips the push while one is fresh. In memory
on purpose — the service runs one instance (`runs.py` relies on the same), and
losing it on a restart costs at most one notification nobody needed.

Nothing here raises into a request or a run: failures are warnings.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from stocks import obs, storage, userstore
from stocks.config import DATA_DIR
from stocks.secrets_env import secret

FILE = "push.json"
# Which account each device belongs to: row id -> the account's directory
# name, "" for a device signed out. One file for every account, written only
# by the web service (the crons read it).
OWNERS = DATA_DIR / "push_owners.json"
MAX_OWNERS = 5000
NOBODY = ""
LOG_FILE = "push_log.json"
# Messages kept in the log, newest last.
LOG_ROWS = 50

# Devices per account; the oldest goes past it.
MAX_ROWS = 10
# A heartbeat this recent means the reader has the app on screen.
PRESENT_S = 45
# How long a push service keeps trying an offline device. An answer that
# arrives the next morning is noise; six hours covers a commute and a meeting.
TTL_S = 6 * 3600
TIMEOUT_S = 10

# Guards `_seen`, the in-memory presence map; the files lock per path
# (`userstore.lock`).
_lock = threading.Lock()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ------------------------------------------------------------------ the key


def _private_key() -> ec.EllipticCurvePrivateKey | None:
    raw = secret("WEBPUSH_PRIVATE_KEY", "webpush", "private_key")
    if not raw:
        return None
    try:
        if "BEGIN" in raw:
            # Secret Manager and env vars flatten newlines to "\n".
            pem = raw.replace("\\n", "\n").encode()
            key = serialization.load_pem_private_key(pem, password=None)
        else:
            key = ec.derive_private_key(
                int.from_bytes(_unb64(raw), "big"), ec.SECP256R1()
            )
    except (ValueError, TypeError) as exc:
        obs.error("push.key_unreadable", error_type=type(exc).__name__)
        return None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        obs.error("push.key_wrong_curve")
        return None
    return key


def configured() -> bool:
    return _private_key() is not None


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def public_key() -> str | None:
    """The `applicationServerKey` a browser subscribes with, base64url."""
    key = _private_key()
    return _b64(_point(key.public_key())) if key else None


def generate_key() -> str:
    """A fresh private key in the raw form `[webpush] private_key` takes."""
    key = ec.generate_private_key(ec.SECP256R1())
    return _b64(key.private_numbers().private_value.to_bytes(32, "big"))


# --------------------------------------------------------- RFC 8291 / 8292


def encrypt(payload: bytes, p256dh: str, auth: str, *, salt: bytes | None = None,
            server: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """`payload` as an `aes128gcm` body only the subscribed browser can read.

    `salt` and `server` are for tests; each message gets fresh ones otherwise.
    """
    ua_point = _unb64(p256dh)
    ua_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_point)
    server = server or ec.generate_private_key(ec.SECP256R1())
    as_point = _point(server.public_key())
    salt = salt or os.urandom(16)

    shared = server.exchange(ec.ECDH(), ua_public)
    ikm = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=_unb64(auth),
        info=b"WebPush: info\x00" + ua_point + as_point,
    ).derive(shared)
    cek = HKDF(
        algorithm=hashes.SHA256(), length=16, salt=salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(ikm)
    nonce = HKDF(
        algorithm=hashes.SHA256(), length=12, salt=salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(ikm)
    # One record: the payload, then the 0x02 "last record" delimiter.
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    rs = 4096
    return salt + struct.pack("!IB", rs, len(as_point)) + as_point + body


def vapid_header(endpoint: str, subject: str,
                 key: ec.EllipticCurvePrivateKey, *, now: float | None = None) -> str:
    """The `Authorization` value for a push to `endpoint`."""
    now = time.time() if now is None else now
    parts = urlsplit(endpoint)
    claims = {
        "aud": f"{parts.scheme}://{parts.netloc}",
        "exp": int(now) + 12 * 3600,
        "sub": subject,
    }
    signing = (
        _b64(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        + "."
        + _b64(json.dumps(claims, separators=(",", ":")).encode())
    )
    r, s = decode_dss_signature(key.sign(signing.encode(), ec.ECDSA(hashes.SHA256())))
    jwt = signing + "." + _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={jwt}, k={_b64(_point(key.public_key()))}"


# ------------------------------------------------------------ subscriptions


def _row_id(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()[:24]


def _read(path: Path) -> dict[str, dict]:
    rows = userstore.read(path).get("subscriptions")
    if not isinstance(rows, dict):
        return {}
    return {k: v for k, v in (rows or {}).items() if isinstance(v, dict)}


def _write(path: Path, rows: dict[str, dict]) -> None:
    newest = sorted(rows, key=lambda k: float(rows[k].get("created") or 0))[-MAX_ROWS:]
    userstore.write(path, {"subscriptions": {k: rows[k] for k in newest}}, indent=1)


def _account(path: Path) -> str:
    """The account a push file belongs to, as `OWNERS` names it: a digest of
    its directory, which is made of the e-mail address. The index is one file
    for everybody and outlives a deleted account, so it names nobody."""
    return hashlib.sha256(Path(path).resolve().parent.name.encode()).hexdigest()[:24]


def _owners(*, to_write: bool = False) -> dict[str, str]:
    """Who each device belongs to. A reader that cannot fetch the index goes
    on without it (every row live, as before there was one). A writer may not:
    the handful of rows it knows would be saved over everybody's, so
    `to_write` lets the failure out."""
    if to_write:
        storage.restore_once(OWNERS, (OWNERS,))
    else:
        with obs.swallow("push.owners_restore"):
            storage.restore_once(OWNERS, (OWNERS,))
    rows = userstore.read(OWNERS).get("owners")
    if not isinstance(rows, dict):
        return {}
    return {k: v for k, v in rows.items() if isinstance(v, str)}


def _hand(endpoint: str, owner: str, *, only_from: str | None = None) -> str | None:
    """Give the device at `endpoint` to `owner`; who held it before, None for
    a device nobody had claimed. `only_from` leaves another holder's alone."""
    key = _row_id(endpoint)
    with userstore.lock(OWNERS):
        owners = _owners(to_write=True)
        before = owners.get(key)
        if before == owner or (only_from is not None and before not in (None, only_from)):
            return before
        owners.pop(key, None)
        owners[key] = owner
        for old in list(owners)[:-MAX_OWNERS]:
            del owners[old]
        userstore.write(OWNERS, {"owners": owners}, indent=1)
    if owner != NOBODY and before not in (None, NOBODY):
        # A device changing hands: two accounts used on one phone.
        obs.event("push.claimed")
    return before


def _live(path: Path) -> dict[str, dict]:
    """The account's rows that are its to notify: not the devices another
    account is signed in on, nor the ones signed out. A device nobody ever
    claimed (subscribed before `OWNERS` existed) counts as its own."""
    rows = _read(path)
    if not rows:
        return rows
    owners, me = _owners(), _account(path)
    return {k: v for k, v in rows.items() if owners.get(k, me) == me}


# The push services browsers subscribe through: Chrome and its kin (FCM),
# Firefox, Safari, Edge on Windows. A subscription is the one URL this server
# POSTs to on a client's say-so, so it only ever points at one of these.
PUSH_HOSTS = ("fcm.googleapis.com", "android.googleapis.com")
PUSH_SUFFIXES = (".push.services.mozilla.com", ".push.apple.com",
                 ".notify.windows.com")


def _valid_endpoint(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https" and port in (None, 443)
        and not parts.username and not parts.password
        and (host in PUSH_HOSTS or host.endswith(PUSH_SUFFIXES))
    )


def _host(endpoint: str) -> str:
    try:
        return (urlsplit(endpoint).hostname or "")[:100]
    except ValueError:
        return ""


def subscribe(path: Path, *, endpoint: str, p256dh: str, auth: str,
              origin: str, lang: str, now: float | None = None) -> bool:
    """Keep this device's subscription. False when it is not one we can use."""
    if not _valid_endpoint(endpoint):
        # A browser on a push service not listed above would land here:
        # the host says which one to add.
        obs.warn("push.endpoint_refused", host=_host(endpoint))
        return False
    try:
        if len(_unb64(p256dh)) != 65 or len(_unb64(auth)) != 16:
            return False
    except (ValueError, TypeError):
        return False
    now = time.time() if now is None else now
    with userstore.lock(path):
        rows = _read(path)
        key = _row_id(endpoint)
        rows[key] = {
            "endpoint": endpoint, "p256dh": p256dh, "auth": auth,
            "origin": origin, "lang": lang,
            "created": float((rows.get(key) or {}).get("created") or now),
        }
        _write(path, rows)
    _hand(endpoint, _account(path))
    return True


def claim(path: Path, endpoint: str, lang: str | None = None) -> bool:
    """The device at `endpoint` is signed in to this account now: it is this
    account's to notify and nobody else's. Whether this account has it
    switched on — claiming a device subscribes nothing.

    Knowing an endpoint is what it takes, as for `unsubscribe`: it is the
    push service's own secret URL, which only the device and the accounts it
    subscribed to have seen.

    `lang` is the language the app is read in there now, which is the one its
    notifications are written in: it may have changed since it subscribed."""
    if not _valid_endpoint(endpoint):
        return False
    _hand(endpoint, _account(path))
    key = _row_id(endpoint)
    with userstore.lock(path):
        rows = _read(path)
        if key in rows and lang and rows[key].get("lang") != lang:
            rows[key]["lang"] = lang
            _write(path, rows)
    return key in rows


def release(path: Path, endpoint: str) -> None:
    """This account signed out on the device at `endpoint`: nothing is sent
    there until somebody signs in on it. The row stays, so signing back in
    brings the notifications back without asking again."""
    if _valid_endpoint(endpoint):
        _hand(endpoint, NOBODY, only_from=_account(path))


def unsubscribe(path: Path, endpoint: str) -> bool:
    with userstore.lock(path):
        rows = _read(path)
        if rows.pop(_row_id(endpoint), None) is None:
            return False
        _write(path, rows)
    return True


def subscribed(path: Path, endpoint: str) -> bool:
    return _row_id(endpoint) in _live(path)


def row(path: Path, endpoint: str) -> dict | None:
    return _live(path).get(_row_id(endpoint))


def devices(path: Path) -> int:
    """How many devices this account receives pushes on."""
    return len(_live(path))


def lang_of(path: Path) -> str | None:
    """The language the newest device subscribed in, for a message written
    once for all of them; None with no device."""
    rows = sorted(_live(path).values(), key=lambda r: float(r.get("created") or 0))
    return next((r["lang"] for r in reversed(rows) if r.get("lang")), None)


def _drop(path: Path, endpoint: str) -> None:
    with obs.swallow("push.drop"):
        unsubscribe(path, endpoint)


# ------------------------------------------------------------------ sending


def refusal_level(status: int) -> int:
    """ERROR (pages) when the refusal is ours: a VAPID signature, payload or
    request the push service rejects fails every push the same way. A gone
    subscription (404/410), a busy service (429) or its outage (5xx) is not
    ours to fix and stays a WARNING."""
    if status in (404, 410, 429) or status >= 500:
        return logging.WARNING
    return logging.ERROR


def _post(endpoint: str, body: bytes, headers: dict[str, str]) -> int:
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def declarative(message: dict, origin: str) -> dict:
    """`message` plus WebKit's declarative form (`web_push: 8030`).

    An iPhone PWA pressed from the background was launched on `start_url`
    without our worker's `notificationclick` ever running (prod 2026-11-27: no
    `push.opened`, no `?thread=` load). With `navigate` in the payload iOS
    opens that page itself. The flat fields stay: the service worker (every
    other browser) reads those. The tag and the buttons go in both forms, or
    an iPhone would pile up a summary a day and offer no way to its settings.
    """
    url = message.get("url") or ""
    if not origin.startswith("https://") or not url.startswith("/"):
        return message
    base = origin.rstrip("/")
    shown = {
        "title": message.get("title") or "MyBrainStock",
        "body": message.get("body") or "",
        "navigate": base + url,
    }
    if message.get("tag"):
        shown["tag"] = message["tag"]
        # Or today's would take yesterday's place without a sound.
        shown["renotify"] = True
    actions = [
        {"action": a["action"], "title": a["title"], "navigate": base + a["url"]}
        for a in message.get("actions") or []
        if str(a.get("url") or "").startswith("/")
    ]
    if actions:
        shown["actions"] = actions
    return {**message, "web_push": 8030, "notification": shown}


def send(path: Path, row: dict, message: dict, *, topic: str = "") -> int:
    """Push `message` (the service worker's JSON) to one device; the status.

    A 404/410 drops the row: the subscription is gone for good.
    """
    key = _private_key()
    if key is None:
        return 0
    body = encrypt(
        json.dumps(declarative(message, row.get("origin") or "")).encode(),
        row["p256dh"], row["auth"],
    )
    headers = {
        "Authorization": vapid_header(row["endpoint"], row.get("origin") or "", key),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(TTL_S),
        "Urgency": "normal",
    }
    if topic:
        # A newer push on the same topic replaces one still queued.
        headers["Topic"] = re.sub(r"[^A-Za-z0-9_-]", "", topic)[:32]
    status = _post(row["endpoint"], body, headers)
    if status in (404, 410):
        _drop(path, row["endpoint"])
    host = urlsplit(row["endpoint"]).hostname or ""
    if status >= 300:
        obs.event("push.rejected", level=refusal_level(status), status=status,
                  service=host)
    else:
        obs.event("push.sent", service=host)
    return status


# ----------------------------------------------------------------- presence

# owner -> client id -> (visible, wall clock of the beat)
_seen: dict[str, dict[str, tuple[bool, float]]] = {}


def seen(owner: str, client: str, visible: bool, *, now: float | None = None) -> None:
    """A client of `owner` says whether it has the app on screen."""
    now = time.time() if now is None else now
    with _lock:
        mine = _seen.setdefault(owner, {})
        mine[client[:64]] = (visible, now)
        for cid, (_v, at) in list(mine.items()):
            if now - at > PRESENT_S:
                del mine[cid]


def present(owner: str, *, now: float | None = None) -> bool:
    """Whether some client of `owner` had the app on screen just now."""
    now = time.time() if now is None else now
    with _lock:
        return any(v and now - at <= PRESENT_S for v, at in _seen.get(owner, {}).values())


def _snippet(text: str, limit: int = 110) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _log_rows(data: object) -> list[dict]:
    rows = data.get("sent") if isinstance(data, dict) else None
    return [r for r in rows or () if isinstance(r, dict) and r.get("id")]


def history(path: Path) -> list[dict]:
    """What this account was pushed, newest first (`log`)."""
    return _log_rows(userstore.read(path.with_name(LOG_FILE)))[::-1]


def log(path: Path, message: dict, *, topic: str, devices: int, took: int) -> None:
    """Keep one push in the account's log. The bucket's copy is merged in
    first, as `journal._merged` does: a cron in another process may have
    logged since this one restored the file. Never raises."""
    target = path.with_name(LOG_FILE)
    with obs.swallow("push.log"), userstore.lock(target):
        mine = _log_rows(userstore.read(target))
        try:
            raw = storage.read(target)
            theirs = _log_rows(json.loads(raw) if raw else {})
        except Exception:  # noqa: BLE001 — the local log still gets the line
            theirs = []
        at = time.time()
        seed = f"{at}:{topic}:{os.getpid()}".encode()
        row = {"id": hashlib.sha256(seed).hexdigest()[:12],
               "at": round(at), "topic": topic[:32],
               "title": str(message.get("title") or "")[:120],
               "body": str(message.get("body") or "")[:300],
               "url": str(message.get("url") or "")[:200],
               "devices": devices, "took": took}
        known = {r["id"] for r in mine}
        rows = mine + [r for r in theirs if r["id"] not in known] + [row]
        rows.sort(key=lambda r: float(r.get("at") or 0))
        userstore.write(target, {"sent": rows[-LOG_ROWS:]}, indent=1)


def send_all(path: Path, message: dict, *, topic: str = "") -> int:
    """Push one message to every device of an account; how many took it.

    For the crons: the message is written once, in the account's language,
    rather than per device. A device that fails is skipped, not retried.
    """
    if not configured():
        return 0
    took = 0
    rows = list(_live(path).values())
    for row in rows:
        with obs.swallow("push.send"):
            took += 200 <= send(path, row, message, topic=topic) < 300
    if rows:
        log(path, message, topic=topic, devices=len(rows), took=took)
    return took


def answer_ready(path: Path, owner: str, *, thread: str, question: str,
                 lang: str | None = None, ok: bool = True) -> int:
    """After a run: push "your answer is ready" unless the reader is looking —
    or, not `ok`, that the question could not be answered.

    In `lang`, the account's language; on "auto" (None), each device's."""
    if not configured() or present(owner):
        return 0
    from stocks.i18n import translate

    took = 0
    message: dict = {}
    rows = list(_live(path).values())
    for row in rows:
        said = lang or row.get("lang") or "en"
        message = {
            "title": translate("notify.push_answer_title" if ok
                               else "notify.push_unanswered_title", said),
            "body": _snippet(question),
            "url": f"/?thread={quote(thread, safe='')}",
            "tag": f"answer-{thread}",
        }
        with obs.swallow("push.send"):
            took += 200 <= send(path, row, message, topic=thread) < 300
    if rows:
        log(path, message, topic="answer", devices=len(rows), took=took)
    return took
