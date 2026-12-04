"""The backoffice's HTTP side: the cached snapshot, a refresh, the built page.

Bound to 127.0.0.1 by `__main__` and carrying no sign-in: it serves e-mail
addresses and usage, so it is only ever reachable from this machine.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from backoffice import collect

DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
# The page wears the app's design system: its tokens and faces, from the app.
MARKER = "<!--AG-TOKENS-->"


def head() -> str:
    """The app's `--ag-*` tokens (dark, light, system) and its font faces."""
    from stocks.web.ds import ds_vars_css
    from stocks.web.seo import font_links

    return ds_vars_css(themed=True) + font_links()


def fonts_dir() -> Path:
    import stocks.web

    return Path(stocks.web.__file__).parent / "assets" / "fonts"


class Refresh:
    """One refresh at a time, in a thread; its step and outcome for polling."""

    def __init__(self, days: int) -> None:
        self.days = days
        self._lock = threading.Lock()
        self.running = False
        self.step = ""
        self.started = 0.0
        self.error = ""
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return False
            self.running, self.step, self.error = True, "accounts", ""
            self.started = time.time()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def if_stale(self, data: dict) -> bool:
        """Start one if `data` is past STALE_S, at most once per STALE_S.

        The second limit keeps a refresh that keeps failing (gcloud signed
        out, bucket down) from being retried on every read of the page.
        """
        if not collect.stale(data) or time.time() - self.started < collect.STALE_S:
            return False
        return self.start()

    def _run(self) -> None:
        try:
            collect.snapshot(self.days, progress=self._step)
        except Exception as exc:  # noqa: BLE001 — reported to the page instead
            self.error = f"{type(exc).__name__}: {exc}"[:500]
        finally:
            with self._lock:
                self.running, self.step = False, ""

    def _step(self, step: str) -> None:
        self.step = step

    def status(self) -> dict:
        return {
            "running": self.running,
            "step": self.step,
            "elapsed": round(time.time() - self.started, 1) if self.running else 0,
            "error": self.error,
        }


def create(days: int = collect.DAYS, dist: Path = DIST) -> FastAPI:
    app = FastAPI(title="MyBrainStock backoffice", docs_url=None, redoc_url=None)
    refresh = Refresh(days)
    app.state.refresh = refresh

    @app.get("/api/snapshot")
    def snapshot() -> dict:
        data = collect.cached()
        if data is None:
            refresh.start()
            raise HTTPException(status_code=404, detail="no snapshot yet; refreshing")
        # The old one is served meanwhile; the page follows the refresh.
        refresh.if_stale(data)
        return data

    @app.post("/api/refresh", status_code=202)
    def start_refresh() -> dict:
        refresh.start()
        return refresh.status()

    @app.get("/api/head", include_in_schema=False)
    def tokens() -> HTMLResponse:
        """What `npm run dev` puts at the marker, as the built page gets it."""
        return HTMLResponse(head())

    @app.get("/api/status")
    def status() -> dict:
        return refresh.status()

    app.mount("/lp/fonts", StaticFiles(directory=fonts_dir()), name="fonts")
    if (dist / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
        tokens = head()

        @app.get("/{_path:path}", include_in_schema=False)
        def page(_path: str) -> HTMLResponse:
            if _path.startswith("api/"):
                raise HTTPException(status_code=404)
            # Read per request: a rebuild of web/ shows on the next reload.
            html = (dist / "index.html").read_text(encoding="utf-8")
            return HTMLResponse(
                html.replace(MARKER, tokens, 1), headers={"Cache-Control": "no-cache"}
            )

    return app
