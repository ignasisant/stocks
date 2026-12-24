"""Turning a request into an account: which book, in which currency.

Which account depends on how the caller proved itself, and the difference is
the whole security model:

* **A session** names a verified address by itself. That address wins, and
  `?account=` may only repeat it — a signed-in browser must never be able to
  ask for somebody else's book by editing a query string.
* **A token** names nobody, so the caller has to say. Any token holder can
  therefore read every account, which is why the token is for the owner's own
  jobs and not for anyone else (see `api/security.py`).

Everything after that — the data directory, the bucket restore, the reporting
currency — is resolved from `stocks.accounts` and the account's own prefs.json,
the same way the web app resolves them.
"""

from __future__ import annotations

import shutil
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Response, status

from stocks import accounts
from stocks.accounts import UserPaths
from stocks.api.security import Who
from stocks.config import CURRENCIES

# Enough of an address check to keep a path traversal or a stray blank out of
# `slug()`. Real validation happened at the OIDC login that created the dir —
# for a token caller, an address this API has never seen simply has no
# directory and 404s; only a verified session may provision one.
_MAX_EMAIL = 254


def _valid(address: str) -> str:
    if "@" not in address or "/" in address or "\\" in address:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="account must be an email address",
        )
    return address


#: The 503 detail when the bucket round trip fails. An i18n key rather than a
#: sentence, like `chat.rate_limited`: the shell renders it in the reader's
#: language.
STORAGE_RESTORE_FAILED = "common.storage_restore_failed"


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=STORAGE_RESTORE_FAILED,
    )


def _resolve(email: str) -> UserPaths:
    paths = accounts.paths_for(email, accounts.configured_owner())
    existed = paths.root.exists()
    try:
        # seed=False: reading an account must not create one. Without it, a
        # token holder could call any address into existence by asking about it.
        accounts.restore_account(paths, seed=False)
    except accounts.StorageUnavailable as exc:
        raise _unavailable(exc) from exc
    if paths.db.exists() or paths.watchlist.exists():
        return paths
    # The restore had to mkdir before it could pull; nothing came back, so this
    # address has no book here. Leave no trace of the guess behind.
    if not existed and paths.root.is_dir() and not any(paths.root.iterdir()):
        shutil.rmtree(paths.root, ignore_errors=True)
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="unknown account"
    )


def _session_account(email: str) -> UserPaths:
    """The signed-in caller's account — provisioned if it does not exist yet.

    The difference from `_resolve` is the whole reason this is its own function:
    a verified session *is* a sign-in, the one act that is allowed to create an
    account. The OIDC callback provisions too, but not every session came
    through it — a cookie minted before this code shipped, a callback whose
    bucket round trip failed, a data dir wiped under a live session — and each
    of those used to answer "unknown account" forever, which the shell can only
    render as its offline screen. So the cookie path heals instead: the same
    `accounts.provision` + `stamp_login` the OIDC callback runs.

    A token or `?account=` caller never reaches this; they go through
    `_resolve`, which still refuses to call an address into existence.
    """
    from stocks import obs

    owner = accounts.configured_owner()
    try:
        paths = accounts.paths_for(email, owner)
        if paths.db.exists() or paths.watchlist.exists():
            # The common case, and the only disk touch beyond the stat: the
            # bucket restore is once per process inside `restore_account`, so
            # an account already on disk needs nothing more from it.
            accounts.restore_account(paths, seed=False)
            return paths
        paths, seeded = accounts.provision(email, owner)
    except accounts.StorageUnavailable as exc:
        raise _unavailable(exc) from exc

    # Only here, where an account was just (re)made — not on every request.
    # An ordinary read must not write: `/import/preview` promises it wakes no
    # bucket, and a daily `last_seen` stamp on "the first request of the day"
    # would break that promise for whichever request happened to be first.
    # Returning sessions are dated at the sign-in that made them (the OIDC
    # callback stamps too), which is the granularity `stocks users` reads.
    try:
        kind = accounts.stamp_login(paths, seeded=seeded, email=email)
    except Exception as exc:  # noqa: BLE001 — bookkeeping, not the answer
        obs.error("auth.stamp_failed", exc)
    else:
        # The callback normally owns this event; landing here means the account
        # was created by the self-healing path instead, and a signup that never
        # shows on the timeline is a signup lost.
        obs.event(f"auth.{kind}", user=accounts.slug(email), via="api")
    return paths


def resolve_account(email: str) -> UserPaths:
    """The account a bearer credential names — never created by asking.

    For callers outside this app's dependency graph: the MCP connector's
    tokens name a person the consent page saw signed in, but a token is not a
    sign-in, so it takes the `_resolve` road like `API_TOKEN` does.
    """
    return _resolve(email)


def account(
    caller: Who,
    email: Annotated[
        str | None,
        Query(
            alias="account",
            max_length=_MAX_EMAIL,
            description=(
                "Account to read. Required for a token caller; for a signed-in "
                "one it may only repeat the session's own address."
            ),
        ),
    ] = None,
) -> UserPaths:
    """FastAPI dependency: this request's account paths, or 4xx/503."""
    asked = _valid(email.strip().lower()) if email else None

    # First, deliberately: a guest must never reach the branch below that
    # reads `?account=`, whatever else falls through.
    if caller.kind == "guest":
        if asked:
            # 403 for the same reason a session gets one below: 404 would
            # answer a question this caller is not allowed to ask.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="a guest reads the shared demo book and nothing else",
            )
        # Not `_resolve`: there is no address to resolve, and the guest dir is
        # provisioned at boot (`api.guestbook`), never by a request. So a guest
        # request performs no filesystem side effect at all — no mkdir, no
        # bucket round trip, no directory called into existence by a guess.
        return accounts.guest_paths()

    if caller.kind == "session":
        assert caller.email is not None  # a session always carries one
        if asked and asked != caller.email:
            # Not a 404: saying "that account does not exist here" would answer
            # a question this caller is not allowed to ask in the first place.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="a session may only read its own account",
            )
        return _session_account(caller.email)

    if caller.kind == "token":
        if not asked:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="account is required when authenticating with a token",
            )
        return _resolve(asked)

    # Unreachable, and that is the point: the next kind added to `Caller` fails
    # here loudly instead of inheriting whichever branch happened to be last.
    # That is exactly how "guest" would otherwise have become a token caller.
    raise AssertionError(f"unhandled caller kind: {caller.kind!r}")


Account = Annotated[UserPaths, Depends(account)]


def reporting_currency(paths: UserPaths, override: str | None = None) -> str:
    """The currency to reckon this account's money in.

    `?base=` wins when given, then the account's own preference, then EUR.
    Money is computed *in* the reporting currency (each leg at its own
    trade-date rate) rather than converted afterwards, so this has to be
    settled before the ledger is replayed, not after.
    """
    if override:
        code = override.strip().upper()
        if code not in CURRENCIES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"base must be one of {', '.join(CURRENCIES)}",
            )
        return code
    # A guest's `?base=` above is how it changes the question for the length
    # of one request; nothing stored speaks for it (`accounts.reporting_currency`).
    return accounts.reporting_currency(paths)


Base = Annotated[
    str | None,
    Query(description="Reporting currency; defaults to the account's preference."),
]


def writer(caller: Who, paths: Account) -> UserPaths:
    """FastAPI dependency: the account a write may land in, or 403.

    A session only. A bearer token names nobody — it says which account it
    wants and any holder can name any account — so a token that could write
    would be one leaked secret away from editing every book on the deployment.
    Reading under that rule is a decision already taken (see `api/security.py`);
    writing under it is not the same bet, and this is where the two part.

    The account itself still resolves through `account()`, so `?account=` keeps
    the one meaning it has for a session: it may repeat the signed-in address
    and nothing else.
    """
    if caller.kind == "guest":
        # Unreachable over HTTP: the one write a guest may reach is
        # `POST /v1/feedback`, which is declared against `Account` rather than
        # this and writes `data/feedback/` rather than a book. Every other write
        # is refused by the gate before this runs. Written anyway, because
        # `Writer` is what the whole write surface is declared against, and "the
        # API never writes the guest directory" must not depend on a list
        # staying right.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sign in to change anything",
        )
    if caller.kind != "session":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="writes require a signed-in session, not a token",
        )
    # A session reaches `_resolve(email)` -> `paths_for(slug(email))`, and
    # `slug()` appends a sha256 prefix, so no address can produce "_guest".
    # Asserted rather than assumed: this line is what would catch the day that
    # stops being true.
    assert paths.root != accounts.GUEST_DIR, "a session resolved to the guest dir"
    return paths


Writer = Annotated[UserPaths, Depends(writer)]


# ------------------------------------------------------------ chat bursts


def _burst(scope: str, *, max_events: int | None = None,
           window_s: float | None = None, detail: str = "chat.rate_limited"):
    """A `Writer` that also spends one event of this account's burst budget.

    The daily free cap is not enough on its own: an account with its own key
    has no cap at all, and every turn fans out into routing, searches and a
    model call — so a runaway client (or a pasted loop) has to hit a wall
    before the providers do. Keyed by the account's data dir (`chat::<data dir>`),
    so every door into one account spends one budget rather than one each.

    A dependency, not a check inside the handler: a refusal written in a body
    runs after body validation, and a turn is a streaming response whose status
    is fixed the moment it starts. This answers 429 before either.

    The budget rides on every answer as `X-RateLimit-Limit` / `-Remaining` /
    `-Reset` (seconds), so a client can slow down before it is refused; a
    route that returns its own `Response` (a stream, a zip) carries them only
    on the 429.
    """
    from stocks import ratelimit

    most = ratelimit.CHAT_MAX_TURNS if max_events is None else max_events
    window = ratelimit.CHAT_WINDOW_S if window_s is None else window_s

    def spend(paths: Writer, response: Response) -> UserPaths:
        key = f"{scope}::{paths.root}"
        allowed = ratelimit.allow(key, max_events=most, window_s=window)
        reset = max(1, ratelimit.retry_after(key, window_s=window))
        headers = {
            "X-RateLimit-Limit": str(most),
            "X-RateLimit-Remaining": str(
                ratelimit.remaining(key, max_events=most, window_s=window)),
            "X-RateLimit-Reset": str(reset),
        }
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                # The key the drawer already renders; the seconds ride in the
                # standard header rather than in a sentence.
                detail=detail,
                headers={"Retry-After": str(reset), **headers},
            )
        response.headers.update(headers)
        return paths

    return spend


# One question: typed, attached or regenerated — the three ways a turn starts.
ChatTurn = Annotated[UserPaths, Depends(_burst("chat"))]
# A voice note is its own budget. It spends the operator's transcription key
# rather than a turn, and counting it against `chat` would halve the allowance
# of everyone who speaks their questions: the note *and* the message it becomes.
VoiceNote = Annotated[UserPaths, Depends(_burst("voice"))]
# A pasted screenshot, read into words before its question is sent: its own
# budget for the voice note's reason. Three pictures and the question they
# came with would otherwise be four turns.
Screenshot = Annotated[UserPaths, Depends(_burst("screenshot"))]
# A PDF read into text to ask about (`chat/document.py`): no model call, but
# laying out its pages is this worker's CPU, and a client looping on it would
# take that from everyone else's requests.
ChatDocument = Annotated[UserPaths, Depends(_burst("document"))]
# A press on a surface the assistant drew — a what-if slider let go. Its own
# budget: it spends no model call, and a reader exploring a slider would
# otherwise wall their own next question.
SurfaceAction = Annotated[UserPaths, Depends(_burst("surface"))]
# A daily routine saved from Home's editor: each save plans the routine's
# fetches with a model call (`routine_plan`), so a client looping on it has to
# hit the same kind of wall a chat turn does — its own, not the chat's.
RoutineSave = Annotated[UserPaths, Depends(_burst("routine"))]
# A chat answer published by link (`web/shares.py`): no model call, but every
# one writes a public file, and a client looping on it would fill the bucket.
ShareWrite = Annotated[UserPaths, Depends(_burst("share"))]

# --------------------------------------------------------- per-account walls
# The rest of the API is held only by the per-client limit in front of it
# (`web/server.py`, 300 a minute), which a client behind a changing address
# walks around and which knows nothing of how much one call costs. These are
# the calls a loop would make expensive: each answers 429 well above anything
# a person does by hand.
_SLOW_DOWN = "too many requests for this account; retry after X-RateLimit-Reset"

# A statement read (and maybe mapped by a model) or its rows written: a broker
# file is read a few times while its doubts are settled, never thirty.
ImportWrite = Annotated[UserPaths, Depends(
    _burst("import", max_events=30, window_s=300, detail=_SLOW_DOWN))]
# The whole account zipped: every file it holds, read and compressed.
AccountExport = Annotated[UserPaths, Depends(
    _burst("export", max_events=6, window_s=3600, detail=_SLOW_DOWN))]
# The daily and Today cards written (a model call when one is due) and a
# sector's read: each has its own daily allowance of model calls, which an
# account with its own key does not, so the loop is held here too.
CardWrite = Annotated[UserPaths, Depends(
    _burst("card", max_events=20, window_s=300, detail=_SLOW_DOWN))]
VerdictWrite = Annotated[UserPaths, Depends(
    _burst("verdict", max_events=10, window_s=300, detail=_SLOW_DOWN))]
# A book shared with a named person (`api/routes/circle.py`): each new one
# sends the invited address a push or an email, so a client looping on it would
# be a way to mail strangers in the app's name.
CircleInvite = Annotated[UserPaths, Depends(
    _burst("circle", max_events=10, window_s=86400, detail=_SLOW_DOWN))]
# Opening an invitation link. The token is 192 random bits, so this is not
# what protects it; it only keeps a client from hammering the door.
LinkTry = Annotated[UserPaths, Depends(
    _burst("circle_link", max_events=30, window_s=3600, detail=_SLOW_DOWN))]
# A notification sent to the account's own device, from the Profile.
PushTest = Annotated[UserPaths, Depends(
    _burst("push_test", max_events=5, window_s=300, detail=_SLOW_DOWN))]
