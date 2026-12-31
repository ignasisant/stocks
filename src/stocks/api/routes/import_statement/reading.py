"""Where the preview being read has got to (`stocks.progress`).

A statement takes from a second to half a minute: the parsers, a model that
checks them, a search per unknown code, the days' prices. The page waits on one
request for all of it, and asks here meanwhile which of those it is.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from stocks import progress
from stocks.api.deps import Account

router = APIRouter(prefix="/import", tags=["import"])


class ImportProgress(BaseModel):
    step: Literal["read", "check", "companies", "prices", "totals"] | None = Field(
        default=None, description="Null when no preview of this account is running."
    )
    done: int = Field(default=0, description="Companies identified, on `companies`.")
    total: int = Field(default=0, description="Out of how many; 0 when not counted.")
    step_elapsed_s: float = 0.0
    expected_s: float | None = Field(
        default=None, description="How long this step took last time, if known."
    )
    rows: int = Field(default=0, description="Movements or holdings found so far.")
    source: str = Field(default="", description="Whose layout the file has.")


def key(account) -> str:
    """Apart from the book's own key: the corner banner speaks for price
    downloads, and this wait has a screen of its own."""
    return f"{account.db}#import"


@router.get(
    "/progress", response_model=ImportProgress, summary="How far the reading is"
)
def import_progress(account: Account, response: Response) -> ImportProgress:
    """The step `POST /import/preview`, or `POST /chat/attachments`, is on for
    this account. A dict read."""
    response.headers["Cache-Control"] = "no-store"
    job = progress.snapshot(key(account))
    if job is None:
        return ImportProgress()
    facts = job.pop("facts")
    return ImportProgress(**job, **facts)
