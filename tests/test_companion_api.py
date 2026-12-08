"""The JSON surface the Android companion app depends on."""
import sqlite3

from jobquest import db

EPOCH_MS = 1_789_000_000_000  # a fixed instant, sent as a JSON number like the phone does


def _phone_rows():
    return db.query("SELECT * FROM activity_event WHERE device = 'phone' ORDER BY started_at")


# --- phone usage ingest ------------------------------------------------------------------

def test_android_repost_is_idempotent(client):
    events = {"events": [
        {"package": "com.linkedin.android", "start": EPOCH_MS, "end": EPOCH_MS + 120_000},
        {"package": "com.instagram.android", "start": EPOCH_MS + 130_000, "end": EPOCH_MS + 190_000},
    ]}
    first = client.post("/api/ingest/android", json=events).json()
    second = client.post("/api/ingest/android", json=events).json()
    assert first["inserted"] == 2
    assert second["inserted"] == 0
    rows = _phone_rows()
    assert len(rows) == 2
    assert all(r["url"] == "" for r in rows)
    assert rows[0]["category"] == "networking"


def test_android_skips_short_and_clamps_long_slices(client):
    res = client.post("/api/ingest/android", json={"events": [
        {"package": "com.whatsapp", "start": EPOCH_MS, "end": EPOCH_MS + 1_000},
        {"package": "com.naukri.jobsforme", "start": EPOCH_MS, "end": EPOCH_MS + 10 * 3600_000},
    ]}).json()
    assert res == {"inserted": 1, "skipped": 1, "received": 2}
    assert _phone_rows()[0]["duration_s"] == 4 * 3600


def test_migration_removes_old_null_url_duplicates(fresh_db, monkeypatch):
    c = sqlite3.connect(db.DB_PATH)
    row = ("phone", "android", "2026-09-01T10:00:00", "2026-09-01T10:05:00", 300.0, "com.whatsapp")
    for _ in range(3):
        c.execute(
            """INSERT INTO activity_event(device, source, started_at, ended_at, duration_s, app, url)
               VALUES (?,?,?,?,?,?,NULL)""", row)
    c.execute("DELETE FROM kv WHERE k = 'migrated.android_url_blank'")
    c.commit()
    c.close()

    monkeypatch.setattr(db, "_initialised", False)
    db.init()

    rows = _phone_rows()
    assert len(rows) == 1
    assert rows[0]["url"] == ""
    assert db.kv_get("migrated.android_url_blank")


# --- optional token ----------------------------------------------------------------------

def test_token_required_from_the_network(phone_client, api_token):
    assert phone_client.get("/api/devices").status_code == 401
    ok = phone_client.get("/api/devices", headers={"X-JobQuest-Token": api_token})
    assert ok.status_code == 200
    assert ok.json()["auth_required"] is True


def test_loopback_never_needs_the_token(client, api_token):
    # The Chrome extension posts from 127.0.0.1 and cannot send a header.
    res = client.post("/api/ingest/browser", json={"events": []})
    assert res.status_code == 200


def test_no_token_configured_means_open(phone_client):
    res = phone_client.get("/api/devices")
    assert res.status_code == 200
    assert res.json()["auth_required"] is False
    assert res.json()["api_version"] == 1


# --- categories --------------------------------------------------------------------------

def test_categories_shape(client):
    body = client.get("/api/categories").json()
    assert "applications" in body["productive"]
    assert "distraction" not in body["productive"]
    assert body["android"]["com.linkedin.android"] == "networking"
    assert body["colors"]["applications"].startswith("#")


def test_android_override_is_recorded_as_android(client):
    res = client.post("/api/categories/android",
                      json={"package": "Com.WhatsApp", "category": "networking"})
    assert res.status_code == 200
    row = db.one("SELECT * FROM classification WHERE subject = 'com.whatsapp'")
    assert row["kind"] == "android" and row["locked"] == 1
    assert client.get("/api/categories").json()["overrides"] == {"com.whatsapp": "networking"}


def test_android_override_validates(client):
    assert client.post("/api/categories/android",
                       json={"package": "not a package", "category": "networking"}).status_code == 400
    assert client.post("/api/categories/android",
                       json={"package": "com.whatsapp", "category": "nope"}).status_code == 400


# --- read wrappers -----------------------------------------------------------------------

def test_read_wrappers_respond(client):
    for path in ("/api/epics", "/api/epic/overview?weeks=8", "/api/applications",
                 "/api/interviews", "/api/alerts", "/api/reports/latest", "/api/streak",
                 "/api/focus/sessions", "/api/board", "/api/summary/today",
                 "/api/device/laptop"):
        res = client.get(path)
        assert res.status_code == 200, path


# --- writes ------------------------------------------------------------------------------

def _first_story(client):
    stories = client.get("/api/board").json()["stories"]
    assert stories, "seed_if_empty should have created starter stories"
    return stories[0]


def test_story_status_and_log_dedupe(client):
    story = _first_story(client)
    res = client.post(f"/api/story/{story['id']}/status", json={"status": "in_progress"})
    assert res.json()["status"] == "in_progress"
    assert client.post(f"/api/story/{story['id']}/status", json={"status": "nah"}).status_code == 400
    assert client.post("/api/story/999999/status", json={"status": "done"}).status_code == 404

    payload = {"minutes": 25, "note": "phone", "when": EPOCH_MS, "client_uuid": "abc-1"}
    first = client.post(f"/api/story/{story['id']}/log", json=payload).json()
    again = client.post(f"/api/story/{story['id']}/log", json=payload).json()
    assert first["duplicate"] is False
    assert again == {"id": first["id"], "duplicate": True}
    assert db.one("SELECT COUNT(*) AS n FROM worklog")["n"] == 1


def test_task_toggle_with_explicit_state_is_idempotent(client):
    from jobquest import agile
    story = _first_story(client)
    agile.create_task(story["id"], "Tailor the resume")
    task = db.one("SELECT id FROM task WHERE story_id = ? ORDER BY id DESC", (story["id"],))["id"]

    for _ in range(2):  # a retry must not undo it
        assert client.post(f"/api/task/{task}/toggle", json={"done": True}).json()["status"] == "done"
    assert client.post(f"/api/task/{task}/toggle", json={"done": False}).json()["status"] == "todo"
    # No body keeps the old flip behaviour for existing callers.
    assert client.post(f"/api/task/{task}/toggle").json()["status"] == "done"
    assert client.post("/api/task/999999/toggle", json={"done": True}).status_code == 404


def test_mobile_page_shows_phone_focus(client):
    session = {"client_uuid": "sess-page", "started_at": EPOCH_MS, "ended_at": EPOCH_MS + 1500_000,
               "planned_minutes": 25, "focused_minutes": 25, "completed": True, "yarn": 27}
    client.post("/api/focus/sessions", json={"sessions": [session]})
    page = client.get("/mobile?days=90")
    assert page.status_code == 200
    assert "Phone focus sessions" in page.text


def test_focus_session_upsert_logs_once(client):
    story = _first_story(client)
    session = {
        "client_uuid": "sess-1", "started_at": EPOCH_MS, "ended_at": EPOCH_MS + 3600_000,
        "planned_minutes": 60, "focused_minutes": 58, "completed": True, "gave_up": False,
        "story_id": story["id"], "blocked_attempts": 2, "yarn": 72, "log_to_story": True,
    }
    first = client.post("/api/focus/sessions", json={"sessions": [session]}).json()
    again = client.post("/api/focus/sessions", json={"sessions": [session]}).json()
    assert first == {"inserted": 1, "updated": 0, "logged": 1}
    assert again == {"inserted": 0, "updated": 1, "logged": 0}
    assert db.one("SELECT COUNT(*) AS n FROM worklog")["n"] == 1
