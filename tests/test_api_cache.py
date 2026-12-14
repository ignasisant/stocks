"""`api.cache`: the memo the API loaders share, and its single-flight misses.

The shell opens a page as a dozen concurrent requests. On a cold process every
one of them misses the same key at the same moment, and a memo that only stores
results lets each compute its own — measured 2026-09-27 as nine bulk downloads
of one book (523 Yahoo requests for 76 distinct URLs) behind a single cold Home.
These pin that a miss is computed once and shared, exception included.
"""

from __future__ import annotations

import json
import pickle
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts, cache, loaders
from stocks.api.app import app
from stocks.portfolio import ledger
from stocks.portfolio.ledger import Transaction
from tests.patching import patch_loaders


def _together(fn, n: int, gate: threading.Event, *args):
    """Call `fn(*args)` from `n` threads at once, opening `gate` once every
    call is in — the shape of a page's requests landing on a cold key."""
    with ThreadPoolExecutor(n) as pool:
        futures = [pool.submit(fn, *args) for _ in range(n)]
        time.sleep(0.2)
        gate.set()
        return [f.result() for f in futures]


# ------------------------------------------------------------------ ttl_cache
def test_concurrent_misses_share_one_computation():
    calls: list[str] = []
    gate = threading.Event()

    @cache.ttl_cache(60.0)
    def slow(key: str):
        calls.append(key)
        gate.wait(timeout=5)
        return object()

    values = _together(slow, 8, gate, "book")
    assert calls == ["book"]
    assert all(v is values[0] for v in values)


def test_a_failed_flight_fails_its_waiters_once_and_the_next_call_retries():
    """A throttled download costs one attempt, not one per waiter — and the
    failure is not memoized, so the next request after it asks again."""
    calls: list[str] = []
    gate = threading.Event()

    @cache.ttl_cache(60.0)
    def flaky(key: str):
        calls.append(key)
        gate.wait(timeout=5)
        if len(calls) == 1:
            raise RuntimeError("throttled")
        return "priced"

    def attempt(key: str):
        try:
            return flaky(key)
        except RuntimeError as exc:
            return exc

    outcomes = _together(attempt, 8, gate, "book")
    assert calls == ["book"]
    assert all(isinstance(o, RuntimeError) for o in outcomes)
    assert len({id(o) for o in outcomes}) == 1, "one exception, shared"
    assert flaky("book") == "priced"
    assert calls == ["book", "book"]


def test_distinct_keys_do_not_wait_on_each_other():
    meet = threading.Barrier(2, timeout=2)

    @cache.ttl_cache(60.0)
    def slow(key: str):
        meet.wait()  # BrokenBarrierError if one key was queued behind the other
        return key

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(slow, ["a", "b"])) == ["a", "b"]


def test_a_just_expired_entry_is_served_stale_while_a_refresh_lands(monkeypatch):
    """Minute sixteen used to pay the whole download in-request. Now it gets
    the fifteen-minute-old figure at once and the refresh lands behind it."""
    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    calls: list[str] = []

    @cache.ttl_cache(10.0)
    def f(key: str):
        calls.append(key)
        return len(calls)

    assert f("x") == 1 and f("x") == 1
    clock[0] = 11.0  # past the ttl, inside the grace
    assert f("x") == 1  # the stale figure, at once
    for _ in range(300):  # ...and the refresh lands behind it
        if f("x") == 2:
            break
        time.sleep(0.01)
    assert f("x") == 2 and calls == ["x", "x"]
    clock[0] = 100.0  # past the grace too: a miss, computed in the request
    assert f("x") == 3
    f.cache_clear()
    assert f("x") == 4


def test_no_grace_means_a_strict_expiry(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    calls: list[str] = []

    @cache.ttl_cache(10.0, stale_s=0)
    def f(key: str):
        calls.append(key)
        return len(calls)

    assert f("x") == 1
    clock[0] = 11.0
    assert f("x") == 2


def test_a_failed_refresh_keeps_the_stale_entry(monkeypatch):
    """A throttled Yahoo behind a stale entry is an older number, never an
    empty card — and never an exception on the reader who happened to be
    the one whose request queued the refresh."""
    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    calls: list[str] = []
    tried = threading.Event()

    @cache.ttl_cache(10.0)
    def f(key: str):
        calls.append(key)
        if len(calls) > 1:
            tried.set()
            raise RuntimeError("throttled")
        return "priced"

    assert f("x") == "priced"
    clock[0] = 11.0
    assert f("x") == "priced"
    assert tried.wait(2)
    time.sleep(0.05)  # let that flight close
    assert f("x") == "priced"
    assert len(calls) >= 2


# --------------------------------------------------------------- _on_download
def test_a_stale_answer_past_its_quiet_window_says_how_old_it_is(monkeypatch):
    """A long grace answers last night's figure at once — and, past the quiet
    window, marks the request so the page says how old it is."""
    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    landed = threading.Event()

    @cache.ttl_cache(10.0, stale_s=1000.0, quiet_s=30.0)
    def f(key: str):
        if clock[0] > 0:
            landed.wait(2)
        return clock[0]

    def asked() -> tuple[float, dict]:
        holder: dict[str, float] = {}
        token = cache.STALE.set(holder)
        try:
            return f("x"), holder
        finally:
            cache.STALE.reset(token)

    assert asked() == (0.0, {})
    clock[0] = 20.0  # stale, still quiet: not old, but a refresh is on its way
    assert asked() == (0.0, {"refreshing": 1.0})
    landed.set()
    time.sleep(0.05)
    assert asked() == (20.0, {})  # landed: fresh, nothing to say
    clock[0] = 500.0  # long past ttl + quiet: answered at once, and marked
    landed.clear()
    value, holder = asked()
    # Old, not stale: nothing failed, so nothing may say the source is down.
    assert value == 20.0 and holder["old"] and holder["refreshing"]
    assert "since" not in holder
    landed.set()


def test_an_old_answer_after_a_failed_refresh_says_the_source_refused(monkeypatch):
    """Past the quiet window an answer is "updating" — until the refresh behind
    it fails; then the next one says the source is refusing, and the landing
    after that clears it."""
    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    refuse = [False]
    tried = threading.Event()

    @cache.ttl_cache(10.0, stale_s=1000.0, quiet_s=30.0)
    def f(key: str):
        try:
            if refuse[0]:
                raise RuntimeError("throttled")
            return clock[0]
        finally:
            tried.set()

    def asked() -> dict:
        holder: dict[str, float] = {}
        token = cache.STALE.set(holder)
        try:
            f("x")
            return holder
        finally:
            cache.STALE.reset(token)

    f("x")
    clock[0] = 500.0
    refuse[0] = True
    tried.clear()
    first = asked()
    assert "old" in first and "since" not in first
    assert tried.wait(2)
    time.sleep(0.05)  # let that flight close
    second = asked()
    assert "since" in second and "old" not in second
    assert tried.wait(2)
    time.sleep(0.05)
    refuse[0] = False
    tried.clear()
    asked()  # starts the refresh that works
    assert tried.wait(2)
    time.sleep(0.05)
    assert asked() == {}


def test_a_figure_built_from_an_old_one_settles_within_seconds(monkeypatch):
    """A book priced off last night's closes says "updating" on every request
    it answers — and is rebuilt after `SETTLE_S`, not after its own ttl, so
    the shell's re-ask a little later meets today's closes."""
    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    gate = threading.Event()
    gate.set()

    @cache.ttl_cache(10.0, stale_s=1000.0, quiet_s=30.0)
    def closes(key: str):
        gate.wait(2)
        return clock[0]

    @cache.ttl_cache(600.0)
    def book(key: str):
        return {"from": closes(key)}

    def asked() -> tuple[dict, dict]:
        holder: dict[str, float] = {}
        token = cache.STALE.set(holder)
        try:
            return book("x"), holder
        finally:
            cache.STALE.reset(token)

    closes("x")
    clock[0] = 500.0
    gate.clear()  # the closes' refresh is out
    value, holder = asked()
    assert value == {"from": 0.0} and "old" in holder
    clock[0] = 505.0
    value, holder = asked()  # the book's entry answers, and still says so
    assert value == {"from": 0.0} and "old" in holder
    gate.set()  # the closes land
    time.sleep(0.05)
    clock[0] = 500.0 + cache.SETTLE_S + 1
    value, holder = asked()  # past settling: answered, rebuilt behind
    assert "old" in holder and holder["refreshing"]
    time.sleep(0.05)
    value, holder = asked()
    assert value["from"] > 0.0 and holder == {}


def test_an_answer_from_the_grace_window_tells_the_shell_to_ask_again(monkeypatch):
    """`X-Data-Refreshing`: the response a refresh runs behind says so, the
    one after it lands does not."""
    from stocks.api.app import REFRESHING_HEADER, app

    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    landed = threading.Event()

    @cache.ttl_cache(10.0, stale_s=1000.0, quiet_s=30.0)
    def f(key: str):
        if clock[0] > 0:
            landed.wait(2)
        return clock[0]

    @app.get("/v1/_test_refreshing", include_in_schema=False)
    def route() -> dict[str, float]:
        return {"value": f("x")}

    try:
        client = TestClient(app)
        first = client.get("/v1/_test_refreshing")
        assert REFRESHING_HEADER.lower() not in first.headers
        clock[0] = 20.0
        served = client.get("/v1/_test_refreshing")
        assert served.json() == {"value": 0.0}
        assert served.headers[REFRESHING_HEADER] == "1"
        assert "x-data-stale-since" not in served.headers
        assert "x-data-updating-since" not in served.headers
        clock[0] = 20.0 + 500.0  # past the quiet window: old, not stale
        landed.set()
        time.sleep(0.05)
        landed.clear()
        old = client.get("/v1/_test_refreshing")
        assert old.headers["x-data-updating-since"]
        assert "x-data-stale-since" not in old.headers
        clock[0] = 20.0
        landed.set()
        time.sleep(0.05)
        after = client.get("/v1/_test_refreshing")
        assert after.json() == {"value": 20.0}
        assert REFRESHING_HEADER.lower() not in after.headers
    finally:
        landed.set()
        app.router.routes[:] = [
            r
            for r in app.router.routes
            if getattr(r, "path", "") != "/v1/_test_refreshing"
        ]


def test_a_background_refresh_is_announced_with_its_landing(monkeypatch):
    """`on_background` hears of every refresh that runs with no reader waiting
    on it — what `cpu_hold` keeps the instance's CPU for on Cloud Run."""
    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    heard: list[threading.Event] = []
    monkeypatch.setattr(cache, "on_background", heard.append)

    @cache.ttl_cache(10.0)
    def f(key: str):
        return clock[0]

    f("x")
    assert heard == []  # a miss computed in the request needs no hold
    clock[0] = 11.0
    f("x")
    assert len(heard) == 1 and heard[0].wait(2)


def test_frames_built_from_one_download_are_built_once(monkeypatch):
    closes = {"AAPL": None}
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: closes)
    calls: list[object] = []
    gate = threading.Event()

    @loaders._on_download
    def frame(db, mtime, base, got):
        calls.append(got)
        gate.wait(timeout=5)
        return object()

    values = _together(frame, 8, gate, "book.db", 1.0, "EUR")
    assert len(calls) == 1 and calls[0] is closes
    assert all(v is values[0] for v in values)
    # A new download is a new frame — the identity test is unchanged.
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: dict(closes))
    assert frame("book.db", 1.0, "EUR") is not values[0]
    assert len(calls) == 2


# ------------------------------------------------------------ the whole page
EMAIL = "reader@example.com"
_BOOK = (
    loaders.ledger_state,
    loaders.held_closes,
    loaders.positions_table,
    loaders.history,
    loaders.basket_values,
    loaders.quotes,
)


@pytest.fixture
def book(monkeypatch, tmp_path):
    """A two-name EUR book behind a token caller, with every memo cold."""
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n")
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    ledger.add_many(
        [
            Transaction("2024-01-02", "AAPL", "buy", 10, 100.0, "EUR", 1.0),
            Transaction("2024-02-01", "MSFT", "buy", 5, 200.0, "EUR", 1.0),
        ],
        path=paths.db,
    )
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    monkeypatch.setenv("API_TOKEN", "t")
    for fn in _BOOK:
        fn.cache_clear()
    yield paths
    for fn in _BOOK:
        fn.cache_clear()


def test_one_cold_home_is_one_bulk_download(book, monkeypatch):
    """Eight requests that all price the book, at once, on a cold process:
    one `load_closes`, every response complete."""
    downloads: list[tuple[str, ...]] = []
    gate = threading.Event()
    days = pd.bdate_range("2024-01-02", periods=400)
    price = {"AAPL": 100.0, "MSFT": 200.0}

    def download(tickers, period="1y", interval="1d", auto_adjust=True, budget=60.0, **_):
        downloads.append(tuple(tickers))
        gate.wait(timeout=10)
        return {
            t: pd.DataFrame({"Close": price[t], "Adj Close": price[t]}, index=days)
            for t in tickers
        }

    monkeypatch.setattr("stocks.data.fetch.fetch_many", download)
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})
    client = TestClient(app)
    paths = [
        "/v1/portfolio/summary",
        "/v1/portfolio/performance",
        "/v1/portfolio/positions",
        "/v1/portfolio/history",
        "/v1/portfolio/monthly",
        "/v1/movers?window=day",
        "/v1/movers?window=week",
        "/v1/movers?window=month",
    ]

    def get(path: str):
        joiner = "&" if "?" in path else "?"
        return client.get(
            f"{path}{joiner}account={EMAIL}", headers={"Authorization": "Bearer t"}
        )

    with ThreadPoolExecutor(len(paths)) as pool:
        futures = [pool.submit(get, p) for p in paths]
        time.sleep(0.3)
        gate.set()
        responses = [f.result() for f in futures]
    assert [r.status_code for r in responses] == [200] * len(paths), [
        r.text[:120] for r in responses
    ]
    assert downloads == [("AAPL", "MSFT")]


# ------------------------------------------------------------------ the disk
def _persisted(name: str, calls: list[str], refuse: list[bool]):
    """A fresh memo instance over `name` — what a new process would build."""

    @cache.ttl_cache(10.0, persist=name, keep_s=3600.0)
    def f(key: str):
        calls.append(key)
        if refuse[0]:
            raise RuntimeError("throttled")
        return {"n": len(calls)}

    return f


def _clocks(monkeypatch, start: float) -> list[float]:
    clock = [start]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cache.time, "time", lambda: clock[0])
    return clock


def test_a_persisted_entry_comes_back_in_a_new_process():
    calls: list[str] = []
    first = _persisted("t_persist", calls, [False])
    assert first("x") == {"n": 1}
    assert list((cache.MEMO_DIR / "t_persist").glob("*.pkl"))
    second = _persisted("t_persist", calls, [False])  # a new process: empty store
    assert second("x") == {"n": 1}
    assert calls == ["x"]


def test_the_fetch_is_tried_first_and_the_old_entry_stands_in_only_when_it_fails(
    monkeypatch,
):
    clock = _clocks(monkeypatch, 1000.0)
    calls: list[str] = []
    refuse = [False]
    f = _persisted("t_salvage", calls, refuse)
    holder: dict[str, float] = {}
    token = cache.STALE.set(holder)
    try:
        assert f("x") == {"n": 1}
        clock[0] += 100  # past the ttl and its grace: a miss, computed in-request
        refuse[0] = True
        assert f("x") == {"n": 1}  # tried, refused, the old figure — and marked
        assert calls == ["x", "x"] and holder["since"] == 1000.0
        holder.clear()
        refuse[0] = False
        clock[0] += 1
        assert f("x") == {"n": 3}  # the source answers: the new figure, no mark
        assert "since" not in holder
        clock[0] += 3601  # beyond `keep_s`: the failure surfaces
        refuse[0] = True
        with pytest.raises(RuntimeError):
            f("x")
    finally:
        cache.STALE.reset(token)


def test_a_new_process_with_a_refusing_source_answers_from_disk(monkeypatch):
    clock = _clocks(monkeypatch, 1000.0)
    calls: list[str] = []
    _persisted("t_restart", calls, [False])("x")
    clock[0] += 100
    second = _persisted("t_restart", calls, [True])
    holder: dict[str, float] = {}
    token = cache.STALE.set(holder)
    try:
        assert second("x") == {"n": 1}
    finally:
        cache.STALE.reset(token)
    assert calls == ["x", "x"] and holder["since"] == 1000.0


def test_a_figure_built_from_a_salvaged_one_marks_every_request_it_answers(
    monkeypatch,
):
    """`held_closes` is computed from `_held_frames`; when the frames were
    salvaged, the closes — and everything priced off them, on every later
    request — are as old as the frames."""
    clock = _clocks(monkeypatch, 1000.0)
    calls: list[str] = []
    refuse = [False]
    frames = _persisted("t_frames", calls, refuse)

    @cache.ttl_cache(10.0)
    def closes(key: str):
        return {"from": frames(key)["n"]}

    closes("x")
    clock[0] += 100
    refuse[0] = True
    marks: list[float | None] = []
    for _ in range(3):  # the first computes `closes`; the next two hit it
        holder: dict[str, float] = {}
        token = cache.STALE.set(holder)
        try:
            assert closes("x") == {"from": 1}
        finally:
            cache.STALE.reset(token)
        marks.append(holder.get("since"))
    assert marks == [1000.0, 1000.0, 1000.0]


def test_clearing_makes_the_disk_copy_a_fallback_and_nothing_more():
    """A forced refresh must fetch — and must not, during a throttle, turn
    the last good figures into nothing."""
    calls: list[str] = []
    refuse = [False]
    first = _persisted("t_clear", calls, refuse)
    first("x")
    first.cache_clear(expire=False)  # memory only — what a restart loses
    assert first("x") == {"n": 1} and calls == ["x"]
    first.cache_clear()  # a forced refresh: the copy may not answer a read...
    assert first("x") == {"n": 2}
    first.cache_clear()
    refuse[0] = True  # ...but still stands in for a refused fetch
    holder: dict[str, float] = {}
    token = cache.STALE.set(holder)
    try:
        assert first("x") == {"n": 2}
    finally:
        cache.STALE.reset(token)
    assert calls == ["x", "x", "x"] and "since" in holder


def test_a_throttled_source_answers_with_the_last_good_prices_and_says_so(
    book, monkeypatch
):
    """The book was priced once. A new process meets a throttled Yahoo: the
    positions still carry values, and the response says how old they are —
    "updating" while the refresh behind it is out, and once that refresh is
    refused, the next one says the source is not answering."""
    from yfinance.exceptions import YFRateLimitError

    days = pd.bdate_range("2024-01-02", periods=400)
    price = {"AAPL": 100.0, "MSFT": 200.0}
    refuse = [False]
    # The refusal waits for the first answer to be out: refused at once, it
    # can land inside that same request and turn its mark before it is read.
    answered = threading.Event()

    def download(tickers, period="1y", interval="1d", auto_adjust=True, budget=60.0, **_):
        if refuse[0]:
            answered.wait(5)
            raise YFRateLimitError()
        return {
            t: pd.DataFrame({"Close": price[t], "Adj Close": price[t]}, index=days)
            for t in tickers
        }

    monkeypatch.setattr("stocks.data.fetch.fetch_many", download)
    # A refresh within the day asks spark for the tail, not chart.
    monkeypatch.setattr(
        "stocks.data.fetch.fetch_tail", lambda tickers, **_: download(tickers)
    )
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})
    client = TestClient(app)
    headers = {"Authorization": "Bearer t"}
    priced = client.get(f"/v1/portfolio/positions?account={EMAIL}", headers=headers)
    assert priced.status_code == 200 and "x-data-stale-since" not in priced.headers

    clock = _clocks(monkeypatch, time.time())
    loaders.held_closes.cache_clear(expire=False)  # the restart
    clock[0] += 3600  # an hour later, past the grace
    refuse[0] = True  # ...and Yahoo says no
    again = client.get(f"/v1/portfolio/positions?account={EMAIL}", headers=headers)
    assert again.status_code == 200
    assert again.json()["positions"] == priced.json()["positions"]
    assert again.headers["x-data-updating-since"]
    assert "x-data-stale-since" not in again.headers
    answered.set()
    deadline = time.time() + 5
    while not cache._refused and time.time() < deadline:
        time.sleep(0.02)
    movers = client.get(f"/v1/movers?window=day&account={EMAIL}", headers=headers)
    assert movers.status_code == 200
    assert movers.headers["x-data-stale-since"] == again.headers["x-data-updating-since"]


# ------------------------------------------------------------- memory bounds
class _Frame:
    """A stand-in for a book's frames: something a weakref can watch go."""


def test_an_entry_past_its_grace_goes_at_the_next_landing(monkeypatch):
    """Keys carry the ledger's mtime, so an edit strands the book's old
    entries where nobody will ask again. They used to stay until enough new
    keys pushed them past the cap; now the next landing sweeps them."""
    import gc
    import weakref

    clock = [0.0]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])

    @cache.ttl_cache(10.0, stale_s=5.0, max_entries=32)
    def frames(db: str, mtime: float):
        return _Frame()

    old = weakref.ref(frames("book", 1.0))
    clock[0] = 14.0  # past the ttl, inside the grace: still able to answer
    frames("other", 1.0)
    gc.collect()
    assert old() is not None
    clock[0] = 16.0  # past ttl + grace: dead weight
    frames("book", 2.0)  # the edit that stranded it
    gc.collect()
    assert old() is None


def test_disk_max_caps_a_memo_directory(monkeypatch):
    clock = _clocks(monkeypatch, 1000.0)

    @cache.ttl_cache(10.0, persist="t_cap", disk_max=2)
    def f(key: str):
        return key

    for key in ("a", "b", "c"):
        clock[0] += 1
        f(key)
    assert len(list((cache.MEMO_DIR / "t_cap").glob("*.pkl"))) == 2



def test_a_trim_skips_a_file_another_trim_removed(monkeypatch, tmp_path):
    """Two writers trim one directory at once; the file the other already
    unlinked must not raise out of the write that is trimming."""
    for name in ("a", "b", "c"):
        (tmp_path / f"{name}.pkl").write_bytes(b"x")
    real_glob = Path.glob

    def glob(self, pattern):
        yield tmp_path / "gone.pkl"  # listed, then unlinked by the other trim
        yield from real_glob(self, pattern)

    monkeypatch.setattr(Path, "glob", glob)
    cache._trim(tmp_path, 2)
    assert len(list(real_glob(tmp_path, "*.pkl"))) == 2


def _sealed(blob) -> bytes:
    """A memo file as the app writes one: zlib'd pickle under its signature."""
    key, _ = cache._memo_key()
    return cache._seal(zlib.compress(pickle.dumps(blob)), key)


def test_entries_land_compressed_and_read_back(tmp_path):
    """Zlib'd on disk, signed, and read back."""
    days = pd.bdate_range("2020-01-01", periods=1500)
    prices = [round(100 + i * 0.01, 2) for i in range(1500)]
    value = {"AAPL": pd.Series(prices, index=days)}
    path = tmp_path / "m" / "e.pkl"
    cache.write_entry(path, (0.0, value, time.time()))
    assert len(path.read_bytes()) < len(pickle.dumps(value)) / 2
    entry = cache.read_entry(path, 0.0)
    assert entry is not None and entry[1]["AAPL"].equals(value["AAPL"])


def test_a_restore_from_the_bucket_does_not_grow_the_directory_back(
    monkeypatch, cookie_secret
):
    """The bucket keeps every copy ever written; restoring them one miss at a
    time must not refill a directory the cap emptied."""
    from stocks import storage

    clock = _clocks(monkeypatch, 1000.0)

    @cache.ttl_cache(10.0, persist="t_restore", disk_max=2)
    def f(key: str):
        return key

    f("a")
    f("b")

    def restore(path):
        blob = {"wall": clock[0], "value": "from-bucket", "since": None}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_sealed(blob))
        return True

    monkeypatch.setattr(storage, "restore", restore)
    assert f("c") == "from-bucket"
    assert len(list((cache.MEMO_DIR / "t_restore").glob("*.pkl"))) == 2


# --------------------------------------------------- what the bucket may hand us
class _Payload:
    """Unpickling this runs code: what a hostile bucket object would carry."""

    ran: list[str] = []

    def __reduce__(self):
        return (_Payload.ran.append, ("pwned",))


def _plant(monkeypatch, raw: bytes) -> None:
    from stocks import storage

    def restore(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return True

    monkeypatch.setattr(storage, "restore", restore)


def _hostile_blob():
    return {"wall": time.time(), "value": _Payload(), "since": None}


@pytest.mark.parametrize(
    "shape",
    ["bare pickle", "zlib pickle", "forged signature", "tampered body"],
)
def test_a_bucket_file_not_signed_by_the_app_is_never_unpickled(
    tmp_path, monkeypatch, cookie_secret, shape
):
    """Anyone holding the bucket's write key (every cron job does) could leave
    a pickle there; reading it back must not run it."""
    _Payload.ran.clear()
    genuine = {"wall": time.time(), "value": 1, "since": None}
    body = zlib.compress(pickle.dumps(_hostile_blob()))
    raw = {
        "bare pickle": pickle.dumps(_hostile_blob()),
        "zlib pickle": body,
        "forged signature": cache._seal(body, b"not-the-app-key" * 2),
        "tampered body": _sealed(genuine)[: cache._SEAL_LEN] + body,
    }[shape]
    _plant(monkeypatch, raw)
    path = tmp_path / "m" / "e.pkl"

    assert cache.read_entry(path, 0.0) is None
    assert _Payload.ran == []
    assert not path.exists()  # dropped, not retried


def test_a_process_without_the_app_secret_keeps_its_memo_off_the_bucket(
    tmp_path, monkeypatch
):
    """A cron job has the bucket's key but not the app's: what it writes could
    not be verified by the app, and would overwrite the app's copy."""
    from stocks import storage

    monkeypatch.delenv("AUTH_COOKIE_SECRET", raising=False)
    monkeypatch.setattr(cache, "secret", lambda *a, **k: "")
    calls: list[str] = []
    monkeypatch.setattr(storage, "persist", lambda p: calls.append(f"put {p.name}"))
    monkeypatch.setattr(storage, "restore", lambda p: calls.append(f"get {p.name}"))

    path = tmp_path / "m" / "e.pkl"
    cache.write_entry(path, (0.0, 7, time.time()))
    assert cache._mirror_flush()
    assert cache.read_entry(path, 0.0)[1] == 7  # still its own memo
    assert cache.read_entry(tmp_path / "m" / "other.pkl", 0.0) is None
    assert calls == []


# ------------------------------------------------------------- the mirror
def test_mirrors_go_through_one_uploader(monkeypatch, tmp_path, cookie_secret):
    """A refresh lands a dozen entries at once; a thread per upload overran
    the bucket client's connection pool. One worker, every path uploaded."""
    active, peak, seen = [0], [0], []
    lock = threading.Lock()

    def upload(path):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.005)
        with lock:
            active[0] -= 1
            # Only this test's: a refresh another test left running may land.
            if path.parent == tmp_path / "m":
                seen.append(path.name)

    monkeypatch.setattr(cache, "_mirror", upload)
    for i in range(20):
        cache.write_entry(tmp_path / "m" / f"{i}.pkl", (0.0, i, time.time()))
    assert cache._mirror_flush()
    assert peak[0] == 1
    assert sorted(seen) == sorted(f"{i}.pkl" for i in range(20))


def test_a_path_written_twice_while_queued_is_uploaded_once(
    monkeypatch, tmp_path, cookie_secret
):
    gate, seen = threading.Event(), []

    def upload(path):
        if path.parent != tmp_path / "m":
            return
        gate.wait(timeout=5)
        seen.append(path.name)

    monkeypatch.setattr(cache, "_mirror", upload)
    cache.write_entry(tmp_path / "m" / "busy.pkl", (0.0, 0, time.time()))
    time.sleep(0.05)  # the worker is now holding busy.pkl
    for _ in range(3):
        cache.write_entry(tmp_path / "m" / "a.pkl", (0.0, 1, time.time()))
    gate.set()
    assert cache._mirror_flush()
    assert seen == ["busy.pkl", "a.pkl"]


def test_a_burst_wider_than_any_cap_is_uploaded_whole(
    monkeypatch, tmp_path, cookie_secret
):
    """The held-ticker refresh lands ~80 entries in a second while the worker
    is on one upload; a queue capped at 64 dropped the rest (ERR-03)."""
    gate, seen = threading.Event(), []

    def upload(path):
        if path.parent != tmp_path / "m":
            return
        gate.wait(timeout=5)
        seen.append(path.name)

    monkeypatch.setattr(cache, "_mirror", upload)
    for i in range(120):
        cache.write_entry(tmp_path / "m" / f"{i}.pkl", (0.0, i, time.time()))
    gate.set()
    assert cache._mirror_flush()
    assert sorted(seen) == sorted(f"{i}.pkl" for i in range(120))


# ------------------------------------------------------------- the slot gate


def _gated(monkeypatch, slots: int, wait_s: float = 20.0):
    monkeypatch.setattr(cache, "SLOTS", slots)
    monkeypatch.setattr(cache, "_SLOTS", threading.BoundedSemaphore(max(slots, 1)))
    monkeypatch.setattr(cache, "SLOT_WAIT_S", wait_s)


def test_slots_cap_how_many_distinct_keys_compute_at_once(monkeypatch):
    _gated(monkeypatch, 2)
    live, peak, lock = [0], [0], threading.Lock()

    @cache.ttl_cache(60)
    def build(key: int) -> int:
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.05)
        with lock:
            live[0] -= 1
        return key

    with ThreadPoolExecutor(8) as pool:
        assert sorted(pool.map(build, range(8))) == list(range(8))
    assert peak[0] == 2


def test_a_loader_built_on_a_loader_does_not_wait_for_a_second_slot(monkeypatch):
    _gated(monkeypatch, 1)

    @cache.ttl_cache(60)
    def inner(key: int) -> int:
        return key + 1

    @cache.ttl_cache(60)
    def outer(key: int) -> int:
        return inner(key) * 10

    with ThreadPoolExecutor(1) as pool:
        # One slot, held by `outer`: `inner` must ride it, not queue behind it.
        assert pool.submit(outer, 1).result(timeout=5) == 20


def test_a_compute_that_cannot_get_a_slot_goes_ahead_after_the_wait(monkeypatch):
    _gated(monkeypatch, 1, wait_s=0.1)
    release = threading.Event()

    @cache.ttl_cache(60)
    def hog(key: int) -> int:
        release.wait(5)
        return key

    @cache.ttl_cache(60)
    def quick(key: int) -> int:
        return key

    with ThreadPoolExecutor(1) as pool:
        held = pool.submit(hog, 1)
        time.sleep(0.05)
        assert quick(2) == 2  # waited 0.1 s, then computed
        release.set()
        assert held.result(timeout=5) == 1
    # The late one did not leave the semaphore over-released.
    assert cache._SLOTS.acquire(timeout=0.5)
    cache._SLOTS.release()


def test_no_slots_means_no_gate(monkeypatch):
    _gated(monkeypatch, 0)

    @cache.ttl_cache(60)
    def build(key: int) -> int:
        return key

    assert build(3) == 3
