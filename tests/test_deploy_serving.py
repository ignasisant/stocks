"""The deploy and rollback scripts know which revision is serving.

`status.traffic` lists every revision a tag keeps reachable, at 0% too. Prod
carried one (`check`, on a revision from November) ahead of the serving one,
so the scripts read that instead: deploy.sh stopped warning about the commits
a deploy takes away, and rollback.sh would have "rolled back" to the very
revision being fled. Both run here against a stand-in `gcloud`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

GCLOUD = """#!/bin/sh
case "$*" in
  *"services describe"*--flatten*) printf '%s\\n' $TRAFFIC ;;
  # As gcloud prints a repeated field without --flatten: all on one line.
  *"services describe"*"traffic[0].revisionName"*)
    printf '%s\\n' $TRAFFIC | cut -d, -f2 | head -1 ;;
  *"services describe"*traffic.revisionName*)
    printf '%s\\n' $TRAFFIC | cut -d, -f2 | paste -sd';' - ;;
  *"services describe"*) echo https://service.example ;;
  *"revisions list"*) printf '%s\\n' app-4 app-3 app-2 app-1 ;;
  *"revisions describe app-1 "*) echo "$OLD_SHA" ;;
  *"revisions describe app-3 "*) echo "$LIVE_SHA" ;;
  *"revisions describe"*) exit 1 ;;
  *"run deploy"*) echo DEPLOYED ;;
esac
"""


@pytest.fixture
def run(tmp_path):
    """Run a script from a throwaway repo, with gcloud and gh stood in."""
    repo, tools = tmp_path / "repo", tmp_path / "bin"
    (repo / "scripts").mkdir(parents=True)
    tools.mkdir()
    for name in ("deploy.sh", "rollback.sh"):
        shutil.copy(SCRIPTS / name, repo / "scripts" / name)
    for name, body in {
        "gcloud": GCLOUD,
        "gh": "#!/bin/sh\necho success\n",
        # Neither script may reach a real host from a test.
        "curl": "#!/bin/sh\nexit 1\n",
        "sleep": "#!/bin/sh\n",
        "uv": "#!/bin/sh\n",
    }.items():
        (tools / name).write_text(body)
        (tools / name).chmod(0o755)

    base = {
        "PATH": f"{tools}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "GIT_CONFIG_GLOBAL": os.devnull,
        **{f"GIT_{who}_{what}": "t@example.com" for who in ("AUTHOR", "COMMITTER")
           for what in ("NAME", "EMAIL")},
    }

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=repo, env=base, check=True, capture_output=True,
            text=True,
        ).stdout.strip()

    def _run(script: str, *args: str, answer: str = "", **env: str):
        return subprocess.run(
            ["bash", f"scripts/{script}", *args], cwd=repo, env=base | env,
            input=answer, capture_output=True, text=True, timeout=30,
        )

    _run.git = git
    return _run


def _refs(run) -> dict[str, str]:
    """main at `old`, prod serving `live`, a commit main does not contain."""
    git = run.git
    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-qm", "old")
    old = git("rev-parse", "HEAD")
    git("commit", "-q", "--allow-empty", "-m", "only in prod")
    live = git("rev-parse", "HEAD")
    git("reset", "-q", "--hard", old)
    git("update-ref", "refs/remotes/origin/main", old)
    return {"OLD_SHA": old, "LIVE_SHA": live}


@pytest.mark.parametrize("traffic", [",app-1 100,app-3", "100,app-3 ,app-1", "100,app-3"])
def test_a_deploy_that_takes_commits_away_says_so(run, traffic):
    done = run("deploy.sh", "prod", answer="no\n", TRAFFIC=traffic, **_refs(run))
    assert "REMOVES this from production" in done.stderr, done.stderr
    assert "only in prod" in done.stderr
    assert done.returncode == 1
    assert "DEPLOYED" not in done.stdout


@pytest.mark.parametrize(
    ("traffic", "move"),
    [
        (",app-1 100,app-4", "app-4  ->  app-3"),
        ("100,app-4", "app-4  ->  app-3"),
        # Already rolled back once: older still, not back to the bad one.
        (",app-1 100,app-3", "app-3  ->  app-2"),
    ],
)
def test_a_rollback_leaves_the_serving_revision_for_an_older_one(run, traffic, move):
    done = run("rollback.sh", "prod", answer="n\n", TRAFFIC=traffic)
    assert move in done.stdout, done.stdout + done.stderr


def test_the_list_marks_the_serving_revision(run):
    done = run("rollback.sh", "prod", "--list", TRAFFIC=",app-1 100,app-4")
    assert [x.split()[1] for x in done.stdout.splitlines() if x[0] == "*"] == ["app-4"]


def test_a_rollback_with_nothing_older_is_refused(run):
    done = run("rollback.sh", "prod", TRAFFIC="100,app-1")
    assert done.returncode == 1
    assert "no ready revision older than app-1" in done.stderr
