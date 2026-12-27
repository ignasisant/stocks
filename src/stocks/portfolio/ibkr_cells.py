"""The number and date cells of an IBKR report, as IBKR wrote them or not.

IBKR separates cells with commas and writes 1,234.56 and 2026-12-09. A file
with semicolons or tabs was saved again by a spreadsheet, and on a Spanish
machine that rewrites more than the separator:

* "125.00" may come back as "125,00", which a US reader takes for 12500;
* "151.025", three digits after the point, may come back as 151025;
* 2026-12-09 may come back as 09/12/2026.

Nothing downstream would catch it: the preview stays silent when every fill of
a name is off, or when nobody prices it. So a resaved file is read under
stricter rules than IBKR's own. The file as a whole has to say which mark its
decimals use, or it is refused; a trade has to match the total printed beside
it; and an amount with nothing to check it against must not look like one that
lost its point. What fails is listed with its reason, never booked.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date

from stocks.portfolio.statement import ParseResult, check_consistency, money, parse_date

AGAIN = "export it again from IBKR and upload it without opening it in Excel"

# Why a whole file is turned down. Matched whole by stocks.web.tx_text.SKIP_REASONS,
# which says it in the reader's language.
MIXED = ("this IBKR file was saved again by a spreadsheet and has both decimal "
         f"commas and decimal points — {AGAIN}")
AMBIGUOUS = ("this IBKR file was saved again by a spreadsheet and nothing in it says "
             f"whether 1,234 has decimals or thousands — {AGAIN}")

_NUMBER = re.compile(r"([+-]?)(\d[\d.,]*|[.,]\d+)(E[+-]?\d+)?", re.I)
_THOUSANDS = re.compile(r"\d{1,3}(?:[.,]\d{3})+|\d*")
_LOCAL_DATE = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})")

# Roughly how many units a US dollar buys. Only good for telling an exchange
# rate from a number a thousand times off, so it never needs updating.
_PER_DOLLAR = {
    "USD": 1, "EUR": 1, "GBP": 1, "CHF": 1, "CAD": 1.4, "AUD": 1.5, "NZD": 1.7,
    "SGD": 1.3, "ILS": 3.5, "PLN": 4, "AED": 3.7, "SAR": 3.75, "MYR": 4.5,
    "DKK": 7, "CNH": 7, "CNY": 7, "HKD": 7.8, "SEK": 10, "NOK": 10, "ZAR": 18,
    "MXN": 18, "CZK": 22, "TWD": 32, "TRY": 40, "INR": 85, "JPY": 150,
    "HUF": 350, "KRW": 1400,
}
# What a spreadsheet leaves of "1.018": the same digits and no point.
_POINTLESS = re.compile(r"[+-]?\d{4,}")
_RATE_SLACK = 30.0  # short of the thousand a lost point is worth


def delimiter(text: str) -> str:
    """The separator this report uses, read off its first line.

    IBKR writes commas, but a file that went through Excel on a Spanish
    machine comes back with semicolons (or tabs). The second cell of every
    line is the row kind, so the separator that puts "Header" or "Data"
    there is the right one; anything else falls back to the comma and is
    then refused as a foreign shape like before.
    """
    first = next((line for line in text.splitlines() if line.strip()), "")
    for sep in (",", ";", "\t"):
        row = next(csv.reader([first], delimiter=sep), [])
        if len(row) >= 3 and row[1] in ("Header", "Data"):
            return sep
    return ","


def _split(cell: str) -> tuple[str, str, str] | None:
    """A number's sign, digits with their marks, and exponent."""
    found = _NUMBER.fullmatch(re.sub(r"\s", "", cell))
    return (found[1], found[2], found[3] or "") if found else None


def _mark(cell: str) -> str:
    """The decimal mark a cell proves: "." or ",", "?" for one that reads both
    ways ("1,234"), "" for one that says nothing."""
    parts = _split(cell)
    if parts is None:
        return ""
    _, digits, exponent = parts
    marks = {c for c in digits if c in ".,"}
    if len(marks) == 2:
        return max(".,", key=digits.rfind)
    if not marks:
        return ""
    (mark,) = marks
    if digits.count(mark) > 1:
        return "," if mark == "." else "."
    head, _, tail = digits.partition(mark)
    grouped = len(tail) == 3 and 1 <= len(head) <= 3 and head[0] != "0"
    return "?" if grouped and not exponent else mark


@dataclass(frozen=True)
class Cells:
    """How to read this file's cells. `resaved` is False for IBKR's own file,
    which is read as it always was."""

    resaved: bool = False
    decimal: str = "."
    dayfirst: bool = False  # a date in the file proves day/month/year
    refusal: str = ""  # why no number in the file can be trusted
    plain: Callable[[str], float] = money

    @classmethod
    def of(
        cls, sep: str, numbers: Iterable[str], dates: Iterable[str],
        plain: Callable[[str], float] = money,
    ) -> Cells:
        if sep == ",":
            return cls(plain=plain)
        marks = {_mark(n) for n in numbers}
        refusal = ""
        if {".", ","} <= marks:
            refusal = MIXED
        elif "?" in marks and not marks & {".", ","}:
            refusal = AMBIGUOUS
        local = [d for cell in dates if (d := _LOCAL_DATE.match(cell.strip()))]
        return cls(
            resaved=True,
            decimal="," if "," in marks else ".",
            dayfirst=any(int(d[1]) > 12 for d in local)
            and not any(int(d[2]) > 12 for d in local),
            refusal=refusal,
            plain=plain,
        )

    def refused(self) -> ParseResult:
        """The whole file turned down, for this reader and any other."""
        return ParseResult(
            skipped=[{"row": 1, "type": "header", "reason": self.refusal}], final=True
        )

    def money(self, cell: str) -> float:
        """A number; ValueError when a resaved file's cell is not one."""
        if not self.resaved:
            return self.plain(cell)
        if cell.strip() in ("", "-", "--"):
            return 0.0
        parts = _split(cell)
        if parts is None:
            raise ValueError(f"unreadable number {cell!r}")
        sign, digits, exponent = parts
        whole, _, fraction = digits.partition(self.decimal)
        if not _THOUSANDS.fullmatch(whole) or not re.fullmatch(r"\d*", fraction):
            raise ValueError(f"unreadable number {cell!r}")
        whole = re.sub(r"[.,]", "", whole)
        return float(f"{sign}{whole or 0}.{fraction or 0}{exponent}")

    def shown(self, cell: str) -> float:
        """A number for a skipped row's record: 0 when it cannot be read."""
        if not self.resaved:
            return self.plain(cell)
        try:
            return self.money(cell)
        except ValueError:
            return 0.0

    def amount(self, cell: str) -> float:
        """A number with no total beside it to check it against (a fee, a
        dividend): in a file with decimal points, four digits and no point is
        what "1.018" turns into."""
        value = self.money(cell)
        if self._pointless(cell):
            raise ValueError(
                f"{cell.strip()} may have lost its decimal point when the file "
                f"was saved again — {AGAIN}"
            )
        return value

    def _pointless(self, cell: str) -> bool:
        return (self.resaved and self.decimal == "."
                and bool(_POINTLESS.fullmatch(cell.strip())))

    def _total(self, qty: str, price: str, total: str) -> float:
        """The total a row is held to. One that may have lost its point proves
        nothing about a quantity or price that may have lost it too: 4 × 192.156
        = 768.624 still adds up as 4 × 192156 = 768624."""
        if self._pointless(total) and (self._pointless(qty) or self._pointless(price)):
            raise ValueError(
                f"{price.strip()} and {total.strip()} may have lost their decimal "
                f"point when the file was saved again — {AGAIN}"
            )
        value = abs(self.money(total))
        if not value:
            raise ValueError(f"no total to check this row against — {AGAIN}")
        return value

    def date(self, cell: str) -> str:
        """The ISO day. A resaved 09/12/2026 is read only when another date in
        the file proves the day comes first."""
        if self.resaved and (local := _LOCAL_DATE.match(cell.strip())):
            day, month, year = (int(g) for g in local.groups())
            if self.dayfirst:
                try:
                    return date(year, month, day).isoformat()
                except ValueError:
                    pass
            raise ValueError(
                f"cannot tell the day from the month in {cell.strip()!r} — {AGAIN}"
            )
        return parse_date(cell)

    def settle(self, action: str, qty: str, price: str, total: str,
               ticker: str) -> None:
        """Hold a resaved row to the total printed beside it, same currency."""
        if not self.resaved:
            return
        printed = self._total(qty, price, total)
        try:
            check_consistency(
                action, abs(self.money(qty)), self.money(price), printed, ticker)
        except ValueError as exc:
            raise ValueError(f"{exc} — {AGAIN}") from None

    def settle_abroad(self, qty: str, price: str, total: str,
                      currency: str, base: str) -> None:
        """The same, for a total in another currency: what the two imply has to
        be an exchange rate and not a misplaced thousand."""
        if not self.resaved:
            return
        printed = self._total(qty, price, total)
        gross = abs(self.money(qty) * self.money(price))
        if gross and currency in _PER_DOLLAR and base in _PER_DOLLAR:
            rate = _PER_DOLLAR[base] / _PER_DOLLAR[currency]
            if 1 / _RATE_SLACK < printed / gross / rate < _RATE_SLACK:
                return
            raise ValueError(
                f"row inconsistent: {qty} × {price} {currency} is not "
                f"{printed:.2f} {base} at any exchange rate — {AGAIN}"
            )
        raise ValueError(
            f"no known {currency}/{base or '?'} rate to check this row with — {AGAIN}")
