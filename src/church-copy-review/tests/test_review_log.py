"""The review log: every step recorded, in the review folder and locally, with no document text."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from copyreview import core  # noqa: E402

SECRET = "Our next gathering is Thursday, March 6, 2026 in the gym."


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    import docx

    monkeypatch.setenv("COPY_REVIEW_DATA", str(tmp_path / "local"))
    ws = tmp_path / "Comms Review"
    (ws / "Submissions").mkdir(parents=True)
    d = docx.Document()
    d.add_heading("Family Night", level=1)
    d.add_paragraph(SECRET)
    d.add_paragraph("Bring a friend at 6:30PM.")
    d.save(str(ws / "Submissions" / "Family night.docx"))
    return ws


def _table(path: Path) -> list[dict]:
    return list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines()))


def _review(ws):
    prep = core.prepare(str(ws / "Submissions" / "Family night.docx"), str(ws))
    return core.finish(prep["doc_id"], str(ws), sender="sam@example.org", sender_name="Sam", mode="submission",
                       submission_key="family-night",
                       classification={"title": "Family Night", "publication_type": "flyer", "channel": "print"})


def test_each_review_is_a_row_in_both_copies(folder, tmp_path):
    out = _review(folder)
    shared = folder / "Review" / "Review log.csv"
    local = next((tmp_path / "local" / "logs").rglob("Review log.csv"))
    for path in (shared, local):
        rows = _table(path)
        assert len(rows) == 1
        r = rows[0]
        assert r["file"] == "Family night.docx" and r["format"] == "docx" and int(r["words"]) > 5
        assert r["route"] == "sender feedback recommended" and r["sender_questions"] == "1"
        assert r["accuracy"] == "Needs work" and r["sender"] == "sam@example.org"
        assert r["engine_version"] and r["prepared_at"] and r["finished_at"]
    assert out["email_id"]


def test_activity_log_records_each_step_without_text(folder, tmp_path):
    out = _review(folder)
    # Emails are drafts a person sends; nothing here records one as sent.
    assert core.record_email_sent(out["email_id"], str(folder))["recorded"] is False
    shared = (folder / "Review" / ".copy-review" / "activity.jsonl").read_text(encoding="utf-8")
    local = next((tmp_path / "local" / "logs").rglob("activity.jsonl")).read_text(encoding="utf-8")
    for text in (shared, local):
        events = [json.loads(line)["event"] for line in text.splitlines()]
        assert events == ["prepared", "finished"]
        assert "March 6" not in text and "gathering" not in text  # details and counts only, never the copy
    prepared = json.loads(shared.splitlines()[0])
    assert prepared["format"] == "docx" and prepared["words"] > 5 and prepared["engine_findings"] >= 1
    row = _table(folder / "Review" / "Review log.csv")[0]
    assert row["email_sent_at"] == ""
    assert SECRET not in (folder / "Review" / "Review log.csv").read_text(encoding="utf-8-sig")


def test_change_list_fills_in_the_decisions(folder):
    prep = core.prepare(str(folder / "Submissions" / "Family night.docx"), str(folder))
    out = core.finish(prep["doc_id"], str(folder), mode="direct", title="Family Night")
    core.change_list(out["review_copy"], str(folder))
    row = _table(folder / "Review" / "Review log.csv")[0]
    assert row["change_list_at"] and row["accepted"] != "" and row["status"] == "approved"


def test_spreadsheet_open_in_excel_doesnt_stop_a_review(folder, tmp_path):
    (folder / "Review").mkdir(exist_ok=True)
    (folder / "Review" / "Review log.csv").mkdir()  # stands in for a file Excel has locked
    out = _review(folder)
    assert out["route"] == "submitter"
    local = next((tmp_path / "local" / "logs").rglob("Review log.csv"))
    assert len(_table(local)) == 1


def test_review_log_summary(folder):
    _review(folder)
    s = core.review_log(str(folder))
    assert s["rounds"] == 1 and s["back_to_sender"] == 1 and s["recent"][0]["title"] == "Family Night"
    assert s["written"]["shared"].endswith("Review log.csv")
