"""One entry point that runs every configured sync source."""
from __future__ import annotations

import logging

from .. import config, db, pipeline, prep

log = logging.getLogger("jobquest.sync")


def sync_all(create_stories: bool | None = None) -> dict:
    """Pull calendar + email, then reconcile the board. Never raises."""
    from . import calendar_ics, mailbox

    result: dict = {"calendar": None, "email": None, "stories_created": 0, "closed": 0}

    try:
        result["calendar"] = calendar_ics.sync()
    except Exception:  # noqa: BLE001 - one broken source must not stop the other
        log.exception("Calendar sync failed")
        result["calendar"] = {"ok": False, "reason": "unexpected error - see log"}

    try:
        result["email"] = mailbox.sync()
    except Exception:  # noqa: BLE001
        log.exception("Email sync failed")
        result["email"] = {"ok": False, "reason": "unexpected error - see log"}

    try:
        result["closed"] = pipeline.mark_past_interviews_done()
    except Exception:  # noqa: BLE001
        log.exception("Could not close past interviews")

    if create_stories is None:
        create_stories = bool(config.get("sync.create_prep_stories", True))

    if create_stories:
        hours = float(config.get("sync.prep_story_hours", 2.0))
        for interview in pipeline.upcoming_interviews():
            if interview.get("story_id"):
                continue
            try:
                if pipeline.create_prep_story(interview, target_hours=hours):
                    result["stories_created"] += 1
            except Exception:  # noqa: BLE001
                log.exception("Could not create prep story for %s", interview.get("company"))

    try:
        # A newly-scheduled interview at a company with no study guide gets one drafted.
        result["prep_guides"] = prep.draft_missing()
    except Exception:  # noqa: BLE001 - drafting a guide must never break a sync
        log.exception("Could not draft prep guides")

    db.kv_set("sync_last_run", db.ts(db.now()))
    return result


def status() -> dict:
    from . import calendar_ics, mailbox

    mailboxes = mailbox.accounts()

    return {
        "calendar_configured": bool(calendar_ics._feed_urls()),
        "email_configured": mailbox.configured(),
        "email_mailboxes": [a["user"] for a in mailboxes if a["password"]],
        "email_needs_password": [a["user"] for a in mailboxes if not a["password"]],
        "last_run": db.kv_get("sync_last_run"),
        "last_calendar": db.kv_get("sync_calendar_last"),
        "last_email": db.kv_get("sync_email_last"),
        "seen_messages": db.one("SELECT COUNT(*) AS n FROM sync_seen")["n"],
    }
