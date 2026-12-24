"""Skill library for the assistant panel.

A *skill* is a markdown file in web/skills/ holding an analysis framework the
model should apply to a question — a sector lens (tech, energy…), a style lens
(value, technical…) or a task recipe (earnings review, Spain tax…). The file's
frontmatter carries the id, an English display name (used as the heading inside
the system prompt) and a one-line description that doubles as the classifier
catalog entry; the body is the framework itself. Bodies are English because the
system prompt is English regardless of UI language — the UI label is localized
separately under the ``chat.skill.<id>`` locale keys.

Two kinds share the folder. A *lens* (the default) is a sector, style or task
framework the reader may also pin by hand. An *industry* skill (``kind:
industry``) is narrower — semiconductors, REITs, uranium — and its
``industries:`` line lists the Yahoo ``industry`` strings it fits (a trailing
``*`` is a prefix match). Those are picked by the company, not by the reader:
`lens_for` maps a ticker's sector and industry to one, and the router may
still choose one from the catalog for a typed question. They stay out of the
manual picker, which would otherwise be a wall of three dozen chips.

Auto mode routes every message through the provider's cheapest model
(``Provider.classifier_model``): the catalog plus the question go in, a JSON
list of at most MAX_AUTO skill ids comes out. Any failure — network, bad JSON,
unknown ids — degrades to "no skills", never blocks the answer.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import field_validator

from stocks.llm import structured

if TYPE_CHECKING:
    from stocks.llm import Provider

_SKILLS_DIR = Path(__file__).parents[1] / "web" / "skills"

MAX_AUTO = 2  # skills the classifier may apply per message
MAX_MANUAL = 3  # skills the user may pin in manual mode


@dataclass(frozen=True)
class Skill:
    id: str
    name: str  # English heading used inside the system prompt
    description: str  # one line; the classifier catalog entry
    body: str  # the framework text injected into the system prompt
    keywords: tuple[str, ...] = ()  # offline fallback vocabulary (see `heuristic`)
    # "lens" (pickable), "industry" (picked by the company) or "app" (help with
    # the app itself: the router's to pick, never pinned)
    kind: str = "lens"
    industries: tuple[str, ...] = ()  # Yahoo industry names; "X*" = prefix

    def fits(self, industry: str) -> bool:
        """Whether Yahoo's `industry` string is one this skill covers."""
        got = (industry or "").strip().lower()
        if not got:
            return False
        for name in self.industries:
            want = name.strip().lower()
            if want.endswith("*") and got.startswith(want[:-1].strip()):
                return True
            if got == want:
                return True
        return False


_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.S)


def _parse(text: str, path: Path) -> Skill:
    m = _FRONTMATTER.match(text)
    if not m:
        raise ValueError(f"{path.name}: missing frontmatter")
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        if value:
            meta[key.strip()] = value.strip()
    body = m.group(2).strip()
    for field in ("id", "name", "description"):
        if not meta.get(field):
            raise ValueError(f"{path.name}: missing '{field}' in frontmatter")
    if not body:
        raise ValueError(f"{path.name}: empty body")
    keywords = tuple(k.strip().lower() for k in meta.get("keywords", "").split(",")
                     if k.strip())
    kind = meta.get("kind", "lens")
    if kind not in ("lens", "industry", "app"):
        raise ValueError(f"{path.name}: kind must be lens, industry or app")
    industries = tuple(
        i.strip() for i in meta.get("industries", "").split(",") if i.strip()
    )
    return Skill(meta["id"], meta["name"], meta["description"], body,
                 keywords, kind, industries)


@lru_cache(maxsize=1)
def catalog() -> tuple[Skill, ...]:
    """All skills, sorted by id (files are named <id>.md)."""
    return tuple(
        _parse(p.read_text(encoding="utf-8"), p)
        for p in sorted(_SKILLS_DIR.glob("*.md"))
    )


def valid_ids() -> set[str]:
    return {s.id for s in catalog()}


def pickable() -> tuple[Skill, ...]:
    """The skills a reader may pin by hand: every lens, nothing else."""
    return tuple(s for s in catalog() if s.kind == "lens")


# Yahoo's sector, for a company whose industry no skill names. The broad lens
# is still better than none — and better than the router guessing from a
# company name ("Centrus Energy" read as oil and gas).
SECTOR_LENS = {
    "Technology": "tech",
    "Communication Services": "internet-platforms",
    "Energy": "energy",
    "Utilities": "utilities",
    "Financial Services": "financials",
    "Healthcare": "healthcare",
    "Real Estate": "reits",
    "Basic Materials": "mining-metals",
    "Consumer Defensive": "consumer-staples",
    "Industrials": "industrials-capital-goods",
}


def lens_for(sector: str = "", industry: str = "") -> str:
    """The one skill a company's sector and industry call for, or "".

    Industry first, in catalog order — any skill may claim industries, so the
    broad sector lenses can take theirs too ("Banks*" is financials). Then the
    sector's lens. An id the catalog does not hold is "" rather than a guess."""
    for s in catalog():
        if s.fits(industry):
            return s.id
    by_sector = SECTOR_LENS.get((sector or "").strip(), "")
    return by_sector if by_sector in valid_ids() else ""


def skills_block(ids: list[str]) -> str:
    """The system-prompt section for the chosen skills ('' when none).

    Emitted in catalog order regardless of the order ids arrive in, so the
    same set always yields byte-identical text (keeps provider prompt caches
    warm across turns)."""
    chosen = [s for s in catalog() if s.id in set(ids)]
    if not chosen:
        return ""
    return (
        "\n\nApply these analysis frameworks where they fit the question; "
        "skip parts that don't apply.\n\n"
        + "\n\n".join(f"## {s.name}\n{s.body}" for s in chosen)
    )


# ------------------------------------------------------------- auto mode

# The reply's shape is BAML's (PickSkills in baml_src/chat.baml), appended
# after this by structured.render.
_CLASSIFIER_SYSTEM = (
    "You route questions from a stock-tracker chat to analysis skills. List "
    f"at most {MAX_AUTO} skill ids from the catalog that clearly fit the "
    "user's latest message — or an empty list when none clearly applies "
    "(casual talk, greetings, how to use a feature). Set hard to true when a good "
    "answer takes reasoning — comparing, valuing, weighing a decision, a "
    "what-if, several steps — and false for a fact, a figure, a definition, "
    "a quick look-up or small talk.\n\nCatalog:\n"
)


class SkillPick(structured.Contract):
    """The router's contract: skill ids from the catalog, at most MAX_AUTO.

    Unknown ids are dropped rather than rejected — a model inventing
    "semiconductors" when the catalog says "tech" has answered in the right
    shape, and an empty list is a legitimate answer anyway. So is a null or
    absent "skills": the shape BAML shows reads `skills: string[] or null`,
    and gemini took the offer ×30 in a week, each one a repair call and then a
    turn with no lens. A non-list "skills" is the rejection. Capping is the
    caller's, so a caller asking for a different limit still gets one.
    """

    skills: list[str] = []
    #: Whether the answer takes reasoning; None when the reply did not say.
    hard: bool | None = None

    @field_validator("skills", mode="before")
    @classmethod
    def _known(cls, v):
        if not isinstance(v, list):
            return v  # not a list -> let the type error reject it
        valid = valid_ids()
        out: list[str] = []
        for i in v:
            if isinstance(i, str) and i in valid and i not in out:
                out.append(i)
        return out


def _scan(raw: str) -> list[str]:
    """Known skill ids in a reply's text, in order of appearance."""
    valid = valid_ids()
    return [t for t in re.findall(r"[a-z][a-z-]*[a-z]", raw or "") if t in valid]


def parse_skill_ids(raw: str, limit: int = MAX_AUTO) -> list[str]:
    """Skill ids out of a classifier reply, defensively.

    Strict path: the SkillPick contract. Fallback: scan the text for known ids
    in order of appearance, which reads a model that answered in prose. Result
    is deduped and capped."""
    try:
        ids = structured.decode(raw, "PickSkills", SkillPick).skills
    except structured.OffContract:
        ids = []
    if not ids:
        ids = _scan(raw)
    out: list[str] = []
    for i in ids:
        if i not in out:
            out.append(i)
    return out[:limit]


# ------------------------------------------------- offline fallback

# The router's other half, for when the LLM call fails: without it only the
# previous turn's lens would read the message. Each skill's
# `keywords:` frontmatter line (comma separated, EN + ES, accents omitted) is
# matched against the folded message. A keyword matches from the start of a
# word ("dividend" reads "dividends"); a trailing "$" makes it the whole word
# ("eth$" is not "ethical"). The skills with the most distinct hits win.
# evals/router/triggers.yaml measures it (tests/test_skill_router_evals.py).


def _fold(text: str) -> str:
    """Lower case without accents, so "inflación" and "inflacion" meet."""
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


@lru_cache(maxsize=1)
def _matchers() -> tuple[tuple[str, re.Pattern[str]], ...]:
    out = []
    for s in catalog():
        if not s.keywords:
            continue
        alts = []
        for k in s.keywords:
            whole = k.endswith("$")
            alts.append(r"(?<![a-z0-9])" + re.escape(_fold(k.rstrip("$")))
                        + (r"(?![a-z0-9])" if whole else ""))
        out.append((s.id, re.compile("|".join(alts))))
    return tuple(out)


def heuristic(question: str, limit: int = MAX_AUTO) -> list[str]:
    """Skill ids a keyword read of `question` picks (the LLM router's fallback).

    Ranked by distinct keyword hits, catalog order on a tie; [] when nothing
    in the message names a skill's vocabulary."""
    text = _fold(question)
    hits = []
    for sid, rx in _matchers():
        n = len({m.group(0) for m in rx.finditer(text)})
        if n:
            hits.append((-n, sid))
    return [sid for _, sid in sorted(hits)[:limit]]


class Pick(list[str]):
    """The router's skill ids, with its read of how hard the question is.

    A list so every caller that only wanted the ids still gets them. `hard`
    is None when the router did not say (a prose reply read by `_scan`)."""

    hard: bool | None = None


def classify(
    provider: Provider, api_key: str, question: str, context: str = ""
) -> Pick | None:
    """Skill ids for a message, via the provider's cheapest model.

    Returns None when the classifier fails (caller may fall back to the
    previous turn's skills) and [] when it ran and decided no skill applies.
    Uses the same BYOK key as the conversation.

    Off-contract replies get one repair turn (llm/structured.py); if the
    second try is unusable too, the prose scan reads what it can out of it,
    and only a scan that finds nothing counts as a failure. Two garbage
    replies say "the router is not working", which is a better reason to keep
    the previous turn's lens than to answer with no lens at all."""
    cat = "\n".join(f"- {s.id}: {s.description}" for s in catalog())
    user = (context + "\n\n" if context else "") + f"User message: {question}"
    system = _CLASSIFIER_SYSTEM + cat
    try:
        picked = structured.ask(provider, api_key, "PickSkills", system, user,
                                SkillPick)
        out = Pick(picked.skills[:MAX_AUTO])
        out.hard = picked.hard
        return out
    except structured.OffContract as exc:
        return Pick(list(dict.fromkeys(_scan(exc.raw)))[:MAX_AUTO]) or None
    except Exception:
        return None  # any SDK/network error -> caller falls back, answer proceeds
