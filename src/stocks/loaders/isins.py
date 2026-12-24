"""What each ISIN a book holds resolves to, kept across restarts."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from stocks import obs
from stocks.cache import disk_path, read_entry, ttl_cache, write_entry
from stocks.data import symbols
from stocks.portfolio.ledger import all_transactions

# The symbol each ISIN the book holds was resolved to (`symbols.isin_answers`),
# kept beside the book's prices and mirrored to the bucket the same way. The
# host's ISIN map is local, so after every restart a book of funds re-asked
# each one: a couple of seconds an ISIN inside the download, eight a download,
# and a fund found by price (`fund_lines`) under a budget of six a ten minutes —
# a book of eight such funds held two at cost for ten minutes each cold boot.
_ISINS_ON_DISK = 64
_kept_isins: dict[str, dict] = {}
_kept_lock = threading.Lock()


def _isins_path(db: str) -> Path:
    return disk_path("held_isins", (db,))


@ttl_cache(3600.0, max_entries=32)
def _book_isins(db: str, mtime: float) -> tuple[str, ...]:
    """The ISINs the ledger files rows under, as stored: one a symbol's rows
    are joined to (`transfers.relabel`) is no position's name any more, and
    the join still needs its answer."""
    labels = {t.ticker.upper() for t in all_transactions(Path(db))}
    return tuple(sorted(label for label in labels if symbols.is_isin(label)))


def isin_symbols(db: str, mtime: float) -> tuple[str | None, ...]:
    """What the book's ISINs resolve to now, for the key of every memo that
    replays it: `transfers.relabel` joins an ISIN to its symbol's rows once
    the lookup has answered, and a replay kept from before that holds one
    company as two positions. Restores the book's kept answers first, so a
    restart does not split what was joined. Local reads only."""
    isins = _book_isins(db, mtime)
    _seed_isins(db, isins)
    return tuple(symbols.cached_isin_symbol(isin) for isin in isins)


def _seed_isins(db: str, isins: tuple[str, ...]) -> None:
    if not isins:
        return
    with _kept_lock:
        if db in _kept_isins:
            return
    with obs.swallow("prices.isins_restore"):
        entry = read_entry(_isins_path(db), 0.0, _ISINS_ON_DISK)
        kept = entry[1] if entry is not None and isinstance(entry[1], dict) else {}
        symbols.seed_isins(kept)
        _remember_kept(db, kept)


def keep_isins(db: str, mtime: float) -> None:
    """Write the book's ISIN answers when they differ from the kept ones."""
    answers = symbols.isin_answers(_book_isins(db, mtime))
    with _kept_lock:
        if not answers or _kept_isins.get(db) == answers:
            return
    _remember_kept(db, answers)
    with obs.swallow("prices.isins_persist"):
        write_entry(_isins_path(db), (0.0, answers, time.time()), _ISINS_ON_DISK)


def _remember_kept(db: str, kept: dict) -> None:
    with _kept_lock:
        _kept_isins.pop(db, None)
        _kept_isins[db] = kept
        while len(_kept_isins) > _ISINS_ON_DISK:
            _kept_isins.pop(next(iter(_kept_isins)))
