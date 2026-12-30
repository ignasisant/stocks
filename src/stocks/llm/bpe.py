"""o200k_base token counts, in a few MB instead of tiktoken's seventy.

`tiktoken.get_encoding` keeps its 200k-entry vocabulary three times over: a
Python dict of `bytes` -> `int` (400k live objects) and two hash maps on the
Rust side. Measured in the production image (2026-12-28) that is 70 MB of
resident memory, taken by the first model call of the process and never given
back, on a 1 GiB instance whose out-of-memory kills land at 1029 MB. The app
only ever asks *how many* tokens a text has (`llm.tokens`), so what it needs
is each vocabulary entry's rank, not its text.

Two flat arrays hold that: the entries' 64-bit hashes, sorted, and their ranks
beside them (12 bytes an entry, 2.4 MB). A lookup is a binary search. The
merge loop and the split pattern are the encoding's own, so the tokens are
tiktoken's, one by one (`tests/test_llm_bpe.py` compares them). Two entries
with one hash would be one lost, so `load` refuses to build; a string outside
the vocabulary that shares a hash with one in it is a 1 in 10^14 event that
miscounts one token.

One difference is not ours to close: the split pattern asks what is a letter,
and `regex` and tiktoken each answer from the Unicode table they were built
with. A code point assigned after the older of the two is a letter to one and
not to the other, so the pieces around it fall differently and the count is
one token off (`\U0003d000/A`: five here, six there). No text the app sends
is written in a script that new.

The file is still tiktoken's: its loader downloads it, checks its digest and
keeps it on disk (the image bakes it in, `TIKTOKEN_CACHE_DIR`).
"""

from __future__ import annotations

import binascii
from array import array
from bisect import bisect_left
from collections import Counter

URL = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"

# tiktoken_ext.openai_public.o200k_base's own pattern.
PATTERN = "|".join(
    [
        r"""[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]*[\p{Ll}\p{Lm}\p{Lo}\p{M}]+(?i:'s|'t|'re|'ve|'m|'ll|'d)?""",
        r"""[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]+[\p{Ll}\p{Lm}\p{Lo}\p{M}]*(?i:'s|'t|'re|'ve|'m|'ll|'d)?""",
        r"""\p{N}{1,3}""",
        r""" ?[^\s\p{L}\p{N}]+[\r\n/]*""",
        r"""\s*[\r\n]+""",
        r"""\s+(?!\S)""",
        r"""\s+""",
    ]
)

# A run with no break in it (a base64 blob, a line of dashes) is merged this
# many bytes at a time: the loop is quadratic in the run, and a pasted blob
# must not hold a chat turn. Costs at most one token more per cut.
MAX_RUN = 256

_NO_RANK = 1 << 30


def _clean(text: str) -> str:
    """`text` as tiktoken reads it: a lone surrogate, which UTF-8 cannot
    write, is the replacement character."""
    try:
        text.encode()
    except UnicodeEncodeError:
        return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return text


class Bpe:
    """The encoding's vocabulary as sorted hashes and ranks, and its merges."""

    def __init__(self, raw: bytes):
        """`raw` is the .tiktoken file: a base64 token and its rank a line."""
        import numpy as np
        import regex

        lines = raw.count(b"\n") + (not raw.endswith(b"\n"))
        hashes = np.zeros(lines, dtype=np.int64)
        ranks = np.zeros(lines, dtype=np.int32)
        n = at = 0
        while at < len(raw):
            # Line by line off the buffer: splitting it first would make the
            # 200k objects this module exists to avoid.
            end = raw.find(b"\n", at)
            end = len(raw) if end < 0 else end
            token, _, rank = raw[at:end].partition(b" ")
            at = end + 1
            if not rank:
                continue
            hashes[n] = hash(binascii.a2b_base64(token))
            ranks[n] = int(rank)
            n += 1
        order = np.argsort(hashes[:n])
        hashes = hashes[order]
        if n == 0 or bool((hashes[1:] == hashes[:-1]).any()):
            raise ValueError("vocabulary is empty or two entries share a hash")
        # `array`, not numpy: `bisect` reads it with no boxing of its own.
        self._hashes = array("q", hashes.tobytes())
        self._ranks = array("i", ranks[order].tobytes())
        self._split = regex.compile(PATTERN)

    def _rank(self, piece: bytes) -> int:
        key = hash(piece)
        at = bisect_left(self._hashes, key)
        if at < len(self._hashes) and self._hashes[at] == key:
            return self._ranks[at]
        return _NO_RANK

    def _merge(self, piece: bytes) -> list[int]:
        """The byte length of each token `piece` ends as."""
        if len(piece) == 1 or self._rank(piece) != _NO_RANK:
            return [len(piece)]
        # Where each part starts, and the rank of each part joined to the next.
        starts = list(range(len(piece) + 1))
        joins = [self._rank(piece[i : i + 2]) for i in range(len(piece) - 1)]
        while joins and (best := min(joins)) != _NO_RANK:
            i = joins.index(best)
            del starts[i + 1], joins[i]
            if i < len(joins):
                joins[i] = self._rank(piece[starts[i] : starts[i + 2]])
            if i > 0:
                joins[i - 1] = self._rank(piece[starts[i - 1] : starts[i + 1]])
        return [b - a for a, b in zip(starts, starts[1:], strict=False)]

    def _sizes(self, raw: bytes) -> list[int]:
        if len(raw) <= MAX_RUN:
            return self._merge(raw)
        return [
            size
            for at in range(0, len(raw), MAX_RUN)
            for size in self._merge(raw[at : at + MAX_RUN])
        ]

    def count(self, text: str) -> int:
        """Tokens in `text`. Each distinct piece is merged once: a prompt's
        tables and prose repeat most of theirs."""
        pieces = Counter(m.group() for m in self._split.finditer(_clean(text)))
        return sum(len(self._sizes(p.encode())) * n for p, n in pieces.items())

    def head(self, text: str, tokens: int) -> str:
        """The first `tokens` tokens of `text`, decoded."""
        out: list[bytes] = []
        for match in self._split.finditer(_clean(text)):
            if tokens <= 0:
                break
            raw = match.group().encode()
            sizes = self._sizes(raw)
            out.append(raw[: sum(sizes[:tokens])] if len(sizes) > tokens else raw)
            tokens -= len(sizes)
        return b"".join(out).decode("utf-8", "replace")


def load() -> Bpe:
    from tiktoken.load import read_file_cached

    return Bpe(read_file_cached(URL, SHA256))
