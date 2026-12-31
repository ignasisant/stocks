"""One company under the two tickers its broker gave it in two statements.

When a company changes its ticker, the broker's next export prints the whole
history under the new one. Every check that keys a trade by its ticker then
reads the old trades as new, and a loss already booked is booked again.

No file says that a ticker changed, so the trades have to: the same day, side,
share count, price, currency and fee under another name. Round figures agree by
chance (ten shares at 100 in two companies), so only a buy or a sale whose share
count runs past two decimals is evidence (`proves`). Coins are never read this
way: two dollar stablecoins bought with the same money do agree on all of it.

It stays a likelihood. The importer flags the rows and the doctor offers an
edit; nothing here changes a book.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable

from stocks.data.crypto import is_crypto
from stocks.portfolio.ledger import Transaction


def twin_key(t: Transaction) -> tuple:
    """Everything a statement prints about a movement except its ticker. A
    dividend goes by the cash that arrived: one reader books it net, another as
    gross less the tax (`validate._dupe_key`)."""
    paid = t.action == "dividend"
    return (
        t.date,
        t.action,
        round(t.quantity, 6),
        round(t.price - t.fee if paid else t.price, 4),
        t.currency,
        0.0 if paid else round(t.fee, 2),
    )


def proves(t: Transaction) -> bool:
    """Whether finding `t` under another ticker says the two are one company."""
    return (
        t.action in ("buy", "sell")
        and t.price > 0
        and round(t.quantity, 6) != round(t.quantity, 2)
        and not is_crypto(t.ticker)
    )


def renamed(rows: Iterable[Transaction], booked: Iterable[Transaction]) -> dict[str, str]:
    """ticker in `rows` -> the ticker the book has the same trades under.

    A ticker the rows still use is no old name: a broker that prints both is
    talking about two companies.
    """
    rows = list(rows)
    current = {t.ticker for t in rows}
    under: dict[tuple, set[str]] = defaultdict(set)
    for t in booked:
        if proves(t) and t.ticker not in current:
            under[twin_key(t)].add(t.ticker)
    votes: dict[str, Counter[str]] = defaultdict(Counter)
    for t in rows:
        if proves(t):
            votes[t.ticker].update(sorted(under.get(twin_key(t), ())))
    return {new: seen.most_common(1)[0][0] for new, seen in votes.items() if seen}
