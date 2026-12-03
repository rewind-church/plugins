"""End-to-end runs on the rebuilt real samples: submit, resubmit, review copy,
reviewer decisions, change list."""
from __future__ import annotations

import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

import build_fixtures  # noqa: E402
from copyreview import core, review_copy  # noqa: E402

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
W15 = "http://schemas.microsoft.com/office/word/2012/wordml"


@pytest.fixture(autouse=True)
def local_data(tmp_path, monkeypatch):
    """Each test gets its own local working folder (the launcher's data folder on a real computer)."""
    monkeypatch.setenv("COPY_REVIEW_DATA", str(tmp_path / "local-data"))
    return tmp_path / "local-data"


@pytest.fixture()
def ws(tmp_path):
    files = build_fixtures.build(tmp_path / "fixtures")
    sub = tmp_path / "ws" / "Submissions"
    sub.mkdir(parents=True)
    for f in files.values():
        shutil.copy(f, sub / f.name)
    return tmp_path / "ws"


def rules_of(prep):
    return {f["rule_id"] for f in prep["engine_findings"]}


# ---------------------------------------------------------------- reviewer simulation helpers


def word_reply(path: Path, parent_marker: str, reply_text: str, author="Ann Reviewer"):
    """Make a Word-style threaded reply: paraIds on comments plus commentsExtended.xml."""
    import docx

    d = docx.Document(str(path))
    first_run = next(p.runs[0] for p in d.paragraphs if p.runs)
    d.add_comment([first_run], text=reply_text, author=author, initials="AR")
    d.save(str(path))
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    xml = parts["word/comments.xml"].decode()
    counter = iter(range(0x10000000, 0x20000000))
    xml = re.sub(r"<w:p(?=[ >])", lambda m: f'<w:p w14:paraId="{next(counter):08X}"', xml)
    if "xmlns:w14" not in xml:
        xml = xml.replace("<w:comments ", f'<w:comments xmlns:w14="{W14}" ', 1)
    parts["word/comments.xml"] = xml.encode()
    comments = re.findall(r'<w:comment [^>]*w:author="([^"]*)"[^>]*>(.*?)</w:comment>', xml, re.S)
    entries, parent_pid = [], None
    for author_, body in comments:
        pid = re.findall(r'w14:paraId="([0-9A-F]{8})"', body)[-1]
        text = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", body))
        if parent_marker in text and author_ == review_copy.AUTHOR:
            parent_pid = pid
        entries.append((pid, text))
    ext = [f'<w15:commentEx w15:paraId="{pid}"' + (f' w15:paraIdParent="{parent_pid}"' if text == reply_text else "") + "/>"
           for pid, text in entries]
    parts["word/commentsExtended.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w15:commentsEx xmlns:w15="{W15}">' + "".join(ext) + "</w15:commentsEx>"
    ).encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in parts.items():
            z.writestr(n, b)


def word_edit(path: Path, old: str, new: str):
    import docx

    d = docx.Document(str(path))
    for p in d.paragraphs:
        for r in p.runs:
            if old in r.text:
                r.text = r.text.replace(old, new)
    d.save(str(path))


def word_add_comment(path: Path, anchor: str, text: str):
    import docx

    from copyreview.review_copy import _isolate

    d = docx.Document(str(path))
    for p in d.paragraphs:
        joined = "".join(r.text for r in p.runs)
        i = joined.find(anchor)
        if i >= 0:
            d.add_comment(_isolate(p, i, i + len(anchor)), text=text, author="Ann Reviewer", initials="AR")
            break
    d.save(str(path))


# ---------------------------------------------------------------- tests


def test_pending_lists_new_files(ws):
    p = core.pending(str(ws))
    assert len(p["pending"]) == 4
    assert all(x["next_round"] == 1 for x in p["pending"])


def _add_wrong_weekday(path: Path) -> Path:
    """A question only the sender can answer: March 6, 2026 is a Friday."""
    import docx

    d = docx.Document(str(path))
    d.add_paragraph("Our next gathering is Thursday, March 6, 2026.")
    d.save(str(path))
    return path


def test_submit_resubmit_review_and_change_list(ws):
    sub = ws / "Submissions"
    pristine = ws.parent / "letter.docx"
    shutil.copy(sub / "Rekindle invitation letter.docx", pristine)
    # Round 1: the wrong weekday is a question only the sender can answer, so it goes back to them.
    # The misspelling is a style fix the comms team makes; the email doesn't ask the sender to fix it.
    prep = core.prepare(str(_add_wrong_weekday(sub / "Rekindle invitation letter.docx")), str(ws))
    calss = next(f["n"] for f in prep["engine_findings"] if f["quote"] == "calss")
    out = core.finish(prep["doc_id"], str(ws), fixes={str(calss): "class"}, mode="submission",
                      submission_key="rekindle-invitation-letter",
                      sender="leader@maplegrovechurch.com", sender_name="Dana Smith")
    assert out["route"] == "submitter" and out["round"] == 1
    body = out["email"]["body"]
    assert "is a Friday" in body and "calss" not in body
    assert "take care of any small style fixes" in body
    assert out["email"]["subject"].startswith("Got it:") and out["email_id"]
    assert core.pending(str(ws))["pending"].__len__() == 3

    # Round 2: the fixed file comes back; no blockers left, so it goes to review.
    fixed = sub / "Rekindle invitation letter v2.docx"
    shutil.copy(pristine, fixed)
    word_edit(fixed, "calss", "class")
    nxt = next(x for x in core.pending(str(ws))["pending"] if x["file_path"].endswith("v2.docx"))
    assert nxt["suggested_key"] == "rekindle-invitation-letter" and nxt["next_round"] == 2
    prep2 = core.prepare(nxt["file_path"], str(ws))
    assert "SPL-1" not in rules_of(prep2)
    out2 = core.finish(prep2["doc_id"], str(ws), submission_key=nxt["suggested_key"], mode="submission",
                       model_findings=[{"rule_id": "MIN-1", "segment_id": 0, "quote": "Family Care Ministry",
                                        "fix": "Family Care ministry", "message": "Lowercase “ministry” after a ministry's name."}],
                       sender="leader@maplegrovechurch.com")
    assert out2["route"] == "review" and out2["round"] == 2
    copy = Path(out2["review_copy"])
    assert copy.exists()
    with zipfile.ZipFile(copy) as z:
        n_comments = z.read("word/comments.xml").decode().count("<w:comment ")
    assert n_comments == len(out2["findings"]) + 1  # plus the scorecard note

    # Reviewer: overrules the missing-year note, fixes the ministry wording, adds a miss.
    dat = next(f for f in out2["findings"] if f["rule_id"] == "DAT-1")
    word_edit(copy, "Family Care Ministry", "Family Care ministry")
    word_add_comment(copy, "simply", "Cut “simply”; it's used twice.")
    word_reply(copy, f"[{dat['id']} ", "No, the year is on the envelope.")
    ask = core.change_list(str(copy), str(ws))  # not a bare "no", so Claude is asked what it means
    assert ask["status"] == "needs_classification" and len(ask["replies"]) == 1
    assert not list(Path(ws / "Review").glob("* - change list.docx"))  # nothing written yet
    cl = core.change_list(str(copy), str(ws), reply_verdicts={ask["replies"][0]["reply_id"]: "overrule"})
    assert cl["decisions"]["overruled"] == 1
    assert cl["decisions"]["accepted_fixed"] >= 1
    assert cl["reviewer_added"] == 1
    assert Path(cl["change_list_file"]).exists()
    assert "July 6" not in cl["change_list"]
    assert "simply" in cl["change_list"]
    drafts = list(Path(cl["draft_cases_folder"]).glob("*.yaml"))
    assert len(drafts) == 2  # one overrule, one miss
    stats = core.rule_stats(str(ws))
    dat_row = next(r for r in stats["rules"] if r["rule_id"] == "DAT-1")
    assert dat_row["overruled"] >= 1


def test_pdf_review_copy_and_decisions(ws):
    import pymupdf

    sub = ws / "Submissions"
    prep = core.prepare(str(sub / "Booklet page 7.pdf"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct", title="Booklet page 7")
    assert out["route"] == "review" and out["email"] is None
    copy = Path(out["review_copy"])
    doc = pymupdf.open(str(copy))
    ours = [a for p in doc for a in p.annots() if a.info.get("title") == review_copy.AUTHOR]
    assert len(ours) == len(out["findings"]) + 1  # plus the scorecard note
    assert any((a.info.get("content") or "").startswith("Scorecard.") for a in ours)
    # reviewer replies "no" to the SCR-9 note and adds a sticky note of their own
    scr9 = next(f for f in out["findings"] if f["rule_id"] == "SCR-9")
    page = doc[0]
    target = next(a for a in page.annots() if f"[{scr9['id']} " in (a.info.get("content") or ""))
    reply = page.add_text_annot(target.rect.tl, "No, keep the capital here.")
    reply.set_info(title="Ann Reviewer", content="No, keep the capital here.")
    reply.set_irt_xref(target.xref)
    reply.update()
    note = page.add_text_annot(pymupdf.Point(300, 60), "Add a question mark to the title.")
    note.set_info(title="Ann Reviewer", content="Add a question mark to the title.")
    note.update()
    doc.saveIncr()
    doc.close()
    ask = core.change_list(str(copy), str(ws))
    assert ask["status"] == "needs_classification"
    cl = core.change_list(str(copy), str(ws), reply_verdicts={r["reply_id"]: "overrule" for r in ask["replies"]})
    assert cl["decisions"]["overruled"] == 1
    assert cl["reviewer_added"] == 1
    assert "question mark" in cl["change_list"]
    assert "Roamns" in cl["change_list"]


def test_conflicting_instructions_are_flagged():
    f = lambda i, fix: {"id": f"RP-{i}", "rule_id": "SPL-2", "quote": "God sent Jesus to restore what was broken.",
                        "fix": fix, "message": "x", "page": 7, "section": "A SAVIOR WAS BORN", "segment_id": 1}
    cl = review_copy.build_change_list(
        [f(1, "God sent Jesus to restore what was broken (Luke 2:11)."), f(2, "God sent Jesus to restore what was broken.!")],
        {}, [])
    assert len(cl["conflicts"]) == 1


def _resaved(src: Path, dest: Path) -> Path:
    """The same content as a new file (different bytes), like a sender's next version."""
    import pymupdf

    doc = pymupdf.open(str(src))
    doc.set_metadata({**doc.metadata, "subject": "v2"})
    doc.save(str(dest))
    return dest


def test_max_rounds_sends_to_review(ws):
    sub = ws / "Submissions"
    files = [sub / "Harbor card back.pdf", _resaved(sub / "Harbor card back.pdf", sub / "Harbor card back v2.pdf")]
    for f in files:
        prep = core.prepare(str(f), str(ws))
        out = core.finish(prep["doc_id"], str(ws), submission_key="harbor")
    assert out["round"] == 2 and out["route"] == "review"


def test_instagram_urls(ws, tmp_path):
    import docx

    d = docx.Document()
    d.add_paragraph("Sign up for camp at maplegrovechurch.com/camp today.")
    p = ws / "Submissions" / "camp post.docx"
    d.save(str(p))
    prep = core.prepare(str(p), str(ws))
    out = core.finish(prep["doc_id"], str(ws), classification={"channel": "instagram"}, mode="direct")
    assert any(f["rule_id"] == "URL-3" for f in out["findings"])


def test_model_findings_with_invented_quotes_are_dropped(ws):
    prep = core.prepare(str(ws / "Submissions" / "Rekindle flyer.pdf"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct", model_findings=[
        {"rule_id": "LOC-1", "segment_id": 4, "quote": "Building C ~ Room K-1", "fix": "Building C, Room K-1", "message": "x"},
        {"rule_id": "LOC-1", "segment_id": 4, "quote": "Building Q, Room 99", "fix": "x", "message": "x"},
        {"rule_id": "NOT-A-RULE", "segment_id": 4, "quote": "Building C", "fix": "x", "message": "x"},
    ])
    assert out["counts"]["dropped_model_findings"] == 2
    loc = [f for f in out["findings"] if f["rule_id"] == "LOC-1"]
    assert len(loc) == 1 and loc[0]["audience"] == "reviewer"


# ---------------------------------------------------------------- regressions from the independent review


def _auto(text):
    from copyreview import checks
    from copyreview.parse import _segment

    return checks.run_auto({"segments": [_segment(0, text, "T", "body")], "fonts": [], "hyphen_breaks": []})


@pytest.mark.parametrize("text", [
    "The kickoff is 7:00pm. Lunch is 12:30pm.", "Youth 6:30pm in the gym.", "Games 4:30 to 6:00 on Friday.",
    "Easter 9:00am and 11:00am services.", "Doors at 6:30, dinner at 7:15.",
])
def test_clock_times_are_not_bible_references(text):
    assert not [f for f in _auto(text) if f["rule_id"].startswith("SCR")]


@pytest.mark.parametrize("text,fix", [
    ("Brunch is 9-12pm.", "9:00am - 12:00pm"), ("Lunch is 11:30-1pm.", "11:30am - 1:00pm"),
    ("Open 10-2pm daily.", "10:00am - 2:00pm"), ("Youth is 8-9pm.", "8:00pm - 9:00pm"), ("Lunch 12-1pm.", "12:00pm - 1:00pm"),
])
def test_time_range_fix_keeps_the_time(text, fix):
    assert fix in [f["fix"] for f in _auto(text) if f["rule_id"] == "TIM-2"]


@pytest.mark.parametrize("text", ["We had fun in the sun. Then we left.", "The disciples sat. Jesus spoke.",
                                  "We will march 5 miles together."])
def test_ordinary_words_are_not_dates(text):
    assert not [f for f in _auto(text) if f["rule_id"] == "DAT-1"]


def test_email_domain_is_not_also_a_url_finding():
    rules = [f["rule_id"] for f in _auto("Email Care@MapleGroveChurch.org with questions.")]
    assert "EML-1" in rules and "URL-1" not in rules


def test_verse_list_survives_the_dash_fix():
    assert "John 3:16–18, 20" in [f["fix"] for f in _auto("Read John 3:16-18, 20 tonight.") if f["rule_id"] == "SCR-8"]


@pytest.mark.parametrize("text", ["Approx. 30 people came to the dinner last week.",
                                  "2026 Women's Retreat registration is open now."])
def test_number_start_exceptions(text):
    assert not [f for f in _auto(text) if f["rule_id"] == "NUM-2"]


def test_comment_lands_on_a_linked_url(ws):
    import docx
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    d = docx.Document()
    d.add_paragraph("Fall Kickoff")
    p = d.add_paragraph()
    link = OxmlElement("w:hyperlink")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "https://MapleGroveChurch.com/kids"
    r.append(t)
    link.append(r)
    p._p.append(link)
    f = ws / "Submissions" / "kickoff.docx"
    d.save(str(f))
    prep = core.prepare(str(f), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct")
    url = next(x for x in out["findings"] if x["rule_id"] == "URL-1")
    cl = core.change_list(out["review_copy"], str(ws))
    assert cl["decisions"]["accepted_fixed"] == 0, "an untouched finding was marked fixed"
    assert "MapleGroveChurch.com" in cl["change_list"]


def test_change_list_reruns_do_not_double_count(ws):
    prep = core.prepare(str(ws / "Submissions" / "Rekindle flyer.pdf"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct")
    for _ in range(3):
        core.change_list(out["review_copy"], str(ws))
    row = next(r for r in core.rule_stats(str(ws))["rules"] if r["rule_id"] == "TIM-1")
    assert (row["accepted"], row["unreviewed"]) == (0, 1)  # untouched notes count once, and only as unreviewed


def test_reused_name_after_approval_starts_a_new_submission(ws):
    sub = ws / "Submissions"
    prep = core.prepare(str(sub / "Rekindle flyer.pdf"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct")
    core.change_list(out["review_copy"], str(ws))
    later = sub / "Rekindle flyer (1).pdf"
    later.write_bytes((sub / "Booklet page 7.pdf").read_bytes())
    nxt = next(x for x in core.pending(str(ws))["pending"] if x["file_path"].endswith("(1).pdf"))
    assert nxt["next_round"] == 1 and nxt["suggested_key"] != out["submission_key"]


def test_thread_ids_become_safe_keys(ws):
    prep = core.prepare(str(ws / "Submissions" / "Harbor card back.pdf"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), submission_key="mail-AAQkADAw/ZTg4+ZjEz=" + "x" * 150)
    assert "/" not in out["submission_key"] and len(out["submission_key"]) <= 49


def test_null_fixes_are_accepted(ws):
    prep = core.prepare(str(ws / "Submissions" / "Harbor card back.pdf"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), fixes={"0": None}, mode="direct")
    assert out["route"] == "review"


# ---------------------------------------------------------------- full coverage: rubric, voice, design, accuracy


def test_every_rule_sits_in_exactly_one_rubric_dimension():
    from copyreview import config

    placed = [r for d in config.rubric()["dimensions"] for r in d["rules"]]
    assert sorted(placed) == sorted(config.rules()), set(placed) ^ set(config.rules())


def test_vision_rules_only_with_page_images(ws):
    import docx

    pdf = core.prepare(str(ws / "Submissions" / "Booklet page 7.pdf"), str(ws))
    assert pdf["page_images"] and Path(pdf["page_images"][0]).exists()
    assert {"GFX-2", "GFX-4", "GFX-5", "GFX-6"} <= {r["rule_id"] for r in pdf["model_rules"]}
    word = core.prepare(str(ws / "Submissions" / "Rekindle invitation letter.docx"), str(ws))
    assert not word["page_images"]
    assert not {"GFX-2", "GFX-4", "GFX-5", "GFX-6"} & {r["rule_id"] for r in word["model_rules"]}
    assert {"AIS-2", "VOI-1", "VOI-5", "CON-1", "GRM-5"} <= {r["rule_id"] for r in word["model_rules"]}


def test_reference_split_across_lines(ws, tmp_path):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_text((20, 40), "Eternal life starts today (Ephesians")
    page.insert_text((20, 54), "1:13\u201314; Galatians 2:20).")
    p = ws / "Submissions" / "split.pdf"
    doc.save(str(p))
    prep = core.prepare(str(p), str(ws))
    assert "GFX-3" in rules_of(prep)


def test_alt_text_on_word_images(ws, tmp_path):
    import docx
    import pymupdf

    img = tmp_path / "dot.png"
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.set_rect(pix.irect, (239, 63, 63))
    pix.save(str(img))
    d = docx.Document()
    d.add_paragraph("Fall Fest is Saturday, October 10, 2026.")
    d.add_picture(str(img))
    p = ws / "Submissions" / "fall fest.docx"
    d.save(str(p))
    assert "ACC-1" in rules_of(core.prepare(str(p), str(ws)))


def test_broken_links(ws, monkeypatch):
    import docx

    from copyreview import public_links

    answers = {"https://maplegrovechurch.com/old-page": {"status": "broken", "http_status": 404, "reason": "not_found"},
               # a name that doesn't resolve isn't proof of a typo: it's left for a person to check
               "https://maplegrovechruch.com/kids": {"status": "inconclusive", "reason": "name_unresolved"}}
    monkeypatch.setattr(public_links, "probe", lambda url, deadline: answers.get(
        url, {"status": "reachable", "http_status": 200, "final_url": url}))
    d = docx.Document()
    d.add_paragraph("Register at maplegrovechurch.com/camp today. See maplegrovechurch.com/old-page for photos.")
    d.add_paragraph("Kids info lives at maplegrovechruch.com/kids now.")
    p = ws / "Submissions" / "links.docx"
    d.save(str(p))
    prep = core.prepare(str(p), str(ws))
    found = [f for f in prep["engine_findings"] if f["rule_id"] == "LNK-2"]
    assert {f["quote"] for f in found} == {"maplegrovechurch.com/old-page"}
    assert prep["link_verification"]["status"] == "manual_review_required"
    # offline: no link findings at all rather than false alarms, and a person is asked to check
    monkeypatch.setattr(public_links, "probe", lambda url, deadline: {"status": "inconclusive", "reason": "deadline"})
    prep = core.prepare(str(p), str(ws))
    assert not [f for f in prep["engine_findings"] if f["rule_id"] == "LNK-2"]
    assert prep["link_verification"]["status"] == "manual_review_required"


def test_weekday_without_year_checks_this_year_and_next():
    import datetime as dt

    from copyreview import checks
    from copyreview.parse import _segment

    seg = _segment(0, "Meeting Monday, May 18 at 6:30pm.", "T", "body")
    assert not checks.check_weekday(seg, today=dt.date(2026, 12, 2))  # May 18, 2026 is a Monday
    seg2 = _segment(0, "Meeting Sunday, May 18 at 6:30pm.", "T", "body")
    hit = checks.check_weekday(seg2, today=dt.date(2026, 12, 2))
    assert hit and hit[0]["severity"] == "major"


def test_related_pieces_feed_the_consistency_check(ws):
    sub = ws / "Submissions"
    first = core.prepare(str(sub / "Rekindle invitation letter.docx"), str(ws))
    core.finish(first["doc_id"], str(ws), mode="direct", classification={"title": "re|kindle letter", "ministry": "Family Care"})
    second = core.prepare(str(sub / "Rekindle flyer.pdf"), str(ws))
    rel = second["related_pieces"]
    assert rel and rel[0]["title"] == "re|kindle letter"
    assert any("July 6" in d for d in rel[0]["facts"]["dates"])
    assert any("Building C" in p for p in rel[0]["facts"]["places"])


# ---------------------------------------------------------------- regressions from the second review


def _vale(text):
    from copyreview import checks
    from copyreview.parse import _segment

    return checks.run_vale([_segment(0, text, "T", "body")])


@pytest.mark.parametrize("text,flagged", [
    ("It was that that kind of love.", False), ("We had had enough.", False),
    ("Holy, holy, holy is the Lord.", False), ("The the doors open at six.", True),
])
def test_doubled_words(text, flagged):
    assert any(f["rule_id"] == "SPL-3" for f in _vale(text)) == flagged


@pytest.mark.parametrize("text", ["We’re so excited to announce Fall Fest.", "We're so excited to announce Fall Fest.",
                                  "Join us as we embark on a transformative journey of faith."])
def test_stock_phrases_with_any_apostrophe(text):
    assert any(f["rule_id"] == "AIS-1" for f in _vale(text))


def test_links_are_checked_as_written(ws, monkeypatch):
    import docx

    from copyreview import public_links

    asked = []
    monkeypatch.setattr(public_links, "probe", lambda url, deadline: asked.append(url) or
                        {"status": "reachable", "http_status": 200, "final_url": url})
    d = docx.Document()
    d.add_paragraph("Sign up at maplegrovechurch.com/Camp-Signup before May.")
    p = ws / "Submissions" / "camp.docx"
    d.save(str(p))
    core.prepare(str(p), str(ws))
    assert "https://maplegrovechurch.com/Camp-Signup" in asked  # paths can be case-sensitive


def test_resubmission_is_not_compared_with_itself(ws):
    sub = ws / "Submissions"
    first = core.prepare(str(sub / "Rekindle invitation letter.docx"), str(ws))
    core.finish(first["doc_id"], str(ws), mode="direct", classification={"title": "re|kindle letter"})
    again = core.prepare(str(sub / "Rekindle invitation letter.docx"), str(ws))
    assert not [r for r in again["related_pieces"] if r["title"] == "re|kindle letter"]


def test_reply_to_the_scorecard_is_a_miss(ws):
    sub = ws / "Submissions"
    prep = core.prepare(str(sub / "Rekindle invitation letter.docx"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct", title="Letter")
    copy = Path(out["review_copy"])
    word_reply(copy, "Scorecard.", "Voice is too formal for this crowd.")
    cl = core.change_list(str(copy), str(ws))
    assert cl["reviewer_added"] == 1 and "too formal" in cl["change_list"]


def test_reply_to_the_pdf_scorecard_is_a_miss(ws):
    import pymupdf

    prep = core.prepare(str(ws / "Submissions" / "Booklet page 7.pdf"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct", title="Booklet page 7")
    copy = Path(out["review_copy"])
    doc = pymupdf.open(str(copy))
    page = doc[0]
    card = next(a for a in page.annots() if (a.info.get("content") or "").startswith("Scorecard."))
    reply = page.add_text_annot(card.rect.tl, "Design needs a bigger title.")
    reply.set_info(title="Ann Reviewer", content="Design needs a bigger title.")
    reply.set_irt_xref(card.xref)
    reply.update()
    doc.saveIncr()
    doc.close()
    cl = core.change_list(str(copy), str(ws))
    assert cl["reviewer_added"] == 1 and "bigger title" in cl["change_list"]


def test_image_submission_is_its_own_page_image(ws):
    import pymupdf

    pdf = pymupdf.open(str(ws / "Submissions" / "Harbor card back.pdf"))
    img = ws / "Submissions" / "harbor card.png"
    pdf[0].get_pixmap(dpi=60).save(str(img))
    prep = core.prepare(str(img), str(ws), transcription="\n\n".join(build_fixtures.HARBOR_BACK))
    assert prep["page_images"] == [str(img)]
    assert {"GFX-4", "GFX-5"} <= {r["rule_id"] for r in prep["model_rules"]}


def test_pdf_page_images_are_small_jpegs(ws):
    prep = core.prepare(str(ws / "Submissions" / "Booklet page 7.pdf"), str(ws))
    p = Path(prep["page_images"][0])
    assert p.suffix == ".jpg" and p.stat().st_size < 1_500_000


def _docx_with_picture(tmp_path, ws, name, mutate=None):
    import docx
    import pymupdf

    img = tmp_path / "dot.png"
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.set_rect(pix.irect, (239, 63, 63))
    pix.save(str(img))
    d = docx.Document()
    d.add_paragraph("Fall Fest is Saturday, October 10, 2026.")
    d.add_picture(str(img))
    p = ws / "Submissions" / name
    d.save(str(p))
    if mutate:
        with zipfile.ZipFile(p) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        parts["word/document.xml"] = mutate(parts["word/document.xml"].decode()).encode()
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            for n, b in parts.items():
                z.writestr(n, b)
    return p


def test_alt_text_skips_text_boxes_and_decorative_pictures(ws, tmp_path):
    shape = _docx_with_picture(tmp_path, ws, "shape.docx", lambda x: x.replace(
        'graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"',
        'graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"', 1))
    assert "ACC-1" not in rules_of(core.prepare(str(shape), str(ws)))
    deco = _docx_with_picture(tmp_path, ws, "deco.docx", lambda x: re.sub(
        r"(<wp:docPr [^>]*?)/>",
        r'\1><a:extLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        r'<a:ext uri="{C183D7F6-B498-43B3-948B-1728B52AA6E4}">'
        r'<adec:decorative xmlns:adec="http://schemas.microsoft.com/office/drawing/2017/decorative" val="1"/>'
        r"</a:ext></a:extLst></wp:docPr>", x, count=1))
    assert "ACC-1" not in rules_of(core.prepare(str(deco), str(ws)))
    plain = _docx_with_picture(tmp_path, ws, "plain.docx")
    assert "ACC-1" in rules_of(core.prepare(str(plain), str(ws)))


@pytest.mark.parametrize("text", [
    "Questions? Talk to Pastor TJ after service.", "Text HOPE to 55555 to give.",
    "RSVP by Friday. FREE childcare for ages 0–5.", "Register for VBS today.",
    "Join us for re|kindle at Maple Grove.",
])
def test_acronym_check_ignores_names_and_emphasis(text):
    from copyreview import checks
    from copyreview.parse import _segment

    assert not checks.check_acronyms([_segment(0, text, "T", "body")])


def test_acronym_check_still_catches_insider_letters():
    from copyreview import checks
    from copyreview.parse import _segment

    hits = checks.check_acronyms([_segment(0, "Meet in the MPR before LG starts.", "T", "body")])
    assert {h["quote"] for h in hits} == {"MPR", "LG"}


def test_long_sentence_check_skips_addresses_and_lists():
    from copyreview import checks
    from copyreview.parse import _segment

    address = ("Maple Grove Church 1234 East Main Street Building C Room K-1 Springfield Illinois 62701 "
               "Office hours Monday through Thursday 9am to 4pm call 555-555-0100 or email info@maplegrovechurch.com")
    assert not checks.check_long_sentences(_segment(0, address, "T", "body"))
    long = ("We are so glad you came to church with us today and we hope that you will stay for coffee and "
            "talk with someone from the welcome team who would love to help you find a small group that fits.")
    assert checks.check_long_sentences(_segment(0, long, "T", "body"))


def test_impossible_date_says_so():
    import datetime as dt

    from copyreview import checks
    from copyreview.parse import _segment

    hit = checks.check_weekday(_segment(0, "Join us Saturday, February 29, 2027.", "T", "body"), today=dt.date(2026, 12, 2))
    assert hit and "isn't a real date" in hit[0]["message"]


def test_photos_do_not_count_as_off_brand_color(ws, tmp_path):
    import pymupdf

    from copyreview import checks, parse

    photo = tmp_path / "sky.png"
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 300), False)
    pix.set_rect(pix.irect, (40, 90, 200))
    pix.save(str(photo))
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=500)
    page.insert_image(pymupdf.Rect(0, 0, 400, 300), filename=str(photo))
    page.insert_text((20, 360), "Baptism Sunday is June 7, 2026.", fontsize=14)
    p = ws / "Submissions" / "photo.pdf"
    doc.save(str(p))
    assert not checks.check_colors(p, parse.parse(p))


def test_scorecard_majors_count_only_proven_rules():
    from copyreview import gate

    reviewer_majors = [{"rule_id": "VOI-4", "severity": "major", "audience": "reviewer"}] * 4
    sc = {s["dimension"]: s for s in gate.scorecard(reviewer_majors)}
    assert sc["Voice"]["rating"] == "Light touch"


def test_rating_labels_are_normalized_and_bad_ones_warned(ws):
    prep = core.prepare(str(ws / "Submissions" / "Rekindle invitation letter.docx"), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct",
                      rubric_ratings={"voice": {"rating": "Needs work", "note": "Stiff."},
                                      "house style": {"rating": "ready"}, "design": {"rating": "great"}})
    sc = {s["dimension"]: s for s in out["scorecard"]}
    assert sc["Voice"]["rating"] == "Needs work"
    assert len(out["warnings"]) == 2


# ---------------------------------------------------------------- regressions from the expert review


def _letter(ws):
    return ws / "Submissions" / "Rekindle invitation letter.docx"


def test_claude_cannot_block_or_use_rules_it_was_not_given(ws):
    from copyreview import gate

    prep = core.prepare(str(_letter(ws)), str(ws))
    handed = {r["rule_id"] for r in prep["model_rules"]}
    assert "SPL-1" not in handed and "GRM-5" in handed
    seg = prep["segments"][0]
    word = seg["text"].split()[0]
    out = core.finish(prep["doc_id"], str(ws), mode="direct", model_findings=[
        {"rule_id": "SPL-1", "segment_id": seg["id"], "quote": word, "fix": "x", "message": "m", "severity": "blocker"},
        {"rule_id": "GRM-5", "segment_id": seg["id"], "quote": word, "fix": None, "message": "m", "severity": "blocker"},
    ])
    assert out["counts"]["dropped_model_findings"] == 1  # SPL-1 wasn't Claude's to check
    grm = [f for f in out["findings"] if f["rule_id"] == "GRM-5"]
    assert grm and grm[0]["severity"] == "major"  # never a blocker, whatever it says


def test_sender_email_never_carries_claudes_own_words(ws):
    import json

    store_dir = ws / "Review" / ".copy-review"
    store_dir.mkdir(parents=True, exist_ok=True)
    (store_dir / "stats.json").write_text(json.dumps({"GRM-5": {"accepted": 20, "overruled": 0}}))  # proven
    prep = core.prepare(str(_letter(ws)), str(ws))
    seg = prep["segments"][1]
    quote = " ".join(seg["text"].split()[:3])
    out = core.finish(prep["doc_id"], str(ws), sender="a@maplegrovechurch.com", asked_for_review=True,
                      mode="submission", submission_key="letter",
                      model_findings=[{"rule_id": "GRM-5", "segment_id": seg["id"], "quote": quote,
                                       "fix": "see www.example-phish.com", "message": "Click http://example-phish.com"}])
    body = out["email"]["body"]
    assert "phish" not in body
    assert "Other grammar errors" in body  # the rule's own title stands in


def test_finishing_twice_changes_nothing(ws):
    prep = core.prepare(str(_letter(ws)), str(ws))
    args = dict(sender="leader@maplegrovechurch.com", sender_name="Dana Smith", mode="submission",
                submission_key="letter")
    first = core.finish(prep["doc_id"], str(ws), **args)
    again = core.finish(prep["doc_id"], str(ws), **args)
    assert again["already_finished"] and again["round"] == first["round"] == 1
    assert again["email"] is None  # replaying a review never replays a mail action
    # The old "record it as sent" call can't tell a draft from a sent email, so it never claims either.
    assert core.record_email_sent(first["email_id"], str(ws))["status"] == "awaiting_confirmation"
    third = core.finish(prep["doc_id"], str(ws), **args)
    assert third["email"] is None and "already finished" in third["note"]
    log = json.loads((ws / "Review" / ".copy-review" / "log.json").read_text())
    sub = log["submissions"][first["submission_key"]]
    assert len(sub["rounds"]) == 1 and sub["title"] and sub["sender"] == "leader@maplegrovechurch.com"


def test_send_it_on_after_a_finished_round_is_a_new_round(ws):
    _add_wrong_weekday(_letter(ws))
    prep = core.prepare(str(_letter(ws)), str(ws))
    first = core.finish(prep["doc_id"], str(ws), submission_key="mail-abc", sender="a@maplegrovechurch.com",
                        mode="submission")
    assert first["route"] == "submitter"
    prep = core.prepare(str(_letter(ws)), str(ws))
    on = core.finish(prep["doc_id"], str(ws), submission_key="mail-abc", sender="a@maplegrovechurch.com",
                     asked_for_review=True, mode="submission")
    assert on["round"] == 2 and on["route"] == "review" and not on.get("already_finished")


def test_full_text_and_pages_stay_off_onedrive(ws, local_data):
    prep = core.prepare(str(ws / "Submissions" / "Booklet page 7.pdf"), str(ws))
    shared = ws / "Review" / ".copy-review"
    assert not (shared / "docs").exists() and not (shared / "pages").exists()
    assert all(str(local_data) in p for p in prep["page_images"])
    assert list(local_data.rglob(f"{prep['doc_id']}.json"))
    out = core.finish(prep["doc_id"], str(ws), mode="direct")
    assert not list(local_data.rglob(f"{prep['doc_id']}*"))  # working copies are gone
    saved = json.loads((shared / "findings" / f"{out['submission_key']}-r1.json").read_text())
    assert "parsed" not in saved and "segments" not in json.dumps(saved)


def test_old_shared_copies_are_removed(ws):
    old = ws / "Review" / ".copy-review" / "docs"
    old.mkdir(parents=True)
    (old / "x.json").write_text("{}")
    core.pending(str(ws))
    assert not old.exists()


def test_locked_file_is_a_plain_retry(ws, monkeypatch):
    import server
    from copyreview import review_copy as rc

    prep = core.prepare(str(ws / "Submissions" / "Booklet page 7.pdf"), str(ws))

    def locked(*a, **k):
        raise PermissionError(13, "Permission denied", str(ws / "Review" / "Booklet page 7 - review r1.pdf"))

    monkeypatch.setattr(rc, "write_review_copy", locked)
    res = server.review_finish(prep["doc_id"], str(ws), mode="direct")
    assert res["status"] == "retry" and "Booklet page 7 - review r1.pdf" in res["error"]
    assert not json.loads((ws / "Review" / ".copy-review" / "log.json").read_text()
                          if (ws / "Review" / ".copy-review" / "log.json").exists() else "{}").get("submissions")
    monkeypatch.undo()
    monkeypatch.setenv("COPY_REVIEW_DATA", str(ws.parent / "local-data"))
    ok = server.review_finish(prep["doc_id"], str(ws), mode="direct")
    assert ok["route"] == "review" and ok["round"] == 1


def test_one_writer_at_a_time(ws):
    from copyreview.state import Busy, Store

    store = Store(ws)
    with store.lock():
        with pytest.raises(Busy):
            with Store(ws).lock(wait=0.2):
                pass
    with store.lock(wait=0.2):
        pass


def test_engine_uses_the_pinned_vale(monkeypatch, tmp_path):
    from copyreview import checks

    fake = tmp_path / "vale"
    fake.write_text("")
    monkeypatch.setenv("VALE_BIN", str(fake))
    assert checks.vale_binary() == str(fake)
    pins = json.loads((Path(__file__).resolve().parents[1] / "launcher" / "pins.json").read_text())
    assert {"darwin-arm64", "darwin-x64", "win32-x64"} <= set(pins["vale_assets"])
    assert all(len(a["sha256"]) == 64 for a in pins["vale_assets"].values())


@pytest.mark.parametrize("reply,verdict", [
    ("No", "overrule"), ("no.", "overrule"), ("Keep it as is", "overrule"), ("That's fine", "overrule"),
    ("Fixed.", "accept"), ("Good catch!", "accept"),
    ("No problem, fixed", None), ("Not only here, also on page 2", None), ("Keep the comma but fix the date", None),
])
def test_only_clear_replies_are_read_automatically(reply, verdict):
    assert review_copy.classify_reply(reply) == verdict


def test_only_sender_questions_hold_a_piece():
    from copyreview import config

    blockers = {rid for rid, r in config.rules().items() if r["severity"] == "blocker"}
    assert blockers == {"DAT-2", "SCR-11", "LNK-2", "QR-1"}


def test_style_notes_go_to_the_team_not_back_to_the_sender(ws):
    import docx

    d = docx.Document()
    d.add_paragraph("Join us Friday, March 6, 2026 at 6:30PM. Read Roamns 8:28 before you come.")
    p = ws / "Submissions" / "Family night.docx"
    d.save(str(p))
    prep = core.prepare(str(p), str(ws))
    out = core.finish(prep["doc_id"], str(ws), sender="a@maplegrovechurch.com", sender_name="Dana",
                      mode="submission", submission_key="family-night")
    assert out["route"] == "review"  # nothing only the sender can answer
    body = out["email"]["body"]
    assert "style notes for next time (we'll fix these for you)" in body
    assert "after you fix" not in body


def test_image_submissions_hand_claude_the_eye_rules(ws):
    import pymupdf

    pdf = pymupdf.open(str(ws / "Submissions" / "Harbor card back.pdf"))
    img = ws / "Submissions" / "card.png"
    pdf[0].get_pixmap(dpi=60).save(str(img))
    prep = core.prepare(str(img), str(ws), transcription="\n\n".join(build_fixtures.HARBOR_BACK))
    assert {"TYP-1", "CLR-1", "GFX-3"} <= {r["rule_id"] for r in prep["model_rules"]}
