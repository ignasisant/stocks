"""Command-line interface: `stocks update | alerts | dashboard`."""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
from datetime import UTC
from pathlib import Path

from stocks import obs


def cmd_update(args: argparse.Namespace) -> None:
    from stocks.config import tickers as watchlist_tickers
    from stocks.data.fetch import fetch_many, save_history

    tickers = watchlist_tickers()
    frames = fetch_many(tickers, period=args.period)  # one bulk download
    for t in tickers:
        df = frames.get(t)
        if df is None:
            print(f"{t}: no data")
            continue
        path = save_history(t, df)
        print(f"{t}: {len(df)} rows -> {path}")


def cmd_alerts(args: argparse.Namespace) -> None:
    if args.all_users:
        from stocks.notify.fanout import run_alerts_fanout

        status = run_alerts_fanout()
        if not status:
            print("no subscribers with alerts")
            return
        for label, result in status.items():
            print(f"{obs.pseudonym(label)}: {result}")
        return

    from stocks.notify.alerts import check_all

    lines = [str(h) for h in check_all()]

    if args.earnings_days:
        from stocks.data.earnings import upcoming

        for e in upcoming(within_days=args.earnings_days):
            lines.append(f"EARNINGS {e.ticker} in {e.days_until}d ({e.date})")

    if not lines:
        print("no alerts triggered")
        return

    if args.deliver:
        from stocks.notify.deliver import deliver

        status = deliver(lines, subject="Stock alerts")
        print("\ndelivery: " + ", ".join(f"{k}={v}" for k, v in status.items()))
    else:
        for line in lines:
            print(f"ALERT {line}")


def cmd_sector_scan(args: argparse.Namespace) -> None:
    """Build tonight's sector cohorts. Market-wide, so no account fan-out."""
    from stocks.analysis.sectors import SCAN_FILE, SECTORS, run_scan
    from stocks.chat import sector_ai

    names = tuple(args.sector or ())
    unknown = [s for s in names if s not in SECTORS]
    if unknown:
        raise SystemExit(f"unknown sector(s): {', '.join(unknown)}")
    propose = None if args.no_widen else sector_ai.widen
    status = run_scan(names, propose=propose, dry_run=args.dry_run)
    for sector, result in status.items():
        print(f"{sector}: {result}")
    if args.publish and not args.dry_run:
        _check_published(SCAN_FILE)


def cmd_sector_funds(args: argparse.Namespace) -> None:
    """Refresh the sector funds' stored profiles. Market-wide, no fan-out."""
    from stocks.analysis.sector_funds import FUNDS_FILE, refresh

    status = refresh(dry_run=args.dry_run)
    for symbol, result in status.items():
        print(f"{symbol}: {result}")
    if not any(result == "ok" for result in status.values()):
        raise SystemExit("no fund profile came back: the stored file was kept")
    if args.publish and not args.dry_run:
        _check_published(FUNDS_FILE)


def _check_published(path) -> None:
    """Fail the run unless the bucket holds the file it just wrote (`--publish`).

    A scan job's only product is that shared file; written locally and lost
    with the runner, it is a green run every reader never sees."""
    from stocks import storage

    try:
        key = storage.published(path)
    except Exception as exc:  # noqa: BLE001 — every cause is the same failed run
        raise SystemExit(f"not published: {exc}") from exc
    print(f"published: {storage.bucket()}/{key}")


def cmd_holdings_13f(args: argparse.Namespace) -> None:
    """Keep the SEC 13F holders index current (data/thirteenf.py): the newest
    quarterly data set when there is one, then CUSIP -> ticker for as many
    names as the time budget allows. Cheap when nothing is new."""
    from stocks.data import frames, thirteenf

    print(f"13F index: {thirteenf.build(force=args.force)}")
    done, left = thirteenf.resolve(budget_s=args.budget_s)
    print(f"tickers mapped: {done}, still open: {left}")
    print(f"frames: {frames.ensure().get('fetched') or 'none'}")


def cmd_crypto_scan(args: argparse.Namespace) -> None:
    """Tonight's crypto market figures. Market-wide, so no account fan-out."""
    from stocks.analysis.crypto_scan import SCAN_FILE, run_scan

    for part, result in run_scan(dry_run=args.dry_run).items():
        print(f"{part}: {result}")
    if args.publish and not args.dry_run:
        _check_published(SCAN_FILE)


def cmd_today_market(args: argparse.Namespace) -> None:
    """This morning's shared market read for the Today page. Market-wide."""
    from datetime import date

    from stocks.chat.today_market import run

    day = date.fromisoformat(args.day) if args.day else None
    langs = tuple(args.lang) if args.lang else ("es", "en")
    for part, result in run(day, langs, dry_run=args.dry_run).items():
        print(f"{part}: {result}")


def cmd_shorts(args: argparse.Namespace) -> None:
    """Refresh the short-selling registers (AFM, BaFin, FCA) and FINRA volume."""
    from stocks.data import shorts

    for part, result in shorts.refresh(force=args.force).items():
        print(f"{part}: {result}")


def cmd_nudge(args: argparse.Namespace) -> None:
    """Remind the accounts with push on that went quiet (notify/nudge.py)."""
    from stocks.notify.nudge import run_nudge_fanout

    status = run_nudge_fanout(dry_run=args.dry_run)
    if not status:
        print("no accounts with push notifications on")
        return
    for label, result in status.items():
        print(f"{obs.pseudonym(label)}: {result}")


def cmd_weekly_email(args: argparse.Namespace) -> None:
    """Render one account's Friday email, or send one copy (notify/weekly_email.py).

    The schedule sends the real ones; this is the look before it does. With
    --to the copy goes to that address, whatever the account's switch says.
    """
    from datetime import date

    from stocks import accounts
    from stocks.notify import weekly_email
    from stocks.notify.schedule import _roster

    roster = dict(_roster())
    paths = roster.get(args.user)
    if paths is None:
        have = ", ".join(sorted(roster)) or "none"
        raise SystemExit(f"unknown user {args.user!r}; have: {have}")
    accounts.restore_account(paths, seed=False)
    prefs = accounts.load_prefs(paths.prefs)
    day = date.fromisoformat(args.day) if args.day else date.today()
    if args.to:
        print(weekly_email.send_for(args.user, paths, prefs, day, to=args.to,
                                    base_url=args.base_url))
        return
    email = weekly_email.compose(args.user, paths, prefs, day,
                                 base_url=args.base_url)
    if isinstance(email, str):
        raise SystemExit(f"no email: {email}")
    print(f"To: {email.to or '(no address)'}\nSubject: {email.subject}\n"
          f"Preheader: {email.preheader}\n\n{email.text}")
    if args.out:
        Path(args.out).write_text(email.html, encoding="utf-8")
        print(f"\nhtml -> {args.out}")


def cmd_notify_test(args: argparse.Namespace) -> None:
    """Send a test notification down the real delivery paths.

    Two paths, because they read different config and fail differently:

      no flags        the env-configured channels — exactly what
                      `alerts --deliver` uses (SMTP_*).
      --all-users     the per-account fan-out the scheduled runs use:
      / --user LABEL  a Web Push to every device each account subscribed on
                      the Profile page, in its own language.

    Nothing is computed and no state is written, so it is safe to run against
    production data (that is the point — it proves the deploy's push key and
    the bucket roster, not the analytics).
    """
    from stocks.i18n import DEFAULT_LANG, translate

    if args.all_users or args.user:
        from stocks.notify import links, webpush
        from stocks.notify.fanout import iter_all_users

        if not webpush.configured():
            raise SystemExit(
                "no push key: set WEBPUSH_PRIVATE_KEY (env) or [webpush] "
                "private_key (secrets.toml)"
            )
        users = iter_all_users()
        if args.user:
            users = [u for u in users
                     if args.user in (u.label, obs.pseudonym(u.label))]
            if not users:
                have = ", ".join(sorted(obs.pseudonym(u.label) for u in iter_all_users()))
                raise SystemExit(f"unknown user {args.user!r}; have: {have}")
        reached = [(u, webpush.devices(u.push_path)) for u in users]
        reached = [(u, n) for u, n in reached if n]
        if not reached:
            print("no accounts with push on (Settings → Notifications)")
            return
        for user, devices in reached:
            message = {
                "title": "MyBrainStock",
                "body": translate("notify.test_message", user.lang),
                "url": links.path("profile", tab="notify"),
                "tag": "test",
            }
            muted = [
                kind
                for kind in ("briefing", "alerts")
                if not user.prefs.get(f"notify_{kind}", True)
            ]
            note = f" (notify_{'/'.join(muted)} off)" if muted else ""
            if args.dry_run:
                who = obs.pseudonym(user.label)
                print(f"{who} -> {devices} device(s) [{user.lang}]{note}: "
                      f"{message['body']}")
                continue
            took = webpush.send_all(user.push_path, message, topic="test")
            print(f"{obs.pseudonym(user.label)}: {took}/{devices} device(s){note}")
        return

    from stocks.notify.deliver import configured_channels, deliver

    text = translate("notify.test_message", DEFAULT_LANG)
    print("configured channels: " + ", ".join(configured_channels()))
    if args.dry_run:
        print(text)
        return
    status = deliver([text], subject="MyBrainStock test")
    print("\ndelivery: " + ", ".join(f"{k}={v}" for k, v in status.items()))


def _parse_kv(items: list[str] | None) -> list[tuple[str, float]]:
    """Parse repeated 'metric=value' filter args into (metric, value) pairs."""
    pairs = []
    for item in items or []:
        key, sep, val = item.partition("=")
        if not sep:
            raise SystemExit(f"filter must be metric=value, got {item!r}")
        pairs.append((key.strip(), float(val)))
    return pairs


def cmd_screen(args: argparse.Namespace) -> None:
    from stocks.analysis.screener import (
        DEFAULT_COLUMNS,
        Filter,
        apply_filters,
        fetch_metrics_many,
        format_frame,
        metrics_frame,
        rank,
    )
    from stocks.config import tickers as watchlist_tickers

    metrics = fetch_metrics_many(watchlist_tickers(), drop_funds=True)
    df = metrics_frame(metrics)

    filters = [Filter(k, "min", v) for k, v in _parse_kv(args.min)]
    filters += [Filter(k, "max", v) for k, v in _parse_kv(args.max)]
    df = apply_filters(df, filters)

    if args.sort:
        df = rank(df, args.sort, ascending=args.asc)
    if args.top:
        df = df.head(args.top)
    if not args.all:
        df = df[[c for c in DEFAULT_COLUMNS if c in df.columns]]

    if df.empty:
        print("no tickers pass the screen")
        return
    print(format_frame(df).to_string())
    print(f"\n{len(df)} tickers. Percent thresholds are fractions (0.15 = 15%).")


def cmd_earnings(args: argparse.Namespace) -> None:
    from stocks.data.earnings import upcoming

    events = upcoming(within_days=args.days)
    if not events:
        print(f"no earnings in the next {args.days} days")
        return
    print(f"Upcoming earnings (next {args.days} days):")
    for e in events:
        print(f"  {e.date}  T-{e.days_until:>3}d  {e.ticker}")


def cmd_portfolio(args: argparse.Namespace) -> None:
    from stocks.analysis.portfolio import (
        effective_positions,
        top_n_weight,
    )

    rep = _portfolio_report(args.period)
    weights = rep.weights
    print(f"Portfolio ({len(weights)} names, {args.period} window)\n")

    print("Risk:")
    print(f"  Annualised return : {rep.cagr * 100:6.1f}%")
    print(f"  Annualised vol    : {rep.volatility * 100:6.1f}%")
    print(f"  Max drawdown      : {rep.max_drawdown * 100:6.1f}%")
    for b in rep.bench_returns:
        print(f"  Beta vs {b:<4}      : {rep.beta_vs(b):6.2f}")

    print("\nConcentration:")
    print(f"  Top 5 weight      : {top_n_weight(weights, 5) * 100:6.1f}%")
    print(f"  Effective names   : {effective_positions(weights):6.1f}")

    for key in ("sector", "country", "currency"):
        alloc = rep.allocation(key)
        print(f"\nAllocation by {key}:")
        for label, w in alloc.items():
            print(f"  {label:<28} {w * 100:5.1f}%")


def _portfolio_report(period: str):
    from stocks.analysis.portfolio import analyze

    return analyze(period=period)


def cmd_search(args: argparse.Namespace) -> None:
    from stocks.data.edgar import search_companies

    matches = search_companies(" ".join(args.query), limit=args.limit)
    if not matches:
        print("no matches in the SEC ticker map (US listings only)")
        return
    for ticker, name in matches:
        print(f"{ticker:8s} {name}")


def cmd_favorites(args: argparse.Namespace) -> None:
    from stocks.config import favorites

    favs = favorites()
    if not favs:
        print("no favorites (set `favorite: true` on a watchlist entry)")
        return
    for h in favs:
        print(f"⭐ {h.ticker:8s} {h.name}")


def cmd_tv(args: argparse.Namespace) -> None:
    from stocks.data.tradingview import (
        DEFAULT_TIMEFRAMES,
        INTRADAY_INTERVALS,
        consensus,
        consensus_multi,
    )

    ticker = args.ticker.upper()
    miss = (
        f"{ticker}: no TradingView data "
        "(map non-US names under `tv:` in watchlist.yaml; "
        "install with `pip install 'stocks[tv]'`)"
    )

    def fmt(c) -> str:
        return (
            f"  {c.interval:<4} {c.recommendation or 'n/a':<11} "
            f"score {c.score:+.2f}  (buy {c.buy} / neu {c.neutral} / sell {c.sell})"
            f"  MA {c.ma or '-'} OSC {c.osc or '-'}"
        )

    if args.multi:
        frames = consensus_multi(ticker)
        if not frames:
            print(miss)
            return
        print(f"{ticker} TradingView consensus (multi-timeframe):")
        for iv in DEFAULT_TIMEFRAMES:
            if iv in frames:
                print(fmt(frames[iv]))
        return

    c = consensus(ticker, interval=args.interval)
    if c is None:
        print(miss)
        return
    tag = "intraday" if args.interval in INTRADAY_INTERVALS else "consensus"
    print(f"{ticker} TradingView {tag} @ {args.interval}:")
    print(fmt(c))


def cmd_dashboard(args: argparse.Namespace) -> None:
    # web/server.py is the ASGI entry point: the landing, the React app and the
    # API. A plain Starlette app, so any ASGI server runs it.
    cmd = [sys.executable, "-m", "uvicorn", "stocks.web.server:app",
           "--host", args.host, "--port", str(args.port),
           # stocks.obs already logs every request, with its latency.
           "--no-access-log"]
    # From the repo root whatever the caller's directory: the secrets file is
    # looked up as `secrets.toml` relative to the working directory,
    # and a server started from `frontend/app` boots with no sign-in at all.
    from stocks.config import PROJECT_ROOT

    env = dict(os.environ)
    # Whose account the page shows: production's while the backend here is
    # the one it runs, else this checkout's copy (web/upstream.py decides, in
    # the worker, so a --reload after a Python edit decides again).
    env["STOCKS_API_UPSTREAM"] = args.api
    vite = None
    if args.reload:
        cmd += ["--reload", "--reload-dir", str(Path(__file__).parent)]
        if not args.bundle:
            vite = _start_vite(PROJECT_ROOT / "frontend" / "app", env)
    # A SIGTERM (`kill`, a supervisor) would end this process without
    # unwinding and leave its children holding their ports; as an exit it
    # unwinds into the `finally`. Which asks rather than kills: uvicorn's
    # reloader SIGKILLed leaves its worker serving the port on its own.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"MyBrainStock at http://{args.host}:{args.port}/")
    children = [c for c in (vite, subprocess.Popen(cmd, cwd=PROJECT_ROOT, env=env)) if c]
    try:
        children[-1].wait()
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            child.wait()


def _start_vite(app: Path, env: dict[str, str]) -> subprocess.Popen | None:
    """The frontend's dev server, for a `dashboard --reload`; None without Node.

    `--reload` restarts uvicorn on a Python change, but the page is the
    committed bundle, which only `npm run build` rewrites: every frontend edit
    stayed invisible at :8501 until somebody remembered to build. With Vite
    running, the server sends the document with its modules pointed at it
    (`_dev_document` in web/server.py), so :8501 draws the source on disk and
    hot-reloads it, and the committed bundle changes only when it is built on
    purpose. `STOCKS_VITE` tells both sides where it listens: uvicorn's worker
    inherits it, and `vite.config.ts` makes it the origin of the URLs it
    writes. A free port rather than a fixed one: a second Vite, for
    screenshots or another checkout, may already hold the usual ones.
    """
    binary = app / "node_modules" / ".bin" / "vite"
    if not binary.is_file():
        print("No frontend/app/node_modules (npm --prefix frontend/app ci): "
              "serving the committed bundle, which only `npm run build` updates")
        return None
    with socket.socket() as probe:
        probe.bind(("localhost", 0))
        port = probe.getsockname()[1]
    env["STOCKS_VITE"] = f"http://localhost:{port}"
    print(f"Frontend live from {app} under Vite (:{port}), not the committed bundle")
    return subprocess.Popen(
        [str(binary), "--port", str(port), "--strictPort", "--clearScreen", "false"],
        cwd=app, env=env,
    )


def _print_fund(profile) -> None:
    """A fund's own numbers, the way `fundamentals` prints a company's."""
    from stocks.formatting import compact_money, pct

    print(f"{profile.ticker}  {profile.name}")
    meta = " · ".join(
        x for x in (profile.legal_type, profile.category, profile.family) if x
    )
    if meta:
        print(f"  {meta}")
    aum = compact_money(profile.aum) if profile.aum else "n/a"
    print(
        f"  expense ratio {pct(profile.expense_ratio)}"
        f"   size {aum}"
        f"   yield {pct(profile.dividend_yield)}"
        f"   turnover {pct(profile.turnover)}"
    )
    if profile.bond_duration:
        print(
            f"  duration {profile.bond_duration:.2f}y"
            f"   maturity {profile.bond_maturity or float('nan'):.2f}y"
        )
    if profile.asset_classes:
        mix = " · ".join(f"{k} {v * 100:.1f}%" for k, v in profile.asset_classes)
        print(f"  asset mix: {mix}")
    if profile.sectors:
        print("\n  sector exposure")
        for label, weight in profile.sectors:
            print(f"    {label:<24} {weight * 100:>5.1f}%")
    if profile.holdings:
        print(
            f"\n  top {len(profile.holdings)} holdings"
            f" ({profile.disclosed_weight * 100:.1f}% of the fund)"
        )
        for h in profile.holdings:
            print(f"    {h.symbol:<8} {h.name[:38]:<38} {h.weight * 100:>5.2f}%")


def cmd_fund(args: argparse.Namespace) -> None:
    from stocks.data.funds import fetch_profile

    ticker = args.ticker.upper()
    profile = fetch_profile(ticker)
    if profile is None:
        print(
            f"{ticker} is not a fund (or Yahoo doesn't quote it) — "
            "use `stocks fundamentals` for a company."
        )
        return
    _print_fund(profile)


def cmd_fundamentals(args: argparse.Namespace) -> None:
    from stocks.analysis.fundamentals import comparables_table
    from stocks.analysis.screener import fetch_metrics_many
    from stocks.data.funds import fetch_profile

    # A fund has none of the KPIs below; printing a column of n/a instead of
    # what it does have would be the wrong kind of honest.
    if profile := fetch_profile(args.ticker):
        _print_fund(profile)
        return

    tickers = [args.ticker.upper()]
    tickers += [p.strip().upper() for p in args.peers.split(",") if p.strip()]
    metrics = fetch_metrics_many(tickers)  # concurrent, order-preserving
    print(comparables_table(metrics).to_string())

    if args.eur:
        from stocks.data.fx import usd_eur

        rate, as_of = usd_eur()
        print(f"\nFX USD->EUR (ECB spot, {as_of}): {rate:.4f}")

    if args.check:
        from stocks.data.edgar import cross_check

        print("\nSEC EDGAR cross-check (latest 10-K, USD):")
        for t, m in zip(tickers, metrics, strict=True):
            try:
                facts = cross_check(t)
            except Exception as exc:
                print(f"  {t}: EDGAR unavailable ({exc}) — set EDGAR_USER_AGENT in .env")
                continue
            rev = facts["revenue"]
            if rev is None:
                print(f"  {t}: not found on EDGAR (non-US filer?)")
                continue
            end, val = rev
            print(f"  {t}: revenue {val / 1e9:,.1f}B (FY end {end})", end="")
            ni = facts["net_income"]
            if ni:
                print(f", net income {ni[1] / 1e9:,.1f}B", end="")
            print(f"  [yfinance net margin {m.get('net_margin')}]")

    print(
        "\nnote: yfinance loads, EDGAR verifies. PEG is consensus-level "
        "data — cross-check before use."
    )


def cmd_value(args: argparse.Namespace) -> None:
    from stocks.analysis.valuation import summarize
    from stocks.data.funds import is_fund

    ticker = args.ticker.upper()
    # A DCF discounts a business's cash flows. A fund has none of its own —
    # its price is its holdings' — so there is nothing here to value.
    if is_fund(ticker):
        print(
            f"{ticker} is a fund — a DCF needs a business's cash flows. "
            f"Use `stocks fund {ticker}`, or value its holdings."
        )
        return
    data = _valuation_gather(ticker, args)
    price = data["price"]
    cons = data["consensus"]

    if cons is not None and cons.target_mean is not None:
        rmean = f"{cons.rating_mean:.2f}" if cons.rating_mean is not None else "n/a"
        print(f"=== {ticker} analyst consensus [consensus — cross-check] ===")
        print(f"  rating:        {cons.rating or 'n/a'} (mean {rmean})")
        print(f"  price target:  {cons.target_low:.2f} / {cons.target_mean:.2f} / "
              f"{cons.target_high:.2f} (low/mean/high)")
        if cons.target_upside is not None:
            print(f"  target upside: {_ret(cons.target_upside)} vs price {price:.2f}")
        print(f"  next-FY EPS:   {cons.eps_next_fy} "
              f"(growth {_ret(cons.eps_growth_next_fy)})")
        print(f"  next-FY rev:   growth {_ret(cons.rev_growth_next_fy)}\n")

    inp = data["inputs"]
    if inp is None:
        print(f"{ticker}: no DCF — free cash flow or share count unavailable "
              "(negative/missing FCF is common for early-growth names).")
        return

    base_growth = args.growth if args.growth is not None else data["base_growth"]
    if base_growth is None:
        raise SystemExit(
            "no growth starting point (no consensus, no 5y CAGR) — pass --growth"
        )

    exit_note = f" · exit x{args.exit_multiple:g}" if args.exit_multiple else ""
    print(f"=== {ticker} DCF fair value [derived — assumptions are yours] ===")
    print(f"  FCF0 {inp.fcf0 / 1e9:,.2f}B · shares {inp.shares / 1e9:,.2f}B · "
          f"net cash {inp.net_cash / 1e9:,.2f}B")
    print(f"  discount {inp.discount_rate * 100:.1f}% · "
          f"terminal {inp.terminal_growth * 100:.1f}% · horizon {inp.years}y · "
          f"base growth {base_growth * 100:.1f}%{exit_note}\n")

    summary = summarize(
        inp, price, base_growth, spread=args.spread, exit_multiple=args.exit_multiple
    )
    results, cases = summary["results"], summary["cases"]

    print(f"  {'':5s} {'growth':>8s} {'fair val':>10s} "
          f"{'upside':>9s} {'ann.':>8s} {'term%':>7s}")
    for name in ("bear", "base", "bull"):
        r = results[name]
        tot = (r.fair_value / price - 1) if price else None
        can_ann = price and r.fair_value > 0
        ann = (r.fair_value / price) ** (1 / inp.years) - 1 if can_ann else None
        print(f"  {name:5s} {cases[name] * 100:>7.1f}% {r.fair_value:>10.2f} "
              f"{_ret(tot):>9s} {_ret(ann):>8s} {r.terminal_weight * 100:>6.0f}%")

    if not price:
        print("\n(no cached price — run `stocks update` for return/upside figures)")
    else:
        weighted = summary["weighted"]
        print(f"\n  probability-weighted (25/50/25): "
              f"fair value {weighted['fair_value']:.2f}, "
              f"total {_ret(weighted['total'])}, "
              f"annualized {_ret(weighted['annualized'])}")
        print(f"  margin of safety (base): {_ret(summary['mos'])}")
        implied = summary["implied"]
        if implied is not None:
            print(f"  reverse-DCF: price implies {implied * 100:.1f}% constant FCF "
                  f"growth — beatable? compare to base {base_growth * 100:.1f}%")

    print("\nnote: derived scaffold — terminal value dominates, so treat the "
          "terminal% column as a confidence gauge. Not advice.")


def _ret(x: float | None) -> str:
    """Signed percent string for a return/growth fraction; 'n/a' when missing."""
    from stocks.formatting import pct

    return pct(x, signed=True)


def _valuation_gather(ticker: str, args: argparse.Namespace) -> dict:
    from stocks.analysis.valuation import gather

    return gather(
        ticker,
        discount_rate=args.discount,
        terminal_growth=args.terminal_growth,
        years=args.years,
    )


def cmd_tx(args: argparse.Namespace) -> None:
    from stocks.portfolio.ledger import Transaction, add, all_transactions, import_csv

    if args.tx_command == "add":
        tx = Transaction(
            date=args.date,
            ticker=args.ticker,
            action=args.action,
            quantity=args.qty,
            price=args.price,
            currency=args.currency,
            fee=args.fee,
            note=args.note,
        )
        tx_id = add(tx)
        print(f"added #{tx_id}: {tx.date} {tx.ticker} {tx.action} "
              f"{tx.quantity}@{tx.price}")
    elif args.tx_command == "import":
        n = import_csv(Path(args.file))
        print(f"imported {n} transactions from {args.file}")
    elif args.tx_command in ("statement", "revolut"):
        _tx_statement(Path(args.file), commit=args.commit)
    else:  # list
        txs = all_transactions()
        if not txs:
            print("no transactions (add with `stocks tx add ...`)")
            return
        for t in txs:
            print(
                f"#{t.id:<4} {t.date}  {t.ticker:8s} {t.action:9s} "
                f"{t.quantity:>10.4f} @ {t.price:>10.2f} {t.currency} fee {t.fee:.2f}"
            )


def _tx_statement(path: Path, *, commit: bool) -> None:
    """Parse + validate a broker statement; write only on --commit.

    The parser is the one the Import page and the chat would pick
    (`autodetect.detect`), without the model fallback: a file no parser owns
    is reported, never guessed at."""
    from datetime import datetime

    from stocks.data import fetch
    from stocks.portfolio import autodetect, last_import
    from stocks.portfolio.ledger import add_many, all_transactions
    from stocks.portfolio.validate import known_tickers, validate

    detected = autodetect.detect(path.name, path.read_bytes())
    result = detected.result
    if detected.label:
        print(f"read as {detected.label}")

    v = validate(
        result, all_transactions(), known=known_tickers(), splits=fetch.splits
    )
    print(f"{path.name}: {v.summary}, {len(result.skipped)} skipped by design")
    for c in v.rejected:
        why = "; ".join(i.message for i in c.errors)
        print(f"  🚫 {c.tx.date} {c.tx.ticker:8s} {c.tx.action:9s} — {why}")
    for c in v.flagged:
        why = "; ".join(i.message for i in c.warnings)
        print(f"  ⚠️  {c.tx.date} {c.tx.ticker:8s} {c.tx.action:9s} — {why}")
    if not commit:
        print("dry run — pass --commit to write the importable rows to the ledger")
        return
    ids = add_many(v.importable)
    last_import.save(
        last_import.ImportRecord(
            filename=path.name,
            imported_at=datetime.now(UTC).isoformat(timespec="seconds"),
            tx_ids=ids,
        )
    )
    print(f"committed {len(ids)} transactions; "
          f"ledger now holds {len(all_transactions())}")


def cmd_positions(args: argparse.Namespace) -> None:
    from stocks.analysis.portfolio import market_values
    from stocks.portfolio.ledger import all_transactions
    from stocks.portfolio.positions import build

    ccy = args.currency.upper()
    positions, _ = build(all_transactions(), base=ccy)
    if not positions:
        print("no open positions")
        return
    try:
        values = market_values(positions, base=ccy)  # one bulk price+FX pass
    except Exception as exc:
        # Throttled by Yahoo: print the book at cost with the value columns
        # blank rather than dying on a traceback.
        print(f"warning: prices unavailable ({type(exc).__name__}) — "
              "value and P/L columns left blank")
        values = {}
    print(f"{'TICKER':8s} {'QTY':>10s} {f'COST {ccy}':>12s} "
          f"{f'VALUE {ccy}':>12s} {f'P/L {ccy}':>12s}")
    total_cost = total_value = 0.0
    for p in positions:
        value = values.get(p.ticker)
        total_cost += p.cost
        vstr = f"{value:>12,.0f}" if value is not None else f"{'n/a':>12s}"
        plstr = f"{value - p.cost:>12,.0f}" if value is not None else f"{'n/a':>12s}"
        if value is not None:
            total_value += value
        print(f"{p.ticker:8s} {p.quantity:>10.4f} {p.cost:>12,.0f} {vstr} {plstr}")
    print("-" * 58)
    print(f"{'TOTAL':8s} {'':>10s} {total_cost:>12,.0f} {total_value:>12,.0f} "
          f"{total_value - total_cost:>12,.0f}")


def cmd_realized(args: argparse.Namespace) -> None:
    from stocks.portfolio.ledger import all_transactions
    from stocks.portfolio.positions import build

    ccy = args.currency.upper()
    _, realized = build(all_transactions(), base=ccy)
    if args.year:
        realized = [s for s in realized if int(s.sell_date[:4]) == args.year]
    if not realized:
        print("no realized sales")
        return
    for s in realized:
        print(
            f"{s.ticker:8s} buy {s.buy_date} sell {s.sell_date} "
            f"qty {s.quantity:.4f}  cost {s.cost:,.0f}  "
            f"proceeds {s.proceeds:,.0f}  gain {s.gain:>+,.0f} {ccy}"
        )
    print(
        f"\ntotal realized gain: "
        f"{sum(s.gain for s in realized):>+,.0f} {ccy}"
    )


def cmd_tax(args: argparse.Namespace) -> None:
    """Realized-gains summary under one jurisdiction's rules.

    The ledger is replayed in the jurisdiction's own currency (EUR for Spain,
    USD for the US, CAD for Canada) because the cost basis is a per-transaction
    conversion, not something you can convert once at the end — and under its
    own matching rule, since FIFO, LIFO and an averaged cost base give
    different gains on identical trades.
    """
    from datetime import date

    from stocks.analysis.portfolio import market_values
    from stocks.data.funds import is_fund
    from stocks.data.fx import rate_on
    from stocks.portfolio import dividends, tax
    from stocks.portfolio.ledger import all_transactions
    from stocks.portfolio.positions import build

    jur = tax.get(args.jurisdiction)
    ccy = jur.currency
    txs = all_transactions()
    settings = tax.TaxSettings(
        filing_status=args.filing_status,
        other_income=args.other_income,
        include_niit=args.niit,
        church_tax_rate=args.church_tax,
        subnational_rate=args.subnational_rate,
        # Classified from the learned quoteType cache, never a live fetch: the
        # German partial exemption needs to know which holdings are funds.
        # Under the replay's own labels, since that is what a sale carries.
        fund_tickers=frozenset(
            t.upper() for t in tax.labels(txs) if is_fund(t, fetch=False)
        ),
    )
    # The jurisdiction's own share-identification rule, not the app default.
    positions, realized = build(txs, base=ccy, matching=jur.matching,
                                switches=jur.defers_fund_switches)
    buy_dates = tax.buy_dates(txs)

    paid = dividends.payments(txs, base=ccy) if jur.dividends_in_base else []
    ty = jur.fiscal_year(realized, args.year, buy_dates, settings, paid)
    print(f"=== {jur.code} realized result — FY {jur.year_label(ty.year)} ===")
    print(f"realized gains:        {ty.realized_gain:>12,.0f} {ccy}")
    print(f"realized losses:       {ty.realized_loss:>12,.0f} {ccy}")
    if ty.disallowed_loss:
        print(f"  of which disallowed: {ty.disallowed_loss:>12,.0f} {ccy}"
              " (repurchase rule)")
    print(f"deductible losses:     {ty.deductible_loss:>12,.0f} {ccy}")
    if ty.recovered_loss:
        print(
            f"recovered losses:      {ty.recovered_loss:>12,.0f} {ccy}"
            " (replacement sold)"
        )
    for kpi in ty.kpis():
        if kpi.key in ("net_taxable", "estimated_tax", "carryforward_loss"):
            continue  # printed below, in a fixed order
        print(f"{kpi.key.replace('_', ' ') + ':':<22} {kpi.value:>12,.0f} {ccy}")
    print(f"net taxable:           {ty.net_taxable:>12,.0f} {ccy}")
    print(f"estimated tax:         {ty.estimated_tax:>12,.0f} {ccy}")
    if ty.carryforward_loss:
        years = jur.carryforward_years
        span = f"{years} years" if years else "indefinite"
        print(f"loss carryforward:     {ty.carryforward_loss:>12,.0f} {ccy} ({span})")

    # Reporting thresholds are jurisdiction-currency amounts; the priced book
    # comes back in EUR, so a non-EUR jurisdiction converts at spot.
    try:
        values = market_values(positions)  # one bulk price+FX pass
    except Exception:
        values = {}  # throttled: every position falls back to its cost below
    foreign = sum(values.get(p.ticker) or p.cost for p in positions)
    if ccy != "EUR":
        try:
            foreign *= float(rate_on(date.today(), "EUR", ccy))
        except Exception:
            foreign = 0.0  # FX down: skip the flags rather than mis-state them
    flags = jur.reporting_flags(foreign, settings) if foreign else []
    if flags:
        print()
        for f in flags:
            print(f.message)
    print("\nnote: planning aid, not tax advice. Verify before you file.")


def cmd_dividends(args: argparse.Namespace) -> None:
    from stocks.portfolio.dividends import by_year
    from stocks.portfolio.ledger import all_transactions

    ccy = args.currency.upper()
    years = by_year(all_transactions(), base=ccy)
    if args.year:
        years = {y: d for y, d in years.items() if y == args.year}
    if not years:
        print("no dividends recorded")
        return
    for yr in sorted(years):
        d = years[yr]
        print(f"=== dividends {yr} ===")
        print(f"  gross:       {d.gross:>10,.0f} {ccy}")
        print(f"  withheld:    {d.withheld:>10,.0f} {ccy}")
        print(f"  net:         {d.net:>10,.0f} {ccy}")
        print(f"  creditable:  {d.creditable:>10,.0f} {ccy} (double-tax credit)")
        print(f"  reclaimable: {d.reclaimable:>10,.0f} {ccy} (from source country)")


def cmd_report(args: argparse.Namespace) -> None:
    from datetime import date

    from stocks.analysis.report import gather, render_report
    from stocks.config import load_watchlist
    from stocks.data.funds import is_fund

    ticker = args.ticker.upper()
    # The scaffold's sections are thesis, fundamentals, valuation, risks — all
    # written about a business. Filling them for a wrapper would produce a
    # document that reads authoritative and means nothing.
    if is_fund(ticker):
        print(
            f"{ticker} is a fund — the 7-section scaffold is about a company. "
            f"Use `stocks fund {ticker}` for its cost, basket and exposure."
        )
        return
    peers = [p.strip().upper() for p in args.peers.split(",") if p.strip()]
    name = next(
        (h.name for h in load_watchlist() if h.ticker.upper() == ticker), ""
    )

    data = gather(ticker, peers, eur=args.eur)
    md = render_report(
        ticker=ticker,
        name=name,
        metrics=data["metrics"],
        peers=data["peers"],
        edgar=data["edgar"],
        technicals=data["technicals"],
        as_of=date.today().isoformat(),
        fx=data["fx"],
    )

    out = Path(args.out) if args.out else Path(f"{ticker}_analysis.md")
    out.write_text(md)
    print(f"{ticker}: analysis scaffold -> {out}")

    if args.pdf:
        _to_pdf(out)


def _to_pdf(md_path: Path) -> None:
    """Convert Markdown to PDF via pandoc if present; otherwise say so."""
    import shutil

    if shutil.which("pandoc") is None:
        print("pandoc not found — skipping PDF (install pandoc, or open the .md).")
        return
    pdf_path = md_path.with_suffix(".pdf")
    result = subprocess.run(
        ["pandoc", str(md_path), "-o", str(pdf_path)], capture_output=True, text=True
    )
    if result.returncode == 0:
        print(f"           PDF -> {pdf_path}")
    else:
        print(f"pandoc failed: {result.stderr.strip()}")


def cmd_logs(args: argparse.Namespace) -> None:
    """Read, summarize or snapshot the production logs (see stocks.logs_query)."""
    from stocks import logs_query as lq

    files = [Path(f) for f in (getattr(args, "file", None) or [])]
    level = getattr(args, "level", None)
    if args.logs_command == "errors":
        level = level or "ERROR"

    def fetch(limit: int, *, http: bool | None = None,
              extra: str | None = None) -> list[dict]:
        if files:
            return [e for f in files for e in lq.read_file(f)]
        return lq.read(
            lq.build_filter(
                service=args.service, project=args.project, level=level,
                event=getattr(args, "event", None), user=getattr(args, "user", None),
                grep=getattr(args, "grep", None),
                http=getattr(args, "http", False) if http is None else http,
                revision=getattr(args, "revision", None), extra=extra,
            ),
            project=args.project, freshness=args.since, limit=limit,
        )

    try:
        if args.logs_command == "usage" and not files:
            # Who (the app's events) and what (the access log, minus the
            # probe and the assets) — the rollup reads both streams.
            entries = fetch(args.limit, http=False)
            entries += fetch(args.limit, http=True, extra=lq.USAGE_HTTP_EXTRA)
        elif args.logs_command == "connector" and not files:
            entries = fetch(args.limit, http=False, extra=lq.CONNECTOR_EXTRA)
        elif args.logs_command == "wizard" and not files:
            entries = fetch(args.limit, http=False, extra=lq.WIZARD_EXTRA)
        elif args.logs_command == "shares" and not files:
            entries = fetch(args.limit, http=False, extra=lq.SHARES_EXTRA)
        elif args.logs_command == "installs" and not files:
            entries = fetch(args.limit, http=False, extra=lq.INSTALLS_EXTRA)
        elif args.logs_command == "shots" and not files:
            entries = fetch(args.limit, http=False, extra=lq.SHOTS_EXTRA)
        elif args.logs_command == "stats" and getattr(args, "http", False) and not files:
            # Per-route latency: the access log minus the probe and the assets,
            # which are not routes anyone sits waiting on.
            entries = fetch(args.limit, http=True, extra=lq.USAGE_HTTP_EXTRA)
        else:
            entries = fetch(args.limit)
    except lq.LogsError as exc:
        sys.exit(f"logs: {exc}")

    if args.logs_command == "export":
        out = lq.export(entries, Path(args.out) if args.out else None)
        print(f"{len(entries)} entries -> {out}")
        return
    if args.logs_command == "stats":
        if getattr(args, "http", False):
            print(lq.render_http_stats(lq.http_stats(entries)))
        else:
            print(lq.render_stats(lq.stats(entries, by=args.by), by=args.by))
        return
    if args.logs_command == "usage":
        print(lq.render_usage(lq.usage(entries)))
        return
    if args.logs_command == "funnel":
        print(lq.render_funnel(lq.funnel(entries)))
        return
    if args.logs_command == "connector":
        print(lq.render_connector(lq.connector(entries)))
        return
    if args.logs_command == "wizard":
        print(lq.render_wizard(lq.wizard(entries)))
        return
    if args.logs_command == "shares":
        print(lq.render_shares(lq.shares(entries)))
        return
    if args.logs_command == "installs":
        print(lq.render_installs(lq.installs(entries)))
        return
    if args.logs_command == "shots":
        print(lq.render_shots(lq.shots(entries)))
        return
    if args.logs_command == "skills":
        from stocks.web import feedback

        ratings = feedback.latest_ratings(feedback.stored())
        print(lq.render_skills(lq.skills(entries, ratings)))
        return
    if getattr(args, "json", False):
        for e in entries[::-1]:
            print(json.dumps(e))
        return
    if not entries:
        print("(no entries in range)")
        return
    print(lq.render(entries, show_trace=args.trace))


def cmd_imports(args: argparse.Namespace) -> None:
    """Read the anonymised import diagnostics (stocks.portfolio.diagnostics).

    The failures nobody reported: which broker, which columns, which reason —
    and, for fifteen days, the encrypted file itself (`files`, `fetch`).
    """
    from stocks.portfolio import diagnostics as diag

    if args.imports_command in ("files", "fetch", "expire"):
        _kept_files(args)
        return

    if args.imports_command == "show":
        item = diag.find(args.id)
        if item is None:
            sys.exit(f"imports: no diagnostic {args.id!r}")
        print(json.dumps(item, ensure_ascii=False, indent=2))
        return

    if args.imports_command == "replay":
        _replay_import(args.id)
        return

    items = diag.recent(diag.stored(), hours=args.hours)
    if not args.all:
        # Test accounts and statements that only skipped what they always skip
        # are not failures; `--all` for the ones filed before they were told apart.
        items = [i for i in items
                 if not diag.is_test_account(i.get("user")) and not diag.benign(i)]
    if args.platform:
        items = [i for i in items if i.get("platform") == args.platform]

    if not items:
        print("(no import diagnostics in range)")
        return
    for item in items:
        reasons = item.get("reasons") or {}
        top = next(iter(reasons), item.get("error_type", "-"))
        print(
            f"{item.get('ts', '?')}  {str(item.get('platform', '?')):<14} "
            f"{str(item.get('user', '-')):<34} "
            f"{item.get('imported', 0):>4} ok {item.get('skipped', 0):>4} skip  {top}"
        )
        print(f"    {item.get('id', '')}  {item.get('ext', '?')} "
              f"{item.get('encoding', '?')} delim={item.get('delimiter', '?')!r}")
        if item.get("raw"):
            print(f"    file: {item['raw']}")
    print(f"\n{len(items)} diagnostics")
    for spot in diag.hotspots(items, threshold=1):
        print(f"  {spot['platform']:<14} {spot['count']:>3} failures, "
              f"{spot['readers']} reader(s)  {spot['top_reason']}")


def _kept_files(args: argparse.Namespace) -> None:
    """The encrypted failed statements (stocks.portfolio.failed_files)."""
    import tempfile

    from stocks.config import PROJECT_ROOT
    from stocks.portfolio import failed_files

    if args.imports_command == "expire":
        deleted, failed = failed_files.expire(args.days)
        print(f"expired {deleted} file(s), {failed} failed")
        if failed:
            sys.exit(1)
        return
    if args.imports_command == "files":
        ids = failed_files.kept()
        print("\n".join(ids) if ids else "(no failed statements kept)")
        return
    name = args.id.rsplit("/", 1)[-1].removesuffix(".enc")
    out = Path(args.out or Path(tempfile.gettempdir()) / name).expanduser().resolve()
    # Outside the checkout, so a reader's statement can never be committed.
    if out == PROJECT_ROOT or PROJECT_ROOT in out.parents:
        sys.exit("imports: write the file outside the repository (-o)")
    try:
        data = failed_files.read(args.id)
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"imports: {exc}")
    except Exception as exc:  # noqa: BLE001 — a wrong key raises InvalidToken
        sys.exit(f"imports: cannot decrypt {args.id} ({type(exc).__name__})")
    out.write_bytes(data)
    out.chmod(0o600)
    print(out)


def _replay_import(diagnostic_id: str) -> None:
    """Re-run a parser against the recorded shape of the file that broke it.

    The fingerprint holds no values, so this rebuilds what *is* known: the header
    row, in the delimiter and encoding the file actually used. That reproduces
    the structural failures exactly — a refused header, an undetected
    semicolon, an encoding the parser can't decode — which is the class of bug
    worth chasing. Row-level reasons can't be replayed from a masked value, so
    they are printed beside the result to compare against by eye.
    """
    from stocks.portfolio import diagnostics as diag
    from stocks.portfolio import platforms

    item = diag.find(diagnostic_id)
    if item is None:
        sys.exit(f"imports: no diagnostic {diagnostic_id!r}")
    headers = item.get("headers") or []
    if not headers:
        sys.exit(f"imports: {diagnostic_id} recorded no header row to replay")

    delimiter = item.get("delimiter", ",")
    encoding = str(item.get("encoding", "utf-8")).split("/")[0]
    text = delimiter.join(headers) + "\n" + delimiter.join("" for _ in headers) + "\n"
    data = text.encode(encoding, errors="replace")

    platform = platforms.by_key(str(item.get("platform", "")))
    print(f"replaying {diagnostic_id} against {platform.label}")
    print(f"  {len(headers)} columns, delimiter {delimiter!r}, {encoding}")
    try:
        result = platform.parse(str(item.get("file", "replay.csv")), data)
    except Exception as exc:  # noqa: BLE001 — reproducing the crash is the point
        print(f"\n  parser raised {type(exc).__name__}: {diag.redact(exc)}")
    else:
        print(f"\n  {result.summary}")
        for entry in result.skipped[:5]:
            print(f"    row {entry.get('row', '?')}: {diag.redact(entry.get('reason'))}")
    print("\nrecorded at the time:")
    for reason, n in (item.get("reasons") or {}).items():
        print(f"    {n:>5} rows  {reason}")
    for rtype, n in (item.get("types") or {}).items():
        print(f"    {n:>5} rows  type {rtype!r} not known")


def cmd_feedback(args: argparse.Namespace) -> None:
    """Print stored user feedback (local files + the bucket's copies)."""
    from collections import Counter

    from stocks import storage
    from stocks.web import feedback

    # Which bucket was read: a local [storage] that is not prod's reads a
    # handful of old submissions and looks like a quiet week.
    print(f"read: local data/feedback + bucket {storage.bucket()}"
          if storage.bucket() else "read: local data/feedback only (no [storage])")
    items = feedback.stored()
    if not items:
        print("(no feedback yet)")
        return
    items = feedback.latest_ratings(items)
    if args.kind:
        items = [it for it in items if it.get("kind") in args.kind]
    items = feedback.with_status(items)
    if getattr(args, "open", False):
        items = [it for it in items if it.get("status") in ("pending", "doing")]
    if args.user:
        items = [it for it in items
                 if args.user in str(it.get("user", ""))
                 or obs.pseudonym(it.get("user") or "") == args.user]
    if not items:
        print("(nothing of that kind)")
        return
    for it in items:
        head = f"{it.get('ts', '?')}  [{it.get('kind', '?'):<5}]"
        head += f"  {it.get('user', '?')}  ({it.get('page', '-')})  {it.get('lang', '')}"
        if it.get("status"):
            head += f"  <{it['status']}>"
        if it.get("kind") == "rating":
            # A thumbs on an answer: what it was pressed on is the report.
            head += f"  {it.get('vote', '?')}"
            if it.get("reason"):
                head += f" ({it['reason']})"
            head += f"  via {it.get('provider') or '?'}"
        if it.get("kind") == feedback.APP_RATING:
            head += f"  {'★' * int(it.get('stars') or 0)}"
        if it.get("kind") == feedback.THREAD_RATING:
            head += f"  {it.get('score', '?')}  {it.get('turns', '?')} turns"
        if it.get("kind") == feedback.CHAT_REPORT:
            head += f"  {it.get('signal', '?')}  via {it.get('provider') or '?'}"
        print(head)
        for line in str(it.get("text", "")).splitlines():
            print(f"    {line}")
        if it.get("kind") == feedback.THREAD_RATING:
            for h in it.get("history") or []:
                who = "U" if h.get("role") == "user" else "A"
                print(f"    {who}: {' '.join(str(h.get('content', '')).split())[:120]}")
        if it.get("kind") in ("rating", feedback.CHAT_REPORT):
            # The turns above the rated answer, oldest first, one line each.
            for h in it.get("history") or []:
                who = "U" if h.get("role") == "user" else "A"
                print(f"    {who}: {' '.join(str(h.get('content', '')).split())[:120]}")
            print(f"    Q: {' '.join(str(it.get('question', '')).split())[:200]}")
            print(f"    A: {' '.join(str(it.get('answer', '')).split())[:200]}")
            for st in it.get("steps") or []:
                print(f"    · {st.get('tool', '')} {st.get('arg', '')}".rstrip())
            for url in it.get("web") or []:
                print(f"    ↳ {url}")
        # The picture, when one came with it — fetched out of the bucket on
        # demand, so this works on a checkout that has never seen the file.
        shot = feedback.shot_path(str(it.get("shot", "")))
        if shot:
            print(f"    [screenshot] {shot}")
        # The statement an import report came with: `stocks imports fetch`.
        if it.get("statement"):
            print(f"    [statement] {it['statement']}")
        if it.get("id"):
            print(f"    id {it['id']}")
        print()
    print(f"{len(items)} submissions")
    scores = [int(it["stars"]) for it in items
              if it.get("kind") == feedback.APP_RATING and it.get("stars")]
    if scores:
        print(f"app rating: {sum(scores) / len(scores):.1f}★ from {len(scores)}")
    verdicts = Counter(str(it.get("score")) for it in items
                       if it.get("kind") == feedback.THREAD_RATING)
    if verdicts:
        print("conversations: " + ", ".join(
            f"{verdicts[k]} {k}" for k in feedback.THREAD_SCORES if verdicts[k]))


def _account_named(name: str) -> str:
    """The account dir a log line's `user` names: the slug itself, or the one
    whose pseudonym it is (`obs.pseudonym`), found among every account."""
    from stocks.notify.fanout import _slugs

    if not name.startswith("u_"):
        return name
    for slug in sorted(_slugs()):
        if obs.pseudonym(slug) == name:
            return slug
    raise SystemExit(f"no account is logged as {name} (a key other than the "
                     "app's cookie secret named it, or the account is gone)")


def cmd_review_answer(args: argparse.Namespace) -> None:
    """Print one answer a `chat.review` log line names, with its question —
    from the bucket when one is configured, else the local files. Both files
    come from the same place: a stale local prefs.json must not stand in for
    an opt-out the bucket holds."""
    import tempfile

    from stocks import accounts, storage
    from stocks.chat import conversations, review
    from stocks.config import DATA_DIR

    slug = _account_named(args.user)
    paths = accounts.paths_in(DATA_DIR / "users" / slug)
    remote = storage.enabled()

    def current(path: Path) -> bytes | None:
        if remote:
            return storage.read(path)
        return path.read_bytes() if path.exists() else None

    stored = current(paths.prefs)
    if stored is None:
        raise SystemExit(f"no prefs.json for {args.user}: cannot tell whether "
                         "answer review is on, so nothing is read")
    prefs = json.loads(stored)
    if not review.wanted(prefs):
        raise SystemExit(f"{args.user} switched answer review off in Profile: "
                         "its conversations are not read")
    raw = current(paths.chat)
    if raw is None:
        raise SystemExit(f"no chat.json for {args.user}")
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "chat.json"
        copy.write_bytes(raw)
        found = review.find(conversations.load_book(copy), args.answer)
    if found is None:
        raise SystemExit(f"no answer {args.answer} in {args.user}'s chat "
                         f"(threads idle {conversations.KEEP_DAYS} days are gone)")
    question, answer = found
    print(f"via {answer.get('provider') or '?'}  skills "
          f"{', '.join(answer.get('skills') or []) or '-'}")
    print(f"Q: {question}\n")
    print(f"A: {answer.get('content', '')}")
    for st in answer.get("steps") or []:
        print(f"  · {st.get('tool', '')} {st.get('arg', '')}".rstrip())
    for url in answer.get("web") or []:
        print(f"  ↳ {url}")


def cmd_feedback_status(args: argparse.Namespace) -> None:
    """Mark where one submission stands, as the backoffice does."""
    from stocks.web import feedback

    if not any(it["id"] == args.id for it in feedback.stored()):
        raise SystemExit(f"no feedback with id {args.id}")
    feedback.set_status(args.id, args.status)
    print(f"{args.id}: {args.status}")


def cmd_feedback_expire(args: argparse.Namespace) -> None:
    """Delete the answer ratings older than their keep (web/feedback.py)."""
    from stocks import storage
    from stocks.web import feedback

    days = feedback.RATING_KEEP_DAYS if args.days is None else args.days
    print(f"read: local data/feedback + bucket {storage.bucket()}"
          if storage.bucket() else "read: local data/feedback only (no [storage])")
    gone = feedback.expire_ratings(days, dry_run=args.dry_run)
    for rid in gone:
        print(rid)
    verb = "would delete" if args.dry_run else "deleted"
    print(f"{verb} {len(gone)} rating(s) older than {days} days")


def cmd_feedback_reply(args: argparse.Namespace) -> None:
    """Answer one submission: shown once in the writer's app, and pushed to
    their devices when this machine holds the push key."""
    from stocks import accounts, storage
    from stocks.config import DATA_DIR
    from stocks.i18n import translate
    from stocks.notify import links, render, webpush
    from stocks.web import feedback

    try:
        item = feedback.reply(args.id, args.text)
    except feedback.NoSuchFeedback:
        raise SystemExit(
            f"no answerable feedback with id {args.id} (guest, or unknown)"
        ) from None
    slug = str(item["user"])
    print(f"filed for {slug}: shown on their next visit")
    if not webpush.configured():
        print("push: not sent (no WEBPUSH_PRIVATE_KEY here)")
        return
    paths = (accounts.owner_paths() if slug == "owner"
             else accounts.paths_in(DATA_DIR / "users" / slug))
    storage.restore(paths.push)
    lang = str(item.get("lang") or "en")
    title = translate("notify.feedback_reply_title", lang)
    message = render.message(
        title, [" ".join(args.text.split())], links.path(args.page), "feedback"
    )
    took = webpush.send_all(paths.push, message, topic="feedback")
    print(f"push: {took} device(s)" if took
          else "push: not delivered (no device took it)")


def cmd_indexnow(args: argparse.Namespace) -> None:
    """Push the public pages that changed to IndexNow (Bing and the rest).

    Reads the live sitemap, so what is pushed is what the deployed site serves,
    not this checkout. `--since` compares against each URL's lastmod."""
    from datetime import datetime

    import httpx

    from stocks.config import public_origin
    from stocks.web import indexnow

    origin = (args.origin or public_origin() or "https://mybrainstock.com").rstrip("/")
    since = None if args.all else (
        args.since or datetime.now(UTC).strftime("%Y-%m-%d"))
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        live_key = client.get(f"{origin}{indexnow.KEY_PATH}")
        if live_key.status_code != 200 or live_key.text.strip() != indexnow.KEY:
            sys.exit(f"{origin}{indexnow.KEY_PATH} does not serve the key "
                     f"(HTTP {live_key.status_code}); deploy first")
        sitemap = client.get(f"{origin}/sitemap.xml")
        sitemap.raise_for_status()
        urls = indexnow.changed_urls(sitemap.text, since)
        batches = indexnow.payloads(origin, urls)
        sent = sum(len(b["urlList"]) for b in batches)
        print(f"{sent} URL(s) changed since {since or 'ever'} on {origin}")
        if args.dry_run:
            for b in batches:
                print("\n".join(b["urlList"]))
            return
        for body in batches:
            reply = client.post(indexnow.ENDPOINT, json=body)
            # 200 = received, 202 = received, key check pending.
            if reply.status_code not in (200, 202):
                sys.exit(f"IndexNow refused: HTTP {reply.status_code} {reply.text[:200]}")
            print(f"IndexNow: HTTP {reply.status_code}, {len(body['urlList'])} URL(s)")


def cmd_account_refresh(args: argparse.Namespace) -> None:
    """Show an account the bucket's copy of its files without a deploy.

    The running app keeps its own copy of every account it has served, so a
    repair made in the bucket is otherwise invisible until a restart.
    """
    from stocks import accounts, storage
    from stocks.config import DATA_DIR

    if not storage.enabled():
        raise SystemExit("storage is not configured here: set STOCKS_STORAGE_*")
    if args.account == "owner":
        paths = accounts.owner_paths()
    elif "@" in args.account:
        paths = accounts.paths_for(args.account, accounts.configured_owner())
    else:
        paths = accounts.paths_in(DATA_DIR / "users" / args.account)
    if storage.read(paths.prefs) is None and storage.read(paths.watchlist) is None:
        raise SystemExit(f"no such account in the bucket: {args.account}")
    storage.ask_refresh(paths.root)
    print(f"asked: their next visit after {storage.REFRESH_S:.0f} s at most "
          "reads the bucket's copy")


def cmd_users(args: argparse.Namespace) -> None:
    """Account roster with signup dates (notify.fanout.iter_accounts).

    The registered-account count the logs can't give: prefs.json outlives the
    30-day log retention, so an account that signed up once and never came
    back is still here.
    """
    from datetime import datetime, timedelta

    from stocks.notify.fanout import iter_accounts

    rows = iter_accounts()
    if not rows:
        print("(no accounts)")
        return
    if args.json:
        print(json.dumps(rows, indent=2))
        return

    head = f"{'account':<40} {'first seen':<22} {'last seen':<11} {'push':>5}"
    print(head)
    print("-" * len(head))
    for r in sorted(rows, key=lambda r: r["first_seen"] or "9999"):
        first = (r["first_seen"] or "-") + (" ~" if r["estimated"] else "")
        print(
            f"{r['label'][:40]:<40} {first:<22} {r['last_seen'] or '-':<11} "
            f"{r['push'] or '-':>5}"
        )

    print(f"\n{len(rows)} accounts")
    cutoff = (datetime.now(UTC).date() - timedelta(days=args.days)).isoformat()
    new = sum(1 for r in rows if r["first_seen"] >= cutoff)
    active = sum(1 for r in rows if r["last_seen"] >= cutoff)
    print(f"{new} new, {active} active in the last {args.days} days")
    if any(r["estimated"] for r in rows):
        print("\n~ first seen backfilled on that account's next sign-in, not exact "
              "(it predates this bookkeeping)")


def cmd_backup(args: argparse.Namespace) -> None:
    """Snapshot / list / restore / drill the persistence bucket (stocks.backup)."""
    from stocks import backup

    try:
        if args.backup_command == "run":
            stamp, count = backup.run(keep=args.keep)
            print(f"snapshot {stamp}: {count} objects (keeping {args.keep})")
        elif args.backup_command == "list":
            stamps = backup.snapshots()
            if not stamps:
                print("(no snapshots)")
            for s in stamps:
                print(s)
        elif args.backup_command == "restore":
            target = f"keys under {args.only!r}" if args.only else "ALL live keys"
            if not args.yes:
                reply = input(
                    f"Overwrite {target} in the bucket with snapshot "
                    f"{args.stamp}? [y/N] "
                )
                if reply.strip().lower() not in ("y", "yes"):
                    sys.exit("aborted")
            count = backup.restore(args.stamp, only=args.only)
            print(f"restored {count} objects from {args.stamp}")
            print("Restart/redeploy the app so running processes drop their "
                  "local copies and re-pull from the bucket.")
        elif args.backup_command == "drill":
            out = backup.drill(args.stamp)
            print(f"restore drill of {out['stamp']}: {out['objects']} objects, all load")
    except (RuntimeError, ValueError) as exc:
        sys.exit(f"backup: {exc}")


def _add_currency(parser: argparse.ArgumentParser) -> None:
    """The reporting currency for a money-printing command.

    Money is computed *in* it — every ledger leg at its own trade-date rate —
    so this is not a display flag: the figures differ from a converted total.
    """
    from stocks.config import CURRENCIES

    parser.add_argument(
        "-c", "--currency", default="EUR", choices=CURRENCIES,
        help="reporting currency the ledger is valued in (default EUR)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="stocks", description="Stock tracking toolkit")
    sub = parser.add_subparsers(dest="command", required=True)

    p_update = sub.add_parser("update", help="fetch and cache price history")
    p_update.add_argument("--period", default="1y", help="yfinance period, e.g. 1y, 6mo")
    p_update.set_defaults(func=cmd_update)

    p_alerts = sub.add_parser("alerts", help="check watchlist alerts (price/RSI/etc)")
    p_alerts.add_argument(
        "--deliver", action="store_true",
        help="send hits via configured channels (email)",
    )
    p_alerts.add_argument(
        "--earnings-days", type=int, default=0, metavar="N",
        help="also remind about earnings within N days",
    )
    p_alerts.add_argument(
        "--all-users", action="store_true",
        help="cron mode: evaluate every account with push on and notify each",
    )
    p_alerts.set_defaults(func=cmd_alerts)

    p_sector = sub.add_parser(
        "sector-scan",
        help="build each sector's comparable cohort and rank it (nightly cron)",
    )
    p_sector.add_argument(
        "--sector", action="append",
        help="scan only this sector (repeatable); default is all eleven",
    )
    p_sector.add_argument(
        "--no-widen", action="store_true",
        help="skip the assistant's non-US proposals — the ETF basket only",
    )
    p_sector.add_argument(
        "--dry-run", action="store_true",
        help="scan and print the result without writing the stored file",
    )
    p_sector.add_argument(
        "--publish", action="store_true",
        help="fail unless the bucket ends up holding the file written (cron)",
    )
    p_sector.set_defaults(func=cmd_sector_scan)

    p_sector_funds = sub.add_parser(
        "sector-funds",
        help="refresh the profiles of the funds that buy each sector (nightly cron)",
    )
    p_sector_funds.add_argument(
        "--dry-run", action="store_true",
        help="fetch and print without writing the stored file",
    )
    p_sector_funds.add_argument(
        "--publish", action="store_true",
        help="fail unless the bucket ends up holding the file written (cron)",
    )
    p_sector_funds.set_defaults(func=cmd_sector_funds)

    p_13f = sub.add_parser(
        "holdings-13f",
        help="refresh the SEC 13F holders index and the XBRL frames (weekly cron)",
    )
    p_13f.add_argument(
        "--force", action="store_true",
        help="rebuild the index even when the newest data set is already in",
    )
    p_13f.add_argument(
        "--budget-s", type=float, default=600.0,
        help="seconds to spend mapping CUSIPs to tickers (OpenFIGI, resumable)",
    )
    p_13f.set_defaults(func=cmd_holdings_13f)

    p_crypto = sub.add_parser(
        "crypto-scan",
        help="fetch coin peaks, supply, market dominance and Fear & Greed (nightly cron)",
    )
    p_crypto.add_argument(
        "--dry-run", action="store_true",
        help="fetch and print the result without writing the stored file",
    )
    p_crypto.add_argument(
        "--publish", action="store_true",
        help="fail unless the bucket ends up holding the file written (cron)",
    )
    p_crypto.set_defaults(func=cmd_crypto_scan)

    p_today = sub.add_parser(
        "today-market",
        help="write the Today page's shared market read (morning cron)",
    )
    p_today.add_argument(
        "--lang", action="append", choices=("es", "en", "it"),
        help="only this language (repeatable; default: es and en)",
    )
    p_today.add_argument(
        "--day", help="decision calendar day, YYYY-MM-DD (default: today UTC)",
    )
    p_today.add_argument(
        "--dry-run", action="store_true",
        help="build and print the read without writing the stored file",
    )
    p_today.set_defaults(func=cmd_today_market)

    p_shorts = sub.add_parser(
        "shorts",
        help="refresh the EU net-short registers and FINRA short volume (daily cron)",
    )
    p_shorts.add_argument(
        "--force", action="store_true",
        help="download even a register fetched less than a day ago",
    )
    p_shorts.set_defaults(func=cmd_shorts)

    p_ntest = sub.add_parser(
        "notify-test",
        help="send a test notification through the real delivery paths",
    )
    p_ntest.add_argument(
        "--all-users", action="store_true",
        help="cron path: push every account's devices, in its language",
    )
    p_ntest.add_argument(
        "--user", metavar="LABEL",
        help="only this account: 'owner' or a data/users/ slug (implies the "
             "per-account path)",
    )
    p_ntest.add_argument(
        "--dry-run", action="store_true",
        help="print what would be sent and to whom; send nothing",
    )
    p_ntest.set_defaults(func=cmd_notify_test)

    p_wmail = sub.add_parser(
        "weekly-email",
        help="render one account's Friday email, or send one test copy",
    )
    p_wmail.add_argument(
        "--user", metavar="LABEL", default="owner",
        help="'owner' (default) or a data/users/ slug",
    )
    p_wmail.add_argument("--day", metavar="YYYY-MM-DD", help="the Friday (default today)")
    p_wmail.add_argument("--out", metavar="FILE", help="write the html here")
    p_wmail.add_argument(
        "--to", metavar="ADDRESS",
        help="send one copy to this address through Resend; nothing else changes",
    )
    p_wmail.add_argument(
        "--base-url", metavar="URL",
        help="link base for the buttons (default [app] public_url)",
    )
    p_wmail.set_defaults(func=cmd_weekly_email)

    p_nudge = sub.add_parser(
        "nudge",
        help="remind accounts with push on that went quiet for a week (two at most)",
    )
    p_nudge.add_argument(
        "--dry-run", action="store_true",
        help="print the reminder(s) and who is due one; send nothing",
    )
    p_nudge.set_defaults(func=cmd_nudge)

    p_screen = sub.add_parser("screen", help="rank/filter the whole watchlist by KPIs")
    p_screen.add_argument("--sort", help="metric key to rank by, e.g. roic, pe_ttm")
    p_screen.add_argument("--asc", action="store_true", help="force ascending sort")
    p_screen.add_argument("--top", type=int, help="keep only the top N rows")
    p_screen.add_argument(
        "--min", action="append", metavar="KEY=VAL",
        help="keep rows with metric >= value (repeatable)",
    )
    p_screen.add_argument(
        "--max", action="append", metavar="KEY=VAL",
        help="keep rows with metric <= value (repeatable)",
    )
    p_screen.add_argument("--all", action="store_true", help="show every KPI column")
    p_screen.set_defaults(func=cmd_screen)

    p_earn = sub.add_parser("earnings", help="upcoming earnings across the watchlist")
    p_earn.add_argument("--days", type=int, default=30, help="look-ahead window in days")
    p_earn.set_defaults(func=cmd_earnings)

    p_port = sub.add_parser("portfolio", help="portfolio analytics: allocation & risk")
    p_port.add_argument("--period", default="1y", help="return window, e.g. 6mo, 1y, 2y")
    p_port.set_defaults(func=cmd_portfolio)

    p_find = sub.add_parser(
        "search", help="find tickers by symbol or company name (SEC map, US listings)"
    )
    p_find.add_argument("query", nargs="+", help='e.g. "bank of america" or BAC')
    p_find.add_argument("--limit", type=int, default=10, help="max matches (default 10)")
    p_find.set_defaults(func=cmd_search)

    p_fav = sub.add_parser("favorites", help="list favorite (starred) tickers")
    p_fav.set_defaults(func=cmd_favorites)

    p_tv = sub.add_parser(
        "tv", help="TradingView technical consensus (BUY/NEUTRAL/SELL) for a ticker"
    )
    p_tv.add_argument("ticker", help="ticker, e.g. AAPL (non-US: map under `tv:`)")
    p_tv.add_argument(
        "--interval", default="1d",
        help="timeframe: 1m/5m/15m/30m/1h/2h/4h/1d/1W/1M (default 1d)",
    )
    p_tv.add_argument(
        "--multi", action="store_true",
        help="read multiple timeframes (1h, 1d, 1W) in one call",
    )
    p_tv.set_defaults(func=cmd_tv)

    p_dash = sub.add_parser("dashboard", help="serve the web app locally")
    p_dash.add_argument("--host", default="localhost")
    p_dash.add_argument("--port", type=int, default=8501)
    p_dash.add_argument("--reload", action="store_true",
                        help="restart on Python changes; the frontend runs "
                             "live from its source under Vite")
    p_dash.add_argument("--bundle", action="store_true",
                        help="with --reload, serve the committed frontend "
                             "bundle instead of the live source")
    p_dash.add_argument("--api", choices=("auto", "prod", "local"), default="auto",
                        help="whose account the page shows: production's "
                             "(prod), this checkout's data/ (local), or "
                             "production's unless the backend under src/ "
                             "differs from the commit it runs (auto, default)")
    p_dash.set_defaults(func=cmd_dashboard)

    p_etf = sub.add_parser(
        "fund", help="print an ETF/fund profile: cost, basket, exposure"
    )
    p_etf.add_argument("ticker", help="fund ticker, e.g. SPY or IWDA.AS")
    p_etf.set_defaults(func=cmd_fund)

    p_fund = sub.add_parser("fundamentals", help="print fundamental KPIs")
    p_fund.add_argument("ticker", help="main ticker, e.g. AAPL")
    p_fund.add_argument(
        "--peers", default="", help="comma-separated peer tickers for comps table"
    )
    p_fund.add_argument("--eur", action="store_true", help="print USD->EUR ECB spot rate")
    p_fund.add_argument(
        "--check", action="store_true", help="cross-check vs SEC EDGAR 10-K facts"
    )
    p_fund.set_defaults(func=cmd_fundamentals)

    # --- portfolio: transactions -> FIFO positions, realized gains, ES tax ---
    p_tx = sub.add_parser("tx", help="manage the transaction ledger")
    tx_sub = p_tx.add_subparsers(dest="tx_command", required=True)

    p_add = tx_sub.add_parser("add", help="record one transaction")
    p_add.add_argument("date", help="ISO date YYYY-MM-DD")
    p_add.add_argument("ticker")
    p_add.add_argument(
        "action",
        choices=sorted({"buy", "sell", "dividend", "fee", "split", "capital",
                        "transfer_in", "transfer_out"}))
    p_add.add_argument("--qty", type=float, default=0.0, help="shares (split: ratio)")
    p_add.add_argument("--price", type=float, default=0.0,
                       help="per-share native ccy (dividend, capital: gross total)")
    p_add.add_argument("--currency", default="USD")
    p_add.add_argument("--fee", type=float, default=0.0,
                       help="commission (dividend, capital: tax withheld)")
    p_add.add_argument("--note", default="")

    p_imp = tx_sub.add_parser("import", help="bulk import from CSV")
    p_imp.add_argument(
        "file", help="CSV: date,ticker,action,quantity,price,currency,fee,note")

    p_rev = tx_sub.add_parser(
        "statement", aliases=["revolut"],
        help="parse + validate a broker statement (any importer's format)",
    )
    p_rev.add_argument("file", help="broker statement (.csv, .xlsx or .pdf)")
    p_rev.add_argument(
        "--commit", action="store_true",
        help="write importable rows to the ledger (default: dry-run preview)",
    )

    tx_sub.add_parser("list", help="print all transactions")
    p_tx.set_defaults(func=cmd_tx)

    p_pos = sub.add_parser(
        "positions", help="open positions + unrealized P/L"
    )
    _add_currency(p_pos)
    p_pos.set_defaults(func=cmd_positions)

    p_real = sub.add_parser("realized", help="realized sales (FIFO)")
    p_real.add_argument("--year", type=int, help="filter to one calendar year")
    _add_currency(p_real)
    p_real.set_defaults(func=cmd_realized)

    p_tax = sub.add_parser("tax", help="realized-gains tax summary by jurisdiction")
    p_tax.add_argument("--year", type=int, required=True, help="fiscal year, e.g. 2025")
    p_tax.add_argument(
        "-j", "--jurisdiction", default=None,
        help="tax residence: ES, US, UK, DE, FR, IT, IE, PT, CA, AU, AE or CH "
             "(see stocks.portfolio.tax)",
    )
    p_tax.add_argument(
        "--filing-status", default="single",
        help="US only: single | mfj | mfs | hoh",
    )
    p_tax.add_argument(
        "--other-income", type=float, default=0.0,
        help="US/UK/PT/CA/AU: other taxable income the gains stack on "
             "(after deductions)",
    )
    p_tax.add_argument(
        "--niit", action="store_true",
        help="US only: add the 3.8%% net investment income tax",
    )
    p_tax.add_argument(
        "--church-tax", type=float, default=0.0, choices=[0.0, 0.08, 0.09],
        help="DE only: Kirchensteuer as a share of the tax (0.08 or 0.09)",
    )
    p_tax.add_argument(
        "--subnational-rate", type=float, default=0.0,
        help="CA only: provincial marginal rate as a fraction, e.g. 0.12",
    )
    p_tax.set_defaults(func=cmd_tax)

    p_div = sub.add_parser("dividends", help="dividend income + withholding")
    p_div.add_argument("--year", type=int, help="filter to one calendar year")
    _add_currency(p_div)
    p_div.set_defaults(func=cmd_dividends)

    p_rep = sub.add_parser(
        "report", help="generate the 7-section analysis scaffold (Markdown)"
    )
    p_rep.add_argument("ticker", help="main ticker, e.g. AAPL")
    p_rep.add_argument(
        "--peers", default="", help="comma-separated peer tickers for the comps table"
    )
    p_rep.add_argument("--eur", action="store_true", help="include USD->EUR spot rate")
    p_rep.add_argument("--out", help="output path (default TICKER_analysis.md)")
    p_rep.add_argument(
        "--pdf", action="store_true", help="also render PDF via pandoc if installed"
    )
    p_rep.set_defaults(func=cmd_report)

    p_val = sub.add_parser(
        "value", help="DCF + reverse-DCF fair value with bull/base/bear scenarios"
    )
    p_val.add_argument("ticker", help="ticker to value, e.g. AAPL")
    p_val.add_argument("--growth", type=float,
                       help="base annual FCF growth (default: consensus EPS growth)")
    p_val.add_argument("--spread", type=float, default=0.05,
                       help="+/- growth for bull/bear (default 0.05 = 5pp)")
    p_val.add_argument("--discount", type=float, default=0.10,
                       help="discount rate / required return (default 0.10)")
    p_val.add_argument("--terminal-growth", type=float, default=0.025,
                       dest="terminal_growth",
                       help="perpetual growth for the Gordon terminal (default 0.025)")
    p_val.add_argument("--years", type=int, default=5,
                       help="explicit forecast horizon (default 5)")
    p_val.add_argument("--exit-multiple", type=float, dest="exit_multiple",
                       help="use a terminal FCF exit multiple instead of Gordon growth")
    p_val.set_defaults(func=cmd_value)

    # ---- logs: production observability (Cloud Logging via gcloud) ----------
    from stocks import logs_query as lq

    p_logs = sub.add_parser(
        "logs",
        help="read/summarize the production logs (Cloud Run -> Cloud Logging)",
    )
    logs_sub = p_logs.add_subparsers(dest="logs_command", required=True)

    def _common(sp, *, with_output: bool = True) -> None:
        sp.add_argument("--since", default="1h",
                        help="how far back (gcloud freshness: 30m, 6h, 7d)")
        sp.add_argument("--limit", type=int, default=200, help="max entries to read")
        sp.add_argument("--event", help="exact jsonPayload.event to match")
        sp.add_argument("--user", help="exact jsonPayload.user (auth slug) to match")
        sp.add_argument("--grep", help="substring in the log message")
        sp.add_argument("--revision", help="only this Cloud Run revision")
        sp.add_argument("--http", action="store_true",
                        help="read the HTTP access log instead of app output")
        sp.add_argument("--file", action="append",
                        help="read an exported JSONL snapshot, not GCP (repeatable)")
        sp.add_argument("--service", default=lq.SERVICE)
        sp.add_argument("--project", default=lq.PROJECT)
        if with_output:
            sp.add_argument("--level", help="minimum severity (INFO/WARNING/ERROR)")
            sp.add_argument("--trace", action="store_true",
                            help="print full stack traces")
            sp.add_argument("--json", action="store_true", help="raw JSON entries")

    p_tail = logs_sub.add_parser("tail", help="recent log lines, oldest first")
    _common(p_tail)
    p_err = logs_sub.add_parser("errors", help="errors only (severity>=ERROR)")
    _common(p_err)
    p_err.set_defaults(since="24h", trace=True)
    p_stats = logs_sub.add_parser(
        "stats",
        help="counts + latency per event; with --http, per route from the "
             "access log (p50/p90/p95/max, and every request over 10s)")
    _common(p_stats, with_output=False)
    p_stats.add_argument("--level", help="minimum severity (INFO/WARNING/ERROR)")
    p_stats.add_argument("--by", default="event",
                         help="jsonPayload field to group by (event, user, page...)")
    p_use = logs_sub.add_parser(
        "usage",
        help="product usage per day (accounts, visitors, page views, chat, "
             "logins, imports, feedback) from the app log and the access log")
    _common(p_use, with_output=False)
    p_use.add_argument("--level", help="minimum severity (INFO/WARNING/ERROR)")
    p_use.set_defaults(since="7d", limit=20000)
    p_fun = logs_sub.add_parser(
        "funnel",
        help="landing view -> app entry -> signup -> first import, by day and source")
    _common(p_fun, with_output=False)
    p_fun.set_defaults(since="14d", limit=20000)
    p_con = logs_sub.add_parser(
        "connector",
        help="Claude connector: Profile tab seen (by source) -> address copied "
             "-> approved -> first tool call, in accounts")
    _common(p_con, with_output=False)
    p_con.set_defaults(since="30d", limit=20000)
    p_wiz = logs_sub.add_parser(
        "wizard",
        help="first-run wizard: who opened it, answered, skipped or stopped, "
             "and the audience it describes (language, residence, AI, profile)")
    _common(p_wiz, with_output=False)
    p_wiz.set_defaults(since="30d", limit=20000)
    p_shr = logs_sub.add_parser(
        "shares",
        help="shared answers: links made -> opened -> kept asking -> signup "
             "-> first import, per share")
    _common(p_shr, with_output=False)
    p_shr.set_defaults(since="30d", limit=20000)
    p_ins = logs_sub.add_parser(
        "installs",
        help="accounts that opened the app from a Home Screen: device, "
             "first and last launch")
    _common(p_ins, with_output=False)
    p_ins.set_defaults(since="30d", limit=20000)
    p_sht = logs_sub.add_parser(
        "shots",
        help="screenshots pasted in the chat: read, refused and why, which "
             "model read them and how fast, asked with, per account")
    _common(p_sht, with_output=False)
    p_sht.set_defaults(since="30d", limit=20000)
    p_skl = logs_sub.add_parser(
        "skills",
        help="per chat skill: answers, total and mean cost, thumbs up/down "
             "(chat.cost crossed with the stored ratings)")
    _common(p_skl, with_output=False)
    p_skl.set_defaults(since="7d", limit=20000, event="chat.cost")
    p_exp = logs_sub.add_parser(
        "export", help="snapshot entries to JSONL (survives the 30d retention)")
    _common(p_exp, with_output=False)
    p_exp.add_argument("--level", help="minimum severity (INFO/WARNING/ERROR)")
    p_exp.add_argument("--out", help="destination file (default data/logs/<stamp>.jsonl)")
    p_logs.set_defaults(func=cmd_logs)

    # ---- imports: anonymised diagnostics of statements that failed ----------
    p_imports = sub.add_parser(
        "imports",
        help="import failures readers never reported (anonymised fingerprints)",
    )
    imports_sub = p_imports.add_subparsers(dest="imports_command", required=True)

    def _imports_common(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--hours", type=int, default=24,
                            help="how far back to look (default 24)")
        parser.add_argument("--platform", help="only this platform key")
        parser.add_argument("--all", action="store_true",
                            help="include e2e accounts and routine-skip-only imports")

    _imports_common(imports_sub.add_parser("list", help="one line per failure"))
    p_imp_show = imports_sub.add_parser("show", help="the full fingerprint")
    p_imp_show.add_argument("id", help="diagnostic id, from `stocks imports list`")
    p_imp_replay = imports_sub.add_parser(
        "replay", help="re-run the parser against the recorded file shape")
    p_imp_replay.add_argument("id", help="diagnostic id, from `stocks imports list`")
    imports_sub.add_parser(
        "files", help="the failed statements kept, encrypted, for 15 days")
    p_imp_fetch = imports_sub.add_parser(
        "fetch", help="decrypt one kept statement to a file outside the repo")
    p_imp_fetch.add_argument("id", help="file id, from `stocks imports files`")
    p_imp_fetch.add_argument("-o", "--out", help="where to write it (default: tmp)")
    p_imp_exp = imports_sub.add_parser(
        "expire", help="delete kept statements past their 15 days")
    p_imp_exp.add_argument("--days", type=int, default=15)
    p_imports.set_defaults(func=cmd_imports)

    # ---- backup: snapshots of the persistence bucket (stocks.backup) --------
    from stocks import backup as _backup

    p_bak = sub.add_parser(
        "backup",
        help="snapshot/restore the persistence bucket (user data history)",
    )
    bak_sub = p_bak.add_subparsers(dest="backup_command", required=True)
    p_bak_run = bak_sub.add_parser("run", help="snapshot every live object")
    p_bak_run.add_argument("--keep", type=int, default=_backup.KEEP_DEFAULT,
                           help="snapshots to retain after pruning")
    bak_sub.add_parser("list", help="print existing snapshot stamps")
    p_bak_res = bak_sub.add_parser(
        "restore", help="copy one snapshot back over the live keys")
    p_bak_res.add_argument("stamp", help="snapshot stamp (see: backup list)")
    p_bak_res.add_argument("--only", default="",
                           help="restore only keys under this prefix "
                                "(e.g. data/users/<slug>/)")
    p_bak_res.add_argument("--yes", action="store_true",
                           help="skip the confirmation prompt")
    p_bak_drill = bak_sub.add_parser(
        "drill", help="restore a snapshot to a scratch dir and check every file loads")
    p_bak_drill.add_argument("stamp", nargs="?", default="",
                             help="snapshot stamp (default: the newest)")
    p_bak.set_defaults(func=cmd_backup)

    # ---- feedback: read what users sent through the in-app widget ----------
    p_fb = sub.add_parser("feedback", help="print user feedback (in-app widget)")
    p_fb.add_argument("--kind", action="append", default=[],
                      choices=("bug", "idea", "other", "rating", "app_rating",
                               "thread_rating", "chat_report"),
                      help="only this kind (repeatable): a week of thumbs on "
                           "answers buries the one bug report")
    p_fb.add_argument("--user", default="",
                      help="only submissions whose account slug contains this")
    p_fb.add_argument("--open", action="store_true",
                      help="only what somebody wrote and is not done yet")
    p_fb.set_defaults(func=cmd_feedback)

    p_fs = sub.add_parser(
        "feedback-status", help="mark a submission pending, doing or done")
    p_fs.add_argument("id", help="the id `stocks feedback` prints")
    p_fs.add_argument("status", choices=("pending", "doing", "done"))
    p_fs.set_defaults(func=cmd_feedback_status)

    p_fe = sub.add_parser(
        "feedback-expire",
        help="delete answer ratings past their keep (daily, backup.yml)",
    )
    p_fe.add_argument("--days", type=int, default=None,
                      help="keep this many days (default: RATING_KEEP_DAYS)")
    p_fe.add_argument("--dry-run", action="store_true",
                      help="list what would be deleted, delete nothing")
    p_fe.set_defaults(func=cmd_feedback_expire)

    p_fr = sub.add_parser(
        "feedback-reply",
        help="answer one submission: shown once in the writer's app, and pushed",
    )
    p_fr.add_argument("id", help="the submission's id, as `stocks feedback` prints it")
    p_fr.add_argument("text", help="the answer, in the writer's language")
    p_fr.add_argument("--page", default="",
                      help="where the push opens (e.g. import_transactions); home")
    p_fr.set_defaults(func=cmd_feedback_reply)

    p_in = sub.add_parser(
        "indexnow",
        help="push the public pages that changed to IndexNow (Bing, Yandex…)",
    )
    p_in.add_argument("--since",
                      help="lastmod on or after YYYY-MM-DD (default today, UTC)")
    p_in.add_argument("--all", action="store_true", help="every URL in the sitemap")
    p_in.add_argument("--origin", help="site origin (default [app] public_url)")
    p_in.add_argument("--dry-run", action="store_true",
                      help="list the URLs, send nothing")
    p_in.set_defaults(func=cmd_indexnow)

    p_ra = sub.add_parser(
        "review-answer",
        help="print the answer a chat.review log line names, with its question",
    )
    p_ra.add_argument("user",
                      help="the line's `user` (its pseudonym) or the account slug")
    p_ra.add_argument("answer", help="the answer id (the line's `answer`)")
    p_ra.set_defaults(func=cmd_review_answer)

    p_users = sub.add_parser(
        "users", help="account roster: signup + last-seen dates per account")
    p_account = sub.add_parser("account", help="act on one account's stored data")
    account_sub = p_account.add_subparsers(dest="account_cmd", required=True)
    p_refresh = account_sub.add_parser(
        "refresh", help="have the running app reload it from the bucket (no deploy)")
    p_refresh.add_argument("account", help="its email, its folder name, or `owner`")
    p_refresh.set_defaults(func=cmd_account_refresh)

    p_users.add_argument("--days", type=int, default=30,
                         help="window for the new/active tallies (default 30)")
    p_users.add_argument("--json", action="store_true", help="raw rows as JSON")
    p_users.set_defaults(func=cmd_users)

    return parser


def main() -> None:
    # Structured logs for the scheduled runs too (alerts and the summary fire
    # from the crons); locally this is the compact human formatter.
    obs.setup()
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
