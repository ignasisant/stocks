"""Validate parsed transactions before they touch the ledger.

The Revolut parser (revolut.py / revolut_pdf.py) does per-row shape checks;
this module does everything that needs context beyond one row:

* dates — parseable ISO, not in the future, not implausibly old
* tickers — checked against the local EDGAR map (data/edgar_tickers.json),
  with an optional live lookup fallback for non-US symbols; unknown tickers
  are a *warning*, not an error, because Revolut lists EU stocks under bare
  local symbols (DHER, NA9…) that no US source knows
* oversells — a sell larger than the position held at that date (replayed
  FIFO-style over prior ledger + the new batch, splits applied)
* duplicates — rows the ledger already holds, or that the batch repeats
  within itself: the classic re-import-of-an-overlapping-export accident,
  and the LLM-mapped statement that read the same page twice. Both an exact
  match and a same-trade-different-price match are flagged, and `Validation`
  offers the batch with them left out (`fresh`) next to the batch that keeps
  them (`importable`) — the caller chooses. A trade the ledger has under the
  ticker the company had before counts too (stocks.portfolio.renames)
* splits — Revolut reports shares *added* by a split, not the ratio
  positions.py needs; the ratio is derived from the quantity held the day
  of the split and snapped to a plausible ratio (6:1, 3:2, …)

Errors quarantine a row (not importable); warnings flag it but let it
through. Nothing here writes to the ledger.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from stocks import obs
from stocks.config import DATA_DIR, WATCHLIST_FILE, load_watchlist, ticker_aliases
from stocks.data.crypto import crypto_name, is_crypto, is_currency_pair
from stocks.data.symbols import is_nav_line, resolved_codes
from stocks.portfolio import (
    consistency,
    dust,
    ledger,
    lexicon,
    mergers,
    reconcile,
    renames,
    revolut_crypto,
    transfers,
)
from stocks.portfolio.ibkr import SNAPSHOT_NOTE
from stocks.portfolio.ledger import DB_PATH, Transaction
from stocks.portfolio.statement import ParseResult

EDGAR_TICKER_CACHE = DATA_DIR / "edgar_tickers.json"

# Bare US-style symbol or one with an exchange suffix (RMS.PA, BRK-B), or an
# ISIN (DEGIRO exports carry no ticker; rows import under the ISIN until the
# user maps it in watchlist.yaml `aliases:`).
#
# A crypto pair is checked by stocks.data.crypto instead of by this shape: a
# coin code runs past six characters often enough (CHILLGUY-EUR, MOODENG-EUR)
# that the rule rejected rows the importer had read perfectly.
_TICKER_RE = re.compile(
    r"^([A-Z0-9]{1,6}(-[A-Z0-9]{1,4})?(\.[A-Z0-9]{1,4})?|[A-Z]{2}[A-Z0-9]{9}[0-9])$"
)

# Earliest plausible trade date — old enough for IBKR/DEGIRO history, recent
# enough to catch corrupt dates (a mangled year like 0203 or 1023).
_MIN_DATE = "1990-01-01"

# Snap targets for derived split ratios: forward N:1 and the common 3:2. The
# tail is the ETF splits that reset a unit price (Amundi S&P 500 II's 100:1 took
# 498 to 4.8): the table stopped at 50, so that row stayed skipped and the book
# valued the fund on a hundredth of its shares.
_SPLIT_RATIOS = [1.5] + [float(n) for n in range(2, 51)] + [
    60.0, 75.0, 80.0, 100.0, 150.0, 200.0, 250.0, 300.0, 400.0, 500.0, 1000.0,
]

# Warning fields meaning "this row is already imported". Two strengths: an
# exact match, and a trade whose date/ticker/action/quantity match but whose
# price doesn't — what a re-read of the same PDF produces when the mapping
# lands on a different price column the second time around.
DUPLICATE = "duplicate"
NEAR_DUPLICATE = "near_duplicate"
# An IBKR holdings line for shares the book already holds (or holds a different
# count of): the balance read again, not a new arrival.
SNAPSHOT_OVERLAP = "snapshot_overlap"
# The same trade under the ticker the company had before.
RENAMED = "renamed"
_DUPE_FIELDS = (DUPLICATE, NEAR_DUPLICATE, SNAPSHOT_OVERLAP, RENAMED)

# Actions whose quantity is a share count, so (date, ticker, action, quantity)
# already names one trade. Dividends, fees and splits carry no share count and
# two of them on one day for one ticker are ordinary, so they get the exact
# check only.
_QUANTIFIED = ("buy", "sell")
_SPLIT_WORKERS = 6

# An ISIN as a broker prints it: country, nine characters, check digit.
_ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")

# lookup(ticker) -> True (exists), False (doesn't), None (couldn't check)
Lookup = Callable[[str], bool | None]

# splits(ticker) -> [(YYYY-MM-DD, ratio), …] forward splits Yahoo knows about,
# [] when it knows none and when it can't be asked (see data.fetch.splits).
SplitLookup = Callable[[str], list[tuple[str, float]]]


# Issue text in English, keyed the way the web catalogs key it. The CLI
# prints `Issue.message` (this table); the web app translates `key`/`params`
# through locales/<lang>/validate.json, whose keys mirror this dict exactly —
# tests/test_i18n_parity.py fails if the two drift apart.
#
# Numbers arrive pre-formatted: a catalog string carrying a `{q:.4f}` spec
# would have to repeat that spec in every language to stay in step.
ISSUE_TEXT = {
    "validate.bad_date": "can't read the date {date}",
    "validate.future_date": "the date {date} is in the future",
    "validate.ancient_date": "the date {date} is too old to be a real trade",
    "validate.missing_ticker": "the ticker is missing",
    "validate.malformed_ticker": "{ticker} doesn't look like a ticker",
    # `sources` still travels in the params (the API sends it on); the
    # sentence leaves it out: "EDGAR/watchlist/aliases" means nothing to
    # someone importing a statement.
    "validate.unknown_ticker": (
        "we don't recognise {ticker} — it imports, but may show no price if "
        "it's your broker's own code (SAN instead of SAN.MC)"
    ),
    "validate.currency_pair": (
        "{ticker} is a currency conversion, not a share — it is not a position"
    ),
    "validate.negative_quantity": "the number of shares can't be negative ({value})",
    "validate.negative_price": "the price can't be negative ({value})",
    "validate.zero_price_sell": (
        "sold at 0 — right if the company went bust or was delisted; the "
        "whole position counts as a loss"
    ),
    "validate.zero_price_buy": (
        "bought at 0 — right for free shares (scrip, bonus issue) or a gift; "
        "otherwise the price is missing"
    ),
    "validate.no_cost": (
        "arrived without what it cost: add the cost per share, or its whole "
        "value counts as a gain"
    ),
    "validate.duplicate": (
        "this exact trade is already in your portfolio or earlier in the "
        "file — importing it again counts it twice"
    ),
    "validate.near_duplicate": (
        "your portfolio or this file already has a {action} of {quantity} "
        "{ticker} on {date} at another price — probably the same trade read "
        "twice"
    ),
    "validate.renamed_duplicate": (
        "possible duplicate: your portfolio already has this trade of {date} "
        "as {known} — {ticker} is probably the same company under a new ticker"
    ),
    # The same row, let in because a later sale of the batch needs its shares.
    "validate.renamed_needed": (
        "your portfolio also has this trade of {date} as {known}, probably "
        "the same company — it is imported because later {ticker} sales need "
        "it; check {known} afterwards so it doesn't count twice"
    ),
    "validate.snapshot_duplicate": (
        "your portfolio already holds {quantity} {ticker} on {date} — this "
        "holdings line is that same balance, so importing it counts the "
        "shares twice"
    ),
    "validate.snapshot_overlap": (
        "your portfolio holds {held} {ticker} on {date} but this holdings line "
        "says {quantity} — left out of the import, because the statement and "
        "your trades disagree; check which one is right"
    ),
    "validate.oversell": (
        "sells {quantity} but only {held} were held on {date} — is an earlier "
        "buy or a split missing?"
    ),
    "validate.split_added": (
        "added a {ratio}:1 split on {date} from Yahoo — your statement "
        "doesn't show it, and the later sells don't add up without it"
    ),
    "validate.split_unresolved": (
        "{ticker} had a split on {date} (+{added} shares) that could not be "
        "applied — its position is wrong until you add the split by hand"
    ),
    "validate.holdings_mismatch": (
        "your statement says you hold {stated} {ticker} but its trades add up "
        "to {held} — a split or a trade is probably missing; check before "
        "importing"
    ),
    # The same check on a statement that prints what came in and went out.
    "validate.moved_mismatch": (
        "your statement says your {ticker} changed by {stated} but the rows we "
        "read add up to {held} — some are missing or misread; check before "
        "importing"
    ),
    "validate.total_mismatch": (
        "shares × price never matches the total on your {currency} trades — "
        "check that {currency} is the currency of the price"
    ),
    # Not validate()'s own: the import preview adds it to the rows of a name
    # the model gave and the prices do not back (import_statement.doubts).
    "validate.ticker_doubt": (
        "the price on {date} is far from where {ticker} closed that day — "
        "check it is the company you traded"
    ),
    # The preview's too (import_statement.price_doubts): one misread number.
    "validate.price_doubt": (
        "{ticker} closed at {close} on {date}, not near the {price} this row "
        "says — check the price"
    ),
}


@dataclass
class Issue:
    severity: str  # "error" | "warning"
    field: str
    key: str  # catalog key, e.g. "validate.oversell"
    params: dict = field(default_factory=dict)

    @property
    def message(self) -> str:
        """English rendering — what the CLI prints and what tests read. The
        web app renders the same issue through its own catalog instead."""
        return ISSUE_TEXT.get(self.key, self.key).format(**self.params)


@dataclass
class Checked:
    """One parsed transaction plus everything validation found on it."""

    tx: Transaction
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def duplicate(self) -> bool:
        """Whether this row repeats one already imported (exactly, or bar
        its price)."""
        return any(i.field in _DUPE_FIELDS for i in self.issues)


@dataclass
class Validation:
    checked: list[Checked]
    # (bare code, currency) -> the listing its rows were read under
    # (stocks.portfolio.venue); the caller that writes the batch moves the
    # book's own rows with it, or one company is two positions.
    relabeled: dict[tuple[str, str], str] = field(default_factory=dict)
    # What the statement's own totals make of the rows (reconcile). True: the
    # book ends where the statement does. False: `unsettled` names what was
    # misread or is missing. None: it prints no totals, or its rows were read
    # right and still leave the book short, for a reason told elsewhere (a
    # refused row, a coin with no price) or in `earlier`: tickers the statement
    # opens with that the book does not hold.
    settled: bool | None = None
    unsettled: list[str] = field(default_factory=list)
    earlier: list[str] = field(default_factory=list)

    @property
    def importable(self) -> list[Transaction]:
        """Clean + warned rows; errors stay quarantined."""
        return [c.tx for c in self.checked if not c.errors]

    @property
    def rejected(self) -> list[Checked]:
        return [c for c in self.checked if c.errors]

    @property
    def flagged(self) -> list[Checked]:
        return [c for c in self.checked if c.warnings and not c.errors]

    @property
    def duplicates(self) -> list[Checked]:
        """Importable rows the ledger (or an earlier row of this batch) has."""
        return [c for c in self.checked if not c.errors and c.duplicate]

    @property
    def fresh(self) -> list[Transaction]:
        """`importable` minus the duplicates — what a second upload of an
        overlapping export should actually add to the ledger."""
        return [c.tx for c in self.checked if not c.errors and not c.duplicate]

    @property
    def summary(self) -> str:
        return (
            f"{len(self.importable)} importable "
            f"({len(self.flagged)} with warnings), {len(self.rejected)} rejected"
        )


def known_tickers(
    watchlist_path: Path = WATCHLIST_FILE, db_path: Path = DB_PATH
) -> set[str]:
    """Symbols we can vouch for offline: EDGAR map + watchlist + aliases +
    the broker codes Yahoo's search already resolved + ledger.

    Watchlist and ledger are per-user in the web app — pass that user's paths.
    Aliases and resolved codes stay global: broker-code mappings are reference
    data, not personal data.
    """
    known: set[str] = set()
    if EDGAR_TICKER_CACHE.exists():
        table = json.loads(EDGAR_TICKER_CACHE.read_text())
        known.update(row["ticker"].upper() for row in table.values())
    known.update(h.ticker.upper() for h in load_watchlist(watchlist_path))
    # Both halves of the map: the broker code the ledger stores, and the Yahoo
    # symbol it points at — a statement that already prints the mapped symbol
    # (or an importer that resolved a name to it) is not an unknown ticker.
    known.update(ticker_aliases())
    known.update(s.upper() for s in ticker_aliases().values())
    for code, symbol in resolved_codes().items():
        known.update((code, symbol.upper()))
    from stocks.portfolio.ledger import all_transactions

    known.update(t.ticker for t in all_transactions(db_path))
    return known


def validate(
    result: ParseResult,
    prior: list[Transaction],
    *,
    known: set[str] | None = None,
    lookup: Lookup | None = None,
    splits: SplitLookup | None = None,
    today: date | None = None,
) -> Validation:
    """Check a parsed batch against itself and the existing ledger.

    Mutates `result.skipped` only by resolving split rows into transactions
    (they move from skipped to checked). `prior` is the current ledger.

    `splits` is consulted only when a sell overshoots the position: most
    statements print trades and nothing else, so a share count that grew 20x
    on one day in 2022 is a corporate action the file never mentions, not a
    missing buy. Asked for the ticker that actually overshot, the split it
    names joins the batch as a row of its own — the ledger needs it too, or
    positions.py replays the same shortfall after the commit.
    """
    known = known_tickers() if known is None else known
    today = today or date.today()

    txs = _adopt_listings(list(result.transactions), prior) + resolve_splits(
        result, prior
    )
    numbered = _numbered(txs, prior)
    apart = _apart(txs, prior)
    seen = {_dupe_key(t) for t in prior}
    similar = {_loose_key(t) for t in prior if _quantified(t)}
    rebooked = Counter(_buy_key(t) for t in prior if revolut_crypto.statement_buy(t))
    legs = {(t.date, t.ticker) for t in prior if _degiro_leg(t)}
    arrivals = {_arrival_key(t) for t in prior if t.action == transfers.TRANSFER_IN}
    checked = [Checked(tx=t) for t in txs]
    former = renames.renamed(txs, prior)
    twins = Counter((t.ticker, renames.twin_key(t)) for t in prior)

    for c in checked:
        _check_date(c, today)
        _check_ticker(c, known, lookup)
        _check_signs(c)
        if c.tx.action == "sell" and c.tx.price == 0:
            c.issues.append(Issue("warning", "price", "validate.zero_price_sell"))
        if c.tx.action == "buy" and c.tx.price == 0:
            # A blank price column reads as 0, and a 0 on a name already held
            # books free shares (positions.free): say so before it lands.
            c.issues.append(Issue("warning", "price", "validate.zero_price_buy"))
        if c.tx.action == transfers.TRANSFER_IN and c.tx.price == 0:
            c.issues.append(Issue("warning", "price", "validate.no_cost"))
        if id(c.tx) not in numbered:
            _check_duplicate(c, seen, similar, apart=id(c.tx) in apart)
        _check_rebooked(c, rebooked)
        _check_booked_as_transfer(c, legs)
        _check_arrived_as_transfer(c, arrivals)
        _check_snapshot(c, prior)
        _check_renamed(c, former, twins)
    _check_reward_income(checked, prior)
    _rescue_fills(checked, prior)
    _check_oversells(checked, prior, splits)
    _check_positions(checked, result, prior)
    return _settle(Validation(checked=checked), result, prior)


def _settle(done: Validation, result: ParseResult,
            prior: list[Transaction]) -> Validation:
    """`done` with what the statement's totals say of it (`Validation.settled`)."""
    if not result.moved or not done.checked:
        return done
    done.unsettled = sorted(reconcile.gaps(
        (c.tx for c in done.checked), result.moved, result.unpriced))
    first = min(c.tx.date for c in done.checked)
    before = reconcile.movements(t for t in prior if t.date < first)
    for ticker, opened in result.opening.items():
        held = before.get(ticker, (0.0, 0.0))[0]
        if opened > held and reconcile.off(held, opened, opened):
            done.earlier.append(ticker)
    if done.unsettled:
        done.settled = False
    elif not (done.earlier or done.rejected or result.unpriced):
        done.settled = True
    obs.event("import.reconcile", settled=done.settled, holdings=len(result.moved),
              off=len(done.unsettled), earlier=len(done.earlier))
    return done


def _check_positions(
    checked: list[Checked], result: ParseResult, prior: list[Transaction]
) -> None:
    """Say so when the statement's own numbers and its trades disagree.

    A split row left skipped changes no row, so the preview counted zero
    warnings while the book held a hundredth of a fund (LYP5, 100:1). Both
    checks hang the warning on the name's last row, the one the reader sees.
    Only names the batch itself trades are compared: a name relabeled to its
    venue, or held at another broker, has no reference to be held against.
    """
    last: dict[str, Checked] = {}
    by_currency: dict[str, Checked] = {}
    for c in checked:
        last[c.tx.ticker.upper()] = c
        if c.tx.action in _QUANTIFIED:
            by_currency[c.tx.currency] = c
    for currency in sorted(result.unsettled & by_currency.keys()):
        by_currency[currency].issues.append(Issue(
            "warning", "price", "validate.total_mismatch", {"currency": currency}))
    for s in result.skipped:
        unresolved = "underivable" in s.get("reason", "")
        if not (unresolved and _split_row(s.get("type", ""))):
            continue
        if c := last.get(str(s.get("ticker", "")).upper()):
            c.issues.append(
                Issue(
                    "warning",
                    "quantity",
                    "validate.split_unresolved",
                    {
                        "ticker": c.tx.ticker,
                        "date": _iso_date(s.get("date", "")),
                        "added": f"{float(s.get('quantity') or 0):g}",
                    },
                )
            )
    txs = [c.tx for c in checked]
    for ticker, (stated, held) in reconcile.gaps(
            txs, result.moved, result.unpriced).items():
        # A coin none of whose rows could be read has no row to hang it on:
        # its skips are listed, and `Validation.unsettled` names it.
        if c := last.get(ticker.upper()):
            c.issues.append(Issue(
                "warning", "quantity", "validate.moved_mismatch",
                {"ticker": ticker, "stated": f"{stated:+.8g}", "held": f"{held:+.8g}"},
            ))
    held_txs = txs + _booked_splits(result, prior, txs)
    for code, stated in result.holdings.items():
        c = last.get(code.upper())
        if c is None:
            continue
        held = _held_at(held_txs, c.tx.ticker, "9999-12-31")
        if abs(held - stated) > max(0.005 * stated, 1e-4):
            c.issues.append(
                Issue(
                    "warning",
                    "quantity",
                    "validate.holdings_mismatch",
                    {
                        "ticker": c.tx.ticker,
                        "stated": f"{stated:g}",
                        "held": f"{held:.6g}",
                    },
                )
            )


# ------------------------------------------------------------------ split rows
def _booked_splits(
    result: ParseResult, prior: list[Transaction], batch: list[Transaction]
) -> list[Transaction]:
    """The ledger's own splits that stand for rows this statement prints: left
    out of the batch as already booked, they still restate its share counts."""
    rows = [
        (s["ticker"], _iso_date(s.get("date", "")))
        for s in result.skipped
        if s.get("reason") == SPLIT_BOOKED
    ]
    return [
        t
        for t in prior
        if t.action == "split"
        and any(_split_near([t], ticker, day) for ticker, day in rows)
        and not _split_near(batch, t.ticker, t.date)
    ]


def _split_row(rtype: str) -> bool:
    """A skipped row's type names a split: "STOCK SPLIT", "StockSplit", or the
    word in a language the vocabulary knows ("Desdoblamiento")."""
    return "SPLIT" in rtype.upper() or lexicon.action_of(rtype) == "split"


def resolve_splits(result: ParseResult, prior: list[Transaction]) -> list[Transaction]:
    """Turn skipped STOCK SPLIT rows into split transactions when the ratio
    is derivable: ratio = (held + shares_added) / held at the split date.
    Resolved entries are removed from `result.skipped`; ambiguous ones stay
    there with the reason updated."""
    splits = [
        s
        for s in result.skipped
        if _split_row(s.get("type", "")) and s.get("ticker")
    ]
    if not splits:
        return []

    resolved: list[Transaction] = []
    base = list(prior) + list(result.transactions)
    for s in sorted(splits, key=lambda s: s.get("date", "")):
        day = _iso_date(s.get("date", ""))
        added = float(s.get("quantity") or 0)
        booked = _split_near(base + resolved, s["ticker"], day)
        if booked:
            # The ledger already restated the shares (the Yahoo scan wrote it,
            # or an earlier import of this row did). Derived again from a row
            # dated a day apart, a second 0.1 would shrink the position twice.
            s["reason"] = SPLIT_BOOKED
            continue
        held = _held_at(base + resolved, s["ticker"], day)
        # A reverse split is the same row with the sign flipped: a 1:10
        # arrives as -270 on 300 held, which is 0.1 exactly.
        # Before, only a positive count was read, so the row was left for the
        # reader and the Yahoo scan had to find the split again (prod 11-28).
        after = held + added
        ratio = (
            _snap_ratio(after / held)
            if held > 1e-9 and after > 1e-9 and abs(added) > 1e-9
            else None
        )
        if ratio is None:
            s["reason"] = (
                "stock split — ratio underivable from held quantity "
                f"({held:.4f} held, {added:+.4f} added); add manually"
            )
            continue
        result.skipped.remove(s)
        resolved.append(
            Transaction(
                date=day,
                ticker=s["ticker"],
                action="split",
                quantity=ratio,
                currency=s.get("currency") or "USD",
                note=f"{s.get('broker') or 'revolut'} split {ratio:g}:1 "
                f"(derived from {added:+g} shares)",
            )
        )
    return resolved


# A split row for a split the ledger already holds: nothing left to do, so a
# routine skip (diagnostics.ROUTINE_SKIPS) with its own line for the reader
# (web/tx_text.py SKIP_REASONS). Constant, so both can match it whole.
SPLIT_BOOKED = "stock split — already in the book"

# How far apart a broker's split row and the ledger's split for the same name
# may sit and still be one event: a statement books it on the settlement or
# the next business day, Yahoo on the ex-date — a weekend apart at most.
_SPLIT_SAME_EVENT_DAYS = 7


def _split_near(rows: list[Transaction], ticker: str, day: str) -> str:
    """The date of a split the rows already hold for `ticker` within
    `_SPLIT_SAME_EVENT_DAYS` of `day`, or "" when there is none."""
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return ""
    key = ticker.upper()
    for t in rows:
        if t.action != "split" or t.ticker.upper() != key:
            continue
        try:
            gap = abs((date.fromisoformat(t.date) - when).days)
        except ValueError:
            continue
        if gap <= _SPLIT_SAME_EVENT_DAYS:
            return t.date
    return ""


def _snap_ratio(raw: float) -> float | None:
    """The table ratio `raw` is within half a percent of; a reverse split
    (`raw` < 1) snaps by its inverse, so 1:10 reads 0.1 and 2:3 reads 1/1.5."""
    if raw < 1:
        inverse = _snap_ratio(1 / raw)
        return 1 / inverse if inverse else None
    for target in _SPLIT_RATIOS:
        if abs(raw - target) / target < 0.005:
            return target
    # Past the table, any whole ratio the share counts land on: a split is an
    # integer multiple, and fractional-share rounding is far under half a percent.
    whole = round(raw)
    if raw > _SPLIT_RATIOS[-1] and abs(raw - whole) / whole < 0.0001:
        return float(whole)
    return None


def _held_at(txs: list[Transaction], ticker: str, day: str) -> float:
    """Share count held in `ticker` just before end of `day` (splits applied)."""
    qty = 0.0
    ordered = sorted(
        (t for t in mergers.resolve(txs) if t.ticker == ticker.upper() and t.date <= day),
        key=lambda t: (t.date, t.id or 0),
    )
    for t in ordered:
        if t.action in ("buy", ledger.MERGER_IN):
            qty += t.quantity
        elif t.action == "sell":
            qty -= t.quantity
        elif t.action == "split" and t.quantity > 0:
            qty *= t.quantity
        elif t.action == ledger.MERGER_OUT:
            qty = 0.0
    return qty


# ------------------------------------------------------------------ single-tx checks
def _check_date(c: Checked, today: date) -> None:
    d = _iso_date(c.tx.date)
    try:
        parsed = date.fromisoformat(d)
    except ValueError:
        c.issues.append(
            Issue("error", "date", "validate.bad_date", {"date": repr(c.tx.date)})
        )
        return
    if parsed > today:
        c.issues.append(Issue("error", "date", "validate.future_date", {"date": d}))
    elif d < _MIN_DATE:
        c.issues.append(
            Issue("error", "date", "validate.ancient_date", {"date": d})
        )


def _check_signs(c: Checked) -> None:
    """A trade's share count and price are never below zero: the direction is
    the action. Zero stays allowed (a free share, a bust company sold at 0);
    a minus sign is a misread column or a typo, and a ledger that takes it
    would book a sale as a buy. Other actions (cash, fees, splits) carry their
    own sign conventions and are left alone."""
    if c.tx.action not in ("buy", "sell"):
        return
    for name, value in (("quantity", c.tx.quantity), ("price", c.tx.price)):
        if value < 0:
            c.issues.append(
                Issue(
                    "error",
                    name,
                    f"validate.negative_{name}",
                    {"value": f"{value:g}"},
                )
            )


def _check_ticker(c: Checked, known: set[str], lookup: Lookup | None) -> None:
    t = c.tx.ticker
    if not t:
        c.issues.append(Issue("error", "ticker", "validate.missing_ticker"))
        return
    # A fund's NAV line is a Morningstar id (0P0001CJXS.F), longer than any
    # exchange code: the chat already books under it, and a bank's certificate
    # that names its funds only in words is placed on one (named_funds).
    if not _TICKER_RE.match(t) and not is_crypto(t) and not is_nav_line(t):
        c.issues.append(
            Issue("error", "ticker", "validate.malformed_ticker", {"ticker": repr(t)})
        )
        return
    if t in known:
        return
    if is_currency_pair(t):
        # IBKR writes a conversion as BASE.QUOTE (EUR.USD). Asking Yahoo for it
        # raises yahoo.unlisted, and a bought pair would be a holding that
        # never prices; its fee row may still be real, so only trades are out.
        severity = "error" if c.tx.action in _QUANTIFIED else "warning"
        c.issues.append(
            Issue(severity, "ticker", "validate.currency_pair", {"ticker": t})
        )
        return
    # A pair whose coin the app has a name for is as known as a watchlist
    # symbol: crypto is never in EDGAR, so without this every row of a
    # perfectly ordinary wallet export carries an "unknown ticker" warning.
    if crypto_name(t):
        return
    found = lookup(t) if lookup else None
    if found:
        known.add(t)  # don't re-look-up the same symbol within a batch
        return
    sources = "EDGAR/watchlist/aliases" + (
        "/yfinance" if lookup and found is False else ""
    )
    c.issues.append(
        Issue(
            "warning",
            "ticker",
            "validate.unknown_ticker",
            {"ticker": t, "sources": sources},
        )
    )


def _numbered(txs: list[Transaction], prior: list[Transaction]) -> set[int]:
    """The rows (`id()`) their statement's own numbers prove to be new trades.

    Two equal fills on one day carry two numbers, and the duplicate check, which
    goes by day, name and size, would drop the second. The ledger keeps no
    numbers, so there it goes by count: of three equal fills in a file whose
    first two are booked, one is new. A number seen twice in the file is one
    movement printed twice, and stays with the ordinary check.
    """
    times = Counter(t.ref for t in txs if t.ref)
    exact = Counter(_dupe_key(t) for t in prior)
    loose = Counter(_loose_key(t) for t in prior if _quantified(t))
    left = []
    for t in txs:
        if times[t.ref] != 1:
            continue
        if exact[_dupe_key(t)] > 0:
            exact[_dupe_key(t)] -= 1
            loose[_loose_key(t)] -= 1
        elif not _gross_dividend_seen(t, set(exact)):
            left.append(t)
    new = set()
    for t in left:
        if _quantified(t) and loose[_loose_key(t)] > 0:
            loose[_loose_key(t)] -= 1  # booked at another price: the check says so
        else:
            new.add(id(t))
    return new


def _apart(txs: list[Transaction], prior: list[Transaction]) -> set[int]:
    """The rows (`id()`) at a price of their own on a line of their own.

    One order filled in two parts of the same size prints two lines at two
    prices, and only a misread puts two prices on one line. Two lines at the
    same price prove nothing (a file can list one trade in two tables), so those
    stay with the exact check. Against the ledger it goes by count, as in
    `_numbered`: each booked row answers for one line, whatever its price.
    """
    times = Counter(t.line for t in txs if t.line)
    exact = Counter(_dupe_key(t) for t in prior)
    loose = Counter(_loose_key(t) for t in prior if _quantified(t))
    rows = {_dupe_key(t): t for t in reversed(txs) if _quantified(t)}
    left = []
    for key, t in reversed(rows.items()):
        if exact[key] > 0:
            loose[_loose_key(t)] -= 1
        else:
            left.append(t)
    new = set()
    for t in left:
        if loose[_loose_key(t)] > 0:
            loose[_loose_key(t)] -= 1
        elif times[t.line] == 1:
            new.add(id(t))
    return new


def _check_duplicate(
    c: Checked, seen: set, similar: set, *, apart: bool = False
) -> None:
    """Flag a row the ledger — or an earlier row of the same batch — already has.

    Both sets grow as the batch is walked, so a statement that lists the same
    movement twice flags its own repeat and not only its overlap with the
    ledger. That is the common shape of an LLM-mapped PDF: the page is read
    again and the trade comes back a second time, sometimes at a slightly
    different price, which is what the loose key is for. `apart` is a row whose
    own line proves its price (`_apart`): only the exact check applies to it.
    """
    key = _dupe_key(c.tx)
    if key in seen or _gross_dividend_seen(c.tx, seen):
        c.issues.append(Issue("warning", DUPLICATE, "validate.duplicate"))
    elif not apart and _quantified(c.tx) and _loose_key(c.tx) in similar:
        c.issues.append(
            Issue(
                "warning",
                NEAR_DUPLICATE,
                "validate.near_duplicate",
                {
                    "action": c.tx.action,
                    "quantity": f"{c.tx.quantity:g}",
                    "ticker": c.tx.ticker,
                    "date": c.tx.date,
                },
            )
        )
    seen.add(key)
    if _quantified(c.tx):
        similar.add(_loose_key(c.tx))


def _check_reward_income(checked: list[Checked], prior: list[Transaction]) -> None:
    """The income row of a crypto reward whose coins the ledger already has.

    A reward is two rows, its coins and what they were worth. The coins are
    known again at any price; the income row is nothing but a price, and a
    reward of the last day is priced at a close still moving. Imported again an
    hour later it would count the same income twice.
    """
    def key(t: Transaction) -> tuple:
        return (t.date, _label(t.ticker), t.note)

    def income(t: Transaction) -> bool:
        return t.action == "dividend" and not t.quantity and "reward" in t.note

    booked = {key(t) for t in prior if income(t)}
    again = {key(c.tx) for c in checked if c.tx.action == "buy" and c.duplicate}
    for c in checked:
        if income(c.tx) and not c.duplicate and key(c.tx) in booked & again:
            c.issues.append(Issue("warning", DUPLICATE, "validate.duplicate"))


def _check_rebooked(c: Checked, booked: Counter) -> None:
    """A Revolut crypto buy the ledger already has at another quantity.

    Older imports booked the fee's coins into the quantity, the doctor takes
    them off at the price then booked, and the parser now at the statement's
    unrounded one — three quantities for one buy, none equal to the others.
    The day, coin and fee still are, matched one for one so two equal buys
    on one day stay two. Without this a re-imported statement doubles them.
    """
    if c.duplicate or not revolut_crypto.statement_buy(c.tx):
        return
    key = _buy_key(c.tx)
    if not booked[key]:
        return
    booked[key] -= 1
    c.issues.append(Issue("warning", DUPLICATE, "validate.duplicate"))


def _check_renamed(c: Checked, former: dict[str, str], twins: Counter) -> None:
    """A movement the ledger holds under the ticker its company had before.

    Not part of `_check_duplicate`: a row its statement numbers skips that one
    (`_numbered` looks under the row's own ticker, where it is new). Matched one
    for one, so a third equal fill of a book that has two is still a new trade.
    """
    known = former.get(c.tx.ticker)
    if c.duplicate or known is None:
        return
    key = (known, renames.twin_key(c.tx))
    if not twins[key]:
        return
    twins[key] -= 1
    c.issues.append(
        Issue(
            "warning",
            RENAMED,
            "validate.renamed_duplicate",
            {"known": known, "ticker": c.tx.ticker, "date": c.tx.date},
        )
    )


def _degiro_leg(t: Transaction) -> bool:
    return t.action in ("transfer_in", "transfer_out") and t.note.startswith("degiro")


def _check_booked_as_transfer(c: Checked, legs: set[tuple[str, str]]) -> None:
    """A DEGIRO split or exchange the ledger still holds as its two transfers.

    An import before the pairing booked them as transfers; letting the split
    in on top would apply it to the phantom buy the in leg became.
    `heal.degiro_actions` rewrites the old pair instead, so the row is the
    duplicate it is.
    """
    if c.duplicate or c.tx.action not in ("split", "merger_out", "merger_in"):
        return
    if c.tx.note.startswith("degiro") and (c.tx.date, c.tx.ticker) in legs:
        c.issues.append(Issue("warning", DUPLICATE, "validate.duplicate"))


def _adopt_listings(
    txs: list[Transaction], prior: list[Transaction]
) -> list[Transaction]:
    """Give a bare IBKR symbol the listing the book already holds it under.

    A Transaction History prints "IUSN" with no exchange, where the activity
    statement's instrument table (or the reader) booked it as "IUSN.DE". Left
    bare it prices as another security or as nothing, and never matches the
    rows already there. Only a single, unambiguous listing in the book is
    adopted; a name the book holds under two venues stays as written.
    """
    held = {t.ticker for t in prior}
    venues: dict[str, set[str]] = defaultdict(set)
    for ticker in held:
        base, dot, suffix = ticker.rpartition(".")
        if dot and base and 1 <= len(suffix) <= 3 and suffix.isalpha():
            venues[base].add(ticker)
    out = []
    for t in txs:
        listed = venues.get(t.ticker, set())
        if t.note.startswith("ibkr") and t.ticker not in held and len(listed) == 1:
            t = replace(t, ticker=next(iter(listed)))
        out.append(t)
    return out


def _arrival_key(t: Transaction) -> tuple:
    return (t.date, t.ticker, round(t.quantity, 6))


def _check_arrived_as_transfer(c: Checked, arrivals: set[tuple]) -> None:
    """A buy the ledger already holds as the in leg of a transfer.

    The destination broker's statement prints a transferred-in position as a
    plain buy; once the book pairs it with the departure it is a
    `transfer_in` (by the importer's pairing or by the reader's edit). The
    same statement imported again must not bring the buy back: that is the
    position twice, at a cost the reader never paid.
    """
    if c.duplicate or c.tx.action != "buy":
        return
    if _arrival_key(c.tx) in arrivals:
        c.issues.append(Issue("warning", DUPLICATE, "validate.duplicate"))


def _buy_key(t: Transaction) -> tuple:
    return (t.date, t.ticker, round(t.fee, 2))


def _rescue_fills(checked: list[Checked], prior: list[Transaction]) -> None:
    """Hand back a row dropped as a duplicate that the book cannot do without.

    One order filled in parts on a single day — two 1-share buys a minute
    apart at 248.6450 and 248.4450 — is indistinguishable from a page read
    twice at a mis-mapped price, so the duplicate check flags the second fill
    and `fresh` would drop it. Arithmetic is the arbiter: replay what is
    actually about to be committed, and any flagged row whose ticker comes up
    short — at a sale, or at a transfer out that states more shares than the
    book holds — was a real fill, so its duplicate warning is withdrawn. A genuine
    repeat is never restored by this — dropping it leaves the book closing
    exactly as it did before.

    A row flagged under its company's former ticker comes back with every other
    one of that ticker, and keeps a warning: the new ticker needs its own
    history to cover the sale, and the book then has that history twice.

    Without this the shortfall is silent: the row vanishes at commit time and
    the ledger only fails later, when positions.py replays the sale it can no
    longer cover.
    """
    spare = [c for c in checked if not c.errors and c.duplicate]
    # Near-duplicates first: a row that matched on everything *but* its price
    # is the likelier of the two tiers to be a separate fill.
    spare.sort(key=lambda c: 0 if _near_duplicate(c) else 1)
    names = _one_name(checked, prior) if spare else {}
    while spare:
        short = _replay(checked, prior, names, departures=True)
        if not short:
            return
        tickers = {names.get(c.tx.ticker, c.tx.ticker) for c, _ in short}
        fill = next(
            (c for c in spare if names.get(c.tx.ticker, c.tx.ticker) in tickers), None
        )
        if fill is None:
            return  # the shortfall is elsewhere — a real oversell
        if _renamed(fill):
            back = [c for c in spare if _renamed(c) and c.tx.ticker == fill.tx.ticker]
            spare = [c for c in spare if not any(c is b for b in back)]
            for c in back:
                c.issues = [
                    replace(i, field="ticker", key="validate.renamed_needed")
                    if i.field == RENAMED else i
                    for i in c.issues
                ]
            continue
        spare.remove(fill)
        fill.issues = [i for i in fill.issues if i.field not in _DUPE_FIELDS]


def _renamed(c: Checked) -> bool:
    return any(i.field == RENAMED for i in c.issues)


def _near_duplicate(c: Checked) -> bool:
    return any(i.field == NEAR_DUPLICATE for i in c.issues)


# ------------------------------------------------------------------ cross-row checks
def _check_oversells(
    checked: list[Checked],
    prior: list[Transaction],
    splits: SplitLookup | None = None,
) -> None:
    """Mark every sell that overshoots the position it is selling from.

    Two replays when a shortfall turns up and a split lookup is available:
    the first names the tickers whose arithmetic doesn't close, the second
    checks it again with whatever corporate splits Yahoo knows about those
    tickers added to the batch. A statement that prints trades only (a bank
    PDF, most CSV exports) is the common case, and there the missing 20:1 is
    the whole shortfall — see `_market_splits`.
    """
    names = _one_name(checked, prior)
    short = _replay(checked, prior, names)
    if short and splits is not None:
        added = _market_splits(short, checked, prior, splits)
        if added:
            checked.extend(added)
            short = _replay(checked, prior, names)
    for c, q in short:
        # An overlapping re-export is the reader's everyday path and the
        # duplicate check already drops it; a sale the book cannot cover is
        # not — it is a missing buy, transfer or split upstream.
        consistency.report(
            "oversold",
            source="import",
            ticker=c.tx.ticker,
            key=c.tx.date,
            over=consistency.ratio(c.tx.quantity, q),
        )
        c.issues.append(
            Issue(
                "error",
                "quantity",
                "validate.oversell",
                {
                    "quantity": f"{c.tx.quantity:g}",
                    "held": f"{q:.4f}",
                    "date": c.tx.date,
                },
            )
        )


def _one_name(checked: list[Checked], prior: list[Transaction]) -> dict[str, str]:
    """ticker -> the label its security replays under, where the two differ.

    DEGIRO books ServiceNow as US81762P1021 and IBKR sells it as NOW: counted
    apart, a sale between the departure and the arrival finds no shares. The
    same `transfers.relabel` positions.build replays under, so a sale refused
    here is one the book could not replay either.
    """
    rows = [*prior, *(c.tx for c in checked)]
    return {
        t.ticker: named.ticker
        for t, named in zip(rows, transfers.relabel(rows), strict=True)
        if named.ticker != t.ticker
    }


def _replay(
    checked: list[Checked],
    prior: list[Transaction],
    names: dict[str, str] | None = None,
    departures: bool = False,
) -> list[tuple[Checked, float]]:
    """Replay quantities per security over prior + new rows in date order.

    `names` puts a security's labels on one (`_one_name`, asked here when the
    caller has no use for the answer itself).

    Returns (row, held) for every batch sell larger than the position at that
    point — nothing is mutated, so the caller can replay again after adding
    rows.

    `departures` counts a batch `transfer_out` larger than the position too.
    The leg moves no shares in the replay, but it is the source broker stating
    how many it held, so a fill dropped as a duplicate shows up there when no
    sale follows it — a DEGIRO book moved whole to IBKR ends in transfers, not
    sales. Only the rescue asks for it: a departure short of its lots is
    routinely history from before the statement's first row, and the pairing
    rule already leaves such a lot open, so it is no oversell to reject.
    """
    names = _one_name(checked, prior) if names is None else names
    # A merger's arrival counts in shares, not its ratio (mergers.resolve).
    events: list[tuple[str, int, Transaction, Checked | None]] = [
        (t.date, t.id or 0, t, None) for t in mergers.resolve(list(prior))
    ]
    # Batch rows have no id yet; a large sort key keeps them after ledger rows
    # on the same date, matching how positions.py will replay them post-commit.
    events += [(c.tx.date, 10**9 + i, c.tx, c) for i, c in enumerate(checked)]
    events = [
        (day, n, replace(t, ticker=names[t.ticker]) if t.ticker in names else t, c)
        for day, n, t, c in events
    ]

    # Same rule positions.build replays under (stocks.portfolio.transfers): a
    # transfer out that has its arrival somewhere in the book moved the shares
    # rather than disposing of them, so neither leg changes what is held and
    # only an arrival nothing accounts for adds shares.
    rows = [e[2] for e in events]
    opening = dict(zip(map(id, rows), transfers.opening(rows), strict=True))
    todays = dict(zip(map(id, rows), transfers.in_todays_shares(rows), strict=True))
    held: dict[str, float] = defaultdict(float)
    short: list[tuple[Checked, float]] = []
    for _, _, tx, c in sorted(events, key=lambda e: (e[0], e[1])):
        # Neither a quarantined row nor one dropped as a duplicate reaches the
        # ledger, so neither may prop up a sale here (Validation.fresh).
        if c and (c.errors or c.duplicate):
            continue
        q = held[tx.ticker]
        if tx.action == "buy":
            held[tx.ticker] = q + tx.quantity
        elif tx.action == "sell":
            if tx.quantity - q > 1e-6 and c is not None and dust.exceeds(tx, q):
                short.append((c, q))
                continue
            # A sale a hair over is read as selling what is held (dust).
            held[tx.ticker] = max(q - tx.quantity, 0.0) if q > 1e-9 else q - tx.quantity
        elif tx.action == transfers.TRANSFER_OUT:
            if departures and tx.quantity - q > 1e-6 and c is not None:
                short.append((c, q))
        elif tx.action == transfers.TRANSFER_IN:
            # Netted in today's shares, added in the leg's own (a split
            # between the legs: transfers.in_todays_shares).
            held[tx.ticker] = q + opening[id(tx)] / todays[id(tx)]
        elif tx.action == "split" and tx.quantity > 0:
            held[tx.ticker] = q * tx.quantity
        elif tx.action == ledger.MERGER_IN:
            held[tx.ticker] = q + tx.quantity
        elif tx.action == ledger.MERGER_OUT:
            held[tx.ticker] = 0.0
    return short


def _market_splits(
    short: list[tuple[Checked, float]],
    checked: list[Checked],
    prior: list[Transaction],
    splits: SplitLookup,
) -> list[Checked]:
    """Split rows the shortfall tickers need, from Yahoo's corporate actions.

    Only splits dated inside the window the book already covers for that
    ticker — from its first row (ledger or batch) to the sell that overshot —
    are taken: a split that predates the first buy changed nothing the user
    holds, and one after the last sell can't be what made it overshoot. Rows
    the ledger or the batch already carries for that day are left alone, so
    re-importing an overlapping export doesn't stack two 20:1s.

    Reverse splits are skipped: they shrink a position, so they can never be
    the reason a sell came up short.
    """
    have = {(t.date, t.ticker) for t in prior if t.action == "split"}
    have |= {(c.tx.date, c.tx.ticker) for c in checked if c.tx.action == "split"}
    rows: list[Checked] = []
    # Only what was bought can have split: a statement that opens on its sales
    # (a new export of an old account) has nothing here to multiply.
    owned = {
        t.ticker
        for t in (*prior, *(c.tx for c in checked))
        if t.quantity and t.action not in ("sell", "transfer_out", "dividend")
    }
    asked = sorted({c.tx.ticker for c, _ in short} & owned)
    if not asked:
        return rows
    # Side by side: each is a download, and a statement can be short of many.
    with ThreadPoolExecutor(max_workers=min(len(asked), _SPLIT_WORKERS)) as pool:
        answers = {ticker: pool.submit(splits, ticker) for ticker in asked}
    for ticker, answer in answers.items():
        mine = [t for t in prior if t.ticker == ticker]
        mine += [c.tx for c in checked if c.tx.ticker == ticker]
        first = min(t.date for t in mine)
        last = max(c.tx.date for c, _ in short if c.tx.ticker == ticker)
        try:
            events = answer.result() or []
        except Exception:  # a lookup that can't answer leaves the error standing
            continue
        currency = next((t.currency for t in mine if t.currency), "USD")
        for raw_day, raw_ratio in events:
            day, ratio = _iso_date(str(raw_day)), float(raw_ratio)
            if ratio <= 1 or not (first <= day <= last) or (day, ticker) in have:
                continue
            rows.append(
                Checked(
                    tx=Transaction(
                        date=day,
                        ticker=ticker,
                        action="split",
                        quantity=ratio,
                        currency=currency,
                        note=f"{ratio:g}:1 split (Yahoo corporate action)",
                    ),
                    issues=[
                        Issue(
                            "warning",
                            "split",
                            "validate.split_added",
                            {"ratio": f"{ratio:g}", "date": day},
                        )
                    ],
                )
            )
    return rows


def _check_snapshot(c: Checked, prior: list[Transaction]) -> None:
    """An IBKR holdings line the book already accounts for is not added again.

    A holdings line is a balance, not a purchase (stocks.portfolio.ibkr). When
    the book already holds those shares, importing it books them a second time.
    A different count is not imported either: the statement and the trades
    disagree, and the person decides which one is right before any share lands.
    Nothing held is a new arrival and passes.
    """
    t = c.tx
    if t.action != transfers.TRANSFER_IN or not t.note.startswith(SNAPSHOT_NOTE):
        return
    # The same security can sit under its broker's ISIN (DEGIRO books NOW as
    # US81762P1021), and the holdings line names that ISIN in its note.
    isin = t.note[len(SNAPSHOT_NOTE):].strip()
    labels = {t.ticker} | ({isin} if _ISIN.fullmatch(isin) else set())
    held = sum(_held_at(prior, label, t.date) for label in labels)
    if held <= 1e-6:
        return
    same = abs(held - t.quantity) <= 1e-6 * max(1.0, held)
    c.issues.append(
        Issue(
            "warning",
            SNAPSHOT_OVERLAP,
            "validate.snapshot_duplicate" if same else "validate.snapshot_overlap",
            {
                "ticker": t.ticker,
                "date": t.date,
                "quantity": f"{t.quantity:g}",
                "held": f"{held:g}",
            },
        )
    )


def _dupe_key(t: Transaction) -> tuple:
    # A dividend is the same payment when the same cash arrived: a Revolut row
    # prints the net, and the book holds it as gross less withheld once the
    # withholding is put back (`portfolio.heal`).
    price = t.price - t.fee if t.action == "dividend" else t.price
    return (t.date, _label(t.ticker), t.action, round(t.quantity, 6), round(price, 4))


_HK_SHORT = re.compile(r"^(\d{1,3})\.HK$")


def _label(ticker: str) -> str:
    """A ticker as the duplicate checks compare it: a Hong Kong number booked
    before the importer padded it (700.HK) is the row it writes now (0700.HK)."""
    short = _HK_SHORT.match(ticker)
    return f"{short.group(1).zfill(4)}.HK" if short else ticker


def _gross_dividend_seen(t: Transaction, seen: set) -> bool:
    """A dividend whose gross is already booked with no withholding on it.

    The key above nets the fee off, so the same payment read once without its
    tax (a free-form reader) and once with it (a parser that pairs the tax
    line) would differ by exactly the tax and book twice.
    """
    if t.action != "dividend" or not t.fee:
        return False
    key = (t.date, _label(t.ticker), t.action, round(t.quantity, 6), round(t.price, 4))
    return key in seen


def _loose_key(t: Transaction) -> tuple:
    """_dupe_key without the price — the same trade however it was priced."""
    return (t.date, _label(t.ticker), t.action, round(t.quantity, 6))


def _quantified(t: Transaction) -> bool:
    return t.action in _QUANTIFIED and t.quantity > 0


def _iso_date(value: str) -> str:
    return value.split("T", 1)[0].split(" ", 1)[0]
