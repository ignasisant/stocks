"""A statement held to its own totals.

A crypto statement prints, beside its rows, what each coin opened and closed
at and how much of it came in and went out. That is the one check that needs
nobody's opinion: rows read right add up to it, and a movement read as what it
is not (coins put into staking booked as bought) misses it by exactly those
coins. `gap` is that check; the search in `crypto_map` uses it to put a
misread type right, and `validate` to warn about what is still off.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from stocks.portfolio.ledger import Transaction

# Of the coins that moved, what cents cut off the fees can leave unexplained.
# A fee is some 1% of a trade, so one booked on the wrong side still shows.
SLACK = 2e-4

_IN = ("buy", "transfer_in")
_OUT = ("sell", "transfer_out")


@dataclass(frozen=True)
class Stated:
    """What a statement prints about one coin. None where it prints nothing."""

    opening: float | None = None
    closing: float | None = None
    received: float | None = None
    spent: float | None = None

    @property
    def net(self) -> float | None:
        """How much the statement says the holding changed over its period.

        What came in less what went out, before the two balances: a Revolut
        statement printed an opening balance of 0 for a coin worth nothing that
        it then sold, and only its movements were right.
        """
        if self.received is not None and self.spent is not None:
            return self.received - self.spent
        if self.opening is not None and self.closing is not None:
            return self.closing - self.opening
        return None


def off(moved: float, stated: float, volume: float) -> bool:
    """Whether rows adding up to `moved` miss `stated`, `volume` coins having
    changed hands in all."""
    return abs(moved - stated) > max(SLACK * volume, 1e-8)


def movements(txs: Iterable[Transaction]) -> dict[str, tuple[float, float]]:
    """ticker -> (net change, coins moved either way) of the rows."""
    out: dict[str, tuple[float, float]] = {}
    for t in txs:
        sign = 1 if t.action in _IN else -1 if t.action in _OUT else 0
        if sign:
            net, volume = out.get(t.ticker, (0.0, 0.0))
            out[t.ticker] = (net + sign * t.quantity, volume + t.quantity)
    return out


def gaps(txs: Iterable[Transaction], stated: Mapping[str, float],
         unpriced: Mapping[str, float] | None = None,
         ) -> dict[str, tuple[float, float]]:
    """ticker -> (stated change, what the rows add up to), where they differ.

    `unpriced` coins were read and left out for want of a price: they count
    towards the reading being right.
    """
    have = movements(txs)
    out = {}
    for ticker, want in stated.items():
        net, volume = have.get(ticker, (0.0, 0.0))
        extra = (unpriced or {}).get(ticker, 0.0)
        net, volume = net + extra, volume + abs(extra)
        if off(net, want, max(volume, abs(want))):
            out[ticker] = (want, net)
    return out
