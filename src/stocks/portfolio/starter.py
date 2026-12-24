"""Positions a new account typed from memory, until its statement arrives.

Two or three lines typed by hand open the app, but they are a sketch: one buy
standing for years of them, at an average price. When the statement that holds
the real trades comes in, both cannot stay — every share would count twice.

So a typed row carries a tag (`TAG`, a `#word`, which `fees.broker_of` never
reads as a broker), and a statement that accounts for at least as many shares
of the same company takes its place. A statement that covers less (three
months of an old holding) replaces nothing: dropping the typed row would lose
shares the reader does hold. The rows taken out are kept on the import's
record, so undoing it puts them back.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from stocks.data import fetch
from stocks.portfolio.ledger import Transaction

TAG = "#inicio"

_ADDS = {"buy": 1.0, "transfer_in": 1.0, "sell": -1.0, "transfer_out": -1.0}
# A typed "10" stands for 9.98 fractional shares as well as for 10.
_SLACK = 0.02


def typed(tx: Transaction) -> bool:
    return TAG in tx.note.split()


def _held(rows: Sequence[Transaction]) -> dict[str, float]:
    """Shares each company's rows leave held, splits applied in date order."""
    shares: dict[str, float] = defaultdict(float)
    for tx in sorted(rows, key=lambda t: t.date):
        name = fetch.resolve(tx.ticker)
        if tx.action == "split":
            shares[name] *= tx.quantity or 1.0
        else:
            shares[name] += _ADDS.get(tx.action, 0.0) * tx.quantity
    return shares


def superseded(
    book: Sequence[Transaction], incoming: Sequence[Transaction]
) -> list[Transaction]:
    """The typed rows of `book` the `incoming` statement stands in for."""
    sketch = [t for t in book if typed(t)]
    if not sketch or all(typed(t) for t in incoming):
        return []
    said, now = _held(sketch), _held([t for t in incoming if not typed(t)])
    covered = {n for n, q in said.items() if now.get(n, 0.0) >= q * (1 - _SLACK)}
    return [t for t in sketch if fetch.resolve(t.ticker) in covered]
