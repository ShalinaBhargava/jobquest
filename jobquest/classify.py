"""Turn raw activity into categories.

Order: user override -> url pattern -> domain rule -> cached LLM verdict -> app rule ->
Claude (batched, for unknown domains only) -> 'neutral'.

Anything Claude decides is cached in the `classification` table so each new site costs one
LLM call ever. You can override any verdict from the dashboard, which locks it permanently.
"""
from __future__ import annotations

import logging
from urllib.parse import urlparse

from . import config, db, llm

log = logging.getLogger("jobquest.classify")

DEFAULT_CATEGORY = "neutral"


def domain_of(url: str | None) -> str | None:
    if not url:
        return None
    try:
        host = urlparse(url if "://" in url else f"https://{url}").hostname or ""
    except ValueError:
        return None
    host = host.lower().removeprefix("www.")
    return host or None


def _override(subject: str) -> str | None:
    row = db.one("SELECT category FROM classification WHERE subject = ? AND locked = 1", (subject,))
    return row["category"] if row else None


def _cached(subject: str) -> str | None:
    row = db.one("SELECT category FROM classification WHERE subject = ?", (subject,))
    return row["category"] if row else None


def remember(subject: str, kind: str, category: str, source: str, reason: str = "", locked: bool = False) -> None:
    db.execute(
        """INSERT INTO classification(subject, kind, category, source, reason, locked, decided_at)
           VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(subject) DO UPDATE SET
             category  = excluded.category,
             source    = excluded.source,
             reason    = excluded.reason,
             locked    = excluded.locked,
             decided_at= excluded.decided_at
           WHERE classification.locked = 0 OR excluded.locked = 1""",
        (subject, kind, category, source, reason, 1 if locked else 0, db.ts(db.now())),
    )


def _domain_rule(domain: str) -> str | None:
    """Suffix match so sub.example.com inherits example.com."""
    domains = config.rules().get("domains", {}) or {}
    if domain in domains:
        return domains[domain]
    for known, cat in domains.items():
        if domain.endswith("." + known):
            return cat
    return None


def classify(app: str | None, url: str | None, device: str = "laptop") -> tuple[str, bool]:
    """Return (category, is_unknown_domain). Never blocks on the LLM."""
    rules = config.rules()

    if device == "phone" and app:
        pkg = app.lower()
        if (o := _override(pkg)):
            return o, False
        if (cat := (rules.get("android", {}) or {}).get(pkg)):
            return cat, False
        if (cat := _cached(pkg)):
            return cat, False
        return DEFAULT_CATEGORY, True

    if url:
        lowered = url.lower()
        for pattern, cat in (rules.get("url_patterns", {}) or {}).items():
            if pattern.lower() in lowered:
                return cat, False

        domain = domain_of(url)
        if domain:
            if (o := _override(domain)):
                return o, False
            if (cat := _domain_rule(domain)):
                return cat, False
            if (cat := _cached(domain)):
                return cat, False
            return DEFAULT_CATEGORY, True

    if app:
        proc = app.lower()
        if (o := _override(proc)):
            return o, False
        if (cat := (rules.get("apps", {}) or {}).get(proc)):
            return cat, False
        if (cat := _cached(proc)):
            return cat, False

    return DEFAULT_CATEGORY, False


# --------------------------------------------------------------------------------------
# Claude-assisted discovery of sites the rules file has never seen
# --------------------------------------------------------------------------------------

_SYSTEM = (
    "You classify websites for a job-seeker's time tracker. You output only the requested "
    "lines, in the requested format, with no preamble, commentary or code fences."
)

_PROMPT = """A person is actively hunting for a software job. Their time categories are:

{catalog}

Guidance:
- practice = coding/DSA/interview drilling. learning = docs, courses, theory.
- building = writing code or shipping projects. research = investigating companies/salaries.
- applications = job boards and application portals. networking = talking to people.
- distraction = entertainment or doomscrolling with no career value.
- If a site has no plausible career value, answer distraction or neutral. Do not be generous.

Classify every numbered site below into exactly one category.

{sites}

Output one line per site, in this exact format, and nothing else:

number=category

For example, if site 1 were a job board you would output the line: 1=applications"""


def unknown_domains(limit: int = 25) -> list[tuple[str, list[str]]]:
    """Domains seen in activity that no rule and no cache explains yet."""
    rows = db.query(
        """SELECT domain, COUNT(*) AS hits, SUM(duration_s) AS secs
             FROM activity_event
            WHERE domain IS NOT NULL
              AND domain <> ''
              AND domain NOT IN (SELECT subject FROM classification)
         GROUP BY domain
         ORDER BY secs DESC
            LIMIT ?""",
        (limit,),
    )
    out = []
    for r in rows:
        dom = r["domain"]
        if _domain_rule(dom):
            continue
        titles = db.query(
            """SELECT DISTINCT title FROM activity_event
                WHERE domain = ? AND title IS NOT NULL AND title <> '' LIMIT 5""",
            (dom,),
        )
        out.append((dom, [t["title"] for t in titles]))
    return out


def classify_unknown_with_llm(limit: int = 30) -> list[dict]:
    """Classify every newly-seen site in ONE call.

    Batched deliberately: each `claude -p` invocation re-sends Claude Code's agent preamble,
    so N calls cost N times that overhead. One call for forty domains costs it once.
    Returns [] when the CLI is unavailable - never raises.
    """
    pending = unknown_domains(limit)
    if not pending or not llm.available():
        return []

    cats = config.categories()
    catalog = "\n".join(f"- {k}: {v.get('label', k)}" for k, v in cats.items())

    # Sites are numbered rather than named in the reply, so a domain containing an "="
    # or an echoed page title can never be mistaken for part of the answer.
    lines = []
    for i, (domain, titles) in enumerate(pending, start=1):
        hint = f" - page seen: {titles[0][:80]}" if titles else ""
        lines.append(f"{i}. {domain}{hint}")

    raw = llm.generate(
        _PROMPT.format(catalog=catalog, sites="\n".join(lines)),
        system=_SYSTEM,
        purpose="fast",
    )
    if not raw:
        return []

    decided = []
    seen_idx = set()
    for line in raw.splitlines():
        line = line.strip().strip("`-* ")
        if "=" not in line:
            continue
        left, _, category = line.partition("=")
        try:
            idx = int(left.strip().rstrip("."))
        except ValueError:
            continue
        if not (1 <= idx <= len(pending)) or idx in seen_idx:
            continue
        seen_idx.add(idx)

        category = category.strip().lower()
        domain = pending[idx - 1][0]
        if category not in cats:
            log.warning("Model proposed unknown category %r for %s", category, domain)
            continue

        remember(domain, "domain", category, "claude", "auto-classified")
        backfill(domain, category)
        decided.append({"domain": domain, "category": category})

    missed = {d for d, _ in pending} - {d["domain"] for d in decided}
    if missed:
        log.info("Left unclassified this pass: %s", ", ".join(sorted(missed)))
    if decided:
        log.info("Classified %d new site(s) in one call", len(decided))
    return decided


def backfill(subject: str, category: str) -> int:
    """Apply a fresh verdict to activity already recorded, so history stays consistent."""
    with db.conn() as c:
        cur = c.execute(
            "UPDATE activity_event SET category = ? WHERE (domain = ? OR app = ?)",
            (category, subject, subject),
        )
        return cur.rowcount


def set_user_category(subject: str, category: str, kind: str | None = None) -> int:
    """Lock `subject` to `category`. Pass kind="android" for phone packages - from the name
    alone `com.whatsapp` is indistinguishable from a domain."""
    kind = kind or ("domain" if "." in subject and not subject.endswith(".exe") else "app")
    remember(subject, kind, category, "user", "manual override", locked=True)
    return backfill(subject, category)
