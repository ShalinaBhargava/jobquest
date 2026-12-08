"""Login / logout timestamps from the Windows event log.

Winlogon writes 7001 (logon) and 7002 (logoff) to the *System* log, which a normal user
can read - verified on this machine. The Security log's 4800/4801 lock/unlock events need
admin, so lock/unlock is detected in window.py instead.
"""
from __future__ import annotations

import json
import logging
import subprocess
from datetime import datetime, timedelta

from .. import db, ingest

log = logging.getLogger("jobquest.watcher.session")

EVENT_KINDS = {7001: "logon", 7002: "logoff"}

_PS = r"""
$ErrorActionPreference = 'Stop'
try {{
  $events = Get-WinEvent -FilterHashtable @{{
      LogName      = 'System'
      ProviderName = 'Microsoft-Windows-Winlogon'
      Id           = 7001,7002
      StartTime    = [datetime]::ParseExact('{start}','yyyy-MM-ddTHH:mm:ss',$null)
  }} -ErrorAction Stop
  $out = @($events | Select-Object @{{n='id';e={{$_.Id}}}}, @{{n='t';e={{$_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:ss')}}}})
  ConvertTo-Json -InputObject $out -Compress
}} catch {{
  '[]'
}}
"""


def _run_powershell(script: str) -> str:
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return (proc.stdout or "").strip()


def sync_session_events(lookback_days: int = 30) -> int:
    """Pull logon/logoff events since the last sync. Returns how many were new."""
    since_raw = db.kv_get("session_sync_since")
    since = (
        db.parse_ts(since_raw)
        if since_raw
        else db.now() - timedelta(days=lookback_days)
    )

    try:
        raw = _run_powershell(_PS.format(start=db.ts(since)))
    except (subprocess.TimeoutExpired, OSError) as exc:
        log.warning("Could not read the Windows event log: %s", exc)
        return 0

    if not raw:
        return 0

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("Unexpected event-log output: %r", raw[:200])
        return 0

    # ConvertTo-Json collapses a single-element array into a bare object.
    if isinstance(parsed, dict):
        parsed = [parsed]

    added = 0
    newest = since
    for item in parsed:
        kind = EVENT_KINDS.get(int(item.get("id", 0)))
        stamp = item.get("t")
        if not kind or not stamp:
            continue
        try:
            when = db.parse_ts(stamp)
        except ValueError:
            continue
        before = db.one(
            "SELECT 1 AS x FROM session_event WHERE device='laptop' AND kind=? AND at=?",
            (kind, db.ts(when)),
        )
        ingest.record_session("laptop", kind, when)
        if not before:
            added += 1
        newest = max(newest, when)

    # Rewind a minute so an event landing mid-poll is not skipped.
    db.kv_set("session_sync_since", db.ts(newest - timedelta(minutes=1)))
    if added:
        log.info("Recorded %d new logon/logoff event(s)", added)
    return added


def day_bounds(day: datetime | None = None) -> dict:
    """First login and last logout/activity for a given day, for the dashboard header."""
    target = (day or db.now()).date().isoformat()
    first = db.one(
        """SELECT at FROM session_event
            WHERE date(at) = ? AND kind IN ('logon','unlock','watcher_start')
         ORDER BY at LIMIT 1""",
        (target,),
    )
    last = db.one(
        """SELECT at FROM session_event
            WHERE date(at) = ? AND kind IN ('logoff','lock','watcher_stop')
         ORDER BY at DESC LIMIT 1""",
        (target,),
    )
    last_activity = db.one(
        "SELECT MAX(ended_at) AS at FROM activity_event WHERE date(started_at) = ?",
        (target,),
    )
    return {
        "first_login": first["at"] if first else None,
        "last_logout": last["at"] if last else None,
        "last_activity": last_activity["at"] if last_activity and last_activity["at"] else None,
    }
