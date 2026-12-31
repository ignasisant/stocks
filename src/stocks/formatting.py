"""Shared value and display helpers (pure).

KPI-table formatting with explicit units stays in
stocks.analysis.fundamentals.format_value (driven by KPI_SOURCES); these are
the small generic helpers the rest of the tree kept reinventing.
"""

from __future__ import annotations

import math
from datetime import date

#: Short month names per app language, as `Intl` writes them.
MONTHS = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "es": ("ene", "feb", "mar", "abr", "may", "jun",
           "jul", "ago", "sep", "oct", "nov", "dic"),
    "it": ("gen", "feb", "mar", "apr", "mag", "giu",
           "lug", "ago", "set", "ott", "nov", "dic"),
}


def calendar_day(iso: str, lang: str = "en") -> str:
    """'2 Feb 2027' / '2 feb 2027': an ISO day as the app prints one
    (`calendarDay` in shell/dates.ts). Anything else comes back as it was."""
    try:
        d = date.fromisoformat(iso[:10])
    except (TypeError, ValueError):
        return iso
    return f"{d.day} {MONTHS.get(lang, MONTHS['en'])[d.month - 1]} {d.year}"


def finite(value) -> float | None:
    """`value` as a finite float, or None for anything else — NaN, ±inf, pd.NA,
    text, missing.

    Both halves matter where the result is serialized: json.dumps writes NaN
    and Infinity as bare literals that strict parsers reject, so an LLM prompt
    or a cached payload must never carry one.
    """
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def pct(x: float | None, signed: bool = False, na: str = "n/a") -> str:
    """Percent string for a fraction (0.15 -> '15.0%'); `na` when missing."""
    if x is None:
        return na
    return f"{x * 100:+.1f}%" if signed else f"{x * 100:.1f}%"


def compact_money(v: float, symbol: str = "$") -> str:
    """Compact currency label, e.g. $394.3B / -$1.2M / $950."""
    a = abs(v)
    for div, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"{symbol}{v / div:.1f}{suffix}"
    return f"{symbol}{v:,.0f}"


# Languages that write "1.234,50": the dot groups, the comma marks decimals.
DECIMAL_COMMA = frozenset({"es", "it"})


def fmt_num(value: float, digits: int = 2, lang: str = "en", signed: bool = False) -> str:
    """`value` grouped and rounded in the reader's language.

    "1,234.50" in English, "1.234,50" in Spanish and Italian. Grouping is always on, even
    for four digits, so one app never mixes "9411" with "27.246". Text the LLM
    will quote goes through this, so the answer repeats numbers the way the
    screens print them.
    """
    if round(value, digits) == 0:
        # Nought has no direction: never "-0" for a loss too small to print,
        # and no "+0" beside it for the gain of the same size.
        value, signed = 0.0, False
    text = f"{value:{'+' if signed else ''},.{digits}f}"
    if (lang or "en").split("-")[0].lower() in DECIMAL_COMMA:
        text = text.translate({ord(","): ".", ord("."): ","})
    return text


def plain(value: float, digits: int = 8) -> str:
    """A number as plain digits, for a form field or a tool's argument: no
    grouping, and never an exponent. `{:g}` keeps six figures, so 1,234,567
    printed as "1.23457e+06" and 123,456.78 as 123457."""
    text = f"{value:.{digits}f}"
    text = text.rstrip("0").rstrip(".") if "." in text else text
    return "0" if text in ("-0", "") else text


def fmt_count(value: float, lang: str = "en", digits: int | None = None) -> str:
    """Shares in the reader's language, with no trailing noughts: two
    decimals, six for a fraction of one (crypto, a fund), or `digits` where
    the figure has to be exact (a line a model quotes)."""
    if digits is None:
        digits = 2 if abs(value) >= 1 else 6
    text = fmt_num(abs(value), digits, lang)
    mark = "," if (lang or "en").split("-")[0].lower() in DECIMAL_COMMA else "."
    return text.rstrip("0").rstrip(mark) if mark in text else text


def fmt_pct(
    fraction: float, digits: int = 1, lang: str = "en", signed: bool = False
) -> str:
    """A fraction as a percentage in the reader's language: 0.0129 -> "1,3%"."""
    return f"{fmt_num(fraction * 100, digits, lang, signed)}%"


def bound(lang: str):
    """`(num, pct)` formatters with `lang` already applied, for long f-strings."""
    return (
        lambda v, d=2, signed=False: fmt_num(v, d, lang, signed),
        lambda v, d=1, signed=False: fmt_pct(v, d, lang, signed),
    )
