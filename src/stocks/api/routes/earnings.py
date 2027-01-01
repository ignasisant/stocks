"""When the watchlist reports, and what happened last time.

One endpoint rather than two: the fetch that finds the next date already
carries the past quarters' columns, so splitting them would double the requests
to Yahoo to say the same thing twice.

The filter sets ship with it. A client could rebuild "portfolio" from
`/portfolio/positions` and "favorites" from `/watchlist`, but the tag groups
would still have to be re-derived and the empty ones dropped — three round
trips and a rule, for something one pass over the same watchlist already knows.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Path, Query

from stocks import loaders, obs
from stocks.analysis.portfolio import value_weights
from stocks.api.deps import Account, reporting_currency
from stocks.cache import ttl_cache
from stocks.config import currency_symbol, load_watchlist
from stocks.data import fx, macro_calendar, market_holidays
from stocks.data.crypto import is_crypto
from stocks.data.dividends import project
from stocks.data.earnings import (
    EarningsResult,
    Quarter,
    fetch_quarters,
    fetch_statement_currency,
    match_quarter,
    pct_change,
    price_reaction,
    prior_quarter,
    year_ago,
)
from stocks.data.estimates import (
    CURRENT_FY,
    CURRENT_Q,
    NEXT_FY,
    NEXT_Q,
    QuarterOutlook,
    quarter_outlook,
)
from stocks.data.funds import is_fund
from stocks.jsonsafe import num as _num
from stocks.portfolio import dividends as dividend_book
from stocks.portfolio import tax, transfers
from stocks.portfolio.ledger import RETURN_OF_CAPITAL, is_reward
from stocks.portfolio.tax import deadlines
from stocks.portfolio.tax import prefs as tax_prefs
from stocks.schemas import (
    CalendarDividend,
    CalendarEvent,
    CalendarPayment,
    CalendarResult,
    CalendarTrade,
    CentralBankDecision,
    ConsensusPeriod,
    EarningsCalendar,
    EarningsResultDetail,
    MarketHoliday,
    QuarterBreakdown,
    QuarterFigures,
    RepurchaseWindow,
    TaxDeadline,
)

router = APIRouter(tags=["earnings"])

Symbol = Annotated[
    str, Path(min_length=1, max_length=32, description="Ticker, e.g. AAPL.")
]


def _result(result: EarningsResult) -> CalendarResult:
    return CalendarResult(
        ticker=result.ticker,
        date=result.date.isoformat(),
        eps_estimate=_num(result.eps_estimate),
        reported_eps=_num(result.reported_eps),
        surprise_pct=None if result.mixed_basis else _num(result.surprise_pct),
        beat=result.beat,
        mixed_basis=result.mixed_basis,
    )


@router.get("/earnings", response_model=EarningsCalendar, summary="Reporting calendar")
def earnings(account: Account) -> EarningsCalendar:
    """The account's calendar — watchlist and open positions alike: what is
    coming and what already printed.

    Coins and funds are dropped before the fetch — neither ever reports, and
    asking spends a request on Yahoo answering "no earnings dates found". They
    come back in `skipped` instead of vanishing, so a client showing a watchlist
    beside this does not have to explain the gap itself. Fund classification
    stays cache-only: a cold cache leaves a fund in the list rather than
    blocking the calendar on a lookup.
    """
    holdings = load_watchlist(account.watchlist)
    reporting = [
        h
        for h in holdings
        if not is_crypto(h.ticker) and not is_fund(h.ticker, fetch=False)
    ]
    covered = {h.ticker for h in reporting}
    skipped = [h.ticker for h in holdings if h.ticker not in covered]

    # Portfolio = open ledger positions, plus any watchlist entry carrying
    # shares. The two disagree whenever a name was added by hand.
    db = str(account.db)
    held = set(loaders.held(db, loaders.db_mtime(db)))
    events, results = loaders.earnings_calendar(
        loaders.calendar_tickers(holdings, held)
    )

    groups: dict[str, list[str]] = {}
    if portfolio := held | {h.ticker for h in reporting if h.is_position}:
        groups["portfolio"] = sorted(portfolio)
    if favorites := {h.ticker for h in reporting if h.favorite}:
        groups["favorites"] = sorted(favorites)
    tags: dict[str, set[str]] = {}
    for holding in reporting:
        for tag in holding.tags:
            tags.setdefault(tag, set()).add(holding.ticker)
    groups.update({tag: sorted(names) for tag, names in sorted(tags.items())})

    # The filing dates of wherever the account is taxed — resolved the way
    # `/portfolio/tax` resolves it, so both screens speak of the same country.
    code, _ = tax_prefs.resolve(tax_prefs.load(account.prefs))
    today = date.today()
    tax_deadlines = [
        TaxDeadline(
            key=d.key,
            date=d.date.isoformat(),
            days_until=d.days_until(today),
            year=d.year_label,
            approximate=d.approximate,
            remind=d.due_soon(today),
        )
        for d in deadlines.calendar(code, today)
    ]
    dividends = _dividends(account, today)
    windows = _repurchase_windows(account, code, today)
    trades, payments = _book(account, today)

    return EarningsCalendar(
        upcoming=[
            CalendarEvent(
                ticker=event.ticker,
                date=event.date.isoformat() if event.date else None,
                days_until=event.days_until,
            )
            for event in events
        ],
        results=[_result(result) for result in results],
        groups=groups,
        skipped=skipped,
        jurisdiction=code,
        tax_deadlines=tax_deadlines,
        dividends=dividends,
        repurchase_windows=windows,
        central_banks=_central_banks(today),
        trades=trades,
        payments=payments,
        market_holidays=_market_holidays(
            [h.ticker for h in holdings] + list(held), today
        ),
        weights=_weights(account),
    )


def _weights(account: Account) -> dict[str, float]:
    """Each open position's share of the book, for the "how much does this
    print weigh" line. Prices come off the same table the Positions tab reads,
    so the figure agrees with it. Any failure leaves it empty: a calendar
    without weights is still a calendar."""
    db = str(account.db)
    with obs.swallow("api.calendar_weights"):
        table = loaders.positions_table(
            db, loaders.db_mtime(db), reporting_currency(account)
        )
        if table.empty:
            return {}
        return {
            str(ticker): float(weight)
            for ticker, weight in value_weights(table).items()
            if weight == weight and weight > 0
        }
    return {}


# How far back the past ex-dates reach: about as far as the past prints do
# (`get_earnings_dates(limit=12)`), which is as far as anyone pages the grid.
DIVIDEND_LOOKBACK_DAYS = 730


def _dividends(account: Account, today: date) -> list[CalendarDividend]:
    """The book's ex-dates: the ones its shares were owed, and the next declared.

    The past half is what the ledger's shares were entitled to on each ex-date,
    priced from Yahoo's per-share history — a statement that never booked the
    cash still gets its chip. The future half is each open position's next
    declared ex-date with the shares held today, since that is what it would
    pay on; the amount is the last payment's, because Yahoo publishes the date
    before the figure. Past the declared date, the rest of the next 52 weeks
    is last year's schedule moved forward (`dividends.project`), flagged
    `projected`.

    Any part failing (Yahoo throttled, a dead symbol) leaves it empty: the
    reporting calendar around it is worth more than a 503 for want of a chip.
    """
    db = str(account.db)
    mtime = loaders.db_mtime(db)
    ccy = reporting_currency(account)
    since = (today - timedelta(days=DIVIDEND_LOOKBACK_DAYS)).isoformat()
    rows: dict[tuple[str, str], CalendarDividend] = {}
    with obs.swallow("api.calendar_dividends_past"):
        for p in loaders.dividend_payments(db, mtime, ccy):
            if p.ex_date < since:
                continue
            rows[(p.ticker, p.ex_date)] = CalendarDividend(
                ticker=p.ticker,
                date=p.ex_date,
                days_until=(date.fromisoformat(p.ex_date) - today).days,
                per_share=_num(p.per_share),
                shares=_num(p.shares),
                amount=_num(p.gross),
                currency=p.currency,
            )
    shares: dict[str, float] = {}
    txs: list = []
    with obs.swallow("api.calendar_dividends_next"):
        txs, positions, _ = loaders.ledger_state(db, mtime, ccy)
        shares = {p.ticker: p.quantity for p in positions if p.quantity > 0}
        for event in loaders.ex_dividends(tuple(sorted(shares))):
            day = event.ex_date.isoformat()
            # An ex-date that is today is already in the history above.
            if (event.ticker, day) in rows:
                continue
            quantity = shares[event.ticker]
            amount = event.cash(quantity)
            rows[(event.ticker, day)] = CalendarDividend(
                ticker=event.ticker,
                date=day,
                days_until=(event.ex_date - today).days,
                per_share=_num(event.per_share),
                shares=_num(quantity),
                amount=_num(amount),
                currency=event.currency,
            )
    with obs.swallow("api.calendar_dividends_projected"):
        found = loaders.dividend_histories(tuple(sorted(shares)))
        for ticker, quantity in sorted(shares.items()):
            if (history := found.get(ticker)) is None:
                continue
            declared = [
                date.fromisoformat(row.date)
                for row in rows.values()
                if row.ticker == ticker and row.days_until >= 0
            ]
            for event in project(history, today, declared):
                day = event.ex_date.isoformat()
                rows[(ticker, day)] = CalendarDividend(
                    ticker=ticker,
                    date=day,
                    days_until=event.days_until,
                    per_share=_num(event.per_share),
                    shares=_num(quantity),
                    amount=_num(event.cash(quantity)),
                    currency=event.currency,
                    projected=True,
                )
    out = sorted(rows.values(), key=lambda row: (row.date, row.ticker))
    with obs.swallow("api.calendar_dividends_withholding"):
        _withholding(out, txs)
    with obs.swallow("api.calendar_dividends_fx"):
        _in_base(out, ccy, today)
    return out


def _withholding(rows: list[CalendarDividend], txs: list) -> None:
    """What the source country keeps, as this book's own statements recorded it.

    The name's own booked withholdings first, then the ones on other payments
    in the same currency (`dividends.withholding_rates`). Nothing is assumed
    past that: a treaty rate is the reader's paperwork, not ours to guess.
    """
    by_ticker, by_currency = dividend_book.withholding_rates(transfers.relabel(txs))
    for row in rows:
        if (rate := by_ticker.get(row.ticker)) is not None:
            row.withholding, row.withholding_basis = _num(rate), "ticker"
        elif row.currency and (rate := by_currency.get(row.currency.upper())) is not None:
            row.withholding, row.withholding_basis = _num(rate), "currency"


def _in_base(rows: list[CalendarDividend], base: str, today: date) -> None:
    """Each amount in the reporting currency, the way the income tab values it.

    A payment that went ex at that day's rate; one still ahead at today's
    (`dividends.forward_totals`' rule). One prefetch covers every pair, and a
    currency the rate source refuses leaves its rows without, not the rest.
    """
    def day(row: CalendarDividend) -> str:
        return row.date if row.days_until < 0 else today.isoformat()

    priced: list[tuple[CalendarDividend, float, str]] = []
    for row in rows:
        row.base_currency = base
        if row.amount is not None and row.currency:
            priced.append((row, row.amount, row.currency))
    fx.prefetch(((day(row), currency) for row, _, currency in priced), quote=base)
    refused: set[str] = set()
    for row, amount, currency in priced:
        if currency in refused:
            continue
        try:
            row.amount_base = _num(fx.to_base(amount, currency, day(row), base))
        except Exception:
            refused.add(currency)


def _repurchase_windows(
    account: Account, code: str, today: date
) -> list[RepurchaseWindow]:
    """The loss sales a buy-back would still block, under the account's rules.

    Replayed the way `/portfolio/tax` replays — at the jurisdiction's currency
    and under its own share matching, with acquisitions read off the relabelled
    ledger (`tax.buy_dates`) — so this and the tax tab agree on which losses a
    repurchase already took. A failure leaves the list empty, like the chips.
    """
    jurisdiction = tax.get(code)
    if not jurisdiction.repurchase_window:
        return []
    db = str(account.db)
    with obs.swallow("api.calendar_repurchase_windows"):
        txs, _, realized = loaders.ledger_state(
            db, loaders.db_mtime(db), jurisdiction.currency, jurisdiction.matching,
            jurisdiction.defers_fund_switches,
        )
        return [
            RepurchaseWindow(
                ticker=w.ticker,
                sell_date=w.sold.isoformat(),
                date=w.clears.isoformat(),
                days_until=(w.clears - today).days,
                loss=_num(w.loss) or 0.0,
                currency=jurisdiction.currency,
                window=jurisdiction.repurchase_window,
            )
            for w in jurisdiction.open_windows(realized, tax.buy_dates(txs), today)
        ]
    return []


def _central_banks(today: date) -> list[CentralBankDecision]:
    """Every Fed and ECB decision day `macro_calendar` carries, oldest first.

    A fixed list of a year or two, eight a bank — short enough to send whole
    rather than window, and the grid only draws the month it is on.
    """
    return sorted(
        (
            CentralBankDecision(
                bank=bank, date=day.isoformat(), days_until=(day - today).days
            )
            for bank, days in macro_calendar.DECISIONS.items()
            for day in days
        ),
        key=lambda row: (row.date, row.bank),
    )


def _book(
    account: Account, today: date
) -> tuple[list[CalendarTrade], list[CalendarPayment]]:
    """What the reader did and what landed: the ledger's trades and payouts.

    Read off the relabelled ledger, so a book moved between brokers draws one
    name, the one the chips and filters already use. Fills of one name on one
    day and side are summed: a statement that split an order in five is still
    one decision. A sell carries the gain its matched lots realised, from the
    same FIFO replay in the reporting currency the portfolio screen shows.

    Same lookback as the past ex-dates, and the same rule on failure: a broken
    replay leaves these empty, never the calendar around them.
    """
    db = str(account.db)
    ccy = reporting_currency(account)
    since = (today - timedelta(days=DIVIDEND_LOOKBACK_DAYS)).isoformat()
    trades: list[CalendarTrade] = []
    payments: list[CalendarPayment] = []
    with obs.swallow("api.calendar_book"):
        txs, _, realized = loaders.ledger_state(db, loaders.db_mtime(db), ccy)
        gains: dict[tuple[str, str], float] = {}
        for sale in realized:
            key = (sale.ticker, sale.sell_date)
            gains[key] = gains.get(key, 0.0) + sale.gain
        days: dict[tuple[str, str, str], CalendarTrade] = {}
        for tx in transfers.relabel(txs):
            if tx.date < since:
                continue
            until = (date.fromisoformat(tx.date) - today).days
            if tx.action in ("buy", "sell") and not is_reward(tx):
                key = (tx.ticker, tx.date, tx.action)
                row = days.get(key)
                if row is None:
                    row = days[key] = CalendarTrade(
                        ticker=tx.ticker,
                        date=tx.date,
                        days_until=until,
                        side=tx.action,
                        quantity=0.0,
                        amount=0.0,
                        currency=tx.currency,
                        base_currency=ccy,
                    )
                row.quantity += tx.quantity
                row.amount += tx.quantity * tx.price
                row.fee += tx.fee
            elif tx.action in ("dividend", RETURN_OF_CAPITAL):
                payments.append(
                    CalendarPayment(
                        ticker=tx.ticker,
                        date=tx.date,
                        days_until=until,
                        gross=_num(tx.price) or 0.0,
                        withheld=_num(tx.fee) or 0.0,
                        net=_num(tx.price - tx.fee) or 0.0,
                        currency=tx.currency,
                        capital=tx.action == RETURN_OF_CAPITAL,
                        base_currency=ccy,
                    )
                )
        for row in days.values():
            row.price = _num(row.amount / row.quantity) if row.quantity else None
            row.amount = _num(row.amount) or 0.0
            row.fee = _num(row.fee) or 0.0
            if row.side == "sell":
                row.gain = _num(gains.get((row.ticker, row.date)))
        trades = sorted(days.values(), key=lambda r: (r.date, r.ticker, r.side))
        payments.sort(key=lambda r: (r.date, r.ticker))
    with obs.swallow("api.calendar_payments_fx"):
        fx.prefetch(((p.date, p.currency) for p in payments), quote=ccy)
        for payment in payments:
            try:
                payment.net_base = _num(
                    fx.to_base(payment.net, payment.currency, payment.date, ccy)
                )
            except Exception:
                continue
    return trades, payments


def _market_holidays(tickers: list[str], today: date) -> list[MarketHoliday]:
    """The closures of every exchange something on the calendar trades on.

    A venue nobody here trades on would only be noise: a book of US names has
    no use for Xetra's Christmas Eve. Coins never close.
    """
    venues = {
        v
        for ticker in tickers
        if not is_crypto(ticker) and (v := market_holidays.venue(ticker))
    }
    return sorted(
        (
            MarketHoliday(
                venue=venue,
                date=day.isoformat(),
                days_until=(day - today).days,
                kind=kind,
            )
            for venue in venues
            for day, kind in market_holidays.DAYS.get(venue, {}).items()
        ),
        key=lambda row: (row.date, row.venue),
    )


# ------------------------------------------------------------ one past print
# What the result dialog draws under its headline tiles, as data. The reaction
# and the quarter detail are cached for six hours, and the caches live here
# rather than in `loaders` because the result dialog is their only caller.

# Quarters the trend bars and detail tables show. yfinance publishes five
# quarters of the income statement, so a taller stack would draw empty rows.
TREND_QUARTERS = 5

# The per-period grid under the outlook, in reading order: the quarter in
# flight, the next, then both fiscal years.
OUTLOOK_PERIODS = (CURRENT_Q, NEXT_Q, CURRENT_FY, NEXT_FY)

_DETAIL_TTL = 6 * 3600.0


@ttl_cache(_DETAIL_TTL, max_entries=128)
def _reaction(ticker: str, iso: str) -> float | None:
    """% move across a print. `price_reaction` never raises — it answers None."""
    return price_reaction(ticker, date.fromisoformat(iso))


@ttl_cache(_DETAIL_TTL, max_entries=64)
def _statements(ticker: str) -> tuple[list[Quarter], str | None]:
    """(quarters newest-first, the currency they are filed in).

    A rate limit RE-RAISES out of `fetch_quarters` and so out of this cache
    without being stored — `ttl_cache` only keeps what returned — which is the
    point: a throttled minute must not answer "no statements" for six hours.
    """
    quarters = fetch_quarters(ticker)
    return quarters, fetch_statement_currency(ticker) if quarters else None


def _figures(quarters: list[Quarter], q: Quarter) -> QuarterFigures:
    back_y, back_q = year_ago(quarters, q), prior_quarter(quarters, q)
    return QuarterFigures(
        end=q.end.isoformat(),
        revenue=_num(q.revenue),
        gross_profit=_num(q.gross_profit),
        operating_income=_num(q.operating_income),
        net_income=_num(q.net_income),
        pretax_income=_num(q.pretax_income),
        tax_provision=_num(q.tax_provision),
        rnd=_num(q.rnd),
        diluted_eps=_num(q.diluted_eps),
        diluted_shares=_num(q.diluted_shares),
        gross_margin=_num(q.gross_margin),
        operating_margin=_num(q.operating_margin),
        net_margin=_num(q.net_margin),
        rnd_intensity=_num(q.rnd_intensity),
        tax_rate=_num(q.tax_rate),
        revenue_yoy=_num(pct_change(q.revenue, back_y.revenue if back_y else None)),
        revenue_qoq=_num(pct_change(q.revenue, back_q.revenue if back_q else None)),
    )


def _bps(current: float | None, previous: float | None) -> float | None:
    """Margin move in basis points (both inputs are fractions)."""
    if current is None or previous is None:
        return None
    return _num((current - previous) * 10_000)


def _breakdown(quarters: list[Quarter], q: Quarter) -> QuarterBreakdown:
    """The reported quarter and its comparisons, exactly as the tiles take them.

    TTM reads the LATEST four quarters, not the four ending at `q`: for the
    print a reader opens most (the last one) the two are the same four.
    """
    prev_y = year_ago(quarters, q)
    last_four = [x.revenue for x in quarters[:4]]
    ttm = (
        sum(v for v in last_four if v is not None)
        if len(last_four) == 4 and all(v is not None for v in last_four)
        else None
    )
    return QuarterBreakdown(
        quarter=_figures(quarters, q),
        revenue_ttm=_num(ttm),
        net_income_yoy=_num(
            pct_change(q.net_income, prev_y.net_income if prev_y else None)
        ),
        shares_yoy=_num(
            pct_change(q.diluted_shares, prev_y.diluted_shares if prev_y else None)
        ),
        gross_margin_bps=_bps(q.gross_margin, prev_y.gross_margin if prev_y else None),
        operating_margin_bps=_bps(
            q.operating_margin, prev_y.operating_margin if prev_y else None
        ),
        net_margin_bps=_bps(q.net_margin, prev_y.net_margin if prev_y else None),
    )


def _consensus(view: QuarterOutlook) -> ConsensusPeriod:
    return ConsensusPeriod(
        period=view.period,
        eps_avg=_num(view.eps_avg),
        eps_low=_num(view.eps_low),
        eps_high=_num(view.eps_high),
        eps_growth=_num(view.eps_growth),
        eps_analysts=view.eps_analysts,
        rev_avg=_num(view.rev_avg),
        rev_low=_num(view.rev_low),
        rev_high=_num(view.rev_high),
        rev_growth=_num(view.rev_growth),
        rev_analysts=view.rev_analysts,
        currency=view.currency,
        currency_prefix=currency_symbol(view.currency),
    )


@router.get(
    "/earnings/{symbol}/result",
    response_model=EarningsResultDetail,
    summary="One past print, broken down",
)
def result_detail(
    symbol: Symbol,
    account: Account,
    day: Annotated[
        date, Query(alias="date", description="The report date, ISO (YYYY-MM-DD).")
    ],
) -> EarningsResultDetail:
    """Everything the result dialog shows for the print `symbol` made on `date`.

    The headline (the print itself, the per-ticker surprise record, the price
    reaction) always answers: those come from caches that degrade to empty
    rather than raise. The breakdown underneath is three more Yahoo payloads —
    the quarterly income statement, its filing currency, the estimates — and
    when those fail the response says `unavailable` instead of failing whole:
    a toast, and the tiles stay.

    Any ticker, not only the watchlist's: the Home screen opens this from its
    own past-earnings chips, and a print is public information.
    """
    ticker = symbol.strip().upper()
    iso = day.isoformat()
    _, reported = loaders.earnings(ticker)
    history = sorted(reported, key=lambda r: r.date, reverse=True)
    printed = next((r for r in history if r.date == day), None)

    detail = EarningsResultDetail(
        ticker=ticker,
        name=loaders.company_name(ticker, str(account.watchlist)) or "",
        logo=loaders.logo(ticker),
        date=iso,
        result=_result(printed) if printed else None,
        history=[_result(r) for r in history],
    )
    # A date the feed has no figures for gets the bare header: nothing below it
    # would be about a print that exists.
    if printed is None:
        return detail

    detail.price_reaction = _num(_reaction(ticker, iso))
    try:
        quarters, currency = _statements(ticker)
        raw = loaders.estimates(ticker)
    except Exception as exc:  # noqa: BLE001 — the headline must survive this
        obs.warn(
            "api.earnings_detail_failed",
            ticker=ticker,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        detail.unavailable = True
        return detail

    q = match_quarter(quarters, day) if quarters else None
    detail.quarter_state = "matched" if q else "pending" if quarters else "none"
    detail.currency = currency
    detail.currency_prefix = currency_symbol(currency)
    detail.trend = [_figures(quarters, x) for x in quarters[:TREND_QUARTERS]]
    if q is not None:
        detail.breakdown = _breakdown(quarters, q)
        if printed.reported_eps is not None and q.diluted_eps is not None:
            detail.eps_gaap_gap = _num(printed.reported_eps - q.diluted_eps)

    headline = quarter_outlook(raw, NEXT_Q)
    if not headline.empty:
        detail.outlook = _consensus(headline)
        detail.outlook_periods = [
            _consensus(view)
            for view in (quarter_outlook(raw, p) for p in OUTLOOK_PERIODS)
            if not view.empty
        ]
    return detail
