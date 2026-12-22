"""The connector's tools: the API's read handlers, asked on a token's behalf.

Every tool is a thin call into a `stocks.api.routes` handler — the same
function the app's pages read — so a figure in Claude is the figure on the
page. The handlers are plain functions once FastAPI is out of the way: the
account is the `UserPaths` the token's holder resolves to, and every query
default is an ordinary value.

`_run` is the one road in. It resolves the account (never creating one: a
token is not a sign-in), spends from a per-account budget, binds the log
context, runs the handler on a worker thread, and turns every failure into a
tool error the model can read. Nothing it logs quotes the caller's data:
exception text can carry a ticker, a note or an amount, so a failure is
logged by its type and where it was raised, never by its message.

What comes back is the result twice, as MCP asks: structured content (what
the MCP App view draws) and the same JSON as text (what a model without
structured-content support reads), both trimmed to fit a context window.
"""

from __future__ import annotations

import json
import re
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.error import URLError

import anyio
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field, ValidationError
from starlette.exceptions import HTTPException
from starlette.responses import Response
from yfinance.exceptions import YFRateLimitError

from stocks import accounts, cache, obs, ratelimit
from stocks.api import deps
from stocks.api.security import Caller
from stocks.config import public_origin
from stocks.connector import store
from stocks.portfolio.edits import EditError
from stocks.schemas import AlertRule

if TYPE_CHECKING:
    from stocks.accounts import UserPaths
    from stocks.schemas import Comparison, Projection, RiskCurves, Valuation

# Per account, on top of the site's per-IP floor: claude.ai calls from shared
# addresses, so the IP bucket cannot tell one person from another.
TOOL_MAX = 60
TOOL_WINDOW_S = 60

# Characters of JSON one tool result may put in front of the model.
TEXT_LIMIT = 24_000

# The view draws a line, not a table: this many points draw one fine.
HISTORY_POINTS = 160

OVERVIEW_POSITIONS = 25
QUOTES_MAX = 20
CORRELATION_NAMES = 10
# The book against each index, a point a month over two years.
VERSUS_POINTS = 24
# The subject and its first rivals in one comps table; `comparables` caps at 8.
PEERS_COMPARED = 6

_SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,31}$")

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
WRITES = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)
# Writes nothing of the person's, but spends their daily model allowance and
# reads the open web: not read-only, so a host asks before each call.
SPENDS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
# Writes nothing of the person's, but sends their words to the people who run
# MyBrainStock: not read-only, so a host shows the text and asks before it goes.
SENDS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)
# Takes something away: a row, a followed ticker, a memory, an import.
DESTROYS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=False,
)

# Rows one `add_transactions` call may carry; a statement is an import.
ADD_MAX = 50
# Rows one `import_book` call may carry: a whole history, previewed once.
BOOK_MAX = 1000
# Rows of the preview shown back in full; the rest are counted.
BOOK_SHOWN = 15

READ_ONLY_REFUSAL = (
    "This connection can only read. To let Claude edit, the person disconnects "
    "MyBrainStock in Claude and connects it again, ticking the box that lets "
    "Claude make changes on the consent screen."
)


# What the model does next, by the reason the book refused an edit.
_RETRY = {"stale": "Preview it again and show the person the new plan."}


class _Refused(Exception):
    """A request this tool will not run; the message is safe to show."""


# ------------------------------------------------------------------ the road


def can_write() -> bool:
    """Whether the token on this request was granted edits at consent."""
    token = get_access_token()
    return token is not None and store.WRITE_SCOPE in token.scopes


def _log_user(email: str) -> str:
    from stocks.api.app import LOG_USER

    return accounts.slug(email) if LOG_USER else "anon"


def _where(exc: BaseException) -> str:
    """`module:line` of the frame that raised — a location, never a value."""
    frames = traceback.extract_tb(exc.__traceback__)
    if not frames:
        return "?"
    last = frames[-1]
    return f"{last.filename.rsplit('/', 1)[-1]}:{last.lineno}"


def _error(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], is_error=True)


def _compact(value: Any) -> Any:
    """Floats to 8 significant digits; nothing a reader can see, half the bytes."""
    if isinstance(value, float):
        return float(f"{value:.8g}")
    if isinstance(value, dict):
        return {k: _compact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_compact(v) for v in value]
    return value


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _longest(value: Any) -> list | None:
    """The longest list anywhere inside `value`."""
    best: list | None = None
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, list):
            if best is None or len(node) > len(best):
                best = node
            stack.extend(node)
    return best


# Enough to name every holding a book has; the count says the rest.
_OMITTED_NAMES = 150


def _tickers(rows: list) -> list[str]:
    """The tickers a trimmed run of rows named, in order, once each."""
    seen: list[str] = []
    for row in rows:
        name = row.get("ticker") if isinstance(row, dict) else None
        if isinstance(name, str) and name and name not in seen:
            seen.append(name)
    return seen


def _only(status: dict, wanted: list[str],
          same: Callable[[str, str], bool]) -> dict:
    """`status` (`journal.criteria_status`) narrowed to the names in `wanted`."""
    def keep(name: str) -> bool:
        return any(same(name.upper(), w) for w in wanted)

    return {key: [row for row in rows
                  if keep(row["ticker"] if isinstance(row, dict) else row)]
            for key, rows in status.items()}


def _fit(data: dict, page: tuple[str, int] | None = None) -> tuple[dict, str]:
    """`data` and its JSON, longest lists halved until it fits `TEXT_LIMIT`.

    Lists are built most-important-first (largest holding, newest trade), so
    the half kept is the one to keep. A trimmed result says so, and `omitted`
    says what went: how many rows, and the tickers they named. A list in
    another order (alphabetical, say) otherwise just stops, and the reader
    cannot tell a holding with no rule from one that was cut (prod
    2026-11-09: `kill_criteria_status` ended at METIS-EUR).

    `page` names a paged tool's list and the offset it started at: when that
    list is the one cut, `omitted.next_offset` is where to ask from next, so
    the rest is reachable rather than only counted (API-09).
    """
    text = _dump(data)
    rows, names = 0, []
    paged = data.get(page[0]) if page else None
    full = len(paged) if isinstance(paged, list) else 0
    while len(text) > TEXT_LIMIT:
        data.pop("omitted", None)
        biggest = _longest(data)
        if biggest is None or len(biggest) <= 1:
            break
        cut = biggest[max(1, len(biggest) // 2):]
        rows += len(cut)
        # Each cut sits before the last one, and the cap keeps the front.
        names = [n for n in _tickers(cut) if n not in names] + names
        del biggest[max(1, len(biggest) // 2):]
        data["truncated"] = True
        data["omitted"] = {"rows": rows, **(
            {"tickers": names[:_OMITTED_NAMES]} if names else {})}
        if page and isinstance(paged, list) and len(paged) < full:
            data["omitted"]["next_offset"] = page[1] + len(paged)
        text = _dump(data)
    if len(text) > TEXT_LIMIT:
        text = text[:TEXT_LIMIT] + "…"
    return data, text


async def _run(tool: str, work: Callable[[UserPaths], dict], *,
               write: bool = False,
               page: tuple[str, int] | None = None) -> CallToolResult:
    token = get_access_token()
    email = token.subject if token is not None else None
    if not email:
        return _error("Not signed in to MyBrainStock.")
    # The listing already hides these from a read-only token; this is the
    # check that counts, since a client can call a name it was never shown.
    if write and not can_write():
        obs.event("mcp.tool", tool=tool, outcome="read_only", ms=0)
        return _error(READ_ONLY_REFUSAL)
    started = time.monotonic()
    outcome = "ok"
    with obs.context(user=_log_user(email), surface="mcp"):
        try:
            paths = await anyio.to_thread.run_sync(deps.resolve_account, email)
            key = f"mcp::{paths.root}"
            if not ratelimit.allow(key, max_events=TOOL_MAX, window_s=TOOL_WINDOW_S):
                outcome = "throttled"
                wait = ratelimit.retry_after(key, window_s=TOOL_WINDOW_S)
                return _error(f"Too many MyBrainStock requests; try again in {wait} s.")
            holder: dict[str, float] = {}
            stale = cache.STALE.set(holder)
            try:
                data = await anyio.to_thread.run_sync(work, paths)
            finally:
                cache.STALE.reset(stale)
            if "since" in holder:
                data["stale_since"] = datetime.fromtimestamp(
                    holder["since"], tz=UTC
                ).isoformat(timespec="seconds")
            # Old but refreshing behind this answer: the source has not refused.
            if "old" in holder:
                data["updating_since"] = datetime.fromtimestamp(
                    holder["old"], tz=UTC
                ).isoformat(timespec="seconds")
            data, text = _fit(_compact(data), page)
            return CallToolResult(
                content=[TextContent(type="text", text=text)], structured_content=data
            )
        except _Refused as exc:
            outcome = "refused"
            return _error(str(exc))
        except EditError as exc:
            outcome = "refused"
            return _error(f"{exc} {_RETRY.get(exc.kind, "")}".strip())
        except ValidationError as exc:
            outcome = "invalid"
            return _error("; ".join(e["msg"] for e in exc.errors()))
        except HTTPException as exc:
            outcome = f"http_{exc.status_code}"
            if exc.status_code < 500 and isinstance(exc.detail, str):
                return _error(exc.detail)
            return _error("MyBrainStock could not answer right now; try again shortly.")
        except YFRateLimitError:
            outcome = "rate_limited"
            return _error(
                "The market data provider is rate limiting MyBrainStock; "
                "try again in a minute."
            )
        except URLError:
            outcome = "offline"
            return _error("The market data provider could not be reached.")
        except Exception as exc:  # noqa: BLE001 — the model gets a sentence, the log a place
            outcome = "failed"
            obs.warn("mcp.tool_failed", tool=tool, error_type=type(exc).__name__,
                     where=_where(exc))
            return _error("MyBrainStock hit an internal error answering this."
                          + ("" if tool == "send_feedback" else
                             " If the person wants, send_feedback tells the "
                             "people who run it."))
        finally:
            obs.event("mcp.tool", tool=tool, outcome=outcome,
                      ms=round((time.monotonic() - started) * 1000))


# ---------------------------------------------------------------- arguments

Base = Annotated[
    str | None,
    Field(description="Currency to report money in (e.g. EUR, USD); "
                      "defaults to the account's own."),
]
Ticker = Annotated[
    str,
    Field(min_length=1, max_length=32,
          description="Ticker as MyBrainStock lists it, e.g. AAPL, SAN.MC, BTC-EUR."),
]
Window = Literal["inception", "6mo", "1y", "2y", "5y"]
RiskPeriod = Literal["inception", "6mo", "1y", "2y", "5y"]

# `/performance` windows to the `/history` span covering the same days.
_HISTORY_FOR: dict[str, str] = {
    "inception": "all", "6mo": "6m", "1y": "1y", "2y": "2y", "5y": "5y",
}


def _symbol(raw: str) -> str:
    code = raw.strip().upper()
    if not _SYMBOL_RE.match(code):
        raise _Refused("That is not a ticker symbol MyBrainStock can look up.")
    return code


def _plain(model: BaseModel, **exclude: Any) -> dict:
    return model.model_dump(mode="json", exclude=exclude or None)


def _by_size(rows: list[dict]) -> list[dict]:
    """Largest holding first; an unpriced one by its cost, after the priced."""
    return sorted(rows, key=lambda r: (r.get("value") is None,
                                       -(r.get("value") or r.get("cost") or 0)))


def _thin(points: list, keep: int) -> list:
    """At most `keep` points, evenly spaced, the last one always kept."""
    if len(points) <= keep:
        return points
    step = len(points) / keep
    picked = [points[int(i * step)] for i in range(keep - 1)]
    return [*picked, points[-1]]


def _origin() -> str | None:
    return public_origin()


def _logo(ticker: str, origin: str | None) -> str | None:
    """The mirrored logo as an absolute URL on this site, or None.

    The view runs on the host's origin, so the API's site-relative path has to
    name ours — and the view's CSP admits this one origin for images, so a
    logo only the third-party CDN has is left to the view's initials rather
    than handed over as a URL it would be refused.
    """
    from stocks import loaders

    src = loaders.logo(ticker)
    if not origin or not src or not src.startswith("/") or src.startswith("//"):
        return None
    return f"{origin}{src}"


# -------------------------------------------------------------------- tools


async def portfolio_overview(base: Base = None) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio

        summary = portfolio.summary(paths, base)
        held = portfolio.positions(paths, base)
        rows = _by_size([_plain(p, custody=True) for p in held.positions])
        shown = rows[:OVERVIEW_POSITIONS]
        origin = _origin()
        for row in shown:
            row["logo"] = _logo(row["ticker"], origin)
        return {
            "kind": "overview",
            "summary": _plain(summary),
            "positions": shown,
            "positions_total": len(rows),
            "unpriced": held.unpriced,
        }

    return await _run("portfolio_overview", work)


async def list_positions(base: Base = None) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio

        held = portfolio.positions(paths, base)
        return {
            "kind": "positions",
            "base": held.base,
            "positions": _by_size([_plain(p) for p in held.positions]),
            "unpriced": held.unpriced,
        }

    return await _run("list_positions", work)


async def portfolio_performance(window: Window = "inception",
                                base: Base = None) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio

        perf = portfolio.performance(paths, base, window)
        series = portfolio.history(paths, base, _HISTORY_FOR[window])
        return {
            "kind": "performance",
            "performance": _plain(perf),
            "history": {
                "start": series.start,
                "end": series.end,
                "points": _thin([_plain(p) for p in series.points], HISTORY_POINTS),
                "missing": series.missing,
            },
        }

    return await _run("portfolio_performance", work)


async def list_transactions(
    limit: Annotated[int, Field(ge=1, le=200, description="Rows to return.")] = 50,
    offset: Annotated[int, Field(ge=0, description="Newest rows to skip.")] = 0,
    base: Base = None,
    ticker: Annotated[str, Field(
        max_length=40,
        description="The security however it is known: stored label, ISIN or "
                    "bare symbol across venues (GRF finds GRF.MC).")] = "",
    broker: Annotated[str, Field(
        max_length=40, description="The note's first word, e.g. ibkr, degiro.")] = "",
    action: Annotated[str, Field(
        max_length=20, description="buy, sell, dividend, fee, split, capital, "
                                   "transfer_in or transfer_out.")] = "",
    date_from: Annotated[str, Field(max_length=10,
                                    description="ISO date, inclusive.")] = "",
    date_to: Annotated[str, Field(max_length=10,
                                  description="ISO date, inclusive.")] = "",
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.paging import Page
        from stocks.api.routes import portfolio

        page = portfolio.transactions(
            paths, Page(limit, offset), base, ticker=ticker.strip(),
            broker=broker.strip().lower(), action=action.strip().lower(),
            since=date_from.strip(), until=date_to.strip(),
        )
        return {"kind": "transactions", **_plain(page)}

    return await _run("list_transactions", work, page=("transactions", offset))


async def income_report(
    year: Annotated[
        int | None,
        Field(ge=1970, le=2100, description="Only fees from this calendar year."),
    ] = None,
    base: Base = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio

        return {
            "kind": "income",
            "dividends": _plain(portfolio.dividends_(paths, base)),
            "fees": _plain(portfolio.fees_(paths, base, year)),
        }

    return await _run("income_report", work)


async def risk_metrics(period: RiskPeriod = "inception",
                       base: Base = None) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio

        report = portfolio.risk(paths, base, period)
        data = _plain(report, curves=True)
        top = sorted(report.weights, key=lambda t: -report.weights[t])[:CORRELATION_NAMES]
        data["correlation"] = {
            a: {b: v for b, v in row.items() if b in top}
            for a, row in report.correlation.items() if a in top
        }
        if report.curves is not None:
            data["versus"] = _versus(report.curves)
        return {"kind": "risk", **data}

    return await _run("risk_metrics", work)


def _versus(curves: RiskCurves) -> dict:
    """The flow-matched lines (`RiskCurves`) cut to what a reader asks of
    them: where the book's money ended against the same money in each index,
    and a few points of the way there. The page's chart keeps every day."""
    lines = {"portfolio": curves.portfolio, "basket": curves.basket,
             **curves.benchmarks}

    def last(values: list) -> float | None:
        return next((v for v in reversed(values) if v is not None), None)

    picked = _thin(list(range(len(curves.dates))), VERSUS_POINTS)
    return {
        "note": "Return on money put in; each index fed the book's own flows "
                "on their dates.",
        "end": {"date": curves.dates[-1] if curves.dates else None,
                **{k: last(v) for k, v in lines.items()}},
        "path": [{"date": curves.dates[i],
                  **{k: v[i] for k, v in lines.items() if i < len(v)}}
                 for i in picked],
    }


Breakdown = Literal["attribution", "monthly", "projection", "unbooked_dividends"]


async def portfolio_breakdown(
    section: Breakdown,
    window: Annotated[
        Literal["inception", "ytd", "6mo", "1y", "2y", "5y"],
        Field(description="attribution (no ytd) and monthly (no 6mo) only."),
    ] = "inception",
    years: Annotated[int, Field(ge=1, le=30,
                                description="projection only: how far out.")] = 5,
    monthly: Annotated[float | None, Field(ge=0, description=(
        "projection only: contribution per month; default the last 12 "
        "months' average."))] = None,
    target: Annotated[float | None, Field(gt=0, description=(
        "projection only: a value to reach; adds the share of paths that "
        "end at or above it."))] = None,
    real: Annotated[bool, Field(description=(
        "projection only: in today's money (2% inflation)."))] = False,
    base: Base = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio

        if section == "attribution":
            return {"kind": section, **_plain(portfolio.attribution(paths, base, window))}
        if section == "monthly":
            return {"kind": section, **_plain(portfolio.monthly(paths, base, window))}
        if section == "unbooked_dividends":
            return {"kind": section,
                    **_plain(portfolio.dividends_unbooked(paths, base=base))}
        report = portfolio.projection(paths, base, years=years, monthly=monthly,
                                      real=real, target=target)
        return {"kind": section, **_projected(report)}

    return await _run("portfolio_breakdown", work)


def _projected(report: Projection) -> dict:
    """The fan at each year end rather than each month; the past year whole."""
    fan = ("p10", "p25", "p50", "p75", "p90", "contributed")
    data = _plain(report, dates=True, **dict.fromkeys(fan, True))
    ends = [i for i in range(len(report.dates)) if i % 12 == 0]
    if report.dates and ends[-1] != len(report.dates) - 1:
        ends.append(len(report.dates) - 1)
    data["path"] = [
        {"date": report.dates[i],
         **{k: getattr(report, k)[i] for k in fan if i < len(getattr(report, k))}}
        for i in ends
    ]
    return data


async def tax_report() -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio

        data = _plain(portfolio.tax_(paths))
        data["sales"] = sorted(data["sales"], key=lambda s: s["sell_date"], reverse=True)
        return {"kind": "tax", **data}

    return await _run("tax_report", work)


async def get_quotes(
    tickers: Annotated[list[str], Field(min_length=1, max_length=QUOTES_MAX,
                                        description="Tickers to quote.")],
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import market

        codes = list(dict.fromkeys(_symbol(t) for t in tickers))
        return {"kind": "quotes", **_plain(market.quotes(",".join(codes)))}

    return await _run("get_quotes", work)


async def ticker_details(ticker: Ticker, base: Base = None) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import ticker as routes

        code = _symbol(ticker)
        quote = routes.quote(code, base)
        # The grid at the price this answer quotes, not the cached pull's.
        metrics = routes.metrics_at(code, base, price=quote.price)
        return {
            "kind": "ticker",
            "quote": _plain(quote),
            "metrics": {
                **_plain(metrics, kpis=True, grid=True),
                "kpis": [_plain(k, desc=True) for k in metrics.kpis],
            },
            "position": _plain(routes.position(code, paths, base)),
            "skill": _skill_for(code),
            # Short interest (US) or disclosed net shorts (EU): a field on the
            # card, from stored registers and the fundamentals already pulled.
            "shorts": _plain(routes.shorts(code)),
        }

    return await _run("ticker_details", work)


def _skill_for(code: str) -> str:
    """The framework the app's chat reads this ticker through, or "".

    `brief.pick_skills`' lens: the wrapper's for a fund or a coin, else the
    one the company's industry or sector calls for. Off the fundamentals pull
    `routes.metrics` has just cached, so it costs no second download."""
    from stocks import loaders
    from stocks.chat import skills as chat_skills
    from stocks.chat.brief import KIND_SKILL

    info = loaders.fundamentals(code).info or {}
    kind = KIND_SKILL.get(str(info.get("quoteType") or "").upper(), "")
    return kind or chat_skills.lens_for(str(info.get("sector") or ""),
                                        str(info.get("industry") or ""))


Research = Literal["peers", "valuation", "dcf", "moat", "analysts", "insiders",
                   "financials", "fund", "crypto", "compare"]


async def ticker_research(
    ticker: Ticker,
    section: Research,
    span: Annotated[Literal["1m", "6m", "1y", "2y"],
                    Field(description="compare only: the window.")] = "1y",
    against: Annotated[
        list[str] | None,
        Field(max_length=6, description=(
            "compare only: tickers to draw beside it. Omitted: the indices, "
            "the sector's ETF and a few rivals.")),
    ] = None,
    base: Base = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import comparables
        from stocks.api.routes import ticker as routes

        code = _symbol(ticker)
        if section == "peers":
            found = routes.peers(code)
            picked = [code, *(p.ticker for p in found.related)][:PEERS_COMPARED]
            return {"kind": "peers", **_plain(found),
                    "table": _plain(comparables.comparables(",".join(picked)))}
        if section == "valuation":
            return {"kind": "valuation", **_valuation(routes.valuation(code))}
        if section == "compare":
            others = None if against is None else ",".join(_symbol(t) for t in against)
            return {"kind": "compare",
                    **_compared(routes.compare(code, paths, span, others, base))}
        fetch = {"dcf": routes.dcf, "moat": routes.moat, "analysts": routes.analysts,
                 "insiders": routes.insiders, "financials": routes.financials,
                 "fund": routes.fund, "crypto": routes.crypto_stats}[section]
        return {"kind": section, **_plain(fetch(code))}

    return await _run("ticker_research", work)


def _valuation(report: Valuation) -> dict:
    """The P/E bands whole; the daily line it was read off thinned."""
    data = _plain(report, dates=True, pe=True)
    picked = _thin(list(range(len(report.dates))), HISTORY_POINTS)
    data["path"] = [{"date": report.dates[i], "pe": report.pe[i]}
                    for i in picked if i < len(report.pe)]
    return data


def _compared(report: Comparison) -> dict:
    """Every line kept, each cut to the same evenly spaced sessions."""
    data = _plain(report, dates=True, lines=True)
    picked = _thin(list(range(len(report.dates))), VERSUS_POINTS)
    data["dates"] = [report.dates[i] for i in picked]
    data["lines"] = [
        {**_plain(line, points=True),
         "points": [line.points[i] if i < len(line.points) else None for i in picked]}
        for line in report.lines
    ]
    return data


async def ticker_trend(ticker: Ticker) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import ticker as routes

        return {
            "kind": "trend",
            **_plain(routes.trend(_symbol(ticker))),
            "note": (
                "high_52w / low_52w are daily closes; ticker_details' quote "
                "carries the intraday range, so its high reads higher."
            ),
        }

    return await _run("ticker_trend", work)


async def search_tickers(
    query: Annotated[str, Field(min_length=1, max_length=80,
                                description="Symbol or company name.")],
    limit: Annotated[int, Field(ge=1, le=25)] = 10,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import search

        return {"kind": "search", **_plain(search.find(paths, query.strip(), limit))}

    return await _run("search_tickers", work)


async def get_watchlist() -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import watchlist

        return {"kind": "watchlist", **_plain(watchlist.watchlist(paths))}

    return await _run("get_watchlist", work)


async def upcoming_earnings() -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import earnings

        return {"kind": "calendar", **_plain(earnings.earnings(paths))}

    return await _run("upcoming_earnings", work)


async def investor_context() -> CallToolResult:
    """Who the figures belong to: the investor profile, the plan they hold
    the book to and the memories the app's assistant keeps, so Claude advises
    the same person the chat does.

    Read under the same switch the app's own surfaces honour
    (`engine.memory_on`): memory off is no memories, here as everywhere. The
    list rather than `engine.user_memory`'s block, because that block is
    worded for the app's own prompt (it points at rules this server does not
    send); the profile sentence is `engine.persona`'s, through the profile
    route, so it is the one the chat is given."""
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import prefs as profile_routes
        from stocks.chat import engine, learnings

        enabled = engine.memory_on(accounts.load_prefs(paths.prefs))
        saved = learnings.load(paths.learnings) if enabled else []
        return {
            "kind": "context",
            "profile": _plain(profile_routes.profile(paths)),
            # The lines the reader drew: mix, caps, contribution, reserve,
            # with today's mix beside the targets (`GET /plan`).
            "plan": _plain(profile_routes.plan(paths, Response())),
            # The checklist every buy or add is held to, and the principles
            # behind it in their words (`GET /plan/entry`).
            "entry_criteria": _plain(profile_routes.entry_criteria(paths)),
            "memory_enabled": enabled,
            "memories": [
                {"id": m.id, "kind": m.kind, "text": m.text,
                 "tickers": list(m.tickers),
                 "since": m.created[:10]}
                for m in saved
            ],
        }

    return await _run("investor_context", work)


async def decision_journal(
    ticker: Annotated[str | None, Field(
        description="Only this ticker, e.g. NVDA.")] = None,
    state: Literal["open", "followed", "declined", "lapsed", "hit",
                   "retired"] | None = None,
    since: Annotated[str | None, Field(
        description="ISO date; entries shown on or after it.")] = None,
    limit: Annotated[int, Field(ge=1, le=100)] = 30,
) -> CallToolResult:
    """What the app proposed to this person and they saw, from
    `chat/journal.py`: the same record Vender o reforzar's «Historial» tab lists."""
    def work(paths: UserPaths) -> dict:
        from stocks.chat import journal

        hits = journal.query(journal.load(paths.journal), ticker=ticker or "",
                             state=state or "", since=(since or "")[:10])
        return {"kind": "decisions", "total": len(hits),
                "entries": [e.as_dict() for e in hits[:limit]]}

    return await _run("decision_journal", work)


# ------------------------------------------------------------ exit rules, read
# What the morning card and the thesis round read, from the outside: the
# news a rule is judged on, a thesis tried before it is kept, and where every
# holding stands.

NEWS_MAX = 30
NEWS_CHARS = 700
NEWS_CHARS_MAX = 2000
NEWS_DAYS_MAX = 90
Since = Annotated[str | None, Field(
    description="ISO date to read from; defaults to 14 days ago, at most 90.")]


def _since(raw: str | None, default_days: int) -> date:
    today = date.today()
    if not raw:
        return today - timedelta(days=default_days)
    try:
        asked = date.fromisoformat(raw[:10])
    except ValueError:
        raise _Refused("`since` must be an ISO date, e.g. 2026-10-01.") from None
    return max(min(asked, today), today - timedelta(days=NEWS_DAYS_MAX))


def _read_passages(ticker: str, since: date) -> list[dict]:
    from stocks.views import briefing

    try:
        return briefing.thesis_passages(ticker, since)
    except RuntimeError:
        raise _Refused("Neither EDGAR nor the news feed answered; try again "
                       "in a few minutes.") from None


async def ticker_news(
    ticker: Ticker,
    since: Since = None,
    max_chars: Annotated[int, Field(ge=200, le=NEWS_CHARS_MAX, description=(
        f"Characters kept of each item, {NEWS_CHARS} by default: raise it "
        "when an 8-K is cut before its figures."))] = NEWS_CHARS,
) -> CallToolResult:
    """What the thesis and event rules are judged on, as they read it
    (`briefing.thesis_passages`): the company's 8-Ks with the results
    release's own text, then the headlines, each cut to where it touches the
    business."""
    def work(paths: UserPaths) -> dict:
        from stocks.chat import journal

        code = _symbol(ticker)
        start = _since(since, 14)
        rows = []
        for p in _read_passages(code, start):
            text = str(p.get("text") or "")
            at = journal.material(p, []) or 0
            rows.append({"source": str(p.get("source") or ""),
                         "day": str(p.get("day") or ""),
                         "filing": str(p.get("source") or "").startswith("8-K"),
                         "url": str(p.get("url") or ""),
                         "text": journal.excerpt(text, at)[:max_chars]})
        rows.sort(key=lambda r: r["day"], reverse=True)
        return {"kind": "news", "ticker": code, "since": start.isoformat(),
                "total": len(rows), "items": rows[:NEWS_MAX]}

    return await _run("ticker_news", work)


Pillars = Annotated[
    list[Annotated[str, Field(min_length=3, max_length=160)]],
    Field(min_length=1, max_length=3, description=(
        "One to three facts about the business a news item could "
        "contradict, as set_kill_criteria's thesis rule takes them.")),
]


async def check_thesis(
    ticker: Ticker,
    pillars: Pillars,
    days: Annotated[int, Field(ge=1, le=NEWS_DAYS_MAX, description=(
        "How far back to read; the live rule reads from the day it is "
        "written.")) ] = 30,
) -> CallToolResult:
    """A thesis rule's daily check run once, now, over the last `days` of
    news — the same sieve and the same judge (`journal.trial_thesis`) — with
    nothing written. Spends one judgement from the account's allowance, and
    only out of what the morning card does not need."""
    def work(paths: UserPaths) -> dict:
        from stocks.chat import engine, exit_judge, journal
        from stocks.views import briefing

        code = _symbol(ticker)
        passages = _read_passages(code, date.today() - timedelta(days=days))
        prefs = accounts.load_prefs(paths.prefs)
        spent = False

        def spend(p: dict) -> bool:
            nonlocal spent
            took = briefing.spend_for_judge(p, engine.spend_free_quota)
            spent = spent or took
            return took

        judge = exit_judge.make_thesis_judge(prefs, spend_free=spend)
        out = journal.trial_thesis(code, list(pillars), passages, judge)
        if spent:
            briefing.save_counters(paths, prefs)
        note = ""
        if out["shown"] and not out["judged"]:
            note = ("No model answered: the free allowance left today is kept "
                    "for the morning card, or the models were busy. The sieve "
                    "above is still what the rule would read.")
        elif not out["shown"]:
            note = ("Nothing in the window touched the business or the "
                    "pillars, so the rule would not ask a model.")
        return {"kind": "thesis_trial", "ticker": code, "days": days,
                **out, "note": note}

    return await _run("check_thesis", work)


async def kill_criteria_status(
    tickers: Annotated[list[str], Field(
        default_factory=list, max_length=_OMITTED_NAMES,
        description="Only these holdings (any line of the company), e.g. the "
                    "`omitted.tickers` a cut answer named. Empty: all.")],
) -> CallToolResult:
    """Every live exit rule by holding, with what its last check found, and
    the holdings left without any rule or without a thesis rule."""
    def work(paths: UserPaths) -> dict:
        from stocks.chat import journal
        from stocks.views import briefing

        held = briefing.held_symbols(paths)
        status = journal.criteria_status(journal.load(paths.journal), held)
        if wanted := [t.strip().upper() for t in tickers if t.strip()]:
            status = _only(status, wanted, journal.same_name)
        return {"kind": "criteria_status", **status}

    return await _run("kill_criteria_status", work)


async def entry_criteria_status() -> CallToolResult:
    """Every live buy rule by name, the ones met, and the checklist every
    buy or add is held to."""
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import prefs as profile_routes
        from stocks.chat import journal
        from stocks.views import briefing

        held = briefing.held_symbols(paths)
        return {"kind": "entry_status",
                **journal.entry_status(journal.load(paths.journal), held),
                "checklist": _plain(profile_routes.entry_criteria(paths))}

    return await _run("entry_criteria_status", work)


# ------------------------------------------------------------ the day, read


async def daily_brief() -> CallToolResult:
    """This morning's card and the Today page's market read, as stored
    (`GET /today`): never writes one and never spends. The comparisons
    section sets the book against the indexes on the same money, from the
    book's first day (`since`) as well as the shorter spans."""
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import today
        from stocks.views import briefing, daily_card

        lang = str(accounts.load_prefs(paths.prefs).get("language") or "en")
        _, day = briefing.now_day(paths)
        market, stale = today._market(lang)
        card = daily_card.live_book(paths, daily_card.status(paths, lang), lang)
        personal = _plain(card) if card is not None else None
        if personal and isinstance(personal.get("book"), dict):
            # The month's chart is the page's to draw; the rows carry it.
            personal["book"].pop("chart", None)
        return {"kind": "daily_brief", "action_day": day.isoformat(),
                "card": personal,
                "market": _plain(market) if market is not None else None,
                "market_stale": stale}

    return await _run("daily_brief", work)


async def push_history(
    limit: Annotated[int, Field(ge=1, le=50)] = 20,
) -> CallToolResult:
    """The notifications this account's devices were sent, newest first:
    alerts, the daily AI summary, exit rules met, answers ready, tests."""
    def work(paths: UserPaths) -> dict:
        from stocks.notify import webpush

        rows = webpush.history(paths.push)
        for r in rows:
            r["at"] = datetime.fromtimestamp(float(r.get("at") or 0), UTC).isoformat(
                timespec="seconds")
        return {"kind": "push_history", "devices": webpush.devices(paths.push),
                "configured": webpush.configured(), "total": len(rows),
                "sent": rows[:limit]}

    return await _run("push_history", work)


# --------------------------------------------------------------- frameworks
# The analysis frameworks the app's own assistant applies (`web/skills/*.md`,
# picked per question by `chat_skills`): method, never data — so Claude reads
# a company through the same lens the chat does.

SkillId = Annotated[str, Field(
    min_length=1, max_length=40,
    description="A skill id from list_skills, e.g. earnings-review, "
                "semiconductors, spain-tax.")]


async def list_skills() -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.chat import skills as chat_skills

        return {"kind": "skills", "skills": [
            {"id": s.id, "name": s.name, "description": s.description,
             "kind": s.kind}
            for s in chat_skills.catalog()
        ]}

    return await _run("list_skills", work)


async def read_skill(skill: SkillId) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.chat import skills as chat_skills

        want = skill.strip().lower()
        hit = next((s for s in chat_skills.catalog() if s.id == want), None)
        if hit is None:
            raise _Refused("No skill by that id; list_skills names every one.")
        return {"kind": "skill", "id": hit.id, "name": hit.name,
                "description": hit.description, "framework": hit.body}

    return await _run("read_skill", work)


async def app_help(
    query: Annotated[str, Field(
        max_length=200,
        description="What the person wants to know about the app, in their "
                    "words: how a return is computed, where an import went.")] = "",
    doc: Annotated[str, Field(
        max_length=60,
        description="A document id an earlier answer gave under `doc` or "
                    "`see_also`; alone, lists its sections.")] = "",
    section: Annotated[str, Field(
        max_length=120,
        description="With doc: one section to read whole, by heading.")] = "",
) -> CallToolResult:
    """The documentation the app's chat answers "how does MyBrainStock…" from
    (`chat/knowledge.py`): methodology documents and the guided tour's copy,
    with the screen each passage is about."""
    def work(paths: UserPaths) -> dict:
        from stocks.chat import knowledge

        origin = _origin()

        def shown(p: knowledge.Passage) -> dict:
            page = knowledge.page(p.step) if p.step else ""
            return {"doc": p.doc, "title": p.title, "section": p.section,
                    "text": p.text, "as_of": p.as_of or None,
                    "url": f"{origin}{page}" if origin and page else None}

        name = doc.strip()
        if name:
            own = [p for p in knowledge.passages() if p.doc == name]
            if not own:
                raise _Refused("No document by that id; search with query first.")
            if section.strip():
                whole = knowledge.section(name, section)
                if whole is None:
                    raise _Refused("No section by that heading in that document.")
                return {"kind": "help", "passages": [shown(whole)]}
            heads = list(dict.fromkeys(p.section for p in own))
            return {"kind": "help", "doc": name, "title": own[0].title,
                    "sections": heads}
        if not query.strip():
            raise _Refused("Ask with query, or name a doc.")
        hits = knowledge.lookup(query)
        titles = {p.doc: p.title for p in knowledge.passages()}
        found = {p.doc for p in hits}
        more = dict.fromkeys(d for p in hits for d in p.related
                             if d not in found and d in titles)
        return {
            "kind": "help",
            "passages": [shown(p) for p in hits],
            "see_also": [{"doc": d, "title": titles[d]} for d in more],
            # The chat's own rule: an uncovered question is said to be one.
            **({} if hits else {"note": "The documentation does not cover "
                                        "this; say so rather than guess."}),
        }

    return await _run("app_help", work)


# Per account, on top of TOOL_MAX: enough for a report and the detail
# forgotten in it, too few for a model stuck in a loop to bury triage.
FEEDBACK_MAX = 5
FEEDBACK_WINDOW_S = 3600
FEEDBACK_DAY_MAX = 20
FEEDBACK_DAY_S = 86_400


def _client_name(access: str, email: str) -> str:
    """The app a token was granted to, as its consent screen named it."""
    holder = store.ledger().holder(access)
    return next((g["client_name"] for g in store.ledger().grants_for(email)
                 if holder and g["id"] == holder.grant), "")


async def send_feedback(
    text: Annotated[str, Field(
        min_length=1, max_length=4000,
        description="What the person wants to tell the MyBrainStock team, in "
                    "their words and language, as they agreed to send it.")],
    kind: Annotated[Literal["bug", "idea", "other"], Field(
        description="bug: something wrong or broken, a figure included; "
                    "idea: something they would like it to do.")] = "other",
    about: Annotated[str, Field(
        max_length=60,
        description="Optional: the tool or ticker it is about, e.g. "
                    "income_report or SAN.MC.")] = "",
) -> CallToolResult:
    """File the person's own report with the app's feedback (`web/feedback`).

    The same sink as the app's feedback button, so triage reads it and
    `stocks feedback-reply` answers it, the answer shown in the app. Page
    `mcp:<tool>` tells it from the app's. The page is logged
    (`obs.event("feedback")`), so it only ever names one of these tools or
    `general`; whatever else `about` says (a ticker) stays in the text, which
    is never logged. The client it came through and the account's slug are
    what only this side knows. Not a write tool: it touches nothing of the
    book, so a read-only connection can complain too.
    """
    token = get_access_token()

    def work(paths: UserPaths) -> dict:
        from stocks.config import PROJECT_ROOT
        from stocks.web import feedback

        words = text.strip()
        if not words:
            raise _Refused("Nothing to send: text is empty.")
        # Two windows, two keys: `allow` prunes by its own window. The day is
        # asked first and recorded last, so a refused hour costs it nothing.
        hour, day = f"mcp_feedback::{paths.root}", f"mcp_feedback_day::{paths.root}"
        for key, cap, window in ((day, FEEDBACK_DAY_MAX, FEEDBACK_DAY_S),
                                 (hour, FEEDBACK_MAX, FEEDBACK_WINDOW_S)):
            if not ratelimit.remaining(key, max_events=cap, window_s=window):
                wait = ratelimit.retry_after(key, window_s=window)
                raise _Refused("Enough reports for now; try again in "
                               f"{wait // 60 + 1} min.")
        ratelimit.allow(hour, max_events=FEEDBACK_MAX, window_s=FEEDBACK_WINDOW_S)
        ratelimit.allow(day, max_events=FEEDBACK_DAY_MAX, window_s=FEEDBACK_DAY_S)
        client = _client_name(token.token, token.subject or "") if token else ""
        named = about.strip()
        topic = named if named in {spec.name for spec in TOOLS} else "general"
        footer = f"[via {client or 'MCP'}" + (f" · about {named}" if named else "") + "]"
        lang = str(accounts.load_prefs(paths.prefs).get("language") or "")
        filed = feedback.submit(
            f"{words[:feedback.MAX_CHARS - len(footer) - 1]}\n{footer}",
            kind,
            page=f"mcp:{topic}",
            sender="owner" if paths.root == PROJECT_ROOT else paths.root.name,
            lang=lang,
        )
        return {"kind": "feedback_sent", "id": filed.stem,
                "note": "Filed. A reply, if any, shows in the MyBrainStock app."}

    return await _run("send_feedback", work)


# ----------------------------------------------------------- the book, read
# What the edit tools work from: rows by id, what looks wrong, what was
# changed and by whom, and what a sale would cost in tax.


async def check_book() -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio
        from stocks.portfolio import demo, held

        out: dict[str, Any] = {"kind": "book_health", **_plain(portfolio.health(paths))}
        # What an import left behind: sales refused for want of shares that
        # the book can carry now (one finding, applied with apply_fix), and
        # statements worth uploading again since a split came after them.
        sales = held.ready(paths.db)[:ADD_MAX]
        if sales:
            fix = held.ops([h.tx for h in sales])
            out["findings"].append({
                "key": held.key_of(sales), "kind": "held_sales",
                "ticker": ", ".join(sorted({h.tx.ticker for h in sales})),
                "ids": [], "fix": fix,
                "detail": {"sales": [op["row"] for op in fix]},
                "weight": 0.0, "cause": None,
            })
        out["reupload"] = [
            {"broker": r.broker, "ticker": r.ticker, "split_date": r.split_date,
             "note": "Uploading this broker's statement again in Import may "
                     "recover a sale refused before the split was known; rows "
                     "the book has are skipped."}
            for r in held.reuploads(demo.without(_rows(paths)), paths.db)
        ]
        return out

    return await _run("check_book", work)


async def change_history(
    limit: Annotated[int, Field(ge=1, le=100)] = 20,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import portfolio

        return {"kind": "changes", **_plain(portfolio.list_changes(paths, limit))}

    return await _run("change_history", work)


async def simulate_sale(
    ticker: Ticker,
    shares: Annotated[float | None, Field(
        gt=0, description="Shares to sell; omitted sells the whole holding.")] = None,
    price: Annotated[float | None, Field(
        gt=0, description="Sale price per share; omitted uses today's.")] = None,
    currency: Annotated[str | None, Field(
        min_length=3, max_length=3,
        description="Currency of `price`; defaults to the holding's.")] = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from dataclasses import asdict

        from stocks.chat import whatif

        code = _symbol(ticker)
        quoted = (price, (currency or "").upper()) if price is not None else None
        sale = whatif.simulate(db=paths.db, prefs_path=paths.prefs, ticker=code,
                               shares=shares, price=quoted)
        if sale is None:
            raise _Refused(f"No holding of {code} to sell, or no price to sell it at.")
        return {"kind": "sale", **asdict(sale), "extra_tax": sale.extra_tax}

    return await _run("simulate_sale", work)


async def harvest_losses() -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from dataclasses import asdict

        from stocks.chat import engine, harvest, whatif

        book = whatif.replay(db=paths.db, prefs_path=paths.prefs)
        found = harvest.build(book, engine.enriched_frame(paths.db, book.currency)
                              if book else None)
        if found is None:
            raise _Refused("No open positions or tax-year figures to harvest from.")
        return {"kind": "harvest", **asdict(found), "saving": found.saving,
                "note": "Estimates from the app's tax engine at today's prices; "
                        "a loss is worth realising for the position's sake first."}

    return await _run("harvest_losses", work)


async def rebalance_position(
    ticker: Ticker,
    target_pct: Annotated[float, Field(ge=0, le=95, description=(
        "Weight to take the holding to, as a percent of the book."))],
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from dataclasses import asdict

        from stocks.chat import engine, rebalance, whatif

        code = _symbol(ticker)
        book = whatif.replay(db=paths.db, prefs_path=paths.prefs)
        moved = rebalance.build(
            book, engine.enriched_frame(paths.db, book.currency) if book else None,
            code, target_pct)
        if moved is None:
            raise _Refused(f"No priced holding of {code} to rebalance.")
        return {"kind": "rebalance", **asdict(moved), "weight": moved.weight,
                "extra_tax": moved.extra_tax,
                "note": "The rest of the book left as it is: a sale leaves for "
                        "cash, a purchase comes in as new money."}

    return await _run("rebalance_position", work)


async def get_preferences() -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import prefs

        view = prefs._view(accounts.load_prefs(paths.prefs))
        # Who they are is not a setting: it never goes to the reader's model.
        private = {"display_name", "birth_date"}
        settings = {k: v for k, v in _plain(view).items() if k not in private}
        return {"kind": "preferences", **settings}

    return await _run("get_preferences", work)


async def get_alerts(ticker: Ticker) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import watchlist_edit

        rules = watchlist_edit.alerts(paths, _symbol(ticker), Response())
        return {"kind": "alerts", **_plain(rules)}

    return await _run("get_alerts", work)


async def missing_splits() -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import import_statement

        return {"kind": "splits", **_plain(import_statement.splits_scan(paths))}

    return await _run("missing_splits", work)


# ---------------------------------------------------------- the book, edited
# Every edit to the ledger goes through `stocks.portfolio.edits`, the road
# the app and the chat take, in two calls. Without `plan_token` a
# tool writes nothing and returns the plan: each row before and after, the
# holdings and realized gains it moves, and the token. Called again with the
# same arguments and that token, it applies exactly that plan — or refuses,
# if the book moved in between. The host asks the person before each call;
# the plan is what they are asked about. Every applied edit is journalled
# under source "mcp" and `undo_change` takes it back.

PlanToken = Annotated[str | None, Field(
    max_length=64,
    description="Leave out to preview. To apply, the plan_token the preview "
                "returned, with the same other arguments.")]
Ids = Annotated[list[int], Field(min_length=1, max_length=200,
                                 description="Row ids from list_transactions.")]


def _edit(paths: UserPaths, ops: list[dict], plan_token: str | None,
          summary: str) -> dict:
    from stocks.api.routes.portfolio.ledger import change_view, plan_view
    from stocks.portfolio import edits

    if plan_token is None:
        planned = _plain(plan_view(edits.plan(ops, paths.db)))
        planned["plan_token"] = planned.pop("token")
        planned["next"] = (
            "Nothing was written. Show the person these changes and effects; "
            "if they agree, call this tool again with the same arguments and "
            "this plan_token."
            if planned["ok"] else
            "This edit cannot be applied: see problems. Nothing was written."
        )
        return {"kind": "edit_plan", "applied": False, "summary": summary, **planned}
    from stocks.portfolio import demo
    from stocks.web import onboarding

    empty_before = not demo.has_real(paths.db)
    done = edits.commit(ops, plan_token, source="mcp", summary=summary,
                        path=paths.db)
    obs.event("ledger.edited", rows=len(done.changes), via="mcp")
    # A first row added from Claude or ChatGPT is a first book like any other.
    onboarding.first_rows(paths, empty_before=empty_before)
    return {"kind": "edit_done", "applied": True, **_plain(change_view(done)),
            "next": f"Applied. undo_change with change_id {done.id} takes it back."}


def _rows(paths: UserPaths) -> list:
    from stocks.portfolio.ledger import all_transactions

    return all_transactions(paths.db)


def _with_broker(note: str, broker: str) -> str:
    """`note` with its first word — the broker — replaced. A note that starts
    with a `#tag` (a `#traspaso:` mark) has no broker yet: it is put first."""
    words = note.split()
    rest = words if words and words[0].startswith("#") else words[1:]
    return " ".join([broker.strip().lower(), *rest])


class NewTransaction(BaseModel):
    model_config = {"extra": "forbid"}

    date: str = Field(min_length=10, max_length=10, description="YYYY-MM-DD.")
    ticker: str = Field(min_length=1, max_length=40)
    action: Literal["buy", "sell", "dividend", "fee", "split", "capital",
                    "transfer_in", "transfer_out"]
    quantity: float = Field(ge=0, description="Shares; for a split, the ratio.")
    price: float = Field(ge=0, description="Per share; for a dividend or fee, "
                                           "the amount.")
    currency: str = Field(min_length=3, max_length=3)
    fee: float = Field(default=0.0, ge=0)
    broker: str = Field(default="", max_length=40,
                        description="Lowercase broker, e.g. ibkr. Empty is manual.")
    note: str = Field(default="", max_length=300)


async def add_transactions(
    rows: Annotated[list[NewTransaction], Field(min_length=1, max_length=ADD_MAX)],
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        ops = [{"op": "add", "row": {
            **r.model_dump(exclude={"broker", "note"}),
            "note": f"{r.broker.strip().lower()} {r.note.strip()}".strip(),
        }} for r in rows]
        return _edit(paths, ops, plan_token, f"Add {len(rows)} transaction(s)")

    return await _run("add_transactions", work, write=True)


async def edit_transaction(
    id: Annotated[int, Field(description="Row id from list_transactions.")],
    date: Annotated[str | None, Field(min_length=10, max_length=10)] = None,
    ticker: Annotated[str | None, Field(min_length=1, max_length=40)] = None,
    action: Annotated[str | None, Field(max_length=20)] = None,
    quantity: Annotated[float | None, Field(ge=0)] = None,
    price: Annotated[float | None, Field(ge=0)] = None,
    currency: Annotated[str | None, Field(min_length=3, max_length=3)] = None,
    fee: Annotated[float | None, Field(ge=0)] = None,
    broker: Annotated[str | None, Field(
        min_length=1, max_length=40,
        description="Replaces the note's first word, which names the broker.")] = None,
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        given = {"date": date, "ticker": ticker, "action": action,
                 "quantity": quantity, "price": price, "currency": currency,
                 "fee": fee}
        fields = {k: v for k, v in given.items() if v is not None}
        if broker is not None:
            row = next((t for t in _rows(paths) if t.id == id), None)
            if row is None:
                raise _Refused(f"There is no transaction {id} in this book.")
            fields["note"] = _with_broker(row.note, broker)
        if not fields:
            raise _Refused("Name at least one field to change.")
        return _edit(paths, [{"op": "update", "id": id, "fields": fields}],
                     plan_token, f"Edit transaction {id}")

    return await _run("edit_transaction", work, write=True)


async def delete_transactions(ids: Ids, plan_token: PlanToken = None) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        return _edit(paths, [{"op": "delete", "ids": list(dict.fromkeys(ids))}],
                     plan_token, f"Delete {len(set(ids))} transaction(s)")

    return await _run("delete_transactions", work, write=True)


async def rename_security(
    to: Annotated[str, Field(min_length=1, max_length=40,
                             description="The label to book them under, e.g. GRF.MC.")],
    label: Annotated[str | None, Field(
        min_length=1, max_length=40,
        description="Every row stored under exactly this label (an ISIN, a "
                    "broker code).")] = None,
    broker: Annotated[str | None, Field(
        min_length=1, max_length=40, description="Only that broker's rows.")] = None,
    ids: Annotated[list[int] | None, Field(
        min_length=1, max_length=200,
        description="These rows instead of a label.")] = None,
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks import loaders
        from stocks.portfolio import ledger_ops

        if not ids and not label:
            raise _Refused("Name the rows: a label or ids.")
        renamed = ledger_ops.rename(_rows(paths), to, label=label or "",
                                    broker=broker or "", ids=ids or (),
                                    resolve=loaders.display_symbol)
        if not renamed.ops:
            raise _Refused("No transactions are stored under "
                           f"{(label or '').strip().upper() or 'those ids'} "
                           "that are not already booked there.")
        target = to.strip().upper()
        return _edit(paths, renamed.ops, plan_token,
                     f"Book {len(renamed.rows)} row(s) under {target}")

    return await _run("rename_security", work, write=True)


async def record_transfer(
    out_ids: Annotated[list[int], Field(
        min_length=1, max_length=50,
        description="The rows that left the old broker (booked as sells).")],
    in_ids: Annotated[list[int], Field(
        max_length=50,
        description="The rows that arrived at the new one (booked as buys).")],
    to: Annotated[str | None, Field(
        min_length=1, max_length=40,
        description="Label to book every row of both legs under, when the "
                    "brokers spelled the company differently.")] = None,
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.portfolio import ledger_ops

        return _edit(paths, ledger_ops.transfer_ops(out_ids, in_ids, to or ""),
                     plan_token, "Shares moved between brokers")

    return await _run("record_transfer", work, write=True)


async def record_fund_switch(
    sale_id: Annotated[int, Field(description="The redemption of the fund given up "
                                              "(a sell row).")],
    buy_ids: Annotated[list[int], Field(
        min_length=1, max_length=10,
        description="The subscription(s) the money went into (buy rows).")],
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.portfolio import traspasos

        rows = _rows(paths)
        by_id = {t.id: t for t in rows}
        sale = by_id.get(sale_id)
        if sale is None or sale.action != "sell":
            raise _Refused(f"Transaction {sale_id} is not a sale in this book.")
        buys = [by_id.get(i) for i in dict.fromkeys(buy_ids)]
        if any(b is None or b.action != "buy" for b in buys):
            raise _Refused("Every buy_ids row must be a buy in this book.")
        ops = traspasos.mark_ops(sale, [b for b in buys if b], rows)
        return _edit(paths, ops, plan_token, "Fund switch (traspaso)")

    return await _run("record_fund_switch", work, write=True)


async def apply_fix(
    key: Annotated[str, Field(min_length=1, max_length=200,
                              description="A finding's key from check_book.")],
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks import loaders
        from stocks.portfolio import ledger_ops

        fix = ledger_ops.fix_by_key(_rows(paths), key, paths.db,
                                    loaders.display_symbol)
        if fix.finding is None:
            summary = f"Add {len(fix.sales)} sale(s) an import left out"
        else:
            summary = f"Fix {fix.finding.kind} in {fix.finding.ticker}"
        return _edit(paths, fix.ops, plan_token, summary)

    return await _run("apply_fix", work, write=True)


async def edit_book(
    ops: Annotated[list[dict], Field(
        min_length=1, max_length=200,
        description="Applied in order: add{row}, update{id, fields}, "
                    "delete{ids}, set_action{ids, action}, relabel{ids, to}, "
                    "split_row{id, quantity}. A row an earlier op adds is -1, "
                    "-2, … to later ones.")],
    summary: Annotated[str, Field(max_length=300,
                                  description="What the edit is, in words.")] = "",
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        return _edit(paths, ops, plan_token, summary or "Edit")

    return await _run("edit_book", work, write=True)


def _token(*parts: object) -> str:
    """A plan token binding an apply to what its preview showed: any change
    to `parts` in between and the apply is refused."""
    import hashlib

    blob = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


def _stamp(paths: UserPaths) -> list[int]:
    """Moves whenever a row is added, deleted or edited through the journal."""
    from stocks.portfolio import edits

    book = _rows(paths)
    newest = edits.history(paths.db, 1)
    return [len(book), max((t.id or 0 for t in book), default=0),
            newest[0].id if newest else 0]


async def undo_change(
    change_id: Annotated[int | None, Field(
        description="From change_history; omitted is the newest not undone.")] = None,
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes.portfolio.ledger import change_view
        from stocks.portfolio import edits

        if change_id is None:
            target = edits.last_undoable(paths.db)
            if target is None:
                raise _Refused("There is no edit left to undo.")
        else:
            target = next((c for c in edits.history(paths.db, 500)
                           if c.id == change_id), None)
            if target is None:
                raise _Refused(f"There is no change {change_id}.")
        token = _token("undo", target.id, _stamp(paths))
        if plan_token is None:
            return {"kind": "undo_plan", "applied": False,
                    **_plain(change_view(target)), "plan_token": token,
                    "next": "Nothing was written. Show the person these rows; "
                            "if they agree, call again with the same change_id "
                            "and this plan_token to put them back as they were."}
        if plan_token != token:
            raise _Refused("The book changed since the preview. Preview the "
                           "undo again and show the person the new plan.")
        done = edits.undo(target.id, path=paths.db)
        obs.event("ledger.undone", rows=len(done.changes), via="mcp")
        return {"kind": "undo_done", "applied": True, **_plain(change_view(done))}

    return await _run("undo_change", work, write=True)


class BookRow(BaseModel):
    model_config = {"extra": "forbid"}

    date: str = Field(min_length=10, max_length=10, description="YYYY-MM-DD.")
    ticker: str = Field(min_length=1, max_length=40,
                        description="The listing's symbol (NVDA, ALV.DE) or the ISIN.")
    action: Literal["buy", "sell", "dividend", "fee", "split", "capital",
                    "transfer_in", "transfer_out"]
    quantity: float = Field(ge=0, description="Shares; for a split, the ratio.")
    price: float = Field(ge=0, description="Per share; for a dividend or fee, "
                                           "the amount.")
    currency: str = Field(min_length=3, max_length=3)
    fee: float = Field(default=0.0, ge=0)
    note: str = Field(default="", max_length=300)


def _book_token(rows: list[BookRow], broker: str, paths: UserPaths) -> str:
    """Binds a commit to the rows previewed and the book they were read against."""
    return _token([r.model_dump() for r in rows], broker, _stamp(paths))


async def import_book(
    rows: Annotated[list[BookRow], Field(min_length=1, max_length=BOOK_MAX)],
    broker: Annotated[str, Field(
        min_length=1, max_length=40,
        description="Lowercase broker the rows come from, e.g. ibkr or "
                    "trade_republic.")],
    plan_token: PlanToken = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes.import_statement import statements, validation
        from stocks.api.routes.import_statement.upload import Commit, StatementRow
        from stocks.portfolio.statement import ParseResult

        wanted = [StatementRow(**r.model_dump()) for r in rows]
        token = _book_token(rows, broker, paths)
        if plan_token is None:
            parsed = ParseResult(
                transactions=[validation._statement_row(r) for r in wanted])
            checked, _ = validation._validated(paths, parsed)
            fresh = [c for c in checked.checked if not c.errors and not c.duplicate]
            per_ticker: dict[str, int] = {}
            for c in fresh:
                per_ticker[c.tx.ticker] = per_ticker.get(c.tx.ticker, 0) + 1
            return {
                "kind": "book_plan", "applied": False,
                "importable": len(fresh),
                "already_in_book": len(checked.duplicates),
                "rejected": [_plain(validation._row(c)) for c in checked.rejected],
                "tickers": dict(sorted(per_ticker.items(), key=lambda kv: -kv[1])),
                "first_rows": [_plain(validation._row(c)) for c in fresh[:BOOK_SHOWN]],
                "plan_token": token,
                "next": "Nothing was written. Show the person how many rows are "
                        "new, which were already in the book and which were "
                        "rejected and why. If they agree, call import_book "
                        "again with the same rows, broker and this plan_token.",
            }
        if plan_token != token:
            raise _Refused("The book or the rows changed since the preview. "
                           "Preview again and show the person the new plan.")
        try:
            done = statements.commit(
                Caller(kind="token"), paths,
                Commit(rows=wanted, broker=broker.strip().lower(),
                       platform=statements.BOOK_KEY, surface="paste",
                       filename="Sent by a connected AI"),
            )
        except HTTPException as exc:
            raise _Refused(str(exc.detail)) from exc
        obs.event("ledger.edited", rows=done.imported, via="mcp_book")
        return {"kind": "book_done", "applied": True, "imported": done.imported,
                "already_in_book": done.duplicates,
                "next": "Written as one import. undo_last_import takes the whole "
                        "batch back."}

    return await _run("import_book", work, write=True)



async def undo_last_import(plan_token: PlanToken = None) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import import_statement

        planned = _plain(import_statement.last(paths))
        token = _token("undo_import", planned.get("imported_at"),
                       sorted(t["id"] for t in planned.get("transactions") or []))
        if plan_token is None:
            return {"kind": "import_undo_plan", "applied": False, **planned,
                    "plan_token": token,
                    "next": "Nothing was written. Show the person these rows; "
                            "if they agree, call again with this plan_token "
                            "to delete them."}
        if plan_token != token:
            raise _Refused("The last import changed since the preview. "
                           "Preview again and show the person the new plan.")
        return {"kind": "import_undone", "applied": True,
                **_plain(import_statement.undo(paths))}

    return await _run("undo_last_import", work, write=True)


class SplitPick(BaseModel):
    ticker: str = Field(min_length=1, max_length=32)
    date: str = Field(min_length=10, max_length=10)


async def apply_splits(
    splits: Annotated[list[SplitPick], Field(
        min_length=1, max_length=200,
        description="Which splits missing_splits reported, by ticker and date.")],
    plan_token: PlanToken = None,
) -> CallToolResult:
    # A split multiplies every share held before it, so it is a ledger edit
    # like any other: previewed, applied on the token, undoable (API-10).
    def work(paths: UserPaths) -> dict:
        from dataclasses import asdict

        from stocks.api.routes.import_statement import splits as split_routes
        from stocks.portfolio.edits import FIELDS

        picked = split_routes.picked_splits(paths, [
            split_routes.SplitPick(ticker=s.ticker, date=s.date) for s in splits
        ])
        ops = [{"op": "add", "row": {k: v for k, v in asdict(gap.tx).items()
                                     if k in FIELDS}} for gap in picked]
        done = _edit(paths, ops, plan_token, f"Apply {len(picked)} split(s)")
        return {**done, "splits": [_plain(split_routes.gap_view(gap)) for gap in picked]}

    return await _run("apply_splits", work, write=True)


# ------------------------------------------------- watchlist, memory, settings
# Small, whole and reversible by the next call, so applied at once: the host
# already asks the person before each one.


async def follow_ticker(
    ticker: Ticker,
    favorite: bool | None = None,
    tags: Annotated[list[str] | None, Field(
        max_length=20, description="Replaces its tags; [] removes them.")] = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import watchlist_edit

        body = watchlist_edit.NewEntry(ticker=_symbol(ticker), favorite=favorite,
                                       tags=tags)
        # The status an HTTP caller reads is not this tool's to answer.
        entry = watchlist_edit.add(paths, body, Response())
        return {"kind": "watchlist_entry", **_plain(entry)}

    return await _run("follow_ticker", work, write=True)


async def unfollow_ticker(ticker: Ticker) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import watchlist_edit

        code = _symbol(ticker)
        # What went, so the person can have it back (API-10).
        entry = watchlist_edit._entry(paths.watchlist, code)
        rules = watchlist_edit._alerts(paths.watchlist, code)
        watchlist_edit.drop(paths, code)
        removed = {"favorite": entry.favorite, "tags": entry.tags} if entry else {}
        return {"kind": "unfollowed", "ticker": code,
                "removed": {**removed, "alerts": [_plain(r) for r in rules]},
                "next": "To undo: follow_ticker with these favorite and tags, "
                        "then set_alerts with these alerts."}

    return await _run("unfollow_ticker", work, write=True)


async def set_alerts(
    ticker: Ticker,
    alerts: Annotated[list[AlertRule], Field(
        max_length=20, description="The whole set; [] clears them.")],
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import watchlist_edit

        code = _symbol(ticker)
        before = watchlist_edit._alerts(paths.watchlist, code)
        body = watchlist_edit.AlertsBody(alerts=alerts)
        done = watchlist_edit.set_alerts(paths, code, body, Response())
        # The set it replaced, so a dropped rule is not lost (API-10).
        return {"kind": "alerts", **_plain(done), "replaced": [_plain(r) for r in before]}

    return await _run("set_alerts", work, write=True)


async def remember(
    text: Annotated[str, Field(min_length=1, max_length=240)],
    kind: Annotated[str | None, Field(
        description="goal, preference, decision, constraint, context or "
                    "routine (shown daily); guessed from the wording when "
                    "omitted.")] = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import chat_memory

        saved = chat_memory.add(chat_memory.NewMemory(text=text, kind=kind), paths)
        return {"kind": "memory", **_plain(saved)}

    return await _run("remember", work, write=True)


async def forget(
    memory_id: Annotated[str, Field(min_length=1, max_length=64,
                                    description="From investor_context.")],
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.chat import learnings

        gone = learnings.drop(paths.learnings, memory_id)
        if gone is None:
            raise _Refused(f"No memory {memory_id}; read investor_context for ids.")
        # Its words, so `remember` can bring it back (API-10).
        return {"kind": "forgotten", "id": memory_id, "text": gone.text,
                "memory_kind": gone.kind,
                "next": "To undo: remember with this text."}

    return await _run("forget", work, write=True)


class ExitRule(BaseModel):
    """One kill criterion, as `journal.clean_rules` keeps it."""

    rule: Literal["below", "drawdown_cost", "drawdown_high", "weight_above",
                  "revenue_growth_below", "gross_margin_below",
                  "operating_margin_below", "ceo_change", "guidance_cut",
                  "dividend_cut", "thesis"] = Field(description=(
        "below: a closing price; drawdown_cost: % loss from their own cost; "
        "drawdown_high: % fall from the 52-week high; weight_above: % of the "
        "portfolio; revenue_growth_below / gross_margin_below / "
        "operating_margin_below: a % the quarter's figure falls under; "
        "ceo_change / guidance_cut / dividend_cut: an event, no level; "
        "thesis: the `pillars` the business must keep, read every day "
        "against its filings and business news (noise, watch or damaged), "
        "met when a fact damages one or the same worry comes back within "
        "30 days."))
    level: float | None = Field(None, description="The price or percent; "
                                                  "none for an event.")
    quarters: int | None = Field(None, ge=1, le=4, description=(
        "Fundamental rules only: quarters running the figure must stay under."))
    pillars: list[Annotated[str, Field(min_length=3, max_length=160)]] | None = Field(
        None, min_length=1, max_length=3, description=(
            "Thesis rule only: one to three facts about the business a news "
            "item could contradict, e.g. 'hyperscalers keep raising AI "
            "capex', not a price or a feeling."))


async def set_kill_criteria(
    ticker: Ticker,
    rules: Annotated[list[ExitRule], Field(min_length=1, max_length=10)],
    thesis: Annotated[str, Field(
        max_length=300,
        description="Why they hold it, in their words; kept on each rule.")] = "",
) -> CallToolResult:
    """The person's exit rules for one holding, into the decision journal the
    morning card checks them against — the chat's `set_criteria`. A live rule
    on the same measure is retired and linked to the one replacing it."""
    def work(paths: UserPaths) -> dict:
        from stocks.chat import journal

        asked = [r.model_dump(exclude_none=True) for r in rules]
        written = journal.add_criteria(paths.journal, _symbol(ticker), asked,
                                       date.today(), thesis)
        if not written:
            raise _Refused(
                "No rule was usable: a price level must be above zero, a "
                "percent under 100, an event rule takes no level, and a "
                "thesis rule needs its pillars.")
        return {"kind": "criteria", "written": [e.as_dict() for e in written],
                "dropped": len(asked) - len(written)}

    return await _run("set_kill_criteria", work, write=True)


async def retire_kill_criterion(
    criterion_id: Annotated[str, Field(
        min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$",
        description="A live rule's id, from decision_journal.")],
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.chat import journal

        done = journal.retire(paths.journal, criterion_id)
        if done is None:
            raise _Refused("No live rule by that id.")
        return {"kind": "criterion_retired", **done.as_dict()}

    return await _run("retire_kill_criterion", work, write=True)


class HoldingRules(BaseModel):
    """One holding's rules in a batch, as set_kill_criteria takes them."""

    ticker: Ticker
    rules: Annotated[list[ExitRule], Field(min_length=1, max_length=10)]
    thesis: Annotated[str, Field(max_length=300)] = ""


async def set_kill_criteria_batch(
    holdings: Annotated[list[HoldingRules], Field(min_length=1, max_length=60)],
) -> CallToolResult:
    """`set_kill_criteria` for many holdings in one call and one write
    (`journal.add_criteria_many`)."""
    def work(paths: UserPaths) -> dict:
        from stocks.chat import journal

        codes = [_symbol(h.ticker) for h in holdings]
        twice = sorted({c for c in codes if codes.count(c) > 1})
        if twice:
            raise _Refused("Each ticker once per batch; repeated: "
                           + ", ".join(twice) + ".")
        asked = [[r.model_dump(exclude_none=True) for r in h.rules] for h in holdings]
        done = journal.add_criteria_many(
            paths.journal,
            [(c, a, h.thesis) for c, a, h in zip(codes, asked, holdings, strict=True)],
            date.today())
        if not any(done):
            raise _Refused("No rule was usable in any holding.")
        return {"kind": "criteria_batch",
                "written": {c: [journal.rule_row(e) for e in w]
                            for c, w in zip(codes, done, strict=True) if w},
                "refused": [c for c, w in zip(codes, done, strict=True) if not w],
                "dropped": sum(len(a) for a in asked) - sum(len(w) for w in done)}

    return await _run("set_kill_criteria_batch", work, write=True)


class BuyRule(BaseModel):
    """One buy zone, as `journal.clean_rules` keeps it."""

    rule: Literal["buy_below", "buy_drawdown_high", "buy_revenue_growth_above",
                  "buy_gross_margin_above", "buy_operating_margin_above",
                  "buy_pe_fwd_below"] = Field(description=(
        "buy_below: a closing price; buy_drawdown_high: % fall from the "
        "52-week high (both can repeat: one rule per tranche, up to 5 "
        "levels, each met on its own); buy_revenue_growth_above / "
        "buy_gross_margin_above / buy_operating_margin_above: a % the "
        "quarter's figure reaches; "
        "buy_pe_fwd_below: a forward P/E, read daily."))
    level: float = Field(description="The price, percent or P/E.")
    quarters: int | None = Field(None, ge=1, le=4, description=(
        "Fundamental rules only: quarters running the figure must stay over."))


async def set_entry_criteria(
    ticker: Ticker,
    rules: Annotated[list[BuyRule], Field(min_length=1, max_length=6)],
    thesis: Annotated[str, Field(
        max_length=300,
        description="Why they would buy it, in their words; kept on each rule.")] = "",
) -> CallToolResult:
    """The person's buy zones for one name, held or not, into the decision
    journal the morning card checks them against. The name is followed too:
    its closes are only fetched for the watchlist and the book. A staged
    entry is several buy_below (or buy_drawdown_high) rules, one per
    tranche; the call replaces every live rule of the measures it carries,
    so send the whole ladder each time."""
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import watchlist_edit
        from stocks.chat import journal

        code = _symbol(ticker)
        asked = [r.model_dump(exclude_none=True) for r in rules]
        written = journal.add_criteria(paths.journal, code, asked,
                                       date.today(), thesis)
        if not written:
            raise _Refused("No rule was usable: a price level must be above "
                           "zero, a percent under 100 and a P/E up to 500.")
        watchlist_edit.add(paths, watchlist_edit.NewEntry(ticker=code), Response())
        return {"kind": "entry_criteria",
                "written": [journal.rule_row(e) for e in written],
                "dropped": len(asked) - len(written)}

    return await _run("set_entry_criteria", work, write=True)


async def send_test_push() -> CallToolResult:
    """One test notification to every device the account switched on."""
    def work(paths: UserPaths) -> dict:
        from stocks.i18n import translate
        from stocks.notify import webpush

        if not webpush.configured():
            raise _Refused("Notifications are not set up on this server.")
        devices = webpush.devices(paths.push)
        if not devices:
            raise _Refused("No device has notifications switched on: the "
                           "person turns them on in Settings > Notifications.")
        lang = str(accounts.load_prefs(paths.prefs).get("language")
                   or webpush.lang_of(paths.push) or "en")
        took = webpush.send_all(paths.push, {
            "title": translate("notify.push_test_title", lang),
            "body": translate("notify.push_test_body", lang),
            "url": "/profile?tab=notify",
            "tag": "test",
        }, topic="test")
        return {"kind": "push_test", "devices": devices, "took": took}

    return await _run("send_test_push", work, write=True)


async def set_preferences(
    currency: Annotated[str | None, Field(description="Base currency, e.g. EUR.")] = None,
    language: Annotated[str | None, Field(description="en or es.")] = None,
    tax_residence: Annotated[str | None, Field(
        description="Country code whose tax rules apply, e.g. ES; auto follows "
                    "the browser.")] = None,
    tax_filing_status: str | None = None,
    tax_other_income: Annotated[float | None, Field(ge=0)] = None,
    tax_niit: bool | None = None,
    tax_church_rate: Annotated[float | None, Field(ge=0, le=1)] = None,
    tax_subnational_rate: Annotated[float | None, Field(ge=0, le=1)] = None,
    notify_briefing: Annotated[bool | None, Field(
        description="The AI daily summary, the one scheduled push a day.")] = None,
    notify_alerts: bool | None = None,
    theme: Annotated[Literal["dark", "light", "system"] | None, Field(
        description="The app's colours; system follows the device. Dark is "
                    "the default.")] = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import prefs

        given: dict[str, Any] = {
            "currency": currency, "language": language,
            "tax_residence": tax_residence, "tax_filing_status": tax_filing_status,
            "tax_other_income": tax_other_income, "tax_niit": tax_niit,
            "tax_church_rate": tax_church_rate,
            "tax_subnational_rate": tax_subnational_rate,
            "notify_briefing": notify_briefing, "notify_alerts": notify_alerts,
            "theme": theme,
        }
        patch = prefs.PrefsPatch.model_validate(
            {k: v for k, v in given.items() if v is not None}
        )
        return {"kind": "preferences", **_plain(prefs.update(paths, patch))}

    return await _run("set_preferences", work, write=True)


async def set_plan(
    targets: Annotated[dict[str, float] | None, Field(
        description="Percent of the book per bucket — stocks, equity_funds, "
                    "bonds, cash (money market), crypto — adding up to 100.")] = None,
    band_pp: Annotated[float, Field(gt=0, le=50, description=(
        "Drift allowed either side of each target, in points."))] = 5.0,
    max_position_pct: Annotated[float | None, Field(gt=0, le=100)] = None,
    max_sector_pct: Annotated[float | None, Field(gt=0, le=100)] = None,
    max_speculative_pct: Annotated[float | None, Field(gt=0, le=100)] = None,
    contribution_amount: Annotated[float | None, Field(gt=0, description=(
        "Each contribution, in the account's reporting currency."))] = None,
    contribution_every: Annotated[str, Field(
        description="monthly or quarterly.")] = "monthly",
    contribution_day: Annotated[int, Field(ge=1, le=28)] = 1,
    reserve_min_pct: Annotated[float | None, Field(ge=0, le=100)] = None,
    reserve_max_pct: Annotated[float | None, Field(ge=0, le=100)] = None,
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import prefs
        from stocks.portfolio.plan import PREFS_KEY

        body = prefs.PlanWrite.model_validate({
            "mix": {"targets": targets, "band_pp": band_pp} if targets else None,
            "limits": {"max_position_pct": max_position_pct,
                       "max_sector_pct": max_sector_pct,
                       "max_speculative_pct": max_speculative_pct},
            "contribution": {"amount": contribution_amount,
                             "every": contribution_every,
                             "day": contribution_day}
            if contribution_amount else None,
            "reserve": {"min_pct": reserve_min_pct, "max_pct": reserve_max_pct}
            if reserve_min_pct is not None or reserve_max_pct is not None else None,
        })
        if body == prefs.PlanWrite():
            raise _Refused("Name at least one part of the plan.")
        before = accounts.load_prefs(paths.prefs).get(PREFS_KEY)
        accounts.update_prefs(paths.prefs, {PREFS_KEY: {**body.model_dump(),
                                                        "set": True}})
        # Written whole, so the plan it replaced comes back with it (API-10).
        return {"kind": "plan", **body.model_dump(), "replaced": before}

    return await _run("set_plan", work, write=True)


class ChecklistLine(BaseModel):
    """One line of the entry checklist (`portfolio.entry.RULES`)."""

    rule: Literal["revenue_growth_min", "op_margin_min", "fcf_yield_min",
                  "roic_min", "pe_fwd_max", "net_debt_ebitda_max",
                  "dilution_max", "dividend_yield_min", "weight_max"]
    level: float = Field(description=(
        "A percent for the *_min lines, dilution_max and weight_max (15 for "
        "15 %); a multiple for pe_fwd_max and net_debt_ebitda_max."))


async def set_entry_checklist(
    rules: Annotated[list[ChecklistLine], Field(max_length=9)],
    note: Annotated[str, Field(max_length=600, description=(
        "Buying principles in their words, read by the assistant, never "
        "measured."))] = "",
) -> CallToolResult:
    def work(paths: UserPaths) -> dict:
        from stocks.api.routes import prefs

        body = prefs.EntryWrite.model_validate(
            {"rules": [r.model_dump() for r in rules], "note": note})
        return {"kind": "entry_checklist",
                **_plain(prefs.save_entry_criteria(paths, body))}

    return await _run("set_entry_checklist", work, write=True)


# ------------------------------------------------------------------ catalog


@dataclass(frozen=True)
class Spec:
    fn: Callable[..., Awaitable[CallToolResult]]
    title: str
    description: str
    view: bool = False
    # Listed and run only for a token granted `store.WRITE_SCOPE`.
    write: bool = False
    destructive: bool = False
    # Spends the account's model allowance (`SPENDS`).
    spends: bool = False
    # Sends the person's words to the operator (`SENDS`).
    sends: bool = False

    @property
    def name(self) -> str:
        return self.fn.__name__  # ty: ignore[missing-attribute]

    def kwargs(self) -> dict[str, Any]:
        if self.spends:
            annotations = SPENDS
        elif self.sends:
            annotations = SENDS
        elif not self.write:
            annotations = READ_ONLY
        else:
            annotations = DESTROYS if self.destructive else WRITES
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "annotations": annotations,
        }


TOOLS: tuple[Spec, ...] = (
    Spec(portfolio_overview, "Portfolio overview",
         "Totals for the whole portfolio (value, cost, profit) and the largest "
         f"{OVERVIEW_POSITIONS} holdings with weight and today's move. Start here.",
         view=True),
    Spec(investor_context, "Investor profile and memories",
         "Who the portfolio belongs to: their investor profile (risk, horizon, "
         "knowledge level, focus, constraints, notes; `set` false means nobody "
         "filled it in) and what they told the MyBrainStock assistant to "
         "remember — goals, preferences, decisions, constraints, and `routine` "
         "items they asked "
         "to see daily. Context to frame advice by, never a source of figures. "
         "Read it before advising."),
    Spec(entry_criteria_status, "Buy rules status",
         "Every live buy rule (a buy zone per name: price, fall from the "
         "high, a quarter's growth or margin, forward P/E) with whether it "
         "was met, and the checklist every buy or add is held to. Check a "
         "suggested buy or add against both and say which lines it breaks."),
    Spec(decision_journal, "Decision journal",
         "Every move the MyBrainStock app proposed to this person and showed "
         "them — daily-card lines (fired alerts, loss harvesting, trims, "
         "rebalances), Review-page sells/trims/adds/buys, alert and watchlist "
         "changes offered in its chat — with the figures it was made on, the "
         "reasons, linked follow-ups, and what became of it (open, followed, "
         "declined, lapsed). The app's proposals, not the person's own "
         "reasons for past trades; never ask them for those."),
    Spec(kill_criteria_status, "Exit rules status",
         "Every live exit rule (kill criterion) by holding — price, drawdown, "
         "weight, fundamentals, events, thesis — with when it was last "
         "checked, its last value or watch notes, those met, and the holdings "
         "with no rule or no thesis rule. Start here before drafting rules."),
    Spec(ticker_news, "Ticker news and filings",
         "A company's recent business news as the exit rules read it: its "
         "8-K filings (the results release's own text on earnings) and "
         "headlines since a date, newest first, each cut to the part about "
         "the business. 8-Ks exist for US filers only."),
    Spec(check_thesis, "Try a thesis",
         "Dry run of a thesis rule: read the last days of a company's filings "
         "and news through the same sieve and judge the daily check uses, "
         "and show what it would show the model, each pillar's verdict "
         "(watch or damaged, with the quote) and whether the rule would be "
         "met. Writes nothing; spends one judgement of the person's free "
         "allowance. Use it to test pillars before set_kill_criteria.", spends=True),
    Spec(daily_brief, "Today's briefing",
         "This morning's card (headline, bullets, focus tickers, the book "
         "against the index, news, insiders, comparisons) and the Today "
         "page's market read, as stored; never generates one. Comparisons "
         "set the book against indexes with the same money, from the book's "
         "first day and over shorter spans."),
    Spec(push_history, "Notifications sent",
         "The last notifications pushed to the person's devices, newest "
         "first: topic, title, text, link, and how many devices took it."),
    Spec(list_skills, "Analysis frameworks",
         "The frameworks the MyBrainStock assistant analyses with: lenses (value, "
         "dividend, earnings review, bear case, tax…) and industry playbooks "
         "(semiconductors, banks, biotech…). Method, not data."),
    Spec(read_skill, "Read a framework",
         "One framework's full text by id. Read the one that fits before "
         "analysing a company or answering a tax or earnings question; "
         "ticker_details names the company's own under `skill`."),
    Spec(app_help, "How MyBrainStock works",
         "Search the app's own documentation: how returns, tax, imports, "
         "alerts and each screen work, with a link to the screen. Read it "
         "before explaining what the app does or why a figure is what it is."),
    Spec(list_positions, "All positions",
         "Every holding: shares, cost, value, profit, weight and day move, "
         "largest first."),
    Spec(portfolio_performance, "Performance",
         "Returns over a window — time-weighted (TWR, the selection) and "
         "money-weighted (IRR, the money) — with volatility, drawdown and the "
         "daily value versus capital paid in.",
         view=True),
    Spec(list_transactions, "Transactions",
         "The ledger as stored, newest first, each row with its id: buys, "
         "sells, dividends, fees, transfers. Narrow by ticker, broker, action "
         "and dates; page with limit and offset."),
    Spec(income_report, "Dividends and fees",
         "Dividends received per year (gross, withheld, net) with the forward "
         "estimate, and what brokers charged in commission and spread."),
    Spec(risk_metrics, "Risk",
         "Volatility, maximum drawdown, one-day VaR, betas, concentration, "
         "allocation by sector/country/currency, correlation between the "
         "largest holdings, and `versus`: the book's money against the same "
         "money put into each benchmark."),
    Spec(portfolio_breakdown, "Portfolio breakdown",
         "One deeper cut of the book: attribution (a window's change split "
         "into contributions, price, currency, dividends and fees), monthly "
         "(month-end value, invested, returns), projection (a percentile fan "
         "`years` out with contributions), or unbooked_dividends (payments "
         "the shares earned that the ledger never recorded)."),
    Spec(tax_report, "Tax report",
         "Realized gains and losses per tax year under the account's own "
         "jurisdiction and share-matching rule, with each sale."),
    Spec(get_quotes, "Quotes",
         f"Current price and day move for up to {QUOTES_MAX} tickers."),
    Spec(ticker_details, "Ticker details",
         "One ticker: quote, valuation and quality metrics, short selling (US "
         "short interest, EU disclosed net shorts), and the account's own "
         "position and trades in it."),
    Spec(ticker_research, "Ticker research",
         "One section of a ticker's research page: peers (rivals plus a "
         "side-by-side KPI table), valuation (P/E against its own history), "
         "dcf, moat, analysts, insiders, financials (reported and consensus), "
         "fund (what an ETF holds), crypto (coin stats), or compare (total "
         "return against indices or chosen tickers over `span`)."),
    Spec(ticker_trend, "Ticker trend",
         "One ticker's trend from daily prices: price against its 200-day "
         "average and that average's slope (state up/down/mixed), 12-1 "
         "momentum, distance from the 52-week high, and return minus its home "
         "index's over 6 and 12 months. Fractions; null when history is "
         "short. A timing and risk overlay, never a reason to buy on its own."),
    Spec(search_tickers, "Search tickers",
         "Find a ticker by symbol or company name, the account's own first."),
    Spec(get_watchlist, "Watchlist",
         "The tickers the account follows, with tags and any shares held."),
    Spec(upcoming_earnings, "Calendar",
         "Coming earnings dates, ex-dividend dates, tax deadlines and central "
         "bank decisions for the account's tickers."),
    Spec(check_book, "Check the book",
         "Mistakes in the ledger, each with the edit that fixes it: shares "
         "that moved broker but read as a sale and a new buy (often under a "
         "different ticker), one company under two labels, a trade imported "
         "twice, a sale of shares that never arrived, sales an import left out "
         "that the book can carry now, statements worth uploading again. "
         "Fix one with apply_fix."),
    Spec(change_history, "Edit history",
         "Hand edits to the ledger, newest first, with where each came from "
         "(app, chat, mcp) and the rows it touched. Undoable by id."),
    Spec(simulate_sale, "Simulate a sale",
         "What selling some or all of a holding today would realize and add "
         "to this tax year's bill, under the account's own tax rules."),
    Spec(harvest_losses, "Tax-loss harvesting",
         "The holdings at a loss whose sale today would cut this tax year's "
         "bill, how much each saves, and the repurchase rule that would defer "
         "it, under the account's own tax rules. Nothing is sold."),
    Spec(rebalance_position, "Rebalance a holding",
         "The trade that takes one holding to a target weight of the book, "
         "and the tax a sale would add this year. Nothing is traded."),
    Spec(get_preferences, "Preferences",
         "Base currency, language, tax residence and filing details, and "
         "which notifications are on."),
    Spec(get_alerts, "Alerts",
         "One followed ticker's alert rules."),
    Spec(missing_splits, "Missing splits",
         "Stock splits the ledger lacks for current holdings, priced against "
         "the market's corporate-actions history. Slow: one lookup per holding."),
    Spec(send_feedback, "Send feedback to MyBrainStock",
         "Send the people who run MyBrainStock a bug report or an idea from "
         "this person: a wrong figure, a tool that failed, something it "
         "cannot do yet. Only when they ask to, or agree when you offer: "
         "show them the text first, in their words, and add none of their "
         "figures they did not write. For a figure in their own book, try "
         "check_book first. Their reply, if any, shows in the app.",
         sends=True),
    # ---- edits, only with the write scope
    Spec(add_transactions, "Add transactions",
         f"Add up to {ADD_MAX} rows typed in by hand. Preview first: without "
         "plan_token nothing is written.", write=True),
    Spec(edit_transaction, "Edit a transaction",
         "Change fields of one row by id. Preview first: without plan_token "
         "nothing is written.", write=True, destructive=True),
    Spec(delete_transactions, "Delete transactions",
         "Delete rows by id. Preview first: without plan_token nothing is "
         "written.", write=True, destructive=True),
    Spec(rename_security, "Rename a security",
         "Book rows under another label — the fix when two brokers spelled "
         "one company differently (an ISIN vs GRF.MC). Preview first.",
         write=True, destructive=True),
    Spec(record_transfer, "Record a transfer",
         "Turn a sale at one broker and a buy at another into one move of "
         "shares, so no gain is realized and the cost basis carries over. "
         "Preview first.", write=True, destructive=True),
    Spec(record_fund_switch, "Record a fund switch",
         "Mark a fund redemption and the subscription its money went into as "
         "one traspaso: under Spain's tax rules no gain is booked and the new "
         "fund keeps the old one's cost and dates. Funds at NAV only, within "
         "2% of the money. Preview first.", write=True, destructive=True),
    Spec(apply_fix, "Apply a fix",
         "Apply the edit check_book proposed for one finding, by its key. "
         "Preview first.", write=True, destructive=True),
    Spec(edit_book, "Edit the book",
         "Any combination of row edits as one undoable change, for what the "
         "other tools cannot say. Preview first.", write=True, destructive=True),
    Spec(undo_change, "Undo an edit",
         "Put back the rows one edit changed. Preview first: without "
         "plan_token nothing is written.",
         write=True, destructive=True),
    Spec(import_book, "Import a whole book",
         f"Send a person's whole transaction history (up to {BOOK_MAX} rows) "
         "as one import: checked, deduplicated against the book and "
         "undoable as a batch. Only send what the person gave you: never "
         "invent a trade, price, date or fee, and ask once if something is "
         "missing. One row per trade: ISO date, ticker as listed, positive "
         "quantity and price, 3-letter currency, broker named once. Preview "
         "first: without plan_token nothing is written; show the person "
         "the counts and first rows, and apply with the returned "
         "plan_token only after they say yes. undo_last_import reverses "
         "the batch.", write=True),
    Spec(undo_last_import, "Undo the last import",
         "Delete exactly the rows the last statement import added. Preview "
         "first: without plan_token nothing is written.", write=True, destructive=True),
    Spec(apply_splits, "Apply splits",
         "Write the splits missing_splits reported, named by ticker and date. "
         "Preview first: without plan_token nothing is written.",
         write=True, destructive=True),
    Spec(follow_ticker, "Follow a ticker",
         "Add a ticker to the watchlist, or set its favorite flag and tags.",
         write=True),
    Spec(unfollow_ticker, "Unfollow a ticker",
         "Remove a ticker from the watchlist, with its tags and alerts.",
         write=True, destructive=True),
    Spec(set_alerts, "Set alerts",
         "Replace a followed ticker's alert rules with this set. Read "
         "get_alerts first to keep the ones not being changed.",
         write=True, destructive=True),
    Spec(remember, "Remember",
         "Save something the person wants the MyBrainStock assistant to keep in "
         "mind; a routine is shown in their daily briefing.", write=True),
    Spec(forget, "Forget",
         "Delete one saved memory by its id from investor_context.",
         write=True, destructive=True),
    Spec(set_kill_criteria, "Set exit rules",
         "Write the person's kill criteria for one holding — a price, a "
         "drawdown, a weight, a quarter's margin or growth, an event, or a "
         "thesis (pillars the business must keep, read daily against its "
         "news) — which the morning card then checks. Replaces a live rule on "
         "the same measure. They are the person's rules, not yours: show the "
         "draft and write it only once they agree.", write=True),
    Spec(set_kill_criteria_batch, "Set exit rules for many holdings",
         "set_kill_criteria for up to 60 holdings in one call, each with its "
         "own rules and thesis. Same rules apply: show the whole draft and "
         "write it only once the person agrees.", write=True),
    Spec(set_entry_criteria, "Set buy rules",
         "Write the person's buy zones for one name, held or not — a price, a "
         "fall from the high, a quarter's growth or margin, a forward P/E — "
         "which the morning card then checks; the name is followed too. "
         "Replaces a live rule on the same measure. Their rules, not yours: "
         "show the draft and write it only once they agree.", write=True),
    Spec(retire_kill_criterion, "Retire a rule",
         "Take down one live exit or buy rule by its id from "
         "decision_journal; the journal keeps it as retired.",
         write=True, destructive=True),
    Spec(send_test_push, "Send a test notification",
         "Push one test notification to every device the person switched "
         "notifications on for, and say how many took it.", write=True),
    Spec(set_preferences, "Set preferences",
         "Change base currency, language, tax residence and filing details, "
         "or notifications. Only the fields given change.", write=True),
    Spec(set_plan, "Set the plan",
         "Replace the person's investor plan — target mix by asset type, caps "
         "on one name, one sector and the speculative names, a contribution "
         "schedule and a cash reserve — which Review and the morning card hold "
         "the book to. Written whole: parts left out are cleared. Their plan, "
         "not yours: show the draft and write it only once they agree.",
         write=True, destructive=True),
    Spec(set_entry_checklist, "Set the entry checklist",
         "Replace the checklist every buy or add is held to — minimum growth, "
         "margin, FCF yield, ROIC or dividend, maximum forward P/E, leverage, "
         "dilution or weight — and a note of principles. Review and the "
         "assistant warn when a buy breaks a line, never block it. Written "
         "whole; none clears it. Show the draft first.",
         write=True, destructive=True),
)

WRITE_NAMES = frozenset(spec.name for spec in TOOLS if spec.write)
