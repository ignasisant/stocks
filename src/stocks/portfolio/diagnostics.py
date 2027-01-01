"""What a failed import looked like, with the user's data taken out of it.

A statement that won't import is a bug report we never receive: the reader
sees a red box, closes the tab, and the only way to fix the parser has been to
ask them for the file — which means asking for their whole trading history.

This module is the way out. For fixing a parser you never need the *value*,
you need its *shape*: that the date was `03-01-2023` matters only because it
tells you the separator is a dash, there are three components, and the first
one runs past 12 so it is a day and not a month. `99-99-9999` says all three.

So every value that would otherwise escape is mapped digit -> 9, lower -> a,
upper -> A, with punctuation left alone. What survives is the format, which is
the whole diagnosis; what goes is the content. The column headers are kept
verbatim — they are the broker's schema, not the reader's data, and they are
the single most useful field here (nothing in the codebase records them today:
statement.parse_csv names only the columns it *missed*).

Two sinks, deliberately redundant, the same pair stocks.web.feedback uses:

* an obs event per attempt, so `stocks logs stats --event import.parse` gives
  frequency per broker with no extra tooling;
* for the failures only, a JSON fingerprint under data/imports/ mirrored to the
  bucket, which outlives Cloud Logging's 30 days and is what `stocks imports
  replay` reconstructs a synthetic statement from.

A signed-in account's failed file is also kept itself, encrypted, for fifteen
days (stocks.portfolio.failed_files); the fingerprint names it under `raw`.

Nothing here raises. It runs on the failure path, where a second exception
would cost us the report we came for.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from stocks import atomic, obs, storage
from stocks.config import DATA_DIR
from stocks.portfolio import statement
from stocks.portfolio.revolut import DIV_TAX_PAIRED
from stocks.portfolio.validate import SPLIT_BOOKED

if TYPE_CHECKING:
    from stocks.portfolio.statement import ParseResult
    from stocks.portfolio.validate import Validation

DIAGNOSTICS_DIR = DATA_DIR / "imports"

# A masked value keeps its shape, so a runaway cell (a pasted note, a whole
# description column) would be recorded at full length for no extra insight.
MAX_VALUE = 64
MAX_HEADERS = 60
MAX_HEADER_LEN = 80
# Distinct reason strings only; a 5000-row statement that breaks the same way
# on every row is one finding, and its count carries the severity.
MAX_REASONS = 12
# Distinct type cells no parser knew ("Compra - Mercado"): the top ones are
# what a missing word in a parser's vocabulary looks like.
MAX_TYPES = 10


# ------------------------------------------------------------------- masking


def mask(value: object) -> str:
    """Replace every character class with a stand-in, keeping the layout.

    `1.845,60` -> `9.999,99`, `NL0010273215` -> `AA9999999999`. Irreversible,
    and with so few distinct outputs that it carries nothing to re-identify.
    """
    out = []
    for ch in str(value)[:MAX_VALUE]:
        if ch.isdigit():
            out.append("9")
        elif ch.isalpha():
            out.append("A" if ch.isupper() else "a")
        else:
            out.append(ch)
    return "".join(out)


# Every parser puts a user value into a reason string one of two ways: through
# `{v!r}`, which quotes it, or as a bare number. Both are masked in place, so
# the English around them survives and the message stays readable.
_QUOTED = re.compile(r"'([^']*)'|\"([^\"]*)\"")
_NUMBER = re.compile(r"\d[\d.,]*")
# Belt and braces for a parser written later that interpolates a code without
# quoting it: an ISIN is recognisable on sight and never anything but data.
_ISIN = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b")


def redact(reason: object) -> str:
    """A skip reason with its values masked and its words intact.

    `unrecognised date '03-01-2023'` -> `unrecognised date '99-99-9999'`
    `buy row inconsistent: 3 × 45.20 = 135.60 but total is 135.55 (0.0% off)`
    -> `buy row inconsistent: 9 × 99.99 = 999.99 but total is 999.99 (9.9% off)`
    """
    text = str(reason)
    text = _QUOTED.sub(lambda m: f"'{mask(m.group(1) or m.group(2) or '')}'", text)
    text = _ISIN.sub(lambda m: mask(m.group(0)), text)
    return _NUMBER.sub(lambda m: mask(m.group(0)), text)


def mask_digits(text: str) -> str:
    """Filename treatment: keep the brand hint, drop the account number.

    `Estado_cuenta_12345678.pdf` -> `Estado_cuenta_99999999.pdf`. Brokers name
    their exports predictably enough that the name is a clue worth keeping;
    the digits in it are the only part that identifies anybody.
    """
    return re.sub(r"\d", "9", str(text)[:MAX_VALUE])


# --------------------------------------------------------------- file shape


def _extension(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _decode(data: bytes) -> tuple[str, str]:
    """The text and which encoding read it.

    Walks statement.ENCODINGS so the fingerprint names the same encoding the
    parser actually used, rather than a second opinion that could disagree.
    """
    for encoding in statement.ENCODINGS:
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    last = statement.ENCODINGS[-1]
    return data.decode(last, errors="replace"), f"{last}/replace"


def _delimiter(text: str) -> str:
    """Whichever separator dominates the first lines.

    Deliberately the cheap count rather than csv.Sniffer: this must answer for
    a file the sniffer would raise on, and a tie resolved wrongly still tells
    us the two candidates were close.
    """
    sample = text[:4096]
    return max(",;\t|", key=sample.count)


def sniff(filename: str, data: bytes) -> dict:
    """Everything about the file's form that is knowable without its content.

    Every branch is guarded: a fingerprint missing a field beats no
    fingerprint at all.
    """
    ext = _extension(filename)
    out: dict = {
        "file": mask_digits(filename),
        "ext": ext,
        "bytes": len(data),
    }
    try:
        if ext in ("csv", "txt", "tsv"):
            text, encoding = _decode(data)
            delimiter = _delimiter(text)
            lines = text.splitlines()
            out["encoding"] = encoding
            out["delimiter"] = delimiter
            out["rows"] = max(len(lines) - 1, 0)
            if lines:
                out["headers"] = [
                    cell.strip()[:MAX_HEADER_LEN]
                    for cell in lines[0].split(delimiter)[:MAX_HEADERS]
                ]
        elif ext == "xlsx":
            out.update(_sniff_xlsx(data))
        elif ext == "pdf":
            out["encoding"] = "binary"
    except Exception as exc:  # noqa: BLE001 — a partial fingerprint still ships
        out["sniff_error"] = type(exc).__name__
    return out


def _sniff_xlsx(data: bytes) -> dict:
    import io

    import openpyxl  # deferred: only xlsx uploads pay the import

    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        sheet = book.worksheets[0]
        headers: list[str] = []
        for row in sheet.iter_rows(max_row=1, values_only=True):
            headers = [
                str(c).strip()[:MAX_HEADER_LEN]
                for c in row[:MAX_HEADERS]
                if c is not None
            ]
        return {
            "headers": headers,
            "rows": max((sheet.max_row or 1) - 1, 0),
            "sheets": len(book.worksheets),
        }
    finally:
        book.close()


# ------------------------------------------------------------------ rollups


# Skips a statement always carries, which say nothing about the parser: a
# Revolut statement's top-ups, a crypto export's staking moves. Counted apart
# (`routine`) so an import that read every trade and skipped only these is not
# filed as a failure — every Revolut PDF was. Worded exactly as the parsers
# word them (web/tx_text.py SKIP_REASONS lists the same strings for the reader).
ROUTINE_SKIPS = frozenset({
    "cash movement — not position-affecting",
    "reward — cash credit, not position-affecting",
    "interest — cash credit, not position-affecting",
    "currency conversion — not position-affecting",
    "moved in or out of staking — the same coins, no acquisition and no "
    "disposal; nothing to import",
    "accrued dividend — not cash yet; it imports from the Dividends section "
    "of the statement covering its pay date",
    "account fee — no position to book it on",
    "dividend reversal — cancels a payment in this file; neither is booked",
    "withholding tax — reversed by the broker; not applied",
    "withholding tax — applied as the fee on that day's dividend, for the "
    "double-tax credit",
    "deposit — cash into the account, not a position move",
    "withdrawal — cash out of the account, not a position move",
    "interest on the cash balance — not a position move",
    "adjustment — a cash-account correction, not a position move",
    "cash deposit, nothing to book",
    "cash withdrawal, nothing to book",
    "cash fee, nothing to book",
    "cash interest is not tracked",
    "currency exchange, no crypto",
    "moves coins inside the exchange, nothing to book",
    SPLIT_BOOKED,
    DIV_TAX_PAIRED,
})


# Reader accounts the browser suite creates (`e2e_<pid>_<n>_example_com_<hash>`,
# tests/e2e/conftest.py). They are not readers, and a run that reached a real
# store would bury the failures that are.
_TEST_ACCOUNT = re.compile(r"^e2e_\d+_\d+_")


def is_test_account(user: object) -> bool:
    """Whether a fingerprint's `user` slug belongs to the e2e suite."""
    return bool(_TEST_ACCOUNT.match(str(user)))


def benign(fp: dict) -> bool:
    """A stored fingerprint that records nothing but expected skips.

    `failed` decides this for a new attempt (and so whether it is kept at all);
    this asks it of an old one, filed before `routine` was counted — every
    Revolut statement with a top-up was. Judged from the reasons themselves,
    which carry no value, so the verdict needs no field the old files lack.
    """
    seen = fp.get("reasons") or {}
    return bool(
        fp.get("imported")
        and not fp.get("error_type")
        and not fp.get("rejected")
        and seen
        and set(seen) <= ROUTINE_SKIPS
    )


def reasons(
    result: ParseResult | None, limit: int | None = MAX_REASONS
) -> dict[str, int]:
    """Redacted skip reasons and how many rows each one took.

    A histogram, not a row list: 300 rows breaking the same way is one finding,
    and the count is what says how badly.

    Every skipped row is counted somewhere, so the counts always add up to
    `skipped`: a row that came back with no reason is filed as one (a parser
    bug worth seeing), and the reasons past `limit` are folded into one
    `(N other reasons)` bucket rather than dropped. `limit=None` keeps them
    all: the log line's `skip_reasons` names every one.
    """
    if result is None:
        return {}
    counts: dict[str, int] = {}
    for entry in result.skipped:
        key = redact(entry.get("reason") or NO_REASON)
        counts[key] = counts.get(key, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    if limit is None or len(ordered) <= limit:
        return dict(ordered)
    kept, rest = ordered[: limit - 1], ordered[limit - 1 :]
    return {**dict(kept), f"({len(rest)} other reasons)": sum(n for _, n in rest)}


# A skipped row a parser left without a reason. Every producer sets one
# (tests/test_import_diagnostics.py scans them); this is the safety net.
NO_REASON = "(no reason given)"


# The skip reasons that mean "this type cell named nothing the parser knows":
# the hand parsers' and the mapped readers' (llm_map, crypto_map) words.
_UNKNOWN_TYPE = ("unrecognised type", "unrecognised action",
                 "action not recognised", "transaction type not recognised")


def _vocabulary(cell: str) -> str:
    """A type cell as recorded: verbatim when it reads as a broker's word for
    an operation — a few words, no digits — masked like any value otherwise.

    "Compra - Mercado" is the broker's schema, as a header is, and masked it
    would say nothing ("Aaaaaa - Aaaaaaa"). A cell with digits, an address or
    a sentence in it is a column misread as the type, and that is data.
    """
    text = " ".join(cell.split())
    if not text:
        return "(empty)"
    words = text.split()
    if (len(text) <= 40 and len(words) <= 4 and "@" not in text
            and not any(ch.isdigit() for ch in text)):
        return text
    return mask(text)


def unknown_types(result: ParseResult | None) -> dict[str, int]:
    """The type cells no parser knew, and how many rows carried each.

    The reason alone ("unrecognised type — not imported" ×24) says a parser
    missed a word, never which: these are the words, the top MAX_TYPES.
    "(empty)" is a file with no type column at all, which is a different bug
    (prod 10-31: a holdings snapshot read under a preselected Revolut).
    """
    if result is None:
        return {}
    counts: dict[str, int] = {}
    for entry in result.skipped:
        if not str(entry.get("reason", "")).startswith(_UNKNOWN_TYPE):
            continue
        key = _vocabulary(str(entry.get("type") or ""))
        counts[key] = counts.get(key, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    return dict(ordered[:MAX_TYPES])


def issue_counts(validation: Validation | None) -> dict[str, int]:
    """Validation issues by catalog key (`validate.oversell`, …).

    Keys only, never `Issue.params` — the params are the ticker and the
    quantity, and the key alone already says what went wrong.
    """
    if validation is None:
        return {}
    counts: dict[str, int] = {}
    for checked in validation.checked:
        for issue in (*checked.errors, *checked.warnings):
            counts[issue.key] = counts.get(issue.key, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: kv[1], reverse=True))


# The one fact masking cannot carry: `99-99-9999` can't say whether the first
# component is a day or a month. A single row where it passes 12 settles it.
_DATE_TOKEN = re.compile(r"\b(\d{1,4})([-/.])(\d{1,2})\2(\d{2,4})\b")


def date_hint(result: ParseResult | None) -> dict | None:
    """Day-first or month-first, derived from the dates that failed to parse.

    Reads the raw reason strings (before redaction) and returns only a verdict
    — no date leaves this function.
    """
    if result is None:
        return None
    first_max = 0
    second_max = 0
    seen = 0
    separator = ""
    for entry in result.skipped:
        match = _DATE_TOKEN.search(str(entry.get("reason", "")))
        if not match:
            continue
        seen += 1
        separator = separator or match.group(2)
        first_max = max(first_max, int(match.group(1)))
        second_max = max(second_max, int(match.group(3)))
    if not seen:
        return None
    if first_max > 31:
        likely = "YYYY-MM-DD"
    elif first_max > 12:
        likely = "DD-MM-YYYY"
    elif second_max > 12:
        likely = "MM-DD-YYYY"
    else:
        likely = "ambiguous"
    return {"likely": likely, "separator": separator, "samples": seen}


# ------------------------------------------------------------ attribution

UNRECOGNISED = "unrecognised"
# Skip types that are about the file's form, not about any row in it.
_FORM_SKIPS = ("header", "file")


def _owned(filename: str, data: bytes) -> bool:
    """Whether any broker parser recognises the file's layout.

    A parser that reads a row — imports it, or skips it for its own reasons —
    has found its format; one that only objects to the header has not. Run on
    the failure path only, and each parser is guarded: a crash is a "no". The
    permissive parsers (revolut reads any row it can) must show their
    fingerprint header first, the same gate the cascade puts them behind.
    """
    from stocks.portfolio import autodetect, platforms

    ext = _extension(filename)
    head = autodetect._headers(filename, data)
    for platform in platforms.PLATFORMS:
        if ext not in platform.file_types:
            continue
        need = autodetect._FINGERPRINT.get(platform.key)
        if need and head and not need <= head:
            continue
        try:
            found = platform.parse(filename, data)
        except Exception:  # noqa: BLE001
            continue
        if found.transactions or any(
            s.get("type") not in _FORM_SKIPS for s in found.skipped
        ):
            return True
    return False


def attributed(
    platform: str, filename: str, data: bytes, result: ParseResult | None
) -> tuple[str, str]:
    """(platform to file it under, the one the reader named when it differs).

    The Import page tries the platform the reader picked first, so a file that
    is no broker's export at all (an inventory sheet, say) comes back
    attributed to whichever was preselected — and is counted against that
    parser as a bug in it. A file nothing owns is filed as `unrecognised`.
    """
    if result is None or result.transactions or result.final or not result.skipped:
        return platform, ""
    if any(s.get("type") not in _FORM_SKIPS for s in result.skipped):
        return platform, ""
    try:
        if _owned(filename, data):
            return platform, ""
    except Exception:  # noqa: BLE001
        return platform, ""
    return UNRECOGNISED, platform


# -------------------------------------------------------------- fingerprint


def fingerprint(
    platform: str,
    filename: str,
    data: bytes,
    result: ParseResult | None = None,
    validation: Validation | None = None,
    *,
    surface: str = "import",
    error: BaseException | None = None,
    holdings: int = 0,
) -> dict:
    """The whole anonymised record of one import attempt."""
    platform, named = attributed(platform, filename, data, result)
    out: dict = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "platform": platform,
        "surface": surface,
        # The pseudonymous slug bound into the obs context, if any, so three
        # failures can be told apart as three readers or as one reader retrying.
        "user": obs.current().get("user", "-"),
        **({"named": named} if named else {}),
        **sniff(filename, data),
        "imported": len(result.transactions) if result else 0,
        # A holdings report's lines: read, though none is a transaction yet.
        **({"holdings": holdings} if holdings else {}),
        "skipped": len(result.skipped) if result else 0,
        "routine": sum(1 for e in result.skipped
                       if e.get("reason") in ROUTINE_SKIPS) if result else 0,
        "reasons": reasons(result),
    }
    if result and result.skipped:
        # Uncapped and already a string, so it rides the log line whole.
        out["skip_reasons"] = _histogram(reasons(result, limit=None))
    types = unknown_types(result)
    if types:
        out["types"] = types
    hint = date_hint(result)
    if hint:
        out["date_hint"] = hint
    if validation is not None:
        out["rejected"] = len(validation.rejected)
        out["flagged"] = len(validation.flagged)
        out["issues"] = issue_counts(validation)
    if error is not None:
        out["error_type"] = type(error).__name__
        # The message can quote the offending bytes (UnicodeDecodeError does),
        # so it gets the same treatment as a skip reason.
        out["error"] = redact(str(error))[:300]
    return out


def failed(fp: dict) -> bool:
    """Whether this attempt is worth keeping a durable artifact for."""
    return bool(
        fp.get("error_type")
        or (fp.get("skipped") or 0) > (fp.get("routine") or 0)
        or fp.get("rejected")
        or not (fp.get("imported") or fp.get("holdings"))
    )


# -------------------------------------------------------------------- sinks


def _histogram(counts: dict[str, int]) -> str:
    """`{"a": 22, "b": 2}` as one log string: `a ×22 · b ×2`."""
    return " · ".join(f"{key} ×{n}" for key, n in counts.items())


def _fields(fp: dict) -> dict:
    """The fingerprint flattened for a log line — scalars, the top reason and
    every reason as one string.

    The nested dicts stay out of Cloud Logging as dicts: a log field per
    distinct reason string would make the index unqueryable. But every row the
    import left out has to say why in the line itself (a passing import keeps
    no artifact, and the artifact outlives nothing the log does not already
    say), so the whole histogram rides along as `skip_reasons` — one string,
    like `import.preview`'s `actions` — and validation's verdicts as `issues`.
    """
    flat = {k: v for k, v in fp.items() if not isinstance(v, (dict, list))}
    if fp.get("headers"):
        flat["columns"] = len(fp["headers"])
    if fp.get("reasons"):
        top, count = next(iter(fp["reasons"].items()))
        flat["top_reason"] = top
        flat["top_reason_rows"] = count
    if fp.get("types"):
        flat["top_type"] = next(iter(fp["types"]))
        # Every missed word, not only the commonest: a corporate action is
        # two rows in a file of hundreds of trades, never the top one.
        flat["skip_types"] = _histogram(fp["types"])
    if fp.get("issues"):
        flat["top_issue"] = next(iter(fp["issues"]))
        flat["issues"] = _histogram(fp["issues"])
    if fp.get("date_hint"):
        flat["date_hint"] = fp["date_hint"]["likely"]
    return flat


def record(fp: dict) -> Path | None:
    """Write the fingerprint to disk and the bucket; None if it couldn't be.

    The e2e suite's accounts are never kept (belt and braces: its server seals
    the bucket, but a leaked setting should cost nothing here).

    Swallowed on purpose: losing the artifact must not also lose the import
    page, which is still rendering an error the reader needs to see.
    """
    if is_test_account(fp.get("user")):
        return None
    try:
        DIAGNOSTICS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = str(fp.get("ts", "")).replace(":", "-") or "unknown"
        path = DIAGNOSTICS_DIR / f"{stamp}-{uuid.uuid4().hex[:6]}.json"
        atomic.write_json(path, fp, ensure_ascii=False, indent=2)
        storage.persist(path)
        return path
    except Exception:  # noqa: BLE001
        obs.event("import.record_failed")
        return None


def report(
    platform: str,
    filename: str,
    data: bytes,
    result: ParseResult | None = None,
    validation: Validation | None = None,
    *,
    surface: str = "import",
    error: BaseException | None = None,
    holdings: int = 0,
) -> dict:
    """Fingerprint one attempt, log it, and keep the failures.

    The single call every import surface makes. `user`, `session` and `page`
    come from the obs context, so they need not be passed.
    """
    fp = fingerprint(
        platform, filename, data, result, validation,
        surface=surface, error=error, holdings=holdings,
    )
    broken = failed(fp)
    obs.event(
        "import.parse",
        level=logging.WARNING if broken else logging.INFO,
        ok=not broken,
        **_fields(fp),
    )
    if broken:
        kept = _keep_file(fp, filename, data)
        if kept:
            fp["raw"] = kept
        path = record(fp)
        if path is not None:
            fp["id"] = path.stem
    return fp


def _keep_file(fp: dict, filename: str, data: bytes) -> str | None:
    """The failed statement itself, encrypted for fifteen days (failed_files)."""
    try:
        from stocks.portfolio import failed_files

        return failed_files.keep(str(fp.get("user", "")), filename, data)
    except Exception:  # noqa: BLE001
        return None


_ERROR_NAME = re.compile(r"[A-Za-z]{1,40}")


def client_failure(
    platform: str, filename: str, size: int, error_name: str, message: str
) -> dict:
    """A statement the browser could not read, so the server never saw it.

    The import page reads the file into memory before anything is sent — and a
    phone handing over a file from Drive or a chat app can fail right there.
    That attempt left no trace at all: no request, no `import.parse`, just a
    reader who gave up. This files it like any other failure, `surface:
    "client"`, with what the browser knew — the name, the size it claimed, and
    the `DOMException` it threw — since there are no bytes to fingerprint.
    """
    fp: dict = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "platform": platform,
        "surface": "client",
        "user": obs.current().get("user", "-"),
        "file": mask_digits(filename),
        "ext": _extension(filename),
        "bytes": max(int(size), 0),
        "imported": 0,
        "skipped": 0,
        "reasons": {},
        # A DOMException name (`NotReadableError`) is the browser's word, not
        # the reader's; anything that is not one is not kept.
        "error_type": error_name if _ERROR_NAME.fullmatch(error_name) else "Error",
        "error": redact(message)[:300],
    }
    obs.event("import.parse", level=logging.WARNING, ok=False, **_fields(fp))
    path = record(fp)
    if path is not None:
        fp["id"] = path.stem
    return fp


# ---------------------------------------------------------------- read side


def stored(prefix: str = "data/imports/") -> list[dict]:
    """Every stored fingerprint, oldest first — local files plus bucket-only
    ones, so a fresh checkout sees production's."""
    items: dict[str, dict] = {}
    if DIAGNOSTICS_DIR.is_dir():
        for file in sorted(DIAGNOSTICS_DIR.glob("*.json")):
            try:
                items[file.name] = {**json.loads(file.read_text()), "id": file.stem}
            except (OSError, ValueError):
                continue
    for key in storage.list_keys(prefix):
        name = key.removeprefix(prefix)
        if name in items or not name.endswith(".json"):
            continue
        raw = storage.read_key(key)
        if not raw:
            continue
        try:
            items[name] = {**json.loads(raw), "id": name.removesuffix(".json")}
        except ValueError:
            continue
    return [items[k] for k in sorted(items)]


def find(diagnostic_id: str) -> dict | None:
    """One stored fingerprint by its id (the filename stem)."""
    for item in stored():
        if item.get("id") == diagnostic_id:
            return item
    return None


def recent(items: list[dict], hours: int = 24) -> list[dict]:
    """The fingerprints filed within the last `hours`.

    String comparison on the ISO stamp: the timestamps are written UTC and
    zero-padded by `fingerprint`, so lexical order is chronological order.
    """
    cutoff = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours * 3600)
    )
    return [i for i in items if str(i.get("ts", "")) >= cutoff]


def hotspots(items: list[dict], threshold: int = 3) -> list[dict]:
    """Platforms failing often enough to be worth a message, worst first.

    One broker breaking for one reader is noise; the same broker breaking for
    several is a parser bug with a queue of people behind it.
    """
    groups: dict[str, dict] = {}
    for item in items:
        key = str(item.get("platform", "?"))
        group = groups.setdefault(
            key, {"platform": key, "count": 0, "readers": set(), "reasons": {}}
        )
        group["count"] += 1
        group["readers"].add(str(item.get("user", "?")))
        for reason, n in (item.get("reasons") or {}).items():
            group["reasons"][reason] = group["reasons"].get(reason, 0) + n
        if item.get("error_type"):
            group["reasons"][item["error_type"]] = (
                group["reasons"].get(item["error_type"], 0) + 1
            )
    out = []
    for group in groups.values():
        if group["count"] < threshold:
            continue
        reasons_by_rows = sorted(
            group["reasons"].items(), key=lambda kv: kv[1], reverse=True
        )
        out.append({
            "platform": group["platform"],
            "count": group["count"],
            "readers": len(group["readers"]),
            "top_reason": reasons_by_rows[0][0] if reasons_by_rows else "",
        })
    return sorted(out, key=lambda g: g["count"], reverse=True)
