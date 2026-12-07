"""Earnings calendar: next report date per ticker + upcoming-window reminders.

Aggressive growth names gap hard on prints, so the point is a heads-up N days
before earnings — plus the rear-view mirror: past prints with reported vs
estimated EPS, so the calendar shows how recent quarters landed. Date selection
(next_after / build_events) is pure and tested; only fetch_earnings /
price_reaction touch yfinance.

Two sources, read in this order. Finnhub's whole-market calendar
(`finnhub.earnings_window`) is one read for every US name on every list in
the process: the next dates and the last quarter's print, a few requests
every six hours. Yahoo is a request or two per name, so it is kept for what
the window cannot say — a listing outside the US, a name the window has no
upcoming date for, a process without a Finnhub key — and for the deeper
history the ticker page draws (`fetch_earnings`, twelve prints back).
"""

from __future__ import annotations

import calendar as _calendar
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from stocks import obs
from stocks.config import Holding, load_watchlist
from stocks.data import finnhub
from stocks.data.fetch import resolve


@dataclass
class EarningsEvent:
    ticker: str
    date: date | None
    days_until: int | None = None


# A surprise this large on an estimate at least this big is read as two
# bases set against each other (`EarningsResult.mixed_basis`). Below the floor
# a few cents either way is a large percentage and nothing more.
MIXED_BASIS_SURPRISE_PCT = 50.0
MIXED_BASIS_MIN_ESTIMATE = 0.20


@dataclass
class EarningsResult:
    """A reported quarter: what the street expected vs what printed."""

    ticker: str
    date: date
    eps_estimate: float | None = None
    reported_eps: float | None = None
    surprise_pct: float | None = None

    @property
    def mixed_basis(self) -> bool:
        """The reported figure and the estimate are too far apart to be the
        same kind of EPS: a GAAP print set against an adjusted consensus.

        Both feeds do it. Finnhub carried UBER's Q3 2026 as 0.25 (GAAP, a
        476 M$ revaluation loss inside) against 0.98 (the adjusted
        consensus) and called a beat a -74.6 % miss; Yahoo has FISV-style
        GAAP charges and tax releases that land hundreds of percent off. A
        real miss or beat past half the estimate on an estimate this size is
        rare enough that saying "not comparable" costs less than a verdict
        that is wrong. Inferred, not known: no feed says which basis it is.
        """
        estimate = self.eps_estimate
        if estimate is None or abs(estimate) < MIXED_BASIS_MIN_ESTIMATE:
            return False
        surprise = self.surprise_pct
        if surprise is None and self.reported_eps is not None:
            surprise = (self.reported_eps - estimate) / abs(estimate) * 100
        return surprise is not None and abs(surprise) >= MIXED_BASIS_SURPRISE_PCT

    @property
    def beat(self) -> bool | None:
        """True beat / False miss / None when there's nothing to compare —
        including a print whose figures are not on the same basis."""
        if self.mixed_basis:
            return None
        if self.surprise_pct is not None:
            return self.surprise_pct >= 0
        if self.reported_eps is not None and self.eps_estimate is not None:
            return self.reported_eps >= self.eps_estimate
        return None


def _to_date(value) -> date | None:
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError):
        return None
    # NaT is pandas' missing-date singleton, not a Timestamp — this both
    # screens it and is the narrowing a type checker can follow.
    if not isinstance(ts, pd.Timestamp):
        return None
    return ts.date()


def _to_float(value) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(f) else f


def next_after(dates: list[date], ref: date) -> date | None:
    """Earliest date on or after `ref`; None if all are in the past."""
    future = [d for d in dates if d >= ref]
    return min(future) if future else None


def build_events(
    dated: dict[str, list[date]], ref: date, within_days: int | None = None
) -> list[EarningsEvent]:
    """Turn {ticker: [dates]} into upcoming events, sorted soonest-first.

    Pure: no network, no clock. `within_days` keeps only reports at most that
    many days out; None keeps every ticker with a known future date.
    """
    events: list[EarningsEvent] = []
    for ticker, dates in dated.items():
        nxt = next_after(dates, ref)
        days = (nxt - ref).days if nxt else None
        events.append(EarningsEvent(ticker, nxt, days))
    if within_days is not None:
        events = [
            e for e in events if e.days_until is not None and e.days_until <= within_days
        ]
    else:
        # Filter on the same field the sort reads: `days_until` is None
        # exactly when `date` is, and keeping them in step is what makes the
        # sort key total.
        events = [e for e in events if e.days_until is not None]
    return sorted(events, key=lambda e: e.days_until or 0)


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    """Shift a (year, month) by `delta` months, wrapping the year. Pure."""
    index = (year * 12 + (month - 1)) + delta
    return index // 12, index % 12 + 1


def month_weeks(year: int, month: int) -> list[list[date]]:
    """Weeks (Mon-first) of `date`s covering the month, incl. adjacent spill.

    Thin wrapper over stdlib calendar so the page can render a grid without
    reaching for the network. Each inner list is exactly 7 dates.
    """
    return _calendar.Calendar(firstweekday=0).monthdatescalendar(year, month)


def group_by_date(events: Iterable) -> dict[date, list]:
    """Index events/results by their date (items with no date are dropped)."""
    grouped: dict[date, list] = defaultdict(list)
    for e in events:
        if e.date is not None:
            grouped[e.date].append(e)
    return dict(grouped)


def fetch_earnings(ticker: str) -> tuple[list[date], list[EarningsResult]]:
    """One yfinance pass: all known earnings dates + past reported results.

    get_earnings_dates carries EPS estimate / reported / surprise per row;
    rows with a reported figure become EarningsResults, every date (past and
    future, plus the forward-looking `calendar` entries) lands in the list.
    """
    import yfinance as yf
    from yfinance.exceptions import YFRateLimitError

    from stocks.data.crypto import is_crypto
    from stocks.data.funds import is_fund

    # Coins and funds never report. Screened here, the one choke point every
    # caller goes through (the calendar, the briefing, the price chart's event
    # markers), so a watchlist holding an ETF stops spending a round trip per
    # refresh on Yahoo answering "no earnings dates found". Classification is
    # cache-only: a fund the cache hasn't met yet costs one empty lookup, not
    # a blocking `.info` inside a thread pool.
    if is_crypto(ticker) or is_fund(ticker, fetch=False):
        return [], []

    # A dead symbol failing in resolve()/Ticker() must not abort a whole
    # pool.map in upcoming()/calendar_events() — but rate limits re-raise so
    # the web app's banner still sees them.
    try:
        symbol = resolve(ticker)
        # A book holds a fund under its broker code or ISIN, which the catalog
        # does not know; the line it resolves to (VUAA.DE, MEUD.PA) it does.
        if symbol != ticker and is_fund(symbol, fetch=False):
            return [], []
        t = yf.Ticker(symbol)
    except YFRateLimitError:
        raise
    except Exception:
        return [], []
    found: set[date] = set()
    results: dict[date, EarningsResult] = {}
    with obs.swallow("earnings.dates", ticker=ticker):
        df = t.get_earnings_dates(limit=12)
        if df is not None and not df.empty:
            for idx, row in df.iterrows():
                if (dd := _to_date(idx)) is None:
                    continue
                found.add(dd)
                reported = _to_float(row.get("Reported EPS"))
                if reported is not None:
                    results[dd] = EarningsResult(
                        ticker,
                        dd,
                        eps_estimate=_to_float(row.get("EPS Estimate")),
                        reported_eps=reported,
                        surprise_pct=_to_float(row.get("Surprise(%)")),
                    )
    # The dates table is read from the future backwards, so it normally
    # carries the next print already. `calendar` is a second request for the
    # same fact; it is only worth paying when the table came back without one
    # — a name Yahoo lists no upcoming row for, or an empty table.
    today = date.today()
    if not any(d >= today for d in found):
        with obs.swallow("earnings.calendar", ticker=ticker):
            cal = t.calendar
            raw = cal.get("Earnings Date") if isinstance(cal, dict) else None
            if raw is not None:
                for d in raw if isinstance(raw, (list, tuple)) else [raw]:
                    if (dd := _to_date(d)) is not None:
                        found.add(dd)
    with obs.swallow("earnings.window_overlay", ticker=ticker):
        _prefer_window(ticker, symbol, found, results)
    return sorted(found), sorted(results.values(), key=lambda r: r.date)


def _prefer_window(
    ticker: str, symbol: str, found: set[date], results: dict[date, EarningsResult]
) -> None:
    """Swap Yahoo's figures for Finnhub's on a print both carry, in place.

    The calendar answers most US names from Finnhub's window and the rest
    from Yahoo, so without this one week's prints come from two feeds that
    disagree on what EPS is: DUOL Q3 2026 was 0.57 against 0.58 in the
    window and 1.32 against 1.59 in Yahoo's table, the only one the calendar
    read because the window had no next date for it. The window is already in
    memory; a name it does not list keeps Yahoo's figures.
    """
    if not finnhub.covers(symbol):
        return
    window = finnhub.earnings_window()
    rows = (window or {}).get(finnhub.spelling(symbol))
    if not rows:
        return
    for printed in from_window(ticker, rows)[1]:
        near = [
            d for d in results
            if abs((d - printed.date).days) <= CONSENSUS_SLACK_DAYS
        ]
        # Yahoo's date stays: it is the one in `found`, and the chart's
        # markers and the calendar's cells are keyed on it.
        day = near[0] if near else printed.date
        for d in near:
            del results[d]
        printed.date = day
        results[day] = printed
        found.add(day)


# One name's (dates, results), the shape `fetch_earnings` answers.
Fetch = Callable[[str], tuple[list[date], list[EarningsResult]]]


def earnings_dates(ticker: str) -> list[date]:
    """Known earnings dates (past + future) for one ticker, via yfinance."""
    return fetch_earnings(ticker)[0]


def from_window(ticker: str, rows: list[dict]) -> tuple[list[date], list[EarningsResult]]:
    """One symbol's rows of Finnhub's calendar as (dates, reported results).

    Pure. Every dated row is a date; a row with an `epsActual` is a result,
    its surprise computed against the estimate the way Yahoo's column is
    (none when there was no estimate to beat).
    """
    found: set[date] = set()
    results: dict[date, EarningsResult] = {}
    for row in rows:
        if (dd := _to_date(row.get("date"))) is None:
            continue
        found.add(dd)
        reported = _to_float(row.get("epsActual"))
        if reported is None:
            continue
        estimate = _to_float(row.get("epsEstimate"))
        results[dd] = EarningsResult(
            ticker,
            dd,
            eps_estimate=estimate,
            reported_eps=reported,
            surprise_pct=(
                (reported - estimate) / abs(estimate) * 100 if estimate else None
            ),
        )
    return sorted(found), sorted(results.values(), key=lambda r: r.date)


def _window_symbol(ticker: str) -> str | None:
    """`ticker` in the spelling Finnhub's window keys, or None when it is
    not a US listing — a suffixed, indexed or crypto name is Yahoo's alone."""
    try:
        symbol = resolve(ticker)
    except Exception:
        return None
    return finnhub.spelling(symbol) if finnhub.covers(symbol) else None


def _gather(
    tickers: list[str], ref: date, max_workers: int, fetch: Fetch | None = None
) -> list[tuple[list[date], list[EarningsResult]]]:
    """(dates, results) per ticker, in the order given.

    The US names Finnhub's window lists with a date on or after `ref` are
    answered from it without a request of their own; everything else goes to
    Yahoo in parallel, one `fetch_earnings` each. A name the window carries
    but holds no upcoming date for is not taken as "no date": Yahoo may still
    know one, and asking costs what it always cost.

    `fetch` stands in for `fetch_earnings` on the Yahoo path, so a caller
    holding a per-name memo can hand it in.
    """
    from stocks.data.crypto import is_crypto
    from stocks.data.funds import is_fund

    answers: dict[str, tuple[list[date], list[EarningsResult]]] = {}
    window = finnhub.earnings_window(ref)
    if window:
        for ticker in dict.fromkeys(tickers):
            if is_crypto(ticker) or is_fund(ticker, fetch=False):
                continue
            symbol = _window_symbol(ticker)
            rows = window.get(symbol) if symbol else None
            if rows and any(
                (dd := _to_date(r.get("date"))) is not None and dd >= ref for r in rows
            ):
                answers[ticker] = from_window(ticker, rows)
    rest = list(dict.fromkeys(t for t in tickers if t not in answers))
    if rest:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            answers.update(
                zip(rest, pool.map(fetch or fetch_earnings, rest), strict=True)
            )
    return [answers[t] for t in tickers]


@dataclass(frozen=True)
class Consensus:
    """What the street expects of one upcoming print."""

    eps: float | None
    revenue: float | None  # in the currency the company reports in
    hour: str | None = None  # bmo (before the open) / amc (after the close)


# Two sources call the same print a day or two apart (time zones, a date
# Yahoo has not moved yet): within this many days it is the same report.
CONSENSUS_SLACK_DAYS = 3


def consensus(ticker: str, day: date) -> Consensus | None:
    """The estimates for `ticker`'s print on `day`, or None when no source
    has them for that date.

    Finnhub's window first: its rows carry EPS and revenue estimates for every
    US print it lists, already read for the dates, so they cost nothing.
    Otherwise Yahoo's `calendar`, one request — and only when the date it
    gives is this one, since outside a season it still shows the last print's
    figures. The chat asked for these once and filled them from memory with
    two-year-old quarters (local review 2026-10-30: RDDT 312 M$ of revenue
    against an 875 M$ consensus).
    """
    import yfinance as yf

    def near(d) -> bool:
        dd = _to_date(d)
        return dd is not None and abs((dd - day).days) <= CONSENSUS_SLACK_DAYS

    symbol = _window_symbol(ticker)
    window = finnhub.earnings_window() if symbol else None
    for row in (window or {}).get(symbol or "", []):
        if near(row.get("date")):
            eps = _to_float(row.get("epsEstimate"))
            revenue = _to_float(row.get("revenueEstimate"))
            if eps is not None or revenue is not None:
                return Consensus(eps, revenue, row.get("hour") or None)
    with obs.swallow("earnings.consensus", ticker=ticker):
        cal = yf.Ticker(resolve(ticker)).calendar
        if not isinstance(cal, dict):
            return None
        raw = cal.get("Earnings Date")
        dates = raw if isinstance(raw, (list, tuple)) else [raw]
        if not any(near(d) for d in dates):
            return None
        eps = _to_float(cal.get("Earnings Average"))
        revenue = _to_float(cal.get("Revenue Average"))
        if eps is not None or revenue is not None:
            return Consensus(eps, revenue)
    return None


def price_reaction(ticker: str, event_date: date) -> float | None:
    """% move across the print: last close before the date vs first close after.

    Report timing (pre/post market) is unknown, so the window deliberately
    spans the date itself — a two-session move that always contains the gap.
    """
    import yfinance as yf

    try:
        hist = yf.Ticker(resolve(ticker)).history(
            start=event_date - timedelta(days=7),
            end=event_date + timedelta(days=7),
            interval="1d",
            auto_adjust=True,
        )
    except Exception:
        return None
    if hist is None or hist.empty:
        return None
    closes = {ts.date(): float(v) for ts, v in hist["Close"].dropna().items()}
    before = [d for d in closes if d < event_date]
    after = [d for d in closes if d > event_date]
    if not before or not after or not closes[max(before)]:
        return None
    return (closes[min(after)] / closes[max(before)] - 1) * 100


def reactions(ticker: str, days: list[date]) -> dict[date, tuple[float, float | None]]:
    """The move across each print, in ONE history pull for all of them.

    Per date: (move over the print, move kept three sessions on) in %, with
    the same window as `price_reaction` — last close before the date against
    the first close after. The second figure is None when three sessions have
    not closed yet. A date the history does not cover is left out.
    """
    import yfinance as yf

    if not days:
        return {}
    try:
        hist = yf.Ticker(resolve(ticker)).history(
            start=min(days) - timedelta(days=7),
            end=max(days) + timedelta(days=14),
            interval="1d",
            auto_adjust=True,
        )
    except Exception:
        return {}
    if hist is None or hist.empty:
        return {}
    series = sorted(
        (ts.date(), float(v)) for ts, v in hist["Close"].dropna().items()
    )
    out: dict[date, tuple[float, float | None]] = {}
    for day in days:
        before = [i for i, (d, _) in enumerate(series) if d < day]
        after = [i for i, (d, _) in enumerate(series) if d > day]
        if not before or not after or not series[before[-1]][1]:
            continue
        base = series[before[-1]][1]
        first = after[0]
        kept = first + 2
        out[day] = (
            (series[first][1] / base - 1) * 100,
            (series[kept][1] / base - 1) * 100 if kept < len(series) else None,
        )
    return out


def upcoming(
    holdings: list[Holding] | None = None,
    within_days: int | None = 30,
    ref: date | None = None,
    max_workers: int = 8,
) -> list[EarningsEvent]:
    """Fetch earnings dates for the watchlist and return the upcoming window."""
    holdings = holdings if holdings is not None else load_watchlist()
    ref = ref or date.today()
    tickers = [h.ticker for h in holdings]
    fetched = _gather(tickers, ref, max_workers)
    dated = {t: dates for t, (dates, _) in zip(tickers, fetched, strict=True)}
    return build_events(dated, ref, within_days)


def calendar_events(
    holdings: list[Holding] | None = None,
    ref: date | None = None,
    max_workers: int = 8,
    fetch: Fetch | None = None,
) -> tuple[list[EarningsEvent], list[EarningsResult]]:
    """(upcoming events, past reported results) for the watchlist, one fetch.

    Same network cost as upcoming(): both sources carry the result columns,
    so past prints ride along for free. Results are strictly before `ref` (a
    same-day print still counts as upcoming) sorted newest-first. From the
    window they reach `finnhub.WINDOW_BACK_DAYS` back; from Yahoo, twelve
    prints. `fetch` as in `_gather`.
    """
    holdings = holdings if holdings is not None else load_watchlist()
    ref = ref or date.today()
    tickers = [h.ticker for h in holdings]
    fetched = _gather(tickers, ref, max_workers, fetch)
    dated = {t: dates for t, (dates, _) in zip(tickers, fetched, strict=True)}
    results = [r for _, rs in fetched for r in rs if r.date < ref]
    events = build_events(dated, ref, within_days=None)
    return events, sorted(results, key=lambda r: r.date, reverse=True)


# ------------------------------------------------------------ quarter figures
# The result dialog wants more than EPS: what revenue printed, how the margins
# moved, what GAAP net income was. yfinance carries that on the quarterly
# income statement — a different payload than get_earnings_dates, keyed by
# fiscal *quarter end* instead of report date, hence match_quarter() below.
# Row labels vary by filer, so each field lists its aliases in priority order.
QUARTER_ROWS: dict[str, tuple[str, ...]] = {
    "revenue": ("Total Revenue", "Operating Revenue"),
    "gross_profit": ("Gross Profit",),
    "operating_income": ("Operating Income", "Total Operating Income As Reported"),
    "net_income": ("Net Income", "Net Income Common Stockholders"),
    "pretax_income": ("Pretax Income",),
    "tax_provision": ("Tax Provision",),
    "rnd": ("Research And Development",),
    "opex": ("Operating Expense",),
    "diluted_eps": ("Diluted EPS",),
    "diluted_shares": ("Diluted Average Shares",),
}

# A print lands weeks after the quarter it reports on — the 10-Q deadline is
# 40-45 days out, and slow foreign filers stretch to ~10 weeks. The upper bound
# stays under a full quarter (~91 days) on purpose: any wider and the PREVIOUS
# quarter could match a print whose own quarter yfinance hasn't published yet,
# putting stale figures under the right headline.
MIN_REPORT_LAG = 5
MAX_REPORT_LAG = 80

# Same fiscal quarter, one year back: 365 days ± a fiscal-calendar week or two.
YOY_TOLERANCE = 45


@dataclass(frozen=True)
class Quarter:
    """One fiscal quarter's income-statement slice (GAAP, as filed).

    Every field is optional: yfinance drops rows a filer doesn't report, and
    the margins degrade to None rather than guessing a denominator.
    """

    end: date
    revenue: float | None = None
    gross_profit: float | None = None
    operating_income: float | None = None
    net_income: float | None = None
    pretax_income: float | None = None
    tax_provision: float | None = None
    rnd: float | None = None
    opex: float | None = None
    diluted_eps: float | None = None
    diluted_shares: float | None = None

    def _over_revenue(self, value: float | None) -> float | None:
        if value is None or not self.revenue:
            return None
        return value / self.revenue

    @property
    def gross_margin(self) -> float | None:
        return self._over_revenue(self.gross_profit)

    @property
    def operating_margin(self) -> float | None:
        return self._over_revenue(self.operating_income)

    @property
    def net_margin(self) -> float | None:
        return self._over_revenue(self.net_income)

    @property
    def rnd_intensity(self) -> float | None:
        return self._over_revenue(self.rnd)

    @property
    def tax_rate(self) -> float | None:
        """Effective tax rate: provision / pretax income."""
        if self.tax_provision is None or not self.pretax_income:
            return None
        return self.tax_provision / self.pretax_income


def _cell(frame: pd.DataFrame, label: str, col) -> float | None:
    """Scalar at (label, col), tolerating duplicate index labels."""
    if label not in frame.index:
        return None
    value = frame.loc[label, col]
    if isinstance(value, pd.Series):
        value = value.dropna()
        if value.empty:
            return None
        value = value.iloc[0]
    return _to_float(value)


def quarters(income_q: pd.DataFrame) -> list[Quarter]:
    """Quarterly income statement to Quarters, newest-first. Pure."""
    if income_q is None or income_q.empty:
        return []
    out: list[Quarter] = []
    for col in income_q.columns:
        end = _to_date(col)
        if end is None:
            continue
        fields = {
            field: next(
                (
                    v
                    for label in labels
                    if (v := _cell(income_q, label, col)) is not None
                ),
                None,
            )
            for field, labels in QUARTER_ROWS.items()
        }
        # An all-empty column (yfinance pads the frame out) carries nothing.
        if fields["revenue"] is None and fields["net_income"] is None:
            continue
        out.append(Quarter(end=end, **fields))
    return sorted(out, key=lambda q: q.end, reverse=True)


def match_quarter(quarters_: list[Quarter], report: date) -> Quarter | None:
    """The quarter a print on `report` reported on; None when not published yet.

    Picks the shortest plausible lag so a newly filed quarter wins over the one
    before it. Pure.
    """
    dated = [
        (lag, q)
        for q in quarters_
        if MIN_REPORT_LAG <= (lag := (report - q.end).days) <= MAX_REPORT_LAG
    ]
    return min(dated, key=lambda pair: pair[0])[1] if dated else None


def year_ago(quarters_: list[Quarter], q: Quarter) -> Quarter | None:
    """The same fiscal quarter one year before `q`; None when out of history."""
    target = q.end - timedelta(days=365)
    near = [
        (abs((x.end - target).days), x)
        for x in quarters_
        if x.end != q.end and abs((x.end - target).days) <= YOY_TOLERANCE
    ]
    return min(near, key=lambda pair: pair[0])[1] if near else None


def prior_quarter(quarters_: list[Quarter], q: Quarter) -> Quarter | None:
    """The quarter immediately before `q`; None when out of history."""
    earlier = [x for x in quarters_ if x.end < q.end]
    return max(earlier, key=lambda x: x.end) if earlier else None


def pct_change(current: float | None, previous: float | None) -> float | None:
    """Fractional change current/previous - 1; None when it can't be computed.

    Guards a negative or zero base, where the percentage is meaningless (a swing
    from -1bn to +2bn is not "-300% growth").
    """
    if current is None or previous is None or previous <= 0:
        return None
    return current / previous - 1


def fetch_quarters(ticker: str) -> list[Quarter]:
    """Quarterly income statement for one ticker, newest-first (network).

    Empty on any failure except a rate limit, which re-raises so the web layer
    can say why the section is empty (same contract as fetch_earnings).
    """
    import yfinance as yf
    from yfinance.exceptions import YFRateLimitError

    try:
        frame = yf.Ticker(resolve(ticker)).quarterly_income_stmt
    except YFRateLimitError:
        raise
    except Exception:
        return []
    return quarters(frame)


def fetch_statement_currency(ticker: str) -> str | None:
    """Currency the income statement is filed in ('financialCurrency').

    The statement frames carry no currency of their own, and an ADR files in
    its local currency while its estimates are quoted per USD ADS — so the
    figures can only be labeled from the snapshot.
    """
    from yfinance.exceptions import YFRateLimitError

    from stocks.data.fetch import info as quote_info

    try:
        return quote_info(ticker).get("financialCurrency")
    except YFRateLimitError:
        raise
    except Exception:
        return None
