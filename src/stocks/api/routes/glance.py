"""The dashboard's opening: the briefing, the movers, the 52-week edges.

Three small reads rather than one "home" blob, because they are three different
facts with three different lifetimes — a briefing is written once a day, movers
change every few minutes, and an extreme changes on a close. A client that wants
all three asks for all three; one that only shows movers does not pay for a
model's prose. The one write here, `POST /daily`, is what asks for that prose;
the machinery behind it is `views/briefing.py`.

The rest of that page is already here: the KPI row is `/portfolio/summary` and
`/portfolio/performance`, the transactions strip is `/portfolio/transactions`,
the calendar is `/earnings`, the groups are `/watchlist` with their closes at
`/home/closes`.
"""

from __future__ import annotations

from typing import Annotated

import pandas as pd
from fastapi import APIRouter, HTTPException, Query, status

from stocks import loaders
from stocks.analysis.portfolio import (
    market_active,
    market_live,
    money_change,
    ticker_changes,
    ticker_day_changes,
)
from stocks.api.deps import Account, Base, CardWrite, Writer, reporting_currency
from stocks.cache import ttl_cache
from stocks.jsonsafe import num as _num
from stocks.schemas import (
    DailyAnalysis,
    DailyCard,
    Extreme,
    Extremes,
    Mover,
    Movers,
)
from stocks.views import book_moves, briefing, daily_card, home

router = APIRouter(tags=["glance"])

# The windows the dashboard offers, in calendar days. Named so "week" means the
# same five days here as it does on the page.
WINDOWS = {"day": 1, "week": 7, "month": 30}

# How many names each side of a movers card can show. The card draws as many
# rows as the 52-week card beside it, from 3 up to this; more and it stops
# being a glance. `all=true` lifts the cut for the card's "show all".
SHOWN = 7

# The movers answer, memoized whole. Home polls it once a minute and the quote
# board's rows live a minute (`data.quotes.LIVE_AGE_S`), so nearly every poll
# used to pay a Yahoo round trip inline (prod: p50 349 ms, p90 2.5 s). Past
# the ttl the last answer is served at once while a background refresh
# replaces it; `quoted_at` still says how old its prices are. A write rekeys
# it by mtime, and Home's refresh button clears it.
MOVERS_TTL_S = 30.0
MOVERS_STALE_S = 90.0

# How close to an extreme still counts as being at it — `views/home.py` owns the
# number, because the daily card's 52-week line reads the same scan.
EDGE_BAND = home.EDGE_BAND

Lang = Annotated[
    str,
    Query(
        min_length=2,
        max_length=8,
        description="Language the card is judged, and written, in.",
    ),
]


@router.get("/daily", response_model=DailyCard, summary="Today's briefing")
def card(account: Account, lang: Lang = "en") -> DailyCard:
    """The card on screen right now, and whether a better one is coming.

    Freshness is not just the date. The card is prose, so a reader who switched
    the app to Spanish should not be left with yesterday's English briefing; and
    a card written before the open quotes the previous close, so once the next
    session lands its every figure is a day behind while the calendar date has
    not moved yet. Both are checked here.

    Never writes, never spends: this is what a client polls while `POST /daily`
    has a generation out, and it reports that generation — `pending` while it
    runs, and the computed card when the model gave nothing back.
    """
    return daily_card.status(account, lang)


@router.post("/daily", response_model=DailyCard, summary="Have today's written")
def write_card(
    account: CardWrite,
    lang: Lang = "en",
    force: Annotated[
        bool,
        Query(
            description=(
                "Regenerate: write a new card even when today's stands, and "
                "abandon one already being written."
            )
        ),
    ] = False,
) -> DailyCard:
    """Today's card, written if it has to be.

    In order: a generation already out is reported, not doubled; a stored card
    that still stands comes back and spends nothing; a key already tried today
    comes back as the computed card rather than trying the same dead provider
    again. Only then are the facts built and one generation started, and the
    request waits `briefing.GRACE_S` for it — past that the answer is `pending`
    with the computed card in hand, and `GET /daily` is the poll.

    `force` is the Regenerate button: it outranks all of the above. A session
    only — the generation spends this account's free allowance and writes
    daily_action.json, neither of which a bearer token may do.
    """
    return daily_card.request(account, lang, force=force)


@router.post(
    "/daily/analysis",
    response_model=DailyAnalysis,
    summary="The analysis behind one line of the card",
)
def card_analysis(
    account: Writer,
    key: Annotated[str, Query(max_length=120, description="The line's `key`.")],
) -> DailyAnalysis:
    """The comparison behind one line of the stored card, written on the
    first ask and stored with it.

    A POST because the first one spends: it fetches the line's evidence
    (peers, sector, index, fundamentals, the tax arithmetic…) and makes one
    free-chain call. Every later call — a second click, another device —
    reads the stored analysis and spends nothing. Synchronous: the reader
    clicked and is waiting on the line, and a model that does not answer
    leaves the computed analysis, so this always ends in one. 404 when the
    card has no line `key` with a trigger behind it.
    """
    from stocks import userprefs

    prefs = userprefs.load_prefs(account.prefs)
    found = briefing.analysis(account, prefs, key)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such line on today's card.")
    card, body = found
    return DailyAnalysis(
        key=key,
        day=card.day,
        source=body.get("source") or None,
        verdict=str(body.get("verdict") or ""),
        points=list(body.get("points") or []),
        tables=list(body.get("tables") or []),
        as_of=body.get("as_of") or None,
    )


@router.get("/movers", response_model=Movers, summary="What moved")
def movers(
    account: Account,
    window: Annotated[str, Query(description="day | week | month.")] = "day",
    base: Base = None,
    every: Annotated[
        bool,
        Query(
            alias="all",
            description=f"Every name that moved, not only the {SHOWN} strongest a side.",
        ),
    ] = False,
) -> Movers:
    """The book's best and worst names over one window, and the book itself.

    The book's move comes back as both money and a percentage, because a tile
    that shows only the percentage twice is showing one thing twice: `amount`
    is what moved, `basket` is what that was worth relatively. The currency
    matters to both — the basket is valued in the reporting currency, so a
    position's move includes its FX move, which is how the book is judged.

    The book's own figure is `book_moves`' — the one the daily card and the
    Today page print: the day off the basket's last session, the week and
    the month on the book's own money (`money_change`), so a €12k book that
    took €38k on a Monday does not read "+316% this week" with the market
    flat. The names are ranked on a basket held at today's quantities
    (`loaders.basket_values`), over the same window.

    The day window is the one that cannot be read off closes alone. Outside a
    regular session the newest daily bar is stale or flat, and the basket then
    reports a book that never moved — so the names whose own exchange is shut
    are re-read from `session_quotes`: the live pre/after-hours move while
    there is one, the last completed session afterwards. The names trading now
    get their last bar moved to the shared quote board's price (`live_frame`),
    so a client polling this once a minute sees a minute-old book without the
    book being rebuilt. `as_of` says which session that was, `quoted_at` when
    the oldest moving price was read, and `unpriced` how much of the book is
    missing from all of it.

    Each side is cut to its `SHOWN` strongest unless `all` is set, which is
    what Home's card asks for: it draws every name that moved.
    """
    if window not in WINDOWS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"window must be one of {', '.join(WINDOWS)}",
        )
    db = str(account.db)
    ccy = reporting_currency(account, base)
    return movers_answer(db, loaders.db_mtime(db), ccy, window, every)


@ttl_cache(MOVERS_TTL_S, max_entries=64, stale_s=MOVERS_STALE_S)
def movers_answer(db: str, mtime: float, ccy: str, window: str, every: bool) -> Movers:
    """`movers`' answer for one book, currency, window and cut."""
    days = WINDOWS[window]
    held = loaders.ledger_state(db, mtime, ccy).positions
    frame = loaders.basket_values(db, mtime, ccy).dropna(how="all")
    answer = Movers(
        window=window,
        base=ccy,
        positions=len(held),
        unpriced=len([p for p in held if p.ticker not in frame.columns]),
    )
    if frame.empty:
        return answer

    live: dict[str, dict] = {}
    if days <= 1:
        frame, live = book_moves.live_frame(frame, db, mtime)
    quotes = book_moves.session_quotes(frame) if days <= 1 else None
    frame, waiting = book_moves.settled(frame, quotes, db, mtime)
    answer.waiting = len(waiting)

    premarket: set[str] = set()
    alone: dict[str, float] = {}
    if days <= 1:
        changes = ticker_day_changes(frame, quotes)
        whole = book_moves.day(frame, quotes)
        # Before the open a name's own day is a few premarket prints, so its row
        # reads the last session with the premarket on top. The rows only: the
        # book's own day above (`whole`) stays the move since the last close.
        # The premarket by itself rides along (`alone`) for the card's
        # "pre only" reading, kept before the compounding overwrites it.
        for ticker, quote in (quotes or {}).items():
            if quote.get("session") != "pre":
                continue
            if ticker not in changes.index or pd.isna(changes[ticker]):
                continue
            alone[str(ticker)] = float(changes[ticker])
            prior = quote.get("prior")
            if prior is None:
                continue
            changes.loc[ticker] = (1 + changes[ticker]) * (1 + prior) - 1
            premarket.add(ticker)
    else:
        changes = ticker_changes(frame, days)
        hist = loaders.history(db, mtime, ccy)[0]
        whole = money_change(None if hist.empty else hist, days)
    changes = changes.dropna().sort_values(ascending=False)

    def mover(ticker, pct) -> Mover:
        # Only today's figure can be a stale close, so the day column alone is
        # dimmed, for names whose market is not active right now.
        live = market_active(str(ticker)) if days <= 1 else None
        return Mover(
            ticker=str(ticker),
            pct=float(pct),
            active=live,
            premarket=ticker in premarket,
            pre_pct=alone.get(str(ticker)),
            in_session=market_live(str(ticker)) if days <= 1 else None,
        )

    cut = None if every else SHOWN
    answer.gainers = [mover(t, v) for t, v in changes[changes > 0].iloc[:cut].items()]
    answer.losers = [
        mover(t, v) for t, v in changes[changes < 0].sort_values().iloc[:cut].items()
    ]
    if whole:
        answer.amount, answer.basket = _num(whole[0]), _num(whole[1])
    answer.as_of = _as_of(frame, quotes)
    if days <= 1:
        answer.quoted_at = book_moves.quoted_at(live, quotes)
    return answer


def _as_of(frame: pd.DataFrame, quotes: dict[str, dict] | None) -> str | None:
    """Which session the figures are from: the quotes' own, else the last bar.

    The quotes agree with each other in practice (they are one burst against
    one clock) but not necessarily with the bars, and the newest of the two is
    the one a reader is looking at.
    """
    stamps = {q["as_of"] for q in (quotes or {}).values() if q.get("as_of")}
    if stamps:
        return max(stamps)
    return str(pd.Timestamp(frame.index[-1]).date()) if len(frame.index) else None


@router.get("/extremes", response_model=Extremes, summary="At a 52-week edge")
def extremes(account: Account) -> Extremes:
    """Held and favourite names sitting within 2% of a 52-week high or low.

    Home's scope, not the whole watchlist: the book's own positions —
    whether or not they are on the list — plus the starred names, crypto left
    out (`home.extremes_scope`). A guest holds nothing, so theirs is the shared
    list's favourites. The year of closes is the page's one bulk download
    (`home.closes_tuple`), the same entry the watchlist rows read.

    `distance` is null at or beyond the edge, which is a different fact from
    being 0% away from it; `scanned: 0` means there was nothing to look at.
    """
    entries = home.holdings(account)
    owned = home.held(account)
    scope = home.extremes_scope(entries, owned)
    if not scope:
        return Extremes(scanned=0)
    year = home.year_closes(home.closes_tuple(entries, owned), *home.book(account))
    return Extremes(
        scanned=len(scope),
        extremes=[
            Extreme(ticker=ticker, price=price, edge=edge, distance=distance)
            for ticker, price, edge, distance in home.scan_extremes(scope, year)
        ],
    )
