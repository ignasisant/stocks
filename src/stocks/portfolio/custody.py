"""Where the open shares actually sit: FIFO lots split by broker.

`positions.build` replays the ledger per *security*: Spanish law matches
homogeneous securities across custodians (art. 37 LIRPF), so its lots carry no
broker and its numbers are the tax numbers. Custody is a different question —
in a multi-broker book the same ticker can be half at Revolut and half at
ClickTrade, and only that broker's own buys and sells move its side. This
module replays FIFO per (ticker, broker) pair, the broker taken from the
ledger note prefix exactly as the Fees tab reads it (`fees.broker_of`), so the
share counts say where the shares are while each broker's slice keeps a
FIFO-consistent cost basis in the reporting currency.

A sell stamped with a broker that never held the shares (shares transferred in
kind between brokers, a hand-edited note) would otherwise drive that pair
negative: the remainder falls back to the oldest lots of any broker, so the
*share counts* always reconcile with `positions.build`.

The cost basis deliberately does not. The two replays match different lots by
design — `positions.build` takes the oldest lot of any broker, this one takes
the selling broker's own first — so after a sale that crosses brokers the
per-broker basis and the tax basis are different numbers about the same
shares. The broker views are a map of where the shares sit, never a second
opinion on the tax figures.

Transfer legs are the one thing this module reads that `positions.build` does
not. There, a matched pair nets out — moving your own shares is not a disposal
and the security-level replay must not see one. Here it is the entire event:
`transfer_out` lifts the lots off the sending broker and `transfer_in` puts
them down at the receiving one, carrying their basis across, so the share
counts follow the shares. See stocks.portfolio.transfers.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from stocks.data.fx import ToBase, converter, prefetch
from stocks.portfolio import mergers, transfers
from stocks.portfolio.fees import broker_of
from stocks.portfolio.ledger import MERGER_OUT, RETURN_OF_CAPITAL, Transaction
from stocks.portfolio.positions import free, replay_order

# Bucket for an open position no ledger row attributes to a broker. Can only
# happen if the caller mixes frames from different books; kept so allocation
# weights still sum to the whole portfolio instead of quietly dropping a name.
UNKNOWN = "unknown"


@dataclass
class Custody:
    """One ticker's open shares at one broker; cost in the reporting ccy."""

    ticker: str
    broker: str
    quantity: float = 0.0
    cost: float = 0.0


@dataclass
class _Lot:
    broker: str
    quantity: float
    cost: float


def by_position(
    transactions: list[Transaction],
    to_base: ToBase | None = None,
    base: str = "EUR",
) -> dict[str, dict[str, Custody]]:
    """ticker -> broker -> open `Custody`, brokers ordered by share count.

    With no injected converter the ledger's whole FX span is prefetched first,
    the same as `positions.build` (one request per currency, then cache hits).
    """
    if to_base is None:
        prefetch(((t.date, t.currency) for t in transactions), quote=base)
        to_base = converter(base)
    # Same one-label-per-security pass the tax replay runs, or a move between
    # brokers would show the shares at both of them (stocks.portfolio.transfers).
    transactions = mergers.resolve(transfers.relabel(transactions))
    merged = mergers.targets(transactions)
    lots: dict[str, list[_Lot]] = defaultdict(list)
    # Shares that left a broker and have not been claimed by an arrival yet,
    # holding the basis they carried out so the receiving broker inherits it.
    in_flight: dict[str, list[_Lot]] = defaultdict(list)
    for tx in sorted(transactions, key=replay_order):
        if tx.action == "buy" and not _bonus(lots[tx.ticker], tx, to_base):
            cost_native = tx.quantity * tx.price + tx.fee
            lots[tx.ticker].append(
                _Lot(
                    broker=broker_of(tx),
                    quantity=tx.quantity,
                    cost=to_base(cost_native, tx.currency, tx.date),
                )
            )
        elif tx.action == "sell":
            _sell(lots[tx.ticker], broker_of(tx), tx.quantity)
        elif tx.action == transfers.TRANSFER_OUT:
            _sell(lots[tx.ticker], broker_of(tx), tx.quantity, in_flight[tx.ticker])
        elif tx.action == transfers.TRANSFER_IN:
            _arrive(lots[tx.ticker], tx, broker_of(tx), in_flight[tx.ticker], to_base)
        elif tx.action == "split" and tx.quantity > 0:
            # N:1 forward split: every open lot of the ticker scales, at every
            # broker — total cost basis unchanged (same as positions._split).
            # Shares on their way between brokers split too, or the arrival
            # would claim a quarter of them and open the rest as new.
            for lot in (*lots[tx.ticker], *in_flight[tx.ticker]):
                lot.quantity *= tx.quantity
        elif tx.action == RETURN_OF_CAPITAL:
            _return_capital(lots[tx.ticker], to_base(tx.price, tx.currency, tx.date))
        elif tx.action == MERGER_OUT and (m := merged.get((tx.date, tx.ticker.upper()))):
            # Exchanged where they sat: same broker, same basis, new name.
            for lot in lots.pop(m.source, []):
                lot.quantity *= m.ratio
                lots[m.target].append(lot)

    out: dict[str, dict[str, Custody]] = {}
    for ticker, queue in lots.items():
        agg: dict[str, Custody] = {}
        for lot in queue:
            if lot.quantity <= 1e-9:
                continue
            row = agg.setdefault(lot.broker, Custody(ticker, lot.broker))
            row.quantity += lot.quantity
            row.cost += lot.cost
        if agg:
            out[ticker] = dict(
                sorted(agg.items(), key=lambda kv: -kv[1].quantity)
            )
    return out


def _bonus(queue: list[_Lot], tx: Transaction, to_base: ToBase) -> bool:
    """Free shares land where the shares they came from sit, on their cost
    (positions.free). False for any other buy, a plain lot then."""
    if tx.price != 0:
        return False
    here = [lot for lot in queue if lot.broker == broker_of(tx) and lot.quantity > 1e-9]
    held = sum(lot.quantity for lot in here)
    if not free(tx, held):
        return False
    fee = to_base(tx.fee, tx.currency, tx.date) if tx.fee else 0.0
    for lot in here:
        lot.cost += fee * lot.quantity / held
        lot.quantity *= (held + tx.quantity) / held
    return True


def _return_capital(queue: list[_Lot], paid: float) -> None:
    """Every open lot gives up the same basis per share, at every broker,
    none below zero (positions._return_capital, without the excess: what no
    basis absorbs is a tax figure, and those live in positions.build)."""
    shares = sum(lot.quantity for lot in queue)
    if shares <= 1e-9:
        return
    for lot in queue:
        lot.cost = max(0.0, lot.cost - paid * lot.quantity / shares)


def _sell(
    queue: list[_Lot],
    broker: str,
    quantity: float,
    into: list[_Lot] | None = None,
) -> None:
    """FIFO inside the selling broker's own lots; whatever it can't cover
    (a transfer in kind, a mislabelled note) comes off the oldest lots of any
    broker so the ticker's total still matches the tax replay.

    `into` collects what was taken, basis and all — that is a transfer out,
    where the shares are not gone but on their way to another custodian.
    """
    remaining = quantity
    for own_only in (True, False):
        for lot in queue:
            if remaining <= 1e-9:
                return
            if lot.quantity <= 1e-9 or (own_only and lot.broker != broker):
                continue
            take = min(lot.quantity, remaining)
            cost = lot.cost * (take / lot.quantity)
            lot.cost -= cost
            lot.quantity -= take
            remaining -= take
            if into is not None:
                into.append(_Lot(broker=lot.broker, quantity=take, cost=cost))


def _arrive(
    queue: list[_Lot],
    tx: Transaction,
    broker: str,
    in_flight: list[_Lot],
    to_base: ToBase,
) -> None:
    """Shares landing at `broker`, off the in-flight queue where possible.

    Claiming the lots that left another broker is what keeps the cost basis
    whole: the receiving statement reports a basis too, but only for shares
    the book has never seen — before that it is the same money, and running it
    through the arrival price would re-state every transferred position at
    whatever the destination broker rounded its average cost to.
    """
    remaining = tx.quantity
    while remaining > 1e-9 and in_flight:
        lot = in_flight[0]
        take = min(lot.quantity, remaining)
        cost = lot.cost * (take / lot.quantity) if lot.quantity else 0.0
        queue.append(_Lot(broker=broker, quantity=take, cost=cost))
        lot.quantity -= take
        lot.cost -= cost
        remaining -= take
        if lot.quantity <= 1e-9:
            in_flight.pop(0)
    if remaining > 1e-9:
        # An opening balance: nothing left a broker we know of, so the basis
        # the statement reports is the only one there is.
        native = remaining * tx.price + tx.fee
        queue.append(
            _Lot(
                broker=broker,
                quantity=remaining,
                cost=to_base(native, tx.currency, tx.date),
            )
        )


def mix(row: dict[str, Custody]) -> list[tuple[str, float]]:
    """One position's brokers as (broker, share of shares), largest first."""
    total = sum(c.quantity for c in row.values())
    if total <= 0:
        return []
    return [
        (broker, c.quantity / total)
        for broker, c in sorted(row.items(), key=lambda kv: -kv[1].quantity)
    ]


def broker_weights(
    custody: dict[str, dict[str, Custody]], weights: dict[str, float]
) -> dict[str, float]:
    """Portfolio weights regrouped by broker.

    `weights` is per-ticker (market value, see
    `analysis.portfolio.market_value_weights`); each one is split across
    that ticker's brokers in proportion to the shares they hold, because a
    broker's share of the *value* of one holding is its share of its shares.
    """
    out = {
        broker: sum(parts.values())
        for broker, parts in broker_parts(custody, weights).items()
    }
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def broker_parts(
    custody: dict[str, dict[str, Custody]], amounts: dict[str, float]
) -> dict[str, dict[str, float]]:
    """`broker_weights` before the sum: each broker's amount, by ticker.

    Linear in `amounts` like `analysis.portfolio.allocation_parts`, so it
    splits a market value or a cost basis as readily as a weight.
    """
    out: dict[str, dict[str, float]] = defaultdict(dict)
    for ticker, amount in amounts.items():
        parts = mix(custody.get(ticker, {})) or [(UNKNOWN, 1.0)]
        for broker, share in parts:
            out[broker][ticker] = out[broker].get(ticker, 0.0) + amount * share
    return dict(out)
