"""Applications and interviews - the epic-level facts.

Stories measure *effort*; this module measures *outcome*. An epic ("land a new job") is
tracked by what came out the far end: applications sent, interviews landed, offers.

Everything here is written either by you in the dashboard or by the sync jobs in
`jobquest.sync`. Nothing is derived from window titles - a real application is a fact,
not something to be inferred from how long a tab was focused.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from . import agile, config, db

log = logging.getLogger("jobquest.pipeline")

#: The pipeline is a funnel: each stage implies every stage before it was reached.
STAGES = ("applied", "screening", "interview", "offer")
CLOSED = ("rejected", "ghosted")
# Where an application came from. Free text is still accepted; these are just the presets.
SOURCES = ("manual", "linkedin", "naukri", "referral", "email", "company site", "other")
ALL_STATUSES = STAGES + CLOSED

#: How far a status has progressed, for "furthest stage reached" maths.
_RANK = {s: i for i, s in enumerate(STAGES)}

INTERVIEW_KINDS = ("screen", "technical", "onsite", "hr", "assessment", "interview")

#: A company that has said nothing for this long is treated as gone quiet.
STALE_DAYS = 14


# --------------------------------------------------------------------------------------
# Applications
# --------------------------------------------------------------------------------------

def canonical_company(name: str) -> str:
    """Fold a synced company name onto the one it should be filed under.

    The sync names a company from the sender's domain, so the end client of a vendor process
    (an end client behind a staffing agency) arrives as a second company. sync.company_aliases in
    settings.json maps such names, case-insensitively, onto the application they belong to.
    """
    name = (name or "").strip()
    aliases = config.get("sync.company_aliases", {}) or {}
    folded = {str(k).strip().lower(): str(v).strip() for k, v in aliases.items()}
    return folded.get(name.lower(), name)


def upsert_application(
    *,
    company: str,
    role: str = "",
    source: str = "",
    status: str | None = None,
    applied_at: str | None = None,
    url: str | None = None,
    notes: str = "",
    contact_at: str | None = None,
) -> int:
    """Create or advance an application. Never moves a status backwards."""
    company = canonical_company(company)
    role = (role or "").strip()
    if not company:
        raise ValueError("company is required")

    now = db.ts(db.now())
    row = db.one(
        "SELECT * FROM application WHERE company = ? AND role = ?", (company, role)
    )

    # Sources disagree about the role: a calendar invite often has it, an email rarely does.
    # Without this, "Acme/Backend" and "Acme/" become two applications for one job and the
    # funnel double-counts. Reconcile in both directions before inserting anything.
    if row is None:
        if role:
            placeholder = db.one(
                "SELECT * FROM application WHERE company = ? AND role = ''", (company,)
            )
            if placeholder is not None:
                db.execute(
                    "UPDATE application SET role = ? WHERE id = ?", (role, placeholder["id"])
                )
                row = db.one("SELECT * FROM application WHERE id = ?", (placeholder["id"],))
        else:
            row = db.one(
                """SELECT * FROM application WHERE company = ?
                   ORDER BY COALESCE(last_contact_at, applied_at) DESC LIMIT 1""",
                (company,),
            )

    if row is None:
        return db.execute(
            """INSERT INTO application
                 (epic_id, company, role, source, status, applied_at, last_contact_at,
                  url, notes, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                (agile.active_epic() or {}).get("id"),
                company, role, source, status or "applied",
                applied_at or now, contact_at or applied_at or now, url, notes, now,
            ),
        )

    sets, params = [], []
    if status and status != row["status"]:
        # Closed states always win; otherwise only ever move forward down the funnel.
        if status in CLOSED or row["status"] in CLOSED or _RANK.get(status, -1) > _RANK.get(row["status"], -1):
            sets.append("status = ?")
            params.append(status)
    if contact_at and (not row["last_contact_at"] or contact_at > row["last_contact_at"]):
        sets.append("last_contact_at = ?")
        params.append(contact_at)
    if url and not row["url"]:
        sets.append("url = ?")
        params.append(url)
    if source and not row["source"]:
        sets.append("source = ?")
        params.append(source)
    if notes:
        sets.append("notes = ?")
        params.append(((row["notes"] or "") + "\n" + notes).strip()[:2000])

    if sets:
        params.append(row["id"])
        db.execute(f"UPDATE application SET {', '.join(sets)} WHERE id = ?", tuple(params))
    return row["id"]


def set_application_status(application_id: int, status: str) -> None:
    if status not in ALL_STATUSES:
        raise ValueError(f"bad status {status!r}")
    db.execute(
        "UPDATE application SET status = ?, last_contact_at = ? WHERE id = ?",
        (status, db.ts(db.now()), application_id),
    )


APPLICATION_FIELDS = ("company", "role", "source", "status", "applied_at", "url", "notes")


def update_application(application_id: int, **fields) -> None:
    """Edit any application field after the fact - including the ones email sync guessed
    wrong. Unlike upsert_application this makes no forward-only judgement about status:
    an explicit edit is the user correcting the record, so it is taken at face value."""
    row = db.one("SELECT * FROM application WHERE id = ?", (application_id,))
    if not row:
        raise ValueError("no such application")

    clean = {}
    for k in APPLICATION_FIELDS:
        v = fields.get(k)
        if v is None:
            continue
        v = v.strip() if isinstance(v, str) else v
        if k == "status":
            if v not in ALL_STATUSES:
                raise ValueError(f"bad status {v!r}")
        elif k == "company" and not v:
            continue                      # an application with no company cannot be found again
        elif k == "applied_at":
            # The form sends a bare date; the column holds a full local timestamp.
            v = f"{v}T09:00:00" if v and len(v) == 10 else (v or None)
        elif k == "url":
            v = v or None
        clean[k] = v
    if not clean:
        return

    company = clean.get("company", row["company"])
    role = clean.get("role", row["role"])
    if (company, role) != (row["company"], row["role"]):
        clash = db.one(
            "SELECT id FROM application WHERE company = ? AND role = ? AND id <> ?",
            (company, role, application_id),
        )
        if clash:
            raise ValueError(f"{company} / {role or 'no role'} is already in the list")

    if "status" in clean and clean["status"] != row["status"]:
        clean["last_contact_at"] = db.ts(db.now())

    sets = ", ".join(f"{k} = ?" for k in clean)
    db.execute(
        f"UPDATE application SET {sets} WHERE id = ?",
        tuple(clean.values()) + (application_id,),
    )


def delete_application(application_id: int) -> None:
    db.execute("DELETE FROM application WHERE id = ?", (application_id,))


def applications(include_closed: bool = True, limit: int = 300) -> list[dict]:
    sql = "SELECT * FROM application"
    if not include_closed:
        sql += " WHERE status NOT IN ('rejected','ghosted')"
    sql += " ORDER BY COALESCE(last_contact_at, applied_at) DESC LIMIT ?"

    today = date.today()
    out = []
    for r in db.query(sql, (limit,)):
        item = dict(r)
        last = r["last_contact_at"] or r["applied_at"]
        if last:
            try:
                item["days_quiet"] = (today - db.parse_ts(last).date()).days
            except ValueError:
                item["days_quiet"] = None
        else:
            item["days_quiet"] = None
        item["stale"] = bool(
            item["days_quiet"] is not None
            and item["days_quiet"] >= STALE_DAYS
            and r["status"] not in CLOSED
        )
        out.append(item)
    return out


# --------------------------------------------------------------------------------------
# Interviews
# --------------------------------------------------------------------------------------

def upsert_interview(
    *,
    company: str,
    scheduled_at: datetime | None,
    source: str,
    external_id: str | None = None,
    role: str = "",
    kind: str = "interview",
    ends_at: datetime | None = None,
    location: str = "",
) -> tuple[int | None, bool]:
    """Record an interview. Returns (interview_id, created_now)."""
    company = canonical_company(company)
    if not company:
        return None, False

    existing = None
    if external_id:
        existing = db.one(
            "SELECT * FROM interview WHERE source = ? AND external_id = ?",
            (source, external_id),
        )
    if existing is None and scheduled_at:
        # Same company, same day, no shared id - a calendar event and its confirmation email.
        existing = db.one(
            """SELECT * FROM interview
                WHERE company = ? AND scheduled_at IS NOT NULL
                  AND date(scheduled_at) = ?""",
            (company, scheduled_at.date().isoformat()),
        )

    app_id = upsert_application(
        company=company, role=role, source=source, status="interview",
        contact_at=db.ts(db.now()),
    )

    if existing:
        # Prefer a calendar record's timing over an email's guess.
        if scheduled_at and (source == "calendar" or not existing["scheduled_at"]):
            db.execute(
                "UPDATE interview SET scheduled_at = ?, ends_at = ?, location = ?, application_id = ? WHERE id = ?",
                (
                    db.ts(scheduled_at),
                    db.ts(ends_at) if ends_at else existing["ends_at"],
                    location or existing["location"],
                    app_id,
                    existing["id"],
                ),
            )
        return existing["id"], False

    iid = db.execute(
        """INSERT INTO interview
             (application_id, company, role, kind, scheduled_at, ends_at, location,
              source, external_id, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            app_id, company, role, kind,
            db.ts(scheduled_at) if scheduled_at else None,
            db.ts(ends_at) if ends_at else None,
            location, source, external_id, db.ts(db.now()),
        ),
    )
    log.info("Interview recorded: %s %s (%s)", company, scheduled_at, source)
    return iid, True


def upcoming_interviews(days: int = 21) -> list[dict]:
    horizon = (db.now() + timedelta(days=days)).isoformat(sep="T", timespec="seconds")
    now = db.ts(db.now())
    rows = db.query(
        """SELECT * FROM interview
            WHERE status = 'scheduled' AND scheduled_at IS NOT NULL
              AND scheduled_at BETWEEN ? AND ?
         ORDER BY scheduled_at""",
        (now, horizon),
    )
    out = []
    for r in rows:
        item = dict(r)
        try:
            when = db.parse_ts(r["scheduled_at"])
            item["days_away"] = (when.date() - date.today()).days
            item["when_label"] = when.strftime("%a %d %b, %H:%M")
        except (ValueError, TypeError):
            item["days_away"] = None
            item["when_label"] = "—"
        out.append(item)
    return out


def undated_interviews() -> list[dict]:
    """Real interviews with no time yet.

    Email almost never states the slot ("we'd like to schedule a call"), so these would
    otherwise be invisible until the calendar invite lands. Surfaced so you can set the
    time yourself, which also creates the prep story.
    """
    return [
        dict(r)
        for r in db.query(
            """SELECT * FROM interview
                WHERE status = 'scheduled' AND scheduled_at IS NULL
             ORDER BY created_at DESC"""
        )
    ]


def schedule_interview(interview_id: int, when: datetime) -> int | None:
    """Give an interview a time (or move it), then ensure a prep story sits on that week."""
    update_interview(interview_id, scheduled_at=when, status="scheduled")
    row = db.one("SELECT * FROM interview WHERE id = ?", (interview_id,))
    return create_prep_story(dict(row)) if row else None


def update_interview(
    interview_id: int,
    *,
    company: str | None = None,
    role: str | None = None,
    kind: str | None = None,
    scheduled_at: datetime | None = None,
    clear_time: bool = False,
    location: str | None = None,
    status: str | None = None,
) -> None:
    """Correct any detail of an interview, keeping its prep story in step.

    Moving the time also moves the linked story's due date and sprint week - otherwise a
    rescheduled interview leaves its prep sitting on the wrong week's board with a stale
    deadline the agent would keep flagging.
    """
    row = db.one("SELECT * FROM interview WHERE id = ?", (interview_id,))
    if row is None:
        return

    sets: list[str] = []
    params: list = []
    for field, value in (
        ("company", (company or "").strip() or None),
        ("role", role.strip() if role is not None else None),
        ("kind", kind),
        ("location", location.strip() if location is not None else None),
        ("status", status),
    ):
        if value is not None:
            sets.append(f"{field} = ?")
            params.append(value)

    if clear_time:
        sets.append("scheduled_at = NULL")
    elif scheduled_at is not None:
        sets.append("scheduled_at = ?")
        params.append(db.ts(scheduled_at))

    if sets:
        params.append(interview_id)
        db.execute(f"UPDATE interview SET {', '.join(sets)} WHERE id = ?", tuple(params))

    updated = db.one("SELECT * FROM interview WHERE id = ?", (interview_id,))

    # A renamed company or role belongs to a different application.
    if (company and company.strip() != row["company"]) or (
        role is not None and role.strip() != (row["role"] or "")
    ):
        app_id = upsert_application(
            company=updated["company"], role=updated["role"] or "",
            source=updated["source"], status="interview", contact_at=db.ts(db.now()),
        )
        db.execute("UPDATE interview SET application_id = ? WHERE id = ?", (app_id, interview_id))

    _resync_prep_story(updated)


def _resync_prep_story(interview) -> None:
    """Keep an auto-created prep story matching its interview."""
    story_id = interview["story_id"]
    if not story_id:
        return
    if not db.one("SELECT 1 AS x FROM story WHERE id = ?", (story_id,)):
        db.execute("UPDATE interview SET story_id = NULL WHERE id = ?", (interview["id"],))
        return

    label = interview["company"]
    if interview["role"]:
        label += f" — {interview['role']}"
    title = f"Prep: {label} ({interview['kind'] or 'interview'})"

    if interview["scheduled_at"]:
        when = db.parse_ts(interview["scheduled_at"])
        db.execute(
            """UPDATE story SET title = ?, due_date = ?, week_start = ?, description = ?
                WHERE id = ?""",
            (
                title,
                when.date().isoformat(),
                db.week_start(when.date()).isoformat(),
                f"Interview on {when.strftime('%a %d %b at %H:%M')}."
                + (f" {interview['location']}" if interview["location"] else ""),
                story_id,
            ),
        )
    else:
        db.execute(
            "UPDATE story SET title = ?, due_date = NULL WHERE id = ?", (title, story_id)
        )


def delete_interview(interview_id: int, remove_story: bool = True) -> None:
    """Remove an interview, and by default the prep story that was created for it."""
    row = db.one("SELECT story_id FROM interview WHERE id = ?", (interview_id,))
    if row and row["story_id"] and remove_story:
        agile.delete_story(row["story_id"])
    db.execute("DELETE FROM interview WHERE id = ?", (interview_id,))


def past_interviews(limit: int = 50) -> list[dict]:
    return [
        dict(r)
        for r in db.query(
            """SELECT * FROM interview
                WHERE scheduled_at IS NOT NULL AND scheduled_at < ?
             ORDER BY scheduled_at DESC LIMIT ?""",
            (db.ts(db.now()), limit),
        )
    ]


def mark_past_interviews_done() -> int:
    """Anything scheduled before now is over. Keeps the funnel honest without nagging."""
    with db.conn() as c:
        cur = c.execute(
            """UPDATE interview SET status = 'done'
                WHERE status = 'scheduled' AND scheduled_at IS NOT NULL AND scheduled_at < ?""",
            (db.ts(db.now() - timedelta(hours=2)),),
        )
        return cur.rowcount


def create_prep_story(interview, target_hours: float = 2.0) -> int | None:
    """Put an upcoming interview on the sprint board so prep time gets a target.

    Accepts a dict or a sqlite3.Row - callers pass both, and Row has no .get().
    """
    interview = dict(interview)
    if interview.get("story_id"):
        return interview["story_id"]
    if not interview.get("scheduled_at"):
        return None

    when = db.parse_ts(interview["scheduled_at"])
    label = f"{interview['company']}".strip()
    if interview.get("role"):
        label += f" — {interview['role']}"

    story_id = agile.create_story(
        title=f"Prep: {label} ({interview.get('kind', 'interview')})",
        epic_id=(agile.active_epic() or {}).get("id"),
        description=(
            f"Interview on {when.strftime('%a %d %b at %H:%M')}."
            + (f" {interview['location']}" if interview.get("location") else "")
            + "\nAuto-created from your calendar/email sync."
        ),
        category="interviews",
        target_hours=target_hours,
        week_start=db.week_start(when.date()).isoformat(),
        due_date=when.date().isoformat(),
        priority=1,
    )
    db.execute("UPDATE interview SET story_id = ? WHERE id = ?", (story_id, interview["id"]))
    return story_id


# --------------------------------------------------------------------------------------
# Funnel + trend
# --------------------------------------------------------------------------------------

def funnel() -> dict:
    """How many applications reached at least each stage."""
    rows = db.query("SELECT status, COUNT(*) AS n FROM application GROUP BY status")
    counts = {r["status"]: r["n"] for r in rows}
    total = sum(counts.values())

    reached = {}
    for stage in STAGES:
        floor = _RANK[stage]
        reached[stage] = sum(
            n for s, n in counts.items()
            if s in _RANK and _RANK[s] >= floor
        )
    # Rejections still count as having reached whatever stage they died at, but we cannot
    # know that from status alone, so they are reported separately rather than guessed.
    return {
        "total": total,
        "reached": reached,
        "rejected": counts.get("rejected", 0),
        "ghosted": counts.get("ghosted", 0),
        "interviews_scheduled": db.one(
            "SELECT COUNT(*) AS n FROM interview WHERE status = 'scheduled'"
        )["n"],
        "interviews_done": db.one(
            "SELECT COUNT(*) AS n FROM interview WHERE status = 'done'"
        )["n"],
        "response_rate": round(100 * reached["screening"] / total, 1) if total else 0.0,
        "interview_rate": round(100 * reached["interview"] / total, 1) if total else 0.0,
    }


def weekly_series(weeks: int = 13) -> list[dict]:
    """One row per week for the epic trend charts."""
    from . import metrics  # local import: metrics imports pipeline for the dashboard

    this_week = db.week_start()
    out = []
    for i in range(weeks - 1, -1, -1):
        ws = this_week - timedelta(days=7 * i)
        we = ws + timedelta(days=6)
        a, b = ws.isoformat(), we.isoformat()

        cats = metrics.category_seconds(ws, we)
        from . import config
        prod = config.productive_categories()

        out.append(
            {
                "week_start": a,
                "label": ws.strftime("%d %b"),
                "hours": round(sum(v for k, v in cats.items() if k in prod) / 3600, 2),
                "stories_done": db.one(
                    "SELECT COUNT(*) AS n FROM story WHERE completed_at IS NOT NULL AND date(completed_at) BETWEEN ? AND ?",
                    (a, b),
                )["n"],
                "applications": db.one(
                    "SELECT COUNT(*) AS n FROM application WHERE applied_at IS NOT NULL AND date(applied_at) BETWEEN ? AND ?",
                    (a, b),
                )["n"],
                "interviews": db.one(
                    "SELECT COUNT(*) AS n FROM interview WHERE scheduled_at IS NOT NULL AND date(scheduled_at) BETWEEN ? AND ?",
                    (a, b),
                )["n"],
                "is_current": ws == this_week,
            }
        )
    return out


def epic_overview(weeks: int = 13, epic_id: int | None = None) -> dict:
    """The trend/funnel numbers are whole-hunt totals; `epic_id` only chooses which epic
    the page leads with, falling back to the one in focus."""
    epic = (agile.get_epic(epic_id) if epic_id else None) or agile.active_epic()
    series = weekly_series(weeks)
    f = funnel()

    totals = {
        "hours": round(sum(w["hours"] for w in series), 1),
        "stories_done": sum(w["stories_done"] for w in series),
        "applications": sum(w["applications"] for w in series),
        "interviews": sum(w["interviews"] for w in series),
    }
    active_weeks = [w for w in series if w["hours"] > 0 or w["applications"] > 0]
    return {
        "epic": epic,
        "series": series,
        "funnel": f,
        "totals": totals,
        "avg_hours_per_week": round(totals["hours"] / len(active_weeks), 1) if active_weeks else 0.0,
        "hours_per_interview": (
            round(totals["hours"] / totals["interviews"], 1) if totals["interviews"] else None
        ),
    }
