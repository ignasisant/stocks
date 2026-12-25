"""Whether one row's price is a misread number, asked of that day's close.

`doubts` asks whether a *name* is right, and one fill that agrees clears it.
A row can be wrong on its own: a statement that prints "383,3" read as 3833
books one buy at ten times its price between nine good ones, whichever parser
read the file. That row changes the average cost, the gain and the tax, and
nothing said so.

So every buy and sale is held to the close of its day, and only a gross gap is
doubted: `GROSS` times off either way, never an ugly session. Two readings
count as a misread number:

* the gap is a power of ten (a comma or a dot read wrong), or
* the same name's other fills sit on their closes and this one does not.

A name with every fill off is not one bad number: it is another listing, a
split or another company, which `doubts`, `corporate` and the venue picker
own. A gap the size of a later split is the split's. In a currency quoted in
hundredths (pence), a hundredfold is the unit.

One bulk request for the whole statement, bounded, and nothing when Yahoo is
throttled: "could not ask" is not a doubt. It is not a pass either: `review`
says so (`Reviewed.unasked`) and the page tells the reader the prices were not
held to the market, rather than confirming a book nobody checked. A warning,
never an error: the row still imports, and the reader is asked about it first.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import pandas as pd

from stocks import obs
from stocks.api.routes.import_statement.doubts import _split_sized
from stocks.api.routes.import_statement.lookups import LOOKUP_BUDGET_S, _within
from stocks.data import crypto, fetch, fx, symbols
from stocks.portfolio import consistency, venue
from stocks.portfolio.validate import Checked, Issue

ISSUE = "validate.price_doubt"
# The bulk download's own clock. Under the page's patience: the preview has
# lookups of its own before this one. Six seconds was what a warm host needs;
# a cold one with fifty names ran past it and the check vanished unsaid.
BUDGET_S = 9.0
# What the wait around it adds, so the download's own verdict is the one read.
_GRACE_S = 1.0
# The most names one statement is priced for; the rest are not doubted. They go
# in one bulk request, so this caps its size and not a count of round trips.
MAX_NAMES = 150
# How many rows one preview asks about. Past this the file is misread whole
# (a wrong column), and a question per row is not the way to say so.
MAX_ROWS = 8

GROSS = 3.0
# How near a close a fill, or a fill with its comma moved, has to sit.
NEAR = 0.35
# A close is read from the last session up to this many days before the trade.
_STALE_DAYS = 7
_PERIODS = ((365, "1y"), (730, "2y"), (1825, "5y"), (3650, "10y"))


@dataclass(frozen=True)
class PriceDoubt:
    """A fill its day does not back."""

    close: float  # that day's close, in the row's currency
    fixed: float | None  # the price with its comma moved, when that one fits


def moved_comma(price: float, close: float) -> float | None:
    """`price` times the power of ten that lands it near `close`, if one does."""
    shift = round(math.log10(close / price))
    if not shift:
        return None
    fixed = price * 10.0**shift
    return round(fixed, 6) if abs(fixed / close - 1) <= NEAR else None


def verdicts(
    fills: list[tuple[str, float]],
    close: Callable[[str, float], float | None],
    splits: Callable[[], list[tuple[str, float]]],
) -> list[PriceDoubt | None]:
    """One name's fills (day, price), each held to `close(day, price)`."""
    closes = [close(day, price) for day, price in fills]
    gaps = [p / c if c else None for (_, p), c in zip(fills, closes, strict=True)]
    priced = [g for g in gaps if g is not None]
    near = sum(1 for g in priced if abs(g - 1) <= NEAR)
    off = [g is not None and not 1 / GROSS < g < GROSS for g in gaps]
    out: list[PriceDoubt | None] = [None] * len(fills)
    if not any(off) or (len(priced) > 1 and near == 0):
        return out
    events = splits()
    for i, ((day, price), c) in enumerate(zip(fills, closes, strict=True)):
        if not off[i] or not c:
            continue
        if _split_sized(price / c, events, day):
            continue
        fixed = moved_comma(price, c)
        if fixed is None and near <= sum(off):
            continue
        out[i] = PriceDoubt(close=c, fixed=fixed)
    return out


def _period(oldest: str) -> str:
    age = (date.today() - date.fromisoformat(oldest[:10])).days + _STALE_DAYS
    return next((name for days, name in _PERIODS if age <= days), "max")


def _closer(bars: pd.DataFrame) -> Callable[[str], float | None]:
    if "Close" not in bars:
        return lambda day: None
    series = bars["Close"].dropna()
    days = [str(pd.Timestamp(when).date()) for when in series.index]

    def close(day: str) -> float | None:
        i = pd.Index(days).searchsorted(day, side="right") - 1
        if i < 0:
            return None
        gap = date.fromisoformat(day) - date.fromisoformat(days[i])
        return float(series.iloc[i]) if gap.days <= _STALE_DAYS else None

    return close


def _comparable(ticker: str, currency: str) -> bool:
    """Whether the line's quotes can be read in the row's currency at all."""
    symbol = fetch.resolve(ticker)
    if crypto.is_crypto(ticker) or symbols.is_isin(symbol):
        return False
    return "." not in symbol or symbols.on_venues(symbol, currency)


def _in_units(closed, currency: str):
    """Pence and pounds: the close in whichever unit the price was written."""

    def close(day: str, price: float) -> float | None:
        last = closed(day)
        if not last or currency not in venue.MINOR_UNIT:
            return last
        return min(
            (last * unit for unit in (1.0, 0.01, 100.0)),
            key=lambda c: abs(math.log(price / c)),
        )

    return close


@dataclass(frozen=True)
class Reviewed:
    """What holding a statement's prices to the market came to."""

    doubted: int  # rows warned about
    unasked: bool  # there were prices to hold, and the closes could not be had


def find(rows: list[Checked]) -> dict[int, PriceDoubt] | None:
    """`id(row)` -> `PriceDoubt`, for the rows whose own day denies them.

    None when there were prices to ask about and no close came back: Yahoo is
    cooling down, or the download ran out of time."""
    names: dict[venue.Key, list[Checked]] = {}
    for c in rows:
        tx = c.tx
        if tx.action in ("buy", "sell") and tx.price > 0 and _comparable(
            tx.ticker, tx.currency
        ):
            names.setdefault((tx.ticker, tx.currency), []).append(c)
    names = dict(sorted(names.items())[:MAX_NAMES])
    if not names:
        return {}
    if fetch.throttle_remaining() > 0:
        return None
    oldest = min(c.tx.date for group in names.values() for c in group)
    bars = _within(
        lambda: fetch.fetch_many(
            sorted({ticker for ticker, _ in names}),
            period=_period(oldest),
            auto_adjust=False,
            budget=BUDGET_S,
            attempts=1,
            trip=False,
            alert=False,
        ),
        BUDGET_S + _GRACE_S,
        {},
        names=len(names),
    )
    if not any(not frame.empty for frame in bars.values()):
        return None
    found: dict[int, PriceDoubt] = {}
    for (ticker, currency), group in names.items():
        if ticker not in bars or bars[ticker].empty:
            continue
        closed = _closer(bars[ticker])
        if "." not in fetch.resolve(ticker):
            closed = _dollars_in(closed, currency)
        close = _in_units(closed, currency)
        fills = [(c.tx.date[:10], c.tx.price) for c in group]
        said = verdicts(
            fills,
            close,
            lambda ticker=ticker: _within(
                lambda: fetch.splits(ticker), LOOKUP_BUDGET_S, [], ticker=ticker
            ),
        )
        for c, doubt in zip(group, said, strict=True):
            if doubt:
                found[id(c)] = doubt
    return found


def _dollars_in(closed, currency: str):
    """A bare line is a dollar one: its closes at the day's rate."""

    def rate(cur: str, day: str) -> float | None:
        return _within(
            lambda: fx.rate_on(day, "USD", cur), LOOKUP_BUDGET_S, None, currency=cur
        )

    read = venue.in_currency(lambda _, day: closed(day), rate, currency)
    return lambda day: read("", day)


def _said(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") if value < 10 else f"{value:.2f}"


def flag(rows: list[Checked], doubted: list[str]) -> int:
    """Warn on each row whose price is doubted; how many there were."""
    return review(rows, doubted).doubted


def review(rows: list[Checked], doubted: list[str]) -> Reviewed:
    """Warn on each row whose price is doubted, and say whether the market
    could be asked at all. A name already in doubt (`doubts`) gets one
    question, not two."""
    try:
        found = find([c for c in rows if c.tx.ticker not in doubted])
    except Exception as exc:  # noqa: BLE001 — a check, never the preview's failure
        obs.error("api.import_price_doubt_failed", exc)
        return Reviewed(0, True)
    if found is None:
        obs.warn("import.price_doubts_unasked", rows=len(rows))
        return Reviewed(0, True)
    if len(found) > MAX_ROWS:
        obs.warn("import.price_doubts_many", n=len(found), rows=len(rows))
    hit = [c for c in rows if id(c) in found][:MAX_ROWS]
    for c in hit:
        doubt = found[id(c)]
        c.issues.append(
            Issue(
                "warning",
                "price",
                ISSUE,
                {
                    "ticker": c.tx.ticker,
                    "date": c.tx.date,
                    "price": _said(c.tx.price),
                    "close": _said(doubt.close),
                    "currency": c.tx.currency,
                    **({"fixed": doubt.fixed} if doubt.fixed else {}),
                },
            )
        )
        consistency.report(
            "price_doubt",
            source="import",
            ticker=c.tx.ticker,
            key=c.tx.date,
            off=round(c.tx.price / doubt.close, 3),
        )
    return Reviewed(len(hit), False)
