"""The service's shape is written in the deploy script, sized to cost nothing.

`gcloud run deploy` keeps whatever the last revision had for any flag it is
not given, so CPU, memory, concurrency, timeout, session affinity, billing
mode and the startup boost lived only in prod: a new service, a staging copy
or a console edit would drift from it with nothing in the repo to say what it
should be. The app is meant to stay inside Cloud Run's free tier, so the
flags that bill by the hour or per cold start are pinned off.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[1] / "scripts" / "deploy.sh"


def _deploy_args() -> str:
    """The `ARGS=( run deploy … )` block every deploy runs with."""
    script = DEPLOY.read_text()
    block = re.search(r"^ARGS=\(\n(.*?)^\)", script, re.S | re.M)
    assert block, "deploy.sh lost its ARGS block"
    return block.group(1)


@pytest.mark.parametrize(
    "flag",
    [
        r"--cpu 1",
        r"--memory 1Gi",
        r"--concurrency \d+",
        r"--timeout \d+",
        # One instance has nothing to stick to, and the cookie affinity sets
        # on every response turns the app's `public` caching `private`.
        r"--no-session-affinity",
        # Billed only while a request runs; idle instance time is free.
        r"--cpu-throttling",
        # A boost bills extra CPU through each cold start.
        r"--no-cpu-boost",
    ],
)
def test_every_deploy_says_the_instance_shape(flag):
    assert re.search(rf"^\s*{flag}\s*$", _deploy_args(), re.M), flag


def test_nothing_billed_while_idle_is_switched_on():
    script = DEPLOY.read_text()
    assert "--no-cpu-throttling" not in script
    assert not re.search(r"^\s*--cpu-boost\b", script, re.M)
    # Both targets scale to zero unless a deploy asks otherwise.
    defaults = re.findall(r'MIN_INSTANCES="\$\{MIN_INSTANCES:-(\d+)\}"', script)
    assert defaults and set(defaults) == {"0"}, defaults


def test_the_deploy_script_still_parses():
    subprocess.run(["bash", "-n", str(DEPLOY)], check=True)


def test_every_revision_knows_the_project_its_traces_belong_to():
    """`obs` names a request's trace as `projects/<id>/traces/<trace>`; without
    the project Cloud Logging never files the app's lines under the request."""
    assert re.search(r"--update-env-vars \"[^\"]*GOOGLE_CLOUD_PROJECT=\$PROJECT",
                     _deploy_args())
