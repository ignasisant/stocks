"""One company's page: its bars, its live quote, its calendar, your position.

Split along the same lines the Ticker page redraws: the range control changes
the bars and nothing else, so the bars are their own request. What is *not*
split off is presentation — no hover strings, no formatted money, no colours.
A day move is a fraction and a session label; how it reads in Spanish is the
client's problem, and duplicating that here is how two front ends start
disagreeing about what a number says.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import asdict
from datetime import UTC, date, timedelta
from typing import Annotated, Literal, cast

import pandas as pd
from fastapi import APIRouter, HTTPException, Path, Query, status

from stocks import accounts, loaders, obs
from stocks.analysis import (
    aftermath,
    crypto_market,
    downside,
    levels,
    payout,
    review,
    statements,
)
from stocks.analysis.compare import (
    INDICES,
    OFFERED_PEERS,
    OPENING_PEERS,
    day_index,
    rates_into,
)
from stocks.analysis.compare import MAX_OTHERS as MAX_COMPARED
from stocks.analysis.compare import RANGES as COMPARE_RANGES
from stocks.analysis.compare import lines as compare_lines
from stocks.analysis.fund_capture import SHORT_WINDOW
from stocks.analysis.fundamentals import (
    annual_financials,
    quarterly_eps,
    verdict,
)
from stocks.analysis.history import (
    PERIODS,
    bar_interval,
    coarsen,
    listed,
    rangebreaks,
    ranges,
)
from stocks.analysis.moat import PILLAR_WEIGHTS, moat_score
from stocks.analysis.portfolio import first_owned
from stocks.analysis.sentiment import SECTOR_ETFS
from stocks.api.deps import Account, Base, Writer, reporting_currency
from stocks.cache import carried
from stocks.config import CURRENCIES
from stocks.data import shorts as short_data
from stocks.data.asset_kind import BOND_FUND, CRYPTO, FUND_KINDS, MONEY_MARKET
from stocks.data.bafin import insider_transactions as bafin_transactions
from stocks.data.cnmv import insider_transactions as cnmv_transactions
from stocks.data.cnmv import spanish_listing
from stocks.data.crypto import COIN_CATEGORY, CYCLE_EVENTS, is_crypto, split_pair
from stocks.data.estimates import (
    estimate_currency,
    projection,
)
from stocks.data.funds import is_fund
from stocks.data.insiders import (
    CODE_LABELS,
    buy_pattern,
    foreign_issuer,
    stake_change,
    summarize,
    with_roles,
)
from stocks.data.listing import listing_currencies, major_per_quote, quote_unit
from stocks.data.symbols import is_nav_line
from stocks.jsonsafe import num as _num
from stocks.portfolio import platforms
from stocks.portfolio.custody import UNKNOWN as BROKER_UNKNOWN
from stocks.portfolio.custody import mix as custody_mix
from stocks.portfolio.restate import restate_position, restate_trades
from stocks.schemas import (
    About,
    Analysts,
    AnnualRow,
    AssetStats,
    Bars,
    BigHolders,
    CashYield,
    ClosedEnd,
    CompareLine,
    CompareOffer,
    Comparison,
    Custodian,
    CycleEvent,
    Dcf,
    DividendRecord,
    DividendRow,
    Downside,
    DownsideStep,
    EarningsEvent,
    EarningsReaction,
    EntryCheck,
    EntryFit,
    EuShortPositions,
    FeedFiling,
    FeedHeadline,
    FinancialHealth,
    Financials,
    Fund,
    FundCapture,
    FundFit,
    FundHolding,
    FundOverlap,
    FundSectorRow,
    FundWrapper,
    HealthSignal,
    Holder13F,
    InsiderAftermath,
    InsiderAfterRow,
    Insiders,
    InsiderSummary,
    InsiderTrade,
    Levels,
    MarginRow,
    Margins,
    Metrics,
    Moat,
    MoatPillar,
    NewsFeed,
    OptionsView,
    PayRow,
    Peer,
    Peers,
    PriceCheck,
    PriceEvents,
    PriceLevel,
    Profile,
    ProjectedRow,
    Quote,
    ReactionRow,
    ShortHolderRow,
    Shorts,
    SourceCheck,
    SourcedFigure,
    StockPay,
    TargetHistory,
    TargetMonth,
    TickerPosition,
    TickerSplit,
    TickerSplitPick,
    TickerSplits,
    TickerSplitsApplied,
    Trade,
    Trend,
    TrendCheck,
    UsShortInterest,
    Valuation,
)
from stocks.views import ticker as reads
from stocks.views.ticker import at_live, live_prices

router = APIRouter(prefix="/ticker", tags=["ticker"])

# The comparison's opening window: from the book's first buy. Not one of
# `compare.RANGES`, which `window_days` reads as calendar spans back from today.
INCEPTION = "inception"

# Insider lines the page is sent: the last year, as the feed used to hold —
# the rest of the feed is history for telling routine buys apart. A quiet
# name still gets its newest lines, however old.
INSIDER_SHOWN_DAYS = 365
INSIDER_SHOWN_MIN = 40

Symbol = Annotated[
    str, Path(min_length=1, max_length=32, description="Ticker, e.g. AAPL or BTC-EUR.")
]
Range = Annotated[
    str,
    Query(
        alias="range",
        description=f"Display range. One of: {', '.join(PERIODS)}.",
    ),
]

# Indicator columns `analysis.history` appends. Named here so the response shape
# is a promise rather than whatever the frame happened to carry.
_SERIES = (
    "Open",
    "High",
    "Low",
    "Close",
    "Volume",
    "SMA20",
    "SMA50",
    "SMA200",
    "RSI14",
)

# The two custody buckets that are not brands: a hand-entered row, and shares
# no import note attributes. They ship without a name because theirs is a
# translated string — see `schemas.Custodian`.
_GENERIC_BROKERS = frozenset({"manual", BROKER_UNKNOWN})


def _column(df: pd.DataFrame, name: str) -> list[float | None]:
    """One column as JSON, with NaN as null.

    An indicator's warm-up is genuinely absent, not zero: SMA50 has no value
    for the first 49 bars, and a chart that plots those as 0 draws a cliff.
    """
    if name not in df:
        return []
    return [None if pd.isna(v) else float(v) for v in df[name]]


@router.get("/{symbol}/bars", response_model=Bars, summary="Price history")
def bars(symbol: Symbol, range: Range = "1y") -> Bars:
    """OHLCV plus indicators for one range label, trimmed to its window.

    Timestamps are exchange-local wall time with no zone, matching the axis the
    app draws: Plotly.js has no timezone support, so stamping them UTC would
    slide every session by its own offset. `rangebreaks` is what hides the
    closed-market gaps — pass it straight to the x-axis.
    """
    label = range.strip().lower()
    if label not in PERIODS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"range must be one of {', '.join(PERIODS)}",
        )
    ticker = symbol.strip().upper()
    df = loaders.price_bars(ticker, label)
    if df.empty:
        return Bars(
            ticker=ticker,
            range=label,
            interval=PERIODS[label][1],
            dates=[],
            ranges=list(PERIODS),
        )
    since = listed(df, label)
    size = bar_interval(df, label)
    return Bars(
        ticker=ticker,
        range=label,
        interval=size,
        dates=[str(ts) for ts in df.index],
        series={name: _column(df, name) for name in _SERIES},
        dividends=_column(df, "Dividends"),
        rangebreaks=rangebreaks(df, size),
        listed=since,
        ranges=ranges(df, since),
    )


@router.get("/{symbol}/trend", response_model=Trend, summary="Trend against its index")
def trend(symbol: Symbol) -> Trend:
    """The price against its 200-session average, its 12-1 momentum and 52-week
    high, and its return against the index of the market it trades on.

    Read off the chart's own 2y daily download (`loaders.daily_bars`), so a
    page that drew the 1y chart pays nothing more; the index closes are one
    shared memo entry per market. A money-market or bond fund gets the empty
    read: its price is a yield accruing, and "below its average" means
    nothing there.
    """
    ticker = symbol.strip().upper()
    return Trend(ticker=ticker, **asdict(reads.read_trend(ticker)))


@router.get("/{symbol}/compare", response_model=Comparison, summary="Against the index")
def compare(
    symbol: Symbol,
    account: Account,
    range: Annotated[
        str,
        Query(
            alias="range",
            description=(
                f"One of: {INCEPTION}, {', '.join(COMPARE_RANGES)}. {INCEPTION} "
                "opens on the book's first buy, or on the listing when that is "
                "later; with no book it falls back to 1y."
            ),
        ),
    ] = "1y",
    others: Annotated[
        str | None,
        Query(
            alias="with",
            description=(
                "Comma-separated symbols to draw beside this one, at most "
                f"{MAX_COMPARED}. Omitted: {', '.join(INDICES)}, the sector's ETF "
                f"and {OPENING_PEERS} related names. Empty: none."
            ),
        ),
    ] = None,
    base: Base = None,
) -> Comparison:
    """This listing against others over one window, in the reader's money.

    Every line is the total return of one unit of `base` put in on the
    subject's first session of the window (`analysis.compare`). The bars come
    off the same memo as `/bars`, so the subject — and an index another page
    already drew — costs no download.
    """
    label = range.strip().lower()
    if label not in (INCEPTION, *COMPARE_RANGES):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"range must be one of {INCEPTION}, {', '.join(COMPARE_RANGES)}",
        )
    ticker = symbol.strip().upper()
    ccy = reporting_currency(account, base)
    # Since inception the download is the shortest named one that reaches the
    # book's first buy (`inception_period`), cut to that day below. No book,
    # no inception: the year every other reader opens on.
    since = _book_first_day(account) if label == INCEPTION else None
    if label == INCEPTION and since is None:
        label = "1y"
    fetch = loaders.inception_period(str(since.date())) if since is not None else label
    with ThreadPoolExecutor(max_workers=MAX_COMPARED + 4) as pool:
        shown = pool.submit(carried(loaders.price_bars), ticker, fetch)
        sector = pool.submit(carried(_sector_of), ticker)
        related = pool.submit(carried(_related_or_none), ticker)
        # An explicit list starts downloading at once; the opening one waits
        # on the sector and the rivals it is made of.
        asked = _compared(ticker, others) if others is not None else []
        closes = {
            name: pool.submit(carried(_closes_or_none), name, fetch)
            for name in [ticker, *asked]
        }
        own_sector = sector.result()
        peers = related.result()
        etf = SECTOR_ETFS.get(own_sector or "")
        shares = [peer for peer in peers if peer != ticker and not is_crypto(peer)]
        if others is None:
            opening = [*INDICES, *([etf] if etf else []), *shares[:OPENING_PEERS]]
            asked = _compared(ticker, ",".join(opening))
            closes |= {
                name: pool.submit(carried(_closes_or_none), name, fetch) for name in asked
            }
        names = [ticker, *asked]
        quoted = pool.submit(carried(listing_currencies), names)
        # Beside the downloads, not after them: a cold name is a spark request.
        labels = pool.submit(
            carried(loaders.listing_names),
            [*shares[:OFFERED_PEERS], *(n for n in names if n not in INDICES)],
        )
        df = shown.result()
        got = {name: future.result() for name, future in closes.items()}
        currencies = quoted.result()
        named = labels.result()

    offered = [CompareOffer(ticker=index, role="index") for index in INDICES]
    if etf and etf != ticker:
        offered.append(CompareOffer(ticker=etf, role="sector", sector=own_sector))
    offered += [
        CompareOffer(ticker=peer, name=named.get(peer, ""), role="peer")
        for peer in shares[:OFFERED_PEERS]
    ]
    opens = str(since.date()) if since is not None else None
    listed_later = False
    if since is not None:
        # From the first session on or after the book's first buy, cut from
        # the daily closes BEFORE any regrouping: cut after, a "max" download
        # is already monthly and its first bar on or after a 14 June buy is
        # the one dated 30 June — the lines opened two weeks late under a
        # "listed after your first day" note for NVDA (prod 2026-11-23). A
        # name with no session before that day was listed later, and says so.
        df, listed_later = _since_axis(got.get(ticker), since)
    if df.empty:
        return Comparison(
            ticker=ticker,
            range=label,
            base=ccy,
            dates=[],
            offered=offered,
            since=opens,
            listed_later=listed_later,
        )

    axis = day_index(df.index)
    rates, unpriced = rates_into(
        ccy, axis, {name: currencies.get(name) for name in names}
    )
    drawn = compare_lines(
        {name: s for name, s in got.items() if s is not None and name not in unpriced},
        rates,
        axis,
    )

    def role(name: str) -> Literal["subject", "index", "sector", "peer", "pick"]:
        if name == ticker:
            return "subject"
        if name in INDICES:
            return "index"
        if name == etf:
            return "sector"
        return "peer" if name in peers else "pick"

    return Comparison(
        ticker=ticker,
        range=label,
        base=ccy,
        dates=[str(day.date()) for day in axis],
        lines=[
            CompareLine(
                ticker=name,
                name="" if name in INDICES else named.get(name, ""),
                role=role(name),
                points=drawn[name],
            )
            for name in names
            if name in drawn
        ],
        offered=offered,
        missing=[name for name in asked if name not in drawn],
        since=opens,
        listed_later=listed_later,
    )


def _since_axis(
    closes: pd.Series | None, since: pd.Timestamp
) -> tuple[pd.DataFrame, bool]:
    """The subject's sessions from `since` on, regrouped only once cut
    (`history.coarsen` keeps the first on its own), and whether the listing
    has no session before `since`."""
    if closes is None or closes.dropna().empty:
        return pd.DataFrame(), False
    daily = closes.dropna().to_frame("Close")
    days = pd.DatetimeIndex(daily.index)
    if days.tz is not None:
        days = days.tz_localize(None)
    days = days.normalize()
    later = bool(days[0] > since)
    kept = daily[days >= since]
    return coarsen(kept, "max"), later


def _book_first_day(account: accounts.UserPaths) -> pd.Timestamp | None:
    """The day of the book's first buy, or None for a reader with no trades.

    The ledger's own dates rather than `today_sections.book_start`'s value
    path: that one prices the whole book, and its first day with value is the
    first buy's anyway.
    """
    db = str(account.db)
    try:
        firsts = first_owned(loaders.ledger_state(db, loaders.db_mtime(db)).txs)
    except FileNotFoundError:
        return None
    return min(firsts.values()) if firsts else None


def _compared(ticker: str, asked: str | None) -> list[str]:
    """The names `?with=` asks for, cleaned: upper-case, once each, never the
    subject, at most `MAX_COMPARED`."""
    raw = [part.strip().upper() for part in (asked or "").split(",")]
    out: list[str] = []
    for name in raw:
        if name and name != ticker and name not in out and len(name) <= 32:
            out.append(name)
    return out[:MAX_COMPARED]


def _closes_or_none(ticker: str, label: str) -> pd.Series | None:
    """One listing's closes, or None when Yahoo has none or refused: a line
    the card leaves off, not a failed card."""
    try:
        closes = loaders.bar_closes(ticker, label)
    except Exception as exc:  # noqa: BLE001
        obs.warn(
            "api.compare_closes_failed",
            ticker=ticker,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        return None
    return None if closes.dropna().empty else closes


def _sector_of(ticker: str) -> str | None:
    """The yfinance sector of a company, or None for a coin, a fund or a name
    Yahoo files none for. The profile memo first; `info` records into it."""
    from stocks.data.fetch import info, resolve
    from stocks.data.profiles import known

    if is_crypto(ticker):
        return None
    stored = known(resolve(ticker))
    if stored is not None:
        return stored.get("sector") or None
    try:
        return info(ticker).get("sector") or None
    except Exception:  # noqa: BLE001
        return None


def _related_or_none(ticker: str) -> tuple[str, ...]:
    return () if is_crypto(ticker) else loaders.related(ticker)


@router.get("/{symbol}/quote", response_model=Quote, summary="Live quote")
def quote(symbol: Symbol, base: Base = None) -> Quote:
    """Current price and day move, with the session the move belongs to.

    `market_open` is what the page uses to decide whether to override the last
    bar: inside the regular session the fetched history already tracks the live
    price, and only outside it does this quote say something the bars do not.

    `currency` and `price_base` are the one place this page says "that figure
    is not in your money" — the header otherwise prints a bare number a reader
    has no reason to doubt. No account dependency, like `/metrics`: the rate
    applies only when `?base=` is asked for explicitly.
    """
    return reads.quote(symbol, _base_currency(base))


@router.get(
    "/{symbol}/reaction",
    response_model=EarningsReaction,
    summary="How the price reacts to results",
)
def reaction(symbol: Symbol) -> EarningsReaction:
    """The last twelve reported quarters: the surprise and the move across each.

    One history pull for every date. Empty for a fund or a coin, which never
    report, and for a name Yahoo gives no results for.
    """
    ticker = symbol.strip().upper()
    if (
        split_pair(ticker)
        or is_fund(ticker)
        or loaders.is_closed_end(ticker, fetch=False)
    ):
        return EarningsReaction(ticker=ticker)
    _, results = loaders.earnings(ticker)
    today = date.today()
    shown = sorted(
        (r for r in results if r.date < today), key=lambda r: r.date, reverse=True
    )[:12]
    moves = loaders.earnings_reactions(ticker, tuple(r.date for r in shown))
    return EarningsReaction(
        ticker=ticker,
        rows=[
            ReactionRow(
                date=str(r.date),
                surprise_pct=None if r.mixed_basis else r.surprise_pct,
                beat=r.beat,
                move_pct=(m := moves.get(r.date)) and m[0],
                kept_pct=m[1] if m else None,
            )
            for r in shown
        ],
    )


@router.get("/{symbol}/events", response_model=PriceEvents, summary="Chart events")
def events(symbol: Symbol) -> PriceEvents:
    """Reporting dates and what printed, for the verticals on the price chart.

    Dividends are deliberately absent: they ride in the history frame, so
    `/bars` already carries them and a second round trip would only risk the
    two disagreeing.

    A fund pays distributions but never reports, and a coin does neither, so
    both come back empty without spending a request on Yahoo answering "no
    earnings dates found". A coin's verticals are its cycle instead: the
    halvings, an ETF approval — dates of record, from `data.crypto`.
    """
    ticker = symbol.strip().upper()
    # A closed-end fund is asked from the cache only: `/profile` settles it on
    # the page's first request, and this one must not wait on EDGAR again.
    if pair := split_pair(ticker):
        return PriceEvents(
            ticker=ticker,
            cycle=[
                CycleEvent(date=day, kind=kind)
                for day, kind in CYCLE_EVENTS.get(pair[0], ())
            ],
        )
    if is_fund(ticker) or loaders.is_closed_end(ticker, fetch=False):
        return PriceEvents(ticker=ticker, earnings=[])
    dates, results = loaders.earnings(ticker)
    reported = {r.date: r for r in results}
    return PriceEvents(
        ticker=ticker,
        earnings=[
            EarningsEvent(
                date=str(day),
                eps_estimate=(r := reported.get(day)) and r.eps_estimate,
                reported_eps=r.reported_eps if r else None,
                surprise_pct=(r.surprise_pct if r and not r.mixed_basis else None),
                beat=r.beat if r else None,
            )
            for day in dates
        ],
    )


# How long a typed fill waits for its day's close before it is let through
# unchecked: the check stops typos, it never holds the form up.
PRICE_CHECK_BUDGET_S = 4.0


@router.get(
    "/{symbol}/price-check",
    response_model=PriceCheck,
    summary="Whether a typed fill fits its day",
)
def price_check(
    symbol: Symbol,
    day: Annotated[date, Query(description="The trade's day.")],
    currency: Annotated[
        str, Query(pattern="^[A-Za-z]{3}$", description="The price's currency.")
    ],
    price: Annotated[
        float | None,
        Query(gt=0, description="Price per unit, as typed; none asks for the close."),
    ] = None,
) -> PriceCheck:
    """Whether `price` could have been paid for `symbol` on `day`.

    The hand-entry form asks it beside the plan, so a price the name never
    traded near (70.004 for a 75 stock) is pointed out before it is booked.
    The same test the chat holds a reported trade to (`chat.book.price_fits`):
    the day's close in `currency`, the splits since undone, and a wide band.
    A market that cannot answer in time answers `fits: null`. Without a price
    there is nothing to test and only the close comes back: the form fills a
    past day's price in with it.
    """
    from stocks.chat import book

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        quote = pool.submit(
            book.market_close, symbol, day.isoformat(), currency.upper()
        ).result(timeout=PRICE_CHECK_BUDGET_S)
    except FuturesTimeout:
        obs.warn("ticker.price_check_budget_spent", ticker=symbol)
        quote = None
    except Exception as exc:  # a check that breaks is a check that could not say
        obs.warn(
            "ticker.price_check_failed", ticker=symbol, error_type=type(exc).__name__
        )
        quote = None
    finally:
        # No wait: that would block on exactly the hung call the budget escaped.
        pool.shutdown(wait=False, cancel_futures=True)
    if not quote or quote[0] <= 0:
        return PriceCheck(fits=None)
    close, factor = quote
    return PriceCheck(
        fits=None if price is None else book.price_fits(price, close, factor),
        close=_num(round(close * factor, 4)),
    )


@router.get(
    "/{symbol}/position",
    response_model=TickerPosition,
    summary="This account's holding in one ticker",
)
def position(symbol: Symbol, account: Account, base: Base = None) -> TickerPosition:
    """Shares, average buy price and broker split for one name.

    Cost is in the position's **own** currency, not the reporting one: pricing
    the whole book to answer a question about a single name is a round trip the
    page does not make either. `value` is the exception — it comes off the
    book's shared pricing pass, and is null while that pass has nothing (a
    throttled Yahoo, a symbol with no series). Null means unknown here, never
    zero.
    """
    ticker = symbol.strip().upper()
    db = str(account.db)
    mtime = loaders.db_mtime(db)
    # The chart this answers for is the priced listing's series, and a
    # watchlist alias can make that another venue than the one the shares
    # were bought on (Revolut's dollar ASML, charted off the euro ASML.AS).
    # The basis and the fills are restated into the listing's quote so they
    # sit on the chart's axis (stocks.portfolio.restate.restate_trades).
    code = listing_currencies([ticker]).get(ticker)
    fills = _trades(db, mtime, ticker, code)
    held = restate_position(
        loaders.native_positions(db, mtime).get(ticker),
        loaders.ledger_state(db, mtime).txs,
        code,
    )
    if held is None:
        # Closed, or never opened. The fills still travel: a chart that forgets
        # where somebody entered is missing the only part of it that was theirs.
        return TickerPosition(ticker=ticker, held=False, trades=fills)

    ccy = reporting_currency(account, base)
    # The book's pricing pass is the one network-bound step here, and the
    # fills above do not need it. A throttled Yahoo must cost the reply its
    # value and weight, not the whole answer: a 5xx here took every buy and
    # sell marker off the chart with it.
    try:
        table = loaders.positions_table(db, mtime, ccy)
    except Exception as exc:
        obs.warn(
            "api.position_value_failed",
            ticker=ticker,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        table = pd.DataFrame()
    value = None
    weight = None
    cost_base = None
    if not table.empty and ticker in table.index:
        raw = table.at[ticker, "value"]
        if pd.notna(raw):
            from stocks.analysis.portfolio import value_weights

            value = float(raw)
            share = value_weights(table).get(ticker)
            weight = None if share is None or pd.isna(share) else float(share)
            # The same row's basis, in the reporting currency at each trade
            # date's rate: what the page subtracts to print the gain the
            # Portfolio page prints, rather than a native gain restated today.
            basis = table.at[ticker, "cost"] if "cost" in table else None
            cost_base = None if basis is None or pd.isna(basis) else float(basis)

    brokers = loaders.custody(db, mtime).get(ticker, {})
    # Largest custodian first, and resolved here rather than by the client: the
    # key -> brand table is this package's, and a front end re-deriving it is a
    # second place for a rename to be missed.
    marks = [
        Custodian(
            broker=key,
            name="" if key in _GENERIC_BROKERS else platforms.broker_label(key),
            logo=loaders.brand_logo(key),
            shares=brokers[key].quantity,
            share=share,
        )
        for key, share in custody_mix(brokers)
    ]
    return TickerPosition(
        ticker=ticker,
        held=True,
        shares=held.quantity,
        currency=held.currency,
        cost_native=held.cost_native,
        avg_cost_native=held.avg_cost_native,
        base=ccy,
        value=value,
        weight=weight,
        cost_base=cost_base,
        trades=fills,
        brokers={name: c.quantity for name, c in brokers.items()},
        custody=marks,
    )


# A broker statement prints trades, not corporate actions, so a share bought
# before a split arrives as one AMZN at $2050 rather than twenty at $102.50, and
# the page then reads a 20x cost basis against today's price. The evidence is
# on this very page — the buy price against that day's close — so the page asks
# for it and repairs the book itself, through the edit journal so the reader
# can take it back (`corporate.missing_splits` holds the evidence rule).


def _split_gaps(db, ticker: str) -> list:
    """`corporate.missing_splits` for one name, on the unified labels.

    Relabelled like `own_fills`: the URL speaks the label `positions.build`
    unifies to, and a book that booked the buy under its ISIN would otherwise
    have nothing to price. No buy, no Yahoo round trip.
    """
    from stocks.data import fetch
    from stocks.portfolio import corporate, demo, transfers
    from stocks.portfolio.ledger import all_transactions

    rows = [
        tx
        for tx in transfers.relabel(demo.without(all_transactions(db)))
        if tx.ticker.upper() == ticker
    ]
    if not any(tx.action == "buy" for tx in rows):
        return []
    return corporate.missing_splits(
        rows,
        splits=fetch.splits,
        close_on=fetch.close_on,
        range_on=fetch.range_on,
        scale=major_per_quote,
        source="page",
    )


def _declined(db, ticker: str) -> set[str]:
    """Split days of this name the reader has written and then undone."""
    from stocks.portfolio import split_sweep

    return {day for _, day in split_sweep.declined(db, ticker)}


def _split(gap, declined: set[str] | None = None) -> TickerSplit:
    return TickerSplit(
        date=gap.tx.date,
        ratio=gap.ratio,
        held_before=gap.held_before,
        held_after=gap.held_after,
        priced_at=gap.priced_at,
        priced_on=gap.priced_on,
        market_close=gap.market_close,
        currency=gap.tx.currency,
        declined=gap.tx.date in (declined or set()),
    )


@router.get(
    "/{symbol}/splits",
    response_model=TickerSplits,
    summary="Splits this name's ledger is missing",
)
def missing_splits(symbol: Symbol, account: Account) -> TickerSplits:
    """Forward splits the book lacks for this name, oldest first.

    Its own request rather than a field on `/position`: the evidence is a
    Yahoo round trip (memoized per process), and the position's chart markers
    must not wait on it. Writes nothing.
    """
    from stocks.data import fetch

    ticker = symbol.strip().upper()
    gaps = _split_gaps(account.db, ticker)
    declined = _declined(account.db, ticker) if gaps else set()
    return TickerSplits(
        ticker=ticker,
        splits=[_split(gap, declined) for gap in gaps],
        throttled=fetch.throttle_remaining() > 0,
    )


@router.post(
    "/{symbol}/splits",
    response_model=TickerSplitsApplied,
    status_code=status.HTTP_201_CREATED,
    summary="Write the missing splits",
)
def apply_missing_splits(
    symbol: Symbol, account: Writer, body: TickerSplitPick
) -> TickerSplitsApplied:
    """Write the named splits as one journalled, undoable edit.

    The body names the days; the ratio and the row come from a scan run here
    and now, so a client cannot invent a split nor replay a stale one — a
    split another tab wrote a second ago is no longer missing. A day this scan
    does not propose is a 409 and nothing is written.
    """
    from stocks.portfolio import edits

    ticker = symbol.strip().upper()
    found = {gap.tx.date: gap for gap in _split_gaps(account.db, ticker)}
    picked = []
    for day in dict.fromkeys(d.strip() for d in body.dates):
        gap = found.get(day)
        if gap is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{ticker} on {day} is not a split this ledger is missing",
            )
        picked.append(gap)
    ops = [
        {"op": "add", "row": {k: getattr(gap.tx, k) for k in edits.FIELDS}}
        for gap in picked
    ]
    summary = ", ".join(f"{ticker} {gap.ratio:g}:1 split {gap.tx.date}" for gap in picked)
    try:
        planned = edits.plan(ops, account.db)
        done = edits.commit(
            ops, planned.token, source="api", summary=summary, path=account.db
        )
    except edits.Stale as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except edits.EditError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    obs.event("ledger.splits_repaired", n=len(picked), ticker=ticker, via="ticker")
    return TickerSplitsApplied(
        ticker=ticker, change_id=done.id, splits=[_split(gap) for gap in picked]
    )


# --------------------------------------------------- fundamentals and derivatives


@router.get("/{symbol}/metrics", response_model=Metrics, summary="KPI grid")
def metrics(symbol: Symbol, base: Base = None) -> Metrics:
    """Every KPI the framework tracks, raw and formatted, with its provenance.

    `level` rides on each one because it is the difference between a filed
    number and a forecast, and a screen that prints them alike is how a
    consensus figure ends up wearing a filing's authority. `verdict` is the
    cheap/fair/expensive band where one exists, and absent where it does not —
    never a neutral default, which would read as "fairly valued".
    """
    return metrics_at(symbol, base)


def metrics_at(
    symbol: str, base: str | None = None, price: float | None = None
) -> Metrics:
    """`metrics` at the price a caller drew beside it (`views.ticker.metrics`)."""
    return reads.metrics(symbol, _base_currency(base), price)


def _base_currency(asked: str | None) -> str | None:
    """`?base=` as a currency code, or None when the caller did not ask."""
    if not asked:
        return None
    code = asked.strip().upper()
    if code not in CURRENCIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"base must be one of {', '.join(CURRENCIES)}",
        )
    return code


@router.get("/{symbol}/financials", response_model=Financials, summary="Statements")
def financials(symbol: Symbol) -> Financials:
    """Reported annual revenue / net income / EPS, quarterly EPS, and the
    consensus path beyond the last reported year.

    Reported and projected are separate fields rather than one series with a
    flag, so a caller cannot draw them as the same thing by forgetting to look.
    """
    ticker = symbol.strip().upper()
    raw = loaders.fundamentals(ticker)
    annual = annual_financials(raw)
    quarterly = quarterly_eps(raw)

    # A statement the source served with a line missing is drawn as a chart
    # with that line missing, and nobody sees it: say so in the log
    # (`stocks logs stats --event financials.row_missing --by ticker`).
    if not annual.empty:
        for column in ("Revenue", "EPS"):
            if column not in annual or annual[column].isna().all():
                obs.warn("financials.row_missing", ticker=ticker, row=column)

    rows = (
        [
            AnnualRow(
                year=str(year),
                revenue=_num(row.get("Revenue")),
                net_income=_num(row.get("Net Income")),
                eps=_num(row.get("EPS")),
            )
            for year, row in annual.iterrows()
        ]
        if not annual.empty
        else []
    )

    projected: list[ProjectedRow] = []
    estimate_ccy = None
    if not annual.empty:
        raw_estimates = loaders.estimates(ticker)
        # Revenue's currency first, EPS's as the fallback, for when only one
        # table carries a code.
        estimate_ccy = estimate_currency(
            raw_estimates.revenue_estimate
        ) or estimate_currency(raw_estimates.earnings_estimate)
        frame = (
            pd.DataFrame()
            if _currency_clash(raw.info.get("financialCurrency"), estimate_ccy)
            else projection(raw_estimates, int(annual.index[-1]))
        )
        projected = (
            [
                ProjectedRow(
                    period=str(period),
                    revenue=_num(row.get("Revenue")),
                    revenue_low=_num(row.get("RevenueLow")),
                    revenue_high=_num(row.get("RevenueHigh")),
                    # True once the path runs past the last published estimate and
                    # is carried forward on a growth rate. The page draws those
                    # bars as "extrapolated" rather than "consensus", and a client
                    # that cannot tell them apart is presenting a guess as a poll.
                    revenue_extrapolated=bool(row.get("RevenueExt")),
                    eps=_num(row.get("EPS")),
                    eps_low=_num(row.get("EPSLow")),
                    eps_high=_num(row.get("EPSHigh")),
                    eps_extrapolated=bool(row.get("EPSExt")),
                )
                for period, row in frame.iterrows()
            ]
            if not frame.empty
            else []
        )

    return Financials(
        ticker=ticker,
        currency=cast(str | None, raw.info.get("currency")),
        annual=rows,
        quarterly_eps=[
            {"period": str(period), "eps": _num(row.iloc[0])}
            for period, row in quarterly.iterrows()
        ]
        if not quarterly.empty
        else [],
        projection=projected,
        estimate_currency=estimate_ccy,
        source=getattr(raw, "source", None),
        source_years=list(getattr(raw, "source_years", ())),
    )


def _currency_clash(statements: str | None, estimates: str | None) -> bool:
    """Are the statements and the consensus in different currencies?

    An ADR is the case this exists for: TSMC files in TWD while its analysts
    quote per USD ADS, so the "forecast" bar would sit next to the reported ones
    thirty-odd times too short. The whole path is dropped then rather than
    converted — a share-count ratio sits between the two as well as a rate —
    and on the server, so no client can forget the check and draw the cliff.
    Unknown on either side is not a clash: most names carry no
    `financialCurrency` and are fine.
    """
    return bool(statements and estimates and statements != estimates)


def _trades(db: str, mtime: float, ticker: str, code: str | None = None) -> list[Trade]:
    """The caller's buys and sells of one name, chart-ready.

    Relabelling and split-scaling both live in `corporate.own_fills`: the two
    corrections are invisible when missing, and one place to forget them is
    enough. `code` is the charted listing's
    quote currency: the fills are priced in it first, so a dollar buy of a
    name charted in euros marks the euro price it paid.
    """
    from stocks.portfolio.corporate import own_fills

    rows = restate_trades(loaders.ledger_state(db, mtime).txs, ticker, code)
    return [
        Trade(date=f.date, action=f.action, price=f.price, quantity=f.quantity,
              reward=f.reward)
        for f in own_fills(rows, ticker)
    ]


@router.get("/{symbol}/crypto", response_model=AssetStats, summary="Coin stats")
def crypto_stats(symbol: Symbol) -> AssetStats:
    """Market cap, 24h volume, supply and the 52-week range for a coin pair.

    The stand-in for the fundamentals, insider and comps blocks, none of which
    mean anything for a currency pair. Empty fields for anything that is not
    one, rather than a 404 — a client asking is not an error.
    """
    ticker = symbol.strip().upper()
    if not is_crypto(ticker):
        return AssetStats(ticker=ticker)
    info = loaders.crypto_info(ticker)
    coin, quote = split_pair(ticker) or (ticker, "USD")
    high_52w = _num(info.get("fiftyTwoWeekHigh"))
    circulating = _num(info.get("circulatingSupply"))
    # Peak, dilution and supply come from last night's scan, in the pair's own
    # currency. A coin it does not cover still gets a peak line — the 52-week
    # high, labelled as such — and no supply lines, never a guess.
    entry = (loaders.crypto_scan().get("coins") or {}).get(coin) or {}
    q = quote.lower()
    ath = _num((entry.get("ath") or {}).get(q))
    source = "scan" if ath is not None else ("52w" if high_52w is not None else None)
    if ath is not None and high_52w is not None:
        # A peak set since the scan ran is in the 52-week high already.
        ath = max(ath, high_52w)
    fdv = _num((entry.get("fdv") or {}).get(q))
    ratio = crypto_market.fdv_ratio(fdv, _num((entry.get("market_cap") or {}).get(q)))
    dilution = crypto_market.dilution_band(ratio)
    max_supply = _num(entry.get("max_supply"))
    rank = entry.get("rank")
    return AssetStats(
        ticker=ticker,
        quote=quote,
        market_cap=_num(info.get("marketCap")),
        volume_24h=_num(info.get("volume24Hr") or info.get("volume")),
        circulating_supply=circulating,
        high_52w=high_52w,
        low_52w=_num(info.get("fiftyTwoWeekLow")),
        ath=ath if ath is not None else high_52w,
        ath_date=(entry.get("ath_date") or {}).get(q) if source == "scan" else None,
        ath_source=source,
        fdv=fdv,
        fdv_ratio=ratio,
        dilution=dilution.key if dilution else None,
        max_supply=max_supply,
        total_supply=_num(entry.get("total_supply")),
        issued_pct=crypto_market.issued_share(
            _num(entry.get("circulating")) or circulating, max_supply
        ),
        rank=int(rank) if isinstance(rank, (int, float)) else None,
        category=COIN_CATEGORY.get(coin),
    )


@router.get("/{symbol}/profile", response_model=Profile, summary="Name, logo, kind")
def profile(symbol: Symbol, account: Account) -> Profile:
    """What to put in the page header before any figure has arrived.

    Account-scoped because the name is: a watchlist entry is where someone
    writes down what they call a holding, and that must not leak between
    accounts.
    """
    ticker = symbol.strip().upper()
    resolved = loaders.display_symbol(ticker)
    # The name and the logo are the two lookups that can reach the network on
    # a cold memo, and neither needs the other: side by side, the header waits
    # for the slower one rather than for both. This is the first answer the
    # page draws and the one that gates its company sections, so its cold
    # cost is paid by every section under it. The asset kind rides alongside:
    # it settles which sections exist at all (a listed closed-end fund is a
    # fund although Yahoo calls it EQUITY, an index has no company), and after
    # the first visit it is a cache read.
    with ThreadPoolExecutor(max_workers=3) as pool:
        name = pool.submit(loaders.company_name, ticker, str(account.watchlist))
        logo = pool.submit(loaders.logo, ticker)
        kind = pool.submit(loaders.asset_kind, resolved)
        asset = kind.result()
        # After the kind, not beside it: both read the same `.info`, and the
        # kind has memoized it by now. A bare code is what a non-US listing
        # nobody holds gets from every local source, and "005930.KS" alone
        # does not say Samsung.
        known = name.result() or (
            "" if asset == CRYPTO else loaders.listing_name(resolved) or ""
        )
        missing = loaders.missing(ticker, str(account.db), known)
        return Profile(
            ticker=ticker,
            symbol=resolved,
            name=known,
            logo=logo.result(),
            is_crypto=asset == CRYPTO or is_crypto(resolved),
            is_fund=asset in FUND_KINDS,
            asset=None if missing else asset,
            found=not missing,
        )


@router.get("/{symbol}/peers", response_model=Peers, summary="Suggested comparables")
def peers(symbol: Symbol) -> Peers:
    """Who this company might reasonably be compared against.

    Suggestions only. Nothing is compared until a caller picks — the app makes
    the same choice, and for the same reason: each peer is a fundamentals pull,
    and a table nobody asked for spends them on a guess.

    Names from the SEC map and the profile memo, and one spark request for
    every twenty they leave unnamed (`loaders.listing_names`) — not a
    round-trip per suggestion, and not "7974.T" where Nintendo was meant.
    """
    ticker = symbol.strip().upper()
    rivals, watched = loaders.peer_groups(ticker)
    groups: tuple[tuple[tuple[str, ...], Literal["rival", "watched"]], ...] = (
        (rivals, "rival"),
        (watched, "watched"),
    )
    tagged = [
        (other, source)
        for group, source in groups
        for other in group
        if not is_crypto(other)
    ]
    named = loaders.listing_names([other for other, _ in tagged])
    return Peers(
        ticker=ticker,
        related=[
            Peer(ticker=other, name=named.get(other, ""), source=source)
            for other, source in tagged
        ],
    )


@router.get("/{symbol}/valuation", response_model=Valuation, summary="P/E history")
def valuation(symbol: Symbol) -> Valuation:
    """Today's P/E against its own past, and where in that distribution it sits.

    `source` is not decoration. The multiple is reconstructed from a filing
    feed, and which feed it came from — or that neither had the quarters — is
    what stops the number being acted on as if it were quoted.
    """
    return reads.valuation(symbol)


@router.get("/{symbol}/dcf", response_model=Dcf, summary="Discounted cash flow")
def dcf(symbol: Symbol) -> Dcf:
    """A plain five-year DCF on the firm's free cash flow, and its sensitivity.

    Not a price target: every input rides along so the page can show and edit
    them. A business with no positive trailing FCF, or one judged on a lens
    where FCF is not owner cash (banks, REITs, utilities), comes back with a
    `reason` and no number.
    """
    return reads.dcf(symbol)


@router.get("/{symbol}/margins", response_model=Margins, summary="Margins by year")
def margins(symbol: Symbol) -> Margins:
    """Gross, operating, net and free-cash-flow margin for each fiscal year.

    Off the statements pull the KPI grid and the charts share, so it is a cache
    read. A bank or insurer has no free-cash-flow margin to give and comes back
    without one.
    """
    ticker = symbol.strip().upper()
    rows = statements.margins(loaders.fundamentals(ticker))
    return Margins(
        ticker=ticker,
        rows=[
            MarginRow(
                year=m.year,
                gross=_num(m.gross),
                operating=_num(m.operating),
                net=_num(m.net),
                fcf=_num(m.fcf),
            )
            for m in rows
        ],
    )


@router.get("/{symbol}/stock-pay", response_model=StockPay, summary="Pay in shares")
def stock_pay(symbol: Symbol) -> StockPay:
    """Share-based pay against free cash flow: the cash left once the pay a
    company hands out in shares is counted as the cost it is."""
    ticker = symbol.strip().upper()
    raw = loaders.fundamentals(ticker)
    return StockPay(
        ticker=ticker,
        currency=raw.info.get("financialCurrency") or None,
        rows=[
            PayRow(
                year=r.year,
                sbc=_num(r.sbc),
                fcf=_num(r.fcf),
                real_fcf=_num(r.real_fcf),
                sbc_pct_revenue=_num(r.sbc_pct_revenue),
                sbc_pct_fcf=_num(r.sbc_pct_fcf),
                shares_change_pct=_num(r.shares_change_pct),
            )
            for r in statements.stock_pay(raw)
        ],
    )


@router.get(
    "/{symbol}/health", response_model=FinancialHealth, summary="Financial health"
)
def financial_health(symbol: Symbol) -> FinancialHealth:
    """Piotroski's nine signs for the latest year; the score is null for a
    bank and when fewer than five signs could be judged."""
    ticker = symbol.strip().upper()
    scored = statements.health(loaders.fundamentals(ticker))
    return FinancialHealth(
        ticker=ticker,
        year=scored.year,
        score=scored.score,
        judged=scored.judged,
        signals=[
            HealthSignal(key=s.key, group=s.group, passed=s.passed)
            for s in scored.signals
        ],
    )


@router.get(
    "/{symbol}/dividend", response_model=DividendRecord, summary="Dividend record"
)
def dividend_record(symbol: Symbol) -> DividendRecord:
    """What the company paid per share each year, the run of raises, the growth
    rate and the yield and payout now. Empty for a name that pays nothing.

    The yield is the last twelve months' payments over the last price, the
    price brought to the whole currency first (a London line quotes in pence),
    and is left out when the two are not in the same currency. A failed history
    pull is the app-wide 503, never "pays nothing".
    """
    ticker = symbol.strip().upper()
    if is_crypto(ticker) or is_fund(ticker):
        return DividendRecord(ticker=ticker)
    history = loaders.dividend_histories((ticker,)).get(ticker)
    if history is None or not history.payments:
        return DividendRecord(ticker=ticker)
    made = payout.record(history, date.today())
    info = loaders.fundamentals(ticker).info or {}
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    quoted, scale = quote_unit(info.get("currency"))
    price = price * scale if price else price
    same = (quoted or "") == (history.currency or "")
    ratio = info.get("payoutRatio")
    return DividendRecord(
        ticker=ticker,
        currency=history.currency,
        ttm=_num(made.ttm) or None,
        ttm_count=made.ttm_count,
        yield_pct=_num(made.ttm / price * 100) if price and same and made.ttm else None,
        payout_pct=_num(ratio * 100) if isinstance(ratio, int | float) else None,
        last_ex=made.last_ex,
        last_amount=_num(made.last_amount),
        streak=made.streak,
        cagr_pct=_num(made.cagr_pct),
        rows=[
            DividendRow(
                year=r.year, paid=r.paid, count=r.count, change_pct=_num(r.change_pct)
            )
            for r in made.years
        ],
    )


@router.get("/{symbol}/big-holders", response_model=BigHolders, summary="Big funds")
def big_holders(symbol: Symbol) -> BigHolders:
    """The biggest funds that hold the company and which way each moved over the
    last filed quarter (SEC 13F). A quarter old by construction: `as_of` says
    which. Empty for a name the filings index does not know (non-US)."""
    ticker = symbol.strip().upper()
    if is_crypto(ticker) or is_fund(ticker):
        return BigHolders(ticker=ticker)
    found = loaders.institutions(ticker)
    if found is None:
        return BigHolders(ticker=ticker)

    def row(h) -> Holder13F:
        return Holder13F(
            name=h.name,
            pct_held=_num(h.pct_held),
            change_pct=_num(h.change_pct),
            shares=h.shares,
            value=_num(h.value),
            status=h.status,
        )

    return BigHolders(
        ticker=ticker,
        as_of=found.as_of.isoformat() if found.as_of else None,
        institutions_pct=_num(found.institutions_pct),
        insiders_pct=_num(found.insiders_pct),
        holders=[row(h) for h in found.holders],
        sold_out=[row(h) for h in found.sold_out],
    )


@router.get("/{symbol}/about", response_model=About, summary="The company")
def about(symbol: Symbol) -> About:
    """What the company does, where, how many people it employs and who runs it.

    Yahoo's profile, which is English whatever the app's language. Revenue per
    employee is the latest fiscal year's revenue over today's headcount, in the
    statements' own currency, and is left out when either is missing.
    """
    ticker = symbol.strip().upper()
    if is_crypto(ticker) or is_fund(ticker):
        return About(ticker=ticker)
    raw = loaders.fundamentals(ticker)
    info = raw.info or {}

    def text(key: str) -> str | None:
        value = info.get(key)
        return value.strip() or None if isinstance(value, str) else None

    employees = info.get("fullTimeEmployees")
    employees = (
        int(employees) if isinstance(employees, int | float) and employees > 0 else None
    )
    boss = next(
        (
            o
            for o in info.get("companyOfficers") or []
            if "ceo" in str(o.get("title", "")).lower()
            or "chief executive" in str(o.get("title", "")).lower()
        ),
        None,
    )
    revenue = statements.latest_revenue(raw)
    return About(
        ticker=ticker,
        summary=text("longBusinessSummary"),
        sector=text("sector"),
        industry=text("industry"),
        country=text("country"),
        city=text("city"),
        website=text("website"),
        employees=employees,
        ceo=(boss or {}).get("name"),
        ceo_title=(boss or {}).get("title"),
        currency=text("financialCurrency"),
        revenue_per_employee=_num(revenue / employees) if revenue and employees else None,
    )


@router.get("/{symbol}/moat", response_model=Moat, summary="Moat evidence")
def moat(symbol: Symbol) -> Moat:
    """A weighted read on durable advantage, pillar by pillar.

    Unscored pillars come back with a null score rather than a zero, and the
    composite is null when too few of them scored — a moat rating assembled
    from two pillars would be a guess with a number attached.
    """
    ticker = symbol.strip().upper()
    scored = moat_score(loaders.fundamentals(ticker))
    # The tone off the same band table the KPI grid's verdicts use.
    banded = verdict("moat", scored.score)
    return Moat(
        ticker=ticker,
        score=_num(scored.score),
        rating=scored.rating,
        rating_key=(
            f"ticker.moat_rating_{scored.rating.replace(' ', '_')}"
            if scored.rating
            else None
        ),
        rating_tone=banded[1] if banded else None,
        years=scored.years,
        pillars=[
            MoatPillar(
                key=p.key,
                label=p.label,
                label_key=f"ticker.moat_pillar_{p.key}",
                score=_num(p.score),
                # Each bar on the composite's own bands, so a pillar reads
                # strong or weak on the same scale as the rating chip.
                tone=_band_tone("moat", p.score),
                weight=PILLAR_WEIGHTS[p.key],
                detail=p.detail,
                detail_key=f"ticker.moat_detail_{p.kind}",
                facts={k: v for k, v in p.facts.items() if _num(v) is not None},
            )
            for p in scored.pillars
        ],
    )


def _band_tone(key: str, value: float | None) -> str | None:
    banded = verdict(key, value)
    return banded[1] if banded else None


@router.get("/{symbol}/analysts", response_model=Analysts, summary="Sell-side view")
def analysts(symbol: Symbol) -> Analysts:
    """The analysts' verdict, their price targets and where EPS is being revised.

    One pull of the same consensus the annual chart projects with. Nothing
    here is fact, and below `MIN_COVERAGE` ratings `covered` is false so a
    page says "too few analysts" instead of drawing one opinion as a split.
    """
    return reads.analysts(symbol)


@router.get("/{symbol}/options", response_model=OptionsView, summary="Options-implied")
def options(symbol: Symbol) -> OptionsView:
    """Implied volatility and the put/call balance from the listed options.

    Its own request because cold it is an expiry list plus a few chains. A
    name without listed options answers `listed: false`, not an error; a
    throttled Yahoo is the app-wide 503, which the card reads as "nothing to
    show" without caching it as a verdict.
    """
    return reads.options(symbol)


@router.get("/{symbol}/insiders", response_model=Insiders, summary="Insider dealing")
def insiders(symbol: Symbol) -> Insiders:
    """Who inside the company has been buying or selling, and on what scale.

    SEC Form 4 where the name files there; Art. 19 MAR notifications for a
    German (BaFin) or Spanish (CNMV) issuer, which publish the same disclosure
    in EUR. `source`
    says which, and is null when neither covers the name — an empty list on its
    own would read as "no insider has traded", which is a different claim.
    """
    ticker = symbol.strip().upper()
    # Finnhub's lines come without a role; what EDGAR has taught so far fills
    # it in, and a name still blank is learnt in the background for next time.
    trades = with_roles(ticker, loaders.insiders(ticker))
    source = "SEC" if trades else None
    filer = _sec_filer(ticker)

    # BaFin only for a symbol the SEC has never heard of. A US filer in a quiet
    # quarter is an empty Form 4 list, not a German issuer, and asking BaFin by
    # its name would spend a request and could match an unrelated company whose
    # name happens to overlap.
    if not trades and filer is False:
        issuer = _issuer_name(ticker)
        if issuer and spanish_listing(ticker):
            trades = cnmv_transactions(ticker, issuer=issuer)
            source = "CNMV" if trades else None
        elif issuer:
            trades = bafin_transactions(ticker, issuer=issuer)
            source = "BaFin" if trades else None

    # Newest first, undated last: the table shows the first thirty and a feed
    # that arrives filing-ordered (or BaFin's publication order) would otherwise
    # decide which thirty. The whole list still travels — the monthly flow
    # chart and the summary read every row.
    trades = sorted(
        trades, key=lambda t: (t.date is not None, t.date or date.min), reverse=True
    )
    # The feed reaches back years so a buy can be told routine or not; the
    # page needs only the last of them. A quiet name keeps its newest lines
    # however old, as before.
    cutoff = date.today() - timedelta(days=INSIDER_SHOWN_DAYS)
    shown = [t for t in trades if t.date is None or t.date >= cutoff]
    if len(shown) < INSIDER_SHOWN_MIN:
        shown = trades[:INSIDER_SHOWN_MIN]

    def stake(t) -> float | None:
        change = stake_change(t)
        return None if change is None else round(change * 100, 1)

    return Insiders(
        ticker=ticker,
        source=source,
        summary=_insider_summary(trades) if trades else None,
        trades=[
            InsiderTrade(
                date=str(t.date) if t.date else None,
                insider=t.insider.title(),
                role=t.relationship,
                code=t.code,
                label=CODE_LABELS.get(t.code, t.code),
                # Signed so a table can sort and sum without re-deriving the
                # direction from a separate flag.
                shares=t.shares if t.acquired else -t.shares,
                price=_num(t.price),
                # Null with no notional, never a signed zero: a sale with no
                # price printed as "-0" reads as a trade worth nothing.
                value=_num(t.value if t.acquired else -t.value) if t.value else None,
                is_open_market=t.is_open_market,
                currency=getattr(t, "currency", None),
                filed=str(t.filed) if t.filed else None,
                basis=getattr(t, "basis", None) if t.is_open_market else None,
                pattern=buy_pattern(t, trades),
                stake_pct=stake(t),
            )
            for t in shown
        ],
        sec_filer=filer,
        # An SEC filer with no Form 4 at all may be a foreign issuer whose
        # insiders report at home: asked only then, one cached request.
        foreign_issuer=foreign_issuer(ticker) if not trades and filer else None,
    )


@router.get(
    "/{symbol}/target-history",
    response_model=TargetHistory,
    summary="Analyst price target against the price, month by month",
)
def analyst_target_history(symbol: Symbol) -> TargetHistory:
    """Median of every covering firm's latest target at each month-end, beside
    that month's close. Months with fewer than three firms are left out."""
    ticker = symbol.strip().upper()
    if is_nav_line(ticker):
        return TargetHistory(ticker=ticker)
    return TargetHistory(
        ticker=ticker,
        months=[TargetMonth(**m) for m in loaders.target_history(ticker)],
    )


@router.get(
    "/{symbol}/news-feed",
    response_model=NewsFeed,
    summary="Recent headlines and 8-K filings",
)
def news_feed(symbol: Symbol) -> NewsFeed:
    """Up to eight headlines of the past two weeks and the month's 8-Ks, each
    a link to the original. A failed lookup of one side leaves it empty: the
    other still answers."""
    ticker = symbol.strip().upper()
    if is_nav_line(ticker):
        return NewsFeed(ticker=ticker)
    try:
        found = loaders.news_feed(ticker)
    except Exception:  # noqa: BLE001 — one feed down is not the page down
        found = []
    try:
        filed = loaders.current_reports(ticker)
    except Exception:  # noqa: BLE001
        filed = []
    return NewsFeed(
        ticker=ticker,
        headlines=[
            FeedHeadline(
                title=h.title,
                publisher=h.publisher,
                published=h.published.isoformat(),
                url=h.url,
            )
            for h in found
        ],
        filings=[
            FeedFiling(
                form=f.form, filed=f.filed.isoformat(), items=list(f.items), url=f.url
            )
            for f in filed[:8]
        ],
    )


@router.get("/{symbol}/levels", response_model=Levels, summary="Price levels and trend")
def price_levels(symbol: Symbol) -> Levels:
    """Averages, the year's closing extremes and the last quarter's low, each
    with its distance from the price, plus five trend checks. Timing context,
    not a forecast. Empty for a fund's NAV line or under ~50 sessions."""
    ticker = symbol.strip().upper()
    if is_nav_line(ticker):
        return Levels(ticker=ticker)
    got = levels.read(loaders.daily_closes(ticker, "2y"))
    if got is None:
        return Levels(ticker=ticker)
    return Levels(
        ticker=ticker,
        price=got.price,
        rsi14=got.rsi14,
        levels=[
            PriceLevel(
                kind=lv.kind,  # ty: ignore[invalid-argument-type]
                price=lv.price,
                dist_pct=lv.dist_pct,
                day=lv.day.isoformat() if lv.day else None,
            )
            for lv in got.levels
        ],
        checks=[TrendCheck(**asdict(c)) for c in got.checks],
    )


@router.get(
    "/{symbol}/downside",
    response_model=Downside,
    summary="What a fall would cost this account's position",
)
def position_downside(symbol: Symbol, account: Account, base: Base = None) -> Downside:
    """The position's value at risk on a bad day, its distance from the year's
    high and a ladder of falls with the money each takes off, the holder's own
    exit rules among them. Empty for a name the account does not hold."""
    from stocks.chat import journal

    ticker = symbol.strip().upper()
    held = position(symbol, account, base)
    if not held.held or not held.value or not held.shares:
        return Downside(ticker=ticker)
    reading = downside.read(loaders.daily_closes(ticker, "1y"))
    if reading is None:
        return Downside(
            ticker=ticker,
            held=True,
            base=held.base,
            currency=held.currency,
            shares=held.shares,
            value=_num(held.value),
        )
    rules = [
        journal.rule_row(e)
        for e in journal.criteria(journal.load(account.journal), side="exit")
        if journal.same_name(e.ticker.upper(), ticker)
    ]
    value = held.value

    def money(pct: float | None) -> float | None:
        return None if pct is None else _num(downside.loss(value, pct))

    steps = [
        DownsideStep(
            kind=s.kind,  # ty: ignore[invalid-argument-type]
            price=round(s.price, 4),
            drop_pct=round(s.drop_pct, 2),
            loss=money(s.drop_pct),
            rule=s.rule,
            level=s.level,
        )
        for s in downside.ladder(reading, rules, held.avg_cost_native)
    ]
    return Downside(
        ticker=ticker,
        held=True,
        base=held.base,
        currency=held.currency,
        shares=held.shares,
        price=_num(round(reading.price, 4)),
        value=_num(value),
        high=_num(round(reading.high, 4)),
        from_high_pct=_num(round(reading.from_high_pct, 2)),
        var_pct=_num(reading.var_pct),
        cvar_pct=_num(reading.cvar_pct),
        var_loss=money(reading.var_pct),
        cvar_loss=money(reading.cvar_pct),
        from_high_loss=money(reading.from_high_pct),
        steps=steps,
    )


@router.get(
    "/{symbol}/insider-aftermath",
    response_model=InsiderAftermath,
    summary="Price after insider trades",
)
def insider_aftermath(symbol: Symbol) -> InsiderAftermath:
    """What the price did after the open-market buys and sales the insiders card
    lists (the last year, one row per insider, day and side).

    Hindsight, not a signal: a row is "right" when a buy rose or a sale fell.
    Prices are the listing's own closes, so trades and closes never mix
    currencies; the value shown is the filing's.
    """
    ticker = symbol.strip().upper()
    if is_crypto(ticker) or is_fund(ticker):
        return InsiderAftermath(ticker=ticker)
    filed = insiders(symbol)
    trades = [
        aftermath.Trade(
            day=date.fromisoformat(t.date),
            insider=t.insider,
            role=t.role,
            value=t.value,
            open_market=t.is_open_market,
        )
        for t in filed.trades
        if t.date
    ]
    if not trades:
        return InsiderAftermath(ticker=ticker)
    closes = loaders.daily_closes(ticker, "2y")
    found = aftermath.follow(trades, closes)
    currency = next((t.currency for t in filed.trades if t.currency), None)
    return InsiderAftermath(
        ticker=ticker,
        currency=currency,
        buys=sum(1 for r in found if r.side == "buy"),
        buys_right=sum(1 for r in found if r.side == "buy" and r.right),
        sells=sum(1 for r in found if r.side == "sell"),
        sells_right=sum(1 for r in found if r.side == "sell" and r.right),
        rows=[
            InsiderAfterRow(
                date=r.day.isoformat(),
                insider=r.insider,
                role=r.role,
                side=r.side,  # ty: ignore[invalid-argument-type]
                value=_num(r.value),
                move_pct=round(r.move_pct, 1),
                early_pct=None if r.early_pct is None else round(r.early_pct, 1),
                right=r.right,
            )
            for r in found[: aftermath.SHOWN]
        ],
    )


@router.get("/{symbol}/shorts", response_model=Shorts, summary="Short selling")
def shorts(symbol: Symbol) -> Shorts:
    """What is being bet against the company.

    US names: Yahoo's short interest (already in the fundamentals pull) and
    FINRA's daily short volume. European names: the net short positions of 0.5 %
    or more that the AFM, the Federal Gazette (BaFin) and the FCA publish, read
    from the stored registers. Neither blocks: a register still downloading is
    answered with what is stored, and a name no register matches is null, not
    "no short sellers".
    """
    ticker = symbol.strip().upper()
    out = Shorts(ticker=ticker)
    short_data.ensure_fresh()
    if short_data.eu_listing(ticker):
        entry = short_data.net_short(_issuer_name(ticker))
        if entry is not None:
            out.eu = EuShortPositions(
                source=entry.source,
                issuer=entry.issuer,
                total_pct=entry.total_pct,
                as_of=str(entry.as_of) if entry.as_of else None,
                holders=[
                    ShortHolderRow(
                        name=h.name, pct=h.pct, date=str(h.date) if h.date else None
                    )
                    for h in entry.holders[: short_data.TOP_HOLDERS]
                ],
                holders_count=len(entry.holders),
            )
    elif "." not in ticker and not is_crypto(ticker):
        try:
            info = loaders.fundamentals(ticker).info or {}
        except Exception as exc:  # noqa: BLE001 — a missing section is not a failed page
            obs.warn(
                "api.shorts_info_failed", ticker=ticker, error_type=type(exc).__name__
            )
            info = {}
        interest = short_data.from_info(info)
        volume = short_data.short_volume(ticker)
        if interest is not None or volume is not None:
            out.us = UsShortInterest(
                pct_float=interest.pct_float if interest else None,
                shares_short=_num(interest.shares_short) if interest else None,
                days_to_cover=_num(interest.days_to_cover) if interest else None,
                change_pct=interest.change_pct if interest else None,
                as_of=str(interest.as_of) if interest and interest.as_of else None,
                volume_ratio=volume.ratio if volume else None,
                volume_days=volume.days if volume else None,
                volume_as_of=str(volume.as_of) if volume else None,
            )
    return out


def _issuer_name(ticker: str) -> str | None:
    """The company name BaFin's and the CNMV's registers are searched by
    (`loaders.issuer_name`)."""
    return loaders.issuer_name(ticker)


def _insider_summary(trades) -> InsiderSummary:
    """The aggregate, including the two things `asdict` cannot see.

    `net_value` and `cluster_buy` are properties on the domain's summary, and a
    dataclass-to-dict conversion drops properties silently — leaving a payload
    that says the net is zero for every company on earth. Named field by field
    here so a reader can check the list against the model.
    """
    summary = summarize(trades, history=trades)
    return InsiderSummary(
        window_days=summary.window_days,
        buy_count=summary.buy_count,
        sell_count=summary.sell_count,
        buy_shares=summary.buy_shares,
        sell_shares=summary.sell_shares,
        buy_value=summary.buy_value,
        sell_value=summary.sell_value,
        buyers=summary.buyers,
        sellers=summary.sellers,
        net_value=summary.net_value,
        cluster_buy=summary.cluster_buy,
        deliberate_buyers=summary.deliberate_buyers,
        routine_buyers=summary.routine_buyers,
        planned_sell_count=summary.planned_sell_count,
        planned_sell_value=summary.planned_sell_value,
        unread_sell_count=summary.unread_sell_count,
    )


def _sec_filer(ticker: str) -> bool | None:
    """Does the SEC's ticker map know this symbol? None when it could not say.

    The same map `insider_transactions` keys off, so asking costs a cached
    lookup and answers which of the two empty states a page should print.
    """
    try:
        from stocks.data.edgar import cik_for

        return cik_for(ticker) is not None
    except Exception:
        return None


@router.get("/{symbol}/fund", response_model=Fund, summary="Fund profile")
def fund(symbol: Symbol, base: Base = None) -> Fund:
    """What an ETF, mutual fund or listed closed-end fund is and what it holds.

    `is_fund: false` for an ordinary company, which is an answer and not an
    error: the page asks every ticker and shows this section for the ones that
    have it. A closed-end fund answers from its own filings and NAV line
    (`closed_end`), since Yahoo has no fund data for it.
    """
    ticker = symbol.strip().upper()
    profile = loaders.fund_profile(ticker)
    if profile is None:
        cef = loaders.closed_end(ticker)
        if cef is None:
            return Fund(ticker=ticker, is_fund=False)
        return _closed_end_fund(ticker, cef)
    kind = loaders.asset_kind(ticker)
    return Fund(
        ticker=ticker,
        is_fund=True,
        name=profile.name,
        quote_type=profile.quote_type,
        currency=profile.currency,
        category=profile.category,
        family=profile.family,
        expense_ratio=_num(profile.expense_ratio),
        aum=_num(profile.aum),
        dividend_yield=_num(profile.dividend_yield),
        turnover=_num(profile.turnover),
        description=profile.description,
        legal_type=profile.legal_type,
        bond_duration=_num(profile.bond_duration),
        # The kind knows a bond fund by its name too; Yahoo publishes no asset
        # mix for most UCITS bond lines.
        is_bond_fund=profile.is_bond_fund or kind == BOND_FUND,
        holdings=[
            FundHolding(symbol=h.symbol, name=h.name, weight=h.weight)
            for h in profile.holdings
        ],
        disclosed_weight=profile.disclosed_weight,
        sectors=[[label, weight] for label, weight in profile.sectors],
        asset_classes=[[label, weight] for label, weight in profile.asset_classes],
        cash=_cash_yield(ticker, profile) if kind == MONEY_MARKET else None,
        average_traded=_num(profile.average_traded),
        traded_currency=profile.traded_currency,
        wrapper=_wrapper(ticker, profile),
        capture=_capture(ticker, profile, _base_currency(base) or "EUR"),
        capture_3y=_capture(
            ticker, profile, _base_currency(base) or "EUR", SHORT_WINDOW
        ),
    )


def _capture(
    ticker: str, profile, base: str, window: int | None = None
) -> FundCapture | None:
    """The fund against the index its basket reads against, in `base`.

    The index is the one `fund_wrapper` reads off the name and category, the
    same one the wrapper line names. The fund's own currency is its major
    unit (pence to pounds) so the rate applied is the one its quote needs.
    """
    from stocks.analysis import fund_wrapper
    from stocks.data.symbols import isin_for_symbol

    bench = fund_wrapper.read(
        ticker, profile.name, profile.category, isin_for_symbol(ticker)
    ).benchmark
    if bench is None:
        return None
    native, _ = quote_unit(profile.currency)
    got = loaders.fund_capture(ticker, native, bench.ticker, base, window)
    if got is None:
        return None
    return FundCapture(
        up=got.up,
        down=got.down,
        months=got.months,
        since=got.since,
        benchmark=bench.name,
        currency=base,
    )


@router.get("/{symbol}/entry", response_model=EntryFit, summary="Your entry criteria")
def entry_fit(symbol: Symbol, account: Account, base: Base = None) -> EntryFit:
    """The reader's entry checklist read on one company (`portfolio.entry`):
    how many lines it meets, and each one. Funds and coins have no
    fundamentals to read, and an account without a checklist gets `set`
    false; either way the page draws nothing.

    The weight line reads the position's share of the book when it is held;
    a book that cannot be priced leaves it as a name not held, which meets it.
    """
    from stocks.analysis.portfolio import value_weights
    from stocks.portfolio import entry

    ticker = symbol.strip().upper()
    checklist = entry.load(accounts.load_prefs(account.prefs))
    if checklist is None or not checklist.rules:
        return EntryFit(ticker=ticker)
    if is_crypto(ticker) or is_fund(ticker):
        return EntryFit(ticker=ticker, set=True)
    metrics: dict = {}
    with obs.swallow("api.entry_metrics", ticker=ticker):
        # Read at the header's price, as every card is (`views.ticker.at_live`):
        # a forward P/E or a yield checked at last night's close disagrees with
        # the grid drawn above it.
        metrics = review._shown(
            at_live(loaders.review_metrics(ticker), live_prices([ticker]).get(ticker))
        )
    weight = None
    if any(r.rule == "weight_max" for r in checklist.rules):
        db = str(account.db)
        with obs.swallow("api.entry_weight", ticker=ticker):
            table = loaders.positions_table(
                db, loaders.db_mtime(db), reporting_currency(account, base)
            )
            share = value_weights(table).get(ticker) if not table.empty else None
            weight = None if share is None or pd.isna(share) else float(share)
    readings = entry.check(checklist, metrics, weight)
    return EntryFit(
        ticker=ticker,
        set=True,
        **entry.summary(readings),
        lines=[EntryCheck(**r.as_dict()) for r in readings],
    )


@router.get(
    "/{symbol}/fund/fit", response_model=FundFit, summary="The fund against your book"
)
def fund_fit(symbol: Symbol, account: Account, base: Base = None) -> FundFit:
    """What the fund repeats of the book and what it adds, and what it cost.

    The fund's disclosed top holdings the book already holds directly; the
    book's sector split beside the fund's, and without the fund when it is
    held; the plan's cap on one sector; and the spread and commission the
    reader's own fills of it paid (`portfolio.fees`, the Fees tab's own
    estimate). An empty answer for a company, or a book with nothing in it:
    the card then says nothing.

    Each half degrades on its own: a backtest that cannot be read costs the
    sector rows, a bar download the spread, never the overlap.
    """
    from stocks.analysis import fund_fit as fit_model
    from stocks.analysis.portfolio import value_weights
    from stocks.portfolio import fees
    from stocks.portfolio import plan as plans
    from stocks.portfolio.tax import prefs as tax_prefs

    ticker = symbol.strip().upper()
    profile = loaders.fund_profile(ticker)
    if profile is None:
        return FundFit(ticker=ticker)
    ccy = reporting_currency(account, base)
    db = str(account.db)
    mtime = loaders.db_mtime(db)
    stored = tax_prefs.load(account.prefs)
    jurisdiction, _ = tax_prefs.resolve(stored)
    cap = plans.load(stored).limits.max_sector_pct
    answer = FundFit(
        ticker=ticker,
        base=ccy,
        disclosed_weight=profile.disclosed_weight,
        sector_cap=cap / 100 if cap else None,
        jurisdiction=jurisdiction,
    )
    try:
        table = loaders.positions_table(db, mtime, ccy)
    except Exception as exc:  # noqa: BLE001 — a fund page without the book
        obs.warn(
            "api.fund_fit_failed",
            ticker=ticker,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        return answer
    if table.empty:
        return answer

    weights = value_weights(table)
    labels = [str(label) for label in table.index]
    symbols = {label: _symbol_of(label) for label in labels}
    own = [
        label
        for label in labels
        if label.upper() == ticker or symbols[label].upper() == ticker
    ]
    share = float(sum(w for label in own if pd.notna(w := weights.get(label))))
    answer.held = bool(own)
    answer.fund_share = share if own and share > 0 else None

    names = loaders.listing_names([symbols[label] for label in labels])
    book = [
        fit_model.Held(
            label=label,
            symbol=symbols[label],
            name=names.get(symbols[label], ""),
            weight=float(w) if pd.notna(w := weights.get(label)) else 0.0,
        )
        for label in labels
        if label not in own
    ]
    matched = fit_model.overlap(
        [(h.symbol, h.name, h.weight) for h in profile.holdings], book
    )
    answer.overlap = [
        FundOverlap(
            symbol=m.held.symbol,
            name=m.held.name or m.name,
            fund_weight=m.fund_weight,
            book_weight=m.held.weight,
        )
        for m in matched
    ]
    answer.overlap_weight = float(sum(m.fund_weight for m in matched))

    try:
        report = loaders.basket_report(db, mtime, ccy, "2y")
        if report is not None and report.weights:
            split = loaders.allocation_weights(
                db,
                mtime,
                ccy,
                report.meta,
                "sector",
                report.allocation("sector").to_dict(),
            )
            answer.sectors = [
                FundSectorRow(**asdict(row))
                for row in fit_model.sectors(
                    split, dict(profile.sectors), answer.fund_share
                )
            ]
    except Exception as exc:  # noqa: BLE001 — the card goes on without them
        obs.warn(
            "api.fund_fit_sectors_failed",
            ticker=ticker,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )

    if own:
        txs = [
            t
            for t in loaders.ledger_state(db, mtime, ccy).txs
            if t.ticker in own or t.action == "split"
        ]
        # The name's whole history, income rows included: that is how a coin
        # received as a reward is told from one bought (`fees.by_broker`).
        brokers = fees.by_broker(txs, base=ccy)
        answer.trades = sum(b.trades for b in brokers.values())
        volume = sum(b.volume for b in brokers.values())
        if volume:
            answer.commission = sum(b.commission for b in brokers.values()) / volume
        try:
            spreads = fees.spread_by_broker(txs, loaders.trade_bars(db, mtime), base=ccy)
            measured = sum(s.measured_volume for s in spreads.values())
            if measured:
                answer.spread = sum(s.spread for s in spreads.values()) / measured
        except Exception as exc:  # noqa: BLE001 — an estimate, see `fees_`
            obs.warn(
                "api.fund_fit_spread_failed",
                ticker=ticker,
                error_type=type(exc).__name__,
                error=str(exc)[:300],
            )
    return answer


def _symbol_of(label: str) -> str:
    with obs.swallow("api.fund_fit_symbol"):
        return loaders.display_symbol(label) or label
    return label


def _wrapper(ticker: str, profile) -> FundWrapper:
    """The fund's name read for its wrapper, and today's trading window."""
    from stocks.analysis import fund_wrapper
    from stocks.data.symbols import isin_for_symbol

    read = fund_wrapper.read(
        ticker, profile.name, profile.category, isin_for_symbol(ticker)
    )
    window = fund_wrapper.trade_window(ticker, read.exposure, date.today())
    span = window if isinstance(window, tuple) else None
    return FundWrapper(
        share_class=read.share_class,
        domicile=read.domicile,
        ucits=read.ucits,
        hedged=read.hedged,
        synthetic=read.synthetic,
        tracks=read.tracks,
        exposure=read.exposure,
        window_start=span[0].astimezone(UTC).isoformat() if span else None,
        window_end=span[1].astimezone(UTC).isoformat() if span else None,
        underlying_closed=window is False,
    )


def _cash_yield(ticker: str, profile) -> CashYield | None:
    """A money-market fund's yield off its own price, beside its bank's rate.

    The year of bars is the chart's own download. A pinned-NAV fund's price
    says nothing, so Yahoo's trailing yield stands in for it.
    """
    from stocks.analysis.cash import annualised, is_flat

    try:
        close = loaders.price_bars(ticker, "1y")["Close"]
    except Exception as exc:
        obs.warn("api.cash_yield_failed", ticker=ticker, error_type=type(exc).__name__)
        close = pd.Series(dtype=float)
    if not close.empty and is_flat(close):
        out = CashYield(yield_1y=_num(profile.dividend_yield), source="distribution")
    else:
        out = CashYield(
            yield_3m=_num(annualised(close, 91)),
            yield_1y=_num(annualised(close, 365)),
        )
    if out.yield_3m is None and out.yield_1y is None:
        return None
    if not close.empty:
        out.as_of = pd.Timestamp(close.index[-1]).date().isoformat()
    if policy := loaders.policy_rate(profile.currency or ""):
        out.bank, out.policy_rate, stamp = policy[0], _num(policy[1]), policy[2]
        out.policy_as_of = stamp.isoformat()
    return out


def _figure(figure) -> SourcedFigure:
    return SourcedFigure(
        value=_num(figure.value),
        source=figure.source if figure.value is not None else None,
        as_of=figure.as_of,
        tried=list(figure.tried),
    )


def _closed_end_fund(ticker: str, cef) -> Fund:
    """A closed-end fund in the ETF shape, plus the figures only it has.

    The shared fields (expense ratio, assets, yield, holdings, asset mix) are
    filled so the page's fund layout reads the same for both kinds; `aum` is
    the N-PORT net assets and `dividend_yield` the distribution rate.
    """
    return Fund(
        ticker=ticker,
        is_fund=True,
        name=cef.name,
        quote_type="CEF",
        currency=cef.currency,
        expense_ratio=_num(cef.expense_ratio.value),
        aum=_num(cef.net_assets.value),
        dividend_yield=_num(cef.distribution_rate.value),
        description=cef.description,
        legal_type="Closed-End Fund",
        is_bond_fund=cef.is_bond_fund,
        holdings=[
            FundHolding(symbol=h.symbol, name=h.name, weight=h.weight)
            for h in cef.holdings
        ],
        disclosed_weight=cef.disclosed_weight,
        asset_classes=[[label, weight] for label, weight in cef.asset_classes],
        closed_end=ClosedEnd(
            nav_symbol=cef.nav_symbol,
            nav=_figure(cef.nav),
            price=_figure(cef.price),
            premium=_figure(cef.premium),
            distribution_rate=_figure(cef.distribution_rate),
            expense_ratio=_figure(cef.expense_ratio),
            net_assets=_figure(cef.net_assets),
            total_assets=_figure(cef.total_assets),
            leverage=_figure(cef.leverage),
            holdings_count=cef.holdings_count,
            holdings_as_of=cef.holdings_as_of,
            checks=[
                SourceCheck(
                    metric=c.metric,
                    as_of=c.as_of,
                    official=c.official,
                    official_source=c.official_source,
                    market=_num(c.market),
                    market_source=c.market_source,
                    agree=c.agree,
                    tolerance=c.tolerance,
                )
                for c in cef.checks
            ],
        ),
    )
