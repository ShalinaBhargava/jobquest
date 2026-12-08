"""Read Chrome/Edge history directly, as a zero-install fallback for URL capture.

Chrome keeps history in a SQLite file that stays locked while the browser runs, so we copy
it (plus its WAL sidecar) before reading. Timestamps are WebKit epoch: microseconds since
1601-01-01 UTC.

These rows are recorded with source='browser_history' and are deliberately EXCLUDED from
hour totals - a visit record is not focused time. They exist so "which sites did I touch"
is answerable even before the extension is installed.
"""
from __future__ import annotations

import logging
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import db, ingest

log = logging.getLogger("jobquest.watcher.browser_history")

WEBKIT_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)

PROFILES: dict[str, Path] = {
    "chrome": Path.home() / "AppData/Local/Google/Chrome/User Data/Default/History",
    "edge": Path.home() / "AppData/Local/Microsoft/Edge/User Data/Default/History",
    "brave": Path.home() / "AppData/Local/BraveSoftware/Brave-Browser/User Data/Default/History",
}


def _webkit_to_local(value: int) -> datetime:
    return (WEBKIT_EPOCH + timedelta(microseconds=value)).astimezone().replace(tzinfo=None, microsecond=0)


def _local_to_webkit(dt: datetime) -> int:
    aware = dt.astimezone()
    return int((aware - WEBKIT_EPOCH).total_seconds() * 1_000_000)


def _snapshot(src: Path) -> Path | None:
    """Copy the locked history DB (and its WAL) somewhere we can safely read."""
    if not src.exists():
        return None
    tmpdir = Path(tempfile.mkdtemp(prefix="jobquest_hist_"))
    dest = tmpdir / "History"
    try:
        shutil.copy2(src, dest)
        for sidecar in ("-wal", "-shm"):
            side = src.with_name(src.name + sidecar)
            if side.exists():
                shutil.copy2(side, dest.with_name(dest.name + sidecar))
        return dest
    except (OSError, shutil.Error) as exc:
        log.warning("Could not snapshot %s: %s", src, exc)
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None


def sync_browser(name: str, path: Path, lookback_days: int = 7) -> int:
    snap = _snapshot(path)
    if snap is None:
        return 0

    key = f"history_sync_{name}"
    since_raw = db.kv_get(key)
    since = db.parse_ts(since_raw) if since_raw else db.now() - timedelta(days=lookback_days)
    cutoff = _local_to_webkit(since)

    added = 0
    newest = since
    try:
        conn = sqlite3.connect(f"file:{snap}?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT v.visit_time, v.visit_duration, u.url, u.title
                 FROM visits v JOIN urls u ON u.id = v.url
                WHERE v.visit_time > ?
             ORDER BY v.visit_time""",
            (cutoff,),
        ).fetchall()
        conn.close()
    except sqlite3.Error as exc:
        log.warning("Could not read %s history: %s", name, exc)
        shutil.rmtree(snap.parent, ignore_errors=True)
        return 0

    for r in rows:
        when = _webkit_to_local(r["visit_time"])
        rid = ingest.record_activity(
            device="laptop",
            source="browser_history",
            started_at=when,
            ended_at=when,  # zero-length: a visit marker, not a duration
            app=f"{name}.exe",
            title=r["title"],
            url=r["url"],
        )
        added += 1 if rid else 0
        newest = max(newest, when)

    db.kv_set(key, db.ts(newest))
    shutil.rmtree(snap.parent, ignore_errors=True)
    if added:
        log.info("Imported %d new %s history entries", added, name)
    return added


def sync_all() -> dict[str, int]:
    return {name: sync_browser(name, path) for name, path in PROFILES.items() if path.exists()}
