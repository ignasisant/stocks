"""Which listing a bare broker code was traded on.

Revolut prints Allianz as "ALV", in euros. Yahoo quotes a bare "ALV" too —
Autoliv, in dollars — so the import never had a reason to look further
(`symbols.symbol_for_code` is for codes Yahoo does not quote at all), the row
went in as "ALV", and every price, return and tax figure on it was Autoliv's.
A bare Yahoo symbol is a US line, so a bare code traded in any other currency
is a line on another exchange that happens to share the letters.

`pick` names that line, and only on evidence: the trade's own price against
each candidate's close on the trade day (`TOLERANCE`). A code is a guess; a
fill at 248.60 EUR on a day ALV.DE closed at 249.10 is not. The candidates are
the labels the book already uses for the code in that currency (a ClickTrade
import books ALV.DE), then the venues the search offers
(`symbols.listings_for_code`), and the first one the price agrees with wins.
A venue the search offered loses, though, to the bare line itself when its
dollar close in the trade currency agrees as well: that is a US share booked
in euros, or an ADR that trades 1:1 (SAP, Santander's SAN), and moving it
buys nothing but a thin European mirror of a US line. Nothing agrees, or
nothing could be asked, and the code stays as the statement printed it: a
relabel is a verdict, and "Yahoo was throttled" is not one.

The answer is per (code, currency), never per code: the dollar "ALV" rows in
the same book are still Autoliv.

A coin printed bare is the same collision in any currency, dollars included:
a Revolut statement books Bitcoin as "BTC", and Yahoo's bare "BTC" is a
forty-dollar trust, so the position imported unpriced, held at cost (prod
2026-11-11). Its line is the pair in the trade currency (`coin_pair`: BTC-EUR),
proven by price like a venue, on a wider band (`COIN_TOLERANCE`).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Iterator, Sequence

from stocks.data import symbols
from stocks.data.crypto import CRYPTO_NAMES, is_crypto, to_pair
from stocks.portfolio.ledger import Transaction

Key = tuple[str, str]  # (bare code as the ledger holds it, trade currency)

# How far a fill may sit from the day's close and still be that line's: wide
# enough for an intraday swing, far narrower than the gap between two
# companies that share a code (Santander ~5 EUR, Sanofi ~90).
TOLERANCE = 0.08

# A coin trades round the clock and its daily close is midnight UTC, so a fill
# sits further from it than a share's does. Still far inside the gap to a US
# share with the coin's letters, which is orders of magnitude.
COIN_TOLERANCE = 0.25

# Lines Yahoo quotes in the minor unit (London pence, JSE cents, TASE agorot)
# while brokers book either unit under one code.
MINOR_UNIT = {"GBP", "GBX", "ZAR", "ZAC", "ILS", "ILA"}

# The major unit an exchange rate is published for; `agrees` scales by 100.
_MAJOR = {"GBX": "GBP", "ZAC": "ZAR", "ILA": "ILS"}

# Two most recent trade days: one can be an off-market print, both rarely are,
# and each one is a download.
_SAMPLES = 2


def coin_pair(code: str, currency: str) -> str | None:
    """The pair a bare coin code is priced as in its trade currency (BTC, EUR
    -> BTC-EUR); None for a code that is no coin, and for a currency Yahoo has
    no pair in — a dollar pair would be compared with a fill in another money."""
    if not currency or code.upper() not in CRYPTO_NAMES:
        return None
    pair = to_pair(code, currency)
    return pair if pair.endswith(f"-{currency.upper()}") else None


def _bare(tx: Transaction) -> bool:
    cur = tx.currency
    code = tx.ticker
    if not code or "." in code or is_crypto(code) or symbols.is_isin(code):
        return False
    if coin_pair(code, cur):
        return True
    return cur not in ("", "USD") and bool(symbols.venue_symbols(code, cur))


def _labels(code: str, currency: str) -> list[str]:
    """Every label a bare (code, currency) could be booked under."""
    pair = coin_pair(code, currency)
    return [*symbols.venue_symbols(code, currency), *([pair] if pair else [])]


def keys(rows: Sequence[Transaction], prior: Sequence[Transaction]) -> list[Key]:
    """The (code, currency) pairs worth asking about, in first-seen order.

    Every bare code the statement brings, and every bare code already in the
    book that a suffixed label in the same currency claims (Revolut's "ALV"
    next to ClickTrade's "ALV.DE", a bare "BTC" next to "BTC-EUR"): otherwise
    the two imports are two positions in one company.
    """
    labels = {
        (t.ticker, t.currency)
        for t in (*rows, *prior)
        if "." in t.ticker or is_crypto(t.ticker)
    }
    out: list[Key] = []
    for t in rows:
        if _bare(t) and (k := (t.ticker, t.currency)) not in out:
            out.append(k)
    for t in prior:
        k = (t.ticker, t.currency)
        if k in out or not _bare(t):
            continue
        if any((s, t.currency) in labels for s in _labels(*k)):
            out.append(k)
    return out


def samples(key: Key, rows: Iterable[Transaction]) -> list[tuple[str, float]]:
    """(day, price) of the key's latest trades, one per day, newest first."""
    return latest(
        (t.date, t.price)
        for t in rows
        if (t.ticker, t.currency) == key and t.action in ("buy", "sell")
    )


def latest(fills: Iterable[tuple[str, float]]) -> list[tuple[str, float]]:
    """(day, price) of the latest priced fills, one per day, newest first: the
    days a line has to have closed near to be the one they were traded on."""
    by_day: dict[str, float] = {}
    for day, price in fills:
        if price > 0:
            by_day[day[:10]] = price
    return sorted(by_day.items(), reverse=True)[:_SAMPLES]


def _fill(t: Transaction) -> tuple:
    """A trade as validation's duplicate check sees it, label first."""
    return (t.ticker, t.date, t.action, round(t.quantity, 6), round(t.price, 4))


def gaps(
    symbol: str,
    samples: Sequence[tuple[str, float]],
    currency: str,
    close: Callable[[str, str], float | None],
) -> Iterator[float]:
    """How far each sampled fill sits from `symbol`'s close that day, as a share
    of the close; a day with no close is left out. Lazy: a close is a download."""
    units = (1.0, 0.01, 100.0) if currency in MINOR_UNIT else (1.0,)
    for day, price in samples:
        last = close(symbol, day)
        if last and last > 0:
            yield min(abs(price - last * u) / (last * u) for u in units)


def agrees(
    symbol: str,
    samples: Sequence[tuple[str, float]],
    currency: str,
    close: Callable[[str, str], float | None],
    tolerance: float = TOLERANCE,
) -> bool | None:
    """Whether `symbol` closed near every sampled fill; None when no sampled
    day has a close at all (unlisted there, or Yahoo could not be asked)."""
    seen = False
    for gap in gaps(symbol, samples, currency, close):
        seen = True
        if gap > tolerance:
            return False
    return True if seen else None


def in_currency(
    close: Callable[[str, str], float | None],
    usd_rate: Callable[[str, str], float | None],
    currency: str,
) -> Callable[[str, str], float | None]:
    """`close` of a bare line, which is a dollar one, read in `currency` at the
    day's rate (`usd_rate(currency, day)`); None when either is missing."""

    def converted(symbol: str, day: str) -> float | None:
        last = close(symbol, day)
        if not last or currency == "USD":
            return last
        rate = usd_rate(_MAJOR.get(currency, currency), day)
        return last * rate if rate else None

    return converted


def pick(
    key: Key,
    rows: Sequence[Transaction],
    prior: Sequence[Transaction],
    *,
    quoted: Callable[[str], bool],
    candidates: Callable[[str, str], list[str]],
    close: Callable[[str, str], float | None],
    usd_rate: Callable[[str, str], float | None],
) -> str | None:
    """The listing `key`'s rows were traded on, or None to leave them be.

    `quoted(code)` says Yahoo quotes the bare code (the case the search was
    never asked about); only then are `candidates` searched for. A label the
    book already uses is tried either way, but proven by price like any
    other: "SAN.PA" in a ClickTrade import says nothing about whether
    Revolut's "SAN" is Sanofi or Santander.

    `usd_rate(currency, day)` turns the bare line's dollar close into the
    trade currency, for the one check a searched venue has to pass besides
    its own price: that the bare line does not explain the fill just as well.

    A fill the book already holds under a label, to the share and the cent,
    proves that label without a price: it is the same statement imported
    again, and it has to find its duplicates while Yahoo is throttled too.

    A coin's pair is asked whether or not Yahoo quotes the bare code — most
    coins it does not — and gives way to the bare line on the same terms as a
    searched venue: "ATOM" at five dollars is Atomera as readily as Cosmos.
    """
    code, currency = key
    pair = coin_pair(code, currency)

    def near(symbol: str) -> float:
        return COIN_TOLERANCE if symbol == pair else TOLERANCE

    sampled = samples(key, (*rows, *prior))
    if not sampled:
        return None
    used = {t.ticker for t in (*rows, *prior) if t.currency == currency}
    booked = {_fill(t) for t in prior if t.currency == currency}
    mine = [_fill(t)[1:] for t in rows if (t.ticker, t.currency) == key]
    tried: list[str] = []
    for symbol in _labels(code, currency):
        if symbol in used:
            tried.append(symbol)
            if any((symbol, *m) in booked for m in mine):
                return symbol
            if agrees(symbol, sampled, currency, close, near(symbol)):
                return symbol
    if not any((t.ticker, t.currency) == key for t in rows):
        return None  # only the book's own rows, claimed by a label: done above

    bare_close = in_currency(close, usd_rate, currency)

    if pair and pair not in tried and agrees(pair, sampled, currency, close, near(pair)):
        return None if agrees(code, sampled, currency, bare_close) else pair
    if currency == "USD" or not quoted(code):
        return None

    for symbol in candidates(code, currency):
        if symbol in tried or not agrees(symbol, sampled, currency, close):
            continue
        # Unknown (no dollar history that day, no rate) is not "explains it":
        # the venue's own price already said where the fill was made.
        if agrees(code, sampled, currency, bare_close):
            return None
        return symbol
    return None


def relabeled(rows: Iterable[Transaction], moved: dict[Key, str]) -> list[Transaction]:
    """`rows` with every moved (code, currency) under its listing."""
    return [
        dataclasses.replace(t, ticker=moved[(t.ticker, t.currency)])
        if (t.ticker, t.currency) in moved
        else t
        for t in rows
    ]


def relabel_skipped(skipped: list[dict], moved: dict[Key, str]) -> None:
    """Move the statement's split rows with their trades, in place: validation
    derives a split's ratio from the shares held under the same label."""
    for s in skipped:
        if "SPLIT" not in str(s.get("type", "")).upper():
            continue
        code = str(s.get("ticker") or "").upper()
        cur = str(s.get("currency") or "").upper()
        for (c, currency), symbol in moved.items():
            if code == c and cur in ("", currency):
                s["ticker"] = symbol
                break
