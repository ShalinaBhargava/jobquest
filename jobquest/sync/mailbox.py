"""Read job-hunt signals out of Gmail over IMAP.

Uses an app password (16 characters, from myaccount.google.com/apppasswords, requires
2-Step Verification). App passwords do not expire, which is the whole reason this is IMAP
rather than the Gmail API.

Two things this module is careful about:
  * It fetches with BODY.PEEK, so reading your mail never marks it as read.
  * It records every message id it has examined in `sync_seen`, so re-running is cheap
    and never double-counts an application.
"""
from __future__ import annotations

import email
import html
import imaplib
import logging
import re
from datetime import datetime, time, timedelta
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

from .. import config, db, pipeline
from . import detect

log = logging.getLogger("jobquest.sync.mailbox")

MAX_BODY_CHARS = 4000


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (UnicodeDecodeError, LookupError, ValueError):
        return value


def _body_text(msg: email.message.Message) -> str:
    """Prefer text/plain; fall back to stripped HTML."""
    plain, html_part = "", ""
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        if part.get_filename():
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except (LookupError, ValueError):
            continue
        if ctype == "text/plain" and not plain:
            plain = text
        elif ctype == "text/html" and not html_part:
            html_part = text

    text = plain or re.sub(r"<[^>]+>", " ", html_part)
    # Entities survive in text/plain parts too ("the&nbsp;Sr Developer- AI&nbsp;position"),
    # and every rule downstream reads this text, so decode them once, here.
    text = html.unescape(text)
    return re.sub(r"[ \t\xa0]+", " ", text).strip()[:MAX_BODY_CHARS]


def _is_bulk(msg: email.message.Message) -> bool:
    """True for mass mail: job-board digests, newsletters, marketing.

    `List-Unsubscribe` is the single most useful header here. A recruiter writing to one
    person does not add it; a platform mailing thousands always does.
    """
    if msg.get("List-Unsubscribe") or msg.get("List-Id"):
        return True
    if (msg.get("Precedence") or "").strip().lower() in ("bulk", "list", "junk"):
        return True
    if msg.get("Auto-Submitted", "").lower().startswith("auto-generated"):
        return True
    if (msg.get("X-Campaign-Id") or msg.get("X-Mailer-Campaign") or msg.get("Feedback-ID")):
        return True
    return False


def _has_calendar_attachment(msg: email.message.Message) -> bool:
    """A real invite usually ships a text/calendar part - a strong signal it is genuine."""
    for part in msg.walk():
        if part.get_content_type() == "text/calendar":
            return True
        name = (part.get_filename() or "").lower()
        if name.endswith(".ics"):
            return True
    return False


def _calendar_invite(msg: email.message.Message) -> dict | None:
    """The event an invitation mail carries: its UID, exact start and end, and whether the
    mail sends it (REQUEST) or calls it off (CANCEL). None when there is no usable event."""
    from .calendar_ics import parse_events

    for part in msg.walk():
        if part.get_content_type() != "text/calendar" and not (part.get_filename() or "").lower().endswith(".ics"):
            continue
        try:
            text = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", errors="replace")
        except (LookupError, ValueError):
            continue
        method = re.search(r"^METHOD:(\w+)", text, re.M | re.I)
        for ev in parse_events(text):
            if ev.get("uid") and ev.get("start"):
                cancelled = (method and method.group(1).upper() == "CANCEL") or ev.get("status") == "CANCELLED"
                return {**ev, "cancelled": bool(cancelled)}
    return None


def _clean_password(value) -> str:
    # Google displays app passwords as four space-separated groups ("abcd efgh ijkl mnop").
    # The spaces are presentation only and IMAP login fails with them, so strip all
    # whitespace rather than making the user notice.
    return "".join(str(value or "").split())


def accounts() -> list[dict]:
    """Every mailbox to scan, in the order they will be scanned.

    `sync.imap_accounts` holds the extra ones - either a bare address or a dict with its
    own `app_password` (plus `host`/`folder` when the mailbox is not Gmail). The original
    single `sync.imap_user` / `sync.imap_app_password` pair still works and comes first,
    so an install that never touches the list keeps behaving exactly as it did.

    An app password is issued per Google account, so no password is ever shared between
    accounts: one listed without its own is returned with an empty password and skipped by
    `sync`, which reports it rather than failing the whole run.
    """
    host = str(config.get("sync.imap_host", "imap.gmail.com"))
    folder = str(config.get("sync.imap_folder", "INBOX"))

    out: list[dict] = []
    seen: set[str] = set()

    def add(user, password="", acct_host=None, acct_folder=None) -> None:
        user = str(user or "").strip()
        if not user or user.lower() in seen:
            return
        seen.add(user.lower())
        out.append({
            "user": user,
            "password": _clean_password(password),
            "host": str(acct_host or host),
            "folder": str(acct_folder or folder),
        })

    add(config.get("sync.imap_user", ""), config.get("sync.imap_app_password", ""))

    for entry in config.get("sync.imap_accounts") or []:
        if isinstance(entry, str):
            add(entry)
        elif isinstance(entry, dict):
            add(
                entry.get("user") or entry.get("email"),
                entry.get("app_password") or entry.get("password"),
                entry.get("host"),
                entry.get("folder"),
            )

    return out


def configured() -> bool:
    return any(a["password"] for a in accounts())


def sync(days_back: int | None = None) -> dict:
    """Scan every configured mailbox for applications, interviews, assessments, rejections."""
    every = accounts()
    ready = [a for a in every if a["password"]]
    missing = [a["user"] for a in every if not a["password"]]

    if not ready:
        return {
            "ok": False,
            "reason": "IMAP not configured",
            "scanned": 0,
            "matched": 0,
            "needs_app_password": missing,
        }

    days_back = days_back or int(config.get("sync.email_days_back", 30))

    totals = {"application": 0, "interview": 0, "assessment": 0, "rejection": 0, "cancelled": 0}
    scanned = matched = 0
    per_account, failures = [], []

    for acct in ready:
        res = _sync_account(acct, days_back)
        per_account.append(res)
        scanned += res.get("scanned", 0)
        matched += res.get("matched", 0)
        for k in totals:
            totals[k] += res.get(k, 0)
        if not res.get("ok"):
            failures.append(f"{acct['user']}: {res.get('reason', 'failed')}")

    if matched or any(r.get("ok") for r in per_account):
        db.kv_set("sync_email_last", db.ts(db.now()))

    log.info(
        "Email sync: %d mailbox(es), scanned %d, matched %d %s",
        len(ready), scanned, matched, totals,
    )
    if missing:
        log.warning("No app password for: %s - those mailboxes were skipped", ", ".join(missing))

    result = {
        "ok": any(r.get("ok") for r in per_account),
        "scanned": scanned,
        "matched": matched,
        "mailboxes": len(ready),
        "accounts": per_account,
        **totals,
    }
    if missing:
        result["needs_app_password"] = missing
    if failures:
        result["reason"] = "; ".join(failures)
    return result


def _sync_account(account: dict, days_back: int) -> dict:
    host, user = account["host"], account["user"]
    password, folder = account["password"], account["folder"]
    since = (db.now() - timedelta(days=days_back)).strftime("%d-%b-%Y")

    try:
        conn = imaplib.IMAP4_SSL(host, 993)
        conn.login(user, password)
        conn.select(folder, readonly=True)
        typ, data = conn.search(None, f'(SINCE "{since}")')
        if typ != "OK":
            conn.logout()
            return {"ok": False, "user": user, "reason": f"IMAP search failed: {typ}", "scanned": 0, "matched": 0}
        uids = data[0].split()
    except imaplib.IMAP4.error as exc:
        detail = str(exc)
        hint = (
            "login rejected - use a 16-character app password, not your Google password"
            if "AUTHENTICATIONFAILED" in detail.upper() else detail
        )
        log.warning("IMAP error [%s]: %s", user, hint)
        return {"ok": False, "user": user, "reason": hint, "scanned": 0, "matched": 0}
    except OSError as exc:
        return {"ok": False, "user": user, "reason": f"could not reach {host}: {exc}", "scanned": 0, "matched": 0}

    scanned = 0
    pending: list[dict] = []

    try:
        # Newest first, and cap the work so a long backlog cannot stall the scheduler.
        for uid in reversed(uids[-int(config.get("sync.email_max_messages", 400)):]):
            try:
                # PEEK: never mark the message as read.
                typ, raw = conn.fetch(uid, "(BODY.PEEK[])")
                if typ != "OK" or not raw or not isinstance(raw[0], tuple):
                    continue
                msg = email.message_from_bytes(raw[0][1])
            except (imaplib.IMAP4.error, OSError, IndexError):
                continue

            scanned += 1
            msg_id = (msg.get("Message-ID") or f"uid-{uid.decode(errors='replace')}").strip()
            if db.one("SELECT 1 AS x FROM sync_seen WHERE source='email' AND external_id=?", (msg_id,)):
                continue

            subject = _decode(msg.get("Subject"))
            sender = _decode(msg.get("From"))
            body = _body_text(msg)
            kind = detect.classify_email(
                subject, body, sender,
                bulk=_is_bulk(msg),
                has_calendar_attachment=_has_calendar_attachment(msg),
            )
            invite = _calendar_invite(msg)
            if invite and invite["cancelled"] and db.one(
                "SELECT 1 AS x FROM interview WHERE source = 'email' AND external_id = ?", (invite["uid"],)
            ):
                # "Canceled event: ..." rarely reads like an interview, but it calls off one we hold.
                kind = "cancelled"

            try:
                received = parsedate_to_datetime(msg.get("Date"))
                received = (
                    received.astimezone().replace(tzinfo=None, microsecond=0)
                    if received.tzinfo else received.replace(microsecond=0)
                )
            except (TypeError, ValueError):
                received = db.now()

            if kind is None:
                db.execute(
                    """INSERT OR IGNORE INTO sync_seen
                         (source, external_id, kind, subject, sender, received_at, processed_at)
                       VALUES ('email',?,'none',?,?,?,?)""",
                    (msg_id, subject[:200], sender[:200], db.ts(received), db.ts(db.now())),
                )
                continue

            pending.append(
                {
                    "msg_id": msg_id,
                    "kind": kind,
                    "subject": subject,
                    "sender": sender,
                    "received": received,
                    "link": detect.meeting_link(body),
                    # In order of how much each can be trusted: the subject names the
                    # employer when a board writes; the domain is surest when the company
                    # writes directly; the From display name carries it when an ATS sends
                    # on the company's behalf; the body is last, its footer naming others.
                    "company": (
                        detect.company_from_text(subject)
                        or detect.company_from_address(sender)
                        or detect.company_from_sender_name(sender)
                        or detect.company_from_text(body[:400])
                    ),
                    "role": detect.role_from_text(subject) or detect.role_from_text(body[:400]),
                    # "...on 18th Sep-2026": the day is often the only time an invitation
                    # states. The hour is not guessed - the calendar feed or you fill it in.
                    "when": detect.interview_date(f"{subject}\n{body[:600]}"),
                    # An attached invitation knows the exact slot, better than any guess above.
                    "invite": invite,
                    "text": f"{subject} | from {sender} | {body[:220]}",
                }
            )
    finally:
        try:
            conn.close()
            conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    # Interview/assessment claims get a second opinion before they reach the funnel;
    # everything else (applications, rejections) is safe enough on rules alone.
    rejected: list[dict] = []
    if pending:
        candidates = [i for i in pending if i["kind"] in ("interview", "assessment")]
        if candidates:
            kept = detect.adjudicate_with_claude(candidates)
            kept_ids = {id(i) for i in kept}
            rejected = [i for i in candidates if id(i) not in kept_ids]
            pending = [
                i for i in pending
                if i["kind"] not in ("interview", "assessment") or id(i) in kept_ids
            ]
        detect.enrich_with_claude(pending)

    # Remember the rejects too, so the next sync does not re-examine or re-judge them.
    for item in rejected:
        db.execute(
            """INSERT OR IGNORE INTO sync_seen
                 (source, external_id, kind, subject, sender, received_at, processed_at)
               VALUES ('email',?,'not_relevant',?,?,?,?)""",
            (item["msg_id"], item["subject"][:200], item["sender"][:200],
             db.ts(item["received"]), db.ts(db.now())),
        )

    counts = {"application": 0, "interview": 0, "assessment": 0,
              "rejection": 0, "cancelled": 0}
    unnamed = 0
    # Oldest first, so an updated invitation lands after the original it moves.
    pending.sort(key=lambda i: i["received"])
    for item in pending:
        company = item["company"] or "Unknown company"
        kind = item["kind"]
        counts[kind] = counts.get(kind, 0) + 1

        if kind == "application" and not item["company"]:
            # A bulk "Thank you for applying!" that names no employer anywhere would enter
            # the funnel as one more "Unknown company" row, and the funnel is only useful
            # while every row names someone. Remember the message, skip the row.
            unnamed += 1
        elif kind == "application":
            pipeline.upsert_application(
                company=company, role=item["role"], source="email",
                status="applied", applied_at=db.ts(item["received"]),
                contact_at=db.ts(item["received"]),
            )
        elif kind == "rejection":
            pipeline.upsert_application(
                company=company, role=item["role"], source="email",
                status="rejected", contact_at=db.ts(item["received"]),
            )
        elif kind == "assessment":
            pipeline.upsert_interview(
                company=company, role=item["role"], kind="assessment",
                scheduled_at=item["received"], source="email",
                external_id=item["msg_id"], location=item["link"],
            )
        elif kind == "interview" and item["invite"]:
            invite = item["invite"]
            held = db.one(
                "SELECT id FROM interview WHERE source = 'email' AND external_id = ?", (invite["uid"],)
            )
            location = item["link"] or invite.get("location") or ""
            if held:
                # "Updated invitation": same event UID, new time. Moving it moves its prep story.
                pipeline.update_interview(held["id"], scheduled_at=invite["start"], location=location or None)
                if invite.get("end"):
                    db.execute("UPDATE interview SET ends_at = ? WHERE id = ?", (db.ts(invite["end"]), held["id"]))
            else:
                pipeline.upsert_interview(
                    company=company, role=item["role"], kind="interview",
                    scheduled_at=invite["start"], ends_at=invite.get("end"),
                    source="email", external_id=invite["uid"], location=location,
                )
        elif kind == "interview":
            # An email rarely states the real slot. When it names a day, put it on that day
            # at a placeholder hour so it reaches the board and gets a prep story; the
            # calendar feed corrects the time later, and so can you on the Epic page.
            when = item.get("when")
            hour = int(config.get("sync.default_interview_hour", 10))
            pipeline.upsert_interview(
                company=company, role=item["role"], kind="interview",
                scheduled_at=datetime.combine(when, time(hour=hour)) if when else None,
                source="email", external_id=item["msg_id"], location=item["link"],
            )
        elif kind == "cancelled" and item["invite"]:
            for row in db.query(
                "SELECT id FROM interview WHERE source = 'email' AND external_id = ?", (item["invite"]["uid"],)
            ):
                pipeline.update_interview(row["id"], status="cancelled")
        elif kind == "cancelled":
            # "Canceled: R1 Interview - ..." - close it out rather than leaving it pending.
            db.execute(
                """UPDATE interview SET status = 'cancelled'
                    WHERE company = ? AND status = 'scheduled'""",
                (company,),
            )

        db.execute(
            """INSERT OR IGNORE INTO sync_seen
                 (source, external_id, kind, subject, sender, received_at, company, processed_at)
               VALUES ('email',?,?,?,?,?,?,?)""",
            (item["msg_id"], kind, item["subject"][:200], item["sender"][:200],
             db.ts(item["received"]), company, db.ts(db.now())),
        )

    log.info(
        "Email sync [%s]: scanned %d, matched %d %s%s",
        user, scanned, len(pending), counts,
        f" ({unnamed} application(s) named no company - skipped)" if unnamed else "",
    )
    result = {"ok": True, "user": user, "scanned": scanned, "matched": len(pending), **counts}
    if unnamed:
        result["unnamed_applications"] = unnamed
    return result
