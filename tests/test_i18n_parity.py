"""Every locale catalog carries the same keys, with the same format slots.

A missing key degrades silently at runtime — `i18n.t()` falls back to English,
so a half-translated page ships looking fine in development and mixed-language
in production. A mismatched `{placeholder}` is worse: `str.format` raises
KeyError on the page that uses it. Both are cheap to catch here.
"""

import json
import string
from pathlib import Path

import pytest

from stocks.i18n import DEFAULT_LANG, LANGUAGES

LOCALES = Path(__file__).resolve().parents[1] / "src" / "stocks" / "web" / "locales"
OTHER_LANGS = sorted(set(LANGUAGES) - {DEFAULT_LANG})


def _catalog(lang: str, name: str) -> dict[str, str]:
    return json.loads((LOCALES / lang / name).read_text(encoding="utf-8"))


def _slots(value: str) -> set[str]:
    """Named `{placeholder}` fields in a catalog string."""
    return {
        field
        for _, field, _, _ in string.Formatter().parse(value)
        if field
    }


def _namespaces() -> list[str]:
    return sorted(p.name for p in (LOCALES / DEFAULT_LANG).glob("*.json"))


def test_default_catalog_is_not_empty():
    assert _namespaces(), "no English catalogs found — wrong LOCALES path?"


@pytest.mark.parametrize("lang", OTHER_LANGS)
def test_same_namespace_files(lang):
    assert sorted(p.name for p in (LOCALES / lang).glob("*.json")) == _namespaces()


@pytest.mark.parametrize("lang", OTHER_LANGS)
@pytest.mark.parametrize("name", _namespaces())
def test_same_keys(lang, name):
    base, other = _catalog(DEFAULT_LANG, name), _catalog(lang, name)
    assert set(other) == set(base), (
        f"{lang}/{name}: missing={sorted(set(base) - set(other))} "
        f"unexpected={sorted(set(other) - set(base))}"
    )


@pytest.mark.parametrize("lang", OTHER_LANGS)
@pytest.mark.parametrize("name", _namespaces())
def test_same_format_slots(lang, name):
    base, other = _catalog(DEFAULT_LANG, name), _catalog(lang, name)
    mismatched = {
        key: (sorted(_slots(base[key])), sorted(_slots(value)))
        for key, value in other.items()
        if key in base and _slots(base[key]) != _slots(value)
    }
    assert not mismatched, f"{lang}/{name}: placeholder mismatch {mismatched}"


@pytest.mark.parametrize("name", _namespaces())
def test_keys_are_namespaced(name):
    """Catalogs merge into one flat dict, so every key needs a dotted prefix.

    The prefix usually matches the filename, but not always — common.json
    carries the `nav.*` labels too. What matters is that no key is bare, since
    those are the ones that collide once the fragments are merged.
    """
    stray = [
        k for k in _catalog(DEFAULT_LANG, name) if "." not in k or k.startswith(".")
    ]
    assert not stray, f"{name}: keys with no namespace prefix: {stray}"


def test_validation_issue_keys_match_the_catalog():
    """`validate.ISSUE_TEXT` is the English source for the issue catalog.

    The CLI prints it and the web app translates the same keys, so a new issue
    added in one place and not the other ships as a raw key on the page.
    """
    from stocks.portfolio.validate import ISSUE_TEXT

    catalog = _catalog(DEFAULT_LANG, "validate.json")
    assert set(catalog) == set(ISSUE_TEXT)
    assert catalog == ISSUE_TEXT, "English catalog has drifted from ISSUE_TEXT"


def test_every_language_has_a_flag_on_both_sides():
    """The Profile selector draws each language with a flag from
    `profile/data.ts`, the copy of `LANGUAGE_FLAGS`. A language added to
    `LANGUAGES` and not to both tables ships flagless in that selector."""
    from stocks.i18n import LANGUAGE_FLAGS

    assert set(LANGUAGE_FLAGS) == set(LANGUAGES)
    data = (
        Path(__file__).resolve().parents[1]
        / "frontend" / "app" / "src" / "pages" / "profile" / "data.ts"
    ).read_text(encoding="utf-8")
    for code, flag in LANGUAGE_FLAGS.items():
        assert f'{code}: "{flag}"' in data, f"data.ts has no flag for {code}"


# Copy that sends a reader to the portfolio page by name. Each must carry
# the menu's own label in its own language: the page was renamed once and
# English and Italian kept pointing at the Spanish "Asignación".
_NAMES_THE_PORTFOLIO_PAGE = (
    ("tour.json", "tour.positions_title"),
    ("tour.json", "tour.positions_cta"),
    ("bank.json", "bank.back"),
    ("portfolio.json", "portfolio.ask_prompt"),
    ("chat.json", "chat.chart_note_book"),
)


@pytest.mark.parametrize("lang", sorted(LANGUAGES))
def test_copy_names_the_portfolio_page_as_the_menu_does(lang: str) -> None:
    common = _catalog(lang, "common.json")
    page = common["nav.portfolio"]
    # The page and the menu group around it read as one thing twice over
    # when they share a name, or as two places when neither covers the other.
    assert page != common["nav.section_portfolio"]
    for name, key in _NAMES_THE_PORTFOLIO_PAGE:
        assert page in _catalog(lang, name)[key], (lang, key)


@pytest.mark.parametrize("lang", sorted(LANGUAGES))
def test_calendar_heading_is_the_menu_label(lang: str) -> None:
    # The page holds dividends, tax deadlines, central banks and holidays as
    # well as earnings: a heading narrower than the menu entry that opened it
    # reads as a different page.
    menu = _catalog(lang, "common.json")["nav.earnings"]
    assert _catalog(lang, "earnings.json")["earnings.title"] == menu


@pytest.mark.parametrize("lang", sorted(LANGUAGES))
def test_the_review_wall_names_the_page_it_locks(lang: str) -> None:
    """The import wall on "Sell or add" promised "your plan", another page."""
    page = _catalog(lang, "common.json")["nav.review"].lower()
    assert page in _catalog(lang, "review.json")["review.locked_title"].lower()


def test_no_catalog_file_states_a_key_twice():
    # json keeps the last one in silence: a second "chat.report_ask" once
    # replaced the copy of a prompt nobody meant to touch.
    for path in sorted(LOCALES.glob("*/*.json")):
        keys = [k for k, _ in json.loads(path.read_text(encoding="utf-8"),
                                         object_pairs_hook=list)]
        twice = {k for k in keys if keys.count(k) > 1}
        assert not twice, f"{path.parent.name}/{path.name}: {sorted(twice)}"
