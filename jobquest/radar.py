"""The job radar: watch for openings and shout when one fits.

Two kinds of source, both read-only:
  * Public ATS feeds for the companies in config/radar.yaml (Greenhouse, Lever, Ashby,
    Workday's tenant JSON, amazon.jobs). No login, no scraping of rendered pages.
  * LinkedIn's own job-alert mails, already arriving in the IMAP inbox the mailbox sync
    reads. They cover every company with no public feed.

Every posting is scored on its title alone - a cheap, deterministic fit between 0 and 1 -
and stored once in `job_posting`, so an hourly poll never raises the same alert twice.
Location never excludes: the user is location-agnostic.
"""
from __future__ import annotations

import email
import imaplib
import logging
import re
from datetime import timedelta
from pathlib import Path

import httpx
import os
import yaml

from . import agent, config, db

log = logging.getLogger("jobquest.radar")

RADAR_PATH = Path(os.environ.get("JOBQUEST_RADAR") or config.CONFIG_DIR / "radar.yaml")
LINKEDIN_ALERT_SENDER = "jobalerts-noreply@linkedin.com"
TIMEOUT = 30

DEFAULT_QUERIES = ["AI Engineer", "Generative AI", "Machine Learning Engineer"]


# --------------------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------------------

def rules() -> dict:
    """config/radar.yaml, hot-reloaded like the other config files. Empty when absent."""
    if not RADAR_PATH.exists():
        return {}
    return config._load_cached(RADAR_PATH, yaml.safe_load) or {}


def companies() -> list[dict]:
    return [c for c in (rules().get("companies") or []) if c.get("company")]


def queries() -> list[str]:
    return [str(q) for q in (rules().get("queries") or DEFAULT_QUERIES)]


def configured() -> bool:
    return bool(config.get("radar.enabled", True)) and (bool(companies()) or _mail_configured())


def _mail_configured() -> bool:
    from .sync import mailbox
    return mailbox.configured()


def tier_for(company: str) -> str:
    """Tier from radar.yaml for a company name, matched loosely ('Amazon Web Services' is Amazon)."""
    name = _norm(company)
    for c in companies():
        want = _norm(c["company"])
        if want and (want == name or want in name):
            return str(c.get("tier") or "other")
    return "other"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


# --------------------------------------------------------------------------------------
# Scoring - title only, deterministic, explained
# --------------------------------------------------------------------------------------

# Words that mean the posting is not an individual-contributor engineering role. "manager"
# is handled separately: "Engineering Manager, AI" is still shown, with a penalty.
_EXCLUDE = (
    "intern", "internship", "fellowship", "director", "vice president", " vp", "head of",
    "chief", "sales", "recruiter", "account executive", "apprentice",
)

# Highest-scoring phrase wins; later modifiers nudge it. Phrases match on word boundaries
# (letters only, so "AI/ML" and "(AI)" still hit) - plain substrings found "llm" inside
# "Fulfillment" and "rag" inside "Storage".
_SIGNALS: tuple[tuple[float, str, tuple[str, ...]], ...] = (
    (0.95, "genai", ("generative ai", "gen ai", "genai", "llm", "llms", "large language", "rag",
                     "retrieval", "agentic", "ai agent", "ai agents", "agents", "prompt",
                     "foundation model", "applied ai", "ai engineer", "ai engineering",
                     "mcp", "copilot")),
    (0.75, "ai", ("artificial intelligence", "ai")),
    (0.70, "ai/ml", ("ai/ml", "ai & ml", "ai and ml", "ml/ai", "aiml", "ai ml")),
    (0.55, "ml", ("machine learning", "ml", "mlops", "deep learning", "nlp")),
    (0.40, "data-science", ("data scientist", "data science")),
    (0.30, "backend", ("software engineer", "software development engineer", "backend",
                       "back-end", "python", "platform engineer", "sde")),
    (0.25, "data-eng", ("data engineer",)),
)


def _phrase(p: str) -> re.Pattern:
    return re.compile(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])")


_COMPILED = tuple((value, label, tuple(_phrase(p) for p in phrases)) for value, label, phrases in _SIGNALS)
# "ai/ml" must be seen before plain "ai" claims the title; evaluate the combined form first.
_COMPILED = tuple(sorted(_COMPILED, key=lambda s: (s[1] != "genai", s[1] != "ai/ml")))


# Seniority band. The profile is ~6.5 years: "Engineer II", "Senior" and plain "Engineer" are the
# right seat; Lead / Principal / Staff are a stretch the user keeps dismissing, and junior roles
# are a step down. These used to *add* score ("lead", "staff" got a +0.03 bonus).
_TOO_SENIOR = re.compile(r"(?<![a-z])(lead|principal|staff|distinguished|fellow|sr lead)(?![a-z])")
_TOO_JUNIOR = re.compile(r"(?<![a-z])(junior|jr|associate|graduate|trainee|entry level|"
                         r"(?:engineer|developer|sde|sdet) (?:i|1))(?![a-z0-9])")
_INDIA = re.compile(r"(?<![a-z])(india|ind|bengaluru|bangalore|pune|hyderabad|chennai|mumbai|delhi|"
                    r"gurgaon|gurugram|noida|kolkata|ahmedabad|indore|kochi|coimbatore)(?![a-z])")
_GULF = re.compile(r"(?<![a-z])(uae|dubai|abu dhabi|saudi|riyadh|qatar|doha|bahrain|oman|kuwait)(?![a-z])")
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years?|yrs?)", re.I)
# Amazon's job_category values that are not an engineer's seat for this profile.
_BAD_CATEGORIES = ("solutions architect", "applied science", "research science", "data science",
                   "machine learning science", "administrative", "sales", "security", "program",
                   "product management", "technical program")
MY_YEARS = 6.5   # years of experience the seniority/"years required" checks are measured against


def required_years(text: str) -> int:
    """The most demanding "N+ years" figure in a requirements blurb, 0 when it names none."""
    found = [int(n) for n in _YEARS.findall(text or "")]
    return max([n for n in found if n <= 25], default=0)


def score_title(title: str, tier: str = "other", location: str = "",
                category: str = "", requirements: str = "") -> tuple[float, str]:
    """(score 0..1, reason). Deterministic so the same posting always lands the same way.

    Mostly the title; location, the feed's job category and the years the posting asks for
    are used when the feed supplies them, so "Principal ... 12+ years" no longer scores like
    "AI Engineer II" just because both say "AI Engineer".
    """
    t = " " + re.sub(r"\s+", " ", (title or "").lower()) + " "
    for word in _EXCLUDE:
        if word in t and "engineer" not in t:
            return 0.0, f"excluded: {word.strip()}"
    if "manager" in t and "engineer" not in t:
        return 0.0, "excluded: manager"

    base, why = 0.10, "no ai signal"
    for value, label, patterns in _COMPILED:
        if any(p.search(t) for p in patterns):
            base, why = value, label
            break

    parts = [why]
    if base >= 0.55 and ("python" in t):
        base += 0.05
        parts.append("python")
    if "java" in t and "python" not in t and "javascript" not in t:
        base -= 0.15
        parts.append("java")
    if _TOO_SENIOR.search(t):
        base -= 0.30
        parts.append("too-senior")
    elif any(w in t for w in ("senior", "sr.", "sr ")):
        base += 0.03
        parts.append("senior")
    if _TOO_JUNIOR.search(t):
        base -= 0.35
        parts.append("too-junior")
    if "security" in t:
        base -= 0.25
        parts.append("security")
    if "manager" in t:
        base -= 0.25
        parts.append("manager")
    # Right field, wrong shape of job: scientists, architects, consultants and sellers
    # all carry "generative ai" in their titles and none of them is an engineer's seat.
    if any(w in t for w in ("scientist", "researcher", "research", "phd")):
        base -= 0.25
        parts.append("research")
    if any(w in t for w in ("architect", "strategist", "consultant", "specialist", "evangelist",
                            "advocate", "program manager", "product manager", "analyst")):
        base -= 0.30
        parts.append("not-engineering")
    if re.search(r"(?<![a-z])(designer|design|counsel|legal|sales|gtm|devrel|developer advocate|"
                 r"marketing|recruiter|admin|administrator|customer success|support engineer|"
                 r"solutions engineer|technical account|enablement|trainer|writer|copywriter)(?![a-z])", t):
        base -= 0.35          # "Product Designer - AI", "Sr. Counsel - AI", "Sales Engineer (Agentic AI)"
        parts.append("not-an-engineering-seat")
    if any(w in t for w in ("hardware", "silicon", "fpga", "asic")):
        base -= 0.35
        parts.append("hardware")
    if any(w in t for w in ("frontend", "front-end", "ios", "android", "mobile")):
        base -= 0.20
        parts.append("not-backend")
    elif re.search(r"(?<![a-z])(react|angular|vue|typescript|javascript|node\.?js)(?![a-z])", t):
        base -= 0.25          # a frontend stack in the title: not a Python backend/AI seat
        parts.append("frontend-stack")
    elif re.search(r"full[- ]?stack", t):
        base -= 0.15
        parts.append("full-stack")
    loc = (location or "").lower()
    if loc:
        if _INDIA.search(loc):
            base += 0.05
            parts.append("india")
        elif not _GULF.search(loc) and "remote" not in loc:
            base -= 0.05          # a preference, not a filter: anywhere is acceptable
            parts.append("abroad")
    cat = (category or "").lower()
    if cat and any(w in cat for w in _BAD_CATEGORIES):
        base -= 0.30
        parts.append(f"category: {category}")
    yrs = required_years(requirements)
    if yrs >= MY_YEARS + 2:
        base -= 0.25
        parts.append(f"needs {yrs}+ yrs")
    if tier == "top":
        base += 0.05
        parts.append("top-tier")
    elif tier == "product":
        base += 0.02
        parts.append("product")

    return round(max(0.0, min(1.0, base)), 2), ", ".join(parts)


# --------------------------------------------------------------------------------------
# ATS feeds
# --------------------------------------------------------------------------------------

def _get_json(url: str, **kw):
    resp = httpx.get(url, timeout=TIMEOUT, follow_redirects=True,
                     headers={"Accept": "application/json"}, **kw)
    resp.raise_for_status()
    return resp.json()


def _post_json(url: str, payload: dict):
    resp = httpx.post(url, json=payload, timeout=TIMEOUT, follow_redirects=True,
                      headers={"Accept": "application/json"})
    resp.raise_for_status()
    return resp.json()


def _fetch_greenhouse(c: dict) -> list[dict]:
    data = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{c['token']}/jobs")
    return [
        {
            "external_id": str(j["id"]),
            "title": j.get("title") or "",
            "location": (j.get("location") or {}).get("name") or "",
            "url": j.get("absolute_url") or "",
            "posted_at": (j.get("updated_at") or "")[:19] or None,
        }
        for j in data.get("jobs") or []
    ]


def _fetch_lever(c: dict) -> list[dict]:
    data = _get_json(f"https://api.lever.co/v0/postings/{c['token']}", params={"mode": "json"})
    return [
        {
            "external_id": str(j.get("id") or j.get("hostedUrl")),
            "title": j.get("text") or "",
            "location": (j.get("categories") or {}).get("location") or "",
            "url": j.get("hostedUrl") or "",
            "posted_at": None,
        }
        for j in data or []
    ]


def _fetch_ashby(c: dict) -> list[dict]:
    data = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{c['token']}")
    return [
        {
            "external_id": str(j.get("id") or j.get("jobUrl")),
            "title": j.get("title") or "",
            "location": j.get("location") or "",
            "url": j.get("jobUrl") or "",
            "posted_at": (j.get("publishedAt") or "")[:19] or None,
        }
        for j in data.get("jobs") or []
    ]


def _fetch_workday(c: dict) -> list[dict]:
    """Workday's tenant JSON is a POST per search term; the public site uses the same call."""
    host, tenant, site = c["host"].rstrip("/"), c["tenant"], c["site"]
    out: dict[str, dict] = {}
    for q in queries():
        data = _post_json(
            f"{host}/wday/cxs/{tenant}/{site}/jobs",
            {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q},
        )
        for j in data.get("jobPostings") or []:
            path = j.get("externalPath") or ""
            if not path:
                continue
            out[path] = {
                "external_id": path,
                "title": j.get("title") or "",
                "location": j.get("locationsText") or "",
                "url": f"{host}/en-US/{site}{path}",
                "posted_at": None,            # "Posted Today" is not a date
            }
    return list(out.values())


def _fetch_amazon(c: dict) -> list[dict]:
    out: dict[str, dict] = {}
    for q in queries():
        data = _get_json(
            "https://www.amazon.jobs/en/search.json",
            params={"base_query": q, "result_limit": 20, "offset": 0},
        )
        for j in data.get("jobs") or []:
            jid = str(j.get("id_icims") or j.get("job_path"))
            out[jid] = {
                "external_id": jid,
                "title": j.get("title") or "",
                "location": j.get("location") or "",
                "url": "https://www.amazon.jobs" + (j.get("job_path") or ""),
                "posted_at": None,
                "category": j.get("job_category") or "",
                "requirements": j.get("basic_qualifications") or "",
            }
    return list(out.values())


_FETCHERS = {
    "greenhouse": _fetch_greenhouse,
    "lever": _fetch_lever,
    "ashby": _fetch_ashby,
    "workday": _fetch_workday,
    "amazon": _fetch_amazon,
}


def fetch_feeds() -> tuple[list[dict], list[str]]:
    """Every posting from every configured feed, plus the feeds that failed (by company)."""
    postings, failed = [], []
    for c in companies():
        ats = str(c.get("ats") or "manual")
        fetch = _FETCHERS.get(ats)
        if not fetch:
            continue
        try:
            rows = fetch(c)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.warning("Radar feed %s (%s) failed: %s", c["company"], ats, exc)
            failed.append(c["company"])
            continue
        for r in rows:
            if not r["title"] or not r["url"]:
                continue
            postings.append({**r, "source": ats, "company": c["company"], "tier": str(c.get("tier") or "other")})
    return postings, failed


# --------------------------------------------------------------------------------------
# LinkedIn alert mails
# --------------------------------------------------------------------------------------

_JOB_ID = re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(\d+)")
_VIEW = re.compile(r"View job:\s*(https?://\S+)")
_HEADER = re.compile(r"^your job alert|new jobs? match your preferences", re.I)


def parse_linkedin_alert(body: str) -> list[dict]:
    """Postings in one LinkedIn job-alert mail (text/plain part).

    Each card is: title line, company line, location line, a few blurb lines, then
    'View job: <url>'. Cards are separated by dashed rules. Only the id in the URL is
    stable; tracking parameters change per mail, so the stored URL is rebuilt from it.
    """
    out: list[dict] = []
    body = body.replace("\r\n", "\n")
    for card in re.split(r"\n-{10,}\n", body):
        m = _VIEW.search(card)
        if not m:
            continue
        jid = _JOB_ID.search(m.group(1))
        if not jid:
            continue
        lines = [ln.strip() for ln in card[: m.start()].splitlines() if ln.strip()]
        # The first card also carries the alert's own header ("Your job alert for ...",
        # "30+ new jobs match your preferences.").
        lines = [ln for ln in lines if not _HEADER.search(ln)]
        if len(lines) < 2:
            continue
        out.append(
            {
                "external_id": jid.group(1),
                "title": lines[0],
                "company": lines[1],
                "location": lines[2] if len(lines) > 2 else "",
                "url": f"https://www.linkedin.com/jobs/view/{jid.group(1)}/",
                "posted_at": None,
            }
        )
    return out


def _plain_body(msg: email.message.Message) -> str:
    """The text/plain part, uncut - alert digests run past the mailbox sync's body cap."""
    for part in msg.walk():
        if part.get_content_type() == "text/plain" and not part.get_filename():
            try:
                payload = part.get_payload(decode=True) or b""
                return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            except (LookupError, ValueError):
                return ""
    return ""


def fetch_linkedin_mail(days_back: int | None = None, limit: int = 80) -> tuple[list[dict], int]:
    """Postings from alert mails not yet examined by the radar. (postings, mails scanned)."""
    from .sync import mailbox

    days_back = days_back or int(config.get("radar.email_days_back", 3))
    since = (db.now() - timedelta(days=days_back)).strftime("%d-%b-%Y")
    postings: list[dict] = []
    scanned = 0

    for acct in [a for a in mailbox.accounts() if a["password"]]:
        try:
            conn = imaplib.IMAP4_SSL(acct["host"], 993)
            conn.login(acct["user"], acct["password"])
            conn.select(acct["folder"], readonly=True)
            typ, data = conn.search(None, f'(FROM "{LINKEDIN_ALERT_SENDER}" SINCE "{since}")')
            uids = data[0].split() if typ == "OK" else []
        except (imaplib.IMAP4.error, OSError) as exc:
            log.warning("Radar mail [%s]: %s", acct["user"], exc)
            continue

        try:
            for uid in reversed(uids[-limit:]):
                try:
                    typ, raw = conn.fetch(uid, "(BODY.PEEK[])")
                    if typ != "OK" or not raw or not isinstance(raw[0], tuple):
                        continue
                    msg = email.message_from_bytes(raw[0][1])
                except (imaplib.IMAP4.error, OSError, IndexError):
                    continue
                msg_id = (msg.get("Message-ID") or f"uid-{uid.decode(errors='replace')}").strip()
                if db.one("SELECT 1 AS x FROM sync_seen WHERE source='radar' AND external_id=?", (msg_id,)):
                    continue
                scanned += 1
                for p in parse_linkedin_alert(_plain_body(msg)):
                    postings.append({**p, "source": "linkedin_email", "tier": tier_for(p["company"])})
                db.execute(
                    """INSERT OR IGNORE INTO sync_seen
                         (source, external_id, kind, subject, sender, received_at, processed_at)
                       VALUES ('radar',?,'none',?,?,?,?)""",
                    (msg_id, mailbox._decode(msg.get("Subject"))[:200], LINKEDIN_ALERT_SENDER,
                     db.ts(db.now()), db.ts(db.now())),
                )
        finally:
            try:
                conn.close()
                conn.logout()
            except (imaplib.IMAP4.error, OSError):
                pass

    return postings, scanned


# --------------------------------------------------------------------------------------
# Store + alert
# --------------------------------------------------------------------------------------

def record(postings: list[dict]) -> list[dict]:
    """Insert what is new, score it, return the new rows (with ids)."""
    new: list[dict] = []
    now = db.ts(db.now())
    batch: set[tuple[str, str]] = set()   # the same job in two alert mails of one run
    for p in postings:
        key = (p["source"], p["external_id"])
        if key in batch:
            continue
        batch.add(key)
        score, reason = score_title(p["title"], p.get("tier", "other"), p.get("location") or "",
                                    p.get("category") or "", p.get("requirements") or "")
        row_id = db.execute(
            """INSERT OR IGNORE INTO job_posting
                 (source, external_id, company, title, location, url, tier, score, reason,
                  status, posted_at, first_seen_at)
               VALUES (?,?,?,?,?,?,?,?,?,'new',?,?)""",
            (p["source"], p["external_id"], p["company"][:120], p["title"][:200],
             (p.get("location") or "")[:120], p["url"][:500], p.get("tier", "other"),
             score, reason, p.get("posted_at"), now),
        )
        inserted = db.one(
            "SELECT * FROM job_posting WHERE source=? AND external_id=? AND first_seen_at=?",
            (p["source"], p["external_id"], now),
        )
        if inserted and inserted["id"] == row_id:
            new.append(dict(inserted))
    return new


MAX_ALERTS_PER_RUN = 3


def _is_abroad(location: str | None) -> bool:
    """A named place that is neither India, the Gulf nor remote. Unknown location is not abroad."""
    loc = (location or "").lower()
    return bool(loc) and not _INDIA.search(loc) and not _GULF.search(loc) and "remote" not in loc


def alert_matches(new_rows: list[dict], min_score: float | None = None,
                  limit: int = MAX_ALERTS_PER_RUN) -> int:
    """One alert per *company* with new matches; every posting remembers which alert covered it.

    A big employer lists dozens of near-identical roles, and one radar cycle used to fire
    6-8 phone notifications at once (58 of 112 alerts were Amazon). So matches are grouped by
    company and a company with several openings gets a single alert for its best one, marked
    "(+N more)". Best companies first, at most `limit` alerts per cycle; everything else is
    still stored and browsable on /radar.
    """
    if min_score is None:
        min_score = float(config.get("radar.min_score", 0.8))
    alert_abroad = bool(config.get("radar.alert_abroad", False))
    groups: dict[str, list[dict]] = {}
    for r in sorted(new_rows, key=lambda r: -r["score"]):
        if r["score"] < min_score or r.get("alert_id"):
            continue
        if not alert_abroad and _is_abroad(r.get("location")):
            continue           # still stored and listed on /radar; it just doesn't ping you
        groups.setdefault(r["company"].strip().casefold(), []).append(r)   # best-first order
    raised = 0
    for rows in groups.values():
        if raised >= limit:
            break
        best = rows[0]
        top = any(r["tier"] == "top" for r in rows)
        where = f" ({best['location']})" if best["location"] else ""
        more = f" (+{len(rows) - 1} more)" if len(rows) > 1 else ""
        alert_id = agent.raise_alert(
            "warn" if top else "info",
            "job_match_top" if top else "job_match",
            f"{best['company']} — {best['title']}{where}{more} {best['url']}",
            unique=False,
        )
        for r in rows:
            db.execute("UPDATE job_posting SET alert_id = ? WHERE id = ?", (alert_id, r["id"]))
        raised += 1
    return raised


def run() -> dict:
    """One radar cycle: feeds + alert mails -> new postings -> alerts. Never raises."""
    result = {"ok": True, "feeds_failed": [], "mails_scanned": 0, "fetched": 0, "new": 0, "alerts": 0}
    postings: list[dict] = []

    try:
        rows, failed = fetch_feeds()
        postings += rows
        result["feeds_failed"] = failed
    except Exception:  # noqa: BLE001 - the mail source must still run
        log.exception("Radar feeds failed")
        result["ok"] = False

    try:
        rows, scanned = fetch_linkedin_mail()
        postings += rows
        result["mails_scanned"] = scanned
    except Exception:  # noqa: BLE001
        log.exception("Radar mail scan failed")
        result["ok"] = False

    result["fetched"] = len(postings)
    first_run = db.kv_get("radar_last_run") is None
    # A company added to radar.yaml arrives with its whole current board. Those are not news:
    # store them for /radar, but only the very best may ping (0.95+), or adding ten companies
    # would mean ten companies' worth of notifications in one cycle.
    seen_companies = {r["c"].casefold() for r in db.query("SELECT DISTINCT company AS c FROM job_posting")}
    new = record(postings)
    result["new"] = len(new)
    for r in new:
        if r["company"].casefold() not in seen_companies and r["score"] < 0.95:
            r["alert_id"] = -1          # marks "do not alert"; never written to the row
    # The first poll sees a whole board's history, not news. Store it for /radar, and
    # alert only on the very best of it so the backlog is a page to browse, not a siren.
    result["alerts"] = alert_matches(new, min_score=0.9 if first_run else None,
                                     limit=5 if first_run else MAX_ALERTS_PER_RUN)
    db.kv_set("radar_last_run", db.ts(db.now()))
    log.info("Radar: %d fetched, %d new, %d alert(s); feeds failed: %s; mails: %d",
             result["fetched"], result["new"], result["alerts"],
             ", ".join(result["feeds_failed"]) or "none", result["mails_scanned"])
    return result


# --------------------------------------------------------------------------------------
# Read side
# --------------------------------------------------------------------------------------

STATUSES = ("new", "seen", "applied", "dismissed")


def postings(limit: int = 100, status: str | None = None, min_score: float = 0.0,
             order: str = "recent", include_abroad: bool = True) -> list[dict]:
    """Stored postings. order="score" lists the best matches first (ties: newest first);
    include_abroad=False drops named places outside India, the Gulf and remote."""
    where, params = ["score >= ?"], [min_score]
    if status:
        where.append("status = ?")
        params.append(status)
    by = "score DESC, first_seen_at DESC" if order == "score" else "first_seen_at DESC, score DESC"
    # When filtering in Python, read generously first so the cut still yields `limit` rows.
    fetch = limit if include_abroad else min(limit * 8, 2000)
    params.append(fetch)
    rows = [
        dict(r) for r in db.query(
            f"""SELECT jp.*, fe.overall AS fit_overall, fe.verdict AS fit_verdict
                  FROM job_posting jp LEFT JOIN fit_eval fe ON fe.posting_id = jp.id
                 WHERE {' AND '.join(where)} ORDER BY {by} LIMIT ?""",
            tuple(params),
        )
    ]
    if not include_abroad:
        rows = [r for r in rows if not _is_abroad(r.get("location"))]
    if order == "score":
        # One role advertised in seven cities is one role: keep the best row and say how many.
        merged: dict[tuple[str, str], dict] = {}
        for r in rows:
            key = (r["company"].casefold(), _norm(r["title"]))
            if key in merged:
                merged[key]["also_in"] = merged[key].get("also_in", 0) + 1
            else:
                merged[key] = {**r, "also_in": 0}
        rows = list(merged.values())
    return rows[:limit]


def set_status(posting_id: int, status: str) -> bool:
    if status not in STATUSES:
        return False
    db.execute("UPDATE job_posting SET status = ? WHERE id = ?", (status, posting_id))
    return True


def status() -> dict:
    feeds = [c for c in companies() if c.get("ats") in _FETCHERS]
    stubs = [c["company"] for c in companies() if c.get("ats") not in _FETCHERS]
    return {
        "enabled": bool(config.get("radar.enabled", True)),
        "feeds": [f"{c['company']} ({c['ats']})" for c in feeds],
        "manual": stubs,
        "mail": _mail_configured(),
        "last_run": db.kv_get("radar_last_run"),
        "min_score": float(config.get("radar.min_score", 0.8)),
        "total": db.one("SELECT COUNT(*) AS n FROM job_posting")["n"],
        "new": db.one("SELECT COUNT(*) AS n FROM job_posting WHERE status='new'")["n"],
    }
