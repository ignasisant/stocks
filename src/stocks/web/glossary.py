"""The glossary as one public page per language, beside the guides.

"Qué es el TER", "TWR significado", "drawdown definición": people search for a
single word long before they look for a whole guide. The app's Learn glossary
(`learn.glossary`) already defines every term the lessons use, so the same
file is served here: one page per language, an anchor per term (`#ter`), each
term linked to the public guide that teaches it, and a `DefinedTermSet` so a
search engine reads the list as definitions (SEO-08).

Delivery is the guides' (`web/guides`): built from constants, cached, the
inline CSS hashed into the page's own CSP.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache

from stocks import learn
from stocks.web import guides
from stocks.web.markup import esc

SLUGS = guides.GLOSSARY_SLUGS

_COPY = {
    "en": {
        "title": "Investing glossary: {n} terms in plain words",
        "h1": "Investing glossary",
        "desc": "{n} investing terms in one or two lines (ETF, TER, TWR, IRR, "
                "VaR, beta, FIFO), each linked to the free guide that covers it.",
        "letters": "Letters",
        "also": "Also",
        "guide": "Guide",
    },
    "es": {
        "title": "Glosario de inversión: {n} términos explicados",
        "h1": "Glosario de inversión",
        "desc": "{n} términos de inversión en una o dos líneas (ETF, TER, TWR, "
                "TIR, VaR, beta, FIFO), cada uno enlazado a la guía gratuita "
                "que lo explica.",
        "letters": "Letras",
        "also": "También",
        "guide": "Guía",
    },
    "it": {
        "title": "Glossario degli investimenti: {n} termini",
        "h1": "Glossario degli investimenti",
        "desc": "{n} termini d'investimento in una o due righe (ETF, TER, TWR, "
                "IRR, VaR, beta, FIFO), ognuno collegato alla guida gratuita "
                "che lo spiega.",
        "letters": "Lettere",
        "also": "Anche",
        "guide": "Guida",
    },
}

_CSS = """
.gl-page { display: flex; flex-direction: column; gap: 28px; padding-block: 40px 56px; }
.gl-page .l-head { padding-bottom: 0; }
.gl-az { display: flex; flex-wrap: wrap; gap: 6px; }
.gl-az a { display: inline-flex; align-items: center; justify-content: center;
  min-width: 36px; height: 36px; padding: 0 8px; border-radius: 10px;
  border: 1px solid var(--border); color: var(--text-2); font-weight: 600;
  font-size: 0.9375rem; }
.gl-sec { display: flex; flex-direction: column; gap: 12px; scroll-margin-top: 76px; }
.gl-sec h2 { font-family: var(--f-display); font-size: 1.5rem; font-weight: 700; }
.gl-list { display: grid; gap: 12px; margin: 0;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr)); }
.gl-term { display: flex; flex-direction: column; gap: 6px; padding: 14px 16px;
  border-radius: 14px; border: 1px solid var(--border); background: var(--raised);
  scroll-margin-top: 84px; }
.gl-term:target { border-color: var(--accent-edge); background: var(--card); }
.gl-term dt { font-weight: 700; color: var(--text); font-size: 1.0625rem; }
.gl-term dd { margin: 0; color: var(--text-2); font-size: 0.9375rem; line-height: 1.5; }
.gl-term .gl-also { color: var(--muted); font-size: 0.8125rem; }
.gl-term .gl-go { display: inline-block; color: var(--accent); font-weight: 600;
  font-size: 0.875rem; }
.gl-term .gl-nw { white-space: nowrap; }
.gl-term .gl-go svg { width: 14px; height: 14px; margin-left: 6px; vertical-align: -2px; }
@media (max-width: 640px) { .gl-page { padding-block: 24px 32px; } }
@media (hover: hover) {
  .gl-az a:hover { border-color: var(--accent-edge); color: var(--text); }
  .gl-term .gl-go:hover { text-decoration: underline; } }
@media (pointer: coarse) {
  .gl-az a { min-width: 44px; height: 44px; }
  .gl-term .gl-go { padding-block: 12px; } }
"""


def path(lang: str) -> str:
    """The glossary's public path in `lang`."""
    return guides.glossary_href(lang)


def find(slug: str, lang: str) -> bool:
    """Whether `slug` is the glossary's in `lang`."""
    return SLUGS.get(guides._lang(lang)) == slug


def _alternates() -> dict[str, str]:
    out = {code: path(code) for code in guides.PATHS}
    return {**out, "x-default": out[guides.X_DEFAULT]}


def anchor(term: learn.Term) -> str:
    """A term's fragment on the page: `market_cap` → `market-cap`."""
    return term.id.replace("_", "-")


def _letter(label: str) -> str:
    """The index letter a label files under: "Índice" → "I", "52-week" → "#"."""
    bare = unicodedata.normalize("NFKD", label)
    first = next((c for c in bare if not unicodedata.combining(c)), "#").upper()
    return first if "A" <= first <= "Z" else "#"


def _sections(lang: str) -> list[tuple[str, list[learn.Term]]]:
    out: dict[str, list[learn.Term]] = {}
    for term in learn.glossary(lang):
        out.setdefault(_letter(term.label), []).append(term)
    return sorted(out.items(), key=lambda kv: (kv[0] != "#", kv[0]))


def _glued(text: str) -> str:
    """"400 €" and "1 %" kept on one line."""
    return text.replace(" €", "\u00a0€").replace(" %", "\u00a0%")


def _term(term: learn.Term, lang: str) -> str:
    c = _COPY[lang]
    also = (f'<span class="gl-also">{esc(c["also"])}: {esc(", ".join(term.aliases))}'
            "</span>") if term.aliases else ""
    # Only a guide this site actually serves: a link must never 404.
    lesson = learn.lesson(term.lesson, lang) if term.lesson else None
    go = ""
    if lesson is not None and guides.find(lesson.slug, lang) is not None:
        # The arrow keeps the title's last word with it, never a line alone.
        head, _, last = f'{c["guide"]}: {lesson.title}'.rpartition(" ")
        go = (f'<a class="gl-go" href="{esc(guides.href(lesson.id, lang))}">'
              f'{esc(head)} <span class="gl-nw">{esc(last)}{guides._ICON_ARROW}'
              "</span></a>")
    return (
        f'<div class="gl-term" id="{esc(anchor(term))}"><dt>{esc(term.label)}</dt>'
        f"<dd>{guides._inline(_glued(term.desc))}</dd>"
        f"{f'<dd>{also}</dd>' if also else ''}{f'<dd>{go}</dd>' if go else ''}</div>"
    )


def _main(lang: str, crumbs: str) -> str:
    c = _COPY[lang]
    n = len(learn.glossary(lang))
    sections = _sections(lang)
    az = "".join(
        f'<a href="#l-{"num" if k == "#" else k.lower()}">{esc(k)}</a>'
        for k, _ in sections
    )
    body = "".join(
        f'<section class="gl-sec" id="l-{"num" if k == "#" else k.lower()}" '
        f'aria-label="{esc(k)}"><h2 aria-hidden="true">{esc(k)}</h2>'
        f'<dl class="gl-list">{"".join(_term(t, lang) for t in terms)}</dl></section>'
        for k, terms in sections
    )
    return (
        '<div class="wrap gl-page"><header class="l-head">'
        f"{crumbs}<h1>{esc(c['h1'])}</h1>"
        f'<p class="lede">{esc(c["desc"].format(n=n))}</p></header>'
        f'<nav class="gl-az" aria-label="{esc(c["letters"])}">{az}</nav>'
        f"{body}</div>"
    )


@lru_cache(maxsize=8)
def page(lang: str, base_url: str) -> str:
    """The glossary in `lang`, in the guides' bar, faces and footer."""
    lang = guides._lang(lang)
    c = _COPY[lang]
    terms = learn.glossary(lang)
    n = len(terms)
    url = guides._abs(base_url, path(lang))
    crumbs, crumbs_ld = guides._crumbs_for(lang, base_url, (c["h1"], path(lang)))
    alternates = _alternates()
    desc = c["desc"].format(n=n)
    term_set = {
        "@context": "https://schema.org",
        "@type": "DefinedTermSet",
        "@id": url,
        "name": c["h1"],
        "description": desc,
        "inLanguage": lang,
        "url": url,
        "hasDefinedTerm": [
            {
                "@type": "DefinedTerm",
                "name": t.label,
                "description": t.desc,
                "termCode": t.id,
                "url": f"{url}#{anchor(t)}",
                **({"alternateName": list(t.aliases)} if t.aliases else {}),
            }
            for t in terms
        ],
    }
    return (
        guides._head(lang, base_url, title=c["title"].format(n=n), desc=desc,
                     alternates=alternates, og_type="website",
                     ld=[term_set, crumbs_ld])
        + f"<style>{guides._INDEX_CSS}{guides._LESSON_CSS}{_CSS}</style>"
        f"{guides._FONT_LINKS}"
        '</head><body class="gu">'
        f'{guides._index_bar(lang, alternates, src="glossary", current="true")}'
        f"<main>{_main(lang, crumbs)}</main>"
        f"{guides._index_footer(lang, alternates)}</body></html>"
    )


def sitemap_pages() -> list[tuple[str, dict[str, str], str]]:
    """(path, hreflang alternates, lastmod) of the glossary in each language."""
    alts = _alternates()
    newest = max(
        (x.as_of for i in guides.lesson_ids() for lang in guides.PATHS
         if (x := learn.lesson(i, lang)) is not None),
        default="",
    )
    return [(alts[lang], alts, newest) for lang in guides.PATHS]


def llms_entry(lang: str = "en") -> tuple[str, str, str]:
    """(title, path, description) for `/llms.txt`."""
    c = _COPY[lang]
    n = len(learn.glossary(lang))
    return c["h1"], path(lang), c["desc"].format(n=n)
