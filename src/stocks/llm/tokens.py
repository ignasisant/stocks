"""Context budget for a chat turn: count tokens, and trim the thread to fit.

`engine.recent` trims by *message count* (MAX_CONTEXT_MSGS), which is the
wrong unit and was only ever a proxy: twenty one-line messages and twenty
messages each carrying three read web pages differ by two orders of magnitude,
and the expensive one is invisible to a counter. Worse, the growth happens
after the trim — chat_web.augment and market.augment staple page extracts and
live quotes onto the *outgoing copy* of the last user turn, so the biggest
message in the request is one that no cap has ever seen.

This module is the cap in the right unit, applied last, after augmentation.
Oldest turns go first; the newest turn is never dropped (it is the question),
only truncated from its tail if it alone busts the budget — the tail is where
the appended material lives, so the user's actual words survive.

Counting is o200k_base's own (`llm.bpe`) when its BPE data is on disk or can be
downloaded, otherwise a character ratio. Both are estimates for Anthropic and Gemini,
whose tokenizers are not public — which is fine, because this is a guard
against pathological threads, not a billing meter. It must never be the reason
a turn fails, so every path here degrades instead of raising.
"""

from __future__ import annotations

from functools import lru_cache

# One turn's ceiling, system prompt included. Set well under every backend's
# real context window: the free chain's per-minute token limits bite long
# before any model's window does.
MAX_CONTEXT_TOKENS = 24_000

# Fallback when the BPE table is unavailable. The table is the GPT-4o family's:
# an approximation for the other providers, and closer than this for all of
# them. English prose is ~4 chars/token; 3.6 leans pessimistic on purpose, since
# overestimating trims one message too many while underestimating overruns the
# window.
_CHARS_PER_TOKEN = 3.6

# Per-message framing the providers add around role and content. Small, but it
# is the difference between "just fits" and a 400 on a long thread.
_MSG_OVERHEAD = 4

TRIM_MARK = "\n[…trimmed to fit the context budget]"


@lru_cache(maxsize=1)
def _encoder():
    """The o200k_base counter (`llm.bpe`), or None to fall back to the ratio.

    Cached because loading reads (and on a cold machine downloads) the BPE
    table. A miss is not an error: no tiktoken, no cache dir and no network
    all mean "count by characters"."""
    try:
        from stocks.llm import bpe

        return bpe.load()
    except Exception:
        return None


def count(text: str) -> int:
    """Tokens in `text`, estimated."""
    if not text:
        return 0
    enc = _encoder()
    if enc is None:
        return int(len(text) / _CHARS_PER_TOKEN) + 1
    try:
        return enc.count(text)
    except Exception:
        return int(len(text) / _CHARS_PER_TOKEN) + 1


def count_messages(messages: list[dict]) -> int:
    """Tokens in a message list, framing included."""
    return sum(_cost(m) for m in messages)


def _cost(message: dict) -> int:
    return count(message.get("content", "")) + _MSG_OVERHEAD


def truncate(text: str, budget: int) -> str:
    """`text` cut to `budget` tokens from the tail, marked where it was cut.

    Tail-first because that is where augmentation puts its material: the
    user's question is at the top of the message, the page extracts and quotes
    below it. Cutting the other way would drop the question."""
    if budget <= 0:
        return TRIM_MARK.strip()
    if count(text) <= budget:
        return text
    room = max(0, budget - count(TRIM_MARK))
    enc = _encoder()
    if enc is None:
        return text[: int(room * _CHARS_PER_TOKEN)].rstrip() + TRIM_MARK
    try:
        return enc.head(text, room).rstrip() + TRIM_MARK
    except Exception:
        return text[: int(room * _CHARS_PER_TOKEN)].rstrip() + TRIM_MARK


def fit(
    messages: list[dict],
    *,
    system: str = "",
    budget: int = MAX_CONTEXT_TOKENS,
) -> list[dict]:
    """The tail of `messages` that fits alongside `system`, oldest dropped first.

    The system prompt is not trimmable — it is the persona, the portfolio
    snapshot and the skills, and a half-eaten one is worse than a short thread
    — so it comes off the budget before anything else. The last message always
    survives; if it alone overruns what is left, its tail is truncated.

    Returns the same dicts (not copies) when nothing needs trimming, so the
    common case costs one count.
    """
    room = budget - count(system)
    if not messages:
        return messages
    # Each message counted once, however many are dropped.
    costs = [_cost(m) for m in messages]
    total = sum(costs)
    if total <= room:
        return messages

    first, newest = 0, len(messages) - 1
    while first < newest and total > room:
        total -= costs[first]
        first += 1
        # Anthropic requires the first turn to be the user's; dropping a user
        # turn can expose the assistant reply that answered it.
        while first < newest and messages[first].get("role") != "user":
            total -= costs[first]
            first += 1
    kept = messages[first:]

    if total > room:
        last = dict(kept[-1])
        last["content"] = truncate(last.get("content", ""), room - _MSG_OVERHEAD)
        kept = kept[:-1] + [last]
    return kept
