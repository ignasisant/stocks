"""Formatting primitives shared by the notification messages.

Pure text, no network, no clock: the briefing, the price alerts and the
reminder print the same money and the same dates, and a reader who gets all
three should not be able to tell they were written by three modules.

Everything here is plain text for a Web Push notification (`webpush.send_all`):
a title and a body the device draws as they are, with no markup to escape and
no links — the tap opens one page, named by the message's `url`.
"""

from __future__ import annotations

from datetime import date

from stocks.config import currency_symbol
from stocks.formatting import DECIMAL_COMMA, MONTHS, fmt_num, fmt_pct

# What a notification body shows before the device folds it: two or three
# lines on Android, fewer on a watch. Past this the reader opens the page.
BODY_LINES = 3
LINE_CHARS = 120


def money(
    amount: float, currency: str = "EUR", lang: str = "en", sign: bool = False
) -> str:
    """A whole amount the way the reader writes it: "€48,230" in English,
    "48.230 €" in Spanish and Italian — separators and the unit's side both.

    An amount that rounds to nought carries no sign (`fmt_num`).
    """
    text = fmt_num(amount, 0, lang, signed=sign)
    # The table pads a code used as a prefix ("CHF "); the gap is ours here.
    padded = currency_symbol(currency)
    symbol, gap = padded.strip(), " " * padded.endswith(" ")
    if (lang or "en").split("-")[0].lower() in DECIMAL_COMMA:
        return f"{text} {symbol}".rstrip()
    if text[0] in "+-":
        return f"{text[0]}{symbol}{gap}{text[1:]}"
    return f"{symbol}{gap}{text}"


def signed(amount: float, currency: str = "EUR", lang: str = "en") -> str:
    """+€415 / +415 € — a change, with its sign."""
    return money(amount, currency, lang, sign=True)


def percent(
    fraction: float, lang: str = "en", digits: int = 2, sign: bool = True
) -> str:
    """-2.51% / -2,51% — unsigned when it rounds to nought."""
    return fmt_pct(fraction, digits, lang, signed=sign)


def delta(change: float, pct: float, currency: str = "EUR", lang: str = "en") -> str:
    return f"{signed(change, currency, lang)} ({percent(pct, lang)})"


def date_line(d: date, lang: str) -> str:
    wd = WEEKDAYS.get(lang, WEEKDAYS["en"])[d.weekday()]
    mo = MONTHS.get(lang, MONTHS["en"])[d.month - 1]
    return f"{wd} {d.day} {mo}"


WEEKDAYS = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "es": ("lun", "mar", "mié", "jue", "vie", "sáb", "dom"),
    "it": ("lun", "mar", "mer", "gio", "ven", "sab", "dom"),
}



def clip(text: str, limit: int = LINE_CHARS) -> str:
    """One line, whitespace folded, cut with an ellipsis past `limit`."""
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def body(lines: list[str | None]) -> str:
    """The notification body: the first BODY_LINES non-empty lines, clipped.

    Callers list lines most important first; whatever does not fit is what the
    page the tap opens is for.
    """
    kept = [clip(line) for line in lines if line and line.strip()]
    return "\n".join(kept[:BODY_LINES])


def message(
    title: str, lines: list[str | None], url: str, tag: str,
    actions: list[dict] | None = None,
) -> dict:
    """The service worker's JSON (`assets/sw.js`): what it shows, where it goes.

    `tag` makes a newer notification of the same kind replace the one still
    on screen — yesterday's briefing is not worth a second row. `actions` are
    buttons under it, each {"action", "title", "url"}, where the browser
    draws them (not iOS: there the tap is the only way in).
    """
    out = {"title": clip(title, 80), "body": body(lines), "url": url, "tag": tag}
    if actions:
        out["actions"] = [
            {"action": a["action"], "title": clip(a["title"], 30), "url": a["url"]}
            for a in actions
        ]
    return out
