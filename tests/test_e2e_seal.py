"""The browser tests' server must not reach the internet by any client.

In a process of its own: the seal rewrites `socket` and libcurl's entry point
for good, and the rest of the suite needs them as they are.
"""

import subprocess
import sys
from pathlib import Path

SERVE_DIR = Path(__file__).parent / "e2e"

# 192.0.2.1 is reserved for documentation: were the seal to fail, nobody is hit.
PROBE = """
import socket, sys
sys.path.insert(0, sys.argv[1])
import serve
serve._seal_network()

from curl_cffi import requests
try:
    requests.get("http://192.0.2.1/", timeout=2)
except requests.exceptions.RequestException as exc:
    assert "e2e: outbound curl request blocked" in str(exc), exc
else:
    raise AssertionError("curl went out")

try:
    socket.create_connection(("192.0.2.1", 80), timeout=2)
except OSError as exc:
    assert "e2e:" in str(exc), exc
else:
    raise AssertionError("a socket went out")
"""


def test_the_sealed_server_refuses_sockets_and_libcurl():
    done = subprocess.run(
        [sys.executable, "-c", PROBE, str(SERVE_DIR)],
        capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stderr
