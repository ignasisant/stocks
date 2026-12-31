"""Parse a Revolut trading account-statement PDF into ledger Transactions.

Revolut renders the same statement as CSV or PDF; the PDF's "Transactions"
table carries the CSV columns (Date, Ticker, Type, Quantity, Price per share,
Total Amount, Currency, FX Rate) but as positioned text, so this module only
does *extraction* — each recognised line becomes a canonical row dict and is
fed through revolut.parse_rows, the exact pipeline the CSV uses. Row sanity
checks, skip reasons and fee derivation are therefore identical across both.

Extraction is anchor-based rather than positional: a line is a transaction iff
it contains a known Type keyword (BUY - MARKET, DIVIDEND, STOCK SPLIT, …).
Whatever sits left of the type is date + ticker; money and numbers to the
right map to quantity / price / total. Layout drift (fonts, column x-offsets,
page headers, the portfolio-breakdown section) is thus ignored for free.
Anything with a type keyword that still fails to parse lands in `skipped`
with a reason — never silently dropped. The CSV export stays the preferred
input; the PDF path exists for statements only kept as PDF.

Two layouts are in the wild. The older one prints the side inside the type
("BUY - MARKET") and ends each row with Currency + FX Rate. The 2026 one
splits them — Type "Trade - Market", then a Side column ("Buy"/"Sell") — puts
the time and zone after the date ("01 Dec 2025 14:31:21 GMT"), drops the FX
columns and prints Fees and Commission instead. Its rows are rewritten into
the older type string here, and its two charge columns become the row's fee,
so parse_rows never learns there were two layouts.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path

from stocks.portfolio import revolut, upload_guard
from stocks.portfolio.statement import ParseResult

# The Type strings Revolut uses, longest-first so "DIVIDEND TAX (CORRECTION)"
# wins over "DIVIDEND". Matched case-insensitively, tolerant of -/– dashes.
_TYPE_PATTERNS = [
    r"DIVIDEND TAX \(CORRECTION\)",
    r"BUY\s*[-–]\s*(?:MARKET|LIMIT|STOP)",
    r"SELL\s*[-–]\s*(?:MARKET|LIMIT|STOP)",
    r"TRADE\s*[-–]\s*(?:MARKET|LIMIT|STOP)",
    r"CASH TOP-?UP",
    r"CASH WITHDRAWAL",
    r"STOCK SPLIT",
    r"RETURN OF CAPITAL",
    r"CUSTODY FEE",
    r"DIVIDEND",
    r"REWARD",
    r"TRANSFER",
]
_TYPE_RE = re.compile("(" + "|".join(_TYPE_PATTERNS) + ")", re.IGNORECASE)

# Money renders symbol-first ("US$294.55", "USD 3,000.00", "€28.69") or, in
# European locales, symbol-last ("2.000,00 €"). One regex can't hold both:
# in "34.28 US$87.49" the symbol binds right (quantity, then prefix money) but
# in "28,69 € 2.000,00 €" it binds left — so the style is detected per line
# (which attachment occurs more often) and the matching regex is applied.
# Currency *codes* (USD, EUR…) always precede their number: that's how the
# Currency + FX Rate columns render ("USD 1.0427") in either locale.
_SYMBOLS = r"US\$|CA\$|A\$|HK\$|\$|€|£"
_CODES = r"(?<![A-Z])(?:USD|EUR|GBP|CHF|SEK|DKK|NOK|PLN|RON)(?![A-Z])"
# A minus can stand before the symbol ("-US$2.46"). It is kept apart from the
# number: a trade's total may print as money leaving the account, while a
# dividend with one is money taken back, not paid.
_MONEY_PREFIX_RE = re.compile(
    rf"(?:(?<![\w.,])(?P<sign>-))?(?:{_SYMBOLS}|{_CODES})\s*(?P<num>-?\d[\d.,]*)"
)
_MONEY_SUFFIX_RE = re.compile(
    rf"(?:(?P<num>-?\d[\d.,]*)\s*(?:{_SYMBOLS}))|(?:{_CODES})\s*(?P<num2>-?\d[\d.,]*)"
)
_PREFIX_HINT = re.compile(rf"(?:{_SYMBOLS})\s?\d")
_SUFFIX_HINT = re.compile(rf"\d\s?(?:{_SYMBOLS})")


def _money_tokens(
    text: str,
) -> tuple[list[tuple[str, str]], list[tuple[int, int]], list[bool]]:
    """(full_token, number_string) pairs, their spans, and whether a minus
    stands before each one's symbol; style-aware."""
    prefix_style = len(_PREFIX_HINT.findall(text)) >= len(_SUFFIX_HINT.findall(text))
    pattern = _MONEY_PREFIX_RE if prefix_style else _MONEY_SUFFIX_RE
    hits = list(pattern.finditer(text))
    tokens = [
        (h.group(0), h.group("num") or (h.groupdict().get("num2") or ""))
        for h in hits
    ]
    return tokens, [h.span() for h in hits], [
        bool(h.groupdict().get("sign")) for h in hits]
_NUMBER_RE = re.compile(r"-?\d[\d.,]*")
_CCY_RE = re.compile(r"\b(USD|EUR|GBP|CHF|SEK|DKK|NOK|PLN|RON)\b")
_SYMBOL_CCY = {"US$": "USD", "$": "USD", "€": "EUR", "£": "GBP"}

_TICKER_RE = re.compile(r"^[A-Z0-9]{1,6}(?:[.\-][A-Z0-9]{1,4})?$")

# A holdings-table line: code, the security's name, its ISIN, then the
# quantity held. The quantity is what tells it from a sentence that happens to
# hold an ISIN.
_HOLDING_RE = re.compile(
    r"^(?P<code>[A-Z0-9]{1,6}(?:[.\-][A-Z0-9]{1,4})?)\s+(?P<name>\S.*?)\s"
    r"(?P<isin>[A-Z]{2}[A-Z0-9]{9}\d)\s+(?P<qty>\d[\d.,]*)\s"
)

# The time (and zone) a date may carry: "13:09:01 GMT", "T14:30:00.000Z".
# Cut before the ticker is looked for, or "GMT" reads as the ticker.
_TIME_RE = re.compile(
    r"[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?"
    r"(?:\s*(?:GMT|UTC|Z|[+-]\d{2}:?\d{2}))?(?=\s|$)",
    re.IGNORECASE,
)

# The 2026 layout's Side column, which completes a "Trade - …" type.
_SIDE_RE = re.compile(r"\b(BUY|SELL)\b", re.IGNORECASE)

# Month names as they appear in en and es statements ("24 feb. 2025").
_MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [
            ("jan", "ene", "january", "enero"),
            ("feb", "february", "febrero"),
            ("mar", "march", "marzo"),
            ("apr", "abr", "april", "abril"),
            ("may", "mayo"),
            ("jun", "june", "junio"),
            ("jul", "july", "julio"),
            ("aug", "ago", "august", "agosto"),
            ("sep", "sept", "september", "septiembre"),
            ("oct", "october", "octubre"),
            ("nov", "november", "noviembre"),
            ("dec", "dic", "december", "diciembre"),
        ]
    )
    for m in names
}


def parse_pdf(source: str | Path | bytes) -> ParseResult:
    """Extract the transactions table from a Revolut statement PDF."""
    import pdfplumber  # heavy import, only needed on the PDF path

    opened = io.BytesIO(source) if isinstance(source, bytes) else source
    with pdfplumber.open(opened) as pdf:
        lines = [
            line
            for page in upload_guard.pages(pdf)
            for line in (page.extract_text() or "").splitlines()
        ]
    return parse_lines(lines)


def parse_lines(lines: list[str]) -> ParseResult:
    """Anchor-based line extraction; separate from parse_pdf for testability."""
    rows = [_row_from_line(line, m) for line in lines if (m := _TYPE_RE.search(line))]
    result = revolut.parse_rows(rows)
    result.isins = _isins(lines)
    result.names = _names(lines, result.isins)
    result.holdings = _holdings(lines)
    return result


def _holdings(lines: list[str]) -> dict[str, float]:
    """code -> shares held at the statement's end, from the holdings table.

    A code printed on two lines is skipped: which one is the balance is not
    knowable, and a wrong reference would warn about a book that is right.
    """
    found: dict[str, float] = {}
    clash: set[str] = set()
    for line in lines:
        if _TYPE_RE.search(line) or not (m := _HOLDING_RE.match(line.strip())):
            continue
        try:
            qty = float(_normalize_number(m.group("qty")))
        except ValueError:
            continue
        code = m.group("code")
        if code in found:
            clash.add(code)
        found[code] = qty
    return {code: qty for code, qty in found.items() if code not in clash}


def _isins(lines: list[str]) -> dict[str, str]:
    """code -> ISIN from the holdings table, which prints both on one line:
    "MEQA Merlin Properties SOCIMI S.A. ES0105025003 631.438159 €12.24 …".

    The transactions table never carries an ISIN, and the holdings table lists
    only what is still held, so a code sold off before the statement's end has
    none. A code printed with two ISINs is neither's.
    """
    found: dict[str, str] = {}
    for line in lines:
        if _TYPE_RE.search(line) or not (m := _HOLDING_RE.match(line.strip())):
            continue
        code, isin = m.group("code"), m.group("isin")
        found[code] = isin if found.get(code, isin) == isin else ""
    return {code: isin for code, isin in found.items() if isin}


def _names(lines: list[str], isins: dict[str, str]) -> dict[str, str]:
    """code -> the security's name, from the holdings lines `_isins` kept."""
    return {
        m.group("code"): m.group("name").strip()
        for line in lines
        if not _TYPE_RE.search(line)
        and (m := _HOLDING_RE.match(line.strip()))
        and m.group("code") in isins
    }


def _row_from_line(line: str, m: re.Match) -> dict:
    """Split one text line around the Type keyword into a canonical row dict."""
    left, right = line[: m.start()].strip(), line[m.end() :].strip()
    left = _TIME_RE.sub("", left, count=1).strip()
    rtype = m.group(0).upper().replace("–", "-")

    # 2026 layout: "Trade - Market … Buy …" becomes "BUY - MARKET". A trade
    # row without a side keeps its "TRADE" type, which parse_rows reports as
    # unrecognised rather than guessing a direction.
    side = _SIDE_RE.search(right) if rtype.startswith("TRADE") else None
    if side:
        rtype = side.group(1).upper() + rtype[len("TRADE"):]

    # Left side: "<date> <TICKER>" — ticker only when the trailing token looks
    # like one AND isn't the tail of the date (month names, 4-digit years). A
    # code of bare digits (639) is the ticker once the tokens before it already
    # make a whole date; otherwise it is the year.
    date_part, ticker = left, ""
    tokens = left.split()
    if tokens:
        tail = tokens[-1]
        head = " ".join(tokens[:-1])
        if (
            _TICKER_RE.match(tail)
            and tail.lower().rstrip(".") not in _MONTHS
            and (
                not re.fullmatch(r"\d{1,4}", tail)
                or re.fullmatch(r"\d{4}-\d{2}-\d{2}", _to_iso(head))
            )
        ):
            ticker, date_part = tail, head

    money, money_spans, taken = _money_tokens(right)
    plain = [
        t.group(0)
        for t in _NUMBER_RE.finditer(right)
        if not any(s <= t.start() < e for s, e in money_spans)
    ]

    # Column order in the statement is Quantity, Price, Total, Currency, FX.
    # The Currency + FX Rate columns can render as "USD 1.0427", which the
    # money regex also matches — so tokens are assigned by column order, never
    # from the tail: trades read price then total; dividend/cash/split rows
    # have no price column, their first money token is the total.
    is_trade = rtype.startswith(("BUY", "SELL"))
    quantity = plain[0] if plain and is_trade else ""
    if is_trade and len(money) >= 2:
        price, amount = money[0][1], money[1][1]
    elif money:
        price, amount = "", money[0][1]
        if taken[0] and not amount.startswith("-"):
            amount = "-" + amount
    else:
        price = amount = ""
    if not is_trade and "SPLIT" in rtype:
        quantity = plain[0] if plain else ""  # shares added by the split

    # Fees + Commission, the 2026 layout's last two columns. Only there: in
    # the older layout the tokens after the total are Currency + FX Rate.
    fee = ""
    if side and is_trade and len(money) >= 4:
        fee = f"{sum(float(_normalize_number(n) or 0) for _, n in money[2:4]):.2f}"

    ccy = _CCY_RE.search(right)
    currency = ccy.group(1) if ccy else ""
    if not currency and money:
        for sym, code in _SYMBOL_CCY.items():
            if sym in money[0][0]:
                currency = code
                break

    return {
        "date": _to_iso(date_part),
        "ticker": ticker,
        "type": rtype,
        "quantity": _normalize_number(quantity),
        "price": _normalize_number(price),
        "amount": _normalize_number(amount),
        "currency": currency,
        "fee": fee,
    }


def _to_iso(value: str) -> str:
    """Statement date in any supported rendering -> ISO YYYY-MM-DD.

    Unparseable strings pass through untouched: statement.parse_date will then
    reject the row into `skipped` with the original text in the reason.
    """
    v = value.strip().rstrip(",")
    head = v.split("T", 1)[0].split(" ", 1)[0]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", head):
        return head
    # "24 feb. 2025" / "24 February 2025" (en + es month names)
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-zÀ-ÿ]+)\.?\s+(\d{4})", v)
    if m and m.group(2).lower().rstrip(".") in _MONTHS:
        month = _MONTHS[m.group(2).lower().rstrip(".")]
        return f"{int(m.group(3)):04d}-{month:02d}-{int(m.group(1)):02d}"
    # "24/02/2025" — day-first (statement locale); month-first only when the
    # first field can't be a day. Truly ambiguous dates parse day-first and
    # the validation layer flags impossibilities (future dates etc.).
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", v)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        day, month = (a, b) if b <= 12 else (b, a)
        try:
            return datetime(y, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return value
    return value


def _normalize_number(token: str) -> str:
    """Normalise a number string to US format for statement.money.

    Handles both renderings Revolut uses: "1,723.00" (en) and "1.723,00" (es).
    Rule: when both separators appear, the last one is the decimal mark; a
    lone comma is a decimal mark unless it forms clean thousands groups.
    """
    t = token.strip()
    if not t:
        return t
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):  # 1.723,00 -> es style
            t = t.replace(".", "").replace(",", ".")
        else:  # 1,723.00 -> already US style
            t = t.replace(",", "")
    elif "," in t:
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+", t):  # 1,723 -> thousands
            t = t.replace(",", "")
        else:  # 28,69 -> decimal comma
            t = t.replace(",", ".")
    return t
