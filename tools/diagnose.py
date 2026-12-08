"""Is JobQuest actually collecting data? Read-only, safe to run any time.

    .venv\\Scripts\\python.exe tools\\diagnose.py

Run it twice a minute apart while using the laptop: if "rows today" and the last
window-event timestamp both advance, collection is working.
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jobquest import db  # noqa: E402


def main() -> int:
    print("DB:", db.DB_PATH, "| exists:", os.path.exists(db.DB_PATH))
    if os.path.exists(db.DB_PATH):
        print(f"DB last written: {time.time() - os.path.getmtime(db.DB_PATH):.0f}s ago")

    print("\n=== activity_event by source ===")
    rows = db.query(
        """SELECT source, COUNT(*) n, ROUND(SUM(duration_s)/3600.0,2) hrs, MAX(started_at) last
             FROM activity_event GROUP BY source ORDER BY n DESC"""
    )
    if not rows:
        print("  (EMPTY - nothing has ever been recorded)")
    for r in rows:
        print(f"  {r['source']:<17} n={r['n']:<6} hours={r['hrs'] or 0:<7} last={r['last']}")

    print("\n=== last 8 window events (app-level time) ===")
    for r in db.query(
        """SELECT started_at, ROUND(duration_s) d, app, substr(IFNULL(title,''),1,45) t
             FROM activity_event WHERE source='window' ORDER BY started_at DESC LIMIT 8"""
    ):
        print(f"  {r['started_at']}  {r['d']:>5}s  {(r['app'] or '?'):<22} {r['t']}")

    print("\n=== last 6 browser_ext events (real per-site seconds) ===")
    ext = db.query(
        """SELECT started_at, ROUND(duration_s) d, domain FROM activity_event
            WHERE source='browser_ext' ORDER BY started_at DESC LIMIT 6"""
    )
    if not ext:
        print("  (none - the Chrome extension is not loaded.")
        print("   That is why every site shows 0.0h: history polling records visits, not focus time.)")
    for r in ext:
        print(f"  {r['started_at']}  {r['d']:>5}s  {r['domain']}")

    print("\n=== heartbeats / sync cursors ===")
    for k in ("browser_ext_last_seen", "session_sync_since", "history_sync_chrome",
              "history_sync_edge", "last_admin_cycle"):
        print(f"  {k:<24} {db.kv_get(k)}")

    print("\n=== real data, or leftover test fixtures? ===")
    checks = {
        "story 'Form story'": "SELECT COUNT(*) n FROM story WHERE title='Form story'",
        "story 'Overdue thing'": "SELECT COUNT(*) n FROM story WHERE title='Overdue thing'",
        "domain someweirdnewsite.dev":
            "SELECT COUNT(*) n FROM activity_event WHERE domain='someweirdnewsite.dev'",
        "fake phone rows":
            "SELECT COUNT(*) n FROM activity_event WHERE app='com.linkedin.android'",
    }
    dirty = False
    for label, q in checks.items():
        n = db.one(q)["n"]
        dirty = dirty or bool(n)
        print(f"  {label:<32} {n}")
    print("  => " + ("TEST FIXTURES PRESENT - wipe data/jobquest.db*" if dirty
                     else "clean: real data only"))

    print("\n=== today ===")
    r = db.one(
        """SELECT COUNT(*) n, ROUND(SUM(duration_s)/60.0) mins FROM activity_event
            WHERE date(started_at)=date('now','localtime')
              AND source IN ('window','browser_ext','android')"""
    )
    print(f"  rows today: {r['n']}   tracked minutes today: {r['mins'] or 0}")
    sess = db.query(
        "SELECT kind, at FROM session_event WHERE date(at)=date('now','localtime') ORDER BY at"
    )
    print("  session events today:", [f"{x['kind']}@{x['at'][11:16]}" for x in sess][:12] or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
