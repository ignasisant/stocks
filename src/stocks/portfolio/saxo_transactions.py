"""Parse a ClickTrade / Saxo "Transacciones / Transactions" report.

The other report readers download (the file is `Transactions_<client>_<from>_
<to>.xlsx`), beside the "Trades executed" one `clicktrade` reads. Every
movement of the account is one row and a trade has no columns of its own: what
was bought, how many and at what price are in the event's text, "Compra 10 @
10.00 EUR" or "Venta -100 @ 25.00 EUR". Read by columns alone it is a list of
buys at price 0, which is what the model made of one.

Shape notes this parser absorbs:

* The event's figures are in the instrument's currency and written with a
  decimal point whatever the workbook's language; the booked amount is in the
  *account's* currency, with the conversion rate beside it. Booked ÷ rate is
  the row's own money.
* That makes every trade checkable: quantity × price must be the booked amount
  less a plausible commission, which becomes the fee. A row that does not add
  up (a bond quoted in percent, a contract with a multiplier) is left out with
  the reason. With no rate to go by nothing can be checked and no fee is read.
* London lines are quoted in pence (GBX): booked in pounds.
* A dividend and its withholding are two rows; the tax joins the dividend as
  its fee when one of each falls on the same day and name. A dividend the
  broker reversed is left out with its reversal, and the re-booking imports.
* Corporate actions other than a cash dividend are left for the reader, never
  guessed; transfers, interest and account charges are skipped with a reason.
* Header names carry no-break spaces, and a workbook can hold detail sheets
  ("_Transacciones", "Bookings") that repeat the same movements:
  `clicktrade.parse` reads the first sheet with a header it knows.
"""

from __future__ import annotations

import re
from collections import defaultdict

from stocks.portfolio import lexicon
from stocks.portfolio.degiro import _num, _other_reading, decimal_mark
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult

# Logical key -> accepted header names, lowercased and accent-stripped.
HEADERS = {
    "date": ("trade date", "transaction date", "fecha de transaccion",
             "fecha de la transaccion", "fecha de operacion",
             "fecha de la operacion"),
    "type": ("type", "transaction type", "tipo", "tipo de transaccion"),
    "event": ("event", "evento"),
    "booked": ("booked amount", "amount", "importe liquidado",
               "importe contabilizado", "importe registrado", "importe"),
    "symbol": ("instrument symbol", "simbolo del instrumento", "simbolo"),
    "isin": ("instrument isin", "isin del instrumento", "isin"),
    "instrument": ("instrument", "instrumento"),
    "currency": ("instrument currency", "divisa del instrumento"),
    "account_currency": ("account currency", "divisa de la cuenta", "currency",
                         "divisa"),
    "rate": ("conversion rate", "tasa de conversion", "tipo de conversion",
             "tipo de cambio", "tasa de cambio"),
    "derivative": ("from derivative", "de derivative", "de derivado", "de derivados",
                   "procedente de derivado", "procedente de derivados"),
}
REQUIRED = ("date", "type", "event", "booked", "symbol")

CASH = "cash movement — not position-affecting"
INTEREST = "interest on the cash balance — not a position move"
ACCOUNT_FEE = "account fee — no position to book it on"
CORPORATE = "corporate action — not auto-imported; add it by hand"
NOT_STOCK = "not a stock/ETF trade"
REVERSED = "dividend reversed by the broker — neither row is booked"
REVERSED_ALONE = (
    "dividend reversal — the payment it cancels is not in this file; delete "
    "that dividend by hand if it is in your book")
WITHHOLDING = (
    "withholding tax — set it as the fee on the matching dividend row for the "
    "double-tax credit")
TAX_APPLIED = (
    "withholding tax — applied as the fee on that day's dividend, for the "
    "double-tax credit")
UNKNOWN = "unrecognised type — not imported"

_TRADE = re.compile(
    r"^(?P<side>buy|bought|sell|sold|compra|comprar|venta|vender)\s+"
    r"[+-]?(?P<qty>\d[\d.,]*)\s*@\s*(?P<price>\d[\d.,]*)"
    r"(?:\s+(?P<currency>[a-z]{3}))?$", re.I)
_SIDE = re.compile(r"^(?:buy|bought|sell|sold|compra|comprar|venta|vender)\b")
_SELLS = ("sell", "sold", "venta", "vender")
_TAX = re.compile(r"withholding|dividend tax|retencion")
# Paid in shares, or a choice between shares and cash: not a cash dividend.
_IN_SHARES = re.compile(
    r"stock|shares|scrip|option|elect|acciones|opcion|flexible|derecho|rights")
_MINOR = {"GBX": "GBP"}

# The commission a small order can carry: a 1-share buy of 50 € pays the same
# minimum as one of 2,000 €. Past this the row does not add up.
_MAX_FEE = 0.25
# How far rate and total can be off by themselves: the total is in cents, the
# rate in as many digits as it prints, and no fewer than four (a workbook
# drops the zeros of 0.9000). A real export prints eight.
_CENTS = 0.01


def find(names: list[str]) -> dict[str, int] | None:
    """Where each column is, given a row's normalised cells; None when the row
    is not this report's header."""
    idx: dict[str, int] = {}
    for key, accepted in HEADERS.items():
        # In the order of preference, not of the sheet: a report with both
        # "Divisa de la cuenta" and "Divisa" says which one it means.
        col = next((names.index(n) for n in accepted if n in names), None)
        if col is not None:
            idx[key] = col
    return idx if all(k in idx for k in REQUIRED) else None


def parse(rows: list[list[str]], header_at: int, idx: dict[str, int]) -> ParseResult:
    """The report's rows, given where its header is."""
    from stocks.portfolio import clicktrade  # it calls this module

    def cell(row: list[str], key: str) -> str:
        return clicktrade._cell(row, idx.get(key))

    body = rows[header_at + 1:]
    mark = decimal_mark(cell(r, k) for r in body for k in ("booked", "rate"))
    # This layout is known in full: whatever is left out here is left out for
    # a reason, and a reader by columns would book it at price 0.
    result = ParseResult(final=True)
    # (day, ticker) -> the file's dividends, reversals and taxes, as
    # (line, amount, row): paired once every row has been seen, since the
    # report runs newest first.
    paid: dict[tuple[str, str], list] = defaultdict(list)
    taken: list[tuple] = []
    taxed: dict[tuple[str, str], list] = defaultdict(list)

    def skip(line: int, row: list[str], reason: str, amount: float = 0.0) -> None:
        # What a skip is called reaches the import log, so a text with figures
        # in it ("Compra 10 @ ...") gives way to the row's plain type.
        event = cell(row, "event")
        result.skipped.append({
            "row": line,
            "type": (cell(row, "type") if not event or re.search(r"\d", event)
                     else event)[:40],
            "reason": reason,
            "date": lexicon.readable_date(cell(row, "date")) or cell(row, "date"),
            "ticker": (cell(row, "symbol") or cell(row, "isin")).upper(),
            "quantity": 0.0, "amount": amount,
            "currency": cell(row, "currency").upper(),
        })

    for line, row in enumerate(body, start=header_at + 2):
        if not any(c.strip() for c in row):
            continue
        kind, event = clicktrade._norm(cell(row, "type")), clicktrade._norm(
            cell(row, "event"))
        named = bool(cell(row, "symbol") or cell(row, "isin"))
        try:
            if _SIDE.match(event):
                if not _is_share(cell(row, "symbol"), cell(row, "isin"),
                                 cell(row, "derivative")):
                    skip(line, row, NOT_STOCK)
                    continue
                result.transactions.append(_trade(row, cell, mark))
            elif named and "divid" in event and not _IN_SHARES.search(event):
                day, ticker, amount, _ = _income(row, cell, mark)
                if _TAX.search(event):
                    taxed[day, ticker].append((line, amount, row))
                elif amount > 0:
                    paid[day, ticker].append((line, amount, row))
                elif amount < 0:
                    taken.append((ticker, line, amount, row))
                else:
                    skip(line, row, CORPORATE)
            elif named and _TAX.search(event):
                day, ticker, amount, _ = _income(row, cell, mark)
                taxed[day, ticker].append((line, amount, row))
            else:
                skip(line, row, _why(kind, event, named))
        except ValueError as exc:
            skip(line, row, str(exc))

    for ticker, line, amount, row in taken:
        match = next(
            ((key, entry) for key, entries in paid.items() for entry in entries
             if key[1] == ticker and abs(entry[1] + amount) < 0.01), None)
        if match is None:
            skip(line, row, REVERSED_ALONE, amount)
            continue
        key, entry = match
        paid[key].remove(entry)
        skip(entry[0], entry[2], REVERSED, entry[1])
        skip(line, row, REVERSED, amount)

    for key, taxes in taxed.items():
        # One dividend and one tax on the day: whose tax it is needs no guess.
        alone = len(taxes) == 1 and len(paid.get(key, ())) == 1
        line, amount, row = taxes[0]
        if alone and 0 < -amount < paid[key][0][1]:
            paid[key][0] = (*paid[key][0], -amount)
            skip(line, row, TAX_APPLIED, amount)
            continue
        for line, amount, row in taxes:
            skip(line, row, WITHHOLDING, amount)

    for (day, ticker), entries in paid.items():
        for _, amount, row, *tax in entries:
            result.transactions.append(Transaction(
                date=day, ticker=ticker, action="dividend", price=round(amount, 6),
                currency=_income(row, cell, mark)[3],
                fee=round(tax[0], 6) if tax else 0.0, note=_note(row, cell),
            ))
    # Newest first in the file: the day's rows too, so a position is bought
    # before it is sold.
    result.transactions.reverse()
    result.transactions.sort(key=lambda t: t.date)
    result.skipped.sort(key=lambda s: s["row"])
    return result


def _why(kind: str, event: str, named: bool) -> str:
    """The reason a row that is neither a trade nor a dividend is left out."""
    text = f"{kind} {event}"
    if "corporat" in kind or ("divid" in event and named):
        return CORPORATE
    if re.search(r"interest|interes", text):
        return INTEREST
    if re.search(r"\bfee|comision|custod|mantenimiento|suscripcion|subscription", text):
        return ACCOUNT_FEE
    if re.search(r"transfer|deposit|retirada|withdraw|efectivo|cash", text) and not named:
        return CASH
    return UNKNOWN


def _is_share(symbol: str, isin: str, derivative: str) -> bool:
    """A share or an ETF is named by its exchange ("TEF:xmce") or its ISIN. A
    currency pair has neither, an option carries its strike after a slash."""
    if derivative.strip().lower() in ("yes", "si", "sí", "true", "1"):
        return False
    return "/" not in symbol and (":" in symbol or bool(isin))


def _rate(row, cell, currency: str) -> float:
    """Account money per unit of the instrument's; 0 when nothing says."""
    # Never in thousands, so a lone mark in it is always the decimal one.
    rate = _num(cell(row, "rate"))
    if rate > 0:
        return rate
    account = cell(row, "account_currency").upper()
    return 1.0 if account and account == currency else 0.0


def _readings(text: str) -> list[float]:
    """A figure of the event's text, and its other reading if it has one."""
    first = _num(text, ".")
    other = _other_reading(text, first)
    return [first] if other is None else [first, other]


def _trade(row, cell, mark: str) -> Transaction:
    from stocks.portfolio import clicktrade

    event = " ".join(cell(row, "event").split())
    said = _TRADE.match(event)
    if said is None:
        raise ValueError("trade without a quantity and a price in its text")
    action = "sell" if said["side"].lower() in _SELLS else "buy"
    printed = said["currency"] or cell(row, "currency")
    currency = "GBX" if printed == "GBp" else printed.upper()
    if not currency:
        raise ValueError("row has no currency")
    booked = abs(_num(cell(row, "booked"), mark))
    rate = _rate(row, cell, currency)

    qty, price, fee = _readings(said["qty"])[0], _readings(said["price"])[0], 0.0
    if qty <= 0 or price <= 0:
        raise ValueError(f"{action} row has no quantity or price")
    if rate and booked:
        total = booked / rate
        digits = len(cell(row, "rate").strip().replace(",", ".").partition(".")[2])
        loose = 0.0 if rate == 1 else 0.5 * 10 ** -max(digits, 4) / rate
        for q in _readings(said["qty"]):
            for p in _readings(said["price"]):
                gap = (total - q * p) * (1 if action == "buy" else -1)
                # A gap the size of that rounding is no charge.
                noise = loose * q * p + _CENTS / rate
                if -max(noise, 0.005 * q * p) <= gap <= _MAX_FEE * q * p:
                    qty, price = q, p
                    fee = gap if gap > noise else 0.0
                    break
            else:
                continue
            break
        else:
            raise ValueError(
                f"{action} row inconsistent: {qty:g} × {price:g} = "
                f"{qty * price:.2f} but the booked amount is {total:.2f}")
    if currency in _MINOR:
        currency, price, fee = _MINOR[currency], price / 100, fee / 100
    return Transaction(
        date=lexicon.iso_date(cell(row, "date")),
        ticker=clicktrade._resolve_ticker(cell(row, "symbol"), cell(row, "isin")),
        action=action, quantity=qty, price=price, currency=currency,
        fee=round(fee, 2), note=_note(row, cell),
    )


def _income(row, cell, mark: str) -> tuple[str, str, float, str]:
    """(day, ticker, amount, currency) of a dividend or its tax, in the
    instrument's currency when the row says how to get there, else in the
    account's."""
    from stocks.portfolio import clicktrade

    amount = _num(cell(row, "booked"), mark)
    currency = cell(row, "currency")
    currency = "GBX" if currency == "GBp" else currency.upper()
    account = cell(row, "account_currency").upper()
    rate = _rate(row, cell, currency) if currency else 0.0
    if rate:
        amount /= rate
    elif account:
        currency = account
    else:
        raise ValueError("dividend without the currency it was booked in")
    if currency in _MINOR:
        currency, amount = _MINOR[currency], amount / 100
    return (
        lexicon.iso_date(cell(row, "date")),
        clicktrade._resolve_ticker(cell(row, "symbol"), cell(row, "isin")),
        amount, currency,
    )


def _note(row, cell) -> str:
    return f"clicktrade {cell(row, 'instrument')}".strip()[:120]
