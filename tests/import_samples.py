"""Statements shaped as brokers really export them, for the tests that need a
whole file rather than a row.

The two under `fixtures/imports` follow, column by column and kind of row by
kind of row, exports that failed in production on 2027-01-02. Every name, code,
date and figure in them is invented: this repository is public. What has to
stay true is the shape, free text included. A Trade Republic fixture that left
`description` blank is how a CSV that no reader could open passed its tests.

Adding one: mask the real file, keep its columns, its wording and one row of
each kind, and say below what has to come out of it.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import openpyxl

from tests.test_autodetect import (
    LEDGER_CSV,
    REVOLUT_CRYPTO_CSV,
    REVOLUT_STOCK_CSV,
    T212_CSV,
)
from tests.test_clicktrade import EN_CSV as CLICKTRADE_CSV
from tests.test_degiro import EN_CSV as DEGIRO_EN_CSV
from tests.test_degiro import ES_CSV as DEGIRO_ES_CSV
from tests.test_ibkr import IBKR_CSV

_DIR = Path(__file__).parent / "fixtures" / "imports"


@dataclass(frozen=True)
class Sample:
    platform: str
    filename: str
    data: bytes
    # (action, ticker, quantity, currency) of each row, in any order; None
    # where the broker's own test file already says it.
    books: frozenset | None = None
    lines: int = 0  # the file's, header aside: each is booked or explained


def _workbook(name: str) -> bytes:
    """The rows as Excel holds them: real dates and numbers, not text."""
    wb = openpyxl.Workbook()
    with (_DIR / name).open(encoding="utf-8", newline="") as f:
        head, *rows = csv.reader(f)
    numbers = [head.index(h) for h in ("Importe liquidado", "Tipo de cambio")]
    dates = [head.index(h) for h in ("Fecha de transacción", "Fecha valor")]
    wb.active.append(head)
    for row in rows:
        cells: list = list(row)
        for i in numbers:
            cells[i] = float(cells[i])
        for i in dates:
            cells[i] = datetime.fromisoformat(cells[i])
        wb.active.append(cells)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


TRADE_REPUBLIC = Sample(
    "trade_republic", "Transaction export.csv",
    (_DIR / "trade_republic_export.csv").read_bytes(), frozenset({
        ("buy", "XS0000000009", 1500.25, "EUR"),
        ("sell", "XS0000000009", 1500.25, "EUR"),
        ("dividend", "XS0000000009", 0.0, "EUR"),
        ("buy", "US0378331005", 12.5, "EUR"),
    }), 10)
SAXO = Sample(
    "clicktrade", "Transactions_1000001_2026-01-01_2026-12-31.xlsx",
    _workbook("saxo_transactions.csv"), frozenset({
        ("buy", "SCHP", 130.0, "USD"),
        ("buy", "SHM.MC", 1200.0, "EUR"),
        ("sell", "SHM.MC", 1200.0, "EUR"),
        ("dividend", "SMP.MC", 0.0, "EUR"),
    }), 6)

# Whole exports with each line accounted for.
REAL = (TRADE_REPUBLIC, SAXO)

# Every platform's own format, to set each reader against the others' files.
ALL = (
    *REAL,
    Sample("clicktrade", "trades.csv", CLICKTRADE_CSV.encode()),
    Sample("degiro", "Transactions.csv", DEGIRO_EN_CSV.encode()),
    Sample("degiro", "Transacciones.csv", DEGIRO_ES_CSV.encode()),
    Sample("ibkr", "activity.csv", IBKR_CSV.encode()),
    Sample("trading212", "t212.csv", T212_CSV.encode()),
    Sample("revolut", "stocks.csv", REVOLUT_STOCK_CSV.encode()),
    Sample("revolut_crypto", "crypto.csv", REVOLUT_CRYPTO_CSV.encode()),
    Sample("generic", "ledger.csv", LEDGER_CSV.encode()),
)


def name(sample: Sample) -> str:
    return f"{sample.platform}-{sample.filename}"
