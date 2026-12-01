"""Fund switches (traspasos): a fund sold and the money moved into another.

Spain lets a resident move money from one investment fund to another without
paying tax on the way (art. 94.1.a LIRPF): no gain or loss is computed on the
fund given up, and the fund received keeps its cost and its purchase dates.
The gain waits until the money finally leaves the funds. It applies only
between funds dealt at NAV (open-end IIC); an ETF is a listed share for this
and its sale is a sale (art. 94.2.a — exchange-traded funds are left out).

A statement prints a traspaso as a redemption (reembolso) and a later
subscription (suscripción), days apart, with nothing that says the two were
one move. So the app never guesses: the person marks it, by putting the same
`#traspaso:<key>` word in the note of the sale and of the buy (or buys) it
went into — any key, shared by the legs of one switch. The ledger keeps both
rows as the sale and the buy they are, so the value path, the returns, the
cash and every other country's tax read them as before: only Spain's tax
replay (`positions.build(switches=True)`) carries the lots across.

A mark that does not make a clean switch is not one, and the sale realizes
as written: no buy or two sales under one key, a buy dated before its sale,
a leg that is not an open-end fund, or a buy that took materially more or
less than the sale paid out (a switch moves the whole redemption).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from stocks.portfolio.ledger import Transaction

TAG = "#traspaso"
_MARK = re.compile(r"(?:^|\s)#traspaso:(\S+)", re.IGNORECASE)
_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
# How far the buys may stray from what the sale paid out. A switch moves the
# redemption whole; a few tenths go to rounding and, across two currencies,
# to the rate moving while the money is in transit.
TOLERANCE = 0.02

# Why a marked switch is not one: the sentence a plan or a log carries.
REASONS = {
    "no_buy": "no buy carries its mark",
    "no_sale": "no sale carries its mark",
    "two_sales": "more than one sale carries its mark",
    "buy_first": "a buy is dated before the sale",
    "not_fund": "both sides must be investment funds bought at NAV, not ETFs or shares",
    "amount": "the buys do not add up to what the sale paid out",
}


def key(tx: Transaction) -> str | None:
    """The switch `tx` is a leg of, or None."""
    m = _MARK.search(tx.note)
    return m.group(1).lower() if m else None


def eligible(ticker: str) -> bool:
    """Whether `ticker` is an open-end fund, from what is already known.

    A Morningstar NAV line (0P…) is one by construction; otherwise the learned
    quote type, or OpenFIGI's security type for an ISIN. Nothing is fetched,
    and an unknown name is not a fund: its sale realizes, as it would anyway.
    """
    t = ticker.upper()
    if t.startswith("0P"):
        return True
    from stocks.data import funds, openfigi

    if funds.quote_type(t, fetch=False) == "MUTUALFUND":
        return True
    if _ISIN.fullmatch(t):
        sec = openfigi.known(t)
        return bool(sec and sec.open_end)
    return False


@dataclass(frozen=True)
class Switch:
    """One traspaso: the fund sold and the buys its money went into."""

    key: str
    sale: Transaction
    buys: tuple[Transaction, ...]


Amount = Callable[[float, str, str], float]


def _same(amount: float, currency: str, day: str) -> float:
    return amount


def pairs(
    transactions: list[Transaction],
    to_base: Amount | None = None,
    *,
    fund: Callable[[str], bool] | None = None,
) -> tuple[dict[str, Switch], dict[str, str]]:
    """The marked switches that hold, and the reason each other mark fails.

    `to_base` puts the legs on one currency for the amount test. Without one
    they are compared as written when they share a currency, and legs in two
    currencies skip the test (an edit's plan has no rates to hand).
    """
    fund = fund or eligible
    legs: dict[str, list[Transaction]] = defaultdict(list)
    for tx in transactions:
        if tx.action in ("buy", "sell") and (k := key(tx)):
            legs[k].append(tx)
    good: dict[str, Switch] = {}
    bad: dict[str, str] = {}
    for k, rows in legs.items():
        sales = [t for t in rows if t.action == "sell"]
        buys = tuple(sorted((t for t in rows if t.action == "buy"),
                            key=lambda t: (t.date, t.id or 0)))
        if not sales:
            bad[k] = "no_sale"
        elif len(sales) > 1:
            bad[k] = "two_sales"
        elif not buys:
            bad[k] = "no_buy"
        elif any(b.date < sales[0].date for b in buys):
            bad[k] = "buy_first"
        elif not all(fund(t.ticker) for t in rows):
            bad[k] = "not_fund"
        elif to_base is None and len({t.currency for t in rows}) > 1:
            good[k] = Switch(k, sales[0], buys)
        else:
            sale = sales[0]
            conv = to_base or _same
            out = conv(sale.quantity * sale.price - sale.fee, sale.currency, sale.date)
            into = sum(conv(b.quantity * b.price + b.fee, b.currency, b.date)
                       for b in buys)
            if out <= 0 or abs(into - out) > TOLERANCE * out:
                bad[k] = "amount"
            else:
                good[k] = Switch(k, sale, buys)
    return good, bad


def problems(
    before: list[Transaction],
    after: list[Transaction],
    *,
    fund: Callable[[str], bool] | None = None,
) -> list[str]:
    """Why the marks an edit writes or moves would not make a switch.

    Only marks the edit writes or changes: one the book already had broken
    is not this edit's doing, and taking a mark off (or deleting its row) is
    always allowed — the sale then realizes, as written.
    """
    was = {(tx.id, key(tx), tx.action, tx.ticker, tx.date, tx.quantity, tx.price)
           for tx in before if key(tx)}
    now = {(tx.id, key(tx), tx.action, tx.ticker, tx.date, tx.quantity, tx.price)
           for tx in after if key(tx)}
    touched = {k for _, k, *_ in now - was if k}
    if not touched:
        return []
    _, bad = pairs(after, fund=fund)
    return [f"traspaso {k}: {REASONS[bad[k]]}" for k in sorted(touched) if k in bad]
