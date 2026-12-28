"""SEO-09: a public page per screened stock, and a hub of them, beside the guides."""

import html as htmlmod
import json
import re
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from stocks import learn, loaders
from stocks.analysis.sectors import SectorScan
from stocks.data import profiles
from stocks.web import glossary, guides, server, stock_page

BASE = "https://mybrainstock.example"
LANGS = tuple(stock_page.PATHS)
AS_OF = "2026-11-16"
HOSTILE = '<script>alert("x")</script> & Co'


def _row(ticker, industry="Specialty Chemicals", **kw):
    return {
        "ticker": ticker, "industry": industry, "currency": "USD", "price": 100.0,
        "market_cap": 50e9, "pe_ttm": 20.0, "pe_fwd": 18.0, "ev_ebitda": 12.0,
        "fcf_yield": 0.04, "dividend_yield": 0.02, "roic": 0.12, "op_margin": 0.2,
        "net_margin": 0.12, "revenue_cagr": 0.05, "net_debt_ebitda": 1.5, **kw,
    }


_ROWS = (
    _row("LIN", market_cap=240e9, pe_ttm=35.0, roic=0.111, price=526.06),
    _row("AI.PA", market_cap=100e9, currency="EUR"),
    _row("ECL", market_cap=60e9, pe_ttm=float("nan")),
    _row("SHW", market_cap=80e9),
    _row("APD", market_cap=55e9),
    _row("EVIL", industry=HOSTILE, market_cap=1e9),
    _row("TINY", industry="Lonely Industry", market_cap=2e9, pe_ttm=None),
)
_TECH = (
    _row("7203.T", industry="Auto Manufacturers", currency="JPY", price=2800.0,
         market_cap=40e12),
    _row("BARC.L", industry="Banks", currency="GBp", price=250.0, market_cap=35e9),
)
_SCANS = {
    "Basic Materials": SectorScan("Basic Materials", AS_OF,
                                  tuple(r["ticker"] for r in _ROWS), _ROWS, {}, ()),
    "Consumer Cyclical": SectorScan("Consumer Cyclical", "2026-11-15",
                                    tuple(r["ticker"] for r in _TECH), _TECH, {}, ()),
}
_PROFILES = {
    "LIN": {"name": "Linde plc", "country": "United Kingdom"},
    "AI.PA": {"name": "L'Air Liquide S.A.", "country": "France"},
    "EVIL": {"name": HOSTILE, "country": HOSTILE},
    "7203.T": {"name": "Toyota Motor Corporation", "country": "Japan"},
}


def _clear():
    stock_page._page.cache_clear()
    stock_page._hub.cache_clear()
    guides.index.cache_clear()


@pytest.fixture(autouse=True)
def scan(monkeypatch):
    """A fixture scan, fixture names and no logos: nothing on disk, nothing fetched."""
    state = {"scans": _SCANS}
    monkeypatch.setattr(loaders, "sector_scans", lambda: state["scans"])
    monkeypatch.setattr(profiles, "known", lambda s: _PROFILES.get(s.upper()))
    monkeypatch.setattr(stock_page, "mirrored_logo", lambda s: None)
    _clear()
    yield state
    _clear()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "")
    return TestClient(server.app, base_url=BASE, follow_redirects=False)


def _ld(doc: str) -> list[dict]:
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', doc, re.S)
    return json.loads(block.group(1))


def _main(doc: str) -> str:
    """The page's main, its no-break spaces read as spaces."""
    return doc.split("<main>", 1)[1].split("</main>", 1)[0].replace(" ", " ")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("sym", ["LIN", "AI.PA", "7203.T", "BARC.L", "EVIL", "TINY"])
def test_every_page_carries_what_a_result_line_needs(lang, sym):
    doc = stock_page.page(sym, lang, BASE)
    title = htmlmod.unescape(re.search(r"<title>(.*?)</title>", doc).group(1))
    assert len(title) <= guides.TITLE_MAX, title
    desc = re.search(r'<meta name="description" content="(.*?)">', doc).group(1)
    assert len(htmlmod.unescape(desc)) <= guides.DESCRIPTION_MAX
    assert f'<link rel="canonical" href="{BASE}{stock_page.path(sym, lang)}">' in doc
    for code in LANGS:
        assert f'hreflang="{code}" href="{BASE}{stock_page.path(sym, code)}"' in doc
    assert 'name="robots"' not in doc.split("</head>")[0]


def test_the_page_sets_the_name_against_its_rivals_median():
    doc = stock_page.page("LIN", "en", BASE)
    main = _main(doc)
    assert "Linde plc (LIN)" in main
    assert '<time datetime="2026-11-16">' in main
    assert "526.06 USD" in main
    # Four industry rivals are under PEER_INDUSTRY_MIN, so the sector cohort is
    # the comparison: every P/E there is 20, ECL's NaN and TINY's None dropped.
    row = re.search(r'#pe-ratio">[^<]+</a></th><td class="sp-own">([^<]+)</td>'
                    r'<td class="sp-mid">([^<]+)</td>', main)
    assert row.groups() == ("35.0×", "20.0×")
    assert "ROIC" in main
    assert "11.1%" in main or "11.1 %" in main
    # Rivals: by market cap, the subject left out.
    rivals = re.findall(r'<ul class="sp-rivals">(.*?)</ul>', main)[0]
    order = re.findall(r'href="/stocks/([^"]+)"', rivals)
    assert order == ["AI.PA", "SHW", "ECL", "APD", "TINY", "EVIL"]
    ld = {d["@type"]: d for d in _ld(doc)}
    assert ld["Corporation"]["tickerSymbol"] == "LIN"
    assert ld["Corporation"]["industry"] == "Specialty Chemicals"
    assert [i["name"] for i in ld["BreadcrumbList"]["itemListElement"]][-1] == "Linde plc"


def test_the_name_comes_from_the_scan_on_a_host_with_no_profiles(scan, monkeypatch):
    """A fresh host's profile memo is empty: the scan's own name and country
    are what the page shows."""
    monkeypatch.setattr(profiles, "known", lambda s: None)
    rows = tuple({**r, "name": "Linde plc", "country": "Ireland"} if r["ticker"] == "LIN"
                 else r for r in _ROWS)
    scan["scans"] = {**_SCANS, "Basic Materials": SectorScan(
        "Basic Materials", AS_OF, tuple(r["ticker"] for r in rows), rows, {}, ())}
    _clear()
    doc = stock_page.page("LIN", "en", BASE)
    assert "<title>Linde plc (LIN) valuation vs peers" in doc
    assert "<h1>Linde plc (LIN)</h1>" in _main(doc)
    assert "Ireland" in _main(doc)


@pytest.mark.parametrize("lang", LANGS)
def test_a_name_nobody_knows_is_the_symbol_once(monkeypatch, lang):
    monkeypatch.setattr(profiles, "known", lambda s: None)
    _clear()
    doc = stock_page.page("LIN", lang, BASE)
    assert "LIN (LIN)" not in doc
    assert "<h1>LIN</h1>" in _main(doc)
    title = htmlmod.unescape(re.search(r"<title>(.*?)</title>", doc).group(1))
    assert title.startswith("LIN")
    chip = re.search(r'<a href="[^"]*/LIN">(.*?)</a>', _main(stock_page.hub(lang, BASE)))
    assert "<small>" not in chip.group(1)


def test_a_metric_the_company_lacks_is_left_out_and_a_thin_median_is_a_dash():
    assert "#pe-ratio" not in _main(stock_page.page("TINY", "en", BASE))
    # BARC.L's cohort holds one other name: no median is read off one.
    main = _main(stock_page.page("BARC.L", "en", BASE))
    mids = re.findall(r'class="sp-mid">([^<]+)<', main)
    assert mids and set(mids) == {"—"}


def test_listing_currencies_read_as_money():
    assert "2,800 JPY" in _main(stock_page.page("7203.T", "en", BASE))
    # Pence shown as pounds.
    assert "2.50 GBP" in _main(stock_page.page("BARC.L", "en", BASE))


@pytest.mark.parametrize("lang", LANGS)
def test_every_metric_links_to_a_glossary_term_that_exists(lang):
    ids = set(re.findall(r'<div class="gl-term" id="([^"]+)"', glossary.page(lang, BASE)))
    for key, term in stock_page.METRICS:
        assert term.replace("_", "-") in ids, (lang, key, term)
    main = _main(stock_page.page("LIN", lang, BASE))
    links = re.findall(r'href="([^"]+)#([^"]+)"', main)
    assert links
    for page, frag in links:
        assert page == glossary.path(lang)
        assert frag in ids


@pytest.mark.parametrize("lang", LANGS)
def test_a_hostile_name_is_text_everywhere(lang):
    doc = stock_page.page("EVIL", lang, BASE)
    assert "<script>alert" not in doc
    assert "&lt;script&gt;" in _main(doc)
    ld = r'<script type="application/ld\+json">(.*?)</script>'
    raw = re.search(ld, doc, re.S).group(1)
    assert "</script" not in raw.lower()
    assert _ld(doc)[0]["name"] == HOSTILE
    hub = stock_page.hub(lang, BASE)
    assert "<script>alert" not in hub


def test_nothing_is_fetched(monkeypatch):
    import yfinance

    def boom(*a, **k):
        raise AssertionError("a public page must not reach the network")

    monkeypatch.setattr(yfinance, "Ticker", boom)
    monkeypatch.setattr(yfinance, "download", boom)
    for sym in stock_page.symbols():
        for lang in LANGS:
            assert stock_page.page(sym, lang, BASE)
    assert stock_page.hub("en", BASE)


@pytest.mark.parametrize("lang", LANGS)
def test_the_hub_lists_every_name_by_sector(lang):
    doc = stock_page.hub(lang, BASE)
    main = _main(doc)
    for sym in stock_page.symbols():
        assert f'href="{stock_page.path(sym, lang)}"' in main
    assert main.count('class="sp-sec sp-hub-sec"') == 2
    assert {d["@type"] for d in _ld(doc)} == {"CollectionPage", "BreadcrumbList"}
    # The trail leads up, never back to the page itself.
    crumbs = re.search(r'<p class="crumbs">(.*?)</p>', main).group(1)
    assert f'href="{stock_page.PATHS[lang]}"' not in crumbs
    title = htmlmod.unescape(re.search(r"<title>(.*?)</title>", doc).group(1))
    assert len(title) <= guides.TITLE_MAX


def test_an_empty_scan_has_no_pages_no_hub_no_entries(scan):
    scan["scans"] = {}
    _clear()
    assert stock_page.symbols() == ()
    assert stock_page.hub("en", BASE) is None
    assert stock_page.page("LIN", "en", BASE) is None
    assert stock_page.sitemap_pages() == []
    assert stock_page.llms_entry() is None
    assert stock_page.index_group("es") == ""
    assert 'href="/es/acciones/"' not in guides.index("es", BASE)


def test_the_sitemap_lists_hubs_and_each_name_once_per_language():
    pages = stock_page.sitemap_pages()
    paths = [p for p, _, _ in pages]
    assert len(paths) == len(set(paths)) == len(LANGS) * (1 + len(stock_page.symbols()))
    lastmod = {p: m for p, _, m in pages}
    assert lastmod["/stocks/LIN"] == AS_OF
    assert lastmod["/es/acciones/7203.T"] == "2026-11-15"
    assert lastmod["/stocks/"] == AS_OF


@pytest.mark.parametrize("lang", LANGS)
def test_the_guides_index_leads_to_the_hub(lang):
    doc = guides.index(lang, BASE)
    assert f'href="{stock_page.PATHS[lang]}"' in doc
    assert 'href="#stocks"' in doc


@pytest.mark.parametrize("path", [
    "/stocks/", "/es/acciones/", "/it/azioni/",
    "/stocks/LIN", "/es/acciones/7203.T", "/it/azioni/AI.PA",
])
def test_served_indexable_and_cached(client, path):
    r = client.get(path)
    assert r.status_code == 200, path
    assert "x-robots-tag" not in r.headers
    assert r.headers["cache-control"] == "public, max-age=3600"
    policy = r.headers["content-security-policy"]
    assert "'sha256-" in policy and "unsafe-inline" not in policy
    assert "set-cookie" not in r.headers


def test_head_is_served(client):
    assert client.head("/stocks/LIN").status_code == 200


def test_another_case_is_sent_to_the_one_address(client):
    r = client.get("/es/acciones/lin")
    assert r.status_code == 301
    assert r.headers["location"] == "/es/acciones/LIN"


@pytest.mark.parametrize(
    "path", ["/stocks/NOPE", "/stocks/%3Cscript%3E", "/es/acciones/ZZZZ"])
def test_a_name_outside_the_scan_is_not_found(client, path):
    r = client.get(path)
    assert r.status_code == 404


def test_a_name_that_left_the_scan_keeps_its_page_under_its_own_date(client, scan):
    """prod 2026-12-28: BBVA.MC and 24 more answered 200 one day, 404 the next."""
    past = ({**_row("BAS.DE", currency="EUR", name="BASF SE", pe_ttm=90.0),
             "as_of": "2026-11-02"},)
    base = _SCANS["Basic Materials"]
    before = stock_page.page("LIN", "en", BASE)
    scan["scans"] = {**_SCANS, "Basic Materials": replace(base, past=past)}
    _clear()
    r = client.get("/es/acciones/BAS.DE")
    assert r.status_code == 200
    assert '<time datetime="2026-11-02">' in r.text
    assert "BASF SE" in r.text
    lastmod = {p: m for p, _, m in stock_page.sitemap_pages()}
    assert lastmod["/stocks/BAS.DE"] == "2026-11-02"
    assert lastmod["/stocks/LIN"] == lastmod["/stocks/"] == AS_OF
    assert 'href="/stocks/BAS.DE"' in stock_page.hub("en", BASE)
    # Its old figures move nobody else's median, and it is nobody's rival.
    assert stock_page.page("LIN", "en", BASE) == before


def test_an_empty_scan_serves_no_hub(client, scan):
    scan["scans"] = {}
    _clear()
    assert client.get("/stocks/").status_code == 404
    assert client.get("/stocks/LIN").status_code == 404


def test_listed_in_the_sitemap_and_llms(client):
    sitemap = client.get("/sitemap.xml").text
    assert f"<loc>{BASE}/stocks/</loc>" in sitemap
    assert f"<loc>{BASE}/es/acciones/LIN</loc>" in sitemap
    llms = client.get("/llms.txt").text
    assert f"{BASE}/stocks/" in llms


def test_the_glossary_terms_used_are_real_terms():
    known = {t.id for t in learn.glossary("en")}
    for _, term in stock_page.METRICS:
        assert term in known
