"""`uv run backoffice` — read production, serve the page on this machine."""

from __future__ import annotations

import argparse
import os
import sys
import webbrowser

from backoffice import collect


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="backoffice", description=__doc__)
    parser.add_argument("--port", type=int, default=8600)
    parser.add_argument("--days", type=int, default=collect.DAYS)
    parser.add_argument(
        "--refresh", action="store_true", help="rebuild the snapshot before serving"
    )
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    parser.add_argument(
        "--once",
        action="store_true",
        help="rebuild the snapshot, print the totals and exit",
    )
    args = parser.parse_args(argv)

    # The app reads secrets.toml from the working directory and its data
    # folder from the repo: run where the app runs.
    from stocks.config import PROJECT_ROOT

    os.chdir(PROJECT_ROOT)
    collect.guard()
    print(
        f"accounts from: {collect.source()}"
        + (
            ""
            if collect.source() == "bucket"
            else "  (no [storage] keys here: this checkout's data/users, not production)"
        ),
        file=sys.stderr,
    )

    if args.refresh or args.once:
        data = collect.snapshot(
            args.days, progress=lambda s: print(f"… {s}", file=sys.stderr)
        )
        logs = data["logs"]
        print(
            f"logs: {logs['status']} · {logs['lines']} lines since {logs['oldest'][:10]}"
            + (f" · {logs['error']}" if logs["error"] else ""),
            file=sys.stderr,
        )
        if args.once:
            import json

            print(json.dumps(data["totals"], indent=2))
            return

    import uvicorn

    from backoffice.server import create

    url = f"http://127.0.0.1:{args.port}/"
    if not args.no_open:
        webbrowser.open(url)
    uvicorn.run(create(args.days), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
