"""The Learn page's curriculum: paths of short lessons, and a glossary.

Everything else in the app explains one number where it stands — a `?` beside
a KPI, a caption under a chart. This is the place that teaches investing from
the start, for a reader who does not yet know what a limit order or a savings
base is. It is general on purpose: the lessons point at the page where a
concept shows up ("in the app"), but they never read anybody's book.

Hand-written and shipped as files, in every language the app speaks:

- `web/learn/paths.yaml` — the paths in the order the page lists them, each an
  ordered list of lesson ids. A path's name and blurb are UI copy
  (`learn.path_<id>_title` / `_body` in `locales/<lang>/learn.json`).
- `web/learn/<lang>/<lesson-id>.md` — one lesson: frontmatter (`id`, `path`,
  `title`, `minutes`, `as_of`, `terms`, `app`, and optionally `published`,
  `slug` and `description`) and a short markdown body. `as_of` is the day it
  was last checked, `published` the day it first went up (`as_of` when
  missing). The same ids exist in every
  language; `tests/test_learn.py` holds them together. `slug` and
  `description` are the lesson's public page (`web/guides.py`): its address in
  that language, and the line a search result shows under the title.
- `web/learn/<lang>/glossary.yaml` — term id → label, aliases, a one- or
  two-sentence definition, and the lesson that teaches it, when one does.

Read once per process and kept: a few dozen small files, the same for every
reader. Nothing here is generated, so nothing here can be confidently wrong
about a tax rate on one visit and right on the next.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

LEARN_DIR = Path(__file__).resolve().parent / "web" / "learn"
LANGS = ("en", "es", "it")
FALLBACK = "en"

_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.S)
_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_TERM = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")


@dataclass(frozen=True)
class LearnPath:
    id: str
    icon: str  # Material Symbols ligature
    lessons: tuple[str, ...]


@dataclass(frozen=True)
class Quiz:
    """One question to check the lesson landed, with its answer explained."""

    question: str
    options: tuple[str, ...]
    answer: int  # 0-based index into options
    why: str


@dataclass(frozen=True)
class Step:
    """One thing to try in the app: a sentence and the shell slug (optionally
    with a query) of the screen where it is done."""

    text: str
    app: str


#: The figures a lesson can show live beside its example.
LIVE_FACTS = ("price", "limit", "cap", "pe")


@dataclass(frozen=True)
class Live:
    """A real name whose figures the lesson shows as they are now: the ticker,
    which of `LIVE_FACTS` to read, and the sentence that ties them to the text."""

    ticker: str
    facts: tuple[str, ...]
    why: str


@dataclass(frozen=True)
class Lesson:
    id: str
    path: str
    title: str
    minutes: int
    as_of: str
    terms: tuple[str, ...]
    # Where the concept shows up in the app: a shell slug, optionally with a
    # query (`portfolio?tab=risk`). Empty when nothing on screen shows it.
    app: str
    body: str
    # The public page's address segment in this language (`web/guides.py`);
    # the id when the file names none.
    slug: str = ""
    # The search-result line; "" lets the page fall back to the opening one.
    description: str = ""
    quiz: Quiz | None = None
    steps: tuple[Step, ...] = ()
    live: Live | None = None
    # The day the lesson first went up; `as_of` is the day it was last checked.
    published: str = ""


@dataclass(frozen=True)
class Term:
    id: str
    label: str
    aliases: tuple[str, ...]
    desc: str
    lesson: str  # "" when no lesson teaches it yet


def _lang(lang: str | None) -> str:
    return lang if lang in LANGS else FALLBACK


def _meta(block: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    for line in block.splitlines():
        key, _, value = line.partition(":")
        if value:
            meta[key.strip()] = value.strip()
    return meta


def _list(raw: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _quiz(meta: dict[str, str], name: str) -> Quiz | None:
    """The optional `quiz_*` frontmatter: `quiz_q`, `quiz_options` (separated
    by ` | `), `quiz_answer` (1-based) and `quiz_why`. All four or none."""
    keys = ("quiz_q", "quiz_options", "quiz_answer", "quiz_why")
    if not any(meta.get(k) for k in keys):
        return None
    missing = [k for k in keys if not meta.get(k)]
    if missing:
        raise ValueError(f"{name}: quiz needs {missing[0]!r}")
    options = tuple(o.strip() for o in meta["quiz_options"].split("|") if o.strip())
    if len(options) < 2:
        raise ValueError(f"{name}: quiz needs at least two options")
    try:
        answer = int(meta["quiz_answer"])
    except ValueError:
        raise ValueError(f"{name}: quiz_answer must be a whole number") from None
    if not 1 <= answer <= len(options):
        raise ValueError(f"{name}: quiz_answer is outside the options")
    return Quiz(meta["quiz_q"], options, answer - 1, meta["quiz_why"])


def _steps(raw: str, name: str) -> tuple[Step, ...]:
    """The optional `try` frontmatter: steps separated by ` | `, each
    `sentence => slug`. A bold ticker in the sentence is drawn as the house
    ticker link by the page."""
    steps = []
    for part in raw.split(" | "):
        text, arrow, app = part.partition("=>")
        if not part.strip():
            continue
        if not arrow or not text.strip() or not app.strip():
            raise ValueError(f"{name}: try step {part.strip()!r} needs 'text => slug'")
        steps.append(Step(text.strip(), app.strip()))
    return tuple(steps)


def _live(meta: dict[str, str], name: str) -> Live | None:
    """The optional `live` frontmatter: `TICKER | fact, fact`, with `live_why`
    the sentence beside the figures. Both or neither."""
    raw = meta.get("live", "")
    if not raw and not meta.get("live_why"):
        return None
    ticker, _, facts = raw.partition("|")
    ticker = ticker.strip()
    picked = _list(facts)
    if not ticker or not picked or not meta.get("live_why"):
        raise ValueError(f"{name}: live needs 'TICKER | facts' and live_why")
    unknown = [f for f in picked if f not in LIVE_FACTS]
    if unknown:
        raise ValueError(f"{name}: live fact {unknown[0]!r} is not one of {LIVE_FACTS}")
    return Live(ticker, picked, meta["live_why"])


def parse_lesson(text: str, name: str = "") -> Lesson:
    """One lesson file. Raises ValueError naming the file and what is wrong."""
    m = _FRONTMATTER.match(text)
    if not m:
        raise ValueError(f"{name}: missing frontmatter")
    meta = _meta(m.group(1))
    for field in ("id", "path", "title", "minutes", "as_of"):
        if not meta.get(field):
            raise ValueError(f"{name}: frontmatter needs {field!r}")
    if not _ID.match(meta["id"]):
        raise ValueError(f"{name}: id {meta['id']!r} is not kebab-case")
    if not _ID.match(meta.get("slug") or meta["id"]):
        raise ValueError(f"{name}: slug {meta['slug']!r} is not kebab-case")
    try:
        minutes = int(meta["minutes"])
    except ValueError:
        raise ValueError(f"{name}: minutes must be a whole number") from None
    body = m.group(2).strip()
    if not body:
        raise ValueError(f"{name}: empty body")
    quiz = _quiz(meta, name)
    return Lesson(
        id=meta["id"],
        path=meta["path"],
        title=meta["title"],
        minutes=minutes,
        as_of=meta["as_of"],
        terms=_list(meta.get("terms", "")),
        app=meta.get("app", ""),
        body=body,
        slug=meta.get("slug") or meta["id"],
        description=meta.get("description", ""),
        quiz=quiz,
        steps=_steps(meta.get("try", ""), name),
        live=_live(meta, name),
        published=min(meta.get("published") or meta["as_of"], meta["as_of"]),
    )


@lru_cache(maxsize=1)
def paths() -> tuple[LearnPath, ...]:
    """The paths in the order the page lists them."""
    raw = yaml.safe_load((LEARN_DIR / "paths.yaml").read_text(encoding="utf-8"))
    return tuple(
        LearnPath(id=entry["id"], icon=entry["icon"],
                  lessons=tuple(entry["lessons"]))
        for entry in raw["paths"]
    )


@lru_cache(maxsize=len(LANGS))
def lessons(lang: str) -> dict[str, Lesson]:
    """Every lesson in `lang`, by id."""
    out: dict[str, Lesson] = {}
    for file in sorted((LEARN_DIR / _lang(lang)).glob("*.md")):
        lesson = parse_lesson(file.read_text(encoding="utf-8"), file.name)
        if lesson.id != file.stem:
            raise ValueError(f"{file.name}: id {lesson.id!r} differs from the file name")
        out[lesson.id] = lesson
    return out


def lesson(lesson_id: str, lang: str | None) -> Lesson | None:
    return lessons(_lang(lang)).get(lesson_id)


def by_slug(slug: str, lang: str | None) -> Lesson | None:
    """The lesson whose public address in `lang` is `slug`."""
    return next((x for x in lessons(_lang(lang)).values() if x.slug == slug), None)


def neighbours(lesson_id: str) -> tuple[str | None, str | None]:
    """The lessons before and after this one in its path."""
    for path in paths():
        if lesson_id in path.lessons:
            at = path.lessons.index(lesson_id)
            before = path.lessons[at - 1] if at > 0 else None
            after = path.lessons[at + 1] if at + 1 < len(path.lessons) else None
            return before, after
    return None, None


@lru_cache(maxsize=len(LANGS))
def glossary(lang: str) -> tuple[Term, ...]:
    """Every term in `lang`, sorted by label the way a reader scans a list."""
    raw = yaml.safe_load(
        (LEARN_DIR / _lang(lang) / "glossary.yaml").read_text(encoding="utf-8"))
    terms = []
    for term_id, entry in raw.items():
        if not _TERM.match(term_id):
            raise ValueError(f"glossary: id {term_id!r} is not snake_case")
        terms.append(Term(
            id=term_id,
            label=str(entry["label"]),
            aliases=tuple(str(a) for a in entry.get("aliases") or ()),
            desc=str(entry["desc"]).strip(),
            lesson=str(entry.get("lesson") or ""),
        ))
    return tuple(sorted(terms, key=lambda t: _folded(t.label)))


def _folded(text: str) -> str:
    """Sort key that files "Índice" under I, not after Z."""
    plain = unicodedata.normalize("NFKD", text)
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()
