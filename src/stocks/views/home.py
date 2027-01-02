"""The Home page's scopes and frames, shared by the routes that draw it.

The watchlist rows, the 52-week scan and the daily card have to read the same
scope: one set of held names, one year of closes, one enriched positions
frame. Over HTTP those are three
routes (`/home/closes`, `/extremes`, `/daily`), and the moment each of them
decides its own scope they disagree — which is exactly how `/extremes` came to
scan the whole watchlist, crypto pairs included, while missing a held name the
reader never starred. So the decisions live here, once, and every route asks.

Two of them are worth saying out loud:

* **A guest holds nothing.** Home reads the ledger only for a signed-in
  account: the demo book a guest can open on Portfolio is not *their* book,
  and Home does not pretend it is. The guest's Home is the shared watchlist
  and nothing else.
* **One year-of-closes download per page.** The watchlist rows and the 52-week
  scan both read `closes_tuple()`, the watchlist plus every held non-crypto
  name, so a held name missing from the list rides along in the same bulk
  request instead of costing a second one, which is the reason the page
  stopped getting itself rate-limited.
"""

from __future__ import annotations

import pandas as pd

from stocks import accounts, loaders
from stocks.analysis.portfolio import market_live, quoted_value, value_weights
from stocks.config import Holding, load_watchlist
from stocks.data.crypto import is_crypto

# How close to an extreme still counts as being at it. A stock 1.4% off its
# 52-week high is at its high in every sense a reader cares about.
EDGE_BAND = 0.02


def is_guest(paths) -> bool:
    """True for the shared anonymous directory — see the module docstring."""
    return paths.root == accounts.GUEST_DIR


def held(paths) -> set[str]:
    """Tickers with an open position in this account's own book.

    Offline (`loaders.held` replays with an identity converter), so asking costs
    no FX and no prices. Empty for a guest, whose "book" is the demo one.
    """
    if is_guest(paths):
        return set()
    db = str(paths.db)
    return set(loaders.held(db, loaders.db_mtime(db)))


def holdings(paths) -> list[Holding]:
    """The watchlist entries, or none when the file is missing or unreadable.

    A broken watchlist must not take the whole Home down with it; the page's
    own empty state is the honest answer to a list nobody can read.
    """
    try:
        return load_watchlist(paths.watchlist)
    except Exception:  # noqa: BLE001 — the page degrades, it does not fail
        return []


def closes_tuple(entries: list[Holding], owned: set[str]) -> tuple[str, ...]:
    """The one set of names the page downloads a year of closes for.

    The watchlist (crypto included — its rows still show a last close) plus the
    held names that are not crypto. Sorted, because it is a cache key.
    """
    return tuple(
        sorted({h.ticker for h in entries} | {t for t in owned if not is_crypto(t)})
    )


def extremes_scope(entries: list[Holding], owned: set[str]) -> tuple[str, ...]:
    """Held ∪ favourites, crypto excluded.

    Not the whole watchlist: a name somebody added once and never starred is
    not one they want a card about, and the scan stays small. Crypto has no
    meaningful 52-week story here (a pair that doubled in a month is at its
    high every other week) so it is skipped.
    """
    favourites = {h.ticker for h in entries if h.favorite}
    return tuple(sorted(t for t in owned | favourites if not is_crypto(t)))


def book(paths) -> tuple[str | None, float]:
    """`(db, mtime)` for the loaders keyed on a book; `(None, 0.0)` for a guest,
    whose Home reads the shared list and no ledger."""
    if is_guest(paths):
        return None, 0.0
    db = str(paths.db)
    return db, loaders.db_mtime(db)


def _year(series) -> list[float]:
    """The last twelve months of a close series as floats, oldest first."""
    close = pd.Series(series).dropna()
    if close.empty:
        return []
    if isinstance(close.index, pd.DatetimeIndex):
        close = close[close.index >= close.index[-1] - pd.DateOffset(years=1)]
    return [float(v) for v in close]


def year_closes(
    tickers: tuple[str, ...], db: str | None = None, mtime: float = 0.0
) -> dict[str, list[float]]:
    """A year of daily closes per name, oldest first, NaNs dropped.

    As-printed prices, which is what a 52-week high means. Names the ledger
    holds are sliced out of the book's own download (`held_printed_closes`,
    hot after the glance card); only the rest go through `watchlist_closes`.
    On a book whose positions are also on the list — the common case — that
    halves what Home asks Yahoo for. Guests (`db` None) read the watchlist
    download alone. A book download that is refused (throttled) sends every
    name through the watchlist path instead, so this never fails on its own.
    """
    if not tickers:
        return {}
    out: dict[str, list[float]] = {}
    if db:
        wanted = set(tickers)
        try:
            printed = loaders.held_printed_closes(db, mtime)
        except Exception:  # noqa: BLE001 — the list download is the fallback
            printed = {}
        for ticker, series in printed.items():
            if ticker in wanted and (values := _year(series)):
                out[str(ticker)] = values
    rest = tuple(t for t in tickers if t not in out)
    for ticker, series in loaders.watchlist_closes(rest).items() if rest else ():
        if values := _year(series):
            out[str(ticker)] = values
    return out


def scan_extremes(
    tickers: tuple[str, ...], year: dict[str, list[float]]
) -> list[tuple[str, float, str, float | None]]:
    """(ticker, last close, "high"/"low", distance) within EDGE_BAND of an edge.

    The tuple shape is on purpose: it is what `chat.daily.build_facts` and
    `chat.signals` read, so the daily card is fed the very rows the extremes
    card shows. Distance is None at or beyond the
    extreme — a different fact from being 0% away. Highs come first, then
    lows, each run nearest its edge first.
    """
    out: list[tuple[str, float, str, float | None]] = []
    for ticker in tickers:
        closes = year.get(ticker) or []
        if len(closes) < 2:
            continue
        last, high, low = closes[-1], max(closes), min(closes)
        if high and last >= high * (1 - EDGE_BAND):
            out.append((ticker, last, "high", None if last >= high else last / high - 1))
        elif low and last <= low * (1 + EDGE_BAND):
            out.append((ticker, last, "low", None if last <= low else last / low - 1))
    return sorted(out, key=lambda row: (row[2] != "high", abs(row[3] or 0.0)))


def last_closes(
    tickers: list[str], year: dict[str, list[float]]
) -> dict[str, tuple[float | None, float | None, str | None]]:
    """{ticker: (last close, day %, as_of)}, with an off-session rule.

    Close-to-close from the daily bars, except for names whose own exchange is
    not in a regular session right now: there the newest bar can be a flat
    premarket 0%, so the move is re-read from one quote burst — the live
    pre/after-hours move while there is one, the last completed session once
    those windows shut. Only the percentage is overridden; the price column is
    still the *close*, which is what its header says.
    """
    off = tuple(t for t in tickers if not market_live(t))
    quotes: dict[str, dict] = {}
    if off:
        try:
            quotes = loaders.quotes(off)
        except Exception:  # noqa: BLE001 — a throttled burst keeps the bars
            quotes = {}
    out: dict[str, tuple[float | None, float | None, str | None]] = {}
    for ticker in tickers:
        closes = year.get(ticker) or []
        last = closes[-1] if closes else None
        day = closes[-1] / closes[-2] - 1 if len(closes) >= 2 and closes[-2] else None
        quote = quotes.get(ticker) or {}
        as_of = None
        if quote.get("pct") is not None:
            day = float(quote["pct"])
            as_of = quote.get("as_of")
        out[ticker] = (last, day, as_of)
    return out


# The watchlist row's second read, all of it from the year of closes the row
# already downloads plus the reader's own buy rules: nothing here asks Yahoo.
MONTH_BARS = 21  # trading sessions in a calendar month
SPARK_BARS = 22  # the month's line: its first close and the 21 after it
# A day move this many times the name's usual daily swing is flagged: a split
# or a bad print reads the same as news, and either way the reader should look.
ODD_MOVE_Z = 5.0
MIN_SWING_BARS = 60  # fewer returns than this and "usual" is not measured
# A buy zone this close (percent of price, or points of drawdown) is "near".
NEAR_ZONE = 10.0


def month_move(closes: list[float]) -> float | None:
    """Last close against the close a month of sessions back, as a fraction."""
    if len(closes) <= MONTH_BARS or not closes[-MONTH_BARS - 1]:
        return None
    return closes[-1] / closes[-MONTH_BARS - 1] - 1


def move_size(closes: list[float], day: float | None) -> float | None:
    """How many usual daily swings `day` is: the day move over the standard
    deviation of the year's daily returns before it. None when there is too
    little history to call anything usual."""
    if day is None or len(closes) < MIN_SWING_BARS + 2:
        return None
    returns = pd.Series(closes[:-1]).pct_change().dropna()
    swing = float(returns.std())
    if not swing or swing != swing:
        return None
    return round(abs(day) / swing, 1)


def buy_zone(rules: list[dict], closes: list[float]) -> dict | None:
    """Where a name stands against the reader's buy rules (`journal.rule_row`s).

    `met` once any rule is met — stored as hit by the night check, or a price
    rule the closes already satisfy; `near` when the closest price rule is
    within NEAR_ZONE; `far` otherwise. `gap` is the price rule's distance
    (percent of price for `buy_below`, points for `buy_drawdown_high`), None
    for a rule only the night check can read. None without any buy rule."""
    from stocks.chat import journal

    if not rules:
        return None
    measured: list[tuple[dict, float | None, bool]] = []
    for row in rules:
        gap, met = None, row.get("state") == "hit"
        level = row.get("level")
        if row.get("rule") in journal.BUY_PRICE_RULES and level is not None:
            reading = journal.measure_rule(row["rule"], float(level), closes, None)
            if reading is not None:
                gap, met = reading[1], met or reading[2]
        measured.append((row, gap, met))
    met = [m for m in measured if m[2]]
    priced = sorted((m for m in measured if m[1] is not None), key=lambda m: m[1])
    if met:
        # A price rule met is the zone itself; a fundamental one is half of it.
        row, gap, _ = next((m for m in met if m[1] is not None), met[0])
        state = "met"
    elif priced:
        row, gap, _ = priced[0]
        state = "near" if gap is not None and gap <= NEAR_ZONE else "far"
    else:
        row, gap, state = measured[0][0], None, "far"
    return {"state": state, "rule": row.get("rule"), "level": row.get("level"),
            "gap": gap, "since": row.get("since"), "met": len(met),
            "rules": len(rules)}


def _regular_move(quote: dict) -> float | None:
    """The regular session's own move behind an extended-hours quote, or None
    when the quote is the regular session's or does not say."""
    basis, pct = quote.get("basis"), quote.get("pct")
    if basis == "pre":
        return quote.get("prior")
    price, regular = quote.get("price"), quote.get("regular")
    if basis != "post" or pct is None or not price or not regular:
        return None
    return (1 + float(pct)) * float(regular) / float(price) - 1


def enriched(db: str, mtime: float, base: str) -> pd.DataFrame:
    """The positions frame plus weight / day / day_pct / day_asof /
    day_basis, by weight.

    The frame the daily card's facts and signals are written from. The day
    move is the basket's last two bars (FX included), re-read from the quote
    burst for names whose exchange is shut, and dated with the session it
    belongs to so the card never calls a last-completed-session move "today".
    `day_basis` says which price it runs to ("pre", "post" or "regular",
    `analysis.portfolio.quote_snapshot`): overnight a report's reaction is in the
    after-hours print, and the chat says so. `day_regular` is then the regular
    session's own move: the one an after-hours price was added to, or the one
    before a premarket (`_regular_move`).

    A copy, always: `positions_table` is a cached frame shared by every reader
    of this book, and adding columns to it in place would leak this route's
    arithmetic into the next request's positions.
    """
    tbl = loaders.positions_table(db, mtime, base).copy()
    if tbl.empty:
        return tbl
    tbl["weight"] = value_weights(tbl)
    vals = loaders.basket_values(db, mtime, base).dropna(how="all")
    tbl["day_asof"] = None
    tbl["day_basis"] = "regular"
    tbl["day_regular"] = float("nan")
    if len(vals) >= 2:
        last, prev = vals.iloc[-1], vals.iloc[-2]
        tbl["day"] = (last - prev).reindex(tbl.index)
        tbl["day_pct"] = (last / prev - 1).reindex(tbl.index)
        stamp = str(pd.Timestamp(vals.index[-1]).date())
        tbl["day_asof"] = pd.Series(stamp, index=tbl.index).where(tbl["day_pct"].notna())
    else:
        tbl["day"] = tbl["day_pct"] = float("nan")
    off = tuple(str(t) for t in tbl.index if not market_live(str(t)))
    if off:
        try:
            quotes = loaders.quotes(off)
        except Exception:  # noqa: BLE001 — the bars stand when the burst fails
            quotes = {}
        for ticker, quote in quotes.items():
            if ticker not in tbl.index or quote.get("pct") is None:
                continue
            pct = float(quote["pct"])
            tbl.at[ticker, "day_pct"] = pct
            tbl.at[ticker, "day_asof"] = quote.get("as_of")
            tbl.at[ticker, "day_basis"] = quote.get("basis") or "regular"
            regular = _regular_move(quote)
            if regular is not None:
                tbl.at[ticker, "day_regular"] = regular
            value = tbl.at[ticker, "value"]
            tbl.at[ticker, "day"] = (
                quoted_value(value, quote) * pct / (1 + pct)
                if pd.notna(value) and pct != -1
                else float("nan")
            )
    return tbl.sort_values("weight", ascending=False, na_position="last")
