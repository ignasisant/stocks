"""What if I sold? A sale that has not happened, run through the tax engine.

"How much tax would I pay if I sold my NVDA?" is not a question a model can
answer from memory, and it is not one a model should answer at all: the
figure depends on which lots the jurisdiction says go first, what else was
realised this year, and the brackets. The app already knows all three — it is
exactly what the Tax tab reports. So the answer is computed here, the same
way: the ledger replayed under the jurisdiction's own matching rule and
currency, once as it is and once with one more sale today, and the difference
is the scenario.

The scenario reaches the reader twice. Its figures ride on the question to
the model, so the prose quotes numbers that came from the engine rather than
inventing them; and it is drawn under the answer as an A2UI surface with a
slider, whose every release asks the engine again for that many shares
(`POST /chat/actions`). No model sees a slider move.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from pathlib import Path

from stocks import obs
from stocks.chat import a2ui, market
from stocks.config import currency_symbol
from stocks.data.listing import price_units, quote_unit
from stocks.formatting import DECIMAL_COMMA, bound, fmt_count
from stocks.portfolio.whatif import Scenario, replay

# A sale being contemplated, in the two languages the app speaks. The gate is
# cheap and loose on purpose: a false hit costs one replay and no model call,
# and a message that is not about a holding never gets a surface anyway.
_SELL_RE = re.compile(
    r"\bvend(?:o|er|erlas?|erlos?|iera|iese|er[ií]a|emos|es|a)\b|\bsell(?:ing)?\b|"
    r"\bsold\b|\btrim(?:ming)?\b|\bliquid(?:ar|o|ate)\b|\bdeshacerme\b|\bcash out\b",
    re.IGNORECASE,
)
_HALF_RE = re.compile(r"\b(?:la mitad|half)\b", re.IGNORECASE)
_COUNT_RE = re.compile(
    r"(\d+(?:[.,]\d+)*)\s*(?:acciones|títulos|titulos|participaciones|shares|"
    r"units|unidades)\b",
    re.IGNORECASE,
)
# "1.000" or "1,000,000": a separator before exactly three digits each time.
_GROUPED_RE = re.compile(r"[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*")

SURFACE_ID = "whatif"
ACTION = "simulate"


def wants(message: str) -> bool:
    """Whether the message is contemplating a sale."""
    return bool(_SELL_RE.search(message or ""))


def _readings(text: str) -> list[float]:
    """What a typed count can mean, likeliest first. "1.000 acciones" is a
    thousand of them, and was read as one; it is also 1.0 of a coin, which is
    the reading left when a thousand is more than the holding."""
    last = max(text.rfind("."), text.rfind(","))
    if last < 0:
        return [float(text)]
    mark = text[last]
    other = "," if mark == "." else "."
    try:
        if other in text:  # both: the last one marks the decimals
            return [float(text.replace(other, "").replace(mark, "."))]
        if _GROUPED_RE.fullmatch(text):
            grouped = float(text.replace(mark, ""))
            return [grouped] if text.count(mark) > 1 else [
                grouped, float(text.replace(mark, "."))]
        return [float(text.replace(mark, "."))]
    except ValueError:  # "1,5,2": not a number in either reading
        return []


def count_asked(message: str, held: float | None = None) -> float | None:
    """The share count the message names, or None. `held` settles a count
    that reads two ways."""
    hit = _COUNT_RE.search(message or "")
    readings = [r for r in _readings(hit.group(1)) if r > 0] if hit else []
    if not readings:
        return None
    # "1.000" of a holding of 2.5 coins is one coin; of 500 whole shares it
    # is a thousand, more than there is, and not one share.
    if (held is not None and readings[0] > held and len(readings) > 1
            and not float(held).is_integer() and readings[1] <= held):
        return readings[1]
    return readings[0]


def shares_asked(message: str, held: float) -> float:
    """How many shares the message is about: a count, half, or all of them.
    A count above the holding is the whole holding (`oversize` says so)."""
    if _HALF_RE.search(message or ""):
        return round(held / 2, 6)
    asked = count_asked(message, held)
    return asked if asked is not None and asked <= held else held


def oversize(asked: float | str | None, s: Scenario, lang: str = "en") -> str:
    """The prompt's line when more shares were asked about than are held: the
    figures are the whole holding's, and the answer has to say why. `asked`
    is a count, or the message that names one."""
    if isinstance(asked, str):
        asked = None if _HALF_RE.search(asked) else count_asked(asked, s.held)
    if asked is None or asked <= s.held:
        return ""
    return (f"\n- the question was about {fmt_count(asked, lang, 8)} shares, more "
            f"than the {fmt_count(s.held, lang, 8)} held: the figures above are for "
            "the whole holding, and the answer says so")


def _price(ticker: str) -> tuple[float, str] | None:
    """Today's price of one share, in a currency a rate exists for.

    London quotes in pence ("GBp") and a ledger holds pounds: read as printed,
    100 shares at 460p sold for 46,000 instead of 460.
    """
    quote = next(iter(market.quotes([ticker])), None)
    if quote is None or not quote.price:
        return None
    currency, scale = quote_unit(quote.currency)
    if currency is None:
        # A quote that names no currency is still in its listing's unit.
        currency, scale = price_units([ticker], {}).get(ticker, ("", 1.0))
    return float(quote.price) * scale, currency


def simulate(*, db: Path, prefs_path: Path, ticker: str,
             shares: float | Callable[[float], float] | None = None,
             price: tuple[float, str] | None = None,
             today: date | None = None) -> Scenario | None:
    """The sale of `shares` of `ticker` today, or None when there is nothing
    to sell or no price to sell it at. `shares` None is the whole holding; a
    callable is asked with the holding's size (`shares_asked`), since how
    many "half" is depends on a replay this function is the one to run."""
    book = replay(db=db, prefs_path=prefs_path, today=today)
    held = book.held(ticker) if book is not None else None
    if book is None or held is None:
        return None
    quoted = price or _price(held.ticker)
    if quoted is None:
        return None
    if shares is None:
        wanted = held.quantity
    elif isinstance(shares, (int, float)):
        wanted = float(shares)
    else:
        wanted = shares(held.quantity)
    sale = book.scenario(held.ticker, wanted, quoted[0], quoted[1] or held.currency)
    if sale is not None and sale.shares > 0:
        obs.event("chat.whatif", jurisdiction=book.code,
                  part=round(sale.shares / held.quantity, 2))
    return sale


def target(message: str, watchlist: Path | None, focus: str) -> str:
    """The symbol a sale question is about: named, or the one on screen."""
    known = market.watchlist_names(watchlist) if watchlist else {}
    # No name lookup: a symbol the reader does not hold has nothing to sell,
    # and the replay says so faster than a Yahoo search would.
    found = market.mentioned(message, known, focus, lookup=lambda _name: "")
    return found[0] if found else ""


# -------------------------------------------------------------------- surface


def _money(
    value: float, currency: str, signed: bool = False, lang: str = "en"
) -> str:
    """A whole amount the way `lang` writes money: "€2,920", "2.920 €"."""
    n, p = bound(lang)
    # Nought has no direction: a loss under half a unit is "€0", not "-€0".
    whole = round(abs(value))
    sign = "" if not whole else "+" if signed and value > 0 else "-" if value < 0 else ""
    figure = n(abs(value), 0)
    if lang.split("-")[0].lower() not in DECIMAL_COMMA:
        return f"{sign}{currency_symbol(currency)}{figure}"
    # As the daily card writes it (`daily_analysis._money`).
    mark = currency_symbol(currency).strip() or currency.upper()
    return f"{sign}{figure} {mark}"


def view(s: Scenario, translate, lang: str = "en") -> dict:
    """The figures the surface shows, formatted: its `/view` data."""
    return {
        "proceeds": _money(s.proceeds, s.currency, lang=lang),
        "gain": _money(s.gain, s.currency, signed=True, lang=lang),
        "gain_tone": "up" if s.gain > 0 else "down" if s.gain < 0 else "flat",
        "tax": _money(s.extra_tax, s.currency, signed=True, lang=lang),
        "tax_tone": "down" if s.extra_tax > 0 else "up" if s.extra_tax < 0 else "flat",
        "tax_hint": translate(
            "chat.whatif_tax_hint", year=s.year,
            before=_money(s.tax_before, s.currency, lang=lang),
            after=_money(s.tax_after, s.currency, lang=lang),
        ),
    }


def surface(s: Scenario, translate, lang: str = "en") -> list[dict]:
    """A slider over the holding and the three figures that move with it."""
    # Whole shares for a whole holding; a hundredth of it for a fractional
    # one (crypto, a fund), which a one-share step would make unmovable.
    whole = s.held >= 1 and float(s.held).is_integer()
    step = 1 if whole else round(s.held / 100, 6) or 1
    parts = [
        a2ui.component("root", "Column",
                       children=["head", "shares", "figures", "note"]),
        a2ui.component("head", "Row", children=["ticker", "title"], align="center"),
        a2ui.component("ticker", "Ticker", symbol=s.ticker),
        a2ui.component("title", "Text", text=translate("chat.whatif_title"),
                       variant="h3"),
        a2ui.component(
            "shares", "Slider", label=translate("chat.whatif_shares"),
            value=a2ui.path("/shares"), min=0, max=s.held, step=step,
            action=a2ui.event(ACTION, ticker=s.ticker, shares=a2ui.path("/shares")),
        ),
        a2ui.component("figures", "Row",
                       children=["proceeds", "gain", "tax"]),
        a2ui.component("proceeds", "Metric", label=translate("chat.whatif_proceeds"),
                       value=a2ui.path("/view/proceeds")),
        a2ui.component("gain", "Metric", label=translate("chat.whatif_gain"),
                       value=a2ui.path("/view/gain"), tone=a2ui.path("/view/gain_tone")),
        a2ui.component("tax", "Metric", label=translate("chat.whatif_tax"),
                       value=a2ui.path("/view/tax"), tone=a2ui.path("/view/tax_tone"),
                       hint=a2ui.path("/view/tax_hint")),
        a2ui.component("note", "Text", text=translate("chat.whatif_note"),
                       variant="caption"),
    ]
    data = {"shares": s.shares, "view": view(s, translate, lang)}
    return a2ui.surface(SURFACE_ID, parts, data)


def moved(s: Scenario, translate, lang: str = "en") -> list[dict]:
    """The same surface after the slider moved: its data, nothing else."""
    return [a2ui.data_update(SURFACE_ID, "/view", view(s, translate, lang)),
            a2ui.data_update(SURFACE_ID, "/shares", s.shares)]
