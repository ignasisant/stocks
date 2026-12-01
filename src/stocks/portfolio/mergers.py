"""Mergers: one company's shares turn into another's at a fixed ratio.

Devon took Coterra on 2026-05-07 at 0.70 DVN for each CTRA. A book holding
CTRA that morning held DVN that evening, and nobody sold anything: the shares
were exchanged. Booking it as a sale of CTRA and a buy of DVN would invent a
disposal (a gain or loss on a day the reader did nothing), restart the
holding period, and on a later DVN sale match against a lot dated the merger
instead of the day the money went in.

So a merger is a pair of rows on the effective day, both carrying the ratio
(target shares per source share) in `quantity`, price 0:

    merger_out  CTRA  0.70     the source: every open lot leaves
    merger_in   DVN   0.70     the target: those lots arrive, scaled

The lot engines (`positions`) move the source's lots onto the target at the
ratio, keeping each lot's cost and acquisition date. That treats the exchange
as no disposal at all, the way a tax-free all-stock reorganisation is
treated in most systems (US IRC §368, UK TCGA s.127; in Spain the deferral
of Ley 27/2014 arts. 76-89, art. 81 for a merger's shareholders, which the
IRPF applies too, though whether a deal between two non-EU companies
qualifies is a question for the deal, not this code); a reader whose deal was
taxable records the sale and the buy instead. Cash paid for a fractional
share is not written: a broker that sells fractions books its own row, and
one that keeps them (Revolut) pays nothing.

Everything that counts shares without lots (the value series, the dividend
timeline, the oversell checks) needs to know how many shares arrived, and the
ratio alone cannot say. `resolve` rewrites each paired `merger_in` to the
shares that arrived (the source's holding at the merger times the ratio) and
keeps the ratio in its `price`, which also marks it resolved: running it
twice is a no-op. A row with no partner is dropped from the replay and logged,
so a half-deleted pair never zeroes a holding.

One merger per day per book: two pairs on one day are told apart by ratio,
and two with the same ratio cannot be, so both are dropped and logged.

Mergers the market did come from `REGISTRY`; `sweep` writes the pairs a book
is missing through the edit journal, so Undo takes a pair back and a pair
taken back is never written again.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date as _date
from pathlib import Path

from stocks import obs
from stocks.portfolio import consistency
from stocks.portfolio.ledger import MERGER_IN, MERGER_OUT, Transaction

_EPS = 1e-9
_MOVES_SHARES = frozenset({"buy", "sell", "transfer_in", "transfer_out", "split"})


@dataclass(frozen=True)
class Merger:
    """`source` became `target` on `date`, `ratio` target shares apiece."""

    date: str
    source: str
    target: str
    ratio: float


# Completed all-stock mergers, the closing day the exchange happened. Only
# names a book can still hold rows for are worth a line: the source has to be
# delisted (no quote, no history) for the book to need the pair at all.
REGISTRY: tuple[Merger, ...] = (
    # Devon Energy + Coterra Energy, closed 2026-05-07 (Devon 8-K, same day).
    Merger("2026-05-07", "CTRA", "DVN", 0.70),
)


def _ratio(tx: Transaction) -> float:
    """The exchange ratio a merger row carries, resolved or not."""
    if tx.action == MERGER_IN and tx.price > _EPS:
        return tx.price
    return tx.quantity


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def has_mergers(transactions: list[Transaction]) -> bool:
    return any(t.action in (MERGER_OUT, MERGER_IN) for t in transactions)


def pairs(transactions: list[Transaction]) -> list[Merger]:
    """Every merger the rows book as a whole pair, in date order.

    Pairs on the day; two on one day are told apart by ratio. Anything
    that does not pair one to one is left out (and `resolve` logs it).
    """
    out, inn = _by_day(transactions)
    found: list[Merger] = []
    for day in sorted(out):
        for src in out[day]:
            ratio = _ratio(src)
            if ratio <= _EPS:
                continue
            same_out = [o for o in out[day] if _same(_ratio(o), ratio)]
            same_in = [i for i in inn.get(day, []) if _same(_ratio(i), ratio)]
            if len(same_out) != 1 or len(same_in) != 1:
                continue
            target = same_in[0].ticker.upper()
            if target == src.ticker.upper():
                continue
            found.append(Merger(day, src.ticker.upper(), target, ratio))
    return found


def _by_day(transactions):
    out: dict[str, list[Transaction]] = {}
    inn: dict[str, list[Transaction]] = {}
    for t in transactions:
        if t.action == MERGER_OUT:
            out.setdefault(t.date, []).append(t)
        elif t.action == MERGER_IN:
            inn.setdefault(t.date, []).append(t)
    return out, inn


def targets(transactions: list[Transaction]) -> dict[tuple[str, str], Merger]:
    """(day, source) -> its merger, for an engine meeting a `merger_out`."""
    return {(m.date, m.source): m for m in pairs(transactions)}


def linked(transactions: list[Transaction], names: set[str]) -> set[str]:
    """`names` and every security a merger joins them to, either way: what
    a replay of those names has to include, since a target's lots are its
    sources' lots."""
    found = {n.upper() for n in names}
    joins = [(m.source, m.target) for m in pairs(transactions)]
    grew = True
    while grew:
        grew = False
        for a, b in joins:
            if (a in found) != (b in found):
                found |= {a, b}
                grew = True
    return found


def order(tx: Transaction) -> int:
    """Rank within a day: a merger lands at the open, after a split (a
    split's ratio is quoted in pre-merger shares), the source leaving before
    the target arrives, and both before the day's trades, which are in
    post-merger shares."""
    if tx.action == MERGER_OUT:
        return 2
    if tx.action == MERGER_IN:
        return 3
    return 0 if tx.action == "capital" else 1 if tx.action == "split" else 4


def resolve(transactions: list[Transaction]) -> list[Transaction]:
    """`transactions` with each paired `merger_in` in shares arrived.

    Unpaired merger rows are dropped (and logged); every other row passes
    through untouched and in its place. A book with no merger rows is handed
    straight back.
    """
    if not has_mergers(transactions):
        return transactions
    found = pairs(transactions)
    paired_out = {(m.date, m.source) for m in found}
    paired_in = {(m.date, m.target): m for m in found}
    for t in transactions:
        key = (t.date, t.ticker.upper())
        if (t.action == MERGER_OUT and key not in paired_out) or (
            t.action == MERGER_IN and key not in paired_in
        ):
            consistency.report(
                "merger_unpaired", source="replay", ticker=t.ticker, key=t.date,
                day=t.date, action=t.action,
            )

    arrived: dict[tuple[str, str], float] = {}
    held: dict[str, float] = {}
    ordered = sorted(transactions, key=lambda t: (t.date, order(t), t.id or 0))
    for t in ordered:
        name = t.ticker.upper()
        if t.action in ("buy", "transfer_in"):
            held[name] = held.get(name, 0.0) + t.quantity
        elif t.action in ("sell", "transfer_out"):
            held[name] = held.get(name, 0.0) - t.quantity
        elif t.action == "split" and t.quantity > 0:
            held[name] = held.get(name, 0.0) * t.quantity
        elif t.action == MERGER_OUT and (t.date, name) in paired_out:
            m = next(x for x in found if (x.date, x.source) == (t.date, name))
            moved = max(held.get(name, 0.0), 0.0) * m.ratio
            arrived[(m.date, m.target)] = moved
            held[name] = 0.0
            held[m.target] = held.get(m.target, 0.0) + moved

    out: list[Transaction] = []
    for t in transactions:
        key = (t.date, t.ticker.upper())
        if t.action == MERGER_OUT and key not in paired_out:
            continue
        if t.action == MERGER_IN:
            m = paired_in.get(key)
            if m is None:
                continue
            if t.price <= _EPS:  # not resolved yet
                t = replace(t, quantity=arrived.get(key, 0.0), price=m.ratio)
        out.append(t)
    return out


_OUT_PROBE = Transaction("", "", MERGER_OUT)


@dataclass(frozen=True)
class Carried:
    """What one merger row moved: the shares (the source's that left, or the
    target's that arrived) and their cost, in the source's trade currency and,
    when it could be converted at the buys' own rates, in the reporting one."""

    shares: float
    basis: float
    basis_base: float | None


def carried(
    transactions: list[Transaction], to_base=None, base: str = "EUR"
) -> dict[int, Carried]:
    """Row id -> what that merger row carried, for a reader of raw rows.

    A stored merger row says only the ratio. A screen listing one holding's
    rows (the ticker page) needs the shares and the cost that crossed, or a
    target's later sale reads against no cost at all. Average cost, the one
    figure a single holding's page shows; a tax method's lots are the tax
    tab's. `to_base` (amount, currency, day) prices the reporting-currency
    side; without one, or when it cannot, that side is None.
    """
    from stocks.portfolio import positions

    found = pairs(transactions)
    if not found:
        return {}
    out: dict[int, Carried] = {}
    for m in found:
        # What the engine applies before the exchange: earlier days, and the
        # same day's capital and splits, which `order` puts ahead of it.
        before = [
            t
            for t in transactions
            if t.date < m.date
            or (t.date == m.date and order(t) < order(_OUT_PROBE))
        ]
        try:
            native, _ = positions.build(
                before, to_base=lambda a, c, d: a, matching="average"
            )
        except Exception:  # noqa: BLE001 - a book that will not replay shows no figure
            continue
        held = next((p for p in native if p.ticker.upper() == m.source), None)
        if held is None or held.quantity <= _EPS:
            continue
        in_base = None
        if to_base is not None:
            try:
                priced, _ = positions.build(
                    before, to_base=to_base, base=base, matching="average"
                )
                hit = next((p for p in priced if p.ticker.upper() == m.source), None)
                in_base = hit.cost if hit is not None else None
            except Exception:  # noqa: BLE001 - a rate it cannot find leaves it None
                in_base = None
        for t in transactions:
            if t.id is None or t.date != m.date:
                continue
            # The cost is in the source's currency; a row booked in another
            # would print it under the wrong symbol.
            if t.currency.upper() != (held.currency or "").upper():
                continue
            name = t.ticker.upper()
            if t.action == MERGER_OUT and name == m.source:
                out[t.id] = Carried(held.quantity, held.cost_native, in_base)
            elif t.action == MERGER_IN and name == m.target and _same(_ratio(t), m.ratio):
                out[t.id] = Carried(
                    held.quantity * m.ratio, held.cost_native, in_base
                )
    return out


# ------------------------------------------------------------------ the sweep
def declined(db: Path | str) -> set[tuple[str, str]]:
    """(source, day) of every merger pair the reader was given and undid."""
    from stocks.portfolio import edits

    days: set[tuple[str, str]] = set()
    for change in edits.history(Path(db), limit=500):
        if not change.undone_at:
            continue
        for row in change.changes:
            after = row.after or {}
            if row.before is None and after.get("action") == MERGER_OUT:
                name = str(after.get("ticker", "")).upper()
                days.add((name, str(after.get("date", ""))))
    return days


def missing(
    transactions: list[Transaction],
    registry: tuple[Merger, ...] = REGISTRY,
    today: _date | None = None,
) -> list[Merger]:
    """Registry mergers the book held the source for and has no pair of.

    Held means shares in hand going into the merger day; a book that sold
    out before (or never bought) gets nothing. A merger dated after `today`
    has not happened yet. A book with any source row on or after the merger
    day booked the exchange its own way (the broker's sale and buy, a
    transfer out): writing the pair as well would move shares already gone.
    A dividend paid after the day (on a record date before it) is no sign.
    """
    today_iso = (today or _date.today()).isoformat()
    rows = resolve(transactions)
    booked = {(t.ticker.upper(), t.date) for t in rows if t.action == MERGER_OUT}
    due: list[Merger] = []
    for m in registry:
        if m.date > today_iso or (m.source, m.date) in booked:
            continue
        if any(
            t.ticker.upper() == m.source and t.date >= m.date
            and t.action in _MOVES_SHARES
            for t in rows
        ):
            continue
        if held_before(rows, m.source, m.date) > 1e-6:
            due.append(m)
    return due


def held_before(rows: list[Transaction], ticker: str, day: str) -> float:
    """Shares of `ticker` held going into `day`, mergers and splits applied.
    `rows` must be resolved."""
    name = ticker.upper()
    qty = 0.0
    for t in sorted(rows, key=lambda t: (t.date, order(t), t.id or 0)):
        if t.date >= day:
            break
        if t.ticker.upper() != name:
            continue
        if t.action in ("buy", "transfer_in", MERGER_IN):
            qty += t.quantity
        elif t.action in ("sell", "transfer_out"):
            qty -= t.quantity
        elif t.action == "split" and t.quantity > 0:
            qty *= t.quantity
        elif t.action == MERGER_OUT:
            qty = 0.0
    return qty


def rows_for(m: Merger, currency: str = "USD") -> list[dict]:
    """The two ledger rows that book `m`."""
    note = f"merger {m.source} -> {m.target} {m.ratio:g}"
    return [
        {"date": m.date, "ticker": m.source, "action": MERGER_OUT,
         "quantity": m.ratio, "price": 0.0, "currency": currency, "fee": 0.0,
         "note": note},
        {"date": m.date, "ticker": m.target, "action": MERGER_IN,
         "quantity": m.ratio, "price": 0.0, "currency": currency, "fee": 0.0,
         "note": note},
    ]


def sweep(
    db: Path | str,
    registry: tuple[Merger, ...] = REGISTRY,
    today: _date | None = None,
) -> int:
    """Write the registry mergers the book is missing, as one undoable edit.

    Returns how many mergers it wrote. No network: the registry is local.
    """
    from stocks.portfolio import demo, edits, transfers
    from stocks.portfolio.ledger import all_transactions

    db = Path(db)
    if not db.exists():
        return 0
    raw = all_transactions(db)
    if not raw:
        return 0
    rows = transfers.normalize(demo.without(raw))
    due = missing(rows, registry, today)
    if not due:
        return 0
    refused = declined(db)
    due = [m for m in due if (m.source, m.date) not in refused]
    if not due:
        return 0
    currency = {t.ticker.upper(): t.currency for t in rows if t.action == "buy"}
    ops = [
        {"op": "add", "row": row}
        for m in due
        for row in rows_for(m, currency.get(m.source, "USD"))
    ]
    summary = ", ".join(
        f"{m.source} -> {m.target} {m.ratio:g} merger {m.date}" for m in due
    )
    planned = edits.plan(ops, db)
    edits.commit(ops, planned.token, source="api", summary=summary, path=db)
    for m in due:
        obs.event("ledger.merger_booked", source=m.source, target=m.target, via="sweep")
    return len(due)
