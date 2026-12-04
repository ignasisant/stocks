"""The public guides: the learn lessons as indexable pages.

These pages exist to be found from a search box, so what is checked here is
what a search result and a crawler read: a title and a description that fit, a
canonical and hreflang pair that point at each other, structured data that
parses, and a body that cannot carry markup a lesson file did not mean.
"""

import html as htmlmod
import json
import re

import pytest

from stocks import learn
from stocks.web import csp, guides, seo

BASE = "https://mybrainstock.example"
LANGS = tuple(guides.PATHS)


def test_every_public_path_is_a_real_learn_path():
    known = {p.id for p in learn.paths()}
    assert set(guides.PUBLIC) <= known
    assert guides.lesson_ids()


@pytest.mark.parametrize("lang", LANGS)
def test_every_guide_names_its_own_slug_and_description(lang):
    """The fallbacks are for the app; a public page gets written ones."""
    for lesson_id in guides.lesson_ids():
        lesson = learn.lesson(lesson_id, lang)
        assert lesson.slug != lesson.id, (lang, lesson_id)
        assert lesson.description, (lang, lesson_id)
        assert len(lesson.description) <= guides.DESCRIPTION_MAX, (lang, lesson_id)


@pytest.mark.parametrize("lang", LANGS)
def test_slugs_are_unique_within_a_language(lang):
    slugs = [learn.lesson(i, lang).slug for i in guides.lesson_ids()]
    assert len(slugs) == len(set(slugs))
    for slug in slugs:
        assert guides.find(slug, lang).slug == slug


def test_a_lesson_outside_the_public_paths_has_no_page(monkeypatch):
    monkeypatch.setattr(guides, "PUBLIC", ("tax-es",))
    private = next(i for p in learn.paths() if p.id == "start" for i in p.lessons)
    assert guides.find(learn.lesson(private, "en").slug, "en") is None
    assert guides.find("no-such-guide", "es") is None


def _head(html: str) -> str:
    return html.split("</head>", 1)[0]


@pytest.mark.parametrize("lang", LANGS)
def test_each_page_carries_what_a_result_line_needs(lang):
    for lesson_id in guides.lesson_ids():
        html = guides.page(lesson_id, lang, BASE)
        # What a result line shows: the text, not its HTML escapes.
        title = htmlmod.unescape(re.search(r"<title>(.*?)</title>", html).group(1))
        assert len(title) <= guides.TITLE_MAX, title
        assert f'<html lang="{lang}">' in html
        assert 'name="robots"' not in _head(html), "guides are meant to be indexed"
        canonical = f'<link rel="canonical" href="{BASE}{guides.href(lesson_id, lang)}">'
        assert canonical in html
        for code in (*LANGS, "x-default"):
            assert f'hreflang="{code}"' in _head(html)


def test_the_language_pair_points_at_each_other():
    for lesson_id in guides.lesson_ids():
        es = guides.page(lesson_id, "es", BASE)
        en = guides.page(lesson_id, "en", BASE)
        es_url = f"{BASE}{guides.href(lesson_id, 'es')}"
        en_url = f"{BASE}{guides.href(lesson_id, 'en')}"
        for html in (es, en):
            assert f'hreflang="es" href="{es_url}"' in html
            assert f'hreflang="en" href="{en_url}"' in html
            assert f'hreflang="x-default" href="{es_url}"' in html


@pytest.mark.parametrize("lang", LANGS)
def test_structured_data_parses(lang):
    html = guides.page("revolut-tax-return", lang, BASE)
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    data = json.loads(block.group(1))
    article, crumbs = data
    assert article["@type"] == "Article"
    assert article["dateModified"] == learn.lesson("revolut-tax-return", lang).as_of
    assert crumbs["@type"] == "BreadcrumbList"
    assert crumbs["itemListElement"][-1]["item"].endswith(
        guides.href("revolut-tax-return", lang))


def test_the_body_is_escaped_before_markdown_is_applied():
    html = guides.render_body(
        "Hi <script>x</script> **bold** and *it*\n\n## Head\n- one\n- **two**"
    )
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<strong>bold</strong>" in html and "<em>it</em>" in html
    assert '<h2 id="head">Head</h2>' in html
    assert "<ul><li>one</li><li><strong>two</strong></li></ul>" in html


def test_a_list_after_a_paragraph_line_closes_the_paragraph():
    html = guides.render_body("Intro line\n- a\n- b\nAfter")
    assert html == "<p>Intro line</p><ul><li>a</li><li>b</li></ul><p>After</p>"


def _cta(html: str) -> str:
    return html.split('<aside class="cta">')[1].split("</aside>")[0]


def test_the_cta_carries_the_source_token_and_language():
    es = _cta(guides.page("fifo", "es", BASE))
    assert 'class="cta-btn" href="/?signin=1&amp;lang=es&amp;src=guide-fifo"' in es
    en = guides.page("forms-720-721", "en", BASE)
    assert 'class="cta-btn" href="/?signin=1&amp;src=guide-forms-720-721"' in _cta(en)
    # The bar's sign-in carries the lesson's token too, not the index's.
    assert 'class="ghost" href="/?signin=1&amp;src=guide-forms-720-721"' in en


@pytest.mark.parametrize("lang", LANGS)
def test_no_cta_points_at_the_retired_guest_demo(lang):
    # #300 retired guest mode: ?guest=1 now bounces to the landing.
    for lesson_id in guides.lesson_ids():
        assert "guest=1" not in guides.page(lesson_id, lang, BASE)


@pytest.mark.parametrize("lang", LANGS)
def test_every_guide_offers_a_free_next_step_to_a_reader_not_ready_to_sign_up(lang):
    """A tax guide offers the FIFO calculator; a first-steps or a returns
    guide, whose reader has no sale to work out, the glossary (SEO-08)."""
    calc = f'href="{guides.calculator_href(lang)}"'
    gloss = f'href="{guides.glossary_href(lang)}"'
    for lesson_id in guides.lesson_ids():
        html = guides.page(lesson_id, lang, BASE)
        side = html.split('<aside class="l-side">')[1].split("</aside>")[0]
        tax = guides.path_of(lesson_id) == guides.TAX_PATH
        want, other = (calc, gloss) if tax else (gloss, calc)
        assert want in _cta(html) and want in side, (lang, lesson_id)
        assert other not in _cta(html) and other not in side, (lang, lesson_id)


@pytest.mark.parametrize("lang", LANGS)
def test_a_learning_guide_never_promises_the_tax_sums(lang):
    """The FIFO pitch belongs to the tax guides only."""
    for lesson_id in guides.lesson_ids():
        if guides.path_of(lesson_id) == guides.TAX_PATH:
            continue
        cta = _cta(guides.page(lesson_id, lang, BASE))
        assert "FIFO" not in cta, (lang, lesson_id)


@pytest.mark.parametrize("lang", LANGS)
def test_the_index_lists_every_guide(lang):
    html = guides.index(lang, BASE)
    for lesson_id in guides.lesson_ids():
        assert f'href="{guides.href(lesson_id, lang)}"' in html


def test_the_policy_allows_exactly_the_documents_own_blocks():
    """A lesson wears the index's faces, declared in a hashed block."""
    html = guides.page("fifo", "en", BASE)
    policy = guides.policy(html)
    assert csp.source(seo.FONT_FACES_CSS) in policy
    assert "font-src 'self';" in policy
    assert "'unsafe-inline'" not in policy
    for face in ("Epilogue", "Instrument Sans", "Martian Mono"):
        assert f"font-family: '{face} fb'" in html


def test_heading_anchors_are_unique_and_plain():
    ids = [hid for hid, _ in guides._heads("## Año 1\n## Año 1\n## ¿Qué?\n## ***")]
    assert ids == ["ano-1", "ano-1-2", "que", "section"]


@pytest.mark.parametrize("lang", LANGS)
def test_the_contents_point_at_every_heading_of_the_text(lang):
    for lesson_id in guides.lesson_ids():
        html = guides.page(lesson_id, lang, BASE)
        body = html.split('<article class="l-body">')[1].split("</article>")[0]
        ids = re.findall(r'<h2 id="([^"]+)"', body)
        assert ids and len(ids) == len(set(ids)), lesson_id
        toc = html.split('<nav class="toc"')[1].split("</nav>")[0]
        assert re.findall(r'href="#([^"]+)"', toc) == ids, lesson_id
        folded = html.split('<details class="toc-m">')[1].split("</details>")[0]
        assert re.findall(r'href="#([^"]+)"', folded) == ids, lesson_id


@pytest.mark.parametrize("lang", LANGS)
def test_more_guides_reach_every_other_guide_but_not_itself(lang):
    for lesson_id in guides.lesson_ids():
        more = guides.page(lesson_id, lang, BASE).split('class="wrap l-more"')[1]
        more = more.split("</section>")[0]
        assert f'href="{guides.href(lesson_id, lang)}"' not in more
        for other in guides.lesson_ids():
            if other != lesson_id:
                assert f'href="{guides.href(other, lang)}"' in more, (lesson_id, other)
        assert f'href="{guides.PATHS[lang]}"' in more


@pytest.mark.parametrize("lang", LANGS)
def test_the_index_wears_the_landing_faces_and_opens_no_host(lang):
    """The index wears the landing's faces, from this origin."""
    html = guides.index(lang, BASE)
    policy = guides.policy(html)
    assert "fonts.g" not in policy and "fonts.g" not in html
    assert "'unsafe-inline'" not in policy
    # Declared as on the landing, so no stylesheet request precedes them.
    assert seo.font_links() in html
    assert '<link rel="stylesheet"' not in html
    # Until they arrive, a width-matched local face holds the line breaks, so
    # the swap does not shove the hero down the screen.
    for face in ("Epilogue", "Instrument Sans", "Martian Mono"):
        assert f"'{face}', '{face} fb'" in html
        assert f"font-family: '{face} fb'" in html


def test_every_guide_sits_in_exactly_one_group_of_the_index():
    grouped = [i for _, ids in guides.GROUPS for i in ids]
    assert sorted(grouped) == sorted(guides.lesson_ids())
    assert len(grouped) == len(set(grouped))


@pytest.mark.parametrize("lang", LANGS)
def test_the_index_heading_is_the_title_google_reads(lang):
    h1 = guides._INDEX_UI[lang]["h1"]
    assert h1.count("[") == h1.count("]") == 1
    assert h1.replace("[", "").replace("]", "") == guides._UI[lang]["index_title"]


def test_the_index_copy_has_the_same_keys_in_every_language():
    keys = {lang: set(guides._INDEX_UI[lang]) for lang in LANGS}
    assert all(k == keys["en"] for k in keys.values())
    for lang in LANGS:
        assert set(guides._INDEX_UI[lang]["groups"]) == {
            *(g for g, _ in guides.GROUPS), "glossary"}


@pytest.mark.parametrize("lang", LANGS)
def test_the_index_offers_sign_in_and_the_calculator(lang):
    html = guides.index(lang, BASE)
    lang_q = "" if lang == "en" else f"lang={lang}&amp;"
    for src in ("guide-index", "guide-index-bar"):
        assert f'href="/?signin=1&amp;{lang_q}src={src}"' in html
    assert f'href="{guides.calculator_href(lang)}"' in html
    assert "guest=1" not in html
    for key, _ in guides.GROUPS:
        assert f'href="#{key}"' in html and f'id="{key}"' in html


def test_the_sitemap_lists_both_languages_of_every_guide():
    xml = seo.sitemap_xml(BASE, lastmod="2026-10-31", pages=guides.sitemap_pages())
    for lesson_id in guides.lesson_ids():
        for lang in LANGS:
            assert f"<loc>{BASE}{guides.href(lesson_id, lang)}</loc>" in xml
    for path in guides.PATHS.values():
        assert f"<loc>{BASE}{path}</loc>" in xml


def test_robots_allows_the_guides():
    lines = seo.robots_txt(BASE).splitlines()
    star = lines[lines.index("User-agent: *"):]
    assert f"Allow: {guides.PATHS['en']}" in star
    assert not any(
        line.startswith("Disallow:") and guides.PATHS["es"].startswith(line[10:])
        for line in star if line != "Disallow: /"
    )


# ------------------------------------------------- what a rich result reads (SEO-03)


def _article(lesson_id: str, lang: str) -> dict:
    html = guides.page(lesson_id, lang, BASE)
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    return json.loads(block.group(1))[0]


@pytest.mark.parametrize("lang", LANGS)
def test_every_article_says_when_by_whom_and_with_which_picture(lang):
    """What Google's Article result asks for: a publication date no later
    than the last change, an author, and an image of a declared size."""
    for lesson_id in guides.lesson_ids():
        article = _article(lesson_id, lang)
        lesson = learn.lesson(lesson_id, lang)
        assert article["datePublished"] == lesson.published
        assert article["datePublished"] <= article["dateModified"] == lesson.as_of
        assert article["author"]["name"] == seo.SITE_NAME
        assert article["author"]["url"].startswith(BASE)
        assert article["publisher"]["logo"]["url"].startswith(BASE)
        image = article["image"]
        assert image["url"] == f"{BASE}{seo.guide_image_path(lang, lesson_id)}"
        assert (image["width"], image["height"]) == (seo.OG_IMAGE_W, seo.OG_IMAGE_H)


def test_every_lesson_file_says_when_it_went_up():
    for path in sorted(learn.LEARN_DIR.glob("*/*.md")):
        lesson = learn.parse_lesson(path.read_text(), path.name)
        assert re.search(r"^published: \d{4}-\d{2}-\d{2}$", path.read_text(), re.M), path
        assert lesson.published <= lesson.as_of, path


def test_a_file_without_a_publication_date_falls_back_to_its_review_date():
    text = guides.learn.LEARN_DIR.joinpath("en", "beta-and-benchmarks.md").read_text()
    lesson = learn.parse_lesson(re.sub(r"^published: .*\n", "", text, flags=re.M))
    assert lesson.published == lesson.as_of


@pytest.mark.parametrize("lang", LANGS)
def test_the_unfurl_shows_the_guides_own_card_at_its_size(lang):
    lesson_id = guides.lesson_ids()[0]
    head = _head(guides.page(lesson_id, lang, BASE))
    image = f"{BASE}{seo.guide_image_path(lang, lesson_id)}"
    assert f'property="og:image" content="{image}"' in head
    assert f'property="og:image:width" content="{seo.OG_IMAGE_W}"' in head
    assert f'property="og:image:height" content="{seo.OG_IMAGE_H}"' in head
    assert 'property="og:image:alt" content="' in head


def test_no_two_guides_share_a_card():
    import io

    from PIL import Image

    drawn = {}
    for lang in LANGS:
        for lesson_id in guides.lesson_ids()[:3]:
            png = guides.image(lesson_id, lang)
            assert png is not None
            assert Image.open(io.BytesIO(png)).size == (seo.OG_IMAGE_W, seo.OG_IMAGE_H)
            drawn[(lang, lesson_id)] = png
    assert len(set(drawn.values())) == len(drawn)


def test_only_a_public_guide_has_a_card():
    assert guides.image(guides.lesson_ids()[0], "xx") is None
    assert guides.image("no-such-guide", "en") is None
