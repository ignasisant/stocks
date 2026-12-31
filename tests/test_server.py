"""The routing in front of the app.

`/` is shared: the landing for a visitor who has neither a query parameter nor
the app cookie, the app for everyone else. That rule is the whole design (see
`stocks.web.server`), and it is the one thing here that could go wrong in a way
nobody notices — a leak in either direction either hides the app from returning
users or hides the pitch from Google.

The app shell is a stand-in document on disk: what these tests are about is
which requests reach it at all, and what the response carries when they do.
"""

import asyncio
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from stocks import session
from stocks.web import csp, landing_static, seo, server
from tests.patching import patch_loaders

STUB = "APP-SHELL"


@pytest.fixture(autouse=True)
def shell(tmp_path, monkeypatch):
    """A built shell on disk: markers to fill, and a line to recognise it by."""
    build = tmp_path / "app"
    build.mkdir()
    (build / "index.html").write_text(
        f"<html><head><!--AG-TOKENS--><!--AG-FONTS--></head><body>{STUB}</body></html>"
    )
    (build / "app.js").write_text("console.log(1)")
    monkeypatch.setattr(server, "_APP_BUILD", build)
    server._app_document.cache_clear()
    server._manifest.cache_clear()
    yield build
    server._app_document.cache_clear()
    server._manifest.cache_clear()


def served(*middleware: type) -> Starlette:
    """server.py's routes behind `middleware`."""
    return Starlette(routes=server.routes, middleware=[Middleware(m) for m in middleware])


@pytest.fixture
def client(monkeypatch):
    """server.py's routes and gate."""
    landing_static.document.cache_clear()
    server._gzipped.cache_clear()
    # No secrets file in the test environment; make the override explicit so a
    # developer's own [app] public_url cannot change the expected URLs.
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "")
    app = served(server.SecurityHeaders, server.LandingGate)
    return TestClient(app, base_url="https://mybrainstock.example")


# ------------------------------------------------------------------ the gate


@pytest.fixture
def member(client, monkeypatch):
    """A browser the gate reads as signed in: the app answers, not the landing."""
    monkeypatch.setattr(session, "signed_in_email", lambda cookies: "a@example.com")
    return client


def test_a_first_visit_gets_the_landing(client):
    r = client.get("/")
    assert r.status_code == 200
    assert 'property="og:title"' in r.text
    assert STUB not in r.text


def test_a_crawler_gets_the_landing(client):
    """Crawlers send no cookies, so they always see the page a visitor sees."""
    r = client.get("/", headers={"User-Agent": "Googlebot/2.1"})
    assert 'rel="canonical"' in r.text


def test_the_guest_button_is_gone_and_no_door_opens_the_app_without_an_account(client):
    """Login is required: `?guest=1`, a shared link and a stale guest cookie all
    get the landing, and nothing is remembered."""
    doors = ("?guest=1", "?share=abc", "?guest=1&share=abc", "?ticker=AAPL&src=share")
    for query in doors:
        r = client.get("/" + query)
        assert 'property="og:title"' in r.text and STUB not in r.text, query
        assert "set-cookie" not in r.headers, query
        assert session.GUEST_COOKIE not in client.cookies
    client.cookies.set(session.GUEST_COOKIE, "1")
    assert STUB not in client.get("/").text
    r = client.get("/portfolio", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/?to=%2Fportfolio"


def test_without_an_account_or_the_button_every_app_page_is_the_landing(client):
    assert 'property="og:title"' in client.get("/?ticker=AAPL").text
    r = client.get(
        "/portfolio?utm_source=rankia&tab=fees&lang=es", follow_redirects=False
    )
    assert r.status_code == 302
    # The page rides along (`to`) so the sign-in ends on it; the language and
    # the campaign stay outside it, where the landing reads them.
    assert r.headers["location"] == (
        "/es/?utm_source=rankia&to=%2Fportfolio%3Ftab%3Dfees"
    )
    assert r.headers["cache-control"] == "no-store"


def test_an_account_skips_the_landing(client, monkeypatch):
    monkeypatch.setattr(session, "signed_in_email", lambda cookies: "a@example.com")
    assert STUB in client.get("/").text
    assert STUB in client.get("/portfolio").text
    assert session.GUEST_COOKIE not in client.cookies


def test_the_landing_can_still_be_asked_for(member):
    assert 'property="og:title"' in member.get("/?landing=1").text


def test_the_retired_cookies_no_longer_open_the_app_and_are_cleared(member):
    member.cookies.set("ts_app", "1")
    member.cookies.set(session.GUEST_COOKIE, "1")
    cleared = member.get("/").headers.get_list("set-cookie")
    assert any(c.startswith('ts_app=""') for c in cleared)
    assert any(c.startswith(f'{session.GUEST_COOKIE}=""') for c in cleared)


def test_a_stale_guest_cookie_alone_gets_the_landing(client):
    client.cookies.set("ts_app", "1")
    assert 'property="og:title"' in client.get("/").text
    client.cookies.set(session.GUEST_COOKIE, "1")
    assert 'property="og:title"' in client.get("/").text


def test_a_post_to_the_root_is_never_the_landing(client):
    assert 'property="og:title"' not in client.post("/").text


# --------------------------------------------------------------- index policy


def test_the_app_is_marked_noindex(member):
    """A JavaScript shell over somebody's positions has no business ranking."""
    for path in ("/portfolio", "/"):
        assert member.get(path).headers["x-robots-tag"] == "noindex, nofollow"


@pytest.mark.parametrize(
    "path", ["/", "/es/", "/en-es/", "/es-us/", "/robots.txt", "/sitemap.xml",
             "/llms.txt", "/favicon.ico"]
)
def test_the_marketing_pages_are_indexable(client, path):
    assert "x-robots-tag" not in client.get(path).headers


def test_the_root_answers_for_its_icon_and_its_llms_txt(client):
    icon = client.get("/favicon.ico")
    assert icon.status_code == 200
    assert icon.headers["content-type"] == "image/x-icon"
    assert icon.content[:4] == b"\x00\x00\x01\x00", "an ICO file"
    llms = client.get("/llms.txt")
    assert llms.status_code == 200
    assert llms.headers["content-type"].startswith("text/markdown")
    assert llms.text.startswith("# MyBrainStock")
    assert "/guides/" in llms.text


def test_only_the_root_is_revalidated_the_other_variants_are_cacheable(client):
    """`/` alone answers two documents on a cookie; the rest have own URLs."""
    en = client.get("/")
    assert en.headers["cache-control"] == "no-cache"
    assert "Cookie" in en.headers["vary"]
    for path in ("/es/", "/en-es/", "/es-us/"):
        r = client.get(path)
        assert r.headers["cache-control"] == "public, max-age=300"
        assert "Cookie" not in r.headers["vary"]


def test_a_return_visit_to_the_root_is_answered_without_the_page(client):
    """PERF-10: `/` is revalidated on every visit (no-cache) but carried no
    validator, so each one downloaded the whole ~90 KB page again."""
    first = client.get("/")
    tag = first.headers.get("etag")
    assert tag, "the landing names its version"
    again = client.get("/", headers={"If-None-Match": tag})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["etag"] == tag
    assert again.headers["cache-control"] == "no-cache"
    assert client.get("/", headers={"If-None-Match": 'W/"stale"'}).status_code == 200
    assert client.get("/es/").headers["etag"] != tag


# ------------------------------------------------------------------- spanish


def test_the_spanish_page_is_served_in_spanish(client):
    r = client.get("/es/")
    assert r.status_code == 200
    assert 'lang="es"' in r.text
    assert "Un asistente de IA que" in r.text  # the rest sits in a gradient span


@pytest.mark.parametrize("path", ["/es", "/en-es", "/es-us"])
def test_an_unslashed_landing_url_redirects_once_and_permanently(client, path):
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == f"{path}/"


# ------------------------------------------------- language x tax jurisdiction
# Four pages: the pitch is one country's case, and language and tax residence
# are independent (an English reader who files in Spain, a Spanish reader who
# files in the US).


def test_the_english_root_argues_the_us_rules(client):
    r = client.get("/")
    assert 'lang="en"' in r.text
    assert "IRS" in r.text and "Modelo 720" not in r.text


def test_the_english_spain_page_argues_the_spanish_rules(client):
    r = client.get("/en-es/")
    assert r.status_code == 200
    assert 'lang="en"' in r.text
    assert "Modelo 720" in r.text and "IRC 1091" not in r.text
    assert 'rel="canonical" href="https://mybrainstock.example/en-es/"' in r.text


def test_the_spanish_us_page_argues_the_us_rules(client):
    r = client.get("/es-us/")
    assert r.status_code == 200
    assert 'lang="es"' in r.text
    assert "IRC 1091" in r.text and "Modelo 720" not in r.text
    assert 'rel="canonical" href="https://mybrainstock.example/es-us/"' in r.text


def test_the_cross_variants_pair_with_their_own_language_alternate(client):
    """hreflang pairs translations, never two different countries' arguments."""
    r = client.get("/en-es/")
    assert 'hreflang="es" href="https://mybrainstock.example/es/"' in r.text
    assert 'hreflang="en" href="https://mybrainstock.example/en-es/"' in r.text


# --------------------------------------------------------- robots and sitemap


def test_robots_is_generated_for_the_host_that_answered(client):
    r = client.get("/robots.txt", headers={"X-Forwarded-Host": "mybrainstock.dev"})
    assert r.headers["content-type"].startswith("text/plain")
    assert "Sitemap: https://mybrainstock.dev/sitemap.xml" in r.text


def test_the_forwarded_scheme_wins_over_the_socket(client):
    """Cloud Run terminates TLS; the container itself sees plain HTTP."""
    r = client.get(
        "/robots.txt",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "mybrainstock.dev"},
    )
    assert "https://mybrainstock.dev" in r.text


def test_a_spoofed_host_cannot_get_into_the_canonical_url(client):
    r = client.get("/", headers={"X-Forwarded-Host": "evil.example/../x"})
    assert "evil.example" not in r.text


def test_the_sitemap_is_xml_with_both_pages(client):
    r = client.get("/sitemap.xml")
    assert r.headers["content-type"].startswith("application/xml")
    assert "<loc>https://mybrainstock.example/</loc>" in r.text
    assert "<loc>https://mybrainstock.example/es/</loc>" in r.text
    assert "<lastmod>" in r.text


# -------------------------------------------------------------------- assets


def test_the_brand_mark_is_served(client):
    r = client.get("/lp/mybrainstock-icon.svg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/svg")
    assert "max-age" in r.headers["cache-control"]


def test_the_share_card_is_served(client):
    r = client.get("/lp/og.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"


def test_the_walkthrough_seeks_without_refetching(client, tmp_path, monkeypatch):
    """A player asks for byte ranges; a 200 with the whole file breaks seeking
    in Safari and re-downloads the video on every scrub elsewhere."""
    (tmp_path / "intro.mp4").write_bytes(bytes(4096))
    monkeypatch.setattr(server, "_ASSETS", tmp_path)
    r = client.get("/lp/intro.mp4", headers={"Range": "bytes=0-1023"})
    assert r.status_code == 206
    assert r.headers["content-type"] == "video/mp4"
    assert r.headers["content-range"] == "bytes 0-1023/4096"
    assert len(r.content) == 1024


def test_the_app_installs_to_a_home_screen(client):
    """The landing and the app both carry the manifest and its icons."""
    import json

    r = client.get("/lp/manifest.webmanifest")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/manifest+json")
    manifest = json.loads(r.text)
    assert manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        assert client.get(icon["src"]).status_code == 200, icon["src"]
    assert any(i.get("purpose") == "maskable" for i in manifest["icons"])
    # A long press on the icon: each shortcut named in the browser's language
    # (never the catalog key) and drawn.
    for lang, names in {
        "es-ES,es;q=0.9": ["Buscar un valor", "Cartera", "Asistente"],
        "en-GB": ["Search a ticker", "Portfolio", "Assistant"],
    }.items():
        r = client.get("/lp/manifest.webmanifest", headers={"Accept-Language": lang})
        assert [s["name"] for s in r.json()["shortcuts"]] == names
        assert "accept-language" in r.headers["vary"].lower()
    for shortcut in manifest["shortcuts"]:
        assert client.get(shortcut["icons"][0]["src"]).status_code == 200
    # An installed app has its own cookie jar: without an account it opens on
    # the landing like any other first visit.
    assert 'property="og:title"' in client.get(manifest["start_url"]).text
    for page in ("/portfolio", "/"):
        client.cookies.clear()
        body = client.get(page if page != "/" else "/?landing=1").text
        assert 'rel="manifest"' in body and 'rel="apple-touch-icon"' in body
        # Without it a shortcut made outside the manifest plates the bare SVG on white.
        assert 'href="/lp/icon-192.png"' in body


@pytest.mark.parametrize("name", ["..%2fapp.py", "%2e%2e/app.py", "nope.svg"])
def test_the_asset_mount_serves_nothing_outside_itself(client, name):
    assert client.get(f"/lp/{name}").status_code == 404


@pytest.mark.parametrize("name", ["../app.py", "../../../etc/passwd", "sub/../../x"])
def test_the_asset_handler_refuses_to_escape_its_directory(name):
    """Checked against the handler directly: an HTTP client normalises `..`
    out of the path before it is ever sent, so the client cannot express this."""

    class _Req:
        path_params = {"path": name}

    assert asyncio.run(server.asset(_Req())).status_code == 404


# ---------------------------------------------------------------- compression


def test_the_document_is_compressed_when_the_client_takes_it(client):
    plain = client.get("/", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers

    # TestClient transparently decodes, so the check is on the header and on
    # the fact that the decoded body is the same page.
    gzipped = client.get("/", headers={"Accept-Encoding": "gzip"})
    assert gzipped.headers["content-encoding"] == "gzip"
    assert gzipped.text == plain.text
    assert "Accept-Encoding" in gzipped.headers["vary"]


@pytest.mark.parametrize(
    ("path", "target"),
    [("//", "/"), ("//es/", "/es/"), ("/es//", "/es/"),
     ("//guides//fifo-calculator", "/guides/fifo-calculator"),
     ("///evil.example/x", "/evil.example/x")],
)
def test_doubled_slashes_redirect_once_to_the_single_slash_path(client, path, target):
    """`//` served the page with 200: a second URL for every page. The target
    is always root-relative — a Location of `//host/...` would be a jump to
    another site. (Absolute URLs: httpx reads a leading `//` as a host.)"""
    r = client.get(f"https://mybrainstock.example{path}?a=1", follow_redirects=False)
    assert r.status_code == 301, path
    assert r.headers["location"] == target + "?a=1"


def test_a_doubled_slash_on_a_stray_host_moves_in_one_hop(pinned_client):
    r = pinned_client.get("https://alias.run.app//es/", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "https://mybrainstock.example/es/"


# --------------------------------------------------------- one canonical host


@pytest.fixture
def pinned_client(monkeypatch):
    """The same app, with `[app] public_url` pinned to one origin."""
    landing_static.document.cache_clear()
    server._gzipped.cache_clear()
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "https://mybrainstock.example")
    return TestClient(served(server.LandingGate), base_url="https://alias.run.app")


def test_a_stray_hostname_is_redirected_to_the_canonical_one(pinned_client):
    r = pinned_client.get("/es/", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "https://mybrainstock.example/es/"


def test_the_redirect_keeps_the_query_string(pinned_client):
    r = pinned_client.get("/ticker?ticker=AAPL", follow_redirects=False)
    assert r.headers["location"] == "https://mybrainstock.example/ticker?ticker=AAPL"


def test_the_health_probes_answer_on_any_host(pinned_client):
    # A canary is reachable only at its tagged hostname, so a redirect to the
    # canonical host would smoke the revision already serving and report its
    # revision name — which is exactly how a healthy candidate gets rejected.
    for path in ("/livez", "/healthz", "/status"):
        r = pinned_client.get(path, follow_redirects=False)
        assert r.status_code == 200, path
        assert r.json()["status"] == "ok"


def test_the_canonical_host_itself_is_served_not_redirected(monkeypatch):
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "https://mybrainstock.example")
    client = TestClient(served(server.LandingGate), base_url="https://mybrainstock.example")
    assert client.get("/es/", follow_redirects=False).status_code == 200


def test_an_installed_app_on_the_old_host_is_told_how_to_move(pinned_client):
    # The manifest's start_url: an installed app cannot follow a 301 to a new
    # origin, so it gets a page that drops its push subscription and worker.
    r = pinned_client.get(
        "/?installed=1", headers={"Accept-Language": "es-ES"}, follow_redirects=False
    )
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert "noindex" in r.headers["x-robots-tag"]
    assert 'href="https://mybrainstock.example/"' in r.text
    assert "MyBrainStock tiene nueva dirección" in r.text
    assert '<span class="host">mybrainstock.example</span>' in r.text
    assert "/api/v1/push/unsubscribe" in r.text
    assert "unregister()" in r.text
    # Its one inline script and style are allowed by hash, nothing else.
    policy = r.headers["content-security-policy"]
    assert "'unsafe-inline'" not in policy and "'sha256-" in policy


def test_a_browser_on_the_old_host_still_gets_the_plain_redirect(pinned_client):
    for path in ("/", "/portfolio?installed=1"):
        r = pinned_client.get(path, follow_redirects=False)
        assert r.status_code == 301, path


def test_an_installed_app_on_the_canonical_host_opens_as_usual(monkeypatch):
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "https://mybrainstock.example")
    client = TestClient(served(server.LandingGate), base_url="https://mybrainstock.example")
    r = client.get("/?installed=1", follow_redirects=False)
    assert "nueva dirección" not in r.text and "new address" not in r.text


def test_without_a_public_url_every_host_is_served_as_is(client):
    assert client.get("/es/", follow_redirects=False).status_code == 200


# ------------------------------------------------------------- real not-founds


def test_an_unknown_path_is_a_404_not_the_app_shell(client):
    r = client.get("/no-such-page")
    assert r.status_code == 404
    assert STUB not in r.text
    assert r.headers["X-Robots-Tag"] == "noindex"


@pytest.mark.parametrize(
    "path",
    [
        "/portfolio",
        "/ticker",
        "/sector",
        "/earnings",
        "/profile",
        "/import_transactions",
        "/import",
        "/home",
        "/bank",
    ],
)
def test_everything_that_is_really_served_survives_the_gate(client, path):
    assert client.get(path).status_code == 200


def test_a_trailing_slash_on_a_real_page_is_not_a_404(client):
    assert client.get("/portfolio/").status_code == 200


def test_the_page_list_comes_from_the_navigation_table():
    # A page added to the shell must not need a second edit here to be
    # reachable — that drift is exactly what would 404 a live page.
    from stocks.web import seo

    assert "/portfolio" in seo.app_page_paths()
    assert all(server._is_known_path(p) for p in seo.app_page_paths())


@pytest.mark.parametrize(
    "path", [session.LOGIN_PATH, session.LOGOUT_PATH, session.CALLBACK_PATH]
)
def test_our_auth_routes_answer(client, path):
    """A 302 from our own handler, not a 404 from the gate and not the shell:
    the redirect URI registered with Google points here."""
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 302


def test_the_unsubscribe_link_passes_the_gate(client):
    """The weekly email's link lands on its own page, never the gate's 404:
    a broken stop link is a spam complaint."""
    r = client.get("/email/unsubscribe?t=not-a-token")
    assert r.status_code == 400
    assert "<form" not in r.text


def test_the_signin_parameter_bounces_into_the_apps_own_sign_in(client):
    """The landing's CTA. It is answered here, because this is the layer that
    can return a 302."""
    r = client.get("/?signin=1", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith(session.LOGIN_PATH)


def test_the_signin_parameter_is_ignored_once_signed_in(client, monkeypatch):
    """The parameter survives the round trip; acting on it twice would loop."""
    monkeypatch.setattr(server.session, "signed_in_email", lambda cookies: "a@b.com")
    assert STUB in client.get("/?signin=1").text


def test_the_signin_parameter_keeps_the_language_it_was_pressed_in(client):
    r = client.get("/?signin=1&lang=es", follow_redirects=False)
    assert "lang%3Des" in r.headers["location"]


def test_a_shared_answer_survives_the_sign_in_it_asked_for(client):
    """Sent a shared answer while signed out: the landing's CTA carries its id
    (`landing.source_script`), and `next` brings the reader back to it."""
    r = client.get("/?signin=1&share=AbCdEfGh123&src=share", follow_redirects=False)
    nxt = parse_qs(urlparse(r.headers["location"]).query)["next"][0]
    assert parse_qs(urlparse(nxt).query) == {"share": ["AbCdEfGh123"], "src": ["share"]}

    r = client.get("/?signin=1&share=../etc", follow_redirects=False)
    assert "share" not in parse_qs(urlparse(r.headers["location"]).query)["next"][0]


def _next_of(response) -> str:
    """Where the sign-in that `response` starts sends the browser back to,
    as the callback will read it (`oidc._safe_next`, `clean_target`)."""
    from stocks.web import attribution, oidc

    assert response.status_code == 302
    nxt = parse_qs(urlparse(response.headers["location"]).query)["next"][0]
    return attribution.clean_target(oidc._safe_next(nxt))


@pytest.mark.parametrize("symbol", ["NVDA", "^GSPC", "EURUSD=X", "BRK-B", "SAN.MC"])
def test_a_page_asked_for_signed_out_is_where_the_sign_in_ends(client, symbol):
    """A shared `/ticker?ticker=…` link, opened signed out: the landing, then
    Google, then that ticker — not Home. The page rides the landing's URL as
    `to`, the CTA script forwards it, and `next` is built on it."""
    page = f"/ticker?{urlencode({'ticker': symbol})}"
    r = client.get(f"{page}&src=share&lang=es", follow_redirects=False)
    assert r.status_code == 302
    landed = parse_qs(urlparse(r.headers["location"]).query)
    assert landed == {"src": ["share"], "to": [page]}
    assert urlparse(r.headers["location"]).path == "/es/"

    r = client.get(
        f"/?signin=1&lang=es&src=share&{urlencode({'to': page})}",
        follow_redirects=False,
    )
    assert _next_of(r) == f"{page}&lang=es"
    nxt = parse_qs(urlparse(r.headers["location"]).query)["next"][0]
    assert parse_qs(urlparse(nxt).query)["src"] == ["share"], "still attributed"


@pytest.mark.parametrize(
    "to",
    [
        "//evil.example/ticker",
        "/\\evil.example",
        "https://evil.example/ticker",
        "/api/v1/me",
        "/oauth2callback",
        "/",
        "/" + "x" * 600,
    ],
)
def test_no_page_outside_the_app_survives_as_a_sign_in_target(client, to):
    r = client.get(f"/?signin=1&{urlencode({'to': to})}", follow_redirects=False)
    assert _next_of(r) == "/"


def test_a_page_in_the_landing_url_opens_for_an_account(member):
    """The landing's address, `/?to=…`, is what a signed-out reader copies and
    passes on: for whoever has an account it is the page, not Home."""
    r = member.get("/?to=%2Fticker%3Fticker%3DNVDA", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/ticker?ticker=NVDA"
    # Never somewhere else, and nothing in the way of the shell otherwise.
    assert STUB in member.get("/?to=%2F%2Fevil.example").text


def test_a_ticker_link_opened_signed_out_still_unfurls_as_its_ticker(
    client, monkeypatch
):
    """Preview bots are never signed in, so since the app went account-only a
    pasted ticker link unfurled as the pitch. The landing it lands on now
    carries the ticker's card in place of its own — one of each tag, since a
    crawler reads the first."""
    monkeypatch.setattr(
        "stocks.data.profiles.known",
        lambda symbol: {"name": "NVIDIA"} if symbol == "NVDA" else None,
    )
    r = client.get(
        "/ticker?ticker=nvda&src=share",
        headers={"User-Agent": "WhatsApp/2.23", "Accept-Encoding": "gzip"},
    )
    text = r.text
    assert STUB not in text, "still the landing"
    assert text.count('property="og:title"') == 1
    assert 'property="og:title" content="NVDA · NVIDIA · MyBrainStock"' in text
    assert text.count("<title>") == 1 and "<title>NVDA · NVIDIA · MyBrainStock" in text
    assert text.count('name="twitter:title"') == 1
    assert text.count('name="description"') == 1
    # Built per request, so not from the variant caches, and so not gzipped.
    assert "content-encoding" not in r.headers

    plain = client.get("/").text
    assert server._with_head(plain, "x", "") != plain
    assert client.get("/").text == plain, "the shared document is untouched"
    # A page that is not a ticker, or a symbol that is not one, keeps the
    # landing's own card, and nothing of the query is written out.
    for to in ("/portfolio", "/ticker?ticker=%3Cscript%3E"):
        other = client.get(f"/?{urlencode({'to': to})}").text
        assert 'property="og:title"' in other and "NVDA" not in other
        assert "&lt;script" not in other and "<script>alert" not in other


def test_the_oidc_callback_is_never_bounced_to_another_host(pinned_client):
    # Google sends the browser to the exact URI registered with it; finishing
    # that round trip on a different origin is how a login silently breaks.
    r = pinned_client.get("/oauth2callback?code=abc&state=xyz", follow_redirects=False)
    assert r.status_code != 301
    assert r.headers.get("location", "/").startswith("/")


# ------------------------------------------------------------------ liveness


@pytest.mark.parametrize("path", ["/livez", "/healthz"])
def test_liveness_answers_without_touching_the_app(client, path):
    # Two paths, one handler. /livez is the one monitoring probes: Google's
    # frontend answers /healthz itself on Cloud Run, so the route never runs
    # there — it stays for local runs and the Docker HEALTHCHECK.
    r = client.get(path)
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert r.headers["cache-control"] == "no-store"
    # An uptime probe has not "been to the app": no returning-visitor cookie,
    # or the checks themselves would flip what `/` serves to real monitors.
    assert "set-cookie" not in r.headers


def test_status_reports_revision_uptime_and_storage(client, monkeypatch):
    monkeypatch.setenv("K_REVISION", "topstocks-00042-abc")
    monkeypatch.setenv("STOCKS_COMMIT", "3ea8bbf0")
    r = client.get("/status")
    body = r.json()
    assert body["status"] == "ok"
    assert body["revision"] == "topstocks-00042-abc"
    # The deploy stamps the commit, so the answer to "what is prod running"
    # is served by the app itself rather than guessed from build times.
    assert body["commit"] == "3ea8bbf0"
    assert body["uptime_s"] >= 0
    assert body["storage"] is False  # no [storage] in the test env
    # Where memory stands, for an incident on a 1GiB instance: the process's
    # peak always reads; the /proc and cgroup figures are None off Linux.
    assert body["memory"]["peak_mb"] > 0
    assert {"rss_mb", "cgroup_mb", "limit_mb", "threads", "memo_mb"} <= set(
        body["memory"]
    )
    assert "set-cookie" not in r.headers


# --------------------------------------------------------------- legal pages


def test_the_legal_pages_are_served_in_both_languages(client):
    for doc in ("privacy", "terms"):
        en = client.get(f"/legal/{doc}")
        assert en.status_code == 200
        assert 'lang="en"' in en.text
        es = client.get(f"/legal/{doc}?lang=es")
        assert 'lang="es"' in es.text
        assert "set-cookie" not in en.headers


def test_the_terms_lead_with_the_investment_disclaimer(client):
    assert "not investment advice" in client.get("/legal/terms").text.lower()


def test_an_unknown_legal_doc_is_a_404(client):
    assert client.get("/legal/nonsense").status_code == 404


def test_the_landing_links_the_legal_pages(client):
    html = client.get("/").text
    assert 'href="/legal/privacy"' in html
    assert 'href="/legal/terms"' in html
    assert 'href="/legal/privacy?lang=es"' in client.get("/es/").text


# ------------------------------------------------------------------ guides


def test_the_guides_are_public_pages_in_both_languages(client):
    for path in ("/guides/", "/es/guias/", "/es/guias/declarar-revolut-renta",
                 "/guides/revolut-spain-tax-return"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "x-robots-tag" not in r.headers, path
        assert "set-cookie" not in r.headers, path
        assert "sha256-" in r.headers["content-security-policy"]


def test_the_guides_let_the_landing_faces_in(client):
    """The index, every lesson and the calculator wear the landing's brand
    and faces."""
    for path in ("/guides/", "/es/guias/", "/it/guide/",
                 "/es/guias/declarar-revolut-renta", "/guides/revolut-spain-tax-return",
                 "/it/guide/revolut-dichiarazione-redditi-spagna",
                 "/es/guias/calculadora-fifo", "/guides/fifo-calculator",
                 "/it/guide/calcolatore-fifo"):
        r = client.get(path)
        assert r.status_code == 200, path
        policy = r.headers["content-security-policy"]
        # The faces are this origin's own: their block is hashed, and no
        # font host is let in.
        assert "font-src 'self';" in policy, path
        assert "fonts.g" not in policy, path
        assert csp.source(seo.FONT_FACES_CSS) in policy, path
        assert 'src="/lp/mybrainstock-icon.svg"' in r.text, path
    assert client.get("/lp/mybrainstock-icon.svg").status_code == 200


def test_an_unknown_guide_is_a_404(client):
    assert client.get("/es/guias/no-existe").status_code == 404
    assert client.get("/guides/declarar-revolut-renta").status_code == 404


def test_the_sitemap_and_landing_lead_to_the_guides(client):
    assert "/es/guias/declarar-revolut-renta</loc>" in client.get("/sitemap.xml").text
    assert 'href="/guides/"' in client.get("/").text
    assert 'href="/es/guias/"' in client.get("/es/").text


# ---------------------------------------------------------- security headers


def test_every_response_carries_the_baseline_headers(client):
    for path in ("/", "/portfolio", "/legal/privacy", "/no-such-page"):
        h = client.get(path).headers
        assert h["x-content-type-options"] == "nosniff"
        assert h["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in h["content-security-policy"]
        assert h["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "camera=()" in h["permissions-policy"]


def test_no_other_site_keeps_a_handle_on_an_app_window(client):
    for path in ("/", "/portfolio", "/api/v1/me"):
        assert client.get(path).headers["cross-origin-opener-policy"] == "same-origin"


def test_the_pages_a_connector_opens_in_a_popup_can_still_report_back(client):
    # Claude, ChatGPT… open sign-in and consent in a popup and wait for it
    # to message its opener: COOP there would cut that line.
    for path in ("/auth/login", "/authorize", "/oauth/consent?req=x"):
        r = client.get(path, follow_redirects=False)
        assert "cross-origin-opener-policy" not in r.headers, path


def test_api_answers_are_not_loadable_from_another_site(client):
    assert client.get("/api/v1/me").headers[
        "cross-origin-resource-policy"] == "same-origin"
    assert "cross-origin-resource-policy" not in client.get("/").headers


def test_hsts_is_set_on_tls_and_not_on_local_http(client, monkeypatch):
    # The browsers' preload list (hstspreload.org) drops a domain whose header
    # loses any of these: a year at least, every subdomain, and the token.
    hsts = client.get("/").headers["strict-transport-security"]
    directives = {d.strip().split("=")[0].lower(): d for d in hsts.split(";")}
    assert int(directives["max-age"].split("=")[1]) >= 31536000
    assert {"includesubdomains", "preload"} <= directives.keys()

    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "")

    async def stub(request):
        return PlainTextResponse(STUB, media_type="text/html")

    plain = TestClient(
        Starlette(
            routes=[Route("/{path:path}", stub, methods=["GET"])],
            middleware=[Middleware(server.SecurityHeaders)],
        ),
        base_url="http://localhost:8501",
    )
    # Teaching a dev browser to refuse http://localhost would outlive the run.
    assert "strict-transport-security" not in plain.get("/").headers


# ------------------------------------------------------------------- the API mount

# The API is mounted inside this server (stocks.api at /api), which puts it
# behind the same gate as everything else. Three things about that gate could
# quietly break it, and none of them would show up in the API's own tests: the
# 404 for unknown paths, the canonical-host redirect, and the app cookie.


def test_the_api_is_reachable_through_the_gate(client):
    """`_is_known_path` 404s anything it does not recognise, and without the
    API prefix in it every call would be answered with a 404 page."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert STUB not in response.text, "the shell must not answer for the API"


def test_an_unknown_api_path_is_the_apis_own_404(client):
    """Not the marketing 404 page: an API client parses JSON, not HTML."""
    response = client.get("/api/v1/nothing-here")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_the_api_never_makes_a_guest(client):
    """A cron job is not a browser that pressed the guest button, and a
    Set-Cookie on its responses is state it never asked for."""
    response = client.get("/api/v1/health?guest=1")
    assert session.GUEST_COOKIE not in response.cookies


def test_the_api_is_kept_out_of_the_index(client):
    response = client.get("/api/v1/health")
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow"


def test_the_api_is_not_bounced_to_the_canonical_host(client, monkeypatch):
    """A cross-host 301 drops the Authorization header in several clients, and
    a canary answers about the container that took the request — which is the
    whole point of asking it."""
    monkeypatch.setattr(server, "public_origin", lambda: "https://mybrainstock.example")
    response = client.get("/api/v1/health", follow_redirects=False)
    assert response.status_code == 200


# --------------------------------------------------------------- the throttle
# One container answers everyone (--max-instances 1), so a burst from one
# client takes the app away from real users. What is tested here is that the
# limit counts the right things: a document and an API call are not the same
# unit of work, and metering them together makes an ordinary reader look like
# a flood.


@pytest.fixture
def metered(monkeypatch):
    """The gate with the throttle in front of it, and small budgets."""
    from stocks import ratelimit

    ratelimit._events.clear()
    monkeypatch.setattr(server, "CLIENT_MAX_DOCS", 3)
    monkeypatch.setattr(server, "API_MAX_REQUESTS", 8)
    monkeypatch.setattr(server, "GUEST_API_MAX_REQUESTS", 8)
    app = served(server.ClientThrottle, server.SecurityHeaders, server.LandingGate)
    yield TestClient(app, base_url="https://mybrainstock.example")
    ratelimit._events.clear()


def codes(client, path: str, n: int) -> list[int]:
    return [client.get(path).status_code for _ in range(n)]


def test_a_document_flood_is_stopped(metered):
    assert codes(metered, "/?app=1", 5)[-1] == 429


def test_one_screen_of_api_calls_is_not_a_flood(metered):
    """The React ticker page asks for bars, quote, calendar, position, KPIs,
    financials, valuation, moat, insiders, fund and peers separately: one page
    view is around twenty requests. On the document budget, three tickers in a
    minute would 429 a reader doing nothing unusual."""
    assert 429 not in codes(metered, "/api/v1/health", 5)


def test_the_api_has_a_ceiling_of_its_own(metered):
    """Its own budget, not no budget."""
    assert codes(metered, "/api/v1/health", 10)[-1] == 429


def test_the_string_catalog_rides_free(metered):
    """A shipped file like the bundle. Refused once, the shell drew every
    label as its dotted key — `common.data_unavailable` on a retry button."""
    assert 429 not in codes(metered, "/api/v1/i18n/es", 12)


def test_a_guest_gets_a_smaller_share_of_the_api(metered, monkeypatch):
    monkeypatch.setattr(server, "GUEST_API_MAX_REQUESTS", 4)
    assert codes(metered, "/api/v1/health", 5)[-1] == 429


def test_a_made_up_bearer_does_not_lift_the_guest_share(metered, monkeypatch):
    monkeypatch.setattr(server, "GUEST_API_MAX_REQUESTS", 4)
    forged = {"Authorization": "Bearer not-the-token"}
    got = [metered.get("/api/v1/health", headers=forged).status_code for _ in range(5)]
    assert got[-1] == 429


def test_a_signed_in_reader_is_not_on_the_guest_share(metered, monkeypatch):
    from stocks import session

    monkeypatch.setattr(server, "GUEST_API_MAX_REQUESTS", 4)
    monkeypatch.setattr(session, "signed_in_email", lambda cookies: "a@b.c")
    assert 429 not in codes(metered, "/api/v1/health", 6)


def test_the_two_budgets_cannot_lock_each_other_out(metered):
    """Separate keys, not just a bigger number: a burst of API calls must not
    take the app shell away, and a reload loop on the shell must not take the
    data with it."""
    assert codes(metered, "/api/v1/health", 10)[-1] == 429
    assert metered.get("/?app=1").status_code == 200


def test_a_throttled_api_call_answers_in_json_like_every_other_refusal(metered):
    """A caller that parses the API's 503 for an upstream rate limit should not
    have to special-case this one into a text body — `reason` is the field it
    already switches on."""
    codes(metered, "/api/v1/health", 10)
    response = metered.get("/api/v1/health")
    assert response.status_code == 429
    assert response.json()["reason"] == "throttled"
    assert response.json()["error"] == {
        "code": "rate_limited", "message": "too many requests from this client"}
    assert int(response.headers["Retry-After"]) >= 1


def test_a_throttled_document_still_answers_in_plain_text(metered):
    codes(metered, "/?app=1", 5)
    response = metered.get("/?app=1")
    assert response.status_code == 429
    assert "text/plain" in response.headers["content-type"]


def test_the_probes_an_uptime_monitor_hits_are_never_metered(metered):
    assert 429 not in codes(metered, "/livez", 20)


# ------------------------------------------------------------------- the shell
# One document for every page, so the client router owns the rest. Three things
# about that could quietly break it: the deep link, the old `/next` address,
# and the gate's 404 for paths it does not recognise.


def test_a_deep_link_gets_the_shell_rather_than_a_404(member):
    """/portfolio?tab=fees has to survive a reload, and the page it names is
    drawn in the browser — one document for every page is what does that."""
    for path in ("/", "/portfolio", "/portfolio?tab=fees", "/ticker?ticker=AAPL"):
        response = member.get(path)
        assert response.status_code == 200, path
        assert STUB in response.text, path


def test_the_old_next_address_is_redirected_home(client):
    """Linked from the what's-new card and Profile while it was being built,
    and the bank's registered return address: every one must still land."""
    for old, new in (
        ("/next", "/"),
        ("/next/", "/"),
        ("/next/portfolio?tab=fees", "/portfolio?tab=fees"),
        ("/next/bank?code=x&state=y", "/bank?code=x&state=y"),
    ):
        response = client.get(old, follow_redirects=False)
        assert response.status_code == 301, old
        assert response.headers["location"] == new, old


def test_the_old_app_address_lands_on_the_same_page_of_the_shell(client):
    """The Streamlit app answered at `/legacy` once the shell replaced it, and
    the what's-new card linked there: a bookmark must reach the page it named."""
    for old, new in (
        ("/legacy", "/"),
        ("/legacy/", "/"),
        ("/legacy/portfolio?tab=fees", "/portfolio?tab=fees"),
        ("/legacy/ticker?ticker=AAPL", "/ticker?ticker=AAPL"),
    ):
        response = client.get(old, follow_redirects=False)
        assert response.status_code == 301, old
        assert response.headers["location"] == new, old


def test_the_mirrored_logos_are_served_at_the_root(client, tmp_path, monkeypatch):
    """The API hands them out as `/app/static/logos/…`, absolute."""
    static = tmp_path / "static"
    (static / "logos").mkdir(parents=True)
    (static / "logos" / "AAPL.png").write_bytes(b"png")
    monkeypatch.setattr(server, "_STATIC", static)
    response = client.get("/app/static/logos/AAPL.png")
    assert response.status_code == 200
    assert response.content == b"png"
    assert client.get("/app/static/../../etc/passwd").status_code == 404


def test_the_shell_carries_the_design_tokens_inlined(member):
    """Inlined so the page paints in the right colours on its first frame, and
    so the charts read their palette from those custom properties rather than
    fetching a second copy."""
    body = member.get("/portfolio").text
    assert "<!--AG-TOKENS-->" not in body
    assert "--ag-" in body


def test_the_shell_document_is_never_cached(member):
    """It is a shell over somebody's book with their tokens inlined into it."""
    assert member.get("/portfolio").headers["cache-control"] == "no-store"


def test_the_bundle_is_served_and_cached_briefly(client):
    response = client.get("/next-assets/app.js")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=300"


def test_a_content_hashed_chunk_is_immutable_for_a_year(client, shell):
    """Vite renames a chunk whenever its content changes, so the name is the
    version: a browser may keep it as long as it likes."""
    (shell / "Home-B3ml_q7a.js").write_text("export {}")
    (shell / "index-Ck2h9Xw1.css").write_text("body{}")
    for name in ("Home-B3ml_q7a.js", "index-Ck2h9Xw1.css"):
        response = client.get(f"/next-assets/{name}")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_a_packed_sibling_goes_to_a_client_that_takes_it(client, shell):
    """The image build writes `chunk.js.gz` / `.br` beside each hashed chunk
    (`web/precompress.py`); a request gets the one its `Accept-Encoding` names,
    as the chunk's own type, and the plain file when it names neither."""
    import gzip

    (shell / "Home-B3ml_q7a.js").write_text("export {}")
    (shell / "Home-B3ml_q7a.js.gz").write_bytes(gzip.compress(b"export {}"))
    (shell / "Home-B3ml_q7a.js.br").write_bytes(b"not really brotli")
    url = "/next-assets/Home-B3ml_q7a.js"

    plain = client.get(url, headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.text == "export {}"
    assert plain.headers["vary"] == "Accept-Encoding"

    packed = client.get(url, headers={"Accept-Encoding": "gzip, deflate"})
    assert packed.headers["content-encoding"] == "gzip"
    assert packed.text == "export {}"  # unpacked by the client: the chunk's own bytes
    assert "javascript" in packed.headers["content-type"]
    assert packed.headers["cache-control"] == "public, max-age=31536000, immutable"

    # Brotli first when both are taken — raw here, the test client has no decoder.
    with client.stream("GET", url, headers={"Accept-Encoding": "gzip, br"}) as best:
        assert best.headers["content-encoding"] == "br"
        assert b"".join(best.iter_raw()) == b"not really brotli"

    refused = client.get(url, headers={"Accept-Encoding": "br;q=0, gzip;q=0"})
    assert "content-encoding" not in refused.headers and refused.text == "export {}"


def test_accept_encoding_is_read_with_its_refusals():
    assert server._accepted("gzip, deflate, BR") == {"gzip", "deflate", "br"}
    assert server._accepted("br;q=0, gzip;q=0.5, *;q=0.0") == {"gzip"}
    assert server._accepted("") == set()


def test_the_bundle_route_will_not_walk_out_of_its_directory(client):
    assert client.get("/next-assets/../../../etc/passwd").status_code == 404


def test_the_shell_is_kept_out_of_the_index(member):
    """Somebody's book behind a login has no business in a search index."""
    assert member.get("/portfolio").headers["X-Robots-Tag"] == "noindex, nofollow"


def test_the_bundle_is_not_metered(client):
    """Static files ride free, like the mirrored logos and the landing assets:
    a page view is one document and a dozen files, and counting the files
    makes an ordinary reader look like a flood."""
    assert server.APP_ASSETS in server._UNMETERED
    assert server.STATIC_PATH in server._UNMETERED


def test_the_document_carries_the_typefaces_and_the_icon(member):
    """Without them the CSS still names Instrument Sans and the browser paints
    system-ui — which looks like nothing being wrong. Same faces the landing
    declares, rather than a second list of them."""
    body = member.get("/portfolio").text
    assert "<!--AG-FONTS-->" not in body, "the marker was replaced"
    assert seo.font_links() in body
    assert 'rel="icon"' in body


def test_an_unbuilt_checkout_says_so(member, shell):
    (shell / "index.html").unlink()
    response = member.get("/portfolio")
    assert response.status_code == 503
    assert "npm run build" in response.text


def test_a_dev_run_draws_the_source_from_vite(member, shell, tmp_path, monkeypatch):
    """`dashboard --reload` names a Vite dev server: the document then loads the
    source from it, hot-reloaded, rather than the committed build that only
    `npm run build` changes — the build being stale is the whole point."""
    source = tmp_path / "index.html"
    source.write_text(
        "<html><head><!--AG-TOKENS--><!--AG-FONTS--></head><body>"
        '<script type="module" src="/src/main.tsx"></script></body></html>'
    )
    monkeypatch.setattr(server, "_APP_SOURCE", source)
    monkeypatch.setattr(server, "_VITE", "http://localhost:5301")
    response = member.get("/portfolio")
    assert response.status_code == 200
    body = response.text
    assert STUB not in body, "not the build"
    vite = "http://localhost:5301/next-assets/"
    assert f'src="{vite}src/main.tsx"' in body
    assert f'src="{vite}@vite/client"' in body
    # @vitejs/plugin-react refuses to run a module without its preamble.
    assert f'from "{vite}@react-refresh"' in body
    assert body.index("@react-refresh") < body.index("src/main.tsx")
    # Tokens, faces and icon are this server's to add either way.
    assert "--ag-" in body and seo.FONT_FACES_CSS in body
    assert response.headers["cache-control"] == "no-store"


def test_a_dev_run_needs_no_build(member, shell, tmp_path, monkeypatch):
    (shell / "index.html").unlink()
    source = tmp_path / "index.html"
    source.write_text('<html><head></head><body><script src="/src/main.tsx"></script>')
    monkeypatch.setattr(server, "_APP_SOURCE", source)
    monkeypatch.setattr(server, "_VITE", "http://localhost:5301")
    assert member.get("/portfolio").status_code == 200


def test_the_dev_document_reads_the_real_source_entry():
    """The rewrite keys on index.html's own `src="/src/` spelling: if the entry
    moves, a dev run would load nothing and blame nobody."""
    assert 'src="/src/main.tsx"' in server._APP_SOURCE.read_text()


def test_the_entry_point_is_a_plain_asgi_app():
    """What uvicorn loads as `stocks.web.server:app` (Dockerfile, `stocks
    dashboard`): one Starlette app in front of everything."""
    assert isinstance(server.app, Starlette)


def test_booting_the_server_provisions_the_guest_book():
    """Starlette does not run a mounted app's lifespan, so the API's boot work
    — the shared guest book — has to be run by the app in front of it. Without
    it every anonymous request read a ledger that did not exist, and 500'd."""
    from stocks import accounts

    assert not (accounts.GUEST_DIR / "portfolio.db").exists()
    with TestClient(server.app):
        assert (accounts.GUEST_DIR / "portfolio.db").is_file()
        assert (accounts.GUEST_DIR / "watchlist.yaml").is_file()


# --------------------------------------------------------------- MCP connector
# Claude reaches `/mcp` and the OAuth endpoints from Anthropic's servers, with
# no cookies and no patience for a landing page. The gate must pass them
# through untouched and the throttle must meter them as machines.


@pytest.mark.parametrize(
    "path",
    [
        "/mcp",
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
        "/authorize",
        "/token",
        "/register",
        "/revoke",
        "/oauth/consent",
    ],
)
def test_every_connector_path_is_known_to_the_gate(path):
    assert server._is_known_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "/mcp",
        "/.well-known/oauth-authorization-server",
        "/token",
        "/register",
    ],
)
def test_a_machine_endpoint_is_never_moved_to_the_canonical_host(pinned_client, path):
    """A client that discovered `/mcp` on one host follows the issuer it was
    given; a 301 to another host is a failed connection, not a redirect."""
    r = pinned_client.get(path, follow_redirects=False)
    assert r.status_code != 301


def test_the_connector_never_makes_a_guest(client):
    r = client.get("/.well-known/oauth-authorization-server?guest=1")
    assert session.GUEST_COOKIE not in r.cookies


@pytest.mark.parametrize(
    "path, kind",
    [
        ("/mcp", "mcp"),
        ("/token", "oauth"),
        ("/authorize", "oauth"),
        ("/.well-known/oauth-protected-resource/mcp", "oauth"),
        ("/api/v1/health", "api"),
        ("/portfolio", "http"),
    ],
)
def test_each_kind_of_caller_has_its_own_budget(path, kind):
    assert server._bucket(path)[0] == kind


def test_a_throttled_connector_call_answers_in_json(metered, monkeypatch):
    monkeypatch.setattr(server, "OAUTH_MAX_REQUESTS", 2)
    codes(metered, "/.well-known/oauth-authorization-server", 3)
    r = metered.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 429
    assert r.json()["reason"] == "throttled"


def test_the_connector_opens_with_the_server_and_again_on_reboot(monkeypatch):
    """Built per lifespan entry: the SDK's session manager runs once per
    instance, and this suite boots the server more than once."""
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "https://testserver")
    for _ in range(2):
        with TestClient(server.app, base_url="https://testserver") as c:
            r = c.get("/.well-known/oauth-authorization-server")
            assert r.status_code == 200
            assert r.json()["issuer"] == "https://testserver"
    with TestClient(server.app, base_url="https://testserver") as c:
        assert c.post("/mcp", json={}).status_code == 401


# ------------------------------------------------------------ ticker share card


def test_the_ticker_page_carries_a_link_preview_for_its_symbol(member, monkeypatch):
    """The one app page a reader pastes into a chat: its unfurl says which
    ticker, from the query string alone, with the name the profiles memo
    already holds — never a fetch on a document request."""
    monkeypatch.setattr(
        "stocks.data.profiles.known",
        lambda symbol: {"name": "NVIDIA"} if symbol == "NVDA" else None,
    )
    text = member.get("/ticker?ticker=nvda").text
    assert 'property="og:title" content="NVDA · NVIDIA · MyBrainStock"' in text
    assert (
        'property="og:url" '
        'content="https://mybrainstock.example/ticker?ticker=NVDA"' in text
    )
    assert STUB in text, "the shell itself is untouched"
    # A name the memo has never seen is still a card, of the symbol alone.
    assert (
        'property="og:title" content="AMD · MyBrainStock"'
        in member.get("/ticker?ticker=AMD").text
    )
    # In the language the browser asks for, as the client router will resolve.
    spanish = member.get(
        "/ticker?ticker=NVDA", headers={"Accept-Language": "es-ES,es;q=0.9,en;q=0.5"}
    ).text
    assert 'property="og:locale" content="es_ES"' in spanish


@pytest.mark.parametrize(
    "path", ["/portfolio", "/ticker", "/ticker?ticker=", "/ticker?ticker=%3Cscript%3E"]
)
def test_no_other_page_and_no_nonsense_symbol_gets_a_card(member, path):
    text = member.get(path).text
    assert "og:title" not in text
    # No inline script — so nothing of the query string was written out as
    # markup.
    assert "<script>" not in text and "&lt;script" not in text
    assert STUB in text


# ------------------------------------------------------------ the boot block

EMAIL = "reader@example.com"


@pytest.fixture
def account(monkeypatch, tmp_path):
    """An account on disk for EMAIL, and nothing that reaches the bucket."""
    import json

    from stocks import accounts

    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.prefs.write_text(json.dumps({"currency": "EUR", "language": "es"}))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    return paths


def boot_of(text: str) -> dict:
    """The JSON the document carries for the shell to start with."""
    import json
    import re

    found = re.search(
        r'<script type="application/json" id="ag-boot">(.*?)</script>', text
    )
    assert found, "no boot block"
    return json.loads(found.group(1))


def test_the_document_carries_a_guests_boot(member):
    r = member.get("/portfolio")
    boot = boot_of(r.text)
    assert boot["me"]["kind"] == "guest"
    assert boot["prefs"]["currency"]
    assert len(boot["i18n"]) == 12
    # The catalog the shell will ask for, started by the document.
    stamp = boot["i18n"]
    assert (
        f'<link rel="preload" as="fetch" crossorigin href="/api/v1/i18n/en?v={stamp}">'
        in r.text
    )
    assert r.headers["cache-control"] == "no-store"


def test_the_document_carries_the_sessions_own_boot(client, sign_in, account):
    sign_in(client, EMAIL)
    r = client.get("/portfolio")
    boot = boot_of(r.text)
    assert boot["me"]["kind"] == "session"
    assert boot["me"]["email"] == EMAIL
    assert boot["prefs"]["language"] == "es"
    # Their stored language, not the browser's.
    assert "/api/v1/i18n/es?v=" in r.text


def test_a_bearer_header_on_a_document_reads_as_a_guest(member, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "t0ken-t0ken-t0ken")
    r = member.get("/portfolio", headers={"Authorization": "Bearer t0ken-t0ken-t0ken"})
    assert boot_of(r.text)["me"]["kind"] == "guest"


@pytest.mark.parametrize(
    ("accept", "query", "lang"),
    [
        ("es-ES,es;q=0.9,en;q=0.5", "", "es"),
        ("ca-ES,ca;q=0.9", "", "es"),  # Catalan reads the Spanish catalog
        ("it-IT,it;q=0.9", "", "it"),
        ("fr-FR,fr;q=0.9", "", "en"),
        ("", "", "en"),
        ("en-GB", "?lang=es", "es"),  # the landing's call to action pins it
        ("en-GB", "?lang=xx", "en"),
    ],
)
def test_a_guests_catalog_follows_the_link_then_the_browser(member, accept, query, lang):
    r = member.get(f"/portfolio{query}", headers={"Accept-Language": accept})
    assert f'href="/api/v1/i18n/{lang}?v=' in r.text


def test_the_boot_block_cannot_end_itself_early():
    tag = server._boot_tag({"name": "</script><script>alert(1)</script> & <b>"})
    assert tag.count("<script") == 1 and tag.count("</script>") == 1
    assert "\\u003c/script\\u003e" in tag
    assert "\\u0026" in tag and "<b>" not in tag


def test_a_boot_that_fails_leaves_the_shell_to_fetch(member, monkeypatch):
    from stocks.api.routes import me as identity

    def broken(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(identity, "describe", broken)
    r = member.get("/portfolio")
    assert r.status_code == 200
    assert STUB in r.text
    assert "ag-boot" not in r.text and "/api/v1/i18n/" not in r.text


# --------------------------------------------------------------- the fonts


def test_the_fonts_do_not_block_the_first_paint(member):
    """No stylesheet request before the faces: they are declared inline and
    the first screen's two are fetched while the HTML still parses."""
    text = member.get("/portfolio").text
    assert '<link rel="stylesheet"' not in text
    assert text.count('rel="preload" as="font" type="font/woff2" crossorigin') == 2
    assert "fonts.g" not in text


def test_the_faces_are_served_here_and_cached_for_good(client):
    """A face's name carries its content hash, so it never changes under it."""
    for _, _, file, _ in seo.FONT_FACES:
        r = client.get(f"/lp/fonts/{file}")
        assert r.status_code == 200, file
        assert r.content[:4] == b"wOF2", file
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    # The brand mark keeps its name across releases, so it keeps the short lease.
    r = client.get("/lp/mybrainstock-icon.svg")
    assert r.headers["cache-control"] == "public, max-age=3600"


# ----------------------------------------------------- the page's own chunk


MANIFEST = {
    "index.html": {"file": "app-abc.js", "isEntry": True},
    "src/pages/portfolio/Portfolio.tsx": {
        "file": "Portfolio-p1.js",
        "imports": ["index.html", "_chart-c1.js"],
        "css": ["Portfolio-p1.css"],
    },
    "_chart-c1.js": {"file": "chart-c1.js"},
    "src/pages/import/Import.tsx": {"file": "Import-i1.js"},
    "src/pages/home/Home.tsx": {"file": "Home-h1.js"},
}


@pytest.fixture
def manifest(shell):
    import json

    (shell / ".vite").mkdir()
    (shell / ".vite" / "manifest.json").write_text(json.dumps(MANIFEST))
    server._manifest.cache_clear()
    return MANIFEST


def test_the_pages_chunk_is_preloaded_with_what_it_imports(member, manifest):
    text = member.get("/portfolio").text
    assert '<link rel="modulepreload" href="/next-assets/Portfolio-p1.js">' in text
    assert '<link rel="modulepreload" href="/next-assets/chart-c1.js">' in text
    assert '<link rel="preload" as="style" href="/next-assets/Portfolio-p1.css">' in text
    # The entry is the document's own module script, not a preload.
    assert "app-abc.js" not in text


def test_a_pages_alias_and_the_root_find_their_chunk(member, manifest):
    assert "Import-i1.js" in member.get("/import_transactions").text
    assert (
        "Home-h1.js" in member.get("/").text
        or "Home-h1.js" in member.get("/", params={"app": "1"}).text
    )


def test_a_page_without_a_chunk_and_a_build_without_a_manifest_preload_nothing(
    member, manifest
):
    assert "modulepreload" not in member.get("/ticker").text
    server._manifest.cache_clear()
    (server._APP_BUILD / ".vite" / "manifest.json").unlink()
    server._manifest.cache_clear()
    assert "modulepreload" not in member.get("/portfolio").text


# ------------------------------------------------------------ shared answer card


def test_a_shared_answer_opens_the_app_with_its_own_link_preview(client, monkeypatch):
    """`/?share=` is pasted into chats more than any page: for a signed-in
    account the document carries the question and the first words of the stored
    (already cut) answer. Anyone without an account gets the landing, carrying
    the same card."""
    monkeypatch.setattr(session, "signed_in_email", lambda cookies: "a@example.com")
    from stocks.web import shares

    stored = {"id": "AbCdEfGh123", "question": "¿Vendo NVDA?",
              "content": "**Sí**: con ••• € de ganancia y un 12 % sobre coste."}
    monkeypatch.setattr(shares, "load",
                        lambda sid: stored if sid == stored["id"] else None)
    events = []
    monkeypatch.setattr(server.obs, "event",
                        lambda name, **f: events.append((name, f)))
    text = client.get(f"/?share={stored['id']}&src=share",
                      headers={"User-Agent": "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 "
                               "Version/18.0 Mobile Safari/604.1",
                               "Accept-Language": "en-US"}).text
    assert STUB in text, "the app, not the landing"
    assert 'property="og:title" content="¿Vendo NVDA? · MyBrainStock"' in text
    assert ('property="og:description" content="MyBrainStock&#x27; AI answers: '
            'Sí: con ••• € de ganancia') in text
    assert ("share.opened", {"share": stored["id"]}) == (
        events[0][0], {"share": events[0][1]["share"]})

    gone = client.get("/?share=missing1234").text
    assert "¿Vendo" not in gone and STUB in gone

    # Signed out it is the landing — but the preview bots that unfurl the link
    # are never signed in, so the landing carries the answer's card. Nothing
    # new is public: the robots file lets those bots in, and the same words
    # are drawn into `/og/share/<id>.png`, which needs no account either.
    monkeypatch.setattr(session, "signed_in_email", lambda cookies: None)
    events.clear()
    anonymous = client.get(
        f"/?share={stored['id']}", headers={"User-Agent": "WhatsApp/2.23"}
    ).text
    assert STUB not in anonymous
    assert anonymous.count('property="og:title"') == 1
    assert 'property="og:title" content="¿Vendo NVDA? · MyBrainStock"' in anonymous
    assert "**Sí**" not in anonymous, "only the card, never the stored markdown"
    # Not opened: the reader has not seen it yet, and does after signing in.
    assert not any(n == "share.opened" for n, _ in events)
    assert "¿Vendo" not in client.get("/?share=missing1234").text


def test_preview_bots_may_fetch_a_shared_answer():
    from stocks.web import seo

    robots = seo.robots_txt("https://mybrainstock.example")
    bots = robots.split("User-agent: *")[0].split("User-agent: Slackbot")[1]
    assert "Allow: /?share=" in bots


# ------------------------------------------------------------ preview images


def test_a_shared_answers_image_is_drawn_and_gone_with_the_link(client, monkeypatch):
    """`/og/share/<id>.png` is looked up on every request, the drawing cached
    or not: a link taken down has no picture either."""
    from stocks.web import og_image, shares

    stored = {"id": "ImgShare123", "question": "¿Vendo NVDA?", "content": "Sí."}
    live = {stored["id"]: stored}
    monkeypatch.setattr(shares, "load", lambda sid: live.get(sid))
    drawn = []
    monkeypatch.setattr(og_image, "share_png",
                        lambda share: drawn.append(share["id"]) or b"\x89PNG-fake")

    r = client.get(f"/og/share/{stored['id']}.png")
    assert r.status_code == 200 and r.content == b"\x89PNG-fake"
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"].startswith("public")
    assert r.headers["x-robots-tag"] == "noindex"
    assert "set-cookie" not in r.headers, "an unfurl has not been to the app"
    client.get(f"/og/share/{stored['id']}.png")
    assert drawn == [stored["id"]], "drawn once, then kept"

    live.clear()
    assert client.get(f"/og/share/{stored['id']}.png").status_code == 404
    assert client.get("/og/share/nope.png").status_code == 404


def test_a_tickers_image_only_for_a_name_the_memo_holds(client, monkeypatch):
    from stocks.web import og_image

    monkeypatch.setattr(
        "stocks.data.profiles.known",
        lambda symbol: {"name": "S&P 500"} if symbol == "^GSPC" else None,
    )
    monkeypatch.setattr(og_image, "ticker_png",
                        lambda symbol, name: f"{symbol}|{name}".encode())

    r = client.get("/og/ticker/%5EGSPC.png")
    assert r.status_code == 200 and r.content == b"^GSPC|S&P 500"
    assert r.headers["content-type"] == "image/png"
    # A valid symbol nobody named: the landing's card, not a drawn string.
    other = client.get("/og/ticker/ZZZZ.png")
    assert other.status_code == 200 and other.content.startswith(b"\x89PNG")
    assert client.get("/og/ticker/%3Cscript%3E.png").status_code == 404


# ------------------------------------------------------------------ body cap


def _echo_app(monkeypatch) -> TestClient:
    """A route that reads the whole body, behind BodyCap at 1 KB."""
    from starlette.responses import JSONResponse

    monkeypatch.setattr(server, "MAX_BODY_BYTES", 1024)

    async def echo(request):
        return JSONResponse({"read": len(await request.body())})

    app = Starlette(
        routes=[
            Route("/api/v1/echo", echo, methods=["POST"]),
            Route("/echo", echo, methods=["POST"]),
        ],
        middleware=[Middleware(server.BodyCap)],
    )
    return TestClient(app)


def test_a_body_over_the_cap_is_turned_away_before_any_route_reads_it(monkeypatch):
    client = _echo_app(monkeypatch)
    r = client.post("/api/v1/echo", content=b"x" * 2048)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "payload_too_large"
    r = client.post("/echo", content=b"x" * 2048)
    assert r.status_code == 413
    assert "MB" in r.text


def test_a_chunked_body_over_the_cap_is_turned_away_too(monkeypatch):
    client = _echo_app(monkeypatch)

    def chunks():
        for _ in range(4):
            yield b"x" * 512

    r = client.post("/api/v1/echo", content=chunks())
    assert r.status_code == 413


def test_a_body_under_the_cap_reaches_the_route_whole(monkeypatch):
    client = _echo_app(monkeypatch)
    assert client.post("/echo", content=b"x" * 1000).json() == {"read": 1000}

    def chunks():
        for _ in range(3):
            yield b"x" * 300

    assert client.post("/echo", content=chunks()).json() == {"read": 900}
