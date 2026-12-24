"""Sector cohorts: who a company is actually comparable to, and who wins.

Market-wide, so these two take no account — same shape as `/quotes` and
`/comparables`. A client that wants to mark the rows it already holds joins
them against `/portfolio/positions` itself; putting an account on a cohort
every reader shares would make a shared file look personal.

The written verdict under the podium is one write here: a generated answer
with a per-account daily budget. `GET …/verdict` serves what is stored (or the
computed stand-in) and never spends; `POST …/verdict` writes one.

The other is the live rescan. `POST …/rescan` starts one sector's scan in a
background thread and answers at once; `GET …/rescan` is what a client polls
until it lands.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from stocks import accounts, cpu_hold, loaders, obs, userstore
from stocks.analysis import review as engine
from stocks.analysis import sector_funds as funds_catalog
from stocks.analysis import sectors as sector_scan
from stocks.analysis.fundamentals import comp_medals, comp_scores
from stocks.analysis.screener import DEFAULT_COLUMNS, LOWER_IS_BETTER, METRIC_ORDER
from stocks.analysis.sectors import SECTORS
from stocks.analysis.sentiment import SECTOR_ETFS
from stocks.analysis.technicals import TECH_METRIC_ORDER
from stocks.api.deps import Account, Base, VerdictWrite, Writer, reporting_currency
from stocks.api.security import Who
from stocks.data import fetch
from stocks.jsonsafe import num as _num
from stocks.schemas import (
    CohortJudged,
    CohortRow,
    FundHoldingLine,
    FundReturn,
    NotAdded,
    PodiumInFund,
    SectorCohort,
    SectorFund,
    SectorFundReturns,
    SectorFunds,
    Sectors,
    SectorSummary,
)
from stocks.views import review
from stocks.views import sector_funds as fund_returns

router = APIRouter(tags=["sector"])

# The page's own default: rank on return on invested capital, best first. A
# cohort ordered by nothing in particular reads as a list of tickers.
_DEFAULT_SORT = "roic"


def _judged(metrics: dict) -> CohortJudged:
    """The Review page's outside-name read of one stored row.

    Pure arithmetic over the scan's own `compute_metrics` row, so the map costs
    no request: the page still reads tonight's scan and nothing else. Judged as
    a new buy whether or not the reader holds it — the cohort is the same for
    every reader, and a held name's verdict depends on its weight, which is the
    Review page's to draw.
    """
    verdict = engine.judge_candidate(metrics, kind="stock")
    return CohortJudged(
        verdict=verdict.verdict,
        reasons=list(verdict.reasons),
        quality=_num(verdict.quality),
        cheapness=_num(verdict.cheapness),
        metrics={key: _num(value) for key, value in verdict.metrics.items()},
    )


#: Dollar market caps the size filter splits the table at: under $2B small,
#: under $10B mid, the rest large (the usual small/mid/large cut-offs).
SIZE_BANDS: tuple[tuple[float, str], ...] = ((2e9, "small"), (10e9, "mid"))


def size_band(metrics: dict) -> str | None:
    """small | mid | large off the dollar cap; None when it is unknown.

    A scan from before `market_cap_usd` existed has only the listing-currency
    cap, which reads as dollars only for a dollar listing — a Tokyo cap in yen
    would file every Japanese company as large.
    """
    cap = _num(metrics.get("market_cap_usd"))
    if cap is None and str(metrics.get("currency") or "") == "USD":
        cap = _num(metrics.get("market_cap"))
    if cap is None or cap <= 0:
        return None
    return next((band for limit, band in SIZE_BANDS if cap < limit), "large")


def _filed(symbol: str) -> str | None:
    """The sector Yahoo files `symbol` under. The profile memo first; a new
    process can have the metrics (restored from the bucket) and no profile yet,
    and a bank must not read as "no figures" for that."""
    if known := review.profile(symbol)["sector"]:
        return known
    with obs.swallow("sector.added_profile"):
        return str(fetch.info(symbol).get("sector") or "") or None
    return None


def _with_added(
    scan: sector_scan.SectorScan, asked: list[str]
) -> tuple[sector_scan.SectorScan, set[str], list[NotAdded]]:
    """The scan with the names a reader asked for ranked in it, for that answer
    only: which joined, and why the others did not.

    The cohort is an ETF's basket plus proposed peers, so a bank the app itself
    rates above the podium can be missing from it. A name filed under another
    sector is refused, as `validate_symbols` refuses a model's: it would rank
    against companies it does not compete with. Scores and podium are worked
    out again over everyone, or "best of the cohort" would not hold for the
    names just added; the technical ranking stays the scan's.
    """
    present = {str(m.get("ticker") or "").upper() for m in scan.metrics}
    wanted = [symbol for symbol in asked if symbol not in present]
    facts, late = review.gather(wanted)
    joined: list[dict] = []
    left: list[NotAdded] = []
    for symbol in wanted:
        kind, metrics = facts.get(symbol, (None, None))
        filed = _filed(symbol) if metrics else None
        if symbol in late:
            left.append(NotAdded(ticker=symbol, reason="late"))
        elif not metrics or kind not in (None, "stock") or not filed:
            left.append(NotAdded(ticker=symbol, reason="unknown"))
        elif filed != scan.sector:
            left.append(NotAdded(ticker=symbol, reason="sector", sector=filed))
        else:
            joined.append({**metrics, "ticker": symbol})
    if not joined:
        return scan, set(), left
    names = {str(m["ticker"]) for m in joined}
    metrics = (*scan.metrics, *sector_scan.with_cap_usd(joined))
    obs.event("sector.added", sector=scan.sector, symbols=",".join(sorted(names)))
    return replace(
        scan,
        metrics=metrics,
        scores=comp_scores(list(metrics)),
        podium=tuple(comp_medals(list(metrics))),
        growth_metrics=tuple(
            m for m in scan.growth_metrics
            if str(m.get("ticker") or "").upper() not in names
        ),
    ), names, left


def _resolve(name: str) -> str:
    """The canonical spelling of a sector, or 404.

    Matched case-insensitively because a sector arrives in a URL, where nobody
    types "Consumer Defensive" with the capitals intact — but it is resolved to
    the catalog's own spelling before anything reads it, since that spelling is
    what `info["sector"]` joins on.
    """
    for sector in SECTORS:
        if sector.casefold() == name.casefold():
            return sector
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown sector: {name}"
    )


# ------------------------------------------------------------ the live rescan
# One sector rebuilt on demand, held in this process beside the nightly file.
#
# In memory and not merged into `sector_scan.json`: the stored file is the
# nightly job's, it is mirrored to the bucket, and a reader's click should not
# be what publishes a cohort to every other instance. A live scan wins only
# while it is at least as new as the stored one — the next nightly run
# supersedes it without anybody having to evict it.
_live: dict[str, sector_scan.SectorScan] = {}
_jobs: dict[str, RescanStatus] = {}
_jobs_lock = threading.Lock()

# A rescan is one sector's cohort at five Yahoo requests a company — about a
# minute, and exactly the burst that got this project throttled from a
# datacenter IP once. A handful an hour per account is a reader checking, not
# a loop. Keyed apart from the chat budget: spending one must not starve the
# other.
RESCAN_MAX = 4
RESCAN_WINDOW_S = 3600


def _scans() -> dict:
    """The stored nightly scans, with any fresher live rescan laid over them.

    ISO dates compare as strings, so "at least as new" needs no parsing. A tie
    goes to the live scan: the nightly job runs before the day starts, so a
    rescan dated the same day was fetched after it — and it carries the
    nightly cohort's own widened peers (see `_rescan`), so it is never the
    narrower of the two. Tomorrow's nightly file is dated later and wins.
    """
    stored = dict(loaders.sector_scans())
    for name, scan in list(_live.items()):
        kept = stored.get(name)
        if kept is None or not kept.tickers or scan.as_of >= kept.as_of:
            stored[name] = scan
    return stored


@router.get("/sectors", response_model=Sectors, summary="Every sector, scanned or not")
def sectors() -> Sectors:
    """All eleven, including the ones the nightly scan has not reached.

    A sector with no scan comes back with `as_of: null` and an empty cohort
    rather than being left out: "not scanned yet" and "does not exist" are
    different answers, and a picker built from this list has to offer both.
    """
    scans = _scans()
    return Sectors(
        sectors=[
            SectorSummary(
                sector=name,
                etf=SECTOR_ETFS.get(name, ""),
                as_of=scan.as_of if (scan := scans.get(name)) else None,
                cohort=len(scan.tickers) if scan else 0,
                podium=list(scan.podium) if scan else [],
                tech_podium=list(scan.tech_podium) if scan else [],
            )
            for name in SECTORS
        ]
    )


@router.get(
    "/sectors/{sector}",
    response_model=SectorCohort,
    summary="One sector's cohort, ranked",
)
def cohort(
    sector: str,
    sort: Annotated[
        str, Query(description=f"Metric to rank by; default {_DEFAULT_SORT}.")
    ] = _DEFAULT_SORT,
    ascending: Annotated[
        bool | None,
        Query(
            description=(
                "Sort direction. Left out, it follows `lower_is_better` for the "
                "metric, so the most attractive row is always first."
            )
        ),
    ] = None,
    add: Annotated[
        str,
        Query(
            max_length=400,
            description=(
                "Comma-separated tickers of this sector to rank with the cohort, "
                f"at most {review.MAX_ADDED}. Nothing is written."
            ),
        ),
    ] = "",
) -> SectorCohort:
    """The cohort with its raw numbers, ordered, plus what a table needs to
    redraw it without asking again — the metric keys, the default columns and
    which metrics read better small.

    Numbers only. The labels are localized and come from `/i18n/{lang}` under
    `kpi.<key>.label`, which is where the pages read them too, so this endpoint
    never has to know what language anyone is in.
    """
    name = _resolve(sector)
    if sort not in METRIC_ORDER:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"unknown metric: {sort}",
        )
    try:
        asked = review.parse_tickers(add, review.MAX_ADDED, "tickers in add")
    except review.BadTickers as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    descending = not (ascending if ascending is not None else sort in LOWER_IS_BETTER)

    shell = SectorCohort(
        sector=name,
        etf=SECTOR_ETFS.get(name, ""),
        sort=sort,
        ascending=not descending,
        metric_keys=list(METRIC_ORDER),
        default_columns=[c for c in DEFAULT_COLUMNS if c in METRIC_ORDER],
        lower_is_better=sorted(LOWER_IS_BETTER & set(METRIC_ORDER)),
    )
    scan = _scans().get(name)
    if scan is None or not scan.tickers:
        return shell
    added: set[str] = set()
    if asked:
        scan, added, shell.not_added = _with_added(scan, asked)

    rows = [
        CohortRow(
            ticker=str(metrics.get("ticker") or "").upper(),
            currency=str(metrics.get("currency") or "").upper() or None,
            score=_num(scan.scores.get(str(metrics.get("ticker") or "").upper())),
            metrics={key: _num(metrics.get(key)) for key in METRIC_ORDER},
            judged=_judged(metrics),
            size=size_band(metrics),
            added=str(metrics.get("ticker") or "").upper() in added,
        )
        for metrics in scan.metrics
    ] + [
        # Beside the cohort, never in its scores: unranked on purpose.
        CohortRow(
            ticker=str(metrics.get("ticker") or "").upper(),
            currency=str(metrics.get("currency") or "").upper() or None,
            metrics={key: _num(metrics.get(key)) for key in METRIC_ORDER},
            judged=_judged(metrics),
            size=size_band(metrics),
            growth=True,
        )
        for metrics in scan.growth_metrics
    ]
    # A row with no value for the sort metric sinks to the bottom whichever way
    # the rest is going — same rule as `screener.rank`. Sorting it as zero would
    # put "we could not measure this" at the top of a cheapness ranking.
    def order(row: CohortRow) -> tuple[bool, float]:
        value = row.metrics.get(sort)
        return (value is None, -(value or 0.0) if descending else (value or 0.0))

    rows.sort(key=order)
    for place, row in enumerate(rows, start=1):
        row.rank = place
    # Names for the rows no local source knows, learned before the table asks
    # `/market/profiles` for them — which never fetches. One spark request for
    # the cohort; without it Taiwan's and Tokyo's rows were bare codes.
    loaders.listing_names([row.ticker for row in rows])

    tech_rows = [
        CohortRow(
            ticker=str(m.get("ticker") or "").upper(),
            score=_num(scan.tech_scores.get(str(m.get("ticker") or "").upper())),
            metrics={key: _num(m.get(key)) for key in TECH_METRIC_ORDER},
        )
        for m in scan.tech_metrics
    ]

    shell.as_of = scan.as_of
    shell.podium = list(scan.podium)
    shell.rows = rows
    shell.tech_podium = list(scan.tech_podium)
    shell.tech_rows = tech_rows
    return shell


# ------------------------------------------------------------- the funds


def _rounded(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


@router.get(
    "/sectors/{sector}/funds",
    response_model=SectorFunds,
    summary="The funds that buy the whole sector",
)
def funds(sector: str) -> SectorFunds:
    """The curated sector ETFs and mutual funds, read off tonight's stored
    profiles: cost, how much of each really is the sector, how concentrated it
    is, and how much of it is the cohort and podium this page ranks.

    Account-free like the cohort. Holdings are the ten lines Yahoo discloses,
    so every overlap is a floor and a podium name with a null weight is "not
    among its ten largest", never zero.
    """
    name = _resolve(sector)
    scan = _scans().get(name)
    cohort = tuple(scan.tickers) if scan else ()
    podium = tuple(scan.podium) if scan else ()
    names = loaders.listing_names(list(cohort)) if cohort else {}
    stored = loaders.sector_funds()
    facts = funds_catalog.sector_facts(name, stored, cohort, podium, names)
    return SectorFunds(
        sector=name,
        funds=[
            SectorFund(
                ticker=f.symbol,
                kind=f.kind,
                scope=f.scope,
                only=f.only,
                name=f.name,
                currency=f.currency,
                family=f.family,
                expense_ratio=_rounded(f.expense_ratio, 5),
                purity=round(f.purity, 4),
                lines=[
                    FundHoldingLine(
                        ticker=line.symbol,
                        name=line.name,
                        weight=round(line.weight, 4),
                        role=line.role,
                    )
                    for line in f.lines
                ],
                top3=round(f.top3, 4),
                top10=round(f.top10, 4),
                cohort_weight=round(f.cohort_weight, 4),
                podium=[
                    PodiumInFund(ticker=t, weight=_rounded(w))
                    for t, w in f.podium
                ],
                fetched=f.fetched,
            )
            for f in facts
        ],
    )


@router.get(
    "/sectors/{sector}/funds/returns",
    response_model=SectorFundReturns,
    summary="What the sector's funds did, in the reader's money",
)
def funds_returns(
    sector: str, account: Account, who: Who, base: Base = None
) -> SectorFundReturns:
    """Each curated fund's move from the book's first day and over the last
    twelve months, in the reader's currency, plus whether a switch between
    mutual funds is untaxed where the reader files.

    Apart from `/funds` because it is the reader's: their first day, their
    currency. A guest gets the twelve months only — the demo book's first day
    is nobody's.
    """
    name = _resolve(sector)
    ccy = reporting_currency(account, base)
    guest = who.kind == "guest"
    out = fund_returns.returns(name, account, ccy, own_book=not guest)
    return SectorFundReturns(
        sector=name,
        currency=ccy,
        since=out["since"],
        transfer_free=False if guest else fund_returns.transfer_free(account),
        returns=[FundReturn.model_validate(r) for r in out["returns"]],
    )


# ----------------------------------------------------------- the verdict


class SectorVerdict(BaseModel):
    """One sector's written read, or the computed stand-in for one.

    `written` is the whole distinction a client has to draw: True when a model
    wrote this against tonight's scan and it was checked figure by figure
    (`sector_ai.audit`), False when nothing was generated and this is what the
    podium cannot say for itself. The stand-in is always there, so a page never
    has to render "no verdict" as a hole.
    """

    sector: str
    as_of: str
    lang: str
    headline: str
    bullets: list[str]
    written: bool


def _held(db) -> tuple[str, ...]:
    """Open positions, for the "you already own this one" line. Offline:
    quantities need no FX, and an unreadable ledger holds nothing."""
    try:
        from stocks.portfolio.ledger import all_transactions
        from stocks.portfolio.positions import build

        positions, _ = build(all_transactions(db), to_base=lambda a, c, d: a)
        return tuple(p.ticker for p in positions)
    except Exception:
        return ()


def _answer(verdict, *, written: bool) -> SectorVerdict:
    return SectorVerdict(
        sector=verdict.sector,
        as_of=verdict.as_of,
        lang=verdict.lang,
        headline=verdict.headline,
        bullets=list(verdict.bullets),
        written=written,
    )


def _stored(paths, scan, lang: str):
    """The verdict already paid for, if it read this scan in this language.

    Keyed by (sector, the scan's date, language): re-opening a sector the same
    night is free, and a new nightly scan is what makes a read worth paying for
    again. Only a model's answer is ever stored — a stand-in is free to
    rebuild, and keeping one would block the upgrade to a real read once the
    allowance resets.
    """
    from stocks.chat import sector_ai

    raw = userstore.read(paths.verdicts).get(scan.sector)
    if not isinstance(raw, dict):
        return None
    verdict = sector_ai.Verdict.from_dict(raw)
    fresh = (verdict.sector, verdict.as_of, verdict.lang) == (
        scan.sector, scan.as_of, lang
    )
    return verdict if fresh and verdict.source == "llm" else None


def _scan_or_404(name: str):
    scan = _scans().get(name)
    if scan is None or not scan.tickers:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{name} has not been scanned yet",
        )
    return scan


def _lang(paths, asked: str | None) -> str:
    prefs = accounts.load_prefs(paths.prefs)
    return (asked or prefs.get("language") or "en").strip().lower()


@router.get(
    "/sectors/{sector}/verdict",
    response_model=SectorVerdict,
    summary="The written read under the podium, if one is stored",
)
def verdict(
    sector: str,
    paths: Account,
    lang: Annotated[str | None, Query(max_length=8)] = None,
) -> SectorVerdict:
    """The stored read when there is one for tonight's scan, else the stand-in.

    Spends nothing, ever: a GET that could charge the allowance would be a GET
    a prefetch could empty. Asking for one to be written is the POST.
    """
    from stocks.chat import sector_ai

    scan = _scan_or_404(_resolve(sector))
    code = _lang(paths, lang)
    stored = _stored(paths, scan, code)
    if stored is not None:
        return _answer(stored, written=True)
    facts = sector_ai.build_facts(scan, _held(paths.db))
    return _answer(sector_ai.computed(facts, code), written=False)


@router.post(
    "/sectors/{sector}/verdict",
    response_model=SectorVerdict,
    summary="Have the read written",
)
def write_verdict(
    sector: str,
    paths: VerdictWrite,
    lang: Annotated[str | None, Query(max_length=8)] = None,
) -> SectorVerdict:
    """Write the read for tonight's scan, spending one unit of the allowance.

    Answered in the request rather than queued: the generation is bounded by
    `sector_ai.TIMEOUT_S` (the daily card's budget), and a client already has
    a skeleton to hold the space for that long. A stored read for the same
    scan is returned without spending anything, so pressing twice costs once.

    When no model answers — no provider, allowance gone, every backend down —
    the stand-in comes back with `written: false` rather than an error: the
    reader asked for a read and gets the one that exists.
    """
    from stocks import userprefs
    from stocks.chat import engine, sector_ai

    scan = _scan_or_404(_resolve(sector))
    code = _lang(paths, lang)
    stored = _stored(paths, scan, code)
    if stored is not None:
        return _answer(stored, written=True)

    facts = sector_ai.build_facts(scan, _held(paths.db))
    prefs = accounts.load_prefs(paths.prefs)
    spent = False

    def spend(p: dict) -> bool:
        nonlocal spent
        ok = engine.spend_free_quota(p)
        spent = spent or ok
        return ok

    written = sector_ai.generate(prefs, facts, code, spend_free=spend)
    if spent:
        userprefs.save_prefs(prefs, paths.prefs)
    if written is None:
        return _answer(sector_ai.computed(facts, code), written=False)
    kept = userstore.read(paths.verdicts)
    kept[written.sector] = written.to_dict()
    userstore.write(paths.verdicts, kept)
    return _answer(written, written=True)


# ------------------------------------------------------------ the rescan


class RescanStatus(BaseModel):
    """Where one sector's live rescan stands.

    Shared across readers, like the cohort it rebuilds: two people pressing
    the button on the same sector get the same job, not two bursts of Yahoo.
    `idle` means nothing was asked since this process started — which is also
    what a poll landing on a fresh instance sees, and the client treats it as
    "finished, reload".
    """

    sector: str
    state: str = Field(description="idle | running | done | failed")
    started_at: str | None = None
    finished_at: str | None = None
    as_of: str | None = Field(
        default=None, description="The rebuilt cohort's date, once it landed."
    )
    cohort: int = Field(default=0, description="Companies the rescan scored.")
    reason: str | None = Field(
        default=None,
        description=(
            "Why a failed rescan failed: rate_limited | offline | no_data | "
            "error. The stored cohort still stands either way."
        ),
    )


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _why(exc: Exception) -> str:
    from urllib.error import URLError

    from yfinance.exceptions import YFRateLimitError

    if isinstance(exc, YFRateLimitError):
        return "rate_limited"
    return "offline" if isinstance(exc, URLError | OSError) else "error"


def _rescan(name: str) -> None:
    """The job: scan one sector and lay it over the stored one.

    The stored cohort's own tickers ride along as `extra`. The ETF basket
    alone would silently drop the non-US peers the nightly job validated, and
    a refresh that shrinks the cohort is not a refresh. They were validated
    when they were proposed, so passing them back is exactly the contract
    `scan_sector` asks of `extra`.
    """

    kept = loaders.sector_scans().get(name)
    extra = tuple(kept.tickers) if kept else ()
    # The growth names too, or a refresh would drop them until tonight.
    growth = tuple(kept.growth_tickers) if kept else ()
    try:
        scan = sector_scan.scan_sector(name, extra, growth=growth)
    except Exception as exc:
        obs.warn("sector.rescan_failed", sector=name,
                 error_type=type(exc).__name__, error=str(exc)[:200])
        outcome = {"state": "failed", "reason": _why(exc)}
    else:
        if scan.tickers:
            _live[name] = scan
            outcome = {"state": "done", "as_of": scan.as_of,
                       "cohort": len(scan.tickers)}
        else:
            # Yahoo dropped the basket. Laying an empty cohort over a good one
            # would turn a failed refresh into a missing sector.
            outcome = {"state": "failed", "reason": "no_data"}
    with _jobs_lock:
        _jobs[name] = _jobs[name].model_copy(
            update={**outcome, "finished_at": _now()}
        )


def _spawn(job) -> None:
    """Run `job` off the request thread. A seam, so a test can run it inline."""
    cpu_hold.spawn("sector-rescan", job)


@router.get(
    "/sectors/{sector}/rescan",
    response_model=RescanStatus,
    summary="Where a live rescan stands",
)
def rescan_status(sector: str) -> RescanStatus:
    """What the client polls after starting one. Spends nothing."""
    name = _resolve(sector)
    with _jobs_lock:
        return _jobs.get(name) or RescanStatus(sector=name, state="idle")


@router.post(
    "/sectors/{sector}/rescan",
    response_model=RescanStatus,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Rescan one sector now",
)
def rescan(sector: str, paths: Writer) -> RescanStatus:
    """Start a live rescan of one sector and answer at once.

    A job already running for this sector is returned as it stands and costs
    nothing: pressing twice, or two readers pressing together, is one scan.
    Otherwise it spends one of the account's `RESCAN_MAX` an hour — a 429 with
    `Retry-After` past that — and a session only, like every write: a bearer
    token naming somebody could otherwise spend Yahoo's patience in their name.
    """
    from stocks import ratelimit

    name = _resolve(sector)
    with _jobs_lock:
        current = _jobs.get(name)
        if current is not None and current.state == "running":
            return current
    key = f"sector_rescan::{paths.root}"
    if not ratelimit.allow(key, max_events=RESCAN_MAX, window_s=RESCAN_WINDOW_S):
        wait = ratelimit.retry_after(key, window_s=RESCAN_WINDOW_S)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="sector.rescan_limited",
            headers={"Retry-After": str(max(1, wait))},
        )
    with _jobs_lock:
        # Checked again under the lock: another request may have started the
        # job between the first look and the budget spend.
        current = _jobs.get(name)
        if current is not None and current.state == "running":
            return current
        started = RescanStatus(sector=name, state="running", started_at=_now())
        _jobs[name] = started
    _spawn(lambda: _rescan(name))
    return started
