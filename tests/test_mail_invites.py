"""Interviews that arrive as calendar invitations in the inbox."""
from datetime import datetime
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from jobquest import db
from jobquest.sync import mailbox


def _invite(subject: str, start: str, end: str, method: str = "REQUEST", when: str = "Thu, 17 Sep 2026 12:02:33 +0000"):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = "Sam Example <sam@example.com>"
    msg["Date"] = when
    msg["Message-ID"] = f"<{subject}-{start}@test>"
    msg.set_content("Discussion with Globex Software")
    ics = (
        f"BEGIN:VCALENDAR\r\nMETHOD:{method}\r\nBEGIN:VTIMEZONE\r\nTZID:Asia/Kolkata\r\n"
        "BEGIN:STANDARD\r\nDTSTART:19700101T000000\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n"
        f"BEGIN:VEVENT\r\nDTSTART;TZID=Asia/Kolkata:{start}\r\nDTEND;TZID=Asia/Kolkata:{end}\r\n"
        "UID:5aum5tntqt52eosph46ger6t83@google.com\r\nSUMMARY:Discussion with Globex Software\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    msg.add_attachment(ics.encode(), maintype="text", subtype="calendar", filename="invite.ics")
    return msg


def test_invite_reads_exact_time_and_cancel():
    inv = mailbox._calendar_invite(_invite("x", "20260918T140000", "20260918T150000"))
    assert inv["uid"] == "5aum5tntqt52eosph46ger6t83@google.com"
    assert not inv["cancelled"]
    gone = mailbox._calendar_invite(_invite("x", "20260918T140000", "20260918T150000", method="CANCEL"))
    assert gone["cancelled"]


class _FakeImap:
    def __init__(self, messages):
        self.messages = messages

    def login(self, *a): pass
    def select(self, *a, **k): pass
    def search(self, *a): return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.messages)))]
    def fetch(self, uid, _):
        return "OK", [(b"", self.messages[int(uid) - 1].as_bytes())]
    def close(self): pass
    def logout(self): pass


def test_rescheduled_invite_moves_the_interview(fresh_db, monkeypatch):
    first = _invite("Invitation: Discussion with Globex Software", "20260918T140000", "20260918T150000")
    moved = _invite("Updated invitation: Discussion with Globex Software", "20260918T120000", "20260918T130000",
                    when="Thu, 17 Sep 2026 12:02:46 +0000")
    monkeypatch.setattr(mailbox.imaplib, "IMAP4_SSL", lambda *a: _FakeImap([first, moved]))
    monkeypatch.setattr(mailbox.detect, "adjudicate_with_claude", lambda items: items)
    monkeypatch.setattr(mailbox.detect, "enrich_with_claude", lambda items: items)

    mailbox._sync_account({"host": "h", "user": "u", "password": "p", "folder": "INBOX"}, 7)

    rows = db.query("SELECT * FROM interview")
    assert len(rows) == 1
    # The later "Updated invitation" wins: 12:00 India time, stored as laptop-local time.
    local = datetime(2026, 9, 18, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone().replace(tzinfo=None)
    assert rows[0]["company"] == "Globex Software"
    assert rows[0]["scheduled_at"] == db.ts(local)
