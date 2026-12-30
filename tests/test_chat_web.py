"""chat_web: defensive query parsing, planner plumbing, prompt assembly."""

import json

import pytest

from stocks.chat import websearch as chat_web
from stocks.chat.websearch import Result, augment, parse_queries, plan, sources

# ------------------------------------------------------------------ parse


def test_parse_valid_json():
    raw = '{"queries": ["NVDA earnings 2026", "fed rate decision"]}'
    assert parse_queries(raw) == ["NVDA earnings 2026", "fed rate decision"]


def test_parse_tolerates_fences_and_prose():
    raw = 'Sure! ```json\n{"queries": ["ASML news"]}\n```'
    assert parse_queries(raw) == ["ASML news"]


def test_parse_empty_list_means_no_search():
    assert parse_queries('{"queries": []}') == []


def test_parse_garbage_means_no_search():
    assert parse_queries("no json here") == []
    assert parse_queries("{broken json") == []
    assert parse_queries('{"plan": ["nvda"]}') == []  # someone else's shape


def test_parse_reads_the_near_misses_small_models_send():
    # A lone query where a list was asked for, or the list without its
    # object, is the right answer in the wrong wrapping — read, not repaired.
    assert parse_queries('{"queries": "ASML news"}') == ["ASML news"]
    assert parse_queries('["ASML news", "fed"]') == ["ASML news", "fed"]
    assert parse_queries('{queries: ["ASML news",],}') == ["ASML news"]


def test_parse_cleans_dedupes_and_caps():
    raw = json.dumps({
        "queries": [
            "  spaced   out\nquery  ",
            "spaced out query",  # dup after whitespace collapse
            42,  # non-string
            "",  # empty
            "x" * 500,  # overlong -> truncated
            "one too many",  # beyond MAX_QUERIES
        ]
    })
    got = parse_queries(raw)
    assert got[0] == "spaced out query"
    assert len(got) == chat_web.MAX_QUERIES
    assert all(len(q) <= 200 for q in got)


# ------------------------------------------------------------------ plan


class _StubProvider:
    classifier_model = "stub-mini"

    def __init__(self, reply=None, boom=False, replies=None):
        self.reply, self.boom = reply, boom
        self.replies = list(replies) if replies else None
        self.calls = []

    def complete(self, api_key, model, system, messages):
        self.calls.append((api_key, model, system, messages))
        if self.boom:
            raise RuntimeError("network down")
        return self.replies.pop(0) if self.replies else self.reply


def test_plan_passes_context_and_parses():
    p = _StubProvider('{"queries": ["NVDA news today"]}')
    got = plan(p, "key", "any news on nvidia?", "The ticker in focus is NVDA.")
    assert got == ["NVDA news today"]
    (_, model, system, messages), = p.calls
    assert model == "stub-mini"
    assert "web search" in system
    assert "ticker in focus is NVDA" in messages[0]["content"]
    assert "User message: any news on nvidia?" in messages[0]["content"]


def test_plan_falls_back_to_heuristics_when_the_planner_dies():
    # A dead classifier model must cost relevance, not internet access.
    assert plan(_StubProvider(boom=True), "key", "any NVDA news?") == [
        "any NVDA news"
    ]


def test_plan_repairs_an_off_contract_reply_before_giving_up():
    p = _StubProvider(replies=["I would search for NVDA news",
                               '{"queries": ["NVDA earnings news"]}'])
    assert plan(p, "k", "NVDA news?") == ["NVDA earnings news"]
    assert len(p.calls) == 2


def test_plan_falls_back_when_the_planner_answers_off_contract_twice():
    # The heuristic decides only after the repair turn also comes back unusable.
    p = _StubProvider("I cannot help with that")
    assert plan(p, "k", "NVDA news?") == ["NVDA news"]
    assert len(p.calls) == 2


def test_plan_does_not_spend_a_repair_call_on_an_empty_plan():
    p = _StubProvider('{"queries": []}')
    assert plan(p, "k", "any news today?") == []
    assert len(p.calls) == 1


def test_plan_reads_a_null_plan_as_no_search():
    # The shape BAML shows reads `queries: string[] or null`: null is an answer
    # it offered, not a contract breach worth a repair call and the heuristic.
    for reply in ('{"queries": null}', "{}"):
        p = _StubProvider(reply)
        assert plan(p, "k", "any news today?") == []
        assert len(p.calls) == 1


def test_plan_respects_an_explicit_empty_plan():
    # A well-formed "no search needed" is obeyed — no heuristic second-guess.
    assert plan(_StubProvider('{"queries": []}'), "k", "any news today?") == []


# ------------------------------------------------------------- heuristics


def test_heuristics_fire_on_time_sensitive_wording():
    assert chat_web.heuristic_queries("¿alguna noticia de Telefónica?") == [
        "alguna noticia de Telefónica"
    ]


def test_heuristics_add_focus_ticker_and_year():
    ctx = "Today is 2026-08-28.\nCurrent view: The ticker in focus is NVDA."
    assert chat_web.heuristic_queries("any news?", ctx) == [
        "NVDA any news 2026"
    ]


def test_heuristics_stay_quiet_on_timeless_questions():
    # "PER" is caps but not a ticker — the shared stop-list screens it.
    assert chat_web.heuristic_queries("¿qué es un PER?") == []
    assert chat_web.heuristic_queries("hola") == []


def test_heuristics_fire_on_a_bare_ticker():
    assert chat_web.heuristic_queries("ASML?") == ["ASML"]


@pytest.mark.parametrize("question", [
    # Rated down 2026-11-10: searched the web for investing tips.
    "como sacar el maximo rendimiento de top stocks",
    "¿Cómo le saco partido a MyBrainStock?",
    "how do I get the most out of MyBrainStock?",
    "what can I use Top Stocks for",
])
def test_heuristics_stay_quiet_on_how_to_use_the_app(question):
    """A question about using MyBrainStock itself is the app's documents and the
    reader's own account, not the web: "rendimiento de top stocks" read as
    the market's best stocks and searched for generic advice."""
    ctx = "Today is 2026-11-16."
    assert chat_web.heuristic_queries(question, ctx) == []


@pytest.mark.parametrize("question", [
    "what are the top stocks to buy",
    "top stocks in AI",
    "mejores top stocks para comprar este mes",
])
def test_heuristics_still_search_top_stocks_the_market_s(question):
    assert chat_web.heuristic_queries(question, "Today is 2026-11-16.")


@pytest.mark.parametrize("question", [
    # Prod eval 2026-12-22: the first came back citing Lionel Messi's page
    # (position, weight), the second a stranger's portfolio.
    "¿Cuál es mi mayor posición y qué peso tiene?",
    "¿Cuánto vale mi cartera ahora mismo?",
    "¿cuáles son mis tres mayores posiciones?",
    "what is my largest position?",
    "how much is my portfolio worth right now?",
])
def test_heuristics_stay_quiet_on_the_book_s_own_figures(question):
    assert chat_web.heuristic_queries(question, "Today is 2026-12-22.") == []


@pytest.mark.parametrize("question", [
    "¿Por qué ha bajado mi cartera hoy?",
    "¿Cuánto vale mi cartera ahora y qué noticias la mueven?",
    "¿Cuánto vale mi posición en NVDA ahora?",
    "¿cuánto vale mi cartera frente al mercado?",
    "what news moved my largest position today?",
])
def test_heuristics_still_search_what_moves_the_book(question):
    assert chat_web.heuristic_queries(question, "Today is 2026-12-22.")


# ------------------------------------------------------------------ search


def test_search_empty_queries_skips_network():
    assert chat_web.search([]) == []


# ------------------------------------------------------------------ prompt


def _hits():
    return [
        Result("Nvidia Q2 results", "https://example.com/nvda", "Beat estimates."),
        Result("Fed holds rates", "https://news.example.org/fed", ""),
    ]


def test_augment_appends_numbered_hits():
    out = augment("any news?", _hits())
    assert out.startswith("any news?")
    assert "1. Nvidia Q2 results — https://example.com/nvda" in out
    assert "Beat estimates." in out
    assert "2. Fed holds rates — https://news.example.org/fed" in out
    assert "cite the URLs" in out


def test_augment_marks_undated_and_older_pages_as_background(monkeypatch):
    """Told only the day and a rule, a small model still named an undated
    page as the cause of the day's move: the comparison is made here."""
    from datetime import date

    from stocks.chat import clock

    monkeypatch.setattr(clock, "today", lambda: date(2026, 12, 3))  # Thursday
    out = augment("¿por qué baja NVDA hoy?", [
        Result("Today", "https://ex.com/t", "s", published="2026-12-03"),
        Result("Last session", "https://ex.com/y", "s", published="2026-12-02"),
        Result("Older", "https://ex.com/o", "s", published="2026-12-01"),
        Result("Undated", "https://ex.com/u", "s"),
        Result("Is Nvidia Stock a Buy on the Dip?", "https://ex.com/p", "s",
               published="2026-12-03"),
    ])
    assert "1. Today — https://ex.com/t (published 2026-12-03)\n" in out
    assert "2. Last session — https://ex.com/y (published 2026-12-02)\n" in out
    assert ("3. Older — https://ex.com/o (published 2026-12-01: older than the "
            "last session, background only)") in out
    assert "4. Undated — https://ex.com/u (no date found: background only)" in out
    assert ("5. Is Nvidia Stock a Buy on the Dip? — https://ex.com/p (published "
            "2026-12-03: opinion or outlook piece, background only)") in out
    assert "never explains a price move" in out


def test_on_a_monday_the_last_session_is_friday(monkeypatch):
    from datetime import date

    from stocks.chat import clock

    monkeypatch.setattr(clock, "today", lambda: date(2026, 12, 7))  # Monday
    assert chat_web.last_session_day() == "2026-12-04"
    assert Result("F", "u", "", published="2026-12-04").dated == "published 2026-12-04"
    assert Result("T", "u", "", published="2026-12-03").dated.endswith(
        "older than the last session, background only")


# The page markup a news site serves: a first publication and a later edit.
_DATED_PAGE = b"""<html><head>
<meta property="article:published_time" content="2026-11-20T09:00:00Z">
<meta property="article:modified_time" content="2026-12-02T18:00:00Z">
</head><body><p>""" + b"Nvidia shares fell. " * 20 + b"</p></body></html>"


def test_page_day_is_the_first_publication_not_the_last_edit():
    assert chat_web.page_day(_DATED_PAGE, "https://ex.com/a") == "2026-11-20"


def test_page_stamp_keeps_a_time_only_with_its_offset():
    """A time is set against the session's close, so one in an unknown zone
    is no time at all."""
    assert chat_web.page_stamp(_DATED_PAGE, "https://ex.com/a") == (
        "2026-11-20T09:00:00+00:00")
    bare = _DATED_PAGE.replace(b"2026-11-20T09:00:00Z", b"2026-11-20T09:00:00")
    assert chat_web.page_stamp(bare, "https://ex.com/a") == "2026-11-20"
    day = _DATED_PAGE.replace(b"2026-11-20T09:00:00Z", b"2026-11-20")
    assert chat_web.page_stamp(day, "https://ex.com/a") == "2026-11-20"


def test_page_day_never_guesses_from_the_prose():
    page = b"<html><body><p>On 2026-11-28 the stock fell.</p></body></html>"
    assert chat_web.page_day(page, "https://ex.com/a") == ""


def test_page_day_drops_a_day_after_today():
    page = _DATED_PAGE.replace(b"2026-11-20T09", b"2099-11-20T09")
    assert chat_web.page_day(page, "https://ex.com/a") in ("", "2026-12-02")
    assert not chat_web.page_day(page, "https://ex.com/a").startswith("2099")


def test_url_day_reads_the_link():
    assert chat_web.url_day("https://fool.com/investing/2026/11/17/x/") == "2026-11-17"
    assert chat_web.url_day("https://ex.com/news/2026-11-05-nvda") == "2026-11-05"
    assert chat_web.url_day("https://ex.com/m/262331527-nvda-20261202") == "2026-12-02"
    assert chat_web.url_day("https://ex.com/2026/13/40/x") == ""
    assert chat_web.url_day("https://ex.com/2026/1117/x") == ""  # mixed separators


def test_a_link_named_for_a_later_day_is_undated(monkeypatch):
    from datetime import date

    from stocks.chat import clock

    monkeypatch.setattr(clock, "today", lambda: date(2026, 12, 3))
    link = "https://predict.forbes.com/market/nvidia-rise-in-december-2026-12-31/"
    assert chat_web.url_day(link) == ""
    assert chat_web.published(link) == ""
    assert chat_web.url_day("https://ex.com/2026-12-03-nvda") == "2026-12-03"
    assert chat_web.url_day("https://ex.com/nvda-2026") == ""


def test_read_pages_carries_the_day_a_page_was_published(monkeypatch):
    monkeypatch.setattr(chat_web, "_open", lambda url, timeout: _DATED_PAGE)
    got = chat_web.read_pages([
        Result("A", "https://ok.example/a", "s"),
        Result("B", "https://ok.example/2026/10/01/b", "s"),
    ], limit=1)
    assert got[0].published == "2026-11-20"
    assert got[1].text == "" and got[1].published == "2026-10-01"  # not opened
    assert chat_web.published("https://ok.example/a") == "2026-11-20"


def test_augment_without_hits_is_identity():
    assert augment("hola", []) == "hola"


def test_sources_compact_dicts():
    assert sources(_hits()) == [
        {"title": "Nvidia Q2 results", "url": "https://example.com/nvda"},
        {"title": "Fed holds rates", "url": "https://news.example.org/fed"},
    ]


# ----------------------------------------------------------- page reading

_PAGE = b"""<html><head><title>t</title><style>x{}</style></head><body>
<nav>Home About Subscribe</nav>
<article><p>Nvidia guided to 54 billion dollars in revenue for the quarter,
above the 52 billion consensus, and said data-centre demand stays ahead of
supply.</p><p>Shares rose 4% in after-hours trading on the print.</p></article>
<footer>Cookies</footer></body></html>"""


def test_extract_keeps_paragraphs_and_drops_chrome():
    text = chat_web._extract(_PAGE)
    assert "54 billion dollars" in text
    assert "after-hours" in text
    assert "Subscribe" not in text and "Cookies" not in text


_JUNKY = b"""<html><body>
<nav>Home About Subscribe</nav>
<div class="cookie-banner">We value your privacy. Accept all cookies to
continue reading this page and others like it on our network of sites.</div>
<article><h1>ASML books record orders</h1>
<p>ASML reported 9.2 billion euros of net bookings for the quarter, roughly
double the consensus estimate, and kept its full-year revenue guidance
unchanged at between 30 and 35 billion euros for the period.</p>
<p>Management said EUV demand from logic customers stayed firm while memory
orders remained the swing factor for the second half of the year.</p></article>
<aside><h2>Related</h2><p>Sign up for our free daily markets newsletter to get
this analysis in your inbox every single morning before the opening bell.</p>
</aside><footer>Cookies. Terms. Privacy.</footer></body></html>"""


def test_extract_drops_the_furniture_around_the_article():
    text = chat_web._extract(_JUNKY)
    assert "9.2 billion euros" in text
    assert "EUV demand" in text
    for junk in ("Subscribe", "value your privacy", "newsletter", "Terms"):
        assert junk not in text


def test_extract_keeps_paragraphs_apart():
    text = chat_web._extract(_JUNKY)
    assert "period.Management" not in text  # glued paragraphs read as one claim
    assert len([ln for ln in text.splitlines() if ln]) >= 2


def test_extract_falls_back_to_lxml_when_trafilatura_finds_nothing(monkeypatch):
    monkeypatch.setattr(chat_web, "_extract_trafilatura", lambda raw: "")
    text = chat_web._extract(_PAGE)
    assert "54 billion dollars" in text
    assert "Subscribe" not in text


def test_extract_keeps_a_short_trafilatura_hit_when_the_fallback_has_nothing():
    tiny = b"<html><body><article><p>Fed holds rates.</p></article></body></html>"
    assert "Fed holds rates" in chat_web._extract(tiny)


def test_extract_survives_bytes_that_are_not_html():
    """A PDF that lied about its Content-Type is "no text", never a traceback."""
    assert isinstance(chat_web._extract(b"%PDF-1.4 \x00\x01 binary"), str)
    assert chat_web._extract(b"") == ""


def test_extract_without_trafilatura_installed(monkeypatch):
    import builtins

    real = builtins.__import__

    def no_trafilatura(name, *a, **kw):
        if name == "trafilatura":
            raise ImportError(name)
        return real(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_trafilatura)
    assert "54 billion dollars" in chat_web._extract(_PAGE)


def test_extract_falls_back_to_whole_document_without_paragraphs():
    text = chat_web._extract(b"<html><body><div>" + b"bare text " * 30 +
                             b"</div></body></html>")
    assert "bare text" in text


def test_extract_truncates_to_the_prompt_budget():
    long = b"<html><body><p>" + b"word " * 5000 + b"</p></body></html>"
    assert len(chat_web._extract(long)) <= chat_web._PAGE_CHARS


def test_read_pages_fills_text_and_leaves_failures_alone(monkeypatch):
    monkeypatch.setattr(chat_web, "read_page",
                        lambda url, timeout=0: "article body" if "ok" in url else "")
    got = chat_web.read_pages([Result("A", "https://ok.example/a", "snip"),
                               Result("B", "https://paywall.example/b", "snip")])
    assert got[0].text == "article body"
    assert got[0].body == "article body"
    assert got[1].text == ""
    assert got[1].body == "snip"  # the DDG snippet still carries the hit


def test_read_pages_only_opens_the_budget(monkeypatch):
    opened = []
    monkeypatch.setattr(chat_web, "read_page",
                        lambda url, timeout=0: opened.append(url) or "text")
    hits = [Result(f"h{i}", f"https://e.example/{i}", "") for i in range(6)]
    chat_web.read_pages(hits, limit=2)
    assert len(opened) == 2


# ---------------------------------------------------------- pasted links


def test_urls_in_finds_dedupes_and_trims_punctuation():
    msg = ("mira https://example.com/a, y también https://example.com/a "
           "(https://ex.org/b).")
    assert chat_web.urls_in(msg) == ["https://example.com/a", "https://ex.org/b"]


def test_urls_in_ignores_plain_text():
    assert chat_web.urls_in("qué opinas de NVDA?") == []


def test_collect_reads_pasted_links_first_and_shares_the_budget(monkeypatch):
    monkeypatch.setattr(chat_web, "read_page", lambda url, timeout=0: "body")
    monkeypatch.setattr(
        chat_web, "search",
        lambda queries, read_limit=chat_web.READ_PAGES: [
            Result("hit", "https://found.example/1", "snip", "read"
                   if read_limit else "")
        ])
    got = chat_web.collect(["nvda news"], "read https://pasted.example/x please")
    assert got[0].url == "https://pasted.example/x"
    assert got[0].text == "body"
    assert got[1].url == "https://found.example/1"


# ------------------------------------------------------- fetch guard (SSRF)


def _resolves_to(*addrs):
    return lambda host, port, **kw: [(0, 0, 0, "", (a, 0)) for a in addrs]


def test_only_http_schemes_are_fetchable():
    assert not chat_web.fetchable("file:///etc/passwd")
    assert not chat_web.fetchable("ftp://ftp.example/x")
    assert not chat_web.fetchable("not a url")
    assert not chat_web.fetchable("https://")


def test_private_and_metadata_addresses_are_refused():
    for url in ("http://127.0.0.1:8501/",
                "http://169.254.169.254/computeMetadata/v1/",
                "http://10.0.0.5/admin",
                "http://192.168.1.1/",
                "http://[::1]/"):
        assert not chat_web.fetchable(url), url


def test_a_public_host_is_fetchable(monkeypatch):
    monkeypatch.setattr(chat_web.socket, "getaddrinfo",
                        _resolves_to("93.184.216.34"))
    assert chat_web.fetchable("https://news.example/article")


def test_a_host_resolving_partly_inward_is_refused(monkeypatch):
    # One public answer does not license the connection: the socket is free to
    # pick either address.
    monkeypatch.setattr(chat_web.socket, "getaddrinfo",
                        _resolves_to("93.184.216.34", "127.0.0.1"))
    assert not chat_web.fetchable("https://rebind.example/")


def test_an_unresolvable_host_is_refused(monkeypatch):
    def boom(*a, **kw):
        raise OSError("nxdomain")
    monkeypatch.setattr(chat_web.socket, "getaddrinfo", boom)
    assert not chat_web.fetchable("https://nope.example/")


def test_read_page_refuses_a_blocked_url_without_opening_it(monkeypatch):
    def opened(*a, **kw):
        raise AssertionError("must not open a blocked URL")
    monkeypatch.setattr(chat_web, "_http", opened)
    assert chat_web.read_page("http://169.254.169.254/") == ""


def _serve(monkeypatch, handler) -> list:
    """Every request `read_page` sends, answered by `handler` in memory."""
    import httpx

    sent: list = []

    def recorded(request):
        sent.append(request)
        return handler(request)

    monkeypatch.setattr(chat_web, "_http", lambda timeout: httpx.Client(
        transport=httpx.MockTransport(recorded), follow_redirects=False))
    monkeypatch.setattr(chat_web, "_extract", lambda raw: raw.decode())
    return sent


def _page(body: str = "the article", status: int = 200, **headers):
    import httpx

    return httpx.Response(status, headers={"content-type": "text/html", **headers},
                          content=body.encode())


def test_a_page_is_read_from_the_address_that_was_vetted(monkeypatch):
    """DNS rebinding: the name answers public when checked and inward when the
    socket asks again. The socket never asks: it goes to the vetted address,
    with the name in the Host header and in SNI for the certificate."""
    answers = iter([["93.184.216.34"], ["169.254.169.254"]])
    asked: list[str] = []

    def rebinding(host, port, **kw):
        asked.append(host)
        return [(0, 0, 0, "", (a, port)) for a in next(answers)]

    monkeypatch.setattr(chat_web.socket, "getaddrinfo", rebinding)
    sent = _serve(monkeypatch, lambda req: _page())
    assert chat_web.read_page("https://news.example/a?id=1") == "the article"
    (req,) = sent
    assert asked == ["news.example"], "resolved once"
    assert str(req.url) == "https://93.184.216.34/a?id=1"
    assert req.headers["host"] == "news.example"
    assert req.extensions["sni_hostname"] == "news.example"


def test_an_ipv4_address_is_preferred_over_an_ipv6_listed_first(monkeypatch):
    monkeypatch.setattr(chat_web.socket, "getaddrinfo",
                        _resolves_to("2a02:ec80:600:ed1a::1", "185.15.58.224"))
    assert chat_web._vetted_address("news.example") == "185.15.58.224"
    monkeypatch.setattr(chat_web.socket, "getaddrinfo",
                        _resolves_to("2a02:ec80:600:ed1a::1"))
    assert chat_web._vetted_address("news.example") == "2a02:ec80:600:ed1a::1"


def test_redirect_inward_is_dropped(monkeypatch):
    monkeypatch.setattr(chat_web.socket, "getaddrinfo", lambda host, port, **kw: [
        (0, 0, 0, "", ("93.184.216.34" if host == "news.example" else host, port))])
    sent = _serve(monkeypatch, lambda req: _page(
        "", 302, location="http://169.254.169.254/computeMetadata/v1/"))
    assert chat_web.read_page("https://news.example/a") == ""
    assert len(sent) == 1, "the inward hop is never opened"


def test_redirect_to_a_public_host_is_followed_and_pinned_again(monkeypatch):
    ips = {"news.example": "93.184.216.34", "cdn.example": "151.101.1.1"}
    monkeypatch.setattr(chat_web.socket, "getaddrinfo", lambda host, port, **kw: [
        (0, 0, 0, "", (ips[host], port))])

    def handler(req):
        if req.headers["host"] == "news.example":
            return _page("", 301, location="https://cdn.example:8443/b")
        return _page("moved here")

    sent = _serve(monkeypatch, handler)
    assert chat_web.read_page("https://news.example/a") == "moved here"
    assert [str(r.url) for r in sent] == [
        "https://93.184.216.34/a", "https://151.101.1.1:8443/b"]
    assert sent[1].headers["host"] == "cdn.example:8443"
    assert sent[1].extensions["sni_hostname"] == "cdn.example"


def test_a_redirect_loop_is_no_text(monkeypatch):
    monkeypatch.setattr(chat_web.socket, "getaddrinfo",
                        _resolves_to("93.184.216.34"))
    sent = _serve(monkeypatch, lambda req: _page("", 302, location="/again"))
    assert chat_web.read_page("https://news.example/a") == ""
    assert len(sent) == chat_web._MAX_HOPS


def test_a_page_that_is_not_html_or_not_a_200_is_no_text(monkeypatch):
    monkeypatch.setattr(chat_web.socket, "getaddrinfo",
                        _resolves_to("93.184.216.34"))
    _serve(monkeypatch, lambda req: _page(**{"content-type": "application/pdf"})
           if "pdf" in req.url.path else _page("denied", 403))
    assert chat_web.read_page("https://news.example/doc.pdf") == ""
    assert chat_web.read_page("https://news.example/paywall") == ""


def test_relevant_drops_hits_that_share_no_word_with_the_query():
    hits = [
        Result("Hoodstock", "https://en.wikipedia.org/wiki/Hoodstock", "A festival."),
        Result("Kerem Hotiç", "https://en.wikipedia.org/wiki/Kerem_Hotiç", "Actor."),
        Result("Hoth (HODO) stock", "https://example.com/hodo", "Shares rose"),
    ]
    kept = chat_web.relevant(hits, ["HODO stock news today"])
    assert [r.url for r in kept] == ["https://example.com/hodo"]


def test_relevant_keeps_everything_when_the_query_has_no_usable_word():
    hits = [Result("Anything", "https://example.com", "x")]
    assert chat_web.relevant(hits, ["stock news 2026"]) == hits


# ------------------------------------------------------------- front doors


def test_front_doors_are_known_by_their_address():
    # The four addresses a reader was shown as the sources on Booking's
    # quarter (2026-10 feedback): nothing on any of them answers a question.
    for url in ("https://www.booking.com/",
                "https://www.booking.com/index.en-gb.html",
                "https://packages.booking.com/vacationpackages/",
                "https://partner.booking.com/en-gb/help/growing-your-business",
                "https://www.nvidia.com/en-us/",
                "https://www.asml.com/es",
                "https://www.apple.com/es/home.html"):
        assert chat_web.front_door(url), url


def test_pages_with_a_path_of_their_own_are_not_front_doors():
    for url in ("https://www.booking.com/news/q3-2026-results.html",
                "https://ir.bookingholdings.com/news-releases/2026/q3",
                "https://en.wikipedia.org/wiki/Booking_Holdings",
                "https://www.reuters.com/business/booking-q3-2026-10-29/",
                "https://news.example.org/fed",
                "https://example.com/hodo",
                "not a url"):
        assert not chat_web.front_door(url), url


class _FakeDDG:
    hits: list[dict] = []

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def text(self, q, max_results=0):
        return self.hits


def test_search_drops_front_doors_before_reading_anything(monkeypatch):
    import sys
    import types

    _FakeDDG.hits = [
        {"title": "Booking.com | Official site", "href": "https://www.booking.com/",
         "body": "The best hotels"},
        {"title": "Booking.com", "href": "https://www.booking.com/index.en-gb.html",
         "body": "Hotels, flights"},
        {"title": "Partner Hub", "href": "https://partner.booking.com/en-gb/home",
         "body": "Booking partners"},
        {"title": "Booking Holdings Q3 results",
         "href": "https://www.reuters.com/business/booking-q3/",
         "body": "Booking Holdings beat on bookings"},
    ]
    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=_FakeDDG))
    monkeypatch.setattr(chat_web, "available", lambda: True)
    opened: list[str] = []
    monkeypatch.setattr(chat_web, "read_page",
                        lambda url, timeout=0: opened.append(url) or "article")
    got = chat_web.search(["booking holdings results"])
    assert [r.url for r in got] == ["https://www.reuters.com/business/booking-q3/"]
    assert opened == ["https://www.reuters.com/business/booking-q3/"]


def test_a_pasted_front_door_is_still_read(monkeypatch):
    # The filter is for what the search found; a link the user pasted is a
    # page they asked about, whatever its shape.
    monkeypatch.setattr(chat_web, "read_page", lambda url, timeout=0: "body")
    monkeypatch.setattr(chat_web, "search", lambda queries, read_limit=0: [])
    got = chat_web.collect([], "mira https://www.booking.com/")
    assert [r.url for r in got] == ["https://www.booking.com/"]
    assert got[0].text == "body"


def test_a_search_asked_again_is_answered_from_what_was_kept(monkeypatch):
    """Every turn searched afresh: 2-8 s, and DuckDuckGo's patience."""
    import sys
    import types

    asked: list[str] = []

    class Counting(_FakeDDG):
        def text(self, q, max_results=0):
            asked.append(q)
            return self.hits

    Counting.hits = [{"title": "ASML Q3", "href": "https://news.example/asml",
                      "body": "ASML results beat"}]
    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=Counting))
    monkeypatch.setattr(chat_web, "available", lambda: True)
    first = chat_web.search(["ASML results"], read_limit=0)
    again = chat_web.search(["  asml   RESULTS "], read_limit=0)
    assert [r.url for r in again] == [r.url for r in first]
    assert asked == ["ASML results"]


def test_an_empty_search_is_asked_again(monkeypatch):
    """A throttled search answers nothing; keeping that would keep nothing."""
    import sys
    import types

    asked: list[str] = []

    class Empty(_FakeDDG):
        def text(self, q, max_results=0):
            asked.append(q)
            return []

    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=Empty))
    monkeypatch.setattr(chat_web, "available", lambda: True)
    chat_web.search(["asml"], read_limit=0)
    chat_web.search(["asml"], read_limit=0)
    assert asked == ["asml", "asml"]


def test_a_page_read_once_is_not_fetched_again_but_a_miss_is(monkeypatch):
    import httpx

    monkeypatch.setattr(chat_web.socket, "getaddrinfo",
                        _resolves_to("93.184.216.34"))

    def handler(req):
        if "dead" in req.url.path:
            raise httpx.ReadTimeout("slow", request=req)
        return _page("<html>article</html>")

    sent = _serve(monkeypatch, handler)
    monkeypatch.setattr(chat_web, "_extract", lambda raw: "the article text")
    assert chat_web.read_page("https://news.example/a") == "the article text"
    assert chat_web.read_page("https://news.example/a") == "the article text"
    assert chat_web.read_page("https://news.example/dead") == ""
    assert chat_web.read_page("https://news.example/dead") == ""
    assert [r.url.path for r in sent] == ["/a", "/dead", "/dead"]


def test_kept_items_expire_and_the_oldest_go_first(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(chat_web.time, "monotonic", lambda: clock[0])
    kept = chat_web._Kept(ttl_s=10, size=2)
    kept.put("a", 1)
    kept.put("b", 2)
    kept.put("c", 3)
    assert kept.get("a") is None and kept.get("c") == 3
    clock[0] = 10
    assert kept.get("b") is None


@pytest.mark.parametrize("text, asks", [
    ("¿Por qué se mueve hoy NVDA?", True),
    ("¿por qué baja NVDA?", True),
    ("porque cae tanto Tesla hoy", True),
    ("¿Qué le pasa a Inditex?", True),
    ("Why is NVDA down today?", True),
    ("why did the market drop", True),
    ("what's going on with AAPL", True),
    ("Perché scende Enel oggi?", True),
    ("¿Por qué bajó NVDA el 15 de octubre?", False),
    ("why did NVDA fall in 2022", False),
    ("¿por qué cae NVDA este mes?", False),
    ("why is NVDA risky", False),
    ("¿Qué opinas de NVDA?", False),
    ("NVDA outlook for next year", False),
    ("¿Qué pasa si vendo NVDA?", False),
    ("why are capital gains taxed", False),
    ("why should I set up alerts", False),
    ("¿por qué subir mi aportación?", False),
    ("¿Por qué cayó NVDA el lunes?", False),
    ("why did it fall after earnings", False),
    ("¿por qué baja tanto últimamente?", False),
    ("why did TSLA drop 3 days ago", False),
    ("¿Qué pasa con NVDA hoy?", True),
    ("why is NVDA up?", True),
    ("¿Por qué cayó ayer NVDA?", True),
    # The perfect tense is how a Spaniard asks about today.
    ("¿Por qué ha caído NVDA hoy?", True),
    ("por que ha subido tanto Inditex", True),
    ("¿Por qué ha bajado el Santander?", True),
    ("¿por qué ha perdido un 5 % Grifols?", True),
    ("¿Por qué ha caído NVDA en 2022?", False),
    ("¿Por qué la subida de tipos afecta a los bancos?", False),
    ("¿por qué una caída del dólar ayuda a exportar?", False),
])
def test_a_question_about_the_latest_move_is_told_apart(text, asks):
    assert chat_web.asks_why_moved(text) is asks


def test_on_the_latest_move_background_pages_never_reach_the_model(monkeypatch):
    """With the quote in the prompt and every page labelled, Gemini still gave
    an undated page's claim as the day's cause 3 runs of 3: the page goes."""
    from datetime import date

    from stocks.chat import clock

    monkeypatch.setattr(clock, "today", lambda: date(2026, 12, 3))
    hits = [
        Result("Undated", "https://ex.com/u", "shares slide on capex fears"),
        Result("Old", "https://ex.com/o", "s", published="2026-11-17"),
        Result("Fresh", "https://ex.com/f", "s", published="2026-12-02"),
    ]
    monkeypatch.setattr(chat_web, "search", lambda q, read_limit=0: list(hits))
    monkeypatch.setattr(chat_web, "read_urls", lambda urls: [
        Result(u, u, "") for u in urls])
    why = chat_web.collect(["nvda"], "¿Por qué baja NVDA hoy? https://ex.com/mine")
    assert [r.url for r in why] == ["https://ex.com/mine", "https://ex.com/f"]
    other = chat_web.collect(["nvda"], "¿Qué opinas de NVDA?")
    assert [r.url for r in other] == [h.url for h in hits]


def test_on_the_latest_move_a_fresh_opinion_piece_goes_too(monkeypatch):
    """"Down 16% in 2026, Is Nvidia Stock a Buy on the Dip?" was dated the
    session's day and still given as its cause (live repro 2026-12-03)."""
    from datetime import date

    from stocks.chat import clock

    monkeypatch.setattr(clock, "today", lambda: date(2026, 12, 3))
    hits = [
        Result("Down 16% in 2026, Is Nvidia Stock a Buy on the Dip?",
               "https://ex.com/dip", "s", published="2026-12-02"),
        Result("Prediction: Nvidia's Stock Will Be Worth This", "https://ex.com/p",
               "s", published="2026-12-03"),
        Result("Nvidia falls after analyst cuts price target", "https://ex.com/f",
               "s", published="2026-12-03"),
    ]
    assert [r.url for r in chat_web.for_the_day(hits, "¿Por qué cae hoy NVDA?")] == [
        "https://ex.com/f"]


@pytest.mark.parametrize("asked", [
    "¿Por qué baja hoy NVDA y qué guidance dio?",
    "Why is NVDA down today and when is the next dividend?",
    "¿Por qué cae hoy NVDA? ¿Debo vender?",
])
def test_a_second_question_keeps_the_background_it_needs(monkeypatch, asked):
    """The guidance page is older than the session and still the answer to
    the other half; a background page whose headline reports a move goes."""
    from datetime import date

    from stocks.chat import clock

    monkeypatch.setattr(clock, "today", lambda: date(2026, 12, 3))
    hits = [
        Result("Nvidia raises full-year guidance", "https://ex.com/g", "s",
               published="2026-11-20"),
        Result("Why Nvidia Stock Is Down Today", "https://ex.com/d", "s"),
        Result("Nvidia shares slide", "https://ex.com/s", "s", published="2026-12-02"),
    ]
    assert [r.url for r in chat_web.for_the_day(hits, asked)] == [
        "https://ex.com/g", "https://ex.com/s"]
    assert [r.url for r in chat_web.for_the_day(hits, "¿Por qué baja hoy NVDA?")] == [
        "https://ex.com/s"]


def test_with_no_page_left_the_model_is_told_none_explains_the_move():
    assert augment("¿por qué baja NVDA?", []) == "¿por qué baja NVDA?"
    out = augment("¿por qué baja NVDA?", [], why=True)
    assert out.startswith("¿por qué baja NVDA?\n\n---\n")
    assert "no news found explains it" in out


def test_pages_kept_for_the_other_question_are_said_not_to_explain_the_move():
    """Live repro 2026-12-03: asked why NVDA fell and its guidance, an undated
    stock page kept for the guidance had its "In the news" line given as the
    day's cause, "background only" label and all."""
    since = "2026-12-02T16:00:00-05:00"
    asked = "¿Por qué ha caído NVDA hoy? Y ¿qué guía dio para el próximo trimestre?"
    old = Result("NVIDIA Corp stock page", "https://ex.com/old", "In the news …",
                 published="2026-01-28", at="2026-01-28T16:48:27+00:00")
    undated = Result("NVDA forecast", "https://ex.com/undated", "")
    late = Result("Nvidia slides after chip probe", "https://ex.com/late", "",
                  published="2026-12-02", at="2026-12-02T23:10:00+00:00")
    kept = chat_web.for_the_day([old, undated], asked, since)
    assert [r.url for r in kept] == ["https://ex.com/old", "https://ex.com/undated"]
    assert chat_web.none_explains(kept, asked)
    out = augment(asked, kept, why=True)
    assert out.endswith(chat_web.NONE_FOR_THE_MOVE)
    # One page out after the close can say; a pasted one is the reader's own.
    assert not chat_web.none_explains(
        chat_web.for_the_day([old, late], asked, since), asked)
    pasted = asked + " https://ex.com/old"
    assert not chat_web.none_explains(
        chat_web.for_the_day([old], pasted, since), pasted)
    # Not a move question: nothing to say.
    assert not chat_web.none_explains([old], "¿Qué guía dio NVDA?")
    assert augment("¿Qué guía dio NVDA?", [old]).endswith("In the news …")


def test_the_move_s_own_close_decides_which_pages_explain_it(monkeypatch):
    """A premarket move runs from the last close: that session's pages were
    already in the price (live repro 2026-12-03, the 12-02 movers pages given
    as the next morning's cause), news out after the close is the likely
    cause. With the quote still on that session, its pages are the cause."""
    from datetime import date

    from stocks.chat import clock

    monkeypatch.setattr(clock, "today", lambda: date(2026, 12, 3))
    hits = [
        Result("Nvidia slides as investors de-risk", "https://ex.com/day", "s",
               published="2026-12-02", at="2026-12-02T14:30:00+00:00"),
        Result("Market movers", "https://ex.com/notime", "s", published="2026-12-02"),
        Result("Nvidia falls late on chip curbs report", "https://ex.com/late", "s",
               published="2026-12-02", at="2026-12-02T23:10:00+00:00"),
        Result("Nvidia drops premarket", "https://ex.com/today", "s",
               published="2026-12-03"),
        Result("Monday's session", "https://ex.com/mon", "s", published="2026-12-01",
               at="2026-12-01T22:00:00+00:00"),
    ]
    asked = "¿Por qué baja hoy NVDA? https://ex.com/notime"
    premarket = chat_web.for_the_day(hits, asked, "2026-12-02T16:00:00-05:00")
    assert [r.url for r in premarket] == [
        "https://ex.com/notime", "https://ex.com/late", "https://ex.com/today"]
    assert premarket[1].dated == ("published 2026-12-02 23:10 UTC, after the "
                                  "2026-12-02 close the move on screen runs from")
    stale = chat_web.for_the_day(hits, "¿Por qué baja hoy NVDA?",
                                 "2026-12-01T16:00:00-05:00")
    assert [r.url for r in stale] == [h.url for h in hits]


# ------------------------------------------- the central banks' calendars


def _ddgs(monkeypatch, hits=(), boom=False):
    """DuckDuckGo answering `hits` to everything, or refusing."""
    import ddgs

    class Fake:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def text(self, q, max_results=0):
            if boom:
                raise RuntimeError("202 Ratelimit")
            return list(hits)

    chat_web._SEARCHED.clear()
    monkeypatch.setattr(ddgs, "DDGS", Fake)
    monkeypatch.setattr(chat_web, "available", lambda: True)


def _on(monkeypatch, day: str) -> None:
    from datetime import date

    from stocks.chat import clock

    monkeypatch.setattr(clock, "today", lambda: date.fromisoformat(day))


@pytest.mark.parametrize("query", [
    "Federal Reserve meeting calendar 2026 next meeting date",
    "Fed meeting schedule 2026",
    "Cuándo es la próxima reunión de la Fed 2026",
    "prossima riunione Fed",
])
def test_the_fed_s_next_meeting_is_known_with_the_search_down(monkeypatch, query):
    # Prod eval 2026-12-29: three throttled searches, and the reader was told
    # to look the date up while the app's own calendar held it.
    _ddgs(monkeypatch, boom=True)
    _on(monkeypatch, "2026-12-29")
    (hit,) = chat_web.search([query], read_limit=0)
    assert hit.url.startswith("https://www.federalreserve.gov/")
    assert "next decision: 2027-01-27" in hit.body
    assert "last decision: 2026-12-09" in hit.body
    assert "background" not in hit.dated


def test_the_ecb_has_its_own_calendar(monkeypatch):
    _ddgs(monkeypatch)
    _on(monkeypatch, "2026-12-29")
    (hit,) = chat_web.search(["próxima reunión del BCE"], read_limit=0)
    assert "ecb.europa.eu" in hit.url and "2027-02-04" in hit.body


def test_the_calendar_leads_the_pages_and_is_never_fetched(monkeypatch):
    _ddgs(monkeypatch, [{"title": f"Fed meeting {i}", "href": f"https://n.com/a/{i}",
                         "body": "fed"} for i in range(8)])
    _on(monkeypatch, "2026-12-29")
    opened = []
    monkeypatch.setattr(chat_web, "read_page",
                        lambda url, *a, **k: opened.append(url) or "")
    got = chat_web.search(["next Fed meeting"])
    assert "federalreserve.gov" in got[0].url
    assert len(got) == chat_web.MAX_RESULTS
    assert opened and not any("federalreserve.gov" in u for u in opened)


@pytest.mark.parametrize("query", [
    "Fed rate cut effect on tech stocks",   # not a date
    "next FedEx earnings date",             # not the Fed
    "NVDA next earnings date",
    "BCE dividend date 2026",               # the Canadian telecom
    "BCE dividend calendar 2026",
    "when did the Fed last cut rates",      # a change, not a meeting
])
def test_other_searches_get_no_calendar(monkeypatch, query):
    _ddgs(monkeypatch)
    assert chat_web.search([query], read_limit=0) == []


def test_past_the_calendar_s_end_nothing_is_said(monkeypatch):
    _ddgs(monkeypatch)
    _on(monkeypatch, "2031-01-01")
    assert chat_web.search(["next Fed meeting"], read_limit=0) == []


def test_the_calendar_is_not_a_cause_for_the_day_s_move(monkeypatch):
    _ddgs(monkeypatch)
    _on(monkeypatch, "2026-12-29")
    hits = chat_web.search(["next Fed meeting"], read_limit=0)
    assert hits
    assert chat_web.for_the_day(hits, "¿Por qué ha bajado NVDA hoy?") == []


# ------------------------------------------------ words that name nothing


def test_a_page_sharing_only_small_words_is_dropped():
    # Prod eval 2026-12-29: "Quality against price this one", about ADBE, was
    # answered with two Dragon Ball pages among its sources.
    query = "ADBE Quality against price this one 2026"
    stray = Result("Dragon Ball - Wikipedia",
                   "https://en.wikipedia.org/wiki/Dragon_Ball",
                   "One of the best known series, Goku fights against Vegeta.")
    adobe = Result("Adobe (ADBE) Analyst Ratings",
                   "https://stockanalysis.com/stocks/adbe/ratings/", "Ratings")
    assert chat_web.relevant([stray, adobe], [query]) == [adobe]


def test_a_spanish_follow_up_s_small_words_are_not_its_subject():
    stray = Result("Todo sobre este juego", "https://j.com/a/1", "Una guía para esto")
    assert chat_web.relevant([stray], ["ADBE calidad para esta sobre una"]) == []
