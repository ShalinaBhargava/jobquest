"""Prep guides: markdown files parsed into sections and flash cards."""
from jobquest import prep

GUIDE = """---
title: Acme — AI Engineer
company: Acme
kind: interview
order: 2
---
Before any section.
# Basics
Some **prose**.
## Q: What is RAG?
tags: rag, basics
Retrieval-augmented generation.
```python
# a comment, not a section
## Q: not a card either
```
### Afterwards
Back to prose.
## Q: Second?
Answer two.
"""


def test_sections_cards_and_code_fences():
    g = prep.parse(GUIDE, "acme")
    assert (g["title"], g["company"], g["order"], g["card_count"]) == ("Acme — AI Engineer", "Acme", 2, 2)
    assert [s["title"] for s in g["sections"]] == ["Overview", "Basics"]
    first = g["sections"][1]["blocks"][1]
    assert first["q"] == "What is RAG?" and first["tags"] == ["rag", "basics"]
    assert "## Q: not a card either" in first["answer"]  # fenced code is left alone
    assert g["sections"][1]["blocks"][2] == {"type": "md", "md": "### Afterwards\nBack to prose."}


def test_card_id_survives_rewording_the_answer():
    a = prep.parse(GUIDE, "acme")["sections"][1]["blocks"][1]["id"]
    b = prep.parse(GUIDE.replace("Retrieval-augmented generation.", "Something else."), "acme")["sections"][1]["blocks"][1]["id"]
    assert a == b


def test_marks_round_trip_through_the_api(fresh_db, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from jobquest import server

    folder = tmp_path / "prep"
    folder.mkdir()
    (folder / "acme.md").write_text(GUIDE, encoding="utf-8")
    (folder / "FORMAT.md").write_text("# not a guide", encoding="utf-8")
    monkeypatch.setattr(prep, "PREP_DIR", folder)

    with TestClient(server.app) as client:
        guides = client.get("/api/prep").json()["guides"]
        assert [g["slug"] for g in guides] == ["acme"]
        card = client.get("/api/prep/acme").json()["sections"][1]["blocks"][1]
        assert client.post(f"/api/prep/cards/{card['id']}", json={"state": "review"}).status_code == 200
        assert client.get("/api/prep").json()["guides"][0]["review"] == 1
        assert client.post(f"/api/prep/cards/{card['id']}", json={"state": "maybe"}).status_code == 400
        assert client.post(f"/api/prep/cards/{card['id']}", json={"state": None}).status_code == 200
        assert client.get("/api/prep/acme").json()["review"] == 0
        assert client.get("/api/prep/..%2Fsecrets").status_code == 404
        assert client.get("/prep/acme").status_code == 200


def _guide_with_interview(tmp_path, monkeypatch, days_away=1):
    from datetime import timedelta
    from jobquest import db, pipeline

    folder = tmp_path / "prep"
    folder.mkdir(exist_ok=True)
    (folder / "acme.md").write_text(GUIDE, encoding="utf-8")
    (folder / "bank.md").write_text("---\ntitle: Bank\nkind: bank\n---\n# S\n## Q: Why?\nBecause.\n", encoding="utf-8")
    monkeypatch.setattr(prep, "PREP_DIR", folder)
    iid, _ = pipeline.upsert_interview(
        company="Acme", scheduled_at=db.now() + timedelta(days=days_away), source="manual", external_id="x"
    )
    pipeline.create_prep_story(db.one("SELECT * FROM interview WHERE id = ?", (iid,)))
    return db.one("SELECT story_id FROM interview WHERE id = ?", (iid,))["story_id"]


def test_study_time_tops_up_one_worklog_a_day(fresh_db, monkeypatch, tmp_path):
    from jobquest import db

    story_id = _guide_with_interview(tmp_path, monkeypatch)
    assert prep.log_study("acme", 60)["logged"] is True
    assert prep.log_study("acme", 90)["minutes_today"] == 2.5
    rows = db.query("SELECT * FROM worklog WHERE story_id = ?", (story_id,))
    assert len(rows) == 1 and rows[0]["source"] == "auto"


def test_a_long_beat_is_capped_and_bank_time_goes_to_the_next_interview(fresh_db, monkeypatch, tmp_path):
    story_id = _guide_with_interview(tmp_path, monkeypatch)
    # A tab left open for hours must not turn into hours of "work".
    assert prep.log_study("acme", 60 * 60 * 8)["minutes_today"] == round(prep.MAX_BEAT_SECONDS / 60, 1)
    # A shared question bank has no interview of its own; its time belongs to the next one.
    assert prep.log_study("bank", 60)["story_id"] == story_id


def test_a_new_interview_gets_a_placeholder_guide_when_claude_is_unavailable(fresh_db, monkeypatch, tmp_path):
    from jobquest import db, llm

    story_id = _guide_with_interview(tmp_path, monkeypatch)          # Acme, with a guide already
    (tmp_path / "prep" / "acme.md").unlink()                          # ...remove it, so Acme is missing
    monkeypatch.setattr(llm, "available", lambda force=False: False)

    done = prep.draft_missing()
    assert [d["slug"] for d in done] == ["acme"] and done[0]["ok"] is False
    written = (tmp_path / "prep" / "acme.md").read_text(encoding="utf-8")
    assert "Placeholder" in written and prep.parse(written, "acme")["company"] == "Acme"
    alert = db.one("SELECT * FROM alert WHERE code = 'prep_guide:acme'")
    assert alert["level"] == "warn" and alert["story_id"] == story_id
    # Running again must not overwrite a guide that now exists.
    assert prep.draft_missing() == []


def test_a_thin_draft_is_rejected_rather_than_published(fresh_db, monkeypatch, tmp_path):
    from jobquest import llm

    _guide_with_interview(tmp_path, monkeypatch)
    (tmp_path / "prep" / "acme.md").unlink()
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "generate", lambda *a, **k: "---\ntitle: Acme\ncompany: Acme\n---\n# One\n## Q: Only card?\nYes.")
    monkeypatch.setattr(prep, "_resume_text", lambda: "RESUME")

    assert prep.draft_missing()[0]["ok"] is False
    assert "too thin" in (tmp_path / "prep" / "acme.md").read_text(encoding="utf-8")
