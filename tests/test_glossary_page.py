"""SEO-08: the glossary as a public page beside the guides."""

import html as htmlmod
import json
import re

import pytest
from fastapi.testclient import TestClient

from stocks import learn
from stocks.web import calculator, csp, glossary, guides, seo, server

BASE = "https://mybrainstock.example"
LANGS = tuple(guides.PATHS)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "")
    return TestClient(server.app, base_url=BASE)


def _ld(doc: str) -> list[dict]:
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', doc, re.S)
    return json.loads(block.group(1))


@pytest.mark.parametrize("lang", LANGS)
def test_the_slug_takes_no_guide_or_calculator_address(lang):
    slug = glossary.SLUGS[lang]
    assert learn.by_slug(slug, lang) is None
    assert not calculator.find(slug, lang)
    assert glossary.find(slug, lang)
    assert not glossary.find(slug, next(x for x in LANGS if x != lang))


@pytest.mark.parametrize("lang", LANGS)
def test_the_page_carries_what_a_result_line_needs(lang):
    doc = glossary.page(lang, BASE)
    title = htmlmod.unescape(re.search(r"<title>(.*?)</title>", doc).group(1))
    assert len(title) <= guides.TITLE_MAX, title
    desc = re.search(r'<meta name="description" content="(.*?)">', doc).group(1)
    assert len(htmlmod.unescape(desc)) <= guides.DESCRIPTION_MAX
    assert f'<link rel="canonical" href="{BASE}{glossary.path(lang)}">' in doc
    for code in LANGS:
        assert f'hreflang="{code}" href="{BASE}{glossary.path(code)}"' in doc
    assert 'name="robots"' not in doc.split("</head>")[0]


@pytest.mark.parametrize("lang", LANGS)
def test_every_term_is_a_defined_term_with_its_own_anchor(lang):
    doc = glossary.page(lang, BASE)
    ld = _ld(doc)
    assert {d["@type"] for d in ld} == {"DefinedTermSet", "BreadcrumbList"}
    term_set = next(d for d in ld if d["@type"] == "DefinedTermSet")
    terms = learn.glossary(lang)
    assert len(term_set["hasDefinedTerm"]) == len(terms)
    ids = re.findall(r'<div class="gl-term" id="([^"]+)"', doc)
    assert len(ids) == len(set(ids)) == len(terms)
    for t in term_set["hasDefinedTerm"]:
        page, frag = t["url"].split("#")
        assert page == f"{BASE}{glossary.path(lang)}"
        assert frag in ids


@pytest.mark.parametrize("lang", LANGS)
def test_every_link_into_a_guide_is_a_page_that_exists(lang):
    doc = glossary.page(lang, BASE)
    links = re.findall(r'class="gl-go" href="([^"]+)"', doc)
    assert links, "terms taught by a public guide link to it"
    prefix = guides.PATHS[lang]
    for href in links:
        assert href.startswith(prefix)
        assert guides.find(href.removeprefix(prefix), lang) is not None, href


def test_a_term_taught_by_a_guide_not_served_here_has_no_link(monkeypatch):
    monkeypatch.setattr(guides, "PUBLIC", ("tax-es",))
    glossary.page.cache_clear()
    try:
        doc = glossary.page("en", BASE)
        start = learn.lesson("what-is-a-stock", "en")
        assert f'href="{guides.PATHS["en"]}{start.slug}"' not in doc
    finally:
        glossary.page.cache_clear()


def test_a_glossary_entry_is_text_never_markup(monkeypatch):
    hostile = learn.Term(id="evil", label='<img src=x onerror="a()">',
                         aliases=("</script><b>",), desc="<script>x()</script>",
                         lesson="")
    monkeypatch.setattr(learn, "glossary", lambda lang: (hostile,))
    glossary.page.cache_clear()
    try:
        doc = glossary.page("en", BASE)
    finally:
        glossary.page.cache_clear()
    main = doc.split("<main>")[1].split("</main>")[0]
    assert "<img" not in main and "<script>x()" not in main and "<b>" not in main
    assert "&lt;img" in main
    # And the structured data cannot close its own block.
    ld = doc.split('<script type="application/ld+json">')[1].split("</script>")[0]
    assert "<" not in ld


@pytest.mark.parametrize("lang", LANGS)
def test_the_guides_lead_to_the_glossary(lang):
    href = f'href="{glossary.path(lang)}"'
    assert href in guides.index(lang, BASE)
    assert 'href="#glossary"' in guides.index(lang, BASE)
    learning = next(i for i in guides.lesson_ids()
                    if guides.path_of(i) != guides.TAX_PATH)
    assert href in guides.page(learning, lang, BASE)


def test_served_indexed_and_listed(client):
    for lang in LANGS:
        r = client.get(glossary.path(lang))
        assert r.status_code == 200, lang
        assert "x-robots-tag" not in r.headers
        assert r.headers["cache-control"] == "public, max-age=3600"
        assert "sha256-" in r.headers["content-security-policy"]
        assert "'unsafe-inline'" not in r.headers["content-security-policy"]
        assert f"{BASE}{glossary.path(lang)}</loc>" in client.get("/sitemap.xml").text
    llms = client.get("/llms.txt").text
    assert f"({BASE}{glossary.path('en')})" in llms
    # The English slug is no Spanish address.
    assert client.get("/es/guias/glossary").status_code == 404


def test_its_faces_are_the_guides(client):
    r = client.get(glossary.path("es"))
    assert csp.source(seo.FONT_FACES_CSS) in r.headers["content-security-policy"]

