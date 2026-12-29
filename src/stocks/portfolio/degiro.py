"""Parse a DEGIRO Transactions.csv into ledger Transactions.

DEGIRO's transaction export (Actividad → Transacciones → Exportar → CSV) has
a positional quirk no DictReader survives: money columns are followed by
*unnamed* currency columns (``…,Price,,Local value,,…``), so rows are parsed
positionally and each money field's currency is read from the cell to its
right. English and Spanish headers are recognised; the parser refuses the
whole file unless the distinctive columns (date, product, ISIN, quantity,
price) are all found — a statement from another broker can never be
half-imported by accident (a ``Ticker`` header is an explicit refusal: DEGIRO
exports never have one). DEGIRO's two other CSVs are what people pick by
mistake. Portfolio.csv (today's holdings) is refused by name, saying which
export to download instead: "missing column(s): date" does not tell them where
to go. Account.csv (the cash statement) is read for its dividends, which are
in no other export, and refused by name when it has none (`_parse_account`).

Shape notes this parser absorbs:

* There is no ticker column — rows import with the **ISIN as the ticker**
  and the product name in the note. That is the label the ledger keeps; the
  web layer resolves it to a symbol for display (``stocks.identity
  .yahoo_symbol``) and Yahoo prices an ISIN directly, so an ``aliases:``
  entry in watchlist.yaml is now only how you pin a different listing.
* Numbers are locale-formatted ("1.234,56" in the Spanish export) and dates
  are DD-MM-YYYY — both normalised here.
* Buy vs sell is the sign of the quantity column.
* Fees are split over several columns ("Transaction costs" / "Costes de
  transacción", "Comisión AutoFX") and billed in the **account** currency, so
  a USD trade carries EUR charges. They are summed, cross-checked against the
  row's own Total (``Value + costs == Total``), and converted into the trade
  currency with the row's own exchange rate. A charge that can't be
  reconciled that way imports as 0 rather than mixing currencies.
* Zero-price, zero-value rows are dropped silently: DEGIRO books a matching
  pair of them whenever it moves a holding between its tradeable and "NON
  TRADEABLE" listings. They net to nothing, so they are non-events rather
  than skips worth reporting.
* Shares transferred to another broker (or between two listings of the same
  security) are printed as a *sale at the market price*, which would book a
  capital gain the account never made. Those rows carry no order id, no
  execution venue and no charge — nobody traded — and import as
  ``transfer_out``/``transfer_in`` instead (see stocks.portfolio.transfers).
* A product name DEGIRO wrapped onto a second line (a row with no date and no
  ISIN) is dropped rather than reported as a broken row.
* Each row is cross-checked against its own "Local value" column (qty × price
  within 2%) so a mis-detected decimal separator cannot corrupt cost basis.
* Dividends are NOT in Transactions.csv; they come from Account.csv.
* A corporate action (split, reverse split, ISIN change, stock-for-stock
  merger) is printed as two untraded rows at the same minute and value: the
  old holding out, the new one in. That pair imports as a ``split`` or as a
  ``merger_out``/``merger_in`` exchange (`_corporate_actions`), never as a
  sale and a purchase. Cash paid for a fraction is not in this file.

Nothing here writes to the ledger; the Import page previews and commits.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import re
from dataclasses import dataclass

from stocks.portfolio import lexicon, mergers, statement
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult
from stocks.portfolio.transfers import TRANSFER_IN, TRANSFER_OUT

# Logical key -> accepted header names (lowercased), English and Spanish.
_HEADERS = {
    "date": ("date", "fecha"),
    "time": ("time", "hora"),
    "product": ("product", "producto"),
    "isin": ("isin",),
    "quantity": ("quantity", "número", "numero", "cantidad"),
    "price": ("price", "precio"),
    "local_value": ("local value", "valor local"),
    "fx_rate": ("exchange rate", "tipo de cambio"),
    "venue": ("venue", "centro de ejecución", "centro de ejecucion",
              "trading venue", "execution venue"),
    "order_id": ("order id", "id orden", "orderid"),
}
# Cost columns are matched by shape, not by exact name: DEGIRO splits one
# charge over several columns and localises each of them.
_COST_PREFIXES = ("transaction", "costes", "gastos")
_COST_CONTAINS = ("autofx",)
_REQUIRED = ("date", "product", "isin", "quantity", "price")
# The columns that hold numbers: what the file's decimal mark is read off.
_FIGURES = ("quantity", "price", "local_value", "base_value", "total", "fx_rate")

# DEGIRO's other exports, refused by name. The wording is matched whole by
# stocks.web.tx_text.SKIP_REASONS, which says it in the reader's language.
WRONG_PORTFOLIO = (
    "DEGIRO Portfolio.csv — today's holdings, no trades; export "
    "Activity → Transactions → Export → CSV instead"
)
WRONG_ACCOUNT = (
    "DEGIRO Account.csv — the cash statement, with no dividends; for the "
    "trades export Activity → Transactions → Export → CSV instead"
)

# Account.csv, row by row. Its descriptions, unaccented and lowercased: a
# dividend and the tax withheld on it are matched whole, so a line that only
# mentions a dividend (a stock dividend, a correction) is never booked as one.
_ACCOUNT_HEADERS = {
    "date": ("date", "fecha"),
    "value_date": ("value date", "fecha valor"),
    "product": ("product", "producto"),
    "isin": ("isin",),
    "description": ("description", "descripción", "descripcion"),
    "change": ("change", "variación", "variacion"),
}
_DIVIDEND = ("dividend", "dividendo")
_WITHHELD = ("dividend tax", "retencion del dividendo")
_FX = ("fx credit", "fx debit", "ingreso cambio de divisa",
       "retirada cambio de divisa")
_CASH = re.compile(r"cash sweep|flatexdegiro|flatex (deposit|withdrawal)"
                   r"|^(deposit|withdrawal|ingreso|retirada)$")
_FEE = re.compile(r"exchange connection fee|comision de conectividad")
_TRADE = re.compile(r"^(buy|sell|compra|venta) \d"
                    r"|transaction and/or third|costes de transaccion")

ACCOUNT_TRADE = (
    "a trade in DEGIRO's cash statement — it imports from the Transactions "
    "export, with its price and costs"
)
WITHHELD_ALONE = (
    "withholding tax — set it as the fee on the matching dividend row for the "
    "double-tax credit"
)
DIVIDEND_UNSETTLED = (
    "dividend and its corrections do not add up to a payment — review manually"
)


def parse_csv(text: str) -> ParseResult:
    """Parse DEGIRO Transactions.csv text into a ParseResult (no side effects)."""
    head = text.splitlines()[0] if text.strip() else ""
    delimiter = statement.sniff_delimiter(head, _HEADERS)
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        return ParseResult()
    header = [h.strip().lower() for h in rows[0]]

    if "ticker" in header:
        return _refuse("has a Ticker column — not a DEGIRO Transactions.csv")
    wrong = _wrong_export(header)
    if wrong == WRONG_ACCOUNT:
        return _parse_account(header, rows)
    if wrong:
        return _refuse(wrong)
    idx, costs = _find_columns(header)
    missing = [k for k in _REQUIRED if k not in idx]
    if missing:
        return _refuse(
            "not a DEGIRO Transactions.csv — missing column(s): " + ", ".join(missing)
        )

    figures = [idx[k] for k in _FIGURES if k in idx] + costs
    mark = decimal_mark(_cell(row, pos) for row in rows[1:] for pos in figures)
    result = ParseResult()
    legs: list[_Leg] = []
    for i, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue  # blank line
        if _is_continuation(row, idx) or _is_non_event(row, idx):
            continue  # a wrapped product name / a zero-value bookkeeping pair
        try:
            tx = _build_tx(header, row, idx, costs, mark)
        except (IndexError, ValueError) as exc:
            result.skipped.append({
                "row": i,
                "type": _cell(row, idx.get("product")),
                "reason": str(exc),
                "date": _cell(row, idx.get("date")),
                "ticker": _cell(row, idx.get("isin")).upper(),
                "quantity": _num(_cell(row, idx.get("quantity"))),
                "amount": 0.0,
                "currency": "",
            })
            continue
        if tx.action in (TRANSFER_IN, TRANSFER_OUT):
            legs.append(_Leg(len(result.transactions), _cell(row, idx.get("time")),
                             _value(row, idx)))
        result.transactions.append(tx)
    result.transactions = _corporate_actions(result.transactions, legs)
    return result


@dataclass(frozen=True)
class _Leg:
    """A transfer-shaped row as printed: where it sits, when, what it was worth."""

    pos: int
    time: str
    value: float


# How far the two legs of one corporate action may differ in value. DEGIRO
# prints both at the same valuation; a gap past this is two unrelated moves.
_SAME_VALUE = 0.02


def _value(row: list[str], idx: dict[str, int]) -> float:
    """The row's worth in the account currency, else in its own."""
    for key in ("base_value", "local_value"):
        amount = abs(_num(_cell(row, idx.get(key))))
        if amount:
            return amount
    return 0.0


def _corporate_actions(
    transactions: list[Transaction], legs: list[_Leg]
) -> list[Transaction]:
    """Rewrite the transfer-shaped pairs that are really corporate actions.

    DEGIRO books a split, a reverse split, an ISIN change or a stock-for-stock
    merger as two untraded rows at the same minute: the old holding leaves,
    the new one arrives, both at the same valuation (a listing move — FISERV
    from NYSE to Nasdaq on 2025-11-11 in a real export — is the same shape
    with nothing changed but the exchange). Imported as transfers, the halves
    do not pair: a split left the old lot plus a second one bought at the
    market (a 10:1 on 4 shares became 40 with the cost of 76), and a new ISIN
    left the old holding open for ever beside the new one.

    One leg out and one leg in, on the same day and minute, worth the same:
    the same security at a new count is a `split` of in/out; another security
    is an exchange of the whole holding at that ratio (`mergers` keeps cost
    and purchase dates). Anything else stays the transfer it was printed as.
    """
    groups: dict[tuple[str, str], list[_Leg]] = {}
    for leg in legs:
        groups.setdefault((transactions[leg.pos].date, leg.time), []).append(leg)

    replace: dict[int, list[Transaction]] = {}
    for group in groups.values():
        outs = [g for g in group if transactions[g.pos].action == TRANSFER_OUT]
        ins = [g for g in group if transactions[g.pos].action == TRANSFER_IN]
        if len(outs) != 1 or len(ins) != 1:
            continue
        out, into = transactions[outs[0].pos], transactions[ins[0].pos]
        rows = corporate_action(out, into, outs[0].value, ins[0].value)
        if rows is None:
            continue
        if len(rows) == 1:  # a split: the out leg becomes it, the in leg goes
            replace[outs[0].pos], replace[ins[0].pos] = rows, []
        else:
            replace[outs[0].pos], replace[ins[0].pos] = rows[:1], rows[1:]

    if not replace:
        return transactions
    rewritten: list[Transaction] = []
    for pos, tx in enumerate(transactions):
        rewritten += replace.get(pos, [tx])
    return rewritten


def corporate_action(
    out: Transaction, into: Transaction, out_value: float, in_value: float
) -> list[Transaction] | None:
    """What an untraded out/in pair really was, or None for a plain transfer.

    Worth the same (within 2 %, and worth something): the same security at a
    new count is one `split` row of in/out; another security is the
    `merger_out`/`merger_in` exchange of the whole holding at that ratio. The
    same security at the same count is a listing move and stays a transfer.
    Shared with `heal.degiro_actions`, which rewrites the pairs imported
    before this existed.
    """
    worth = max(out_value, in_value)
    if worth <= 0 or abs(out_value - in_value) > worth * _SAME_VALUE:
        return None
    if out.quantity <= 0 or into.quantity <= 0:
        return None
    ratio = round(into.quantity / out.quantity, 8)
    if out.ticker == into.ticker:
        if abs(ratio - 1) < 1e-9:
            return None  # a listing move: the transfer legs net out as is
        return [
            Transaction(
                date=out.date,
                ticker=out.ticker,
                action="split",
                quantity=ratio,
                currency=out.currency,
                note=f"{out.note}: {ratio:g}:1 split",
            )
        ]
    m = mergers.Merger(out.date, out.ticker, into.ticker, ratio)
    gone, came = (Transaction(**row) for row in mergers.rows_for(m, out.currency))
    return [_noted(gone, out.note), _noted(came, into.note)]


def _noted(tx: Transaction, note: str) -> Transaction:
    """`tx` noted as the statement row it came from, plus what it became."""
    return dataclasses.replace(tx, note=f"{note}: {tx.note}")


def _refuse(reason: str) -> ParseResult:
    return ParseResult(skipped=[{"row": 1, "type": "header", "reason": reason}])


def _parse_account(header: list[str], rows: list[list[str]]) -> ParseResult:
    """The dividends in an Account.csv: gross as the price, the tax withheld as
    the fee (what the double-tax credit reads).

    The money columns are the reverse of Transactions.csv: the currency sits
    under "Variación" and the amount in the unnamed cell to its right, with the
    running balance laid out the same way beside it. Read by a column mapping,
    the balance passes for the amount (prod 2026-12-28: a withholding offered
    as a fee of the balance), so the result is `final`: no model reads the file.

    A payment is every dividend and tax line of one ISIN, value date and
    currency, summed: DEGIRO corrects one by printing it again with the sign
    turned. The value date is the day the issuer paid; the booking date trails
    it, past New Year at times, and would move the income to the next tax year.
    """
    idx = {
        key: next((i for i, h in enumerate(header) if h in names), None)
        for key, names in _ACCOUNT_HEADERS.items()
    }
    result = ParseResult(final=True)
    dividends = False
    paid: dict[tuple[str, str, str], list[_CashLine]] = {}
    for i, row in enumerate(rows[1:], start=2):
        if not _cell(row, idx["date"]):
            continue  # blank, or a description wrapped onto a second line
        what = " ".join(lexicon.plain(_cell(row, idx["description"])).split())
        if what not in _DIVIDEND + _WITHHELD:
            result.skipped.append(_cash_skip(i, row, idx, _cash_reason(what)))
            continue
        dividends = True
        try:
            line = _CashLine(i, row, what in _WITHHELD, _change(row, idx)[1])
            isin = _cell(row, idx["isin"]).upper()
            if not isin:
                raise ValueError("missing ISIN")
            currency = _change(row, idx)[0]
            if not currency:
                raise ValueError("amount column has no currency")
            day = _parse_date(_cell(row, idx["value_date"]) or _cell(row, idx["date"]))
        except ValueError as exc:
            result.skipped.append(_cash_skip(i, row, idx, str(exc)))
            continue
        paid.setdefault((day, isin, currency), []).append(line)

    for (day, isin, currency), lines in paid.items():
        gross = round(sum(x.amount for x in lines if not x.tax), 4)
        withheld = round(-sum(x.amount for x in lines if x.tax), 4)
        if gross <= 0 or not 0 <= withheld < gross:
            alone = all(x.tax for x in lines)
            result.skipped += [
                _cash_skip(x.line, x.row, idx,
                           WITHHELD_ALONE if alone else DIVIDEND_UNSETTLED)
                for x in lines
            ]
            continue
        product = next((p for x in lines if (p := _cell(x.row, idx["product"]))), "")
        result.transactions.append(Transaction(
            date=day, ticker=isin, action="dividend", price=gross,
            currency=currency, fee=withheld, note=f"degiro {product}".strip(),
        ))
    if not dividends:
        return dataclasses.replace(_refuse(WRONG_ACCOUNT), final=True)
    return result


@dataclass(frozen=True)
class _CashLine:
    """One dividend or withholding line of an Account.csv."""

    line: int
    row: list[str]
    tax: bool
    amount: float


def _change(row: list[str], idx: dict[str, int | None]) -> tuple[str, float]:
    """(currency, amount) of a cash line; the balance is never looked at."""
    pos = idx["change"]
    if pos is None:
        return "", 0.0
    return _cell(row, pos).upper(), _num(_cell(row, pos + 1))


def _cash_reason(what: str) -> str:
    if what in _FX:
        return "currency conversion — not position-affecting"
    if _TRADE.search(what):
        return ACCOUNT_TRADE
    if _FEE.search(what):
        return "fee row — add manually if you want it in cost basis"
    if _CASH.search(what):
        return "cash movement — not position-affecting"
    return "unrecognised type — not imported"


def _cash_skip(
    line: int, row: list[str], idx: dict[str, int | None], reason: str
) -> dict:
    try:
        currency, amount = _change(row, idx)
    except ValueError:
        currency, amount = "", 0.0
    return {
        "row": line,
        "type": _cell(row, idx["description"]),
        "reason": reason,
        "date": _cell(row, idx["date"]),
        "ticker": _cell(row, idx["isin"]).upper(),
        "quantity": 0.0,
        "amount": amount,
        "currency": currency,
    }


def _wrong_export(header: list[str]) -> str | None:
    """Which of DEGIRO's other exports this is, as its refusal, else None.

    Portfolio.csv is the only DEGIRO export with a combined "Symbol/ISIN"
    column; Account.csv the only one with a running balance ("Saldo") beside
    the change ("Variación").
    """
    names = set(header)
    if "symbol/isin" in names:
        return WRONG_PORTFOLIO
    if names & {"balance", "saldo"} and names & {"change", "variación", "variacion"}:
        return WRONG_ACCOUNT
    return None


def _find_columns(header: list[str]) -> tuple[dict[str, int], list[int]]:
    """Positional index of each logical column, plus every cost column.

    A money column carries its currency either in the *unnamed* cell to its
    right (the classic export) or as a suffix on its own header ("Total EUR");
    `_currency_of` reads whichever shape this file uses.
    """
    idx: dict[str, int] = {}
    for key, names in _HEADERS.items():
        for pos, name in enumerate(header):
            if name in names:
                idx[key] = pos
                break
    for pos, name in enumerate(header):
        if name.startswith("total"):
            idx.setdefault("total", pos)
        elif _is_base_value(name):
            idx.setdefault("base_value", pos)
    costs = [
        pos
        for pos, name in enumerate(header)
        if name.startswith(_COST_PREFIXES) or any(c in name for c in _COST_CONTAINS)
    ]
    return idx, costs


def _is_base_value(name: str) -> bool:
    """The account-currency value column ("Value", "Valor EUR") — not the local one."""
    if "local" in name:
        return False
    return name in ("value", "valor") or name.startswith(("value ", "valor "))


def _is_continuation(row: list[str], idx: dict[str, int]) -> bool:
    """A product name DEGIRO wrapped onto a second line: no date, no ISIN."""
    return not _cell(row, idx.get("date")) and not _cell(row, idx.get("isin"))


def _is_non_event(row: list[str], idx: dict[str, int]) -> bool:
    """A zero-price, zero-value row: one leg of a DEGIRO bookkeeping pair.

    Moving a holding between the tradeable and "NON TRADEABLE" listing of the
    same ISIN books two such rows. They net to nothing and carry no price to
    import, so they are dropped rather than filling the skip list with
    warnings about a non-event.
    """
    local = idx.get("local_value")
    if local is None or _num(_cell(row, idx.get("price"))) != 0:
        return False
    return _num(_cell(row, local)) == 0


def _is_transfer(row: list[str], idx: dict[str, int], costs: list[int]) -> bool:
    """Whether this priced row is a custody move rather than a trade.

    DEGIRO books shares leaving for another broker — and shares moving between
    two listings of the same security — as an ordinary sale at the day's market
    price. Nothing in the row says "transfer"; what says it is what the row
    lacks. Every execution DEGIRO actually sent to a market carries an order
    id, an execution venue and a charge for the privilege. A custody move
    carries none of the three, because nobody traded: the price is a valuation
    printed for the paperwork, and the shares are the same shares afterwards.

    All three must be missing, and both columns must exist in this export, so
    an older file that never had an order-id column reads every row as the
    trade it is rather than turning a whole statement into transfers.
    """
    if "order_id" not in idx or "venue" not in idx:
        return False
    if _cell(row, idx["order_id"]) or _cell(row, idx["venue"]):
        return False
    return not any(_num(_cell(row, pos)) for pos in costs)


def _cell(row: list[str], pos: int | None) -> str:
    return row[pos].strip() if pos is not None and pos < len(row) else ""


def _currency_of(header: list[str], row: list[str], pos: int | None) -> str:
    """Currency of a money column, in whichever place this export records it.

    The classic export puts it in the unnamed cell to the column's right; the
    current one bakes it into the header instead ("Costes de transacción y/o
    externos EUR"). Either reads as a bare three-letter code.
    """
    if pos is None:
        return ""
    right = _cell(row, pos + 1).upper()
    if len(right) == 3 and right.isalpha():
        return right
    name = header[pos].strip() if pos < len(header) else ""
    tail = name.rpartition(" ")[2].upper()
    return tail if len(tail) == 3 and tail.isalpha() else ""


def _fee(
    header: list[str], row: list[str], idx: dict[str, int],
    costs: list[int], currency: str,
) -> float:
    """What the trade really cost, expressed in the trade's own currency.

    DEGIRO bills every charge in the *account* currency and splits it across
    columns ("Comisión AutoFX" + "Costes de transacción"), so a USD trade
    carries EUR costs. The parts are summed and then reconciled against the
    row's own Total, which is what was actually debited: where they disagree
    the Total wins, so a cost column this parser doesn't know about still
    lands in the cost basis. Conversion uses the row's own exchange rate;
    without one, a cross-currency charge is dropped rather than mixed in.
    """
    account = _currency_of(header, row, idx.get("total")) or _currency_of(
        header, row, idx.get("base_value")
    )
    charged = 0.0
    for pos in costs:
        ccy = _currency_of(header, row, pos) or account
        if account and ccy != account:
            continue  # a charge in some third currency can't be reconciled
        charged += abs(_num(_cell(row, pos)))

    base = abs(_num(_cell(row, idx.get("base_value"))))
    total = abs(_num(_cell(row, idx.get("total"))))
    if base and total and abs(abs(total - base) - charged) > 0.02:
        charged = abs(total - base)

    if not charged or not account or account == currency:
        return charged
    rate = _num(_cell(row, idx.get("fx_rate")))
    return charged * rate if rate > 0 else 0.0


def _build_tx(
    header: list[str], row: list[str], idx: dict[str, int], costs: list[int],
    mark: str = "",
) -> Transaction:
    isin = _cell(row, idx["isin"]).upper()
    if not isin:
        raise ValueError("missing ISIN")
    date = _parse_date(_cell(row, idx["date"]))
    qty = _num(_cell(row, idx["quantity"]), mark)
    if qty == 0:
        raise ValueError("row has no quantity")
    price = _num(_cell(row, idx["price"]), mark)
    if price <= 0:
        raise ValueError(f"row has non-positive price {price:g}")
    currency = _currency_of(header, row, idx["price"])
    if not currency:
        raise ValueError("price column has no currency")

    # Guard against decimal-separator misreads: qty × price must match the
    # statement's own Local value column (same currency) within 2%.
    local_pos = idx.get("local_value")
    local = abs(_num(_cell(row, local_pos), mark)) if local_pos is not None else 0.0
    if local > 0 and _currency_of(header, row, local_pos) == currency:
        # A price the file's other numbers could not settle ("12,375" beside
        # whole amounts) is settled by the row: the reading that adds up.
        other = _other_reading(_cell(row, idx["price"]), price)
        if other and abs(abs(qty) * other - local) <= local * 0.02 < abs(
            abs(qty) * price - local
        ):
            price = other
        gross = abs(qty) * price
        if abs(gross - local) > local * 0.02:
            raise ValueError(
                f"row inconsistent: {abs(qty):g} × {price:g} = {gross:.2f} "
                f"but local value is {local:.2f}"
            )

    if _is_transfer(row, idx, costs):
        action = TRANSFER_IN if qty > 0 else TRANSFER_OUT
    else:
        action = "buy" if qty > 0 else "sell"

    return Transaction(
        date=date,
        ticker=isin,
        action=action,
        quantity=abs(qty),
        price=price,
        currency=currency,
        fee=round(_fee(header, row, idx, costs, currency), 4),
        note=f"degiro {_cell(row, idx['product'])}".strip(),
        ref=_execution(row, idx, date),
    )


def _execution(row: list[str], idx: dict[str, int], date: str) -> str:
    """What tells this execution from another of the same size and price.

    The order and the minute it filled: two orders on one day, or one order
    filled in two parts at two times, are two trades the duplicate check would
    otherwise take for one (`validate._numbered`). Two parts in the same
    minute still share it and stay with that check. Empty for a row with no
    order id, which is bookkeeping and not an execution.
    """
    time = _cell(row, idx.get("time"))
    order = _cell(row, idx.get("order_id"))
    return f"{date} {time} {order}" if time and order else ""


def _parse_date(value: str) -> str:
    """DD-MM-YYYY (or DD/MM/YYYY, or already-ISO) to ISO YYYY-MM-DD."""
    v = value.strip().split(" ", 1)[0]
    if not v:
        raise ValueError("missing date")
    parts = v.replace("/", "-").split("-")
    if len(parts) == 3:
        if len(parts[0]) == 4:
            return "-".join(parts)
        if len(parts[2]) == 4:
            return f"{parts[2]}-{int(parts[1]):02d}-{int(parts[0]):02d}"
    raise ValueError(f"unrecognised date {value!r}")


def _num(value: str, decimal: str = "") -> float:
    """Parse a locale-formatted number: "1.234,56", "1,234.56", "-2,5", "10".

    When both separators appear the rightmost one is the decimal mark. A lone
    comma before three digits ("12,375") is twelve and a bit in a Spanish file
    and twelve thousand in an English one, so `decimal`, the mark the file's
    other numbers prove (`decimal_mark`), decides. Without it the comma is a
    decimal mark unless it reads as a thousands group (a multi-digit head),
    and the Local-value cross-check catches what that guess gets wrong.
    """
    v = value.strip().replace("\xa0", "").replace(" ", "")
    if not v:
        return 0.0
    if "," in v and "." in v:
        if v.rfind(",") > v.rfind("."):
            v = v.replace(".", "").replace(",", ".")
        else:
            v = v.replace(",", "")
    elif "," in v:
        head, _, tail = v.rpartition(",")
        if v.count(",") > 1 or (len(tail) == 3 and _grouped(head, decimal)):
            v = v.replace(",", "")
        else:
            v = head + "." + tail
    elif v.count(".") > 1 or (decimal == "," and len(v.rpartition(".")[2]) == 3):
        # "1.234.567" anywhere, and "1.200" in a file whose decimals are commas.
        v = v.replace(".", "")
    try:
        return float(v)
    except ValueError:
        raise ValueError(f"unparseable number {value!r}") from None


def _grouped(head: str, decimal: str) -> bool:
    """Whether a lone comma before three digits groups thousands."""
    if decimal:
        return decimal == "."
    return len(head.lstrip("+-")) > 1


def _other_reading(value: str, read: float) -> float | None:
    """The same cell with its lone comma read the other way, if it has two."""
    for decimal in (",", "."):
        try:
            other = _num(value, decimal)
        except ValueError:
            return None
        if other != read:
            return other
    return None


_FIGURE = re.compile(r"[+-]?\d[\d.,]*")


def decimal_mark(cells) -> str:
    """The decimal mark a file's numbers prove: ",", "." or "" for neither.

    Only a number that reads one way counts: both separators at once, or one
    that is not followed by exactly three digits ("990,00", "140.5"). A file
    whose numbers point both ways proves nothing.
    """
    seen = set()
    for cell in cells:
        v = cell.strip().replace("\xa0", "").replace(" ", "")
        if not _FIGURE.fullmatch(v):
            continue
        comma, dot = v.count(","), v.count(".")
        if comma and dot:
            seen.add("," if v.rfind(",") > v.rfind(".") else ".")
        elif comma > 1 or dot > 1:
            seen.add("." if comma else ",")
        elif (comma or dot) and len(re.split("[.,]", v)[1]) != 3:
            seen.add("," if comma else ".")
    return seen.pop() if len(seen) == 1 else ""
