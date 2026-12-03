"""`ETag` / `If-Match` on the writes that replace a whole set (API-02).

`PUT /watchlist/{symbol}/alerts` and `PUT /plan` send the set the caller
wants, so two tabs (or the app and the assistant) editing it at once is
last-write-wins: the second save drops the first one's change without either
knowing. A GET answers an `ETag` of what is stored; a PUT that sends it back
in `If-Match` is applied only if nothing changed since, and is refused with
412 and the current tag otherwise. A PUT without the header is applied as
before, so no client breaks.

The tag hashes the stored state, never the answer: the answer also carries
figures that move with prices and the calendar, and a tag that moved with
them would refuse a save nobody raced.

Retrying a PUT needs no `Idempotency-Key`: replacing a set with the same set
twice is the same write. The POSTs that write the ledger are retry-safe by
their own design (an import commit appends only the rows the book lacks; a
ledger edit spends a one-shot plan token).
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated

from fastapi import Header, status
from fastapi.encoders import jsonable_encoder

from stocks.api.errors import ApiError

#: The header a replacing PUT takes. `None` when called as a plain function
#: (the MCP connector does), which writes unconditionally as before.
IfMatch = Annotated[str | None, Header(
    alias="if-match",
    description=(
        "The `ETag` the last read answered. The write is applied only if the "
        "stored set still has it, else 412 with the current `ETag`. Omit it "
        "to write unconditionally."
    ),
)]

#: The 412 a route documents beside its own answers.
REFUSED: dict[int | str, dict] = {
    412: {"description": "Changed since the `If-Match` tag was read"},
}


def etag(stored: object) -> str:
    """A strong tag of `stored`, quoted as the header carries it."""
    canonical = json.dumps(
        jsonable_encoder(stored), sort_keys=True, separators=(",", ":"),
        ensure_ascii=False,
    )
    return '"' + hashlib.sha256(canonical.encode()).hexdigest()[:20] + '"'


def check(if_match: str | None, current: str) -> None:
    """Refuse the write unless `if_match` names `current`.

    Strong comparison (RFC 9110 §13.1.1): a weak `W/` tag never matches,
    since a weak tag only promises an equivalent body, not the same set.
    `*` matches whatever is stored.
    """
    if if_match is None:
        return
    offered = [tag.strip() for tag in if_match.split(",")]
    if "*" in offered or current in offered:
        return
    raise ApiError(
        status.HTTP_412_PRECONDITION_FAILED,
        "changed since it was read; read it again and reapply the edit",
        code="precondition_failed",
        headers={"ETag": current},
    )
