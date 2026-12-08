"""Starts the window watcher thread and the recurring background jobs."""
from __future__ import annotations

import atexit
import logging
import threading

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from .. import agent, config, db
from . import browser_history, session
from .window import WindowWatcher

log = logging.getLogger("jobquest.watcher.runner")

_scheduler: BackgroundScheduler | None = None
_watcher: WindowWatcher | None = None

_DAYS = {
    "monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu",
    "friday": "fri", "saturday": "sat", "sunday": "sun",
}


def _safe(fn, label: str):
    def wrapped():
        try:
            fn()
        except Exception:  # noqa: BLE001 - one failing job must not kill the scheduler
            log.exception("Scheduled job %s failed", label)
    return wrapped


def _hhmm(value: str, fallback: tuple[int, int]) -> tuple[int, int]:
    try:
        h, m = value.split(":")
        return int(h), int(m)
    except (ValueError, AttributeError):
        return fallback


def start_watchers() -> BackgroundScheduler:
    global _scheduler, _watcher
    if _scheduler is not None:
        return _scheduler

    db.init()

    _watcher = WindowWatcher()
    threading.Thread(target=_watcher.run, name="jobquest-window", daemon=True).start()

    sched = BackgroundScheduler(timezone=None, job_defaults={"coalesce": True, "max_instances": 1})

    sched.add_job(
        _safe(session.sync_session_events, "session-sync"),
        "interval", minutes=5, id="session_sync",
    )
    sched.add_job(
        _safe(browser_history.sync_all, "history-sync"),
        "interval",
        seconds=int(config.get("tracking.browser_history_poll_seconds", 300)),
        id="history_sync",
    )
    sched.add_job(
        _safe(agent.evaluate_alerts, "alerts"),
        "interval", minutes=20, id="alerts",
    )

    from ..sync import sync_all
    sched.add_job(
        _safe(sync_all, "calendar-email-sync"),
        "interval",
        minutes=max(5, int(config.get("sync.interval_minutes", 30))),
        id="inbox_sync",
    )

    from .. import radar
    if radar.configured():
        sched.add_job(
            _safe(radar.run, "job-radar"),
            "interval",
            minutes=max(15, int(config.get("radar.interval_minutes", 60))),
            id="job_radar",
        )

    sh, sm = _hhmm(str(config.get("agent.standup_time", "09:00")), (9, 0))
    sched.add_job(
        _safe(lambda: agent.run_admin_cycle("standup"), "standup"),
        CronTrigger(hour=sh, minute=sm), id="standup",
    )

    eh, em = _hhmm(str(config.get("agent.evening_review_time", "21:30")), (21, 30))
    sched.add_job(
        _safe(lambda: agent.run_admin_cycle("evening"), "evening"),
        CronTrigger(hour=eh, minute=em), id="evening",
    )

    wh, wm = _hhmm(str(config.get("agent.weekly_review_time", "19:00")), (19, 0))
    wday = _DAYS.get(str(config.get("agent.weekly_review_day", "sunday")).lower(), "sun")
    sched.add_job(
        _safe(lambda: agent.run_admin_cycle("weekly"), "weekly"),
        CronTrigger(day_of_week=wday, hour=wh, minute=wm), id="weekly",
    )

    sched.start()
    _scheduler = sched

    # Catch up on anything that happened while JobQuest was not running.
    threading.Thread(target=_safe(session.sync_session_events, "session-bootstrap"), daemon=True).start()
    threading.Thread(target=_safe(browser_history.sync_all, "history-bootstrap"), daemon=True).start()

    atexit.register(stop_watchers)
    log.info("Watchers and scheduler started")
    return sched


def stop_watchers() -> None:
    global _scheduler, _watcher
    if _watcher:
        _watcher.stop()
        _watcher = None
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def scheduler_status() -> list[dict]:
    if not _scheduler:
        return []
    return [
        {
            "id": j.id,
            "next_run": j.next_run_time.strftime("%Y-%m-%d %H:%M") if j.next_run_time else None,
        }
        for j in _scheduler.get_jobs()
    ]
