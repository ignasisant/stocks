"""App operations the assistant can perform — the chat's tool registry.

Same architecture as the skill router (web/chat_skills.py): a keyword gate
keeps overhead at zero for normal analysis questions; when it hits, one cheap
classifier-model call turns the message into a structured Action — favorite a
ticker, set price alerts, put it in a group, add it to the watchlist, record a
position — which is then executed through the same helpers the profile editor
uses. Anything the parser can't turn into a valid action degrades to None and
the message flows on to the normal LLM answer: tools add a fast path, they
never block chat.

Each tool is one TOOLS entry: the catalog line the router reads, a parser that
turns the reply's JSON into validated args (returning None to reject), a
runner that applies it to the account's watchlist, and the locale key of its
confirmation. Adding a tool means adding an entry — the system prompt, the
valid-action list and the dispatch all derive from the registry.

The router prompt is deliberately a JSON contract rather than provider-native
tool calling: the keyless free chain hops across OpenAI-compatible backends
whose tool support varies, and Provider only exposes a text stream. A native
adapter can be added per provider later without touching the tools themselves.

Auth is imported lazily inside the runners so parsing stays trivially
testable; all UI — confirmation cards, i18n — lives with the caller that
dispatches here (chat/engine/).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ConfigDict

from stocks import obs, userstore
from stocks.llm import structured

if TYPE_CHECKING:
    from stocks.llm import Provider

# Symbols as the app knows them: Yahoo tickers, broker codes, crypto pairs
# (BTC-EUR), class shares (BRK.B).
_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,14}$")
# The most symbols one watchlist action takes ("añádelas" after a list of
# twenty). A runaway reply is cut here rather than written to the watchlist.
MAX_SYMBOLS = 25

# Cheap gate so the extra classifier call only happens when the message could
# plausibly be an action (EN + ES vocabulary). False positives are fine — the
# parser returns null and chat proceeds; false negatives just mean no action.
_GATE_RE = re.compile(
    r"favou?rit|\bfav\b|alert|av[ií]s|notif|\btag\b|etiquet|group|grupo|"
    r"watchlist|seguimiento|a[ñn]ad|agreg|quita|elimin|\badd\b|\bremove\b|"
    r"\bdrop\b|shares|acciones|particip|position|posici[oó]n|"
    r"precio medio|coste medio|cost basis|"
    # The book: rows the reader wants shown, fixed, removed or undone.
    r"transacci|transaction|operaci[oó]n|movimiento|\btrades?\b|borra|"
    r"\bedit|corrig|correct|cambia|fusion|\bmerge\b|traspas|transfer|"
    r"deshaz|deshacer|\bundo\b|revert|renombr|rename|duplicad|duplicate|"
    r"\blibro\b|ledger|arregl|\bfix\b|apunta|registra|\brecord\b|"
    r"\bbroker\b|historial|fund switch|\bswitched\b|"
    # Closing a position: "ya no tengo X, ciérrala", "I sold all my X".
    r"cierr|ci[eé]rr|\bclose (?:it|out|my|the|that|this)\b|"
    r"ya no (?:la |lo )?tengo|no longer (?:hold|own|have)|"
    r"\bvend[ií]|\bsold\b|"
    # Opening one: "I hold: 10 NVDA at 120, bought 2024-03-01", the line the
    # import page's "type your positions" puts in the composer.
    r"\bbought\b|\bcompr[eé]\b|\bcomprad[oa]s?\b|\bI (?:hold|own)\b|"
    r"\btengo\s*:",
    re.IGNORECASE,
)


def maybe_action(text: str) -> bool:
    """Whether the message is worth one classifier call."""
    return bool(_GATE_RE.search(text))


# A question riding on the request: "avísame si NVDA cae un 5% y explícame el
# ROIC" once got the alert card and nothing about ROIC. Spanish, Catalan and
# English, like the rest of the gate.
_ASKS_MORE_RE = re.compile(
    r"\bexpl[ií]c|\bexplain|\bqu[eéè] (?:es|és|son|són|significa|vol dir)\b"
    r"|\bwhat(?:'s| is| are| does)\b|\bwhy\b|\bpor ?qu[eé]\b|\bper qu[eè]\b"
    r"|\bc[oó]mo (?:se )?calcula|\bcom es calcula|\bhow (?:do|does|is)\b",
    re.IGNORECASE,
)


def asks_more(text: str) -> bool:
    """Whether the message asks a question beside the action it requests,
    so a watchlist card alone would leave half of it unanswered."""
    return bool(_ASKS_MORE_RE.search(text))


# A reply that only carries a request on ("sí", "venta de 100 a 26,17") names
# none of the gate's words. Short is the tell: a new request worth parsing on
# its own says what it wants, and the gate reads that.
_FOLLOW_UP_WORDS = 12
# The turns the classifier reads above the message, each cut to this long.
_EARLIER_TURNS = 4
_EARLIER_CHARS = 300


def continues(message: str, earlier: Sequence[dict]) -> bool:
    """Whether a short message may finish a request made just before it.

    Read alone, "Venta de 100 acciones a 26,17" has no ticker and "sí" has
    nothing at all, so a sale reported over three messages never became a
    proposal: the model answered instead, asking for the same sale "in one
    sentence" again. After the app's own question about a recorded trade, or
    after a message the gate let through, a short one is worth the classifier
    call too, and the classifier reads the turns above it (`earlier_turns`)."""
    if len(message.split()) > _FOLLOW_UP_WORDS:
        return False
    last: dict[str, dict] = {}
    for turn in reversed(earlier):
        last.setdefault(str(turn.get("role")), turn)
    asked = last.get("assistant", {})
    # The app's question about a trade — asked in words, or as the form a
    # missing figure puts under it (`book.fill`), which "100 a 26,17" typed
    # instead answers just as well.
    offer = asked.get("proposal")
    if is_book(str(asked.get("action") or "")) and (
            not offer or (isinstance(offer.get("book"), dict)
                          and "fill" in offer["book"]
                          and offer.get("state") == "pending")):
        return True
    return maybe_action(str(last.get("user", {}).get("content", "")))


def earlier_turns(earlier: Sequence[dict], limit: int = _EARLIER_TURNS) -> str:
    """The last turns above the message, as the classifier's context ("" with none)."""
    lines = []
    for turn in earlier[-limit:]:
        whole = " ".join(str(turn.get("content", "")).split())
        text = whole[:_EARLIER_CHARS]
        if text:
            who = "User" if turn.get("role") == "user" else "Assistant"
            # The cut keeps the classifier cheap, but "añádelas" after a table
            # of ten names means every one of them, and the cut kept the first.
            # What it left out is passed on as the symbols it names.
            rest = _symbols_in(whole[_EARLIER_CHARS:], skip=text)
            if rest:
                text += f" … (also names: {', '.join(rest)})"
            lines.append(f"{who}: {text}")
    if not lines:
        return ""
    return "Earlier in this conversation (oldest first):\n" + "\n".join(lines)


def _symbols_in(text: str, *, skip: str = "") -> list[str]:
    """The ticker-shaped words of `text` not already in `skip`, in order."""
    from stocks.chat import market

    seen = set(market._TICKER_RE.findall(skip))
    out = [t for t in dict.fromkeys(market._TICKER_RE.findall(text))
           if len(t) > 1 and t not in market.NOT_TICKERS and t not in seen]
    return out[:MAX_SYMBOLS]


# Importing is not one of the actions below, and never will be: it needs the
# statement itself, not a sentence about it. This gate catches the ask
# ("import my trades", "importa las compras del pdf") so each surface can
# answer it deterministically — a model left to answer is free to describe an
# import that never happened, and has. The lookbehinds keep two Spanish
# homographs out of it: "(no) me importa" ("I (don't) care") and the noun
# "el importe" ("the amount"), which a book full of trades says often.
_IMPORT_VERB = re.compile(
    r"(?<!me )(?<!te )(?<!le )(?<!nos )(?<!el )(?<!los )(?<!un )(?<!del )"
    r"(?<!su )(?<!sus )(?<!estos )"
    r"\bimport(?:a|ar|arme|ame|as|amos|o|e|es|en|ed|ing|s)?\b|"
    r"\bcarga(?:r|me)?\b|\bsube\b|\bsubir\b|\bupload\b",
    re.IGNORECASE,
)
_IMPORT_OBJECT = re.compile(
    r"transacc|transaction|operaci[oó]n|operaciones|movimiento|\btrades?\b|"
    r"\bcompras?\b|\bventas?\b|extracto|statement|\bpdf\b|\bcsv\b|"
    r"\bexcel\b|\bxlsx\b|fichero|archivo|\bfile\b|cartera|portfolio",
    re.IGNORECASE,
)
# Asking how an import works, or how to take one back, is not asking for one:
# prod eval 2026-10-29, "me he equivocado de fichero al importar, ¿cómo lo
# deshago?" got "attach the statement" instead of the undo on Import.
_IMPORT_QUESTION = re.compile(
    r"\bc[oó]mo\b|\bhow\b|\bd[oó]nde\b|\bwhere\b|\bqu[eé] (?:fichero|archivo|"
    r"extracto|formato)\b|\bwhich (?:file|statement|format)\b|\bdeshac|"
    r"\bdeshag|\bundo\b|\brevert|\bequivoc|\bmistake\b|\bwrong\b|"
    # Nor is saying that one failed: the file is not what is missing.
    r"\berror\b|\bfall[aóo]|\bno (?:me |se |lo )*(?:dej|pued|le[eoy]|funcion|"
    r"import|consig|reconoc)|\bfail|\b(?:can'?t|cannot|won'?t|doesn'?t|"
    r"didn'?t|not)\b",
    re.IGNORECASE,
)


def wants_import(text: str) -> bool:
    """Whether the message is asking for a statement to be imported.

    Deliberately not a Tool: there is nothing to execute here. The surfaces
    use it to answer with the one thing that does work — attach the file —
    instead of spending a model call on a request the model cannot fulfil.
    A how-to or an undo question is left to the model, which has the app's
    own guide to answer it from.
    """
    return bool(_IMPORT_VERB.search(text) and _IMPORT_OBJECT.search(text)
                and not _IMPORT_QUESTION.search(text))


@dataclass(frozen=True)
class Action:
    """One parsed app operation: which tool, on which symbol, with what.

    Tool-specific values live in `args` rather than in a field per tool, so
    the registry can grow without the dataclass growing with it. `alerts` and
    `tags` are exposed as properties because both surfaces read them by name.
    """

    kind: str
    ticker: str
    args: dict = field(default_factory=dict)

    @property
    def tickers(self) -> list[str]:
        """Every symbol the action targets: `ticker`, then any in args["more"]
        ("añade AAOI NBIS" is one action on two)."""
        return [self.ticker, *self.args.get("more", [])]

    @property
    def alerts(self) -> list[dict]:
        return self.args.get("alerts", [])

    @property
    def tags(self) -> list[str]:
        return self.args.get("tags", [])


# ------------------------------------------------------------------ parsers
# Each takes the classifier's decoded JSON object and returns this tool's
# validated args — or None to reject the whole action, which sends the message
# down the normal answer path.


def _no_args(data: dict) -> dict:
    return {}


def _clean_tags(raw) -> list[str]:
    out: list[str] = []
    for t in raw or []:
        t = str(t).strip()
        if t and t.lower() not in {x.lower() for x in out}:
            out.append(t)
    return out


def _parse_alerts(data: dict) -> dict | None:
    alerts: list[dict] = []
    for a in data.get("alerts") or []:
        if not isinstance(a, dict) or a.get("type") not in ("above", "below"):
            continue
        try:
            price = float(a.get("price"))
        except (TypeError, ValueError):
            continue
        rule = {"type": a["type"], "price": price}
        if price > 0 and rule not in alerts:
            alerts.append(rule)
    return {"alerts": alerts} if alerts else None


def _parse_tags(data: dict) -> dict | None:
    tags = _clean_tags(data.get("tags"))
    return {"tags": tags} if tags else None


def _parse_name(data: dict) -> dict:
    """add_ticker's optional company name — absent is fine, blank is nothing."""
    name = str(data.get("name") or "").strip()[:60]
    return {"name": name} if name else {}


def _parse_position(data: dict) -> dict | None:
    """shares / cost, either or both. Rejects when neither is a usable number
    — "record my position" with no numbers is a question, not an action."""
    out: dict = {}
    for key in ("shares", "cost"):
        if data.get(key) is None:
            continue
        try:
            value = float(data[key])
        except (TypeError, ValueError):
            continue
        if value >= 0:
            out[key] = value
    return out or None


def _parse_criteria(data: dict) -> dict | None:
    """Exit rules or buy zones: each a known measure with a level (journal.clean_rules),
    and the optional thesis behind them. Rejects when no rule survives — a
    thesis with nothing to check is a note, not a rule."""
    from stocks.chat import journal

    rules = journal.clean_rules(data.get("criteria") or [])
    if not rules:
        return None
    thesis = " ".join(str(data.get("thesis") or "").split())[:journal.MAX_THESIS]
    return {"criteria": rules, **({"thesis": thesis} if thesis else {})}


# ------------------------------------------------------------------ runners
# Applied to the account's own watchlist. Alerts and tags are additive: the
# entry's existing values are read back and merged, because the watchlist's
# set_* replace. Every edit mirrors through `userstore.persist`: a bucket outage
# is a logged warning, not an exception out of a write that already landed.


def _holding(ticker: str, path: Path):
    from stocks.config import load_watchlist

    return next(
        (h for h in load_watchlist(path) if h.ticker.upper() == ticker), None
    )


def _watchlist():
    from stocks import watchlist  # deferred: parsing never needs it

    return watchlist


def _run_favorite(act: Action, path: Path) -> None:
    _watchlist().set_favorite(path, act.ticker, True, persist=userstore.persist)


def _run_unfavorite(act: Action, path: Path) -> None:
    _watchlist().set_favorite(path, act.ticker, False, persist=userstore.persist)


def _run_set_alerts(act: Action, path: Path) -> None:
    from dataclasses import asdict

    from stocks import watchlist as wl

    holding = _holding(act.ticker, path)
    existing = [
        {k: v for k, v in asdict(a).items() if v is not None}
        for a in (holding.alerts if holding else [])
    ]
    wl.set_alerts(
        path, act.ticker, wl.add_alerts(existing, act.alerts), persist=userstore.persist
    )


def _run_tag(act: Action, path: Path) -> None:
    holding = _holding(act.ticker, path)
    _watchlist().set_tags(
        path, act.ticker, (holding.tags if holding else []) + act.tags,
        persist=userstore.persist,
    )


def _run_untag(act: Action, path: Path) -> None:
    holding = _holding(act.ticker, path)
    drop = {t.lower() for t in act.tags}
    kept = [t for t in (holding.tags if holding else []) if t.lower() not in drop]
    _watchlist().set_tags(path, act.ticker, kept, persist=userstore.persist)


def _run_add_ticker(act: Action, path: Path) -> None:
    # One company name cannot belong to several symbols.
    name = act.args.get("name", "") if len(act.tickers) == 1 else ""
    _watchlist().add_entry(path, act.ticker, name, persist=userstore.persist)


def _run_remove_ticker(act: Action, path: Path) -> None:
    _watchlist().remove_entry(path, act.ticker, persist=userstore.persist)


def _run_set_position(act: Action, path: Path) -> None:
    _watchlist().set_position(
        path, act.ticker, act.args.get("shares"), act.args.get("cost"),
        persist=userstore.persist,
    )


def _run_set_criteria(act: Action, path: Path) -> None:
    """Write the rules into the account's decision journal (`path` is the
    journal: the tool's `target`)."""
    from datetime import date

    from stocks.chat import journal

    journal.add_criteria(path, act.ticker, act.args.get("criteria") or [],
                         date.today(), act.args.get("thesis") or "")


def _buys(action: Action) -> bool:
    """Whether a set_criteria action writes a buy zone."""
    from stocks.chat import journal

    return any(journal.rule_side(c.get("rule", "")) == "buy"
               for c in action.args.get("criteria") or [])


# ----------------------------------------------------------------- registry


@dataclass(frozen=True)
class Tool:
    name: str
    summary: str  # the catalog line the router reads, fields included
    parse: Callable[[dict], dict | None]
    run: Callable[[Action, Path], None]
    reply_key: str  # locale key of the confirmation bubble
    # Takes several symbols at once ("añade AAOI NBIS"). Its confirmation then
    # reads `<reply_key>_many`. Alerts and positions carry figures that belong
    # to one symbol, so they stay one.
    many: bool = False
    # The file `run` is handed: the account's watchlist, or its decision
    # journal (the exit rules live there, beside what the app proposed).
    target: str = "watchlist"


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        Tool(
            "favorite",
            "add the ticker to favorites (pins it to the top of the dashboard).",
            _no_args, _run_favorite, "chat.action_favorited", many=True,
        ),
        Tool(
            "unfavorite",
            "remove the ticker from favorites.",
            _no_args, _run_unfavorite, "chat.action_unfavorited", many=True,
        ),
        Tool(
            "set_alerts",
            'price thresholds. Fill "alerts": [{"type": "above"|"below", '
            '"price": <number>}]. Direction from wording (below/under/drops/'
            "falls/baja/cae/baixa/cau -> below; above/over/rises/hits/sube/"
            "llega/puja -> above). Two bare prices -> the lower one below, the "
            "higher one above. One bare price -> above. A move in percent "
            '("cae un 5 %") -> "price" is that percent itself (5); the app '
            "turns it into a level from the current price.",
            _parse_alerts, _run_set_alerts, "chat.action_alerts_set",
        ),
        Tool(
            "tag",
            'add the ticker to one or more groups. Fill "tags": ["<group>"]. '
            "Reuse the exact spelling of an existing group from the context "
            "when the user means it.",
            _parse_tags, _run_tag, "chat.action_tagged", many=True,
        ),
        Tool(
            "untag",
            'remove the ticker from groups it is in. Fill "tags": ["<group>"].',
            _parse_tags, _run_untag, "chat.action_untagged", many=True,
        ),
        Tool(
            "add_ticker",
            'put a symbol on the watchlist so the app tracks it. Optionally '
            'fill "name" with the company name.',
            _parse_name, _run_add_ticker, "chat.action_added", many=True,
        ),
        Tool(
            "remove_ticker",
            "stop tracking a symbol — drops it from the watchlist entirely. "
            "Never for a holding the user wants gone from the portfolio: "
            "that is a recorded-trade action.",
            _no_args, _run_remove_ticker, "chat.action_removed", many=True,
        ),
        Tool(
            "set_position",
            'record how much of the ticker the user holds. Fill "shares" '
            'and/or "cost" (average buy price per share) with numbers; omit '
            "the one the user didn't state, and use 0 to clear it.",
            _parse_position, _run_set_position, "chat.action_position_set",
        ),
        Tool(
            "set_criteria",
            "exit rules (kill criteria) for one ticker: the conditions under "
            'which the user would sell or rethink it. Fill "criteria": '
            '[{"rule": <rule>, "level": <number>}] — below: a closing price; '
            "drawdown_cost: a % loss from their own cost; drawdown_high: a % "
            "fall from the 52-week high; weight_above: a % of the portfolio; "
            "revenue_growth_below, gross_margin_below, operating_margin_below: "
            'a % the quarter\'s figure falls under, with "quarters" 1-4 when '
            "they say for how many quarters running; ceo_change, guidance_cut, "
            "dividend_cut: an event, no level. "
            "Buy rules (a buy zone, held or not) the same way: buy_below: a "
            "closing price (one rule per tranche to stage an entry); "
            "buy_drawdown_high: a % fall from the high; "
            "buy_revenue_growth_above, buy_gross_margin_above, "
            "buy_operating_margin_above: a % the figure reaches; "
            "buy_pe_fwd_below: a forward P/E. "
            'Optionally "thesis": why they hold it, in their words. "stop", '
            '"vendo si", "salgo si", "kill criteria", "regla de salida", '
            '"compro si", "zona de compra", "regla de compra" -> this.',
            _parse_criteria, _run_set_criteria, "chat.action_criteria_set",
            target="journal",
        ),
    )
}

# ------------------------------------------------------------------ the book
# Edits to the ledger itself. Unlike the tools above these never run from the
# classifier's answer: the model only names what the reader means — which
# rows, in words (ticker, broker, dates) — and `chat/book.py` finds the rows,
# builds the edit (`stocks.portfolio.edits`), plans it and puts its impact in
# front of the reader. Every one is a proposal, on every surface, whatever
# the account's confirm setting: a misread watchlist tag costs a click, a
# misread delete costs a tax year.

_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_TRADES = frozenset({"buy", "sell", "dividend", "fee", "split", "capital",
                     "transfer_in", "transfer_out"})
# The side a trade the reader reports was on, in their own words: "he
# vendido", "venta", "I sold" / "compré", "bought". Read from the message when
# the classifier left "trade" out, so a sale is never asked "buy or sell?".
_SAID_SELL = re.compile(r"\b(?:vend\w*|venta|sold|sell\w*)\b", re.IGNORECASE)
_SAID_BUY = re.compile(r"\b(?:compr\w*|bought|buy\w*)\b", re.IGNORECASE)


def trade_said(message: str) -> str | None:
    """"sell" or "buy" when the message names exactly one side, else None."""
    sell = bool(_SAID_SELL.search(message))
    buy = bool(_SAID_BUY.search(message))
    if sell == buy:
        return None
    return "sell" if sell else "buy"


# "Tengo 10 NVDA a 120": a holding told, not a trade. It is booked as the buy
# behind it unless the book already holds the name (`book._add`).
_SAID_HOLDS = re.compile(
    r"\b(?:tengo|tenemos|poseo|(?:I|we) (?:hold|own|have)|I've got|possiedo|"
    r"ho \d)", re.IGNORECASE)

# A sum of money put into a name: "200 euros de Sterling", "$500 of NVDA".
# Never what follows "a"/"at"/"por" (a price each) nor what is "de media", a
# cost or a fee: those are other figures of the same trade.
_CASH = {"€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
         "$": "USD", "usd": "USD", "dollar": "USD", "dollars": "USD",
         "dólar": "USD", "dólares": "USD", "dolares": "USD",
         "£": "GBP", "gbp": "GBP", "pounds": "GBP", "libras": "GBP"}
_SIGN = r"€|\$|£"
_WORD = r"euros?|eur|usd|dollars?|d[oó]lar(?:es)?|gbp|pounds|libras"
_SUM_RE = re.compile(
    r"(?<![\w.,])(?<!\ba )(?<!\bat )(?<!\bpor )(?<!@ )(?<!@)"
    rf"(?:(?P<sign>{_SIGN})\s?(?P<n1>\d[\d.,]*)|"
    rf"(?P<n2>\d[\d.,]*)\s?(?P<unit>{_SIGN}|(?:{_WORD})\b))"
    r"\s+(?:de|en|of|in|into|worth of|di)\s+"
    r"(?!(?:media|promedio|coste|costes|comisi\w*|beneficio\w*|ganancia\w*|"
    r"p[eé]rdida\w*|dividendo\w*|average|cost|costs|fees?|profit|loss|"
    r"dividends?|commissions?|total)\b)", re.IGNORECASE)


def _typed_number(text: str) -> float | None:
    """A figure as a person types it: "1.000", "1,000", "1.234,56", "267,30"."""
    raw = text.strip(".,")
    if "," in raw and "." in raw:
        decimal = max(raw.rfind(","), raw.rfind("."))
        raw = re.sub(r"[.,]", "", raw[:decimal]) + "." + raw[decimal + 1:]
    elif re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw):
        raw = re.sub(r"[.,]", "", raw)
    return _number(raw)


def sum_said(message: str) -> tuple[float, str] | None:
    """The money the message says went into the name, with its currency."""
    found = _SUM_RE.search(message)
    if found is None:
        return None
    value = _typed_number(found["n1"] or found["n2"])
    return (value, _CASH[(found["sign"] or found["unit"]).lower()]) if value else None


def _as_said(act: Action, message: str) -> Action:
    """`act`, an add_transaction, with what the message itself settles: its
    side, whether it tells a holding, and a sum that is not a share count."""
    args = dict(act.args)
    side = trade_said(message)
    if "trade" not in args and side:
        args["trade"] = side
    if side is None and args.get("trade", "buy") == "buy" and _SAID_HOLDS.search(message):
        args.update(trade="buy", holding=True)
    said = sum_said(message)
    if said is None or args.get("trade") not in ("buy", "sell"):
        return Action(act.kind, act.ticker, args)
    total, currency = said
    units, price = args.get("quantity"), args.get("price")
    if price == total and units is None:
        args.pop("price")
        price = None
    if args.get("currency", currency) != currency:
        # The sum in one currency and the price in another: the units are not
        # one divided by the other, so they are asked for.
        if units == total:
            args.pop("quantity")
        return Action(act.kind, act.ticker, args)
    # A share count beside the sum ("10 NVDA, 1200 euros en total") stands;
    # the sum itself, or the model's rounding of the division, does not.
    if units in (None, total) or (price and abs(units * price / total - 1) < 0.02):
        args.pop("quantity", None)
        args["currency"] = currency
        if price:
            args["quantity"] = round(total / price, 6)
        else:
            args["amount"] = total
    return Action(act.kind, act.ticker, args)


# A move in percent, as typed: "cae un 5%", "baixa un 5 %", "drops 5 percent".
_PERCENT_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:%|por ?ciento|per ?cent|percent)", re.IGNORECASE)


def percent_alerts(act: Action | None, message: str,
                    price: Callable[[str], float | None]) -> Action | None:
    """`act` with each alert the reader gave in percent made a price level.

    The router copies the number it reads: "avísame si NVDA cae un 5%" came
    back as below $5. A level equal to a percent the message names is that
    move from the current price instead. None when the price is not to be
    had — the plain answer then says so, never an alert at the wrong level."""
    if act is None or act.kind != "set_alerts":
        return act
    moves = {float(m.replace(",", ".")) for m in _PERCENT_RE.findall(message)}
    if not moves or not any(a["price"] in moves for a in act.alerts):
        return act
    now = price(act.ticker)
    if not now:
        return None
    alerts = [
        {**a, "price": round(now * (1 + (a["price"] if a["type"] == "above"
                                         else -a["price"]) / 100), 2)}
        if a["price"] in moves else a
        for a in act.alerts
    ]
    return Action(act.kind, act.ticker, {**act.args, "alerts": alerts})


def price_now(ticker: str) -> float | None:
    from stocks.chat import market

    got = market.quotes([ticker], limit=1)
    return got[0].price if got else None


def _number(raw) -> float | None:
    try:
        value = float(str(raw).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _book_args(data: dict) -> dict:
    """Every ledger field the reply carried that reads as what it claims to be.

    Shared by all the ledger tools — which fields each one needs is
    `chat/book.py`'s call, made with the book in hand. A value that does not
    read (a date like "ayer", a currency like "euros") is dropped rather than
    guessed: the reader sees the rows it selects before anything happens.
    """
    out: dict = {}
    for key in ("broker", "to_broker"):
        text = str(data.get(key) or "").strip().lower()
        if text and re.fullmatch(r"[\w.\-]{1,30}", text):
            out[key] = text
    for key in ("date", "since", "until", "new_date"):
        text = str(data.get(key) or "").strip()
        if _ISO_DAY.match(text):
            out[key] = text
    trade = str(data.get("trade") or "").strip().lower()
    if trade in _TRADES:
        out["trade"] = trade
    for key in ("quantity", "price", "fee", "new_quantity", "new_price", "new_fee"):
        if data.get(key) is not None and (value := _number(data[key])) is not None:
            out[key] = value
    currency = str(data.get("currency") or "").strip().upper()
    if _CURRENCY_RE.match(currency):
        out["currency"] = currency
    to = str(data.get("to") or "").strip().upper()
    if _TICKER_RE.match(to):
        out["to"] = to
    # The company in the reader's words, to check the symbol against
    # (`book._company`): the model has guessed STI for Sterling Infrastructure.
    if name := _parse_name(data).get("name"):
        out["name"] = name
    ids = []
    for raw in data.get("ids") or []:
        try:
            ids.append(int(str(raw).lstrip("#")))
        except (TypeError, ValueError):
            continue
    if ids:
        out["ids"] = sorted(set(ids))[:50]
    return out


@dataclass(frozen=True)
class BookTool:
    name: str
    summary: str  # the catalog line the router reads
    needs_ticker: bool = False


BOOK: dict[str, BookTool] = {
    t.name: t
    for t in (
        BookTool(
            "show_transactions",
            "list the recorded trades the user asks about. Narrow with "
            '"ticker", "broker", "trade", "since"/"until".',
        ),
        BookTool(
            "edit_transaction",
            "change a recorded trade. Say which with \"ticker\" plus any of "
            '"broker", "date", "trade", "ids"; put the corrected values in '
            '"new_date", "new_quantity", "new_price", "new_fee".',
        ),
        BookTool(
            "delete_transactions",
            "remove recorded trades. Say which with \"ticker\", \"broker\", "
            '"date" or "since"/"until", "trade", "quantity", "ids".',
        ),
        BookTool(
            "add_transaction",
            'record a trade the book is missing: "ticker", "trade" (buy, '
            'sell, dividend…), "quantity", "price", optional "date", '
            '"currency", "fee", "broker". A holding the user states ("tengo '
            '10 NVDA a 120, compradas el…", "I hold 112 X at 18") is this too, '
            'with "trade" buy. Always fill "name" with the company as the '
            "user wrote it.",
            needs_ticker=True,
        ),
        BookTool(
            "rename_security",
            'book a company\'s rows under another symbol: "ticker" is the label '
            'now, "to" the one to use; "broker" to rename only that broker\'s.',
            needs_ticker=True,
        ),
        BookTool(
            "mark_transfer",
            "the user moved shares between brokers and the book shows a sale "
            'and a purchase instead: "ticker", optional "broker" (where they '
            'left) and "to_broker".',
            needs_ticker=True,
        ),
        BookTool(
            "mark_fund_switch",
            "the user moved money from one investment fund to another "
            "(a traspaso, tax-free in Spain) and the book shows a sale and a "
            'purchase: "ticker" the fund sold, "to" the fund bought, optional '
            '"date" of the sale or "ids" of the two rows.',
            needs_ticker=True,
        ),
        BookTool(
            "move_position",
            "the user moved a holding to another broker and nothing was "
            'recorded: "ticker", "broker" (from), "to_broker", optional '
            '"date" and "quantity".',
            needs_ticker=True,
        ),
        BookTool(
            "close_position",
            "the user sold everything but the portfolio still shows some of "
            'it (a leftover that is not real): "ticker", optional "date" and '
            '"price" of the sale that emptied it.',
            needs_ticker=True,
        ),
        BookTool(
            "check_book",
            "look for mistakes in the recorded trades (duplicates, transfers "
            "read as sales, one company under two symbols, a sale missing "
            'after a split). Optional "ticker".',
        ),
        BookTool(
            "undo_change",
            "undo the last change made to the recorded trades.",
        ),
    )
}

KINDS = (*TOOLS, *BOOK)


def is_book(kind: str) -> bool:
    """Whether `kind` edits the ledger rather than the watchlist."""
    return kind in BOOK


# Not offered to the router. A position written on the watchlist reaches no
# screen but the watchlist: readers typed theirs, approved "position saved" and
# found an empty portfolio (prod 2026-12-22). A stated holding is a buy in the
# book (`add_transaction`); the tool stays for cards already in a thread.
_UNROUTED = frozenset({"set_position"})


def _catalog() -> str:
    lines = [f'- "{t.name}": {t.summary}' for t in TOOLS.values()
             if t.name not in _UNROUTED]
    lines += [f'- "{t.name}": {t.summary}' for t in BOOK.values()]
    return "\n".join(lines)


_MANY = ", ".join(f'"{t.name}"' for t in TOOLS.values() if t.many)

# The reply's shape is BAML's (DetectAction in baml_src/chat.baml), appended
# after this by structured.render.
_SYSTEM = f"""You turn requests from a stock-tracker chat into ONE app action.

Actions:
{_catalog()}

Rules:
- "action" is null when the message is a question, opinion or analysis
  request rather than a request to change the app. When in doubt, null.
- "ticker": the symbol the action targets, never a company name.
  Resolve "this"/"it" ("esto") from the context's ticker in focus; resolve
  company names against the watchlist listing and reuse the symbol exactly as
  listed there.
- Several symbols for one action ("añade AAOI NBIS", "add them" / "añádelas"
  after a list of companies): the first in "ticker", every one in "tickers".
  "Them" means the symbols the earlier turn named, all of them. Only
  {_MANY} take several.
- Fill only the fields the chosen action names; leave the rest null.
- The recorded-trade actions ("show_transactions" … "undo_change") are for
  the user's trades as the app has them. Dates are YYYY-MM-DD; resolve
  "yesterday"/"in August" against the context's date. "broker" is a single
  lowercase word (degiro, ibkr, revolut). A row number the user quotes
  ("#123") goes in "ids".
- The portfolio ("cartera", "portfolio", "posición", "lo que tengo") is the
  recorded trades; the watchlist ("lista de seguimiento", "seguimiento",
  "favoritos") is only what the user follows. Removing something from the
  portfolio is a recorded-trade action — "close_position" when the user says
  they no longer hold it — never "remove_ticker".
- A trade the user says they made ("vendí X", "compré X", "I sold X") is
  "add_transaction" with its "trade" — or "close_position" when they say it
  was all of it — never a watchlist action.
- The context may list earlier turns of the conversation. They only fill in
  what the latest message leaves out: a reply such as "sí", "venta de 100 a
  26,17" or "the one from yesterday" continues the request made just above
  it, so take the action, ticker and fields from there. A latest message
  that neither asks for a change nor answers the app's question about one
  is null, whatever the earlier turns asked.
"""


class ActionCall(structured.Contract):
    """The router's contract: which tool, on which symbol.

    ``extra="allow"`` because the tool-specific fields ("alerts", "tags",
    "shares"…) are the registry's business, not this model's — exactly like
    Action.args. The model only sees the ones DetectAction's reply class in
    baml_src/chat.baml declares, so a tool with a new field adds it there.
    Both keys are optional at this level so a shapeless answer still decodes
    and gets rejected by _action_from with a reason, instead of burning a
    repair call on a model that correctly answered "no action"
    ({"action": null}).
    """

    model_config = ConfigDict(extra="allow")

    action: str | None = None
    ticker: str | None = None


def _action_from(data: dict) -> Action | None:
    """An Action out of the router's decoded object, or None to reject it.

    None covers the whole "not an app operation" family — action null, an
    unknown tool, an unusable ticker, missing required fields — and sends the
    message down the normal answer path."""
    symbols = _symbols(data)
    ticker = symbols[0] if symbols else ""
    book = BOOK.get(data.get("action"))
    if book is not None:
        args = _book_args(data)
        if book.name == "add_transaction" and not _TICKER_RE.match(ticker):
            # A company the model named and could not give a symbol for
            # ("STERLING INFRASTRUCTURE"): the book looks it up or asks.
            name = args.get("name") or ticker[:60]
            return Action(book.name, "", {**args, "name": name}) if name else None
        if ticker and not _TICKER_RE.match(ticker):
            return None
        if book.needs_ticker and not ticker:
            return None
        return Action(book.name, ticker, args)

    tool = TOOLS.get(data.get("action"))
    if tool is None:
        return None

    if not _TICKER_RE.match(ticker):
        return None

    args = tool.parse(data)
    if args is None:
        return None
    more = [t for t in symbols[1:] if _TICKER_RE.match(t)][:MAX_SYMBOLS - 1]
    if tool.many and more:
        args = {**args, "more": more}
    return Action(tool.name, ticker, args)


# What the research step may put to the reader on its own initiative
# (toolbox `propose_action`): things that add to what the app watches. A
# removal, a figure on a position or a ledger edit is the reader's to ask for,
# never a suggestion that arrives under an answer.
PROPOSABLE = ("add_ticker", "favorite", "set_alerts", "tag", "set_criteria")


def proposed(data: dict) -> Action | None:
    """The Action a `propose_action` call drafts, or None when it is not one
    of PROPOSABLE or does not parse — read by the same rules as the
    classifier's reply, so a proposal and a request can never disagree."""
    if data.get("action") not in PROPOSABLE:
        return None
    return _action_from(data)


def _symbols(data: dict) -> list[str]:
    """Every symbol the reply names, "ticker" first, upper-cased and deduped.

    "ticker" may itself hold several ("NVDA, AMD") — that is how a card's
    edited symbol field comes back (`form_of`)."""
    # Split on commas only: "not a ticker!" is one bad symbol, not three.
    raw = str(data.get("ticker") or "").split(",")
    extra = data.get("tickers")
    if isinstance(extra, list):
        raw += [str(t) for t in extra]
    out = [t.strip().upper() for t in raw if t and t.strip()]
    return list(dict.fromkeys(out))


def parse_action(raw: str) -> Action | None:
    """An Action out of a classifier reply, defensively.

    The tolerant reading, for callers holding a reply and no provider:
    anything missing, unknown or malformed yields None."""
    try:
        call = structured.decode(raw, "DetectAction", ActionCall)
    except structured.OffContract:
        return None
    return _action_from(call.model_dump())


def detect(
    provider: Provider, api_key: str, message: str, context: str = "",
    *, fallbacks: Sequence[tuple[Provider, str]] = (),
    price: Callable[[str], float | None] = price_now,
) -> Action | None:
    """Parse a message into an Action via the provider's cheapest model.

    None on any failure — network, bad JSON, no action — and the caller
    proceeds with the normal answer. Same BYOK key as the conversation.

    A provider that does not answer at all hands the message to the next of
    `fallbacks` — the same chain the answer itself falls down. Left at the
    head, a dead BYOK key turned every "borra esta operación" into a plain
    answer from the free model, which then said the book could not be edited.
    A provider that answered off contract is not retried elsewhere: the
    message was read, and reading it twice more is a bill for a guess.

    A reply that is not the requested object at all gets one repair turn
    (llm/structured.py); a reply that *is* the object and says "no action"
    does not, so the common case (a question, not a command) stays one call."""
    user = (context + "\n\n" if context else "") + f"User message: {message}"
    for prov, key in ((provider, api_key), *fallbacks):
        try:
            call = structured.ask(prov, key, "DetectAction", _SYSTEM, user,
                                  ActionCall)
        except structured.OffContract:
            return None
        except Exception as exc:
            obs.warn("chat.tools.detect_failed", provider=getattr(prov, "id", ""),
                     error_type=type(exc).__name__, error=str(exc)[:300])
            continue
        act = _action_from(call.model_dump())
        if act is not None and act.kind == "add_transaction":
            act = _as_said(act, message)
        return percent_alerts(act, message, price)
    return None


def execute(action: Action, path: Path, *, journal_path: Path | None = None) -> None:
    """Apply an Action to the account's watchlist (`path`), once per symbol
    it names — or to its decision journal, for a tool that writes there.
    The journal's path is not derivable from the watchlist's (the owner's
    list sits at the repo root, their chat under data/), so it is passed."""
    tool = TOOLS[action.kind]
    target = path
    if tool.target == "journal":
        if journal_path is None:
            raise ValueError(f"{action.kind} needs the account's journal")
        target = journal_path
    for ticker in action.tickers:
        tool.run(Action(action.kind, ticker, action.args), target)
        # A buy zone is met on the name's closes, and the nightly fetch only
        # reads the watchlist's and the book's: one on a name not followed
        # would never fire.
        if action.kind == "set_criteria" and _buys(action):
            _watchlist().add_entry(path, ticker, persist=userstore.persist)


def _slots(action: Action, translate: Callable[..., str]) -> dict[str, str]:
    """The placeholders a tool's confirmation and proposal lines both fill."""
    if action.kind == "set_alerts":
        rules = ", ".join(
            translate(f"chat.action_alert_{a['type']}", price=f"{a['price']:g}")
            for a in action.alerts
        )
        return {"ticker": action.ticker, "rules": rules}
    if action.kind == "set_criteria":
        return {"ticker": action.ticker, "rules": ", ".join(
            _rule_words(c, translate) for c in action.args.get("criteria") or [])}
    if action.kind in ("tag", "untag"):
        return {"ticker": ", ".join(action.tickers),
                "groups": ", ".join(action.tags)}
    if action.kind == "set_position":
        parts = [
            translate(f"chat.action_position_{f}", value=f"{action.args[f]:g}")
            for f in ("shares", "cost")
            if f in action.args
        ]
        return {"ticker": action.ticker, "details": " · ".join(parts)}
    return {"ticker": ", ".join(action.tickers)}


def _rule_words(rule: dict, translate: Callable[..., str]) -> str:
    """One exit rule as the confirmation line says it."""
    level = rule.get("level")
    text = translate(f"chat.action_crit_{rule['rule']}",
                     level=f"{level:g}" if isinstance(level, int | float) else "",
                     pillars=" · ".join(rule.get("pillars") or []))
    if int(rule.get("quarters") or 1) > 1:
        text = translate("chat.action_crit_run", rule=text, n=int(rule["quarters"]))
    return text


def _reply_key(action: Action) -> str:
    key = TOOLS[action.kind].reply_key
    if action.kind == "set_criteria" and _buys(action):
        # Buy zones alone, or both sides in one card.
        exits = any(not c.get("rule", "").startswith("buy_")
                    for c in action.args.get("criteria") or [])
        return "chat.action_rules_set" if exits else "chat.action_entry_set"
    return f"{key}_many" if len(action.tickers) > 1 else key


def reply(action: Action, translate: Callable[..., str]) -> str:
    """The confirmation bubble for an executed action.

    `translate(key, **kwargs) -> str` is the caller's own translator — the web
    panel passes its session-language `tr`, a headless caller one bound to the
    recipient's language — so this stays the single place that knows which
    locale key and which slots each tool's confirmation needs.
    """
    return translate(_reply_key(action), **_slots(action, translate))


def proposal(action: Action, translate: Callable[..., str]) -> str:
    """The question put to the reader before an action runs.

    The confirmation line asked in the future tense — "Add AAPL to
    favorites?" — under the same slots, so what is proposed and what is
    confirmed afterwards can never describe two different changes. Its key is
    the reply key with `action_` turned into `propose_`.
    """
    key = _reply_key(action).replace("chat.action_", "chat.propose_", 1)
    return translate(key, **_slots(action, translate))


def revise(action: Action, ticker: str | None, args: dict | None) -> Action | None:
    """The action as the reader edited it before approving, or None if unusable.

    Only the symbol and the tool's own fields can change, never the tool: an
    edit that turned "favorite" into "remove_ticker" would be a second action
    nobody was asked about. The edit goes back through the same parser the
    classifier's answer did, so a price of -5 or a symbol with a space in it is
    refused here exactly as it would have been refused there.
    """
    # The symbols come from `ticker` alone — the card's field holds them all
    # (`form_of`) — so one the reader deleted there stays deleted.
    kept = {k: v for k, v in action.args.items() if k != "more"}
    data = {**kept, **(args or {}), "action": action.kind,
            "ticker": ticker if ticker is not None else ", ".join(action.tickers)}
    return _action_from(data)


# ------------------------------------------------------------------- forms
# What a proposal card lets the reader change before approving, per tool:
# the symbol always, and these. Strings in the form (it is what an input
# holds), turned back into the tool's arguments by `args_from_form` and then
# parsed like any detection. `chat/a2ui.py` lays the fields out.

FORMS: dict[str, tuple[str, ...]] = {
    "set_position": ("shares", "cost"),
    "set_alerts": ("above", "below"),
    "tag": ("tags",),
    "untag": ("tags",),
    "add_ticker": ("name",),
    "set_criteria": ("crit_below", "crit_drawdown_cost", "crit_drawdown_high",
                     "crit_weight_above", "crit_revenue_growth_below",
                     "crit_gross_margin_below", "crit_operating_margin_below",
                     "crit_buy_below", "crit_buy_drawdown_high",
                     "crit_buy_revenue_growth_above", "crit_buy_gross_margin_above",
                     "crit_buy_operating_margin_above", "crit_buy_pe_fwd_below",
                     "crit_quarters", "crit_ceo_change", "crit_guidance_cut",
                     "crit_dividend_cut", "crit_thesis", "thesis"),
}
_CRIT = "crit_"
# The exit-rule fields a set_criteria card shows only when its proposal
# carries one of them: the price rules are the common case, and eleven
# boxes under one card are a form nobody reads.
_CRIT_FUNDAMENTAL = ("crit_revenue_growth_below", "crit_gross_margin_below",
                     "crit_operating_margin_below", "crit_buy_revenue_growth_above",
                     "crit_buy_gross_margin_above", "crit_buy_operating_margin_above")
# The exit price rules every exit card offers, and the buy zones a card shows
# only when its proposal carries one; a card of buy zones alone leaves the
# exit boxes out.
_CRIT_EXIT_PRICE = ("crit_below", "crit_drawdown_cost", "crit_drawdown_high",
                    "crit_weight_above")
_CRIT_BUY = ("crit_buy_below", "crit_buy_drawdown_high", "crit_buy_pe_fwd_below")
CHECK_FIELDS = frozenset({"crit_ceo_change", "crit_guidance_cut",
                          "crit_dividend_cut"})
# A thesis rule's pillars, in one box: " · " between them, as the journal
# prints them. Shown only when the proposal drafts one.
PILLARS_FIELD = "crit_thesis"
_PILLAR_SPLIT = re.compile(r"\s*(?:·|;|\n)\s*")
NUMERIC_FIELDS = frozenset({"shares", "cost", "above", "below",
                            *_CRIT_EXIT_PRICE, *_CRIT_BUY, *_CRIT_FUNDAMENTAL,
                            "crit_quarters"})


def form_names(action: Action) -> tuple[str, ...]:
    """The fields `action`'s card shows: its tool's, less a set_criteria
    card's fundamental, buy and event fields its proposal does not use."""
    names = FORMS.get(action.kind, ())
    if action.kind != "set_criteria":
        return names
    used = {f"{_CRIT}{c['rule']}" for c in action.args.get("criteria") or []}
    fundamental = bool(used & set(_CRIT_FUNDAMENTAL))
    buy_only = bool(used) and all(n.startswith("crit_buy_") for n in used)
    return tuple(
        n for n in names
        if not (n in _CRIT_FUNDAMENTAL or n in _CRIT_BUY or n in CHECK_FIELDS
                or n == PILLARS_FIELD)
        or n in used
        if n != "crit_quarters" or fundamental
        if not (buy_only and n in _CRIT_EXIT_PRICE))


def _figure(value) -> str:
    return format(value, ".12g") if isinstance(value, (int, float)) else ""


def form_of(action: Action) -> dict[str, str | bool]:
    """The proposal as its card's fields hold it."""
    form = {"ticker": ", ".join(action.tickers)}
    criteria = action.args.get("criteria") or []
    for name in form_names(action):
        if name == "crit_quarters":
            form[name] = _figure(max((int(c.get("quarters") or 1)
                                      for c in criteria if "quarters" in c),
                                     default=1))
        elif name in CHECK_FIELDS:
            form[name] = any(c["rule"] == name[len(_CRIT):] for c in criteria)
        elif name == PILLARS_FIELD:
            form[name] = " · ".join(next((c.get("pillars") or [] for c in criteria
                                         if c["rule"] == "thesis"), []))
        elif name.startswith(_CRIT):
            rule = next((c for c in criteria if c["rule"] == name[len(_CRIT):]), None)
            form[name] = _figure(rule.get("level")) if rule else ""
        elif name in ("above", "below"):
            rule = next((a for a in action.alerts if a["type"] == name), None)
            form[name] = _figure(rule["price"]) if rule else ""
        elif name == "tags":
            form[name] = ", ".join(action.tags)
        elif name in NUMERIC_FIELDS:
            form[name] = _figure(action.args.get(name))
        else:
            form[name] = str(action.args.get(name) or "")
    return form


def args_from_form(kind: str, form: dict) -> dict:
    """The card's fields as the tool's arguments, for `revise` to parse.

    A blank number is left out rather than read as zero: "0 shares" clears a
    position, and an emptied box is not the reader asking for that.
    """
    def text(name: str) -> str:
        return str(form.get(name) or "").strip()

    def figure(name: str):
        raw = text(name).replace(",", ".")
        return raw if raw else None

    if kind == "set_position":
        return {k: v for k in ("shares", "cost") if (v := figure(k)) is not None}
    if kind == "set_alerts":
        return {"alerts": [{"type": k, "price": v} for k in ("above", "below")
                           if (v := figure(k)) is not None]}
    if kind in ("tag", "untag"):
        return {"tags": [t.strip() for t in text("tags").split(",") if t.strip()]}
    if kind == "add_ticker":
        return {"name": text("name")}
    if kind == "set_criteria":
        quarters = figure("crit_quarters")
        rules: list[dict] = []
        for name in FORMS[kind]:
            if not name.startswith(_CRIT) or name == "crit_quarters":
                continue
            rule = name[len(_CRIT):]
            if name in CHECK_FIELDS:
                if form.get(name) in (True, "true", "1", "on"):
                    rules.append({"rule": rule})
            elif name == PILLARS_FIELD:
                pillars = [p for p in _PILLAR_SPLIT.split(text(name)) if p]
                if pillars:
                    rules.append({"rule": rule, "pillars": pillars})
            elif (v := figure(name)) is not None:
                rules.append({"rule": rule, "level": v,
                              **({"quarters": quarters} if name in _CRIT_FUNDAMENTAL
                                 and quarters is not None else {})})
        return {"criteria": rules, "thesis": text("thesis")}
    return {}


# The form under a trade the reader reported without every figure
# (`chat/book.py`'s `fill`): what it asks for, and its fields read back as the
# book tool's arguments by the same parser a detection goes through.
TRADE_FORM = ("trade", "quantity", "price", "date")
TRADE_SIDES = ("buy", "sell")


def trade_amount(form: dict) -> float | None:
    """The sum a trade form was filled with in place of the units ("1.000 €
    of a fund"), None when units were typed or no sum reads."""
    if _number(str(form.get("quantity") or "").strip()):
        return None
    return _number(str(form.get("amount") or "").strip()) or None


def trade_args(form: dict) -> dict | None:
    """The filled trade form as `add_transaction` arguments, None if incomplete.

    Every field must read: a side, a quantity and a price above zero, an ISO
    day. Anything else is the form sent back half done, not a trade. A fund is
    bought by the sum as often as by the units: an `amount` with no quantity
    is that many units at the price.
    """
    args = _book_args({k: str(form.get(k) or "").strip() for k in TRADE_FORM})
    amount = trade_amount(form)
    if amount and args.get("price"):
        args["quantity"] = round(amount / args["price"], 6)
    paid = _number(str(form.get("amount") or "").strip())
    if paid and args.get("quantity") and amount is None:
        # Units and the sum both typed, as a broker's statement gives them:
        # the price is theirs to divide, never a figure typed in its box (a
        # sum typed as the price booked 16 units at 5000 each).
        args["price"] = round(paid / args["quantity"], 6)
    if (args.get("trade") not in TRADE_SIDES or "date" not in args
            or not args.get("quantity") or not args.get("price")):
        return None
    return {k: args[k] for k in TRADE_FORM}


# A whole message that answers a pending proposal. Short on purpose: "sí, pero
# a 150" is a new instruction and goes to the classifier, not a yes.
_YES = frozenset({
    "si", "sí", "yes", "ok", "okay", "vale", "dale", "hazlo", "confirmo",
    "confirmar", "confirm", "adelante", "claro", "perfecto", "go", "do it",
    "go ahead", "yes please", "si por favor", "sí por favor", "sí hazlo",
    "si hazlo", "venga",
})
_NO = frozenset({
    "no", "nope", "cancel", "cancela", "cancelar", "cancelalo", "cancélalo",
    "mejor no", "dejalo", "déjalo", "olvidalo", "olvídalo", "no gracias",
    "no thanks", "never mind", "nevermind",
})


def verdict(text: str) -> bool | None:
    """True for a typed yes, False for a typed no, None for anything else."""
    said = re.sub(r"[^\w\sáéíóúüñ]", "", str(text or "").lower()).strip()
    said = re.sub(r"\s+", " ", said)
    if said in _YES:
        return True
    if said in _NO:
        return False
    return None
