"""Rounding dust: a sale that sold everything, read as having sold everything.

A broker that sells fractional shares prints rounded quantities. The buy says
1.23456789, the "sell it all" says 1.2345, and the ledger keeps 0.00006789
shares worth ten cents that nobody left on purpose: the position stays open
on the screen, in the count of holdings and in the checks. The mirror case is
the same rounding the other way: a sale a hair larger than what is held, which
the engines refuse as an oversell.

`settle` reads those sales as what they were, at read time and only there. A
ledger row is never rewritten, so the transactions list, the exports and the
duplicate check keep exactly what the broker printed.

A sale is dust when both of these hold:

* the shares in the gap are worth less than one unit of the trade currency at
  the sale's own price (`MAX_VALUE`), and
* they are at most 2% of what was held just before the sale (`MAX_SHARE`).

Both are needed. The value alone would close a deliberate 0.50 first buy and
every penny stock; the share alone would close 2% of a large position, which
is real money. A sale that leaves 5% of the shares, or a whole position worth
half a euro, stays as it was.

A dust sale is read as selling what is held, at the price that keeps the money
received (`quantity * price`) as it was: cash, proceeds and the fee never
change, and the residue's cost simply goes into the realized gain. Only the
quantity and the price per share of that one row move, so every replay that
goes through `transfers.normalize` agrees.

If the broker then books the residue as a sale of its own (some print the
fractional remainder separately), the first sale is read as printed after
all: the residue is sold explicitly and nothing is left to close.
"""

from __future__ import annotations

from dataclasses import replace

from stocks.portfolio import mergers
from stocks.portfolio.ledger import MERGER_IN, MERGER_OUT, Transaction

# Gaps worth less than this, in the major unit of the trade currency, are dust.
MAX_VALUE = 1.0
# And only when they are no more than this share of what was held.
MAX_SHARE = 0.02

# Shares below this are none: the engines' own zero.
_EPS = 1e-9

# Currencies a row can be typed in whose price is a hundredth of the major
# unit (pence, South African cents, agorot): `data.fx.PEGS` knows them as 100.
_MINOR = frozenset({"GBX", "ZAC", "ILA"})


def _is_dust(gap: float, held: float, price: float, currency: str) -> bool:
    """Whether `gap` shares are rounding next to `held`, at `price`."""
    if gap <= _EPS or held <= _EPS or price <= 0:
        return False
    value = gap * price / (100.0 if currency in _MINOR else 1.0)
    return value < MAX_VALUE and gap <= MAX_SHARE * held


def exceeds(tx: Transaction, held: float) -> bool:
    """Whether the sale `tx` asks for more than `held` beyond rounding dust.

    The question an import's oversell check asks (`validate`): a sale a hair
    over the position is no missing buy, so it is not refused.
    """
    over = tx.quantity - held
    return over > _EPS and not _is_dust(over, held, tx.price, tx.currency)


def settle(rows: list[Transaction]) -> list[Transaction]:
    """`rows` with each dust sale read as selling exactly what was held.

    One pass over the rows in replay order, tracking the shares held per
    ticker the way the engines count them (buys and free shares in, sales out,
    a split scales, a merger moves them). The rows go back in their own order;
    the very same list when no sale is dust, which is nearly always.
    Nothing is mutated.
    """
    if not any(t.action == "sell" for t in rows):
        return rows
    held: dict[str, float] = {}
    # ticker -> (the sale just read as total, its row as printed, the shares it
    # left): undone if the next thing the book does is sell that residue.
    closed: dict[str, tuple[Transaction, Transaction, float]] = {}
    read: dict[int, Transaction] = {}
    for tx in sorted(rows, key=lambda t: (t.date, mergers.order(t), t.id or 0)):
        name = tx.ticker
        have = held.get(name, 0.0)
        if tx.action == "sell":
            pending = closed.pop(name, None)
            if pending and tx.quantity <= (1 + MAX_SHARE) * pending[2]:
                # The residue was sold on its own: the first sale was exact.
                _, printed, left = pending
                read.pop(id(printed), None)
                have = left
            sold = _read(tx, have)
            if sold is not tx:
                read[id(tx)] = sold
                closed[name] = (sold, tx, max(have - tx.quantity, 0.0))
                held[name] = 0.0
            else:
                held[name] = have - tx.quantity
            continue
        if tx.action in ("buy", "split", MERGER_OUT, MERGER_IN):
            closed.pop(name, None)
        if tx.action == "buy":
            held[name] = have + tx.quantity
        elif tx.action == "split" and tx.quantity > 0:
            held[name] = have * tx.quantity
        elif tx.action == MERGER_OUT:
            held[name] = 0.0
        elif tx.action == MERGER_IN:
            held[name] = have + tx.quantity
    if not read:
        return rows
    return [read.get(id(t), t) for t in rows]


def _read(tx: Transaction, held: float) -> Transaction:
    """`tx`, or the sale of exactly `held` for the same money when it is dust."""
    if tx.quantity <= 0 or held <= _EPS:
        return tx
    if tx.quantity < held:
        dust = _is_dust(held - tx.quantity, held, tx.price, tx.currency)
    else:
        dust = _is_dust(tx.quantity - held, held, tx.price, tx.currency)
    if not dust or tx.quantity == held:
        return tx
    return replace(tx, quantity=held, price=tx.quantity * tx.price / held)
