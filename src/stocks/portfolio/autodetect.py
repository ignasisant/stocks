"""Work out which parser an uploaded statement needs, without asking.

The Import page has the user pick their broker first; the assistant can't —
a file arrives in chat with nothing but its name. So every registered parser
whose extensions match is simply *tried*, and the first one that yields
transactions wins.

Order is by strictness, not by registry position. Most parsers key off exact
headers (Trading 212, DEGIRO, IBKR, ClickTrade) and decline anything they
don't own, so they go first in whatever order the registry lists them. Three
resolve their columns by *alias* and are permissive enough to claim each
other's files — generic.py, Revolut stocks and Revolut crypto — so they go
last, and only after their distinctive header has been sighted. That check is
not cosmetic: without it a Revolut *stock* statement is claimed by the crypto
parser, which imports NVO as the pair NVO-USD, and a ledger-format CSV is
claimed by the stock one, which drops its fees and notes.

That is the whole reason detection can't just reuse the registry order the
Import page shows: there the user has already said which broker it is.

Whatever no parser claims falls through to llm_map: one cheap call names the
columns, and the rows are converted in Python. That fallback is the reason an
arbitrary broker Excel or a hand-kept spreadsheet can be imported at all.

Detection is read-only — the caller still validates (validate.py) and previews
before anything reaches the ledger, exactly as the Import page does.

`read` is the order both HTTP surfaces use — the Import page and a file
attached to the chat: the parsers read every statement, and the model reads
it too, as the check on them. A parser that owns the file is exact where the
model is approximate (its fees, its split and sign rules, its broker note),
so it keeps the file whenever it found at least as many rows, or gave an
account of every line — a row, or a skip with its reason, as a crypto
export's staking rewards are. The model wins only when it found more and the
parser left lines unexplained — which is what a broker changing its layout
under a parser looks like — and that case is logged, because it is a parser
that needs fixing. `detect` is the older order (parsers, then the model for
what none owns).

A parser can also close the file to every other reader (`ParseResult.final`):
it knows the layout and which numbers in it are not to be trusted, and the
model would book them.

The parsers go first because they are instant and the model is not. A
parser that accounted for every line is not second-guessed at all — no
model call. One that read the file without that proof waits for the model
only `MODEL_WAIT_S`: past that the parser's rows stand, rather than holding
the upload behind a free chain that is queueing on rate limits (a 53-row
Revolut PDF once took 204 s to preview, every one of them spent on a model
read that found 9 rows and lost). The late read goes on in the background, up
to `MODEL_LATE_S`, and is remembered if it finishes, so the reader's next
preview of the same file gets the full comparison. A file no parser read waits
for the model in full: there it is the only reader.
"""

from __future__ import annotations

import contextvars
import copy
import hashlib
import json
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any

from stocks import llm, obs, progress
from stocks.portfolio import formats, llm_map, platforms, statement
from stocks.portfolio.statement import ParseResult

if TYPE_CHECKING:
    from stocks.llm import Provider

LLM_KEY = "llm"  # the "platform" recorded for a mapped import

# Parsers that accept a file on loose evidence, tried after every strict one.
# Anything not listed here is strict by assumption, which is the safe default:
# a new parser is tried early and simply declines files it doesn't own.
_LOOSE = ("generic", "revolut", "revolut_crypto")

# Header that must be present before a permissive parser is even tried — the
# one column that tells these three formats apart, since their alias resolvers
# won't. Checked on CSV and workbook headers only; the strict parsers need no fingerprint,
# and a file whose header can't be read is passed through rather than blocked.
_FINGERPRINT = {
    "generic": {"date", "ticker", "action"},
    "revolut": {"ticker", "price per share"},
    "revolut_crypto": {"symbol", "value"},
}


def _summarise(declined: dict[str, str]) -> str:
    """`degiro:KeyError, generic:no rows` — one flat log field, not a nesting."""
    return ", ".join(f"{k}:{v}" for k, v in declined.items())


@dataclass(frozen=True)
class Detected:
    """What the file turned out to be, and what came out of it."""

    result: ParseResult
    platform: str  # a platforms.py key, or LLM_KEY
    label: str  # display name for the preview ("Trading 212", "Column mapping")
    # What the document turned out to be (llm_map.KIND_*). "positions" is the
    # one worth telling the user about: a portfolio report holds no dated
    # movements, so "nothing to import" is the right answer, not a failure.
    kind: str = llm_map.KIND_NONE
    # True when the model was never reached, so the file was never judged.
    unavailable: bool = False
    # How a mapped export was read (`llm_map.Extraction`): the mapping, and
    # the file's columns by name. Empty for a dedicated parser and for a PDF.
    mapping: dict | None = None
    columns: tuple[str, ...] = ()
    # A holdings snapshot's lines (`llm_map.holdings_rows`): what the file
    # says is held, undated — the reader dates each one before it is a buy.
    holdings: tuple[dict, ...] = ()
    # A known broker's export whose columns changed: `platform`, and as header
    # names what was `missing` and what was `linked` in its place.
    drift: dict[str, str] | None = None
    # As in `llm_map.Extraction`: the reading, what to ask of the reader, and
    # whether it was read as an earlier statement was.
    recipe: dict | None = None
    asks: tuple[formats.Ask, ...] = ()
    recalled: bool = False

    @property
    def recognised(self) -> bool:
        return bool(self.result.transactions)


def _extension(filename: str) -> str:
    _, _, ext = filename.lower().rpartition(".")
    return ext


# A file's first bytes and the extensions that already agree with them. A
# phone's share sheet or a "Save as" can hand over an Excel workbook or a PDF
# named .csv (a Revolut statement did, 2026-11-11), and every reader here
# picks its format by the extension — the CSV reader then chokes on the zip
# with "new-line character seen in unquoted field".
_MAGIC = (
    (b"PK\x03\x04", ("xlsx", "xlsm"), "xlsx"),
    (b"%PDF", ("pdf",), "pdf"),
)


def _true_name(filename: str, data: bytes) -> str:
    """The filename with the extension its contents call for."""
    for magic, agree, ext in _MAGIC:
        if data.startswith(magic) and _extension(filename) not in agree:
            stem = filename.rpartition(".")[0] if "." in filename else filename
            return f"{stem}.{ext}"
    return filename


def _headers(filename: str, data: bytes) -> set[str]:
    """The CSV's or workbook's header names, lowercased — empty for anything
    else."""
    if not filename.lower().endswith((".csv", ".xlsx", ".xlsm")):
        return set()
    grid = llm_map.read_grid(filename, data)
    return {c.strip().lower() for c in (grid[0] if grid else [])}


def _cascade() -> list:
    """Every platform, strict parsers first, the permissive ones last."""
    by_key = {p.key: p for p in platforms.PLATFORMS}
    strict = [p for p in platforms.PLATFORMS if p.key not in _LOOSE]
    return strict + [by_key[k] for k in _LOOSE if k in by_key]


def _order(prefer: str | None) -> list:
    """The cascade, with the platform the reader named tried first."""
    cascade = _cascade()
    if not prefer:
        return cascade
    return ([p for p in cascade if p.key == prefer]
            + [p for p in cascade if p.key != prefer])


def _parsers(filename: str, data: bytes, prefer: str | None = None,
             drifted: dict[str, ParseResult] | None = None,
             ) -> tuple[Detected | None, Detected | None, dict[str, str]]:
    """The first parser that yields transactions, or owns the file (`final`).

    Also returns what the `prefer` platform made of the file when it found
    nothing to import — its skipped lines, or the error it raised, say why,
    which beats "nothing recognised" when the model found nothing either — and
    why each parser passed on it.

    `prefer` only reorders: the permissive parsers still need their
    fingerprint, because on the Import page the platform is preselected and
    naming it is not proof the file is from it. A named parser whose
    fingerprint is missing still runs, for its reason only: "missing column
    date" is what the reader who picked it needs to hear.
    """
    ext = _extension(filename)
    head = _headers(filename, data)
    # Why each parser passed on the file. A decline is ordinary — that is how
    # the cascade works — but when *every* parser declines, the fingerprint
    # carries this as the record of what each one objected to.
    declined: dict[str, str] = {}
    quiet: Detected | None = None
    for platform in _order(prefer):
        if ext not in platform.file_types:
            continue
        need = _FINGERPRINT.get(platform.key)
        foreign = bool(need and head and not need <= head)
        if foreign and platform.key != prefer:
            continue
        try:
            result = platform.parse(filename, data)
        except Exception as exc:  # noqa: BLE001 — a choking parser has declined
            declined[platform.key] = type(exc).__name__
            if platform.key == prefer:
                quiet = Detected(ParseResult(skipped=[{
                    "row": 0, "type": "file",
                    "reason": f"{platform.label} could not read this file: {exc}"[:300],
                }]), platform.key, platform.label)
            continue
        if drifted is not None and platform.key not in _LOOSE and (
                result.missing or result.linked):
            drifted[platform.key] = result
        if foreign:
            # The named parser, on a file without its headers: run for its own
            # account of what is missing ("no date column"), never for rows.
            if result.skipped:
                quiet = Detected(ParseResult(skipped=result.skipped),
                                 platform.key, platform.label)
            declined[platform.key] = "no fingerprint"
            continue
        if result.transactions or result.final:
            _number_lines(result)
            return (Detected(result, platform.key, platform.label,
                             llm_map.KIND_TRADES), quiet, declined)
        if platform.key == prefer:
            # Not even a skipped line is a file from another platform or the
            # wrong export, and saying so beats "nothing recognised".
            quiet = Detected(result if result.skipped else ParseResult(skipped=[{
                "row": 0, "type": "file",
                "reason": f"{platform.label} found no transactions in this file",
            }]), platform.key, platform.label)
        declined[platform.key] = "no rows"
    return None, quiet, declined


def _number_lines(result: ParseResult) -> None:
    """Mark each row as a line of its own (`Transaction.line`): a parser walks
    the file once and never reads one line as two trades."""
    for n, tx in enumerate(result.transactions):
        tx.line = str(n)


# Which field of a model's mapping answers for a parser's missing column.
_FIELD_OF = {"time": "date", "datetime": "date", "action": "action",
             "type": "action", "ticker": "ticker", "symbol": "ticker",
             "shares": "quantity", "price": "price", "amount": "amount",
             "currency": "currency"}


def _completed(filename: str, data: bytes, key: str, refused: ParseResult,
               mapping: dict | None) -> Detected | None:
    """The broker's own parser, given the columns it missed by the model.

    The model names the columns that moved and nothing else: the parser keeps
    its broker's rules on fees, currencies and splits, and its check of every
    trade against its total, which is what a wrongly named column fails.
    """
    if not mapping or mapping.get("header_row") or _extension(filename) != "csv":
        return None
    grid = llm_map.read_grid(filename, data)
    names: dict[str, str] = {}
    used = {h.strip() for h in refused.used}
    for column, expected in refused.missing.items():
        i = mapping["columns"].get(_FIELD_OF.get(column, ""))
        if i is None or i >= len(grid[0]) or grid[0][i].strip() in used:
            return None  # unnamed, or a column the parser already reads
        names[grid[0][i].strip()] = expected
    if len(names) < len(refused.missing):
        return None  # one column cannot stand in for two
    platform = platforms.by_key(key)
    text = statement.renamed(statement.decode(data), names)
    try:
        result = platform.parse(filename, text.encode())
    except Exception:  # noqa: BLE001 — the model's own read still stands
        return None
    if not result.transactions:
        return None
    _number_lines(result)
    result.linked = {k: n for k, n in zip(refused.missing, names, strict=True)}
    return Detected(result, key, platform.label, llm_map.KIND_TRADES)


def _drift(key: str, refused: ParseResult, found: ParseResult) -> dict[str, str]:
    return {"platform": key, "missing": ", ".join(refused.missing.values()),
            "linked": ", ".join(f"{k}:{h}" for k, h in found.linked.items())}


def _mapped(found: llm_map.Extraction) -> Detected:
    return Detected(found.result, LLM_KEY, found.label, found.kind,
                    found.unavailable, found.mapping, found.columns, found.holdings,
                    recipe=found.recipe, asks=found.asks, recalled=found.recalled)


def _nothing() -> Detected:
    return Detected(
        ParseResult(skipped=[{
            "row": 0, "type": "file",
            "reason": "no parser recognised this file",
        }]),
        LLM_KEY, "",
    )


def detect(filename: str, data: bytes, provider: Provider | None = None,
           api_key: str = "", mapping: dict | None = None) -> Detected:
    """Parse an uploaded statement with whichever parser understands it.

    `provider` enables the column-mapping fallback; without one, an
    unrecognised file comes back empty with a skip reason, never guessed at.
    `mapping` is a reader's correction of how the fallback read this same file:
    the parsers already declined it, so it goes straight to being applied.
    """
    filename = _true_name(filename, data)
    if mapping is not None:
        return _mapped(llm_map.extract(filename, data, provider, api_key,
                                       mapping=mapping))
    ext = _extension(filename)
    parsed, _quiet, declined = _parsers(filename, data)
    if parsed is not None:
        obs.event("import.detect", winner=parsed.platform, ext=ext,
                  declined=_summarise(declined))
        return parsed

    obs.warn("import.detect", winner=None, ext=ext, declined=_summarise(declined),
             fallback="llm" if provider is not None else "none")

    if provider is None:
        return _nothing()
    return _mapped(llm_map.extract(filename, data, provider, api_key))


# ---------------------------------------------------------------- model first
# A statement is read twice by the model if nothing remembers the first read:
# the page previews again when the wipe box is ticked or the ledger moves, and
# a PDF costs up to MAX_PDF_CALLS calls a read. The rows, not the bytes, are
# kept — in memory, for minutes, under the account that uploaded them — and a
# read the model never answered is not kept at all, so an outage does not
# outlive itself.

MODEL_TTL_S = 600.0
MODEL_MAX = 32

# How long a parser's read waits for the model's check before it stands alone.
MODEL_WAIT_S = 20.0

# And how long that read may take in all, waited for or not. By then the rows
# are usually committed: on 2026-12-30 one went on for six minutes after them,
# through every free model the whole app shares, and ended as an ERROR.
MODEL_LATE_S = 60.0

_model_memo: OrderedDict[tuple, tuple[float, llm_map.Extraction]] = OrderedDict()
_model_lock = threading.Lock()


def forget() -> None:
    """Drop every remembered model read (tests; nothing else needs it)."""
    with _model_lock:
        _model_memo.clear()


def _model_read(filename: str, data: bytes, provider: Provider | None,
                api_key: str, scope: str, fiat: str = "",
                guess: bool = False,
                using: formats.Using | None = None) -> llm_map.Extraction | None:
    """The model's reading of the file, or None when there is no model.

    A model read that raises is a model that could not read: it comes back
    `unavailable`, never as an exception, because the parsers can still read
    the file without it. With no model, a crypto export whose header is a
    known one is still read (`llm_map.preset_read`): that needs none. With
    `guess` too — no parser read the file at all — it is read from its own
    headers and cells (`llm_map.extract` with no provider), so an export from
    a broker no parser knows still imports. Never beside a parser's read: a
    guess must not outvote the parser built for the file.
    """
    key = (scope, hashlib.sha256(data).hexdigest(), _extension(filename),
           getattr(provider, "id", ""), fiat, guess,
           # What the read was told is part of what it answers.
           json.dumps(asdict(using), sort_keys=True) if using else "")
    now = time.monotonic()
    if scope:
        with _model_lock:
            hit = _model_memo.get(key)
            if hit is not None and now - hit[0] < MODEL_TTL_S:
                _model_memo.move_to_end(key)
                return copy.deepcopy(hit[1])
    try:
        if provider is None and guess:
            found = llm_map.extract(filename, data, None, fiat=fiat, using=using)
        elif provider is None:
            found = llm_map.preset_read(filename, data, fiat)
        else:
            found = llm_map.extract(filename, data, provider, api_key, fiat=fiat,
                                    using=using)
    except Exception as exc:  # noqa: BLE001 — the parsers still get their turn
        obs.warn("import.read.model_failed", error_type=type(exc).__name__,
                 ext=_extension(filename))
        if provider is None:
            return None
        return llm_map.Extraction(ParseResult(skipped=[{
            "row": 0, "type": "file",
            "reason": f"the assistant could not read this file: {exc}"[:300],
        }]), unavailable=True)
    if found is None:
        return None
    if scope and not found.unavailable and llm.time_left() > 0:
        with _model_lock:
            _model_memo[key] = (now, copy.deepcopy(found))
            _model_memo.move_to_end(key)
            while len(_model_memo) > MODEL_MAX:
                _model_memo.popitem(last=False)
    return found


def _model_read_within(wait: float, *args: Any) -> tuple[llm_map.Extraction | None, bool]:
    """`_model_read` given `wait` seconds: its answer, and whether it was late.

    A late read is not cancelled — it runs on, in the caller's context (the
    obs binding names whose upload it is), and lands in the memo for the
    next read of the same bytes. Until `MODEL_LATE_S`: one cut there may lack
    pages, so it is not remembered."""
    box: dict[str, llm_map.Extraction | None] = {}
    done = threading.Event()
    ctx = contextvars.copy_context()

    def bounded() -> llm_map.Extraction | None:
        with llm.give_up_after(MODEL_LATE_S):
            return _model_read(*args)

    def run() -> None:
        try:
            box["found"] = ctx.run(bounded)
        finally:
            done.set()

    threading.Thread(target=run, name="import-model-read", daemon=True).start()
    if not done.wait(wait):
        return None, True
    return box.get("found"), False


# Parsers that read a workbook through `llm_map.read_grid`, so its line count
# is theirs too. ClickTrade opens the first sheet itself, which need not be
# the sheet `read_grid` picks.
_GRID_READERS = frozenset({"revolut"})


def _every_line(filename: str, data: bytes, found: Detected) -> bool:
    """Whether the parser gave an account of every line of the file: a row,
    or a skip with its reason. Then it missed nothing, and a model that found
    more rows made them up — a Revolut crypto export is 34 trades and 437
    staking rewards the parser leaves out on purpose, which a model books
    as 742 buys and dividends. Only for a CSV, the one format whose lines
    are the rows, and a workbook read as one (`_GRID_READERS`)."""
    ext = _extension(filename)
    if ext != "csv" and not (ext in ("xlsx", "xlsm")
                             and found.platform in _GRID_READERS):
        return False
    result = found.result
    lines = len(llm_map.read_grid(filename, data)) - 1  # less the header
    told = sum(1 for s in result.skipped if isinstance(s.get("row"), int)
               and s["row"] > 0)
    return lines > 0 and len(result.transactions) + told >= lines


def _found(read: Detected) -> None:
    """Tell a reader waiting on the import what is in the file so far."""
    rows = len(read.result.transactions) or len(read.holdings)
    if rows:
        progress.note(rows=rows)
    if rows and read.platform != LLM_KEY:
        progress.note(source=read.label)


def read(filename: str, data: bytes, provider: Provider | None = None,
         api_key: str = "", *, prefer: str | None = None,
         mapping: dict | None = None, scope: str = "",
         fiat: str = "", using: formats.Using | None = None) -> Detected:
    """Read a statement with the parsers and the model as their check.

    The reconciling rule, and when the model is skipped or not waited for,
    are in the module docstring. When the
    model wins over a parser that also read the file, the rows take that
    parser's broker, because the parser recognising the layout is evidence of
    where it came from that the model's rows do not carry.

    `prefer` is the platform the reader named, tried before the cascade.
    `mapping` is a reader's correction of the model's column mapping: applied
    as given, with no model call and no second opinion. `scope` names whose
    read this is (the account's directory), which is what lets a repeat read
    of the same bytes reuse the model's answer; empty, nothing is remembered.
    `fiat` is the account's currency, for a crypto export that names none.
    `using` is what the model's read starts out knowing (`formats.Using`).
    Without a provider this is the parsers alone, plus the crypto exports
    whose header is a known one.
    """
    filename = _true_name(filename, data)
    if mapping is not None:
        return _mapped(llm_map.extract(filename, data, provider, api_key,
                                       mapping=mapping))
    drifted: dict[str, ParseResult] = {}
    parsed, quiet, declined = _parsers(filename, data, prefer, drifted)
    complete = parsed is not None and (
        parsed.result.final or _every_line(filename, data, parsed))
    if parsed is not None:
        _found(parsed)
    if not complete:
        progress.step("check")
    model_read = "done"
    if complete:
        model, model_read = None, "skipped"
    elif parsed is not None and provider is not None:
        model, late = _model_read_within(MODEL_WAIT_S, filename, data, provider,
                                         api_key, scope, fiat, False, using)
        if late:
            model_read = "late"
    else:
        model = _model_read(filename, data, provider, api_key, scope, fiat,
                            guess=parsed is None, using=using)
    if parsed is None and model is not None:
        for key, refused in drifted.items():
            if refused.missing and (
                    done := _completed(filename, data, key, refused, model.mapping)):
                parsed = done
                complete = _every_line(filename, data, done)
                break
    by_model = len(model.result.transactions) if model is not None else 0
    by_parser = len(parsed.result.transactions) if parsed is not None else 0

    if parsed is not None and (by_parser >= by_model or complete):
        winner = parsed
    elif model is not None and by_model:
        winner = _mapped(model)
        origin = platforms.detected_broker(parsed.result.transactions) if parsed else ""
        if origin:
            winner = replace(winner, result=ParseResult(
                transactions=platforms.stamp_broker(model.result.transactions, origin),
                skipped=model.result.skipped,
            ))
    elif model is not None and model.kind == llm_map.KIND_POSITIONS:
        winner = _mapped(model)
    elif quiet is not None:
        # The parser's own account of every line it left out, and whether the
        # model was ever asked — "the assistant is down" is not "this file
        # holds nothing".
        winner = replace(quiet, unavailable=model is not None and model.unavailable)
    elif model is not None:
        winner = _mapped(model)
    else:
        winner = _nothing()
    if parsed is not None and winner is not parsed and parsed.result.isins:
        # The parser's read of the holdings table rides along whoever won: an
        # ISIN beside a code is the statement naming the security outright,
        # and the model's rows do not carry it.
        winner = replace(winner, result=replace(
            winner.result, isins={**parsed.result.isins, **winner.result.isins},
        ))

    _found(winner)
    for key, refused in drifted.items():
        if parsed is None or parsed.platform == key:
            winner = replace(winner, drift=_drift(
                key, refused, parsed.result if parsed else refused))

    fields: dict[str, Any] = {
        "winner": winner.platform if winner.recognised else None,
        "ext": _extension(filename),
        "model": by_model,
        "parser": by_parser,
        "parser_key": parsed.platform if parsed is not None else "",
        "unavailable": bool(model is not None and model.unavailable),
        "model_read": model_read,
        "declined": _summarise(declined),
    }
    if winner.recognised or winner.holdings:
        obs.event("import.read", **fields)
    else:
        obs.warn("import.read", **fields)
    if by_parser and winner.platform == LLM_KEY:
        # A parser read the file and read less of it than the model did: the
        # layout has moved under it, and the rows it missed are the evidence.
        obs.warn("import.read.parser_behind", **fields)
    return winner


def supported_types() -> tuple[str, ...]:
    """Every extension any parser accepts — what the uploader should allow."""
    seen = {t for p in platforms.PLATFORMS for t in p.file_types}
    # llm_map reads these even unrecognised: a bank's ".xls" is as often an
    # HTML table or a CSV under that name as a real workbook.
    seen.update({"xlsx", "xls", "ods", "pdf", "csv", "tsv", "txt", "html", "htm"})
    return tuple(sorted(seen))
