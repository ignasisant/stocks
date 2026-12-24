"""Share matching: transactions -> open positions + realized sales.

Which shares a sale actually sold is a legal question, and the answer differs
by country, so `build(matching=...)` takes the rule:

* ``"fifo"`` — oldest lots first. Spain mandates it (art. 37 LIRPF), Germany
  too (§20(4) S.7 EStG), and it is the US broker default when the filer
  identifies no lots. This is the default here.
* ``"lifo"`` — newest lots first. Italy mandates it (art. 67 TUIR: the shares
  disposed of are the most recently acquired ones), which in a rising market
  books a *smaller* gain than FIFO on the same trades.
* ``"average"`` — one averaged holding per ticker, the cost recomputed on every
  purchase: Canada's adjusted cost base (ITA s.47) and France's prix moyen
  pondéré (CGI art. 150-0 D). No lot survives a purchase, so a sale's cost is
  never a specific lot's own.
* ``"s104"`` — the UK's three-step identification (TCGA 1992 s.105/106A):
  acquisitions on the *same day* first, then any made in the 30 days *after*
  the disposal, then the Section 104 pool at its average cost. Only the pool
  step averages, and that is exactly what makes a UK gain different from a
  FIFO one on the same trades.

Acquisition cost includes buy commissions; sale proceeds are net of sell
commissions. This module is pure: the currency converter is injected so it can be
unit-tested without network.

A return of capital (action ``"capital"``) is neither a disposal nor income:
it lowers the cost of the shares it was paid on, the same amount on every
share — Spain's devolución de prima de emisión on a listed share (art. 25.1.e
LIRPF), a US nondividend distribution (IRC §301(c)(2)), a Canadian ACB
reduction. A basis
stops at zero, and what is paid past it is taxed the day it lands (§301(c)(3),
Canada's negative-ACB gain, Australia's CGT event G1), so it is booked as a
realized parcel of no shares, matched "capital_return". Spain calls that
excess capital-mobiliario income rather than a gain; both sit in the same
savings base at the same rates. The UK deducts a small distribution from the
pool the same way (TCGA s.122) and treats a large one as a part disposal,
which this does not model.

Free shares — a scrip dividend taken in shares, a bonus issue, Spain's
acciones liberadas — are a buy at price 0 of a name already held (`free`).
They are no new parcel: the holding's cost is spread over more shares and
every share keeps the date of the one it came from (art. 37.1.a LIRPF; TCGA
s.126-128 puts them in the pool, not the same-day or 30-day steps). So the
lot engines scale the open lots the way a split does, and an averaged pool
needs nothing: a zero-cost credit is already that. It is not a split row,
because the market's closes are not adjusted for a scrip: every other reader
(value path, returns) is right to see a zero-cost buy. A buy at price 0 of a
name not held is just that, a parcel that cost nothing (a gift, an airdrop,
rights later sold).

A fund switch (Spain's traspaso, art. 94 LIRPF) is no disposal either, but
only under Spain's rules: `build(switches=True)` carries the lots a marked
sale gives up into the fund its money went into, cost and dates kept, and
books no gain. Every other replay reads the same rows as the sale and the
buy they are (see stocks.portfolio.traspasos).

Money fields hold the *reporting* currency picked by `build(base=...)`: the
account's own currency for the app's analytics, the tax jurisdiction's for a
tax replay (see stocks.portfolio.tax). `*_native` stays in the trade currency.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field, replace
from datetime import date as _date
from datetime import timedelta as _timedelta

from stocks.data.fx import ToBase, converter, prefetch
from stocks.portfolio import consistency, mergers, transfers, traspasos
from stocks.portfolio.ledger import MERGER_IN, MERGER_OUT, RETURN_OF_CAPITAL, Transaction

MERGERS = (MERGER_OUT, MERGER_IN)


@dataclass
class Lot:
    """An open (unsold) parcel: cost in the reporting ccy and the native one."""

    ticker: str
    date: str
    quantity: float
    cost: float  # total basis for `quantity` shares, incl. buy fee
    cost_native: float
    currency: str


# How a sale's shares were identified. "fifo" and "lifo" name a specific
# purchase; "average" (ACB/PMP) and "pool" (s.104) are averaged holdings, so
# their cost is nobody's actual purchase price and the UI says so.
MATCH_FIFO = "fifo"
MATCH_LIFO = "lifo"
MATCH_AVERAGE = "average"
MATCH_SAME_DAY = "same_day"
MATCH_THIRTY_DAY = "thirty_day"
MATCH_POOL = "pool"
# A return of capital paid past the shares' whole basis: no shares, no cost,
# the excess as proceeds.
MATCH_CAPITAL_RETURN = "capital_return"

MATCHING_MODES = ("fifo", "lifo", "average", "s104")
# The modes whose cost is an average rather than one purchase's own.
POOLED_MODES = ("average", "s104")


@dataclass
class RealizedSale:
    """One matched parcel of a sale, each side valued at its own date.

    `buy_date` is the acquisition the shares came from. For an averaged holding
    (a Section 104 pool, a Canadian ACB) there is no single acquisition, so it
    carries the earliest acquisition still in the holding and `matched` says
    "pool"/"average" so nothing reads that date as one lot's own.
    """

    ticker: str
    buy_date: str
    sell_date: str
    quantity: float
    cost: float
    proceeds: float
    currency: str
    matched: str = MATCH_FIFO

    @property
    def gain(self) -> float:
        return self.proceeds - self.cost


@dataclass
class Position:
    """Aggregated open holding for one ticker."""

    ticker: str
    quantity: float
    cost: float
    cost_native: float
    currency: str
    # What was paid in each currency, for a holding paid in more than one (the
    # same share at a dollar broker and a euro one); empty otherwise. Two
    # currencies do not add up, so `currency` is then the reporting one and
    # `cost_native` is `cost`.
    paid_in: dict[str, float] = field(default_factory=dict)
    # The listing's currency when it is known not to be `currency`: a US share
    # partly paid in euros is still priced in dollars.
    quoted: str = ""

    @property
    def price_currency(self) -> str:
        """What a price of it is in while its listing is unknown."""
        return self.quoted or self.currency

    @property
    def avg_cost(self) -> float:
        return self.cost / self.quantity if self.quantity else 0.0

    @property
    def avg_cost_native(self) -> float:
        return self.cost_native / self.quantity if self.quantity else 0.0


def replay_order(tx: Transaction) -> tuple:
    """Date order, ledger order within a day, and a return of capital first on
    its day: it was paid on the shares held going into it, so a buy or a sell
    on the pay date must not move what it lowers.

    A split comes next, before the day's trades: it lands at the open, so a
    trade on its day is already in post-split shares. Ledger order put it
    after them whenever it was written later — always, for one the sweep or
    the Ticker page adds — and a buy of 20 post-split shares on the split
    day came out as 400 (tests/test_split_scenarios.py).

    A merger lands at the open too, after the split (`mergers.order`).
    """
    return (tx.date, mergers.order(tx), tx.id or 0)


def build(
    transactions: list[Transaction],
    to_base: ToBase | None = None,
    base: str = "EUR",
    matching: str = "fifo",
    switches: bool = False,
) -> tuple[list[Position], list[RealizedSale]]:
    """Replay the ledger in date order into open positions and realized sales.

    With no injected converter, the whole ledger's FX span is prefetched first
    (one request per currency) so the replay never fetches rates date by date.
    `base` is the reporting currency the lots are valued in — EUR for the app's
    own analytics, the tax jurisdiction's currency for a tax replay (a US filer
    needs a USD basis at each trade date, not a converted EUR one). `matching`
    picks the share-identification rule (see the module docstring). It decides
    the realized parcels *and* what basis stays behind: after selling half of
    100 @ 1 plus 100 @ 3, FIFO leaves 100 shares carrying 300 and an averaged
    holding leaves them carrying 200. `switches` carries marked fund switches
    over instead of realizing them — Spain's rule, so only its tax replay
    (`Jurisdiction.defers_fund_switches`) asks, and only under FIFO/LIFO.
    """
    # Shares moving between brokers are not a disposal: matched legs net out
    # here and never reach an engine, so no rule below has to know they exist.
    transactions = transfers.normalize(transactions)
    if to_base is None:
        prefetch(((t.date, t.currency) for t in transactions), quote=base)
        to_base = converter(base)
    if matching == "s104":
        positions, realized = _build_s104(transactions, to_base)
        positions = _one_currency(positions, transactions, base)
        return _with_quote(positions, transactions), realized
    if matching == "average":
        positions, realized = _build_average(transactions, to_base, base)
        positions = _one_currency(positions, transactions, base)
        return _with_quote(positions, transactions), realized
    lots, realized = _matched(transactions, to_base,
                              newest_first=matching == "lifo", switches=switches)
    positions = [
        _aggregate(t, q, base) for t, q in lots.items() if _total_qty(q) > 1e-9
    ]
    positions.sort(key=lambda p: p.ticker)
    return _with_quote(positions, transactions), realized


def _with_quote(
    positions: list[Position], transactions: list[Transaction]
) -> list[Position]:
    """Each position told when its price is in dollars and its basis is not."""
    traded = transfers.traded_in(transactions)
    return [
        replace(p, quoted="USD")
        if traded.get(p.ticker) == "USD" and p.currency != "USD" and "." not in p.ticker
        else p
        for p in positions
    ]


def open_lots(
    transactions: list[Transaction],
    to_base: ToBase,
    matching: str = "fifo",
    switches: bool = False,
) -> list[Lot]:
    """The parcels still held, in the order the next sale would take them.

    Only for the share-identifying modes ("fifo", "lifo"): an averaged holding
    has no parcels, its one cost is `build`'s Position.
    """
    if matching not in (MATCH_FIFO, MATCH_LIFO):
        raise ValueError(f"{matching} holdings have no parcels")
    lots, _ = _matched(transfers.normalize(transactions), to_base,
                       newest_first=matching == MATCH_LIFO, switches=switches)
    held = [lot for queue in lots.values() for lot in queue if lot.quantity > 1e-9]
    held.sort(key=lambda lot: lot.date, reverse=matching == MATCH_LIFO)
    return held


def _matched(
    transactions: list[Transaction],
    to_base: ToBase,
    *,
    newest_first: bool,
    switches: bool = False,
) -> tuple[dict[str, deque[Lot]], list[RealizedSale]]:
    """The FIFO/LIFO replay: each ticker's open lots, and the sales matched."""
    lots: dict[str, deque[Lot]] = defaultdict(deque)
    realized: list[RealizedSale] = []
    merged = mergers.targets(transactions)
    sale_of, buy_of = _switches(transactions, to_base) if switches else ({}, {})
    parked: dict[str, list[Lot]] = {}
    waiting: dict[str, list[Transaction]] = defaultdict(list)

    for tx in sorted(transactions, key=replay_order):
        if tx.action == "sell" and (sw := sale_of.get(id(tx))):
            parked[sw.key] = _carve(lots[tx.ticker], tx, newest_first)
            for buy in waiting.pop(sw.key, []):
                _land(lots, buy, sw, parked[sw.key], to_base)
        elif tx.action == "buy" and (sw := buy_of.get(id(tx))):
            if sw.key in parked:
                _land(lots, tx, sw, parked[sw.key], to_base)
            else:  # bought the same day, ledger order before the sale
                waiting[sw.key].append(tx)
        elif tx.action == "buy" and free(tx, _total_qty(lots[tx.ticker])):
            _bonus(lots[tx.ticker], tx, to_base)
        elif tx.action == "buy":
            cost_native = tx.quantity * tx.price + tx.fee
            lots[tx.ticker].append(
                Lot(
                    ticker=tx.ticker,
                    date=tx.date,
                    quantity=tx.quantity,
                    cost=to_base(cost_native, tx.currency, tx.date),
                    cost_native=cost_native,
                    currency=tx.currency,
                )
            )
        elif tx.action == "sell":
            realized += _sell(lots[tx.ticker], tx, to_base, newest_first)
        elif tx.action == "split":
            _split(lots[tx.ticker], tx.quantity)
        elif tx.action == MERGER_OUT and (m := merged.get((tx.date, tx.ticker.upper()))):
            _merge(lots, m)
        elif tx.action == RETURN_OF_CAPITAL:
            held = lots[tx.ticker]
            own = held[0].currency if held else tx.currency
            over = _return_capital(held, tx, to_base, own)
            first = min((lot.date for lot in held), default=tx.date)
            realized += _capital_excess(tx, over, first)
        # dividend / fee: not position-affecting (handled in dividends/cash)
    return lots, realized


def _switches(
    transactions: list[Transaction], to_base: ToBase
) -> tuple[dict[int, traspasos.Switch], dict[int, traspasos.Switch]]:
    """The marked switches that hold, by their sale's and their buys' row."""
    good, bad = traspasos.pairs(transactions, to_base)
    for k, why in bad.items():
        consistency.report("traspaso_unpaired", source="replay", key=k, why=why)
    sale_of = {id(sw.sale): sw for sw in good.values()}
    buy_of = {id(b): sw for sw in good.values() for b in sw.buys}
    return sale_of, buy_of


def _carve(queue: deque[Lot], tx: Transaction, newest_first: bool) -> list[Lot]:
    """The parcels a switched sale gives up, taken off `queue` in the order a
    sale takes them, each with its own cost and date."""
    held = _total_qty(queue)
    if tx.quantity - held > 1e-9:
        _note_oversold(tx.ticker, tx, held)
        raise ValueError(
            f"{tx.ticker}: sell of {tx.quantity} on {tx.date} exceeds held {held:.4f}"
        )
    remaining = tx.quantity
    out: list[Lot] = []
    while remaining > 1e-9:
        lot = queue[-1] if newest_first else queue[0]
        take = min(lot.quantity, remaining)
        frac = take / lot.quantity
        part = Lot(lot.ticker, lot.date, take, lot.cost * frac,
                   lot.cost_native * frac, lot.currency)
        out.append(part)
        lot.quantity -= take
        lot.cost -= part.cost
        lot.cost_native -= part.cost_native
        remaining -= take
        if lot.quantity <= 1e-9:
            queue.pop() if newest_first else queue.popleft()
    return out


def _land(
    lots: dict[str, deque[Lot]],
    buy: Transaction,
    sw: traspasos.Switch,
    parcels: list[Lot],
    to_base: ToBase,
) -> None:
    """A switch's buy, opened as the parcels its sale gave up: each keeps its
    date and its share of their cost (art. 94.1.a LIRPF), in this buy's share
    of the money, its shares the buy's own spread over them as the sale's
    were. Nothing the switch charged joins the cost: the fund received keeps
    the cost of the one given up. The queue is re-sorted by date, as after a
    merger, since a later sale takes it in order."""
    def amount(t: Transaction) -> float:
        return to_base(t.quantity * t.price + t.fee, t.currency, t.date)

    total = sum(amount(b) for b in sw.buys)
    share = amount(buy) / total if total > 0 else 1 / len(sw.buys)
    sold = sw.sale.quantity
    paid_native = buy.quantity * buy.price + buy.fee
    landed = [
        Lot(
            ticker=buy.ticker,
            date=p.date,
            quantity=buy.quantity * p.quantity / sold,
            cost=p.cost * share,
            # Native cost carries over only within one currency; a switch into
            # another class's currency starts its native cost at what it paid.
            cost_native=(p.cost_native * share if p.currency == buy.currency
                         else paid_native * p.quantity / sold),
            currency=buy.currency,
        )
        for p in parcels
    ]
    joined = [*lots[buy.ticker], *landed]
    lots[buy.ticker] = deque(sorted(joined, key=lambda lot: lot.date))


def _sell(
    queue: deque[Lot],
    tx: Transaction,
    to_base: ToBase,
    newest_first: bool = False,
) -> list[RealizedSale]:
    """Match a sale against the queue's oldest lots, or its newest under LIFO."""
    remaining = tx.quantity
    held = _total_qty(queue)
    if remaining - held > 1e-9:
        _note_oversold(tx.ticker, tx, held)
        raise ValueError(
            f"{tx.ticker}: sell of {tx.quantity} on {tx.date} exceeds held {held:.4f}"
        )
    # Net proceeds/share = gross price less the pro-rata sell commission.
    gross = to_base(tx.price, tx.currency, tx.date)
    fee_per_share = (
        to_base(tx.fee, tx.currency, tx.date) / tx.quantity if tx.quantity else 0.0
    )
    net_per_share = gross - fee_per_share

    rule = MATCH_LIFO if newest_first else MATCH_FIFO
    sales: list[RealizedSale] = []
    while remaining > 1e-9:
        lot = queue[-1] if newest_first else queue[0]
        take = min(lot.quantity, remaining)
        frac = take / lot.quantity
        cost = lot.cost * frac
        sales.append(
            RealizedSale(
                ticker=tx.ticker,
                buy_date=lot.date,
                sell_date=tx.date,
                quantity=take,
                cost=cost,
                proceeds=take * net_per_share,
                currency=tx.currency,
                matched=rule,
            )
        )
        lot.quantity -= take
        lot.cost -= cost
        lot.cost_native -= lot.cost_native * frac
        remaining -= take
        if lot.quantity <= 1e-9:
            queue.pop() if newest_first else queue.popleft()
    return sales


def _split(queue: deque[Lot], ratio: float) -> None:
    """N:1 forward split: each open lot's share count scales by `ratio`,
    per-share cost falls proportionally, total cost basis unchanged."""
    if ratio <= 0:
        return
    for lot in queue:
        lot.quantity *= ratio


def free(tx: Transaction, held: float) -> bool:
    """A buy at no price of a name already held: free shares (scrip, bonus
    issue, acciones liberadas). See the module docstring. Not an opening
    balance whose basis no broker reported (transfers.Opening)."""
    return (
        tx.action == "buy" and tx.price == 0 and tx.quantity > 0 and held > 1e-9
        and not isinstance(tx, transfers.Opening)
    )


def _bonus(queue: deque[Lot], tx: Transaction, to_base: ToBase) -> None:
    """Free shares join the open lots pro rata: share counts scale, each lot
    keeps its date and cost, plus its share of any fee charged on them."""
    held = _total_qty(queue)
    fee = to_base(tx.fee, tx.currency, tx.date) if tx.fee else 0.0
    for lot in queue if fee else ():
        part = lot.quantity / held
        if tx.currency == lot.currency:
            lot.cost_native += tx.fee * part
        elif lot.cost:
            lot.cost_native += lot.cost_native * fee * part / lot.cost
        lot.cost += fee * part
    _split(queue, (held + tx.quantity) / held)


def _merge(lots: dict[str, deque[Lot]], m: mergers.Merger) -> None:
    """The source's open lots become the target's: shares scaled by the
    ratio, cost and acquisition date kept (no disposal, see mergers). The
    target's queue is re-sorted by date, since a sale takes it in order."""
    moved = lots.pop(m.source, deque())
    for lot in moved:
        lot.quantity *= m.ratio
        lot.ticker = m.target
    if moved:
        joined = [*lots[m.target], *moved]
        lots[m.target] = deque(sorted(joined, key=lambda lot: lot.date))


def _return_capital(holdings, tx: Transaction, to_base: ToBase, currency: str) -> float:
    """Lower each holding's basis by its share of a return of capital.

    `holdings` (Lots, or one averaged _Pool) carry the shares it was paid on;
    each gives up the same amount per share, its native cost exactly when the
    payment is in the holding's own currency and pro rata otherwise. Returns
    what was paid past the basis, in the reporting currency — all of it when
    nothing was held.
    """
    paid = to_base(tx.price, tx.currency, tx.date)
    shares = sum(h.quantity for h in holdings)
    if shares <= 1e-9:
        return paid
    over = 0.0
    for h in holdings:
        part = h.quantity / shares
        cut = paid * part
        if cut >= h.cost:
            over += cut - h.cost
            h.cost = h.cost_native = 0.0
            continue
        # A lot knows its own currency: one name can be held in two.
        own = getattr(h, "currency", currency)
        native = tx.price * part if tx.currency == own else h.cost_native * cut / h.cost
        h.cost -= cut
        h.cost_native = max(0.0, h.cost_native - native)
    return over


def _note_oversold(ticker: str, tx: Transaction, held: float) -> None:
    """A replay tripped on a sale the book cannot cover: say so before raising."""
    consistency.report(
        "oversold",
        source="replay",
        ticker=ticker,
        key=tx.date,
        over=consistency.ratio(tx.quantity, held),
    )


def _capital_excess(tx: Transaction, over: float, buy_date: str) -> list[RealizedSale]:
    """The part of a return of capital no basis was left to absorb, as a gain."""
    if over <= 1e-9:
        return []
    return [
        RealizedSale(
            ticker=tx.ticker,
            buy_date=buy_date,
            sell_date=tx.date,
            quantity=0.0,
            cost=0.0,
            proceeds=over,
            currency=tx.currency,
            matched=MATCH_CAPITAL_RETURN,
        )
    ]


def _aggregate(ticker: str, queue: deque[Lot], base: str) -> Position:
    paid: dict[str, float] = defaultdict(float)
    for lot in queue:
        paid[lot.currency] += lot.cost_native
    cost = sum(lot.cost for lot in queue)
    mixed = len(paid) > 1
    return Position(
        ticker=ticker,
        quantity=sum(lot.quantity for lot in queue),
        cost=cost,
        cost_native=cost if mixed else sum(paid.values()),
        currency=base if mixed else next(iter(paid), "EUR"),
        paid_in=dict(paid) if mixed else {},
    )


def _one_currency(
    positions: list[Position], transactions: list[Transaction], base: str
) -> list[Position]:
    """`_aggregate`'s rule for an averaged holding: bought in two currencies,
    its native cost is a sum of unlike money, so the reporting one stands in.
    No lot is left to say what was paid in each (`paid_in` stays empty)."""
    bought: dict[str, set[str]] = defaultdict(set)
    for tx in transactions:
        if tx.action == "buy":
            bought[tx.ticker].add(tx.currency)
    return [
        replace(p, currency=base, cost_native=p.cost) if len(bought[p.ticker]) > 1 else p
        for p in positions
    ]


def _total_qty(queue: deque[Lot]) -> float:
    return sum(lot.quantity for lot in queue)


# ---------------------------------------------- averaged holdings (ACB / PMP)
# Canada's adjusted cost base (ITA s.47) and France's prix moyen pondéré
# (CGI art. 150-0 D) hold one parcel per ticker: each purchase re-averages it,
# so no lot survives to be sold on its own. The UK's s.104 pool further down is
# the same structure with two matching steps in front of it, which is why both
# rules share `_Pool`.


@dataclass
class _Pool:
    """One averaged holding: a quantity and a cost, no lots inside."""

    quantity: float = 0.0
    cost: float = 0.0
    cost_native: float = 0.0
    first_date: str = ""  # earliest acquisition still in the holding

    def credit(self, qty: float, cost: float, cost_native: float, day: str) -> None:
        """Add `qty` shares costing `cost`, re-averaging the holding."""
        if qty <= 0:
            return
        self.quantity += qty
        self.cost += cost
        self.cost_native += cost_native
        if not self.first_date or day < self.first_date:
            self.first_date = day

    def take(self, qty: float) -> tuple[float, float]:
        """Consume `qty` shares at the holding's average cost."""
        if self.quantity <= 0:
            return 0.0, 0.0
        qty = min(qty, self.quantity)
        share = qty / self.quantity
        cost, native = self.cost * share, self.cost_native * share
        self.quantity -= qty
        self.cost -= cost
        self.cost_native -= native
        if self.quantity <= 1e-9:
            # Sold out: a later repurchase starts a new holding, and its date
            # is the one a parcel from it should carry.
            self.quantity = self.cost = self.cost_native = 0.0
            self.first_date = ""
        return cost, native


def _build_average(
    transactions: list[Transaction], to_base: ToBase, base: str
) -> tuple[list[Position], list[RealizedSale]]:
    """`build` for average-cost jurisdictions. One holding per ticker."""
    pools: dict[str, _Pool] = defaultdict(_Pool)
    currency: dict[str, str] = {}
    realized: list[RealizedSale] = []
    merged = mergers.targets(transactions)

    for tx in sorted(transactions, key=replay_order):
        if tx.action == "buy":
            cost_native = tx.quantity * tx.price + tx.fee
            pools[tx.ticker].credit(
                tx.quantity,
                to_base(cost_native, tx.currency, tx.date),
                cost_native,
                tx.date,
            )
            currency[tx.ticker] = tx.currency
        elif tx.action == "sell":
            currency[tx.ticker] = tx.currency
            sale = _dispose_average(tx, pools[tx.ticker], to_base)
            if sale is not None:
                realized.append(sale)
        elif tx.action == "split" and tx.quantity > 0:
            # Total cost unchanged, more shares behind it (same as FIFO).
            pools[tx.ticker].quantity *= tx.quantity
        elif tx.action == MERGER_OUT and (m := merged.get((tx.date, tx.ticker.upper()))):
            moved = pools.pop(m.source, _Pool())
            pools[m.target].credit(
                moved.quantity * m.ratio, moved.cost, moved.cost_native,
                moved.first_date or tx.date,
            )
            currency.setdefault(m.target, currency.get(m.source, tx.currency))
        elif tx.action == RETURN_OF_CAPITAL:
            pool = pools[tx.ticker]
            first = pool.first_date or tx.date
            over = _return_capital(
                [pool], tx, to_base, currency.get(tx.ticker, tx.currency))
            realized += _capital_excess(tx, over, first)

    positions = [
        Position(
            ticker=ticker,
            quantity=pool.quantity,
            cost=pool.cost,
            cost_native=pool.cost_native,
            currency=currency.get(ticker, base),
        )
        for ticker, pool in pools.items()
        if pool.quantity > 1e-9
    ]
    positions.sort(key=lambda p: p.ticker)
    return positions, realized


def _dispose_average(
    tx: Transaction, pool: _Pool, to_base: ToBase
) -> RealizedSale | None:
    """One disposal at the holding's average cost — a single parcel, always."""
    if tx.quantity <= 1e-9:
        return None
    if tx.quantity - pool.quantity > 1e-9:
        _note_oversold(tx.ticker, tx, pool.quantity)
        raise ValueError(
            f"{tx.ticker}: sell of {tx.quantity} on {tx.date} exceeds held "
            f"{pool.quantity:.4f}"
        )
    gross = to_base(tx.price, tx.currency, tx.date)
    fee = to_base(tx.fee, tx.currency, tx.date)
    first = pool.first_date or tx.date
    cost, _ = pool.take(tx.quantity)
    return RealizedSale(
        ticker=tx.ticker,
        buy_date=first,
        sell_date=tx.date,
        quantity=tx.quantity,
        cost=cost,
        proceeds=tx.quantity * gross - fee,
        currency=tx.currency,
        matched=MATCH_AVERAGE,
    )


# ------------------------------------------------------------ UK: s.104 pool
# Three steps per disposal (TCGA 1992 s.105, s.106A), in this order:
#
#   1. acquisitions on the SAME DAY as the disposal,
#   2. acquisitions in the 30 days AFTER it — the bed-and-breakfast rule, which
#      is why selling and buying back the next week does not bank a loss,
#   3. the Section 104 pool: every other acquisition, held as one holding with
#      one average cost.
#
# Steps 1 and 2 look *forward*, so this cannot be a streaming loop like the
# FIFO path: an acquisition made after a disposal can belong to it, and only
# what such a match leaves behind ever reaches the pool.


@dataclass
class _Acquisition:
    """One buy, with what is left of it after same-day/30-day matching."""

    date: str
    quantity: float
    remaining: float
    cost: float  # reporting currency, incl. the buy commission
    cost_native: float
    currency: str
    pooled: bool = False  # already folded into the s.104 pool

    @property
    def unit_cost(self) -> float:
        return self.cost / self.quantity if self.quantity else 0.0

    @property
    def unit_cost_native(self) -> float:
        return self.cost_native / self.quantity if self.quantity else 0.0

    def take(self, qty: float) -> tuple[float, float]:
        """Consume `qty` shares; returns their (cost, native cost)."""
        qty = min(qty, self.remaining)
        self.remaining -= qty
        return qty * self.unit_cost, qty * self.unit_cost_native


def _days_between(a: str, b: str) -> int:
    return (_date.fromisoformat(b) - _date.fromisoformat(a)).days


def _next_day(day: str) -> str:
    return (_date.fromisoformat(day) + _timedelta(days=1)).isoformat()


def _build_s104(
    transactions: list[Transaction], to_base: ToBase
) -> tuple[list[Position], list[RealizedSale]]:
    """`build` for the UK rules. Same signature and outputs, other matching."""
    by_ticker: dict[str, list[Transaction]] = defaultdict(list)
    for tx in sorted(transactions, key=replay_order):
        if tx.action in ("buy", "sell", "split", RETURN_OF_CAPITAL, *MERGERS):
            by_ticker[tx.ticker].append(tx)

    # A merger carries the source's pool into the target's (TCGA s.127: the
    # new holding stands in the old one's shoes), so a source replays first.
    found = mergers.pairs(transactions)
    merged = {(m.date, m.source): m for m in found}
    carried: dict[tuple[str, str], tuple[_Pool, str]] = {}
    positions: list[Position] = []
    realized: list[RealizedSale] = []
    for ticker in _sources_first(list(by_ticker), found):
        pos, sales = _replay_s104(ticker, by_ticker[ticker], to_base, merged, carried)
        realized += sales
        if pos is not None:
            positions.append(pos)
    positions.sort(key=lambda p: p.ticker)
    return positions, realized


def _sources_first(tickers: list[str], found: list[mergers.Merger]) -> list[str]:
    """`tickers` with every merger source ahead of its target."""
    after: dict[str, set[str]] = defaultdict(set)
    for m in found:
        after[m.target].add(m.source)
    done: list[str] = []
    seen: set[str] = set()

    def visit(name: str, path: frozenset[str]) -> None:
        if name in seen or name in path:
            return
        for src in sorted(after.get(name.upper(), ())):
            visit(src, path | {name})
        if name not in seen:
            seen.add(name)
            done.append(name)

    for name in tickers:
        visit(name, frozenset())
    return [t for t in done if t in tickers]


def _replay_s104(
    ticker: str,
    txs: list[Transaction],
    to_base: ToBase,
    merged: dict[tuple[str, str], mergers.Merger] | None = None,
    carried: dict[tuple[str, str], tuple[_Pool, str]] | None = None,
) -> tuple[Position | None, list[RealizedSale]]:
    """One ticker's timeline under the UK rules.

    Pooling is *deferred*: a buy joins the s.104 pool only once an event dated
    after it comes along (and, for a same-day disposal, only after that
    disposal has taken what the same-day rule gives it). Pooling on arrival
    would hide a same-day buy inside the average before the sale it belongs to
    could claim it — and a 30-day match has to be able to reach an acquisition
    the timeline has not even got to yet.
    """
    acquisitions: list[_Acquisition] = []
    bonus = _free_rows(txs)
    for tx in txs:
        if tx.action != "buy" or id(tx) in bonus:
            continue
        cost_native = tx.quantity * tx.price + tx.fee
        acquisitions.append(
            _Acquisition(
                date=tx.date,
                quantity=tx.quantity,
                remaining=tx.quantity,
                cost=to_base(cost_native, tx.currency, tx.date),
                cost_native=cost_native,
                currency=tx.currency,
            )
        )

    pool = _Pool()

    def flush(before: str | None = None) -> None:
        """Fold every acquisition older than `before` into the pool."""
        for acq in acquisitions:
            if acq.pooled or (before is not None and acq.date >= before):
                continue
            acq.pooled = True
            pool.credit(
                acq.remaining,
                acq.remaining * acq.unit_cost,
                acq.remaining * acq.unit_cost_native,
                acq.date,
            )
            acq.remaining = 0.0

    sales: list[RealizedSale] = []
    currency = acquisitions[0].currency if acquisitions else "GBP"
    merged = merged or {}
    carried = carried if carried is not None else {}
    for tx in txs:
        flush(tx.date)
        if tx.action == MERGER_OUT:
            m = merged.get((tx.date, tx.ticker.upper()))
            if m is not None:
                # Everything held going in leaves, the same-day buys too:
                # none is left behind to match a later disposal.
                flush()
                carried[(m.date, m.target)] = (pool, currency)
                pool = _Pool()
            continue
        if tx.action == MERGER_IN:
            got = carried.pop((tx.date, tx.ticker.upper()), None)
            if got is not None:
                old, currency = got
                pool.credit(
                    old.quantity * tx.price, old.cost, old.cost_native,
                    old.first_date or tx.date,
                )
            continue
        if tx.action == "split":
            # Lands at the open (replay_order): flush has pooled every earlier
            # buy, and the day's own buys are in post-split shares already.
            if tx.quantity > 0:
                pool.quantity *= tx.quantity
        elif id(tx) in bonus:
            # Free shares join the pool, never a same-day or 30-day match.
            flush()
            fee = to_base(tx.fee, tx.currency, tx.date) if tx.fee else 0.0
            pool.credit(tx.quantity, fee, tx.fee, pool.first_date or tx.date)
        elif tx.action == RETURN_OF_CAPITAL:
            # Only the pool held the shares on the day: flush has folded in
            # every earlier buy, and a same-day one bought after the record.
            first = pool.first_date or tx.date
            over = _return_capital([pool], tx, to_base, currency)
            sales += _capital_excess(tx, over, first)
        elif tx.action == "sell":
            currency = tx.currency
            sales += _dispose_s104(ticker, tx, acquisitions, pool, to_base, flush)
    flush()

    position = None
    if pool.quantity > 1e-9:
        position = Position(
            ticker=ticker,
            quantity=pool.quantity,
            cost=pool.cost,
            cost_native=pool.cost_native,
            currency=currency,
        )
    return position, sales


def _free_rows(txs: list[Transaction]) -> set[int]:
    """The `free` buys in one ticker's timeline, found before the replay: a
    30-day match looks ahead, so it must already know which buys are none."""
    held, found = 0.0, set()
    for tx in txs:
        if tx.action == "buy":
            if free(tx, held):
                found.add(id(tx))
            held += tx.quantity
        elif tx.action == "sell":
            held = max(0.0, held - tx.quantity)
        elif tx.action == "split" and tx.quantity > 0:
            held *= tx.quantity
        elif tx.action == MERGER_IN and tx.price > 0:
            held += tx.quantity
        elif tx.action == MERGER_OUT:
            held = 0.0
    return found


def _dispose_s104(
    ticker: str,
    tx: Transaction,
    acquisitions: list[_Acquisition],
    pool: _Pool,
    to_base: ToBase,
    flush,
) -> list[RealizedSale]:
    """One disposal, matched same-day -> 30-day -> pool.

    `flush` pools everything older than a given date; it is called once the
    same-day rule has had its turn, so a same-day buy's *leftover* is in the
    average this disposal then draws on (HMRC CG51560).
    """
    remaining = tx.quantity
    gross = to_base(tx.price, tx.currency, tx.date)
    fee_per_share = (
        to_base(tx.fee, tx.currency, tx.date) / tx.quantity if tx.quantity else 0.0
    )
    net_per_share = gross - fee_per_share

    def parcel(qty: float, cost: float, buy_date: str, rule: str) -> RealizedSale:
        return RealizedSale(
            ticker=ticker,
            buy_date=buy_date,
            sell_date=tx.date,
            quantity=qty,
            cost=cost,
            proceeds=qty * net_per_share,
            currency=tx.currency,
            matched=rule,
        )

    out: list[RealizedSale] = []
    same_day = [a for a in acquisitions if a.date == tx.date and a.remaining > 1e-9]
    thirty = [
        a for a in acquisitions
        if not a.pooled
        and a.remaining > 1e-9
        and 0 < _days_between(tx.date, a.date) <= 30
    ]
    for rule, candidates in (
        (MATCH_SAME_DAY, same_day),
        (MATCH_THIRTY_DAY, sorted(thirty, key=lambda a: a.date)),
    ):
        for acq in candidates:
            if remaining <= 1e-9:
                break
            take = min(acq.remaining, remaining)
            cost, _ = acq.take(take)
            out.append(parcel(take, cost, acq.date, rule))
            remaining -= take
        if rule == MATCH_SAME_DAY:
            # Whatever the same-day buy did not cover joins the pool now, so
            # the pool step below averages it in.
            flush(_next_day(tx.date))

    if remaining > 1e-9 and pool.quantity > 1e-9:
        take = min(pool.quantity, remaining)
        first = pool.first_date
        cost, _ = pool.take(take)
        out.append(parcel(take, cost, first or tx.date, MATCH_POOL))
        remaining -= take
    if remaining > 1e-9:
        held = tx.quantity - remaining
        _note_oversold(ticker, tx, held)
        raise ValueError(
            f"{ticker}: sell of {tx.quantity} on {tx.date} exceeds held {held:.4f}"
        )
    return out
