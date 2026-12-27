"""How much memory this process holds, and where the instance's limit is.

Cloud Run kills the container at its memory limit, and what it counts is the
cgroup's figure — the process's resident set *plus* every file written at
runtime, because the container filesystem is memory too (`data/memo`, the
R2 restores, the logo mirror). Neither number was visible anywhere: the
platform's utilization metric says how full the instance is, never which
request filled it. `/status` reports these, and `api.app` logs `mem.step`
for a request, or a burst of overlapping ones (`Steps`), that grew the
process by more than `STEP_MB`, a `mem.sample` every `SAMPLE_EVERY_S` while
requests come in, and a `mem.trim` when a closed burst hands memory back.

Every read is a small file under /proc or /sys, so this is cheap enough to
run around every request. Off Linux (a laptop) the figures that need /proc
read None rather than raise.
"""

from __future__ import annotations

import ctypes
import gc
import resource
import sys
import threading
import time
from pathlib import Path

from stocks.config import DATA_DIR

# A request that grows the process by this much is worth a log line: the
# steps that end in an OOM are tens of MB each, a normal request is noise.
STEP_MB = 20.0

# A level, not a jump: what the process holds between steps. Only while
# requests come in — with no request the CPU is throttled and nobody asks.
SAMPLE_EVERY_S = 300.0

# Python frees a request's frames into its own heap and glibc keeps the
# pages: the resident set climbs a burst at a time and comes back down only
# with the process. A burst that ends with the process this much above where
# the last trim left it is worth one, at most once per `TRIM_EVERY_S`.
TRIM_MIN_MB = 10.0
TRIM_EVERY_S = 30.0

_STATUS = Path("/proc/self/status")
# cgroup v2, then v1 — whichever the runtime mounts.
_CGROUP_USAGE = (
    Path("/sys/fs/cgroup/memory.current"),
    Path("/sys/fs/cgroup/memory/memory.usage_in_bytes"),
)
_CGROUP_LIMIT = (
    Path("/sys/fs/cgroup/memory.max"),
    Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
)


def _proc_kb(field: str) -> float | None:
    try:
        for line in _STATUS.read_text().splitlines():
            if line.startswith(field + ":"):
                return float(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def rss_mb() -> float | None:
    """Resident set right now, MB."""
    kb = _proc_kb("VmRSS")
    return round(kb / 1024, 1) if kb is not None else None


def rss_split_mb() -> dict:
    """The resident set cut by what backs it: `anon_mb` is the heap (Python
    objects, pandas buffers, whatever malloc holds), `file_mb` the mapped
    libraries and model files, `shmem_mb` shared memory. Without it a 780 MB
    process cannot say whether the climb is the code's heap or its imports;
    empty off Linux."""
    out = {}
    for key, field in (("anon_mb", "RssAnon"), ("file_mb", "RssFile"),
                       ("shmem_mb", "RssShmem")):
        kb = _proc_kb(field)
        if kb is not None:
            out[key] = round(kb / 1024, 1)
    return out


class _Mallinfo2(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_size_t)
        for name in ("arena", "ordblks", "smblks", "hblks", "hblkhd",
                     "usmblks", "fsmblks", "uordblks", "fordblks", "keepcost")
    ]


def heap_mb() -> dict:
    """The heap cut by who holds it, which `rss_split_mb` cannot say on Cloud
    Run (its sandbox reports no anon/file split). `malloc_live_mb` is what
    glibc has handed out (pandas and numpy buffers), `malloc_free_mb` what it
    keeps for reuse, `py_blocks` the live small Python objects. A resident set
    that climbs while all three hold still points at fragmentation (Python's
    own arenas are not in glibc's figures), not at a cache.
    Empty where there is no glibc (a laptop)."""
    try:
        info = ctypes.CDLL("libc.so.6").mallinfo2
    except (OSError, AttributeError):
        return {}
    info.restype = _Mallinfo2
    found = info()
    mb = 1024 * 1024
    return {
        "malloc_live_mb": round((found.uordblks + found.hblkhd) / mb, 1),
        "malloc_free_mb": round(found.fordblks / mb, 1),
        "py_blocks": sys.getallocatedblocks(),
    }


def peak_mb() -> float:
    """Highest resident set this process has reached, MB."""
    kb = _proc_kb("VmHWM")
    if kb is not None:
        return round(kb / 1024, 1)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Bytes on macOS, KB on Linux.
    return round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)


def _first_int(paths: tuple[Path, ...]) -> int | None:
    for path in paths:
        try:
            raw = path.read_text().strip()
        except OSError:
            continue
        # "max" in v2, a huge sentinel in v1: no limit either way.
        if raw.isdigit() and int(raw) < 1 << 60:
            return int(raw)
        return None
    return None


def cgroup_mb() -> tuple[float | None, float | None]:
    """(usage, limit) of the container, MB — the figure the OOM killer reads."""
    used, limit = _first_int(_CGROUP_USAGE), _first_int(_CGROUP_LIMIT)
    mb = 1024 * 1024
    return (
        round(used / mb, 1) if used is not None else None,
        round(limit / mb, 1) if limit is not None else None,
    )


def _dir_mb(path: Path) -> float:
    total = 0
    try:
        for file in path.rglob("*"):
            try:
                if file.is_file():
                    total += file.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return round(total / (1024 * 1024), 1)


class Steps:
    """Attribute RSS growth to requests without counting it once per request.

    The resident set is the process's, not a request's: a cold Home load fires
    fifteen API calls at once, each one's before/after spans the same climb,
    and fifteen lines each claimed the whole of it. So requests that overlap
    are one burst — it opens when the first starts, closes when the last ends,
    and yields a single step from the RSS at its opening, naming every path in
    it and how many ran at once. A request alone is a burst of one, which
    reads exactly as a per-request step. A burst that never closes (traffic
    that always overlaps a long stream) reports when it finally does.
    """

    MAX_PATHS = 12

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open = 0
        self._before = 0.0
        self._peak = 0
        self._paths: list[str] = []
        self._more = 0

    def start(self, path: str, rss: float) -> None:
        with self._lock:
            if self._open == 0:
                self._before, self._peak, self._paths, self._more = rss, 0, [], 0
            self._open += 1
            self._peak = max(self._peak, self._open)
            if path in self._paths:
                return
            if len(self._paths) < self.MAX_PATHS:
                self._paths.append(path)
            else:
                self._more += 1

    def end(self, rss: float | None) -> tuple[bool, dict | None]:
        """Whether this request closed its burst, and the step to log when
        that burst grew the process by `STEP_MB` or more."""
        with self._lock:
            self._open -= 1
            if self._open:
                return False, None
            if rss is None or rss - self._before < STEP_MB:
                return True, None
            path = ", ".join(self._paths)
            if self._more:
                path += f" (+{self._more} more)"
            return True, {
                "path": path,
                "concurrent": self._peak,
                "delta_mb": round(rss - self._before, 1),
                "rss_mb": rss,
            }


class Every:
    """Due at most once per `every_s`; the first time one period after it is
    made, so a fresh process does not report before it has done anything."""

    def __init__(self, every_s: float) -> None:
        self._every = every_s
        self._lock = threading.Lock()
        self._next = time.monotonic() + every_s

    def due(self) -> bool:
        with self._lock:
            now = time.monotonic()
            if now < self._next:
                return False
            self._next = now + self._every
            return True


class Trims:
    """When a closed burst is worth a trim (`TRIM_MIN_MB`, `TRIM_EVERY_S`).

    The floor is where the last trim left the process: what it could not hand
    back is live, and trimming again before the process grows past it would
    pay a full collection for nothing.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._at = float("-inf")
        self._floor = 0.0
        self._running = False

    def due(self, rss: float | None) -> bool:
        with self._lock:
            now = time.monotonic()
            if (
                rss is None
                or self._running
                or now - self._at < TRIM_EVERY_S
                or rss - self._floor < TRIM_MIN_MB
            ):
                return False
            self._running, self._at = True, now
            return True

    def done(self, rss: float | None) -> None:
        with self._lock:
            self._running = False
            if rss is not None:
                self._floor = rss


def _libc_trim() -> bool:
    """`malloc_trim(0)`: glibc returns the free pages of its heaps to the
    kernel. False where there is no glibc (a laptop)."""
    try:
        libc = ctypes.CDLL("libc.so.6")
    except OSError:
        return False
    libc.malloc_trim(0)
    return True


def trim() -> dict:
    """Collect what is unreachable and hand the freed heap back to the kernel.

    Nothing a reader is waiting on lives here: the caches keep their entries
    (`api.cache.sweep` drops only what can never answer again), so the next
    request finds what this one left. What goes is garbage and the pages it
    sat in.
    """
    before = rss_mb()
    started = time.perf_counter()
    collected = gc.collect()
    trimmed = _libc_trim()
    after = rss_mb()
    return {
        "rss_before_mb": before,
        "rss_mb": after,
        "freed_mb": round(before - after, 1)
        if before is not None and after is not None
        else None,
        "collected": collected,
        "malloc_trim": trimmed,
        "ms": round((time.perf_counter() - started) * 1000),
    }


def snapshot() -> dict:
    """Everything above, for `/status`."""
    used, limit = cgroup_mb()
    return {
        "rss_mb": rss_mb(),
        **rss_split_mb(),
        **heap_mb(),
        "peak_mb": peak_mb(),
        "cgroup_mb": used,
        "limit_mb": limit,
        "threads": threading.active_count(),
        # The disk memo is the part of the filesystem that grows with use.
        "memo_mb": _dir_mb(DATA_DIR / "memo"),
    }
