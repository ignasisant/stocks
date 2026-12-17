"""A fund a holdings report names in words, found by the price it printed.

A Spanish bank's certificate lists its funds by an abbreviated name and their
tax id ("CABK SMART RV EMER FI", V87962817), never an ISIN, with each one's
NAV on a stated day. Yahoo keeps those NAVs under Morningstar ids
(0P0001CJXS.F, "Caixabank Smart RV Emergente FI"), and its search finds the
family from a short prefix ("Caixabank Smart RV") while the full name, or
any spelled-out word, finds nothing. So the lines are searched by prefixes
of the printed name, and a candidate is the fund only when

* its name reads as the abbreviation, word by word in order ("EMER" in
  Emergente, "JP" in Japón, "DP13" in Deuda Pública 1-3 and not in 7-10);
* its NAV on the stated day matches the printed one, within TOLERANCE, and
  clear of every other candidate that also reads as the name.

A name alone is never enough (a family's funds share every word but one),
and neither is a price: both, or nothing. Nothing leaves the line for the
reader to give its code.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from stocks import obs

# How far a NAV may sit from the printed one. A bond fund's NAV moves a few
# hundredths a day; an equity fund's can move a couple of percent between the
# day printed and the nearest session Yahoo kept.
TOLERANCE = 0.02
# How much further the runner-up must sit than the match, as in fund_lines.
MARGIN = 0.01
# Sessions looked at around the stated day: a 31 December a feed skipped is
# read off the 30th.
BEFORE_DAYS = 5
AFTER_DAYS = 3
# Yahoo searches one report may cost; its search cooldown is the host's.
MAX_SEARCHES = 12
SEARCH_COUNT = 10
# Wall clock each NAV download may take: the reader waits on the preview.
BARS_BUDGET_S = 15.0


class Unanswered(Exception):
    """Yahoo's search is cooling off: no verdict on what it would list."""

# Fund houses as banks abbreviate them on their own paper, as Yahoo spells
# them. Add one when a report shows it.
HOUSES = {"CABK": "Caixabank"}
# A fund's legal form: the last word of the name, nothing to search by.
_FORMS = frozenset({"FI", "FIM", "FII", "SICAV", "FP", "PP", "FCP", "UCITS"})
_FUND_TYPES = frozenset({"MUTUALFUND", "ETF"})


@dataclass(frozen=True)
class Line:
    """One report line to place: its printed name, price and day."""

    name: str
    price: float
    day: str


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).upper()


def _tokens(name: str) -> list[str]:
    words = [w for w in re.split(r"[^A-Z0-9]+", _plain(name)) if w]
    while words and words[-1] in _FORMS:
        words.pop()
    return words


def _queries(name: str) -> list[str]:
    """Prefixes of the name, broad first: the house and the family, then one
    word more, then the next word's first letter, which narrows a family
    Yahoo lists only seven of at a time."""
    words = _tokens(name)
    if len(words) < 2:
        return []
    words[0] = HOUSES.get(words[0], words[0].title())
    out = []
    for k in range(2, len(words) + 1):
        out.append(" ".join(words[:k]))
        if k < len(words) and len(words[k]) > 2:
            out.append(" ".join(words[:k]) + " " + words[k][0])
    return list(dict.fromkeys(out))


def reads_as(short: str, full: str) -> bool:
    """Whether `full` is a name `short` abbreviates: each of short's words, in
    order, made of letters taken in order from full's words, each starting a
    word ("RF DP13" in "RF Deuda Pública 1-3"; "CABK" in "Caixabank")."""
    want = _tokens(short)
    if want and want[0] in HOUSES:
        want[0] = _plain(HOUSES[want[0]])
    have = _tokens(full)
    at = 0
    for word in want:
        found = False
        for start in range(at, len(have)):
            end = _spell(word, have, start)
            if end is not None:
                at, found = end, True
                break
        if not found:
            return False
    return True


def _spell(word: str, have: list[str], start: int) -> int | None:
    """The index past the last of `have`'s words `word` was spelled from,
    starting with have[start]'s first letter; None when it cannot be."""
    if not have[start] or have[start][0] != word[0]:
        return None
    i, w, pos = 0, start, 0
    while i < len(word):
        if w >= len(have):
            return None
        if pos < len(have[w]) and have[w][pos] == word[i]:
            i += 1
            pos += 1
        elif pos < len(have[w]):
            pos += 1
        else:
            # The rest of the word comes from the next word, from its start.
            w, pos = w + 1, 0
            if w < len(have) and have[w][0] != word[i]:
                return None
    return w + 1


def _near(bars, day: str) -> float | None:
    """The close of the session nearest `day` within the window, the earlier
    one on a tie: the NAV the report printed, or the last one before it."""
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return None
    lo, hi = when - timedelta(days=BEFORE_DAYS), when + timedelta(days=AFTER_DAYS)
    best = None
    for index, row in bars.iterrows():
        session = index.date()
        close = float(row["Close"])
        if lo <= session <= hi and close > 0:
            key = (abs((session - when).days), session > when)
            if best is None or key < best[0]:
                best = (key, close)
    return best[1] if best else None


def _gap(close: float | None, price: float) -> float | None:
    return None if close is None else abs(close / price - 1)


def _pick(gaps: dict[str, float]) -> str | None:
    ranked = sorted((g, s) for s, g in gaps.items())
    if not ranked or ranked[0][0] > TOLERANCE:
        return None
    best, symbol = ranked[0]
    if len(ranked) > 1:
        second = ranked[1][0]
        if second - best < MARGIN or second < 3 * best:
            return None
    return symbol


def _period(days: Iterable[str]) -> str:
    """The shortest Yahoo period that reaches back to the oldest day."""
    oldest = min((date.fromisoformat(d) for d in days), default=date.today())
    back = (date.today() - oldest).days + BEFORE_DAYS + 7
    for period, span in (("1mo", 30), ("3mo", 91), ("6mo", 182), ("1y", 365),
                         ("2y", 730), ("5y", 1826), ("10y", 3652)):
        if back <= span:
            return period
    return "max"


def _search(query: str) -> list[tuple[str, str]]:
    from stocks.data import symbols

    out = []
    rows = symbols._quotes(query, SEARCH_COUNT)
    # A search cooling off answers [] too, and that is not "nothing listed".
    if not rows and not symbols.reachable():
        raise Unanswered(query)
    for row in rows:
        symbol = str(row.get("symbol") or "").strip()
        name = str(row.get("longname") or row.get("shortname") or "").strip()
        if symbol and name and row.get("quoteType") in _FUND_TYPES:
            out.append((symbol, name))
    return out


def _bars(syms: list[str], period: str) -> dict:
    from stocks.data import fetch

    # A side errand: one try, inside the preview's patience, and a refusal
    # here does not close Yahoo to the rest of the app.
    return fetch.fetch_many(syms, period=period, auto_adjust=False,
                            budget=BARS_BUDGET_S, attempts=1, trip=False)


def resolve(
    lines: list[Line],
    *,
    search: Callable[[str], list[tuple[str, str]]] = _search,
    bars: Callable[[list[str], str], dict] = _bars,
) -> dict[str, str]:
    """name -> the NAV line each line is, for those one candidate settles.

    Searches broad first and stops asking for a line once it is placed; one
    download prices every candidate of a round. A Yahoo that will not answer
    places nothing, and nothing is guessed.
    """
    wanted = [line for line in lines if line.price > 0 and _valid(line.day)]
    found: dict[str, str] = {}
    names: dict[str, str] = {}
    priced: dict[str, object] = {}
    asked: set[str] = set()
    period = _period(line.day for line in wanted)
    while len(asked) < MAX_SEARCHES:
        open_lines = [line for line in wanted if line.name not in found]
        # Each open line's next prefix not yet asked, shared where they agree.
        queries = list(dict.fromkeys(
            q for line in open_lines
            for q in [next((q for q in _queries(line.name) if q not in asked), None)]
            if q is not None))
        if not queries:
            break
        try:
            for query in queries[: MAX_SEARCHES - len(asked)]:
                asked.add(query)
                for symbol, name in search(query):
                    names.setdefault(symbol, name)
        except Unanswered:
            # Price what was listed before the search went quiet, then stop.
            queries = []
        fresh = [s for s in names if s not in priced]
        if fresh:
            try:
                got = bars(fresh, period)
            except Exception as exc:  # noqa: BLE001 — a refused download places nothing
                obs.warn("import.named_funds.bars_failed", error_type=type(exc).__name__)
                break
            for symbol in fresh:
                frame = got.get(symbol)
                priced[symbol] = None if frame is None or frame.empty else frame
        for line in open_lines:
            gaps = {}
            for symbol, name in names.items():
                frame = priced.get(symbol)
                if frame is None or not reads_as(line.name, name):
                    continue
                if (gap := _gap(_near(frame, line.day), line.price)) is not None:
                    gaps[symbol] = gap
            if (symbol := _pick(gaps)) is not None:
                found[line.name] = symbol
        if not queries:
            break
    obs.event("import.named_funds", lines=len(wanted), found=len(found),
              searches=len(asked), candidates=len(names))
    return found


def _valid(day: str) -> bool:
    try:
        return date.fromisoformat(day) <= date.today()
    except (TypeError, ValueError):
        return False
