"""The scheduled work steps aside while a person is waiting for an answer.

The quarter-hourly tick and the price warm-up run on the same instance — and
under the same GIL — as the requests people make: in the week to 2026-12-03 a
trivial route answered in p90 701 ms with a tick or a warm in flight on its
instance, 203 ms without one (PERF-01). A second instance, more CPU or a job
of its own each cost money; this costs nothing. The service counts the
requests it is answering (`serving`), and the scheduled work asks between
steps (`step`) and waits, while any are, for them to finish.

Bounded twice, so the cron can never starve: one wait lasts at most `STEP_S`,
and a run gives away at most the allowance it opened (`allowance`), after
which `step` returns at once. A step outside an allowance — any background
work a request itself left behind — never waits.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from stocks import obs

# The longest one step waits: a page's requests come in bursts of a second or
# two, and the run should get the CPU back between bursts, not after the day.
STEP_S = 2.0
# The most one tick or one warm gives away in total. The tick's budget (120 s)
# and the warm's (240 s) count these waits too, so a busy hour defers a run to
# the next tick rather than overrunning Cloud Scheduler's 300 s deadline.
RUN_S = 45.0

# Paths that are this service's own machinery, not a person: the holds keep a
# CPU open for work in flight, the tick and the warm are the work itself.
_MACHINERY = ("/hold", "/schedule/tick", "/warm")

_quiet = threading.Condition()
_serving = 0
_left: ContextVar[list[float] | None] = ContextVar("courtesy_left", default=None)


def counts(path: str) -> bool:
    """Whether a request to `path` is someone waiting (not the machinery)."""
    return not path.endswith(_MACHINERY)


@contextmanager
def serving() -> Generator[None]:
    """Around one request being answered."""
    global _serving
    with _quiet:
        _serving += 1
    try:
        yield
    finally:
        with _quiet:
            _serving -= 1
            if _serving == 0:
                _quiet.notify_all()


def busy() -> int:
    return _serving


@contextmanager
def allowance(seconds: float = RUN_S) -> Generator[list[float]]:
    """Open a run's allowance: `step` inside it (on this thread, or a worker
    given a copy of this context) may wait, `seconds` in all. Yields the one
    mutable cell every copy shares, so the run can read what it gave away."""
    cell = [seconds]
    token = _left.set(cell)
    try:
        yield cell
    finally:
        _left.reset(token)
        given = round(seconds - cell[0], 1)
        if given > 0:
            obs.event("courtesy.yielded", seconds=given)


def step() -> float:
    """Between two steps of scheduled work: while anyone's request is in
    flight, wait for it (bounded, see the module note). Returns the seconds
    waited."""
    cell = _left.get()
    if cell is None or _serving == 0:
        return 0.0
    with _quiet:
        budget = min(STEP_S, cell[0])
        if budget <= 0:
            return 0.0
        started = time.monotonic()
        _quiet.wait_for(lambda: _serving == 0, timeout=budget)
        waited = time.monotonic() - started
        cell[0] = max(0.0, cell[0] - waited)
    return waited
