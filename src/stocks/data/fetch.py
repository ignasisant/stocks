"""Fetch OHLCV price data via yfinance; cache to CSV under data/."""

from __future__ import annotations

import ast
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from pathlib import Path
from typing import cast
from urllib.error import HTTPError

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from stocks import atomic, obs
from stocks.config import DATA_DIR, ticker_aliases
from stocks.data import funds, profiles, split_fold, twelvedata
from stocks.data.crypto import COINGECKO_IDS, is_currency_pair, split_pair
from stocks.data.fx import rates_range
from stocks.data.http import get_json
from stocks.data.symbols import (
    cached_isin_symbol,
    code_symbol,
    is_isin,
    isin_unplaced,
    symbol_for_code,
    symbol_for_isin,
)
from stocks.frames import naive_dates

# ----------------------------------------------------- yfinance's page cache
# `YfData.cache_get` is an `lru_cache(maxsize=64)` of whole HTTP responses,
# process-wide and never expired, and the earnings-dates page (1.6MB of HTML),
# a ticker's max-range chart (the dividend history) and the quote summaries all
# go through it. Sixty-four of those pinned ~100MB of response bodies (plus the
# parse trees the earnings page builds) after one calendar over a 40-name book:
# the largest `mem.step` deltas in the request log. Every caller here keeps the
# *parsed* answer in a memo of its own (`ttl_cache`, `_info_memo`, the
# dividend histories), and one `Ticker` re-reading its own page within a call
# is all the library's cache was ever worth — so it keeps the last few.
YAHOO_PAGE_CACHE = 4


def _bound_page_cache(maxsize: int = YAHOO_PAGE_CACHE) -> None:
    from functools import lru_cache

    from yfinance.data import YfData, lru_cache_freezeargs

    @lru_cache_freezeargs
    @lru_cache(maxsize=maxsize)
    def cache_get(self, url, params=None, timeout=30):
        return self.get(url, params, timeout)

    YfData.cache_get = cache_get


_bound_page_cache()


# ---------------------------------------------------------------- the breaker
# One verdict about Yahoo for the whole process, because there is only one
# thing it can be angry at: this host's egress IP. Without it every caller
# rediscovers the throttle on its own and pays the full `retry` ladder to do
# it — and yfinance itself charges three or four round trips for a rejected
# request (it re-mints the cookie and crumb, flips its cookie strategy and
# replays the call). A Home render is ~50 symbols; one throttled Yahoo used to
# cost the page all of that, on every render.
#
# 300s is `data.symbols.COOLDOWN`, for the same reason it picked it: long
# enough that the host stops making the throttle worse, short enough that a
# transient one clears without anybody noticing.
COOLDOWN_S = 300.0
_blocked_until = 0.0
_throttle_lock = threading.Lock()


def throttle_remaining() -> float:
    """Seconds left on the cooldown, 0.0 when Yahoo may be asked again."""
    with _throttle_lock:
        return max(0.0, _blocked_until - time.monotonic())


def trip_throttle(cooldown: float = COOLDOWN_S) -> None:
    """Declare this host throttled for `cooldown` seconds."""
    global _blocked_until
    with _throttle_lock:
        _blocked_until = max(_blocked_until, time.monotonic() + cooldown)


def clear_throttle() -> None:
    """Forget the cooldown — for tests, and for anything that wants the next
    read to actually go to Yahoo."""
    global _blocked_until
    with _throttle_lock:
        _blocked_until = 0.0


# What a failed Yahoo call says about the host. Only a refusal is a throttle;
# a 401 "Invalid crumb" is yfinance's session going stale (it already flipped
# cookie strategy once and lost), and a timeout or a 5xx is weather. Opening
# the process-wide cooldown on either used to blank the whole book's prices
# for five minutes over one bad crumb.
_THROTTLED_RE = re.compile(r"\b429\b|Too Many Requests|Rate limited", re.I)
_CRUMB_RE = re.compile(r"\b401\b|Invalid Crumb|Unauthorized", re.I)


def failure_kind(exc: BaseException) -> str:
    """'throttle', 'crumb' or 'other' for an exception from a Yahoo call."""
    if isinstance(exc, YFRateLimitError):
        return "throttle"
    status = getattr(getattr(exc, "response", None), "status_code", None)
    text = f"{type(exc).__name__} {exc}"
    if status == 429 or _THROTTLED_RE.search(text):
        return "throttle"
    if status == 401 or _CRUMB_RE.search(text):
        return "crumb"
    return "other"


def reset_crumb() -> None:
    """Make yfinance mint a new cookie and crumb on its next request.

    `YfData` keeps both for the life of the process. Toggling the cookie
    strategy away and back is the library's own way to drop them (a single
    toggle to the current strategy is a no-op). Private API: guarded, since a
    failed reset is just one more 401 later.
    """
    with obs.swallow("yahoo.crumb_reset"):
        from yfinance.data import YfData

        data = YfData()
        current = getattr(data, "_cookie_strategy", "basic")
        other = "csrf" if current == "basic" else "basic"
        data._set_cookie_strategy(other)
        data._set_cookie_strategy(current)
        obs.event("yahoo.crumb_reset", level=logging.DEBUG)


def retry[T](
    fn: Callable[[], T],
    attempts: int = 3,
    base_delay: float = 1.5,
    *,
    trip: bool = True,
) -> T:
    """Run fn, retrying on Yahoo's 429 with exponential backoff (1.5s, 3s).

    Public because it is the whole discipline: any module that talks to Yahoo
    goes through here, or it rediscovers the throttle on this host's behalf and
    deepens it (`data.fundamentals` used to, and a sector scan is two hundred
    companies' worth of that mistake).

    Hosted deploys hit Yahoo from datacenter IPs, so transient rate limits
    are routine; a short backoff usually clears them. The final attempt re-raises so
    callers (the app-level guard) can degrade gracefully.

    Once that ladder has been climbed and lost, the cooldown opens and the next
    call raises `YFRateLimitError` without touching the network at all. Callers
    already handle that exception — it is what the "prices unavailable" cards
    are made of — so a throttled window now costs a page one instant
    degradation instead of one slow one per block.

    `trip=False` is for a side errand (the USD pair a coin falls back to, a
    code placed on a venue): it gives up as fast as asked but leaves the
    verdict about the host to the main download, so one refused meme coin
    does not blank the whole book for five minutes.
    """
    if throttle_remaining() > 0:
        obs.event("yahoo.cooling_off", remaining_s=round(throttle_remaining(), 1))
        raise YFRateLimitError()
    for i in range(attempts - 1):
        try:
            return fn()
        except YFRateLimitError:
            # How often the host is throttled — and whether the backoff clears
            # it — is the difference between "Yahoo is flaky today" and "this
            # deploy's egress IP is burnt". Neither is visible from the UI.
            obs.warn("yahoo.rate_limited", attempt=i + 1, attempts=attempts)
            time.sleep(base_delay * 2**i)
    try:
        return fn()
    except YFRateLimitError:
        if not trip:
            obs.warn(
                "yahoo.rate_limited", attempt=attempts, attempts=attempts, trip=False
            )
            raise
        trip_throttle()
        obs.warn(
            "yahoo.rate_limit_exhausted", attempts=attempts, cooldown_s=COOLDOWN_S
        )
        raise


# Wall clock for one bulk download. Fifty symbols over two years measures ~6s
# warm, so this is ten times the honest cost: it is here to catch a hang, not
# to hurry a slow day.
BULK_BUDGET_S = 60.0

# Wall clock for a download's side errand — a coin's USD pair, a code just
# placed on a venue. One attempt, no cooldown: the main download already said
# what it had to say about the host, and a few unpriced names keep their last
# bars (`loaders._extend`) rather than costing the rest of the book.
FALLBACK_BUDGET_S = 15.0

# Concurrent requests inside one bulk download. yfinance's default is
# `cpu_count() * 2`, which on the 1-vCPU Cloud Run service is two: a 34-name
# watchlist became seventeen sequential round-trips, and with Yahoo timing
# out at 10s each that alone overran the budget above. The work is network
# wait, not CPU, so the host's core count is the wrong dial — fix it here.
DOWNLOAD_THREADS = 8


def _budgeted[T](fn: Callable[[], T], *, budget: float, **fields) -> T:
    """Run `fn` on a worker and give up on it after `budget` seconds.

    No `with` on the pool: `shutdown(wait=True)` would block on exactly the
    hung call the timeout just escaped, which is how the budget gets defeated.
    The abandoned thread finishes into nothing (yfinance bounds each request,
    so it does terminate) — the same trade `chat.market.quotes` makes.
    """
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(fn).result(timeout=budget)
    except FuturesTimeout:
        obs.warn("yahoo.bulk_budget_spent", budget_s=budget, **fields)
        raise YFRateLimitError() from None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


# --------------------------------------------- what a bulk download said
# `yf.download` never raises for one symbol. It files each reason away and,
# once the batch is done, logs a summary on the thread that called it — one
# line per reason, "['SIE', 'OZTA']: No data found, symbol may be delisted" or
# "['AAPL']: YFRateLimitError('Too Many Requests. Rate limited. …')". That
# summary is the only place the two part ways, and they must: a symbol Yahoo
# says it has never heard of is a fact about the book, a refused one is
# weather. Read as a filter, not a handler, so it hears the line whatever the
# logging setup does with it afterwards, and changes nothing about where it
# goes.
_SUMMARY_RE = re.compile(r"^(\[[^\]]*\]): (.*)$", re.S)
_download_log = threading.local()

# Yahoo's own words for a chart it has no symbol for — its 404 reason, which
# yfinance passes through verbatim. Not the generic "no price data found" nor
# "no timezone found": yfinance says those on its own, and a throttled Yahoo
# has been seen to produce the second.
UNLISTED_REASON = "no data found"
_REFUSED_RE = re.compile(r"YFRateLimitError|Too Many Requests", re.I)


class _DownloadFailures(logging.Filter):
    """File each summary line into the calling thread's sink, if it set one."""

    def filter(self, record: logging.LogRecord) -> bool:
        sink = getattr(_download_log, "sink", None)
        if sink is None:
            return True
        m = _SUMMARY_RE.match(record.getMessage())
        if m is None:
            return True
        try:
            symbols = ast.literal_eval(m.group(1))
        except (ValueError, SyntaxError):
            return True
        for symbol in symbols:
            if isinstance(symbol, str):
                sink[symbol.upper()] = m.group(2).strip()
        return True


logging.getLogger("yfinance").addFilter(_DownloadFailures())

# Yahoo symbols (as asked, upper-cased: `_verdict_key`) that the last bulk
# download asking for them was told Yahoo has no such symbol, with the wall
# time it said so. One verdict for the
# host, like the breaker: the answer is about the symbol, not about who asked.
# Rewritten by every download that includes the name, so one that starts
# pricing leaves on its own.
#
# Kept on disk (and in the bucket) for `UNLISTED_TTL_S`: held in memory only,
# every restart forgot them — fourteen a week on Cloud Run — and the next
# download counted three dead coins as refused, asked for them whole, and
# logged them as news again. A week is how long a dead symbol goes unasked.
UNLISTED_CACHE = DATA_DIR / "unlisted.json"
UNLISTED_TTL_S = 7 * 86400.0
_unlisted: dict[str, float] = {}
_unlisted_loaded = False
_unlisted_lock = threading.Lock()


def _load_unlisted() -> None:
    """Read the verdicts back once per process (under `_unlisted_lock`)."""
    global _unlisted_loaded
    if _unlisted_loaded:
        return
    _unlisted_loaded = True
    with obs.swallow("yahoo.unlisted_restore"):
        from stocks import storage

        if not UNLISTED_CACHE.exists():
            storage.restore(UNLISTED_CACHE)
    try:
        data = json.loads(UNLISTED_CACHE.read_text())
    except (OSError, ValueError):
        return
    if isinstance(data, dict):
        for t, at in data.items():
            if isinstance(at, int | float) and not _judged_on_usd(str(t)):
                _unlisted.setdefault(str(t), float(at))


def _judged_on_usd(ticker: str) -> bool:
    """A coin paired to EUR or GBP, which Yahoo rarely lists and
    `_crypto_usd_fallback` prices off the USD pair. Yahoo disowning the EUR
    pair says nothing about the coin: a USD pair that is dead too is noted
    by the fallback's own download, under its own name. Before 2026-10-20
    the EUR pair was noted whenever that errand ran out of budget, which
    alerted on CHILLGUY-EUR and kept `fetch_tail` from asking for it for a
    week (ERR-02) — verdicts stored then are ignored on load."""
    pair = split_pair(ticker)
    return pair is not None and pair[1] != "USD"


def _save_unlisted() -> None:
    """Write the verdicts out (under `_unlisted_lock`); best effort."""
    with obs.swallow("yahoo.unlisted_save"):
        from stocks import storage

        atomic.write_json(UNLISTED_CACHE, dict(sorted(_unlisted.items())), indent=0)
        storage.persist(UNLISTED_CACHE)


def _verdict_key(ticker: str) -> str:
    """Where the verdict on `ticker` is kept: the symbol it is asked under.

    "No data found" is about the symbol Yahoo was asked, not the broker's
    code. Keyed by the code, a verdict from before an alias (LC, disowned
    once LendingClub moved to HAPN) kept the aliased line from being asked
    for a week after the alias shipped (prod 2026-11-18).
    """
    return resolve(ticker).upper()


def unlisted(tickers) -> set[str]:
    """Those of `tickers` Yahoo said, within the last week, it has no symbol
    for, plus the lines it is never asked about (`retired`, a currency pair)."""
    keys = {t: resolve(t) for t in set(tickers)}
    gone = {t for t, symbol in keys.items() if retired(symbol) or is_currency_pair(t)}
    cutoff = time.time() - UNLISTED_TTL_S
    with _unlisted_lock:
        _load_unlisted()
        return gone | {
            t for t, symbol in keys.items()
            if _unlisted.get(symbol.upper(), -1.0) > cutoff
        }


def retired(symbol: str) -> bool:
    """Whether `symbol` is a line a restructuring cancelled (WOLF.OLD), which
    no request may name.

    Brokers keep the cancelled shares under the code plus ".OLD", and Yahoo
    answers every symbol with that exact suffix with a 429 (WOLF.OLD, ZZZZ.OLD;
    WOLF.NEW and FOO-OLD answer normally — measured 2026-10-16). A 429 is the
    breaker's signal, so one such name in a book opened the cooldown and
    blanked the whole page for five minutes.
    """
    return symbol.upper().endswith(".OLD")


def unaskable(symbol: str) -> bool:
    """Whether `symbol` must not reach `yf.Ticker` one symbol at a time: a
    retired line (`retired`), or an ISIN nothing has placed on a line yet.

    yfinance treats an ISIN-shaped symbol as a search and raises "Invalid
    ISIN number" from the constructor when the search finds nothing, so an
    unplaced fund answered every ticker route with a 500 (prod 2026-11-13,
    ten routes for one MyInvestor fund). It has no bars, profile or
    statements to give until `symbol_for_isin` maps it.

    So the ISIN is placed here first: one search per ISIN per process, the
    hit cached to disk for `resolve`. One it places is what yfinance's own
    lookup finds too, and is asked like any symbol.
    """
    if retired(symbol):
        return True
    return is_isin(symbol) and symbol_for_isin(symbol) is None


def relisted(ticker: str) -> None:
    """Drop the verdict on `ticker`: it has just been mapped to a line Yahoo
    does list, and the next download asks that one."""
    with _unlisted_lock:
        _load_unlisted()
        dropped = [_unlisted.pop(k, None) for k in {ticker.upper(), _verdict_key(ticker)}]
        if any(at is not None for at in dropped):
            _save_unlisted()


def clear_unlisted() -> None:
    """Forget every verdict, here and on disk — for tests."""
    global _unlisted_loaded
    with _unlisted_lock:
        _unlisted.clear()
        _unlisted_loaded = True
        UNLISTED_CACHE.unlink(missing_ok=True)
    with _probed_lock:
        _probed.clear()
        _shells.clear()


def mark_unlisted(*tickers: str) -> None:
    """Record a "no such symbol" verdict for `tickers` now — tests, mostly."""
    now = time.time()
    with _unlisted_lock:
        _load_unlisted()
        _unlisted.update(dict.fromkeys(map(_verdict_key, tickers), now))
        _save_unlisted()


def _forget_unlisted_in_memory() -> None:
    """What a restart does: the next read goes back to the disk. Tests only."""
    global _unlisted_loaded
    with _unlisted_lock:
        _unlisted.clear()
        _unlisted_loaded = False


def _note_failures(
    tickers: list[str],
    symbol_of: dict[str, str],
    priced: dict[str, pd.DataFrame],
    failures: dict[str, str],
) -> list[str]:
    """Record which unpriced names Yahoo disowned, and say when it refused.

    Returns the names disowned for the first time this week: news for the
    caller to log once it knows whether a venue could be found for them.
    """
    refused = sorted(s for s, why in failures.items() if _REFUSED_RE.search(why))
    if refused:
        # Not the breaker: yfinance already spent its own retries on these,
        # and a partial refusal is `complete_download`'s call, not ours.
        obs.warn(
            "yahoo.bulk_refused",
            refused=len(refused),
            symbols=len(set(symbol_of.values())),
        )
    newly: list[str] = []
    now = time.time()
    with _unlisted_lock:
        _load_unlisted()
        changed = False
        for t in tickers:
            key = symbol_of[t].upper()
            why = failures.get(key, "")
            if _judged_on_usd(t):
                continue
            if t not in priced and why.lower().startswith(UNLISTED_REASON):
                said = _unlisted.get(key, -1.0)
                if said <= now - UNLISTED_TTL_S:
                    newly.append(t)
                # Re-stamped at most daily: the file is rewritten and uploaded
                # when the verdict changes, not on every download repeating it.
                if said <= now - 86400.0:
                    _unlisted[key] = now
                    changed = True
            elif t in priced and _unlisted.pop(key, None) is not None:
                # Only bars lift a verdict. A blank in yfinance's own words or
                # a refusal says nothing new about the symbol, and lifting on
                # one undid the empty-shell verdict (`_shell`) on the next
                # download: ORGN, delisted 2026-07-02, answers every download
                # with "possibly delisted; no price data found".
                changed = True
        if changed:
            _save_unlisted()
    return newly


def _warn_unlisted(tickers: list[str]) -> None:
    """Page the owner to map `tickers` (the `yahoo.unlisted` alert).

    A verdict that flips back and forth (a throttled download in between) is
    still one fact about the symbol: say it once per window.
    """
    newly = [t for t in tickers if obs.first_sighting("yahoo.unlisted", t)]
    if newly:
        obs.warn("yahoo.unlisted", tickers=sorted(newly))


def resolve(ticker: str) -> str:
    """Yahoo Finance symbol for a ticker (identity when unmapped).

    Broker codes map through watchlist.yaml `aliases` first — the hand-written
    answer wins — then through the codes an import resolved with Yahoo's
    search (`symbols.code_symbol`: SIE -> SIE.DE), then an ISIN an earlier
    lookup placed (`symbols.cached_isin_symbol`: US89677Q1076 -> TCOM). All
    local reads; `_place_isins` is what fills the last one.
    """
    key = ticker.upper()
    return (
        ticker_aliases().get(key)
        or code_symbol(key)
        or cached_isin_symbol(key)
        or ticker
    )


# Most lookups one download may spend placing names the ledger holds under a
# label Yahoo has no quote for. Each is one search per name per process (hits
# are cached to disk, misses in memory), so a book converges over a few renders.
_PLACE_MAX = 8


def _place_isins(tickers: list[str]) -> None:
    """Look up every ISIN-shaped label nothing maps yet, so `resolve` can.

    A DEGIRO row is stored under its ISIN, and Yahoo does not reliably quote
    one: it answers some with another venue's line in another currency (Trip.com
    ADR's US89677Q1076 came back as a line the book's dollar fills rejected)
    and the rest with nothing. The line the search names is the one to price.
    """
    todo = [t for t in tickers if is_isin(t) and resolve(t) == t][:_PLACE_MAX]
    for t in todo:
        if throttle_remaining():
            return
        with obs.swallow("symbols.place_isin", ticker=t):
            symbol_for_isin(t)


def _place_codes(missing: list[str], currencies: dict[str, str]) -> list[str]:
    """Map the bare broker codes Yahoo just disowned to a venue line.

    The import does this once per statement (`_Lookup`), so a ledger written
    before the map had the code, or on another account's bucket, kept its
    "SIE" held at cost for good. Only a name the download was told Yahoo has no
    bare symbol for qualifies — a code that prices bare (ALV, Autoliv) is
    someone else's business — and only one traded in a currency with venues
    to search: a dollar code is its own listing. Returns the codes now mapped.
    """
    todo = [
        t
        for t in sorted(unlisted(missing))
        if "." not in t
        and not is_isin(t)
        and resolve(t) == t
        and currencies.get(t, "").upper() not in ("", "USD")
    ][:_PLACE_MAX]
    placed: list[str] = []
    for t in todo:
        if throttle_remaining():
            break
        with obs.swallow("symbols.place_code", ticker=t):
            if symbol_for_code(t, currencies[t]):
                placed.append(t)
    return placed


def place_swept(
    currencies: dict[str, str], held: set[str]
) -> tuple[list[str], set[str]]:
    """Map the bare codes a split sweep found Yahoo disowns: (the codes
    mapped, those of `held` left for the owner to map).

    The sweep is the only thing that reads a dormant book, and it asked for
    the splits of "IUSA" as such every week the verdict ran out, though the
    search knows it as IUSA.DE (prod 2026-12-16, 12-23: eight codes, six of
    them sold). A pass is capped (`_PLACE_MAX`), so while one still places
    something the codes left may just be waiting their turn: none is named.
    Read off the kept verdicts, not this process's memory, so a restart
    between the verdict and this answer loses nothing.
    """
    placed = _place_codes(list(currencies), currencies)
    if placed:
        return placed, set()
    return [], {
        t for t in unlisted(held)
        if t not in _shells and not retired(resolve(t)) and not is_currency_pair(t)
    }


# `.info` is the heaviest call yfinance makes — a full quoteSummary — and it
# used to be fetched independently by everything that wanted one field of it:
# the allocation profile (sector/country/currency), the session quote
# (pre/post prices), the fund classifier (quoteType), the logo resolver
# (website) and the earnings currency. One ticker on one page render could
# pay for it three to five times over, and that pile of requests is what
# trips Yahoo's rate limiter from a datacenter IP.
#
# The TTL is deliberately short. The same blob carries both facts that never
# move (sector, country) and facts that move by the second (premarket price),
# so it is pinned to the faster of the two — the point is to collapse the
# several calls *within one render*, not to hold quotes. The API's own
# `ttl_cache` wrappers (cache.py) still bound how often a render happens.
_INFO_TTL_S = 120.0
_info_memo: dict[str, tuple[float, dict]] = {}
_info_lock = threading.Lock()


def clear_info_cache() -> None:
    """Forget every memoized `.info` blob.

    For tests that swap yfinance out between assertions, and for anything that
    wants the next read to go to the network — a memo hit doesn't see a
    patched `yfinance.Ticker`, and within the TTL it doesn't see a new quote.
    """
    with _info_lock:
        _info_memo.clear()


def info(ticker: str) -> dict:
    """Yahoo's quote/profile blob for `ticker` (yfinance `.info`), memoized.

    Returns {} when Yahoo has nothing (or hands back a non-dict). Errors are
    not memoized and propagate — callers decide whether a missing profile is
    fatal (`data.earnings` re-raises a rate limit) or cosmetic (`data.logo`
    swallows everything). Safe to call from a thread pool: entries are shared
    under a lock, so a `load_meta` fan-out over one ticker fetches once.
    """
    key = resolve(ticker)
    if unaskable(key):
        return {}
    now = time.monotonic()
    with _info_lock:
        hit = _info_memo.get(key)
        if hit is not None and now - hit[0] < _INFO_TTL_S:
            return hit[1]
    fetched = yf.Ticker(key).info
    # A throttled Yahoo answers the quote without the company's profile: the
    # industry it then lacks is the one an earlier answer gave.
    blob = profiles.fill(key, fetched if isinstance(fetched, dict) else {})
    # The facts in it that never move (sector, country, currency, quoteType)
    # go to the on-disk profile memo, so the allocation splits stop paying a
    # quoteSummary per holding on every cold process (stocks.data.profiles).
    profiles.remember(key, blob)
    # And its kind: a fund learned here is screened out of the earnings
    # calendar on the next refresh, which asks the cache only.
    funds.remember(key, blob.get("quoteType"))
    with _info_lock:
        _info_memo[key] = (time.monotonic(), blob)
        # Bounded: a long-lived server would otherwise accumulate an entry per
        # symbol anyone ever looked at. Evicting the expired ones is enough —
        # the live set is one page's worth of tickers.
        if len(_info_memo) > 512:
            cutoff = time.monotonic() - _INFO_TTL_S
            for stale in [k for k, (at, _) in _info_memo.items() if at < cutoff]:
                del _info_memo[stale]
    return blob


# Corporate splits, memoized for the life of the process: a split that
# happened is a fact that never changes, and the one caller (import
# validation, when a sell overshoots its position) asks about one symbol at a
# time. A throttled or unreachable Yahoo answers "no splits" rather than
# raising — the caller's fallback is the plain oversell error it would have
# shown anyway.
_splits_memo: dict[str, list[tuple[str, float]]] = {}
# symbol -> the day of the last split its bars carry unapplied
# (`data.split_fold`), as `splits` last read them.
_unapplied: dict[str, str] = {}
_splits_lock = threading.Lock()

# Lookups below Yahoo left without an answer: throttled, failed, or no bars at
# all. yfinance does not raise on every refusal (a 401 crumb, an empty body):
# it logs and hands back an empty frame, which `.splits` reads as "never
# split". A caller that stamps its result (`portfolio.split_sweep`) compares
# this count before and after, and does not stamp a scan Yahoo left blank.
_unanswered = 0
_unanswered_lock = threading.Lock()


def _not_answered() -> None:
    global _unanswered
    with _unanswered_lock:
        _unanswered += 1


def unanswered() -> int:
    """How many `splits` / `close_on` lookups this process could not answer."""
    with _unanswered_lock:
        return _unanswered


# When each symbol was last probed after a blank (`_disowned`): a Yahoo that
# blanks every name at once is weather, and a second request per name per
# tick would double what it is refusing.
_probed: dict[str, float] = {}
_probed_lock = threading.Lock()
# Names whose verdict was an empty shell (`_disown`): a delisting, not a code to
# map. Per process: after a restart one still held may be named once too often.
_shells: set[str] = set()
PROBE_EVERY_S = 86400.0


def _shell(asked) -> bool:
    """Whether the `yf.Ticker` that just came back blank was answered with an
    empty shell: Yahoo knows the symbol and has no quote on it at all.

    A delisted line is not always a 404. ORGN (Nasdaq until 2026-07-02, then
    dissolved) answers its chart with a 200 whose meta names the symbol and
    the exchange but has no currency, no market time and no bars, so yfinance
    reports the generic "no price data found" and the bulk verdict never came
    (prod 2026-11-19 → 11-23, two `yahoo.splits_blank` per warm tick). A
    refusal or a dead socket leaves no meta at all, and a listed name always
    carries its currency, so the shell is an answer, not weather.

    Reads what the blank request already stored on the yfinance object; never
    a request of its own (yfinance's public accessor fetches when it has none).
    """
    try:
        meta = asked._price_history._history_metadata  # noqa: SLF001
    except AttributeError:
        return False
    if not isinstance(meta, dict) or not meta.get("symbol"):
        return False
    return meta.get("currency") is None and meta.get("regularMarketTime") is None


# Yahoo's chart error when a window has no bars at all, as yfinance keeps it
# in `_last_error`: "Data doesn't exist for startDate = …, endDate = …".
_NO_BARS_IN_WINDOW = "Data doesn't exist for startDate"
# A window closer to today than this may still get its bar (a late print, a
# session not settled), so its blank stays a non-answer.
_SETTLED_DAYS = 7


def _no_bars_in_window(asked, day: str) -> bool:
    """Whether the `yf.Ticker` that just came back blank was told, in Yahoo's
    own words, that the past window holds no bars (before the listing, inside
    a long halt).

    MIMI's split-check close got that reply on every warm tick and, read as a
    refusal, was never kept: two `yahoo.close_on_blank` per tick, 58 in a week
    (prod 2026-11-22 → 11-29). A throttle raises, a crumb refusal has its own
    words, and a settled window does not grow bars later, so this is an
    answer. Reads what the request stored; never a request of its own.
    """
    try:
        reason = asked._price_history._last_error  # noqa: SLF001
    except AttributeError:
        return False
    if not isinstance(reason, str) or not reason.startswith(_NO_BARS_IN_WINDOW):
        return False
    return pd.Timestamp(day) < pd.Timestamp.today().normalize() - pd.Timedelta(
        days=_SETTLED_DAYS
    )


def _disown(ticker: str, symbol: str) -> None:
    """Record that Yahoo answered `symbol` with an empty shell (`_shell`)."""
    _shells.add(ticker)
    with _unlisted_lock:
        _load_unlisted()
        key = symbol.upper()
        if _unlisted.get(key, -1.0) > time.time() - 86400.0:
            return
        _unlisted[key] = time.time()
        _save_unlisted()
    # A shell is a delisting Yahoo still names, not a broker code to map: not
    # `yahoo.unlisted`, whose alert asks for an alias. As that, ORGN and CTRA,
    # sold long ago, paged the owner each week the verdict ran out and the
    # warm tick asked again (prod 2026-11-23, 11-28, 12-04). A delisted name
    # still held shows as `data.inconsistency` unpriced_held, open=true.
    if obs.first_sighting("yahoo.delisted", ticker):
        obs.event("yahoo.delisted", tickers=[ticker])


def _disowned(ticker: str, symbol: str, shell: bool = False) -> bool:
    """After a blank one-symbol lookup: whether Yahoo says it has no such
    symbol at all — the blank itself was an empty shell (`shell`), or, asked
    the way a bulk download asks, Yahoo says so in its own words
    (`_note_failures` records that verdict).

    Only a price download ever stamped a name `unlisted`, and a name sold out
    is in none: ORGN, TWTR and eight bare German codes were asked for their
    splits on every warm tick for weeks (prod 2026-11-04 → 11-17), each blank
    holding the sweep's stamp back, so the whole book was asked again too.
    Once a day per symbol and process (a cold start may ask again; the
    verdict itself is on disk for a week). A throttled moment does not use
    the day's probe up; a refusal leaves it unanswered, as before.
    """
    if unlisted({ticker, symbol}):
        return True
    if shell:
        _disown(ticker, symbol)
        return True
    if throttle_remaining():
        return False
    now = time.time()
    with _probed_lock:
        if _probed.get(symbol, -1.0) > now - PROBE_EVERY_S:
            return False
        _probed[symbol] = now
    try:
        # Not an alert from here: most names asked one at a time are sold.
        # The split sweep pages for those still held that no venue answers for.
        _errand([ticker], "5d", "1d", False, "blank_probe", alert=False)
    except Exception as exc:  # noqa: BLE001 — unknown, not a verdict
        obs.warn("yahoo.blank_probe_failed", ticker=symbol, error_type=type(exc).__name__)
        return False
    return bool(unlisted({ticker, symbol}))


def splits(ticker: str) -> list[tuple[str, float]]:
    """[(YYYY-MM-DD, ratio), …] for `ticker`, oldest first; [] when unknown.

    Ratios are Yahoo's: 20.0 for a 20-for-1 forward split, 0.1 for a 1-for-10
    reverse one. So are the days, except for a split Yahoo stamped and never
    applied to its bars: that one is dated where the bars step, since a fill
    on a day between the two is already in the new shares.
    """
    key = resolve(ticker)
    if split_pair(key):
        # A coin never splits, and Yahoo carries few of the -EUR pairs a
        # crypto import books: each blank logged `yahoo.splits_blank` and
        # counted as unanswered (prod 2026-12-16, CAT-EUR and three more).
        return []
    with _splits_lock:
        hit = _splits_memo.get(key)
    if hit is not None:
        return hit
    if retired(key) or unlisted({ticker, key}):
        # Yahoo said this week it has no such symbol: asking for its bars
        # gets a blank, counted as unanswered, so the warm's sweep never
        # stamped a book that holds one and asked again on every tick
        # (ORGN, 19 times in three days).
        return []
    if is_isin(key):
        # An ISIN nothing has placed yet is no symbol: yfinance would run its
        # own ISIN search and raise "Invalid ISIN number" when it finds none.
        # Not a refusal either: asking again answers nothing new, and counting
        # it kept the sweep from stamping a book that holds one.
        return []
    if throttle_remaining():
        _not_answered()
        return []
    try:
        # What `Ticker.splits` reads, but with the bars in hand: a listed name
        # always has some, so none at all is a refusal, not "never split".
        asked = yf.Ticker(key)
        bars = asked.history(period="max", interval="1d", auto_adjust=False)
    except YFRateLimitError:
        trip_throttle()
        _not_answered()
        obs.warn("yahoo.splits_rate_limited", ticker=key)
        return []
    except Exception as exc:
        _not_answered()
        obs.warn("yahoo.splits_failed", ticker=key, error=str(exc))
        return []
    if bars is None or bars.empty:
        if _disowned(ticker, key, _shell(asked)):
            return []  # an answer: Yahoo has no such symbol, so no splits
        _not_answered()
        obs.warn("yahoo.splits_blank", ticker=key)
        return []  # not cached: a blank is not an answer
    _, late = split_fold.fold(bars)
    events = [
        (str(late.get(when, when).date()), ratio)
        for when, ratio in split_fold.stamped(bars)
    ]
    events.sort()
    with _splits_lock:
        _splits_memo[key] = events
    if late:
        obs.warn_once(
            "yahoo.split_unapplied", key, ticker=key, splits=[str(d.date()) for d in late]
        )
        with _close_lock:
            _unapplied[key] = str(max(late).date())
            # Read before the split was known to be missing from the bars.
            for memo in (_close_memo, _range_memo):
                for asked_for in [k for k in memo if k[0] == key]:
                    del memo[asked_for]
    return events


# Split-adjusted closes on single past days, memoized like `splits` and for the
# same caller: the missing-split detector (stocks.portfolio.corporate) asks for
# one day per candidate, and only for a ticker that already has a candidate.
_close_memo: dict[tuple[str, str], float | None] = {}
# The same bar's (low, high), kept beside its close: a wild day's fill can sit
# far from the close and still inside the bar (stocks.portfolio.corporate).
_range_memo: dict[tuple[str, str], tuple[float, float] | None] = {}
_close_lock = threading.Lock()


def close_on(ticker: str, day: str) -> float | None:
    """Close on `day`, or the last session before it; None when Yahoo can't say.

    Split-adjusted and dividend-UNadjusted (auto_adjust=False), which is the
    scale ledger prices are compared against everywhere in this codebase
    (see portfolio.fees): a pre-split execution divided by this close gives
    the split factor the ledger is missing, and a dividend adjustment would
    blur that ratio by years of yield.

    Where `splits` found one Yahoo never applied to the bars, the window runs
    on past it, so the bars themselves say whether it is still missing.
    """
    key = (resolve(ticker), day)
    with _close_lock:
        if key in _close_memo:
            return _close_memo[key]
        late = _unapplied.get(key[0], "")
    if unaskable(key[0]) or unlisted({ticker, key[0]}):
        return None
    if throttle_remaining():
        return _close_fallback(ticker, key[0], day)
    start = (pd.Timestamp(day) - pd.Timedelta(days=10)).date().isoformat()
    end = (pd.Timestamp(day) + pd.Timedelta(days=1)).date().isoformat()
    if late >= day:
        end = (pd.Timestamp(late) + pd.Timedelta(days=10)).date().isoformat()
    asked = yf.Ticker(key[0])
    try:
        df = retry(
            lambda: asked.history(start=start, end=end, interval="1d", auto_adjust=False)
        )
    except YFRateLimitError:
        trip_throttle()
        obs.warn("yahoo.close_on_rate_limited", ticker=key[0])
        return _close_fallback(ticker, key[0], day)
    except Exception as exc:
        obs.warn("yahoo.close_on_failed", ticker=key[0], error=str(exc))
        return _close_fallback(ticker, key[0], day)
    if df is None or df.empty:
        if _no_bars_in_window(asked, day):
            with _close_lock:
                _close_memo[key] = None
                _range_memo[key] = None
            return None  # an answer, so no probe spent on it either
        if _disowned(ticker, key[0], _shell(asked)):
            return None  # Yahoo has no such symbol; not a refusal
        obs.warn("yahoo.close_on_blank", ticker=key[0])
        return _close_fallback(ticker, key[0], day)  # not cached, as above
    close, bar = None, None
    df, _ = split_fold.fold(df)
    if "Close" in df:
        series = df["Close"].dropna()
        series = series[series.index.map(lambda ts: str(pd.Timestamp(ts).date()) <= day)]
        if not series.empty:
            close = float(series.iloc[-1])
            bar = _bar_range(df, series.index[-1])
    with _close_lock:
        _close_memo[key] = close
        _range_memo[key] = bar
    return close


def _bar_range(df: pd.DataFrame, when) -> tuple[float, float] | None:
    try:
        low, high = float(df.at[when, "Low"]), float(df.at[when, "High"])
    except (KeyError, TypeError, ValueError):
        return None
    return (low, high) if 0 < low <= high else None


def range_on(ticker: str, day: str) -> tuple[float, float] | None:
    """The (low, high) of the bar `close_on` read for `day`, split-adjusted.

    Never a request of its own: only what `close_on` already downloaded, so
    ask it after `close_on` for the same day. None when that close came from
    the fallback provider or was never asked.
    """
    with _close_lock:
        return _range_memo.get((resolve(ticker), day))


def _close_fallback(ticker: str, symbol: str, day: str) -> float | None:
    """`close_on` when Yahoo could not say: the keyed fallback's split-adjusted
    close, for a name Yahoo did not disown. Not memoised here (an answer in
    `_close_memo` is forever; this one is the provider's, with its own memo)
    and counted as unanswered when it too has nothing."""
    close = None
    if ticker not in unlisted([ticker]) and twelvedata.covers(symbol):
        try:
            close = twelvedata.close_on(symbol, day)
        except Exception as exc:  # noqa: BLE001
            obs.warn("twelvedata.close_on_failed", ticker=symbol, error=str(exc))
    elif twelvedata.has_key():
        obs.event("twelvedata.skipped", why="not_covered", asked=1, covered=0)
    if close is None:
        _not_answered()
    else:
        obs.event("twelvedata.close_on", ticker=symbol, day=day)
    return close


def fetch_history(ticker: str, period: str = "1y", interval: str = "1d") -> pd.DataFrame:
    """Download OHLCV history for one ticker.

    The listing's first trading day rides along as `attrs["first_trade"]`
    (exchange-local ``YYYY-MM-DD``): Yahoo sends it in the same response as the
    bars, and it is what tells the price chart that a 2y range of a stock listed
    last spring would draw the same bars as "max".

    A hand-mapped coin (`crypto.COINGECKO_IDS`) never reaches Yahoo, as in
    `fetch_many`: Yahoo has no pair for MOODENG, and its CAT is another coin.
    """
    if (pair := split_pair(ticker)) and pair[0] in COINGECKO_IDS:
        return _hand_mapped_history(ticker, period, interval)
    symbol = resolve(ticker)
    if unaskable(symbol):
        return _blank_history()
    handle = yf.Ticker(symbol)
    try:
        df = retry(lambda: handle.history(period=period, interval=interval))
    except YFRateLimitError:
        rescued = _eod_fallback(
            [ticker], {ticker: symbol}, period, False, None, whole=True
        ) if interval == "1d" else None
        if rescued is None:
            raise
        return rescued[ticker]
    if df.empty and interval == "1d":
        # A blank frame with no error is Yahoo not answering, unless it
        # disowned the code outright.
        blank = _eod_fallback([ticker], {ticker: symbol}, period, False, None)
        if blank and ticker in blank:
            return blank[ticker]
    df, _ = split_fold.fold(df)
    df.index.name = "Date"
    first = _first_trade(handle) if not df.empty else None
    if first:
        df.attrs["first_trade"] = first
    return df


def _blank_history() -> pd.DataFrame:
    # The columns a blank download has too: the indicators read "Close".
    return pd.DataFrame(
        columns=["Open", "High", "Low", "Close", "Volume"],
        index=pd.DatetimeIndex([], name="Date"),
        dtype=float,
    )


def _hand_mapped_history(ticker: str, period: str, interval: str) -> pd.DataFrame:
    """History for a coin in `crypto.COINGECKO_IDS`, with Yahoo never asked.

    Daily bars are CoinGecko's, the same memo entry the book prices the coin
    from, so the chart and the position agree and no request is added.
    CoinGecko's free tier has no intraday history worth drawing, so the 1D and
    1W windows read Kraken's candles instead.
    """
    from stocks.data import kraken

    if interval == "1d":
        df = _coingecko_fallback([ticker], period, "1d").get(ticker)
    else:
        df = kraken.ohlc(ticker, interval)
    return df if df is not None and not df.empty else _blank_history()


def _first_trade(handle) -> str | None:
    """`firstTradeDate` from the metadata `history()` just stored, or None.

    Read only after a history call that returned rows: yfinance fills the
    metadata from that response, and asking before it fires a request of its
    own.
    """
    try:
        first = (handle.history_metadata or {}).get("firstTradeDate")
        return str(pd.Timestamp(first).date()) if first is not None else None
    except Exception:
        return None


def fetch_many(
    tickers: list[str],
    period: str = "1y",
    interval: str = "1d",
    auto_adjust: bool = True,
    budget: float = BULK_BUDGET_S,
    currencies: dict[str, str] | None = None,
    *,
    attempts: int = 3,
    trip: bool = True,
    alert: bool = True,
) -> dict[str, pd.DataFrame]:
    """OHLCV history for many tickers in ONE bulk request (yf.download).

    Tickers with no data are absent from the result. Results are keyed by the
    ticker as requested (broker code), not the resolved Yahoo symbol. This is
    the shared bulk path for the updater, portfolio analytics and the
    dashboard picker. auto_adjust=False keeps dividend-unadjusted bars —
    needed when comparing against as-traded ledger prices (portfolio.fees).

    `budget` is the wall clock the whole download gets. yfinance bounds each
    *request* (10s) but not the set, and a page asks for ~50 symbols: a Yahoo
    that times out every one of them turned a Home render into a nineteen-
    minute one. Over budget raises `YFRateLimitError`, which every caller
    already degrades on — but it does NOT open the cooldown, because slow is
    not the same claim as refused, and the next request should try again.

    A name Yahoo answers "No data found" for is remembered as `unlisted`, so a
    caller judging whether the download was gutted can tell a book holding
    codes Yahoo does not know from a Yahoo that refused.

    A ledger label that is an ISIN is placed first (`_place_isins`). `currencies`
    (ticker -> the currency the book traded it in) lets a bare code Yahoo
    disowned be placed on a venue and asked once more (`_place_codes`).

    `attempts` and `trip` go to `retry`: a side errand asks once and leaves
    the cooldown alone. `alert` off keeps a disowned name out of the
    `yahoo.unlisted` alert, for a caller who cannot say anybody holds it.
    """
    # A blank label (an empty cell some caller kept) is no symbol: Yahoo
    # answers it with "Empty ticker name" in the middle of the book's batch.
    tickers = [t for t in tickers if t and t.strip()]
    # A conversion an IBKR import booked as a holding (EUR.USD) has no Yahoo
    # line to ask; asking paged `yahoo.unlisted`, whose fix is an alias.
    tickers = [t for t in tickers if not is_currency_pair(t)]
    if not tickers:
        return {}
    # Hand-mapped coins skip Yahoo entirely: for some its symbol is another
    # coin, and an answer from the wrong asset never reaches the fallbacks.
    gecko = [t for t in tickers if (p := split_pair(t)) and p[0] in COINGECKO_IDS]
    tickers = [t for t in tickers if t not in gecko]
    if not tickers:
        return _coingecko_fallback(gecko, period, interval)
    _place_isins(tickers)
    symbol_of = {t: resolve(t) for t in tickers}
    # yfinance looks a raw ISIN up itself, with the same Yahoo search that just
    # came back empty, and downloads "" when it misses: an extra request and an
    # "Empty ticker name" per name (prod 2026-12-04, the weekly email's batch).
    tickers = [
        t
        for t in tickers
        if not retired(s := symbol_of[t]) and not (is_isin(s) and isin_unplaced(s))
    ]
    if not tickers:
        return _coingecko_fallback(gecko, period, interval) if gecko else {}
    symbols = list(dict.fromkeys(symbol_of[t] for t in tickers))
    failures: dict[str, str] = {}

    def download() -> pd.DataFrame:
        # On the thread yfinance logs its summary from — `_budgeted`'s worker,
        # not the caller. Cleared per attempt: only the one that returned counts.
        failures.clear()
        _download_log.sink = failures
        try:
            return yf.download(
                symbols,
                period=period,
                interval=interval,
                group_by="ticker",
                auto_adjust=auto_adjust,
                actions=True,  # in the same response; `split_fold` reads them
                progress=False,
                threads=min(DOWNLOAD_THREADS, len(symbols)),
            )
        finally:
            _download_log.sink = None

    # The budget is OUTSIDE the retry ladder, not inside it: wrapped the other
    # way each of the three attempts would get its own 60s and a hung Yahoo
    # would cost three minutes plus the backoff — the budget has to bound the
    # whole thing, sleeps included.
    try:
        data = _budgeted(
            lambda: retry(download, attempts, trip=trip),
            budget=budget,
            symbols=len(symbols),
        )
    except YFRateLimitError:
        # Yahoo refused the whole set. A keyed daily source answers in its
        # place only when it can answer EVERY name: a partial book would read
        # as a complete one, and the callers' degraded paths (held at cost,
        # last frames kept) are the honest answer to a partial one.
        rescued = _eod_fallback(
            tickers, symbol_of, period, auto_adjust, currencies, whole=True
        )
        if rescued is None:
            raise
        rescued.update(_coingecko_fallback(gecko, period, interval) if gecko else {})
        return rescued
    out: dict[str, pd.DataFrame] = {}
    for t in tickers:
        try:
            # Strip the ticker column level when there is one. Older yfinance
            # only added it for multi-symbol downloads, so this used to key off
            # the symbol count; 1.5.x adds it for a single symbol too, and the
            # count test then handed the caller a frame whose columns were
            # ('AAPL', 'Close') — every `df["Close"]` downstream silently found
            # nothing, so a one-name watchlist or a single-position book read as
            # unpriced. Ask the frame what shape it is instead.
            df = (
                data[symbol_of[t]]
                if isinstance(data.columns, pd.MultiIndex)
                else data
            )
        except KeyError:
            continue
        prices = [c for c in df.columns if c not in split_fold.ACTIONS]
        df, _ = split_fold.fold(df.dropna(how="all", subset=prices))
        df = df[prices]
        if not df.empty:
            df.index.name = "Date"
            out[t] = df
    missing = [t for t in tickers if t not in out]
    if missing:
        out.update(_crypto_usd_fallback(missing, period, interval, auto_adjust))
    newly = _note_failures(tickers, symbol_of, out, failures)
    placed = _place_codes(missing, currencies) if currencies else []
    if alert:
        _warn_unlisted([t for t in newly if t not in placed])
    if placed:
        out.update(_errand(placed, period, interval, auto_adjust, "placed_codes"))
    if interval == "1d":
        # After `_note_failures`, so a name Yahoo disowned is not papered over.
        out.update(
            _eod_fallback(
                [t for t in tickers if t not in out],
                symbol_of,
                period,
                auto_adjust,
                currencies,
            )
            or {}
        )
    if gecko:
        out.update(_coingecko_fallback(gecko, period, interval))
    return out


def _period_lookback(period: str) -> int | None:
    """`period` ("1y", "37mo", "5d") as days; None for "max" or anything else."""
    m = _PERIOD_RE.match(period)
    return int(m.group(1)) * _PERIOD_DAYS[m.group(2)] if m else None


def _eod_fallback(
    tickers: list[str],
    symbol_of: dict[str, str],
    period: str,
    auto_adjust: bool,
    currencies: dict[str, str] | None,
    *,
    whole: bool = False,
) -> dict[str, pd.DataFrame] | None:
    """Daily bars from the keyed fallback (`data.twelvedata`) for US names
    Yahoo did not answer; frames carry `attrs["source"]`.

    Only names that are not `unlisted` (a "No data found" is a wrong code, not
    a throttle) and that the book trades in USD, when it says. With `whole`
    the answer is all or nothing: None unless every name in `tickers` came
    back. Concurrent, bounded by the provider's own per-minute allowance, and
    never raises.
    """
    if not tickers or not twelvedata.has_key():
        return None if whole else {}
    disowned = unlisted(tickers)
    ok = [
        t
        for t in tickers
        if t not in disowned
        and (currencies or {}).get(t, "USD") == "USD"
        and twelvedata.covers(symbol_of[t])
    ]
    if whole and (len(ok) < len(tickers) or len(ok) > twelvedata.room()):
        why = "not_covered" if len(ok) < len(tickers) else "no_room"
        obs.event("twelvedata.skipped", why=why, asked=len(tickers), covered=len(ok))
        return None
    if not ok:
        obs.event("twelvedata.skipped", why="not_covered", asked=len(tickers), covered=0)
        return {}
    try:
        got = twelvedata.daily(
            [symbol_of[t] for t in ok],
            _period_lookback(period),
            auto_adjust=auto_adjust,
        )
    except Exception as exc:  # noqa: BLE001 — a fallback never fails a download
        obs.warn("twelvedata.fallback_failed", error=str(exc))
        return None if whole else {}
    out = {t: got[symbol_of[t]] for t in ok if symbol_of[t] in got}
    if out:
        obs.event("twelvedata.fallback", tickers=sorted(out), asked=len(tickers))
    if whole:
        return out if len(out) == len(tickers) else None
    return out


def _errand(
    tickers: list[str], period: str, interval: str, auto_adjust: bool, why: str,
    *, alert: bool = True,
) -> dict[str, pd.DataFrame]:
    """`fetch_many` for a side errand: one attempt, its own short budget, no
    cooldown, and a refusal is just nothing priced."""
    try:
        return fetch_many(
            tickers,
            period=period,
            interval=interval,
            auto_adjust=auto_adjust,
            budget=FALLBACK_BUDGET_S,
            attempts=1,
            trip=False,
            alert=alert,
        )
    except YFRateLimitError:
        obs.warn("yahoo.fallback_refused", why=why, tickers=len(tickers))
        return {}


# Fewest closes a month of spark must carry to be laid over a book. Under a
# cent Yahoo thins the series out (BONK-USD: ten closes of thirty-one,
# measured 2026-10-13), and the day it drops may be the one a refresh is for.
_SPARK_DENSE = 15


def fetch_tail(tickers: list[str]) -> dict[str, pd.DataFrame]:
    """The last month of daily closes for `tickers`, keyed as asked: one spark
    request per twenty names (`data.spark`) instead of one chart request each.

    A spark frame has `Close` and `Adj Close`, both the printed close (spark
    has no other), and nothing else — it extends frames the daily chart
    download keeps whole (`loaders._held_frames`). Names Yahoo said it does
    not list are not asked. A name spark leaves out or thins out (a pair Yahoo
    only has in dollars, a coin under a cent, a hand-mapped coin) goes through
    `fetch_many` as a side errand, which keeps the USD and CoinGecko fallbacks.

    Raises `YFRateLimitError` when spark would not answer.
    """
    from stocks.data import spark

    if not tickers:
        return {}
    disowned = unlisted(tickers)
    asked = [t for t in tickers if t not in disowned]
    direct = [t for t in asked if not ((p := split_pair(t)) and p[0] in COINGECKO_IDS)]
    _place_isins(direct)
    symbol_of = {t: resolve(t) for t in direct}
    series = spark.closes(list(symbol_of.values()))
    out: dict[str, pd.DataFrame] = {}
    for t, symbol in symbol_of.items():
        s = series.get(symbol)
        if s is not None and len(s) >= _SPARK_DENSE:
            frame = pd.DataFrame({"Close": s, "Adj Close": s})
            frame.index.name = "Date"
            out[t] = frame
    rest = [t for t in asked if t not in out]
    if rest:
        out.update(_errand(rest, "1mo", "1d", False, "tail"))
    return out


def _crypto_usd_fallback(
    tickers: list[str],
    period: str,
    interval: str,
    auto_adjust: bool,
) -> dict[str, pd.DataFrame]:
    """Retry an unpriced EUR/GBP crypto pair on its USD one, FX-converted back.

    Yahoo's EUR/GBP crypto pairs only exist for major coins — a meme token a
    Revolut statement paired to EUR (`stocks.data.crypto.to_pair`) 404s there
    even though the USD pair, the one Yahoo actually maintains depth for,
    prices fine. Converting through the ECB daily rate keeps the series in the
    ledger's own quote currency, so nothing downstream has to know the coin
    was fetched at a different pair than the one it is held in.
    """
    pairs = {t: p for t in tickers if (p := split_pair(t)) and p[1] != "USD"}
    if not pairs:
        return {}
    usd_symbols = sorted({f"{coin}-USD" for coin, _ in pairs.values()})
    usd_frames = _errand(usd_symbols, period, interval, auto_adjust, "crypto_usd")
    out: dict[str, pd.DataFrame] = {}
    for t, (coin, quote) in pairs.items():
        usd_df = usd_frames.get(f"{coin}-USD")
        if usd_df is None or usd_df.empty:
            continue
        converted = usd_df.copy()
        converted.index = naive_dates(converted.index)
        converted.index.name = "Date"
        start = cast(pd.Timestamp, converted.index.min()).date().isoformat()
        end = cast(pd.Timestamp, converted.index.max()).date().isoformat()
        # The rate feed is a second network dependency inside a Yahoo
        # download. When it is down the pair stays unpriced (held at cost
        # downstream, like any other gap) instead of the whole download
        # failing for the shares that were fetched fine beside it.
        try:
            fx = rates_range(start, end, "USD", quote)
        except Exception as exc:
            obs.warn("yahoo.crypto_fx_failed", ticker=t, via=f"{coin}-USD",
                     error=str(exc))
            continue
        if not fx:
            continue
        rate = pd.Series(fx)
        rate.index = naive_dates(rate.index)
        rate = rate.reindex(converted.index).ffill().bfill()
        for col in ("Open", "High", "Low", "Close"):
            if col in converted:
                converted[col] = converted[col] * rate.to_numpy()
        out[t] = converted
        obs.event("yahoo.crypto_usd_fallback", level=logging.DEBUG, ticker=t,
                  via=f"{coin}-USD")
    return out


# CoinGecko's public API, no key: the last resort for a coin Yahoo has no
# pair for at all, not even -USD (MOODENG, at last check). Free-tier history
# is capped to the past year regardless of `days` asked for — a book older
# than that still carries its earliest stretch at cost.
COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/coins/{id}/market_chart"
    "?vs_currency={quote}&days={days}&interval=daily"
)
COINGECKO_MAX_DAYS = 365
_PERIOD_RE = re.compile(r"^(\d+)(d|mo|y)$")
_PERIOD_DAYS = {"d": 1, "mo": 30, "y": 365}

# The keyless tier allows a few dozen calls a minute per IP, and a Cloud Run
# egress IP is shared with everyone else's keyless calls: 429s arrive in
# bursts. Daily bars change once a day, so a quarter-hour memo costs nothing,
# and after a 429 the coins wait out what CoinGecko asked for (bounded — the
# header is advisory, and an hour-long pause would blank the coin for no gain).
GECKO_TTL_S = 900.0
GECKO_COOLDOWN_S = 60.0
_GECKO_WAIT_BOUNDS = (30.0, 600.0)
_gecko_memo: dict[str, tuple[float, pd.DataFrame]] = {}
_gecko_blocked_until = 0.0
_gecko_lock = threading.Lock()


def _gecko_hit(url: str, *, stale: bool = False) -> pd.DataFrame | None:
    """The memoised answer for `url`; past its TTL only when `stale`."""
    with _gecko_lock:
        hit = _gecko_memo.get(url)
    if hit is None or (not stale and time.monotonic() - hit[0] > GECKO_TTL_S):
        return None
    return hit[1].copy()


def _gecko_wait() -> float:
    with _gecko_lock:
        return max(0.0, _gecko_blocked_until - time.monotonic())


def _gecko_trip(retry_after: str | None) -> float:
    """Open CoinGecko's cooldown for its `Retry-After`, clamped; the seconds."""
    global _gecko_blocked_until
    try:
        wait = float(retry_after) if retry_after is not None else GECKO_COOLDOWN_S
    except ValueError:  # an HTTP date: not worth parsing for a hint
        wait = GECKO_COOLDOWN_S
    low, high = _GECKO_WAIT_BOUNDS
    wait = min(max(wait, low), high)
    with _gecko_lock:
        _gecko_blocked_until = max(_gecko_blocked_until, time.monotonic() + wait)
    return wait


def clear_coingecko() -> None:
    """Forget CoinGecko's memo and cooldown — for tests."""
    global _gecko_blocked_until
    with _gecko_lock:
        _gecko_memo.clear()
        _gecko_blocked_until = 0.0


def _period_days(period: str) -> int:
    """`period` ("1y", "37mo", "5d") as a day count, capped at the free
    tier's lookback — same d/mo/y shapes `stocks.analysis.portfolio` builds."""
    m = _PERIOD_RE.match(period)
    days = int(m.group(1)) * _PERIOD_DAYS[m.group(2)] if m else COINGECKO_MAX_DAYS
    return min(days, COINGECKO_MAX_DAYS)


def _coingecko_fallback(
    tickers: list[str], period: str, interval: str
) -> dict[str, pd.DataFrame]:
    """CoinGecko history for a pair whose coin is hand-mapped in
    `crypto.COINGECKO_IDS` — the coins Yahoo does not quote under any pair.

    Daily only: `market_chart`'s finer intervals only go back a few days,
    nowhere near a book's history. `vs_currency` asks CoinGecko for the
    pair's own quote currency directly, so no FX conversion is needed here —
    unlike the Yahoo USD fallback above, which has no such option.
    """
    if interval != "1d":
        return {}
    pairs = {t: p for t in tickers if (p := split_pair(t)) and p[0] in COINGECKO_IDS}
    if not pairs:
        return {}
    # Every period asks for the whole free lookback and is cut here, so a
    # coin is one request (and one memo entry) whatever screen wants it: the
    # keyless tier 429s Cloud Run's egress IP after a handful of calls.
    since = pd.Timestamp.now().normalize() - pd.Timedelta(days=_period_days(period))
    out: dict[str, pd.DataFrame] = {}
    waiting: list[str] = []

    def keep(t: str, df: pd.DataFrame) -> None:
        out[t] = df[df.index >= since]

    for t, (coin, quote) in pairs.items():
        url = COINGECKO_URL.format(
            id=COINGECKO_IDS[coin], quote=quote.lower(), days=COINGECKO_MAX_DAYS
        )
        if (hit := _gecko_hit(url)) is not None:
            keep(t, hit)
            continue
        if _gecko_wait() > 0:
            # Cooling off: a coin priced before keeps its last answer rather
            # than going unpriced until the next quiet minute.
            if (hit := _gecko_hit(url, stale=True)) is not None:
                keep(t, hit)
            waiting.append(t)
            continue
        with obs.swallow("coingecko.market_chart", ticker=t):
            try:
                prices = get_json(url, timeout=15).get("prices") or []
            except HTTPError as exc:
                if exc.code != 429:
                    raise
                headers = exc.headers
                wait = _gecko_trip(headers.get("Retry-After") if headers else None)
                obs.warn("coingecko.rate_limited", ticker=t, cooldown_s=wait)
                if (hit := _gecko_hit(url, stale=True)) is not None:
                    keep(t, hit)
                waiting.append(t)
                continue
            if not prices:
                continue
            idx = naive_dates(pd.to_datetime([p[0] for p in prices], unit="ms"))
            close = pd.Series([p[1] for p in prices], index=idx.normalize())
            close = close[~close.index.duplicated(keep="last")].sort_index()
            df = pd.DataFrame(
                {"Open": close, "High": close, "Low": close, "Close": close}
            )
            df.index.name = "Date"
            with _gecko_lock:
                _gecko_memo[url] = (time.monotonic(), df)
            keep(t, df.copy())
            obs.event("coingecko.fallback", level=logging.DEBUG, ticker=t, coin=coin)
    if waiting:
        obs.event(
            "coingecko.cooling_off",
            remaining_s=round(_gecko_wait(), 1),
            tickers=sorted(waiting),
        )
    return out


def latest_price(ticker: str) -> float:
    """Most recent price — fast_info first, 5d history as fallback."""
    if unaskable(resolve(ticker)):
        raise ValueError(f"no data for {ticker}")
    t = yf.Ticker(resolve(ticker))
    with obs.swallow("yahoo.fast_info", ticker=ticker):
        price = t.fast_info["lastPrice"]
        if price:
            return float(price)
    df = retry(lambda: t.history(period="5d", interval="1d"))
    if df.empty:
        raise ValueError(f"no data for {ticker}")
    return float(df["Close"].iloc[-1])


def cache_path(ticker: str) -> Path:
    return DATA_DIR / f"{ticker.upper()}.csv"


def save_history(ticker: str, df: pd.DataFrame) -> Path:
    path = cache_path(ticker)
    df.to_csv(path)
    return path


def load_cached(ticker: str) -> pd.DataFrame | None:
    path = cache_path(ticker)
    if not path.exists():
        return None
    return pd.read_csv(path, index_col="Date", parse_dates=True)
