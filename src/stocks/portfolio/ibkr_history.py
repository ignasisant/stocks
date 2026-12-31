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
* A negative ``Dividend`` is IBKR taking a payment back: it cancels that
  payment, and the tax it returns cancels the tax (`ibkr.net_reversals`).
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

The read is `final`: each row of the section is one of the above, so no
other reader is asked. Left open, the conversions and the report's preamble
count as lines nobody explained, the model is asked, and it wins on row
count with each withholding booked as a fee of its own.

A file a spreadsheet saved again (";" or tabs between the cells) is read too,
under stricter rules: see `ibkr_cells`.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata

from stocks.portfolio.ibkr_cells import Cells, delimiter
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult
from stocks.portfolio.statement import money as _money

# "PDD(722304102) Tarifa ADR USD 0.02 por acción": the depositary's charge,
# the one "Other Fee" a tax base reads (`dividends.payments`).
_ADR = re.compile(r"\bADR\b")

SECTIONS = ("transaction history", "historial de transacciones")


def _norm(text: str) -> str:
    """Lower-case, accents off: "Comisión" and "comision" are one name."""
    flat = unicodedata.normalize("NFKD", text.strip().lower())
    return "".join(ch for ch in flat if not unicodedata.combining(ch))


# Column names per logical field, in the languages IBKR writes the report in.
# English is what real files carry today; the Spanish names are IBKR's own
# translation of those headers, so an account set to Spanish still reads.
_COLUMNS = {
    "date": ("date", "fecha"),
    "description": ("description", "descripcion"),
    "type": ("transaction type", "tipo de transaccion"),
    "symbol": ("symbol", "simbolo"),
    "quantity": ("quantity", "cantidad"),
    "price": ("price", "precio"),
    "currency": ("price currency", "divisa del precio", "divisa de precio"),
    "gross": ("gross amount", "importe bruto"),
    "commission": ("commission", "comision", "comisiones"),
    "net": ("net amount", "importe neto"),
}
_NUMBERS = ("quantity", "price", "gross", "commission", "net")
_REQUIRED = ("date", "type", "symbol", "quantity", "price")
# What tells this report from the activity statement's Trades table, which
# shares most column names but has no transaction type and no gross amount.
_SIGNATURE = (*_REQUIRED, "gross")

_BASE_NAMES = ("divisa base", "base currency", "moneda base")

# A transaction type, in any language, to the English name the code branches on.
# A word not listed stays itself and lands in "not auto-imported": an unknown
# type is shown to the user, never booked.
_TYPES = {
    "compra": "buy",
    "venta": "sell",
    "dividendo": "dividend",
    "retencion de impuestos extranjeros": "foreign tax withholding",
    "retencion de impuestos en el extranjero": "foreign tax withholding",
    "otra comision": "other fee",
    "otras comisiones": "other fee",
    "deposito": "deposit",
    "retirada": "withdrawal",
    "retiro": "withdrawal",
    "intereses de credito": "credit interest",
    "interes de credito": "credit interest",
    "ajuste": "adjustment",
    "componente de operacion de divisas": "forex trade component",
    "componente de operacion forex": "forex trade component",
    "componente de operaciones de divisas": "forex trade component",
}

# Routine skips (diagnostics.ROUTINE_SKIPS), worded for the reader in
# web/tx_text.py SKIP_REASONS.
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


def _map(header: list[str]) -> dict[str, int]:
    """Logical field to column index for one header row (empty fields left out)."""
    names = [_norm(c) for c in header]
    return {
        key: names.index(alias)
        for key, aliases in _COLUMNS.items()
        for alias in aliases
        if alias in names
    }


def is_history(text: str) -> bool:
    """True when the file names a Transaction History, or carries a table with
    that report's columns (so a translated section title cannot hide it)."""
    for row in csv.reader(io.StringIO(text), delimiter=delimiter(text)):
        if len(row) < 3:
            continue
        if _norm(row[0]) in SECTIONS:
            return True
        if row[1].strip() == "Header" and all(k in _map(row[2:]) for k in _SIGNATURE):
            return True
    return False


def _repair(text: str) -> str:
    """Undo a UTF-8 file that was read as Latin-1 on its way here ("Ã³" → "ó")."""
    try:
        return text.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _cells(rows: list[list[str]], sep: str) -> Cells:
    """How this file writes its numbers and dates, from all of them at once."""
    numbers: list[str] = []
    dates: list[str] = []
    cols: dict[str, int] = {}
    for row in rows:
        if len(row) < 3:
            continue
        kind, rest = row[1].strip(), row[2:]
        if kind == "Header":
            cols = _map(rest)
        elif kind == "Data":
            numbers += [rest[i] for k in _NUMBERS
                        if (i := cols.get(k)) is not None and i < len(rest)]
            if (i := cols.get("date")) is not None and i < len(rest):
                dates.append(rest[i])
    return Cells.of(sep, numbers, dates, money)


def parse_csv(text: str) -> ParseResult:
    """Parse a Transaction History CSV (no writes). Refuses anything else."""
    result = ParseResult()
    sep = delimiter(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=sep))
    cells = _cells(rows, sep)
    cols: dict[str, int] = {}
    section = ""
    base = ""
    reversals: list[dict] = []
    for line, row in enumerate(rows, start=1):
        if len(row) < 3:
            continue
        name, kind, rest = _norm(row[0]), row[1].strip(), row[2:]
        if name == "summary" and kind == "Data" and _norm(rest[0]) in _BASE_NAMES:
            base = rest[1].strip().upper() if len(rest) > 1 else ""
        elif kind == "Header" and (
            name in SECTIONS or all(k in _map(rest) for k in _SIGNATURE)
        ):
            section, cols = name, _map(rest)
        elif kind == "Data" and name == section and cols:
            _row(line, rest, cols, base, result, cells, reversals)
    if not all(c in cols for c in _REQUIRED):
        return ParseResult(skipped=[{
            "row": 1,
            "type": "header",
            "reason": "not an IBKR Transaction History — "
                      "no section with the expected columns",
        }])
    if cells.refusal:
        return cells.refused()
    # Every row of the section was booked, listed with its reason or was a
    # conversion: no line is left for another reader to make rows out of.
    result.final = True
    from stocks.portfolio import ibkr

    ibkr.net_reversals(result, reversals)
    ibkr._pair_withholding(result)
    return result


def _row(
    line: int, row: list[str], cols: dict[str, int], base: str, result: ParseResult,
    cells: Cells, reversals: list[dict],
) -> None:
    def cell(key: str) -> str:
        i = cols.get(key)
        return row[i].strip() if i is not None and i < len(row) else ""

    kind = _TYPES.get(_norm(cell("type")), _norm(cell("type")))
    if kind == "forex trade component":
        return
    ticker = cell("symbol").upper()
    ticker = "" if ticker == "-" else ticker
    desc = _repair(cell("description"))
    net = cells.shown(cell("net"))
    try:
        date = cells.date(cell("date"))
        if kind in ("dividend", "foreign tax withholding", "other fee"):
            net = cells.amount(cell("net"))
        if kind in ("buy", "sell"):
            result.transactions.append(_trade(date, ticker, cell, kind, base, cells))
        elif kind == "dividend" and ticker and net < 0:
            # IBKR taking a payment back (`ibkr.net_reversals`).
            from stocks.portfolio import ibkr

            entry = {
                "row": line, "type": "dividend reversal",
                "reason": ibkr.REVERSAL_ALONE, "date": date, "ticker": ticker,
                "quantity": 0.0, "amount": net, "currency": base or "USD",
                "action": "dividend",
            }
            result.skipped.append(entry)
            reversals.append(entry)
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
                currency=base or "USD",
                note="ibkr ADR custody" if _ADR.search(desc) else "ibkr",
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


def _trade(
    date: str, ticker: str, cell, kind: str, base: str, cells: Cells
) -> Transaction:
    qty, price = abs(cells.money(cell("quantity"))), cells.money(cell("price"))
    if not ticker:
        raise ValueError("missing symbol")
    if qty == 0 or price <= 0:
        raise ValueError(f"trade row with quantity {qty:g} at price {price:g}")
    gross = abs(cells.money(cell("gross")))
    commission = abs(cells.amount(cell("commission")))
    currency = cell("currency").upper() or "USD"
    if currency == base:
        cells.settle(kind, cell("quantity"), cell("price"), cell("gross"), ticker)
    else:
        cells.settle_abroad(
            cell("quantity"), cell("price"), cell("gross"), currency, base)
    # Commission arrives in the base currency; the ledger keeps it in the
    # trade's. This row's own gross is the rate that applied to this fill.
    fee = commission * qty * price / gross if gross else commission
    return Transaction(
        date=date, ticker=ticker, action=kind, quantity=qty, price=price,
        currency=currency, fee=round(fee, 6), note="ibkr",
    )
