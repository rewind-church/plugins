"""The checks added to close the coverage gaps: headers and footers, Word design details, PowerPoint and text
files, unreadable formats, double transcription, QR codes, print readiness, facts, privacy, dates in time,
Scripture wording, and reviewer signals (exceptions, untouched notes, resolved notes)."""
from __future__ import annotations

import datetime as dt
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from copyreview import checks, core, gate, parse, published, review_copy  # noqa: E402
from copyreview.parse import _segment  # noqa: E402

W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
W15 = "http://schemas.microsoft.com/office/word/2012/wordml"


@pytest.fixture(autouse=True)
def local_data(tmp_path, monkeypatch):
    monkeypatch.setenv("COPY_REVIEW_DATA", str(tmp_path / "local-data"))


@pytest.fixture()
def ws(tmp_path):
    w = tmp_path / "Comms Review"
    (w / "Submissions").mkdir(parents=True)
    return w


def prepare(f, ws):
    """Prepare a piece whose pictures hold no words (tests/test_pictures.py covers the ones that do)."""
    out = core.prepare(str(f), str(ws))
    if out["status"] == "read_pictures":
        out = core.prepare(str(f), str(ws), picture_transcriptions={p["id"]: "" for p in out["pictures"]})
    return out


@pytest.fixture()
def net(monkeypatch):
    """A fake internet: every link opens unless it's listed as missing; some redirect."""
    from copyreview import public_links

    state = {"missing": set(), "redirects": {}}

    def probe(url, deadline):
        if url in state["missing"]:
            return {"status": "broken", "http_status": 404, "reason": "not_found"}
        return {"status": "reachable", "http_status": 200, "final_url": state["redirects"].get(url, url)}

    monkeypatch.setattr(public_links, "probe", probe)
    return state


def png(size=(200, 200), color=(200, 40, 40)) -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def qr_png(url: str) -> bytes:
    import segno

    b = io.BytesIO()
    segno.make(url, error="m").save(b, kind="png", scale=8, border=4)
    return b.getvalue()


def rules(out) -> set[str]:
    return {f["rule_id"] for f in out.get("engine_findings") or out.get("findings") or []}


# ---------------------------------------------------------------- Word: headers, footers, design


def test_headers_and_footers_are_checked_and_marked(ws):
    import docx

    d = docx.Document()
    d.add_paragraph("Family Night is for everyone.")
    d.sections[0].header.paragraphs[0].text = "Maple Grove Kids at 6:30PM"
    d.sections[0].footer.paragraphs[0].text = "Questions? Email jenny.smith1987@gmail.com before Friday."
    f = ws / "Submissions" / "Family night.docx"
    d.save(str(f))
    prep = core.prepare(str(f), str(ws))
    sections = {s["section"] for s in prep["segments"]}
    assert {"Header", "Footer"} <= sections
    assert prep["segments"][0]["text"] == "Family Night is for everyone."  # body first, numbering unchanged
    assert {"TIM-1", "PRV-1"} <= rules(prep)
    out = core.finish(prep["doc_id"], str(ws), mode="direct")
    with zipfile.ZipFile(out["review_copy"]) as z:
        xml = z.read("word/comments.xml").decode()
    assert "In the footer:" in xml and "In the header:" in xml


@pytest.fixture()
def branded(ws):
    """A review folder whose House Style has a brand (made-up fonts and colors). The starter has none."""
    import shutil

    shutil.copytree(ROOT / "profiles" / "starter", ws / "House Style")
    (ws / "House Style" / "brand.yaml").write_text(
        "font_families: [montserrat, roboto]\ntitle_families: [montserrat]\ntitle_fonts_label: Montserrat\n"
        'colors: {black: "#18191c", white: "#fafafa", red: "#c8102e"}\naccent_colors: []\n', encoding="utf-8")
    return ws


def test_word_fonts_and_colors_count_only_when_chosen(branded):
    import docx
    from docx.shared import Inches, RGBColor

    plain = docx.Document()
    plain.add_heading("Baptism Sunday", level=1)
    plain.add_paragraph("Join us on Sunday.")
    p1 = branded / "Submissions" / "Plain.docx"
    plain.save(str(p1))
    prep = core.prepare(str(p1), str(branded))
    assert not {"TYP-1", "TYP-2", "CLR-1"} & rules(prep), "a manuscript in Word's default font isn't a design"

    designed = docx.Document()
    h = designed.add_paragraph().add_run("Baptism Sunday")
    h.bold, h.font.name = True, "Comic Sans MS"
    r = designed.add_paragraph().add_run("Join us on Sunday for baptisms at all three services.")
    r.font.name, r.font.color.rgb = "Comic Sans MS", RGBColor(0x22, 0x99, 0x22)
    designed.add_picture(io.BytesIO(png((200, 200))), width=Inches(4))
    p2 = branded / "Submissions" / "Designed.docx"
    designed.save(str(p2))
    parsed = parse.parse(p2)
    assert parsed["designed"] and parsed["images"][0]["dpi"] == 50
    prep = core.prepare(str(p2), str(branded))
    found = {f["rule_id"]: f["message"] for f in prep["engine_findings"]}
    assert "Comic Sans MS" in found["TYP-1"]
    assert "green #229922" in found["CLR-1"]
    assert "50 dpi" in found["PRN-1"]
    # a piece for email doesn't get print notes
    out = core.finish(prep["doc_id"], str(branded), mode="direct", classification={"channel": "email"})
    assert "PRN-1" not in rules(out) and "TYP-1" in rules(out)


def test_design_checks_on_a_pdf(branded, tmp_path):
    sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
    import build_fixtures

    flyer = build_fixtures.build(tmp_path / "fixtures")["flyer"]
    prep = core.prepare(str(flyer), str(branded))
    assert {"CLR-1", "TYP-2"} <= rules(prep), "a navy band and titles outside the brand's title font"
    clr = next(f for f in prep["engine_findings"] if f["rule_id"] == "CLR-1")
    assert "navy" in clr["message"] or "blue" in clr["message"]


# ---------------------------------------------------------------- PowerPoint, text, Markdown, unreadable formats


def test_powerpoint_is_reviewed_in_a_word_text_copy(ws):
    from pptx import Presentation

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Family Night"
    s.placeholders[1].text_frame.text = "Join us at 6:30PM in the gym."
    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Bring a friend"
    s2.placeholders[1].text_frame.text = "Read Roamns 8:28 before you come."
    f = ws / "Submissions" / "Announcements.pptx"
    prs.save(str(f))
    prep = core.prepare(str(f), str(ws))
    assert prep["format"] == "pptx" and {"TIM-1", "SCR-5"} <= rules(prep)
    out = core.finish(prep["doc_id"], str(ws), mode="direct", title="Announcements")
    copy = Path(out["review_copy"])
    assert copy.suffix == ".docx" and copy.exists()
    scr = next(f for f in out["findings"] if f["rule_id"] == "SCR-5")
    assert "slide 2" in scr["line"]
    import docx

    text = "\n".join(p.text for p in docx.Document(str(copy)).paragraphs)
    assert "Slide 2" in text and "Make the changes in the original file" in text
    cl = core.change_list(str(copy), str(ws))
    assert "Romans 8:28" in cl["change_list"]


def test_text_and_markdown(ws):
    f = ws / "Submissions" / "Email blurb.md"
    f.write_text("# Family Night\n\nJoin us at **6:30PM** in the gym. [Sign up](https://example.org/x).\n\n"
                 "- Pizza\n- Games\n", encoding="utf-8")
    parsed = parse.parse(f)
    assert [s["kind"] for s in parsed["segments"]] == ["heading", "body", "body", "body"]
    assert parsed["links"][0]["url"] == "https://example.org/x"
    prep = core.prepare(str(f), str(ws))
    assert "TIM-1" in rules(prep)
    out = core.finish(prep["doc_id"], str(ws), mode="direct")
    assert out["review_copy"].endswith(".docx")
    t = ws / "Submissions" / "Note.txt"
    t.write_text("Join us Thursday, March 6, 2099 at 6:30PM.\n", encoding="utf-8")
    assert core.prepare(str(t), str(ws))["status"] == "ready"


def test_unreadable_format_asks_the_sender_once(ws):
    f = ws / "Submissions" / "Bulletin.pub"
    f.write_bytes(b"\xd0\xcf\x11\xe0 not really publisher")
    assert any(p["file_path"].endswith("Bulletin.pub") for p in core.pending(str(ws))["pending"])
    out = core.prepare(str(f), str(ws))
    assert out["status"] == "ask_sender" and "Publisher" in out["message"] and "PDF" in out["email"]["body"]
    assert not any(p["file_path"].endswith("Bulletin.pub") for p in core.pending(str(ws))["pending"])


# ---------------------------------------------------------------- double transcription


def test_two_readings_that_disagree_are_sent_back(ws):
    f = ws / "Submissions" / "Card.png"
    f.write_bytes(png((400, 300), (255, 255, 255)))
    first = "Family Night\n\nThursday, March 6, 2099 at 6:30pm in Room K-1."
    second = "Family Night\n\nThursday, March 8, 2099 at 6:30pm in Room K-1."
    out = core.prepare(str(f), str(ws), transcription=first, transcription_2=second)
    assert out["status"] == "check_transcription"
    assert out["differences"][0]["first"] == "6" and out["differences"][0]["second"] == "8"
    ok = core.prepare(str(f), str(ws), transcription=first, transcription_2=first)
    assert ok["status"] == "ready" and ok["transcription_checked"] is True
    assert core.prepare(str(f), str(ws))["instructions"].startswith("This file has no text layer. Read the image(s) twice")


# ---------------------------------------------------------------- QR codes and print


def make_pdf(path: Path, qr: str | None = None, printed: str = "", lowres_edge=False, embed_ok=False):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    if lowres_edge:
        page.insert_image(pymupdf.Rect(0, 0, 612, 300), stream=png((300, 150)))
    page.insert_text((72, 360), "Family Night", fontsize=24, fontname="helv")
    page.insert_text((72, 400), f"Sign up at {printed}" if printed else "Join us in the gym.", fontsize=12, fontname="helv")
    if qr:
        page.insert_image(pymupdf.Rect(400, 500, 544, 644), stream=qr_png(qr))
    doc.save(str(path))


def test_qr_code_that_doesnt_open_holds_the_piece(ws, net):
    f = ws / "Submissions" / "Card.pdf"
    make_pdf(f, qr="https://example.org/campp", printed="example.org/camp")
    net["missing"].add("https://example.org/campp")
    prep = prepare(f, ws)
    assert [q["target"] for q in prep["link_verification"]["qr_codes"]] == ["https://example.org/campp"]
    qr1 = next(x for x in prep["engine_findings"] if x["rule_id"] == "QR-1")
    assert "returned HTTP 404" in qr1["message"]
    out = core.finish(prep["doc_id"], str(ws), sender="sam@example.org", sender_name="Sam", mode="submission",
                      submission_key="card")
    assert out["route"] == "submitter" and "QR code" in out["email"]["body"]


def test_qr_code_that_goes_somewhere_else(ws, net):
    f = ws / "Submissions" / "Card.pdf"
    make_pdf(f, qr="https://bit.ly/abc", printed="example.org/camp")
    net["redirects"]["https://bit.ly/abc"] = "https://example.org/retreat"
    prep = prepare(f, ws)
    qr2 = next(x for x in prep["engine_findings"] if x["rule_id"] == "QR-2")
    assert "different destinations" in qr2["message"]
    net["redirects"]["https://bit.ly/abc"] = "https://example.org/camp"
    f2 = ws / "Submissions" / "Card 2.pdf"
    make_pdf(f2, qr="https://bit.ly/abc", printed="example.org/camp")
    assert "QR-2" not in rules(prepare(f2, ws))


def test_print_readiness(ws, net):
    f = ws / "Submissions" / "Poster.pdf"
    make_pdf(f, lowres_edge=True)
    prep = prepare(f, ws)
    found = {x["rule_id"]: x["message"] for x in prep["engine_findings"]}
    assert re.search(r"prints at about 3\d dpi", found["PRN-1"])
    assert "no bleed" in found["PRN-2"]
    assert "RGB" in found["PRN-3"]
    assert "Helvetica" in found["PRN-4"]
    out = core.finish(prep["doc_id"], str(ws), mode="direct", classification={"channel": "print"})
    assert {"PRN-1", "PRN-2", "PRN-4"} <= rules(out)  # PRN-3 is pending a team decision: reviewer only
    assert all(f["audience"] == "reviewer" for f in out["findings"] if f["rule_id"].startswith("PRN"))


# ---------------------------------------------------------------- facts, privacy, dates


def seg(text):
    return [_segment(0, text, "Test", "body")]


def test_dates_in_time():
    today = dt.date(2026, 12, 2)
    assert published.check_dates_in_time(seg("Join us Sunday, March 2, 2025 for worship."), today)
    assert not published.check_dates_in_time(seg("Classes run November 30 - December 14, 2026."), today)
    assert not published.check_dates_in_time(seg("We started meeting back in March 2, 2019."), today)
    assert not published.check_dates_in_time(seg("On April 30, 2003, Congress passed a law."), today)  # history
    assert not published.check_dates_in_time(seg("Form revised July 1, 2026."), today)
    late = published.check_dates_in_time(seg("Camp is June 12, 2027. Sign up at example.org/camp by June 20, 2027."), today)
    assert [f["rule_id"] for f in late] == ["DAT-4"]


def test_service_times_and_phones_use_the_facts(monkeypatch):
    from copyreview import config

    facts = {"address": "100 Main St, Springfield, IL 62701", "city": "Springfield", "phones": ["555.123.4567"],
             "emails": ["hello@example.org"], "other_addresses": [], "rooms": [], "service_times": ["9:00am", "11:00am"]}
    monkeypatch.setattr(config, "facts", lambda: facts)
    found = published.check_facts(seg("Sunday services at 9:00am and 10:30am. Call 555.123.4576."))
    msgs = [f["message"] for f in found]
    assert any("10:30am" in f["quote"] for f in found) and not any(f["quote"].startswith("9:00") for f in found)
    assert any("555.123.4567" in m for m in msgs)
    assert published.check_facts(seg("Springfield, IL 62710"))[0]["fix"].endswith("62701")
    assert published.check_privacy(seg("Call Pastor Ann at 555.987.6543."))  # not one of the church's numbers


# ---------------------------------------------------------------- reviewer signals


def word_thread(path: Path, replies: dict[str, str], resolved: set[str] = frozenset()):
    """Reply to and resolve the checker's comments the way Word does (paraIds + commentsExtended.xml)."""
    import docx

    d = docx.Document(str(path))
    first_run = next(p.runs[0] for p in d.paragraphs if p.runs)
    for text in replies.values():
        d.add_comment([first_run], text=text, author="Ann Reviewer", initials="AR")
    d.save(str(path))
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    xml = parts["word/comments.xml"].decode()
    counter = iter(range(0x10000000, 0x20000000))
    xml = re.sub(r"<w:p(?=[ >])", lambda m: f'<w:p w14:paraId="{next(counter):08X}"', xml)
    if "xmlns:w14" not in xml:
        xml = xml.replace("<w:comments ", f'<w:comments xmlns:w14="{W14}" ', 1)
    parts["word/comments.xml"] = xml.encode()
    entries = []
    for author, body in re.findall(r'<w:comment [^>]*w:author="([^"]*)"[^>]*>(.*?)</w:comment>', xml, re.S):
        pid = re.findall(r'w14:paraId="([0-9A-F]{8})"', body)[-1]
        entries.append((pid, author, "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", body))))
    ours = {m: pid for m in [*replies, *resolved] for pid, a, t in entries if a == review_copy.AUTHOR and m in t}
    by_reply = {text: ours[m] for m, text in replies.items()}
    ext = []
    for pid, author, text in entries:
        attrs = f' w15:paraIdParent="{by_reply[text]}"' if author != review_copy.AUTHOR and text in by_reply else ""
        if pid in {ours[m] for m in resolved}:
            attrs += ' w15:done="1"'
        ext.append(f'<w15:commentEx w15:paraId="{pid}"{attrs}/>')
    parts["word/commentsExtended.xml"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                                          f'<w15:commentsEx xmlns:w15="{W15}">' + "".join(ext) + "</w15:commentsEx>").encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in parts.items():
            z.writestr(n, b)


def test_exceptions_and_silence_dont_count_against_a_rule(ws):
    import docx

    d = docx.Document()
    d.add_paragraph("Doors open at 6:30PM and dinner is at 7:00PM.")
    d.add_paragraph("Worship starts at 8:00 PM sharp.")
    f = ws / "Submissions" / "Night.docx"
    d.save(str(f))
    prep = core.prepare(str(f), str(ws))
    out = core.finish(prep["doc_id"], str(ws), mode="direct", classification={"publication_type": "flyer"})
    tims = [x for x in out["findings"] if x["rule_id"] == "TIM-1"]
    assert len(tims) == 3
    copy = Path(out["review_copy"])
    word_thread(copy, {f"[{tims[0]['id']} ": "Fine here"}, resolved={f"[{tims[1]['id']} "})
    cl = core.change_list(str(copy), str(ws))
    assert cl["decisions"] == {"accepted": 1, "accepted_fixed": 0, "overruled": 0, "exception": 1, "disputed": 0, "unreviewed": 1}
    assert "6:30PM" not in cl["change_list"] and "7:00PM" in cl["change_list"] and "8:00 PM" in cl["change_list"]
    row = next(r for r in core.rule_stats(str(ws))["rules"] if r["rule_id"] == "TIM-1")
    assert (row["accepted"], row["overruled"], row["exceptions"], row["unreviewed"]) == (1, 0, 1, 1)
    assert row["precision"] == 1.0
    stats = json.loads((ws / "Review" / ".copy-review" / "stats.json").read_text())
    assert stats["_by_type"]["flyer"]["TIM-1"]["accepted"] == 1


def test_a_rule_often_wrong_for_one_kind_of_piece_stops_reaching_those_senders():
    rule = {"id": "TIM-1", "check": "auto", "state": "active"}
    stats = {"TIM-1": {"accepted": 30, "overruled": 2},
             "_by_type": {"letter": {"TIM-1": {"accepted": 2, "overruled": 9}}}}
    assert gate.effective_state(rule, stats, "flyer") == "active"
    assert gate.effective_state(rule, stats, "letter") == "reviewer_only"
    assert gate.effective_state(rule, stats) == "active"


def test_classify_reply():
    assert review_copy.classify_reply("Fine here.") == "exception"
    assert review_copy.classify_reply("intentional") == "exception"
    assert review_copy.classify_reply("No") == "overrule"
    assert review_copy.classify_reply("fixed") == "accept"
    assert review_copy.classify_reply("No problem, fixed") is None


def _semicolon_note(text):
    from copyreview import checks
    from copyreview.parse import _segment

    found = checks.run_auto({"segments": [_segment(0, text, "Test", "body")], "fonts": [], "hyphen_breaks": []})
    return next(f for f in found if f["rule_id"] == "SCR-10"), found


def test_a_semicolon_fix_never_types_back_a_mistake():
    """One item fixed "Roamns" and another told the designer to type "Roamns 5:8; Ephesians 2:8-10"."""
    note, found = _semicolon_note("We are saved by grace (Roamns 5:8, Ephesians 2:8-10).")
    assert note["fix"] is None and "semicolon" in note["message"]
    assert "Romans 5:8" in [f.get("fix") for f in found]
    assert not [f for f in found if "Roamns" in (f.get("fix") or "")]


def test_a_semicolon_fix_is_kept_when_the_references_are_right():
    note, _ = _semicolon_note("We are all in need of grace (Romans 3:23, Isaiah 59:2).")
    assert note["fix"] == "Romans 3:23; Isaiah 59:2"


def _finding(n, rule, quote, fix, message, page=None, segment=0):
    return {"id": f"RP-{n}", "rule_id": rule, "segment_id": segment, "page": page, "quote": quote, "fix": fix, "message": message}


def test_two_notes_on_the_same_words_both_reach_the_change_list():
    """The second one used to disappear when only one of them had a correction."""
    from copyreview.review_copy import build_change_list

    typo = _finding(1, "EML-1", "help@maplegrove.org", "help@maplegrove.com", "Use .com.")
    ending = _finding(2, "EML-2", "help@maplegrove.org", None, "Don't end a sentence with an email address.")
    for order in ([typo, ending], [ending, typo]):
        cl = build_change_list(order, {}, [])
        assert len(cl["items"]) == 2 and not cl["conflicts"], cl


def test_a_repeated_note_is_listed_once_and_two_fixes_still_conflict():
    from copyreview.review_copy import build_change_list

    note = _finding(1, "ACR-1", "YTH", None, "Spell it out.")
    assert len(build_change_list([note, {**note, "id": "RP-2"}], {}, [])["items"]) == 1
    fixes = [note, _finding(2, "SPL-1", "YTH", "Youth", "m"), _finding(3, "SPL-2", "YTH", "Student", "m")]
    cl = build_change_list(fixes, {}, [])
    assert len(cl["conflicts"]) == 1 and len(cl["items"]) == 2


def test_the_same_mistake_in_several_places_names_every_place():
    from copyreview.review_copy import build_change_list, change_list_text

    typo = [_finding(n, "SPL-1", "Roamns", "Romans", "m", page=p, segment=s)
            for n, (p, s) in enumerate([(1, 0), (1, 3), (5, 40)], 1)]
    cl = build_change_list(typo, {}, [])
    assert [i["where"] for i in cl["items"]] == ["page 1 twice; page 5"]
    assert "“Romans” (page 1 twice; page 5)." in change_list_text("Booklet", cl)
    # a place whose note was turned down isn't named
    assert build_change_list(typo, {"RP-3": "overruled"}, [])["items"][0]["where"] == "page 1 twice"
    # no pages, as in a plain Word file
    loose = [{**f, "page": None} for f in typo[:2]]
    assert build_change_list(loose, {}, [])["items"][0]["where"] == "twice"


def test_different_fixes_on_different_pages_are_not_a_conflict():
    from copyreview.review_copy import build_change_list

    first = _finding(1, "TIM-1", "6pm", "6:00pm", "m", page=1)
    other = _finding(2, "TIM-2", "6pm", "7:00pm", "m", page=5, segment=40)
    cl = build_change_list([first, other], {}, [])
    assert [i["where"] for i in cl["items"]] == ["page 1", "page 5"] and not cl["conflicts"]
    assert len(build_change_list([first, {**other, "page": 1}], {}, [])["conflicts"]) == 1


def test_a_conflict_is_flagged_even_when_one_note_covers_several_places():
    from copyreview.review_copy import build_change_list, change_list_text

    x1 = _finding(1, "TIM-1", "6pm", "6:00pm", "m", page=1)
    x5 = _finding(2, "TIM-1", "6pm", "6:00pm", "m", page=5, segment=40)
    y5 = _finding(3, "TIM-2", "6pm", "7:00pm", "m", page=5, segment=40)
    for order in ([x1, x5, y5], [x1, y5, x5]):
        cl = build_change_list(order, {}, [])
        assert [c["where"] for c in cl["conflicts"]] == ["page 5"] and len(cl["conflicts"][0]["options"]) == 2
        assert "“6pm” (page 5) has two different instructions:" in change_list_text("Card", cl)
    # reported once however often it happens on the page, and a fix that differs only in capitals still counts
    again = [{**f, "id": f"RP-{n}", "segment_id": 41} for n, f in enumerate((x5, y5), 4)]
    assert len(build_change_list([x5, y5, *again], {}, [])["conflicts"]) == 1
    caps = [_finding(1, "CAP-1", "YOUTH", "Youth", "m"), _finding(2, "CAP-2", "YOUTH", "youth", "m")]
    assert len(build_change_list(caps, {}, [])["conflicts"]) == 1


def test_copy_before_the_first_heading_is_named_beside_other_places():
    from copyreview.review_copy import build_change_list

    intro = _finding(1, "TIM-1", "6 P.M.", "6:00pm", "m")
    kids = {**_finding(2, "TIM-1", "6 P.M.", "6:00pm", "m", segment=9), "section": "Kids"}
    assert build_change_list([intro, kids], {}, [])["items"][0]["where"] == "before the first heading; Kids"


@pytest.mark.parametrize("fix", ["Youth", None])
def test_collapsed_repeats_are_counted_on_the_change_list(fix):
    from copyreview import checks
    from copyreview.review_copy import build_change_list, change_list_text

    raw = [_finding(n, "ACR-1", "YTH", fix, "Spell it out.", page=n, segment=n) for n in range(1, 8)]
    kept = checks.collapse_repeats(raw)
    assert len(kept) == 3
    cl = build_change_list(kept, {}, [])
    assert [i["where"] for i in cl["items"]] == ["page 1; page 2; page 3, and 4 more like this"]
    assert "The same applies" not in change_list_text("Card", cl)
    # fixing the last marked place in the review copy doesn't hide the unmarked ones
    fixed = build_change_list(kept, {"RP-3": "accepted_fixed"}, [])
    assert any("4 more like this weren't marked" in i["text"] for i in fixed["items"])


def test_reviewers_own_instructions_are_never_dropped():
    from copyreview.review_copy import build_change_list, change_list_text

    note = _finding(1, "TIM-1", "6pm", "6:00pm", "m", page=1)
    two = build_change_list([note], {"RP-1": "accepted"}, [], {"RP-1": ["Make it 7pm", "Make it 8pm"]})
    assert two["conflicts"][0]["options"] == ["At “6pm”: Make it 7pm", "At “6pm”: Make it 8pm"]
    split = build_change_list([note], {"RP-1": "disputed"}, [], {"RP-1": ["Make it 7pm"]})
    assert split["conflicts"][0]["options"] == ["Leave “6pm” as it is.", "At “6pm”: Make it 7pm"]
    edited = build_change_list([note], {"RP-1": "accepted_fixed"}, [], {"RP-1": ["Also bold this"]})
    assert [i["text"] for i in edited["items"]] == ["At “6pm”: Also bold this"]
    # the same comment on two different spots, and a reply to another reviewer's comment
    spots = [{"quote": "6pm", "comment": "Use 7pm", "page": 1}] * 2
    assert build_change_list([], {}, spots)["items"][0]["where"] == "page 1 twice"
    threaded = [{"quote": "Room 4", "comment": "Wrong room.", "replies": ["It is Room 5."]}]
    assert "At “Room 4”: Wrong room. Reply: It is Room 5." in change_list_text("Card", build_change_list([], {}, threaded))


def _reviewed_docx(tmp_path, comments):
    """A Word file with threaded comments: (id, author, text, parent id)."""
    import zipfile

    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    w14 = 'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'
    w15 = 'xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml"'
    body = "".join(f'<w:commentRangeStart w:id="{i}"/>' for i, _, _, p in comments if p is None)
    ends = "".join(f'<w:commentRangeEnd w:id="{i}"/>' for i, _, _, p in comments if p is None)
    path = tmp_path / "copy.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml",
                   f"<w:document {w}><w:body><w:p>{body}<w:r><w:t>Room 4</w:t></w:r>{ends}</w:p></w:body></w:document>")
        z.writestr("word/comments.xml", f"<w:comments {w} {w14}>" + "".join(
            f'<w:comment w:id="{i}" w:author="{a}"><w:p w14:paraId="0000000{i}"><w:r><w:t>{t}</w:t></w:r></w:p></w:comment>'
            for i, a, t, _ in comments) + "</w:comments>")
        z.writestr("word/commentsExtended.xml", f"<w15:commentsEx {w15}>" + "".join(
            f'<w15:commentEx w15:paraId="0000000{i}"' + (f' w15:paraIdParent="0000000{p}"' if p is not None else "")
            + ' w15:done="0"/>' for i, _, _, p in comments) + "</w15:commentsEx>")
    return path


def test_word_threads_keep_every_reviewers_words(tmp_path):
    from copyreview.review_copy import AUTHOR, read_decisions

    note = _finding(1, "LOC-1", "Room 4", None, "Check the room.")
    path = _reviewed_docx(tmp_path, [
        (1, AUTHOR, "Check the room. [RP-1 LOC-1]", None), (2, "Ann", "Say Room 5", 1), (3, "Bob", "Say Room 6", 1),
        (4, "Cy", "Thanks for this", 1), (5, "Ann", "Wrong building", None), (6, "Bob", "It is Building C", 5)])
    first = read_decisions(path, [note])
    assert len(first["unclear"]) == 3
    got = read_decisions(path, [note], {"c2": "change", "c3": "change", "c4": "note"})
    assert got["changes"] == {"RP-1": ["Say Room 5", "Say Room 6"]}
    assert got["other"] == [{"quote": "Room 4", "reply": "Thanks for this"}]
    assert [(m["comment"], m["replies"]) for m in got["misses"]] == [("Wrong building", ["It is Building C"])]


def test_pdf_threads_keep_every_reviewers_words(tmp_path):
    import pymupdf

    from copyreview.review_copy import AUTHOR, read_decisions

    doc = pymupdf.open()
    page = doc.new_page()

    def add(author, text, parent=None, state=None):
        a = page.add_text_annot((50, 50), text)
        a.set_info(title=author, content=text)
        a.update()
        if parent:
            a.set_irt_xref(parent)
        if state:
            doc.xref_set_key(a.xref, "State", f"({state})")
        return a.xref

    ours = add(AUTHOR, "Check the room. [RP-1 LOC-1]")
    ann = add("Ann", "Make it Room 5", ours)
    nested = add("Bob", "Room 6, actually", ann)
    own = add("Ann", "Wrong building")
    add("Bob", "It is Building C", own)
    add("Bob", "Accepted set by Bob", own, state="Accepted")
    path = tmp_path / "copy.pdf"
    doc.save(str(path))
    note = _finding(1, "LOC-1", "Room 4", None, "Check the room.")
    assert [u["earlier_replies"] for u in read_decisions(path, [note])["unclear"]] == [
        [], [{"author": "Ann", "reply": "Make it Room 5"}]]
    got = read_decisions(path, [note], {f"a{ann}": "change", f"a{nested}": "change"})
    assert got["changes"] == {"RP-1": ["Make it Room 5", "Room 6, actually"]} and not got["unclear"]
    assert [(m["comment"], m["replies"]) for m in got["misses"]] == [("Wrong building", ["It is Building C"])]


def test_the_change_list_file_holds_every_line_place_and_conflict(tmp_path):
    import docx

    from copyreview.review_copy import build_change_list, change_list_text, write_change_list

    notes = [_finding(1, "SPL-1", "Roamns", "Romans", "m", page=1),
             _finding(2, "SPL-1", "Roamns", "Romans", "m", page=5, segment=40),
             _finding(3, "TIM-1", "6pm", "6:00pm", "m", page=2, segment=9),
             _finding(4, "TIM-1", "6pm", "7:00pm", "m", page=2, segment=9)]
    cl = build_change_list(notes, {}, [])
    path = write_change_list(tmp_path / "c.docx", "Booklet", cl)
    got = [p.text for p in docx.Document(str(path)).paragraphs]
    assert got == ["Change list: Booklet", "Resolve before sending", "“6pm” (page 2) has two different instructions:",
                   "Change “6pm” to “6:00pm”.", "Change “6pm” to “7:00pm”.", "Changes",
                   "Change “Roamns” to “Romans” (page 1; page 5).", "Change “6pm” to “6:00pm” (page 2)."]
    assert all(line in change_list_text("Booklet", cl) for line in got[2:5])


def test_added_comments_keep_their_words_and_page_beside_the_checkers_notes():
    from copyreview.review_copy import build_change_list

    notes = [_finding(1, "ACR-1", "YTH", "Youth", "m", page=2), _finding(2, "TIM-1", "6pm", "6:00pm", "m", page=3)]
    added = [{"quote": "YTH", "comment": "Ask Bob first.", "page": 2},
             {"quote": "YTH", "comment": "Ask Bob first.", "page": 4}, {"quote": "", "comment": "Bigger title.", "page": 1}]
    cl = build_change_list(notes, {}, added, {"RP-2": ["Make it 6:30"]})
    assert [(i["text"], i["where"]) for i in cl["items"]] == [
        ("Bigger title.", "page 1"), ("Change “YTH” to “Youth”.", "page 2"),
        ("At “YTH”: Ask Bob first.", "page 2; page 4"), ("At “6pm”: Make it 6:30", "page 3")]


def test_text_fixed_in_a_text_copy_still_has_to_change_in_the_original():
    from copyreview.review_copy import build_change_list

    note = _finding(1, "SPL-1", "Roamns", "Romans", "m")
    assert build_change_list([note], {"RP-1": "accepted_fixed"}, [])["items"] == []
    assert len(build_change_list([note], {"RP-1": "accepted_fixed"}, [], include_fixed=True)["items"]) == 1


def test_word_sections_are_named_and_an_exact_repeat_is_not_another_place():
    from copyreview.review_copy import build_change_list

    welcome = {**_finding(1, "SPL-1", "Roamns", "Romans", "m"), "section": "Welcome"}
    schedule = {**_finding(2, "SPL-1", "Roamns", "Romans", "m", segment=7), "section": "Schedule"}
    cl = build_change_list([welcome, {**welcome, "id": "RP-3"}, schedule], {}, [])
    assert [i["where"] for i in cl["items"]] == ["Welcome; Schedule"]


@pytest.mark.parametrize("decision", ["exception", "overruled", "disputed", "accepted_fixed"])
def test_settling_the_last_marked_repeat_does_not_hide_the_unmarked_ones(decision):
    from copyreview import checks
    from copyreview.review_copy import build_change_list

    raw = [_finding(n, "ACR-1", "YTH", "Youth", "Spell it out.", page=n, segment=n) for n in range(1, 8)]
    kept = checks.collapse_repeats(raw)
    cl = build_change_list(kept, {"RP-3": decision}, [])
    assert sum("4 more like this weren't marked" in i["text"] for i in cl["items"]) == 1
    other = _finding(9, "SPL-1", "YTH", "Student", "m", page=3, segment=3)
    clash = build_change_list([other, *kept], {}, [])
    assert len(clash["conflicts"]) == 1 and any("4 more like this" in i["text"] for i in clash["items"])
    # nothing to chase when the reviewers turned the whole rule down
    assert build_change_list(kept, {f"RP-{n}": "overruled" for n in (1, 2, 3)}, [])["items"] == []


def test_a_short_reply_to_a_colleague_is_not_read_as_a_verdict_on_the_note(tmp_path):
    from copyreview.review_copy import AUTHOR, build_change_list, read_decisions

    note = _finding(1, "TIM-1", "Room 4", "Room 5", "Check the room.")
    path = _reviewed_docx(tmp_path, [(1, AUTHOR, "Check the room. [RP-1 TIM-1]", None),
                                     (2, "Ann", "Leave this one, I think", 1), (3, "Bob", "No", 1)])
    asked = read_decisions(path, [note])["unclear"]
    assert [u["reply"] for u in asked] == ["Leave this one, I think", "No"]
    assert asked[1]["earlier_replies"] == [{"author": "Ann", "reply": "Leave this one, I think"}]
    got = read_decisions(path, [note], {"c2": "overrule", "c3": "accept"})
    assert got["decisions"] == {"RP-1": "disputed"}
    cl = build_change_list([note], got["decisions"], [], got["changes"])
    assert cl["conflicts"][0]["options"] == ["Leave “Room 4” as it is.", "Change “Room 4” to “Room 5”."]
    # one person changing their mind isn't a dispute
    alone = _reviewed_docx(tmp_path, [(1, AUTHOR, "Check. [RP-1 TIM-1]", None), (2, "Ann", "Say Room 6", 1),
                                      (3, "Ann", "Never mind", 1)])
    got = read_decisions(alone, [note], {"c2": "change", "c3": "overrule"})
    assert got["decisions"] == {"RP-1": "overruled"} and not got["changes"]


def _reviewed_pdf(tmp_path, build):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), ["Doors open in Room 4 for everyone who", "would like dinner. Bring a friend."])

    def add(author, text="", parent=None, state=None, kind="Text", words="Room 4"):
        if kind == "Text":
            a = page.add_text_annot((300, 300), text)
        elif kind == "Caret":
            a = page.add_caret_annot((300, 300))
        else:
            a = {"StrikeOut": page.add_strikeout_annot, "Highlight": page.add_highlight_annot}[kind](
                page.search_for(words))
        a.set_info(title=author, content=text)
        a.update()
        if parent:
            a.set_irt_xref(parent)
        if state:
            doc.xref_set_key(a.xref, "State", f"({state})")
        return a.xref

    build(add)
    path = tmp_path / "copy.pdf"
    doc.save(str(path))
    return path


@pytest.mark.parametrize("states, decision", [
    (["Rejected", "Accepted"], "accepted"), (["Accepted", "Rejected"], "overruled"),
    (["Rejected", "None"], "accepted_silent"), (["Accepted", "Marked"], "accepted"), (["Cancelled"], "overruled")])
@pytest.mark.parametrize("chained", [True, False])
def test_the_latest_acrobat_status_counts(tmp_path, states, decision, chained):
    from copyreview.review_copy import AUTHOR, read_decisions

    def build(add):
        at = note = add(AUTHOR, "Check the room. [RP-1 LOC-1]")
        for s in states:
            last = add("Ann", f"{s} set by Ann", at, s)
            at = last if chained else note

    got = read_decisions(_reviewed_pdf(tmp_path, build), [_finding(1, "LOC-1", "Room 4", None, "Check the room.")])
    assert got["decisions"] == {"RP-1": decision} and not got["unclear"] and not got["misses"]


def test_pdf_markup_without_typed_words_is_not_lost(tmp_path):
    from copyreview.review_copy import AUTHOR, build_change_list, change_list_text, read_decisions

    def build(add):
        add(AUTHOR, "", kind="Highlight")
        add("Ann", kind="StrikeOut")
        add("Ann", kind="StrikeOut", parent=add("Ann", "Room 5", kind="Caret"))
        add("Ann", kind="Highlight")
        add("Ann", "Wrong building", state="Unmarked")
        add("Ann", kind="StrikeOut", words="for everyone who would like dinner")
        add("Ann", kind="StrikeOut", words="Doors", parent=add("Ann", kind="Caret"))
        add("Bob", "Add a map", parent=add(AUTHOR, "Scorecard. Fine."), state="Unmarked")

    got = read_decisions(_reviewed_pdf(tmp_path, build), [])
    text = change_list_text("Card", build_change_list([], {}, got["misses"]))
    assert "At “Room 4”: Crossed out by the reviewer. Delete it (page 1)." in text
    assert "At “Room 4”: Replace with “Room 5” (page 1)." in text
    assert "Wrong building (page 1)." in text and "Add a map (page 1)." in text
    assert "At “for everyone who would like dinner”: Crossed out" in text and "At “Doors”: Crossed out" in text
    assert "Bring" not in text
    assert [o["reply"] for o in got["other"]] == ["(highlight on page 1, with no comment)"]


def test_statuses_that_reply_to_each_other_in_a_loop_are_ignored(tmp_path):
    """A damaged PDF can hold a loop. This used to hang."""
    import pymupdf

    from copyreview.review_copy import read_decisions

    refs = []

    def build(add):
        refs.extend(add("Ann", "Accepted set by Ann", state="Accepted") for _ in range(3))

    path = _reviewed_pdf(tmp_path, build)
    doc = pymupdf.open(str(path))
    for a, b in ((0, 1), (1, 2), (2, 1)):
        doc.xref_set_key(refs[a], "IRT", f"{refs[b]} 0 R")
    doc.save(str(tmp_path / "loop.pdf"))
    got = read_decisions(tmp_path / "loop.pdf", [_finding(1, "LOC-1", "Room 4", None, "Check the room.")])
    assert got["decisions"] == {"RP-1": "accepted_silent"} and not got["misses"]


def _flyer(folder, name, text):
    import docx

    folder.mkdir(parents=True, exist_ok=True)
    d = docx.Document()
    d.add_paragraph(text)
    d.save(str(folder / name))
    return folder / name


def test_files_are_named_for_the_piece_and_never_replace_another(ws):
    def review(path, title):
        prep = core.prepare(str(path), str(ws))
        return Path(core.finish(prep["doc_id"], str(ws), mode="direct", title=title)["review_copy"])

    first = _flyer(ws / "Submissions", "a.docx", "Join us at 6:30PM in the gym.")
    second = _flyer(ws / "Submissions", "b.docx", "Come at 7:00PM and bring a friend.")
    copy = review(first, 'Fall Fest: "Kids/Family"')
    assert copy.name == "Fall Fest Kids Family - review r1.docx"
    other = review(second, "Fall fest: Kids Family")
    assert other.name == "Fall fest Kids Family (2) - review r1.docx" and copy.exists()
    # the next round of the same piece keeps its name
    fourth = _flyer(ws / "Submissions", "d.docx", "Doors open at 5:30PM.")
    assert review(fourth, "Picnic").name == "Picnic - review r1.docx"
    _flyer(ws / "Submissions", "d.docx", "Doors open at 5:45PM.")
    assert review(fourth, "Picnic").name == "Picnic - review r2.docx"
    one, two = (core.change_list(str(c), str(ws)) for c in (copy, other))
    assert Path(one["change_list_file"]).name == "Fall Fest Kids Family - change list r1.docx"
    assert Path(two["change_list_file"]).name == "Fall fest Kids Family (2) - change list r1.docx"
    assert "6:30pm" in one["change_list"] and "7:00pm" in two["change_list"]
    # a file someone else put there isn't replaced either
    (ws / "Review" / "Card - review r1.docx").write_text("mine")
    third = review(_flyer(ws / "Submissions", "c.docx", "Dinner is at 5:00PM."), "Card")
    assert third.name == "Card (2) - review r1.docx" and (ws / "Review" / "Card - review r1.docx").read_text() == "mine"

def test_two_pieces_with_one_title_keep_their_own_names_in_every_round(ws):
    def review(name, time):
        prep = core.prepare(str(_flyer(ws / "Submissions", name, f"Doors open at {time}.")), str(ws))
        return Path(core.finish(prep["doc_id"], str(ws), mode="direct", title="Fall Fest")["review_copy"])

    assert review("north.docx", "6:30PM").name == "Fall Fest - review r1.docx"
    assert review("south.docx", "7:00PM").name == "Fall Fest (2) - review r1.docx"
    south = review("south.docx", "7:15PM")
    assert south.name == "Fall Fest (2) - review r2.docx"
    assert review("north.docx", "6:45PM").name == "Fall Fest - review r2.docx"
    changes = core.change_list(str(south), str(ws))
    assert Path(changes["change_list_file"]).name == "Fall Fest (2) - change list r2.docx" and "7:15pm" in changes["change_list"]


def test_the_change_list_skill_describes_the_real_file_names(ws):
    skill = (Path(__file__).resolve().parents[1] / "skills" / "change-list" / "SKILL.md").read_text()
    prep = core.prepare(str(_flyer(ws / "Submissions", "a.docx", "Join us at 6:30PM.")), str(ws))
    name = Path(core.finish(prep["doc_id"], str(ws), mode="direct", title="Card")["review_copy"]).name
    assert '"- review r"' in skill and "- review r" in name


def test_a_state_in_an_address_is_not_an_acronym():
    from copyreview import checks

    seg = {"id": 0, "kind": "paragraph", "all_caps": False, "text": "Write to 12 Oak St, Naperville, IL 60540 or ask the IL team."}
    found = checks.check_acronyms([{**seg, "text": seg["text"].split(" or ")[0]}])
    assert not found and checks.check_acronyms([seg])
