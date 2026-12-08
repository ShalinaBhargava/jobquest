"""Interview prep guides: markdown files in data/prep/, studied as flash cards.

A guide is plain markdown with a small front matter and two conventions (see
data/prep/FORMAT.md): `# ` starts a section, `## Q: ` starts a card whose answer is hidden
until asked for. Files stay the source of truth so a guide can be written or corrected in any
editor; only what you have learned is kept in the database, keyed by a hash of the question,
so fixing an answer's wording keeps its mark.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from . import config, db, pipeline

PREP_DIR = config.DATA_DIR / "prep"
STATES = ("known", "review")

_FENCE = re.compile(r"^\s*```")


def _card_id(question: str) -> str:
    # Only the question: the same card in a re-ordered or re-worded guide keeps its mark.
    normal = re.sub(r"\s+", " ", question.strip().lower())
    return hashlib.sha1(normal.encode("utf-8")).hexdigest()[:12]


def _front_matter(lines: list[str]) -> tuple[dict, list[str]]:
    if not lines or lines[0].strip() != "---":
        return {}, lines
    meta: dict[str, str] = {}
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return meta, lines[i + 1:]
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip().lower()] = value.strip()
    return {}, lines  # never closed: treat it all as body


def parse(text: str, slug: str) -> dict:
    """One guide as {meta..., sections: [{title, anchor, blocks: [md | card]}]}."""
    meta, body = _front_matter(text.splitlines())
    sections: list[dict] = []
    section: dict | None = None
    card: dict | None = None
    prose: list[str] = []
    in_code = False

    def open_section(title: str) -> dict:
        s = {"title": title, "anchor": f"s{len(sections) + 1}", "blocks": []}
        sections.append(s)
        return s

    def flush() -> None:
        nonlocal card, prose, section
        if card is None and not any(p.strip() for p in prose):
            prose = []
            return
        if section is None:
            section = open_section("Overview")
        target = section
        if card is not None:
            card["answer"] = "\n".join(card.pop("_lines")).strip()
            target["blocks"].append(card)
            card = None
        elif any(p.strip() for p in prose):
            target["blocks"].append({"type": "md", "md": "\n".join(prose).strip()})
        prose = []

    for line in body:
        if _FENCE.match(line):
            in_code = not in_code
        elif not in_code:
            stripped = line.strip()
            if stripped.startswith("# "):
                flush()
                section = open_section(stripped[2:].strip())
                continue
            q = re.match(r"^##\s+Q:\s*(.+)$", stripped)
            if q:
                flush()
                card = {"type": "card", "id": _card_id(q.group(1)), "q": q.group(1).strip(), "tags": [], "_lines": []}
                continue
            if card is not None and not card["_lines"] and stripped.lower().startswith("tags:"):
                card["tags"] = [t.strip() for t in stripped[5:].split(",") if t.strip()]
                continue
            if card is not None and (stripped.startswith("### ") or stripped.startswith("## ")):
                flush()  # a sub-heading closes the card and belongs to the section again
        (card["_lines"] if card is not None else prose).append(line)
    flush()

    cards = [b for s in sections for b in s["blocks"] if b["type"] == "card"]
    try:
        order = int(re.sub(r"\s*#.*$", "", meta.get("order", "")) or 99)
    except ValueError:
        order = 99
    return {
        "slug": slug,
        "title": meta.get("title") or slug.replace("-", " ").title(),
        "company": meta.get("company") or None,
        # The short name on the guide's tab.
        "tab": meta.get("tab") or meta.get("company") or meta.get("title") or slug,
        "kind": re.sub(r"\s*#.*$", "", meta.get("kind", "")) or "interview",
        "order": order,
        "summary": meta.get("summary", ""),
        "sections": sections,
        "card_count": len(cards),
    }


def _files() -> list[Path]:
    if not PREP_DIR.exists():
        return []
    return sorted(p for p in PREP_DIR.glob("*.md") if p.name.upper() != "FORMAT.MD")


def _valid_slug(slug: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug or ""))


def marks() -> dict[str, str]:
    return {r["card_id"]: r["state"] for r in db.query("SELECT card_id, state FROM prep_mark")}


def set_mark(card_id: str, state: str | None) -> None:
    if not re.fullmatch(r"[0-9a-f]{12}", card_id or ""):
        raise ValueError("bad card id")
    if state is None:
        db.execute("DELETE FROM prep_mark WHERE card_id = ?", (card_id,))
        return
    if state not in STATES:
        raise ValueError("state must be known, review or empty")
    db.execute(
        """INSERT INTO prep_mark (card_id, state, updated_at) VALUES (?,?,?)
           ON CONFLICT(card_id) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at""",
        (card_id, state, db.ts(db.now())),
    )


def _interviews_by_company() -> dict[str, dict]:
    """The next upcoming interview per company, matched case-insensitively."""
    out: dict[str, dict] = {}
    for i in pipeline.upcoming_interviews(30):
        out.setdefault(i["company"].strip().lower(), i)
    return out


def _with_progress(guide: dict, state: dict[str, str], interviews: dict[str, dict]) -> dict:
    ids = [b["id"] for s in guide["sections"] for b in s["blocks"] if b["type"] == "card"]
    guide["known"] = sum(1 for i in ids if state.get(i) == "known")
    guide["review"] = sum(1 for i in ids if state.get(i) == "review")
    iv = interviews.get((guide["company"] or "").lower())
    guide["interview"] = (
        {k: iv.get(k) for k in ("id", "scheduled_at", "ends_at", "when_label", "days_away", "location", "kind", "story_id")}
        if iv else None
    )
    guide["story_id"] = (iv or {}).get("story_id")
    guide["studied_minutes"] = studied_minutes(guide["story_id"]) if guide["story_id"] else 0
    return guide


# --------------------------------------------------------------------------------------
# Study time
# --------------------------------------------------------------------------------------

#: One beat is worth at most this much, so a tab left open overnight cannot invent an evening
#: of work: the page only beats while it is visible and recently interacted with.
MAX_BEAT_SECONDS = 180
_STUDY_NOTE = "Prep study"


def _todays_study_log(story_id: int) -> dict | None:
    return db.one(
        """SELECT * FROM worklog
            WHERE story_id = ? AND source = 'auto' AND note LIKE ?
              AND date(started_at) = date('now', 'localtime')
         ORDER BY started_at DESC LIMIT 1""",
        (story_id, _STUDY_NOTE + "%"),
    )


def studied_minutes(story_id: int | None) -> float:
    """Minutes already logged today by studying this guide."""
    row = _todays_study_log(story_id) if story_id else None
    return round((row["seconds"] if row else 0) / 60, 1)


def _next_prep_story() -> int | None:
    """The soonest upcoming interview's prep story - where time on a shared question bank goes."""
    for iv in pipeline.upcoming_interviews(7):
        if iv.get("story_id"):
            return iv["story_id"]
    return None


def log_study(slug: str, seconds: float, device: str = "laptop") -> dict:
    """Add studying time to the prep story of the interview this guide belongs to.

    One worklog row per story per day, topped up by each beat, so the board shows
    "studied for 40 minutes" rather than forty one-minute entries.
    """
    g = guide(slug)
    if g is None:
        raise ValueError("no such guide")
    story_id = g["story_id"] or _next_prep_story()
    if not story_id:
        return {"logged": False, "reason": "no upcoming interview has a prep story to log against"}

    seconds = max(0.0, min(float(seconds or 0), MAX_BEAT_SECONDS))
    if seconds <= 0:
        return {"logged": False, "reason": "nothing to log"}

    now = db.now()
    existing = _todays_study_log(story_id)
    if existing:
        db.execute(
            "UPDATE worklog SET seconds = seconds + ?, ended_at = ?, note = ? WHERE id = ?",
            (seconds, db.ts(now), f"{_STUDY_NOTE} ({g['tab']})", existing["id"]),
        )
    else:
        db.execute(
            """INSERT INTO worklog (story_id, started_at, ended_at, seconds, source, note)
               VALUES (?,?,?,?,'auto',?)""",
            (story_id, db.ts(now), db.ts(now), seconds, f"{_STUDY_NOTE} ({g['tab']})"),
        )
    return {"logged": True, "story_id": story_id, "minutes_today": studied_minutes(story_id), "device": device}


def guides() -> list[dict]:
    """Every guide without its body, interview guides first by their interview time."""
    state, interviews = marks(), _interviews_by_company()
    out = []
    for path in _files():
        g = _with_progress(parse(path.read_text(encoding="utf-8"), path.stem), state, interviews)
        g["sections"] = [{"title": s["title"], "anchor": s["anchor"]} for s in g["sections"]]
        out.append(g)
    far = "9999"
    out.sort(key=lambda g: (g["kind"] == "bank", (g["interview"] or {}).get("scheduled_at") or far, g["order"], g["title"]))
    return out


def guide(slug: str) -> dict | None:
    if not _valid_slug(slug):
        return None
    path = PREP_DIR / f"{slug}.md"
    if not path.exists():
        return None
    state = marks()
    g = _with_progress(parse(path.read_text(encoding="utf-8"), slug), state, _interviews_by_company())
    for s in g["sections"]:
        for b in s["blocks"]:
            if b["type"] == "card":
                b["state"] = state.get(b["id"])
    return g


def days_label(days: int | None) -> str:
    if days is None:
        return ""
    return {0: "today", 1: "tomorrow"}.get(days, f"in {days} days" if days > 1 else f"{-days} days ago")


# --------------------------------------------------------------------------------------
# Drafting a guide for a newly-scheduled interview
# --------------------------------------------------------------------------------------

_DRAFT_SYSTEM = (
    "You write interview study guides for one job-seeker. You output only the contents of a "
    "markdown file, with no preamble, no explanation and no code fence around the whole file. "
    "You never invent experience, employers, numbers or projects: everything you claim about "
    "the candidate must come from the resume you are given."
)

_DRAFT_PROMPT = """Write a study guide for this interview, as one markdown file.

## The interview
{interview}

## What the invitation said
{invite}

## The candidate's resume - the ONLY source of facts about her
{resume}

## File format, follow exactly
- First lines are front matter between `---` lines: title, company, tab (a short name for a tab),
  kind: interview, order: {order}, summary (one sentence).
- `# Section title` starts a section. Write these sections, in this order:
  At a glance; The company; The role mapped to me; Opening pitch; Project deep dive;
  Technical questions; Behavioural questions; Questions to ask them; Logistics, notice and salary;
  Last 10 minutes before the call.
- `## Q: <question>` starts a flash card; the lines after it are the hidden model answer.
  Optionally a `tags: a, b` line directly under the question.
- Body markdown: paragraphs, `- bullets`, `1. numbered`, `**bold**`, backtick code, `> callout`,
  and fenced code blocks. No tables, no images, no link syntax - paste bare URLs.

## Rules
- Write 20 to 30 `## Q:` cards. Model answers are what she would actually say out loud:
  80-250 words, first person, key terms in bold, trade-offs named.
- Ground every claim about her in the resume. Where a strong answer would need something the
  resume does not show, say so in the answer and give her the honest line to use instead.
- You may not know this company. State only what you are confident of, and mark anything
  uncertain "(verify)". Never invent funding, headcount, clients or news.
- Where a story needs a detail only she knows, write "[fill in: ...]" rather than inventing it.
- Output the file and nothing else."""


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return slug or "guide"


def _resume_text() -> str:
    path = str(config.get("prep.resume_file") or "")
    if path and Path(path).exists():
        return Path(path).read_text(encoding="utf-8", errors="replace")[:12000]
    return ""


def _invite_text(interview: dict) -> str:
    """Whatever the calendar or email said about this interview, as context for the draft."""
    rows = db.query(
        """SELECT subject, sender FROM sync_seen
            WHERE external_id = ? OR company = ? ORDER BY received_at DESC LIMIT 3""",
        (interview.get("external_id") or "", interview.get("company") or ""),
    )
    lines = [f"- {r['subject']}" + (f" (from {r['sender']})" if r["sender"] else "") for r in rows]
    return "\n".join(lines) or "(nothing beyond the calendar entry)"


def _stub(interview: dict, slug: str, reason: str) -> str:
    when = interview.get("when_label") or interview.get("scheduled_at") or "time to be confirmed"
    return (
        f"---\ntitle: {interview['company']} - {interview.get('role') or 'interview'}\n"
        f"company: {interview['company']}\ntab: {interview['company']}\nkind: interview\norder: 5\n"
        f"summary: Placeholder - {reason}\n---\n\n"
        f"# At a glance\n\n- **When:** {when}\n"
        f"- **Kind:** {interview.get('kind') or 'interview'}\n"
        f"- **Where:** {interview.get('location') or 'not stated'}\n\n"
        f"# What the invitation said\n\n{_invite_text(interview)}\n\n"
        f"# Next\n\n> This guide is a placeholder: {reason} Ask Claude Code to write it, or fill it in "
        f"yourself - the file is `data/prep/{slug}.md` and the format is in `data/prep/FORMAT.md`.\n"
    )


def draft_for(interview: dict) -> dict:
    """Write a guide for one interview. Falls back to a placeholder when Claude cannot help."""
    from . import agent, llm

    company = (interview.get("company") or "").strip()
    if not company:
        return {"ok": False, "reason": "interview has no company"}
    slug = _slugify(company)
    path = PREP_DIR / f"{slug}.md"
    if path.exists():
        return {"ok": False, "slug": slug, "reason": "a guide for this company already exists"}

    PREP_DIR.mkdir(parents=True, exist_ok=True)
    details = "\n".join(
        f"- {k}: {interview.get(k)}"
        for k in ("company", "role", "kind", "when_label", "location") if interview.get(k)
    )
    resume = _resume_text()
    drafted = None
    if llm.available() and resume:
        drafted = llm.generate(
            _DRAFT_PROMPT.format(
                interview=details, invite=_invite_text(interview), resume=resume, order=len(_files()) + 1,
            ),
            system=_DRAFT_SYSTEM,
            # A whole guide takes minutes, not the seconds a report paragraph needs.
            timeout=float(config.get("prep.draft_timeout_seconds", 900)),
        )

    reason = ""
    if drafted:
        drafted = re.sub(r"^\s*```[a-z]*\s*\n|\n```\s*$", "", drafted.strip())
        parsed = parse(drafted, slug)
        if parsed["card_count"] < 8 or len(parsed["sections"]) < 3:
            reason, drafted = "Claude's draft came back too thin to use.", None
    elif not resume:
        reason = "no resume file is configured (prep.resume_file in config/settings.json)."
    else:
        reason = "Claude Code returned no draft (unavailable, or it took too long)."

    path.write_text(drafted or _stub(interview, slug, reason), encoding="utf-8")
    ok = bool(drafted)
    agent.raise_alert(
        "info" if ok else "warn",
        f"prep_guide:{slug}",
        (f"Prep guide drafted for {company} - review it on the Prep tab, and check anything marked (verify)."
         if ok else f"No prep guide for {company} yet: {reason}"),
        interview.get("story_id"),
    )
    return {"ok": ok, "slug": slug, "company": company, "reason": reason}


def draft_missing(days: int = 21, limit: int = 3) -> list[dict]:
    """Draft a guide for every soon interview whose company has none. Runs after each sync."""
    if not config.get("prep.auto_draft", True):
        return []
    have = {(parse(p.read_text(encoding="utf-8"), p.stem)["company"] or "").lower() for p in _files()}
    out = []
    for iv in pipeline.upcoming_interviews(days):
        if len(out) >= limit:
            break
        company = (iv.get("company") or "").strip().lower()
        if not company or company in have:
            continue
        have.add(company)
        out.append(draft_for(iv))
    return out
