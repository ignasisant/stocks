"""Logo domain parsing, probe semantics and same-origin mirroring — no network."""

import time

import pytest

import stocks.data.logo as logo_mod
from stocks.data.logo import domain_from_website

FMP_AAPL = "https://financialmodelingprep.com/image-stock/AAPL.png"
FAVICON = "https://www.google.com/s2/favicons?domain={domain}&sz=128"


@pytest.fixture(autouse=True)
def _isolated_caches(tmp_path, monkeypatch):
    """Fresh disk cache and per-process memo for every test."""
    monkeypatch.setattr(logo_mod, "LOGO_CACHE", tmp_path / "logos.json")
    monkeypatch.setattr(logo_mod, "_inconclusive", {})
    monkeypatch.setattr(logo_mod, "_bucket", {"fold": False, "push": False})


@pytest.mark.parametrize(
    ("website", "expected"),
    [
        ("https://www.apple.com", "apple.com"),
        ("http://microsoft.com/", "microsoft.com"),
        ("https://investor.nvidia.com/home", "investor.nvidia.com"),
        ("nvidia.com", "nvidia.com"),
        ("www.tesla.com", "tesla.com"),
        ("", None),
        (None, None),
    ],
)
def test_domain_from_website(website, expected):
    assert domain_from_website(website) == expected


def test_logo_url_ok_probe_cached_to_disk(monkeypatch):
    probes = []

    def fake_probe(url):
        probes.append(url)
        return "ok"

    monkeypatch.setattr(logo_mod, "_probe", fake_probe)

    assert logo_mod.logo_url("aapl") == FMP_AAPL
    # Second call answers from the on-disk cache — one probe total, no yf.
    assert logo_mod.logo_url("AAPL") == FMP_AAPL
    assert probes == [FMP_AAPL]
    assert logo_mod._load_cache()["AAPL"] == FMP_AAPL


def test_a_torn_cache_file_is_read_as_empty_and_rewritten_whole(monkeypatch):
    """Two threads resolving at once used to interleave their writes into one
    file; every later read raised JSONDecodeError and the logo went with it."""
    import json
    import threading

    logo_mod.LOGO_CACHE.write_text('{"AAPL": "https://x"}{"MSFT": ')
    assert logo_mod._load_cache() == {}
    monkeypatch.setattr(logo_mod, "_probe", lambda url: "ok")
    threads = [
        threading.Thread(target=logo_mod.logo_url, args=(t,))
        for t in ("AAPL", "MSFT", "NVDA", "AMZN")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert {"AAPL", "MSFT", "NVDA", "AMZN"} <= set(
        json.loads(logo_mod.LOGO_CACHE.read_text())
    )


def test_blocked_probe_returns_guess_without_disk_cache(monkeypatch):
    probes = []

    def fake_probe(url):
        probes.append(url)
        return "blocked"

    monkeypatch.setattr(logo_mod, "_probe", fake_probe)
    monkeypatch.setattr(logo_mod, "_company_domain", lambda t: "apple.com")

    url = logo_mod.logo_url("AAPL")
    assert url == FMP_AAPL  # best guess still handed to the browser
    # A blocked host must not poison the definitive cache…
    assert "AAPL" not in logo_mod._load_cache()
    # …but the process memoizes instead of re-probing every render.
    assert logo_mod.logo_url("AAPL") == FMP_AAPL
    assert probes == [FMP_AAPL, FAVICON.format(domain="apple.com")]


def test_blocked_verdict_outlives_the_process_for_a_week(monkeypatch):
    """A reboot must not re-probe every blocked logo — a few seconds each, on
    the first page anyone opens — but the host does try again after the TTL."""
    probes = []

    def fake_probe(url):
        probes.append(url)
        return "blocked"

    monkeypatch.setattr(logo_mod, "_probe", fake_probe)
    monkeypatch.setattr(logo_mod, "_company_domain", lambda t: None)
    now = 1_000_000.0
    monkeypatch.setattr(logo_mod.time, "time", lambda: now)

    assert logo_mod.logo_url("AAPL") == FMP_AAPL
    monkeypatch.setattr(logo_mod, "_inconclusive", {})  # "reboot"
    assert logo_mod.logo_url("AAPL") == FMP_AAPL
    assert probes == [FMP_AAPL]

    now += logo_mod.BLOCKED_TTL + 1
    monkeypatch.setattr(logo_mod, "_inconclusive", {})
    monkeypatch.setattr(logo_mod, "_probe", lambda url: "ok")
    assert logo_mod.logo_url("AAPL") == FMP_AAPL
    # Settled for good, and the blocked entry is gone.
    assert logo_mod._load_cache()["AAPL"] == FMP_AAPL
    assert "AAPL" not in logo_mod._load_file()["_blocked"]


def test_dead_everywhere_caches_negative(monkeypatch):
    probes = []

    def fake_probe(url):
        probes.append(url)
        return "dead"

    monkeypatch.setattr(logo_mod, "_probe", fake_probe)
    monkeypatch.setattr(logo_mod, "_company_domain", lambda t: "zzzz.example")

    assert logo_mod.logo_url("ZZZZ") is None
    assert logo_mod._load_cache()["ZZZZ"] == ""
    assert logo_mod.logo_url("ZZZZ") is None  # cache hit, no new probes
    assert len(probes) == 2  # FMP + favicon, once each


def test_dead_fmp_falls_through_to_favicon(monkeypatch):
    def fake_probe(url):
        return "ok" if "favicons" in url else "dead"

    monkeypatch.setattr(logo_mod, "_probe", fake_probe)
    monkeypatch.setattr(logo_mod, "_company_domain", lambda t: "apple.com")

    url = logo_mod.logo_url("AAPL")
    assert url == FAVICON.format(domain="apple.com")
    assert logo_mod._load_cache()["AAPL"] == url


def test_company_domain_swallows_yfinance_errors(monkeypatch):
    class Boom:
        def __init__(self, ticker):
            pass

        @property
        def info(self):
            raise RuntimeError("429 Too Many Requests")

    import yfinance

    from stocks.data.fetch import clear_info_cache

    monkeypatch.setattr(yfinance, "Ticker", Boom)
    clear_info_cache()  # the shared .info memo would answer before Boom runs
    assert logo_mod._company_domain("AAPL") is None


def test_brand_logo_url_cached_with_prefix(monkeypatch):
    checks = []

    def fake_probe(url):
        checks.append(url)
        return "ok"

    monkeypatch.setattr(logo_mod, "_probe", fake_probe)

    url = logo_mod.brand_logo_url("degiro.com")
    assert url == FAVICON.format(domain="degiro.com")
    # Second call answers from the on-disk cache under the brand: prefix.
    assert logo_mod.brand_logo_url("degiro.com") == url
    assert len(checks) == 1
    assert logo_mod._load_cache()["brand:degiro.com"] == url


def test_mirror_logo_downloads_once_then_serves_from_disk(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/AAPL.png")

    def fake_get(url, **kw):
        calls.append(url)
        return b"png-bytes", "image/png"

    monkeypatch.setattr(logo_mod, "get_bytes_and_type", fake_get)

    assert logo_mod.mirror_logo("aapl", tmp_path) == "AAPL.png"
    assert (tmp_path / "AAPL.png").read_bytes() == b"png-bytes"
    # Second call finds the file — the logo host is contacted exactly once.
    assert logo_mod.mirror_logo("AAPL", tmp_path) == "AAPL.png"
    assert len(calls) == 1


def test_mirror_writes_the_file_in_one_step(tmp_path, monkeypatch):
    """Prod: one 500 on /app/static/logos/ADBE.png while it was being
    mirrored. A reader sees no file or the whole file, never half of one."""
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/ADBE.png")
    monkeypatch.setattr(
        logo_mod, "get_bytes_and_type", lambda url, **kw: (b"png", "image/png")
    )
    wrote: list = []
    real = logo_mod.atomic.write_bytes
    monkeypatch.setattr(
        logo_mod.atomic, "write_bytes", lambda p, d: wrote.append(p) or real(p, d)
    )
    assert logo_mod.mirror_logo("ADBE", tmp_path) == "ADBE.png"
    assert wrote == [tmp_path / "ADBE.png"]


def test_mirror_logo_ignores_a_longer_stem(tmp_path, monkeypatch):
    """BRK's glob also matches BRK.B.png; that is not BRK's logo."""
    (tmp_path / "BRK.B.png").write_bytes(b"b")
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/BRK.png")
    monkeypatch.setattr(
        logo_mod, "get_bytes_and_type", lambda url, **kw: (b"k", "image/png")
    )
    assert logo_mod.mirror_logo("BRK", tmp_path) == "BRK.png"


def test_mirror_logo_unresolved_and_failed_download(tmp_path, monkeypatch):
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: None)
    assert logo_mod.mirror_logo("ZZZZ", tmp_path) is None

    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/y.png")

    def boom(url, **kw):
        raise OSError("network down")

    monkeypatch.setattr(logo_mod, "get_bytes_and_type", boom)
    assert logo_mod.mirror_logo("ZZZZ", tmp_path) is None
    assert not any(tmp_path.iterdir())  # nothing half-written


def test_mirror_rejects_non_image_body(tmp_path, monkeypatch):
    """A blocked CDN can answer 200 with an HTML challenge — never store it."""
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/AAPL.png")
    monkeypatch.setattr(
        logo_mod,
        "get_bytes_and_type",
        lambda url, **kw: (b"<html>are you human</html>", "text/html; charset=utf-8"),
    )
    assert logo_mod.mirror_logo("AAPL", tmp_path) is None
    assert not any(tmp_path.iterdir())


def test_mirror_brand_downloads_once_under_brand_stem(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        logo_mod, "brand_logo_url", lambda d: f"https://icons.example/{d}"
    )

    def fake_get(url, **kw):
        calls.append(url)
        return b"png-bytes", "image/png"

    monkeypatch.setattr(logo_mod, "get_bytes_and_type", fake_get)

    name = logo_mod.mirror_brand("trading212", "trading212.com", tmp_path)
    assert name == "brand-trading212.png"
    # Second call serves from disk; brand stem can't collide with a ticker.
    assert logo_mod.mirror_brand("trading212", "trading212.com", tmp_path) == name
    assert len(calls) == 1


def test_mirror_brand_unresolved(tmp_path, monkeypatch):
    monkeypatch.setattr(logo_mod, "brand_logo_url", lambda d: None)
    assert logo_mod.mirror_brand("generic", "example.com", tmp_path) is None


def _png(
    colour: tuple[int, int, int], *, dot: tuple[int, int, int] | None = None
) -> bytes:
    """A 40x40 mark: a filled square of `colour` on transparent, an optional
    one-pixel `dot` of another colour in it."""
    from io import BytesIO

    from PIL import Image

    img = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    img.paste((*colour, 255), (8, 8, 32, 32))
    if dot:
        img.putpixel((20, 20), (*dot, 255))
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _shown(data: bytes) -> set[tuple[int, int, int]]:
    from io import BytesIO

    from PIL import Image

    img = Image.open(BytesIO(data)).convert("RGBA")
    return {p[:3] for p in img.get_flattened_data() if p[3]}


def test_a_white_mark_is_inked_so_the_plate_does_not_show_empty(tmp_path, monkeypatch):
    """UNH comes white on transparent; on the near-white plate it was a blank
    tile. Mirrored, it is the same shape in the app's ink."""
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/UNH.png")
    monkeypatch.setattr(
        logo_mod,
        "get_bytes_and_type",
        lambda url, **kw: (_png((255, 255, 255), dot=(200, 0, 0)), "image/png"),
    )
    assert logo_mod.mirror_logo("UNH", tmp_path) == "UNH.png"
    assert _shown((tmp_path / "UNH.png").read_bytes()) == {logo_mod._INK}


def test_a_mark_in_colour_is_stored_as_served(tmp_path, monkeypatch):
    blue = _png((0, 90, 200))
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/MSFT.png")
    monkeypatch.setattr(
        logo_mod, "get_bytes_and_type", lambda url, **kw: (blue, "image/png")
    )
    assert logo_mod.mirror_logo("MSFT", tmp_path) == "MSFT.png"
    assert (tmp_path / "MSFT.png").read_bytes() == blue


def test_a_white_mark_mirrored_before_the_fix_is_inked_on_restore(tmp_path, monkeypatch):
    """Prod hosts boot empty and pull each logo back from the bucket: that
    pull is where an old white copy is fixed, and the fix goes back up."""
    pushed: list = []

    def restore(static_dir, stem):
        (static_dir / f"{stem}.png").write_bytes(_png((250, 250, 250)))
        return f"{stem}.png"

    monkeypatch.setattr(logo_mod, "_restore_quiet", restore)
    monkeypatch.setattr(logo_mod, "_persist_quiet", pushed.append)
    assert logo_mod.mirror_logo("IBM", tmp_path) == "IBM.png"
    assert _shown((tmp_path / "IBM.png").read_bytes()) == {logo_mod._INK}
    assert pushed == [tmp_path / "IBM.png"]


def _photo(side: int, fmt: str = "PNG") -> bytes:
    """A noisy `side`-px mark, so a smaller copy really is fewer bytes."""
    import random
    from io import BytesIO

    from PIL import Image

    rnd = random.Random(side)
    img = Image.new("RGB", (side, side))
    img.putdata([(rnd.randrange(256), 90, 200) for _ in range(side * side)])
    out = BytesIO()
    img.save(out, format=fmt)
    return out.getvalue()


def _side(data: bytes) -> int:
    from io import BytesIO

    from PIL import Image

    return max(Image.open(BytesIO(data)).size)


def test_an_oversized_mark_is_stored_fitted_to_the_largest_plate(tmp_path, monkeypatch):
    """FMP hands out 1000 px marks for a 30 px row: stored at MAX_SIDE, under
    the same name, so no page's URL changes."""
    big = _photo(400)
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/AAPL.png")
    monkeypatch.setattr(
        logo_mod, "get_bytes_and_type", lambda url, **kw: (big, "image/png")
    )
    assert logo_mod.mirror_logo("AAPL", tmp_path) == "AAPL.png"
    stored = (tmp_path / "AAPL.png").read_bytes()
    assert _side(stored) == logo_mod.MAX_SIDE
    assert len(stored) < len(big)


def test_an_oversized_mark_mirrored_before_the_cap_is_fitted_on_restore(
    tmp_path, monkeypatch
):
    pushed: list = []

    def restore(static_dir, stem):
        (static_dir / f"{stem}.jpg").write_bytes(_photo(300, "JPEG"))
        return f"{stem}.jpg"

    monkeypatch.setattr(logo_mod, "_restore_quiet", restore)
    monkeypatch.setattr(logo_mod, "_persist_quiet", pushed.append)
    assert logo_mod.mirror_logo("SAP", tmp_path) == "SAP.jpg"
    assert _side((tmp_path / "SAP.jpg").read_bytes()) == logo_mod.MAX_SIDE
    assert pushed == [tmp_path / "SAP.jpg"]


def test_a_mark_that_already_fits_is_restored_untouched(tmp_path, monkeypatch):
    """Every boot restores every logo: one already fine is not rewritten,
    nor pushed back to the bucket."""
    pushed: list = []
    small = _photo(64)

    def restore(static_dir, stem):
        (static_dir / f"{stem}.png").write_bytes(small)
        return f"{stem}.png"

    monkeypatch.setattr(logo_mod, "_restore_quiet", restore)
    monkeypatch.setattr(logo_mod, "_persist_quiet", pushed.append)
    assert logo_mod.mirror_logo("KO", tmp_path) == "KO.png"
    assert (tmp_path / "KO.png").read_bytes() == small
    assert pushed == []


def test_a_page_of_logos_reads_the_folder_once(tmp_path, monkeypatch):
    """PERF-08: a cold /market/profiles for 40 tickers globbed the 1576-file
    logo folder once per ticker (~0.5 s). The folder is read once, and again
    only after it changes."""
    import os

    for t in ("AAPL", "MSFT", "BRK.B", "NVDA"):
        (tmp_path / f"{t}.png").write_bytes(b"x")
    reads = []
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda p=".": reads.append(p) or real(p))

    asked = ("AAPL", "MSFT", "BRK", "NVDA", "ZZZ")
    names = [logo_mod.mirrored_logo(t, tmp_path) for t in asked]
    assert names == ["AAPL.png", "MSFT.png", None, "NVDA.png", None]
    assert len(reads) == 1

    time.sleep(0.01)  # a coarse clock still sees the folder change
    (tmp_path / "BRK.png").write_bytes(b"k")
    assert logo_mod.mirrored_logo("BRK", tmp_path) == "BRK.png"
    (tmp_path / "AAPL.png").unlink()
    assert logo_mod.mirrored_logo("AAPL", tmp_path) is None


def test_a_logo_this_process_mirrors_is_found_at_once(tmp_path, monkeypatch):
    """The folder listing is dropped on every write, so a logo mirrored a
    moment ago is never asked of the bucket or the logo host again."""
    logo_mod.mirrored_logo("AAPL", tmp_path)  # the empty folder is read
    calls = []
    monkeypatch.setattr(logo_mod, "logo_url", lambda t: "https://x/AAPL.png")

    def fetch(url, **kw):
        calls.append(url)
        return b"p", "image/png"

    monkeypatch.setattr(logo_mod, "get_bytes_and_type", fetch)
    assert logo_mod.mirror_logo("AAPL", tmp_path) == "AAPL.png"
    assert logo_mod.mirror_logo("AAPL", tmp_path) == "AAPL.png"
    assert len(calls) == 1
