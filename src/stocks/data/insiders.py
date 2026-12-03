"""Insider transactions — SEC Form 4 (corporate insiders buying/selling).

Officers, directors and 10%-owners must file a Form 4 within two business days
of trading their own company's stock. Cluster buying (several insiders buying on
the open market) is one of the few insider signals with any predictive value;
routine option-grant/tax-withholding noise is not, so `summarize` separates
open-market purchases (code P) and sales (code S) from the rest.

The filings are EDGAR's, matching the verification hierarchy (SEC primary),
and they are read two ways. With a Finnhub key a US listing's year of lines
comes back in one request (`finnhub.insider_transactions`, Finnhub's copy of
the same Form 4s); EDGAR itself — the submissions index, then a document per
filing — is what a keyless process reads, and the fallback when Finnhub has
nothing for the name. Non-US filers have no CIK and degrade to an empty
frame, exactly like the fundamentals fallbacks. Parsing (`parse_form4`,
`from_finnhub`) and aggregation (`summarize`) are pure and tested offline;
only `insider_transactions` touches the network.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from xml.etree import ElementTree as ET

import pandas as pd

from stocks import atomic, cpu_hold, obs
from stocks.config import DATA_DIR
from stocks.data import finnhub
from stocks.data.edgar import _user_agent, cik_for
from stocks.data.http import get_bytes

# How far back Finnhub's feed is read, still one request. The window
# `summarize` scores is 180 days, but the table shows a year, and telling a
# routine buyer from a deliberate one (`buy_pattern`) needs the three whole
# calendar years before each shown trade: a year plus three back to January.
FINNHUB_LOOKBACK_DAYS = 5 * 366

# Routine vs deliberate buying (Cohen, Malloy & Pomorski, "Decoding Inside
# Information", Journal of Finance 2012): an insider who bought in the same
# calendar month in each of the three previous years is buying on a calendar,
# and those purchases tell nothing about the company. The rest of the buys
# are where the signal lives. Only an insider who traded in each of those
# three years is classified at all; anyone else is left unclassified, never
# assumed deliberate.
ROUTINE_YEARS = 3
ROUTINE = "routine"
NOT_ROUTINE = "not_routine"

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
ARCHIVE_DOC_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{doc}"

# Parsed Form 4 lines per filing document, on disk. A filing never changes
# once it is on EDGAR, and fetching one is a round trip the SEC meters at ten
# a second — so a ticker's forty most recent filings cost ~6s the first time
# (measured 2026-09-27, the slowest section of a cold Ticker page) and must
# not cost it again after a restart. Keyed by document URL (accession plus
# file name), loaded once per process, pushed to the bucket on change the way
# the logo mirror is, so an ephemeral host restores it on first touch. Only
# the submissions index, which does change, is fetched every time.
FORM4_CACHE = DATA_DIR / "form4.json"
FORM4_CACHE_MAX = 4000
_form4_memo: dict[str, list[dict]] | None = None
_form4_lock = threading.Lock()

# Form 4 transaction codes. P/S are the discretionary open-market trades the
# market actually reads as a signal; the rest are grants, option mechanics,
# tax withholding and gifts — noise for signal purposes but shown for context.
CODE_LABELS = {
    "P": "Buy (open market)",
    "S": "Sell (open market)",
    "A": "Grant/award",
    "D": "Disposition to issuer",
    "F": "Tax withholding",
    "M": "Option exercise",
    "C": "Conversion",
    "X": "Option exercise",
    "G": "Gift",
    "W": "Inherited/will",
    # Not a Form 4 code: what `bafin.py` maps a non-purchase/sale notification
    # to (Zeichnung, Ausübung, Sonstiges…), so the row still reads as a word.
    "O": "Other",
}
BUY_CODE = "P"
SELL_CODE = "S"

# Why an open-market line happened, read off the filing itself. A sale made
# under a Rule 10b5-1 plan was scheduled months before (the plan has a
# cooling-off period), and a sell-to-cover is the issuer selling shares to pay
# the tax on a vesting: neither is a decision taken on what the insider knows
# today, and counting them as one makes every company with stock pay look
# like its management is dumping. `aff10b5One` is the form's box for "a line
# here was under a plan", one per filing, so it cannot say which line; the
# footnote each line points at can. Never guessed: a line whose filing was
# not read has no basis (None) and is never called discretionary.
PLAN = "plan"  # under a Rule 10b5-1 trading plan
COVER = "cover"  # sold to pay the tax on a vesting (sell-to-cover)
OWN = "own"  # read, and neither of those: the insider's own call
SCHEDULED = (PLAN, COVER)

_PLAN_NOTE = re.compile(r"10b5-?1", re.I)
_NOT_PLAN_NOTE = re.compile(r"\bnot\b[^.]{0,60}10b5-?1", re.I)
_COVER_NOTE = re.compile(
    r"sell[- ]to[- ]cover"
    r"|\b(sold|sale|sell)\b[^.]{0,120}\b(satisfy|cover|pay)\b[^.]{0,80}\btax"
    r"|\btax\b[^.]{0,60}\b(withholding|obligations?)\b[^.]{0,80}\b(sold|sale)\b"
    # Shares the issuer kept for the tax, filed under S (Meta, 2026).
    r"|\bwithheld\b[^.]{0,80}\btax",
    re.I,
)


@dataclass(frozen=True)
class InsiderTx:
    """One non-derivative Form 4 transaction line."""

    date: date | None
    insider: str
    relationship: str  # e.g. "CEO", "Director", "10% owner"
    code: str  # raw Form 4 transaction code (P/S/A/M/…)
    acquired: bool  # True for an acquisition (A), False for a disposition (D)
    shares: float
    price: float | None
    ticker: str = ""
    # Form 4 is priced in USD and filed with the SEC; the EU regulators that
    # publish the same disclosure (see `bafin.py`) report in EUR. Carrying both
    # on the row keeps a mixed list honest about what a value means and where
    # it came from — callers must not add across currencies.
    currency: str = "USD"
    source: str = "SEC"
    # The day the market could first see it (Form 4 filing date). None when
    # the source does not say; the trade date is then the nearest stand-in.
    filed: date | None = None
    # Shares the insider held after this line — how big the trade was for
    # them, which the notional alone cannot say. None when not reported.
    held_after: float | None = None
    # `PLAN`, `COVER` or `OWN` for an open-market line whose filing was read;
    # None when it was not (yet), and always for the EU registers.
    basis: str | None = None
    # The EDGAR accession number, dashes dropped ("000169684126000016"):
    # what ties a Finnhub row back to the filing it was read from.
    filing: str = ""
    # The issuer's CIK as the filing states it. An issuer that itself holds
    # stock in another company files Form 4s as that company's owner, and
    # those land in its own submissions list too; this tells them apart.
    issuer: str = ""

    @property
    def value(self) -> float | None:
        """Notional value in `currency` (shares × price); None without a price."""
        return None if self.price is None else self.shares * self.price

    @property
    def is_open_market(self) -> bool:
        return self.code in (BUY_CODE, SELL_CODE)

    @property
    def is_scheduled(self) -> bool:
        """Under a 10b5-1 plan or a sell-to-cover: not a call on today."""
        return self.basis in SCHEDULED


@dataclass(frozen=True)
class InsiderSummary:
    """Open-market buy/sell aggregate over a trailing window (pure output)."""

    window_days: int
    buy_count: int = 0
    sell_count: int = 0
    buy_shares: float = 0.0
    sell_shares: float = 0.0
    buy_value: float = 0.0
    sell_value: float = 0.0
    buyers: int = 0  # distinct insiders with ≥1 open-market buy
    sellers: int = 0  # distinct insiders with ≥1 open-market sell
    # Sales under a 10b5-1 plan or to cover tax on a vesting. Out of the
    # sell_* figures above, so the net is what insiders chose to do.
    planned_sell_count: int = 0
    planned_sell_value: float = 0.0
    # Of sell_count, the lines whose filing has not been read yet: they may
    # still turn out to be planned.
    unread_sell_count: int = 0
    # Distinct buyers by `buy_pattern`; the buyers neither counts could not be
    # classified (too little history). Only filled when `summarize` was given
    # the history to classify against.
    deliberate_buyers: int = 0
    routine_buyers: int = 0

    @property
    def net_value(self) -> float:
        """Open-market buy value minus sell value; positive = net buying."""
        return self.buy_value - self.sell_value

    @property
    def net_shares(self) -> float:
        return self.buy_shares - self.sell_shares

    @property
    def has_activity(self) -> bool:
        return bool(self.buy_count or self.sell_count)

    @property
    def cluster_buy(self) -> bool:
        """Multiple distinct insiders buying and outweighing sells — the signal."""
        return self.buyers >= 2 and self.net_value > 0


def _text(node: ET.Element | None, path: str) -> str | None:
    """Text at `path` under `node`, unwrapping the Form 4 <value> child."""
    if node is None:
        return None
    el = node.find(path)
    if el is None:
        return None
    val = el.find("value")
    target = val if val is not None else el
    return target.text.strip() if target is not None and target.text else None


def _float(node: ET.Element | None, path: str) -> float | None:
    raw = _text(node, path)
    if raw is None:
        return None
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        return None


def _relationship(owner: ET.Element | None) -> str:
    """Short role label from a <reportingOwnerRelationship> block."""
    rel = owner.find("reportingOwnerRelationship") if owner is not None else None
    if rel is None:
        return "Insider"
    title = _text(rel, "officerTitle")
    parts: list[str] = []
    if _text(rel, "isOfficer") in ("1", "true") and title:
        parts.append(title)
    elif _text(rel, "isOfficer") in ("1", "true"):
        parts.append("Officer")
    if _text(rel, "isDirector") in ("1", "true"):
        parts.append("Director")
    if _text(rel, "isTenPercentOwner") in ("1", "true"):
        parts.append("10% owner")
    return ", ".join(parts) or "Insider"


def _line_basis(notes: str, doc_plan: bool) -> str:
    """`PLAN`, `COVER` or `OWN` from the footnotes one line points at. Pure.

    `doc_plan` is the filing's own say-so (`aff10b5One`, or a remark naming a
    plan) when no line's footnote names one: the box then has to stand for
    every line, since nothing tells them apart.
    """
    if _PLAN_NOTE.search(notes) and not _NOT_PLAN_NOTE.search(notes):
        return PLAN
    if _COVER_NOTE.search(notes):
        return COVER
    return PLAN if doc_plan else OWN


def parse_form4(xml_text: str) -> list[InsiderTx]:
    """Parse one Form 4 ownership document into non-derivative transactions.

    Pure. Returns [] for malformed XML or a filing with no non-derivative
    transactions (e.g. a holdings-only amendment). Derivative (option) lines are
    intentionally skipped — the share-count signal lives in the common-stock
    table. Each open-market line carries its `basis`, read from the footnotes
    it references (see `PLAN`).
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    owner = root.find("reportingOwner")
    insider = _text(owner, "reportingOwnerId/rptOwnerName") or "Unknown"
    relationship = _relationship(owner)
    ticker = _text(root, "issuer/issuerTradingSymbol") or ""
    issuer = (_text(root, "issuer/issuerCik") or "").lstrip("0")
    # The document carries no filing date; the owner's signature date is the
    # day it was put together, which is the filing day or the one before.
    try:
        signed = date.fromisoformat(_text(root, "ownerSignature/signatureDate") or "")
    except ValueError:
        signed = None

    notes = {
        f.get("id"): " ".join(f.itertext())
        for f in root.findall("footnotes/footnote")
    }

    def line_notes(t: ET.Element) -> str:
        return " ".join(notes.get(f.get("id"), "") for f in t.iter("footnoteId"))

    lines = root.findall("nonDerivativeTable/nonDerivativeTransaction")
    # Only when no line names a plan does the filing-level box decide.
    named = any(_PLAN_NOTE.search(line_notes(t)) for t in lines)
    remark = root.find("remarks")
    remarks = " ".join(remark.itertext()) if remark is not None else ""
    doc_plan = not named and (
        _text(root, "aff10b5One") in ("1", "true") or bool(_PLAN_NOTE.search(remarks))
    )

    txs: list[InsiderTx] = []
    for t in lines:
        code = _text(t, "transactionCoding/transactionCode")
        shares = _float(t, "transactionAmounts/transactionShares")
        if code is None or shares is None:
            continue  # a holding line, not a transaction
        ad = _text(t, "transactionAmounts/transactionAcquiredDisposedCode")
        raw_date = _text(t, "transactionDate")
        try:
            tx_date = date.fromisoformat(raw_date) if raw_date else None
        except ValueError:
            tx_date = None
        txs.append(
            InsiderTx(
                date=tx_date,
                insider=insider,
                relationship=relationship,
                code=code,
                acquired=(ad == "A"),
                shares=shares,
                price=_float(t, "transactionAmounts/transactionPricePerShare"),
                ticker=ticker,
                issuer=issuer,
                filed=signed,
                held_after=_float(
                    t, "postTransactionAmounts/sharesOwnedFollowingTransaction"
                ),
                basis=(
                    _line_basis(line_notes(t), doc_plan)
                    if code in (BUY_CODE, SELL_CODE)
                    else None
                ),
            )
        )
    return txs


def buy_pattern(tx: InsiderTx, history: list[InsiderTx]) -> str | None:
    """`ROUTINE`, `NOT_ROUTINE` or None for one open-market buy. Pure.

    Cohen, Malloy & Pomorski (2012) only classify an insider who traded on
    the open market in each of the `ROUTINE_YEARS` calendar years before:
    routine when they bought in this same month every one of those years,
    not routine otherwise. Anyone without that track record — a first-ever
    purchase, or a past the feed does not reach — is None: a buy that breaks
    no habit cannot be read as breaking one.
    """
    if tx.code != BUY_CODE or tx.date is None:
        return None
    own = [
        t
        for t in history
        if t.insider == tx.insider and t.is_open_market and t.date is not None
    ]
    years = {t.date.year for t in own if t.date}
    prior = range(tx.date.year - ROUTINE_YEARS, tx.date.year)
    if not all(y in years for y in prior):
        return None
    months = {
        (t.date.year, t.date.month) for t in own if t.code == BUY_CODE and t.date
    }
    every_year = all((y, tx.date.month) in months for y in prior)
    return ROUTINE if every_year else NOT_ROUTINE


def stake_change(tx: InsiderTx) -> float | None:
    """How much an open-market buy grew the insider's direct holding, as a
    fraction of what they held before (0.25 = a quarter more). Pure.

    None when the holding after is not reported, or when there was nothing
    before it to grow (a first stake: no ratio means anything there).
    """
    if tx.code != BUY_CODE or tx.held_after is None:
        return None
    before = tx.held_after - tx.shares
    if before <= 0:
        return None
    return tx.shares / before


def summarize(
    txs: list[InsiderTx],
    ref: date | None = None,
    within_days: int = 180,
    history: list[InsiderTx] | None = None,
) -> InsiderSummary:
    """Aggregate open-market buys (P) vs sells (S) over the trailing window.

    Pure: `ref` defaults to today, but pass it in tests for a fixed clock. Only
    codes P/S count — grants, exercises and tax withholding are excluded so the
    net is a real discretionary buy/sell balance, not grant noise. Sales under
    a 10b5-1 plan or to cover a vesting's tax are counted apart
    (`planned_sell_*`) and left out of the sells and the net; a sale whose
    filing is unread stays in, and is counted in `unread_sell_count`. With
    `history` (usually `txs` itself, when it reaches back years) each buyer is
    also counted as deliberate or routine (`buy_pattern`): one deliberate buy
    makes them deliberate.
    """
    ref = ref or date.today()
    cutoff = ref - timedelta(days=within_days)
    buyers: set[str] = set()
    sellers: set[str] = set()
    deliberate: set[str] = set()
    routine: set[str] = set()
    agg = {
        "buy_count": 0, "sell_count": 0, "buy_shares": 0.0,
        "sell_shares": 0.0, "buy_value": 0.0, "sell_value": 0.0,
        "planned_sell_count": 0, "planned_sell_value": 0.0, "unread_sell_count": 0,
    }
    for t in txs:
        if not t.is_open_market or t.date is None or t.date < cutoff:
            continue
        side = "buy" if t.code == BUY_CODE else "sell"
        basis = getattr(t, "basis", None)
        if side == "sell" and basis in SCHEDULED:
            agg["planned_sell_count"] += 1
            agg["planned_sell_value"] += t.value or 0.0
            continue
        if side == "sell" and basis is None and getattr(t, "source", "SEC") == "SEC":
            agg["unread_sell_count"] += 1
        agg[f"{side}_count"] += 1
        agg[f"{side}_shares"] += t.shares
        agg[f"{side}_value"] += t.value or 0.0
        (buyers if side == "buy" else sellers).add(t.insider)
        if side == "buy" and history is not None:
            pattern = buy_pattern(t, history)
            if pattern == NOT_ROUTINE:
                deliberate.add(t.insider)
            elif pattern == ROUTINE:
                routine.add(t.insider)
    return InsiderSummary(
        window_days=within_days,
        buyers=len(buyers),
        sellers=len(sellers),
        deliberate_buyers=len(deliberate),
        routine_buyers=len(routine - deliberate),
        **agg,
    )


def transactions_frame(txs: list[InsiderTx]) -> pd.DataFrame:
    """Newest-first display frame of transactions (pure)."""
    cols = ["Date", "Insider", "Role", "Type", "Shares", "Price", "Value"]
    if not txs:
        return pd.DataFrame(columns=cols)
    rows = [
        {
            "Date": t.date,
            "Insider": t.insider.title(),
            "Role": t.relationship,
            "Type": CODE_LABELS.get(t.code, t.code),
            "Shares": (t.shares if t.acquired else -t.shares),
            "Price": t.price,
            "Value": (t.value if t.acquired else -(t.value or 0)) if t.value else None,
        }
        for t in txs
    ]
    df = pd.DataFrame(rows, columns=cols)
    return df.sort_values("Date", ascending=False, na_position="last").reset_index(
        drop=True
    )


def _get(url: str) -> bytes:
    return get_bytes(url, user_agent=_user_agent())


def _form4_docs(cik: str) -> dict[str, str]:
    """Every Form 4 in the issuer's recent filings: accession (no dashes) to
    the raw document's URL, newest first."""
    data = json.loads(_get(SUBMISSIONS_URL.format(cik=cik)))
    recent = data.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accessions = recent.get("accessionNumber", [])
    docs = recent.get("primaryDocument", [])
    cik_int = str(int(cik))  # archive paths use the CIK without leading zeros
    urls: dict[str, str] = {}
    for form, acc, doc in zip(forms, accessions, docs, strict=False):
        if form not in ("4", "4/A") or not doc:
            continue
        # primaryDocument points at the XSL-rendered HTML (e.g.
        # "xslF345X06/form4.xml"); the raw ownership XML is the same filename at
        # the accession root, so drop any leading render-directory prefix.
        raw_doc = doc.rsplit("/", 1)[-1]
        key = acc.replace("-", "")
        urls[key] = ARCHIVE_DOC_URL.format(cik=cik_int, accession=key, doc=raw_doc)
    return urls


def _recent_form4_docs(cik: str, limit: int) -> list[str]:
    """URLs of the most recent Form 4 primary documents for a CIK."""
    return list(_form4_docs(cik).values())[:limit]


def _accession(url: str) -> str:
    """The accession folder of an archive document URL."""
    parts = url.rstrip("/").split("/")
    return parts[-2] if len(parts) >= 2 else ""


def _form4_cache() -> dict[str, list[dict]]:
    """The on-disk memo, read once per process (bucket first on a fresh host)."""
    global _form4_memo
    with _form4_lock:
        if _form4_memo is None:
            if not FORM4_CACHE.exists():
                with obs.swallow("insiders.restore"):
                    from stocks import storage

                    storage.restore(FORM4_CACHE)
            try:
                loaded = json.loads(FORM4_CACHE.read_text())
            except (OSError, ValueError):
                loaded = {}
            _form4_memo = loaded if isinstance(loaded, dict) else {}
        return _form4_memo


def clear_form4_cache() -> None:
    """Forget the memo — for tests that point `FORM4_CACHE` somewhere else."""
    global _form4_memo
    with _form4_lock:
        _form4_memo = None


def _encode(tx: InsiderTx) -> dict:
    row = asdict(tx)
    row["date"] = tx.date.isoformat() if tx.date else None
    row["filed"] = tx.filed.isoformat() if tx.filed else None
    return row


def _decode(row: dict) -> InsiderTx:
    when = row.get("date")
    price = row.get("price")
    filed = row.get("filed")
    held = row.get("held_after")
    return InsiderTx(
        date=date.fromisoformat(str(when)) if when else None,
        insider=str(row.get("insider") or ""),
        relationship=str(row.get("relationship") or ""),
        code=str(row.get("code") or ""),
        acquired=bool(row.get("acquired")),
        shares=float(row.get("shares") or 0.0),
        price=None if price is None else float(price),
        ticker=str(row.get("ticker") or ""),
        currency=str(row.get("currency") or "USD"),
        source=str(row.get("source") or "SEC"),
        filed=date.fromisoformat(str(filed)) if filed else None,
        held_after=None if held is None else float(held),
        basis=row.get("basis") or None,
        filing=str(row.get("filing") or ""),
        issuer=str(row.get("issuer") or ""),
    )


def _remember_form4(parsed: dict[str, list[InsiderTx]]) -> None:
    """Add freshly parsed documents to the memo and push it to disk + bucket.

    Bounded oldest-first: a long-lived server would otherwise keep every
    filing anyone ever looked at. Never fatal — a memo that failed to write
    costs the next process a refetch, not this reader their page.
    """
    memo = _form4_cache()
    with _form4_lock:
        for url, txs in parsed.items():
            memo.pop(url, None)
            memo[url] = [_encode(t) for t in txs]
        while len(memo) > FORM4_CACHE_MAX:
            memo.pop(next(iter(memo)))
        with obs.swallow("insiders.remember"):
            FORM4_CACHE.parent.mkdir(parents=True, exist_ok=True)
            atomic.write_json(FORM4_CACHE, memo, separators=(",", ":"))
            from stocks import storage

            storage.persist(FORM4_CACHE)


def _finnhub_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def from_finnhub(ticker: str, rows: list[dict]) -> list[InsiderTx]:
    """Finnhub's insider rows as transactions, newest first. Pure.

    The same lines `parse_form4` reads off the filing, one row each:
    `change` is the signed share count, so its sign is the acquired/disposed
    code. Derivative lines are skipped as they are there, and a row with no
    code or no shares is a holding line, not a trade. Finnhub carries no
    role, so `relationship` is blank — the table's Role column reads empty
    for these rows rather than guessing one.

    A Form 4/A repeats the trade it amends under a new filing, so the same
    insider, day, code and share change is one trade, kept from the latest
    filing: counted twice it doubles a purchase and can make one buyer look
    like a habit.
    """
    out: list[InsiderTx] = []
    seen: dict[tuple, int] = {}
    within: dict[tuple, int] = {}
    for row in rows:
        if row.get("isDerivative"):
            continue
        code = str(row.get("transactionCode") or "").strip()
        change = _finnhub_float(row.get("change"))
        if not code or not change:
            continue
        when = row.get("transactionDate") or row.get("filingDate")
        try:
            tx_date = date.fromisoformat(str(when)[:10]) if when else None
        except ValueError:
            tx_date = None
        price = _finnhub_float(row.get("transactionPrice"))
        filed_raw = str(row.get("filingDate") or "")[:10]
        try:
            filed = date.fromisoformat(filed_raw) if filed_raw else None
        except ValueError:
            filed = None
        tx = InsiderTx(
            date=tx_date,
            insider=str(row.get("name") or "Unknown"),
            relationship="",
            code=code,
            acquired=change > 0,
            shares=abs(change),
            price=price if price else None,
            ticker=ticker,
            filed=filed,
            held_after=_finnhub_float(row.get("share")),
            filing=str(row.get("id") or "").replace("-", ""),
        )
        # Two identical lines inside one filing are two trades; the nth of
        # them only matches the nth of an amendment.
        filing = str(row.get("id") or "")
        line = (tx.insider, tx.date, code, change)
        nth = within.get((filing, line), 0)
        within[(filing, line)] = nth + 1
        key = (*line, nth)
        at = seen.get(key)
        if at is None:
            seen[key] = len(out)
            out.append(tx)
        elif (filed or date.min) > (out[at].filed or date.min):
            out[at] = tx
    return sorted(out, key=lambda t: t.date or date.min, reverse=True)


def _from_finnhub(ticker: str) -> list[InsiderTx]:
    """The year's lines from Finnhub for a US listing; [] when it has none,
    was not asked (no key, a suffixed symbol) or did not answer."""
    if not finnhub.covers(ticker) or not finnhub.has_key():
        return []
    today = date.today()
    start = today - timedelta(days=FINNHUB_LOOKBACK_DAYS)
    rows = finnhub.insider_transactions(finnhub.spelling(ticker), start, today)
    return from_finnhub(ticker, rows) if rows else []



# Who an insider is, for the lines Finnhub sends without it. Finnhub's feed
# carries no role, the Form 4 itself does (`_relationship`), but reading the
# documents is a round trip each — measured 2026-11-19 at ~1.3 s apiece — so
# it never happens on a page load. `with_roles` only reads what is already
# learnt and, when a name in the year shown is missing, starts one background
# pass over the issuer's recent filings that stops once every wanted name has
# a role. The page shows the role from the next load on. Keyed by ticker, the
# names in `_name_key` form; a pass that leaves names unfound is not repeated
# the same day.
ROLES_CACHE = DATA_DIR / "insider_roles.json"
ROLE_DOCS = 40
ROLE_DAYS = 365
_roles_memo: dict[str, dict] | None = None
_roles_lock = threading.Lock()
_roles_running: set[str] = set()


def _name_key(name: str) -> str:
    """EDGAR and Finnhub spell one filer alike up to case and punctuation."""
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", name.upper()).split())


def _roles_cache() -> dict[str, dict]:
    global _roles_memo
    with _roles_lock:
        if _roles_memo is None:
            if not ROLES_CACHE.exists():
                with obs.swallow("insiders.roles_restore"):
                    from stocks import storage

                    storage.restore(ROLES_CACHE)
            try:
                loaded = json.loads(ROLES_CACHE.read_text())
            except (OSError, ValueError):
                loaded = {}
            _roles_memo = loaded if isinstance(loaded, dict) else {}
        return _roles_memo


def clear_roles_cache() -> None:
    """Forget the memo — for tests that point `ROLES_CACHE` somewhere else."""
    global _roles_memo
    with _roles_lock:
        _roles_memo = None


def apply_roles(txs: list, roles: dict[str, str]) -> list:
    """`txs` with a blank `relationship` filled from `roles`. Pure."""
    return [
        replace(t, relationship=roles[key])
        if not t.relationship and (key := _name_key(t.insider)) in roles
        else t
        for t in txs
    ]


def with_roles(ticker: str, txs: list) -> list:
    """`txs` with each blank role filled from what is already learnt; never
    waits on the network (see `ROLES_CACHE`)."""
    if not txs or all(t.relationship for t in txs):
        return txs
    entry = _roles_cache().get(ticker.upper()) or {}
    roles = entry.get("roles") or {}
    out = apply_roles(txs, roles)
    cutoff = date.today() - timedelta(days=ROLE_DAYS)
    wanted = {
        _name_key(t.insider)
        for t in out
        if not t.relationship and (t.date is None or t.date >= cutoff)
    }
    if wanted and entry.get("at") != date.today().isoformat():
        _learn_roles_later(ticker.upper(), wanted)
    return out


def _learn_roles_later(ticker: str, wanted: set[str]) -> None:
    with _roles_lock:
        if ticker in _roles_running:
            return
        _roles_running.add(ticker)
    # Spawned with the CPU held: billed per request, Cloud Run throttles an
    # instance between requests, and a pass left on a bare thread froze the
    # moment the page's answer went out, so no role was ever learnt in prod.
    cpu_hold.spawn("insider-roles", lambda: _learn_roles(ticker, wanted))


def _learn_roles(ticker: str, wanted: set[str]) -> None:
    """Read the issuer's recent Form 4s, newest first, until every wanted name
    has a role, and keep what was found. Never raises."""
    try:
        found: dict[str, str] = {}
        cik = cik_for(ticker)
        if cik is not None:
            known = _form4_cache()
            fetched: dict[str, list[InsiderTx]] = {}
            for url in _recent_form4_docs(cik, ROLE_DOCS):
                if url in known:
                    lines = [_decode(row) for row in known[url]]
                else:
                    try:
                        xml = _get(url).decode("utf-8", errors="replace")
                    except (urllib.error.URLError, TimeoutError):
                        continue
                    lines = fetched[url] = parse_form4(xml)
                for t in lines:
                    if t.relationship:
                        found.setdefault(_name_key(t.insider), t.relationship)
                if wanted <= found.keys():
                    break
            if fetched:
                _remember_form4(fetched)
        memo = _roles_cache()
        with _roles_lock:
            old = (memo.get(ticker) or {}).get("roles") or {}
            memo[ticker] = {"at": date.today().isoformat(), "roles": {**old, **found}}
            with obs.swallow("insiders.roles_remember"):
                ROLES_CACHE.parent.mkdir(parents=True, exist_ok=True)
                atomic.write_json(ROLES_CACHE, memo, separators=(",", ":"))
                from stocks import storage

                storage.persist(ROLES_CACHE)
    except Exception as exc:  # a background pass must not take the process down
        obs.warn(
            "insiders.roles_failed",
            ticker=ticker,
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )
    finally:
        with _roles_lock:
            _roles_running.discard(ticker)

# Why each open-market line happened (`PLAN`), for the lines Finnhub sends
# without it and for filings memoised before it was read. Same shape as the
# role pass: `with_basis` only reads what the Form 4 memo already holds, and
# hands the filings it lacks to one background worker, which reads them
# newest first, a ticker at a time, at the SEC's pace. A filing that could
# not be read is not asked for again for `BASIS_RETRY_S`.
BASIS_DAYS = 365
BASIS_DOCS = 60  # filings read per ticker per pass; the next load continues
BASIS_RETRY_S = 600.0
_basis_lock = threading.Lock()
_basis_queue: dict[str, list[str]] = {}
_basis_tried: dict[str, float] = {}
_basis_worker = False


def annotate_basis(txs: list, docs: dict[str, list[InsiderTx]]) -> list:
    """`txs` with each unread open-market line's basis taken from the same
    line of its filing in `docs` (accession to parsed lines). Pure.

    A line is the same when its day, code and share count agree; Finnhub's
    copy of a Form 4 is the filing's own lines, one row each.
    """

    def key(t: InsiderTx) -> tuple:
        return (t.date, t.code, round(t.shares))

    out = []
    for t in txs:
        lines = (
            docs.get(t.filing)
            if isinstance(t, InsiderTx) and t.basis is None and t.is_open_market
            else None
        )
        if lines:
            found = next((x.basis for x in lines if key(x) == key(t) and x.basis), None)
            if found:
                t = replace(t, basis=found)
        out.append(t)
    return out


def _read_docs(accessions: set[str]) -> dict[str, list[InsiderTx]]:
    """The memoised filings among `accessions` whose lines carry a basis."""
    memo = _form4_cache()
    with _form4_lock:
        rows = {
            acc: memo[url]
            for url in list(memo)
            if (acc := _accession(url)) in accessions
        }
    out: dict[str, list[InsiderTx]] = {}
    for acc, encoded in rows.items():
        lines = [_decode(r) for r in encoded]
        if all(t.basis for t in lines if t.is_open_market):
            out[acc] = lines
    return out


def with_basis(ticker: str, txs: list) -> list:
    """`txs` with each open-market line's basis filled from the filings
    already read; never waits on the network (see `BASIS_DAYS`)."""
    unread = {
        t.filing for t in txs
        if isinstance(t, InsiderTx) and t.is_open_market and t.basis is None and t.filing
    }
    if not unread:
        return txs
    out = annotate_basis(txs, _read_docs(unread))
    cutoff = date.today() - timedelta(days=BASIS_DAYS)
    wanted: list[str] = []
    for t in sorted(out, key=lambda t: t.date or date.min, reverse=True):
        if (
            isinstance(t, InsiderTx) and t.is_open_market and t.basis is None and t.filing
            and t.filing not in wanted and (t.date is None or t.date >= cutoff)
        ):
            wanted.append(t.filing)
    if wanted:
        _read_basis_later(ticker.upper(), wanted)
    return out


def _read_basis_later(ticker: str, accessions: list[str]) -> None:
    global _basis_worker
    now = time.monotonic()
    with _basis_lock:
        fresh = [
            a for a in accessions
            if a not in _basis_tried or now - _basis_tried[a] >= BASIS_RETRY_S
        ]
        if not fresh:
            return
        _basis_queue[ticker] = fresh[:BASIS_DOCS]
        if _basis_worker:
            return
        _basis_worker = True
    # Held like the role pass: a bare thread freezes once the page answers.
    cpu_hold.spawn("insider-basis", _drain_basis)


def _drain_basis() -> None:
    global _basis_worker
    while True:
        with _basis_lock:
            if not _basis_queue:
                _basis_worker = False
                return
            ticker = next(iter(_basis_queue))
            wanted = _basis_queue.pop(ticker)
            now = time.monotonic()
            for acc in wanted:
                _basis_tried[acc] = now
        _read_basis(ticker, wanted)


def _read_basis(ticker: str, wanted: list[str]) -> None:
    """Fetch and memoise the filings in `wanted`, newest first. Never raises."""
    try:
        cik = cik_for(ticker)
        if cik is None:
            return
        urls = _form4_docs(cik)
        fetched: dict[str, list[InsiderTx]] = {}
        for acc in wanted:
            url = urls.get(acc)
            if url is None:
                continue  # older than the issuer's recent filings list
            try:
                xml = _get(url).decode("utf-8", errors="replace")
            except (urllib.error.URLError, TimeoutError):
                continue
            fetched[url] = parse_form4(xml)
        if fetched:
            _remember_form4(fetched)
        obs.event(
            "insiders.basis_read", ticker=ticker, wanted=len(wanted), read=len(fetched)
        )
    except Exception as exc:  # a background pass must not take the process down
        obs.warn(
            "insiders.basis_failed",
            ticker=ticker,
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )


# A foreign private issuer reports to the SEC on 20-F/40-F and 6-K. Since
# 2026-03-18 (Holding Foreign Insiders Accountable Act) its directors and
# officers file Form 4 like anyone's, except where the SEC's order of
# 2026-03-05 accepts the home regime instead: the EEA and the UK (MAR art.
# 19), Canada (NI 55-104, SEDI), Switzerland, Chile and Korea. Those report
# at home, so an empty Form 4 list for them is not "insiders were quiet" but
# "insiders cannot be seen from here", and the page has to say which. Read off
# what the issuer files rather than a list of countries: an FPI whose insiders
# do file has trades, and is never asked.
FOREIGN_FORMS = frozenset({"20-F", "20-F/A", "40-F", "40-F/A", "6-K", "6-K/A"})
_foreign_memo: dict[str, tuple[str, bool | None]] = {}


def files_as_foreign_issuer(submissions: dict) -> bool:
    """True when the issuer reports to the SEC as a foreign one. Pure."""
    recent = (submissions.get("filings") or {}).get("recent") or {}
    return bool(set(recent.get("form") or []) & FOREIGN_FORMS)


def foreign_issuer(ticker: str) -> bool | None:
    """`files_as_foreign_issuer` for a ticker; None when EDGAR could not say.
    Asked once a day per name."""
    key = ticker.upper()
    today = date.today().isoformat()
    hit = _foreign_memo.get(key)
    if hit and hit[0] == today:
        return hit[1]
    try:
        cik = cik_for(key)
        answer = None
        if cik is not None:
            submissions = json.loads(_get(SUBMISSIONS_URL.format(cik=cik)))
            answer = files_as_foreign_issuer(submissions)
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None
    _foreign_memo[key] = (today, answer)
    return answer


def insider_transactions(ticker: str, limit: int = 40) -> list[InsiderTx]:
    """Recent Form 4 transactions for a ticker, newest first.

    Finnhub's feed first when there is a key (`_from_finnhub`: one request,
    answered in well under a second), EDGAR when it has nothing to say.
    Best-effort: non-US filers (no CIK) and any network/parse failure yield an
    empty list rather than raising, matching the rest of the data layer. `limit`
    caps how many Form 4 filings EDGAR is read for; only the ones the on-disk
    memo has not seen are fetched (one HTTP request each, in sequence — the
    SEC's fair-access limit is ten a second, and a parallel burst would earn a
    block rather than a faster page).
    """
    if fast := _from_finnhub(ticker):
        return fast
    try:
        cik = cik_for(ticker)
    except (urllib.error.URLError, TimeoutError):
        return []
    if cik is None:
        return []
    try:
        doc_urls = _recent_form4_docs(cik, limit)
    except (urllib.error.URLError, TimeoutError, ValueError):
        return []

    own = cik.lstrip("0")
    known = _form4_cache()
    fetched: dict[str, list[InsiderTx]] = {}
    for url in doc_urls:
        if url in known:
            continue
        try:
            xml = _get(url).decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError):
            continue
        fetched[url] = parse_form4(xml)
    if fetched:
        _remember_form4(fetched)

    out: list[InsiderTx] = []
    for url in doc_urls:
        if url in fetched:
            lines = fetched[url]
        elif url in known:
            lines = [_decode(row) for row in known[url]]
        else:
            continue
        acc = _accession(url)
        out.extend(
            replace(t, filing=acc)
            for t in lines
            # The issuer's own filings as some other company's owner.
            if not t.issuer or t.issuer == own
        )
    return out
