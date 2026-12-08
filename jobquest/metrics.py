"""All the numbers the dashboard and the agent read.

Attribution model (worth understanding, because it decides your goal %):

  * Tracked time comes only from ingest.TIME_SOURCES, so browser history rows and
    zero-length markers never inflate hours.
  * "Productive" means the event's category is flagged productive in categories.yaml.
  * A story earns hours two ways:
      1. Explicitly - a worklog entry, or an event tagged with that story_id.
      2. By category - the week's pool of tracked time for the story's category is shared
         among that week's stories in the same category, in proportion to target_hours.
    So two 5h "practice" stories in one week each absorb half of that week's practice time.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

from . import config, db, ingest

_TIME_SRC = ",".join(f"'{s}'" for s in ingest.TIME_SOURCES)


def passive_credit() -> float:
    """How much of a passive second counts as a worked second (0.0 - 1.0).

    Passive time is focused-but-not-typing: reading a diff, watching a run finish. It is
    recorded either way; this only decides how much of it hours are allowed to claim.
    """
    try:
        return min(1.0, max(0.0, float(config.get("tracking.passive_credit", 1.0))))
    except (TypeError, ValueError):
        return 1.0


def _secs(column: str = "duration_s") -> str:
    """SQL for weighted seconds. The weight is coerced to a float, so it is never a
    vector for injection even though settings.json is user-editable."""
    return f"({column} * CASE WHEN engagement = 'passive' THEN {passive_credit():.4f} ELSE 1 END)"


def _fmt(d: date) -> str:
    return d.isoformat()


def _upper(end: date) -> str:
    """Exclusive upper bound for an inclusive day range.

    Filters are written `started_at >= start AND started_at < end+1day` rather than
    `date(started_at) BETWEEN ...`: timestamps are ISO strings, so the two are equivalent,
    but wrapping the column in date() stops SQLite using ix_activity_started and turns every
    rollup into a full table scan (125k rows and growing).
    """
    return _fmt(end + timedelta(days=1))


def hours(seconds: float) -> float:
    return round(seconds / 3600.0, 2)


# --------------------------------------------------------------------------------------
# Raw rollups
# --------------------------------------------------------------------------------------

def category_seconds(start: date, end: date, device: str | None = None) -> dict[str, float]:
    """Seconds per category over [start, end] inclusive."""
    sql = f"""SELECT category, SUM({_secs()}) AS s
                FROM activity_event
               WHERE source IN ({_TIME_SRC})
                 AND started_at >= ? AND started_at < ?"""
    params: list = [_fmt(start), _upper(end)]
    if device:
        sql += " AND device = ?"
        params.append(device)
    sql += " GROUP BY category"
    return {r["category"] or "neutral": r["s"] or 0.0 for r in db.query(sql, tuple(params))}


def daily_seconds(start: date, end: date, device: str | None = None) -> dict[str, dict[str, float]]:
    """{'2026-09-03': {'productive': 1234.0, 'total': 2345.0}}"""
    prod = config.productive_categories()
    sql = f"""SELECT date(started_at) AS d, category, SUM({_secs()}) AS s
                FROM activity_event
               WHERE source IN ({_TIME_SRC}) AND started_at >= ? AND started_at < ?"""
    params: list = [_fmt(start), _upper(end)]
    if device:
        sql += " AND device = ?"
        params.append(device)
    rows = db.query(sql + " GROUP BY d, category", tuple(params))
    out: dict[str, dict[str, float]] = defaultdict(lambda: {"productive": 0.0, "total": 0.0})
    for r in rows:
        bucket = out[r["d"]]
        bucket["total"] += r["s"] or 0.0
        if (r["category"] or "neutral") in prod:
            bucket["productive"] += r["s"] or 0.0
    # Fill gaps so charts show real zeros rather than skipping days.
    cur = start
    while cur <= end:
        out.setdefault(_fmt(cur), {"productive": 0.0, "total": 0.0})
        cur += timedelta(days=1)
    return dict(sorted(out.items()))


def top_items(start: date, end: date, field: str = "domain", limit: int = 12,
              device: str | None = None) -> list[dict]:
    """Time per app/domain/title, with the category the time actually went to.

    Grouping by the field alone and selecting a bare `category` let SQLite return an
    arbitrary row's value for the whole group - which labelled all 16h of a browser
    "building" on the strength of one dashboard tab. Group by both, then keep the
    category holding the most seconds and report how dominant it really is.
    """
    if field not in ("domain", "app", "title"):
        raise ValueError(f"unsupported field {field!r}")
    sql = f"""SELECT {field} AS k, category, SUM({_secs()}) AS s, COUNT(*) AS n
                FROM activity_event
               WHERE source IN ({_TIME_SRC})
                 AND {field} IS NOT NULL AND {field} <> ''
                 AND started_at >= ? AND started_at < ?"""
    params: list = [_fmt(start), _upper(end)]
    if device:
        sql += " AND device = ?"
        params.append(device)
    rows = db.query(sql + f" GROUP BY {field}, category", tuple(params))

    agg: dict[str, dict] = {}
    for r in rows:
        item = agg.setdefault(r["k"], {"key": r["k"], "seconds": 0.0, "events": 0, "by_cat": {}})
        secs = r["s"] or 0.0
        item["seconds"] += secs
        item["events"] += r["n"]
        cat = r["category"] or "neutral"
        item["by_cat"][cat] = item["by_cat"].get(cat, 0.0) + secs

    out = []
    for item in sorted(agg.values(), key=lambda i: i["seconds"], reverse=True)[:limit]:
        ranked = sorted(item["by_cat"].items(), key=lambda kv: kv[1], reverse=True)
        top_cat, top_secs = ranked[0]
        out.append(
            {
                "key": item["key"],
                "category": top_cat,
                "hours": hours(item["seconds"]),
                "events": item["events"],
                # How much of this item's time the headline category really covers, and
                # the full split, so a mixed app is not presented as a single verdict.
                "category_share": round(100 * top_secs / item["seconds"], 1) if item["seconds"] else 0.0,
                "categories": [
                    {"category": c, "hours": hours(s)} for c, s in ranked if hours(s) > 0
                ],
            }
        )
    return out


def engagement_split(start: date, end: date, device: str | None = None) -> dict:
    """Active vs passive seconds over the range, and what passive is actually credited."""
    sql = f"""SELECT engagement, SUM(duration_s) AS raw, SUM({_secs()}) AS weighted
                FROM activity_event
               WHERE source IN ({_TIME_SRC}) AND started_at >= ? AND started_at < ?"""
    params: list = [_fmt(start), _upper(end)]
    if device:
        sql += " AND device = ?"
        params.append(device)
    rows = db.query(sql + " GROUP BY engagement", tuple(params))
    by = {r["engagement"] or "active": (r["raw"] or 0.0, r["weighted"] or 0.0) for r in rows}
    active_raw = by.get("active", (0.0, 0.0))[0]
    passive_raw, passive_weighted = by.get("passive", (0.0, 0.0))
    return {
        "active_hours": hours(active_raw),
        "passive_hours": hours(passive_raw),
        "passive_counted_hours": hours(passive_weighted),
        "credit": passive_credit(),
        "passive_pct": round(100 * passive_raw / (active_raw + passive_raw), 1)
        if (active_raw + passive_raw) else 0.0,
    }


def device_summary(start: date, end: date, device: str, limit: int = 20) -> dict:
    """Everything one device contributed over a range, in one payload.

    Deliberately shared: the laptop's Mobile tab and the Android app's Laptop tab are the
    same question asked in opposite directions, so they read the same shape rather than
    drifting apart.
    """
    prod = config.productive_categories()
    cats = category_seconds(start, end, device=device)
    daily = daily_seconds(start, end, device=device)
    total = sum(cats.values())
    productive = sum(v for k, v in cats.items() if k in prod)
    last = db.one(
        "SELECT MAX(ended_at) AS m FROM activity_event WHERE device = ?", (device,)
    )
    return {
        "device": device,
        "start": _fmt(start),
        "end": _fmt(end),
        "hours": {
            "total": hours(total),
            "productive": hours(productive),
            "productive_pct": round(100 * productive / total, 1) if total else 0.0,
        },
        "engagement": engagement_split(start, end, device=device),
        "categories": [
            {
                "category": k,
                "label": config.categories().get(k, {}).get("label", k),
                "hours": hours(v),
                "productive": k in prod,
            }
            for k, v in sorted(cats.items(), key=lambda kv: kv[1], reverse=True)
        ],
        "apps": top_items(start, end, "app", limit, device=device),
        "daily": [
            {"date": d, "productive": hours(v["productive"]), "total": hours(v["total"])}
            for d, v in daily.items()
        ],
        "last_seen": last["m"] if last else None,
        "has_data": total > 0 or bool(last and last["m"]),
    }


def known_devices() -> list[str]:
    return [r["device"] for r in db.query(
        "SELECT DISTINCT device FROM activity_event WHERE device IS NOT NULL ORDER BY device")]


def sites_visited(start: date, end: date, limit: int = 40) -> list[dict]:
    """Every distinct site touched, including ones with no focused-time data."""
    rows = db.query(
        f"""SELECT domain,
                  category,
                  COUNT(*) AS visits,
                  SUM(CASE WHEN source IN ({_TIME_SRC}) THEN {_secs()} ELSE 0 END) AS s,
                  MAX(started_at) AS last_seen
             FROM activity_event
            WHERE domain IS NOT NULL AND domain <> ''
              AND started_at >= ? AND started_at < ?
         GROUP BY domain
         ORDER BY s DESC, visits DESC
            LIMIT ?""",
        (_fmt(start), _upper(end), limit),
    )
    return [
        {
            "domain": r["domain"],
            "category": r["category"] or "neutral",
            "visits": r["visits"],
            "hours": hours(r["s"] or 0),
            "last_seen": r["last_seen"],
        }
        for r in rows
    ]


# --------------------------------------------------------------------------------------
# Story attribution
# --------------------------------------------------------------------------------------

def story_hours(week_start: date) -> dict[int, float]:
    """Hours earned by each story in the given week."""
    week_end = week_start + timedelta(days=6)
    stories = db.query(
        "SELECT id, category, target_hours FROM story WHERE week_start = ?", (_fmt(week_start),)
    )
    if not stories:
        return {}

    earned: dict[int, float] = {s["id"]: 0.0 for s in stories}

    # 1. Explicit worklogs.
    for r in db.query(
        """SELECT story_id, SUM(seconds) AS s FROM worklog
            WHERE story_id IS NOT NULL AND started_at >= ? AND started_at < ?
         GROUP BY story_id""",
        (_fmt(week_start), _upper(week_end)),
    ):
        if r["story_id"] in earned:
            earned[r["story_id"]] += r["s"] or 0.0

    # 2. Activity explicitly tagged to a story.
    tagged_pool: dict[tuple[int, str], float] = {}
    for r in db.query(
        f"""SELECT story_id, category, SUM({_secs()}) AS s FROM activity_event
             WHERE story_id IS NOT NULL AND source IN ({_TIME_SRC})
               AND started_at >= ? AND started_at < ?
          GROUP BY story_id, category""",
        (_fmt(week_start), _upper(week_end)),
    ):
        if r["story_id"] in earned:
            earned[r["story_id"]] += r["s"] or 0.0
            key = (r["story_id"], r["category"] or "neutral")
            tagged_pool[key] = tagged_pool.get(key, 0.0) + (r["s"] or 0.0)

    # 3. Share the remaining category pool proportionally to target_hours.
    pools = category_seconds(week_start, week_end)
    already_tagged: dict[str, float] = defaultdict(float)
    for (_sid, cat), secs in tagged_pool.items():
        already_tagged[cat] += secs

    by_category: dict[str, list] = defaultdict(list)
    for s in stories:
        if s["category"]:
            by_category[s["category"]].append(s)

    for cat, members in by_category.items():
        pool = max(0.0, pools.get(cat, 0.0) - already_tagged.get(cat, 0.0))
        if pool <= 0:
            continue
        weights = [max(m["target_hours"] or 0.0, 0.0) for m in members]
        total_w = sum(weights)
        for member, w in zip(members, weights):
            share = (w / total_w) if total_w > 0 else (1.0 / len(members))
            earned[member["id"]] += pool * share

    return earned


def story_progress(week_start: date) -> list[dict]:
    earned = story_hours(week_start)
    rows = db.query(
        """SELECT s.*, e.title AS epic_title, e.key AS epic_key
             FROM story s LEFT JOIN epic e ON e.id = s.epic_id
            WHERE s.week_start = ?
         ORDER BY s.priority, s.due_date IS NULL, s.due_date, s.id""",
        (_fmt(week_start),),
    )
    today = date.today()
    out = []
    for r in rows:
        logged = hours(earned.get(r["id"], 0.0))
        target = float(r["target_hours"] or 0.0)
        pct = round(100 * logged / target, 1) if target > 0 else (100.0 if r["status"] == "done" else 0.0)
        due = date.fromisoformat(r["due_date"]) if r["due_date"] else None
        days_left = (due - today).days if due else None
        out.append(
            {
                "id": r["id"],
                "key": r["key"],
                "title": r["title"],
                "description": r["description"],
                "status": r["status"],
                "priority": r["priority"],
                "category": r["category"],
                "epic_id": r["epic_id"],
                "epic_key": r["epic_key"],
                "epic_title": r["epic_title"],
                "week_start": r["week_start"],
                "target_hours": target,
                "logged_hours": logged,
                "pct": min(pct, 999.0),
                "due_date": r["due_date"],
                "days_left": days_left,
                "overdue": bool(due and days_left is not None and days_left < 0 and r["status"] != "done"),
                "at_risk": bool(
                    due
                    and days_left is not None
                    and 0 <= days_left <= int(config.get("goals.deadline_warning_days", 3))
                    and r["status"] != "done"
                ),
                "picked_up_at": r["picked_up_at"],
            }
        )
    return out


# --------------------------------------------------------------------------------------
# Headline summaries
# --------------------------------------------------------------------------------------

def week_summary(week_start: date | None = None) -> dict:
    ws = week_start or db.week_start()
    we = ws + timedelta(days=6)
    prod = config.productive_categories()

    cats = category_seconds(ws, we)
    productive_s = sum(v for k, v in cats.items() if k in prod)
    total_s = sum(cats.values())

    stories = story_progress(ws)
    target_hours = sum(s["target_hours"] for s in stories)
    if not target_hours:
        target_hours = float(config.get("goals.default_weekly_target_hours", 25))

    done = [s for s in stories if s["status"] == "done"]
    overdue = [s for s in stories if s["overdue"]]
    at_risk = [s for s in stories if s["at_risk"]]

    # Pace: how far through the week we are, so "behind" means behind *for today*.
    today = date.today()
    if today < ws:
        elapsed = 0.0
    elif today > we:
        elapsed = 1.0
    else:
        elapsed = ((today - ws).days + 1) / 7.0

    logged_hours = hours(productive_s)
    hours_pct = round(100 * logged_hours / target_hours, 1) if target_hours else 0.0
    expected_hours = round(target_hours * elapsed, 1)

    return {
        "week_start": _fmt(ws),
        "week_end": _fmt(we),
        "target_hours": round(target_hours, 1),
        "logged_hours": logged_hours,
        "total_tracked_hours": hours(total_s),
        "distraction_hours": hours(sum(v for k, v in cats.items() if k not in prod)),
        "hours_pct": hours_pct,
        "expected_hours": expected_hours,
        "pace_delta": round(logged_hours - expected_hours, 1),
        "on_pace": logged_hours >= expected_hours,
        "elapsed_pct": round(elapsed * 100, 1),
        "stories_total": len(stories),
        "stories_done": len(done),
        "stories_pct": round(100 * len(done) / len(stories), 1) if stories else 0.0,
        "overdue": overdue,
        "at_risk": at_risk,
        "stories": stories,
        "by_category": {
            k: {"hours": hours(v), "productive": k in prod} for k, v in sorted(cats.items(), key=lambda kv: -kv[1])
        },
        "daily": {d: {"productive": hours(v["productive"]), "total": hours(v["total"])} for d, v in daily_seconds(ws, we).items()},
    }


def day_summary(day: date | None = None) -> dict:
    d = day or date.today()
    prod = config.productive_categories()
    cats = category_seconds(d, d)
    productive_s = sum(v for k, v in cats.items() if k in prod)

    from .watcher import session as session_watcher

    bounds = session_watcher.day_bounds(datetime.combine(d, datetime.min.time()))

    ws = db.week_start(d)
    weekly_target = sum(s["target_hours"] for s in story_progress(ws)) or float(
        config.get("goals.default_weekly_target_hours", 25)
    )
    daily_target = round(weekly_target / 5.0, 1)  # a 5-day working week

    logged = hours(productive_s)
    return {
        "date": _fmt(d),
        "logged_hours": logged,
        "total_tracked_hours": hours(sum(cats.values())),
        "distraction_hours": hours(sum(v for k, v in cats.items() if k not in prod)),
        "daily_target": daily_target,
        "pct": round(100 * logged / daily_target, 1) if daily_target else 0.0,
        "first_login": bounds["first_login"],
        "last_logout": bounds["last_logout"] or bounds["last_activity"],
        "by_category": {k: hours(v) for k, v in sorted(cats.items(), key=lambda kv: -kv[1])},
        "top_domains": top_items(d, d, "domain", 8),
        "top_apps": top_items(d, d, "app", 8),
    }


def streak() -> int:
    """Consecutive days back from today hitting at least half the daily target."""
    weekly = float(config.get("goals.default_weekly_target_hours", 25))
    threshold_s = (weekly / 5.0) * 3600 * 0.5
    prod = config.productive_categories()
    count = 0
    cursor = date.today()
    for _ in range(120):
        cats = category_seconds(cursor, cursor)
        got = sum(v for k, v in cats.items() if k in prod)
        if got >= threshold_s:
            count += 1
        elif cursor != date.today():  # today still has time left to qualify
            break
        cursor -= timedelta(days=1)
    return count
