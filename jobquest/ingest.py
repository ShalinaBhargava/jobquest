"""The single write path for activity. Every collector funnels through here.

Double-counting rules live here too:
  * `window`          - foreground app time on the laptop. Counted.
  * `browser_ext`     - per-URL focused time inside the browser. Counted.
  * `android`         - per-app screen time from the phone. Counted.
  * `browser_history` - visit records with no reliable duration. NOT counted toward hours;
                        used only to enrich "which sites did I touch" when the extension
                        isn't running.
The window watcher suppresses browser-process events while the extension is alive, so
`window` and `browser_ext` never overlap.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from . import classify, config, db

log = logging.getLogger("jobquest.ingest")

#: Sources that contribute real, non-overlapping wall-clock time.
TIME_SOURCES = ("window", "browser_ext", "android")

BROWSER_PROCESSES = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
    "opera.exe", "vivaldi.exe", "arc.exe",
}

_EXT_HEARTBEAT_KEY = "browser_ext_last_seen"
_EXT_VERSION_KEY = "browser_ext_version"
_EXT_ALIVE_SECONDS = 120


def browser_extension_alive() -> bool:
    raw = db.kv_get(_EXT_HEARTBEAT_KEY)
    if not raw:
        return False
    try:
        return (db.now() - db.parse_ts(raw)).total_seconds() < _EXT_ALIVE_SECONDS
    except ValueError:
        return False


def touch_browser_extension(version: str | None = None) -> None:
    db.kv_set(_EXT_HEARTBEAT_KEY, db.ts(db.now()))
    if version:
        db.kv_set(_EXT_VERSION_KEY, str(version)[:20])


def browser_extension_version() -> str | None:
    """Which build of the extension last reported in. Versions before 1.1.0 never sent
    one, so None means "loaded, but older than passive-time support"."""
    return db.kv_get(_EXT_VERSION_KEY) if browser_extension_alive() else None


def record_activity(
    *,
    device: str,
    source: str,
    started_at: datetime,
    ended_at: datetime,
    app: str | None = None,
    title: str | None = None,
    url: str | None = None,
    category: str | None = None,
    engagement: str = "active",
) -> int | None:
    """Insert one activity slice. Returns the row id, or None if it was a duplicate/too short.

    `engagement` is "active" when input was happening, or "passive" when the window held
    focus with no keyboard or mouse for longer than the idle threshold - reading, watching
    a build, following a long agent run. Passive time is real, so it is recorded rather
    than discarded, but it is stored distinctly so hours can weight it differently.
    """
    duration = (ended_at - started_at).total_seconds()
    if duration < 0:
        return None
    if source in TIME_SOURCES and duration <= 0:
        return None

    domain = classify.domain_of(url)
    if category is None:
        category, _unknown = classify.classify(app, url, device=device)

    with db.conn() as c:
        cur = c.execute(
            """INSERT OR IGNORE INTO activity_event
                 (device, source, started_at, ended_at, duration_s, app, title, url,
                  domain, category, engagement)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                device, source, db.ts(started_at), db.ts(ended_at), duration,
                (app or "").lower() or None, title, url, domain, category,
                "passive" if engagement == "passive" else "active",
            ),
        )
        return cur.lastrowid if cur.rowcount else None


def record_session(device: str, kind: str, at: datetime) -> None:
    db.execute(
        "INSERT OR IGNORE INTO session_event(device, kind, at) VALUES (?,?,?)",
        (device, kind, db.ts(at)),
    )


#: Longest single phone slice accepted. The companion app only sends closed slices, so a
#: longer one means a missed pause event (e.g. the phone died mid-app), not real use.
ANDROID_MAX_SLICE_SECONDS = 4 * 3600


def record_android_batch(events: list[dict], device: str = "phone") -> dict:
    """Ingest a batch of {package, title?, start, end} rows exported from the phone.

    Safe to re-post: the phone re-sends a slice with the same start second after a failed
    upload, and `url` is stored as '' (not NULL) so the UNIQUE key actually matches -
    SQLite treats NULLs as distinct, which used to let every re-post insert again.
    """
    inserted = 0
    skipped = 0
    min_seconds = float(config.get("tracking.min_event_seconds", 3))
    for ev in events:
        try:
            start = _coerce_ts(ev.get("start") or ev.get("started_at") or ev.get("timestamp"))
            end = _coerce_ts(ev.get("end") or ev.get("ended_at"))
            if end is None and start is not None and (dur := ev.get("duration")) is not None:
                end = start + timedelta(seconds=float(dur))
            if start is None or end is None:
                skipped += 1
                continue
            pkg = ev.get("package") or ev.get("app") or ev.get("data", {}).get("app")
            if not pkg:
                skipped += 1
                continue
            span = (end - start).total_seconds()
            if span < min_seconds:
                skipped += 1
                continue
            if span > ANDROID_MAX_SLICE_SECONDS:
                end = start + timedelta(seconds=ANDROID_MAX_SLICE_SECONDS)
            rid = record_activity(
                device=device,
                source="android",
                started_at=start,
                ended_at=end,
                app=str(pkg),
                title=ev.get("title") or ev.get("data", {}).get("title"),
                url="",
            )
            inserted += 1 if rid else 0
        except (ValueError, TypeError, AttributeError) as exc:
            log.debug("Skipping malformed android event %r: %s", ev, exc)
            skipped += 1
    return {"inserted": inserted, "skipped": skipped, "received": len(events)}


def _coerce_ts(value) -> datetime | None:
    """Accept ISO strings (with or without Z/offset) and epoch seconds/millis."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = value / 1000.0 if value > 1e11 else float(value)
        return datetime.fromtimestamp(seconds).replace(microsecond=0)
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return db.parse_ts(text)
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.replace(microsecond=0)
