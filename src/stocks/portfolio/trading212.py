"""Parse a Trading 212 transaction-export CSV into ledger Transactions.

Trading 212's export (web app → History → Export) is a flat CSV, one row per
event, with a stable English header. This parser is deliberately strict: it
refuses the whole file unless every distinctive Trading 212 column is present
(`Action`, `Time`, `ISIN`, `Ticker`, `No. of shares`, `Price / share`), so a
statement from another broker can never be half-imported by accident.

Shape notes this parser absorbs:

* `Price / share` is quoted in the instrument currency
  (`Currency (Price / share)`) while `Total` is in the account currency.
  Trades are recorded in the *instrument* currency — the ledger stores native
  amounts and converts to EUR at the trade date downstream (stocks.data.fx).
* London lines are quoted in pence (`GBX`): booked in pounds, a hundredth of
  the printed figure.
* `Total` is `No. of shares` × `Price / share` over `Exchange rate`. A trade
  where that does not hold was read under the wrong currency or column, and is
  left out with the reason (`statement.check_consistency`).
* `ID` is one per movement, so two equal fills with two IDs are two trades.
* Trading 212 charges no commission, but a trade can carry charges in columns
  of their own: UK stamp duty, the French transaction tax, the FINRA fee and
  the currency-conversion fee. They are printed in the account currency and
  become the trade's `fee` in the instrument's, at the row's own rate
  (`_charges`): they are part of what the shares cost.
* Dividends: gross = shares × per-share amount in the instrument currency,
  and the withholding-tax column becomes the fee — the convention the Spanish
  double-tax credit reads (see revolut.py) — when it is reported in that same
  currency. If the per-share fields are blank the row falls back to the
  account-currency `Total` with fee 0.
* "Dividend (Return of capital)" and its "non us" twin are read the same way
  but book as a return of capital: no income, a lower cost on the position
  (see positions.build).
* Deposits, withdrawals, card payments and cashback, interest, currency
  conversions and result adjustments are skipped with a reason, never silently
  dropped.
* A split is two rows of one moment: "Stock split close" takes the old shares
  out and "Stock split open" puts the new ones in, so the ratio is one over
  the other. Any other split row keeps the shared skipped-entry shape, for
  validate.resolve_splits to derive the ratio.

Nothing here writes to the ledger; the Import page previews and commits.
"""

from __future__ import annotations

import re

from stocks.data.listing import quote_unit
from stocks.portfolio import statement
from stocks.portfolio.ledger import RETURN_OF_CAPITAL, Transaction
from stocks.portfolio.statement import (
    CsvFormat,
    ParseResult,
    Row,
    check_consistency,
    is_date,
    is_isin,
    parse_date,
)

# Logical key -> exact Trading 212 header, lowercased (matching is
# case-insensitive, and blind to a timezone: their December 2026 exports
# renamed `Time` to `Time (UTC)`).
_COLS = {
    "action": ("action",),
    "time": ("time",),
    "isin": ("isin",),
    "ticker": ("ticker",),
    "name": ("name",),
    "shares": ("no. of shares",),
    "price": ("price / share",),
    "price_ccy": ("currency (price / share)",),
    "total": ("total",),
    "total_ccy": ("currency (total)",),
    "rate": ("exchange rate",),
    "id": ("id",),
    "wht": ("withholding tax",),
    "wht_ccy": ("currency (withholding tax)",),
}

# Every one of these must be present or the file is not a Trading 212 export.
_REQUIRED = ("action", "time", "isin", "ticker", "shares", "price")


def _map_action(rtype: str) -> str | None:
    """Trading 212 `Action` string to a ledger action; None means skip."""
    t = rtype.lower()
    if t.endswith("buy"):  # Market buy / Limit buy / Stop buy
        return "buy"
    if t.endswith("sell"):
        return "sell"
    if "return of capital" in t:  # Dividend (Return of capital[ non us])
        return RETURN_OF_CAPITAL
    if t.startswith("dividend"):  # Dividend (Ordinary), (…US corporations), …
        return "dividend"
    return None


def _skip_reason(rtype: str) -> str:
    t = rtype.lower()
    if "split" in t:
        return "stock split — ratio derived at validation, or add manually"
    # The Trading 212 card spends the same cash: "Card debit", "Card credit",
    # "Spending cashback".
    if ("deposit" in t or "withdrawal" in t or "cashback" in t
            or t.startswith("card ")):
        return "cash movement — not position-affecting"
    if "interest" in t:
        return "interest — cash credit, not position-affecting"
    if "currency conversion" in t:
        return "currency conversion — not position-affecting"
    if "adjustment" in t:
        return "result adjustment — review manually"
    return "unrecognised type — not imported"


def _audit(row: Row) -> dict:
    """Same shape as revolut's skipped entries — validate.resolve_splits and
    the preview table read these fields."""
    return {
        "date": row.text("time"),
        "ticker": row.upper("ticker"),
        "quantity": row.money("shares"),
        "amount": row.money("total"),
        "currency": row.upper("total_ccy"),
        "broker": "trading212",
    }


def _build_tx(row: Row, action: str) -> Transaction:
    date = parse_date(row.text("time"))
    ticker = row.text("ticker")
    if not ticker:
        raise ValueError("missing ticker")

    if action in ("dividend", RETURN_OF_CAPITAL):
        return _build_dividend(row, date, ticker, action)

    qty = row.money("shares")
    currency, unit = quote_unit(
        row.text("price_ccy") or row.text("total_ccy") or "USD"
    )
    price = round(row.money("price") * unit, 10)
    if qty <= 0:
        raise ValueError(f"{action} row has no quantity")
    if price <= 0:
        raise ValueError(f"{action} row has no per-share price")
    if not row.text("price_ccy") and row.money("rate") not in (0, 1):
        # Converted, so the price is not in the total's currency, and nothing
        # says which one it is in.
        raise ValueError(f"{action} row does not say its price's currency")
    _check_total(row, action, ticker, qty, currency)
    return Transaction(
        date=date,
        ticker=ticker,
        action=action,
        quantity=qty,
        price=price,
        currency=currency or "USD",
        fee=_charges(row, currency, unit),
        note="trading212",
        ref=row.text("id"),
    )


# What a trade was charged on top of its price: taxes of the venue (UK stamp
# duty, the French transaction tax), the regulator's fee on a US sale and
# Trading 212's own currency conversion. Each has its own column.
_CHARGES = (
    "stamp duty reserve tax", "stamp duty", "currency conversion fee",
    "french transaction tax", "finra fee", "transaction fee",
)
# "Stamp duty reserve tax (EUR)": the 2023 layout names the currency in the
# header; the later one gives it a column, "Currency (Stamp duty reserve tax)".
_IN_HEADER = re.compile(r"^(.*?)\s*\(([a-z]{3})\)$")


def _charges(row: Row, currency: str | None, unit: float) -> float:
    """The row's charges, in the currency the trade is booked in.

    They are printed in the account's currency and the trade in the
    instrument's, so each is brought over at the row's own `Exchange rate`
    (printed price over rate is the account's money, so a charge times the
    rate is the price's). One that cannot be brought over — no rate, or a
    third currency — is left out, as all of them were before.
    """
    total_ccy, total_unit = quote_unit(row.text("total_ccy"))
    rate = row.money("rate")
    fee = 0.0
    for header, cell in row.raw.items():
        name = (header or "").strip().lower()
        in_header = _IN_HEADER.match(name)
        printed = in_header.group(2) if in_header else ""
        if in_header:
            name = in_header.group(1)
        if name not in _CHARGES:
            continue
        amount = abs(statement.money(cell))
        if not amount:
            continue
        stated = printed or _cell(row, f"currency ({name})") or row.text("total_ccy")
        ccy, scale = quote_unit(stated)
        if ccy == currency:
            fee += amount * scale
        elif ccy == total_ccy and rate > 0:
            fee += amount * scale / total_unit * rate * unit
    return round(fee, 6)


def _cell(row: Row, header: str) -> str:
    for name, cell in row.raw.items():
        if (name or "").strip().lower() == header:
            return (cell or "").strip()
    return ""


def _check_total(row: Row, action: str, ticker: str, qty: float,
                 currency: str | None) -> None:
    """Raise when the trade's shares × price is not its total."""
    total_ccy, total_unit = quote_unit(row.text("total_ccy"))
    rate = row.money("rate")
    if total_ccy == currency:
        rate = total_unit / quote_unit(row.text("price_ccy"))[1]
    elif rate <= 0:
        return  # two currencies and no rate between them: nothing to check
    check_consistency(action, qty, row.money("price") / rate, row.money("total"),
                      ticker)


def _build_dividend(row: Row, date: str, ticker: str, action: str) -> Transaction:
    qty = row.money("shares")
    inst_ccy, unit = quote_unit(row.text("price_ccy"))
    per_share = row.money("price") * unit
    wht_ccy, wht_unit = quote_unit(row.text("wht_ccy"))
    wht = round(row.money("wht") * wht_unit, 10)

    if qty > 0 and per_share > 0 and inst_ccy:
        # Gross in the instrument currency; withholding as fee when it is
        # reported in that same currency (else it would mix currencies).
        return Transaction(
            date=date,
            ticker=ticker,
            action=action,
            price=round(qty * per_share, 4),
            currency=inst_ccy,
            fee=wht if wht > 0 and wht_ccy == inst_ccy else 0.0,
            note="trading212",
            ref=row.text("id"),
        )

    total = row.money("total")
    total_ccy = row.text("total_ccy") or "USD"
    if total <= 0:
        raise ValueError(f"{action} amount {total} is not positive")
    return Transaction(
        date=date,
        ticker=ticker,
        action=action,
        price=total,
        currency=total_ccy,
        fee=wht if wht > 0 and wht_ccy == total_ccy.upper() else 0.0,
        note="trading212",
        ref=row.text("id"),
    )


FORMAT = CsvFormat(
    columns=_COLS,
    type_key="action",
    action_of=_map_action,
    skip_reason=_skip_reason,
    build=lambda row, action: _build_tx(row, action),
    audit=_audit,
    required=_REQUIRED,
    refusal="not a Trading 212 export — missing column(s): ",
    blank_when_empty=("action", "time"),
    looks={
        "action": lambda cell: (_map_action(cell) is not None
                                or not _skip_reason(cell).startswith("unrecognised")),
        "time": is_date,
        "isin": is_isin,
    },
)


def parse_csv(text: str) -> ParseResult:
    """Parse Trading 212 export CSV text into a ParseResult (no side effects)."""
    return _pair_splits(statement.parse_csv(text, FORMAT))


def _pair_splits(result: ParseResult) -> ParseResult:
    """Book each "Stock split close" / "open" pair as one split."""
    closed: dict[tuple[str, str], dict] = {}
    opened: dict[tuple[str, str], dict] = {}
    for entry in result.skipped:
        side = {"stock split close": closed, "stock split open": opened}.get(
            str(entry.get("type") or "").strip().lower()
        )
        if side is not None and entry.get("ticker") and entry.get("quantity"):
            side[entry["ticker"], entry["date"]] = entry
    paired = []
    for key in closed.keys() & opened.keys():
        old, new = closed[key], opened[key]
        result.transactions.append(Transaction(
            date=parse_date(old["date"]),
            ticker=old["ticker"],
            action="split",
            # Magnitudes: the close row may print the shares it takes out
            # as a negative, and a ratio below zero is no split at all.
            quantity=round(abs(new["quantity"]) / abs(old["quantity"]), 6),
            note="trading212",
        ))
        paired += [id(old), id(new)]
    result.skipped = [e for e in result.skipped if id(e) not in paired]
    return result
