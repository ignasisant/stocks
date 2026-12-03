"""Structured logging (stocks.obs): payload shape, context, timing."""

from __future__ import annotations

import json
import logging
import warnings

import pytest

from stocks import obs


@pytest.fixture
def cloud_lines(monkeypatch) -> list[dict]:
    """Capture what the Cloud Run formatter would write, as parsed JSON."""
    written: list[dict] = []

    class Sink(logging.Handler):
        def emit(self, record):
            written.append(json.loads(obs.CloudLoggingFormatter().format(record)))

    monkeypatch.setattr(obs, "_ctx", type(obs._ctx)("test_ctx", default=None))
    logger = obs.log
    sink = Sink()
    logger.addHandler(sink)
    logger.setLevel(logging.DEBUG)
    old_propagate, logger.propagate = logger.propagate, False
    yield written
    logger.removeHandler(sink)
    logger.propagate = old_propagate


def test_event_lands_in_json_payload(cloud_lines):
    obs.event("chat.answered", provider="free", chars=120)
    (line,) = cloud_lines
    assert line["severity"] == "INFO"
    assert line["message"] == "chat.answered"
    assert line["event"] == "chat.answered"
    assert line["provider"] == "free"
    assert line["chars"] == 120


def test_bound_context_rides_every_record(cloud_lines):
    obs.bind(user="u_0123456789ab", session="s_1")
    obs.event("one")
    obs.event("two", page="Cartera")
    assert [ln["user"] for ln in cloud_lines] == ["u_0123456789ab"] * 2
    assert cloud_lines[1]["page"] == "Cartera"
    obs.unbind("session")
    obs.event("three")
    assert "session" not in cloud_lines[2]


def test_context_manager_restores_previous_fields(cloud_lines):
    obs.bind(user="u_1")
    with obs.context(page="Ticker"):
        obs.event("inside")
    obs.event("outside")
    assert cloud_lines[0]["page"] == "Ticker"
    assert "page" not in cloud_lines[1]


def test_bind_ignores_none_so_optional_fields_stay_absent(cloud_lines):
    obs.bind(user="u_1", revision=None)
    obs.event("e")
    assert "revision" not in cloud_lines[0]


def test_timed_records_duration_and_ok(cloud_lines):
    with obs.timed("page.render", page="Home") as extra:
        extra["rows"] = 7
    (line,) = cloud_lines
    assert line["ok"] is True
    assert line["rows"] == 7
    assert isinstance(line["duration_ms"], int)


def test_timed_logs_and_reraises_on_failure(cloud_lines):
    with pytest.raises(ValueError):
        with obs.timed("page.render"):
            raise ValueError("boom")
    (line,) = cloud_lines
    assert line["severity"] == "ERROR"
    assert line["ok"] is False
    assert line["error_type"] == "ValueError"
    # Error Reporting groups on the inline traceback, not the separate field.
    assert "ValueError: boom" in line["message"]
    assert line["@type"].endswith("ReportedErrorEvent")


def test_passthrough_exceptions_are_not_errors(cloud_lines):
    class Stop(BaseException):
        pass

    with pytest.raises(Stop):
        with obs.timed("page.render", passthrough=(Stop,)):
            raise Stop()
    (line,) = cloud_lines
    assert line["severity"] == "INFO"
    assert line["ok"] is True
    assert line["stopped"] is True


def test_swallow_logs_a_warning_without_reraising(cloud_lines):
    with obs.swallow("logo.mirror", ticker="AAPL"):
        raise KeyError("missing")
    (line,) = cloud_lines
    assert line["severity"] == "WARNING"
    assert line["ticker"] == "AAPL"
    assert line["error_type"] == "KeyError"
    # A degraded optional path must not open an Error Reporting group.
    assert "@type" not in line


def test_unserializable_values_do_not_lose_the_line(cloud_lines):
    obs.event("weird", path=object())
    assert cloud_lines[0]["event"] == "weird"


def test_setup_is_idempotent():
    obs.setup()
    obs.setup()
    handlers = [h for h in logging.getLogger().handlers if h.get_name() == "stocks-obs"]
    assert len(handlers) == 1


def test_yfinance_misses_are_warnings_and_its_blank_lines_are_dropped():
    # yfinance logs every symbol Yahoo has no data for at ERROR; in prod that
    # was most of `stocks logs errors` and hid the app's own failures.
    obs.setup(force=True)
    seen: list[logging.LogRecord] = []

    class Sink(logging.Handler):
        def emit(self, record):
            seen.append(record)

    yf_log = logging.getLogger("yfinance")
    # Another test (or yfinance itself) may have raised the logger's level or
    # disabled it; this one is about the filter, so hear everything.
    level, disabled = yf_log.level, yf_log.disabled
    yf_log.setLevel(logging.DEBUG)
    yf_log.disabled = False
    sink = Sink()
    yf_log.addHandler(sink)
    try:
        yf_log.error("$ORGN: possibly delisted; no price data found  (period=5y)")
        yf_log.error("")
        yf_log.critical("still not ours to page on")
    finally:
        yf_log.removeHandler(sink)
        yf_log.setLevel(level)
        yf_log.disabled = disabled
    assert [(r.levelname, r.getMessage()) for r in seen] == [
        ("WARNING", "$ORGN: possibly delisted; no price data found  (period=5y)"),
        ("WARNING", "still not ours to page on"),
    ]
    obs.setup(force=True)
    assert sum(isinstance(f, obs._YahooMissIsNotAnError) for f in yf_log.filters) == 1


def test_pandas_removal_notices_from_yfinance_stay_off_the_log():
    # pandas 3.1 warns on every yfinance history call (inplace=...); in prod
    # that was 1245 py.warnings lines a day. The app's own warnings still log.
    from pandas.errors import Pandas4Warning

    seen: list[str] = []

    class Sink(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    py_warnings = logging.getLogger("py.warnings")
    sink = Sink()
    py_warnings.addHandler(sink)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            # pytest swaps showwarning per test; re-latch logging's capture.
            logging.captureWarnings(False)
            obs.setup(force=True)
            # What `import yfinance` does, lazily, after setup(): its filter
            # goes in front of anything setup() could install.
            warnings.filterwarnings("default", category=DeprecationWarning,
                                    module="^yfinance")
            site = "/app/.venv/lib/python3.12/site-packages"
            for module, path in (
                ("yfinance.utils", f"{site}/yfinance/utils.py"),
                ("stocks.portfolio", "/app/src/stocks/portfolio/__init__.py"),
            ):
                warnings.warn_explicit(
                    "The 'inplace' keyword is deprecated", Pandas4Warning, path, 1,
                    module=module,
                )
            logging.captureWarnings(False)
    finally:
        py_warnings.removeHandler(sink)
    assert len(seen) == 1 and seen[0].startswith("/app/src/stocks/portfolio/")


def test_the_api_process_configures_logging_at_boot(monkeypatch):
    """The React shell leaves the API as the only process serving pages. Without
    `setup` there every event went out through logging's last resort: bare
    text, fields lost, and yfinance's misses back at ERROR."""
    import asyncio
    import importlib

    # The module, not the FastAPI instance the package re-exports as `app`.
    api_app = importlib.import_module("stocks.api.app")

    calls: list[str] = []
    monkeypatch.setattr(api_app.obs, "setup", lambda *a, **k: calls.append("obs"))
    monkeypatch.setattr(api_app.guestbook, "provision", lambda: calls.append("guest"))
    monkeypatch.setattr(api_app.warm, "start", lambda: calls.append("warm"))

    async def boot():
        async with api_app._lifespan(api_app.app):
            pass

    asyncio.run(boot())
    assert calls[0] == "obs"


def test_yahoo_misses_stay_off_the_log_but_still_reach_fetch():
    """yfinance's per-symbol misses are dropped at the handler, after the
    logger's filters ran — `fetch._DownloadFailures` still reads them."""
    from stocks.data import fetch

    keep = obs._YahooMissIsNotNews()

    def record(name, msg):
        return logging.LogRecord(name, logging.WARNING, __file__, 1, msg, None, None)

    for msg in (
        "$ORGN: No data found, symbol may be delisted",
        "$ORGN: possibly delisted; no timezone found",
        "\n3 Failed downloads:",
        "['CHILLGUY-EUR', 'METIS-EUR']: No data found, symbol may be delisted",
        'HTTP Error 404: {"quoteSummary":{"result":null,"error":{"code":"Not Found"}}}',
    ):
        assert not keep.filter(record("yfinance", msg)), msg
    assert keep.filter(record("yfinance", "Too Many Requests. Rate limited."))
    assert keep.filter(record("stocks", "No data found"))

    sink: dict[str, str] = {}
    fetch._download_log.sink = sink
    try:
        logging.getLogger("yfinance").warning(
            "['METIS-EUR']: No data found, symbol may be delisted")
    finally:
        fetch._download_log.sink = None
    assert "METIS-EUR" in sink


def test_a_workbook_without_a_default_style_stays_off_the_log():
    seen: list[str] = []

    class Sink(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    py_warnings = logging.getLogger("py.warnings")
    sink = Sink()
    py_warnings.addHandler(sink)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            logging.captureWarnings(False)
            obs.setup(force=True)
            site = "/app/.venv/lib/python3.12/site-packages"
            warnings.warn_explicit(
                "Workbook contains no default style, apply openpyxl's default",
                UserWarning, f"{site}/openpyxl/styles/stylesheet.py", 237,
            )
            warnings.warn_explicit(
                "something of ours", UserWarning, "/app/src/stocks/x.py", 1,
            )
            logging.captureWarnings(False)
    finally:
        py_warnings.removeHandler(sink)
    assert len(seen) == 1 and seen[0].startswith("/app/src/stocks/x.py")


def test_an_empty_page_is_not_an_error_from_trafilatura():
    obs.setup(force=True)
    assert not logging.getLogger("trafilatura.utils").isEnabledFor(logging.ERROR)


def test_sdk_http_clients_log_quietly():
    obs.setup(force=True)
    for name in ("httpx2", "primp", "google_genai"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING


def test_expected_failures_are_warnings_without_a_stack(cloud_lines):
    """Prod: `prices.held_download` logged ERROR (and paged) each time Yahoo
    throttled the egress IP, a refusal `retry` had already reported."""

    class Throttled(Exception):
        pass

    with pytest.raises(Throttled):
        with obs.timed("prices.held_download", expected=(Throttled,)):
            raise Throttled("Too Many Requests")
    (line,) = cloud_lines
    assert line["severity"] == "WARNING"
    assert line["ok"] is False
    assert line["error_type"] == "Throttled"
    assert "ReportedErrorEvent" not in line.get("@type", "")


def test_a_background_thread_that_dies_leaves_an_error_line(monkeypatch):
    """A daemon thread's exception used to reach stderr as bare text only:
    no severity, no event, invisible to the error alert."""
    import threading

    monkeypatch.setattr(threading, "excepthook", threading.__excepthook__)
    obs.setup(force=True)
    assert threading.excepthook is obs._thread_crashed
    seen: list[logging.LogRecord] = []

    class Sink(logging.Handler):
        def emit(self, record):
            seen.append(record)

    sink = Sink(level=logging.DEBUG)
    logging.getLogger().addHandler(sink)
    try:
        def boom():
            raise RuntimeError("the warm loop fell over")

        worker = threading.Thread(target=boom, name="warm")
        worker.start()
        worker.join()
    finally:
        logging.getLogger().removeHandler(sink)
    crashed = [r for r in seen if getattr(r, "event", None) == "thread.crashed"]
    assert len(crashed) == 1
    record = crashed[0]
    assert record.levelno == logging.ERROR
    assert record.thread_name == "warm"
    assert record.exc_info and record.exc_info[0] is RuntimeError


def test_a_hook_someone_else_installed_is_left_alone(monkeypatch):
    import threading

    def theirs(args):
        return None

    monkeypatch.setattr(threading, "excepthook", theirs)
    obs.setup(force=True)
    assert threading.excepthook is theirs


def test_every_cloud_line_names_the_commit_it_came_from(monkeypatch):
    """A line read against the code that wrote it; a deploy shows as the
    first line with a new commit."""
    monkeypatch.setattr(obs, "COMMIT", "abc1234")
    monkeypatch.setattr(obs, "REVISION", "topstocks-00001-abc")
    record = logging.LogRecord("stocks", logging.INFO, __file__, 1, "x", None, None)
    line = json.loads(obs.CloudLoggingFormatter().format(record))
    assert line["commit"] == "abc1234"
    assert line["revision"] == "topstocks-00001-abc"


TRACE = "105445aa7843bc8bf206b12000100000"


def test_a_requests_lines_carry_its_trace_in_the_field_cloud_logging_groups_by(
    cloud_lines, monkeypatch
):
    """Every line a request writes names its trace in the field Logs Explorer
    nests under the platform's own request log, so one request reads as one."""
    monkeypatch.setattr(obs, "PROJECT", "topstocks-507209")
    with obs.context(trace=TRACE):
        obs.event("one")
        obs.warn("two")
    obs.event("outside")
    want = f"projects/topstocks-507209/traces/{TRACE}"
    assert [ln.get("logging.googleapis.com/trace") for ln in cloud_lines] == [
        want, want, None,
    ]
    assert "trace" not in cloud_lines[0]


@pytest.mark.parametrize(
    ("headers", "want"),
    [
        ({"traceparent": f"00-{TRACE}-00f067aa0ba902b7-01"}, TRACE),
        ({"x-cloud-trace-context": f"{TRACE}/1;o=1"}, TRACE),
        ({"x-cloud-trace-context": f"{TRACE.upper()}"}, TRACE),
    ],
)
def test_the_trace_id_is_the_one_cloud_run_sent(headers, want):
    assert obs.trace_id(headers) == want


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"x-cloud-trace-context": "not-a-trace/1"},
        {"x-cloud-trace-context": "0" * 32 + "/1"},
        {"traceparent": "00-" + "z" * 32 + "-00f067aa0ba902b7-01"},
        {"x-cloud-trace-context": "\n" + TRACE + "x"},
    ],
)
def test_without_a_valid_trace_a_request_gets_a_fresh_one(headers):
    """Never a caller's string in the log's grouping field: what is not 32 hex
    digits is replaced, so a request still groups, under its own id."""
    got = obs.trace_id(headers)
    assert len(got) == 32 and all(c in "0123456789abcdef" for c in got)
    assert got != obs.trace_id(headers)
