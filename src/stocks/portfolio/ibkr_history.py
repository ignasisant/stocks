"""Parse IBKR's "Transaction History" report (Performance & Reports → Transaction
History → CSV) into Transactions.

It is not the activity statement: one flat ``Transaction History`` section,
one row per cash event, every amount in the account's base currency. The
statement skeleton around it (``Statement`` / ``Summary`` sections) is the
same, which is why `ibkr.parse_csv` hands the file here.

* ``Buy`` / ``Sell`` — a trade. The price is per share in ``Price Currency``;
  ``Commission`` is in the base currency, so it is converted back to the
  trade's currency through the row's own gross (gross ÷ quantity × price), the
  only rate that is exact for that fill.
* ``Dividend`` — the ticker is the row's symbol; the amount is gross, in the
  base currency (the description names the currency of the *per-share* rate,
  which is not what was paid).
* ``Foreign Tax Withholding`` — folded into the dividend it taxed under the
  same rule as the activity statement (`ibkr._pair_withholding`).
* ``Other Fee`` (an ADR custody fee) — a standalone fee row.
* ``Deposit`` / ``Withdrawal`` / ``Credit Interest`` / ``Adjustment`` — listed
  as skipped: the ledger holds positions, not the cash account.
* ``Forex Trade Component`` — dropped without comment: IBKR prints every
  currency conversion as several of these rows, none of them an event in a
  position, and booking them as fees (what a free-form reader does) invents
  costs out of exchange rates.
"""

from __future__ import annotations

import csv
import io

from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult, parse_date
from stocks.portfolio.statement import money as _money

SECTION = "transaction history"

_COLUMNS = {
    "date": "date",
    "description": "description",
    "type": "transaction type",
    "symbol": "symbol",
    "quantity": "quantity",
    "price": "price",
    "currency": "price currency",
    "gross": "gross amount",
    "commission": "commission",
    "net": "net amount",
}
_REQUIRED = ("date", "type", "symbol", "quantity", "price")

_BASE_NAMES = ("divisa base", "base currency")

_NOT_POSITIONS = {
    "deposit": "deposit — cash into the account, not a position move",
    "withdrawal": "withdrawal — cash out of the account, not a position move",
    "credit interest": "interest on the cash balance — not a position move",
    "adjustment": "adjustment — a cash-account correction, not a position move",
}


def money(value: str) -> float:
    """A number as IBKR prints it — tiny amounts come in scientific notation
    ("-1.30E-05"), which `statement.money` would read as -1.30-05."""
    try:
        return float(value.strip())
    except ValueError:
        return _money(value)


def is_history(text: str) -> bool:
    """True when the file's own sections name a Transaction History."""
    return any(
        line.split(",", 2)[0].strip().lower() == SECTION
        for line in text.splitlines()
        if line.count(",") >= 2
    )


def _repair(text: str) -> str:
    """Undo a UTF-8 file that was read as Latin-1 on its way here ("Ã³" → "ó")."""
    try:
        return text.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def parse_csv(text: str) -> ParseResult:
    """Parse a Transaction History CSV (no writes). Refuses anything else."""
    result = ParseResult()
    cols: dict[str, int] = {}
    base = ""
    for line, row in enumerate(csv.reader(io.StringIO(text)), start=1):
        if len(row) < 3:
            continue
        name, kind, rest = row[0].strip().lower(), row[1], row[2:]
        if name == "summary" and kind == "Data" and rest[0].strip().lower() in _BASE_NAMES:  # noqa: E501
            base = rest[1].strip().upper() if len(rest) > 1 else ""
        elif name == SECTION and kind == "Header":
            names = [c.strip().lower() for c in rest]
            cols = {k: names.index(v) for k, v in _COLUMNS.items() if v in names}
        elif name == SECTION and kind == "Data" and cols:
            _row(line, rest, cols, base, result)
    if not all(c in cols for c in _REQUIRED):
        return ParseResult(skipped=[{
            "row": 1,
            "type": "header",
            "reason": "not an IBKR Transaction History — "
                      "no section with the expected columns",
        }])
    from stocks.portfolio import ibkr

    ibkr._pair_withholding(result)
    return result


def _row(
    line: int, row: list[str], cols: dict[str, int], base: str, result: ParseResult
) -> None:
    def cell(key: str) -> str:
        i = cols.get(key)
        return row[i].strip() if i is not None and i < len(row) else ""

    kind = cell("type").lower()
    if kind == "forex trade component":
        return
    ticker = cell("symbol").upper()
    ticker = "" if ticker == "-" else ticker
    desc = _repair(cell("description"))
    net = money(cell("net"))
    try:
        date = parse_date(cell("date"))
        if kind in ("buy", "sell"):
            result.transactions.append(_trade(date, ticker, cell, kind))
        elif kind == "dividend":
            if not ticker or net <= 0:
                raise ValueError(f"cannot read a dividend from {desc!r}")
            result.transactions.append(Transaction(
                date=date, ticker=ticker, action="dividend", price=net,
                currency=base or "USD", note="ibkr",
            ))
        elif kind == "foreign tax withholding":
            result.skipped.append({
                "row": line, "type": "withholding tax",
                "reason": "withholding tax — set it as the fee on the matching "
                          "dividend row for the double-tax credit",
                "date": date, "ticker": ticker, "quantity": 0.0,
                "amount": net, "currency": base,
            })
        elif kind == "other fee":
            if not ticker or net >= 0:
                raise ValueError(f"cannot read a fee from {desc!r}")
            result.transactions.append(Transaction(
                date=date, ticker=ticker, action="fee", price=abs(net),
                currency=base or "USD", note="ibkr",
            ))
        else:
            reason = _NOT_POSITIONS.get(kind, f"{kind or '?'} — not auto-imported")
            result.skipped.append({
                "row": line, "type": kind or "?", "reason": reason,
                "date": date, "ticker": ticker, "quantity": 0.0,
                "amount": net, "currency": base,
            })
    except ValueError as exc:
        result.skipped.append({
            "row": line, "type": kind or "?", "reason": str(exc),
            "date": cell("date"), "ticker": ticker, "quantity": 0.0,
            "amount": net, "currency": base,
        })


def _trade(date: str, ticker: str, cell, kind: str) -> Transaction:
    qty, price = abs(money(cell("quantity"))), money(cell("price"))
    if not ticker:
        raise ValueError("missing symbol")
    if qty == 0 or price <= 0:
        raise ValueError(f"trade row with quantity {qty:g} at price {price:g}")
    gross = abs(money(cell("gross")))
    commission = abs(money(cell("commission")))
    # Commission arrives in the base currency; the ledger keeps it in the
    # trade's. This row's own gross is the rate that applied to this fill.
    fee = commission * qty * price / gross if gross else commission
    return Transaction(
        date=date, ticker=ticker, action=kind, quantity=qty, price=price,
        currency=cell("currency").upper() or "USD", fee=round(fee, 6), note="ibkr",
    )
