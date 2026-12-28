"""Dividend income + foreign withholding, valued at the pay-date rate.

Ledger convention for a dividend row: action='dividend', price = GROSS dividend
total in native ccy, fee = tax withheld at source in native ccy. Net = price-fee.
A return of capital row (action "capital") is spelled the same way and is no
income — it lowers the shares' cost instead (positions.build) — so it is left
out of every figure here unless `by_year(capital=True)` asks for it.

For a Spanish resident, dividends join the savings base (taxed with capital
gains). Foreign withholding is relieved via the double-taxation credit, capped
at the treaty rate (~15% for most Spain treaties); withholding above the cap is
reclaimable from the source country, not creditable in Spain.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date as _date
from datetime import timedelta as _timedelta
from math import prod

from stocks.data.crypto import is_crypto
from stocks.data.dividends import DividendHistory
from stocks.data.fx import ToBase, converter, prefetch
from stocks.portfolio import mergers
from stocks.portfolio.ledger import MERGER_IN, MERGER_OUT, RETURN_OF_CAPITAL, Transaction
from stocks.portfolio.tax.base import Payment

# Spain double-taxation treaty cap on dividend withholding (creditable ceiling).
TREATY_WHT_CAP = 0.15


@dataclass
class DividendYear:
    year: int
    gross: float = 0.0
    withheld: float = 0.0
    # Foreign tax creditable in Spain, capped at the treaty rate payment by
    # payment: one name's untaxed dividend leaves no room for another's excess.
    creditable: float = 0.0
    records: list[Transaction] = field(default_factory=list)
    # Gross per ticker, same `base` as `gross` — what the reconciliation
    # against the estimate needs: a book where one name's dividends import
    # cleanly and another's never appear has no year-level answer.
    by_ticker: dict[str, float] = field(default_factory=dict)

    @property
    def net(self) -> float:
        return self.gross - self.withheld

    @property
    def reclaimable(self) -> float:
        """Withholding above the treaty cap — reclaim from the source country."""
        return max(0.0, self.withheld - self.creditable)


def by_year(
    transactions: list[Transaction],
    to_base: ToBase | None = None,
    base: str = "EUR",
    *,
    capital: bool = False,
) -> dict[int, DividendYear]:
    """Aggregate dividends into per-calendar-year summaries in `base`.

    `capital=True` counts returns of capital as paid too. That is the footing
    of the reconciliation against Yahoo, whose history lists them as one more
    dividend — without them a payment that did land reads as one that never
    imported — and never a tax one: they are not income.
    """
    kinds = ("dividend", RETURN_OF_CAPITAL) if capital else ("dividend",)
    dividends = [t for t in transactions if t.action in kinds]
    if to_base is None:
        prefetch(((t.date, t.currency) for t in dividends), quote=base)
        to_base = converter(base)
    years: dict[int, DividendYear] = {}
    for tx in dividends:
        yr = int(tx.date[:4])
        dy = years.setdefault(yr, DividendYear(year=yr))
        gross = to_base(tx.price, tx.currency, tx.date)
        withheld = to_base(tx.fee, tx.currency, tx.date)
        dy.gross += gross
        dy.withheld += withheld
        dy.creditable += min(withheld, TREATY_WHT_CAP * gross)
        dy.records.append(tx)
        dy.by_ticker[tx.ticker] = dy.by_ticker.get(tx.ticker, 0.0) + gross
    return years


def payments(
    transactions: list[Transaction], base: str = "EUR", to_base: ToBase | None = None
) -> list[Payment]:
    """Every booked dividend, gross, in `base` at its pay date — the tax feed,
    with the foreign tax the treaty lets through and the custody charges.

    One row per payment rather than a year's sum, so a jurisdiction can bucket
    them under its own calendar (a UK year opens on 6 April) and by month.
    Returns of capital are no income and stay out.
    """
    paid = [t for t in transactions if t.action == "dividend" or _custody(t)]
    if to_base is None:
        prefetch(((t.date, t.currency) for t in paid), quote=base)
        to_base = converter(base)
    return [_payment(t, to_base) for t in paid]


def _payment(t: Transaction, to_base: ToBase) -> Payment:
    amount = to_base(t.price, t.currency, t.date)
    if t.action == "fee":
        # The convention is the amount in `fee`; importers use `price` as well.
        charged = to_base(t.fee or t.price, t.currency, t.date)
        return Payment(t.date, 0.0, cost=charged)
    withheld = 0.0 if _spanish(t) else to_base(t.fee, t.currency, t.date)
    return Payment(
        t.date, amount, foreign_tax=min(withheld, TREATY_WHT_CAP * amount)
    )


# What a charge has to call itself to come off the dividends: the deposit and
# administration of securities (art. 26.1.a LIRPF). A connectivity, market data
# or portfolio management fee is none of that, and an unnamed one is not
# assumed to be. An ADR's fee is its depositary bank's.
_CUSTODY = re.compile(r"custod|depositar|\bADR\b|administraci[oó]n de valores", re.I)


def _custody(t: Transaction) -> bool:
    return (
        t.action == "fee" and not is_crypto(t.ticker) and bool(_CUSTODY.search(t.note))
    )


def _spanish(t: Transaction) -> bool:
    """A Spanish payer: what it withholds prepays the IRPF in full."""
    words = (t.ticker.upper(), *t.note.upper().split())
    return t.ticker.upper().endswith(".MC") or any(
        _ES_ISIN.fullmatch(word) for word in words
    )


_ES_ISIN = re.compile(r"ES[A-Z0-9]{9}[0-9]")


# How many of a name's latest booked withholdings its rate is read from: a
# year of a quarterly payer, so a treaty form filed last month shows within it.
WITHHOLDING_ROWS = 4


def withholding_rates(
    transactions: list[Transaction],
) -> tuple[dict[str, float], dict[str, float]]:
    """(per ticker, per currency) share of the gross withheld at source.

    Read off the dividend rows a statement booked WITH a withholding. A row
    whose fee is 0 is skipped, not read as "nothing withheld": Revolut's
    statement prints no withholding at all (`stocks.portfolio.revolut`), so a
    zero there means "not reported", and a 0% would promise cash that never
    arrives. Per ticker it is the latest `WITHHOLDING_ROWS` such payments; per
    currency, every one — the fallback for a name this book never booked, on
    the rough grounds that a currency mostly means a country.
    """
    booked = sorted(
        (t for t in transactions if t.action == "dividend" and t.price > 0 and t.fee > 0),
        key=lambda t: t.date,
    )
    rows: dict[str, list[Transaction]] = {}
    totals: dict[str, list[float]] = {}
    for tx in booked:
        rows.setdefault(tx.ticker, []).append(tx)
        gross_fee = totals.setdefault(tx.currency.upper(), [0.0, 0.0])
        gross_fee[0] += tx.price
        gross_fee[1] += tx.fee
    by_ticker = {}
    for ticker, paid in rows.items():
        latest = paid[-WITHHOLDING_ROWS:]
        withheld = sum(t.fee for t in latest)
        by_ticker[ticker] = min(1.0, withheld / sum(t.price for t in latest))
    by_currency = {ccy: min(1.0, fee / gross) for ccy, (gross, fee) in totals.items()}
    return by_ticker, by_currency


# ----------------------------------------------------------------- estimation
# A dividend is owed to whoever holds the share the day before it goes ex —
# the broker's statement has no say in it. So the ledger's own share timeline
# plus Yahoo's per-share history is enough to answer both halves of "what does
# this book pay": what it HAS been paid (even where the import never carried a
# dividend row) and, on today's holdings, what the next twelve months look
# like if nothing is sold.
#
# Two footings have to agree for `per_share * shares` to be cash: Yahoo's
# series is split-adjusted (AAPL's 2016 payments read 0.13, not 0.52), so the
# share timeline here is adjusted the same way — a trade's quantity scaled by
# every split that came after it, the split row itself not a step. This is
# analysis.portfolio.shares_frame's rule, without pandas or a daily index.
#
# These are estimates and the UI must say so. They are GROSS, before any
# withholding (unknowable per ticker without the broker's statement), they use
# the ex-date rather than the pay date (entitlement is set on the ex-date; the
# cash lands weeks later, at a slightly different FX rate), and they assume a
# dividend announced for holders was actually received. None of it belongs in
# a tax figure — `by_year` above, fed by the ledger, is what files.


@dataclass(frozen=True)
class EstimatedPayment:
    """One dividend the ledger's shares were entitled to, priced from history."""

    ticker: str
    ex_date: str
    per_share: float  # split-adjusted, in `currency`
    shares: float  # held the day before the ex-date, in today's shares
    currency: str

    @property
    def gross(self) -> float:
        """Gross payment in `currency`, before any withholding."""
        return self.per_share * self.shares


@dataclass
class EstimatedYear:
    """Per-calendar-year estimated gross, in the reporting currency."""

    year: int
    gross: float = 0.0
    by_ticker: dict[str, float] = field(default_factory=dict)
    payments: list[EstimatedPayment] = field(default_factory=list)


@dataclass(frozen=True)
class ForwardIncome:
    """What one holding pays over the next year at its trailing-12m rate."""

    ticker: str
    shares: float
    per_share: float  # summed over the trailing 12 months
    payments: int  # how many went ex in those 12 months (4 = quarterly)
    currency: str
    last_ex: str | None = None
    # The window's own payments, (ex-date, per share), oldest first: the
    # schedule the calendar repeats.
    schedule: tuple[tuple[str, float], ...] = ()

    @property
    def gross(self) -> float:
        return self.per_share * self.shares


def share_timeline(transactions: list[Transaction]) -> dict[str, list[tuple[str, float]]]:
    """Per ticker, [(date, shares held after that date's trades), …] in order.

    Quantities are in *today's* shares: every trade is scaled by the splits
    recorded after it, so the series lines up with split-adjusted per-share
    history. Dates are the ledger's own; there is no daily fill. A merger's
    target is held from the merger day, its source until then.
    """
    txs = sorted(
        mergers.resolve(list(transactions)),
        key=lambda t: (t.date, mergers.order(t), t.id or 0),
    )
    splits: dict[str, list[tuple[str, float]]] = {}
    for t in txs:
        if t.action == "split" and t.quantity > 0:
            splits.setdefault(t.ticker, []).append((t.date, t.quantity))

    def adjusted(t: Transaction) -> float:
        return t.quantity * prod(
            ratio for day, ratio in splits.get(t.ticker, ()) if day > t.date
        )

    held: dict[str, float] = {}
    timeline: dict[str, list[tuple[str, float]]] = {}
    for t in txs:
        if t.action in ("buy", MERGER_IN):
            held[t.ticker] = held.get(t.ticker, 0.0) + adjusted(t)
        elif t.action == "sell":
            held[t.ticker] = max(0.0, held.get(t.ticker, 0.0) - adjusted(t))
        elif t.action == MERGER_OUT:
            held[t.ticker] = 0.0
        else:
            continue
        series = timeline.setdefault(t.ticker, [])
        if series and series[-1][0] == t.date:
            series[-1] = (t.date, held[t.ticker])
        else:
            series.append((t.date, held[t.ticker]))
    return timeline


def shares_before(
    timeline: dict[str, list[tuple[str, float]]], ticker: str, day: str
) -> float:
    """Shares held at the close of the day before `day` — the entitled amount.

    Strictly before: a share bought *on* the ex-date carries no right to that
    payment, and one sold on it was already gone at the previous close.
    """
    total = 0.0
    for when, qty in timeline.get(ticker, ()):
        if when >= day:
            break
        total = qty
    return total


def estimate_payments(
    transactions: list[Transaction],
    histories: dict[str, DividendHistory],
    until: str | None = None,
    since: str | None = None,
) -> list[EstimatedPayment]:
    """Every past payment the book's shares were entitled to, oldest first.

    `histories` maps ticker -> stocks.data.dividends.DividendHistory (anything
    with `.payments` and `.currency` does). Payments after `until` (default
    today) are the forecast's business, not this one's; `since` trims the
    front. Pure — no network, no clock beyond the `until` default.
    """
    from datetime import date as _date

    until = until or _date.today().isoformat()
    timeline = share_timeline(transactions)
    ledger_ccy: dict[str, str] = {}
    for t in sorted(transactions, key=lambda t: (t.date, t.id or 0)):
        if t.action in ("buy", "sell"):
            ledger_ccy[t.ticker] = t.currency
    out: list[EstimatedPayment] = []
    for ticker, history in histories.items():
        currency = history.currency or ledger_ccy.get(ticker)
        if not currency:
            continue
        for ex_date, per_share in history.payments:
            if ex_date > until or (since and ex_date < since):
                continue
            shares = shares_before(timeline, ticker, ex_date)
            if shares <= 0 or per_share <= 0:
                continue
            out.append(EstimatedPayment(ticker, ex_date, per_share, shares, currency))
    return sorted(out, key=lambda p: (p.ex_date, p.ticker))


# ------------------------------------------------- withholding a statement hid
# Revolut's stock statement prints a dividend as the cash that arrived, net of
# the tax the issuer's country kept, and says nothing of that tax
# (`stocks.portfolio.revolut`). Booked as is, the gross is short and nothing
# is creditable: a Spanish return built on it pays the foreign tax twice. What
# the shares were owed is known, though — per share from Yahoo times the
# shares held the day before the ex-date — and the gap is the withholding.
#
# The rate is read, not assumed: 15% for a US name under the W-8BEN, around
# 27% for a Danish one, 21% for a Taiwanese, nothing for a Chinese ADR. A read
# within a few points of the 15% treaty rate is that rate (a few cents of
# rounding on a small payment is not a 17% tax); anything else is kept as
# measured, ADR fees and all. A read outside the band is a payment the
# estimate cannot vouch for — shares the book has wrong, a special dividend,
# no tax at all — and is left alone.

# Days between an ex-date and the pay date it can explain.
EX_TO_PAY_DAYS = 100
_SNAP = 0.03  # how far from TREATY_WHT_CAP a read still is that rate
WITHHELD_BAND = (0.05, 0.40)


@dataclass(frozen=True)
class Withheld:
    """A dividend row booked net, with the gross it came from."""

    tx: Transaction
    gross: float  # in the row's currency, cents
    withheld: float  # gross - what arrived
    rate: float


def withheld_at_source(
    transactions: list[Transaction],
    histories: dict[str, DividendHistory],
    paid: list[Transaction],
) -> list[Withheld]:
    """The gross behind each net dividend in `paid` that history can explain.

    `transactions` is the book the shares are counted from, under the same
    labels `histories` is keyed by. Each row is matched to the latest ex-date
    of its name, in its currency, within `EX_TO_PAY_DAYS` before it was paid.
    Pure — no network.
    """
    owed: dict[str, list[EstimatedPayment]] = {}
    for p in estimate_payments(transactions, histories):
        owed.setdefault(p.ticker, []).append(p)
    out: list[Withheld] = []
    for tx in paid:
        if tx.action != "dividend" or tx.price <= 0 or tx.fee > 0:
            continue
        floor = _date.fromisoformat(tx.date) - _timedelta(days=EX_TO_PAY_DAYS)
        match = [
            p
            for p in owed.get(tx.ticker, ())
            if floor.isoformat() <= p.ex_date <= tx.date and p.currency == tx.currency
        ]
        if not match:
            continue
        rate = 1 - tx.price / match[-1].gross
        if abs(rate - TREATY_WHT_CAP) <= _SNAP:
            rate = TREATY_WHT_CAP
        rate = round(rate, 3)
        if not WITHHELD_BAND[0] <= rate <= WITHHELD_BAND[1]:
            continue
        gross = round(tx.price / (1 - rate), 2)
        out.append(Withheld(tx, gross, round(gross - tx.price, 2), rate))
    return out


def estimate_by_year(
    payments: list[EstimatedPayment],
    to_base: ToBase | None = None,
    base: str = "EUR",
) -> dict[int, EstimatedYear]:
    """Aggregate estimated payments per calendar year, valued at the ex-date."""
    if to_base is None:
        prefetch(((p.ex_date, p.currency) for p in payments), quote=base)
        to_base = converter(base)
    years: dict[int, EstimatedYear] = {}
    for p in payments:
        yr = int(p.ex_date[:4])
        ey = years.setdefault(yr, EstimatedYear(year=yr))
        gross = to_base(p.gross, p.currency, p.ex_date)
        ey.gross += gross
        ey.by_ticker[p.ticker] = ey.by_ticker.get(p.ticker, 0.0) + gross
        ey.payments.append(p)
    return years


def unrecorded_by_year(
    imported: dict[int, DividendYear],
    estimated: dict[int, EstimatedYear],
) -> dict[int, float]:
    """Per year, the estimated income the ledger never recorded, in `base`.

    Compared per (year, ticker), not per year: a book whose Revolut dividends
    import cleanly while its ClickTrade ones don't has no honest year-level
    answer. A ticker the ledger booked *more* on than the estimate (a special
    dividend Yahoo lists late, a pay-date FX swing) contributes 0, never a
    negative that would mask another ticker's real gap.
    """
    gaps: dict[int, float] = {}
    for yr, ey in estimated.items():
        booked = imported.get(yr)
        seen = booked.by_ticker if booked else {}
        gap = sum(
            max(0.0, amount - seen.get(ticker, 0.0))
            for ticker, amount in ey.by_ticker.items()
        )
        if gap > 0:
            gaps[yr] = gap
    return gaps


def unbooked(
    payments: list[EstimatedPayment],
    transactions: list[Transaction],
    lag_days: int = 100,
    early_days: int = 3,
) -> list[EstimatedPayment]:
    """The estimated payments no ledger dividend row accounts for, oldest first.

    A return of capital answers for one too: Yahoo's history lists it as one
    more dividend, the same footing as `by_year(capital=True)`.

    What `unrecorded_by_year` sums, one payment at a time — the rows a list of
    recent activity can show for a statement that stops before the book does.
    A broker books a dividend on its pay date, which trails the ex-date by
    anything from a day to a quarter (a Japanese register pays in June for
    March), so a receipt answers for an entitlement of the same ticker that
    went ex up to `lag_days` before it, or `early_days` after for a statement
    that dates the row a day off. Each receipt answers for one payment, the
    last to go ex by its pay date (the same reading as `withheld_at_source`):
    a window that long also reaches the quarter before, and a receipt spent on
    that one would hide a real gap and leave a paid quarter reading as owed.

    Both sides have to be on one ticker footing — `transfers.relabel`'d, as the
    histories the estimates were priced from are.
    """
    pending: dict[str, list[EstimatedPayment]] = {}
    for p in sorted(payments, key=lambda p: p.ex_date):
        pending.setdefault(p.ticker, []).append(p)
    for t in sorted(transactions, key=lambda t: (t.date, t.id or 0)):
        if t.action not in ("dividend", RETURN_OF_CAPITAL) or not pending.get(t.ticker):
            continue
        paid = _date.fromisoformat(t.date[:10])
        earliest = (paid - _timedelta(days=lag_days)).isoformat()
        latest = (paid + _timedelta(days=early_days)).isoformat()
        queue = pending[t.ticker]
        due = [i for i, p in enumerate(queue) if earliest <= p.ex_date <= latest]
        if not due:
            continue
        gone_ex = [i for i in due if queue[i].ex_date <= paid.isoformat()]
        del queue[gone_ex[-1] if gone_ex else due[0]]
    return sorted(
        (p for queue in pending.values() for p in queue),
        key=lambda p: (p.ex_date, p.ticker),
    )


def forward_income(
    transactions: list[Transaction],
    histories: dict[str, DividendHistory],
    ref: str | None = None,
    days: int = 365,
) -> list[ForwardIncome]:
    """Next twelve months on today's holdings, at each name's trailing rate.

    The rate is what the ticker actually paid per share over the `days` before
    `ref` — a payer that raised its dividend mid-year is therefore understated
    and one that cut it overstated, which is the honest version of a forecast
    built from announcements nobody has made yet. Holdings are as of `ref`, so
    the answer means "if nothing is bought or sold". Biggest payer first.
    """
    from datetime import date as _date
    from datetime import timedelta as _timedelta

    ref = ref or _date.today().isoformat()
    window_start = (_date.fromisoformat(ref) - _timedelta(days=days)).isoformat()
    timeline = share_timeline(transactions)
    ledger_ccy: dict[str, str] = {}
    for t in sorted(transactions, key=lambda t: (t.date, t.id or 0)):
        if t.action in ("buy", "sell"):
            ledger_ccy[t.ticker] = t.currency
    out: list[ForwardIncome] = []
    for ticker, history in histories.items():
        # Shares held *through* ref, so today's book: shares_before takes the
        # day after, since a buy dated today still counts as held.
        shares = shares_before(timeline, ticker, _bump(ref))
        if shares <= 0:
            continue
        window = [
            (day, amount) for day, amount in history.payments if window_start < day <= ref
        ]
        if not window:
            continue
        currency = history.currency or ledger_ccy.get(ticker)
        if not currency:
            continue
        out.append(
            ForwardIncome(
                ticker=ticker,
                shares=shares,
                per_share=sum(a for _, a in window),
                payments=len(window),
                currency=currency,
                last_ex=max(day for day, _ in window),
                schedule=tuple(window),
            )
        )
    return sorted(out, key=lambda f: -f.gross)


def _bump(day: str) -> str:
    """The day after `day` — makes `shares_before` inclusive of `day` itself."""
    return (_date.fromisoformat(day) + _timedelta(days=1)).isoformat()


def forward_totals(
    forward: list[ForwardIncome],
    to_base: ToBase | None = None,
    base: str = "EUR",
    ref: str | None = None,
) -> dict[str, float]:
    """Each holding's next-year income in `base`, converted at today's rate.

    Spot, not a trade-date rate: this is money that hasn't been paid yet, so
    the only rate anyone can honestly put on it is the current one.
    """
    ref = ref or _date.today().isoformat()
    if to_base is None:
        prefetch(((ref, f.currency) for f in forward), quote=base)
        to_base = converter(base)
    return {f.ticker: to_base(f.gross, f.currency, ref) for f in forward}


# ------------------------------------------------------------- the calendar
# The next twelve months month by month: each payment of the trailing window
# moved a year forward, so the months sum to `forward_totals` by construction.
# The month is the ex-date's — the pay date is not known and is weeks later.

# A declared ex-date stands for the scheduled payment nearest to it, if one
# falls within this many days; otherwise it is left out rather than added.
DECLARED_REACH_DAYS = 75


@dataclass(frozen=True)
class CalendarPayer:
    ticker: str
    amount: float  # gross, in the reporting currency
    declared: bool = False  # the company has announced the date


@dataclass(frozen=True)
class CalendarMonth:
    month: str  # YYYY-MM
    payers: tuple[CalendarPayer, ...] = ()

    @property
    def total(self) -> float:
        return sum(p.amount for p in self.payers)

    @property
    def estimated(self) -> bool:
        """Some payment in it rests on last year's schedule, not a date."""
        return any(not p.declared for p in self.payers)


def _a_year_on(day: _date) -> _date:
    try:
        return day.replace(year=day.year + 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year + 1, day=28)


def _months(rows: list[tuple[str, _date, float, bool]]) -> list[CalendarMonth]:
    """Group (ticker, day, amount, declared) rows by month, the empty months
    between the first and last kept, the empty ends trimmed."""
    by_month: dict[str, dict[str, CalendarPayer]] = {}
    for ticker, day, amount, declared in rows:
        slot = by_month.setdefault(f"{day:%Y-%m}", {})
        old = slot.get(ticker)
        slot[ticker] = CalendarPayer(
            ticker,
            amount + (old.amount if old else 0.0),
            declared and (old.declared if old else True),
        )
    if not by_month:
        return []
    first, last = min(by_month), max(by_month)
    out: list[CalendarMonth] = []
    year, month = int(first[:4]), int(first[5:])
    while f"{year:04d}-{month:02d}" <= last:
        key = f"{year:04d}-{month:02d}"
        payers = sorted(by_month.get(key, {}).values(), key=lambda p: -p.amount)
        out.append(CalendarMonth(key, tuple(payers)))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def forward_calendar(
    forward: list[ForwardIncome],
    totals: dict[str, float],
    declared: dict[str, str] | None = None,
    ref: str | None = None,
) -> list[CalendarMonth]:
    """Next twelve months by month and payer, from each name's trailing year.

    A payment's amount is its per-share times today's shares at the rate
    `totals` used, so the months add up to the forward total. `declared` maps
    a ticker to the next ex-date its company announced: it replaces the
    nearest scheduled payment's date (never adds one) and marks it declared.
    A name `totals` could not convert has no rate to speak of and is left out.
    """
    ref_day = _date.fromisoformat(ref or _date.today().isoformat())
    end = ref_day + _timedelta(days=366)
    rows: list[tuple[str, _date, float, bool]] = []
    for f in forward:
        total = totals.get(f.ticker)
        if total is None or not f.gross:
            continue
        rate = total / f.gross
        slots: list[tuple[_date, float, bool]] = [
            (_a_year_on(_date.fromisoformat(day)), per_share * f.shares * rate, False)
            for day, per_share in f.schedule
        ]
        announced = (declared or {}).get(f.ticker)
        if announced and slots:
            day = _date.fromisoformat(announced)
            i = min(range(len(slots)), key=lambda k: abs((slots[k][0] - day).days))
            if (
                ref_day < day < end
                and abs((slots[i][0] - day).days) <= DECLARED_REACH_DAYS
            ):
                slots[i] = (day, slots[i][1], True)
        rows.extend((f.ticker, *s) for s in slots)
    return _months(rows)


def ledger_calendar(
    transactions: list[Transaction],
    to_base: ToBase | None = None,
    base: str = "EUR",
    ref: str | None = None,
) -> list[CalendarMonth]:
    """The same calendar from receipts alone: each dividend the ledger booked
    over the last year, on a share still held, a year on at the month it was
    paid. What the page falls back to when no per-share history can be had —
    real cash and real pay months, but only for what the ledger recorded."""
    ref_day = _date.fromisoformat(ref or _date.today().isoformat())
    start = ref_day - _timedelta(days=365)
    timeline = share_timeline(transactions)
    paid = [
        t
        for t in transactions
        if t.action == "dividend"
        and start < _date.fromisoformat(t.date) <= ref_day
        and shares_before(timeline, t.ticker, _bump(ref_day.isoformat())) > 0
    ]
    if to_base is None:
        prefetch(((t.date, t.currency) for t in paid), quote=base)
        to_base = converter(base)
    rows = [
        (
            t.ticker,
            _a_year_on(_date.fromisoformat(t.date)),
            to_base(t.price, t.currency, t.date),
            False,
        )
        for t in paid
    ]
    return _months(rows)
