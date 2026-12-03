"""The market around the book: sector scans, the day's market, the
calendar, the pulse's series, the daily card and the banks list.
"""

from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from stocks.analysis.portfolio import load_closes
from stocks.cache import ttl_cache
from stocks.loaders.keys import _HELD_QUIET, _HELD_STALE, _LEDGER_TTL, _PRICES_TTL


@ttl_cache(_LEDGER_TTL, max_entries=1)
def sector_scans() -> dict:
    """The nightly sector scan, restored from the bucket if it is not on disk.

    Market-wide, not per-account: every reader gets the same cohorts, so this
    is a shared file and the cache takes no account in its key. The ttl is the
    ledger's rather than a price one because the scan is rebuilt once a night —
    an hour-old cohort is the same cohort.
    """
    from stocks.analysis.sectors import load_scan

    return load_scan()


@ttl_cache(_LEDGER_TTL, max_entries=1)
def _stored_funds() -> dict:
    from stocks.analysis.sector_funds import load

    return load()


# An empty read is asked again after this long rather than kept for the hour:
# an instance that boots before the first `stocks sector-funds --publish`
# (or whose restore failed) would otherwise serve no fund card for an hour
# after the file is there. Not on every request either: a missing file means
# a bucket round trip per read.
_EMPTY_RETRY_S = 300.0
_empty_since: list[float] = []


def sector_funds() -> dict:
    """The nightly sector-fund profiles (`analysis.sector_funds`), shared by
    every reader like `sector_scans`."""
    funds = _stored_funds()
    if funds:
        _empty_since.clear()
        return funds
    now = time.monotonic()
    if not _empty_since:
        _empty_since.append(now)
    elif now - _empty_since[0] >= _EMPTY_RETRY_S:
        _stored_funds.cache_clear()  # ty: ignore[missing-attribute]
        funds = _stored_funds()
        _empty_since[0] = now
    return funds


# The market-wide and calendar memos below serve stale for as long as the
# book's own prices do (`_HELD_STALE`), with the refresh in the background:
# under the default grace (three ttls) every one of them was cold again
# within the hour on a quiet instance — the request log's Home market card
# and watchlist rows at twenty seconds on a Sunday — and the figure a
# weekend reader waited for was Friday's close either way. Past `quiet_s`
# the response says how old it is (`X-Data-Updating-Since`), and the shell
# asks again once the refresh lands.
@ttl_cache(
    21600.0,
    max_entries=16,
    stale_s=_HELD_STALE,
    quiet_s=21600.0,
    persist="earnings_calendar",
)
def earnings_calendar(tickers: tuple[str, ...]):
    """(upcoming events, past results) for a set of names, in ONE parallel pass.

    Keyed on the ticker tuple rather than a watchlist path, because that is what
    actually invalidates it: two accounts tracking the same names share the
    answer, and editing a watchlist changes the key by itself. Six hours — a
    company reports once a quarter, and the date moves rarely.
    """
    from stocks.config import Holding
    from stocks.data.earnings import calendar_events

    if not tickers:
        return [], []
    return calendar_events([Holding(ticker=t) for t in tickers], fetch=one_earnings)


# Under `earnings_calendar`, one name at a time (PERF-07). The tuple key is
# right for the page — one answer per set of names — but a miss on it asked
# Yahoo about every name again: adding one ticker to a thirty-name watchlist
# was thirty fetches, and two accounts sharing twenty-nine names shared none
# of them. Here a name already asked within the six hours answers from memory
# whatever set it arrived in. A rate limit raises and is not kept. In memory
# only: the set's answer is already on disk and in the bucket, and a copy per
# name would be one more bucket write per name per refresh.
@ttl_cache(21600.0, max_entries=512, stale_s=_HELD_STALE)
def one_earnings(ticker: str):
    """One name's (earnings dates, reported results), as `fetch_earnings`."""
    from stocks.data.earnings import fetch_earnings

    return fetch_earnings(ticker)


def calendar_tickers(entries, held) -> tuple[str, ...]:
    """The names the calendar page asks `earnings_calendar` about: the
    watchlist and the open positions, coins and funds left out, sorted.

    One function so the page and the warm pass build the same cache key. The
    ledger counts as much as the watchlist: a position imported from a
    statement and never followed by hand still reports, and the Portfolio pill
    offers it. Fund classification stays cache-only — a cold cache keeps a
    fund in rather than blocking on a lookup.
    """
    from stocks.data.crypto import is_crypto
    from stocks.data.funds import is_fund

    names = {h.ticker for h in entries} | set(held)
    return tuple(
        sorted(t for t in names if not is_crypto(t) and not is_fund(t, fetch=False))
    )


# The market-regime screen. Two years of history because the trailing-year
# percentile needs a full year before it scores anything and the 200-session
# trend average needs most of another.

_PULSE_HISTORY = "2y"


@ttl_cache(
    _PRICES_TTL,
    max_entries=2,
    stale_s=_HELD_STALE,
    quiet_s=_HELD_QUIET,
    persist="pulse_closes",
)
def pulse_closes() -> dict[str, pd.Series]:
    """Close series for every symbol the pulse reads, in ONE bulk request."""
    from stocks.analysis.sentiment import all_tickers

    return load_closes(all_tickers(), period=_PULSE_HISTORY)


# The five-year percentile beside each input needs more memory than the
# composite's two years. Its own load, so the page's critical path never waits
# on it (`/pulse/percentiles`). Seven years: five to rank against plus the
# longest rolling window an input is built from.
_PULSE_LONG_HISTORY = "7y"


@ttl_cache(
    6 * 3600.0,
    max_entries=1,
    stale_s=_HELD_STALE,
    quiet_s=_HELD_STALE,
    persist="pulse_percentiles",
)
def pulse_percentiles() -> dict[str, tuple[float, float]]:
    """{input key: (percentile, years)} for the composite's inputs.

    One bulk request for the closes and one FRED series for the credit
    spread, both only when the composite itself read the spread (otherwise its
    credit input is the HYG/IEF ratio, and ranking the spread would not be
    the number the row prints). The answer is a handful of floats: the memo
    keeps those, not seven years of eight series.
    """
    from stocks.analysis.portfolio import load_closes
    from stocks.analysis.sentiment import PULSE_TICKERS, long_percentiles
    from stocks.data import macro

    spread = None
    if not pulse_rates().get("BAMLH0A0HYM2", pd.Series(dtype=float)).dropna().empty:
        spread = macro.fred("BAMLH0A0HYM2", years=7)
    closes = load_closes(list(PULSE_TICKERS), period=_PULSE_LONG_HISTORY)
    found = long_percentiles(closes, spread)
    # An empty answer is a download that failed, not a market with no history:
    # raised so the memo does not keep it for six hours.
    if not found:
        raise LookupError("no long history for the pulse inputs")
    return found


@ttl_cache(
    21600.0, max_entries=1, stale_s=_HELD_STALE, quiet_s=21600.0, persist="pulse_rates"
)
def pulse_rates() -> dict[str, pd.Series]:
    """The FRED series the composite's credit input needs.

    Only the high-yield spread, not the page's whole rates block: this is what
    `sentiment.pulse` takes, and pulling the rest here would spend a slow
    request on rows nothing in the API reads yet.
    """
    from stocks.data import macro

    return macro.fred_many(["BAMLH0A0HYM2"])


# Strict for the same reason as `_held_frames`: its inputs serve stale on
# their own, and a stale-served composite of stale-served inputs lags twice.
@ttl_cache(_PRICES_TTL, max_entries=2, stale_s=0)
def market_pulse():
    """The composite, built from the two loads above.

    Its own entry rather than a recompute per request: the arithmetic walks two
    years of eight series and the answer is the same for every reader.
    """
    from stocks.analysis.sentiment import pulse

    return pulse(pulse_closes(), hy_spread=pulse_rates().get("BAMLH0A0HYM2"))


@ttl_cache(86400.0, max_entries=1)
def benchmark_sectors() -> dict[str, float]:
    """SPY's own sector split — what a book's sector bet is measured against.

    Yahoo's fund look-through, so the buckets are already spelled the way a
    stock's `info["sector"]` spells them and join onto a book's allocation with
    no mapping layer in between. A day-long ttl: an index fund's sector split
    does not move between requests.
    """
    from stocks.data.funds import sector_weights

    return sector_weights("SPY")


@ttl_cache(_LEDGER_TTL, max_entries=32)
def stored_action(path: str, mtime: float) -> dict:
    """The stored daily card as a raw dict ({} when there is none).

    Unreadable reads as "nothing stored", which is what sends the dashboard
    down the regenerate path rather than to an error.
    """
    import json

    try:
        out = json.loads(Path(path).read_text())
    except (OSError, ValueError, TypeError):
        return {}
    return out if isinstance(out, dict) else {}


@ttl_cache(
    21600.0,
    max_entries=1,
    stale_s=_HELD_STALE,
    quiet_s=21600.0,
    persist="pulse_rate_rows",
)
def pulse_rate_rows() -> dict[str, pd.Series]:
    """Every FRED series the rates block draws, plus the conditions index.

    Separate from `pulse_rates`, which pulls only the one series the composite
    needs: this is a slower call and a client that never opens the rates tab
    should not pay for it.
    """
    from stocks.analysis.sentiment import RATE_ROWS
    from stocks.data import macro

    return macro.fred_many([*RATE_ROWS, "NFCI"])


@ttl_cache(
    21600.0, max_entries=1, stale_s=_HELD_STALE, quiet_s=21600.0, persist="inflation"
)
def inflation() -> pd.DataFrame:
    """Annual inflation per area — the slowest source on the page."""
    from stocks.data import macro

    return macro.inflation()


# CFTC Commitments of Traders: weekly (Tuesday data, out on Friday), so a long
# memo. Twelve hours keeps a Friday release at most half a day behind, and the
# warm route (`api.warm`) refreshes it on the cron ticks rather than a page
# request paying for it.
@ttl_cache(12 * 3600.0, max_entries=1, persist="cot_positioning", keep_s=21 * 86400.0)
def positioning() -> dict[str, pd.DataFrame]:
    """Net speculative positioning per market, ~3 years of weekly reports."""
    from stocks.data import cot

    frames = cot.fetch()
    if not frames:
        # Raising keeps an empty answer from being memoised as the week's
        # truth: the persisted copy stands in and the next read retries.
        raise RuntimeError("cot: no data")
    return frames


# Enable Banking's own bank list. Reference data: identical for every account,
# and the API rate-limits it like everything else — an hour is what the page
# already held it for.
_ASPSPS_TTL = 3600.0


@ttl_cache(_ASPSPS_TTL, max_entries=32)
def aspsps(country: str) -> list[dict]:
    """The banks that can be connected in one country."""
    from stocks.bank import enablebanking

    return enablebanking.aspsps(country)
