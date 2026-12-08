"""SQLite storage.

Timestamps are stored as *local* naive ISO strings ('YYYY-MM-DDTHH:MM:SS'). Everything
this system reports on ("today", "this week") is a human local-time question, and SQLite's
date()/strftime() work directly on that format, so local storage removes a whole class of
off-by-one-timezone bugs. There is no DST in IST, so no ambiguous hours either.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator

from . import config

DB_PATH = config.DATA_DIR / "jobquest.db"

TS_FMT = "%Y-%m-%dT%H:%M:%S"

_init_lock = threading.Lock()
_initialised = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS activity_event (
    id           INTEGER PRIMARY KEY,
    device       TEXT NOT NULL,           -- 'laptop' | 'phone'
    source       TEXT NOT NULL,           -- window | browser_ext | browser_history | android
    started_at   TEXT NOT NULL,
    ended_at     TEXT NOT NULL,
    duration_s   REAL NOT NULL,
    app          TEXT,
    title        TEXT,
    url          TEXT,
    domain       TEXT,
    category     TEXT,
    engagement   TEXT NOT NULL DEFAULT 'active',   -- active = you were typing; passive = focused but idle
    story_id     INTEGER REFERENCES story(id) ON DELETE SET NULL,
    UNIQUE(device, source, started_at, app, url)
);
CREATE INDEX IF NOT EXISTS ix_activity_started ON activity_event(started_at);
CREATE INDEX IF NOT EXISTS ix_activity_category ON activity_event(category);
CREATE INDEX IF NOT EXISTS ix_activity_domain ON activity_event(domain);
-- "when did this device last report?" is asked on every dashboard load.
CREATE INDEX IF NOT EXISTS ix_activity_device_ended ON activity_event(device, ended_at);

CREATE TABLE IF NOT EXISTS session_event (
    id      INTEGER PRIMARY KEY,
    device  TEXT NOT NULL,
    kind    TEXT NOT NULL,                -- logon | logoff | lock | unlock | watcher_start | watcher_stop
    at      TEXT NOT NULL,
    UNIQUE(device, kind, at)
);
CREATE INDEX IF NOT EXISTS ix_session_at ON session_event(at);

CREATE TABLE IF NOT EXISTS epic (
    id          INTEGER PRIMARY KEY,
    key         TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    description TEXT DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'active',
    target_date TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS story (
    id            INTEGER PRIMARY KEY,
    epic_id       INTEGER REFERENCES epic(id) ON DELETE CASCADE,
    key           TEXT UNIQUE NOT NULL,
    title         TEXT NOT NULL,
    description   TEXT DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'todo',   -- todo | in_progress | blocked | done
    priority      INTEGER NOT NULL DEFAULT 3,     -- 1 highest .. 5 lowest
    category      TEXT,                           -- links the story to tracked activity
    week_start    TEXT,                           -- Monday of the week this story belongs to
    target_hours  REAL NOT NULL DEFAULT 0,
    due_date      TEXT,
    created_at    TEXT NOT NULL,
    completed_at  TEXT,
    picked_up_at  TEXT                            -- set when the agent auto-promotes it
);
CREATE INDEX IF NOT EXISTS ix_story_week ON story(week_start);
CREATE INDEX IF NOT EXISTS ix_story_status ON story(status);

CREATE TABLE IF NOT EXISTS task (
    id           INTEGER PRIMARY KEY,
    story_id     INTEGER NOT NULL REFERENCES story(id) ON DELETE CASCADE,
    title        TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'todo',
    created_at   TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS worklog (
    id         INTEGER PRIMARY KEY,
    story_id   INTEGER REFERENCES story(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    ended_at   TEXT,
    seconds    REAL NOT NULL DEFAULT 0,
    source     TEXT NOT NULL DEFAULT 'manual',    -- manual | timer | auto
    note       TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_worklog_started ON worklog(started_at);

CREATE TABLE IF NOT EXISTS classification (
    subject    TEXT PRIMARY KEY,                  -- a domain or an app/package name
    kind       TEXT NOT NULL,                     -- domain | app | android
    category   TEXT NOT NULL,
    source     TEXT NOT NULL,                     -- rules | claude | user
    reason     TEXT DEFAULT '',
    locked     INTEGER NOT NULL DEFAULT 0,        -- 1 = user set it, never auto-overwrite
    decided_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_report (
    id           INTEGER PRIMARY KEY,
    kind         TEXT NOT NULL,                   -- standup | evening | weekly
    period_start TEXT NOT NULL,
    period_end   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    body_md      TEXT NOT NULL,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    engine       TEXT NOT NULL DEFAULT 'rules',   -- claude | rules
    UNIQUE(kind, period_start)
);

CREATE TABLE IF NOT EXISTS alert (
    id         INTEGER PRIMARY KEY,
    level      TEXT NOT NULL,                     -- info | warn | critical
    code       TEXT NOT NULL,
    message    TEXT NOT NULL,
    story_id   INTEGER REFERENCES story(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    UNIQUE(code, story_id, created_at)
);

CREATE TABLE IF NOT EXISTS application (
    id              INTEGER PRIMARY KEY,
    epic_id         INTEGER REFERENCES epic(id) ON DELETE SET NULL,
    company         TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT '',
    source          TEXT DEFAULT '',        -- linkedin | naukri | referral | email | manual
    status          TEXT NOT NULL DEFAULT 'applied',
                    -- applied | screening | interview | offer | rejected | ghosted
    applied_at      TEXT,
    last_contact_at TEXT,
    url             TEXT,
    notes           TEXT DEFAULT '',
    created_at      TEXT NOT NULL,
    UNIQUE(company, role)
);
CREATE INDEX IF NOT EXISTS ix_application_status ON application(status);
CREATE INDEX IF NOT EXISTS ix_application_applied ON application(applied_at);

CREATE TABLE IF NOT EXISTS interview (
    id             INTEGER PRIMARY KEY,
    application_id INTEGER REFERENCES application(id) ON DELETE SET NULL,
    company        TEXT NOT NULL,
    role           TEXT DEFAULT '',
    kind           TEXT DEFAULT 'interview', -- screen | technical | onsite | hr | assessment
    scheduled_at   TEXT,
    ends_at        TEXT,
    location       TEXT DEFAULT '',
    source         TEXT NOT NULL,            -- calendar | email | manual
    external_id    TEXT,                     -- ICS UID or email Message-ID, for dedupe
    story_id       INTEGER REFERENCES story(id) ON DELETE SET NULL,
    status         TEXT NOT NULL DEFAULT 'scheduled',  -- scheduled | done | cancelled
    created_at     TEXT NOT NULL,
    UNIQUE(source, external_id)
);
CREATE INDEX IF NOT EXISTS ix_interview_when ON interview(scheduled_at);

-- Every message/event we have already looked at, so a re-sync never double-processes.
CREATE TABLE IF NOT EXISTS sync_seen (
    id           INTEGER PRIMARY KEY,
    source       TEXT NOT NULL,              -- calendar | email
    external_id  TEXT NOT NULL,
    kind         TEXT,                       -- application | interview | rejection | assessment | none
    subject      TEXT,
    sender       TEXT,
    received_at  TEXT,
    company      TEXT,
    processed_at TEXT NOT NULL,
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);

-- Focus sessions run on the phone companion app. Uploaded after they end; client_uuid makes
-- a re-upload an update rather than a second row.
CREATE TABLE IF NOT EXISTS focus_session (
    id               INTEGER PRIMARY KEY,
    client_uuid      TEXT UNIQUE NOT NULL,
    device           TEXT NOT NULL DEFAULT 'phone',
    started_at       TEXT NOT NULL,
    ended_at         TEXT,
    planned_minutes  REAL NOT NULL DEFAULT 0,
    focused_minutes  REAL NOT NULL DEFAULT 0,
    completed        INTEGER NOT NULL DEFAULT 0,
    gave_up          INTEGER NOT NULL DEFAULT 0,
    story_id         INTEGER REFERENCES story(id) ON DELETE SET NULL,
    blocked_attempts INTEGER NOT NULL DEFAULT 0,
    yarn             INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_focus_started ON focus_session(started_at);

-- What has been learned on the Prep tab. The guides themselves are files in data/prep/;
-- card_id is a hash of the question, so editing a guide keeps its marks.
CREATE TABLE IF NOT EXISTS prep_mark (
    card_id    TEXT PRIMARY KEY,
    state      TEXT NOT NULL,              -- known | review
    updated_at TEXT NOT NULL
);

-- Openings the job radar has seen, one row per posting so a feed polled hourly never
-- raises the same alert twice. external_id is the ATS's own id (or the LinkedIn job id).
CREATE TABLE IF NOT EXISTS job_posting (
    id            INTEGER PRIMARY KEY,
    source        TEXT NOT NULL,           -- greenhouse | lever | ashby | workday | amazon | linkedin_email
    external_id   TEXT NOT NULL,
    company       TEXT NOT NULL,
    title         TEXT NOT NULL,
    location      TEXT DEFAULT '',
    url           TEXT NOT NULL,
    tier          TEXT NOT NULL DEFAULT 'other',   -- top | product | other
    score         REAL NOT NULL DEFAULT 0,
    reason        TEXT DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'new',     -- new | seen | applied | dismissed
    posted_at     TEXT,
    first_seen_at TEXT NOT NULL,
    alert_id      INTEGER REFERENCES alert(id) ON DELETE SET NULL,
    UNIQUE(source, external_id)
);
CREATE INDEX IF NOT EXISTS ix_job_posting_seen ON job_posting(first_seen_at);

-- A deep fit check of one posting against your profile (fit.py). Only ever created on request.
CREATE TABLE IF NOT EXISTS fit_eval (
    posting_id     INTEGER PRIMARY KEY REFERENCES job_posting(id) ON DELETE CASCADE,
    created_at     TEXT NOT NULL,
    engine         TEXT NOT NULL,
    overall        INTEGER,
    verdict        TEXT,
    text_available INTEGER NOT NULL DEFAULT 1,   -- 0 = judged from the title only
    guard_verdict  TEXT,                          -- the posting guard's one-line finding
    result_json    TEXT NOT NULL
);
"""


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def ts(dt: datetime) -> str:
    return dt.strftime(TS_FMT)


def parse_ts(value: str) -> datetime:
    return datetime.strptime(value[:19], TS_FMT)


def week_start(d: date | None = None) -> date:
    d = d or date.today()
    return d - timedelta(days=d.weekday())


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    # journal_mode=WAL is stored in the database file, so init() sets it once; repeating it on
    # every one of the dozens of short-lived connections per page costs ~2 ms each and has to
    # touch the file while the watcher is writing.
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


# Columns added after the first release. CREATE TABLE IF NOT EXISTS will not add a column
# to a table that already exists, so every one of these needs an explicit ALTER on upgrade.
MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("activity_event", "engagement", "TEXT NOT NULL DEFAULT 'active'"),
)


def _migrate(conn: sqlite3.Connection) -> list[str]:
    """Add any column the running code expects but this database predates."""
    applied = []
    for table, column, decl in MIGRATIONS:
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if not existing:                       # table itself is new; SCHEMA just made it
            continue
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            applied.append(f"{table}.{column}")
    return applied


def _migrate_data(conn: sqlite3.Connection) -> list[str]:
    """One-time data fixes, each guarded by a kv flag so it runs once per database."""
    applied = []
    flag = "migrated.android_url_blank"
    if not conn.execute("SELECT 1 FROM kv WHERE k = ?", (flag,)).fetchone():
        # Phone rows were stored with url NULL, which the UNIQUE key never matches, so
        # re-posted slices piled up as duplicates. Drop the duplicates *before* blanking the
        # column - blanking first would make them collide and abort the UPDATE.
        conn.execute("BEGIN")
        try:
            removed = conn.execute(
                """DELETE FROM activity_event
                    WHERE source = 'android' AND url IS NULL
                      AND id NOT IN (SELECT MIN(id) FROM activity_event
                                      WHERE source = 'android' AND url IS NULL
                                      GROUP BY device, started_at, app)"""
            ).rowcount
            conn.execute(
                """DELETE FROM activity_event
                    WHERE source = 'android' AND url IS NULL
                      AND EXISTS (SELECT 1 FROM activity_event b
                                   WHERE b.source = 'android' AND b.url = ''
                                     AND b.device = activity_event.device
                                     AND b.started_at = activity_event.started_at
                                     AND b.app IS activity_event.app)"""
            )
            conn.execute("UPDATE activity_event SET url = '' WHERE source = 'android' AND url IS NULL")
            conn.execute("INSERT INTO kv(k, v) VALUES(?, ?)", (flag, ts(now())))
            conn.execute("COMMIT")
        except sqlite3.Error:
            conn.execute("ROLLBACK")
            raise
        applied.append(f"android url blanked, {removed} duplicate phone rows removed")
    return applied


def init() -> None:
    global _initialised
    with _init_lock:
        if _initialised:
            return
        config.ensure_dirs()
        conn = _connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            for added in _migrate(conn):
                logging.getLogger("jobquest.db").info("Migrated: added %s", added)
            for fixed in _migrate_data(conn):
                logging.getLogger("jobquest.db").info("Migrated: %s", fixed)
        finally:
            conn.close()
        _initialised = True


@contextmanager
def conn() -> Iterator[sqlite3.Connection]:
    init()
    c = _connect()
    try:
        yield c
    finally:
        c.close()


def query(sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
    with conn() as c:
        return list(c.execute(sql, params))


def one(sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple | dict = ()) -> int:
    with conn() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid


def executemany(sql: str, seq) -> None:
    with conn() as c:
        c.executemany(sql, seq)


def kv_get(key: str, default: str | None = None) -> str | None:
    row = one("SELECT v FROM kv WHERE k = ?", (key,))
    return row["v"] if row else default


def kv_set(key: str, value: str) -> None:
    execute(
        "INSERT INTO kv(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
        (key, value),
    )


def next_key(prefix: str, table: str) -> str:
    """Human-friendly issue keys: EPIC-1, JOB-14.

    Derived from the highest number ever used, not the row count - otherwise deleting a
    story would hand its key straight back to the next one and hit the UNIQUE constraint.
    """
    row = one(
        f"""SELECT MAX(CAST(SUBSTR(key, ?) AS INTEGER)) AS n FROM {table}
             WHERE key LIKE ?""",
        (len(prefix) + 2, f"{prefix}-%"),
    )
    return f"{prefix}-{((row['n'] if row and row['n'] else 0)) + 1}"
