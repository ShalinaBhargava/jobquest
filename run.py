"""JobQuest entry point.

Starts the activity watcher, the scheduler and the dashboard in one process:

    python run.py

Useful flags:
    --no-watch     dashboard only, collect nothing (handy when reviewing on another machine)
    --port 9000    override the configured port
    --agent standup|evening|weekly
                   run one admin cycle in the terminal and exit; this is what you point
                   Task Scheduler at if you ever want reports without the server running
    --log-file jobquest.log
                   also write the log to data/. Autostart runs under pythonw.exe, which has
                   no console at all, so without this every traceback goes nowhere.
"""
from __future__ import annotations

import argparse
import logging
import threading
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from jobquest import config, db


def _setup_logging(verbose: bool, log_file: str | None) -> None:
    """Console when there is one, a rotating file when asked for, and never nothing.

    Under pythonw.exe - which is what the autostart task uses, to avoid a console window
    sitting in the taskbar forever - sys.stderr is None, so the usual StreamHandler would
    swallow every message including crashes. Hence both handlers are built explicitly.
    """
    handlers: list[logging.Handler] = []

    if log_file:
        path = Path(log_file)
        if not path.is_absolute():
            path = config.DATA_DIR / path
        path.parent.mkdir(parents=True, exist_ok=True)
        # Dated, because a file that grows for months is read long after the fact.
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s  %(levelname)-7s %(name)-28s %(message)s", "%Y-%m-%d %H:%M:%S"))
        handlers.append(handler)

    if sys.stderr is not None:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s  %(levelname)-7s %(name)-28s %(message)s", "%H:%M:%S"))
        handlers.append(handler)

    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        handlers=handlers, force=True)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> int:
    parser = argparse.ArgumentParser(prog="jobquest")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--no-watch", action="store_true", help="do not collect activity")
    parser.add_argument("--agent", choices=["standup", "evening", "weekly"],
                        help="run one admin cycle and exit")
    parser.add_argument("--radar", action="store_true",
                        help="run one job-radar cycle in the terminal and exit")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--log-file", default=None, metavar="NAME",
                        help="also log to this file under data/ (needed when run headless)")
    args = parser.parse_args()

    _setup_logging(args.verbose, args.log_file)
    db.init()

    from jobquest import agile
    agile.seed_if_empty()

    if args.radar:
        from jobquest import radar
        result = radar.run()
        print(f"\nRadar: {result['fetched']} fetched, {result['new']} new, {result['alerts']} alert(s)")
        if result["feeds_failed"]:
            print(f"Feeds failed: {', '.join(result['feeds_failed'])}")
        for p in radar.postings(limit=result["new"] or 1, status="new"):
            print(f"  {p['score']:.2f}  {p['company']} — {p['title']}  ({p['location']})")
        return 0

    if args.agent:
        from jobquest import agent
        result = agent.run_admin_cycle(args.agent)
        report = result.get("report") or {}
        print("\n" + "=" * 72)
        print(f"{args.agent.upper()}  ({report.get('engine', 'n/a')})")
        print("=" * 72)
        print(report.get("body_md", "(no report generated)"))
        if result.get("alerts"):
            print("\nNew alerts:")
            for a in result["alerts"]:
                print(f"  [{a['level']}] {a['message']}")
        if result.get("picked_up"):
            print(f"\nPicked up: {result['picked_up']['key']} {result['picked_up']['title']}")
        return 0

    import uvicorn
    from jobquest.server import app, lan_ip, lan_url

    # Let uvicorn's own loggers propagate to the handlers above rather than installing its
    # default ones, which write to a stderr that does not exist under pythonw.
    log_kwargs = {"log_config": None} if args.log_file else {}

    host = args.host or config.get("server.host", "127.0.0.1")
    port = args.port or int(config.get("server.port", 8765))

    # HTTPS exists for exactly one reason: a PWA will not install, and a service worker
    # will not run, on a plain-http LAN address. Localhost is exempt from that rule, so it
    # is added as a SECOND listener rather than replacing the first. Plain http keeps
    # serving on `port` untouched - the browser extension posts there with a hardcoded
    # http:// endpoint, and moving it would silently kill browser tracking.
    https_port = None
    if config.get("server.https", False):
        from jobquest import tls
        try:
            cert, key = tls.ensure(sorted({"localhost", "127.0.0.1", lan_ip()}))
            https_port = int(config.get("server.https_port", 8766))
            tls_cfg = uvicorn.Config(
                app, host=host, port=https_port, log_level="warning", access_log=False,
                ssl_certfile=str(cert), ssl_keyfile=str(key), **log_kwargs,
            )
            # A non-main thread, so uvicorn leaves signal handling to the http server and
            # Ctrl+C still stops everything.
            threading.Thread(target=uvicorn.Server(tls_cfg).run, daemon=True).start()
        except (RuntimeError, OSError) as exc:
            https_port = None
            print(f"\n  HTTPS listener could not start: {exc}"
                  f"\n  Plain http is unaffected and still running.\n")

    if not args.no_watch:
        from jobquest.watcher import start_watchers
        start_watchers()

    print("\n" + "=" * 66)
    print("  JobQuest is running")
    print("=" * 66)
    print(f"  This laptop : http://127.0.0.1:{port}")
    if host == "0.0.0.0":
        print(f"  Your phone  : {lan_url()}   (same Wi-Fi, then Add to Home screen)")
        if not https_port:
            print("                installs as an app only over https - see /setup")
    print(f"  Database    : {db.DB_PATH}")
    print(f"  Tracking    : {'off (--no-watch)' if args.no_watch else 'on'}")
    print("=" * 66 + "\n")

    uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False, **log_kwargs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
