"""How a statement's format was read, as something to answer and to remember.

A file no parser owns is read by a *reading*: which column is the date, what
"Staking" means there. The model works it out once. Two things are done with
it here, and neither needs the model again:

* **Answer it.** A word of the statement nobody could read leaves its rows
  out. When those rows look like they moved shares or coins, the reader is
  asked what the word means (`Ask`), and the same reading is applied again
  with the answer in it (`Using.said`).
* **Remember it.** Once the reader saves what a reading produced, it is kept
  under the hash of the file's header row (`signature`), so the next statement
  with that header is read the same way: with the answers already given, and
  with the model down.

What is kept is the format and never the statement: column numbers, how dates
and figures are written, and the broker's own words for its operations. A cell
with a digit or an address in it, or longer than a few words, is not one of
those (`is_word`) and is dropped, as are the totals and company names a
reading carries while it is on screen (`clean`).

Kept per account. A reading is what one person said yes to, and a file with a
well-known header and swapped columns must not decide how somebody else's is
read.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, get_args

from stocks import userstore
from stocks.portfolio import lexicon

# What a word can be said to mean, whichever route read the file. Each route
# turns these into its own (`llm_map._SAID`, `crypto_map._SAID`).
Meaning = Literal["buy", "sell", "dividend", "reward", "in", "out", "ignore"]
MEANINGS = get_args(Meaning)

COLUMNS = "columns"  # llm_map's mapping
CRYPTO = "crypto"  # crypto_map's spec

# Why a row the reader said is no operation stayed out.
SET_ASIDE = "left out — you said it does not change what you hold"

MAX_KEPT = 40  # formats an account keeps, the least recently saved dropped
MAX_ASKS = 4  # words one statement is asked about, the most rows first
HEADER_SCAN = 60

# Rows that name a symbol and a count and still are not a holding's: a word
# with one of these in it is not worth a question.
_CASH = re.compile(
    r"(?<![a-z])(forex|fx|cash|sweep|tax|taxes|withholding|interest|intereses|"
    r"impuesto|impuestos|retencion|divisa|divisas)(?![a-z])")


@dataclass(frozen=True)
class Ask:
    """One word of the statement whose meaning only the reader knows."""

    word: str  # as the statement writes it
    rows: int
    options: tuple[str, ...]  # of `MEANINGS`
    date: str = ""  # of one of its rows, to recognise it by
    asset: str = ""
    quantity: float = 0.0


@dataclass(frozen=True)
class Using:
    """What a read starts out knowing."""

    # Word -> meaning, as the reader answered on this statement.
    said: Mapping[str, str] = field(default_factory=dict)
    # The reading those answers are about, as the preview returned it.
    recipe: dict | None = None
    # The account's remembered formats, `signature` -> recipe.
    known: Mapping[str, dict] = field(default_factory=dict)


def flat(text: str) -> str:
    """A type cell as it is compared: no case, accents or separators."""
    return " ".join(re.sub(r"[_\-/]+", " ", lexicon.plain(text)).split())


def is_word(text: str) -> bool:
    """Whether a type cell is the broker's vocabulary and not somebody's data."""
    text = " ".join(text.split())
    return (0 < len(text) <= 40 and len(text.split()) <= 5 and "@" not in text
            and not any(ch.isdigit() for ch in text))


def is_cash(word: str) -> bool:
    return bool(_CASH.search(flat(word)))


def ranked(asks: list[Ask]) -> tuple[Ask, ...]:
    """The questions worth asking: real words, the most rows first."""
    worth = [a for a in asks if is_word(a.word) and not is_cash(a.word)]
    return tuple(sorted(worth, key=lambda a: (-a.rows, a.word))[:MAX_ASKS])


def answers(said: Mapping[str, str] | None) -> dict[str, str]:
    """`said` by its flat words, without what is not an answer."""
    return {flat(k): v for k, v in (said or {}).items() if flat(k) and v in MEANINGS}


# ------------------------------------------------------------ the format's name


def signature(row: list[str]) -> str:
    """The hash a header row is known by; "" for a row that is not a header."""
    cells = [" ".join(c.lower().split()) for c in row]
    while cells and not cells[-1]:
        cells.pop()
    named = [c for c in cells if c]
    if len(named) < 3 or sum(any(ch.isdigit() for ch in c) for c in named) > 1:
        return ""
    return hashlib.sha256("\x1f".join(cells).encode()).hexdigest()[:32]


def find(grid: list[list[str]], known: Mapping[str, dict]) -> dict | None:
    """The remembered reading of this file's header, placed on its row."""
    if not known:
        return None
    for i, row in enumerate(grid[:HEADER_SCAN]):
        recipe = known.get(signature(row))
        if isinstance(recipe, dict) and isinstance(recipe.get("how"), dict):
            return {**recipe, "how": {**recipe["how"], "header_row": i}}
    return None


def recipe(route: str, how: dict, header: list[str], said: Mapping[str, str],
           **held) -> dict:
    """A reading as the preview hands it out, to come back with an answer or
    with the commit. `held` rides along and is never kept (`clean`)."""
    return {"format": signature(header), "route": route, "how": how,
            "said": dict(said), **held}


# ------------------------------------------------------------------- the memory

_FLAGS = ("dayfirst", "pence", "sentence", "fee_inside")
_INDEXES = ("debit", "credit", "isin")
_SHORT = {"date_format": 30, "decimal": 1, "thousands": 1, "asset_class": 10,
          "layout": 10, "exchange": 40}
_WORDS = ("action_map", "type_map")


def _index(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 500 else None


def clean(recipe: object) -> dict | None:
    """What of a reading may be kept, or None when it cannot be.

    It arrives from the browser, so it is rebuilt from the fields known here
    and nothing else gets through. Every one is checked against the next file
    again before it reads anything (`llm_map._mapping_from`, `_spec_from`).
    """
    if not isinstance(recipe, dict) or recipe.get("route") not in (COLUMNS, CRYPTO):
        return None
    how, columns = recipe.get("how"), None
    if isinstance(how, dict):
        columns = how.get("columns")
    if not isinstance(how, dict) or not isinstance(columns, dict):
        return None
    kept: dict = {"columns": {
        k: i for k, v in columns.items()
        if isinstance(k, str) and k.isidentifier() and len(k) <= 20
        and (i := _index(v)) is not None}}
    for key in _FLAGS:
        if isinstance(how.get(key), bool):
            kept[key] = how[key]
    for key in _INDEXES:
        if (i := _index(how.get(key))) is not None:
            kept[key] = i
    for key, most in _SHORT.items():
        value = how.get(key)
        if isinstance(value, str) and value and len(value) <= most:
            kept[key] = value
    for key in _WORDS:
        words = how.get(key)
        if isinstance(words, dict):
            kept[key] = {k: v for k, v in list(words.items())[:200]
                         if isinstance(k, str) and isinstance(v, str)
                         and is_word(k) and len(v) <= 20}
    said = recipe.get("said")
    said = answers(said) if isinstance(said, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in said.items()) else {}
    return {"route": recipe["route"], "how": kept,
            "said": {k: v for k, v in said.items() if is_word(k)}}


_FORMAT = re.compile(r"[0-9a-f]{32}")


def load(path: Path) -> dict[str, dict]:
    return {k: v for k, v in userstore.read(path).items() if isinstance(v, dict)}


def remember(path: Path, recipe: object) -> str:
    """Keep a reading the reader has just saved; its format, or "".

    One they had to correct (`wrong`) is not kept, and is dropped if it was:
    it would be recalled, and wrong, on every statement to come.
    """
    kept = clean(recipe)
    name = str(recipe.get("format") or "") if isinstance(recipe, dict) else ""
    if kept is None or not _FORMAT.fullmatch(name):
        return ""
    if isinstance(recipe, dict) and recipe.get("wrong"):
        if name in load(path):
            forget(path, name)
        return ""
    with userstore.edit(path) as formats:
        formats[name] = {**kept, "at": datetime.now(UTC).isoformat(timespec="seconds")}
        oldest = sorted(formats, key=lambda k: str(formats[k].get("at", "")))
        for old in oldest[:-MAX_KEPT]:
            del formats[old]
    return name


def forget(path: Path, name: str) -> bool:
    """Drop one format: the import that taught it was undone."""
    with userstore.edit(path) as formats:
        return formats.pop(name, None) is not None
