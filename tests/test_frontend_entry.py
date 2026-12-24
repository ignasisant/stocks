"""What the first paint has to parse: the React app's entry bundle.

Every module `main.tsx` reaches through static imports lands in the entry
chunk, the one script every screen downloads, parses and runs before it can
draw. The modules named below are mounted on every page but shown on almost
no visit — the tour and what's-new modal, the welcome wizard, two
once-in-a-while prompts — so they are `lazy()` and load in their own chunks
after the page is up (PERF-09: 445 -> 398 KB, 145 -> 129 KB gzip).

A static import of any of them from anything the entry reaches folds the
chunk back into the entry without a visible change, which is why this walks
the graph rather than checking one file.

Parsed rather than imported because the sources are TypeScript.
"""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend/app/src"
ENTRY = SRC / "main.tsx"

# Code that has to stay out of the entry chunk.
DEFERRED = {
    "shell/Tour.tsx",
    "shell/Welcome.tsx",
    "shell/ProfilePrompt.tsx",
    "shell/RatePrompt.tsx",
    "pages/import/Gate.tsx",
    "pages/import/Importer.tsx",
    "pages/learn/Lite.tsx",
}

# `import … from "./x"` and `export … from "./x"`, but not `import type` (erased
# at build) and not `import("./x")` (the split this guards).
_STATIC = re.compile(
    r"""^\s*(?:import|export)\s+(?!type\b)[^;]*?\bfrom\s*["'](\.{1,2}/[^"']+)["']"""
    r"""|^\s*import\s*["'](\.{1,2}/[^"']+)["']""",
    re.MULTILINE | re.DOTALL,
)


def _resolve(spec: str, here: Path) -> Path | None:
    base = (here.parent / spec).resolve()
    for candidate in (
        base,
        base.with_name(base.name + ".ts"),
        base.with_name(base.name + ".tsx"),
        base / "index.ts",
        base / "index.tsx",
    ):
        if candidate.is_file() and candidate.suffix in (".ts", ".tsx"):
            return candidate
    return None


def static_graph(entry: Path = ENTRY) -> set[str]:
    """Every source file `entry` reaches through static imports, as paths
    relative to `src/`."""
    seen: set[Path] = set()
    todo = [entry]
    while todo:
        here = todo.pop()
        if here in seen:
            continue
        seen.add(here)
        for match in _STATIC.finditer(here.read_text()):
            spec = match.group(1) or match.group(2)
            found = _resolve(spec, here)
            if found is not None and found not in seen:
                todo.append(found)
    return {str(p.relative_to(SRC)) for p in seen}


def test_the_walk_sees_the_shell():
    reached = static_graph()
    assert {"main.tsx", "App.tsx", "shell/Layout.tsx", "chat/Drawer.tsx"} <= reached


def test_the_tour_and_the_rare_prompts_load_after_the_page():
    reached = static_graph()
    assert DEFERRED.isdisjoint(reached), sorted(DEFERRED & reached)
