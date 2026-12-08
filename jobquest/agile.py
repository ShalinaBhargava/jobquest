"""Epic / story / task board operations, plus first-run seeding."""
from __future__ import annotations

import threading
from datetime import date, timedelta

from . import db

STATUSES = ("todo", "in_progress", "blocked", "done")


# --------------------------------------------------------------------------------------
# Epics
# --------------------------------------------------------------------------------------

EPIC_STATUSES = ("active", "paused", "done")

FOCUS_KEY = "focus_epic_id"


def create_epic(
    title: str,
    description: str = "",
    target_date: str | None = None,
    status: str = "active",
) -> int:
    return db.execute(
        """INSERT INTO epic(key, title, description, status, target_date, created_at)
           VALUES (?,?,?,?,?,?)""",
        (
            db.next_key("EPIC", "epic"),
            title,
            description,
            status if status in EPIC_STATUSES else "active",
            target_date or None,
            db.ts(db.now()),
        ),
    )


def update_epic(epic_id: int, **fields) -> None:
    """Patch any epic field. Blank target_date clears it; blank title is ignored."""
    allowed = {"title", "description", "status", "target_date"}
    nullable = {"target_date"}
    sets, params = [], []
    for k, v in fields.items():
        if k not in allowed or v is None:
            continue
        if isinstance(v, str):
            v = v.strip()
        if k == "title" and not v:
            continue                      # never let the title be blanked out
        if k == "status" and v not in EPIC_STATUSES:
            continue
        sets.append(f"{k} = ?")
        params.append((v or None) if k in nullable else v)
    if not sets:
        return
    params.append(epic_id)
    db.execute(f"UPDATE epic SET {', '.join(sets)} WHERE id = ?", tuple(params))


def delete_epic(
    epic_id: int, move_stories_to: int | None = None, delete_stories: bool = False
) -> None:
    """Remove an epic. Its stories are only destroyed if you explicitly ask.

    story.epic_id cascades on delete, so by default the stories are re-pointed first -
    either onto another epic or onto nothing - and only then is the epic row removed.
    """
    if delete_stories:
        db.execute("DELETE FROM story WHERE epic_id = ?", (epic_id,))
    db.execute(
        "UPDATE story SET epic_id = ? WHERE epic_id = ?", (move_stories_to, epic_id)
    )
    db.execute(
        "UPDATE application SET epic_id = ? WHERE epic_id = ?", (move_stories_to, epic_id)
    )
    db.execute("DELETE FROM epic WHERE id = ?", (epic_id,))
    if db.kv_get(FOCUS_KEY) == str(epic_id):
        db.kv_set(FOCUS_KEY, "")


def set_focus_epic(epic_id: int | None) -> None:
    """Which epic the dashboard and the epic page lead with."""
    db.kv_set(FOCUS_KEY, str(epic_id) if epic_id else "")


def get_epic(epic_id: int) -> dict | None:
    for e in epics():
        if e["id"] == epic_id:
            return e
    return None


def epics() -> list[dict]:
    rows = db.query("SELECT * FROM epic ORDER BY id")
    out = []
    for r in rows:
        stats = db.one(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done
                 FROM story WHERE epic_id = ?""",
            (r["id"],),
        )
        total = stats["total"] or 0
        done = stats["done"] or 0
        item = dict(r)
        item["stories_total"] = total
        item["stories_done"] = done
        item["pct"] = round(100 * done / total, 1) if total else 0.0
        if r["target_date"]:
            item["days_left"] = (date.fromisoformat(r["target_date"]) - date.today()).days
        else:
            item["days_left"] = None
        out.append(item)
    return out


def active_epic() -> dict | None:
    """The epic in focus: the one explicitly pinned, else the first active one."""
    all_epics = epics()
    if not all_epics:
        return None
    pinned = db.kv_get(FOCUS_KEY)
    if pinned:
        for e in all_epics:
            if str(e["id"]) == pinned:
                return e
    for e in all_epics:
        if e["status"] == "active":
            return e
    return all_epics[0]


# --------------------------------------------------------------------------------------
# Stories
# --------------------------------------------------------------------------------------

def create_story(
    *,
    title: str,
    epic_id: int | None = None,
    description: str = "",
    category: str | None = None,
    target_hours: float = 0.0,
    week_start: str | None = None,
    due_date: str | None = None,
    priority: int = 3,
) -> int:
    return db.execute(
        """INSERT INTO story
             (epic_id, key, title, description, category, target_hours, week_start,
              due_date, priority, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            epic_id,
            db.next_key("JOB", "story"),
            title,
            description,
            category,
            float(target_hours or 0),
            week_start or db.week_start().isoformat(),
            due_date,
            int(priority),
            db.ts(db.now()),
        ),
    )


# Fields that may be edited after creation, and how a form value is coerced for each.
# Anything mapping to None here is stored as SQL NULL when the input comes back empty,
# which is what lets you *clear* a due date or unlink a story from its epic.
STORY_FIELDS: dict[str, str] = {
    "title": "text",
    "description": "text",
    "status": "status",
    "priority": "int",
    "category": "nullable_text",
    "target_hours": "float",
    "due_date": "nullable_text",
    "week_start": "nullable_text",
    "epic_id": "nullable_int",
}


def _coerce(kind: str, value):
    """Turn one raw form value into what the column wants, or raise ValueError."""
    if isinstance(value, str):
        value = value.strip()
    if kind == "text":
        return value if value is not None else ""
    if kind == "nullable_text":
        return value or None
    if kind == "status":
        if value not in STATUSES:
            raise ValueError(f"bad status {value!r}")
        return value
    if kind == "int":
        return int(value)
    if kind == "nullable_int":
        return int(value) if value not in (None, "") else None
    if kind == "float":
        return float(value or 0)
    raise ValueError(kind)


def update_story(story_id: int, **fields) -> None:
    """Patch any editable story field. Unknown keys and None values are skipped, so a
    caller can pass a whole form through and only what was actually sent gets written."""
    sets, params = [], []
    for k, v in fields.items():
        kind = STORY_FIELDS.get(k)
        if kind is None or v is None:
            continue
        if k == "title" and not str(v).strip():
            continue                      # a story with no title is unreadable on the board
        sets.append(f"{k} = ?")
        params.append(_coerce(kind, v))
    if not sets:
        return
    if fields.get("status") == "done":
        sets.append("completed_at = ?")
        params.append(db.ts(db.now()))
    elif "status" in fields:
        sets.append("completed_at = NULL")
    params.append(story_id)
    db.execute(f"UPDATE story SET {', '.join(sets)} WHERE id = ?", tuple(params))


def get_story(story_id: int) -> dict | None:
    row = db.one("SELECT * FROM story WHERE id = ?", (story_id,))
    return dict(row) if row else None


def delete_story(story_id: int) -> None:
    db.execute("DELETE FROM story WHERE id = ?", (story_id,))


def roll_over_unfinished(to_week: date | None = None) -> int:
    """Move last week's unfinished stories into the new week, like a sprint carry-over."""
    target = to_week or db.week_start()
    previous = target - timedelta(days=7)
    rows = db.query(
        "SELECT id FROM story WHERE week_start = ? AND status <> 'done'",
        (previous.isoformat(),),
    )
    for r in rows:
        db.execute("UPDATE story SET week_start = ? WHERE id = ?", (target.isoformat(), r["id"]))
    return len(rows)


# --------------------------------------------------------------------------------------
# Tasks & worklogs
# --------------------------------------------------------------------------------------

def create_task(story_id: int, title: str) -> int:
    return db.execute(
        "INSERT INTO task(story_id, title, created_at) VALUES (?,?,?)",
        (story_id, title, db.ts(db.now())),
    )


def toggle_task(task_id: int) -> None:
    row = db.one("SELECT status FROM task WHERE id = ?", (task_id,))
    if not row:
        return
    if row["status"] == "done":
        db.execute("UPDATE task SET status='todo', completed_at=NULL WHERE id=?", (task_id,))
    else:
        db.execute(
            "UPDATE task SET status='done', completed_at=? WHERE id=?",
            (db.ts(db.now()), task_id),
        )


def rename_task(task_id: int, title: str) -> None:
    title = (title or "").strip()
    if title:
        db.execute("UPDATE task SET title = ? WHERE id = ?", (title, task_id))


def delete_task(task_id: int) -> None:
    db.execute("DELETE FROM task WHERE id = ?", (task_id,))


def tasks_for(story_id: int) -> list[dict]:
    return [dict(r) for r in db.query("SELECT * FROM task WHERE story_id = ? ORDER BY id", (story_id,))]


def log_work(story_id: int, minutes: float, note: str = "", when: str | None = None) -> int:
    """`when` is the moment the work *ended*; it defaults to now."""
    end = db.parse_ts(when) if when else db.now()
    start = end - timedelta(minutes=minutes)
    return db.execute(
        "INSERT INTO worklog(story_id, started_at, ended_at, seconds, source, note) VALUES (?,?,?,?,?,?)",
        (story_id, db.ts(start), db.ts(end), minutes * 60, "manual", note),
    )


def worklogs_for(story_id: int, limit: int = 20) -> list[dict]:
    rows = db.query(
        "SELECT * FROM worklog WHERE story_id = ? ORDER BY started_at DESC LIMIT ?",
        (story_id, limit),
    )
    out = []
    for r in rows:
        item = dict(r)
        item["minutes"] = round((r["seconds"] or 0) / 60)
        item["when"] = (r["ended_at"] or r["started_at"])[:16].replace("T", " ")
        out.append(item)
    return out


def update_worklog(worklog_id: int, minutes: float | None = None, note: str | None = None) -> None:
    """Correct a mistyped entry. Editing the duration keeps the end time and moves the
    start, so the entry stays in the same day and week it was logged against."""
    row = db.one("SELECT * FROM worklog WHERE id = ?", (worklog_id,))
    if not row:
        return
    sets, params = [], []
    if minutes is not None:
        minutes = max(0.0, float(minutes))
        end = db.parse_ts(row["ended_at"] or row["started_at"])
        sets += ["seconds = ?", "started_at = ?", "ended_at = ?"]
        params += [minutes * 60, db.ts(end - timedelta(minutes=minutes)), db.ts(end)]
    if note is not None:
        sets.append("note = ?")
        params.append(note)
    if not sets:
        return
    params.append(worklog_id)
    db.execute(f"UPDATE worklog SET {', '.join(sets)} WHERE id = ?", tuple(params))


def delete_worklog(worklog_id: int) -> None:
    db.execute("DELETE FROM worklog WHERE id = ?", (worklog_id,))


# --------------------------------------------------------------------------------------
# First-run seed
# --------------------------------------------------------------------------------------

SEED_STORIES = [
    ("Apply to 12 relevant roles", "applications", 6.0, 1,
     "Quality over volume - tailor the resume line for each."),
    ("Solve 15 DSA problems", "practice", 8.0, 1,
     "Mix: 5 easy warm-ups, 8 medium, 2 hard. Log patterns you missed."),
    ("Ship one portfolio feature", "building", 6.0, 2,
     "Something demoable in an interview, with a README."),
    ("Two system-design topics", "learning", 3.0, 3,
     "Write a short note per topic so it survives to interview day."),
    ("Reach out to 5 people", "networking", 2.0, 2,
     "Referrals convert far better than cold applications."),
]


_seed_lock = threading.Lock()


def seed_if_empty() -> bool:
    """Create the epic and a starter sprint so the dashboard is never an empty shell.

    Guarded because startup can run more than once concurrently: with TLS enabled the http
    and https listeners are two uvicorn servers sharing one app, so both fire the lifespan
    hook. Unsynchronised, both saw an empty table and both seeded, and the second collided
    on story.key.
    """
    with _seed_lock:
        if db.one("SELECT 1 AS x FROM epic LIMIT 1"):
            return False
        return _seed()


def _seed() -> bool:

    epic_id = create_epic(
        title="Land a new job",
        description=(
            "The one outcome everything else rolls up to. Each week is a sprint; each story "
            "is a concrete weekly goal with a target number of hours."
        ),
        target_date=(date.today() + timedelta(days=90)).isoformat(),
    )

    ws = db.week_start()
    friday = (ws + timedelta(days=4)).isoformat()
    for title, category, target, priority, note in SEED_STORIES:
        create_story(
            title=title,
            epic_id=epic_id,
            description=note,
            category=category,
            target_hours=target,
            week_start=ws.isoformat(),
            due_date=friday,
            priority=priority,
        )
    return True
