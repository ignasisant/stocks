"""What the chat could not answer because the app lacks it, told to the team.

Borrowed from Amphora's agents (`knowledge_gap`). Most answers the chat cannot
give are not work for anyone: a quote that did not come back, a page that
would not open, a question about cooking. Two kinds are: the app has no way to
read or do what was asked (`capability`), or its own help says nothing on how
something in the app works (`knowledge`). Those are the backlog, and until now
they only reached anyone when a reader bothered to press a thumb.

The answering model says so with one marker at the end of its answer,
`[[gap:capability:read custody fees per broker]]`, the same channel the
drawer's page links use (`chat/navigate.py`): it works on every backend of the
free chain, tool calling or not, and on every profile, FAST included. The
marker never reaches the reader. The stream withholds it (`gate`), `take`
removes it before the answer is stored, and `report` logs it as `chat.gap`:
the reason and the few English words of what was missing, never the question
or the answer, under the same Profile switch as every other review signal
(`review.wanted`). `stocks logs stats --event chat.gap --by need` lists them.
"""

from __future__ import annotations

import re

from stocks import obs

REASONS = ("capability", "knowledge")
NEED_CHARS = 80

OPENER = "[[gap:"
# Lenient on purpose: a marker the model got wrong, long or wrapped over
# lines is still hidden from the reader; only a well-formed one is reported.
MARKER_RE = re.compile(r"\[\[gap:([^\[\]]{0,400})\]\]")
# What is left of one the pattern could not take (cut short by a provider
# that died or a Stop, or longer still): the rest of its line goes with it.
_LEFTOVER_RE = re.compile(r"\[\[gap:[^\n]*")
# The stream holds back this much of its tail while a marker could still be
# forming: longer than the longest marker the pattern takes. Only a tail that
# can still become one is held (`MarkerFilter` opener), so prose never waits.
HOLD = 420

# The prompt's own examples. Small models copy an example rather than name
# their own need, so a need that is one of these is not reported.
_EXAMPLES = ("an options chain", "how rights issues are booked")

PROMPT_RULE = f"""\
- Not finding something is not proof it does not exist. Say you could not
  find it; never say a company, figure or record does not exist, or that
  something cannot be done, only because nothing came back.
- When the app has no way to read or do what was asked (no data or feature
  for it), or its own help says nothing on how something in the app works,
  answer what you can and end with one line the reader never sees:
  [[gap:capability:<need>]] for a missing data source or feature,
  [[gap:knowledge:<need>]] for missing help on the app. <need> is a few
  English words naming what was missing ("{_EXAMPLES[0]}",
  "{_EXAMPLES[1]}"), never the user's figures, holdings or
  names. Never for a lookup that found nothing, a source that failed, or a
  question outside investing."""


def parse(raw: str) -> tuple[str, str] | None:
    """`capability:need` as (reason, need), or None when it is not one."""
    reason, sep, need = str(raw or "").partition(":")
    reason = reason.strip().lower()
    need = re.sub(r"<[^>]*>", "", " ".join(need.split()))
    # No digits: an amount or a year is the reader's, never the app's need.
    need = re.sub(r"[^\w\s.,'&/+()-]|\d", "", need)
    need = " ".join(need.split())[:NEED_CHARS].strip(" .,")
    if not sep or reason not in REASONS or not need or need.lower() in _EXAMPLES:
        return None
    return reason, need


def take(text: str) -> tuple[str, tuple[str, str] | None]:
    """The answer without its gap markers, and the first well-formed one."""
    text = str(text or "")
    if OPENER not in text:
        return text, None
    found = None
    for hit in MARKER_RE.finditer(text):
        if found is None:
            found = parse(hit.group(1))
    clean = _LEFTOVER_RE.sub("", MARKER_RE.sub("", text))
    return re.sub(r"\n{3,}", "\n\n", clean).rstrip(), found


def gate():
    """The stream filter that withholds the marker while it is written."""
    from stocks.chat.guide_ai import MarkerFilter

    return MarkerFilter(MARKER_RE, hold=HOLD, opener=OPENER)


def report(gap: tuple[str, str] | None, *, answer_id: str, provider: str,
           model: str, skills: tuple[str, ...] | list[str] = (),
           route: str = "", steps: tuple[dict, ...] | list[dict] = ()) -> None:
    """Log one gap against the answer it came with. `tools` names what the
    research called: none, or only failed ones, and the "missing" feature may
    be a lookup that did not come back — triage reads it before believing."""
    if gap is None:
        return
    reason, need = gap
    tools = [str(s.get("tool")) for s in steps if isinstance(s, dict) and s.get("tool")]
    obs.event("chat.gap", reason=reason, need=need, answer=answer_id,
              provider=provider, model=model, skills=list(skills), route=route,
              tools=tools)
