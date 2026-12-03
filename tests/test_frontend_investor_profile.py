"""The investor profile has one client in the React app (UX-12).

The first-run wizard, the daily nudge and the Profile page all edit the same
five fields. Each built its own `PUT /profile` body, its own copy of the
options type and its own notes ceiling, and they had already drifted (one sent
the notes untrimmed). `shell/investorProfile.ts` is now the only place that
writes the profile; this keeps it that way.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "frontend" / "app" / "src"
MODULE = SRC / "shell" / "investorProfile.ts"

pytestmark = pytest.mark.skipif(
    not SRC.exists(), reason="frontend sources not checked out"
)

_WRITE = re.compile(r"""send\s*\(\s*["']PUT["']\s*,\s*["']/profile["']""")
_OPTIONS = re.compile(r"""["']/profile-options["']""")
_CEILING = re.compile(r"maxLength=\{2000\}|NOTES_MAX\s*=\s*2000")


def _sources():
    for path in SRC.rglob("*.ts*"):
        if path == MODULE or path.name == "api.gen.ts" or ".test." in path.name:
            continue
        yield path, path.read_text(encoding="utf-8")


def test_only_the_shared_module_writes_the_profile():
    offenders = sorted(
        str(path.relative_to(SRC))
        for path, text in _sources()
        if _WRITE.search(text) or _OPTIONS.search(text)
    )
    assert not offenders, (
        "write the profile through shell/investorProfile.ts: " + ", ".join(offenders)
    )


def test_the_notes_ceiling_is_said_once():
    offenders = sorted(
        str(path.relative_to(SRC)) for path, text in _sources() if _CEILING.search(text)
    )
    assert not offenders, "use NOTES_MAX from shell/investorProfile.ts: " + ", ".join(
        offenders
    )
    assert "NOTES_MAX = 2000" in MODULE.read_text(encoding="utf-8")
