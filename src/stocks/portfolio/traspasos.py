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
from datetime import date, timedelta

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
    "unknown_fund": "the app cannot confirm both sides are investment funds bought "
                    "at NAV",
    "amount": "the buys do not add up to what the sale paid out",
}


def key(tx: Transaction) -> str | None:
    """The switch `tx` is a leg of, or None."""
    m = _MARK.search(tx.note)
    return m.group(1).lower() if m else None


def kind(ticker: str, *, fetch: bool = False) -> bool | None:
    """Whether `ticker` is an open-end fund: True, False, or None unknown.

    A Morningstar NAV line (0P…) is one by construction; otherwise the learned
    Yahoo quote type, or OpenFIGI's security type for an ISIN. `fetch` asks
    them when nothing is known yet; without it only what is remembered.
    """
    t = ticker.upper()
    if t.startswith("0P"):
        return True
    from stocks.data import funds, openfigi

    isin = bool(_ISIN.fullmatch(t))
    if qt := funds.quote_type(t, fetch=fetch and not isin):
        return qt.upper() == "MUTUALFUND"
    if isin:
        sec = openfigi.security(t) if fetch else openfigi.known(t)
        if sec:
            return sec.open_end
    return None


def eligible(ticker: str) -> bool:
    """Whether a mark being written may name `ticker`: it must be known for an
    open-end fund, asked for when not remembered. An unknown name is refused
    (the edit says so); a written mark is held to less (`_replay_fund`)."""
    return kind(ticker, fetch=True) is True


def _replay_fund(ticker: str) -> bool:
    # A mark the edit check let through stays a switch on every later replay,
    # whatever the caches have forgotten since: a tax figure must not change
    # because a memo expired. Only a name known NOT to be a fund breaks it.
    return kind(ticker) is not False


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
    fund = fund or _replay_fund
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


# How long after the redemption a subscription can still be its switch: the
# managers take days, rarely more than two weeks, to move the money.
WINDOW_DAYS = 31


def _out(sale: Transaction) -> float:
    return sale.quantity * sale.price - sale.fee


def _into(buy: Transaction) -> float:
    return buy.quantity * buy.price + buy.fee


def find(
    sales: list[Transaction], buys: list[Transaction], day: str | None = None
) -> tuple[Transaction, list[Transaction]] | None:
    """The sale of one fund and the buy of another the person says were a
    switch, or None when the rows hold no such pair.

    The person names both funds (and maybe the day), so this only picks
    which rows: the sale on `day` (else the latest one not already marked),
    and the first unmarked buy after it, inside `WINDOW_DAYS`, that took what
    the sale paid out. Legs in two currencies take the first buy in the
    window: the edit has no rates to compare them, so only Spain's tax
    replay holds them to the money, and a pair off by more than
    `TOLERANCE` there realizes the sale as written.
    """
    open_sales = [t for t in sales if t.action == "sell" and not key(t)
                  and (day is None or t.date == day)]
    for sale in sorted(open_sales, key=lambda t: (t.date, t.id or 0), reverse=True):
        last = (date.fromisoformat(sale.date) + timedelta(days=WINDOW_DAYS)).isoformat()
        near = sorted((t for t in buys if t.action == "buy" and not key(t)
                       and sale.date <= t.date <= last),
                      key=lambda t: (t.date, t.id or 0))
        for buy in near:
            if buy.currency != sale.currency or (
                    abs(_into(buy) - _out(sale)) <= TOLERANCE * _out(sale)):
                return sale, [buy]
    return None


def mark_ops(
    sale: Transaction, buys: list[Transaction], rows: list[Transaction]
) -> list[dict]:
    """The edit that writes one new `#traspaso:<n>` mark on `sale` and `buys`,
    `n` the first number no row in `rows` uses yet."""
    used = {key(t) for t in rows}
    n = next(i for i in range(1, len(used) + 2) if str(i) not in used)
    return [{"op": "update", "id": t.id,
             "fields": {"note": f"{t.note} {TAG}:{n}".strip()}}
            for t in (sale, *buys)]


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
    _, bad = pairs(after, fund=fund or eligible)
    out = []
    for k in sorted(touched):
        why = bad.get(k)
        if why == "not_fund" and fund is None and all(
                kind(t.ticker) is not False for t in after if key(t) == k):
            why = "unknown_fund"
        if why:
            out.append(f"traspaso {k}: {REASONS[why]}")
    return out
