"""Observability: structured logs that Cloud Logging can index and query.

Production runs on Cloud Run, which already ships every line the container
writes to stdout/stderr into Cloud Logging — but as free text, so the only way
to answer "which page is slow" or "how often does the free LLM chain fall
through" was to eyeball a wall of prints. This module turns those lines into
one JSON object per event, which Cloud Run parses into structured fields:

    {"severity": "INFO", "message": "page.render", "event": "page.render",
     "duration_ms": 812, "page": "Cartera", "user": "u_3f9a0c12be47"}

Anything under a top-level key lands in `jsonPayload.<key>`, so the query side
(``stocks logs``, see stocks.logs_query) can filter on it directly instead of
substring-matching prose.

Usage:

    from stocks import obs

    obs.setup()                                  # once, at process start
    obs.bind(user=..., page=...)                 # ambient fields for this run
    obs.event("chat.request", provider="claude") # a point-in-time fact
    with obs.timed("page.render", page=title):   # adds duration_ms + ok
        ...
    with obs.swallow("logo.mirror", ticker=t):   # log instead of silent pass
        ...

Local runs get a compact human line instead of JSON. Nothing here imports a
third-party package: the CLI, the workers and the dashboard all share one
setup.
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager

# Cloud Run sets these on every instance; their presence is how we tell prod
# from a laptop without a flag of our own.
SERVICE = os.getenv("K_SERVICE", "")
REVISION = os.getenv("K_REVISION", "")
# The git commit the image was built from; `scripts/deploy.sh` sets it, so a
# line can be read against the code that wrote it, and a deploy is the first
# line carrying a new one.
COMMIT = os.getenv("STOCKS_COMMIT", "")
IN_CLOUD_RUN = bool(SERVICE)
# The project a request's trace id belongs to (`scripts/deploy.sh` sets it).
# Cloud Logging files an app line under the platform's own request log only
# when `logging.googleapis.com/trace` names both.
PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")

log = logging.getLogger("stocks")

# Python level -> the severity strings Cloud Logging understands.
_SEVERITY = {
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO",
    logging.WARNING: "WARNING",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "CRITICAL",
}

# Error Reporting only groups an entry when it carries this @type and a message
# whose body is a real stack trace.
_ERROR_EVENT_TYPE = (
    "type.googleapis.com/google.devtools.clouderrorreporting.v1beta1.ReportedErrorEvent"
)

# Everything logging puts on a record by itself; whatever else a caller passed
# through `extra=` is ours to promote into the payload.
_STD_ATTRS = frozenset(
    """args asctime created exc_info exc_text filename funcName levelname levelno
    lineno module msecs message msg name pathname process processName
    relativeCreated stack_info taskName thread threadName""".split()
)

# Libraries that log a line per HTTP call or per retry; at INFO they bury the
# app's own events (and on Cloud Run, cost money to store).
# `httpx2` is the fork the LLM SDKs ship (a line per chat completion), `primp`
# the web search's client (a line per page), `google_genai` an "AFC is
# enabled" line per Gemini call.
_NOISY = ("botocore", "boto3", "s3transfer", "urllib3", "httpx", "httpx2",
          "httpcore", "primp", "google_genai", "matplotlib", "PIL", "asyncio",
          "watchdog", "peewee", "mcp")



class _YahooMissIsNotAnError(logging.Filter):
    """Demote yfinance's ERROR lines to WARNING, and drop its blank ones.

    yfinance logs every symbol Yahoo has no data for at ERROR — a delisted
    name the book once held, an ETF with no earnings calendar, a throttled
    bulk download — and prints an empty ERROR line before each batch report.
    Every caller already degrades on those, so at ERROR they were most of
    `stocks logs errors` and buried the app's own failures. The app logs its
    own event when a miss matters.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if not record.getMessage().strip():
            return False
        if record.levelno >= logging.ERROR:
            record.levelno, record.levelname = logging.WARNING, "WARNING"
        return True


_YAHOO_MISS = re.compile(
    r"No data found|possibly delisted|Failed downloads?:|"
    r"HTTP Error 404: .*\"Not Found\"",
    re.S,
)


class _YahooMissIsNotNews(logging.Filter):
    """Keep yfinance's per-symbol misses off the log.

    "$ORGN: No data found", the "N Failed downloads:" header, a 404 from the
    quote summary — one of each per download, for the same few names all day.
    `fetch` already turns them into `yahoo.unlisted`, once per name per window.
    On the handler, not the logger: the logger's filters run first, and
    `fetch._DownloadFailures` reads these very lines to learn which names Yahoo
    disowned.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return not (record.name.startswith("yfinance")
                    and _YAHOO_MISS.search(record.getMessage()))


# None rather than {} — a mutable ContextVar default is shared across every
# context that never set it, so one bind() would leak into all of them.
_ctx: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "stocks_obs_ctx", default=None
)
_configured = False


# ------------------------------------------------------------------ formatters


def _fields() -> dict:
    """The ambient context of the current thread/task (never None)."""
    return _ctx.get() or {}


def _extras(record: logging.LogRecord) -> dict:
    return {k: v for k, v in record.__dict__.items() if k not in _STD_ATTRS}


# ------------------------------------------------------------ whose line it is
# A line names its account by a keyed pseudonym, never by the slug: the slug
# spells the email out ("a_b_c_com_1f2e3d4c"), and lines travel further than
# the bucket does — the GitHub Actions crons print theirs in a public repo.
# The key derives from the app's cookie secret, so every process holding it
# (the service, the Cloud Run job, `stocks logs` on the owner's machine) names
# one account the same way and the funnels still count it once. A process
# without it (the Actions crons) names it with a key that dies with the
# process: its lines can be read, never joined to anyone.
IDENTITY_FIELDS = ("user", "account")
# What stands in for an account (`api.app._log_user`, `security.Caller.kind`,
# the cron roster's "owner") names nobody and stays as it is.
_NOT_AN_ACCOUNT = frozenset({"", "-", "?", "anon", "guest", "session", "token", "owner"})
_PSEUDONYM = re.compile(r"u_[0-9a-f]{12}")
_PROCESS_KEY = os.urandom(32)
_keys: dict[str, bytes] = {}


_reading_key = threading.local()


def _pseudonym_key() -> bytes:
    from stocks.secrets_env import secret

    # Reading the secrets file can log (an unreadable file warns), and that
    # line is formatted here too: the inner one names its account with the
    # process key rather than recursing.
    if getattr(_reading_key, "on", False):
        return _PROCESS_KEY
    _reading_key.on = True
    try:
        root = secret("AUTH_COOKIE_SECRET", "auth", "cookie_secret")
    finally:
        _reading_key.on = False
    if not root:
        return _PROCESS_KEY
    key = _keys.get(root)
    if key is None:
        key = hmac.new(root.encode(), b"stocks.obs.user/v1", hashlib.sha256).digest()
        _keys.clear()
        _keys[root] = key
    return key


def pseudonym(who: object) -> str:
    """How a log line names the account `who` (a slug, or an email).

    Stand-ins and names already pseudonymous pass through, so applying it
    twice — a line written before this existed, read back by `stocks logs` —
    lands on the same name as once.
    """
    text = str(who if who is not None else "")
    if text in _NOT_AN_ACCOUNT or _PSEUDONYM.fullmatch(text):
        return text
    if "@" in text:
        from stocks.accounts import slug

        text = slug(text)
    digest = hmac.new(_pseudonym_key(), text.encode(), hashlib.sha256).hexdigest()
    return f"u_{digest[:12]}"


def _named(fields: dict) -> dict:
    """`fields` with every account in it pseudonymous."""
    for name in IDENTITY_FIELDS:
        if name in fields:
            fields[name] = pseudonym(fields[name])
    return fields


class CloudLoggingFormatter(logging.Formatter):
    """One JSON object per line, in the shape Cloud Run's agent destructures."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        payload: dict = {
            "severity": _SEVERITY.get(record.levelno, record.levelname),
            "logger": record.name,
        }
        payload.update(_fields())
        payload.update(_extras(record))
        _named(payload)
        trace = payload.pop("trace", None)
        if trace:
            payload["logging.googleapis.com/trace"] = (
                f"projects/{PROJECT}/traces/{trace}" if PROJECT else trace
            )
        if record.exc_info:
            # Error Reporting parses the traceback out of `message`, so it has
            # to be inline; the separate field keeps it queryable on its own.
            trace = self.formatException(record.exc_info)
            payload["stack_trace"] = trace
            message = f"{message}\n{trace}"
            if record.levelno >= logging.ERROR:
                # Only real errors should open an Error Reporting group; a
                # swallowed-and-degraded path logs its trace at WARNING and
                # must not page anyone.
                payload["@type"] = _ERROR_EVENT_TYPE
        payload["message"] = message
        payload["logging.googleapis.com/sourceLocation"] = {
            "file": record.pathname,
            "line": str(record.lineno),
            "function": record.funcName,
        }
        if REVISION:
            payload["revision"] = REVISION
        if COMMIT:
            payload["commit"] = COMMIT
        # default=str so a stray Path/Decimal/datetime never costs us the line.
        return json.dumps(payload, default=str, ensure_ascii=False)


class PlainFormatter(logging.Formatter):
    """Human-readable dev output: `12:04:31 WARN stocks.llm msg k=v`."""

    def format(self, record: logging.LogRecord) -> str:
        fields = _named({**_fields(), **_extras(record)})
        fields.pop("event", None)  # already the message
        fields.pop("trace", None)  # one per request: noise on a terminal
        tail = " ".join(f"{k}={v}" for k, v in fields.items() if v not in (None, ""))
        line = (
            f"{self.formatTime(record, '%H:%M:%S')} {record.levelname[:5]:<5} "
            f"{record.name} {record.getMessage()}"
        )
        if tail:
            line = f"{line}  {tail}"
        if record.exc_info:
            line = f"{line}\n{self.formatException(record.exc_info)}"
        return line


# ----------------------------------------------------------------------- setup


_YFINANCE_PANDAS_NOTICE = re.compile(
    r"(^|[/\\])yfinance[/\\.][^:]*:\d+: Pandas4Warning: ")
# openpyxl's note on a workbook a broker exported without a default style
# (ClickTrade's): it reads the cells all the same.
_OPENPYXL_STYLE_NOTICE = re.compile(
    r"(^|[/\\])openpyxl[/\\]styles[/\\][^:]*:\d+: UserWarning: "
    r"Workbook contains no default style")


class _PandasNoticesFromYfinance(logging.Filter):
    """Drop pandas' future-removal notices raised from inside yfinance.

    They are yfinance's to fix, fire on every history download (×1245 a day
    after pandas 3.1) and buried the app's own warnings. Ours still log.
    On the `py.warnings` logger, not a `warnings` filter: importing yfinance
    puts its own `default` DeprecationWarning filter in front of ours, and the
    app imports it lazily, after `setup()` — prod logged ~1000 a day anyway.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not (_YFINANCE_PANDAS_NOTICE.search(message)
                    or _OPENPYXL_STYLE_NOTICE.search(message))


def setup(level: str | int | None = None, *, force: bool = False) -> None:
    """Install the root handler. Idempotent — safe to call more than once.

    Level comes from STOCKS_LOG_LEVEL (default INFO); set it to DEBUG on a
    revision to turn up detail without a code change.
    """
    global _configured
    if _configured and not force:
        return
    lvl = level or os.getenv("STOCKS_LOG_LEVEL", "INFO")
    if isinstance(lvl, str):
        lvl = getattr(logging, lvl.upper(), logging.INFO)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(CloudLoggingFormatter() if IN_CLOUD_RUN else PlainFormatter())
    handler.set_name("stocks-obs")
    handler.addFilter(_YahooMissIsNotNews())

    root = logging.getLogger()
    for h in list(root.handlers):
        if h.get_name() == "stocks-obs":
            root.removeHandler(h)
    root.addHandler(handler)
    root.setLevel(lvl)

    for name in _NOISY:
        logging.getLogger(name).setLevel(logging.WARNING)
    # trafilatura logs an empty page at ERROR (three lines per page, and the
    # ERROR alert with them); `chat_web._extract` already reads its None as
    # "nothing here" and falls back to lxml.
    logging.getLogger("trafilatura").setLevel(logging.CRITICAL)
    yf_log = logging.getLogger("yfinance")
    if not any(isinstance(f, _YahooMissIsNotAnError) for f in yf_log.filters):
        yf_log.addFilter(_YahooMissIsNotAnError())
    logging.captureWarnings(True)  # DeprecationWarning et al become log records
    py_warnings = logging.getLogger("py.warnings")
    if not any(isinstance(f, _PandasNoticesFromYfinance) for f in py_warnings.filters):
        py_warnings.addFilter(_PandasNoticesFromYfinance())
    if threading.excepthook is threading.__excepthook__:
        threading.excepthook = _thread_crashed
    _configured = True
    if IN_CLOUD_RUN:
        # One line per cold start — how you tell "the app is slow" from "the app
        # keeps restarting". Skipped locally, where it would only prepend noise
        # to every CLI command's output.
        event(
            "process.start",
            service=SERVICE,
            revision=REVISION or None,
            commit=COMMIT or None,
            python=sys.version.split()[0],
            pid=os.getpid(),
        )


def _thread_crashed(args: threading.ExceptHookArgs) -> None:
    """A background thread that dies, as an ERROR line with its stack.

    Python's own hook prints the trace to stderr as bare text: no severity,
    no event, nothing an alert or `stocks logs errors` would find. The warm
    loop, the quote board and a dozen other daemon threads would stop for
    good with only that to show for it. Installed by `setup` unless
    something else already replaced the default hook."""
    if args.exc_type is SystemExit:
        return
    thread = args.thread.name if args.thread is not None else None
    error("thread.crashed", args.exc_value, thread_name=thread)


# --------------------------------------------------------------------- context


def bind(**fields) -> None:
    """Merge ambient fields into every subsequent record on this thread/task."""
    _ctx.set({**_fields(), **{k: v for k, v in fields.items() if v is not None}})


def unbind(*names: str) -> None:
    _ctx.set({k: v for k, v in _fields().items() if k not in names})


def current() -> dict:
    """The fields bound right now (a copy)."""
    return dict(_fields())


@contextmanager
def context(**fields) -> Generator[None]:
    """Bind fields for the duration of a block, then restore what was there."""
    token = _ctx.set({**_fields(), **fields})
    try:
        yield
    finally:
        _ctx.reset(token)


def carried(target: Callable[[], None]) -> Callable[[], None]:
    """`target` run under the fields bound where it was handed over.

    A new thread starts with no context of its own, so a job spawned from a
    request or a schedule run would log without its `user` — the night's
    `llm.byok_to_free` came in unnamed (prod 2026-11-16..23). Only the log
    fields travel, not the caller's other contextvars.
    """
    fields = current()

    def run() -> None:
        with context(**fields):
            target()

    return run


def new_id() -> str:
    """Short opaque id for correlating the records of one session/request."""
    return uuid.uuid4().hex[:12]


# ---------------------------------------------------------------------- events


def event(name: str, *, level: int = logging.INFO, **fields) -> None:
    """Record one named fact. `name` is both the message and `jsonPayload.event`."""
    log.log(level, name, extra={"event": name, **fields})


_TRACE_ID = re.compile(r"[0-9a-f]{32}")


def trace_id(headers: Mapping[str, str]) -> str:
    """The trace a request belongs to, so every line it writes can be read as one.

    Cloud Run's front end sends it twice: `traceparent` (W3C,
    `00-<trace>-<span>-<flags>`) and `X-Cloud-Trace-Context`
    (`<trace>/<span>;o=1`). Anything else, or nothing (a laptop, a test), gets
    a fresh id: the lines still group, just under no platform request log.
    """
    parent = headers.get("traceparent", "").split("-")
    candidates = [parent[1] if len(parent) == 4 else ""]
    candidates.append(headers.get("x-cloud-trace-context", "").split("/", 1)[0])
    for value in candidates:
        value = value.strip().lower()
        if _TRACE_ID.fullmatch(value) and value.strip("0"):
            return value
    return uuid.uuid4().hex


def warn(name: str, **fields) -> None:
    event(name, level=logging.WARNING, **fields)


def access(*, route: str, method: str, status: int, duration_ms: int) -> None:
    """One `http.request` line: the API's access log, by route template.

    Not through `event`: this is plumbing under every call, and a test that
    stands in for `event` to read what a route reported should see only that."""
    log.info(
        "http.request",
        extra={
            "event": "http.request",
            "route": route,
            "method": method,
            "status": status,
            "duration_ms": duration_ms,
        },
    )


# (event, key) -> monotonic time it was last logged. A condition that holds for
# every request (a ticker Yahoo will never quote) is one fact, not one per page
# render: `warn_once` says it once per window per process.
_ONCE_WINDOW_S = 6 * 3600.0
_once: dict[tuple[str, object], float] = {}
_once_lock = threading.Lock()


def first_sighting(name: str, key: object = "") -> bool:
    """Whether `(name, key)` has not been seen in this process this window.

    Marks it seen. For a caller that logs one line for several keys at once.
    """
    now = time.monotonic()
    with _once_lock:
        last = _once.get((name, key))
        if last is not None and now - last < _ONCE_WINDOW_S:
            return False
        if len(_once) > 1024:
            for k in [k for k, at in _once.items() if now - at >= _ONCE_WINDOW_S]:
                del _once[k]
        _once[(name, key)] = now
    return True


def warn_once(name: str, key: object = "", **fields) -> bool:
    """`warn`, but at most once per `key` per window (6h) in this process.

    For persistent conditions re-derived on every request. Returns whether the
    line was written.
    """
    if not first_sighting(name, key):
        return False
    warn(name, **fields)
    return True


def error(name: str, exc: BaseException | None = None, **fields) -> None:
    """An error worth paging through later; `exc` attaches the stack trace."""
    log.error(name, exc_info=exc, extra={"event": name, **_exc_fields(exc), **fields})


def _exc_fields(exc: BaseException | None) -> dict:
    if exc is None:
        return {}
    return {"error_type": type(exc).__name__, "error": str(exc)[:500]}


@contextmanager
def timed(
    name: str,
    *,
    passthrough: tuple[type[BaseException], ...] = (),
    expected: tuple[type[BaseException], ...] = (),
    **fields,
) -> Generator[dict]:
    """Time a block and log it with `duration_ms` and `ok`.

    Yields a mutable dict: anything added to it inside the block joins the
    record (row counts, cache hits, the model that actually answered).
    Exceptions are logged as errors and re-raised — this measures, it does not
    swallow.

    `passthrough` names exception types that are control flow rather than
    failure (a block that stops early is a normal run): they are timed as
    successes and re-raised untouched.

    `expected` names failures that are the weather rather than a bug (Yahoo
    throttling Cloud Run's IP): logged as a failed WARNING, without the stack
    that would page the owner, and re-raised.
    """
    extra: dict = dict(fields)
    started = time.perf_counter()

    def ms() -> int:
        return round((time.perf_counter() - started) * 1000)

    try:
        yield extra
    except BaseException as exc:  # noqa: BLE001 — logged, then re-raised
        if passthrough and isinstance(exc, passthrough):
            log.info(name, extra={"event": name, "duration_ms": ms(), "ok": True,
                                  "stopped": True, **extra})
            raise
        if expected and isinstance(exc, expected):
            log.warning(name, extra={"event": name, "duration_ms": ms(), "ok": False,
                                     **_exc_fields(exc), **extra})
            raise
        log.error(
            name,
            exc_info=exc,
            extra={"event": name, "duration_ms": ms(), "ok": False,
                   **_exc_fields(exc), **extra},
        )
        raise
    else:
        log.info(name, extra={"event": name, "duration_ms": ms(), "ok": True, **extra})


@contextmanager
def swallow(name: str, *, level: int = logging.WARNING, **fields) -> Generator[dict]:
    """`except Exception: pass`, but the exception leaves a trace.

    For the genuinely optional paths (a logo mirror, a nice-to-have enrichment)
    where failing loudly would be worse than degrading. Everything else should
    use `timed` and let the error propagate.
    """
    extra: dict = dict(fields)
    try:
        yield extra
    except Exception as exc:  # noqa: BLE001 — that is the whole point
        log.log(
            level, name, exc_info=exc,
            extra={"event": name, "ok": False, **_exc_fields(exc), **extra},
        )
