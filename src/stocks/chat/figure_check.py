"""Does every figure of an answer come from somewhere?

A figure passes when the model was shown it, or when it is arithmetic on
figures the answer itself states and was shown: 30 % + 19 % + 16 % is 65 %,
1,447.56 € at 19 % is 275.06 €. Arithmetic is never tried on everything the
model was shown: a prompt carries thousands of numbers, and some pair of them
gives any result, so the check would pass whatever it is handed.

What it cannot see: a figure that was shown but belongs to another company or
another year, a wrong conclusion from right figures, or data the app itself
had wrong. Those are not made up, and need other checks.

Apart from `prod_eval.unsourced`, which scores saved exams against the app's
API and must keep scoring the old ones the same way.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from stocks.chat import prod_eval

#: Below this, a whole number is a count ("3 pagos") and not checked; one with
#: decimals (an EPS of 2.68, a yield of 3.2 %) is.
FLOOR = 10

_SCALES = (
    (re.compile(r"\s*(?:billones|trillions?|bilioni|tn)\b", re.I), 1e12),
    (re.compile(r"\s*(?:mil millones|miles de millones|billions?|miliard[io]|bn)\b",
                re.I), 1e9),
    (re.compile(r"\s*(?:millones|millón|millions?|milion[ei]|mn|MM)\b", re.I), 1e6),
    (re.compile(r"\s*(?:mil|mila|thousand)\b", re.I), 1e3),
    (re.compile(r"\s*(?:cents?|c[eé]ntimos?|centavos?|centesim[io])\b", re.I), 0.01),
    (re.compile(r"\s?T\b"), 1e12),
    (re.compile(r"\s?B\b"), 1e9),
    (re.compile(r"\s?M\b"), 1e6),
    (re.compile(r"\s?[kK]\b"), 1e3),
)
_PERCENT = re.compile(r"\s*(?:%|por ciento|per cent|percent|per cento)")
_MONEY_AFTER = re.compile(
    r"\s*(?:€|\$|£|(?:EUR|USD|GBP|CHF|HKD|JPY|CNY|DKK|SEK)\b|euros?\b|d[oó]lar)", re.I)
_MONEY_BEFORE = re.compile(r"(?:€|\$|£|\b(?:EUR|USD|GBP|CHF|HKD|JPY|CNY))\s*[-+\u2212]?$")

_TIMES = re.compile(r"\s?[x×](?![a-zA-Z])")
_COUNT = re.compile(r"\s*(?:sh|shares?|acci[oó]n(?:es)?|t[ií]tulos?|azion[ei])\b", re.I)

# "1 447,56": a plain space between thousands, which reads as two numbers.
_SPACED = re.compile(r"(?<![\d.,])\d{1,3}(?: \d{3})+(?![\d])")
# "1.032" is a thousand and something, or a ratio with three decimals.
_EITHER = re.compile(r"[-\u2212]?\d{1,3}[.,]\d{3}")

# Written numbers that are names or moments, not figures.
# Whole names or their short form, never a prefix: "25 mayor", "margin 15".
_MONTH = (
    r"(?:ene(?:ro)?|feb(?:rero)?|mar(?:zo)?|abr(?:il)?|mayo?|jun(?:io)?|jul(?:io)?"
    r"|ago(?:sto)?|sept?(?:t?iembre)?|oct(?:ubre)?|nov(?:iembre)?|dic(?:iembre)?"
    r"|jan(?:uary)?|february|march|apr(?:il)?|june?|july?|aug(?:ust)?"
    r"|sept(?:ember)?|september|october|november|dec(?:ember)?"
    r"|gen(?:naio)?|febbraio|aprile|mag(?:gio)?|giu(?:gno)?|lug(?:lio)?"
    r"|set(?:tembre)?|ott(?:obre)?|novembre|dicembre)\b")
_NOT_FIGURES = re.compile(
    r"https?://\S+"
    r"|\b\d{4}[-‑/]\d{1,2}(?:[-‑/]\d{1,2})?\b"               # 2026-10-11
    # 11/10/2026, one mark throughout: "16.6/22.6/26.6" is three ratios.
    r"|(?<![\d.,/])\d{1,2}([-‑/.])\d{1,2}\1\d{2,4}\b(?![.,/]\d)"
    rf"|\b\d{{1,2}}\s*(?:de\s+)?{_MONTH}\b"                    # 14 de mayo
    # May 14, 2026
    rf"|\b{_MONTH}\.?\s+\d{{1,2}}(?![.,]?\d)(?=\s*(?:,|\)|\.(?!\d)|\b\d{{4}}|$))"
    r"|\b\d{1,2}:\d{2}\b"
    r"|\b(?:S&P|Nasdaq|Stoxx|FTSE|Russell|IBEX|DAX|CAC|Nikkei|MSCI|Euronext"
    r"|Dow(?: Jones)?)(?:\s+(?:All-World|Europe|Composite))?[\s-]*\d+\b"
    r"|\b[A-Z]{2}[A-Z0-9]{9}\d\b"                              # an ISIN
    r"|\b\d{3,6}\.[A-Z]{1,3}\b"                                # 1810.HK
    r"|\b\d{1,2}-[KQF]\b",
    re.IGNORECASE,
)
# Numbers put forward as an assumption: the reader is not told they are so.
_SUPPOSED = re.compile(
    r"\b(?:por ejemplo|p\. ?ej|ejemplo|imagina|sup[oó]n|supongamos|supuest|hipot[eé]tic"
    r"|si (?:cae|baja|sube|compras?|vendes?|inviertes?|tienes|ganas|pierdes|un[ao]?)\b"
    r"|del orden de|for example|e\.g\.|imagine|suppose|say you|if (?:you|it|the)\b"
    r"|ad esempio|immagina|supponi|se (?:compri|vendi|investi|scende|sale)\b)",
    re.IGNORECASE,
)


#: Percent, money, a multiple ("14×"), a number of shares, or not said.
UNITS = ("pct", "money", "times", "count", "")
# How far apart, in lines, a result and what it was worked out from are written:
# over a whole answer some two figures add up to any third one by chance.
NEAR_LINES = 3


@dataclass(frozen=True)
class Figure:
    """One number as written: `value` with its scale applied ("3.2 B" is
    3.2e9), `step` the size of its last written digit on that scale."""

    raw: str
    value: float
    bare: float
    step: float
    bare_step: float
    unit: str  # one of UNITS
    line: int
    supposed: bool


@dataclass(frozen=True)
class Verdict:
    """`stated` figures checked, `derived` of them arithmetic on the others,
    `supposed` ones put forward as an assumption, `loose` from nowhere."""

    stated: int = 0
    derived: int = 0
    supposed: int = 0
    loose: list[Figure] = field(default_factory=list)


def _decimals(raw: str, value: float) -> int:
    """How many decimals `raw` was read as having (1.234 is a thousand)."""
    digits = re.sub(r"\D", "", raw)
    whole = len(str(int(abs(value))))
    # "0,05" keeps its leading zero, so the digits before the mark are `whole`.
    return max(0, len(digits) - whole)


def _scale(text: str, end: int) -> tuple[float, int]:
    for pattern, by in _SCALES:
        if m := pattern.match(text, end):
            return by, m.end()
    return 1.0, end


def _unit(text: str, start: int, end: int, scaled: int) -> str:
    """What the number at `start`..`end` counts; its scale word, if any, ends
    at `scaled`."""
    if _PERCENT.match(text, end):
        return "pct"
    if (_scale(text, end)[0] < 1  # cents
            or _MONEY_AFTER.match(text, scaled)
            or _MONEY_BEFORE.search(text[max(0, start - 8):start])):
        return "money"
    if _TIMES.match(text, end):
        return "times"
    return "count" if _COUNT.match(text, end) else ""


def _figures_only(line: str) -> str:
    """`line` with its dates, names and windows blanked, every place kept."""
    for pattern in (_NOT_FIGURES, prod_eval._SPAN):
        line = pattern.sub(lambda m: " " * len(m.group()), line)
    return line


def read(text: str) -> list[Figure]:
    """The numbers written in `text`, dates, tickers and index names aside."""
    out: list[Figure] = []
    for n, line in enumerate((text or "").split("\n")):
        line = _SPACED.sub(lambda m: m.group().replace(" ", "\u00a0"),
                           _figures_only(line))
        supposed = [m.start() for m in _SUPPOSED.finditer(line)]
        for m in prod_eval._NUM.finditer(line):
            got = prod_eval.numbers(m.group())
            if len(got) != 1:
                continue
            bare = got[0]
            by, end = _scale(line, m.end())
            step = 10.0 ** -_decimals(m.group(), bare)
            if step == 1.0 and by == 1.0 and abs(bare) >= 1000 and bare % 100 == 0:
                # A round thousand is a rounded one: 32,400 for 32,380.
                step = 100.0
            sentence = max(line.rfind(". ", 0, m.start()), line.rfind("; ", 0, m.start()))
            out.append(Figure(
                raw=m.group(), value=bare * by, bare=bare, step=step * by,
                bare_step=step, unit=_unit(line, m.start(), m.end(), end),
                line=n, supposed=any(sentence < s < m.start() for s in supposed)))
    return out


def pool(texts: Iterable[str]) -> dict[str, list[float]]:
    """What the model was shown, by the unit it can vouch for, sorted: each
    number as written, with its scale applied, and a ratio as a percent too.

    A number with a unit of its own only vouches for that unit (a P/L of 28 €
    is no source for "28 %"); a bare one, as in a tool's JSON, for any. Dates
    are left out: a news list's days would vouch for every number up to 31."""
    seen: dict[str, set[float]] = {unit: set() for unit in UNITS}
    for text in texts:
        text = _figures_only(text or "")
        for m in prod_eval._NUM.finditer(text):
            by, end = _scale(text, m.end())
            unit = _unit(text, m.start(), m.end(), end)
            got = prod_eval.numbers(m.group())
            if _EITHER.fullmatch(m.group()):
                got = [*got, *(n / 1000 for n in got)]
            sizes = {abs(n) for n in got} | {abs(n) * by for n in got}
            for vouched in UNITS if not unit else (unit, ""):
                seen[vouched] |= sizes
            if not unit:
                seen["pct"] |= {abs(n) * 100 for n in got
                                if abs(n) < 10 and n != int(n)}
    return {unit: sorted(sizes) for unit, sizes in seen.items()}


def _in(known: Sequence[float], value: float, step: float) -> bool:
    """A number of `known` reads as `value` when written to its last digit:
    rounded or cut short (19.5 as 19 or 20), never a whole digit off."""
    value = abs(value)
    reach = max(step * 0.999, value * 1e-9)
    at = bisect_left(known, value - reach)
    return at < len(known) and known[at] <= value + reach


def shown(f: Figure, sources: dict[str, list[float]]) -> bool:
    known = sources[f.unit]
    return (_in(known, f.value, f.step)
            or f.value != f.bare and _in(known, f.bare, f.bare_step)
            or bool(_EITHER.fullmatch(f.raw))
            and _in(known, f.bare / 1000, f.bare_step / 1000))


def _checked(f: Figure) -> bool:
    whole = f.bare == int(f.bare)
    if whole and (abs(f.bare) < FLOOR or (1900 <= f.bare <= 2100 and not f.unit)):
        return False
    return not (whole and abs(f.bare) == 100 and f.unit == "pct")


def _near(f: Figure, result: float) -> bool:
    # The operands are rounded themselves, so the result may miss by a little
    # more than the last digit.
    return abs(abs(result) - abs(f.value)) <= max(f.step, abs(f.value) * 0.002) * 1.0001


def _close(f: Figure, *operands: Figure) -> bool:
    return all(abs(f.line - o.line) <= NEAR_LINES for o in operands)


def _summed(f: Figure, by: Sequence[Figure]) -> bool:
    """`f` totals neighbours of its own unit, a list's or a table's: each on
    the line of the one before or the next, up to where the total is said."""
    same = [o for o in by if o.unit == f.unit and o.value]
    for i, first in enumerate(same):
        total, last = first.value, first
        for o in same[i + 1:]:
            if o.line - last.line > 1:
                break
            total, last = total + o.value, o
            if (_close(f, first) or _close(f, last)) and _near(f, total):
                return True
    return False


def _paired(f: Figure, a: Figure, b: Figure) -> bool:
    """`f` is a difference, product, ratio, share or change of `a` and `b`."""
    x, y = abs(a.value), abs(b.value)
    units = {a.unit, b.unit}
    results: list[float] = []
    if a.unit == b.unit:
        lo, hi = sorted((x, y))
        if a.unit == f.unit:
            results += [a.value - b.value, a.value + b.value]
        if f.unit == "pct":
            results += [100 * lo / hi, 100 * (hi / lo - 1), 100 * (1 - lo / hi)]
            if hi > lo:  # a gain over its cost, from the gain and the value
                results.append(100 * lo / (hi - lo))
        elif f.unit in ("times", "") and a.unit:
            results += [x / y, y / x]
    elif f.unit != "pct" and "pct" in units:
        p, amount = (x, y) if a.unit == "pct" else (y, x)
        results += [amount * p / 100, amount * (1 + p / 100), amount * (1 - p / 100)]
    elif f.unit != "pct" and f.unit in units | {"money"}:
        results += [x * y, x / y, y / x]
    return any(_near(f, r) for r in results)


def _worked_out(f: Figure, by: Sequence[Figure]) -> bool:
    """`f` is arithmetic on figures written near it that the model was shown
    (`by`, in the order written)."""
    near = [o for o in by if o.value and _close(f, o)]
    return _summed(f, by) or any(
        _paired(f, a, b) for i, a in enumerate(near) for b in near[i + 1:]
        # One of the two on the result's own line, or a table's column above.
        if f.line in (a.line, b.line) or a.line == b.line)


def check(answer: str, texts: Iterable[str]) -> Verdict:
    """What of `answer`'s figures `texts`, all the model was shown, account
    for."""
    figures = read(answer)
    asked = [f for f in figures if _checked(f)]
    if not asked:
        return Verdict()
    known = pool(texts)
    good = [f for f in figures if shown(f, known)]
    left = [f for f in asked if not shown(f, known)]
    derived = 0
    # A result can be the next one's operand: a gain, then the tax on it.
    for _ in range(3):
        found = [f for f in left if _worked_out(f, good)]
        if not found:
            break
        derived += len(found)
        good = [f for f in figures if f in good or f in found]
        left = [f for f in left if f not in found]
    return Verdict(stated=len(asked), derived=derived,
                   supposed=sum(f.supposed for f in left),
                   loose=[f for f in left if not f.supposed])
