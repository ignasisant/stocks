"""IndexNow: tell Bing (and Yandex, Seznam, Naver) which public pages changed.

Bing is the index ChatGPT search, Copilot and DuckDuckGo read from, and it
finds a page through its own crawl or the sitemap, both on its own schedule.
IndexNow is the push half: after a deploy, the URLs whose sitemap `lastmod`
moved are posted to one endpoint that shares them with every engine in the
protocol.

The key is public by design: the protocol proves ownership by serving it at
`/<key>.txt` on the same host, so anyone could read it there anyway. Rotating
it only means a new constant here.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterable
from urllib.parse import urlsplit

KEY = "7522b2be6f7fe985900c669376070b28"
KEY_PATH = f"/{KEY}.txt"
ENDPOINT = "https://api.indexnow.org/indexnow"
# The protocol's own ceiling per request.
MAX_URLS = 10_000

_SM = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def changed_urls(sitemap_xml: str, since: str | None) -> list[str]:
    """The sitemap's `<loc>`s whose `<lastmod>` is on or after `since`
    (YYYY-MM-DD), or all of them when `since` is None. A URL without a
    lastmod is kept: the sitemap makes no claim it is unchanged."""
    urls = []
    for url in ET.fromstring(sitemap_xml).iter(f"{_SM}url"):
        loc = (url.findtext(f"{_SM}loc") or "").strip()
        modified = (url.findtext(f"{_SM}lastmod") or "").strip()
        if loc and (since is None or not modified or modified[:10] >= since):
            urls.append(loc)
    return urls


def payloads(origin: str, urls: Iterable[str]) -> list[dict]:
    """The request bodies for `urls`, in batches the endpoint accepts.

    Only URLs on `origin`'s host go in: the endpoint rejects a whole batch
    that names another host than the one the key is served on."""
    host = urlsplit(origin).netloc
    mine = [u for u in urls if urlsplit(u).netloc == host]
    return [
        {
            "host": host,
            "key": KEY,
            "keyLocation": f"{origin.rstrip('/')}{KEY_PATH}",
            "urlList": mine[i : i + MAX_URLS],
        }
        for i in range(0, len(mine), MAX_URLS)
    ]
