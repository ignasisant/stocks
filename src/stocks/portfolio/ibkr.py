"""Parse an Interactive Brokers activity-statement CSV into Transactions.

IBKR's activity statement (Performance & Reports → Statements → Activity →
CSV) is not one table: it concatenates many sections, each row prefixed with
its section name and a row kind (``Trades,Header,…`` / ``Trades,Data,…``).
Every section carries its own header row, so the columns only mean anything
relative to the most recent ``Header`` line for that section.

The statement is emitted in the account's own language. IBKR translates both
the section names and the column names ("Trades" → "Operaciones", "Symbol" →
"Símbolo") but not the row kinds (``Header``/``Data``/``Total``) nor
``DataDiscriminator``, so the skeleton is stable and only the vocabulary
moves. Sections and columns are therefore matched through alias tables,
accent- and case-insensitively (see `_SECTIONS` and the per-section column
aliases). The Spanish names for the sections this parser reads are taken from
a real es-ES statement; other locales fall through to the English names.

A file a spreadsheet saved again (";" or tabs between the cells) is read too,
under stricter rules: see `ibkr_cells`.

This parser stays strict about shape: it refuses the whole file unless some
section it understands turns up with the columns IBKR emits, so a statement
from another broker can never be half-imported by accident. Trades under
columns it cannot make out refuse the file as well: the dividends alone would
pass for the whole book.

What imports, and how:

* ``Trades``/``Operaciones``, ``DataDiscriminator == Order``, asset category
  Stocks — buys (positive quantity) and sells (negative). Per-share price is
  ``T. Price`` in the row's currency; ``Comm/Fee`` (always negative in the
  statement) becomes the fee — IBKR charges commission in the trade currency.
  ``SubTotal``/``Total``/``ClosedLot`` rows are derived lines, not events,
  and are dropped without comment.
* Other asset categories (Forex, Options, CFDs…) are skipped with a reason —
  the ledger models stock/ETF positions only.
* ``Dividends``/``Dividendos`` — the ticker is parsed from the description
  prefix ("AAPL(US03…) Cash Dividend…"); amount is the gross payment.
  Per-currency ``Total`` summary rows are dropped. A line whose description
  says "(Return of Capital)" books as a return of capital instead: no income,
  a lower cost on the position (see positions.build).
* ``Withholding Tax``/``Retención de impuestos`` — the tax withheld at source
  belongs on its dividend as the fee (the Spanish double-tax credit
  convention), so a row that can only mean one payment is put there: exactly
  one dividend and exactly one withholding row for the same ticker, day and
  currency. Anything else — a restatement, two payments on one day, a
  correction that reverses an earlier line — is left for the reader with the
  pointer it always had, because guessing which payment a second tax line
  belongs to is how a year's withholding silently doubles. Either way the row
  stays in the skipped list, so the statement can be reconciled line by line.
* ``Open Positions``/``Posiciones abiertas`` — **only when the file holds no
  movements at all**. A one-day statement, or any statement covering a period
  with no activity, has no Trades section whatsoever; what it does carry is
  the holding: ticker, quantity, average cost price, currency. Each holding
  becomes one ``transfer_in`` at that average cost, dated the statement's end
  date, noted ``ibkr snapshot <ISIN>``. A balance is not a purchase: the
  shares were owned before the file was written, and if they arrived from a
  broker this book already covers, the two legs net out instead of booking a
  sale that never happened (see stocks.portfolio.transfers). The cost basis is
  the broker's own and is exact; the date is not — shares with no departure to
  pair with land as one lot on one day, so FIFO tax lots and holding periods
  derived from them are a placeholder until a statement with real trades is
  imported over them. When the file *does* carry trades, the positions section
  is ignored: importing both would double the book.
* ``Financial Instrument Information``/``Información de instrumento
  financiero`` — not events: the ISIN and the listing venue behind each
  symbol. The ISIN is what lets a holding IBKR calls ``ASML`` be recognised as
  the one DEGIRO booked under ``NL0010273215``. The venue is what stops that
  same holding being priced as something else entirely — IBKR prints the bare
  local symbol on every market it lists, and a bare ``ASML`` is the Nasdaq ADR
  in dollars, not the Amsterdam share in euros the statement is reporting. A
  venue the map knows adds its Yahoo suffix (``ASML.AS``); one it does not
  leaves the symbol exactly as written.
* A dividend IBKR takes back ("… - Reversal", a negative amount) cancels the
  payment it reverses: neither is booked, and the corrected payment that
  usually follows stands alone. The tax lines go the same way: a refund
  cancels the tax it returns before any is put on a dividend. A reversal
  whose payment is not in this file stays listed for the reader.
* ``Corporate Actions`` — a split is handed to validation as a split row (the
  ratio is read off the shares held, and a split the book already holds is
  not written twice); a merger paid in cash ("Merged(Liquidation) FOR USD
  30.20 PER SHARE") is the sale it is. Anything else — a spin-off, a stock
  dividend, a merger paid in shares — is listed for the reader, never guessed.
* ``Fees`` — a depositary's ADR fee is a fee on its position (what the tax
  base reads as a custody cost); an account-level fee has no position and is
  listed.
* ``Transfers`` — listed, not booked: the row prices the shares at the market
  on the day they moved, which is not what they cost.
* Symbols are spelled as Yahoo spells them: a share class after a hyphen
  ("BRK B", "RCI.B" -> BRK-B, RCI-B), no trailing dot ("BP." -> BP), a Hong
  Kong number as four digits (700 -> 0700.HK).
* ``Change in Dividend Accruals``/``Modificación en los dividendos
  devengados`` — an accrual, not a payment. Listed as skipped so the reader
  sees it was read and deliberately left out; the cash dividend shows up in
  the Dividends section on the statement that covers its pay date.

Nothing here writes to the ledger; the Import page previews and commits.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field

from stocks.portfolio import ibkr_history
from stocks.portfolio.ibkr_cells import AGAIN, Cells, delimiter
from stocks.portfolio.ibkr_history import money
from stocks.portfolio.ledger import RETURN_OF_CAPITAL, Transaction
from stocks.portfolio.statement import ParseResult, parse_date
from stocks.portfolio.transfers import TRANSFER_IN

# An activity statement whose period saw nothing. Said here and to no other
# reader: from one empty day the model made up five holdings (2026-12-25).
EMPTY = "empty IBKR statement — no trades, dividends or open positions in its period"
_TITLES = (
    "activity statement", "informe de actividad", "resumen de actividad",
    "extracto de actividad",
)

# Note an open-positions holding is booked under. Validation reads it back to
# tell a balance that is already in the book from a new arrival.
SNAPSHOT_NOTE = "ibkr snapshot"

# "AAPL(US0378331005) Cash Dividend USD 0.24 per Share" -> AAPL
_DESC_TICKER = re.compile(r"^([A-Z0-9.\- ]+?)\s*\(")

# "AAPL(US0378331005) Split 4 for 1 (AAPL, APPLE INC, US0378331005)"
# and in Spanish "… Desdoblamiento 4 para 1 (…)"
_SPLIT = re.compile(
    r"\)\s+(?:Split|Desdoblamiento)\s+\d+\s+(?:for|para)\s+\d+\b", re.I
)
# "CHL(US16941M1099) Merged(Liquidation) FOR USD 30.20446 PER SHARE (CHL, …)"
_CASH_MERGER = re.compile(
    r"\)\s+Merged\(Liquidation\)\s+FOR\s+([A-Z]{3})\s+([0-9.]+)\s+PER\s+SHARE\b", re.I
)

# Reasons matched whole by the page's catalog (web/tx_text.py SKIP_REASONS).
SPLIT_ROW = "stock split — ratio derived at validation, or add manually"
CORPORATE_ACTION = "corporate action — not auto-imported; add it by hand"
SHARE_TRANSFER = (
    "share transfer — not auto-imported; add the shares by hand with what "
    "they cost"
)
ACCOUNT_FEE = "account fee — no position to book it on"
REVERSAL_NETTED = "dividend reversal — cancels a payment in this file; neither is booked"
REVERSAL_ALONE = (
    "dividend reversal — the payment it cancels is not in this file; delete "
    "that dividend by hand if it is in your book"
)
REVERSAL_IN_BOOK = (
    "dividend reversal — the payment it cancels is in your book; delete that "
    "dividend by hand"
)
TAX_REVERSED = "withholding tax — reversed by the broker; not applied"
TAX_APPLIED = (
    "withholding tax — applied as the fee on that day's dividend, for the "
    "double-tax credit"
)

# A Tokyo code as `_symbol` leaves it: "3328-T", or "285A-T".
_TOKYO = re.compile(r"\d[0-9A-Z]{3}-T")

# Two-letter country code, nine alphanumerics, check digit.
_ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")

# Logical section -> the names IBKR prints for it, normalised by `_norm`.
_SECTIONS: dict[str, tuple[str, ...]] = {
    "statement": ("statement", "extracto"),
    "trades": ("trades", "operaciones"),
    "dividends": ("dividends", "dividendos"),
    "withholding": ("withholding tax", "retencion de impuestos"),
    "positions": ("open positions", "posiciones abiertas"),
    "accruals": (
        "change in dividend accruals",
        "modificacion en los dividendos devengados",
    ),
    "instruments": (
        "financial instrument information",
        "informacion de instrumento financiero",
    ),
    "corporate": ("corporate actions", "acciones corporativas"),
    "fees": ("fees", "comisiones", "tarifas"),
    "transfers": ("transfers", "transferencias"),
}

# Column aliases, per section: one section's "Cantidad" is a share count and
# another's is a cash amount, so these can never share one table.
_TRADE_ALIASES: dict[str, tuple[str, ...]] = {
    "discriminator": ("datadiscriminator",),
    "category": ("asset category", "categoria de activo"),
    "currency": ("currency", "divisa"),
    "symbol": ("symbol", "simbolo"),
    "date": ("date/time", "fecha/hora"),
    "quantity": ("quantity", "cantidad"),
    # "Precio trans." is what IBKR prints; the other two Spanish ones are older
    # guesses kept because nothing else could be meant by them.
    "price": ("t price", "precio trans", "t precio", "precio t"),
    "fee": ("comm/fee", "comm/fee in eur", "tarifa/com", "comision", "tarifa/comision"),
    "proceeds": ("proceeds", "productos", "beneficios"),
}
_DIVIDEND_ALIASES: dict[str, tuple[str, ...]] = {
    "currency": ("currency", "divisa"),
    "date": ("date", "fecha"),
    "description": ("description", "descripcion"),
    "amount": ("amount", "cantidad", "importe"),
}
_POSITION_ALIASES: dict[str, tuple[str, ...]] = {
    "discriminator": ("datadiscriminator",),
    "category": ("asset category", "categoria de activo"),
    "currency": ("currency", "divisa"),
    "symbol": ("symbol", "simbolo"),
    "quantity": ("quantity", "cantidad"),
    "price": ("cost price", "precio de coste"),
    "basis": ("cost basis", "base de coste"),
}
_ACCRUAL_ALIASES: dict[str, tuple[str, ...]] = {
    "category": ("asset category", "categoria de activo"),
    "currency": ("currency", "divisa"),
    "symbol": ("symbol", "simbolo"),
    "date": ("pay date", "fecha de pago", "date", "fecha"),
    "quantity": ("quantity", "cantidad"),
    "amount": ("gross amount", "cantidad bruta", "net amount", "cantidad neta"),
}
_INSTRUMENT_ALIASES: dict[str, tuple[str, ...]] = {
    "symbol": ("symbol", "simbolo"),
    "isin": ("security id", "id. de seguridad", "id de seguridad"),
    "exchange": ("listing exch", "merc de cotizacion", "mercado de cotizacion"),
}

# IBKR listing venue -> Yahoo suffix. IBKR prints a bare local symbol for every
# market it lists, and Yahoo reads a bare symbol as the US line: `ASML` is the
# Nasdaq ADR in dollars, not the Amsterdam share in euros the statement is
# reporting. Booked unqualified, that holding is priced off the ADR and read as
# EUR — a silent ~15% on a position nothing in the numbers flags. US venues map
# to no suffix because there the bare symbol is right, and a code not listed
# here keeps the symbol as IBKR wrote it.
_VENUE_SUFFIX: dict[str, str] = {
    "nasdaq": "", "nasdaq nms": "", "nyse": "", "arca": "", "amex": "",
    "bats": "", "iex": "", "pink": "", "value": "", "nyseam": "",
    "aeb": ".AS", "sbf": ".PA", "enext be": ".BR", "bvl": ".LS",
    "ibis": ".DE", "ibis2": ".DE", "fwb": ".F", "swb": ".SG", "tgate": ".DE",
    "bm": ".MC", "mexi": ".MX",
    "bvme": ".MI", "bvme etf": ".MI",
    "lse": ".L", "lseetf": ".L",
    "ebs": ".SW", "vse": ".VI",
    "sfb": ".ST", "cph": ".CO", "hex": ".HE", "ose": ".OL",
    "sehk": ".HK", "tsej": ".T", "tse": ".TO", "venture": ".V",
    "asx": ".AX",
}
_CORPORATE_ALIASES: dict[str, tuple[str, ...]] = {
    "category": ("asset category", "categoria de activo"),
    "currency": ("currency", "divisa"),
    "report": ("report date", "fecha del informe", "fecha de informe"),
    "date": ("date/time", "fecha/hora"),
    "description": ("description", "descripcion"),
    "quantity": ("quantity", "cantidad"),
    "proceeds": ("proceeds", "productos", "beneficios"),
}
_FEE_ALIASES: dict[str, tuple[str, ...]] = {
    "subtitle": ("subtitle", "subtitulo"),
    "currency": ("currency", "divisa"),
    "date": ("date", "fecha"),
    "description": ("description", "descripcion"),
    "amount": ("amount", "cantidad", "importe"),
}
_TRANSFER_ALIASES: dict[str, tuple[str, ...]] = {
    "category": ("asset category", "categoria de activo"),
    "currency": ("currency", "divisa"),
    "symbol": ("symbol", "simbolo"),
    "date": ("date", "fecha"),
    "quantity": ("qty", "quantity", "cant", "cantidad"),
    "amount": ("market value", "valor de mercado"),
}
_ALIASES = {
    "corporate": _CORPORATE_ALIASES,
    "fees": _FEE_ALIASES,
    "transfers": _TRANSFER_ALIASES,
    "trades": _TRADE_ALIASES,
    "dividends": _DIVIDEND_ALIASES,
    "positions": _POSITION_ALIASES,
    "accruals": _ACCRUAL_ALIASES,
    "withholding": _DIVIDEND_ALIASES,
    "instruments": _INSTRUMENT_ALIASES,
}

# What each section must name before the file counts as an IBKR statement.
_REQUIRED = {
    "trades": ("category", "symbol", "quantity", "price"),
    "dividends": ("date", "description", "amount"),
    "positions": ("symbol", "quantity"),
}

# Asset categories the ledger models. IBKR files ETFs under "Stocks" in
# English and under "Acciones" in Spanish, so one word covers both here.
_EQUITY = ("stocks", "acciones", "etfs")

_MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}
# "Septiembre 14, 2026" / "September 14, 2026"
_LONG_DATE = re.compile(r"([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _norm(text: str | None) -> str:
    """Lowercase, unaccented, dot- and space-collapsed — the matching key.

    Accents go because a statement may be re-encoded on its way here, and
    dots because IBKR writes "T. Price" and "Mult." with them but its own
    translations do not agree on where they land.
    """
    stripped = unicodedata.normalize("NFKD", (text or "").strip().lower())
    bare = "".join(c for c in stripped if not unicodedata.combining(c))
    return " ".join(bare.replace(".", " ").split())


@dataclass
class _Section:
    """One section's current header: where each logical column sits."""

    key: str
    cols: dict[str, int] = field(default_factory=dict)
    cells: Cells = field(default_factory=Cells)

    def get(self, row: list[str], name: str) -> str:
        i = self.cols.get(name)
        if i is None or i >= len(row):
            return ""
        return row[i].strip()


def _section_key(name: str) -> str:
    n = _norm(name)
    for key, names in _SECTIONS.items():
        if n in names:
            return key
    return ""


def _columns(key: str, header: list[str]) -> dict[str, int]:
    """Logical column -> index, from this section's header row."""
    names = [_norm(c) for c in header]
    cols: dict[str, int] = {}
    for logical, aliases in _ALIASES.get(key, {}).items():
        for alias in aliases:
            if alias in names:
                cols[logical] = names.index(alias)
                break
    return cols


def _symbol(raw: str) -> str:
    """A symbol as IBKR prints it, spelled the way Yahoo lists it.

    IBKR marks a share class with a space or a dot ("BRK B", "RCI.B") where
    Yahoo writes a hyphen, and ends some London lines in a dot ("BP."). Left as
    printed, the venue suffix lands on a name nobody quotes ("BP..L",
    "RCI.B.TO") and the row is refused.
    """
    return re.sub(r"[.\s]+", "-", raw.strip().upper().rstrip(". "))


# The logical columns that hold a number, in any section.
_NUMBERS = ("quantity", "price", "fee", "proceeds", "amount", "basis")


def _cells(rows: list[list[str]], sep: str) -> Cells:
    """How this file writes its numbers and dates, from all of them at once."""
    numbers: list[str] = []
    dates: list[str] = []
    sections: dict[str, _Section] = {}
    for row in rows:
        if len(row) < 3:
            continue
        name, kind, rest = row[0], row[1], row[2:]
        if kind == "Header":
            key = _section_key(name)
            sections[name] = _Section(key, _columns(key, rest))
        elif kind == "Data" and name in sections:
            section = sections[name]
            numbers += [section.get(rest, n) for n in _NUMBERS]
            dates.append(section.get(rest, "date"))
    # IBKR prints a tiny commission as "-1.3E-05": read as the number it is.
    return Cells.of(sep, numbers, dates, money)


def parse_csv(text: str) -> ParseResult:
    """Parse IBKR activity-statement CSV text into a ParseResult (no writes).

    A Transaction History report (one flat cash-event section) goes to
    `ibkr_history`: the skeleton is the same, the sections are not.
    """
    if ibkr_history.is_history(text):
        return ibkr_history.parse_csv(text)
    result = ParseResult()
    sections: dict[str, _Section] = {}  # raw section name -> resolved header
    recognised = False
    positions: list[tuple[int, _Section, list[str]]] = []
    later: list[tuple[int, _Section, list[str]]] = []  # read after the holdings
    reversals: list[dict] = []
    dates: dict[str, str] = {}  # "period" / "generated" / "only" -> ISO day
    titled = asked = False  # an activity statement; it has a section we read
    unread = False  # trades under columns we cannot make out
    isins: dict[str, str] = {}  # symbol -> ISIN, from the instrument table
    venues: dict[str, str] = {}  # symbol -> Yahoo suffix for its listing

    sep = delimiter(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=sep))
    cells = _cells(rows, sep)
    for i, row in enumerate(rows, start=1):
        if len(row) < 3:
            continue
        name, kind, rest = row[0], row[1], row[2:]
        key = _section_key(name)
        if kind == "Header":
            section = _Section(key, _columns(key, rest), cells)
            sections[name] = section
            need = _REQUIRED.get(key)
            asked = asked or need is not None
            # A section can appear more than once with different headers (the
            # NAV block has two); the one that names what we need wins.
            if need and all(c in section.cols for c in need):
                recognised = True
            elif need:
                sections[name] = _Section(key)  # header we cannot read
            continue
        if kind != "Data" or name not in sections:
            continue
        section = sections[name]
        if section.key == "statement":
            _statement_date(rest, dates)
            titled = titled or (
                _norm(rest[0]) in ("title", "titulo")
                and _norm(" ".join(rest[1:])) in _TITLES
            )
        elif section.key == "trades" and not section.cols:
            unread = True
        elif section.key == "trades":
            _trade_row(i, section, rest, result)
        elif section.key == "dividends":
            _dividend_row(i, section, rest, result, reversals)
        elif section.key == "withholding":
            _withholding_row(i, section, rest, result)
        elif section.key == "accruals":
            _accrual_row(i, section, rest, result)
        elif section.key == "positions":
            positions.append((i, section, rest))
        elif section.key in ("corporate", "fees", "transfers"):
            later.append((i, section, rest))
        elif section.key == "instruments":
            symbol, isin = section.get(rest, "symbol"), section.get(rest, "isin")
            if symbol and _ISIN.fullmatch(isin):
                isins[_symbol(symbol)] = isin.upper()
            if symbol:
                suffix = _VENUE_SUFFIX.get(_norm(section.get(rest, "exchange")))
                if suffix:
                    venues[_symbol(symbol)] = suffix

    # Only when no section it reads is there: one with a header it cannot make
    # out is a changed layout, which the model may still read.
    if titled and not asked:
        return ParseResult(final=True, skipped=[{
            "row": 1, "type": "", "reason": EMPTY,
            "date": dates.get("only", ""),
        }])
    # Dividends or holdings without the trades beside them are half a book that
    # looks whole, so trades it cannot read turn the file down too.
    if unread or not recognised:
        return ParseResult(
            skipped=[{
                "row": 1,
                "type": "header",
                "reason": (
                    "not an IBKR activity statement — no Trades/Dividends/"
                    "Open Positions section with the expected columns"
                ),
            }]
        )
    if cells.refusal:
        return cells.refused()
    result.final = cells.resaved
    net_reversals(result, reversals)
    _pair_withholding(result)
    # The period the statement covers is what the holdings are valued on; the
    # moment the file was generated is a fallback, and it is a day later when
    # the statement is cut overnight.
    _positions(
        positions, result, dates.get("period") or dates.get("generated", ""), isins
    )
    # After the holdings, so a fee or a cash merger never makes a statement
    # with no trades read as one that carries its own (`_positions`).
    splits: dict[tuple[str, str], dict] = {}
    for i, section, rest in later:
        if section.key == "corporate":
            _corporate_row(i, section, rest, result, splits)
        elif section.key == "fees":
            _fee_row(i, section, rest, result)
        else:
            _transfer_row(i, section, rest, result)
    # Last, because the instrument table is at the end of the file: the trades
    # above were booked before their listing venue was known.
    _qualify_listings(result, venues)
    return result


def _qualify_listings(result: ParseResult, venues: dict[str, str]) -> None:
    """Point each booked symbol at the listing the statement actually reports.

    A no-op for a US book, where the bare symbol is the right one, and for any
    venue `_VENUE_SUFFIX` does not know. The skipped rows keep the symbol IBKR
    printed: they are the audit trail of what the file said, not holdings. Two
    kinds are compared with the book and take its label, below.
    """
    def listed(ticker: str) -> str:
        suffix = venues.get(ticker.upper())
        if not suffix or ticker.upper().endswith(suffix):
            return ticker
        # IBKR prints a Tokyo code with its suffix on: 3328.T, here 3328-T.
        if suffix == ".T" and _TOKYO.fullmatch(ticker):
            ticker = ticker[:-2]
        # Yahoo lists a Hong Kong number as four digits: 700 is 0700.HK.
        if suffix == ".HK" and ticker.isdigit():
            ticker = ticker.zfill(4)
        return ticker + suffix

    for tx in result.transactions:
        tx.ticker = listed(tx.ticker)
    # A split row is still to be booked (`validate.resolve_splits`), under the
    # label its shares are held on.
    # So is a reversal, and the payment it took out, by the book that may
    # still hold that payment (`still_booked`).
    for row in result.skipped:
        if row.get("ticker") and row.get("reason") in (
            SPLIT_ROW, REVERSAL_NETTED, REVERSAL_ALONE
        ):
            row["ticker"] = listed(row["ticker"])
    for _, gone in result.cancelled:
        gone.ticker = listed(gone.ticker)


# ------------------------------------------------------------------- sections
def _statement_date(row: list[str], into: dict[str, str]) -> None:
    """Record the statement's Period and WhenGenerated days, when readable.

    Both are free text ("Septiembre 14, 2026", or a range), so the *last*
    date in the line is taken: a period that spans months ends on the day the
    positions were valued, which is the one an opening snapshot belongs on.
    A period of a single day is kept as `only` too.
    """
    which = {
        "period": "period", "periodo": "period", "whengenerated": "generated",
    }.get(_norm(row[0]))
    if not which:
        return
    value = " ".join(row[1:])
    iso = _ISO_DATE.findall(value)
    if iso:
        into[which] = iso[-1]
        if which == "period" and len(iso) == 1:
            into["only"] = iso[0]
        return
    long = _LONG_DATE.findall(value)
    for month_name, day, year in reversed(long):
        month = _MONTHS.get(_norm(month_name))
        if month:
            into[which] = f"{int(year):04d}-{month:02d}-{int(day):02d}"
            if which == "period" and len(long) == 1:
                into["only"] = into[which]
            return


def _trade_row(
    line: int, section: _Section, row: list[str], result: ParseResult
) -> None:
    if "discriminator" in section.cols and section.get(row, "discriminator") != "Order":
        return  # ClosedLot / SubTotal / Total — derived lines, not events
    category = section.get(row, "category")
    ticker = section.get(row, "symbol")
    cells = section.cells
    qty = cells.shown(section.get(row, "quantity"))
    try:
        if _norm(category) not in _EQUITY:
            raise ValueError(f"asset category {category or '?'} — not auto-imported")
        if not ticker:
            raise ValueError("missing symbol")
        ticker = _symbol(ticker)
        date = cells.date(section.get(row, "date").split(",", 1)[0])
        qty = cells.money(section.get(row, "quantity"))
        price = cells.money(section.get(row, "price"))
        if qty == 0:
            raise ValueError("trade row has no quantity")
        if price <= 0:
            raise ValueError(f"trade row has non-positive price {price:g}")
        action = "buy" if qty > 0 else "sell"
        cells.settle(
            action, section.get(row, "quantity"), section.get(row, "price"),
            section.get(row, "proceeds"), ticker,
        )
        result.transactions.append(
            Transaction(
                date=date,
                ticker=ticker,
                action=action,
                quantity=abs(qty),
                price=price,
                currency=section.get(row, "currency") or "USD",
                fee=abs(cells.amount(section.get(row, "fee"))),
                note="ibkr",
            )
        )
    except ValueError as exc:
        result.skipped.append(
            _skip(line, section, row, category or "trade", str(exc), ticker, qty)
        )


# How a Dividends line says the payment was capital, not income — matched
# against _norm(description), so unaccented.
_CAPITAL_RETURN = ("return of capital", "devolucion de capital", "retorno del capital")


def _dividend_row(
    line: int, section: _Section, row: list[str], result: ParseResult,
    reversals: list[dict],
) -> None:
    currency = section.get(row, "currency")
    if not currency or _norm(currency).startswith("total"):
        return  # per-currency summary line
    desc = section.get(row, "description")
    try:
        m = _DESC_TICKER.match(desc)
        if not m:
            raise ValueError(f"cannot read ticker from description {desc!r}")
        action = (
            RETURN_OF_CAPITAL
            if any(k in _norm(desc) for k in _CAPITAL_RETURN)
            else "dividend"
        )
        amount = section.cells.amount(section.get(row, "amount"))
        if amount < 0:
            # IBKR taking a payment back: it cancels one, it is not one.
            entry = _skip(line, section, row, "dividend reversal", REVERSAL_ALONE,
                          _symbol(m.group(1)), 0.0)
            entry["action"] = action
            entry["amount"] = amount
            entry["date"] = section.cells.date(section.get(row, "date"))
            result.skipped.append(entry)
            reversals.append(entry)
            return
        if amount == 0:
            raise ValueError(f"{action} amount {amount:g} is not positive")
        result.transactions.append(
            Transaction(
                date=section.cells.date(section.get(row, "date")),
                ticker=_symbol(m.group(1)),
                action=action,
                price=amount,
                currency=currency,
                note="ibkr",
            )
        )
    except ValueError as exc:
        result.skipped.append(
            _skip(line, section, row, "dividend", str(exc), "", 0.0)
        )


def _withholding_row(
    line: int, section: _Section, row: list[str], result: ParseResult
) -> None:
    currency = section.get(row, "currency")
    if not currency or _norm(currency).startswith("total"):
        return
    m = _DESC_TICKER.match(section.get(row, "description"))
    date = section.get(row, "date")
    reason = (
        "withholding tax — set it as the fee on the matching dividend "
        "row for the double-tax credit"
    )
    amount = 0.0
    try:
        amount = section.cells.amount(section.get(row, "amount"))
        if section.cells.resaved:
            date = section.cells.date(date)  # the day its dividend is keyed by
    except ValueError as exc:
        reason = f"withholding tax — {exc}"
    result.skipped.append({
        "row": line,
        "type": "withholding tax",
        "reason": reason,
        "date": date,
        "ticker": _symbol(m.group(1)) if m else "",
        "quantity": 0.0,
        "amount": amount,
        "currency": currency,
    })


def net_reversals(result: ParseResult, reversals: list[dict]) -> None:
    """Take out the payment each reversal cancels, and the tax a refund returns.

    IBKR restates a dividend as three lines: the payment, the same amount
    negative ("- Reversal"), and the corrected payment. Booking the two
    positive lines counts the income twice. The reversed one is the payment of
    the same security and currency for the same amount, on the reversal's own
    day when there is one, else the latest before it. Its tax line is returned
    the same way, as a positive amount that cancels a tax of that size.

    One with no payment to cancel keeps its place in the skipped list: the
    payment may sit in an earlier statement, already in the book.
    """
    for back in sorted(reversals, key=lambda r: r.get("date", "")):
        day, amount = back.get("date", ""), -float(back.get("amount") or 0.0)
        action = back.pop("action", "dividend")  # the reader's own note
        paid = [
            t for t in result.transactions
            if t.action == action
            and t.ticker == back.get("ticker")
            and t.currency.upper() == str(back.get("currency", "")).upper()
            and abs(t.price - amount) < 0.005
            and t.date <= day
        ]
        if not paid:
            continue
        gone = max(paid, key=lambda t: t.date)
        result.transactions = [t for t in result.transactions if t is not gone]
        result.cancelled.append((back, gone))
        back["reason"] = REVERSAL_NETTED

    taxes = [r for r in result.skipped if r.get("type") == "withholding tax"]
    for refund in taxes:
        returned = float(refund.get("amount") or 0.0)
        if returned <= 0 or refund.get("reason") == TAX_REVERSED:
            continue
        charged = [
            r for r in taxes
            if r.get("reason") != TAX_REVERSED
            and (r.get("ticker"), r.get("currency")) == (
                refund.get("ticker"), refund.get("currency"))
            and abs(float(r.get("amount") or 0.0) + returned) < 0.005
            and r.get("date", "") <= refund.get("date", "")
        ]
        if not charged:
            continue
        for row in (max(charged, key=lambda r: r.get("date", "")), refund):
            row["reason"] = TAX_REVERSED


def still_booked(result: ParseResult, book: list[Transaction]) -> int:
    """Mark each reversal whose cancelled payment `book` still holds.

    A statement imported before reversals were read left both payments in the
    book, the cancelled one and the corrected one, and nothing in the ledger
    tells them apart: only the statement does. The cancelled payment is the
    broker's own row of that security, currency, day and amount, when the book
    holds more of them than this file keeps. A reversal with no payment in the
    file is looked for on its own day. Returns how many were marked; the rows
    are the reader's to delete (`REVERSAL_IN_BOOK`), so a marked reversal
    carries the day and the amount of the payment it names.
    """
    from stocks.portfolio.fees import broker_of
    from stocks.portfolio.validate import _label

    def same(t: Transaction, ticker: str, currency: str, day: str, paid: float):
        return (
            t.action == "dividend"
            and _label(t.ticker) == _label(ticker)
            and t.currency.upper() == currency.upper()
            and t.date == day
            and abs(t.price - paid) < 0.005
        )

    mine = [t for t in book if broker_of(t) == "ibkr"]
    netted = {id(back): gone for back, gone in result.cancelled}
    marked = 0
    for back in result.skipped:
        if back.get("reason") not in (REVERSAL_NETTED, REVERSAL_ALONE):
            continue
        gone = netted.get(id(back))
        key = (
            (gone.ticker, gone.currency, gone.date, gone.price) if gone else (
                str(back.get("ticker", "")), str(back.get("currency", "")),
                str(back.get("date", "")), -float(back.get("amount") or 0.0))
        )
        kept = sum(same(t, *key) for t in result.transactions)
        if sum(same(t, *key) for t in mine) > kept:
            # The row to delete, as the book shows it: its day and what it paid.
            back.update(reason=REVERSAL_IN_BOOK, date=key[2], amount=key[3])
            marked += 1
    return marked


def _pair_withholding(result: ParseResult) -> None:
    """Fold each unambiguous withholding row into the dividend it taxes.

    Without this the year reads its gross as its net: `dividends.by_year`
    takes the withheld tax from the dividend row's fee, and nothing else in
    the app ever looks at the skipped list. The pairing is deliberately timid
    — one dividend and one tax line for the same (ticker, day, currency) — so
    a restated payment is never netted against the wrong line; those keep the
    pointer that asks the reader to place them.
    """
    taxes: dict[tuple[str, str, str], list[dict]] = {}
    for row in result.skipped:
        if row.get("type") != "withholding tax" or row.get("reason") == TAX_REVERSED:
            continue
        key = (row.get("ticker", ""), row.get("date", ""), row.get("currency", ""))
        if all(key):
            taxes.setdefault(key, []).append(row)

    dividends: dict[tuple[str, str, str], list[Transaction]] = {}
    for tx in result.transactions:
        if tx.action == "dividend":
            dividends.setdefault((tx.ticker, tx.date, tx.currency), []).append(tx)

    for key, rows in taxes.items():
        paid = dividends.get(key, [])
        if len(rows) != 1 or len(paid) != 1 or paid[0].fee:
            continue
        # A tax is money out. A positive line is a refund of one, and put on a
        # dividend as its fee it would read as tax paid.
        amount = -(rows[0].get("amount") or 0.0)
        if amount <= 0:
            continue
        paid[0].fee = amount
        rows[0]["reason"] = TAX_APPLIED


def _corporate_row(
    line: int, section: _Section, row: list[str], result: ParseResult,
    splits: dict[tuple[str, str], dict],
) -> None:
    """A split, a merger paid in cash, or a line for the reader to place."""
    category = section.get(row, "category")
    if not category or _norm(category).startswith("total"):
        return
    if _norm(section.get(row, "report")).startswith("closed lot"):
        return  # the lots a cash merger closed: the same shares, itemised
    desc = section.get(row, "description")
    named = _DESC_TICKER.match(desc)
    ticker = _symbol(named.group(1)) if named else ""
    entry = _skip(line, section, row, "corporate action", CORPORATE_ACTION, ticker, 0.0)
    cells = section.cells
    try:
        entry["quantity"] = qty = cells.money(section.get(row, "quantity"))
        day = cells.date(section.get(row, "date").split(",", 1)[0])
    except ValueError:
        result.skipped.append(entry)
        return
    entry["date"] = day
    cash = _CASH_MERGER.search(desc)
    equity = _norm(category) in _EQUITY and bool(ticker)
    if equity and _SPLIT.search(desc) and qty:
        # IBKR prints an uneven split as two lines, the old shares out and the
        # new ones in: one event, and the ratio is in their sum.
        seen = splits.get((ticker, day))
        if seen is not None:
            seen["quantity"] += qty
            return
        entry.update(type="stock split", reason=SPLIT_ROW, broker="ibkr")
        splits[(ticker, day)] = entry
    elif equity and cash and qty < 0:
        proceeds = cells.shown(section.get(row, "proceeds"))
        price = proceeds / -qty if proceeds > 0 else money(cash.group(2))
        if price > 0:
            result.transactions.append(
                Transaction(
                    date=day, ticker=ticker, action="sell", quantity=-qty,
                    price=price,
                    currency=section.get(row, "currency") or cash.group(1).upper(),
                    note="ibkr cash merger",
                )
            )
            return
    result.skipped.append(entry)


def _fee_row(
    line: int, section: _Section, row: list[str], result: ParseResult
) -> None:
    """A depositary's ADR fee as a fee on its position; any other is listed."""
    currency = section.get(row, "currency")
    head = section.get(row, "subtitle") or currency
    if not currency or _norm(head).startswith("total") or _norm(currency).startswith(
        "total"
    ):
        return
    desc = section.get(row, "description")
    named = _DESC_TICKER.match(desc)
    ticker = _symbol(named.group(1)) if named else ""
    entry = _skip(line, section, row, "fee", ACCOUNT_FEE, ticker, 0.0)
    try:
        amount = section.cells.amount(section.get(row, "amount"))
        day = section.cells.date(section.get(row, "date"))
    except ValueError:
        result.skipped.append(entry)
        return
    if ticker and amount < 0 and ibkr_history._ADR.search(desc):
        result.transactions.append(
            Transaction(
                date=day, ticker=ticker, action="fee", price=-amount,
                currency=currency, note="ibkr ADR custody",
            )
        )
        return
    result.skipped.append(entry)


def _transfer_row(
    line: int, section: _Section, row: list[str], result: ParseResult
) -> None:
    """Shares moved in or out: said, never booked.

    The row prices them at the market on the day they moved. Booked at that,
    a later sale would be taxed on a cost nobody paid.
    """
    category = section.get(row, "category")
    ticker = section.get(row, "symbol")
    if not ticker or _norm(category).startswith("total"):
        return
    qty = section.cells.shown(section.get(row, "quantity"))
    result.skipped.append(
        _skip(line, section, row, "transfer", SHARE_TRANSFER, _symbol(ticker), qty)
    )


def _accrual_row(
    line: int, section: _Section, row: list[str], result: ParseResult
) -> None:
    """An accrued dividend: announced, not yet paid. Read, then left out."""
    ticker = section.get(row, "symbol")
    category = section.get(row, "category")
    if not ticker or _norm(category).startswith("total"):
        return  # the section's own opening/closing balance lines
    result.skipped.append({
        "row": line,
        "type": "accrued dividend",
        "reason": (
            "accrued dividend — not cash yet; it imports from the Dividends "
            "section of the statement covering its pay date"
        ),
        "date": section.get(row, "date"),
        "ticker": ticker.upper(),
        "quantity": section.cells.shown(section.get(row, "quantity")),
        "amount": section.cells.shown(section.get(row, "amount")),
        "currency": section.get(row, "currency").upper(),
    })


def _positions(
    rows: list[tuple[int, _Section, list[str]]],
    result: ParseResult,
    as_of: str,
    isins: dict[str, str] | None = None,
) -> None:
    """Open holdings as arriving shares — only for a statement with no movements.

    A statement that covers a period with activity carries those trades, and
    the same shares must not arrive twice; there, the holdings are the closing
    balance of what was just imported and are dropped silently. It is the
    statement with nothing in it — a single day, a quiet week — where the
    positions block is the only thing that says what is held, and turning it
    into dated lots is the only way that file can enter the ledger at all.

    They import as `transfer_in`, not as buys, because that is what a balance
    is: shares that were already owned before this file was written. Nobody
    bought them on the statement date, and a book that already holds them —
    because the broker they came from *was* imported — must not gain a second
    copy. stocks.portfolio.transfers nets those against the departure and
    promotes the rest to opening lots, so a first-ever import still behaves
    exactly as it used to. `price` is IBKR's own average cost, which is the
    basis the shares carry in; the ISIN from the instrument table rides along
    in the note so the same security can be recognised under a broker label
    that spells it differently.
    """
    if not rows:
        return
    # A trade refused for its numbers is still a movement: with the balance in
    # its place, the clean export the reader is sent for would double the book.
    if result.transactions or any(AGAIN in s["reason"] for s in result.skipped):
        result.skipped.append({
            "row": rows[0][0],
            "type": "open positions",
            "reason": (
                f"{len(rows)} holdings listed — this statement carries its own "
                "trades, so the positions block is their closing balance, not "
                "a separate purchase"
            ),
            "date": as_of, "ticker": "", "quantity": 0.0,
            "amount": 0.0, "currency": "",
        })
        return
    for line, section, row in rows:
        if "discriminator" in section.cols:
            if section.get(row, "discriminator") != "Summary":
                continue  # Lot / Total breakdowns of the same holding
        category = section.get(row, "category")
        ticker = section.get(row, "symbol")
        cells = section.cells
        qty = cells.shown(section.get(row, "quantity"))
        try:
            if not as_of:
                raise ValueError(
                    "statement has no period date to put the opening lot on"
                )
            if _norm(category) not in _EQUITY:
                raise ValueError(
                    f"asset category {category or '?'} — not auto-imported"
                )
            if not ticker:
                raise ValueError("missing symbol")
            ticker = _symbol(ticker)
            qty = cells.money(section.get(row, "quantity"))
            if qty <= 0:
                raise ValueError(f"holding has no positive quantity ({qty:g})")
            price = cells.money(section.get(row, "price"))
            cells.settle(
                TRANSFER_IN, section.get(row, "quantity"), section.get(row, "price"),
                section.get(row, "basis"), ticker,
            )
            if price <= 0:
                # Some locales round the per-share cost away; the basis is
                # always there and divides back to the same number.
                price = cells.money(section.get(row, "basis")) / qty
            if price <= 0:
                raise ValueError("holding has no cost price")
            isin = (isins or {}).get(ticker.upper(), "")
            result.transactions.append(
                Transaction(
                    date=parse_date(as_of),
                    ticker=ticker,
                    action=TRANSFER_IN,
                    quantity=qty,
                    price=price,
                    currency=section.get(row, "currency") or "USD",
                    note=f"{SNAPSHOT_NOTE} {isin}".strip(),
                )
            )
        except ValueError as exc:
            result.skipped.append(
                _skip(line, section, row, category or "open position", str(exc),
                      ticker, qty)
            )


def _skip(
    line: int, section: _Section, row: list[str], rtype: str, reason: str,
    ticker: str, qty: float,
) -> dict:
    return {
        "row": line,
        "type": rtype,
        "reason": reason,
        "date": section.get(row, "date").split(",", 1)[0],
        "ticker": ticker.upper(),
        "quantity": qty,
        "amount": section.cells.shown(
            section.get(row, "amount") or section.get(row, "proceeds")
            or section.get(row, "basis")
        ),
        "currency": section.get(row, "currency").upper(),
    }
