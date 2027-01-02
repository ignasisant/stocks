"""Answer text cleaned before it is stored: citation marks, tool calls
written as text, markdown left open.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from stocks import obs
from stocks.chat import (
    toolbox,
)

if TYPE_CHECKING:

    from stocks.llm import Provider


# gpt-oss cites as "【2†L13-L17】", pointers into a browser it does not have
# here; the reader sees noise. The panel drops them while it streams
# (chat/markdown.tsx), this keeps them out of what is stored and sent.
_CITE_MARK = re.compile(r" ?【[^】\n]*】")


def strip_cite_marks(text: str) -> str:
    return _CITE_MARK.sub("", text)


# A free model handed its research sometimes answers by asking for more, in
# its own syntax: "{{search_web(query: …)}}", "<function=…>", "[TOOL_CALLS]",
# or a JSON object naming a tool, alone on its line ('{"tool": "search",
# "query": …}', prod 2026-11-02, under any tool name the model made up).
# The writing step has no tools, so that text reached the reader as the whole
# answer. A call is scrubbed out of what is stored; an answer that was nothing
# else is no answer, and the next provider is asked.
_TOOL_NAMES = "|".join(sorted(map(re.escape, toolbox.TOOLS), key=len, reverse=True))
_WRITTEN_CALL = re.compile(
    rf"\{{\{{\s*(?:{_TOOL_NAMES})\s*\(.*?\)\s*\}}\}}"
    r"|<(?:function|tool_call)\b[^>]*>.*?(?:</(?:function|tool_call)>|$)"
    r"|\[TOOL_CALLS\].*?$"
    rf"|^[ \t]*`?(?:{_TOOL_NAMES})\((?:[^()\n]|\([^()\n]*\))*\)`?[ \t]*$"
    r'|^[ \t]*(?:```(?:json)?\s*)?\{\s*"(?:tool|tool_name|function|name)"\s*:'
    r'\s*"\w+"\s*,(?:[^{}\n]|\{[^{}\n]*\})*\}(?:\s*```)?[ \t]*$',
    re.S | re.M,
)
_CALL_OPENERS = ("{{", '{"', "```json", "<function", "<tool_call", "[TOOL_CALLS]",
                 *(f"{name}(" for name in toolbox.TOOLS))
# How much of an answer's start is held back while it may still be a call.
CALL_HOLD_CHARS = 600


def scrub_written_calls(text: str) -> str:
    """The answer without the tool calls the model wrote out as text."""
    if not _WRITTEN_CALL.search(text):
        return text
    return re.sub(r"\n{3,}", "\n\n", _WRITTEN_CALL.sub("", text)).strip()


def _may_open_call(text: str) -> bool:
    """Whether an answer's first words could still be a written tool call."""
    head = text.lstrip()
    return any(o.startswith(head) or head.startswith(o) for o in _CALL_OPENERS)


def _only_calls(text: str, provider: Provider, model: str) -> bool:
    """A reply that was nothing but written tool calls, logged as such."""
    if not text or scrub_written_calls(text):
        return False
    obs.warn("chat.written_tool_call", provider=provider.id, model=model)
    return True


# Everything the app staples onto the outgoing user turn opens after a "---"
# line (web results, quotes, recalled notes, the app's own figures). Handed a
# two-word question under a long English block, gemini-flash-lite wrote the
# block back as its answer, in English (prod 2026-11-19, "resultados walmart",
# twice). An answer that opens with ECHO_CHARS of a block's opening words is
# that, and fails over before the reader sees a word of it.
ECHO_CHARS = 60


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def scaffold_heads(stapled: object, own: str = "") -> tuple[str, ...]:
    """The opening words of each block stapled onto the user's turn.

    A "---" line in the reader's own message splits it too, and an answer
    may rightly open with their words ("corrige este texto"), so a part
    that is theirs is not scaffold."""
    if not isinstance(stapled, str):
        return ()
    said = _plain(own)
    heads = (_plain(part)[:ECHO_CHARS] for part in stapled.split("\n---\n")[1:])
    return tuple(h for h in heads if len(h) >= ECHO_CHARS and h not in said)


def echo_state(text: str, heads: tuple[str, ...]) -> str:
    """"echo" when the answer opens with a stapled block, "maybe" while its
    first words could still be one, "" once they cannot."""
    if not heads:
        return ""
    head = _plain(text)
    if not head:
        return "maybe"
    if any(head.startswith(h) for h in heads):
        return "echo"
    return "maybe" if any(h.startswith(head) for h in heads) else ""


# Gemini headed answers with the bare date ("2026-11-02", then the answer),
# read off the prompt's own clock line (prod 2026-11-02, three in a day).
_DATE_HEAD = re.compile(r"\A[\s*#]*\d{4}-\d{2}-\d{2}[ \t*]*(?:\n\s*|\Z)")


# A free model asked to answer opened with the searches it would have run, one
# sentence stuck to the next and the last to the answer ("Search web for AAPL
# price Dec 31 2026.Search web query.**AAPL** es…", nightly exam 2026-12-31).
# Only a run with nothing between a full stop and what follows is taken for
# one: prose about searching has its space.
_SEARCH_OPENERS = ("Search web", "Search query")
_SEARCH_OPENS = re.compile(r"Search (?:web|query)\b")
_SEARCH_SAID = _SEARCH_OPENS.pattern + r'(?:"[^"\n]*"|[^".\n]|\.(?=\d))*\.'
_SEARCH_SENTENCE = re.compile(_SEARCH_SAID)
_NARRATED = re.compile(
    rf"\A\s*(?:{_SEARCH_SAID}(?=\*\*|[#|¿¡-]|[A-ZÁÉÍÓÚÑ][a-záéíóúñ]))+"
    rf"(?:{_SEARCH_SAID}\s+)?")


def _narrating(text: str) -> bool:
    """Whether an answer's first words could still be narrated searches."""
    if len(text) > CALL_HOLD_CHARS:
        return False
    rest = _NARRATED.sub("", text.lstrip(), count=1)
    if any(o.startswith(rest) for o in _SEARCH_OPENERS):
        return True
    said = _SEARCH_SENTENCE.match(rest)
    if said is None:
        return _SEARCH_OPENS.match(rest) is not None and "\n" not in rest
    # The sentence is whole: two more characters say if the next is stuck to it.
    after = rest[said.end():]
    return len(after) < 2 and not after[:1].isspace()


def strip_date_head(text: str) -> str:
    """The answer without what a model writes above it: a line that is
    nothing but a date, or the searches it narrates."""
    return _NARRATED.sub("", _DATE_HEAD.sub("", text, count=1), count=1)


def may_head_with_date(text: str) -> bool:
    """Whether an answer's first characters could still be what
    `strip_date_head` takes off."""
    head = text.lstrip(" \t\n*#")
    return (len(head) <= 10 and re.fullmatch(r"[\d-]*", head) is not None
            or _narrating(text))


def close_markdown(text: str) -> str:
    """A half-written answer made whole enough to render.

    The tail a model stopped in the middle of is the only thing that can be
    open: a code fence, a link, an emphasis mark, a table row. The fence is
    closed, a dangling `[label](partial` or last unfinished table row is
    dropped, and an odd `**` is paired, so the reader never sees raw markdown.
    """
    out = text.rstrip()
    if out.count("```") % 2:
        return out + "\n```"
    out = re.sub(r"\[[^\]\n]*\]\([^)\n]*$", "", out).rstrip()
    out = re.sub(r"\[[^\]\n]*$", "", out).rstrip()
    lines = out.split("\n")
    last = lines[-1].strip()
    if last.startswith("|") and not last.endswith("|"):
        lines.pop()
        out = "\n".join(lines).rstrip()
    if out.count("**") % 2:
        out += "**"
    elif out.count("`") % 2:
        out += "`"
    return out
