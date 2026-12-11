"""Read a Trading 212 account's history through its public API — read only.

Trading 212's API can generate the same CSV the web app exports (History →
Export), asynchronously: request a report, poll its status, download the file.
That file goes through `trading212.parse_csv` and the Import page's preview and
commit like any upload, so this module maps nothing of its own and a row it
brings in is held to every check a pasted file is.

What this module will and will not do:

* It calls exactly three endpoints, all under `/equity/history/exports`: ask
  for a report (POST — it creates a file on Trading 212's side and touches no
  order, position or cash), list reports, and download the finished one.
  Nothing here can place, change or cancel an order, and `_call` refuses any
  other path rather than trusting its callers.
* The key and secret are used for the request in hand and never kept: not
  stored, not logged, not in an exception message. A caller that wants
  "connect once, sync later" has to add the storage deliberately
  (`providers.save_byok` is the encrypted shelf for it).
* The download link is a third-party address Trading 212 returns. It is fetched
  over https only, without the credentials, and capped in size.

Trading 212 limits: 1 report request per 30 s, 1 status read per minute, and
the API is enabled for Invest and Stocks ISA accounts only (not CFD).
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

LIVE = "https://live.trading212.com/api/v0"
DEMO = "https://demo.trading212.com/api/v0"

#: The only paths `_call` will touch, with the verbs each allows.
_ALLOWED = {("POST", "/equity/history/exports"), ("GET", "/equity/history/exports")}

#: A decade of one person's orders is a few MB; this is a ceiling, not a size.
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT_S = 30

#: Orders and dividends are what the parser turns into ledger rows. Interest
#: and cash movements it would skip with a reason, so they are not asked for.
_INCLUDED = {
    "includeOrders": True,
    "includeDividends": True,
    "includeInterest": False,
    "includeTransactions": False,
}

#: Trading 212 launched in 2014; a report from before that is empty anyway.
EARLIEST = "2014-01-01T00:00:00Z"


class T212Error(Exception):
    """Trading 212 answered, or did not, in a way the caller must act on."""

    status = 502


class BadKey(T212Error):
    """401 from Trading 212 — the key or the secret is wrong, expired or for the
    other environment (a demo key does not open the live API).

    Answered as 424, never 401: on this API a 401 means the reader's own
    session is gone, and the app signs them out on it."""

    status = 424


class MissingPermission(T212Error):
    """403 — the key lacks a permission the history needs."""

    status = 403


class RateLimited(T212Error):
    """429 — the limit is per account: 1 report request per 30 s, 1 status
    read per minute. Nothing is wrong; ask again later."""

    status = 429

    def __init__(self, retry_after: int):
        super().__init__("Trading 212 rate limit")
        self.retry_after = retry_after


#: What a transport returns: status, headers (lowercased names), body.
Response = tuple[int, dict[str, str], bytes]
Transport = Callable[[str, str, dict[str, str], bytes | None], Response]


def _transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None
) -> Response:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as resp:  # noqa: S310
            data = resp.read(MAX_BYTES + 1)
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, data
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read(4096)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # The reason is the class, never the text: a URL error can carry the
        # request line.
        raise T212Error(f"Trading 212 unreachable ({type(exc).__name__})") from exc


@dataclass(frozen=True)
class Report:
    id: int
    status: str  # Queued | Processing | Running | Canceled | Failed | Finished
    link: str | None = None

    @property
    def finished(self) -> bool:
        return self.status == "Finished" and bool(self.link)

    @property
    def dead(self) -> bool:
        return self.status in ("Canceled", "Failed")


def _auth(key: str, secret: str) -> dict[str, str]:
    token = base64.b64encode(f"{key.strip()}:{secret.strip()}".encode()).decode()
    return {"Authorization": f"Basic {token}", "Accept": "application/json"}


def _call(
    method: str,
    path: str,
    key: str,
    secret: str,
    *,
    demo: bool,
    payload: dict | None,
    send: Transport,
) -> object:
    if (method, path) not in _ALLOWED:
        raise ValueError(f"{method} {path} is not a read-only history call")
    headers = _auth(key, secret)
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    code, got, data = send(method, (DEMO if demo else LIVE) + path, headers, body)
    if code == 401:
        raise BadKey("Trading 212 rejected the key or the secret")
    if code == 403:
        raise MissingPermission("the key lacks the history permission")
    if code == 429:
        try:
            wait = int(got.get("retry-after", "")) if got.get("retry-after") else 60
        except ValueError:
            wait = 60
        raise RateLimited(max(1, min(wait, 300)))
    if code == 400:
        raise T212Error("Trading 212 refused the date range")
    if code != 200:
        raise T212Error(f"Trading 212 answered {code}")
    try:
        return json.loads(data)
    except ValueError as exc:
        raise T212Error("Trading 212 answered something that is not JSON") from exc


def request_report(
    key: str,
    secret: str,
    *,
    since: str = EARLIEST,
    until: str | None = None,
    demo: bool = False,
    send: Transport = _transport,
) -> int:
    """Ask Trading 212 to build the history CSV; returns the report id."""
    until = until or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = _call(
        "POST",
        "/equity/history/exports",
        key,
        secret,
        demo=demo,
        payload={"dataIncluded": _INCLUDED, "timeFrom": since, "timeTo": until},
        send=send,
    )
    rid = out.get("reportId") if isinstance(out, dict) else None
    if not isinstance(rid, int):
        raise T212Error("Trading 212 gave no report id")
    return rid


def report(
    key: str,
    secret: str,
    report_id: int,
    *,
    demo: bool = False,
    send: Transport = _transport,
) -> Report:
    """The state of one report. Unknown id is `Failed`, not an error: the list
    holds the account's recent reports and a stale id has simply left it."""
    out = _call(
        "GET", "/equity/history/exports", key, secret, demo=demo, payload=None, send=send
    )
    for row in out if isinstance(out, list) else []:
        if isinstance(row, dict) and row.get("reportId") == report_id:
            link = row.get("downloadLink")
            return Report(
                report_id,
                str(row.get("status", "")),
                link if isinstance(link, str) else None,
            )
    return Report(report_id, "Failed")


def download(link: str, *, send: Transport = _transport) -> str:
    """The finished CSV. https only, and no credentials leave with it."""
    parts = urllib.parse.urlsplit(link)
    if parts.scheme != "https" or not parts.hostname:
        raise T212Error("the download link is not https")
    code, _, data = send("GET", link, {"Accept": "text/csv"}, None)
    if code != 200:
        raise T212Error(f"the report download answered {code}")
    if len(data) > MAX_BYTES:
        raise T212Error("the report is larger than a statement can be")
    return data.decode("utf-8-sig", errors="replace")
