"""The contract every broker-statement parser shares.

Each broker gets its own module (revolut, trading212, degiro, ibkr, …) because
each export is its own dialect — positional currency columns in DEGIRO,
sections in IBKR, locale-formatted numbers almost everywhere. What they have
in common is this module: the result type they all return, the primitives for
reading a money or date cell, and — for the DictReader-shaped exports — the
row loop itself.

This lived in `revolut.py` until every other parser ended up importing
`ParseResult`, `_money` and `_parse_date` from it, which made the first broker
we happened to support look like the base class for all of them. It isn't;
this module is.

Two layers, use whichever fits the dialect:

* **Primitives** — `ParseResult`, `money`, `parse_date`, `resolve_columns`,
  `Row`, plus the `implied_fee` / `check_consistency` pair that turns a
  cash total into a commission. The positional and section-based parsers use
  these and drive their own loop.
* **`parse_csv(text, fmt)`** — the whole DictReader pipeline for exports that
  are one flat row per event: resolve columns, refuse the file if a required
  one is absent, map each row's type to a ledger action, build or skip. A
  broker supplies a `CsvFormat` describing only what differs.

Nothing here writes to the ledger; callers preview a ParseResult and commit.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from stocks.fuzzy import fuzzy_ratio
from stocks.portfolio import consistency
from stocks.portfolio.ledger import Transaction


@dataclass
class ParseResult:
    """Outcome of parsing one statement: importable rows plus a human-readable
    audit of everything that was left out."""

    transactions: list[Transaction] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)  # {row, type, reason}
    # (the skipped reversal, the payment of this file it took out): what the
    # statement says was never paid, for a book that already holds it.
    cancelled: list[tuple[dict, Transaction]] = field(default_factory=list)
    # code -> ISIN, where the statement prints both on one line (a holdings
    # table). Not the rows' own: the ISIN names the security a broker code
    # stands for, which is how its home listing is found (symbols.symbol_for_code).
    isins: dict[str, str] = field(default_factory=dict)
    # ticker -> what the statement calls it, for the preview to show while no
    # source of the app's own knows the name.
    names: dict[str, str] = field(default_factory=dict)
    # code -> shares the statement itself says are held at its end (a holdings
    # table). What the trades must add up to: validate() warns when they do not.
    holdings: dict[str, float] = field(default_factory=dict)
    # ticker -> how much the statement itself says the holding changed over its
    # period (reconcile.Stated.net). Unlike `holdings`, true of a statement
    # that opens with coins already held.
    moved: dict[str, float] = field(default_factory=dict)
    # ticker -> what it says was held when that period began.
    opening: dict[str, float] = field(default_factory=dict)
    # ticker -> coins read right and still left out, no price being known for
    # their day: missing from the book, but not from the reading.
    unpriced: dict[str, float] = field(default_factory=dict)
    # Logical key -> the header it was linked to by likeness, not by name.
    linked: dict[str, str] = field(default_factory=dict)
    # Logical key -> the header expected for it, where a file that is otherwise
    # this broker's (`nearly`) has none: its export changed.
    missing: dict[str, str] = field(default_factory=dict)
    # The headers that same file does have, each already some key's.
    used: frozenset[str] = frozenset()
    # Currencies in which no trade's shares × price is the total printed beside
    # it. Nothing in the file says which one is off: validate() asks.
    unsettled: set[str] = field(default_factory=set)
    # The parser knows this file and what is wrong with it: no other reader may
    # book the rows it left out (ibkr_cells).
    final: bool = False

    @property
    def summary(self) -> str:
        n = len(self.transactions)
        return f"{n} importable, {len(self.skipped)} skipped"


# The parsers that note a row "<broker> <the instrument's name>".
_NAMING = ("degiro ", "clicktrade ", "trade_republic ")


def printed_names(result: ParseResult) -> dict[str, str]:
    """ticker -> the name the statement prints for it, column or note."""
    names = dict(result.names)
    for tx in result.transactions:
        if tx.ticker in names or tx.action not in ("buy", "sell"):
            continue
        for prefix in _NAMING:
            if (tx.note or "").startswith(prefix):
                name = tx.note.removeprefix(prefix).strip()
                if name:
                    names[tx.ticker] = name
    return names


# ------------------------------------------------------------------ primitives
# Tried in order against an upload. utf-8-sig covers UTF-8 with or without the
# BOM Excel writes; cp1252 is what a Windows-authored European export is, and
# it is a superset of latin-1 over the bytes brokers actually emit (curly
# quotes, the euro sign). The last one decodes any byte sequence, so `decode`
# always returns.
ENCODINGS = ("utf-8-sig", "cp1252")


def decode(data: bytes) -> str:
    """Statement text from upload bytes, whatever the export was saved as.

    Every caller used to hard-code `utf-8-sig`, so an export in a Windows
    codepage — a Spanish broker's "Comisión" column, a name with an accent —
    raised UnicodeDecodeError out of the parser and reached the reader as a
    crash page rather than as a statement.
    """
    for encoding in ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode(ENCODINGS[-1], errors="replace")


def money(value: str | None) -> float:
    """Parse a money/number field: strip currency symbols and thousands commas.

    US formatting only — "1.234,56" reads as 1.23456 here, so exports in a
    European locale must normalise before calling (see degiro._num).
    """
    v = (value or "").strip()
    if not v:
        return 0.0
    kept = [c for c in v if c.isdigit() or c in ".-"]
    cleaned = "".join(kept)
    if cleaned in ("", "-", ".", "-."):
        return 0.0
    return float(cleaned)


def parse_date(value: str | None) -> str:
    """ISO YYYY-MM-DD from a date or ISO-timestamp field."""
    v = (value or "").strip()
    if not v:
        raise ValueError("missing date")
    # ISO timestamp "2023-01-03T14:30:00.000Z" -> "2023-01-03"; plain date passes.
    head = v.split("T", 1)[0].split(" ", 1)[0]
    parts = head.split("-")
    if len(parts) == 3 and len(parts[0]) == 4:
        return head
    raise ValueError(f"unrecognised date {v!r}")


def resolve_columns(
    fieldnames: Sequence[str], aliases: Mapping[str, tuple[str, ...]]
) -> dict[str, str]:
    """Map logical keys to the export's actual header names.

    Matching is case-insensitive and whitespace-tolerant; the first alias that
    is present wins, and a key with no match is simply absent from the result.
    """
    lower = {name.strip().lower(): name for name in fieldnames if name}
    resolved: dict[str, str] = {}
    for key, names in aliases.items():
        for alias in names:
            if alias in lower:
                resolved[key] = lower[alias]
                break
    # What is left, by the name without its trimmings: "Time (UTC)" is "Time".
    # Two headers that come down to one name are told apart by neither.
    claimed = set(resolved.values())
    plain: dict[str, list[str]] = {}
    for name in fieldnames:
        if name and name not in claimed:
            plain.setdefault(plain_header(name), []).append(name)
    for key, names in aliases.items():
        if key in resolved:
            continue
        for alias in names:
            found = plain.get(plain_header(alias), [])
            if len(found) == 1 and found[0] not in claimed:
                resolved[key] = found[0]
                claimed.add(found[0])
                break
    return resolved


# A timezone after a header's name. Nothing else in brackets is a trimming:
# "Currency (Total)" and "Currency (Result)" are two columns.
_ZONE = re.compile(
    r"\s*[(\[]\s*(?:utc|gmt|cet|cest|bst|wet|west|e[sd]?t|local(?: time)?)"
    r"(?:\s*[+-]\s*\d{1,2}(?::?\d{2})?)?\s*[)\]]\s*$"
)


def plain_header(name: str) -> str:
    """A header's name without case, accents, timezone or stray punctuation."""
    text = unicodedata.normalize("NFKD", name.replace("\ufeff", "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(_ZONE.sub("", text).replace("_", " ").split()).strip(" .:*")


# How alike a header has to be to stand in for a missing column, and by how
# much it has to beat the next one. Text alone does not decide it: "Ticker" is
# closer to "Time" than "Time (UTC)" is, letter by letter.
LINK_SCORE = 0.75
LINK_LEAD = 0.15
_LINK_ROWS = 50


def link_columns(
    fieldnames: Sequence[str],
    rows: Sequence[dict],
    aliases: Mapping[str, tuple[str, ...]],
    looks: Mapping[str, Callable[[str], bool]],
    resolved: Mapping[str, str],
) -> dict[str, str]:
    """Columns for the keys still unresolved, by likeness of name *and* cells.

    Only a key in `looks` is tried, the test its cells have to pass (a date
    column holds dates). Money and currency columns never belong there: any
    number looks like a price, and the wrong one books silently.
    """
    free = [n for n in fieldnames if n and n not in set(resolved.values())]
    found: dict[str, str] = {}
    for key, fits in looks.items():
        if key in resolved:
            continue
        scores = []
        for name in free:
            cells = [c for r in rows[:_LINK_ROWS] if (c := (r.get(name) or "").strip())]
            if cells and sum(map(fits, cells)) >= 0.9 * len(cells):
                words = plain_header(name)
                scores.append((max(fuzzy_ratio(plain_header(a), words)
                                   for a in aliases[key]), name))
        scores.sort(reverse=True)
        if not scores or scores[0][0] < LINK_SCORE:
            continue
        if len(scores) > 1 and scores[0][0] - scores[1][0] < LINK_LEAD:
            continue
        found[key] = scores[0][1]
        free.remove(scores[0][1])
    return found


def nearly(missing: Sequence[str], required: Sequence[str]) -> bool:
    """Whether a file short of `missing` is still this broker's, renamed."""
    return 0 < len(missing) <= len(required) / 3


def is_date(text: str) -> bool:
    try:
        return bool(parse_date(text))
    except ValueError:
        return False


def is_isin(text: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", text))


class Row:
    """One raw CSV row, read through the resolved column map.

    Every accessor tolerates an absent column — a statement that never had a
    `currency` header must read as "" rather than blowing up mid-file.
    """

    __slots__ = ("raw", "col", "number")

    def __init__(self, raw: dict, col: Mapping[str, str], number: int) -> None:
        self.raw = raw
        self.col = col
        self.number = number  # 1-based line in the file, header included

    def text(self, key: str) -> str:
        name = self.col.get(key)
        return (self.raw.get(name) or "").strip() if name else ""

    def upper(self, key: str) -> str:
        return self.text(key).upper()

    def money(self, key: str) -> float:
        return money(self.text(key))

    def empty(self, keys: Sequence[str]) -> bool:
        """True when none of `keys` holds anything — a blank line."""
        return not any(self.text(k) for k in keys)


def check_consistency(
    action: str, qty: float, price: float, amount: float, ticker: str = ""
) -> None:
    """Reject rows whose qty×price strays >2% from the cash total.

    Within 2% the gap is cent-rounding of the per-share price plus commission
    (absorbed by `implied_fee`); beyond it the row is corrupt — wrong column,
    truncated number — and importing it would silently distort cost basis.
    """
    if amount <= 0:  # blank total: price was derived from it or row has none
        return
    gross = qty * price
    if abs(gross - amount) > max(amount * 0.02, qty * 0.005 + 0.01):
        consistency.report(
            "amount_mismatch",
            source="import",
            ticker=ticker,
            key=(action, round(gross, 2), round(amount, 2)),
            action=action,
            off=consistency.ratio(gross, amount),
        )
        raise ValueError(
            f"{action} row inconsistent: {qty:g} × {price:g} = {gross:.2f} "
            f"but total is {amount:.2f} ({abs(gross - amount) / amount:.1%} off)"
        )


def implied_fee(action: str, qty: float, price: float, amount: float) -> float:
    """Commission implied by the cash total vs qty×price.

    A statement's total is cash actually moved: buys cost qty×price + fee,
    sells credit qty×price − fee. The per-share price is rounded to cents, so
    only a difference beyond rounding noise yet within 2% is trusted as a fee;
    anything larger is left at 0 for the validation layer to flag.
    """
    if amount <= 0:
        return 0.0
    gross = qty * price
    fee = (amount - gross) if action == "buy" else (gross - amount)
    # qty*0.005: worst-case cent rounding of the per-share price.
    if fee <= qty * 0.005 + 0.01 or fee > amount * 0.02:
        return 0.0
    return round(fee, 2)


# ------------------------------------------------------- the DictReader pipeline
@dataclass(frozen=True)
class CsvFormat:
    """Everything that differs between one flat-CSV broker export and the next.

    `action_of` returns the ledger action for a row's type string, or None to
    skip it; `skip_reason` then explains the skip in the user's words.
    `audit` adds the broker's own fields to a skipped entry — the preview
    table and validate.resolve_splits read `date`/`ticker`/`quantity`/
    `amount`/`currency` off those, so a parser that drops them makes split
    ratios underivable.
    """

    columns: Mapping[str, tuple[str, ...]]
    type_key: str
    action_of: Callable[[str], str | None]
    skip_reason: Callable[[str], str]
    build: Callable[[Row, str], Transaction]
    audit: Callable[[Row], dict]
    # Logical keys that must resolve, else the whole file is refused. Strict
    # parsers set this so another broker's statement is never half-imported.
    required: tuple[str, ...] = ()
    refusal: str = "missing column(s): "
    # Logical keys that are all blank on a padding line worth ignoring
    # silently, rather than reporting as a skipped row.
    blank_when_empty: tuple[str, ...] = ()
    # Logical key -> what its cells look like, for the columns that may be
    # found under a new name (`link_columns`). Never a money column.
    looks: Mapping[str, Callable[[str], bool]] = field(default_factory=dict)


def skip_entry(fmt: CsvFormat, row: Row, rtype: str) -> dict:
    """The audit record for a row that did not become a Transaction."""
    return {
        "row": row.number,
        "type": rtype,
        "reason": fmt.skip_reason(rtype),
        **fmt.audit(row),
    }


def parse_rows(
    rows: list[dict], fmt: CsvFormat, col: Mapping[str, str] | None = None
) -> ParseResult:
    """Run already-read rows through the pipeline.

    `col` maps logical keys to the dicts' actual header names; None means the
    rows already use canonical keys (the PDF extractor emits those).
    """
    if col is None:
        col = {k: k for k in fmt.columns}
    result = ParseResult()
    for i, raw in enumerate(rows, start=2):  # row 1 is the header
        row = Row(raw, col, i)
        rtype = row.text(fmt.type_key)
        if fmt.blank_when_empty and row.empty(fmt.blank_when_empty):
            continue
        action = fmt.action_of(rtype)
        if action is None:
            result.skipped.append(skip_entry(fmt, row, rtype))
            continue
        try:
            tx = fmt.build(row, action)
        except (KeyError, ValueError) as exc:
            entry = skip_entry(fmt, row, rtype)
            entry["reason"] = str(exc)
            result.skipped.append(entry)
            continue
        result.transactions.append(tx)
        if "name" in col and (name := row.text("name")):
            result.names.setdefault(tx.ticker, name)
        isin = row.upper("isin") if "isin" in col else ""
        if isin != tx.ticker.upper() and is_isin(isin):
            result.isins.setdefault(tx.ticker, isin)
    return result


# Separators a broker export turns up with. Comma leads because a tie must
# resolve the way this module always did.
DELIMITERS = (",", ";", "\t", "|")


def sniff_delimiter(header: str, aliases: Mapping[str, tuple[str, ...]]) -> str:
    """The separator that resolves the most of `aliases` out of a header row.

    European exports are semicolon-delimited as often as comma-delimited, and
    reading one with the wrong separator does not fail loudly: the whole line
    becomes a single column, nothing resolves, and every row is skipped for
    want of a field that was there all along.

    Counting separator characters is the usual trick and the wrong one here —
    a comma file with semicolons inside a description column would be read as
    semicolon-delimited and break a statement that parses today. Scoring by
    how many columns each candidate actually resolves cannot regress that way:
    the wrong separator resolves nothing, so it loses.
    """
    best, best_score = DELIMITERS[0], -1
    for delimiter in DELIMITERS:
        try:
            names = next(csv.reader(io.StringIO(header), delimiter=delimiter))
        except (csv.Error, StopIteration):
            continue
        score = len(resolve_columns(names, aliases))
        if score > best_score:
            best, best_score = delimiter, score
    return best


def parse_csv(text: str, fmt: CsvFormat) -> ParseResult:
    """Parse flat-CSV statement text into a ParseResult (no side effects)."""
    head = text.splitlines()[0] if text.strip() else ""
    reader = csv.DictReader(
        io.StringIO(text), delimiter=sniff_delimiter(head, fmt.columns)
    )
    if reader.fieldnames is None:
        return ParseResult()
    col = resolve_columns(reader.fieldnames, fmt.columns)
    rows = list(reader)
    lacks = [k for k in fmt.required if k not in col]
    linked: dict[str, str] = {}
    if nearly(lacks, fmt.required):
        looks = {k: test for k, test in fmt.looks.items() if k in lacks}
        linked = link_columns(reader.fieldnames, rows, fmt.columns, looks, col)
        col = {**col, **linked}
        lacks = [k for k in lacks if k not in linked]
    if lacks:
        return ParseResult(
            skipped=[{
                "row": 1,
                "type": "header",
                "reason": fmt.refusal + ", ".join(fmt.columns[k][0] for k in lacks),
            }],
            missing=({k: fmt.columns[k][0] for k in lacks}
                     if nearly(lacks, fmt.required) else {}),
            used=frozenset(col.values()),
        )
    result = parse_rows(rows, fmt, col)
    result.linked = linked
    return result


def renamed(text: str, headers: Mapping[str, str]) -> str:
    """The statement with some of its header cells given another name."""
    head, _, body = text.partition("\n")
    delimiter = max(DELIMITERS, key=head.count)
    cells = next(csv.reader(io.StringIO(head), delimiter=delimiter), [])
    out = io.StringIO()
    csv.writer(out, delimiter=delimiter, lineterminator="\n").writerow(
        [headers.get(c, c) for c in cells])
    return out.getvalue() + body
