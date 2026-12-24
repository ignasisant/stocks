"""Search and social metadata for the static landing pages.

Everything here exists because the landing is served as a real HTML document
(see `landing_static` and `server`) rather than drawn by the app's JavaScript:
a crawler or a link preview reads the `<head>` it is sent, so the description,
the canonical URL and the Open Graph tags have to be in it.

Three things are worth knowing about the choices below.

* **Two indexable URLs, not one with a parameter.** English lives at `/`,
  Spanish at `/es/`, and each declares the other with `hreflang` (plus an
  `x-default` pointing at English). Serving both languages from `/` off the
  Accept-Language header would leave one of them with no address to rank.
* **The app is deliberately not indexed.** `/`, `/es/` and the assets are the
  only public documents; every app route is a JavaScript shell over somebody's
  positions, so `robots_txt()` disallows them and `server` stamps an
  `X-Robots-Tag: noindex` header on them. `/` is both the landing and the app
  entry (a query parameter or the returning-visitor cookie switches it), and
  crawlers send neither, so allowing `/` cannot expose the app.
* **The absolute base URL comes from the request.** This app is deployed at
  whatever hostname it happens to get (a `*.run.app` URL today), and canonical
  / Open Graph tags must be absolute. `server.base_url()` derives it per
  request from the forwarded headers, so nothing here hard-codes a host.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from urllib.parse import quote, urlsplit

from stocks import navigation
from stocks.i18n import DEFAULT_LANG, LANGUAGES, translate
from stocks.web import landing, shortlinks
from stocks.web.landing import (
    ASSET_BASE,
    FAQ_COUNT,
    LANDING_PATHS,
    PATH_EN,
    PATH_GUIDES_EN,
    jur_key,
)
from stocks.web.markup import esc

SITE_NAME = "MyBrainStock"
REPO_URL = landing.GITHUB_URL

# The share card. 1200x630 is the size Open Graph, Twitter/X, LinkedIn,
# WhatsApp and Slack all render at 1.91:1 without re-cropping.
OG_IMAGE = f"{ASSET_BASE}og.png"
OG_IMAGE_W = 1200
OG_IMAGE_H = 630
OG_IMAGE_TYPE = "image/png"
# A shared answer's and a known ticker's own preview, drawn by
# `web/og_image.py` in the static card's size and type.
OG_PREFIX = "/og/"

# The tab icon: the mark on a dark plate (`make_brand_kit.py`), so its white
# half survives a light tab strip.
ICON_SVG = f"{ASSET_BASE}favicon.svg"
APPLE_ICON = f"{ASSET_BASE}apple-touch-icon.png"
# The SVG mark has no background: a launcher that falls back to the favicon
# (a shortcut made without the manifest) plates it on white. This one is dark.
ICON_PNG = f"{ASSET_BASE}icon-192.png"

# Page background (`ds.SURFACE_PAGE`) — paints the browser chrome on mobile
# and the loading canvas before the CSS lands.
THEME_COLOR = "#18161C"

# The landing's faces, also linked into the shell's document (`server._faces`).
# The DS faces (Instrument Sans for body copy, Epilogue for display figures,
# Martian Mono for tickers), served from this origin: variable woff2, the
# latin and latin-ext cuts Google Fonts serves for the weights the app draws,
# renamed with a content hash so `/lp/` hands them out as immutable.
# Self-hosted rather than linked (PERF-15): the CSS on one third-party origin
# named files on another, two more handshakes before the first text in its
# face, and two origins the CSP had to allow. Licence: SIL OFL 1.1
# (`assets/fonts/OFL.txt`).
_LATIN = (
    "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, "
    "U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, "
    "U+2212, U+2215, U+FEFF, U+FFFD"
)
_LATIN_EXT = (
    "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, "
    "U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, "
    "U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF"
)
# (family, weight range, file under `/lp/fonts/`, unicode-range)
FONT_FACES: tuple[tuple[str, str, str, str], ...] = (
    ("Instrument Sans", "400 700", "instrument-sans-latin-Yhm8S_38.woff2", _LATIN),
    ("Instrument Sans", "400 700", "instrument-sans-latin-ext-IfrI2lUq.woff2",
     _LATIN_EXT),
    ("Epilogue", "600 800", "epilogue-latin-HhYerB3F.woff2", _LATIN),
    ("Epilogue", "600 800", "epilogue-latin-ext-zsxzl_5x.woff2", _LATIN_EXT),
    ("Martian Mono", "400 500", "martian-mono-latin-Kb8mkTFy.woff2", _LATIN),
    ("Martian Mono", "400 500", "martian-mono-latin-ext-TgB2L_sB.woff2",
     _LATIN_EXT),
)
# The faces the first screen paints in — body copy and the headline — in the
# cut that covers English, Spanish and Italian.
FONTS_PRELOAD = ("Instrument Sans", "Epilogue")


def _face(family: str, weight: str, file: str, unicode_range: str) -> str:
    return (
        f"@font-face{{font-family:'{family}';font-style:normal;"
        f"font-weight:{weight};font-display:swap;"
        f"src:url({ASSET_BASE}fonts/{file}) format('woff2');"
        f"unicode-range:{unicode_range}}}"
    )


FONT_FACES_CSS = "".join(_face(*face) for face in FONT_FACES)

# hreflang pairs the *same* content in two languages, so the set is per
# jurisdiction: the English and Spanish Spain-tax pages are translations of
# each other, while the English Spain-tax and English US-tax pages are two
# different arguments and must not be declared as alternates. x-default is
# where an unmatched locale lands, which is the source language of that pair.
# A language with no page for the jurisdiction (Italian beside Spain's or the
# US's case) is left out rather than pointed at a page arguing another country.
def _alternates(jurisdiction: str) -> dict[str, str]:
    pages = {
        lang: path for (lang, jur), path in landing.VARIANTS.items()
        if jur == jurisdiction
    }
    return {**pages, "x-default": pages.get(DEFAULT_LANG) or next(iter(pages.values()))}

# Open Graph wants a locale, not a language code.
_OG_LOCALE = {"en": "en_US", "es": "es_ES", "it": "it_IT"}


# Where the app's own machinery lives: the retired Streamlit app's prefix
# (redirected to the shell now, see `server.LEGACY_PATH`), the mirrored logos,
# the sign-in routes (`web/oidc.py`) and the API. Transport and machinery,
# never content — disallowed in robots.txt, and accepted by the not-found gate
# in `server` so a real internal request is never turned away.
LOGO_PREFIX = "/app/static/logos/"

APP_PREFIXES = (
    "/legacy/",
    "/app/static/",
    "/auth/",
    "/email/",
    "/api/",
    "/oauth/",
    "/next/",
    "/next-assets/",
)

# Exact paths answered outside the page list: the OIDC return (ours, see
# `web/oidc.py`), the MCP connector's endpoints, the push service worker and
# the retired `/next` entry. Machinery, never documents.
APP_PATHS = (
    "/oauth2callback",
    "/sw.js",
    "/mcp",
    "/authorize",
    "/token",
    "/register",
    "/revoke",
    "/next",
)


def app_page_paths() -> tuple[str, ...]:
    """`/<slug>` for every page the React shell serves.

    `stocks.navigation.SHELL_PATHS` is the table the server routes from, so a
    page added there is disallowed in robots.txt and accepted by the not-found
    gate at the same time, with no second list to forget.
    """
    return tuple(f"/{slug}" for slug in navigation.SHELL_PATHS)


def path_for(lang: str, jurisdiction: str | None = None) -> str:
    """The landing path serving `lang` (under `jurisdiction`, or its default)."""
    return landing.variant_path(lang, jurisdiction)


def _abs(base_url: str, path: str) -> str:
    """Absolute URL for a root-relative path."""
    return f"{base_url.rstrip('/')}{path}"


def _meta(name: str, content: str) -> str:
    return f'<meta name="{name}" content="{esc(content)}">'


def _prop(prop: str, content: str | int) -> str:
    return f'<meta property="{prop}" content="{esc(str(content))}">'


def json_ld(lang: str, base_url: str, jurisdiction: str | None = None) -> str:
    """The page's structured data, as one `<script type="application/ld+json">`.

    A single `@graph` rather than three separate blocks — Google reads them the
    same way and one node can then reference another by `@id` (the app is
    `publisher`-less on purpose: this is one person's source-available project, not
    an organisation, and claiming otherwise in structured data is a way to lose
    a rich result).

    `FAQPage` is built from the same catalog keys the visible FAQ renders, so
    the markup never describes questions the page does not show. It is here for
    the consumers that still read it — Bing, and the crawlers that feed
    assistants — not for a Google rich result: those were restricted to
    government and health sites in 2023 and this page will not get one.
    """
    jur = jurisdiction or landing.active_jurisdiction_for(lang)
    page = _abs(base_url, path_for(lang, jur))
    graph = [
        {
            "@type": "WebSite",
            "@id": f"{page}#website",
            "url": page,
            "name": SITE_NAME,
            # Google reads the one-word name as a typo for the spaced one, and
            # takes the bare domain as a fallback when it doubts the name.
            "alternateName": ["My Brain Stock", urlsplit(base_url).netloc],
            "inLanguage": lang,
            "description": translate(jur_key("landing.seo_description", jur), lang),
        },
        {
            "@type": "SoftwareApplication",
            "@id": f"{page}#app",
            "name": SITE_NAME,
            "url": page,
            "applicationCategory": "FinanceApplication",
            "operatingSystem": "Web browser",
            "inLanguage": sorted(LANGUAGES),
            "description": translate(jur_key("landing.seo_description", jur), lang),
            "image": _abs(base_url, OG_IMAGE),
            "license": "https://polyformproject.org/licenses/noncommercial/1.0.0",
            "isAccessibleForFree": True,
            "codeRepository": REPO_URL,
            "sameAs": list(landing.SOCIALS.values()),
            # Free, and priced explicitly: an Offer with price 0 is what turns
            # "is it free?" into something a search result can state.
            "offers": {
                "@type": "Offer",
                "price": 0,
                "priceCurrency": "EUR",
            },
        },
        {
            "@type": "FAQPage",
            "@id": f"{page}#faq",
            "inLanguage": lang,
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": translate(jur_key(f"landing.faq_q{i}", jur), lang),
                    "acceptedAnswer": {
                        "@type": "Answer",
                        "text": translate(jur_key(f"landing.faq_a{i}", jur), lang),
                    },
                }
                for i in range(1, FAQ_COUNT + 1)
            ],
        },
    ]
    # The walkthrough the page plays, so a video search can list it. Only
    # while a cut ships with its poster: Google drops a VideoObject without a
    # thumbnail, and the page draws no player without the file.
    cut = landing.video_cut(lang)
    if cut is not None:
        cut_lang, video, poster = cut
        graph.append({
            "@type": "VideoObject",
            "@id": f"{page}#video",
            "name": translate(jur_key("landing.video_title", jur), lang),
            "description": translate(jur_key("landing.video_body", jur), lang),
            "thumbnailUrl": _abs(base_url, ASSET_BASE + poster),
            "contentUrl": _abs(base_url, ASSET_BASE + video),
            "uploadDate": landing.VIDEO_UPLOADED,
            "duration": landing.VIDEO_DURATION,
            "inLanguage": cut_lang,
        })
    body = json.dumps(
        {"@context": "https://schema.org", "@graph": graph},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    # A literal "</script>" inside JSON would end the element early; escaping
    # the angle bracket is valid JSON and valid JSON-LD.
    body = body.replace("<", "\\u003c")
    return f'<script type="application/ld+json">{body}</script>'


def font_links() -> str:
    """The DS faces for a document's `<head>`.

    `@font-face` rules inline (a page's CSP allows them by hash), so no
    stylesheet request stands between the HTML and the font requests, and a
    preload for the two faces the first screen paints in, so those start
    while the HTML is still parsing instead of when layout first needs them.
    `font-display: swap`: text paints in the fallback face at once and swaps
    in place. A preload needs `crossorigin` even on the same origin: fonts are
    fetched in CORS mode, and a preload in another mode is fetched twice.
    """
    preloads = "".join(
        f'<link rel="preload" as="font" type="font/woff2" crossorigin '
        f'href="{ASSET_BASE}fonts/{file}">'
        for family, _, file, _ in FONT_FACES
        if family in FONTS_PRELOAD and "-latin-ext-" not in file
    )
    return f"{preloads}<style>{FONT_FACES_CSS}</style>"


def head(
    lang: str,
    base_url: str,
    *,
    extra_styles: str = "",
    jurisdiction: str | None = None,
) -> str:
    """Everything between `<head>` and `</head>` for the landing in `lang`.

    `extra_styles` is appended last (the design tokens and the page stylesheet),
    so the caller keeps control of CSS order while the metadata stays here.
    `jurisdiction` defaults to the render context's, which is how the title,
    description and FAQ rich result end up arguing the same country as the page.
    """
    lang = lang if lang in LANGUAGES else DEFAULT_LANG
    jur = jurisdiction or landing.active_jurisdiction_for(lang)
    title = translate(jur_key("landing.seo_title", jur), lang)
    description = translate(jur_key("landing.seo_description", jur), lang)
    image_alt = translate(jur_key("landing.seo_image_alt", jur), lang)
    canonical = _abs(base_url, path_for(lang, jur))
    image = _abs(base_url, OG_IMAGE)

    alternates = "".join(
        f'<link rel="alternate" hreflang="{code}" '
        f'href="{esc(_abs(base_url, path))}">'
        for code, path in _alternates(jur).items()
    )
    other_locales = "".join(
        _prop("og:locale:alternate", _OG_LOCALE[code])
        for code in sorted(_alternates(jur))
        if code not in (lang, "x-default")
    )

    return (
        '<meta charset="utf-8">'
        '<meta name="viewport" '
        'content="width=device-width, initial-scale=1, viewport-fit=cover">'
        f"<title>{esc(title)}</title>"
        + _meta("description", description)
        + f'<link rel="canonical" href="{esc(canonical)}">'
        + alternates
        # max-image-preview:large is what allows the share card to be used as
        # the thumbnail in search results, not just in social unfurls.
        + _meta("robots", "index, follow, max-image-preview:large")
        + _meta("theme-color", THEME_COLOR)
        + _meta("color-scheme", "dark")
        + _meta("author", SITE_NAME)
        + f'<link rel="icon" href="{esc(ICON_SVG)}" type="image/svg+xml">'
        + f'<link rel="icon" href="{esc(ICON_PNG)}" type="image/png" sizes="192x192">'
        + f'<link rel="apple-touch-icon" href="{esc(APPLE_ICON)}">'
        # Added to a home screen from the pitch, it still opens the app.
        + f'<link rel="manifest" href="{ASSET_BASE}manifest.webmanifest">'
        + _prop("og:type", "website")
        + _prop("og:site_name", SITE_NAME)
        + _prop("og:locale", _OG_LOCALE.get(lang, "en_US"))
        + other_locales
        + _prop("og:title", title)
        + _prop("og:description", description)
        + _prop("og:url", canonical)
        + _prop("og:image", image)
        + _prop("og:image:type", OG_IMAGE_TYPE)
        + _prop("og:image:width", OG_IMAGE_W)
        + _prop("og:image:height", OG_IMAGE_H)
        + _prop("og:image:alt", image_alt)
        + _meta("twitter:card", "summary_large_image")
        + _meta("twitter:title", title)
        + _meta("twitter:description", description)
        + _meta("twitter:image", image)
        + _meta("twitter:image:alt", image_alt)
        + font_links()
        + json_ld(lang, base_url, jur)
        + extra_styles
    )


# A symbol as the share card accepts it: Yahoo's alphabet, upper-cased, the
# length the ticker API itself allows. Anything else is not a ticker and gets
# no card — the query string is the one thing on this page a stranger writes.
SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,31}$")
TICKER_PATH = "/ticker"
# How much of a company name the card carries: a long fund name past this
# would push the symbol out of the ~60 characters a preview shows.
NAME_MAX = 48


def share_image_path(share_id: str) -> str:
    return f"{OG_PREFIX}share/{share_id}.png"


def guide_image_path(lang: str, lesson_id: str) -> str:
    return f"{OG_PREFIX}guide/{lang}/{lesson_id}.png"


def ticker_image_path(symbol: str) -> str:
    return f"{OG_PREFIX}ticker/{quote(symbol, safe='')}.png"


def ticker_symbol(raw: str | None) -> str | None:
    """`raw` as the symbol of a share card, or None when it is not one."""
    symbol = (raw or "").strip().upper()
    return symbol if SYMBOL_RE.match(symbol) else None


def ticker_head(
    symbol: str, base_url: str, lang: str, *, name: str | None = None
) -> tuple[str, str]:
    """(title, meta tags) for a ticker page's link preview.

    The app shell is one document for every page and the ticker page is the one
    a reader pastes into a chat: without these the unfurl is "MyBrainStock" and
    nothing else, whatever the link was about. Open Graph and Twitter only —
    the shell stays noindex, this is for the preview, not the index.

    `name` is the company name when it is already known offline (the profiles
    memo); the card never fetches one, since it is written on every shell
    request and a lookup would put Yahoo on the page's critical path.
    """
    lang = lang if lang in LANGUAGES else DEFAULT_LANG
    name = " ".join((name or "").split())[:NAME_MAX].strip()
    who = f"{symbol} · {name}" if name else symbol
    title = f"{who} · {SITE_NAME}"
    description = translate("ticker.seo_description", lang, name=who)
    canonical = _abs(base_url, f"{TICKER_PATH}?ticker={symbol}")
    # Its own image only for a name the memo holds: the route draws no other.
    if name:
        image, image_alt = _abs(base_url, ticker_image_path(symbol)), who
    else:
        image = _abs(base_url, OG_IMAGE)
        image_alt = translate("landing.seo_image_alt", lang)
    tags = (
        _meta("description", description)
        + _prop("og:type", "website")
        + _prop("og:site_name", SITE_NAME)
        + _prop("og:locale", _OG_LOCALE.get(lang, "en_US"))
        + _prop("og:title", title)
        + _prop("og:description", description)
        + _prop("og:url", canonical)
        + _prop("og:image", image)
        + _prop("og:image:type", OG_IMAGE_TYPE)
        + _prop("og:image:width", OG_IMAGE_W)
        + _prop("og:image:height", OG_IMAGE_H)
        + _prop("og:image:alt", image_alt)
        + _meta("twitter:card", "summary_large_image")
        + _meta("twitter:title", title)
        + _meta("twitter:description", description)
        + _meta("twitter:image", image)
        + _meta("twitter:image:alt", image_alt)
    )
    return title, tags


# A chat answer shared by link (`web/shares.py`) opens the app at
# `/?share=<id>`, and that link is pasted into chats far more than any page.
SHARE_PARAM = "share"
# How much of the question titles the card, and of the answer describes it:
# about what a preview shows before it cuts the line itself.
SHARE_TITLE_MAX = 70
SHARE_DESCRIPTION_MAX = 150


def _clip(text: str, cap: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= cap else text[: cap - 1].rstrip() + "…"


def _unmarked(text: str) -> str:
    """Markdown read as the words it shows: links keep their text, and the
    emphasis, headings, quotes and code marks go."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[*_`#>|]+", "", text)


def share_head(share: dict, base_url: str, lang: str) -> tuple[str, str]:
    """(title, meta tags) for a shared answer's link preview.

    The share is the stored copy, already cut (`chat/share_mask.py`), so the
    card can say no more than the page: the question for a title — it is the
    hook — and for a description who asked and where, then the first words of
    the answer. A link from an unknown domain reads as spam until it says
    whose it is; a forwarded message or a group has lost the sender, and a
    post on X shows the card without the person who wrote it. The card is in
    the sharer's language, the one the question and answer are written in,
    not the crawler's. Its image is the same words drawn (`web/og_image.py`);
    same rules as the ticker card — Open Graph and Twitter only, the shell
    stays noindex."""
    lang = str(share.get("lang") or lang)
    lang = lang if lang in LANGUAGES else DEFAULT_LANG
    by = str(share.get("by") or "")
    if share.get("kind") == "watchlist":
        # A list: its name for a title, who sent it and the symbols after.
        symbols = ", ".join(str(t) for t in share.get("tickers") or [])
        question = _clip(str(share.get("title") or "") or symbols, SHARE_TITLE_MAX)
        lead = (translate("landing.share_list_by", lang, name=by) if by
                else translate("landing.share_list", lang))
        body = symbols
    else:
        question = _clip(str(share.get("question") or ""), SHARE_TITLE_MAX)
        lead = (translate("landing.share_card_by", lang, name=by) if by
                else translate("landing.share_card", lang))
        body = _unmarked(str(share.get("content") or ""))
    title = f"{question} · {SITE_NAME}" if question else SITE_NAME
    description = _clip(f"{lead} {body}", SHARE_DESCRIPTION_MAX)
    # `src=share` as the app's own link spells it (`ShareSheet.shareUrl`): an
    # app that re-shares the canonical URL keeps the visit counted as a share.
    url = _abs(base_url, f"/?{SHARE_PARAM}={share.get('id', '')}&src=share")
    image = _abs(base_url, share_image_path(str(share.get("id") or "")))
    image_alt = _clip(f"{lead} {question}", SHARE_DESCRIPTION_MAX)
    tags = (
        _meta("description", description)
        + _prop("og:type", "article")
        + _prop("og:site_name", SITE_NAME)
        + _prop("og:locale", _OG_LOCALE.get(lang, "en_US"))
        + _prop("og:title", title)
        + _prop("og:description", description)
        + _prop("og:url", url)
        + _prop("og:image", image)
        + _prop("og:image:type", OG_IMAGE_TYPE)
        + _prop("og:image:width", OG_IMAGE_W)
        + _prop("og:image:height", OG_IMAGE_H)
        + _prop("og:image:alt", image_alt)
        + _meta("twitter:card", "summary_large_image")
        + _meta("twitter:title", title)
        + _meta("twitter:description", description)
        + _meta("twitter:image", image)
        + _meta("twitter:image:alt", image_alt)
    )
    return title, tags


# Crawlers that collect text to train models rather than to send readers
# back. Blocking them is a request, not a control — robots.txt is voluntary
# and only the well-behaved ones honour it — but the well-behaved ones are
# most of the volume, and the landing copy is the only thing here they could
# take (the app is disallowed below and noindex besides).
AI_CRAWLERS = (
    "GPTBot",             # OpenAI, training
    "ClaudeBot",          # Anthropic, training
    "anthropic-ai",       # Anthropic, legacy token
    "Google-Extended",    # Gemini training; does NOT affect Google Search
    "Applebot-Extended",  # Apple Intelligence training; Applebot still indexes
    "Bytespider",
    "CCBot",              # Common Crawl, the corpus most others are built from
    "Meta-ExternalAgent",
    "Amazonbot",
    "cohere-ai",
    "Diffbot",
    "Omgilibot",
)

# AI search engines and the fetch a person's own question makes. They cite
# and link the page they read, which is how an answer engine sends a reader
# here, so they get no group of their own and read the `*` one like any
# search crawler: the landing and the guides, never the app.
AI_SEARCH_BOTS = (
    "OAI-SearchBot",      # OpenAI, ChatGPT search index
    "ChatGPT-User",       # OpenAI, a user's own fetch
    "Claude-SearchBot",   # Anthropic, search index
    "Claude-User",        # Anthropic, a user's own fetch
    "PerplexityBot",      # Perplexity, search index
    "Perplexity-User",    # Perplexity, a user's own fetch
)


# Link-preview fetchers. Slack, X, Facebook, LinkedIn, WhatsApp, Telegram and
# Discord read robots.txt before they unfurl a pasted link, and `/ticker` is
# disallowed for search crawlers, so without a group of their own the ticker
# card (`ticker_head`) would never show. They may fetch `/ticker`; the response
# is still `X-Robots-Tag: noindex`, so allowing the fetch indexes nothing.
PREVIEW_BOTS = (
    "Slackbot",
    "Twitterbot",
    "facebookexternalhit",
    "LinkedInBot",
    "WhatsApp",
    "TelegramBot",
    "Discordbot",
)


def robots_txt(base_url: str) -> str:
    """`/robots.txt` — the two landing pages are public, the app is not.

    App routes are listed explicitly rather than blanket-disallowed: `/` has to
    stay crawlable (it is the landing for anyone without the app cookie), so
    "Disallow: /" is not available. The app's machinery gets the same
    treatment — those URLs are transport, never content.

    AI training crawlers get their own blanket block first. Order matters: a robots.txt
    parser applies the *most specific* matching group, so a named agent reads
    its own group and never the `*` one — which is why the disallow list below
    has to be repeated there rather than inherited.
    """
    lines = []
    for agent in AI_CRAWLERS:
        lines += [f"User-agent: {agent}", "Disallow: /", ""]
    allow = [
        "/$", *(p for p in LANDING_PATHS if p != PATH_EN), ASSET_BASE, PATH_GUIDES_EN,
    ]
    # A bio link only redirects: exact match, so no page that merely starts
    # with the same letters is swept in.
    # `/?signin=…` is the sign-in link every public page carries: it answers
    # with a redirect, which Search Console reports as a page that cannot be
    # indexed. Never content, so crawlers are told not to fetch it.
    disallow = (
        *app_page_paths(), *APP_PATHS, *APP_PREFIXES, "/?signin=",
        *(f"{p}$" for p in shortlinks.PATHS),
    )
    # A group never inherits from `*`, so the preview bots repeat it with
    # the ticker page taken out of the disallow list, and a shared answer
    # named: `/` is not disallowed, but "/$" alone reads as if it were.
    lines += [f"User-agent: {agent}" for agent in PREVIEW_BOTS]
    lines += [f"Allow: {p}" for p in
              [*allow, TICKER_PATH, f"/?{SHARE_PARAM}=", OG_PREFIX]]
    lines += [f"Disallow: {p}" for p in disallow if p != TICKER_PATH]
    lines += ["", "User-agent: *"]
    # A guide's or a stock page's picture is part of a page in the index (its
    # Article / og:image), and a stock page draws the mirrored logos: crawlable
    # where the other previews and the rest of `/app/static/` are not. The
    # longer Allow wins over the shorter Disallow.
    lines += [f"Allow: {p}" for p in [
        *allow, f"{OG_PREFIX}guide/", f"{OG_PREFIX}ticker/", LOGO_PREFIX]]
    # The preview images quote pages that are out of the index themselves.
    lines += [f"Disallow: {p}" for p in [*disallow, OG_PREFIX]]
    lines += ["", f"Sitemap: {_abs(base_url, '/sitemap.xml')}", ""]
    return "\n".join(lines)


def llms_txt(base_url: str, lessons: Iterable[tuple[str, str, str]] = ()) -> str:
    """`/llms.txt` (llmstxt.org) — what the site is, in Markdown, for an
    answer engine that wants the gist without parsing the landing.

    `lessons` are the English guides as (title, path, description).
    """
    pitch = translate(jur_key("landing.seo_description", "US"), "en")
    lines = [f"# {SITE_NAME}", "", f"> {pitch}", "", "## Landing pages", ""]
    for (lang, jur), path in landing.VARIANTS.items():
        about = translate(jur_key("landing.seo_description", jur), lang)
        lines.append(f"- [{SITE_NAME} ({lang}-{jur})]({_abs(base_url, path)}): {about}")
    guides = [f"- [{title}]({_abs(base_url, path)}): {about}"
              for title, path, about in lessons]
    if guides:
        lines += ["", "## Guides", "", *guides]
    lines += ["", "## Optional", "", f"- [Source code]({REPO_URL})", ""]
    return "\n".join(lines)


def sitemap_xml(
    base_url: str,
    *,
    lastmod: str | None = None,
    pages: Iterable[tuple[str, dict[str, str], str]] = (),
) -> str:
    """`/sitemap.xml` — every landing variant, cross-linked within its pair.

    Each URL carries its jurisdiction's full `xhtml:link` alternate set
    (including itself, as the spec requires), which is the machine-readable
    half of the hreflang pairing in the head. Priority ranks the two default
    pairs above the cross ones — same content, less likely to be what a
    searcher meant.

    `pages` adds other public documents as (path, hreflang → path, lastmod) —
    the guides (`web/guides.sitemap_pages`), below the landing in priority.
    """
    mod = f"<lastmod>{esc(lastmod)}</lastmod>" if lastmod else ""
    entries = []
    for (code, jur), loc_path in landing.VARIANTS.items():
        loc = _abs(base_url, loc_path)
        links = "".join(
            f'<xhtml:link rel="alternate" hreflang="{alt}" '
            f'href="{esc(_abs(base_url, path))}"/>'
            for alt, path in _alternates(jur).items()
        )
        if jur != landing.jurisdiction_for(code):
            priority = "0.7"
        else:
            priority = "1.0" if code == DEFAULT_LANG else "0.9"
        entries.append(
            f"<url><loc>{esc(loc)}</loc>{mod}"
            f"<changefreq>weekly</changefreq>"
            f"<priority>{priority}</priority>"
            f"{links}</url>"
        )
    for path, alternates, modified in pages:
        links = "".join(
            f'<xhtml:link rel="alternate" hreflang="{alt}" '
            f'href="{esc(_abs(base_url, alt_path))}"/>'
            for alt, alt_path in alternates.items()
        )
        page_mod = f"<lastmod>{esc(modified)}</lastmod>" if modified else ""
        entries.append(
            f"<url><loc>{esc(_abs(base_url, path))}</loc>{page_mod}"
            f"<changefreq>monthly</changefreq><priority>0.8</priority>"
            f"{links}</url>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:xhtml="http://www.w3.org/1999/xhtml">'
        + "".join(entries)
        + "</urlset>"
    )
