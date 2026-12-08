"""Build a self-contained demo database full of FICTIONAL data.

    python tools/make_demo_data.py            # writes demo_data/ next to run.py
    python tools/make_demo_data.py --reset    # wipe and rebuild it

Everything here is invented: the person (Alex Rivera), the companies, the postings, the
interviews. Dates are relative to today, so the demo always looks like a live job hunt in
week six. It writes ONLY under demo_data/ and refuses to run against the real data folder.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = ROOT / "demo_data"

# Must be set before jobquest.config is imported: it reads these at import time.
os.environ["JOBQUEST_DATA_DIR"] = str(DEMO_DIR)
os.environ["JOBQUEST_SECRETS"] = str(DEMO_DIR / "demo-overlay.json")
os.environ["JOBQUEST_RADAR"] = str(DEMO_DIR / "radar.yaml")
sys.path.insert(0, str(ROOT))

# Overlay that makes the demo hermetic: no job-feed polling, no Claude CLI, loopback only.
OVERLAY = {
    "server": {"host": "127.0.0.1", "port": 8790, "https": False, "api_token": None},
    "radar": {"enabled": False},
    "llm": {"enabled": False},
    "sync": {"calendar_ics_urls": [], "imap_user": None, "imap_app_password": None},
}

rnd = random.Random(7)  # fixed seed: same demo every time


def build() -> None:
    from jobquest import agile, config, db

    assert config.DATA_DIR == DEMO_DIR, "refusing to touch anything but demo_data/"
    db.init()
    today = date.today()
    now = db.now()
    ws = db.week_start(today)

    # ---------------------------------------------------------------- epic + stories
    epic = agile.create_epic(
        title="Land a senior platform engineer role",
        description=(
            "Move from a stalled team into a senior platform / backend role at a product "
            "company. Six-week sprint block: apply steadily, keep interview skills sharp, "
            "ship one portfolio project."
        ),
        target_date=(today + timedelta(days=45)).isoformat(),
    )

    # (title, category, target_h, priority, per-week status pattern)
    weekly = [
        ("Send 10 tailored applications", "applications", 6, 1),
        ("Solve 12 algorithm + 3 system-design problems", "practice", 7, 2),
        ("Ship the rate-limiter portfolio project", "building", 8, 2),
        ("Read: Designing Data-Intensive Applications ch. 5-7", "learning", 4, 3),
        ("Reach out to 8 engineers for referrals", "networking", 3, 3),
    ]
    story_ids: dict[tuple[int, int], int] = {}
    for k in range(5, -1, -1):  # k weeks ago
        wk = ws - timedelta(days=7 * k)
        friday = wk + timedelta(days=4)
        for i, (title, cat, hrs, prio) in enumerate(weekly):
            sid = agile.create_story(
                title=title, epic_id=epic, category=cat, target_hours=hrs,
                week_start=wk.isoformat(), due_date=friday.isoformat(), priority=prio,
                description="",
            )
            story_ids[(k, i)] = sid
            if k > 0:
                done = rnd.random() < 0.8
                db.execute(
                    "UPDATE story SET status=?, completed_at=?, created_at=? WHERE id=?",
                    ("done" if done else "todo",
                     db.ts(datetime.combine(friday, datetime.min.time()) + timedelta(hours=17)) if done else None,
                     db.ts(datetime.combine(wk, datetime.min.time()) + timedelta(hours=8)), sid),
                )
            else:
                status = ["in_progress", "in_progress", "in_progress", "todo", "todo"][i]
                db.execute("UPDATE story SET status=?, created_at=? WHERE id=?",
                           (status, db.ts(datetime.combine(wk, datetime.min.time()) + timedelta(hours=8)), sid))

    # one extra story pushed onto the board by the interview
    interview_story = agile.create_story(
        title="Prep: Northwind Labs technical round", epic_id=epic, category="interviews",
        target_hours=5, week_start=ws.isoformat(), due_date=(today + timedelta(days=2)).isoformat(),
        priority=1, description="Review caching, rate limiting and queue design. Two mock rounds.",
    )
    db.execute("UPDATE story SET status='in_progress' WHERE id=?", (interview_story,))

    tasks = {
        story_ids[(0, 0)]: [("Shortlist 10 roles from the radar", 1), ("Tailor CV for platform roles", 1),
                            ("Write 3 cover notes", 1), ("Submit applications 6-10", 0)],
        story_ids[(0, 2)]: [("Token-bucket limiter with Redis", 1), ("Add sliding-window variant", 1),
                            ("Load test at 5k rps", 0), ("Write the README + diagram", 0)],
        interview_story: [("Re-read the caching chapter", 1), ("Mock round #1 with a friend", 0),
                          ("Prepare 3 questions for the panel", 0)],
    }
    for sid, items in tasks.items():
        for title, done in items:
            db.execute(
                "INSERT INTO task(story_id, title, status, created_at, completed_at) VALUES (?,?,?,?,?)",
                (sid, title, "done" if done else "todo", db.ts(now - timedelta(days=3)),
                 db.ts(now - timedelta(days=1)) if done else None),
            )

    # ---------------------------------------------------------------- tracked activity
    laptop_blocks = [  # start hour, minutes, app, title, url, domain, category
        (9.0, 85, "Code.exe", "rate_limiter/bucket.py - rate-limiter", None, None, "building"),
        (10.5, 50, "chrome.exe", "Two Sum II - Practice", "https://leetcode.com/problems/two-sum-ii", "leetcode.com", "practice"),
        (11.4, 40, "chrome.exe", "Jobs | LinkedIn", "https://www.linkedin.com/jobs/", "linkedin.com", "applications"),
        (13.3, 60, "chrome.exe", "Designing Data-Intensive Applications", "https://oreilly.com/library/ddia", "oreilly.com", "learning"),
        (14.5, 75, "Code.exe", "README.md - rate-limiter", None, None, "building"),
        (15.9, 25, "chrome.exe", "Messaging | LinkedIn", "https://www.linkedin.com/messaging/", "linkedin.com", "networking"),
        (16.5, 30, "chrome.exe", "r/programming", "https://www.reddit.com/r/programming", "reddit.com", "distraction"),
    ]
    phone_apps = [
        ("com.linkedin.android", "LinkedIn", "applications"), ("com.leetcode", "LeetCode", "practice"),
        ("com.duolingo", "Duolingo", "learning"), ("com.instagram.android", "Instagram", "distraction"),
        ("com.google.android.youtube", "YouTube", "distraction"), ("com.whatsapp", "WhatsApp", "neutral"),
    ]
    rows = []
    for back in range(41, -1, -1):
        d = today - timedelta(days=back)
        weekend = d.weekday() >= 5
        mood = rnd.uniform(0.55, 1.1) * (0.25 if weekend else 1.0)
        if d >= ws:                      # this sprint: show a healthy week even on a Tuesday
            mood = rnd.uniform(1.3, 1.45)
        for hour, mins, app, title, url, domain, cat in laptop_blocks:
            if weekend and cat not in ("building", "learning"):
                continue
            minutes = max(8, mins * mood * rnd.uniform(0.8, 1.2))
            start = datetime.combine(d, datetime.min.time()) + timedelta(hours=hour + rnd.uniform(-0.15, 0.15))
            end = start + timedelta(minutes=minutes)
            if end > now:
                if start >= now:
                    continue
                end = now
            passive = cat in ("learning",) and rnd.random() < 0.5
            src = "browser_ext" if domain else "window"
            rows.append(("laptop", src, db.ts(start), db.ts(end), (end - start).total_seconds(),
                         app, title, url, domain, cat, "passive" if passive else "active"))
        for _ in range(rnd.randint(5, 9)):
            pkg, label, cat = rnd.choice(phone_apps)
            start = datetime.combine(d, datetime.min.time()) + timedelta(hours=rnd.uniform(7.5, 22.5))
            end = start + timedelta(minutes=rnd.uniform(1, 9))
            if end > now:
                continue
            rows.append(("phone", "android", db.ts(start), db.ts(end), (end - start).total_seconds(),
                         pkg, label, "", "", cat, "active"))
    db.executemany(
        """INSERT OR IGNORE INTO activity_event(device, source, started_at, ended_at, duration_s,
               app, title, url, domain, category, engagement) VALUES (?,?,?,?,?,?,?,?,?,?,?)""", rows)

    for domain, cat in [("leetcode.com", "practice"), ("linkedin.com", "applications"),
                        ("oreilly.com", "learning"), ("reddit.com", "distraction"),
                        ("github.com", "building")]:
        db.execute(
            "INSERT OR IGNORE INTO classification(subject, kind, category, source, reason, locked, decided_at)"
            " VALUES (?,?,?,?,?,?,?)", (domain, "domain", cat, "rules", "demo", 0, db.ts(now)))

    for back in range(20):
        d = datetime.combine(today - timedelta(days=back), datetime.min.time())
        if d.weekday() < 5:
            for kind, h in (("logon", 8.7), ("lock", 12.9), ("unlock", 13.2), ("lock", 18.1)):
                at = d + timedelta(hours=h)
                if at < now:
                    db.execute("INSERT OR IGNORE INTO session_event(device, kind, at) VALUES ('laptop',?,?)",
                               (kind, db.ts(at)))

    # ---------------------------------------------------------------- focus sessions (phone)
    for n in range(26):
        started = now - timedelta(days=rnd.randint(0, 13), hours=rnd.randint(0, 9), minutes=rnd.randint(0, 59))
        planned = rnd.choice([25, 25, 45, 50, 90])
        gave_up = rnd.random() < 0.15
        focused = planned * (rnd.uniform(0.3, 0.8) if gave_up else 1.0)
        db.execute(
            """INSERT INTO focus_session(client_uuid, started_at, ended_at, planned_minutes, focused_minutes,
                   completed, gave_up, story_id, blocked_attempts, yarn, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (f"demo-{n:03d}", db.ts(started), db.ts(started + timedelta(minutes=focused)), planned,
             round(focused, 1), 0 if gave_up else 1, 1 if gave_up else 0, story_ids[(0, rnd.randint(0, 4))],
             rnd.randint(0, 6), 0 if gave_up else int(planned // 5), db.ts(started)))

    # ---------------------------------------------------------------- pipeline
    companies = [
        ("Northwind Labs", "Senior Platform Engineer", "referral"), ("Lumen Pay", "Backend Engineer, Payments", "linkedin"),
        ("Brightloop", "Staff Software Engineer", "linkedin"), ("Quillstone", "Platform Engineer", "linkedin"),
        ("Harbor & Vale", "Senior Backend Engineer", "email"), ("Tessellate", "Infrastructure Engineer", "linkedin"),
        ("Oakfield Systems", "Senior SRE", "naukri"), ("Paperplane", "Backend Engineer", "linkedin"),
        ("Fernhill AI", "ML Platform Engineer", "referral"), ("Copperline", "Senior Software Engineer", "linkedin"),
        ("Marlow & Finch", "Platform Engineer", "linkedin"), ("Skyward Freight", "Backend Engineer", "linkedin"),
        ("Pinecrest Health", "Senior Backend Engineer", "manual"), ("Driftwood", "Software Engineer III", "linkedin"),
        ("Atlas Greenhouse", "Platform Engineer", "linkedin"), ("Kestrel Data", "Data Platform Engineer", "linkedin"),
        ("Nimbus Works", "Senior DevOps Engineer", "naukri"), ("Larkspur", "Backend Engineer", "linkedin"),
        ("Orchard Robotics", "Senior Software Engineer", "referral"), ("Bluepeak", "Platform Engineer", "linkedin"),
        ("Ember Games", "Backend Engineer", "linkedin"), ("Cobalt Retail", "Senior Backend Engineer", "linkedin"),
    ]
    statuses = ["interview", "interview", "interview", "screening", "screening", "screening", "applied", "applied",
                "applied", "applied", "applied", "applied", "rejected", "rejected", "rejected", "rejected",
                "ghosted", "ghosted", "ghosted", "applied", "rejected", "applied"]
    app_ids = {}
    for i, ((company, role, src), status) in enumerate(zip(companies, statuses)):
        applied = today - timedelta(days=max(1, 40 - i * 2 + rnd.randint(-1, 1)))
        app_ids[company] = db.execute(
            """INSERT INTO application(epic_id, company, role, source, status, applied_at, last_contact_at,
                   url, notes, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (epic, company, role, src, status, applied.isoformat(),
             (applied + timedelta(days=rnd.randint(1, 9))).isoformat(), f"https://example.com/{i}", "",
             db.ts(datetime.combine(applied, datetime.min.time()))))

    def interview(company, kind, when, status, loc):
        db.execute(
            """INSERT INTO interview(application_id, company, role, kind, scheduled_at, ends_at, location,
                   source, external_id, status, created_at, story_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (app_ids[company], company, next(r for c, r, _ in companies if c == company), kind, db.ts(when),
             db.ts(when + timedelta(hours=1)), loc, "manual", f"demo-{company}-{kind}", status, db.ts(now),
             interview_story if company == "Northwind Labs" and status == "scheduled" else None))

    at = lambda days, hour: datetime.combine(today + timedelta(days=days), datetime.min.time()) + timedelta(hours=hour)
    interview("Northwind Labs", "screen", at(-9, 11), "done", "Google Meet")
    interview("Lumen Pay", "assessment", at(-6, 15), "done", "HackerRank")
    interview("Brightloop", "technical", at(-3, 14), "done", "Zoom")
    interview("Northwind Labs", "technical", at(2, 15), "scheduled", "Google Meet")
    interview("Brightloop", "onsite", at(5, 10), "scheduled", "Brightloop HQ, Bengaluru")
    interview("Quillstone", "screen", at(1, 17), "scheduled", "Phone")

    # ---------------------------------------------------------------- alerts + reports
    for level, code, msg, sid, hours_ago in [
        ("warn", "behind_pace", "Reach out to 8 engineers for referrals is behind pace for this point in the week (38% done).", story_ids[(0, 4)], 3),
        ("info", "interview_soon", "Northwind Labs technical round is in 2 days - prep story is 40% complete.", interview_story, 6),
        ("critical", "due_soon", "Send 10 tailored applications is due tomorrow with 4 hours still to log.", story_ids[(0, 0)], 1),
    ]:
        db.execute("INSERT INTO alert(level, code, message, story_id, created_at) VALUES (?,?,?,?,?)",
                   (level, code, msg, sid, db.ts(now - timedelta(hours=hours_ago))))

    reports = [
        ("standup", today, "Good morning, Alex.\n\n**Today's focus:** the Northwind Labs technical round is two days out, so the prep story moves to the top.\n\n- **Behind:** referrals are at 38% for this point in the week.\n- **Due tomorrow:** the application batch needs about 4 hours.\n- **Ahead:** the rate-limiter project is at 71% - a good block of build time this morning would finish the load test.\n\nPicked up for you: *Prep: Northwind Labs technical round*."),
        ("evening", today - timedelta(days=1), "**Yesterday in numbers:** 5.4 productive hours (108% of the daily pace). Best block: 90 minutes of uninterrupted building.\n\n- 3 applications sent, 1 recruiter reply from Quillstone.\n- 31 minutes on distraction sites, mostly after 4 pm.\n\nTomorrow: protect the morning build block."),
        ("weekly", ws - timedelta(days=7), "## Last week\n\n**Hit 91% of target hours** across five stories; four finished.\n\n- Applications: 11 sent (target 10).\n- Interviews: one technical round completed, one onsite booked.\n- Slipped: referral outreach finished at 5 of 8.\n\n**Pattern:** your strongest days start with building before 10 am. Keep that."),
    ]
    for kind, start, body in reports:
        db.execute(
            "INSERT OR IGNORE INTO agent_report(kind, period_start, period_end, created_at, body_md, engine) VALUES (?,?,?,?,?,?)",
            (kind, start.isoformat(), (start + timedelta(days=6 if kind == 'weekly' else 0)).isoformat(), db.ts(now), body, "rules"))
    db.kv_set("last_admin_cycle", db.ts(now - timedelta(hours=2)))

    # ---------------------------------------------------------------- radar
    postings = [
        ("Fernhill AI", "Senior ML Platform Engineer", "Remote", "top", 0.93, "Strong title match; product company"),
        ("Northwind Labs", "Staff Platform Engineer", "Bengaluru", "top", 0.88, "Platform + backend; you already have a referral"),
        ("Lumen Pay", "Senior Backend Engineer, Ledger", "Remote (IN)", "product", 0.84, "Payments backend; Python/Go"),
        ("Tessellate", "Infrastructure Engineer", "Pune", "product", 0.79, "Infra focus; medium seniority"),
        ("Copperline", "Senior Software Engineer, Billing", "Hyderabad", "product", 0.74, "Backend; billing domain"),
        ("Paperplane", "Backend Engineer", "Remote", "product", 0.71, "Title match; level may be junior"),
        ("Kestrel Data", "Data Platform Engineer", "Remote", "other", 0.66, "Adjacent skills"),
        ("Orchard Robotics", "Senior Software Engineer", "Chennai", "other", 0.63, "Generic title; check the stack"),
        ("Skyward Freight", "Platform Engineer II", "Mumbai", "other", 0.61, "Logistics; platform scope"),
        ("Ember Games", "Backend Engineer, Live Ops", "Remote", "other", 0.52, "Weak match"),
    ]
    for i, (company, title, loc, tier, score, reason) in enumerate(postings):
        db.execute(
            """INSERT INTO job_posting(source, external_id, company, title, location, url, tier, score, reason,
                   status, posted_at, first_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("greenhouse", f"demo-{i}", company, title, loc, f"https://example.com/jobs/{i}", tier, score, reason,
             "new" if i < 6 else rnd.choice(["seen", "dismissed"]),
             db.ts(now - timedelta(days=i // 3)), db.ts(now - timedelta(hours=2 + i * 5))))
    db.kv_set("radar_last_run", db.ts(now - timedelta(minutes=23)))

    # ---------------------------------------------------------------- prep guides
    prep = DEMO_DIR / "prep"
    prep.mkdir(exist_ok=True)
    (prep / "northwind-labs.md").write_text(NORTHWIND, encoding="utf-8")
    (prep / "system-design-bank.md").write_text(BANK, encoding="utf-8")
    from jobquest import prep as prep_mod
    n = 0
    for g in prep_mod.guides():
        full = prep_mod.guide(g["slug"]) or {}
        for sec in full.get("sections", []):
            for c in (b for b in sec.get("blocks", []) if isinstance(b, dict) and b.get("type") == "card"):
                prep_mod.set_mark(c["id"], "known" if n % 3 != 1 else "review")
                n += 1

    print(f"Demo database ready: {db.DB_PATH}")


RADAR_YAML = """queries: [Platform Engineer, Backend Engineer]
companies:
  - {company: Northwind Labs, tier: top, ats: greenhouse, token: northwind}
  - {company: Fernhill AI, tier: top, ats: greenhouse, token: fernhill}
  - {company: Lumen Pay, tier: product, ats: lever, token: lumenpay}
  - {company: Tessellate, tier: product, ats: ashby, token: tessellate}
  - {company: Copperline, tier: product, ats: greenhouse, token: copperline}
"""

NORTHWIND = """---
title: Northwind Labs - Senior Platform Engineer
company: Northwind Labs
tab: Northwind
kind: interview
order: 1
summary: Technical round. Expect caching, rate limiting and queue design, then a live coding problem.
---

# What they will probe

- Systems that stay up under load: caching, back-pressure, rate limiting.
- How you reason about trade-offs out loud.

## Q: How would you design a distributed rate limiter?
tags: system-design, redis
Start with the **requirement**: per-user limits, low latency, tolerant of a Redis blip.

- **Token bucket** in Redis: one key per user, refilled lazily from a timestamp on each request.
- Make the check-and-decrement **atomic** with a Lua script, so two nodes never double-spend.
- On Redis failure, **fail open** for read endpoints and closed for money-moving ones.

Trade-off: a sliding-window log is exact but costs memory; a bucket is cheap and good enough.

## Q: Cache stampede - what is it and how do you stop it?
tags: caching
Many requests miss at once when a hot key expires and all hit the database together.

- **Request coalescing**: only one caller rebuilds, the rest wait.
- **Jittered TTLs** so keys do not expire in lockstep.
- **Stale-while-revalidate**: serve the old value while one worker refreshes it.

## Q: When would you choose a queue over a direct call?
tags: queues
When the caller does not need the result now, or the downstream is slower or flakier than the caller.

- Smooths bursts and gives **retries** for free.
- Costs you ordering guarantees and adds an operational dependency.

# Questions to ask them

- How do you roll out a risky change across regions?
- What does on-call look like for this team?
"""

BANK = """---
title: System design essentials
tab: Design
kind: bank
order: 2
summary: Short flash cards for the building blocks that show up in every design round.
---

# Building blocks

## Q: Explain the CAP theorem in one breath.
tags: distributed
During a network **partition** you must pick between **consistency** and **availability**. Without a partition you get both, so the real choice is about behaviour when things break.

## Q: Consistent hashing - why?
tags: distributed
It lets you add or remove a node while moving only about 1/N of the keys, instead of reshuffling everything. **Virtual nodes** even out the load.

## Q: Read-through vs write-through cache?
tags: caching
Read-through loads on a miss. Write-through updates cache and store together, so reads stay fresh but writes cost more.

## Q: How do you make an API call safely retryable?
tags: reliability
Use an **idempotency key**: the server stores the result under that key and returns it again on a repeat, so a retry never double-charges.

## Q: SQL or NoSQL for a new service?
tags: storage
Default to **SQL** until a concrete access pattern - huge write volume, flexible documents, global distribution - says otherwise.
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete demo_data/ and rebuild")
    args = ap.parse_args()
    if DEMO_DIR.exists():
        if not args.reset:
            print(f"{DEMO_DIR} already exists. Re-run with --reset to rebuild it.")
            return 1
        shutil.rmtree(DEMO_DIR)
    DEMO_DIR.mkdir()
    (DEMO_DIR / "demo-overlay.json").write_text(json.dumps(OVERLAY, indent=2), encoding="utf-8")
    (DEMO_DIR / "radar.yaml").write_text(RADAR_YAML, encoding="utf-8")
    build()
    return 0


if __name__ == "__main__":
    sys.exit(main())


