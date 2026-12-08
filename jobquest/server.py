"""FastAPI app: dashboard pages, board actions, and the ingest API."""
from __future__ import annotations

import hmac
import json
import logging
import re
import socket
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import Body, FastAPI, Form, HTTPException, Request, UploadFile, File
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import agent, agile, classify, config, db, fit, ingest, llm, llm_local, mdlite, metrics, pipeline, prep, radar, tls
from .sync import runner as sync_runner
from .watcher import browser_history, runner, session as session_watcher

log = logging.getLogger("jobquest.server")

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init()
    agile.seed_if_empty()
    yield


app = FastAPI(title="JobQuest", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def lan_ip() -> str:
    """This laptop's address on the Wi-Fi. Best-effort; no packets are actually sent."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # just picks the outbound interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def lan_url() -> str:
    """The address to open on your phone.

    When TLS is on this is the https listener, which runs on its own port alongside the
    plain-http one rather than replacing it.
    """
    if config.get("server.https", False):
        return f"https://{lan_ip()}:{config.get('server.https_port', 8766)}"
    return f"http://{lan_ip()}:{config.get('server.port', 8765)}"


templates.env.globals.update(
    # Changes whenever app.css does, so a browser never keeps a stale copy after an update.
    css_version=lambda: int((BASE_DIR / "static" / "app.css").stat().st_mtime),
    colors=config.category_colors,
    category_labels=lambda: {k: v.get("label", k) for k, v in config.categories().items()},
)
templates.env.filters["md"] = mdlite.render

#: Callers that never need the token: the browser extension and the laptop's own pages.
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


@app.middleware("http")
async def api_token_guard(request: Request, call_next):
    """Optional shared secret for /api/* from other machines on the Wi-Fi.

    Off unless `server.api_token` is set. Loopback is always let through, because the
    Chrome extension posts to 127.0.0.1 with no way to carry a token, and localhost was
    never the exposure - anyone else on the same network was.
    """
    token = str(config.get("server.api_token") or "")
    path = request.url.path
    if token and path.startswith("/api/") and not path.startswith("/api/docs"):
        host = request.client.host if request.client else ""
        if host not in _LOOPBACK:
            sent = request.headers.get("X-JobQuest-Token", "")
            if not hmac.compare_digest(sent.encode(), token.encode()):
                return JSONResponse({"detail": "missing or wrong X-JobQuest-Token"}, status_code=401)
    return await call_next(request)


def _ctx(request: Request, **extra) -> dict:
    base = {
        "request": request,
        "nav_alerts": len(agent.open_alerts()),
        "today": date.today().isoformat(),
    }
    base.update(extra)
    return base


# --------------------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    week = metrics.week_summary()
    day = metrics.day_summary()
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        _ctx(
            request,
            week=week,
            day=day,
            epic=agile.active_epic(),
            alerts=agent.open_alerts(8),
            report=agent.latest_report(),
            streak=metrics.streak(),
            llm=llm.status(),
            interviews=pipeline.upcoming_interviews(14),
        ),
    )


@app.get("/board", response_class=HTMLResponse)
def board(request: Request, week: str | None = None):
    ws = date.fromisoformat(week) if week else db.week_start()
    stories = metrics.story_progress(ws)
    columns = {k: [s for s in stories if s["status"] == k] for k in agile.STATUSES}
    for s in stories:
        s["tasks"] = agile.tasks_for(s["id"])
        s["worklogs"] = agile.worklogs_for(s["id"], 8)
    return templates.TemplateResponse(
        request,
        "board.html",
        _ctx(
            request,
            columns=columns,
            stories=stories,
            week_start=ws.isoformat(),
            prev_week=(ws - timedelta(days=7)).isoformat(),
            next_week=(ws + timedelta(days=7)).isoformat(),
            epics=agile.epics(),
            focus_epic=agile.active_epic(),
            categories=config.categories(),
        ),
    )


@app.get("/activity", response_class=HTMLResponse)
def activity(request: Request, days: int = 7):
    end = date.today()
    start = end - timedelta(days=max(0, days - 1))
    unknown = [
        {"domain": d, "titles": t}
        for d, t in classify.unknown_domains(20)
    ]
    return templates.TemplateResponse(
        request,
        "activity.html",
        _ctx(
            request,
            days=days,
            start=start.isoformat(),
            end=end.isoformat(),
            engagement=metrics.engagement_split(start, end),
            sites=metrics.sites_visited(start, end, 60),
            apps=metrics.top_items(start, end, "app", 20),
            by_category=metrics.category_seconds(start, end),
            unknown=unknown,
            categories=config.categories(),
            sessions=db.query(
                "SELECT * FROM session_event WHERE date(at) BETWEEN ? AND ? ORDER BY at DESC LIMIT 60",
                (start.isoformat(), end.isoformat()),
            ),
            phone_hours=metrics.hours(
                sum(v for v in metrics.category_seconds(start, end, device="phone").values())
            ),
        ),
    )


@app.get("/epic", response_class=HTMLResponse)
def epic_page(request: Request, weeks: int = 13, epic: int | None = None, err: str = ""):
    overview = pipeline.epic_overview(max(4, min(weeks, 52)), epic_id=epic)
    return templates.TemplateResponse(
        request,
        "epic.html",
        _ctx(
            request,
            weeks=weeks,
            o=overview,
            err=err,
            epics=agile.epics(),
            epic_statuses=agile.EPIC_STATUSES,
            upcoming=pipeline.upcoming_interviews(),
            undated=pipeline.undated_interviews(),
            past=pipeline.past_interviews(15),
            apps=pipeline.applications(),
            statuses=pipeline.ALL_STATUSES,
            sources=pipeline.SOURCES,
            sync_status=sync_runner.status(),
        ),
    )


def _epic_redirect(epic_id: int | None = None, err: str = "") -> RedirectResponse:
    """Back to the epic page, keeping the epic in view and carrying any message along."""
    parts = []
    if epic_id:
        parts.append(f"epic={epic_id}")
    if err:
        parts.append(f"err={quote(err)}")
    return RedirectResponse("/epic" + ("?" + "&".join(parts) if parts else ""), status_code=303)


@app.post("/epic/new")
def epic_new(
    title: str = Form(...),
    target_date: str = Form(""),
    description: str = Form(""),
    status: str = Form("active"),
    focus: str = Form(""),
):
    new_id = agile.create_epic(title, description, target_date or None, status)
    if focus:
        agile.set_focus_epic(new_id)
    return _epic_redirect(new_id)


@app.post("/epic/{epic_id}/update")
def epic_update(
    epic_id: int,
    title: str = Form(...),
    description: str = Form(""),
    target_date: str = Form(""),
    status: str = Form("active"),
):
    agile.update_epic(
        epic_id,
        title=title,
        description=description,
        target_date=target_date,
        status=status,
    )
    return _epic_redirect(epic_id)


@app.post("/epic/{epic_id}/focus")
def epic_focus(epic_id: int):
    agile.set_focus_epic(epic_id)
    return _epic_redirect(epic_id)


@app.post("/epic/{epic_id}/delete")
def epic_delete(epic_id: int, stories: str = Form("keep"), move_to: str = Form("")):
    """`stories` decides what happens to the work underneath: keep it (unlinked),
    move it to another epic, or delete it along with the epic."""
    if stories not in ("keep", "move", "delete"):
        raise HTTPException(400, "stories must be keep, move or delete")
    target = int(move_to) if stories == "move" and move_to else None
    if stories == "move" and target is None:
        return _epic_redirect(epic_id, "Pick an epic to move the stories to.")
    agile.delete_epic(epic_id, move_stories_to=target, delete_stories=stories == "delete")
    return _epic_redirect()


# --------------------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------------------

@app.post("/pipeline/application")
def pipeline_add_application(
    company: str = Form(...),
    role: str = Form(""),
    status: str = Form("applied"),
    source: str = Form("manual"),
    url: str = Form(""),
):
    pipeline.upsert_application(
        company=company, role=role, status=status, source=source, url=url or None
    )
    return RedirectResponse("/epic", status_code=303)


@app.post("/pipeline/application/{application_id}/status")
def pipeline_set_status(application_id: int, status: str = Form(...)):
    try:
        pipeline.set_application_status(application_id, status)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return RedirectResponse("/epic", status_code=303)


@app.post("/pipeline/application/{application_id}/edit")
def pipeline_edit_application(
    application_id: int,
    company: str = Form(...),
    role: str = Form(""),
    status: str = Form("applied"),
    source: str = Form(""),
    applied_at: str = Form(""),
    url: str = Form(""),
    notes: str = Form(""),
):
    try:
        pipeline.update_application(
            application_id,
            company=company, role=role, status=status, source=source,
            applied_at=applied_at or None, url=url, notes=notes,
        )
    except ValueError as exc:
        return _epic_redirect(err=str(exc))
    return _epic_redirect()


@app.post("/pipeline/application/{application_id}/delete")
def pipeline_delete_application(application_id: int):
    pipeline.delete_application(application_id)
    return RedirectResponse("/epic", status_code=303)


@app.post("/pipeline/interview")
def pipeline_add_interview(
    company: str = Form(...),
    role: str = Form(""),
    kind: str = Form("interview"),
    when: str = Form(""),
):
    scheduled = None
    if when:
        try:
            scheduled = datetime.fromisoformat(when)
        except ValueError as exc:
            raise HTTPException(400, f"bad date/time: {when}") from exc
    iid, _created = pipeline.upsert_interview(
        company=company, role=role, kind=kind, scheduled_at=scheduled, source="manual",
        external_id=f"manual-{db.ts(db.now())}-{company}",
    )
    if iid and config.get("sync.create_prep_stories", True):
        row = db.one("SELECT * FROM interview WHERE id = ?", (iid,))
        if row:
            pipeline.create_prep_story(dict(row), float(config.get("sync.prep_story_hours", 2.0)))
    return RedirectResponse("/epic", status_code=303)


@app.post("/pipeline/interview/{interview_id}/schedule")
def pipeline_schedule_interview(interview_id: int, when: str = Form(...)):
    try:
        scheduled = datetime.fromisoformat(when)
    except ValueError as exc:
        raise HTTPException(400, f"bad date/time: {when}") from exc
    pipeline.schedule_interview(interview_id, scheduled)
    return RedirectResponse("/epic", status_code=303)


@app.post("/pipeline/interview/{interview_id}/edit")
def pipeline_edit_interview(
    interview_id: int,
    company: str = Form(...),
    role: str = Form(""),
    kind: str = Form("interview"),
    when: str = Form(""),
    location: str = Form(""),
    status: str = Form("scheduled"),
):
    scheduled = None
    if when:
        try:
            scheduled = datetime.fromisoformat(when)
        except ValueError as exc:
            raise HTTPException(400, f"bad date/time: {when}") from exc
    pipeline.update_interview(
        interview_id,
        company=company,
        role=role,
        kind=kind,
        scheduled_at=scheduled,
        clear_time=not when,       # emptying the field puts it back in "needs a time"
        location=location,
        status=status,
    )
    return RedirectResponse("/epic", status_code=303)


@app.post("/pipeline/interview/{interview_id}/cancel")
def pipeline_cancel_interview(interview_id: int):
    pipeline.update_interview(interview_id, status="cancelled")
    return RedirectResponse("/epic", status_code=303)


@app.post("/pipeline/interview/{interview_id}/delete")
def pipeline_delete_interview(interview_id: int):
    pipeline.delete_interview(interview_id)
    return RedirectResponse("/epic", status_code=303)


@app.post("/sync/run")
def sync_run_form():
    sync_runner.sync_all()
    return RedirectResponse("/epic", status_code=303)


@app.post("/api/sync/run")
def api_sync_run():
    return sync_runner.sync_all()


@app.get("/api/sync/status")
def api_sync_status():
    return sync_runner.status()


@app.get("/api/pipeline/funnel")
def api_funnel():
    return pipeline.funnel()


@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request):
    return templates.TemplateResponse(
        request,
        "reports.html",
        _ctx(
            request,
            reports=db.query("SELECT * FROM agent_report ORDER BY created_at DESC LIMIT 30"),
            alerts=agent.open_alerts(50),
            llm=llm.status(),
            jobs=runner.scheduler_status(),
            last_cycle=db.kv_get("last_admin_cycle"),
        ),
    )


def _radar_defaults(min_score: float | None, abroad: int | None) -> tuple[float, bool]:
    """The lists open on the best matches: the alert threshold, best first, abroad on-site roles
    hidden. min_score=0 / abroad=1 show everything the radar has stored."""
    floor = float(config.get("radar.min_score", 0.8)) if min_score is None else min_score
    show_abroad = bool(config.get("radar.alert_abroad", False)) if abroad is None else bool(abroad)
    return floor, show_abroad


@app.get("/radar", response_class=HTMLResponse)
def radar_page(request: Request, status: str = "", min_score: float | None = None, abroad: int | None = None):
    status = status if status in radar.STATUSES else ""
    floor, show_abroad = _radar_defaults(min_score, abroad)
    return templates.TemplateResponse(
        request,
        "radar.html",
        _ctx(
            request,
            postings=radar.postings(200, status or None, floor, order="score", include_abroad=show_abroad),
            radar=radar.status(),
            filter_status=status,
            min_score=floor,
            show_abroad=show_abroad,
            statuses=radar.STATUSES,
        ),
    )


@app.post("/radar/run")
def radar_run_form():
    radar.run()
    return RedirectResponse("/radar", status_code=303)


@app.post("/radar/{posting_id}/status")
def radar_status_form(posting_id: int, status: str = Form(...), back: str = Form("/radar")):
    if not radar.set_status(posting_id, status):
        raise HTTPException(400, "unknown status")
    return RedirectResponse(back if back.startswith("/radar") else "/radar", status_code=303)


@app.get("/radar/{posting_id}/fit", response_class=HTMLResponse)
def radar_fit_page(request: Request, posting_id: int):
    posting = db.one("SELECT * FROM job_posting WHERE id = ?", (posting_id,))
    if not posting:
        raise HTTPException(404, "no such posting")
    return templates.TemplateResponse(
        request, "fit.html",
        _ctx(request, p=dict(posting), fit=fit.stored(posting_id), job=fit.job(posting_id),
             local=llm_local.status(), has_profile=fit.PROFILE_PATH.exists()),
    )


@app.post("/radar/{posting_id}/fit")
def radar_fit_run(posting_id: int, force: int = Form(0)):
    """Starts the check in the background (a local model on CPU takes a minute or two)."""
    if not db.one("SELECT 1 FROM job_posting WHERE id = ?", (posting_id,)):
        raise HTTPException(404, "no such posting")
    fit.start(posting_id, force=bool(force))
    return RedirectResponse(f"/radar/{posting_id}/fit", status_code=303)


@app.get("/api/radar/{posting_id}/fit")
def api_radar_fit(posting_id: int):
    return {"fit": fit.stored(posting_id), "job": fit.job(posting_id)}


@app.post("/api/radar/{posting_id}/fit")
def api_radar_fit_run(posting_id: int, force: bool = False):
    if not db.one("SELECT 1 FROM job_posting WHERE id = ?", (posting_id,)):
        raise HTTPException(404, "no such posting")
    return {"job": fit.start(posting_id, force=force), "fit": fit.stored(posting_id)}


@app.get("/api/radar")
def api_radar(limit: int = 100, status: str | None = None, min_score: float | None = None,
              abroad: int | None = None, sort: str = "score"):
    floor, show_abroad = _radar_defaults(min_score, abroad)
    return {
        "radar": radar.status(),
        "postings": radar.postings(max(1, min(limit, 500)), status, floor,
                                   order="score" if sort == "score" else "recent",
                                   include_abroad=show_abroad),
    }


@app.post("/api/radar/run")
def api_radar_run():
    return radar.run()


@app.post("/api/radar/{posting_id}/status")
def api_radar_status(posting_id: int, payload: dict = Body(...)):
    if not radar.set_status(posting_id, str(payload.get("status", ""))):
        raise HTTPException(400, "unknown status")
    return {"ok": True}


@app.get("/api/activity")
def api_activity(days: int = 7):
    """The Activity page as JSON, for the phone: engagement split, sites, login log."""
    days = max(1, min(days, 90))
    end = date.today()
    start = end - timedelta(days=days - 1)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "engagement": metrics.engagement_split(start, end),
        "sites": metrics.sites_visited(start, end, 40),
        "sessions": [
            dict(r) for r in db.query(
                "SELECT device, kind, at FROM session_event WHERE date(at) BETWEEN ? AND ?"
                " ORDER BY at DESC LIMIT 40",
                (start.isoformat(), end.isoformat()),
            )
        ],
    }


def pwa_status() -> dict:
    """Whether the dashboard can actually install as an app, and if not, why not.

    Browsers only register a service worker - and only offer to install - on a *secure
    context*: https, or localhost. On a plain-http LAN address `navigator.serviceWorker`
    is undefined, so the failure is silent. Saying so beats letting it look broken.
    """
    https = bool(config.get("server.https", False))
    ip = lan_ip()
    port = config.get("server.port", 8765)
    return {
        "https": https,
        "lan_ip": ip,
        "http_port": port,
        "https_port": config.get("server.https_port", 8766),
        "laptop_ok": True,          # 127.0.0.1 is a secure context by definition
        "phone_ok": https,
        "tls": tls.status(ip),
        "reason": (
            "" if https else
            f"http://{ip}:{port} is not a secure context, so the phone will not register "
            "a service worker or offer to install."
        ),
    }


@app.get("/ca.crt")
def download_ca():
    """The private CA, so the phone can be told to trust this laptop's certificate."""
    if not tls.CA_CRT.exists():
        raise HTTPException(404, "No certificate authority yet. Enable server.https and restart.")
    return FileResponse(
        tls.CA_CRT, media_type="application/x-x509-ca-cert", filename="jobquest-ca.crt"
    )


@app.get("/setup", response_class=HTMLResponse)
def setup(request: Request):
    token = str(config.get("server.api_token") or "")
    # The page itself isn't token-guarded, so only hand the token to someone at the laptop.
    local = (request.client.host if request.client else "") in _LOOPBACK
    phone_last = db.one("SELECT MAX(started_at) AS t FROM activity_event WHERE device='phone'")["t"]
    return templates.TemplateResponse(
        request,
        "setup.html",
        _ctx(
            request,
            lan=lan_url(),
            # The app talks plain http; the https listener is only for installing the web dashboard.
            app_url=f"http://{lan_ip()}:{config.get('server.port', 8765)}",
            token_set=bool(token),
            show_token=local,
            token=token if local else "",
            phone_last=str(phone_last or "")[:16].replace("T", " "),
            pwa=pwa_status(),
            llm=llm.status(),
            sync_status=sync_runner.status(),
            interval=config.get("sync.interval_minutes", 30),
            ext_alive=ingest.browser_extension_alive(),
            ext_version=ingest.browser_extension_version(),
            counts={
                "activity": db.one("SELECT COUNT(*) AS n FROM activity_event")["n"],
                "phone": db.one("SELECT COUNT(*) AS n FROM activity_event WHERE device='phone'")["n"],
                "sessions": db.one("SELECT COUNT(*) AS n FROM session_event")["n"],
                "focus": db.one("SELECT COUNT(*) AS n FROM focus_session")["n"],
            },
        ),
    )


# --------------------------------------------------------------------------------------
# Board actions (plain form posts, so the UI works without JavaScript)
# --------------------------------------------------------------------------------------

@app.post("/board/story")
def add_story(
    title: str = Form(...),
    epic_id: str = Form(""),
    category: str = Form(""),
    target_hours: float = Form(0.0),
    due_date: str = Form(""),
    priority: int = Form(3),
    week_start: str = Form(""),
    description: str = Form(""),
):
    agile.create_story(
        title=title, epic_id=int(epic_id) if epic_id else None, category=category or None,
        target_hours=target_hours, due_date=due_date or None,
        priority=priority, week_start=week_start or None, description=description,
    )
    return RedirectResponse(f"/board?week={week_start or db.week_start().isoformat()}", status_code=303)


@app.post("/board/story/{story_id}/status")
def set_status(story_id: int, status: str = Form(...), week_start: str = Form(...)):
    if status not in agile.STATUSES:
        raise HTTPException(400, f"bad status {status!r}")
    agile.update_story(story_id, status=status)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/story/{story_id}/edit")
def edit_story(
    story_id: int,
    title: str = Form(...),
    description: str = Form(""),
    status: str = Form(...),
    epic_id: str = Form(""),
    category: str = Form(""),
    target_hours: str = Form("0"),
    due_date: str = Form(""),
    priority: str = Form("3"),
    week_start: str = Form(...),
    move_to_week: str = Form(""),
):
    """One form, every field. `move_to_week` re-sprints the story; `week_start` is only
    the page we came from, so the redirect can land back on the right board."""
    try:
        agile.update_story(
            story_id,
            title=title,
            description=description,
            status=status,
            epic_id=epic_id,
            category=category,
            target_hours=target_hours,
            due_date=due_date,
            priority=priority,
            week_start=move_to_week or None,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return RedirectResponse(f"/board?week={move_to_week or week_start}", status_code=303)


@app.post("/board/story/{story_id}/delete")
def remove_story(story_id: int, week_start: str = Form(...)):
    agile.delete_story(story_id)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/story/{story_id}/log")
def log_time(
    story_id: int,
    minutes: float = Form(...),
    note: str = Form(""),
    week_start: str = Form(...),
    when: str = Form(""),
):
    agile.log_work(story_id, minutes, note, when=when or None)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/worklog/{worklog_id}/edit")
def edit_worklog(
    worklog_id: int, minutes: float = Form(...), note: str = Form(""), week_start: str = Form(...)
):
    agile.update_worklog(worklog_id, minutes=minutes, note=note)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/worklog/{worklog_id}/delete")
def remove_worklog(worklog_id: int, week_start: str = Form(...)):
    agile.delete_worklog(worklog_id)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/task")
def add_task(story_id: int = Form(...), title: str = Form(...), week_start: str = Form(...)):
    agile.create_task(story_id, title)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/task/{task_id}/toggle")
def flip_task(task_id: int, week_start: str = Form(...)):
    agile.toggle_task(task_id)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/task/{task_id}/edit")
def edit_task(task_id: int, title: str = Form(...), week_start: str = Form(...)):
    agile.rename_task(task_id, title)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/task/{task_id}/delete")
def remove_task(task_id: int, week_start: str = Form(...)):
    agile.delete_task(task_id)
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/board/rollover")
def rollover(week_start: str = Form(...)):
    agile.roll_over_unfinished(date.fromisoformat(week_start))
    return RedirectResponse(f"/board?week={week_start}", status_code=303)


@app.post("/activity/classify")
def manual_classify(subject: str = Form(...), category: str = Form(...)):
    if category not in config.categories():
        raise HTTPException(400, "unknown category")
    classify.set_user_category(subject, category)
    return RedirectResponse("/activity", status_code=303)


@app.post("/alerts/{alert_id}/resolve")
def dismiss_alert(alert_id: int):
    agent.resolve_alert(alert_id)
    return RedirectResponse("/reports", status_code=303)


# --------------------------------------------------------------------------------------
# Ingest API
# --------------------------------------------------------------------------------------

@app.post("/api/ingest/browser")
def ingest_browser(payload: dict = Body(...)):
    """Called by the Chrome extension with focused-tab slices."""
    events = payload.get("events") or []
    ingest.touch_browser_extension(payload.get("version"))
    min_seconds = float(config.get("tracking.min_event_seconds", 3))
    # An MV3 service worker can be killed with a slice still open and revived much later,
    # which would otherwise post one enormous block. Nothing legitimate exceeds a couple
    # of minutes, because the alarm rolls the open slice over as it goes.
    max_seconds = float(config.get("tracking.max_slice_minutes", 60)) * 60
    written = clamped = 0
    for ev in events:
        start = ingest._coerce_ts(ev.get("start"))
        end = ingest._coerce_ts(ev.get("end"))
        if not start or not end:
            continue
        span = (end - start).total_seconds()
        if span < min_seconds:
            continue
        if span > max_seconds:
            end = start + timedelta(seconds=max_seconds)
            clamped += 1
        rid = ingest.record_activity(
            device="laptop", source="browser_ext",
            started_at=start, ended_at=end,
            app=ev.get("browser", "chrome.exe"),
            title=ev.get("title"), url=ev.get("url"),
            engagement=ev.get("engagement", "active"),
        )
        written += 1 if rid else 0
    return {"ok": True, "written": written, "received": len(events), "clamped": clamped}


@app.post("/api/ingest/android")
def ingest_android(payload: dict = Body(...)):
    """Accepts either {'events': [...]} or a raw ActivityWatch export."""
    events = payload.get("events")
    if events is None:
        events = _flatten_aw_export(payload)
    return ingest.record_android_batch(events)


@app.post("/api/ingest/android/file")
async def ingest_android_file(file: UploadFile = File(...)):
    try:
        payload = json.loads((await file.read()).decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(400, f"Not valid JSON: {exc}") from exc
    events = payload.get("events") if isinstance(payload, dict) else None
    if events is None:
        events = _flatten_aw_export(payload)
    result = ingest.record_android_batch(events)
    return RedirectResponse(f"/setup?imported={result['inserted']}", status_code=303)


def _flatten_aw_export(payload) -> list[dict]:
    """ActivityWatch exports nest events under buckets; pull out the app-usage ones."""
    out: list[dict] = []
    buckets = payload.get("buckets", payload) if isinstance(payload, dict) else {}
    if isinstance(buckets, dict):
        for name, bucket in buckets.items():
            if not isinstance(bucket, dict):
                continue
            if "android" not in name.lower() and "app" not in str(bucket.get("type", "")).lower():
                continue
            for ev in bucket.get("events", []):
                data = ev.get("data", {})
                out.append(
                    {
                        "package": data.get("app") or data.get("package"),
                        "title": data.get("title") or data.get("classname"),
                        "start": ev.get("timestamp"),
                        "duration": ev.get("duration"),
                    }
                )
    return out


@app.get("/mobile", response_class=HTMLResponse)
def mobile(request: Request, days: int = 7):
    """The phone's contribution, seen from the laptop."""
    end = date.today()
    start = end - timedelta(days=max(0, days - 1))
    return templates.TemplateResponse(
        request,
        "device.html",
        _ctx(
            request,
            days=days,
            d=metrics.device_summary(start, end, "phone"),
            other=metrics.device_summary(start, end, "laptop"),
            lan=lan_url(),
            devices=metrics.known_devices(),
            focus=api_focus_sessions(days),
        ),
    )


@app.get("/api/device/{device}")
def api_device(device: str, days: int = 7):
    """One device's activity, in the shape both front-ends read.

    The Android companion calls this with device=laptop to render its Laptop tab; the
    laptop's own Mobile tab renders device=phone from the same function.
    """
    if device not in ("laptop", "phone"):
        raise HTTPException(400, "device must be laptop or phone")
    end = date.today()
    start = end - timedelta(days=max(1, min(days, 90)) - 1)
    return metrics.device_summary(start, end, device)


@app.get("/api/devices")
def api_devices():
    """What the server knows about, so a client can discover rather than assume."""
    return {
        "devices": metrics.known_devices(),
        "ingest": {"android": "/api/ingest/android", "browser": "/api/ingest/browser"},
        "lan_url": lan_url(),
        "auth_required": bool(config.get("server.api_token")),
        "api_version": API_VERSION,
    }


@app.get("/api/board")
def api_board(week: str | None = None):
    """The current sprint, for a companion app that renders it natively."""
    ws = date.fromisoformat(week) if week else db.week_start()
    stories = metrics.story_progress(ws)
    for st in stories:
        st["tasks"] = agile.tasks_for(st["id"])
    return {
        "week_start": ws.isoformat(),
        "epic": agile.active_epic(),
        "stories": stories,
        "summary": metrics.week_summary(ws),
    }


@app.get("/api/summary/today")
def api_today():
    return metrics.day_summary()


@app.get("/api/summary/week")
def api_week(week: str | None = None):
    return metrics.week_summary(date.fromisoformat(week) if week else None)


@app.get("/api/health")
def api_health():
    return {
        "ok": True,
        "browser_extension": ingest.browser_extension_alive(),
        "browser_extension_version": ingest.browser_extension_version(),
        "llm": llm.status(),
        "jobs": runner.scheduler_status(),
    }


@app.post("/api/agent/run")
def api_run_agent(kind: str = "standup"):
    if kind not in ("standup", "evening", "weekly"):
        raise HTTPException(400, "kind must be standup, evening or weekly")
    result = agent.run_admin_cycle(kind)
    return JSONResponse(
        {
            "kind": kind,
            "engine": (result.get("report") or {}).get("engine"),
            "alerts_raised": len(result.get("alerts") or []),
            "classified": result.get("classified") or [],
            "picked_up": (result.get("picked_up") or {}).get("key"),
        }
    )


@app.post("/agent/run")
def form_run_agent(kind: str = Form("standup")):
    agent.run_admin_cycle(kind)
    return RedirectResponse("/reports", status_code=303)


@app.post("/api/sync/history")
def api_sync_history():
    return browser_history.sync_all()


@app.post("/api/sync/sessions")
def api_sync_sessions():
    return {"new_events": session_watcher.sync_session_events()}


# --------------------------------------------------------------------------------------
# Companion API - JSON for the Android app, wrapping what the HTML pages already use
# --------------------------------------------------------------------------------------

API_VERSION = 1
_PACKAGE_RE = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")


@app.get("/api/categories")
def api_categories():
    """Everything the phone needs to decide which apps count as job apps."""
    overrides = db.query(
        "SELECT subject, category FROM classification WHERE kind = 'android' AND locked = 1"
    )
    return {
        "categories": config.categories(),
        "productive": sorted(config.productive_categories()),
        "colors": config.category_colors(),
        "android": config.rules().get("android") or {},
        "overrides": {r["subject"]: r["category"] for r in overrides},
    }


@app.post("/api/categories/android")
def api_set_android_category(payload: dict = Body(...)):
    pkg = str(payload.get("package") or "").strip().lower()
    category = str(payload.get("category") or "")
    if not _PACKAGE_RE.match(pkg):
        raise HTTPException(400, f"bad package name {pkg!r}")
    if category not in config.categories():
        raise HTTPException(400, f"unknown category {category!r}")
    backfilled = classify.set_user_category(pkg, category, kind="android")
    return {"ok": True, "backfilled": backfilled}


@app.get("/api/epics")
def api_epics():
    return {"epics": agile.epics(), "focus": agile.active_epic()}


@app.get("/api/epic/overview")
def api_epic_overview(weeks: int = 13, epic_id: int | None = None):
    return pipeline.epic_overview(max(4, min(weeks, 52)), epic_id=epic_id)


@app.get("/api/applications")
def api_applications(include_closed: bool = True):
    return {
        "applications": pipeline.applications(include_closed=include_closed),
        "statuses": list(pipeline.ALL_STATUSES),
    }


@app.get("/api/interviews")
def api_interviews(days: int = 21):
    return {
        "upcoming": pipeline.upcoming_interviews(max(1, min(days, 90))),
        "undated": pipeline.undated_interviews(),
        "past": pipeline.past_interviews(15),
    }


@app.get("/api/alerts")
def api_alerts(limit: int = 25):
    return {"alerts": agent.open_alerts(max(1, min(limit, 100)))}


@app.post("/api/alerts/{alert_id}/resolve")
def api_resolve_alert(alert_id: int):
    agent.resolve_alert(alert_id)
    return {"ok": True}


@app.get("/prep", response_class=HTMLResponse)
def prep_index(request: Request):
    guides = prep.guides()
    if guides:
        return RedirectResponse(f"/prep/{guides[0]['slug']}", status_code=303)
    return templates.TemplateResponse(
        request, "prep.html", _ctx(request, guides=[], guide=None, prep_dir=str(prep.PREP_DIR))
    )


@app.get("/prep/{slug}", response_class=HTMLResponse)
def prep_page(request: Request, slug: str, show: str = "all"):
    guide = prep.guide(slug)
    if guide is None:
        raise HTTPException(404, "No such prep guide")
    return templates.TemplateResponse(
        request, "prep.html",
        _ctx(request, guides=prep.guides(), guide=guide, show=show, days_label=prep.days_label,
             prep_dir=str(prep.PREP_DIR)),
    )


@app.post("/prep/cards/{card_id}")
def prep_mark_form(card_id: str, state: str = Form(""), back: str = Form("/prep")):
    """No-JavaScript fallback for the mark buttons; the page normally calls the API."""
    try:
        prep.set_mark(card_id, state or None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return RedirectResponse(back if back.startswith("/prep") else "/prep", status_code=303)


@app.get("/api/prep")
def api_prep_guides():
    """Every study guide with progress, soonest interview first. Bodies via /api/prep/{slug}."""
    return {"guides": prep.guides()}


@app.get("/api/prep/{slug}")
def api_prep_guide(slug: str):
    guide = prep.guide(slug)
    if guide is None:
        raise HTTPException(404, "No such prep guide")
    return guide


@app.post("/api/prep/study")
def api_prep_study(payload: dict = Body(...)):
    """A beat from an open guide: {"slug": ..., "seconds": 60, "device": "laptop"}.

    The page only beats while it is visible and recently used, so this is time actually spent
    studying, logged against that interview's prep story.
    """
    try:
        return prep.log_study(
            str(payload.get("slug", "")), payload.get("seconds", 0), str(payload.get("device", "laptop"))[:20]
        )
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/prep/cards/{card_id}")
def api_prep_mark(card_id: str, payload: dict = Body(...)):
    """{"state": "known" | "review" | null} - shared by the laptop page and the phone."""
    try:
        prep.set_mark(card_id, payload.get("state") or None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "card_id": card_id, "state": payload.get("state") or None}


@app.get("/api/reports/latest")
def api_latest_report(kind: str | None = None):
    return {"report": agent.latest_report(kind)}


@app.get("/api/streak")
def api_streak():
    return {"days": metrics.streak()}


@app.post("/api/story/{story_id}/status")
def api_story_status(story_id: int, payload: dict = Body(...)):
    status = payload.get("status")
    if status not in agile.STATUSES:
        raise HTTPException(400, f"bad status {status!r}")
    if not agile.get_story(story_id):
        raise HTTPException(404, "no such story")
    agile.update_story(story_id, status=status)
    return agile.get_story(story_id)


@app.post("/api/task/{task_id}/toggle")
def api_toggle_task(task_id: int, payload: dict | None = Body(default=None)):
    """Flip a task, or with {"done": true|false} set it explicitly.

    The phone always sends the explicit form: it may retry a request the laptop already
    applied, and a retried flip would quietly undo itself.
    """
    row = db.one("SELECT status FROM task WHERE id = ?", (task_id,))
    if not row:
        raise HTTPException(404, "no such task")
    want = (payload or {}).get("done")
    if want is None or (row["status"] == "done") != bool(want):
        agile.toggle_task(task_id)
    return dict(db.one("SELECT * FROM task WHERE id = ?", (task_id,)))


@app.post("/api/story/{story_id}/log")
def api_log_time(story_id: int, payload: dict = Body(...)):
    """Log minutes against a story. `client_uuid` makes a retried upload a no-op."""
    if not agile.get_story(story_id):
        raise HTTPException(404, "no such story")
    try:
        minutes = float(payload.get("minutes"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "minutes must be a number") from exc
    if not 0 < minutes <= 600:
        raise HTTPException(400, "minutes must be between 0 and 600")
    uuid = str(payload.get("client_uuid") or "")
    if uuid and (existing := db.kv_get(f"worklog_uuid:{uuid}")):
        return {"id": int(existing), "duplicate": True}
    try:
        when = ingest._coerce_ts(payload.get("when"))
    except ValueError as exc:
        raise HTTPException(400, f"bad time {payload.get('when')!r}") from exc
    wid = agile.log_work(
        story_id, minutes, str(payload.get("note") or ""), when=db.ts(when) if when else None
    )
    if uuid:
        db.kv_set(f"worklog_uuid:{uuid}", str(wid))
    return {"id": wid, "duplicate": False}


@app.post("/api/focus/sessions")
def api_upload_focus_sessions(payload: dict = Body(...)):
    """Batch upsert of finished phone focus sessions, keyed by the phone's own uuid.

    A session only becomes a worklog when the phone asked for it (`log_to_story`) - the
    time is usually already credited through phone usage and laptop tracking, so doing it
    by default would count the same hours twice.
    """
    inserted = updated = logged = 0
    for s in payload.get("sessions") or []:
        uuid = str(s.get("client_uuid") or "")
        try:
            started = ingest._coerce_ts(s.get("started_at"))
            ended = ingest._coerce_ts(s.get("ended_at"))
        except ValueError:
            continue
        if not uuid or started is None:
            continue
        story_id = s.get("story_id")
        if story_id is not None and not agile.get_story(int(story_id)):
            story_id = None
        row = (
            uuid, db.ts(started), db.ts(ended) if ended else None,
            float(s.get("planned_minutes") or 0), float(s.get("focused_minutes") or 0),
            1 if s.get("completed") else 0, 1 if s.get("gave_up") else 0,
            story_id, int(s.get("blocked_attempts") or 0), int(s.get("yarn") or 0),
        )
        existing = db.one("SELECT id FROM focus_session WHERE client_uuid = ?", (uuid,))
        if existing:
            db.execute(
                """UPDATE focus_session SET started_at=?, ended_at=?, planned_minutes=?,
                          focused_minutes=?, completed=?, gave_up=?, story_id=?,
                          blocked_attempts=?, yarn=?
                    WHERE client_uuid=?""",
                row[1:] + (uuid,),
            )
            updated += 1
            continue
        db.execute(
            """INSERT INTO focus_session(client_uuid, started_at, ended_at, planned_minutes,
                      focused_minutes, completed, gave_up, story_id, blocked_attempts, yarn,
                      created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            row + (db.ts(db.now()),),
        )
        inserted += 1
        minutes = row[4]
        if s.get("log_to_story") and row[5] and story_id is not None and 0 < minutes <= 600:
            agile.log_work(int(story_id), minutes, "Focus session (phone)",
                           when=row[2] or db.ts(db.now()))
            logged += 1
    return {"inserted": inserted, "updated": updated, "logged": logged}


@app.get("/api/focus/sessions")
def api_focus_sessions(days: int = 7):
    since = db.ts(db.now() - timedelta(days=max(1, min(days, 90))))
    sessions = [
        dict(r) for r in db.query(
            "SELECT * FROM focus_session WHERE started_at >= ? ORDER BY started_at DESC", (since,)
        )
    ]
    return {
        "sessions": sessions,
        "totals": {
            "count": len(sessions),
            "completed": sum(1 for s in sessions if s["completed"]),
            "focused_hours": metrics.hours(sum(s["focused_minutes"] for s in sessions) * 60),
        },
    }


# --------------------------------------------------------------------------------------
# PWA plumbing so the dashboard installs on your phone
# --------------------------------------------------------------------------------------

@app.get("/manifest.webmanifest")
def manifest():
    return JSONResponse(
        {
            "name": "JobQuest",
            "short_name": "JobQuest",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#0f1218",
            "theme_color": "#0f1218",
            "description": "Run your job hunt like a sprint, entirely on your own machine.",
            "scope": "/",
            "orientation": "portrait-primary",
            "icons": [
                # Chrome will not offer to install without a 192 and a 512 raster icon;
                # an SVG alone is not accepted, whatever `sizes: any` claims.
                {"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png",
                 "purpose": "any"},
                {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png",
                 "purpose": "any"},
                {"src": "/static/icon-maskable-512.png", "sizes": "512x512",
                 "type": "image/png", "purpose": "maskable"},
                {"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml"},
            ],
        },
        media_type="application/manifest+json",
    )


@app.get("/sw.js")
def service_worker():
    # Network-first: the dashboard must never show stale hours. Cache is a fallback only.
    return PlainTextResponse(
        """
const CACHE = 'jobquest-v1';
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;
  event.respondWith(
    fetch(event.request)
      .then(res => {
        const copy = res.clone();
        caches.open(CACHE).then(c => c.put(event.request, copy)).catch(() => {});
        return res;
      })
      .catch(() => caches.match(event.request))
  );
});
""".strip(),
        media_type="application/javascript",
    )
