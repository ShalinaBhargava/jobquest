"""Read interviews from Google Calendar's private iCal (.ics) URL.

Why this and not the Calendar API: the secret address is a single URL with no OAuth client,
no consent screen and no refresh token to expire. Get it from Google Calendar →
Settings → Settings for my calendars → your calendar → Integrate calendar →
"Secret address in iCal format".

The parser is deliberately dependency-free. iCalendar is a simple line format; the only
genuinely fiddly parts are line folding and DTSTART timezones, both handled below.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from .. import config, db, pipeline
from . import detect

log = logging.getLogger("jobquest.sync.calendar")


# --------------------------------------------------------------------------------------
# Minimal iCalendar parsing
# --------------------------------------------------------------------------------------

def _unfold(text: str) -> list[str]:
    """RFC 5545 folds long lines by starting the continuation with a space or tab."""
    out: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and out:
            out[-1] += raw[1:]
        else:
            out.append(raw)
    return out


def _unescape(value: str) -> str:
    return (
        value.replace("\\n", "\n").replace("\\N", "\n")
        .replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
    )


def _parse_dt(value: str, params: dict[str, str]) -> datetime | None:
    """Return a naive *local* datetime, matching how JobQuest stores time."""
    value = value.strip()
    if not value:
        return None

    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        try:
            d = datetime.strptime(value[:8], "%Y%m%d")
            return d  # all-day event: midnight local
        except ValueError:
            return None

    m = re.fullmatch(r"(\d{8}T\d{6})(Z?)", value)
    if not m:
        return None
    try:
        naive = datetime.strptime(m.group(1), "%Y%m%dT%H%M%S")
    except ValueError:
        return None

    if m.group(2) == "Z":
        return naive.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)

    tzid = params.get("TZID")
    if tzid:
        try:
            aware = naive.replace(tzinfo=ZoneInfo(tzid))
            return aware.astimezone().replace(tzinfo=None)
        except (ZoneInfoNotFoundError, ValueError):
            log.debug("Unknown TZID %r, treating as local", tzid)
    return naive


def parse_events(ics_text: str) -> list[dict]:
    """Every VEVENT as a dict of simple python values."""
    events: list[dict] = []
    current: dict | None = None

    for line in _unfold(ics_text):
        if line == "BEGIN:VEVENT":
            current = {"attendees": []}
            continue
        if line == "END:VEVENT":
            if current is not None:
                events.append(current)
            current = None
            continue
        if current is None or ":" not in line:
            continue

        head, _, value = line.partition(":")
        name, *raw_params = head.split(";")
        name = name.upper()
        params = {}
        for p in raw_params:
            k, _, v = p.partition("=")
            params[k.upper()] = v.strip('"')

        if name == "SUMMARY":
            current["summary"] = _unescape(value)
        elif name == "DESCRIPTION":
            current["description"] = _unescape(value)
        elif name == "LOCATION":
            current["location"] = _unescape(value)
        elif name == "UID":
            current["uid"] = value.strip()
        elif name == "STATUS":
            current["status"] = value.strip().upper()
        elif name == "DTSTART":
            current["start"] = _parse_dt(value, params)
        elif name == "DTEND":
            current["end"] = _parse_dt(value, params)
        elif name == "ORGANIZER":
            current["organizer"] = value.strip()
            if params.get("CN"):
                current["organizer_name"] = params["CN"]
        elif name == "ATTENDEE":
            current["attendees"].append(value.strip())

    return events


# --------------------------------------------------------------------------------------
# Sync
# --------------------------------------------------------------------------------------

def _feed_urls() -> list[str]:
    raw = config.get("sync.calendar_ics_urls") or []
    if isinstance(raw, str):
        raw = [raw]
    return [u for u in raw if u and str(u).startswith("http")]


def _company_for(event: dict, own_addresses: set[str]) -> str:
    """Prefer a real counterparty domain; fall back to the event title."""
    candidates = [event.get("organizer", "")] + list(event.get("attendees", []))
    for addr in candidates:
        addr = addr.replace("mailto:", "").strip()
        if not addr or addr.lower() in own_addresses:
            continue
        name = detect.company_from_address(addr)
        if name:
            return name
    # A self-created invite has no counterparty address, so the event itself is all we
    # have: the title first, then whatever the meeting/event link points at.
    return detect.company_from_text(event.get("summary", "")) or detect.company_from_url(
        event.get("location", "") or detect.meeting_link(event.get("description", ""))
    )


def sync(days_back: int = 7, days_forward: int = 60) -> dict:
    """Pull interview events out of every configured calendar feed."""
    urls = _feed_urls()
    if not urls:
        return {"ok": False, "reason": "no calendar URL configured", "found": 0, "new": 0}

    own = {
        a.strip().lower()
        for a in (config.get("sync.my_email_addresses") or [])
        if a
    }
    window_start = db.now() - timedelta(days=days_back)
    window_end = db.now() + timedelta(days=days_forward)

    found = new = skipped = 0
    pending: list[dict] = []

    for url in urls:
        try:
            resp = httpx.get(url, timeout=45, follow_redirects=True)
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001 - a bad feed must not kill the sync
            log.warning("Calendar feed failed: %s", exc)
            continue

        for ev in parse_events(resp.text):
            start = ev.get("start")
            if not start or not (window_start <= start <= window_end):
                continue
            if ev.get("status") == "CANCELLED":
                continue

            blob = " ".join(
                filter(None, [ev.get("summary"), ev.get("description"), ev.get("location")])
            )
            kind = detect.interview_kind(blob)
            if not kind:
                continue

            found += 1
            uid = ev.get("uid") or f"{ev.get('summary','')}-{start.isoformat()}"
            if db.one("SELECT 1 AS x FROM sync_seen WHERE source='calendar' AND external_id=?", (uid,)):
                skipped += 1
                continue

            pending.append(
                {
                    "uid": uid,
                    "kind": kind,
                    "start": start,
                    "end": ev.get("end"),
                    "location": ev.get("location") or detect.meeting_link(ev.get("description", "")),
                    "company": _company_for(ev, own),
                    "role": "",
                    # The location carries the strongest hint on self-created invites
                    # (an event page like hackerrank.com/...), so Claude must see it too.
                    "text": " | ".join(
                        filter(None, [ev.get("summary", ""), ev.get("location", ""),
                                      (ev.get("description") or "")[:200]])
                    ),
                }
            )

    if pending:
        detect.enrich_with_claude(pending)

    for item in pending:
        company = item["company"] or "Unknown company"
        _iid, created = pipeline.upsert_interview(
            company=company,
            role=item["role"],
            kind=item["kind"],
            scheduled_at=item["start"],
            ends_at=item["end"],
            location=item["location"] or "",
            source="calendar",
            external_id=item["uid"],
        )
        db.execute(
            """INSERT OR IGNORE INTO sync_seen
                 (source, external_id, kind, subject, received_at, company, processed_at)
               VALUES ('calendar',?,?,?,?,?,?)""",
            (item["uid"], item["kind"], item["text"][:200], db.ts(item["start"]),
             company, db.ts(db.now())),
        )
        new += 1 if created else 0

    db.kv_set("sync_calendar_last", db.ts(db.now()))
    log.info("Calendar sync: %d interview event(s) seen, %d new", found, new)
    return {"ok": True, "found": found, "new": new, "already_seen": skipped, "feeds": len(urls)}
