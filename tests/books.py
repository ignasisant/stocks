"""A catalog of portfolio archetypes, each with its truth written by hand.

Every other test builds its own two-row ledger for the one thing it checks.
That leaves the shapes real accounts arrive in — a book moved from DEGIRO to
IBKR, a Spanish fund book with a traspaso, a merger, a delisted name — tested
by whichever module happened to need them, and never all together through the
pages a person actually opens. This is the one place they live:
`tests/test_books.py` runs each through every API route.

The truth beside each book is worked out by hand from its rows, never by the
engine under test: shares and cost per open name, the realized result per tax
year, the names with no price, the inconsistencies the book is expected to
log. A figure the engine computes is checked against it, not copied into it.

Conventions every truth below follows:

* FX is the flat table in `tests/conftest.py` (`_FX_PER_EUR`): one euro buys
  1.10 USD, 0.85 GBP, 0.95 CHF, on every day. So 1 USD = 1/1.10 EUR, and a
  CHF amount is `x / 0.95 * 1.10` in USD.
* A price is the flat close the fake download serves for the name, in its
  listing currency, from before the book's first day to today.
* Cost includes the buy's fee; a sale's proceeds are net of its fee; lots
  match first in, first out (the app's default outside the UK).
* Dates are fixed and in the past, so no book ages into another tax year.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from stocks.portfolio.ledger import Transaction

USD = 1.10  # per EUR
GBP = 0.85
CHF = 0.95


def tx(day: str, ticker: str, action: str, qty: float, price: float,
       ccy: str = "EUR", fee: float = 0.0, note: str = "") -> Transaction:
    return Transaction(day, ticker, action, qty, price, ccy, fee, note)


@dataclass(frozen=True)
class Held:
    """An open position as the reader should see it, in the book's base."""

    shares: float
    cost: float


@dataclass(frozen=True)
class Book:
    name: str
    about: str
    rows: tuple[Transaction, ...]
    # Last close per name in its listing currency. A held name missing here
    # has no price series anywhere (delisted, never listed on Yahoo).
    prices: dict[str, float]
    held: dict[str, Held]
    currency: str = "EUR"
    residence: str = "ES"
    # The jurisdiction's realized result per tax year, gains minus losses, in
    # the jurisdiction's currency. Years with no sale are absent.
    realized: dict[str, float] = field(default_factory=dict)
    # Dividends booked per year, gross, in the jurisdiction's currency.
    dividends: dict[str, float] = field(default_factory=dict)
    # Held names with no price: the summary carries them at cost, says so.
    unpriced: frozenset[str] = frozenset()
    # Every name the value path walked at cost at some point, held today or
    # not: the unpriced, plus a name with no closes that has since left.
    at_cost: frozenset[str] = frozenset()
    # `data.inconsistency` lines the book is expected to log, as (kind,
    # ticker, open) — `open` only where the kind carries it, else None. A
    # clean book logs none.
    logs: frozenset[tuple[str, str, bool | None]] = frozenset()
    # A second residence the book's tax is also read under, with its own
    # realized result: where the answer depends on the country.
    elsewhere: tuple[str, dict[str, float]] | None = None

    @property
    def value(self) -> float:
        """Market value of the priced open names, in the base."""
        return sum(h.shares * self.prices[t] * to_base(self.ccy(t), self.currency)
                   for t, h in self.held.items() if t not in self.unpriced)

    def ccy(self, ticker: str) -> str:
        return next(r.currency for r in self.rows if r.ticker == ticker)


def to_base(ccy: str, base: str) -> float:
    """What one unit of `ccy` is worth in `base`, at the conftest rates."""
    per_eur = {"EUR": 1.0, "USD": USD, "GBP": GBP, "CHF": CHF}
    return per_eur[base] / per_eur[ccy]


# ------------------------------------------------------------------ the books

EMPTY = Book(
    name="empty",
    about="A new account: signed in, nothing imported yet.",
    rows=(),
    prices={},
    held={},
)

US_DIVIDENDS = Book(
    name="us_dividends",
    about="US shares in USD, a euro reader in Spain: dividends withheld, a "
          "partial sale.",
    rows=(
        tx("2023-01-03", "AAPL", "buy", 10, 120.0, "USD", 1.0, "ibkr"),
        tx("2023-02-01", "MSFT", "buy", 5, 250.0, "USD", 1.0, "ibkr"),
        # dividend: price is the gross total, fee the tax withheld
        tx("2023-05-15", "AAPL", "dividend", 10, 2.40, "USD", 0.36, "ibkr"),
        tx("2023-06-08", "MSFT", "dividend", 5, 3.40, "USD", 0.51, "ibkr"),
        tx("2024-03-01", "AAPL", "sell", 4, 180.0, "USD", 1.0, "ibkr"),
    ),
    prices={"AAPL": 200.0, "MSFT": 400.0},
    held={
        "AAPL": Held(6, 1201 * 0.6 / USD),
        "MSFT": Held(5, 1251 / USD),
    },
    # 4 sold at 180 less 1 fee = 719 USD, against 4/10 of 1201 = 480.4 USD
    realized={"2024": (719 - 480.4) / USD},
    dividends={"2023": (2.40 + 3.40) / USD},
)

MULTI_CURRENCY = Book(
    name="multi_currency",
    about="A dollar reader holding euro, franc and pound listings.",
    currency="USD",
    residence="US",
    rows=(
        tx("2023-01-10", "SAN.MC", "buy", 200, 4.00, "EUR", 2.0, "ibkr"),
        tx("2023-02-10", "NESN.SW", "buy", 10, 100.0, "CHF", 5.0, "ibkr"),
        tx("2023-03-10", "ULVR.L", "buy", 20, 40.0, "GBP", 3.0, "ibkr"),
        tx("2024-06-03", "SAN.MC", "sell", 100, 5.00, "EUR", 2.0, "ibkr"),
    ),
    prices={"SAN.MC": 6.0, "NESN.SW": 90.0, "ULVR.L": 45.0},
    held={
        "SAN.MC": Held(100, 401 * USD),
        "NESN.SW": Held(10, 1005 / CHF * USD),
        "ULVR.L": Held(20, 803 / GBP * USD),
    },
    # 100 sold at 5 less 2 = 498 EUR against half of 802 = 401 EUR
    realized={"2024": (498 - 401) * USD},
)

ES_FUNDS_TRASPASO = Book(
    name="es_funds_traspaso",
    about="Spanish index funds, one moved whole into another by traspaso.",
    rows=(
        tx("2020-01-10", "0P0000AAAA", "buy", 100, 10.0, "EUR", 0.0, "myinvestor"),
        tx("2021-01-11", "0P0000AAAA", "buy", 50, 12.0, "EUR", 0.0, "myinvestor"),
        tx("2024-02-01", "0P0000AAAA", "sell", 150, 14.0, "EUR", 0.0,
           "myinvestor #traspaso:1"),
        tx("2024-02-05", "0P0000BBBB", "buy", 210, 10.0, "EUR", 0.0,
           "myinvestor #traspaso:1"),
        tx("2024-09-02", "0P0000CCCC", "buy", 40, 25.0, "EUR", 0.0, "myinvestor"),
    ),
    prices={"0P0000AAAA": 15.0, "0P0000BBBB": 11.0, "0P0000CCCC": 24.0},
    held={
        # The ledger keeps both legs as written: the money view carries the
        # new fund at what it took. Only Spain's tax defers the gain.
        "0P0000BBBB": Held(210, 2100),
        "0P0000CCCC": Held(40, 1000),
    },
    realized={},  # deferred: art. 94.1.a LIRPF
    # Anywhere else the redemption is a sale: 2100 against 1000 + 600, and
    # Portugal leaves out 10% of what was held for more than two years.
    elsewhere=("PT", {"2024": 450.0}),
)

MULTI_BROKER = Book(
    name="multi_broker",
    about="ASML moved from DEGIRO (booked by ISIN) to IBKR (by symbol), plus "
          "a name that arrived from a broker never imported.",
    rows=(
        tx("2022-03-01", "NL0010273215", "buy", 10, 600.0, "EUR", 2.0, "degiro"),
        tx("2024-08-06", "NL0010273215", "transfer_out", 10, 700.0, "EUR", 0.0,
           "degiro"),
        tx("2024-08-20", "ASML.AS", "transfer_in", 10, 600.2, "EUR", 0.0,
           "ibkr NL0010273215"),
        tx("2024-10-01", "ASML.AS", "buy", 5, 640.0, "EUR", 3.0, "ibkr"),
        tx("2024-08-20", "VOW3.DE", "transfer_in", 4, 120.0, "EUR", 0.0, "ibkr"),
    ),
    prices={"ASML.AS": 650.0, "VOW3.DE": 100.0},
    held={
        # one position, not two: the move is no sale and no new cost
        "ASML.AS": Held(15, 6002 + 3203),
        # an unmatched arrival opens at the basis the statement reports
        "VOW3.DE": Held(4, 480),
    },
)

CRYPTO = Book(
    name="crypto",
    about="Coins bought as euro pairs, one partly sold.",
    rows=(
        tx("2023-03-01", "BTC-EUR", "buy", 0.5, 30000.0, "EUR", 15.0, "kraken"),
        tx("2023-04-03", "ETH-EUR", "buy", 2, 1500.0, "EUR", 3.0, "kraken"),
        tx("2024-11-01", "BTC-EUR", "sell", 0.2, 60000.0, "EUR", 12.0, "kraken"),
    ),
    prices={"BTC-EUR": 80000.0, "ETH-EUR": 3000.0},
    held={
        "BTC-EUR": Held(0.3, 15015 * 0.6),
        "ETH-EUR": Held(2, 3003),
    },
    # 0.2 sold for 12000 less 12, against 0.4 of 15015
    realized={"2024": 11988 - 6006},
)

SPLITS_MERGER = Book(
    name="splits_merger",
    about="A 10:1 split, a 1:10 reverse split, and CTRA absorbed by DVN at "
          "0.70 of a share each.",
    rows=(
        tx("2023-05-01", "NVDA", "buy", 10, 400.0, "USD", 0.0, "ibkr"),
        tx("2024-06-10", "NVDA", "split", 10, 0.0, "USD"),
        tx("2024-01-02", "SIRI", "buy", 1000, 3.0, "USD", 0.0, "ibkr"),
        tx("2024-09-10", "SIRI", "split", 0.1, 0.0, "USD"),
        tx("2024-01-02", "CTRA", "buy", 100, 25.0, "USD", 0.0, "ibkr"),
        tx("2026-05-07", "CTRA", "merger_out", 0.70, 0.0, "USD"),
        tx("2026-05-07", "DVN", "merger_in", 0.70, 0.0, "USD"),
    ),
    prices={"NVDA": 150.0, "SIRI": 25.0, "DVN": 40.0},
    held={
        "NVDA": Held(100, 4000 / USD),
        "SIRI": Held(100, 3000 / USD),
        # the acquirer's shares carry the absorbed holding's cost
        "DVN": Held(70, 2500 / USD),
    },
    # CTRA has no closes (delisted on the merger): the replay walks it at cost
    # while it was held, and says so — but it is no longer held.
    at_cost=frozenset({"CTRA"}),
    logs=frozenset({("unpriced_held", "CTRA", False)}),
)

FREE_SHARES = Book(
    name="free_shares",
    about="A Spanish scrip dividend taken in shares, then part of the holding "
          "sold.",
    rows=(
        tx("2020-03-02", "IBE.MC", "buy", 100, 10.0, "EUR", 0.0, "degiro"),
        tx("2022-03-01", "IBE.MC", "buy", 50, 12.0, "EUR", 0.0, "degiro"),
        tx("2023-07-03", "IBE.MC", "buy", 15, 0.0, "EUR", 0.0, "degiro"),
        tx("2024-05-02", "IBE.MC", "sell", 55, 13.0, "EUR", 0.0, "degiro"),
    ),
    prices={"IBE.MC": 14.0},
    # The 15 new shares spread over the 150 held: 110 of 2020 on 1000, 55 of
    # 2022 on 600. The sale takes 55 of 2020's, at 500.
    held={"IBE.MC": Held(110, 500 + 600)},
    realized={"2024": 55 * 13 - 500},
)

DELISTED = Book(
    name="delisted",
    about="Names still held that no longer price anywhere — one bought, one "
          "that arrived from a broker never imported — beside one that does.",
    rows=(
        tx("2023-01-10", "SAN.MC", "buy", 100, 4.0, "EUR", 0.0, "revolut"),
        tx("2023-02-01", "WOLF", "buy", 50, 20.0, "USD", 0.0, "revolut"),
        tx("2023-03-01", "SIVB", "transfer_in", 10, 300.0, "USD", 0.0, "ibkr"),
    ),
    prices={"SAN.MC": 6.0},
    held={
        "SAN.MC": Held(100, 400),
        "WOLF": Held(50, 1000 / USD),
        "SIVB": Held(10, 3000 / USD),
    },
    unpriced=frozenset({"WOLF", "SIVB"}),
    at_cost=frozenset({"WOLF", "SIVB"}),
    logs=frozenset({("unpriced_held", "WOLF", True),
                    ("unpriced_held", "SIVB", True)}),
)

BOOKS = (EMPTY, US_DIVIDENDS, MULTI_CURRENCY, ES_FUNDS_TRASPASO, MULTI_BROKER,
         CRYPTO, SPLITS_MERGER, FREE_SHARES, DELISTED)
