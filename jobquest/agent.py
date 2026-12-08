"""The scrum-master agent.

Deliberately split in two:
  * The *judgement* is deterministic Python - hours, percentages, what slipped, what is due,
    what to pick up next. These numbers must be reproducible and must not depend on a model.
  * The *narrative* is written by Claude on top of those numbers. If the Claude CLI is missing or
    slow, a rule-based writer produces the same report in plainer prose.

That split means the system is fully functional with no LLM at all, and the LLM never gets
to invent a statistic.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta

from . import agile, classify, config, db, llm, metrics

log = logging.getLogger("jobquest.agent")


# --------------------------------------------------------------------------------------
# Alerts
# --------------------------------------------------------------------------------------

def _raise_alert(level: str, code: str, message: str, story_id: int | None = None) -> None:
    today = db.now().date().isoformat()
    existing = db.one(
        """SELECT id FROM alert
            WHERE code = ? AND IFNULL(story_id,-1) = IFNULL(?,-1)
              AND date(created_at) = ? AND resolved_at IS NULL""",
        (code, story_id, today),
    )
    if existing:
        return
    db.execute(
        "INSERT INTO alert(level, code, message, story_id, created_at) VALUES (?,?,?,?,?)",
        (level, code, message, story_id, db.ts(db.now())),
    )


def raise_alert(level: str, code: str, message: str, story_id: int | None = None,
                *, unique: bool = True) -> int | None:
    """Raise an alert from another module; deduplicated per code per day like the rest.

    `unique=False` skips that: the job radar raises one alert per opening under the same
    code, and several openings a day is the point. Returns the new alert's id, or None
    when the per-day rule swallowed it.
    """
    if unique:
        _raise_alert(level, code, message, story_id)
        return None
    return db.execute(
        "INSERT INTO alert(level, code, message, story_id, created_at) VALUES (?,?,?,?,?)",
        (level, code, message, story_id, db.ts(db.now())),
    )


def evaluate_alerts() -> list[dict]:
    """Deadline, pace and staleness checks. Returns the alerts raised this run."""
    week = metrics.week_summary()
    warn_days = int(config.get("goals.deadline_warning_days", 3))
    stale_days = int(config.get("goals.stale_story_days", 5))
    before = {r["id"] for r in db.query("SELECT id FROM alert")}

    for s in week["overdue"]:
        _raise_alert(
            "critical",
            "overdue",
            f"{s['key']} '{s['title']}' was due {s['due_date']} and is still {s['status']}.",
            s["id"],
        )

    for s in week["at_risk"]:
        remaining = max(0.0, s["target_hours"] - s["logged_hours"])
        _raise_alert(
            "warn",
            "due_soon",
            f"{s['key']} '{s['title']}' is due in {s['days_left']}d with {remaining:.1f}h "
            f"of {s['target_hours']:.1f}h still to log. Pick it up next.",
            s["id"],
        )

    if not week["on_pace"] and week["elapsed_pct"] >= 25:
        _raise_alert(
            "warn",
            "behind_pace",
            f"You are {abs(week['pace_delta']):.1f}h behind pace - "
            f"{week['logged_hours']:.1f}h logged, {week['expected_hours']:.1f}h expected by now.",
        )

    if week["distraction_hours"] >= max(5.0, week["target_hours"] * 0.25):
        _raise_alert(
            "info",
            "distraction",
            f"{week['distraction_hours']:.1f}h went to non-goal activity this week.",
        )

    # Stories sitting untouched with real hours still on them.
    cutoff = (db.now() - timedelta(days=stale_days)).isoformat(sep="T", timespec="seconds")
    for s in week["stories"]:
        if s["status"] == "todo" and s["logged_hours"] < 0.25 and s["target_hours"] >= 1:
            row = db.one("SELECT created_at FROM story WHERE id = ?", (s["id"],))
            if row and row["created_at"] < cutoff:
                _raise_alert(
                    "warn",
                    "stale",
                    f"{s['key']} '{s['title']}' has had no time logged in {stale_days}+ days.",
                    s["id"],
                )

    return [dict(r) for r in db.query("SELECT * FROM alert WHERE id NOT IN (%s)" % (
        ",".join(str(i) for i in before) or "-1"
    ))]


def open_alerts(limit: int = 25) -> list[dict]:
    return [
        dict(r)
        for r in db.query(
            """SELECT a.*, s.key AS story_key FROM alert a
                 LEFT JOIN story s ON s.id = a.story_id
                WHERE a.resolved_at IS NULL
             ORDER BY CASE a.level WHEN 'critical' THEN 0 WHEN 'warn' THEN 1 ELSE 2 END,
                      a.created_at DESC
                LIMIT ?""",
            (limit,),
        )
    ]


def resolve_alert(alert_id: int) -> None:
    db.execute("UPDATE alert SET resolved_at = ? WHERE id = ?", (db.ts(db.now()), alert_id))


# --------------------------------------------------------------------------------------
# Auto pick-up
# --------------------------------------------------------------------------------------

def pick_up_next() -> dict | None:
    """Promote the most urgent unstarted story to in_progress.

    Urgency = closest deadline, then highest priority, then largest remaining gap.
    Only ever promotes one story at a time, so the board does not fill with WIP.
    """
    if not config.get("agent.auto_pickup_urgent", True):
        return None

    week = metrics.week_summary()
    if any(s["status"] == "in_progress" for s in week["stories"]):
        return None

    candidates = [
        s for s in week["stories"]
        if s["status"] == "todo" and (s["overdue"] or s["at_risk"] or not week["on_pace"])
    ]
    if not candidates:
        return None

    def urgency(s: dict):
        return (
            s["days_left"] if s["days_left"] is not None else 99,
            s["priority"],
            -(s["target_hours"] - s["logged_hours"]),
        )

    chosen = sorted(candidates, key=urgency)[0]
    agile.update_story(chosen["id"], status="in_progress")
    db.execute("UPDATE story SET picked_up_at = ? WHERE id = ?", (db.ts(db.now()), chosen["id"]))
    _raise_alert(
        "info",
        "picked_up",
        f"Picked up {chosen['key']} '{chosen['title']}' - "
        f"{'overdue' if chosen['overdue'] else f'due in {chosen['days_left']}d'}, "
        f"{max(0.0, chosen['target_hours'] - chosen['logged_hours']):.1f}h remaining.",
        chosen["id"],
    )
    log.info("Auto picked up %s", chosen["key"])
    return chosen


# --------------------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------------------

_SYSTEM = (
    "You are the scrum master for one person's job search. You are direct, brief and "
    "practical. You never invent numbers - you only interpret the ones given to you. "
    "You write in second person ('you'). No preamble, no sign-off, no emoji."
)

_STANDUP = """Here are today's facts.

{facts}

Write a short stand-up in markdown with exactly these sections:
### Yesterday
### Today
### Watch out for

Rules:
- Under "Today", name specific stories from the board and how many hours each still needs.
- Under "Watch out for", mention deadlines and anything slipping. If nothing is at risk, say so in one line.
- Six lines total, maximum. Be concrete, not motivational."""

_WEEKLY = """Here are this week's facts.

{facts}

Write a weekly retrospective in markdown with exactly these sections:
### What landed
### What slipped
### Next week

Rules:
- Quote the real percentages and hours from the facts.
- Under "What slipped", be honest about missed targets and where distraction time went.
- Under "Next week", give 3 concrete, sized commitments (each with an hour target).
- Twelve lines total, maximum."""


def _facts_block(kind: str) -> tuple[str, dict]:
    week = metrics.week_summary()
    today = metrics.day_summary()
    yesterday = metrics.day_summary(date.today() - timedelta(days=1))
    epic = agile.active_epic()

    lines = [
        f"Epic: {epic['title']} ({epic['pct']}% of stories done"
        + (f", {epic['days_left']} days to target date" if epic and epic.get("days_left") is not None else "")
        + ")" if epic else "Epic: none defined",
        "",
        f"Week {week['week_start']} to {week['week_end']} ({week['elapsed_pct']}% elapsed):",
        f"  - Target {week['target_hours']}h, logged {week['logged_hours']}h ({week['hours_pct']}% of goal)",
        f"  - Expected by now: {week['expected_hours']}h -> {'ahead' if week['on_pace'] else 'behind'} by {abs(week['pace_delta'])}h",
        f"  - Stories: {week['stories_done']}/{week['stories_total']} done ({week['stories_pct']}%)",
        f"  - Non-goal time this week: {week['distraction_hours']}h",
        "",
        f"Yesterday ({yesterday['date']}): {yesterday['logged_hours']}h productive of {yesterday['daily_target']}h target",
        f"Today so far ({today['date']}): {today['logged_hours']}h productive"
        + (f", first login {today['first_login'][11:16]}" if today.get("first_login") else ""),
        "",
        "Stories on the board:",
    ]
    for s in week["stories"]:
        flag = ""
        if s["overdue"]:
            flag = " [OVERDUE]"
        elif s["at_risk"]:
            flag = f" [due in {s['days_left']}d]"
        lines.append(
            f"  - {s['key']} {s['title']} | {s['status']} | "
            f"{s['logged_hours']}h of {s['target_hours']}h ({s['pct']}%){flag}"
        )

    top = week["by_category"]
    if top:
        lines += ["", "Time by category this week:"]
        lines += [f"  - {k}: {v['hours']}h{'' if v['productive'] else ' (not counted toward goal)'}"
                  for k, v in list(top.items())[:8]]

    if kind == "weekly":
        sites = metrics.top_items(date.fromisoformat(week["week_start"]), date.fromisoformat(week["week_end"]), "domain", 8)
        if sites:
            lines += ["", "Top sites this week:"]
            lines += [f"  - {s['key']}: {s['hours']}h ({s['category']})" for s in sites]

    return "\n".join(lines), week


def _fallback_report(kind: str, week: dict, facts: str) -> str:
    """Deterministic prose when the Claude CLI is unavailable. Same facts, plainer voice."""
    w = week
    at_risk = w["overdue"] + w["at_risk"]
    focus = sorted(
        [s for s in w["stories"] if s["status"] != "done"],
        key=lambda s: (s["days_left"] if s["days_left"] is not None else 99, s["priority"]),
    )[:3]

    if kind == "weekly":
        parts = [
            "### What landed",
            f"- {w['stories_done']} of {w['stories_total']} stories done ({w['stories_pct']}%).",
            f"- {w['logged_hours']}h logged against a {w['target_hours']}h target ({w['hours_pct']}%).",
            "",
            "### What slipped",
        ]
        if at_risk:
            parts += [f"- {s['key']} '{s['title']}' - {s['logged_hours']}h of {s['target_hours']}h." for s in at_risk]
        else:
            parts.append("- Nothing overdue.")
        if w["distraction_hours"] > 0:
            parts.append(f"- {w['distraction_hours']}h went to non-goal activity.")
        parts += ["", "### Next week"]
        parts += [f"- Carry over {s['key']} '{s['title']}' ({max(0.0, s['target_hours'] - s['logged_hours']):.1f}h left)." for s in focus] or ["- Set new stories for the week."]
        return "\n".join(parts)

    parts = [
        "### Yesterday",
        f"- {w['logged_hours']}h logged so far this week ({w['hours_pct']}% of the {w['target_hours']}h target).",
        "",
        "### Today",
    ]
    parts += [
        f"- {s['key']} '{s['title']}': {max(0.0, s['target_hours'] - s['logged_hours']):.1f}h remaining."
        for s in focus
    ] or ["- No open stories. Add this week's goals to the board."]
    parts += ["", "### Watch out for"]
    if at_risk:
        parts += [
            f"- {s['key']} is {'overdue' if s['overdue'] else f'due in {s['days_left']}d'}."
            for s in at_risk
        ]
    elif not w["on_pace"]:
        parts.append(f"- You are {abs(w['pace_delta'])}h behind pace for this point in the week.")
    else:
        parts.append("- Nothing at risk. Keep the pace.")
    return "\n".join(parts)


def generate_report(kind: str = "standup", force: bool = False) -> dict:
    """kind: standup | evening | weekly."""
    period_start = (
        db.week_start().isoformat() if kind == "weekly" else date.today().isoformat()
    )
    if not force:
        existing = db.one(
            "SELECT * FROM agent_report WHERE kind = ? AND period_start = ?", (kind, period_start)
        )
        if existing:
            return dict(existing)

    facts, week = _facts_block(kind)
    template = _WEEKLY if kind == "weekly" else _STANDUP
    body = llm.generate(template.format(facts=facts), system=_SYSTEM)
    engine = "claude"
    if not body:
        body = _fallback_report(kind, week, facts)
        engine = "rules"

    period_end = week["week_end"] if kind == "weekly" else period_start
    db.execute(
        """INSERT INTO agent_report(kind, period_start, period_end, created_at, body_md, metrics_json, engine)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(kind, period_start) DO UPDATE SET
             body_md = excluded.body_md,
             created_at = excluded.created_at,
             metrics_json = excluded.metrics_json,
             engine = excluded.engine""",
        (
            kind, period_start, period_end, db.ts(db.now()), body,
            json.dumps({k: v for k, v in week.items() if k not in ("stories", "overdue", "at_risk")}),
            engine,
        ),
    )
    log.info("Generated %s report via %s", kind, engine)
    return dict(db.one("SELECT * FROM agent_report WHERE kind = ? AND period_start = ?", (kind, period_start)))


def latest_report(kind: str | None = None) -> dict | None:
    if kind:
        row = db.one("SELECT * FROM agent_report WHERE kind = ? ORDER BY created_at DESC LIMIT 1", (kind,))
    else:
        row = db.one("SELECT * FROM agent_report ORDER BY created_at DESC LIMIT 1")
    return dict(row) if row else None


# --------------------------------------------------------------------------------------
# The scheduled tick
# --------------------------------------------------------------------------------------

def run_admin_cycle(kind: str = "standup") -> dict:
    """One full pass: classify new sites, check deadlines, pick work up, write the report."""
    result: dict = {"kind": kind}
    try:
        if config.get("agent.auto_classify_unknown", True):
            result["classified"] = classify.classify_unknown_with_llm()
    except Exception:  # noqa: BLE001
        log.exception("Classification pass failed")
        result["classified"] = []

    try:
        result["alerts"] = evaluate_alerts()
    except Exception:  # noqa: BLE001
        log.exception("Alert evaluation failed")
        result["alerts"] = []

    try:
        result["picked_up"] = pick_up_next()
    except Exception:  # noqa: BLE001
        log.exception("Auto pick-up failed")
        result["picked_up"] = None

    try:
        result["report"] = generate_report(kind, force=True)
    except Exception:  # noqa: BLE001
        log.exception("Report generation failed")
        result["report"] = None

    db.kv_set("last_admin_cycle", db.ts(db.now()))
    return result
