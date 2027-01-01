"""Parse a Revolut trading account-statement CSV into ledger Transactions.

Revolut's stock statement is a flat CSV, one row per event, so the shared
DictReader pipeline in `stocks.portfolio.statement` runs it — this module
supplies only what is Revolut-specific. Quirks it absorbs:

* Money fields carry a currency symbol and thousands separators ("$1,301.50").
* Dates are ISO timestamps ("2023-01-03T14:30:00.000Z") — we keep the date part.
* Column names and the exact `Type` strings have drifted across app versions, so
  columns are matched case-insensitively and types are mapped by keyword.

Design choices (see module tests):

* buy / sell / dividend / return-of-capital rows become Transactions. Cash
  top-ups, withdrawals and transfers are *not* position-affecting and are
  reported as skipped, never silently dropped.
* Stock splits are NOT auto-imported: Revolut reports the resulting share count,
  not the split ratio positions.py needs, and a wrong ratio corrupts every later
  lot. Split rows are surfaced in `skipped` with a note to add them by hand.
* Dividends map to price=total, fee=0 — and that total is what arrived, NET of
  the tax withheld at source, which the statement never prints. Booked as is,
  the gross is short and nothing is creditable; `stocks.portfolio.heal` puts
  the withholding back from Yahoo's per-share history (`net_dividend` names
  the rows it may touch), since this module reads the file and nothing else.
* A return of capital maps to action="capital", price=total, the same shape:
  positions.py takes it off the cost of the shares held that day.

Nothing here writes to the ledger. The caller previews `ParseResult.transactions`
and only then commits (see the web Import page / ledger.add_many).
"""

from __future__ import annotations

import re

from stocks.portfolio import lexicon, statement
from stocks.portfolio.ledger import RETURN_OF_CAPITAL, Transaction
from stocks.portfolio.statement import (
    CsvFormat,
    ParseResult,
    Row,
    check_consistency,
    implied_fee,
    parse_date,
)

NOTE = "revolut"  # every row's note; the broker it came from (fees.broker_of)

# Canonical Revolut column names, lowercased. Matching is case-insensitive and
# tolerant of surrounding whitespace; alternates cover older/newer exports.
_COLS = {
    "date": ("date", "date acquired", "completed date", "started date"),
    "ticker": ("ticker", "symbol"),
    "type": ("type", "action"),
    "quantity": ("quantity", "shares", "no. of shares"),
    "price": ("price per share", "price"),
    "amount": ("total amount", "total", "amount"),
    "currency": ("currency", "ccy"),
    # Only the PDF extractor emits this (the 2026 layout prints Fees and
    # Commission, summed into one); the CSV has no charge column, so its fee
    # stays implied by the total.
    "fee": ("fee",),
}


def net_dividend(tx: Transaction) -> bool:
    """A dividend this importer booked: the cash that arrived, nothing withheld."""
    return (
        tx.action == "dividend"
        and tx.note.strip().lower() == NOTE
        and tx.fee == 0
        and tx.price > 0
    )


# ------------------------------------------------------------------ type -> action
def _map_action(rtype: str) -> str | None:
    """Revolut `Type` string to a ledger action; None means 'skip this row'."""
    t = rtype.upper()
    taxed = "TAX" in t or bool(_TAX.search(lexicon.plain(rtype)))
    if t.startswith("BUY"):
        return "buy"
    if t.startswith("SELL"):
        return "sell"
    # "DIVIDEND TAX (CORRECTION)" must not import as a dividend: those rows are
    # withholding adjustments that arrive in +/- pairs which cancel out.
    if "DIVIDEND" in t and not taxed:
        return "dividend"
    if "RETURN OF CAPITAL" in t:
        return RETURN_OF_CAPITAL
    # The app's own exports write these in English whatever the locale, but a
    # statement retyped or re-saved in Spanish ("Compra - Mercado") is still
    # this layout: the shared vocabulary reads it, for the same four actions.
    action = lexicon.action_of(rtype)
    if action == "dividend" and taxed:
        return None
    if action in ("buy", "sell", "dividend", RETURN_OF_CAPITAL):
        return action
    # split / cash / fee / transfer / reward are intentionally not auto-imported.
    return None


# A withholding row in the words lexicon reads ("Retención dividendo"): the
# DIVIDEND TAX rule, in the languages action_of knows.
_TAX = re.compile(r"\b(tax|impuesto|retencion|withholding|quellensteuer|ritenuta)\b")


# A withholding correction on its own, and one half of a pair whose other half
# takes it back. Only the first leaves the reader something to check.
DIV_TAX = "dividend tax correction — arrives in +/- pairs, review manually"
DIV_TAX_PAIRED = "dividend tax correction — the pair cancels out, nothing to book"


def _settle_corrections(result: ParseResult) -> ParseResult:
    """Relabel the corrections that cancel: same name, day and currency, the
    same amount with the opposite sign. An unmatched one keeps its reason."""
    waiting: dict[tuple, list[dict]] = {}
    for s in result.skipped:
        cents = round(s.get("amount", 0.0) * 100)
        if s.get("reason") != DIV_TAX or not cents:
            continue
        key = (str(s.get("date", ""))[:10], s.get("ticker"), s.get("currency"))
        opposite = waiting.get((*key, -cents))
        if opposite:
            opposite.pop()["reason"] = s["reason"] = DIV_TAX_PAIRED
        else:
            waiting.setdefault((*key, cents), []).append(s)
    return result


def _skip_reason(rtype: str) -> str:
    t = rtype.upper()
    if "SPLIT" in t:
        return "stock split — ratio derived at validation, or add manually"
    if "DIVIDEND" in t and "TAX" in t:
        return DIV_TAX
    if "REWARD" in t:
        return "reward — cash credit, not position-affecting"
    if "FEE" in t:
        return "fee row — add manually if you want it in cost basis"
    if any(k in t for k in ("TOP-UP", "TOP UP", "WITHDRAWAL", "TRANSFER", "CASH")):
        return "cash movement — not position-affecting"
    named = lexicon.action_of(rtype)
    if named == "split":
        return "stock split — ratio derived at validation, or add manually"
    if named == "fee":
        return "fee row — add manually if you want it in cost basis"
    if named == "dividend":
        return DIV_TAX
    return "unrecognised type — not imported"


def _audit(row: Row) -> dict:
    """Raw fields kept on a skipped row so downstream steps (e.g. split-ratio
    derivation in portfolio.validate) can still use them."""
    return {
        "date": row.text("date"),
        "ticker": row.upper("ticker"),
        "quantity": row.money("quantity"),
        "amount": row.money("amount"),
        "currency": row.upper("currency"),
    }


# ------------------------------------------------------------------ row -> Transaction
def _build_tx(row: Row, action: str) -> Transaction:
    date = parse_date(row.text("date"))
    ticker = row.text("ticker")
    if not ticker:
        raise ValueError("missing ticker")
    currency = row.text("currency") or "USD"

    if action in ("dividend", RETURN_OF_CAPITAL):
        total = row.money("amount")
        if total <= 0:
            raise ValueError(f"{action} amount {total} is not positive")
        # price = gross total; quantity/fee left at 0 (see module doc).
        return Transaction(
            date=date,
            ticker=ticker,
            action=action,
            price=total,
            currency=currency,
            note=NOTE,
        )

    qty = row.money("quantity")
    price = row.money("price")
    amount = row.money("amount")
    if price == 0.0:  # derive from total when per-share price is blank
        price = amount / qty if qty else 0.0
    if qty <= 0:
        raise ValueError(f"{action} row has no quantity")
    if price < 0:
        raise ValueError(f"{action} row has negative price {price}")
    # A sell at price 0 *and* total 0 is how Revolut records a worthless
    # disposal (delisting) — importable, it realizes the full loss. A zero
    # price anywhere else is corrupt data.
    if price == 0 and not (action == "sell" and amount == 0):
        raise ValueError(f"{action} row has zero price")
    if amount < 0:
        raise ValueError(f"{action} row has negative total {amount}")
    # A printed fee beats one inferred from a cent-rounded price: on 80 shares
    # the rounding alone moves the implied figure by up to 40 cents.
    printed = row.money("fee") if row.text("fee") else None
    if printed is not None and printed < 0:
        raise ValueError(f"{action} row has negative fee {printed}")
    # The total is the cash that moved, so a printed fee is already in it. Left
    # in, the minimum commission alone fails the check on a very small trade.
    before_fee = amount
    if printed and amount > 0:
        before_fee = amount + printed if action == "sell" else amount - printed
        if before_fee <= 0:
            raise ValueError(
                f"{action} row has a fee of {printed} on a total of {amount}")
    check_consistency(action, qty, price, before_fee, ticker=ticker)
    fee = implied_fee(action, qty, price, amount) if printed is None else printed
    return Transaction(
        date=date,
        ticker=ticker,
        action=action,
        quantity=qty,
        price=price,
        currency=currency,
        fee=fee,
        note=NOTE,
        ref=_stamp(row.text("date")),
    )


_TIMED = re.compile(r"\d[T ]\d{1,2}:\d{2}")


def _stamp(printed: str) -> str:
    """The row's own moment, when the statement prints one.

    Revolut dates every fill to the millisecond, and two orders for one share
    at one price on one day differ in nothing else. As the row's number it
    lets both in (`validate._numbered`); a date with no time proves nothing.
    """
    printed = printed.strip()
    return printed if _TIMED.search(printed) else ""


FORMAT = CsvFormat(
    columns=_COLS,
    type_key="type",
    action_of=_map_action,
    skip_reason=_skip_reason,
    build=_build_tx,
    audit=_audit,
)


def parse_csv(text: str) -> ParseResult:
    """Parse Revolut statement CSV text into a ParseResult (no side effects)."""
    return _settle_corrections(statement.parse_csv(text, FORMAT))


def parse_rows(rows: list[dict], col: dict[str, str] | None = None) -> ParseResult:
    """Shared row pipeline for the CSV and PDF front-ends.

    `rows` are raw string dicts; `col` maps logical keys to the dict's actual
    header names (identity mapping when None — used by the PDF extractor,
    which already emits canonical keys).
    """
    return _settle_corrections(statement.parse_rows(rows, FORMAT, col))

