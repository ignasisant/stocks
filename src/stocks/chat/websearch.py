"""Web search for the assistant panel.

Keyless like the free chain: DuckDuckGo via the ``ddgs`` package, no API key
and no per-search billing. A *planner* call through the provider's cheapest
model (the same pattern as the skill auto-router) decides per message whether
the answer needs fresh information from the web and emits at most MAX_QUERIES
search queries; the hits are appended to the outgoing copy of the user's
message — not the system prompt, so provider prompt caches stay warm — and the
system prompt (chat/engine.system_prompt) tells the model to ground on them and
cite URLs.

The top hits are then *opened*: their article text (not DDG's two-sentence
snippet) is what reaches the model, which is the difference between citing a
headline and citing what the page actually says. Boilerplate removal is
trafilatura's (optional dep, lxml fallback below) — with only _PAGE_CHARS of
each page reaching the prompt, nav and cookie walls are budget stolen from
the numbers. Links the user pastes skip
the planner entirely and are always read.

Everything degrades to "no web": a missing ddgs install, a search error or an
empty result set all yield [], and the answer proceeds on the model's own
knowledge plus the app context. A planner *failure* is the one case that does
not silently drop the web — a keyword heuristic (`heuristic_queries`) takes
over, so a dead classifier model costs relevance, not internet access.
"""

from __future__ import annotations

import contextlib
import importlib.util
import ipaddress
import re
import socket
import threading
import time
import urllib.parse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import httpx
from pydantic import field_validator

from stocks import obs
from stocks.llm import structured

if TYPE_CHECKING:
    from stocks.llm import Provider

MAX_QUERIES = 2  # searches the planner may request per message
MAX_RESULTS = 6  # hits injected into the prompt, across all queries
_PER_QUERY = 4  # hits fetched per query before the global cap
_SNIPPET_CHARS = 320  # per-hit body text kept in the prompt

# Reading the pages, not just the result list. A DDG snippet is two sentences
# of whatever the crawler indexed — enough to know a page exists, never enough
# to answer "what did they guide to?". The top hits are therefore fetched and
# stripped to text, which is the difference between citing a headline and
# citing the article.
READ_PAGES = 3  # result pages actually opened per message
_PAGE_CHARS = 1800  # article text kept per page
_MIN_ARTICLE_CHARS = 200  # shorter than this and an extraction counts as a miss
_PAGE_TIMEOUT = 6.0  # seconds per page; the batch runs concurrently
_MAX_PAGE_BYTES = 2_000_000  # stop reading a stream that big — it is not an article
_BROWSER_UA = (  # news sites 403 the toolkit's own UA
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

_URL_RE = re.compile(r"https?://[^\s<>()\[\]{}\"']+")

# Headlines of a piece that weighs the stock rather than reports its day:
# "Down 16% in 2026, Is Nvidia Stock a Buy on the Dip?" (Yahoo, 2026-12-02)
# was given as that day's cause. Not "price target" or "forecast" alone: an
# analyst's cut or a weak outlook is a day's cause.
_OUTLOOK = re.compile(
    r"^(is|are|should|could|can|would)\b.{0,80}\b(buy|sell|bargain|cheap|"
    r"undervalued|overvalued|too late|worth)\b|^prediction\b|"
    r"\b(is|are)\b.{0,60}\ba (buy|sell|bargain|steal)\b|\bbuy (on )?the dip\b|"
    r"\b(should you|time to) (buy|sell)\b|\bbuy (it )?(now|before|right now)\b|"
    r"\b(stock|price|share) (prediction|forecast)s?\b|\bwill (hit|reach|be worth)\b|"
    r"\bworth by\b|\bstocks? to (buy|watch|own)\b|"
    r"^¿?\s*(es|son|deber[ií]as?|conviene|vale la pena)\b.{0,80}\b(comprar|"
    r"vender|barat|car[ao]s?|oportunidad|una (compra|venta)|un chollo)|"
    r"\bprevisi[oó]n\b|\bpron[oó]stico\b|"
    r"\bacciones para comprar\b|\bconviene (comprare|vendere)\b|"
    r"\bprevision[ei]\b|\bazioni da comprare\b",
    re.IGNORECASE,
)
# A headline that reports a price move ("Why Nvidia Stock Is Down Today").
_MOVE_TITLE = re.compile(
    r"\b(down|up|falls?|fell|falling|drops?|dropped|dropping|slides?|slid|"
    r"slump\w*|plung\w*|sinks?|sank|tumbl\w*|tanks?|crash\w*|sell-?off|rises?|"
    r"rising|rose|jump\w*|surg\w*|soar\w*|rall(y|ies|ied)|climb\w*|gains?|"
    r"movers?|moving|baja|bajan|bajó|cae|caen|cayó|sube|suben|subió|"
    r"desploma\w*|dispara\w*|hunde\w*|rebota\w*|scende|sale|crolla|vola|balza)\b",
    re.IGNORECASE,
)


def available() -> bool:
    """True when the ddgs package is installed (search is keyless)."""
    return importlib.util.find_spec("ddgs") is not None


@dataclass(frozen=True)
class Result:
    title: str
    url: str
    snippet: str
    text: str = ""  # article body when the page was read (see `read_pages`)
    query: str = ""  # the search that found it; "" for a link the user pasted
    published: str = ""  # ISO day the page says it was published; "" unknown
    # The instant, ISO with an offset, when the page states one; "" otherwise.
    at: str = ""
    # When the move asked about began (`market.move_since`), set by
    # `for_the_day`; "" when no quote said.
    since: str = ""
    calendar: bool = False  # the app's own copy of a bank's meeting dates

    @property
    def dated(self) -> str:
        """The page's day as the prompt shows it, beside its link.

        The comparison is made here, not left to the model: told only
        "published 2026-11-17" and a rule, a small model still named an
        undated page as the cause of the day's move (repro 2026-12-03). A page
        from before the move began is labelled background outright."""
        if self.calendar:
            return "official calendar, current; never the cause of a move"
        if not self.published:
            return "no date found: background only"
        if self.before_move:
            if self.since:
                return (f"published {self.stamp}: before the {self.since[:10]} "
                        "close the move on screen runs from, background only")
            return (f"published {self.published}: older than the last session, "
                    "background only")
        if self.outlook:
            return (f"published {self.published}: opinion or outlook piece, "
                    "background only")
        if self.since:
            return (f"published {self.stamp}, after the {self.since[:10]} close "
                    "the move on screen runs from")
        return f"published {self.published}"

    @property
    def stamp(self) -> str:
        """The day, with the time in UTC when the page states one."""
        if not self.at:
            return self.published
        from datetime import UTC, datetime

        return datetime.fromisoformat(self.at).astimezone(UTC).strftime(
            "%Y-%m-%d %H:%M UTC")

    @property
    def before_move(self) -> bool:
        """Out before the move asked about began, so already in the price.

        With the quote's close (`since`): a stated time against that instant;
        a page dated the close's own day with no time counts as before it,
        since most of that day's news is the session's own. Without one, a
        page from before the last session (Madrid's calendar)."""
        if not self.published:
            return False
        if not self.since:
            return self.published < last_session_day()
        from datetime import datetime

        if self.at:
            return datetime.fromisoformat(self.at) < datetime.fromisoformat(self.since)
        return self.published <= self.since[:10]

    @property
    def outlook(self) -> bool:
        """An opinion, forecast or buy-or-sell piece, by its headline: fresh
        or not, it does not say why the price moved."""
        return bool(_OUTLOOK.search(self.title))

    @property
    def background(self) -> bool:
        """Undated, from before the move began, or an opinion piece: never
        the move's cause."""
        return (self.calendar or not self.published or self.before_move
                or self.outlook)

    @property
    def body(self) -> str:
        """What goes in the prompt: the article when we have it, else DDG's
        snippet."""
        return self.text or self.snippet


# ------------------------------------------------------------- planner

# The reply's shape is BAML's (PlanQueries in baml_src/chat.baml), appended
# after this by structured.render.
_PLANNER_SYSTEM = (
    "You write the web searches for the latest message in a stock-tracker "
    "chat. The app is called MyBrainStock (also written \"My Brain Stock\"). "
    "Searching is the default: anything about a company, ticker, fund, "
    "coin, market, the economy or an event gets searched, even when you think "
    "you know the answer — prices, news and the reasons behind a move change "
    f"daily. Give at most {MAX_QUERIES} web search queries. Return an empty "
    "list only when the message needs nothing from the outside world: "
    "greetings and thanks, questions about MyBrainStock itself "
    "(how it works, "
    "what it can do, how to get the most out of it), the user's own "
    "positions and their arithmetic, or definitions of long-settled terms. "
    "Write queries in the language most likely to find good sources (usually "
    "English), include tickers or company names, and put the current year in "
    "time-sensitive queries."
)


class QueryPlan(structured.Contract):
    """The planner's contract: at most MAX_QUERIES cleaned search queries.

    The list is cleaned rather than rejected — a stray non-string or a
    duplicate is the model being sloppy inside a shape it got right, and a
    second call would buy nothing. A null or absent "queries" is no search:
    the shape BAML shows the model reads `queries: string[] or null`, so null
    is an answer it was offered, and rejecting it spent a repair call and then
    handed the turn to the keyword heuristic. A reply in someone else's shape
    never gets here — structured.parse rejects it. Capping is the caller's, so
    a caller asking for a different limit still gets one.
    """

    queries: list[str] = []

    @field_validator("queries", mode="before")
    @classmethod
    def _clean(cls, v):
        if v is None:
            return []
        if not isinstance(v, list):
            return v  # not a list -> let the type error reject it
        out: list[str] = []
        for q in v:
            if not isinstance(q, str):
                continue
            q = " ".join(q.split())[:200]
            if q and q not in out:
                out.append(q)
        return out


def parse_queries(raw: str, limit: int = MAX_QUERIES) -> list[str]:
    """Search queries out of a planner reply, defensively.

    The tolerant reading, kept for callers that hold a reply and no provider:
    anything unparsable means no search, never an error. `plan` uses the
    contract directly so it can tell "no search needed" from "unreadable".
    """
    try:
        return structured.decode(raw, "PlanQueries", QueryPlan).queries[:limit]
    except structured.OffContract:
        return []


# Fallback when the planner cannot answer. The planner is one model call, and
# model calls fail: a spent free-tier quota, a retired backend model, a 429.
# Losing web access every time the *cheap* model is down is the worst outcome
# — the expensive one is still there and would happily ground on results. So a
# failed planner drops to keywords: no LLM, no network, just "does this look
# like it needs today's information".
_FRESH_RE = re.compile(
    r"news|noticia|headline|titular|\btoday\b|\bhoy\b|\bnow\b|\bahora\b|"
    r"latest|[uú]ltim|reciente|recent|this (week|month|year)|"
    r"est[ae] (semana|mes|a[ñn]o)|\bprice\b|precio|cotiza|quote|earnings|"
    r"resultados|guidance|analyst|analista|rating|price target|objetivo|"
    r"upgrade|downgrade|rumor|forecast|previsi|outlook|perspectiv|dividend|"
    r"split|merger|fusi[oó]n|acquisi|adquisi|\bipo\b|filing|10-[kq]|8-k|"
    r"\bsec\b|\bfed\b|tipos de inter|\brates\b|inflation|inflaci|market|"
    r"mercado|why .{0,30}(up|down|drop|fell|rose|surge)|"
    r"por qu[eé] .{0,30}(sub|baj|cay|dispar)|\b20\d\d\b|"
    r"internet|\bweb\b|\bbusca|\bsearch|\bgoogle|look (it )?up|"
    r"motivo|raz[oó]n|\breason",
    re.IGNORECASE,
)
# What a message with no fresh wording and no ticker must look like to go
# without a search: small talk, a definition, or the reader's own book —
# everything else searches, because searching is the default.
_QUIET_RE = re.compile(
    r"^(hola|hi|hello|hey|buenas|buenos d[ií]as|buenas (tardes|noches)|"
    r"gracias|muchas gracias|thanks|thank you|thx|ok|okay|vale|perfecto|genial|"
    r"de acuerdo|adi[oó]s|bye|s[ií]|no)\b[\s!.?¡¿]*$",
    re.IGNORECASE,
)
_TIMELESS_RE = re.compile(
    r"^¿?\s*(qu[eé] (es|son|significa)|what (is|are) (a|an)\b|what does .{1,30} mean|"
    r"define\b|definici[oó]n|explain (what|how)|expl[ií]ca(me)? (qu[eé]|c[oó]mo))",
    re.IGNORECASE,
)
# "mi mayor posición", "mis tres mayores posiciones": the word between is a rank.
_RANK_ES = r"(?:(?:\w+ )?(?:mayor|menor|mejor|peor|principal)(?:es)? )?"
_RANK_EN = (r"(?:(?:\w+ )?(?:largest|biggest|smallest|best|worst|main|top)"
            r"(?: \w+)? )?")
_BOOK_RE = re.compile(
    rf"\b(mi|mis) {_RANK_ES}(cartera|posici|acciones|valores|portfolio|inversi)|"
    rf"\bmy {_RANK_EN}(portfolio|positions?|holdings|book|investments)\b|"
    r"\bcu[aá]nto (tengo|he ganado|he perdido|llevo)|\bhow much (do i|have i)|"
    r"\b(app|aplicaci[oó]n|importar|import)\b",
    re.IGNORECASE,
)
# What the whole book is worth, and nothing else asked: its "ahora" is the
# snapshot's own, not a reason to read the web. The whole message or none of it,
# since "…y qué noticias la mueven" does need the outside.
_WORTH_RE = re.compile(
    r"^¿?\s*(?:cu[aá]nto valen? (?:mi|mis) (?:cartera|acciones|inversiones|posiciones)"
    r"|how much (?:is|are) my (?:portfolio|holdings|investments|positions) worth)"
    r"(?:,? (?:ahora(?: mismo)?|hoy|actualmente|en este momento|(?:right )?now|today))?"
    r"[\s?.!]*$",
    re.IGNORECASE,
)
# The app by name. Written "top stocks" it is also the market's best stocks, so
# only as the thing being used or got the most out of: "cómo sacar el máximo
# rendimiento de top stocks" searched the web for generic investing tips
# (rated 2026-11-10).
_APP_RE = re.compile(
    r"\bmy-?brain-?stock\b|\bmy brain stock\b|"
    r"\b(sac\w*|partido|exprim\w*|aprovech\w*|us(?:ar|o|e|ing)|utiliz\w*|"
    r"most out of|make the most of|more out of)\b.{0,40}\btop stocks\b",
    re.IGNORECASE,
)
_SYMBOL = r"[A-Z0-9][A-Z0-9.\-]{0,14}"
_FOCUS_RE = re.compile(rf"ticker in focus is ({_SYMBOL})", re.IGNORECASE)
# What the thread is about outranks the page behind it (engine `web_context`).
_TOPIC_RE = re.compile(rf"conversation is about ({_SYMBOL}(?:, {_SYMBOL})*)",
                       re.IGNORECASE)
_CAPS_RE = re.compile(r"\b[A-Z]{2,5}(?:[.\-][A-Z]{1,4})?\b")
_TODAY_RE = re.compile(r"Today is (\d{4})-\d{2}-\d{2}")


def heuristic_queries(question: str, context: str = "") -> list[str]:
    """One search query built without a model, or [].

    Searching is the default. Time-sensitive wording or a ticker always
    searches; otherwise only small talk, a definition ("what is a P/E") or a
    question about the reader's own book goes without, since none of those
    needs the outside world."""
    try:  # the same "that caps word is not a ticker" screen the quotes use
        from stocks.chat.market import NOT_TICKERS
    except Exception:  # pragma: no cover - defensive
        NOT_TICKERS = set()
    q = " ".join(question.split())
    names_ticker = any(t not in NOT_TICKERS for t in _CAPS_RE.findall(q))
    if not q.strip("¿?¡!. ") or _WORTH_RE.search(q):
        return []
    if not (_FRESH_RE.search(q) or names_ticker) and (
            _QUIET_RE.search(q) or _TIMELESS_RE.search(q) or _BOOK_RE.search(q)
            or _APP_RE.search(q)):
        return []
    about = _TOPIC_RE.search(context) or _FOCUS_RE.search(context)
    year = _TODAY_RE.search(context)
    parts = [q.strip("¿?¡!. ")[:160]]
    tickers = ([t.upper().rstrip(".") for t in about.group(1).split(", ")]
               if about else [])
    # The page open beside a question about the reader's own book is not its
    # subject: "BKNG ¿Qué empresas de mi cartera presentan resultados…?"
    # searched for nothing (local review 2026-10-30).
    if not _BOOK_RE.search(q):
        parts[:0] = [t for t in tickers if t not in q.upper()]
    if year and year.group(1) not in q:
        parts.append(year.group(1))
    return [" ".join(parts)]


def plan(
    provider: Provider, api_key: str, question: str, context: str = ""
) -> list[str]:
    """Search queries for a message, via the provider's cheapest model.

    [] when the planner decides no search is needed — an explicit empty plan is
    obeyed, never second-guessed. When the planner *call* fails, or is still
    off-contract after the repair turn, the keyword heuristic decides instead:
    a dead classifier model must not silently take the web away."""
    user = (context + "\n\n" if context else "") + f"User message: {question}"
    try:
        chosen = structured.ask(provider, api_key, "PlanQueries",
                                _PLANNER_SYSTEM, user, QueryPlan)
        return chosen.queries[:MAX_QUERIES]
    except Exception:  # off-contract, network, quota — all cost relevance only
        return heuristic_queries(question, context)


# ------------------------------------------------------------- search


class _Kept[V]:
    """What was fetched lately, by key, for `ttl_s` seconds and at most
    `size` of them (oldest out first). Only what came back is kept: a search
    DuckDuckGo throttled or a page that timed out is asked again next time."""

    def __init__(self, ttl_s: float, size: int):
        self.ttl_s, self.size = ttl_s, size
        self._items: OrderedDict[str, tuple[float, V]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> V | None:
        with self._lock:
            hit = self._items.get(key)
            if hit is None:
                return None
            if time.monotonic() - hit[0] >= self.ttl_s:
                del self._items[key]
                return None
            return hit[1]

    def put(self, key: str, value: V) -> None:
        with self._lock:
            self._items.pop(key, None)
            self._items[key] = (time.monotonic(), value)
            while len(self._items) > self.size:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


# A question asked again — by the same reader in another thread, or by the
# next one about the same company the same morning — searched and read the
# same pages again: 2-8 s of every turn, and DuckDuckGo's patience with a
# cloud IP. Hits are news-fresh for a quarter of an hour; an article's text
# does not change in one.
_SEARCHED: _Kept[list[dict]] = _Kept(ttl_s=15 * 60, size=256)
_READ: _Kept[str] = _Kept(ttl_s=60 * 60, size=128)
_DAY: _Kept[str] = _Kept(ttl_s=60 * 60, size=128)  # url -> published day


# Which bank a query names, and whether it asks about its meetings. The app
# holds both calendars (`data/macro_calendar.py`); left to the web, "¿cuándo es
# la próxima reunión de la Fed?" got three different wrong dates in the prod
# evals of 2026-10-29 to 11-03, and no date at all on 12-29 with the search
# throttled.
_BANK_RES = {
    "fed": re.compile(r"\bfed\b|\bfomc\b|\bfederal reserve\b|"
                      r"\breserva federal\b", re.IGNORECASE),
    "ecb": re.compile(r"\becb\b|\bbce\b|\beuropean central bank\b|"
                      r"\bbanco central europeo\b|\bbanca centrale europea\b",
                      re.IGNORECASE),
}
_MEETING_RE = re.compile(
    r"\bmeet(?:s|ings?)?\b|\bcalendar|\bschedule|\breuni[oó]n|\breuniones\b|"
    r"\bse re[uú]nen?\b|\briunion[ei]\b|\b(?:next|upcoming) (?:rate )?decision|"
    r"\bpr[oó]xima decisi[oó]n|\bprossima decisione", re.IGNORECASE)
# BCE is also a listed company (BCE Inc.), with dates of its own.
_COMPANY_DATE_RE = re.compile(
    r"dividend|earnings|resultados|\bstock\b|\bshares?\b|\bacci[oó]n|\bbce inc",
    re.IGNORECASE)
_BANK_NAMES = {"fed": "Federal Reserve (FOMC)", "ecb": "European Central Bank"}


def bank_calendars(queries: list[str]) -> list[Result]:
    """The meeting calendar of each central bank a query asks the dates of,
    as a page already read. Empty once a calendar has run out."""
    from datetime import timedelta

    from stocks.chat import clock
    from stocks.data import macro_calendar as cal

    out: list[Result] = []
    for bank, named in _BANK_RES.items():
        if not any(named.search(q) and _MEETING_RE.search(q)
                   and not _COMPANY_DATE_RE.search(q) for q in queries):
            continue
        day = clock.today()
        following = cal.next_decision(bank, day)
        if following is None:
            continue
        lines = ["The official calendar, as the app keeps it: for the meeting "
                 "dates, these over any other page's. It says when each decision "
                 "is, not what was decided.",
                 f"- next decision: {following.isoformat()} (the second day of a "
                 "two-day meeting that opens on "
                 f"{(following - timedelta(days=1)).isoformat()})"]
        after = [d.isoformat() for d in cal.DECISIONS[bank] if d > following][:3]
        if after:
            lines.append(f"- then: {', '.join(after)}")
        if last := cal.last_decision(bank, day):
            lines.append(f"- last decision: {last.isoformat()}")
        out.append(Result(f"{_BANK_NAMES[bank]}: meeting calendar",
                          cal.SOURCES[bank], "", text="\n".join(lines),
                          published=cal.READ_ON, calendar=True))
    return out


def _query_key(q: str) -> str:
    return " ".join(q.lower().split())


def search(queries: list[str], read_limit: int = READ_PAGES) -> list[Result]:
    """DuckDuckGo hits for the queries, deduped by URL and capped.

    Per-query failures are skipped (DDG throttles cloud IPs now and then, like
    Yahoo does); a dead ddgs install or a total failure returns []. With
    `read_limit`, that many top hits are also opened and their article text
    kept, so the model quotes the page rather than the search snippet.

    A central bank's meeting dates come first, from the app's own calendar
    (`bank_calendars`), whether or not DuckDuckGo answered."""
    if not queries or not available():
        return []
    known = bank_calendars(queries)
    out: list[Result] = []
    seen: set[str] = {r.url for r in known}
    try:
        from ddgs import DDGS

        kept = {q: _SEARCHED.get(_query_key(q)) for q in queries}
        with contextlib.ExitStack() as stack:
            ddg = None
            for q in queries:
                hits = kept[q]
                if hits is None:
                    if ddg is None:
                        ddg = stack.enter_context(DDGS(timeout=8))
                    try:
                        hits = ddg.text(q, max_results=_PER_QUERY)
                    except Exception:
                        continue
                    if hits:
                        _SEARCHED.put(_query_key(q), hits)
                for h in hits or []:
                    url = (h.get("href") or h.get("url") or "").strip()
                    title = " ".join((h.get("title") or "").split())
                    body = " ".join((h.get("body") or "").split())
                    if not url or url in seen:
                        continue
                    seen.add(url)
                    out.append(Result(title or url, url, body[:_SNIPPET_CHARS],
                                      query=q))
    except Exception as exc:
        obs.warn("chat.web.search_failed", error_type=type(exc).__name__,
                 error=str(exc)[:300])
        # keep whatever was collected before the failure
    doors = [r for r in out if front_door(r.url)]
    if doors:
        obs.event("chat.web.front_doors_dropped", n=len(doors))
        out = [r for r in out if r not in doors]
    out = relevant(out, queries)[:MAX_RESULTS - len(known)]
    return known + (read_pages(out, read_limit) if read_limit > 0 else out)


# --------------------------------------------------------- relevance

# Words a query carries that say what is wanted, not what it is about.
_FILLER = frozenset(
    "stock stocks share shares price prices news today why what how the and "
    "for with from this that stock's sube baja hoy porque por qué que como "
    "cotización acciones accion acción noticias analysis análisis "
    # Small words a follow-up is made of. "Quality against price this one",
    # asked about ADBE, let two Dragon Ball pages in (prod 2026-12-29).
    "one ones against versus than its are was "
    "esta este esto esa ese eso contra sobre para con una uno unos unas los "
    "las del questa questo contro per una uno".split()
)
_WORD = re.compile(r"[^\W_]{3,}")


def _terms(queries: list[str]) -> set[str]:
    """What the queries are about: their words minus filler and years."""
    return {w for q in queries for w in _WORD.findall(q.lower())
            if w not in _FILLER and not w.isdigit()}


# A company's own front doors. DuckDuckGo ranks them first for a company
# name, and each says nothing a search was for: the home page, a locale's
# copy of it ("/index.en-gb.html", "/es/"), the marketing subdomains
# ("partner.", "packages.", "careers."). A reader asked about Booking's
# quarter was shown four of them as the sources (2026-10 feedback). The
# shape of the address is enough to know one; nothing is opened to decide.
_FRONT_SUBDOMAINS = frozenset(
    "partner partners packages careers jobs shop store support help account "
    "login signin join affiliate affiliates business developer developers "
    "apps app community".split()
)
_LOCALE_SEG = re.compile(r"^[a-z]{2}(?:[-_][a-zA-Z]{2})?$")
_INDEX_FILE = re.compile(
    r"^(?:index|home|default)(?:\.[a-z]{2}(?:[-_][a-zA-Z]{2})?)?"
    r"\.(?:html?|php|aspx?|jsp)$", re.I)


def front_door(url: str) -> bool:
    """True for a site's front door — a page with nothing to quote.

    The bare domain ("https://www.booking.com/"), a locale's home
    ("/index.en-gb.html", "/en-us/", "/es/home.html") or any page on a
    marketing subdomain ("partner.booking.com/…"). Links the user pasted
    never pass through here (`collect` reads them whatever they are)."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return False
    labels = (parts.hostname or "").lower().split(".")
    if len(labels) > 2 and labels[0] in _FRONT_SUBDOMAINS:
        return True
    segs = [s for s in parts.path.split("/") if s]
    if not segs:
        return True
    *dirs, last = segs
    if not all(_LOCALE_SEG.match(s) for s in dirs):
        return False
    return bool(_LOCALE_SEG.match(last) or _INDEX_FILE.match(last))


def relevant(results: list[Result], queries: list[str]) -> list[Result]:
    """The hits that mention something the queries asked about.

    A search for a ticker returns whatever its letters resemble ("hsdo" ->
    an article on Hoodstock), and a page that is read is a page the model
    quotes. A hit whose title, snippet and address share no word with the
    queries is dropped before anything is opened. Queries with no usable word
    filter nothing."""
    terms = _terms(queries)
    if not terms:
        return results
    return [r for r in results
            if any(t in f"{r.title} {r.snippet} {r.url}".lower() for t in terms)]


# --------------------------------------------------------- reading pages


def _normalize(text: str) -> str:
    """Whitespace collapsed per line, blank lines dropped.

    Paragraph breaks survive as single newlines — they cost one character each
    and tell the model where one claim ends and the next begins."""
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def _extract_trafilatura(raw: bytes) -> str:
    """The article per trafilatura, or '' when it finds none / is not installed.

    This is the boilerplate remover: nav, cookie walls, related-article rails,
    newsletter forms and comment threads never reach the prompt. That matters
    because the whole page budget is _PAGE_CHARS — furniture crowds out the
    numbers the answer needs. `favor_precision` is the right side to err on
    here (and the only mode that keeps paragraphs separated rather than glued):
    a paragraph wrongly dropped costs less than a sidebar wrongly kept.

    Imported lazily and failure-swallowing like every other optional dep in
    this codebase — no trafilatura just means the lxml fallback does the job.
    """
    try:
        import trafilatura
    except ImportError:
        return ""
    try:
        text = trafilatura.extract(raw, include_comments=False,
                                   include_tables=False, favor_precision=True)
    except Exception:
        return ""
    return _normalize(text or "")


def _extract_lxml(raw: bytes) -> str:
    """Fallback extraction: paragraphs first, whole document if there are none.

    Paragraph text is what an article is; the whole document's text_content()
    is mostly nav and cookie banners, so it is only the fallback for pages
    that mark nothing up as <p>."""
    from lxml import html as lxml_html

    try:
        doc = lxml_html.fromstring(raw)
    except Exception:
        return ""
    for bad in doc.xpath(
        "//script|//style|//nav|//header|//footer|//aside|//noscript|//form"
    ):
        parent = bad.getparent()
        if parent is not None:
            parent.remove(bad)
    paras = [" ".join(p.text_content().split()) for p in doc.xpath("//p")]
    text = " ".join(p for p in paras if len(p) > 40)
    if len(text) < _MIN_ARTICLE_CHARS:
        text = " ".join(doc.text_content().split())
    return text


def _extract(raw: bytes) -> str:
    """Readable text out of an HTML page, trimmed to the prompt budget.

    Two layers: trafilatura, then the hand-rolled lxml pass for what it
    returns nothing useful on (markup it finds no article in, a missing
    install). A short trafilatura result is treated as a miss, not as the
    answer — but it is still kept if the fallback does no better."""
    text = _extract_trafilatura(raw)
    if len(text) < _MIN_ARTICLE_CHARS:
        text = _extract_lxml(raw) or text
    return text[:_PAGE_CHARS]



# Hops a page may take before it is "no text": a news link through a tracker
# and a consent wall is three.
_MAX_HOPS = 5


def _vetted_address(host: str, port: int = 443) -> str | None:
    """One address to connect to for `host`, or None unless every address it
    resolves to is on the public internet.

    All of them, not just the one used: a name that answers with a public and
    a private address is a rebinding setup, not a misconfiguration. An IPv4
    one is preferred: Cloud Run reaches the internet over IPv4 only, and a
    resolver that lists the AAAA first would otherwise pick an address the
    socket cannot reach.
    """
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError:
        return None
    addrs: list[str] = []
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return None
        if not ip.is_global or ip.is_multicast:
            return None
        addrs.append(str(ip))
    return min(addrs, key=lambda a: ":" in a) if addrs else None


def fetchable(url: str) -> bool:
    """Whether `url` may be opened at all.

    The assistant picks the URLs it reads, and part of what it picks from is
    text it read on some other page — so a hostile page can propose one.
    Unchecked, "read this link" reaches the loopback interface, the private
    network and the cloud metadata endpoint. Hence http(s) only, and a host
    that resolves to public addresses only. `_open` holds every hop, a
    redirect's included, to the same test, and connects to the address it
    vetted rather than resolving the name again.
    """
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    return _vetted_address(parts.hostname, port or _PORTS[parts.scheme]) is not None


_PORTS = {"http": 80, "https": 443}


def _http(timeout: float) -> httpx.Client:
    """The client a page is read with: no redirects of its own (`_open`
    follows them, vetting each), no proxy or netrc from the environment."""
    return httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)


def _open(url: str, timeout: float) -> bytes | None:
    """The HTML at `url`, or None.

    Each hop is resolved once, here, and the socket goes to that address: a
    name re-resolved by the socket a moment later (DNS rebinding) never gets
    the chance to point inward. The certificate is still checked against the
    name (SNI), and the Host header carries it.
    """
    with _http(timeout) as http:
        for _ in range(_MAX_HOPS):
            try:
                parts = urllib.parse.urlsplit(url)
                port = parts.port
            except ValueError:
                return None
            host = parts.hostname or ""
            if parts.scheme not in _PORTS or not host:
                return None
            ip = _vetted_address(host, port or _PORTS[parts.scheme])
            if ip is None:
                return None
            netloc = f"[{ip}]" if ":" in ip else ip
            name = f"[{host}]" if ":" in host else host
            if port:
                netloc, name = f"{netloc}:{port}", f"{name}:{port}"
            req = http.build_request(
                "GET",
                parts._replace(netloc=netloc).geturl(),
                headers={"Host": name, "User-Agent": _BROWSER_UA},
                extensions={"sni_hostname": host} if parts.scheme == "https" else {},
            )
            resp = http.send(req, stream=True)
            try:
                if resp.is_redirect:
                    url = urllib.parse.urljoin(url, resp.headers.get("location", ""))
                    continue
                ctype = resp.headers.get("content-type", "")
                page = "html" in ctype or "xml" in ctype
                if resp.status_code != 200 or not page:
                    return None
                raw = bytearray()
                for chunk in resp.iter_bytes():
                    raw += chunk
                    if len(raw) >= _MAX_PAGE_BYTES:
                        break
                return bytes(raw[:_MAX_PAGE_BYTES])
            finally:
                resp.close()
    return None


# A day in the link itself: /2026/11/17/, 2026-11-17 or -20261117.
_URL_DAY = re.compile(
    r"(?<!\d)(20\d\d)([/-]?)(0[1-9]|1[0-2])\2(0[1-9]|[12]\d|3[01])(?!\d)")


def last_session_day() -> str:
    """The ISO day of the session a "today" move belongs to at the earliest:
    the weekday before today (Madrid), so on a Monday that is Friday. A page
    from that day or later can report the move; one before it cannot."""
    from datetime import timedelta

    from stocks.chat import clock

    day = clock.today() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day.isoformat()


def _not_ahead(day: str) -> str:
    """`day` unless it is after today (Madrid, as the prompt's date line): a
    link named for the day a prediction resolves is not when it was written."""
    from stocks.chat import clock

    return day if day and day <= clock.today().isoformat() else ""


def url_day(url: str) -> str:
    """The ISO day a link carries in its path, or ''."""
    m = _URL_DAY.search(url)
    return _not_ahead(f"{m[1]}-{m[3]}-{m[4]}") if m else ""


_OFFSET = re.compile(r"[+-]\d{4}$")


def _date_markup(raw: bytes) -> str:
    """Only the parts of a page that state its date as data: the <head>, any
    <meta> or JSON-LD block in the body, and <time> elements. htmldate's fast
    mode otherwise falls back to the first bare date in the prose, which is
    whatever day the article talks about."""
    from lxml import html as lxml_html

    def markup(e) -> str:
        return lxml_html.tostring(e, encoding="unicode", with_tail=False)

    doc = lxml_html.fromstring(raw)
    keep = doc.xpath("//head/*|//body//meta|//script[@type='application/ld+json']")
    times = doc.xpath("//time")
    head = "".join(markup(e) for e in keep)
    body = "".join(markup(e) for e in times)
    return f"<html><head>{head}</head><body>{body}</body></html>"


def page_day(raw: bytes, url: str) -> str:
    """The day the page says it was first published, ISO, or ''."""
    return page_stamp(raw, url)[:10]


def page_stamp(raw: bytes, url: str) -> str:
    """When the page says it was first published: the ISO day, or the ISO
    instant when the markup gives a time with its offset, or ''.

    A time without an offset is dropped to its day: "21:15" in an unknown
    zone cannot be set against a close.

    Read from the markup only (meta tags, JSON-LD, <time>, the link), never
    guessed from dates in the prose: a wrong day is worse than none, because
    the date is what lets the model tell "today's news" from last month's
    opinion piece (prod errata: an undated page cited as today's cause).
    The original date beats a "modified" one — a refreshed timestamp would
    pass an old piece off as fresh. A day after today is a misread."""
    try:
        from htmldate import find_date
    except ImportError:
        return url_day(url)
    try:
        found = find_date(_date_markup(raw), url=url, original_date=True,
                          extensive_search=False,
                          outputformat="%Y-%m-%dT%H:%M:%S%z") or ""
    except Exception:
        found = ""
    if not (day := _not_ahead(found[:10])):
        return url_day(url)
    if _OFFSET.search(found):
        from datetime import datetime

        with contextlib.suppress(ValueError):
            return datetime.strptime(found, "%Y-%m-%dT%H:%M:%S%z").isoformat()
    return day


def read_page(url: str, timeout: float = _PAGE_TIMEOUT) -> str:
    """The article text at `url`, or '' — a blocked host, a paywall, a 403, a
    PDF, a timeout and a parse failure are all just "no text", never an
    exception. The day the page was published is kept for `published`."""
    if (kept := _READ.get(url)) is not None:
        return kept
    try:
        raw = _open(url, timeout)
        text = _extract(raw) if raw else ""
        day = page_stamp(raw, url) if raw else ""
    except Exception:
        return ""
    if text:
        _READ.put(url, text)
        if day:
            _DAY.put(url, day)
    return text


def published(url: str) -> str:
    """The ISO day `url` was published — from the page once `read_page` has
    read it, else from the link itself — or ''."""
    return (_DAY.get(url) or url_day(url))[:10]


def published_at(url: str) -> str:
    """The ISO instant `url` was published, when its page stated a time with
    an offset and `read_page` has read it, else ''."""
    stamp = _DAY.get(url) or ""
    return stamp if len(stamp) > 10 else ""


def read_pages(results: list[Result], limit: int = READ_PAGES) -> list[Result]:
    """`results` with the first `limit` hits' article text filled in.

    Fetched concurrently under one wall-clock budget: opening three pages one
    after another would add ~20s to a chat turn in the worst case, and a
    single slow host must not decide how long the answer takes."""
    if not results:
        return results
    head, tail = results[:limit], results[limit:]
    pool = ThreadPoolExecutor(max_workers=max(1, len(head)))
    try:
        futures = [pool.submit(read_page, r.url) for r in head]
        out = []
        for r, f in zip(head, futures, strict=True):
            try:
                text = f.result(timeout=_PAGE_TIMEOUT + 2)
            except Exception:
                text = ""
            out.append(replace(r, text=text or r.text,
                               published=published(r.url) or r.published,
                               at=published_at(r.url) or r.at))
        return out + [replace(r, published=r.published or url_day(r.url))
                      for r in tail]
    finally:
        # No wait: shutdown would block on exactly the hung fetch the timeout
        # just escaped. The threads die with the process.
        pool.shutdown(wait=False, cancel_futures=True)


def urls_in(message: str, limit: int = READ_PAGES) -> list[str]:
    """Links the user pasted, deduped and capped.

    A pasted URL is an explicit instruction to read that page, so it bypasses
    the planner entirely — there is nothing to decide."""
    out: list[str] = []
    for url in _URL_RE.findall(message):
        url = url.rstrip(".,;:)")
        if url not in out:
            out.append(url)
    return out[:limit]


def read_urls(urls: list[str]) -> list[Result]:
    """Results for pasted links, read like search hits (unreadable ones are
    still listed, so the model can say the page could not be opened)."""
    if not urls:
        return []
    return read_pages([Result(url, url, "") for url in urls])


def collect(queries: list[str], message: str = "", day: bool = True) -> list[Result]:
    """Everything this turn should read: pasted links first, then search hits.

    Explicit beats inferred — a link the user typed is always opened, and the
    search hits share what is left of the page-reading budget, so a message
    with two links plus a search still opens READ_PAGES pages in total.
    `day=False` leaves `for_the_day` to a caller that has the quote."""
    hits = read_urls(urls_in(message))
    seen = {h.url for h in hits}
    found = search(queries, read_limit=max(0, READ_PAGES - len(hits)))
    for r in for_the_day(found, message) if day else found:
        if r.url not in seen:
            seen.add(r.url)
            hits.append(r)
    return hits[:MAX_RESULTS]


# "Why is it down today?" in the app's three languages: the question a page's
# day decides. Asked of a named day or month instead, the old pages stay.
_WHY_MOVED = re.compile(
    r"\bwhy\b.{0,40}\b((mov|drop|fall|fell|ris[ei]|rose|surg|jump|plung|tank|"
    r"slid|slump|rall|soar|sink|sank|crash|lost|los(e|es|ing)\b)|"
    r"(up|down)\b(?=\s*(today|now|so|this|$|[?.!])))|"
    r"what'?s (going on|happening) with|"
    r"por ?qu[eé]\b.{0,40}\b(mueve|movi|sub(e|en|i[oó]|ieron|iendo|ido)\b|"
    r"baj(a|an|[oó]|aron|ando|ado)\b|ca(e|en|y[oó]|yeron|yendo|[ií]do)\b|"
    r"dispar|desplom|hund|rebot|recuper|pierde|perdi([oó]|do))|"
    r"qu[eé] (le )?(pasa|ha pasado|pas[oó]) (a|al|con)\b|"
    r"(motivo|raz[oó]n|causa)s? de (la|esta|esa) (ca[ií]da|subida|bajada)|"
    r"perch[eé]\b.{0,40}\b(sal(e|gono|it)|scend|sces|cal(a|ano|at)|crol|mov|"
    r"rimbalz|perd)",
    re.IGNORECASE,
)
# A day other than the latest session, named or implied: its pages are older.
_NAMED_DAY = re.compile(
    r"\b20\d\d\b|\b\d{1,2}[/-]\d{1,2}\b|\b(january|february|march|april|june|"
    r"july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|"
    r"aug|sep|sept|oct|nov|dec|enero|febrero|marzo|abril|mayo|junio|julio|"
    r"agosto|septiembre|octubre|noviembre|diciembre|gennaio|febbraio|aprile|"
    r"maggio|giugno|luglio|settembre|ottobre|dicembre|monday|tuesday|wednesday|"
    r"thursday|friday|saturday|sunday|lunes|martes|mi[eé]rcoles|jueves|viernes|"
    r"s[aá]bado|domingo|luned[iì]|marted[iì]|mercoled[iì]|gioved[iì]|venerd[iì]|"
    r"sabato|domenica|anteayer|l'altro ieri)\b|"
    r"\b(last|past|this) (week|month|year)\b|\b(semana|mes|año|anno|settimana|"
    r"mese)\b|\b(days|weeks|months) ago\b|\bhace \d+|\b\d+ giorni fa\b|"
    r"\b(after|since|tras|despu[eé]s de|desde|dopo) (the |los |las |i |la )?"
    r"(earnings|results|report|resultados|conti|risultati|presentaci)|"
    r"\b(recently|lately|[uú]ltimamente|recientemente|di recente)\b",
    re.IGNORECASE,
)


# A second question beside the move: "¿por qué baja hoy NVDA y qué guidance
# dio?" The guidance page is older than the session and still the answer.
_SECOND_ASK = re.compile(
    r"\b(y|and|e|also|además|también|anche)\s+(qu[eé]|cu[aá]l(es)?|c[oó]mo|"
    r"cu[aá]ndo|d[oó]nde|what|which|how|when|where|is|are|does|did|"
    r"should|cosa|come|quando|qual[ei]?)\b|\?.*\S.*\?",
    re.IGNORECASE | re.DOTALL,
)


def asks_why_moved(text: str) -> bool:
    """Whether `text` asks what moved a price in the latest session."""
    return bool(_WHY_MOVED.search(text)) and not _NAMED_DAY.search(text)


def for_the_day(results: list[Result], text: str, since: str = "") -> list[Result]:
    """The hits a question about the latest move may read.

    Labelling an undated or older page "background only" was not enough: with
    the live quote in the prompt, Gemini still gave an undated page's claim as
    the day's cause in 3 of 3 runs (repro 2026-12-03). So on that question
    those pages never reach the model; it says the news found does not explain
    the move instead. Asked something else beside it, a background page stays
    for that other question unless its headline reports a move.

    `since` is when the move on screen began (`market.move_since`): the
    2026-12-02 movers pages were given as the cause of the next morning's
    premarket drop (live repro 2026-12-03), while news out after that close
    is what a premarket move is usually about. A link the reader pasted is
    always read."""
    if not asks_why_moved(text):
        return results
    more = bool(_SECOND_ASK.search(text))
    pasted = set(urls_in(text))
    results = [replace(r, since=since) for r in results]
    kept = [r for r in results
            if r.url in pasted or not r.background
            or (more and not _MOVE_TITLE.search(r.title))]
    if len(kept) < len(results):
        obs.event("chat.web_background_dropped", n=len(results) - len(kept))
    return kept


# ------------------------------------------------------------- prompt

# Model-facing, and a small model handed nothing else has written it back as
# its answer (prod 2026-11-19): engine.text.echo_state watches for it.
HEADER = ("Web search results fetched for this message (ground your answer in "
          "them where relevant and cite the URLs you use). Each shows the day "
          "its page was published; one marked background only never explains "
          "a price move on a given day. ")

# Told when `for_the_day` left nothing, so a model handed no page at all does
# not reach for a cause it remembers.
# Also sent when the search itself came back empty (throttled), so it never
# claims pages were found and set aside.
NO_DAY_PAGE = ("Web search found no page published since this move began that "
               "reports it. Say no news found explains it; do not guess at "
               "causes it might be.")
# Told when pages were kept for another question asked beside the move, and
# none of them is from since it began. Their "background only" label alone did
# not hold: an undated stock page's "In the news" line was given as the day's
# cause (live repro 2026-12-03).
NONE_FOR_THE_MOVE = ("None of these pages is from since the move began: they "
                     "may answer the rest of the question, never why it "
                     "moved. On that, say no news found explains it.")


def none_explains(results: list[Result], text: str) -> bool:
    """Whether `text` asks why the latest move happened and nothing in
    `results` (as `for_the_day` left them) can say: none, or only background
    pages the reader did not paste."""
    if not asks_why_moved(text):
        return False
    pasted = set(urls_in(text))
    return all(r.background and r.url not in pasted for r in results)


def augment(message: str, results: list[Result], why: bool = False) -> str:
    """The user message with the search hits appended (unchanged when none,
    unless it asks `why` the latest session moved and no hit can say
    (`none_explains`): then the model is told so, so it does not reach for a
    cause it knows or one a background page mentions).

    Only the outgoing copy of the turn is augmented — the stored history keeps
    the user's original text for display and for later context windows.

    The hits ride on the user's own turn, so they carry the same "quoted data"
    header the research's web tools put on a page (`toolbox.UNTRUSTED`), and
    a line written for the model is counted the same way."""
    if not results:
        return message + "\n\n---\n" + NO_DAY_PAGE if why else message
    from stocks.chat import guard
    from stocks.chat.toolbox import UNTRUSTED

    for r in results:
        if hit := guard.injected(f"{r.title}\n{r.body}"):
            obs.event("chat.injection_seen", tool="web_fallback", pattern=hit)
            break
    lines = [
        f"{i}. {r.title} — {r.url} ({r.dated})"
        + (f"\n   {r.body}" if r.body else "")
        for i, r in enumerate(results, 1)
    ]
    note = "\n\n" + NONE_FOR_THE_MOVE if why else ""
    return message + "\n\n---\n" + HEADER + UNTRUSTED + "\n".join(lines) + note


def sources(results: list[Result]) -> list[dict]:
    """Compact {title, url} dicts for the history turn (JSON-persisted)."""
    return [{"title": r.title, "url": r.url} for r in results]
