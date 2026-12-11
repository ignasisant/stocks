"""Trading 212, read through its API instead of a file the reader exports.

Two steps, because Trading 212 builds the history asynchronously and limits
status reads to one a minute — a request that waited would hold a worker for
it. `report` asks for the file; `report/status` is asked again until it is
finished and then hands back the CSV as the same `{filename, content}` the
Import page already sends to `/import/preview`. Nothing is written here and
nothing is kept: the key and secret travel in the body (never a URL, so no
access log holds them), are used for this one call and are gone.

A session only, like every other import write: the secret opens an account
that is not ours.
"""

from __future__ import annotations

import base64
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from stocks import obs
from stocks.api.deps import ImportWrite
from stocks.portfolio import trading212_api as api

router = APIRouter(prefix="/import/trading212", tags=["import"])


class Credentials(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}

    # No length rule on either: a validation error echoes the value it
    # rejected (`input`) back in the 422, and these are credentials. `_valid`
    # checks them with a message that names no value.
    key: str = Field(
        repr=False, description="The API key from Trading 212 → Settings → API."
    )
    secret: str = Field(
        repr=False, description="The secret shown once when the key was made."
    )
    demo: bool = Field(default=False, description="A practice account's key.")

    def valid(self) -> None:
        if not (8 <= len(self.key) <= 200 and 8 <= len(self.secret) <= 200):
            raise HTTPException(status_code=422, detail="key or secret is not valid")


class ReportStart(BaseModel):
    report_id: int


class ReportPoll(Credentials):
    report_id: int


class ReportState(BaseModel):
    status: Literal["pending", "ready"]
    filename: str | None = Field(default=None, description="Set when ready.")
    content: str | None = Field(
        default=None,
        description="The CSV, base64 — send it to `/import/preview` as is.",
    )
    platform: str = "trading212"


def _fail(exc: api.T212Error, stage: str, response: Response) -> HTTPException:
    obs.warn("import.trading212", stage=stage, error_type=type(exc).__name__)
    headers = {}
    if isinstance(exc, api.RateLimited):
        headers["Retry-After"] = str(exc.retry_after)
    return HTTPException(status_code=exc.status, detail=str(exc), headers=headers)


@router.post("/report", response_model=ReportStart, summary="Ask for the history")
def start(
    account: ImportWrite, body: Annotated[Credentials, ...], response: Response
) -> ReportStart:
    body.valid()
    try:
        rid = api.request_report(body.key, body.secret, demo=body.demo)
    except api.T212Error as exc:
        raise _fail(exc, "request", response) from exc
    obs.event("import.trading212", stage="request", demo=body.demo)
    return ReportStart(report_id=rid)


@router.post("/report/status", response_model=ReportState, summary="Is the history ready")
def poll(
    account: ImportWrite, body: Annotated[ReportPoll, ...], response: Response
) -> ReportState:
    body.valid()
    try:
        state = api.report(body.key, body.secret, body.report_id, demo=body.demo)
        if state.dead:
            raise api.T212Error(
                f"Trading 212 could not build the report ({state.status})"
            )
        if not state.finished:
            return ReportState(status="pending")
        csv = api.download(state.link or "")
    except api.T212Error as exc:
        raise _fail(exc, "status", response) from exc
    obs.event("import.trading212", stage="ready", demo=body.demo, bytes=len(csv))
    return ReportState(
        status="ready",
        filename=f"trading212-{body.report_id}.csv",
        content=base64.b64encode(csv.encode()).decode(),
    )
