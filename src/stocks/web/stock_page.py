"""One public page per screened stock, beside the guides (SEO-09).

"Linde PER", "Air Liquide ROIC", "Toyota vs rivals": a search for a company's
valuation lands on a page that answers it. The nightly sector scan
(`analysis.sectors`) already holds every figure for ~180 names, and
`peer_rows` the cohort each one is read against, so each name gets a page:
its multiples and margins next to its peers' median, and the rivals it is
read against, each linked to its own page. A hub per language lists them all
by sector.

Cache only: the scan, the profiles memo and the mirrored logos, never a
quote or a fetch, so a crawler walking every page costs no market-data call.
No score, rank or verdict is shown: the figures, their date, and the peers'
middle, nothing that reads as advice.

Delivery is the guides' (`web/guides`): built from constants, cached per
scan date, the inline CSS hashed into the page's own CSP.
"""

from __future__ import annotations

import statistics
from datetime import date
from functools import lru_cache

from stocks import loaders
from stocks.analysis import sectors
from stocks.analysis.fundamentals import KPI_SOURCES
from stocks.data import profiles
from stocks.formatting import calendar_day, fmt_num, fmt_pct
from stocks.i18n import has, translate
from stocks.loaders.names import mirrored_logo
from stocks.web import guides, seo
from stocks.web.markup import esc

PATHS = {"en": "/stocks/", "es": "/es/acciones/", "it": "/it/azioni/"}

# The rows of the table, each with the glossary term that explains it.
METRICS: tuple[tuple[str, str], ...] = (
    ("pe_ttm", "pe_ratio"),
    ("pe_fwd", "forward_pe"),
    ("ev_ebitda", "ev_ebitda"),
    ("fcf_yield", "fcf_yield"),
    ("dividend_yield", "dividend_yield"),
    ("roic", "roic"),
    ("op_margin", "operating_margin"),
    ("net_margin", "net_margin"),
    ("revenue_cagr", "growth_cagr"),
    ("net_debt_ebitda", "net_debt_ebitda"),
)
# A median of fewer names than this is one company's figure, not a middle.
MEDIAN_MIN = 3
RIVALS = 6
SRC = "stock-page"

_COPY = {
    "en": {
        "hub_h1": "Stocks by sector",
        "hub_title": "Stocks by sector: valuation vs peers",
        "hub_desc": "{n} listed companies in {s} sectors: P/E, FCF yield, ROIC "
                    "and margins next to the median of their peers. Free.",
        "desc": "{who}: P/E, FCF yield, ROIC and margins next to the "
                "median of {n} peers in {group}. Data as of {day}.",
        "lede": "{industry} · {sector}",
        "as_of": "Data as of {day}",
        "price": "Price",
        "cap": "Market cap",
        "bn": "{v} bn {cur}",
        "table_h": "Valuation and quality vs peers",
        "table_sub": "Median of {n} peers in {group}",
        "col_metric": "Metric",
        "col_company": "{sym}",
        "col_median": "Peer median",
        "rivals_h": "Peers it is read against",
        "industry": "the industry",
        "sector": "the sector",
        "cta_title": "Follow {sym} in MyBrainStock",
        "cta_body": "Free with Google: its news, your thesis and alerts, and how "
                    "it does inside your own portfolio.",
        "cta_gloss": "What each figure means",
        "note": "Figures from the latest public filings and the market close "
                "on {day}. Information, not a recommendation to buy or sell.",
        "hub_note": "Figures from public filings and market prices, refreshed by "
                    "MyBrainStock's sector scan. Information, not a recommendation.",
        "sectors": "Sectors",
        "group": "Stocks",
        "group_sub": "Every screened company, against its peers",
        "card_body": "{n} companies: P/E, FCF yield, ROIC and margins next "
                     "to their peers' median.",
        "card_open": "Browse by sector",
        "llms": "Every screened company: multiples and margins next to its peers.",
    },
    "es": {
        "hub_h1": "Acciones por sector",
        "hub_title": "Acciones por sector: valoración frente a rivales",
        "hub_desc": "{n} empresas cotizadas en {s} sectores: PER, rentabilidad "
                    "FCF, ROIC y márgenes frente a la mediana de sus rivales.",
        "desc": "{who}: PER, rentabilidad FCF, ROIC y márgenes frente a "
                "la mediana de {n} rivales de {group}. Datos a {day}.",
        "lede": "{industry} · {sector}",
        "as_of": "Datos a {day}",
        "price": "Precio",
        "cap": "Capitalización",
        "bn": "{v} mil M {cur}",
        "table_h": "Valoración y calidad frente a rivales",
        "table_sub": "Mediana de {n} rivales de {group}",
        "col_metric": "Métrica",
        "col_company": "{sym}",
        "col_median": "Mediana rivales",
        "rivals_h": "Rivales con los que se compara",
        "industry": "su industria",
        "sector": "su sector",
        "cta_title": "Sigue {sym} en MyBrainStock",
        "cta_body": "Gratis con Google: sus noticias, tu tesis y alertas, y cómo "
                    "va dentro de tu propia cartera.",
        "cta_gloss": "Qué significa cada cifra",
        "note": "Cifras de las últimas cuentas publicadas y del cierre de mercado "
                "del {day}. Información, no una recomendación de compra o venta.",
        "hub_note": "Cifras de cuentas públicas y precios de mercado, actualizadas "
                    "por el escáner sectorial de MyBrainStock. Información, no una "
                    "recomendación.",
        "sectors": "Sectores",
        "group": "Acciones",
        "group_sub": "Cada empresa analizada, frente a sus rivales",
        "card_body": "{n} empresas: PER, rentabilidad FCF, ROIC y márgenes "
                     "frente a la mediana de sus rivales.",
        "card_open": "Ver por sector",
        "llms": "Cada empresa analizada: múltiplos y márgenes frente a sus rivales.",
    },
    "it": {
        "hub_h1": "Azioni per settore",
        "hub_title": "Azioni per settore: valutazione vs concorrenti",
        "hub_desc": "{n} società quotate in {s} settori: P/E, rendimento FCF, "
                    "ROIC e margini accanto alla mediana dei concorrenti.",
        "desc": "{who}: P/E, rendimento FCF, ROIC e margini accanto alla "
                "mediana di {n} concorrenti di {group}. Dati al {day}.",
        "lede": "{industry} · {sector}",
        "as_of": "Dati al {day}",
        "price": "Prezzo",
        "cap": "Capitalizzazione",
        "bn": "{v} mld {cur}",
        "table_h": "Valutazione e qualità vs concorrenti",
        "table_sub": "Mediana di {n} concorrenti di {group}",
        "col_metric": "Indicatore",
        "col_company": "{sym}",
        "col_median": "Mediana concorrenti",
        "rivals_h": "Concorrenti di confronto",
        "industry": "il suo settore industriale",
        "sector": "il suo settore",
        "cta_title": "Segui {sym} su MyBrainStock",
        "cta_body": "Gratis con Google: notizie, la tua tesi e gli avvisi, e come "
                    "va dentro il tuo portafoglio.",
        "cta_gloss": "Cosa significa ogni cifra",
        "note": "Dati dagli ultimi bilanci pubblicati e dalla chiusura di mercato "
                "del {day}. Informazione, non una raccomandazione di acquisto o "
                "vendita.",
        "hub_note": "Dati da bilanci pubblici e prezzi di mercato, aggiornati dallo "
                    "scanner settoriale di MyBrainStock. Informazione, non una "
                    "raccomandazione.",
        "sectors": "Settori",
        "group": "Azioni",
        "group_sub": "Ogni società analizzata, accanto ai concorrenti",
        "card_body": "{n} società: P/E, rendimento FCF, ROIC e margini "
                     "accanto alla mediana dei concorrenti.",
        "card_open": "Sfoglia per settore",
        "llms": "Ogni società analizzata: multipli e margini accanto ai concorrenti.",
    },
}

_TITLES = {
    "en": ("{who} valuation vs peers", "{who} vs peers",
           "{sym} valuation vs peers"),
    "es": ("{who}: valoración frente a rivales",
           "{who} frente a rivales",
           "{sym}: valoración frente a rivales"),
    "it": ("{who}: valutazione vs concorrenti",
           "{who} vs concorrenti",
           "{sym}: valutazione vs concorrenti"),
}

_CSS = """
.sp-page { display: flex; flex-direction: column; gap: 28px; padding-block: 40px 56px; }
.sp-page .l-head { padding-bottom: 0; }
.sp-id { display: flex; align-items: center; gap: 14px; }
.sp-logo { flex: none; width: 48px; height: 48px; border-radius: 12px;
  object-fit: contain; background: #fff; border: 1px solid var(--border); }
.sp-mono { display: inline-flex; align-items: center; justify-content: center;
  background: var(--raised); color: var(--text-2); font-weight: 700;
  font-size: 0.875rem; }
.sp-facts { display: flex; flex-wrap: wrap; gap: 8px 28px; margin: 0; }
.sp-facts div { display: flex; flex-direction: column; gap: 2px; }
.sp-facts dt { color: var(--muted); font-size: 0.8125rem; }
.sp-facts dd { margin: 0; color: var(--text); font-weight: 600; font-size: 1.125rem;
  font-variant-numeric: tabular-nums; }
.sp-sec { display: flex; flex-direction: column; gap: 12px; }
.sp-sec h2 { font-size: 1.375rem; font-weight: 700; }
.sp-sub { color: var(--muted); font-size: 0.875rem; }
.sp-table { width: 100%; max-width: 44rem; border-collapse: collapse;
  font-size: 0.9375rem; }
.sp-table th, .sp-table td { padding: 10px 12px; text-align: right;
  border-bottom: 1px solid var(--border); font-variant-numeric: tabular-nums; }
.sp-table th:first-child, .sp-table td:first-child { text-align: left; padding-left: 0; }
.sp-table thead th { color: var(--muted); font-weight: 500; font-size: 0.8125rem; }
.sp-table tbody th { font-weight: 500; }
.sp-table tbody th a { color: var(--text-2); }
.sp-table td.sp-own { color: var(--text); font-weight: 600; }
.sp-table td.sp-mid { color: var(--text-2); }
.sp-rivals { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 240px), 1fr)); }
.sp-rivals a, .sp-hub a { display: flex; align-items: center; gap: 10px; min-height: 44px;
  padding: 8px 12px; border-radius: 12px; border: 1px solid var(--border);
  background: var(--raised); color: var(--text); }
.sp-rivals img, .sp-rivals .sp-mono, .sp-hub img, .sp-hub .sp-mono { flex: none;
  width: 28px; height: 28px; border-radius: 8px; object-fit: contain; background: #fff; }
.sp-rivals .sp-mono, .sp-hub .sp-mono { background: var(--card); font-size: 0.6875rem; }
.sp-n { display: flex; flex-direction: column; min-width: 0; }
.sp-n b { font-weight: 600; font-size: 0.9375rem; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
.sp-n small { color: var(--muted); font-size: 0.75rem; font-family: var(--f-mono); }
.sp-hub { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 240px), 1fr)); }
.sp-hub-sec { scroll-margin-top: 76px; }
.sp-note { color: var(--muted); font-size: 0.8125rem; max-width: 60ch; }
.sp-page .cta { margin-top: 0; max-width: 44rem; }
@media (max-width: 640px) {
  .sp-page { padding-block: 24px 32px; }
  .sp-table th, .sp-table td { padding: 10px 6px; }
  .sp-page .cta .cta-btn { width: 100%; } }
@media (hover: hover) {
  .sp-rivals a:hover, .sp-hub a:hover { border-color: var(--accent-edge); }
  .sp-table tbody th a:hover { color: var(--text); text-decoration: underline; } }
"""


# ------------------------------------------------------------------ data

def _lang(lang: str | None) -> str:
    return guides._lang(lang)


def path(symbol: str, lang: str) -> str:
    """A stock's public path in `lang`."""
    return PATHS[_lang(lang)] + symbol


def _alternates(symbol: str | None) -> dict[str, str]:
    out = {code: PATHS[code] + (symbol or "") for code in PATHS}
    return {**out, "x-default": out[guides.X_DEFAULT]}


def _rows() -> dict[str, tuple[sectors.SectorScan, dict]]:
    """Every symbol with a page, upper case, with its scan and its row: the
    names in the latest scan, then the ones that left it (`SectorScan.past`),
    so an address a search engine knows does not come and go with the cohort."""
    out: dict[str, tuple[sectors.SectorScan, dict]] = {}
    scans = loaders.sector_scans().values()
    for scan, rows in (*((s, s.metrics) for s in scans), *((s, s.past) for s in scans)):
        for row in rows:
            sym = seo.ticker_symbol(str(row.get("ticker") or ""))
            if sym and sym not in out:
                out[sym] = (scan, row)
    return out


def _as_of(scan: sectors.SectorScan, row: dict) -> str:
    """The day `row` was read: its own for a name that left the scan."""
    return str(row.get("as_of") or scan.as_of)


def _stamp(rows: dict[str, tuple[sectors.SectorScan, dict]]) -> str:
    """What the pages are built from: a new scan makes new pages."""
    return max((scan.as_of for scan, _ in rows.values()), default="")


def symbols() -> tuple[str, ...]:
    """The symbols with a page, in no particular order."""
    return tuple(_rows())


def find(symbol: str) -> bool:
    """Whether `symbol` (exact case) has a page."""
    return symbol in _rows()


def _known(sym: str, key: str) -> str:
    """A company fact the scan carries (`sectors._identify`), else this host's
    profile memo, else "": a fresh host's memo is empty, so the scan comes first."""
    hit = _rows().get(sym)
    value = (hit[1].get(key) if hit else None) or (profiles.known(sym) or {}).get(key)
    return str(value or "")


def _name(sym: str) -> str:
    return _known(sym, "name") or sym


def _who(sym: str) -> str:
    """"Linde plc (LIN)", or "LIN" alone when no name is known: never "LIN (LIN)"."""
    name = _name(sym)
    return f"{name} ({sym})" if name != sym else sym


def _sector_label(sector: str, lang: str) -> str:
    key = "sentiment.sector_" + sector.lower().replace(" ", "_")
    return translate(key, lang) if has(key) else sector


# ------------------------------------------------------------------ format

def _value(key: str, v: object, lang: str) -> str | None:
    if not isinstance(v, int | float) or isinstance(v, bool) or v != v:
        return None
    unit = KPI_SOURCES[key].unit if key in KPI_SOURCES else "x"
    if unit == "pct":
        return fmt_pct(float(v), 1, lang).replace(" %", " %")
    return f"{fmt_num(float(v), 1, lang)}×"


def _label(key: str, lang: str) -> str:
    if key == "dividend_yield":
        return translate("ticker.kpi_dividend_yield", lang)
    return translate(f"kpi.{key}.label", lang)


def _price(row: dict, lang: str) -> tuple[str | None, str | None]:
    """(price, market cap) in the listing's currency; pence shown as pounds."""
    cur = str(row.get("currency") or "")
    price, cap = row.get("price"), row.get("market_cap")
    if cur == "GBp":
        cur = "GBP"
        price = price / 100 if isinstance(price, int | float) else None
    digits = 0 if cur == "JPY" else 2
    p = (f"{fmt_num(float(price), digits, lang)} {cur}"
         if isinstance(price, int | float) and price > 0 and cur else None)
    c = (_COPY[lang]["bn"].format(v=fmt_num(cap / 1e9, 1, lang), cur=cur)
         .replace(" ", " ")
         if isinstance(cap, int | float) and cap > 0 and cur else None)
    return p, c


def _median(rows: list[dict], key: str) -> float | None:
    vals = [float(v) for r in rows if isinstance(v := r.get(key), int | float)
            and not isinstance(v, bool) and v == v]
    return statistics.median(vals) if len(vals) >= MEDIAN_MIN else None


def _logo(sym: str, cls: str, size: int) -> str:
    src = mirrored_logo(sym)
    if src:
        return (f'<img class="{cls}" src="{esc(src)}" alt="" width="{size}" '
                f'height="{size}" loading="lazy" decoding="async">')
    mono = "".join(c for c in sym.split(".")[0] if c.isalnum())[:2] or "?"
    return f'<span class="{cls} sp-mono" aria-hidden="true">{esc(mono)}</span>'


def _chip(sym: str, lang: str) -> str:
    return (f'<li><a href="{esc(path(sym, lang))}">{_logo(sym, "", 28)}'
            f'<span class="sp-n"><b>{esc(_name(sym))}</b>'
            f"{f'<small>{esc(sym)}</small>' if _name(sym) != sym else ''}"
            "</span></a></li>")


def _crumbs(lang: str, base_url: str, extra: tuple[str, str] | None) -> tuple[str, dict]:
    c = _COPY[lang]
    trail = [("MyBrainStock", guides._HOMES[lang]), (c["hub_h1"], PATHS[lang])]
    if extra is not None:
        trail.append(extra)
    html = " › ".join(f'<a href="{esc(p)}">{esc(n)}</a>' for n, p in trail[:-1])
    ld = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": n,
             "item": guides._abs(base_url, p)}
            for i, (n, p) in enumerate(trail, 1)
        ],
    }
    return f'<p class="crumbs">{html}</p>', ld


def _fit(candidates: list[str], limit: int) -> str:
    return next((x for x in candidates if len(x) <= limit), candidates[-1][:limit])


def _shell(
    lang: str, base_url: str, *, title: str, desc: str, alternates: dict[str, str],
    ld: list[dict], main: str, image: str = seo.OG_IMAGE, image_alt: str = "",
) -> str:
    return (
        guides._head(lang, base_url, title=title, desc=desc, alternates=alternates,
                     og_type="website", ld=ld, image=image, image_alt=image_alt)
        + f"<style>{guides._INDEX_CSS}{guides._LESSON_CSS}{_CSS}</style>"
        f"{guides._FONT_LINKS}"
        '</head><body class="gu">'
        f'{guides._index_bar(lang, alternates, src=SRC, current="false")}'
        f"<main>{main}</main>"
        f"{guides._index_footer(lang, alternates)}</body></html>"
    )


# ------------------------------------------------------------------ pages

def page(symbol: str, lang: str, base_url: str) -> str | None:
    """`symbol`'s page in `lang`, or None for a name no recent scan had."""
    rows = _rows()
    if symbol not in rows:
        return None
    return _page(symbol, _lang(lang), base_url, _stamp(rows))


@lru_cache(maxsize=64)
def _page(sym: str, lang: str, base_url: str, stamp: str) -> str:  # noqa: ARG001 — stamp keys the cache
    c = _COPY[lang]
    rows = _rows()
    scan, row = rows[sym]
    name = _name(sym)
    who = _who(sym)
    industry = str(row.get("industry") or _known(sym, "industry"))
    sector = _sector_label(scan.sector, lang)
    as_of = _as_of(scan, row)
    day = calendar_day(as_of, lang)
    peers = sectors.peer_rows(loaders.sector_scans(), sym, industry or None, scan.sector)
    kind, _, peer_list = peers if peers else ("sector", "", [])
    group = c["industry"] if kind == "industry" else c["sector"]
    n = len(peer_list)

    gloss = guides.glossary_href(lang)
    body_rows = []
    for key, term in METRICS:
        own = _value(key, row.get(key), lang)
        if own is None:
            continue
        mid = _median(peer_list, key)
        mid_s = _value(key, mid, lang) if mid is not None else None
        body_rows.append(
            f'<tr><th scope="row"><a href="{esc(gloss)}#{esc(term.replace("_", "-"))}">'
            f"{esc(_label(key, lang))}</a></th>"
            f'<td class="sp-own">{esc(own)}</td>'
            f'<td class="sp-mid">{esc(mid_s or "—")}</td></tr>'
        )
    table = ""
    if body_rows:
        table = (
            '<section class="sp-sec" aria-labelledby="sp-t">'
            f'<h2 id="sp-t">{esc(c["table_h"])}</h2>'
            f'<p class="sp-sub">{esc(c["table_sub"].format(n=n, group=group))}</p>'
            '<table class="sp-table"><thead><tr>'
            f'<th scope="col">{esc(c["col_metric"])}</th>'
            f'<th scope="col">{esc(c["col_company"].format(sym=sym))}</th>'
            f'<th scope="col">{esc(c["col_median"])}</th></tr></thead>'
            f"<tbody>{''.join(body_rows)}</tbody></table></section>"
        )
    rivals = [s for r in peer_list if (s := str(r.get("ticker") or "").upper()) in rows]
    rivals.sort(key=lambda s: -float(rows[s][1].get("market_cap") or 0))
    rivals = rivals[:RIVALS]
    rivals_html = ""
    if rivals:
        rivals_html = (
            '<section class="sp-sec" aria-labelledby="sp-r">'
            f'<h2 id="sp-r">{esc(c["rivals_h"])}</h2>'
            f'<ul class="sp-rivals">{"".join(_chip(s, lang) for s in rivals)}</ul>'
            "</section>"
        )
    price, cap = _price(row, lang)
    facts = "".join(
        f"<div><dt>{esc(label)}</dt><dd>{esc(v)}</dd></div>"
        for label, v in ((c["price"], price), (c["cap"], cap)) if v
    )
    if facts:
        facts = f'<dl class="sp-facts">{facts}</dl>'
    lede = c["lede"].format(industry=industry, sector=sector) if industry else sector
    country = _known(sym, "country")
    url = guides._abs(base_url, path(sym, lang))
    crumbs, crumbs_ld = _crumbs(lang, base_url, (name, path(sym, lang)))
    main = (
        '<div class="wrap sp-page"><header class="l-head">'
        f'{crumbs}<div class="sp-id">{_logo(sym, "sp-logo", 48)}'
        f"<h1>{esc(who)}</h1></div>"
        f'<p class="lede">{esc(lede)}{esc(" · " + country) if country else ""}</p>'
        f'<p class="l-meta"><time datetime="{esc(as_of)}">'
        f"{esc(c['as_of'].format(day=day))}</time></p>"
        f"{facts}</header>"
        f"{table}{rivals_html}"
        '<aside class="cta">'
        f"<h2>{esc(c['cta_title'].format(sym=sym))}</h2><p>{esc(c['cta_body'])}</p>"
        '<div class="row">'
        f'<a class="cta-btn" href="{esc(guides._signin_href(lang, SRC))}" rel="nofollow">'
        f'{guides._ICON_G}{esc(guides._UI[lang]["cta_signin"])}</a>'
        f'<a class="alt" href="{esc(gloss)}">{esc(c["cta_gloss"])}</a></div></aside>'
        f'<p class="sp-note">{esc(c["note"].format(day=day))}</p></div>'
    )
    title = _fit([t.format(who=who, sym=sym) for t in _TITLES[lang]], guides.TITLE_MAX)
    desc = _fit(
        [c["desc"].format(who=who, n=n, group=g, day=day)
         for g in (industry or group, group)],
        guides.DESCRIPTION_MAX,
    )
    corp = {
        "@context": "https://schema.org",
        "@type": "Corporation",
        "name": name,
        "tickerSymbol": sym,
        "url": url,
        **({"industry": industry} if industry else {}),
    }
    return _shell(lang, base_url, title=title, desc=desc, alternates=_alternates(sym),
                  ld=[corp, crumbs_ld], main=main,
                  image=f"{seo.OG_PREFIX}ticker/{sym}.png", image_alt=name)


def hub(lang: str, base_url: str) -> str | None:
    """Every name with a page, by sector; None when the scan is empty."""
    rows = _rows()
    if not rows:
        return None
    return _hub(_lang(lang), base_url, _stamp(rows))


@lru_cache(maxsize=8)
def _hub(lang: str, base_url: str, stamp: str) -> str:  # noqa: ARG001 — stamp keys the cache
    c = _COPY[lang]
    rows = _rows()
    by: dict[str, list[str]] = {}
    for sym, (scan, _) in rows.items():
        by.setdefault(_sector_label(scan.sector, lang), []).append(sym)
    groups = sorted(by.items())
    ids = {label: f"s-{i}" for i, (label, _) in enumerate(groups, 1)}
    jump = "".join(f'<a href="#{ids[label]}">{esc(label)}</a>' for label, _ in groups)
    body = "".join(
        f'<section class="sp-sec sp-hub-sec" id="{ids[label]}" '
        f'aria-labelledby="{ids[label]}-h"><h2 id="{ids[label]}-h">{esc(label)}</h2>'
        f'<ul class="sp-hub">'
        f"{''.join(_chip(s, lang) for s in sorted(syms, key=lambda s: _name(s).lower()))}"
        "</ul></section>"
        for label, syms in groups
    )
    desc = c["hub_desc"].format(n=len(rows), s=len(groups))
    crumbs, crumbs_ld = _crumbs(lang, base_url, None)
    main = (
        '<div class="wrap sp-page"><header class="l-head">'
        f"{crumbs}<h1>{esc(c['hub_h1'])}</h1>"
        f'<p class="lede">{esc(desc)}</p></header>'
        f'<nav class="jump" aria-label="{esc(c["sectors"])}">{jump}</nav>'
        f"{body}"
        f'<p class="sp-note">{esc(c["hub_note"])}</p></div>'
    )
    url = guides._abs(base_url, PATHS[lang])
    listing = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "@id": url,
        "name": c["hub_h1"],
        "description": desc,
        "inLanguage": lang,
        "url": url,
    }
    return _shell(lang, base_url, title=c["hub_title"], desc=desc,
                  alternates=_alternates(None), ld=[listing, crumbs_ld], main=main)


def index_group(lang: str) -> str:
    """The guides index's group into the hub; "" when the scan is empty."""
    rows = _rows()
    if not rows:
        return ""
    lang = _lang(lang)
    c = _COPY[lang]
    return (
        '<section class="group" id="stocks" aria-labelledby="stocks-h">'
        f'<div class="group-h"><h2 id="stocks-h">{esc(c["group"])}</h2>'
        f"<p>{esc(c['group_sub'])}</p></div>"
        f'<ul class="cards"><li><a class="card" href="{esc(PATHS[lang])}">'
        f"<h3>{esc(c['hub_h1'])}</h3>"
        f"<p>{esc(c['card_body'].format(n=len(rows)))}</p>"
        '<span class="meta"><span class="go" aria-hidden="true">'
        f'{esc(c["card_open"])}{guides._ICON_ARROW}</span></span></a></li></ul>'
        "</section>"
    )


def index_jump(lang: str) -> str:
    """The guides index's jump link to `index_group`."""
    return f'<a href="#stocks">{esc(_COPY[_lang(lang)]["group"])}</a>'


def _fresh(as_of: str) -> str:
    try:
        return date.fromisoformat(as_of).isoformat()
    except ValueError:
        return ""


def sitemap_pages() -> list[tuple[str, dict[str, str], str]]:
    """(path, hreflang alternates, lastmod): the hubs, then every stock."""
    rows = _rows()
    if not rows:
        return []
    out = []
    hub_alts = _alternates(None)
    newest = _fresh(_stamp(rows))
    out += [(hub_alts[lang], hub_alts, newest) for lang in PATHS]
    for sym in sorted(rows):
        alts, lastmod = _alternates(sym), _fresh(_as_of(*rows[sym]))
        out += [(alts[lang], alts, lastmod) for lang in PATHS]
    return out


def llms_entry(lang: str = "en") -> tuple[str, str, str] | None:
    """(title, path, description) of the hub for `/llms.txt`, None when empty."""
    if not _rows():
        return None
    c = _COPY[lang]
    return c["hub_h1"], PATHS[lang], c["llms"]
