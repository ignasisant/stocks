"""`POST /v1/schedule/tick`: the scheduled runs, on this request's CPU.

Cloud Scheduler calls it every quarter of an hour with the API token
(infra/cron.tf); `notify.schedule.tick` runs whatever came due since. Here
and not in a cron job because a run writes the account's chat.json, which
this instance owns (`storage`: single container).
"""

from __future__ import annotations

import threading
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from stocks import backup, cache, courtesy
from stocks.api import errors, security

router = APIRouter(include_in_schema=False)
_running = threading.Lock()


@router.post("/schedule/tick", name="schedule_tick", response_model=None)
def tick_now(
    who: Annotated[security.Caller, Depends(security.caller)],
) -> dict[str, object] | JSONResponse:
    """The API token only, and one tick at a time: a second call while one
    runs answers `busy` at once rather than sending the same runs twice.

    A tick that could not read who is due, or whose every run failed, answers
    503: Cloud Scheduler records the attempt as failed, which a 200 with a
    count of failures in the body never was. Some runs failing among others
    that went out is a 200; each failure has its own `schedule.run_failed`."""
    from stocks.notify import schedule

    if who.kind != "token":
        security.refuse()
    if not _running.acquire(blocking=False):
        return {"busy": True}
    token = cache.SYNC.set(True)
    try:
        with courtesy.allowance():
            out = schedule.tick()
        # Once a day per instance: are the nightly snapshot and the monthly
        # restore drill still happening? (`backup.stale` pages when not.)
        backup.watch_daily()
    finally:
        cache.SYNC.reset(token)
        _running.release()
    if out.get("error") or (out.get("ran") and out.get("failed") == out.get("ran")):
        return errors.respond(503, "scheduled runs failed", detail=out)
    return out
