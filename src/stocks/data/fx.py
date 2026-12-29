"""FX via frankfurter.dev (ECB reference rates, no key).

Spot rates for live sizing; historical rates for cost-basis / tax reporting.
Spanish tax law converts every foreign-currency transaction to EUR at the ECB
rate published for the transaction date, so historical lookups are cached and
resolve weekends/holidays to the prior business day (frankfurter's behaviour).

A currency the ECB does not quote but that is hard-pegged to one it does (see
`PEGS`) resolves through its anchor at the fixed parity, so every entry point
here accepts it as a base or a quote. So does a minor unit (pence). Any other
currency the ECB has no series for (the Taiwan dollar) is asked of
frankfurter's v2, which blends the central banks that do publish one: not an
ECB rate, and only ever used where there is none.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterable
from datetime import date as _date
from datetime import timedelta

from stocks import atomic, obs, storage
from stocks.config import DATA_DIR
from stocks.data.http import get_json

LATEST_URL = "https://api.frankfurter.dev/v1/latest?base={base}&symbols={quote}"
HISTORICAL_URL = "https://api.frankfurter.dev/v1/{date}?base={base}&symbols={quote}"
RANGE_URL = "https://api.frankfurter.dev/v1/{start}..{end}?base={base}&symbols={quote}"
FX_CACHE = DATA_DIR / "fx_history.json"

# Currencies the ECB does not quote, but which are hard-pegged to one it does:
# {pegged: (anchor, units of pegged per unit of anchor)}. The UAE dirham has
# been fixed at 3.6725 to the dollar since 1997 (Central Bank of the UAE), so
# an AED figure is a USD figure times a constant — no series to fetch and no
# date to resolve. Without this a UAE filer's ledger could not be replayed at
# all, because frankfurter answers 404 for a base it has no series for.
#
# The minor units are here for the same reason: a row typed in pence is a
# hundredth of a pound, and no source quotes GBX.
PEGS: dict[str, tuple[str, float]] = {
    "AED": ("USD", 3.6725),
    "GBX": ("GBP", 100.0),
    "ZAC": ("ZAR", 100.0),
    "ILA": ("ILS", 100.0),
}

# What the ECB publishes (frankfurter v1 `/currencies`), the euro included. A
# pair inside it is always v1's; one with a leg outside it goes to v2.
ECB = frozenset(
    "AUD BRL CAD CHF CNY CZK DKK EUR GBP HKD HUF IDR ILS INR ISK JPY KRW MXN MYR "
    "NOK NZD PHP PLN RON SEK SGD THB TRY USD ZAR".split()
)
# Quoted once and gone, still in v1's history: the kuna and the rouble, whose
# old trades must keep the ECB rate of their day.
_ECB_PAST = frozenset("BGN HRK RUB CYP EEK LTL LVL MTL ROL SIT SKK TRL".split())
V2_URL = (
    "https://api.frankfurter.dev/v2/rates"
    "?from={start}&to={end}&base={base}&quotes={quote}"
)
# Every currency a rate can be had for: frankfurter v2's money (no coins, no
# metals), what the ECB used to quote, and the pegs above.
KNOWN = frozenset(
    (
        "AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BHD BIF BMD BND BOB BRL "
        "BSD BTN BWP BYN BZD CAD CDF CHF CLP CMD CNH CNY COP CRC CUP CVE CZK DJF DKK "
        "DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GGP GHS GIP GMD GNF GTQ GYD HKD HNL "
        "HTG HUF IDR ILS IMP INR IQD IRR ISK JEP JMD JOD JPY KES KGS KHR KMF KPW KRW "
        "KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR "
        "MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR "
        "RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL "
        "THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES VND VUV WST XAF "
        "XCD XCG XOF XPF YER ZAR ZMW ZWG "
    ).split()
) | ECB | _ECB_PAST | frozenset(PEGS)
# How far back a single day looks for the last published rate.
_LOOKBACK = timedelta(days=10)


def _published_by_ecb(*codes: str) -> bool:
    return all(c in ECB or c in _ECB_PAST for c in codes)


def _peg(ccy: str) -> tuple[str, float]:
    """(a currency the ECB quotes, units of `ccy` per unit of it).

    Identity for a currency that is quoted directly, so callers can resolve
    unconditionally and only branch when something actually moved.
    """
    return PEGS.get(ccy, (ccy, 1.0))

# (amount, currency, iso_date) -> reporting currency. The injectable-converter
# signature used by positions / dividends / portfolio so tests run without
# network — `converter()` builds one bound to a base.
ToBase = Callable[[float, str, str], float]


# Spot rates memoized in-process: sizing a book calls spot() once per
# position, and ECB reference rates update once a day anyway.
_SPOT_TTL_S = 900.0
_SPOT_CACHE: dict[tuple[str, str], tuple[float, tuple[float, str]]] = {}


def spot(base: str, quote: str) -> tuple[float, str]:
    """(rate, as_of_date) for one currency pair, e.g. spot('USD', 'EUR').

    Memoized for 15 minutes, so repeated per-position lookups cost one HTTP
    request per pair, not one per call.
    """
    base, quote = base.upper(), quote.upper()
    if base == quote:
        return 1.0, "spot"
    (base_anchor, per_base), (quote_anchor, per_quote) = _peg(base), _peg(quote)
    if (base_anchor, quote_anchor) != (base, quote):
        rate, as_of = spot(base_anchor, quote_anchor)
        return rate / per_base * per_quote, as_of
    hit = _SPOT_CACHE.get((base, quote))
    if hit and time.monotonic() - hit[0] < _SPOT_TTL_S:
        return hit[1]
    if _published_by_ecb(base, quote):
        result = _fetch(LATEST_URL.format(base=base, quote=quote), quote)
    else:
        result = _fetch_day(_date.today().isoformat(), base, quote)
    _SPOT_CACHE[(base, quote)] = (time.monotonic(), result)
    return result


def usd_eur() -> tuple[float, str]:
    return spot("USD", "EUR")


def _fetch(url: str, quote: str) -> tuple[float, str]:
    data = get_json(url, timeout=15)
    return float(data["rates"][quote]), data["date"]


def _fetch_v2(start: str, end: str, base: str, quote: str) -> dict[str, float]:
    """{day: rate} over [start, end] for a pair the ECB does not publish."""
    url = V2_URL.format(start=start, end=end, base=base, quote=quote)
    return {
        row["date"]: float(row["rate"])
        for row in get_json(url, timeout=30)
        if row.get("quote") == quote and row.get("rate")
    }


def _fetch_day(day: str, base: str, quote: str) -> tuple[float, str]:
    """(rate, the day it was published) at or before `day`."""
    if _published_by_ecb(base, quote):
        return _fetch(HISTORICAL_URL.format(date=day, base=base, quote=quote), quote)
    start = (_date.fromisoformat(day) - _LOOKBACK).isoformat()
    rates = _fetch_v2(start, day, base, quote)
    if not rates:
        raise LookupError(f"no {base}->{quote} rate published by {day}")
    last = max(rates)
    return rates[last], last


# Historical rates never change, so the disk cache is loaded once per process
# and kept in memory; ledger replays then cost zero file IO per lookup.
_MEM_CACHE: dict[str, float] | None = None


def _cache() -> dict[str, float]:
    global _MEM_CACHE
    if _MEM_CACHE is None:
        _MEM_CACHE = _load_cache()
    return _MEM_CACHE


def _load_cache() -> dict[str, float]:
    if not FX_CACHE.exists():
        _restore()
    if not FX_CACHE.exists():
        return {}
    try:
        cache = json.loads(FX_CACHE.read_text())
        if not isinstance(cache, dict):
            raise TypeError(f"a {type(cache).__name__}, not an object")
        return cache
    except (json.JSONDecodeError, OSError, TypeError) as exc:
        # Every rate is then asked of the ECB again and the file rewritten.
        obs.warn("fx.cache_unreadable", error_type=type(exc).__name__,
                 error=str(exc)[:300])
        return {}


def _save_cache(cache: dict[str, float]) -> None:
    atomic.write_json(FX_CACHE, cache, indent=0, sort_keys=True)
    _mirror()


# The file's bucket copy is refreshed at most once per this many seconds: a
# backfill writes it once per missing date, and every copy is the whole file.
_MIRROR_EVERY_S = 30.0
_mirror_lock = threading.Lock()
_mirrored_at = 0.0
_mirror_timer: threading.Timer | None = None


def _restore() -> None:
    """The last process's history, when this one starts without the file.

    Once, on the first lookup: a container starts empty, and without the copy
    every rate ever asked for was asked of the ECB again — one request and one
    rewrite of the file per date, inside whichever request wanted it.
    """
    try:
        if storage.enabled():
            storage.restore(FX_CACHE)
    except Exception as exc:  # noqa: BLE001 — a missing copy is a refetch, not an error
        obs.warn("fx.restore_failed", error_type=type(exc).__name__, error=str(exc)[:300])


def _mirror() -> None:
    """Copy the file to the bucket: now when the last copy is old enough, else
    once, when it is. A copy lost to a restart is a refetch, so the timer is a
    daemon and nothing waits on it."""
    global _mirrored_at, _mirror_timer
    if not storage.enabled():
        return
    with _mirror_lock:
        wait = _mirrored_at + _MIRROR_EVERY_S - time.monotonic()
        if wait > 0:
            if _mirror_timer is None:
                _mirror_timer = threading.Timer(wait, _mirror_now)
                _mirror_timer.daemon = True
                _mirror_timer.start()
            return
        _mirrored_at = time.monotonic()
    _push()


def _mirror_now() -> None:
    global _mirrored_at, _mirror_timer
    with _mirror_lock:
        _mirror_timer = None
        _mirrored_at = time.monotonic()
    _push()


def _push() -> None:
    try:
        storage.persist(FX_CACHE)
    except Exception as exc:  # noqa: BLE001 — the next save tries again
        obs.warn("fx.persist_failed", error_type=type(exc).__name__, error=str(exc)[:300])


# A rate answered for a day that has none of its own *yet*: today before the ECB
# publishes (about 16:00 CET), or a day it is late with. It is the previous
# day's, so it is kept here for a while and never in the history, where it
# would stand in for the real one for good.
_PENDING_TTL_S = 900.0
_pending: dict[str, tuple[float, float]] = {}


def _settled(day: str, published: str) -> bool:
    """Whether the rate `published` that day is the final answer for `day`.

    It is when it is `day`'s own, or when `day` is old enough that no rate can
    still arrive for it: a weekend or a holiday, resolved to the business day
    before. Four days clears a long weekend's late publication.
    """
    if published >= day:
        return True
    return day <= (_date.today() - timedelta(days=4)).isoformat()


def rate_on(day: str | _date, base: str, quote: str) -> float:
    """ECB rate for `base`->`quote` on a given date (ISO 'YYYY-MM-DD').

    Weekends/holidays resolve to the prior published business day. Results are
    cached in data/fx_history.json keyed by the *requested* date, so historical
    rates (which never change) are fetched at most once. A day whose rate is
    not out yet reads the last one published, and is asked again later.
    """
    base, quote = base.upper(), quote.upper()
    if base == quote:
        return 1.0
    (base_anchor, per_base), (quote_anchor, per_quote) = _peg(base), _peg(quote)
    if (base_anchor, quote_anchor) != (base, quote):
        # A pegged leg is its anchor's rate scaled by the fixed parity. Both
        # anchors are quoted, so this recurses exactly once.
        return rate_on(day, base_anchor, quote_anchor) / per_base * per_quote
    day = day.isoformat() if isinstance(day, _date) else day
    key = f"{day}:{base}:{quote}"
    cache = _cache()
    if key in cache:
        return cache[key]
    held = _pending.get(key)
    if held and time.monotonic() - held[0] < _PENDING_TTL_S:
        return held[1]
    rate, published = _fetch_day(day, base, quote)
    if not _settled(day, published):
        _pending[key] = (time.monotonic(), rate)
        return rate
    _pending.pop(key, None)
    cache[key] = rate
    _save_cache(cache)
    return rate


def rates_range(start: str, end: str, base: str, quote: str) -> dict[str, float]:
    """Daily ECB rates base->quote over [start, end], one request.

    Returns {'YYYY-MM-DD': rate} for ECB business days only — callers
    forward-fill weekends/holidays. Empty dict when base == quote.
    """
    base, quote = base.upper(), quote.upper()
    if base == quote:
        return {}
    (base_anchor, per_base), (quote_anchor, per_quote) = _peg(base), _peg(quote)
    if (base_anchor, quote_anchor) != (base, quote):
        scale = per_quote / per_base
        return {
            d: r * scale
            for d, r in rates_range(start, end, base_anchor, quote_anchor).items()
        }
    key = (start, end, base, quote)
    with _range_lock:
        hit = _range_memo.get(key)
    if hit is not None:
        fresh = time.monotonic() - hit[0] < _PENDING_TTL_S
        if fresh or _settled(end, max(hit[1], default="")):
            return hit[1]
    try:
        if _published_by_ecb(base, quote):
            url = RANGE_URL.format(start=start, end=end, base=base, quote=quote)
            data = get_json(url, timeout=30)
            rates = {d: float(v[quote]) for d, v in data["rates"].items()}
        else:
            rates = _fetch_v2(start, end, base, quote)
    except Exception as exc:
        # Frankfurter down (a 522 for two hours on 2026-11-04) took every
        # foreign row out of every book it was asked for. The rates already
        # fetched are still the rates: answer with those, and leave the memo
        # empty so the next ask tries the ECB again.
        rates = _kept_range(start, end, base, quote)
        if not rates:
            raise
        obs.warn(
            "fx.range_from_cache",
            base=base,
            quote=quote,
            days=len(rates),
            last=max(rates),
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        return rates
    _keep_range(rates, base, quote)
    with _range_lock:
        _range_memo[key] = (time.monotonic(), rates)
        while len(_range_memo) > _RANGE_MEMO_MAX:
            _range_memo.pop(next(iter(_range_memo)))
    return rates


def _keep_range(rates: dict[str, float], base: str, quote: str) -> None:
    """File a range's business days in the per-date history, for `_kept_range`.

    Same keys `rate_on` writes, and the same figures it would fetch for those
    days, so the two never disagree. Saved only when a day is new, or was kept
    wrong: a trade dated today used to file yesterday's rate as today's, and
    the published series is what corrects it.
    """
    cache = _cache()
    new = {}
    for day, rate in rates.items():
        k = f"{day}:{base}:{quote}"
        kept = cache.get(k)
        if kept is None or abs(kept - rate) > 1e-9 * abs(rate):
            new[k] = rate
    if not new:
        return
    cache.update(new)
    try:
        _save_cache(cache)
    except OSError as exc:
        obs.warn("fx.save_failed", error_type=type(exc).__name__, error=str(exc)[:300])


def _kept_range(start: str, end: str, base: str, quote: str) -> dict[str, float]:
    """The rates the history already holds for `base`->`quote` in [start, end].

    The inverse pair counts too: `rate_on` is asked both ways round.
    """
    direct, inverse = f":{base}:{quote}", f":{quote}:{base}"
    out: dict[str, float] = {}
    for key, rate in list(_cache().items()):
        day = key[:10]
        if not start <= day <= end or not rate:
            continue
        if key.endswith(direct):
            out[day] = rate
        elif key.endswith(inverse):
            out.setdefault(day, 1 / rate)
    return dict(sorted(out.items()))


# One answer per exact range request, for the process. `book_history` asks
# for the same span — first trade to today — every time a book is repriced,
# and a range that ends today is the same answer once today's rate is in it;
# until then it is asked again every `_PENDING_TTL_S`. Shared, not copied:
# callers wrap it in a Series and never write into it.
_range_memo: dict[tuple[str, str, str, str], tuple[float, dict[str, float]]] = {}
_range_lock = threading.Lock()
_RANGE_MEMO_MAX = 64


def prefetch(pairs: Iterable[tuple[str, str]], quote: str = "EUR") -> None:
    """Warm the historical-rate cache for (iso_date, currency) pairs.

    One range request per currency instead of one request per date, so a full
    ledger replay costs a single HTTP call per non-EUR currency. Best-effort:
    on any fetch failure the affected dates simply fall back to per-date
    `rate_on` lookups.
    """
    # A pegged leg is looked up as its anchor's (`rate_on`), so warm that one.
    quote = _peg(quote.upper())[0]
    wanted: dict[str, set[str]] = {}
    for day, ccy in pairs:
        ccy = _peg((ccy or "").upper())[0]
        if not ccy or ccy == quote:
            continue
        day = day.isoformat() if isinstance(day, _date) else str(day)[:10]
        wanted.setdefault(ccy, set()).add(day)

    cache = _cache()
    dirty = False
    for ccy, days in wanted.items():
        missing = sorted(d for d in days if f"{d}:{ccy}:{quote}" not in cache)
        if not missing:
            continue
        # Pad the start so weekend/holiday dates can resolve to the prior
        # published business day inside the fetched window.
        pad = (_date.fromisoformat(missing[0]) - timedelta(days=7)).isoformat()
        try:
            rates = rates_range(pad, missing[-1], ccy, quote)
        except Exception:
            continue
        business_days = sorted(rates)
        for d in missing:
            prior = [bd for bd in business_days if bd <= d]
            if prior and not _settled(d, prior[-1]):
                _pending[f"{d}:{ccy}:{quote}"] = (time.monotonic(), rates[prior[-1]])
            elif prior:
                cache[f"{d}:{ccy}:{quote}"] = rates[prior[-1]]
                dirty = True
    if dirty:
        _save_cache(cache)


def to_base(
    amount: float, currency: str, day: str | _date, base: str = "EUR"
) -> float:
    """Convert `amount` of `currency` to `base` at the rate for `day`.

    The reporting currency is a tax-jurisdiction property, not a constant: a
    Spanish filer's basis is EUR at the ECB rate for the trade date, a US
    filer's is USD at that date's rate. Frankfurter derives non-EUR bases from
    the same ECB series, so the pair is one request either way.
    """
    if currency.upper() == base.upper():
        return amount
    return amount * rate_on(day, currency, base)


def converter(base: str = "EUR") -> ToBase:
    """A `to_base`-bound converter with the injectable `ToBase` signature.

    Every ledger replay goes through one of these: the reporting currency is a
    preference (and, for the tax figures, a jurisdiction property), so the
    conversion has to be a parameter rather than a module-level function.
    """

    def convert(amount: float, currency: str, day: str | _date) -> float:
        return to_base(amount, currency, day, base)

    return convert
