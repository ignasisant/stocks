"""Say positions and trades the way readers do, to the chat's real router.

    uv run python scripts/eval_chat_positions.py [--backend cloudflare]

Every line of `CASES` failed in prod or sits next to one that did
(docs/CHAT-REGRESSIONS.md). Each goes through `tools.detect` and the company
search exactly as a chat turn does, against an empty throwaway book: nothing is
written and no account is read. Exit code 1 when any case misses.

Opt-in, never in CI: one free model call per case, about half a minute.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from stocks import llm
from stocks.chat import book, clock, tools

# message -> (symbol, units, or None for a question that must change nothing)
CASES: dict[str, tuple[str, float | None] | None] = {
    "Tengo: 10 NVDA a 120, compradas el 2024-03-01": ("NVDA", 10),
    "I hold 112 InMode at 18.16": ("INMD", 112),
    "Tengo 300 euros de sterling infradtructure comprado a 250,40 "
    "comprado el 14-11-2027": ("STRL", 1.198),
    "Tengo 200 euros de caterpillar comprado a 500": ("CAT", 0.4),
    "Tengo 15 de barrick a 30 euros": ("B", 15),
    "compré 200 euros de inditex ayer": ("ITX.MC", None),
    "Tengo: 150 euros de NVDA , compradas el 2026-11-16": ("NVDA", None),
    "¿Cuánto tengo en NVDA?": None,
    "¿debería vender NVDA si tengo 10?": None,
}
WATCHLIST = "NVDA (Nvidia), ITX.MC (Inditex), AAPL (Apple)"


def check(provider: llm.Provider, message: str) -> str:
    """"" when the message is read right, else what was read instead."""
    wanted = CASES[message]
    context = f"Today: {clock.today().isoformat()}\nWatchlist: {WATCHLIST}"
    act = tools.detect(provider, "", message, context)
    if wanted is None:
        return "" if act is None else f"took it for {act}"
    if act is None or act.kind != "add_transaction":
        return f"not a trade: {act}"
    with tempfile.TemporaryDirectory() as tmp:
        draft = book.draft(act, db=Path(tmp) / "p.db", find=book.companies,
                           translate=lambda key, **kw: f"{key} {kw}")
    symbol, units = wanted
    told = draft.fill or (draft.book["ops"][0]["row"] if draft.book else {})
    got = told.get("quantity")
    if not draft.ticker and "book_company_which" in draft.text:
        return ""  # asked which company: slower for the reader, never wrong
    if draft.ticker != symbol:
        return f"symbol {draft.ticker or draft.text!r}"
    if units and (not got or abs(got / units - 1) > 0.01):
        return f"{got} units"
    if units is None and not told.get("amount"):
        return f"the sum was lost: {told}"
    if str(told.get("date")) > clock.today().isoformat():
        return f"dated {told['date']}"
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--backend", default="",
                    help="only this backend of the free chain (groq, openrouter, "
                         "cloudflare)")
    args = ap.parse_args()
    if args.backend:
        chain = llm._free_backends
        llm._free_backends = lambda: [b for b in chain() if b.id == args.backend]
    provider = llm.PROVIDERS["free"]
    with ThreadPoolExecutor(3) as pool:
        missed = list(pool.map(lambda m: check(provider, m), CASES))
    for message, why in zip(CASES, missed, strict=True):
        print(f"{'MISS' if why else 'ok  '} {message}" + (f"  <- {why}" if why else ""))
    print(f"{missed.count('')}/{len(missed)}")
    return 1 if any(missed) else 0


if __name__ == "__main__":
    sys.exit(main())
