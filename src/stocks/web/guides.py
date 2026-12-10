"""The public lessons as indexable pages: `/es/guias/`, `/guides/`.

The Learn page (`stocks.learn`) is a page of the app, and the app is a
JavaScript shell kept out of search indexes. Its tax path is also exactly what
somebody types into a search box in April — "cómo declarar Revolut", "regla de
los dos meses" — so the same files are served here a second time, as plain
documents a crawler reads in full: one page per lesson per language, an index
per language, and a sitemap entry for each (`sitemap_pages`).

Same delivery as `legal`: built from constants, cached, inline CSS hashed into
the page's own CSP. The index and the lessons wear the landing's brand, faces
included, loaded the landing's non-blocking way, and `policy` opens the font
hosts for those documents alone. Only the paths in `PUBLIC` are served; a
path joins once each of its lessons carries a `slug` and a `description` in
every language (`tests/test_guides.py` holds that).

The body is the lesson's markdown, in the subset the files use: `##`
headings, paragraphs, `-` lists, `**bold**` and `*italic*`. Everything is
escaped first, so a stray `<` in a lesson is text, never markup.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

from stocks import learn
from stocks.i18n import translate
from stocks.web import csp, seo
from stocks.web.landing import (
    ASSET_BASE,
    CALCULATOR_SLUGS,
    PATH_EN,
    PATH_ES,
    PATH_GUIDES_EN,
    PATH_GUIDES_ES,
    PATH_GUIDES_IT,
    PATH_IT,
)
from stocks.web.markup import esc

# Where each language's guides live. The Spanish and Italian ones sit under
# their landing's `/es/` and `/it/`, which the gate and robots.txt already
# treat as public.
PATHS = {"en": PATH_GUIDES_EN, "es": PATH_GUIDES_ES, "it": PATH_GUIDES_IT}
# Each language's landing, where a guide's "MyBrainStock" link goes.
_HOMES = {"en": PATH_EN, "es": PATH_ES, "it": PATH_IT}
_OG_LOCALE = {"en": "en_US", "es": "es_ES", "it": "it_IT"}

# The learn paths published here: the tax path is the one people search for,
# and the first steps and the returns-and-risk ones answer the questions a
# new investor types ("qué es un ETF", "TWR vs TIR") (SEO-08).
PUBLIC = ("tax-es", "start", "returns")
# The path whose readers are one click from the FIFO calculator; every other
# path's reader is offered the glossary instead.
TAX_PATH = "tax-es"

# The glossary's public slug in each language (`web/glossary.py`).
GLOSSARY_SLUGS = {"en": "glossary", "es": "glosario", "it": "glossario"}

# Where an unmatched locale lands: these guides are written for Spanish
# residents first, so the Spanish page is the source.
X_DEFAULT = "es"


TITLE_MAX = 60
DESCRIPTION_MAX = 160

_UI = {
    "en": {
        "index_title": "Spanish tax guides for investors",
        "index_body": "Short guides to declaring shares, ETFs and dividends "
                      "on a Spanish tax return, and to reading return, risk and "
                      "costs, with worked examples in euros.",
        "home": "Guides",
        "minutes": "{n} min read",
        "related": "More guides",
        "cta_title": "Let MyBrainStock do the sums",
        "cta_body": "Import your broker's statement and it works out FIFO, "
                    "each trade in euros and the two-month rule for you.",
        "cta_signin": "Start free with Google",
        "cta_calc": "Or try the FIFO calculator, no sign-up",
        "read_in": "Read in English",
        "calc_title": "FIFO share calculator",
        "calc_body": "Paste your trades: FIFO gain, two-month rule, estimated tax.",
        "learn_cta_title": "See these numbers on your own portfolio",
        "learn_cta_body": "Import your broker's statement: real return (TWR and "
                          "IRR), risk, dividends and currency, worked out for you.",
        "cta_gloss": "Or look a term up in the glossary",
        "gloss_title": "Investing glossary",
        "gloss_body": "{n} terms in plain words, each linked to the guide "
                      "that explains it.",
    },
    "es": {
        "index_title": "Guías de fiscalidad para inversores en España",
        "index_body": "Guías cortas para declarar acciones, ETF y dividendos "
                      "en la renta y para entender rentabilidad, riesgo y "
                      "costes, con ejemplos en euros.",
        "home": "Guías",
        "minutes": "{n} min de lectura",
        "related": "Más guías",
        "cta_title": "Deja que MyBrainStock haga las cuentas",
        "cta_body": "Importa el extracto de tu bróker y calcula FIFO, cada "
                    "operación en euros y la regla de los dos meses.",
        "cta_signin": "Empieza gratis con Google",
        "cta_calc": "O prueba la calculadora FIFO, sin registro",
        "read_in": "Leer en español",
        "calc_title": "Calculadora FIFO de acciones",
        "calc_body": "Pega tus operaciones: ganancia FIFO, dos meses, impuesto.",
        "learn_cta_title": "Mira estas cifras en tu propia cartera",
        "learn_cta_body": "Importa el extracto de tu bróker: rentabilidad real "
                          "(TWR y TIR), riesgo, dividendos y divisa, ya calculados.",
        "cta_gloss": "O busca un término en el glosario",
        "gloss_title": "Glosario de inversión",
        "gloss_body": "{n} términos en palabras sencillas, cada uno enlazado a "
                      "la guía que lo explica.",
    },
    "it": {
        "index_title": "Guide al fisco spagnolo per investitori",
        "index_body": "Guide brevi per dichiarare azioni, ETF e dividendi "
                      "nella dichiarazione dei redditi spagnola e per capire "
                      "rendimento, rischio e costi, con esempi in euro.",
        "home": "Guide",
        "minutes": "{n} min di lettura",
        "related": "Altre guide",
        "cta_title": "Lascia fare i conti a MyBrainStock",
        "cta_body": "Importa l'estratto conto del tuo broker: calcola FIFO, "
                    "ogni operazione in euro e la regola dei due mesi.",
        "cta_signin": "Inizia gratis con Google",
        "cta_calc": "Oppure prova il calcolatore FIFO, senza registrazione",
        "read_in": "Leggi in italiano",
        "calc_title": "Calcolatore FIFO per azioni",
        "calc_body": "Incolla le operazioni: plusvalenza FIFO, due mesi, imposta.",
        "learn_cta_title": "Guarda questi numeri sul tuo portafoglio",
        "learn_cta_body": "Importa l'estratto conto del tuo broker: rendimento "
                          "reale (TWR e IRR), rischio, dividendi e valuta, "
                          "già calcolati.",
        "cta_gloss": "Oppure cerca un termine nel glossario",
        "gloss_title": "Glossario degli investimenti",
        "gloss_body": "{n} termini in parole semplici, ognuno collegato alla "
                      "guida che lo spiega.",
    },
}

def _lang(lang: str | None) -> str:
    return lang if lang in PATHS else "en"


def image(lesson_id: str, lang: str) -> bytes | None:
    """The guide's preview card, or None for a guide that is not public."""
    from stocks.web import og_image

    if lang not in PATHS or lesson_id not in lesson_ids():
        return None
    lesson = learn.lesson(lesson_id, lang)
    if lesson is None:
        return None
    kicker = _UI[lang]["minutes"].format(n=lesson.minutes)
    return og_image.guide_image(f"{lang}/{lesson_id}", lesson.title, kicker)


def lesson_ids() -> tuple[str, ...]:
    """Every published lesson, in the order its path lists it."""
    return tuple(i for p in learn.paths() if p.id in PUBLIC for i in p.lessons)


def href(lesson_id: str, lang: str) -> str:
    """The lesson's public path in `lang`."""
    lesson = learn.lesson(lesson_id, lang)
    assert lesson is not None, lesson_id
    return f"{PATHS[_lang(lang)]}{lesson.slug}"


def find(slug: str, lang: str) -> learn.Lesson | None:
    """The published lesson at `slug` in `lang`, or None."""
    lesson = learn.by_slug(slug, _lang(lang))
    return lesson if lesson is not None and lesson.id in lesson_ids() else None


def _alternates(lesson_id: str | None) -> dict[str, str]:
    """hreflang → path for a lesson (or for the index when None)."""
    out = {
        code: href(lesson_id, code) if lesson_id else path
        for code, path in PATHS.items()
    }
    return {**out, "x-default": out[X_DEFAULT]}


# ------------------------------------------------------------------ markdown

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"\*(.+?)\*")


def _inline(text: str) -> str:
    out = esc(text)
    out = _BOLD.sub(r"<strong>\1</strong>", out)
    return _ITALIC.sub(r"<em>\1</em>", out)


def _plain(text: str) -> str:
    return text.replace("**", "").replace("*", "")


def _anchor(text: str) -> str:
    """A heading's fragment: "Dónde va en la renta" → "donde-va-en-la-renta"."""
    bare = unicodedata.normalize("NFKD", _plain(text))
    bare = "".join(c for c in bare if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "-", bare).strip("-") or "section"


def _heads(md: str) -> list[tuple[str, str]]:
    """(id, text) of each `##` heading, ids made unique in order."""
    out: list[tuple[str, str]] = []
    seen: dict[str, int] = {}
    for raw in md.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            base = _anchor(line[3:])
            seen[base] = seen.get(base, 0) + 1
            out.append((base if seen[base] == 1 else f"{base}-{seen[base]}", line[3:]))
    return out


def render_body(md: str) -> str:
    """The lesson body as HTML: headings, paragraphs and lists, escaped.

    Each heading carries an id (`_heads`), so a section can be linked to and
    the page's contents list points at it.
    """
    ids = iter(_heads(md))
    html: list[str] = []
    para: list[str] = []
    items: list[str] = []

    def flush() -> None:
        if para:
            html.append(f"<p>{_inline(' '.join(para))}</p>")
            para.clear()
        if items:
            lis = "".join(f"<li>{_inline(i)}</li>" for i in items)
            html.append(f"<ul>{lis}</ul>")
            items.clear()

    for raw in md.splitlines():
        line = raw.strip()
        if not line:
            flush()
        elif line.startswith("## "):
            flush()
            html.append(f'<h2 id="{next(ids)[0]}">{_inline(line[3:])}</h2>')
        elif line.startswith("- "):
            if para:
                flush()
            items.append(line[2:])
        else:
            if items:
                flush()
            para.append(line)
    flush()
    return "".join(html)


def description(lesson: learn.Lesson) -> str:
    """The search-result line: the file's own, or the opening paragraph cut."""
    if lesson.description:
        return lesson.description
    first = _plain(lesson.body.split("\n\n", 1)[0].replace("\n", " "))
    if len(first) <= DESCRIPTION_MAX:
        return first
    return first[: DESCRIPTION_MAX - 1].rsplit(" ", 1)[0] + "…"


def page_title(title: str) -> str:
    """`<title>`: the site name only when it still fits a result line."""
    full = f"{title} · MyBrainStock"
    return full if len(full) <= TITLE_MAX else title


# ------------------------------------------------------------------ document

def _abs(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}{path}"


def _json_ld(data: list[dict]) -> str:
    # `<` escaped so no string in the data can close the script block.
    text = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return f'<script type="application/ld+json">{text}</script>'


def _signin_href(lang: str, src: str) -> str:
    """The sign-in, carrying the language and the source token through it.

    The only way into the app: there is no guest demo since #300, so a link
    into an app page would bounce a signed-out reader back to the landing.
    """
    tail = ("" if lang == "en" else f"&lang={lang}") + f"&src={src}"
    return f"/?signin=1{tail}"


def glossary_href(lang: str) -> str:
    """The glossary's public path in `lang`."""
    lang = _lang(lang)
    return PATHS[lang] + GLOSSARY_SLUGS[lang]


def path_of(lesson_id: str) -> str:
    """The learn path a lesson belongs to ("" when none lists it)."""
    return next((p.id for p in learn.paths() if lesson_id in p.lessons), "")


def calculator_href(lang: str) -> str:
    """The FIFO calculator's public path in `lang`."""
    lang = _lang(lang)
    return PATHS[lang] + CALCULATOR_SLUGS[lang]


def _head(
    lang: str, base_url: str, *, title: str, desc: str,
    alternates: dict[str, str], og_type: str, ld: list[dict],
    image: str = seo.OG_IMAGE, image_alt: str = "",
) -> str:
    """Everything a search result and an unfurl read, up to the styles."""
    canonical = _abs(base_url, alternates[lang])
    links = "".join(
        f'<link rel="alternate" hreflang="{code}" href="{esc(_abs(base_url, p))}">'
        for code, p in alternates.items()
    )
    return (
        "<!doctype html>"
        f'<html lang="{lang}"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" '
        'content="width=device-width, initial-scale=1, viewport-fit=cover">'
        '<meta name="theme-color" content="#18161C">'
        f"<title>{esc(page_title(title))}</title>"
        f'<meta name="description" content="{esc(desc)}">'
        f'<link rel="canonical" href="{esc(canonical)}">{links}'
        f'<link rel="icon" href="{ASSET_BASE}favicon.svg" type="image/svg+xml">'
        f'<link rel="icon" href="{ASSET_BASE}icon-192.png" type="image/png"'
        ' sizes="192x192">'
        f'<meta property="og:type" content="{og_type}">'
        f'<meta property="og:title" content="{esc(title)}">'
        f'<meta property="og:description" content="{esc(desc)}">'
        f'<meta property="og:url" content="{esc(canonical)}">'
        '<meta property="og:site_name" content="MyBrainStock">'
        f'<meta property="og:locale" content="{_OG_LOCALE[lang]}">'
        f'<meta property="og:image" content="{esc(_abs(base_url, image))}">'
        f'<meta property="og:image:type" content="{seo.OG_IMAGE_TYPE}">'
        f'<meta property="og:image:width" content="{seo.OG_IMAGE_W}">'
        f'<meta property="og:image:height" content="{seo.OG_IMAGE_H}">'
        f'<meta property="og:image:alt" content="{esc(image_alt or title)}">'
        '<meta name="twitter:card" content="summary_large_image">'
        f"{_json_ld(ld)}"
    )


def _crumbs(lang: str, base_url: str, lesson: learn.Lesson | None) -> tuple[str, dict]:
    """The visible trail and its BreadcrumbList."""
    extra = None if lesson is None else (lesson.title, href(lesson.id, lang))
    return _crumbs_for(lang, base_url, extra)


def _crumbs_for(
    lang: str, base_url: str, extra: tuple[str, str] | None,
) -> tuple[str, dict]:
    """The trail to the guides index, plus one more page when `extra` is given."""
    ui = _UI[lang]
    trail = [("MyBrainStock", _HOMES[lang]),
             (ui["home"], PATHS[lang])]
    if extra is not None:
        trail.append(extra)
    html = " › ".join(
        f'<a href="{esc(p)}">{esc(name)}</a>' for name, p in trail[:-1]
    )
    ld = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": n, "name": name,
             "item": _abs(base_url, p)}
            for n, (name, p) in enumerate(trail, 1)
        ],
    }
    return f'<p class="crumbs">{html}</p>', ld


# ------------------------------------------------------------------ index
#
# The index is where a search lands, so it wears the landing: its bar, type,
# gradient and closing band. A lesson wears the same bar, faces and footer
# around the reading column (`page`, `_LESSON_CSS`).

# The guides in the order a reader looks for them: their broker first (the 720
# sits there because every broker guide ends on it), then how a sale is
# taxed, then what is still decidable before 31 December; after the tax, the
# first steps and then return and risk. Every published lesson is in exactly
# one group (`tests/test_guides.py`).
GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("broker", ("revolut-tax-return", "trade-republic-tax-return",
                "ibkr-tax-return", "degiro-tax-return", "forms-720-721")),
    ("selling", ("savings-base", "fifo", "two-month-rule",
                 "dividends-and-withholding")),
    ("year-end", ("year-end-checklist", "offsetting-losses", "tax-calendar")),
    ("start", ("what-is-a-stock", "funds-and-etfs", "brokers-and-exchanges",
               "order-types", "costs-of-investing", "market-hours",
               "ai-portfolio-analysis", "choosing-a-portfolio-tracker")),
    ("returns", ("total-return", "twr-vs-irr", "volatility-and-drawdown",
                 "value-at-risk", "beta-and-benchmarks", "currency-risk")),
)

# A broker guide's chip: name and the class that colours its dot.
_BROKERS = {
    "revolut-tax-return": ("Revolut", "b-rev"),
    "trade-republic-tax-return": ("Trade Republic", "b-tr"),
    "ibkr-tax-return": ("Interactive Brokers", "b-ibkr"),
    "degiro-tax-return": ("DEGIRO", "b-dg"),
}

# A review this close to the newest one reads as recent (green): in tax, the
# date is the first thing a reader checks.
RECENT_DAYS = 31

# `[word]` in `h1` is the word painted with the landing's gradient; without
# the brackets it is `_UI[lang]["index_title"]`, the `<title>` Google reads.
_INDEX_UI: dict[str, dict[str, Any]] = {
    "en": {
        "h1": "Spanish [tax] guides for investors",
        "eyebrow": "Guides · 2026 tax return",
        "facts": ("{n} guides and a calculator", "Tax reviewed for the 2026 return",
                  "Free, no sign-up"),
        "jump": "Jump to",
        "groups": {
            "broker": ("Your broker and Form 720",
                       "What to download, where each item goes on the return "
                       "and when Form 720 applies"),
            "selling": ("How a sale is taxed",
                        "The rules that set your gain and your tax"),
            "year-end": ("Losses and year end",
                         "What you can still decide before 31 December"),
            "start": ("Getting started",
                      "Stocks, funds, brokers, orders and what each one costs"),
            "returns": ("Returns and risk",
                        "How much you really made, and how much it can move"),
            "glossary": ("Glossary", "Every term, in one or two lines"),
        },
        "calc_tag": "Free tool · no sign-up",
        "steps": ("Paste buys and sells", "FIFO gain in euros",
                  "Tax and two-month rule"),
        "calc_open": "Open the calculator",
        "gloss_open": "Open the glossary",
        "gloss_tag": "Free · no sign-up",
        "read": "Read",
        "reviewed_on": "Reviewed",
        "min": "{n} min",
        "months": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug",
                   "Sep", "Oct", "Nov", "Dec"),
        "date": "{m} {d}, {y}",
        "nav": ("Product", "Guides", "FIFO calculator"),
        "sections": "Sections",
        "language": "Language",
        "home": "Home",
        "toc": "In this guide",
        "toc_n": "{n} sections",
        "all": "See all guides",
    },
    "es": {
        "h1": "Guías de [fiscalidad] para inversores en España",
        "eyebrow": "Guías · Renta 2026",
        "facts": ("{n} guías y una calculadora", "Fiscalidad revisada para la Renta 2026",
                  "Gratis, sin registro"),
        "jump": "Ir a",
        "groups": {
            "broker": ("Tu bróker y el 720",
                       "Qué descargar, dónde va cada cosa en la renta y "
                       "cuándo toca el 720"),
            "selling": ("Cómo tributa lo que vendes",
                        "Las reglas que deciden tu ganancia y tu impuesto"),
            "year-end": ("Pérdidas y fin de año",
                         "Lo que aún puedes decidir antes del 31 de diciembre"),
            "start": ("Para empezar a invertir",
                      "Acciones, fondos, brókers, órdenes y lo que cuesta cada cosa"),
            "returns": ("Rentabilidad y riesgo",
                        "Cuánto ganas de verdad y cuánto se puede mover"),
            "glossary": ("Glosario", "Cada término, en una o dos líneas"),
        },
        "calc_tag": "Herramienta gratis · sin registro",
        "steps": ("Pega compras y ventas", "Ganancia FIFO en euros",
                  "Impuesto y regla de dos meses"),
        "calc_open": "Abrir la calculadora",
        "gloss_open": "Abrir el glosario",
        "gloss_tag": "Gratis · sin registro",
        "read": "Leer",
        "reviewed_on": "Revisada",
        "min": "{n} min",
        "months": ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago",
                   "sep", "oct", "nov", "dic"),
        "date": "{d} {m} {y}",
        "nav": ("Producto", "Guías", "Calculadora FIFO"),
        "sections": "Secciones",
        "language": "Idioma",
        "home": "Inicio",
        "toc": "En esta guía",
        "toc_n": "{n} apartados",
        "all": "Ver todas las guías",
    },
    "it": {
        "h1": "Guide al [fisco] spagnolo per investitori",
        "eyebrow": "Guide · Dichiarazione 2026",
        "facts": ("{n} guide e un calcolatore",
                  "Fisco rivisto per la dichiarazione 2026",
                  "Gratis, senza registrazione"),
        "jump": "Vai a",
        "groups": {
            "broker": ("Il tuo broker e il modello 720",
                       "Cosa scaricare, dove va ogni voce nella dichiarazione "
                       "e quando serve il 720"),
            "selling": ("Come si tassa una vendita",
                        "Le regole che decidono plusvalenza e imposta"),
            "year-end": ("Minusvalenze e fine anno",
                         "Cosa puoi ancora decidere prima del 31 dicembre"),
            "start": ("Per iniziare",
                      "Azioni, fondi, broker, ordini e quanto costa ognuno"),
            "returns": ("Rendimento e rischio",
                        "Quanto hai guadagnato davvero e quanto può muoversi"),
            "glossary": ("Glossario", "Ogni termine, in una o due righe"),
        },
        "calc_tag": "Strumento gratuito · senza registrazione",
        "steps": ("Incolla acquisti e vendite", "Plusvalenza FIFO in euro",
                  "Imposta e regola dei due mesi"),
        "calc_open": "Apri il calcolatore",
        "gloss_open": "Apri il glossario",
        "gloss_tag": "Gratis · senza registrazione",
        "read": "Leggi",
        "reviewed_on": "Rivista",
        "min": "{n} min",
        "months": ("gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago",
                   "set", "ott", "nov", "dic"),
        "date": "{d} {m} {y}",
        "nav": ("Prodotto", "Guide", "Calcolatore FIFO"),
        "sections": "Sezioni",
        "language": "Lingua",
        "home": "Home",
        "toc": "In questa guida",
        "toc_n": "{n} sezioni",
        "all": "Vedi tutte le guide",
    },
}

_ICON_CALC = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="3" width="14"'
    ' height="18" rx="2"/><path d="M8 7h8M8 11h2M12 11h0M16 11h0M8 15h2M12 15h0'
    'M16 15v3"/></svg>'
)
_ICON_BOOK = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5a2 2 0 0 1 2-2h13v16'
    'H6a2 2 0 0 0-2 2V5z"/><path d="M4 19a2 2 0 0 0 2 2h13M9 8h6M9 12h4"/></svg>'
)
_ICON_ARROW = (
    '<svg viewBox="0 0 24 24" aria-hidden="true">'
    '<path d="M5 12h14M13 6l6 6-6 6"/></svg>'
)
_ICON_CHECK = (
    '<svg viewBox="0 0 24 24" aria-hidden="true">'
    '<path d="M5 12l5 5L20 7"/></svg>'
)
_ICON_G = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" '
    'd="M21.35 11.1H12v3.9h5.4c-.5 2.5-2.7 3.9-5.4 3.9a6 6 0 1 1 0-12c1.5 0 '
    "2.9.55 3.95 1.45l2.9-2.9A9.9 9.9 0 0 0 12 2a10 10 0 1 0 0 20c5.75 0 "
    '9.55-4.05 9.55-9.75 0-.4-.05-.8-.2-1.15z"/></svg>'
)

# The landing's tokens (`ds.py`, `landing_css.py`) as plain values: this page
# is a build-constant document with no shared stylesheet.
#
# The faces arrive after the first paint (`display=swap`). Until then the text
# is set in a local face stretched to the brand face's width (`size-adjust`,
# measured against Arial and Courier New), so the hero keeps its line breaks
# when the swap lands: 0.265 of the phone screen moved without these, 0 with.
_INDEX_CSS = """
@font-face { font-family: 'Epilogue fb'; font-weight: 600 800;
  src: local('Arial Bold'), local('Arial-BoldMT'); size-adjust: 105.7%;
  ascent-override: 74.7%; descent-override: 22.7%; line-gap-override: 0%; }
@font-face { font-family: 'Instrument Sans fb'; font-weight: 400 500;
  src: local('Arial'), local('ArialMT'); size-adjust: 100%;
  ascent-override: 97%; descent-override: 25%; line-gap-override: 0%; }
@font-face { font-family: 'Instrument Sans fb'; font-weight: 600 700;
  src: local('Arial Bold'), local('Arial-BoldMT'); size-adjust: 95.8%;
  ascent-override: 101.2%; descent-override: 26.1%; line-gap-override: 0%; }
@font-face { font-family: 'Martian Mono fb';
  src: local('Courier New'), local('CourierNewPSMT'); size-adjust: 116.7%; }
:root { --page: #18161C; --raised: #1F1D24; --card: #28262D; --band: #1B1920;
  --border: #3B3942; --border-2: #48454F; --text: #F9F9FA; --text-2: #B3AFBD;
  --muted: #A09DAA; --accent: #A98EF7; --accent-ink: #DED7FD;
  --accent-fill: #301263; --accent-edge: #4E2092; --info: #4C8DFF;
  --cta: #7F3FE8; --up: #DBFFD2;
  --grad: linear-gradient(100deg, var(--info), var(--accent) 50%, var(--accent-ink));
  --grad-btn: linear-gradient(100deg, var(--cta), color-mix(in srgb, var(--cta) 55%,
    var(--info)));
  --f-display: 'Epilogue', 'Epilogue fb', system-ui, sans-serif;
  --f-body: 'Instrument Sans', 'Instrument Sans fb', system-ui, -apple-system,
    'Segoe UI', sans-serif;
  --f-mono: 'Martian Mono', 'Martian Mono fb', ui-monospace, monospace; }
body.gu { margin: 0; background: var(--page); color-scheme: dark;
  font: 16px/1.5 var(--f-body); color: var(--text); overflow-x: clip; }
:where(.gu) a { color: inherit; text-decoration: none; }
.gu a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px;
  border-radius: 4px; }
.gu h1, .gu h2, .gu h3 { font-family: var(--f-display); letter-spacing: -0.015em;
  margin: 0; color: var(--text); }
.gu p, .gu ul, .gu ol { margin: 0; }
.gu svg { fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round;
  stroke-linejoin: round; }
.wrap { max-width: 1140px; margin: 0 auto; padding-inline: 24px; }
.bar { position: sticky; top: 0; z-index: 50;
  background: color-mix(in srgb, var(--page) 92%, transparent);
  backdrop-filter: blur(8px); border-bottom: 1px solid var(--border); }
.bar-in { height: 60px; display: flex; align-items: center; gap: 20px; }
.brand { display: flex; align-items: center; gap: 10px; }
.brand img { width: 28px; height: 28px; }
.brand span { color: var(--text); font-family: var(--f-display); font-weight: 700;
  font-size: 1.125rem; letter-spacing: -0.01em; }
.bar nav { display: flex; gap: 20px; font-size: 0.875rem; font-weight: 500;
  color: var(--text-2); }
.bar nav [aria-current] { color: var(--text); }
.sp { flex: 1; }
.lang { flex: none; display: flex; border: 1px solid var(--border); border-radius: 8px;
  overflow: hidden; font-size: 0.8125rem; font-weight: 500; }
.lang a, .lang span { padding: 5px 10px; color: var(--muted); }
.lang .on { background: var(--card); color: var(--text); font-weight: 600; }
.ghost { display: inline-flex; align-items: center; height: 36px; padding: 0 16px;
  border-radius: 999px;
  border: 1px solid var(--border-2);
    background: color-mix(in srgb, var(--text) 4%, transparent);
  font-size: 0.875rem; font-weight: 600; white-space: nowrap; }
.glow { position: absolute; inset: 0; z-index: -1; pointer-events: none;
  overflow: hidden; }
.glow i { position: absolute; width: 36rem; height: 36rem; border-radius: 50%;
  top: -18rem; left: -12rem;
  background: radial-gradient(closest-side, color-mix(in srgb, var(--info) 18%,
    transparent), transparent); }
.glow i + i { left: auto; right: -14rem; top: -14rem;
  background: radial-gradient(closest-side, color-mix(in srgb, var(--cta) 26%,
    transparent), transparent); }
.hero-bg { position: relative; isolation: isolate; }
.hero { padding-block: 56px 32px; display: grid; gap: 28px;
  grid-template-columns: minmax(0, 1fr); }
.copy { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.eyebrow { align-self: flex-start; padding: 5px 12px; border-radius: 999px;
  background: rgba(127,63,232,.16);
  border: 1px solid rgba(127,63,232,.35); font-family: var(--f-mono);
    font-size: 0.6875rem;
  letter-spacing: .08em; text-transform: uppercase; color: var(--accent-ink); }
.copy h1 { font-size: clamp(2rem, 4.2vw, 3rem); line-height: 1.08; font-weight: 700;
  text-wrap: balance; }
.grad { background: var(--grad); -webkit-background-clip: text; background-clip: text;
  color: transparent; }
.copy > p { color: var(--text-2); font-size: 1.0625rem; max-width: 46ch; }
.jump { display: flex; flex-wrap: wrap; gap: 6px; }
.jump a { display: inline-flex; align-items: center; height: 32px; padding: 0 12px;
  border-radius: 999px;
  border: 1px solid var(--border); background: var(--raised); color: var(--text-2);
    font-size: 0.8125rem; font-weight: 500; }
.facts { display: flex; flex-wrap: wrap; gap: 6px 18px; color: var(--muted);
  font-size: 0.8125rem; list-style: none; padding: 0; margin: 0; }
.facts li { display: inline-flex; gap: 6px; align-items: center; }
.facts svg { width: 14px; height: 14px; color: var(--accent); }
.tool { display: flex; flex-direction: column; gap: 14px; padding: 20px;
  border-radius: 16px;
  border: 1px solid var(--accent-edge);
  background: linear-gradient(160deg, rgba(169,142,247,.14), rgba(169,142,247,0) 65%),
    var(--raised);
  box-shadow: 0 18px 40px -24px rgba(127,63,232,.6); }
.tool-h { display: flex; gap: 12px; align-items: center; }
.tool-ico { width: 40px; height: 40px; border-radius: 12px;
  background: var(--accent-fill); color: var(--accent);
  display: grid; place-items: center; flex: none; }
.tool-ico svg { width: 20px; height: 20px; }
.tool h2 { font-size: 1.25rem; font-weight: 700; }
.tool small { display: block; color: var(--muted); font-size: 0.75rem; }
.tool p { color: var(--text-2); font-size: 0.9375rem; }
.steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 1px;
  background: var(--border);
  border: 1px solid var(--border); border-radius: 12px; overflow: hidden;
    list-style: none; padding: 0; margin: 0; }
.steps li { background: var(--page); padding: 9px 10px; font-size: 0.75rem;
  color: var(--text-2);
  display: flex; flex-direction: column; gap: 2px; }
.steps b { font-family: var(--f-mono); font-weight: 500; color: var(--accent);
  font-size: 0.6875rem; }
.cta-btn { display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  height: 46px;
  padding: 0 22px; border-radius: 999px; background: var(--grad-btn); color: #FEFEFF;
    font-weight: 600;
  font-size: 0.9375rem; box-shadow: 0 6px 24px -6px rgba(127,63,232,.55);
    white-space: nowrap; }
.cta-btn svg { width: 18px; height: 18px; flex: none; }
.tool .cta-btn { align-self: flex-start; }
.groups { display: flex; flex-direction: column; gap: 36px; padding-block: 16px 56px; }
.group { display: flex; flex-direction: column; gap: 14px; scroll-margin-top: 76px; }
.group-h { display: flex; align-items: baseline; gap: 4px 10px; flex-wrap: wrap; }
.group-h h2 { font-size: 1.375rem; font-weight: 700; }
.group-h p { color: var(--muted); font-size: 0.875rem; }
.cards { display: grid; gap: 12px;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 250px), 1fr));
  list-style: none; padding: 0; margin: 0; }
.cards li { display: flex; }
.card { flex: 1; display: flex; flex-direction: column; gap: 8px; padding: 16px 18px;
  border-radius: 16px;
  border: 1px solid var(--border); background: var(--raised); min-width: 0;
  transition: border-color .15s, background .15s; }
.card h3 { font-size: 1.0625rem; line-height: 1.3; font-weight: 600; text-wrap: balance; }
.card p { color: var(--text-2); font-size: 0.875rem; text-wrap: pretty; }
.meta { margin-top: auto; padding-top: 4px; display: flex; align-items: center;
  gap: 10px; color: var(--muted); font-size: 0.75rem; }
.recent { color: var(--up); }
.go { margin-left: auto; color: var(--accent); font-weight: 600; font-size: 0.8125rem;
  display: inline-flex; gap: 4px; align-items: center; }
.go svg { width: 14px; height: 14px; }
.chip { display: inline-flex; align-self: flex-start; align-items: center; gap: 6px;
  font-family: var(--f-mono);
  font-size: 0.6875rem; letter-spacing: .04em; color: var(--text-2);
    background: var(--card);
  border-radius: 999px; padding: 3px 9px; }
.chip i { width: 8px; height: 8px; border-radius: 50%; }
.b-rev i { background: #4C8DFF; } .b-tr i { background: #F9F9FA;
  } .b-ibkr i { background: #D81222; } .b-dg i { background: #00A6E2; }
.final { background: var(--band); border-top: 1px solid var(--card); position: relative;
  isolation: isolate; overflow: hidden; }
.final-in { padding-block: 56px; display: flex; flex-direction: column;
  align-items: center; text-align: center; gap: 14px; }
.final h2 { font-size: clamp(1.625rem, 3.2vw, 2.25rem); line-height: 1.12;
  font-weight: 700; max-width: 22ch; text-wrap: balance; }
.final p { color: var(--text-2); max-width: 52ch; }
.row { display: flex; flex-wrap: wrap; gap: 10px 18px; justify-content: center;
  align-items: center; margin-top: 6px; }
.alt { color: var(--accent); font-weight: 600; font-size: 0.9375rem; }
.gu footer { border-top: 1px solid var(--card); padding-block: 32px 40px; display: flex;
  flex-direction: column; gap: 14px; font-size: 0.875rem; color: var(--text-2); }
.foot-top { display: flex; flex-wrap: wrap; justify-content: space-between;
  gap: 16px 32px; }
.foot-top p { color: var(--muted); margin-top: 6px; }
.gu footer nav { display: flex; flex-wrap: wrap; gap: 8px 20px; align-items: center;
  margin: 0; }
.fine { color: var(--muted); font-size: 0.75rem; max-width: 80ch; }
@media (min-width: 900px) {
  .hero { grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); align-items: end; } }
@media (max-width: 1080px) { .bar nav { display: none; } }
@media (max-width: 640px) {
  .wrap { padding-inline: 16px; }
  .bar-in { height: 54px; gap: 12px; }
  .brand img { width: 24px; height: 24px; }
  .brand span { font-size: 1rem; }
  .bar .ghost { display: none; }
  .lang a, .lang span { padding: 8px 12px; }
  .hero { padding-block: 32px 20px; gap: 20px; }
  .tool .cta-btn { align-self: stretch; } }
@media (hover: hover) {
  .card:hover { border-color: var(--accent-edge); background: var(--card); }
  .card:hover .go { color: var(--accent-ink); }
  .cta-btn:hover { filter: brightness(1.08); translate: 0 -1px; }
  .ghost:hover { border-color: var(--accent); }
  .lang a:hover { color: var(--text); }
  .jump a:hover { border-color: var(--accent-edge); color: var(--text); } }
@media (pointer: coarse) {
  .lang a, .lang span, .jump a, .alt, .gu footer nav a, .brand {
    box-sizing: border-box; min-height: 44px; display: inline-flex; align-items: center; }
  .lang a, .lang span, .gu footer nav a { min-width: 44px; justify-content: center; }
  .lang a, .lang span { padding-block: 0; }
  .jump a, .ghost { height: 44px; } }
@media (prefers-reduced-motion: reduce) {
  .card, .cta-btn { transition: none; } .cta-btn:hover { translate: none; } }
"""


def _when(as_of: str, lang: str) -> str:
    """`as_of` (ISO) as a short date in `lang`: "1 dic 2026", "Dec 1, 2026"."""
    y, m, d = (int(x) for x in as_of.split("-"))
    ui = _INDEX_UI[lang]
    return ui["date"].format(d=d, m=ui["months"][m - 1], y=y)


def _recent_from() -> str:
    """The first `as_of` that still reads as recent: a month before the newest."""
    newest = max(
        (x.as_of for i in lesson_ids() if (x := learn.lesson(i, "es")) is not None),
        default="",
    )
    if not newest:
        return "9999"
    return (date.fromisoformat(newest) - timedelta(days=RECENT_DAYS)).isoformat()


def _chip(lesson_id: str) -> str:
    """The broker a guide is about, as a coloured chip; "" for a topic guide."""
    broker = _BROKERS.get(lesson_id)
    if not broker:
        return ""
    name, tone = broker
    return f'<span class="chip {tone}"><i aria-hidden="true"></i>{esc(name)}</span>'


def _card(lesson: learn.Lesson, lang: str, recent_from: str) -> str:
    ui = _INDEX_UI[lang]
    chip = _chip(lesson.id)
    recent = ' class="recent"' if lesson.as_of >= recent_from else ""
    return (
        f'<li><a class="card" href="{esc(href(lesson.id, lang))}">{chip}'
        f"<h3>{esc(lesson.title)}</h3><p>{esc(description(lesson))}</p>"
        '<span class="meta">'
        f"<span>{esc(ui['min'].format(n=lesson.minutes))}</span>"
        '<span aria-hidden="true">·</span>'
        f'<span{recent}>{esc(ui["reviewed_on"])} '
        f'<time datetime="{esc(lesson.as_of)}">'
        f"{esc(_when(lesson.as_of, lang))}</time></span>"
        f'<span class="go" aria-hidden="true">{esc(ui["read"])}{_ICON_ARROW}</span>'
        "</span></a></li>"
    )


def _index_bar(
    lang: str, alternates: dict[str, str], *, src: str = "guide-index-bar",
    current: str = "page", on: str = "guides",
) -> str:
    """The landing's bar. On a lesson, "Guides" is the section it sits in
    (`current="true"`), and sign-in carries the lesson's own source token. On
    the calculator (`on="calculator"`) its own link is the current page."""
    ui = _INDEX_UI[lang]
    product, guides_label, calc_label = ui["nav"]
    home = _HOMES[lang]
    calc_on = ' aria-current="page"' if on == "calculator" else ""
    guides_on = "" if calc_on else f' aria-current="{current}"'
    langs = "".join(
        f'<span class="on" aria-current="true">{code.upper()}</span>' if code == lang
        else (f'<a href="{esc(alternates[code])}" hreflang="{code}" lang="{code}">'
              f"{code.upper()}</a>")
        for code in PATHS
    )
    return (
        '<header class="bar"><div class="wrap bar-in">'
        f'<a class="brand" href="{home}"><img src="{ASSET_BASE}mybrainstock-icon.svg" '
        'alt="" width="28" height="28"><span>MyBrainStock</span></a>'
        f'<nav aria-label="{esc(ui["sections"])}">'
        f'<a href="{home}">{esc(product)}</a>'
        f'<a href="{esc(PATHS[lang])}"{guides_on}>{esc(guides_label)}</a>'
        f'<a href="{esc(calculator_href(lang))}"{calc_on}>{esc(calc_label)}</a></nav>'
        '<span class="sp"></span>'
        f'<div class="lang" role="group" aria-label="{esc(ui["language"])}">{langs}</div>'
        f'<a class="ghost" href="{esc(_signin_href(lang, src))}" rel="nofollow">'
        f'{esc(translate("common.sign_in_google", lang))}</a>'
        "</div></header>"
    )


def _glossary_group(lang: str) -> str:
    """The index's last group: one card into the glossary."""
    ui, base = _INDEX_UI[lang], _UI[lang]
    title, sub = ui["groups"]["glossary"]
    n = len(learn.glossary(lang))
    return (
        '<section class="group" id="glossary" aria-labelledby="glossary-h">'
        f'<div class="group-h"><h2 id="glossary-h">{esc(title)}</h2>'
        f"<p>{esc(sub)}</p></div>"
        f'<ul class="cards"><li><a class="card" href="{esc(glossary_href(lang))}">'
        f"<h3>{esc(base['gloss_title'])}</h3>"
        f"<p>{esc(base['gloss_body'].format(n=n))}</p>"
        f'<span class="meta"><span class="go" aria-hidden="true">'
        f'{esc(ui["gloss_open"])}{_ICON_ARROW}</span></span></a></li></ul>'
        "</section>"
    )


def _index_main(lang: str) -> str:
    ui, base = _INDEX_UI[lang], _UI[lang]
    recent_from = _recent_from()
    grouped = [
        (key, [x for i in ids if (x := learn.lesson(i, lang)) is not None])
        for key, ids in GROUPS
    ]
    total = sum(len(xs) for _, xs in grouped)
    h1 = re.sub(r"\[(.+?)\]", r'<span class="grad">\1</span>', esc(ui["h1"]))
    from stocks.web import stock_page  # it builds on this module

    stocks = stock_page.index_group(lang)
    jump = "".join(
        f'<a href="#{key}">{esc(ui["groups"][key][0])}</a>'
        for key in [*(k for k, _ in grouped), "glossary"]
    ) + (stock_page.index_jump(lang) if stocks else "")
    facts = "".join(
        f"<li>{_ICON_CHECK}{esc(f.format(n=total))}</li>" for f in ui["facts"]
    )
    steps = "".join(
        f"<li><b>{n}</b>{esc(s)}</li>" for n, s in enumerate(ui["steps"], 1)
    )
    groups = "".join(
        f'<section class="group" id="{key}" aria-labelledby="{key}-h">'
        f'<div class="group-h"><h2 id="{key}-h">{esc(ui["groups"][key][0])}</h2>'
        f'<p>{esc(ui["groups"][key][1])}</p></div>'
        f'<ul class="cards">{"".join(_card(x, lang, recent_from) for x in xs)}</ul>'
        "</section>"
        for key, xs in grouped
    ) + _glossary_group(lang) + stocks
    calc = esc(calculator_href(lang))
    return (
        '<div class="hero-bg"><div class="glow" aria-hidden="true"><i></i><i></i></div>'
        '<section class="wrap hero"><div class="copy">'
        f'<span class="eyebrow">{esc(ui["eyebrow"])}</span>'
        f"<h1>{h1}</h1><p>{esc(base['index_body'])}</p>"
        f'<nav class="jump" aria-label="{esc(ui["jump"])}">{jump}</nav>'
        f'<ul class="facts">{facts}</ul></div>'
        f'<a class="tool" href="{calc}">'
        f'<div class="tool-h"><span class="tool-ico">{_ICON_CALC}</span>'
        f"<div><h2>{esc(base['calc_title'])}</h2><small>{esc(ui['calc_tag'])}</small></div></div>"
        f"<p>{esc(base['calc_body'])}</p>"
        f'<ol class="steps">{steps}</ol>'
        f'<span class="cta-btn">{esc(ui["calc_open"])}{_ICON_ARROW}</span></a>'
        "</section></div>"
        f'<div class="wrap groups">{groups}</div>'
        '<aside class="final"><div class="glow" aria-hidden="true"><i></i><i></i></div>'
        '<div class="wrap final-in">'
        f"<h2>{esc(base['cta_title'])}</h2><p>{esc(base['cta_body'])}</p>"
        '<div class="row">'
        f'<a class="cta-btn" rel="nofollow"'
        f' href="{esc(_signin_href(lang, "guide-index"))}">'
        f'{_ICON_G}{esc(base["cta_signin"])}</a>'
        f'<a class="alt" href="{calc}">{esc(base["cta_calc"])}</a></div>'
        "</div></aside>"
    )


def _index_footer(lang: str, alternates: dict[str, str]) -> str:
    ui = _INDEX_UI[lang]
    legal_q = "" if lang == "en" else f"?lang={lang}"
    home = _HOMES[lang]
    other_langs = "".join(
        f'<a href="{esc(alternates[code])}" hreflang="{code}" lang="{code}">'
        f'{esc(_UI[code]["read_in"])}</a>'
        for code in PATHS if code != lang
    )
    return (
        '<footer class="wrap"><div class="foot-top"><div>'
        f'<a class="brand" href="{home}"><img src="{ASSET_BASE}mybrainstock-icon.svg" '
        'alt="" width="28" height="28"><span>MyBrainStock</span></a>'
        f'<p>{esc(translate("landing.footer_tagline", lang))}</p></div>'
        f'<nav><a href="{home}">{esc(ui["home"])}</a>'
        f'<a href="/legal/privacy{legal_q}">'
        f'{esc(translate("landing.footer_privacy", lang))}</a>'
        f'<a href="/legal/terms{legal_q}">'
        f'{esc(translate("landing.footer_terms", lang))}</a>'
        f"{other_langs}</nav></div>"
        f'<p class="fine">{esc(translate("landing.footer_disclaimer", lang))}</p>'
        "</footer>"
    )


@lru_cache(maxsize=8)
def index(lang: str, base_url: str) -> str:
    """The language's guides, grouped, in the landing's bar and footer."""
    lang = _lang(lang)
    ui = _UI[lang]
    _, crumbs_ld = _crumbs(lang, base_url, None)
    alternates = _alternates(None)
    return (
        _head(lang, base_url, title=ui["index_title"], desc=ui["index_body"],
              alternates=alternates, og_type="website", ld=[crumbs_ld])
        + f"<style>{_INDEX_CSS}</style>{_FONT_LINKS}"
        '</head><body class="gu">'
        f"{_index_bar(lang, alternates)}<main>{_index_main(lang)}</main>"
        f"{_index_footer(lang, alternates)}</body></html>"
    )


# A lesson inside the index's brand: contents | text | calculator on a wide
# screen, contents and text on a laptop, one column with the contents folded
# under the title on a phone. The text keeps a reading measure (40rem at
# 17px/1.7, about 80 characters); the page around it does not.
_LESSON_CSS = """
.lesson { display: grid; grid-template-columns: minmax(0, 1fr); column-gap: 40px;
  padding-block: 40px 56px; }
.l-head { display: flex; flex-direction: column; gap: 12px; min-width: 0;
  padding-bottom: 28px; }
.crumbs { color: var(--muted); font-size: 0.875rem; }
.crumbs a { color: var(--text-2); }
.l-head h1 { font-size: clamp(1.875rem, 3.4vw, 2.625rem); line-height: 1.1;
  font-weight: 700;
  letter-spacing: -0.02em; text-wrap: balance; }
.lede { color: var(--text-2); font-size: 1.125rem; line-height: 1.5; max-width: 60ch;
  text-wrap: pretty; }
.l-meta { display: flex; flex-wrap: wrap; gap: 4px 10px; color: var(--muted);
  font-size: 0.8125rem; }
.toc { display: none; }
.toc p { font-family: var(--f-mono); font-size: 0.6875rem; letter-spacing: .06em;
  text-transform: uppercase;
  color: var(--muted); margin-bottom: 10px; }
.toc ol, .toc-m ol { list-style: none; margin: 0; padding: 0; display: grid; }
.toc a { display: block; padding: 6px 0 6px 12px; border-left: 2px solid var(--border);
  color: var(--text-2);
  font-size: 0.875rem; line-height: 1.35; }
.toc-m { border: 1px solid var(--border); border-radius: 12px; background: var(--raised);
  margin-top: 6px; }
.toc-m summary { list-style: none; display: flex; align-items: center; gap: 8px;
  min-height: 44px; padding: 0 14px;
  font-weight: 600; font-size: 0.9375rem; cursor: pointer; }
.toc-m summary::-webkit-details-marker { display: none; }
.toc-m summary span { margin-left: auto; color: var(--muted); font-weight: 400;
  font-size: 0.8125rem; }
.toc-m summary::after { content: ""; width: 8px; height: 8px;
  border-right: 2px solid var(--muted);
  border-bottom: 2px solid var(--muted); transform: rotate(45deg) translateY(-2px);
    transition: transform .15s; }
.toc-m[open] summary::after { transform: rotate(225deg) translateY(-2px); }
.toc-m ol { padding: 0 6px 6px; }
.toc-m a { display: flex; align-items: center; min-height: 44px; padding: 0 8px;
  border-top: 1px solid var(--border);
  color: var(--text-2); font-size: 0.9375rem; }
.l-col { min-width: 0; max-width: 40rem; }
.l-body { font-size: 1.0625rem; line-height: 1.7; color: var(--text-2); }
.l-body > p, .l-body > ul { margin: 0 0 1.05em; }
.l-body strong { color: var(--text); font-weight: 600; }
.l-body > h2 { font-size: 1.5rem; line-height: 1.2; font-weight: 700;
  margin: 1.9em 0 0.55em; scroll-margin-top: 76px; }
.l-body > h2:first-child { margin-top: 0; }
.l-body > p + h2:first-of-type { margin-top: 1.4em; }
.l-body ul { list-style: none; padding: 0; display: grid; gap: 0.55em; }
.l-body li { position: relative; padding-left: 1.35em; }
.l-body li::before { content: ""; position: absolute; left: 0.3em; top: 0.68em;
  width: 6px; height: 6px;
  border-radius: 50%; background: var(--accent); }
.cta { margin-top: 2.2em; display: flex; flex-direction: column; gap: 10px;
  padding: 22px; border-radius: 16px;
  border: 1px solid var(--accent-edge);
  background: linear-gradient(160deg, rgba(169,142,247,.14), rgba(169,142,247,0) 65%),
    var(--raised);
  box-shadow: 0 18px 40px -24px rgba(127,63,232,.6); }
.cta h2 { font-size: 1.375rem; line-height: 1.2; font-weight: 700; }
.cta p { color: var(--text-2); font-size: 0.9375rem; line-height: 1.5; }
.cta .row { justify-content: flex-start; }
.l-side { display: none; }
.l-tool { display: flex; flex-direction: column; gap: 8px; padding: 16px;
  border-radius: 16px;
  border: 1px solid var(--border); background: var(--raised);
    transition: border-color .15s, background .15s; }
.l-tool .tool-ico { width: 32px; height: 32px; border-radius: 10px; }
.l-tool .tool-ico svg { width: 18px; height: 18px; }
.l-tool b { font-family: var(--f-display); font-size: 1.0625rem; line-height: 1.25;
  color: var(--text); }
.l-tool .d { color: var(--text-2); font-size: 0.875rem; }
.l-tool small { color: var(--muted); font-size: 0.75rem; }
.l-tool .go { margin-left: 0; }
.l-more { display: flex; flex-direction: column; gap: 16px; padding-block: 40px 56px;
  border-top: 1px solid var(--card); }
.l-more .cards { grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr)); }
.rest { display: grid; gap: 20px 40px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
    margin-top: 8px; }
.rest h3 { font-size: 0.9375rem; font-weight: 600; margin-bottom: 6px; }
.rest ul { list-style: none; margin: 0; padding: 0; display: grid; }
.rest a { display: block; padding: 7px 0; color: var(--text-2); font-size: 0.9375rem;
  line-height: 1.35;
  border-top: 1px solid var(--border); }
.all { align-self: flex-start; display: inline-flex; align-items: center; gap: 6px;
  min-height: 44px;
  color: var(--accent); font-weight: 600; font-size: 0.9375rem; }
.all svg { width: 16px; height: 16px; }
@media (min-width: 900px) {
  .lesson { grid-template-columns: 200px minmax(0, 1fr); }
  .l-head, .l-col { grid-column: 2; }
  .l-col { grid-row: 2; }
  .toc { display: block; grid-column: 1; grid-row: 2; position: sticky; top: 84px;
    align-self: start; }
  .toc-m { display: none; } }
@media (min-width: 1240px) {
  .lesson { grid-template-columns: 200px minmax(0, 1fr) 230px; }
  .l-side { display: block; grid-column: 3; grid-row: 2; position: sticky; top: 84px;
    align-self: start; } }
@media (max-width: 640px) {
  .lesson { padding-block: 24px 32px; }
  .l-body > h2 { font-size: 1.3125rem; }
  .cta { padding: 18px; }
  .cta .cta-btn { width: 100%; } }
@media (hover: hover) {
  .crumbs a:hover, .rest a:hover { color: var(--text); }
  .crumbs a:hover { text-decoration: underline; }
  .toc a:hover { color: var(--text); border-left-color: var(--accent); }
  .l-tool:hover { border-color: var(--accent-edge); background: var(--card); } }
@media (pointer: coarse) {
  .crumbs a { display: inline-flex; align-items: center; justify-content: center;
    min-height: 44px; min-width: 44px; }
  .rest a { display: flex; align-items: center; min-height: 44px; } }
@media (prefers-reduced-motion: reduce) { .toc-m summary::after, .l-tool { transition:
  none; } }
"""


def _lesson_more(lesson: learn.Lesson, lang: str, recent_from: str) -> str:
    """More guides: the rest of this one's group as cards, every other guide
    still one tap away under its group's name, and the index."""
    ui, base = _INDEX_UI[lang], _UI[lang]
    group = next(k for k, ids in GROUPS if lesson.id in ids)
    cards = "".join(
        _card(x, lang, recent_from)
        for k, ids in GROUPS if k == group
        for i in ids if i != lesson.id and (x := learn.lesson(i, lang)) is not None
    )
    rest = "".join(
        f'<div><h3>{esc(ui["groups"][k][0])}</h3><ul>'
        + "".join(
            f'<li><a href="{esc(href(i, lang))}">{esc(x.title)}</a></li>'
            for i in ids if (x := learn.lesson(i, lang)) is not None
        )
        + "</ul></div>"
        for k, ids in GROUPS if k != group
    )
    return (
        '<section class="wrap l-more" aria-labelledby="more-h">'
        f'<div class="group-h"><h2 id="more-h">{esc(base["related"])}</h2>'
        f'<p>{esc(ui["groups"][group][0])}</p></div>'
        f'<ul class="cards">{cards}</ul><div class="rest">{rest}</div>'
        f'<a class="all" href="{esc(PATHS[lang])}">{esc(ui["all"])}{_ICON_ARROW}</a>'
        "</section>"
    )


def _lesson_cta(lesson: learn.Lesson, lang: str, src: str) -> str:
    """The closing call: a tax guide's reader is offered the sums and the FIFO
    calculator; any other guide's, their own portfolio and the glossary."""
    base = _UI[lang]
    if path_of(lesson.id) == TAX_PATH:
        title, body = base["cta_title"], base["cta_body"]
        alt, alt_href = base["cta_calc"], calculator_href(lang)
    else:
        title, body = base["learn_cta_title"], base["learn_cta_body"]
        alt, alt_href = base["cta_gloss"], glossary_href(lang)
    return (
        '<aside class="cta">'
        f"<h2>{esc(title)}</h2><p>{esc(body)}</p>"
        '<div class="row">'
        f'<a class="cta-btn" href="{esc(_signin_href(lang, src))}" rel="nofollow">'
        f'{_ICON_G}{esc(base["cta_signin"])}</a>'
        f'<a class="alt" href="{esc(alt_href)}">{esc(alt)}</a></div></aside>'
    )


def _lesson_tool(lesson: learn.Lesson, lang: str) -> str:
    """The wide screen's side card: the calculator beside a tax guide, the
    glossary beside any other."""
    ui, base = _INDEX_UI[lang], _UI[lang]
    if path_of(lesson.id) == TAX_PATH:
        link, icon = calculator_href(lang), _ICON_CALC
        title, body = base["calc_title"], base["calc_body"]
        tag, go = ui["calc_tag"], ui["calc_open"]
    else:
        link, icon = glossary_href(lang), _ICON_BOOK
        title = base["gloss_title"]
        body = base["gloss_body"].format(n=len(learn.glossary(lang)))
        tag, go = ui["gloss_tag"], ui["gloss_open"]
    return (
        f'<aside class="l-side"><a class="l-tool" href="{esc(link)}">'
        f'<span class="tool-ico">{icon}</span><b>{esc(title)}</b>'
        f'<span class="d">{esc(body)}</span>'
        f"<small>{esc(tag)}</small>"
        f'<span class="go">{esc(go)}{_ICON_ARROW}</span>'
        "</a></aside>"
    )


# 23 guides × 3 languages, each page cached once per host.
@lru_cache(maxsize=128)
def page(lesson_id: str, lang: str, base_url: str) -> str:
    """One lesson's public page, in the index's bar, faces and footer."""
    lang = _lang(lang)
    lesson = learn.lesson(lesson_id, lang)
    assert lesson is not None and lesson_id in lesson_ids(), lesson_id
    ui, base = _INDEX_UI[lang], _UI[lang]
    desc = description(lesson)
    crumbs, crumbs_ld = _crumbs(lang, base_url, lesson)
    alternates = _alternates(lesson_id)
    src = f"guide-{lesson.id}"[:32]
    recent_from = _recent_from()
    chip = _chip(lesson.id)
    recent = ' class="recent"' if lesson.as_of >= recent_from else ""
    heads = _heads(lesson.body)
    toc_items = "".join(
        f'<li><a href="#{hid}">{esc(_plain(text))}</a></li>' for hid, text in heads
    )
    main = (
        '<div class="wrap lesson"><header class="l-head">'
        f"{crumbs}{chip}<h1>{esc(lesson.title)}</h1>"
        f'<p class="lede">{esc(desc)}</p>'
        f'<p class="l-meta"><span>{esc(base["minutes"].format(n=lesson.minutes))}</span>'
        '<span aria-hidden="true">·</span>'
        f'<span{recent}>{esc(ui["reviewed_on"])} '
        f'<time datetime="{esc(lesson.as_of)}">'
        f"{esc(_when(lesson.as_of, lang))}</time></span></p>"
        f'<details class="toc-m"><summary>{esc(ui["toc"])}'
        f'<span>{esc(ui["toc_n"].format(n=len(heads)))}</span></summary>'
        f"<ol>{toc_items}</ol></details></header>"
        f'<nav class="toc" aria-label="{esc(ui["toc"])}"><p>{esc(ui["toc"])}</p>'
        f"<ol>{toc_items}</ol></nav>"
        f'<div class="l-col"><article class="l-body">{render_body(lesson.body)}</article>'
        f"{_lesson_cta(lesson, lang, src)}</div>"
        f"{_lesson_tool(lesson, lang)}</div>"
        f"{_lesson_more(lesson, lang, recent_from)}"
    )
    image = seo.guide_image_path(lang, lesson.id)
    site = {
        "@type": "Organization",
        "name": seo.SITE_NAME,
        "url": _abs(base_url, "/"),
        "logo": {"@type": "ImageObject",
                 "url": _abs(base_url, seo.ICON_PNG), "width": 192, "height": 192},
    }
    article = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": lesson.title,
        "description": desc,
        "inLanguage": lang,
        "datePublished": lesson.published or lesson.as_of,
        "dateModified": lesson.as_of,
        "image": {"@type": "ImageObject", "url": _abs(base_url, image),
                  "width": seo.OG_IMAGE_W, "height": seo.OG_IMAGE_H},
        "wordCount": len(lesson.body.split()),
        "timeRequired": f"PT{lesson.minutes}M",
        "mainEntityOfPage": _abs(base_url, href(lesson.id, lang)),
        # Written and checked by the team that builds the app, not one person.
        "author": site,
        "publisher": site,
    }
    return (
        _head(lang, base_url, title=lesson.title, desc=desc, alternates=alternates,
              og_type="article", ld=[article, crumbs_ld], image=image,
              image_alt=lesson.title)
        + f"<style>{_INDEX_CSS}{_LESSON_CSS}</style>{_FONT_LINKS}"
        '</head><body class="gu">'
        f'{_index_bar(lang, alternates, src=src, current="true")}<main>{main}</main>'
        f"{_index_footer(lang, alternates)}</body></html>"
    )


# The landing's faces (Instrument Sans, Epilogue, Martian Mono), declared
# the landing's way.
_FONT_LINKS = seo.font_links()


@lru_cache(maxsize=128)
def policy(document: str) -> str:
    """The CSP header for a document built here: its own blocks."""
    return csp.for_document(document)


def llms_lessons(lang: str = "en") -> list[tuple[str, str, str]]:
    """(title, path, description) of every guide in `lang`, for `/llms.txt`."""
    return [
        (x.title, _alternates(i)[lang], x.description)
        for i in lesson_ids()
        if (x := learn.lesson(i, lang)) is not None
    ]


def sitemap_pages() -> list[tuple[str, dict[str, str], str]]:
    """(path, hreflang alternates, lastmod) for every guide page and index."""
    newest = max(
        (x.as_of for i in lesson_ids() for lang in PATHS
         if (x := learn.lesson(i, lang)) is not None),
        default="",
    )
    out = [(PATHS[lang], _alternates(None), newest) for lang in PATHS]
    for i in lesson_ids():
        alts = _alternates(i)
        for lang in PATHS:
            lesson = learn.lesson(i, lang)
            out.append((alts[lang], alts, lesson.as_of if lesson else ""))
    return out
