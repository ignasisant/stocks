"""What looks wrong in a book, and the edit that would put it right.

A statement only ever describes one broker, so the mistakes that matter are
the ones two statements make together: shares that changed custodian read as
a sale at one broker and a purchase at the other, one company kept under two
labels because each broker spells it its own way, the same trade imported from
two exports. Each one is invisible row by row and visible in every number
downstream — a gain nobody made, a position held twice, a tax bill nobody owes.
One more is a single statement read the way it was printed: crypto buys whose
quantity still holds the coins the fee took, left over as a position nobody
has once everything is sold.

`scan` reads the ledger and nothing else (plus the label lookup it is given)
and returns `Finding`s, largest first. A finding carries the edit that would
fix it as `stocks.portfolio.edits` operations, so applying one is planning
and committing it like any hand edit: its impact is shown first, it is
journalled, and it can be undone. A finding with no fix is one only the
account can explain — a sale of shares the book never saw arrive.

Nothing here writes to the book, and nothing here decides: every finding is
a proposal the reader accepts or ignores. Each one is also a
`data.inconsistency` log line (stocks.portfolio.consistency), so we learn
which contradictions books keep arriving with.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from stocks.portfolio import (
    consistency,
    edits,
    positions,
    renames,
    revolut_crypto,
    transfers,
)
from stocks.portfolio.fees import broker_of
from stocks.portfolio.ledger import Transaction

# Why a book does not add up, as far as the ledger alone can tell. `unexplained`
# is an answer too: nothing in the rows accounts for it.
Cause = Literal["fee", "split", "transfer", "duplicate", "unexplained"]

Kind = Literal[
    "transfer", "two_labels", "oversold", "duplicate", "fee_in_coins",
    "snapshot_overlap",
]
KINDS: tuple[Kind, ...] = (
    "transfer", "two_labels", "oversold", "duplicate", "fee_in_coins",
    "snapshot_overlap",
)

# The doctor's kinds under the names every other detector logs them by.
_LOGGED: dict[Kind, consistency.Kind] = {
    "transfer": "transfer_as_trade",
    "two_labels": "two_labels",
    "oversold": "oversold",
    "duplicate": "duplicate",
    "fee_in_coins": "fee_in_coins",
    "snapshot_overlap": "snapshot_overlap",
}

# Two fills this close in price on the same day are one trade printed twice.
_SAME_PRICE = 0.005

# How many trades two tickers must share before the book calls them one company.
# The importer flags on one, because it knows the rows come from another
# statement; here two names of one savings plan, filled at one price on one day,
# look just the same.
_RENAME_PROOF = 2


@dataclass(frozen=True)
class Finding:
    kind: Kind
    ticker: str  # the label the reader knows it by — the one a fix keeps
    ids: tuple[int, ...]  # the rows it is about
    fix: list[dict] = field(default_factory=list)  # edits ops; [] = ask the reader
    detail: dict[str, Any] = field(default_factory=dict)  # the facts, for the copy
    weight: float = 0.0  # what it is worth fixing, in the security's currency
    cause: Cause | None = None  # why the book disagrees; None when not a break

    @property
    def key(self) -> str:
        """Names this finding on this book: the kind and the rows. Rescanning
        a book nobody changed gives the same keys, so a key handed to a reader
        can be applied later by asking again."""
        return f"{self.kind}:{'-'.join(str(i) for i in sorted(self.ids))}"


def scan(
    rows: list[Transaction], resolve: transfers.Resolver | None = None
) -> list[Finding]:
    """Everything that looks wrong in `rows`, the costliest first.

    `resolve` turns a stored label into the symbol it stands for (the app
    passes its cached ISIN and broker-code lookup); without it only labels
    that already agree can be compared.
    """
    rows = [t for t in rows if t.id is not None]
    if not rows:
        return []
    found = _transfers(rows, resolve)
    joined = {(f.detail["ticker_out"], f.detail["currency"]) for f in found}
    copied = _renamed(rows, {i for f in found for i in f.ids})
    # Before the labels: merging them alone would leave each trade in twice.
    joined.update(
        (label, f.detail["currency"]) for f in copied for label in f.detail["labels"]
    )
    claimed = {i for f in copied for i in f.ids}
    found += copied
    found += _two_labels(rows, resolve, joined)
    for f in found:
        if f.kind == "two_labels":
            joined.update((label, f.detail["currency"]) for label in f.detail["labels"])
    found += _oversold(rows, joined)
    found += [f for f in _duplicates(rows) if not claimed & set(f.ids)]
    found += _fee_in_coins(rows)
    found += _snapshots(rows, {i for f in found for i in f.ids})
    order = {k: i for i, k in enumerate(KINDS)}
    found.sort(key=lambda f: (-f.weight, order[f.kind]))
    for f in found:
        # The cause says why the book does not balance (`trace_break`), so
        # `--by cause` tells a missing fee from an unexplained gap.
        why = {"cause": f.cause} if f.cause else {}
        consistency.report(
            _LOGGED[f.kind],
            source="doctor",
            ticker=f.ticker,
            key=f.key,
            rows=len(f.ids),
            **why,
        )
    return found


def by_key(rows: list[Transaction], key: str, resolve=None) -> Finding | None:
    """The finding `key` names on this book now, or None once it is gone."""
    return next((f for f in scan(rows, resolve) if f.key == key), None)


# The kinds a reader can fix in one step. Transfers have their own list
# (`/import/moves`) and an oversold position has no fix but a missing
# statement, which `held.reuploads` names when it can.
FIXABLE: tuple[Kind, ...] = (
    "two_labels", "duplicate", "fee_in_coins", "snapshot_overlap"
)


def fixable(
    rows: list[Transaction], resolve: transfers.Resolver | None = None
) -> list[Finding]:
    """The findings that come with their fix: what Import's repairs card
    lists and what the account's "things to fix" count adds up."""
    return [f for f in scan(rows, resolve) if f.kind in FIXABLE and f.fix]


# ----------------------------------------------------------------- the kinds


def _transfers(
    rows: list[Transaction], resolve: transfers.Resolver | None
) -> list[Finding]:
    out = []
    for m in transfers.propose(rows, resolve=resolve):
        ids = (*m.out_ids, *((m.in_id,) if m.in_id is not None else ()))
        out.append(
            Finding(
                kind="transfer",
                ticker=m.ticker_in,
                ids=ids,
                fix=transfers.ops(m, rows),
                detail={
                    "ticker_out": m.ticker_out,
                    "ticker_in": m.ticker_in,
                    "quantity": m.quantity,
                    "broker_out": m.broker_out,
                    "broker_in": m.broker_in,
                    "date_out": m.date_out,
                    "date_in": m.date_in,
                    "booked_at": round(m.booked_at, 4),
                    "basis_out": round(m.basis_out, 4),
                    "basis_in": round(m.basis_in, 4),
                    "phantom_gain": round(m.phantom_gain, 2),
                    "currency": m.currency,
                },
                weight=abs(m.phantom_gain),
                cause="transfer",
            )
        )
    return out


def _two_labels(
    rows: list[Transaction],
    resolve: transfers.Resolver | None,
    joined: set[tuple[str, str]],
) -> list[Finding]:
    """One security under two labels: two positions to every replay.

    Only labels a lookup puts on exactly one symbol are joined — never on a
    shared root alone, which is how Santander (``SAN.MC``) and Sanofi
    (``SAN.PA``) would end up one holding. A transfer finding that already
    joins a label leaves it alone here.
    """
    if resolve is None:
        return []
    shown = transfers.relabel(rows)
    ids: dict[tuple[str, str], list[int]] = defaultdict(list)
    cost: dict[tuple[str, str], float] = defaultdict(float)
    for tx, label in zip(rows, shown, strict=True):
        key = (label.ticker, tx.currency)
        ids[key].append(tx.id or 0)
        if tx.action in ("buy", "transfer_in"):
            cost[key] += tx.quantity * tx.price
    by_symbol: dict[tuple[str, str], list[str]] = defaultdict(list)
    for label, currency in ids:
        if (label, currency) in joined:
            continue
        try:
            symbol = (resolve(label) or "").upper()
        except Exception:  # a lookup that cannot answer joins nothing
            continue
        if symbol and not transfers._ISIN.fullmatch(symbol):
            by_symbol[(symbol, currency)].append(label)
    out = []
    for (symbol, currency), labels in by_symbol.items():
        if len(labels) < 2:
            continue
        keep = (
            symbol
            if symbol in labels
            else max(labels, key=lambda lb: (not transfers._ISIN.fullmatch(lb),
                                             len(ids[(lb, currency)])))
        )
        others = sorted(lb for lb in labels if lb != keep)
        moved = [i for lb in others for i in ids[(lb, currency)]]
        out.append(
            Finding(
                kind="two_labels",
                ticker=keep,
                ids=tuple(moved),
                fix=[{"op": "relabel", "ids": moved, "to": keep}],
                detail={"labels": [keep, *others], "symbol": symbol,
                        "currency": currency},
                weight=sum(cost[(lb, currency)] for lb in others),
            )
        )
    return out


def _oversold(rows: list[Transaction], joined: set[tuple[str, str]]) -> list[Finding]:
    """Sales of shares the book never saw arrive. No fix: only the reader
    knows whether a buy is missing, a broker's history was never imported, or
    the sale belongs to another security."""
    shown = transfers.relabel(rows)
    ids: dict[tuple[str, str], list[int]] = defaultdict(list)
    group: dict[tuple[str, str], list[Transaction]] = defaultdict(list)
    for tx, label in zip(rows, shown, strict=True):
        ids[(label.ticker, tx.currency)].append(tx.id or 0)
        group[(label.ticker, tx.currency)].append(tx)
    out = []
    for (label, currency), state in edits._replay(rows).items():
        if not state.broken or (label, currency) in joined:
            continue
        cause, facts = trace_break(group[(label, currency)])
        out.append(
            Finding(
                kind="oversold",
                ticker=label,
                ids=tuple(ids[(label, currency)]),
                detail={"message": state.broken, "currency": currency,
                        "cause": cause, **facts},
                cause=cause,
            )
        )
    return out


# ------------------------------------------------------------- the break trace

# Ratios a company actually splits by; a sale this many times what the book
# holds reads as a split the book never recorded.
SPLIT_FACTORS = (2, 3, 4, 5, 6, 8, 10, 15, 20, 25, 50)
_TOL = 0.02  # relative slack for matching a shortfall to a fee or a ratio


def _buyish(tx: Transaction) -> bool:
    return tx.action in ("buy", "transfer_in")


def trace_break(txs: list[Transaction]) -> tuple[Cause, dict[str, Any]]:
    """Why one security's rows sell shares the book never saw arrive.

    Walks the rows the way every replay does to the first sale that exceeds
    what is held, then asks what the shortfall is, cheapest explanation first:

    - `duplicate`: another row has the same date, side, quantity and price
      (the same fill printed twice), so one of them is the extra.
    - `fee`: the shortfall is a fee paid in units, a row's fee over its price.
    - `split`: the sale is a clean split factor times what is held, so a
      split the book has no row for (`known`: it has one, dated after the sale).
    - `transfer`: an earlier sale or transfer-out at another broker is exactly
      the shortfall's size: the same shares left there and were sold here, and
      no arrival was ever imported to join the two.
    - `unexplained` otherwise.

    The facts come back for the copy; nothing is decided here.
    """
    order = sorted(
        (t for t in txs
         if t.action in ("buy", "sell", "transfer_in", "transfer_out", "split")),
        key=positions.replay_order,
    )
    held = 0.0
    for i, tx in enumerate(order):
        if tx.action == "split":
            if tx.quantity > 0:
                held *= tx.quantity
            continue
        sign = 1 if _buyish(tx) else -1
        if sign < 0 and tx.quantity > held + 1e-9:
            return _classify(tx, tx.quantity - held, held, order, i)
        held += sign * tx.quantity
    return "unexplained", {}


def _classify(
    sale: Transaction,
    short: float,
    held: float,
    order: list[Transaction],
    at: int,
) -> tuple[Cause, dict[str, Any]]:
    base = {"date": sale.date, "quantity": sale.quantity, "short": round(short, 8)}
    for other in order[:at] + order[at + 1 :]:
        if (other.action == sale.action and other.date == sale.date
                and abs(other.quantity - sale.quantity) <= 1e-6
                and abs(other.price - sale.price)
                <= _SAME_PRICE * max(other.price, sale.price, 1e-12)):
            return "duplicate", {**base, "id": other.id}
    for tx in order:
        if tx.fee > 0 and tx.price > 0:
            units = tx.fee / tx.price
            if abs(units - short) <= _TOL * short + 1e-9:
                return "fee", {**base, "fee": tx.fee, "id": tx.id}
    if held > 1e-9:
        ratio = sale.quantity / held
        for k in SPLIT_FACTORS:
            if abs(ratio - k) <= _TOL * k:
                known = any(
                    t.action == "split" and t.date > sale.date for t in order
                )
                return "split", {**base, "factor": k, "known": known}
    broker = broker_of(sale)
    for tx in order[:at]:
        if (tx.action in ("sell", "transfer_out")
                and broker_of(tx) != broker
                and abs(tx.quantity - short) <= _TOL * short + 1e-9):
            return "transfer", {
                **base, "broker_from": broker_of(tx), "broker_to": broker}
    return "unexplained", base


_SNAPSHOT_NOTE = "ibkr snapshot"
_SIGN = {"buy": 1.0, "transfer_in": 1.0, "sell": -1.0, "transfer_out": -1.0}


def _snapshots(rows: list[Transaction], claimed: set[int]) -> list[Finding]:
    """A holdings snapshot that books shares the book already holds.

    A statement's open-positions page is what is held on its end date, not a
    purchase, so the importer books it as a `transfer_in` at the broker's
    average cost. If the rows dated on or before that day already replay to
    the same quantity (the other broker's buys, the departures of a move), the
    snapshot counts those shares a second time: the position is doubled and
    the average cost sits under the truth. The fix deletes the snapshot row.

    A snapshot that opens a position from nothing, or differs from what is
    replayed, is left alone: that is the statement telling the book something
    it did not see.
    """
    shown = transfers.relabel(rows)
    out = []
    for snap, label in zip(rows, shown, strict=True):
        if (snap.id in claimed or snap.action != "transfer_in"
                or not snap.note.lower().startswith(_SNAPSHOT_NOTE)):
            continue
        held = 0.0
        for tx, lb in zip(rows, shown, strict=True):
            if (tx.action not in _SIGN or tx.id == snap.id
                    or tx.currency != snap.currency or lb.ticker != label.ticker
                    or tx.note.lower().startswith(_SNAPSHOT_NOTE)
                    or tx.date > snap.date):
                continue
            held += _SIGN[tx.action] * tx.quantity
        if held <= 1e-6 or abs(held - snap.quantity) > 1e-6 * max(1.0, held):
            continue
        out.append(
            Finding(
                kind="snapshot_overlap",
                ticker=label.ticker,
                ids=(snap.id or 0,),
                fix=[{"op": "delete", "ids": [snap.id]}],
                detail={
                    "date": snap.date,
                    "quantity": snap.quantity,
                    "held_before": round(held, 6),
                    "currency": snap.currency,
                },
                weight=snap.quantity * snap.price,
                cause="duplicate",
            )
        )
    return out


def _duplicates(rows: list[Transaction]) -> list[Finding]:
    """The same trade imported from two brokers' exports.

    Same security, day, side, share count and price, at two different brokers
    — two real fills would almost never agree on all of it. The fix deletes
    the copy imported later, which is the one with the higher id.
    """
    shown = transfers.relabel(rows)
    groups: dict[tuple[str, str, str, str], list[Transaction]] = defaultdict(list)
    for tx, label in zip(rows, shown, strict=True):
        if tx.action in ("buy", "sell"):
            groups[(label.ticker, tx.date, tx.action, tx.currency)].append(tx)
    out = []
    for (label, day, action, currency), group in groups.items():
        dropped: set[int] = set()
        for i, a in enumerate(group):
            for b in group[i + 1 :]:
                if (a.id in dropped or b.id in dropped
                        or broker_of(a) == broker_of(b)
                        or abs(a.quantity - b.quantity) > 1e-6
                        or abs(a.price - b.price)
                        > _SAME_PRICE * max(a.price, b.price)):
                    continue
                keep, drop = sorted((a, b), key=lambda t: t.id or 0)
                dropped.add(drop.id or 0)
                out.append(
                    Finding(
                        kind="duplicate",
                        ticker=label,
                        ids=(keep.id or 0, drop.id or 0),
                        fix=[{"op": "delete", "ids": [drop.id]}],
                        detail={
                            "date": day,
                            "action": action,
                            "quantity": keep.quantity,
                            "price": keep.price,
                            "currency": currency,
                            "broker_kept": broker_of(keep),
                            "broker_dropped": broker_of(drop),
                        },
                        weight=keep.quantity * keep.price,
                        cause="duplicate",
                    )
                )
    return out


def _renamed(rows: list[Transaction], claimed: set[int]) -> list[Finding]:
    """One company imported twice, under its old ticker and its new one.

    A broker prints the whole history under the ticker of the day, so a
    statement taken after the change books every earlier trade again
    (`renames`). One finding per pair of tickers: its fix deletes the copies
    and puts what is left under the ticker still in use, since a sale only the
    second statement had needs the shares the first one booked. The first
    import's rows are the ones kept, with whatever the reader wrote on them.
    """
    by_ticker: dict[tuple[str, str], list[Transaction]] = defaultdict(list)
    under: dict[tuple, set[str]] = defaultdict(set)
    for tx in rows:
        if tx.id in claimed:
            continue
        by_ticker[(tx.ticker, tx.currency)].append(tx)
        if renames.proves(tx):
            under[renames.twin_key(tx)].add(tx.ticker)
    shared: Counter[tuple[str, str, str]] = Counter()
    for key, tickers in under.items():
        names = sorted(tickers)
        for i, a in enumerate(names):
            shared.update((a, b, key[4]) for b in names[i + 1 :])
    out = []
    done: set[tuple[str, str]] = set()
    for (a, b, currency), n in shared.most_common():
        if n < _RENAME_PROOF or done & {(a, currency), (b, currency)}:
            continue
        one, two = by_ticker[(a, currency)], by_ticker[(b, currency)]
        # The ticker still in use has the latest trade; when both end on the
        # same one, it is the ticker imported last. An ISIN is never the one
        # kept: it is what a broker writes when it prints no ticker.
        old, new = sorted((one, two), key=lambda ts: (
            not transfers._ISIN.fullmatch(ts[0].ticker),
            max((t.date, t.id or 0) for t in ts),
        ))
        first, second = sorted((one, two), key=lambda ts: min(t.id or 0 for t in ts))
        left = Counter(renames.twin_key(t) for t in first)
        copies: list[Transaction] = []
        for tx in second:
            if left[renames.twin_key(tx)] > 0:
                left[renames.twin_key(tx)] -= 1
                copies.append(tx)
        gone = {t.id for t in copies}
        moved = [t.id for t in old if t.id not in gone]
        fix: list[dict] = [{"op": "delete", "ids": [t.id for t in copies]}]
        if moved:
            fix.append({"op": "relabel", "ids": moved, "to": new[0].ticker})
        if edits._plan(rows, fix).problems:
            continue  # not one history told twice, whatever the figures say
        done |= {(a, currency), (b, currency)}
        out.append(
            Finding(
                kind="duplicate",
                ticker=new[0].ticker,
                ids=tuple(sorted(i for i in {*gone, *moved} if i is not None)),
                fix=fix,
                detail={
                    "labels": [old[0].ticker, new[0].ticker],
                    "copies": len(copies),
                    "currency": currency,
                },
                weight=sum(t.quantity * t.price for t in copies),
                cause="duplicate",
            )
        )
    return out


# A sale that leaves about the fees' worth of coins behind emptied the
# position: what is left is those coins. Wider than the fee's own spread
# (a price column rounded to two decimals is up to ~10% off on a cheap coin),
# narrow enough that a real partial sale never reads as one.
_FEES_LEFT = (0.6, 1.6)


def _fee_in_coins(rows: list[Transaction]) -> list[Finding]:
    """Revolut crypto buys booked with the fee still in their quantity — one
    finding for them all, since they are one mistake made once per buy.

    The export prints a buy's Quantity as the whole amount paid over the
    price, but the fee comes out of that amount first, so fewer coins arrive
    (`stocks.portfolio.revolut_crypto`, which now books what arrived and marks
    the row ``net``). Imported before that, every buy holds the fee's worth of
    coins nobody received, and "sell all" leaves them on the book.

    Per coin, walking its Revolut rows in order: when a sale leaves about the
    fees' worth of coins behind, the leftover is exactly the coins the fees
    took. They come off the buys that carried them, and each buy's price
    becomes its fee over those coins — which also undoes a Price column
    printed rounded (0.05 € for 0.0536 €). A position still open loses each
    fee's worth at the price booked, the best the book alone can say.
    """
    groups: dict[tuple[str, str], list[Transaction]] = defaultdict(list)
    for tx in rows:
        if tx.note.lower().startswith(_REVOLUT_CRYPTO):
            groups[(tx.ticker, tx.currency)].append(tx)
    fix: list[dict] = []
    removed: dict[str, float] = {}
    closed: list[str] = []
    fees = 0.0
    for (ticker, _currency), txs in sorted(groups.items()):
        txs.sort(key=lambda t: (t.date, t.id or 0))
        net: dict[int, tuple[Transaction, float, float]] = {}  # id: row, qty, price
        held = 0.0
        episode: list[Transaction] = []
        emptied = False
        for i, tx in enumerate(txs):
            if tx.action in ("buy", "transfer_in"):
                held += tx.quantity
                if revolut_crypto.gross_buy(tx):
                    episode.append(tx)
            elif tx.action in ("sell", "transfer_out"):
                held -= tx.quantity
                if not episode:
                    continue
                owed = sum(_fee_coins(t) for t in episode)
                if _FEES_LEFT[0] * owed <= held <= _FEES_LEFT[1] * owed:
                    for t in episode:
                        coins = held * _fee_coins(t) / owed
                        net[t.id or 0] = (t, _less(t, coins), t.fee / coins)
                    _settle(txs[: i + 1], net, episode[-1])
                    held, episode, emptied = 0.0, [], True
                elif held < _FEES_LEFT[0] * owed:
                    episode = []  # emptied some other way; nothing to say
        if episode and held >= sum(_fee_coins(t) for t in episode):
            for t in episode:
                net[t.id or 0] = (t, _less(t, _fee_coins(t)), t.price)
        ops = [
            {"op": "update", "id": t.id, "fields": {
                "quantity": qty, "price": price,
                "note": f"{t.note} {revolut_crypto.NET}"}}
            for t, qty, price in net.values()
        ]
        if not ops or len(fix) + len(ops) > edits.MAX_OPS:
            continue
        if edits._plan(rows, ops).problems:
            continue
        fix += ops
        removed[ticker] = sum(t.quantity - q for t, q, _p in net.values())
        fees += sum(t.fee for t, _q, _p in net.values())
        if emptied:
            closed.append(ticker)
    if not fix:
        return []
    return [
        Finding(
            kind="fee_in_coins",
            # The coin a reader is likeliest to be looking at: one that shows
            # a holding nobody has.
            ticker=(closed or list(removed))[0],
            ids=tuple(sorted(op["id"] for op in fix)),
            fix=fix,
            detail={"coins": removed, "closed": closed, "buys": len(fix),
                    "fees": round(fees, 2)},
            weight=fees,
            cause="fee",
        )
    ]


_REVOLUT_CRYPTO = "revolut crypto"


def _fee_coins(tx: Transaction) -> float:
    """The coins a buy's fee took, at the price it was booked at."""
    return tx.fee / tx.price


def _less(tx: Transaction, coins: float) -> float:
    """`tx`'s quantity without `coins`, to the decimals the broker printed."""
    digits = repr(tx.quantity).partition(".")[2]
    places = len(digits) if "e" not in digits else 10
    return round(tx.quantity - coins, max(places, 4))


def _settle(
    upto: list[Transaction],
    net: dict[int, tuple[Transaction, float, float]],
    last: Transaction,
) -> None:
    """Leave exactly nothing after the sale that emptied the position.

    Rounding each buy to its printed decimals, then subtracting sales in
    float, can leave a few billionths — one ulp of a 44-million-coin holding
    is 7e-9, and every replay counts more than 1e-9 as still held. Whatever
    is left comes off the last buy."""
    held = 0.0
    for tx in upto:
        qty = net[tx.id][1] if tx.id in net else tx.quantity
        if tx.action in ("buy", "transfer_in"):
            held += qty
        elif tx.action in ("sell", "transfer_out"):
            held -= qty
    if held > 0:
        t, qty, price = net[last.id or 0]
        net[last.id or 0] = (t, qty - held, price)
