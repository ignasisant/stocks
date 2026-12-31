"""The transaction table of a PDF that positions its text instead of ruling it.

`llm_map._read_pdf` hands such a page over as rows of cells, which loses two
things a statement needs: where the table starts (the first rows of the file
are its summary, so a model shown only those never sees a column name), and
which column a cell sits in (a staking reward prints no price, so its date
lands in the price's place). Here the header is found by what follows it, and
every cell goes under the header it is drawn beneath.

Whatever precedes the header is kept too: a statement's own totals are there,
which is what its rows are held to (`reconcile`).
"""

from __future__ import annotations

import io
from collections.abc import Iterable
from dataclasses import dataclass

from stocks.portfolio import lexicon, upload_guard

# Fewer dated rows than this under a header is a summary box, not a history.
MIN_ROWS = 2
MIN_COLUMNS = 4


@dataclass(frozen=True)
class Cell:
    text: str
    x0: float
    x1: float


@dataclass(frozen=True)
class Table:
    before: list[list[str]]  # the rows above the header, as they read
    grid: list[list[str]]  # the header, then one row per dated line


def rows_of(page, ytol: float = 3.0, xgap: float = 6.0) -> list[list[Cell]]:
    """The page's words as rows of cells: one baseline is a row, a gap wider
    than `xgap` points starts a new cell."""
    lines: dict[int, list] = {}
    for word in page.extract_words():
        lines.setdefault(round(word["top"] / ytol), []).append(word)
    out = []
    for key in sorted(lines):
        cells: list[Cell] = []
        for word in sorted(lines[key], key=lambda w: w["x0"]):
            if cells and word["x0"] - cells[-1].x1 <= xgap:
                last = cells[-1]
                cells[-1] = Cell(f"{last.text} {word['text']}", last.x0, word["x1"])
            else:
                cells.append(Cell(word["text"], word["x0"], word["x1"]))
        out.append(cells)
    return out


def _dated(row: list[Cell]) -> bool:
    return len(row) >= 3 and any(lexicon.readable_date(c.text) for c in row)


def _heads(row: list[Cell]) -> bool:
    return len(row) >= MIN_COLUMNS and not any(
        ch.isdigit() for c in row for ch in c.text)


def _under(cell: Cell, header: list[Cell]) -> int:
    """The column a cell is drawn beneath: the header sharing its left edge or,
    in a right-aligned column, its right one."""
    return min(range(len(header)), key=lambda i: min(
        abs(cell.x0 - header[i].x0), abs(cell.x1 - header[i].x1)))


def table(rows: Iterable[list[Cell]]) -> Table | None:
    """The dated rows of the page set, under the header that covers the most.

    One statement can hold several tables: Revolut lists its trades with their
    price and fees, then the staking rewards under four of the same columns.
    Those rows join the wider table with the missing cells blank; a table with
    a column of its own is another list and stays out.
    """
    rows = [r for r in rows if r]
    header: list[Cell] | None = None
    lines: dict[tuple[str, ...], list[tuple[int, dict[str, str]]]] = {}
    for i, row in enumerate(rows):
        names = tuple(c.text for c in row)
        if _heads(row):
            opens = i + 1 < len(rows) and _dated(rows[i + 1])
            header = row if opens or names in lines else None
        elif header is not None and _dated(row):  # anything else: a page footer
            line: dict[str, str] = {}
            for cell in row:
                name = header[_under(cell, header)].text
                line[name] = f"{line.get(name, '')} {cell.text}".strip()
            lines.setdefault(tuple(c.text for c in header), []).append((i, line))
    if not lines:
        return None

    def within(wide: tuple[str, ...]) -> list[tuple[int, dict[str, str]]]:
        return sorted((entry for names, found in lines.items()
                       if set(names) <= set(wide) for entry in found),
                      key=lambda entry: entry[0])

    best = max(lines, key=lambda names: (len(within(names)), -len(names)))
    found = within(best)
    if len(found) < MIN_ROWS:
        return None
    before = [[c.text for c in r] for r in rows[:found[0][0] - 1]]
    return Table(before, [list(best), *([line.get(n, "") for n in best]
                                        for _, line in found)])


def read(data: bytes, only_if: str = "") -> Table | None:
    """The PDF's transaction table. `only_if` is a word the first page must
    carry, for a parser that need not read sixteen pages to decline a file."""
    import pdfplumber  # heavy import, only needed on the PDF path

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages = upload_guard.pages(pdf)
        if only_if and (not pages or only_if not in (
                pages[0].extract_text() or "").casefold()):
            return None
        return table([row for page in pages for row in rows_of(page)])
