"""Words inside pictures placed in Word, PowerPoint and PDF files."""
from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from copyreview import core, pictures, review_copy  # noqa: E402

TYPO = "Join us Thursday, April 17, 2027\n\nRoamns 5:8"  # April 17, 2027 is a Saturday


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("COPY_REVIEW_DATA", str(tmp_path / "data"))
    (tmp_path / "ws" / "Submissions").mkdir(parents=True)
    return tmp_path / "ws"


def art(text="Join us", size=(900, 500), ink=(20, 20, 20), paper=(250, 240, 200), mode="RGB", fmt="PNG") -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new(mode, size, paper)
    ImageDraw.Draw(img).text((40, 60), text, fill=ink, font_size=60)
    out = io.BytesIO()
    img.save(out, fmt)
    return out.getvalue()


def word(ws, *parts, name="flyer.docx") -> Path:
    """str adds a paragraph, bytes a picture, a callable gets the document."""
    import docx

    d = docx.Document()
    for x in parts:
        if isinstance(x, str):
            d.add_paragraph(x)
        elif isinstance(x, bytes):
            d.add_picture(io.BytesIO(x), width=docx.shared.Inches(4))
        else:
            x(d)
    p = ws / "Submissions" / name
    d.save(str(p))
    return p


def read(path, ws, *words, second=None):
    """Prepare a piece, answering its pictures in order. Returns the final result."""
    first = core.prepare(str(path), str(ws))
    assert first["status"] == "read_pictures", first
    ids = [p["id"] for p in first["pictures"]]
    assert len(ids) == len(words)
    said = dict(zip(ids, words))
    return core.prepare(str(path), str(ws), picture_transcriptions=said, picture_transcriptions_2=second or said)


def rules(prep):
    return {f["rule_id"] for f in prep["engine_findings"]}


def finish(prep, ws, **kw):
    return core.finish(prep["doc_id"], str(ws), classification={"title": "Flyer"}, **kw)


def test_word_picture_words_are_checked_and_stay_on_the_change_list(ws):
    path = word(ws, "Fall Fest", "Come early.", art(), "See you there.")
    first = core.prepare(str(path), str(ws))
    assert Path(first["pictures"][0]["file"]).exists() and "engine_findings" not in first
    prep = read(path, ws, TYPO)
    assert "DAT-2" in rules(prep) and "SCR-5" in rules(prep)
    assert [s["text"] for s in prep["segments"]] == [
        "Fall Fest", "Come early.", "Join us Thursday, April 17, 2027", "Roamns 5:8", "See you there."]
    assert [bool(s.get("from_image")) for s in prep["segments"]] == [False, False, True, True, False]
    out = finish(prep, ws)
    assert not Path(first["pictures"][0]["file"]).exists()  # working files go when the review is done
    comments, _ = review_copy._docx_comments(Path(out["review_copy"]))
    ours = [c["text"] for c in comments.values()]
    assert any("In the picture, “Roamns" in t for t in ours)
    # The words aren't text in the copy. That must not read as "the reviewer already fixed it".
    changes = core.change_list(out["review_copy"], str(ws))
    assert "Roamns" in changes["change_list"] and "in a picture" in changes["change_list"]


def test_the_comment_sits_on_the_picture_not_on_the_same_words_in_the_text(ws):
    import docx

    path = word(ws, lambda d: d.add_paragraph("Roamns 5:8 ").add_run().add_picture(io.BytesIO(art()), width=docx.shared.Inches(3)))
    out = finish(read(path, ws, "Roamns 5:8"), ws)
    d = docx.Document(out["review_copy"])
    assert any("In the picture" in c.text for c in d.comments) and any("In the picture" not in c.text and "SCR-5" in c.text for c in d.comments)


def test_resolving_a_picture_note_counts_as_agreeing():
    f = {"id": "RP-1", "rule_id": "SCR-5", "quote": "Roamns", "message": "m", "in_picture": True}
    assert review_copy.comment_text({**f, "audience": "submitter"}).startswith("In the picture, “Roamns”: m")


def test_nothing_is_reviewed_until_every_picture_is_answered(ws):
    path = word(ws, "Hello.", art("One"), art("Two"))
    ids = [p["id"] for p in core.prepare(str(path), str(ws))["pictures"]]
    again = core.prepare(str(path), str(ws), picture_transcriptions={ids[0]: "One"})
    assert again["status"] == "read_pictures" and [p["id"] for p in again["pictures"]] == [ids[1]]
    done = core.prepare(str(path), str(ws), picture_transcriptions={ids[0]: "One", ids[1]: ""})
    assert done["status"] == "ready" and [s["text"] for s in done["segments"]] == ["Hello.", "One"]


def test_two_readings_that_disagree_get_a_second_look(ws):
    path = word(ws, "Hello.", art())
    pid = core.prepare(str(path), str(ws))["pictures"][0]["id"]
    out = core.prepare(str(path), str(ws), picture_transcriptions={pid: "Romans 5:8"}, picture_transcriptions_2={pid: "Roamns 5:8"})
    assert out["status"] == "check_transcription" and out["differences"][0]["picture"] == pid
    out = core.prepare(str(path), str(ws), picture_transcriptions={pid: "Romans 5:8"}, picture_transcriptions_2={pid: ""})
    assert out["status"] == "check_transcription"


def test_words_from_an_older_version_of_a_picture_are_not_reused(ws):
    path = word(ws, "Hello.", art("Old"))
    old = core.prepare(str(path), str(ws))["pictures"][0]["id"]
    word(ws, "Hello.", art("New"))
    assert core.prepare(str(path), str(ws), picture_transcriptions={old: "Old"})["status"] == "read_pictures"


def test_the_same_picture_twice_is_read_once_and_icons_and_blanks_are_skipped(ws):
    import docx

    from PIL import Image

    blank = io.BytesIO()
    Image.new("RGB", (900, 500), (10, 90, 200)).save(blank, "PNG")
    path = word(ws, "Hello.", art(), art(), blank.getvalue(),
                lambda d: d.add_picture(io.BytesIO(art("icon")), width=docx.shared.Inches(0.4)))
    assert len(core.prepare(str(path), str(ws))["pictures"]) == 1


def test_pictures_in_headers_shapes_and_cropped_pictures(ws):
    import docx
    from PIL import Image

    def header(d):
        d.sections[0].header.paragraphs[0].add_run().add_picture(io.BytesIO(art("Header art")), width=docx.shared.Inches(3))

    def cropped(d):
        d.add_picture(io.BytesIO(art("Cropped", size=(1000, 500))), width=docx.shared.Inches(3))
        blip = d.element.body.findall(".//" + pictures.A + "blip")[-1]
        rect = blip.getparent().makeelement(pictures.A + "srcRect", {"r": "50000"})
        blip.addnext(rect)

    path = word(ws, "Hello.", header, cropped)
    out = core.prepare(str(path), str(ws))
    assert [p.get("where") for p in out["pictures"]] == [None, "the header"]
    assert Image.open(out["pictures"][0]["file"]).size == (500, 500)  # words cropped out of view aren't read
    said = {p["id"]: "Roamns 5:8" if p.get("where") else "" for p in out["pictures"]}
    result = finish(core.prepare(str(path), str(ws), picture_transcriptions=said), ws)
    assert any("In the header: In the picture" in c.text for c in docx.Document(result["review_copy"]).comments)


def test_light_lettering_on_a_clear_background_can_be_seen(ws):
    from PIL import Image

    path = word(ws, "Hello.", art("White words", ink=(255, 255, 255, 255), paper=(0, 0, 0, 0), mode="RGBA"))
    img = Image.open(core.prepare(str(path), str(ws))["pictures"][0]["file"]).convert("L")
    lo, hi = img.getextrema()
    assert hi - lo > 150


def test_a_picture_that_cannot_be_read_is_named_in_the_review(ws):
    import docx

    def broken(d):
        d.add_picture(io.BytesIO(art("x")), width=docx.shared.Inches(3))
        rid = d.element.body.findall(".//" + pictures.A + "blip")[-1].get(pictures.R + "embed")
        d.part.rels[rid].target_part._blob = b"\x01\x00\x00\x00 not a picture"

    path = word(ws, "Hello.", broken, art("Tiny"))
    prep = read(path, ws, "unreadable")
    assert len(prep["pictures_not_read"]) == 2
    out = finish(prep, ws)
    note = next(c.text for c in docx.Document(out["review_copy"]).comments if "Scorecard" in c.text)
    assert "Read by eye" in note and "can't open" in note and "too small or blurry" in note and "Read by eye" in out["pictures_not_read"]


def test_only_so_many_pictures_are_read_and_the_rest_are_named(ws, monkeypatch):
    monkeypatch.setattr(pictures, "MAX_PICTURES", 2)
    path = word(ws, "Hello.", art("a"), art("b"), art("c"))
    prep = read(path, ws, "a", "b")
    assert pictures.TOO_MANY in prep["pictures_not_read"][0]["why"]


def test_powerpoint_slide_that_is_all_picture(ws):
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    for n in range(2):
        s = prs.slides.add_slide(prs.slide_layouts[5])
        s.shapes.title.text = f"Welcome {n + 1}"
        if n == 0:
            g = s.shapes.add_group_shape()
            g.shapes.add_picture(io.BytesIO(art()), 0, 0, Inches(5))
    path = ws / "Submissions" / "slides.pptx"
    prs.save(str(path))
    prep = read(path, ws, TYPO)
    assert [(s["text"][:9], s["page"]) for s in prep["segments"]] == [("Welcome 1", 1), ("Join us T", 1), ("Roamns 5:", 1), ("Welcome 2", 2)]
    assert {"DAT-2", "SCR-5"} <= rules(prep)
    out = finish(prep, ws)
    import docx

    text = [p.text for p in docx.Document(out["review_copy"]).paragraphs]
    assert text.count("Words in a picture:") == 1 and text.count("Slide 1") == 1 and "Roamns 5:8" in text
    assert "slide 1" in core.change_list(out["review_copy"], str(ws))["change_list"]


def pdf(ws, build, pages=1, name="flyer.pdf") -> Path:
    import pymupdf

    doc = pymupdf.open()
    for n in range(pages):
        build(doc.new_page(width=500, height=700), n)
    path = ws / "Submissions" / name
    doc.save(str(path))
    return path


def test_pdf_picture_is_shown_without_the_live_text_around_and_over_it(ws):
    import pymupdf
    from PIL import Image

    def build(page, n):
        page.insert_image(pymupdf.Rect(50, 50, 450, 272), stream=art("", paper=(200, 220, 250)) if n else art("", size=(900, 500)))
        page.insert_image(pymupdf.Rect(50, 300, 450, 522), stream=art("Roamns 5:8"))
        page.insert_text((60, 150), "Live text over the photo", fontsize=20)
        page.insert_text((60, 650), "Fall Fest", fontsize=20)

    path = pdf(ws, build)
    first = core.prepare(str(path), str(ws))
    assert len(first["pictures"]) == 1  # one page, one picture, however many images it is cut into
    img = Image.open(first["pictures"][0]["file"]).convert("L")
    scale = img.width / 408
    top = img.crop((0, 0, img.width, int(230 * scale)))
    low = img.crop((0, int(250 * scale), img.width, img.height))
    ink = lambda im: sum(im.point(lambda v: 255 if v < 110 else 0).histogram()[255:])
    assert ink(top) == 0 and ink(low) > 500
    prep = read(path, ws, "Roamns 5:8")
    assert "SCR-5" in rules(prep)
    out = finish(prep, ws)
    page = pymupdf.open(out["review_copy"])[0]
    assert "Live text over the photo" in page.get_text()  # the church's own file is untouched
    spots = [tuple(round(v) for v in a.rect) for a in page.annots() if a.type[1] == "Text"]
    assert len(set(spots)) == len(spots)  # no note hides under another, or under the scorecard
    note = next(a for a in page.annots() if "In the picture" in a.info["content"])
    assert 40 < note.rect.y0 < 530 and "in a picture" in core.change_list(out["review_copy"], str(ws))["change_list"]


LETTERS = {  # straight-sided capitals, as corner points on a 4 x 6 grid
    "L": [(0, 0), (1, 0), (1, 5), (4, 5), (4, 6), (0, 6)], "I": [(0, 0), (1, 0), (1, 6), (0, 6)],
    "F": [(0, 0), (4, 0), (4, 1), (1, 1), (1, 2), (3, 2), (3, 3), (1, 3), (1, 6), (0, 6)],
    "E": [(0, 0), (4, 0), (4, 1), (1, 1), (1, 2), (3, 2), (3, 3), (1, 3), (1, 5), (4, 5), (4, 6), (0, 6)],
}


def outlined(page, text):
    """Type turned into shapes, one path per letter, the way design software exports it. O is drawn with curves."""
    for i, ch in enumerate(text):
        shape, x = page.new_shape(), 60 + i * 50
        if ch == "O":
            for r in (18, 9):
                shape.draw_oval((x + 20 - r, 130 - r, x + 20 + r, 130 + r))
        else:
            shape.draw_polyline([(x + px * 9, 100 + py * 9) for px, py in LETTERS[ch] + LETTERS[ch][:1]])
        shape.finish(fill=(0, 0, 0), color=None, even_odd=True)
        shape.commit()


@pytest.mark.parametrize("text", ["LIFE", "FEEL", "LOOFOOO"])
def test_pdf_lettering_drawn_as_shapes_is_a_picture_too(ws, text):
    from PIL import Image

    def build(page, n):
        page.insert_text((60, 650), "Fall Fest", fontsize=20)
        outlined(page, text)

    out = core.prepare(str(pdf(ws, build)), str(ws))
    assert out["status"] == "read_pictures"
    img = Image.open(out["pictures"][0]["file"]).convert("L")
    dark = img.point(lambda v: 255 if v < 100 else 0).getbbox()
    assert dark[0] > 5 and dark[2] < img.width - 5  # no letter is cut off at either end


def test_pdf_plain_pages_rules_and_repeated_logos_ask_little(ws):
    import pymupdf

    def build(page, n):
        page.insert_text((60, 650), f"Page number {n + 1} of the booklet", fontsize=20)
        page.draw_rect(pymupdf.Rect(20, 20, 480, 60), fill=(0.9, 0.2, 0.2), radius=0.2)
        if n:
            page.insert_image(pymupdf.Rect(50, 100, 250, 211), stream=art("Logo"))

    assert len(core.prepare(str(pdf(ws, build, pages=5)), str(ws))["pictures"]) == 1
    plain = pdf(ws, lambda page, n: page.insert_text((60, 90), "Just words."), name="plain.pdf")
    assert core.prepare(str(plain), str(ws))["status"] == "ready"


def test_scan_with_hidden_text_is_not_read_again(ws):
    import pymupdf

    def build(page, n):
        page.insert_image(page.rect, stream=art("Scanned page"))
        page.insert_text((60, 90), "Scanned page", render_mode=3)

    assert core.prepare(str(pdf(ws, build)), str(ws))["status"] == "ready"


def test_notes_about_the_file_do_not_quote_a_picture(ws):
    path = word(ws, "Hello there.", art())
    prep = read(path, ws, "“Taste and see”")
    alt = next(f for f in prep["engine_findings"] if f["rule_id"] == "ACC-1")
    assert alt["quote"] == "Hello there."


def test_a_time_range_keeps_its_start():
    from copyreview import checks
    from copyreview.parse import _segment

    times = lambda text: checks.extract_facts([_segment(0, text, "", "body")])["times"]
    assert times("Doors 5:30-8:00 PM, then 9 AM - 10 AM, then 7pm.") == ["5:30-8:00 PM", "9 AM - 10 AM", "7pm"]


def test_a_page_with_no_text_in_a_pdf_that_has_some_is_read(ws):
    import pymupdf

    def build(page, n):
        if n == 0:
            page.insert_text((60, 90), "Page one.")
        elif n == 1:
            page.insert_image(page.rect, stream=art("Roamns 5:8"))

    path = pdf(ws, build, pages=3)  # the last page is blank
    prep = read(path, ws, "Roamns 5:8")
    assert "SCR-5" in rules(prep) and prep["pages_needing_transcription"] == []
    assert [s["page"] for s in prep["segments"]] == [1, 2]


def test_a_turned_and_cropped_page_shows_no_live_text(ws):
    import pymupdf
    from PIL import Image

    def build(page, n):
        page.insert_image(pymupdf.Rect(50, 50, 450, 272), stream=art(""))
        page.insert_text((60, 150), "Live words", fontsize=30)
        page.insert_text((60, 500), "Live below", fontsize=30)
        page.set_cropbox(pymupdf.Rect(20, 20, 480, 600))
        page.set_rotation(90)

    out = core.prepare(str(pdf(ws, build)), str(ws))
    assert out["status"] == "read_pictures"
    dark = Image.open(out["pictures"][0]["file"]).convert("L").point(lambda v: 255 if v < 100 else 0).getbbox()
    assert dark is None


def test_a_photo_cut_into_small_tiles_is_one_picture(ws):
    import pymupdf

    def build(page, n):
        page.insert_text((60, 650), "Fall Fest", fontsize=20)
        for i in range(50):
            x, y = 10 + (i % 10) * 48, 10 + (i // 10) * 48
            page.insert_image(pymupdf.Rect(x, y, x + 48, y + 48), stream=art(str(i), size=(100, 100)))

    assert len(core.prepare(str(pdf(ws, build)), str(ws))["pictures"]) == 1


def test_words_as_bright_as_their_background_and_mixed_clear_art(ws):
    from PIL import Image, ImageDraw

    same = art("Red on green", ink=(200, 0, 0), paper=(0, 102, 0))
    mixed = Image.new("RGBA", (900, 500), (0, 0, 0, 0))
    ImageDraw.Draw(mixed).text((40, 60), "White words", fill=(255, 255, 255, 255), font_size=60)
    ImageDraw.Draw(mixed).rectangle((0, 250, 900, 480), fill=(90, 0, 0, 255))
    out = io.BytesIO()
    mixed.save(out, "PNG")
    pics = core.prepare(str(word(ws, "Hello.", same, out.getvalue())), str(ws))["pictures"]
    assert len(pics) == 2
    lo, hi = Image.open(pics[1]["file"]).convert("L").crop((0, 0, 900, 240)).getextrema()
    assert hi - lo > 100


def slides(ws, *each) -> Path:
    from pptx import Presentation

    prs = Presentation()
    for n, build in enumerate(each, 1):
        s = prs.slides.add_slide(prs.slide_layouts[5])
        s.shapes.title.text = f"Welcome {n}"
        build(s)
    path = ws / "Submissions" / "deck.pptx"
    prs.save(str(path))
    return path


def test_powerpoint_icons_do_not_use_up_the_limit(ws, monkeypatch):
    from lxml import etree
    from pptx.util import Inches

    monkeypatch.setattr(pictures, "MAX_PICTURES", 2)

    def icons(s):
        for i in range(4):
            pic = s.shapes.add_picture(io.BytesIO(art(str(i))), 0, 0, Inches(0.4))
            c = pic._element.nvPicPr.cNvPr  # what PowerPoint itself writes before the picture's size
            c.append(etree.fromstring(f'<a:extLst xmlns:a="{pictures.A[1:-1]}"><a:ext uri="x"/></a:extLst>'))

    path = slides(ws, icons, lambda s: s.shapes.add_picture(io.BytesIO(art()), 0, 0, Inches(5)))
    assert [p["where"] for p in core.prepare(str(path), str(ws))["pictures"]] == ["slide 2"]


def test_a_picture_on_three_slides_is_read_once_and_reported_on_all_of_them(ws):
    from pptx.util import Inches

    path = slides(ws, *[lambda s: s.shapes.add_picture(io.BytesIO(art()), 0, 0, Inches(5))] * 3)
    out = finish(read(path, ws, "Roamns 5:8"), ws)
    line = next(x for x in core.change_list(out["review_copy"], str(ws))["change_list"].splitlines() if "Roamns" in x)
    assert all(f"slide {n}" in line for n in (1, 2, 3))


def test_powerpoint_template_art_and_object_previews(ws):
    from lxml import etree
    from pptx.util import Inches

    def template(s):
        rid = s.slide_layout.part.relate_to(s.part.package.get_or_add_image_part(io.BytesIO(art("Template")))
                                            , "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image")
        pic = s.shapes.add_picture(io.BytesIO(art("Other")), 0, 0, Inches(5))._element
        s.shapes._spTree.remove(pic)
        next(pic.iter(pictures.A + "blip")).set(pictures.R + "embed", rid)
        s.slide_layout.shapes._spTree.append(pic)

    def preview(s):
        pic = s.shapes.add_picture(io.BytesIO(art("Preview")), 0, 0, Inches(5))._element
        mc = "http://schemas.openxmlformats.org/markup-compatibility/2006"
        alt = etree.fromstring(f'<mc:AlternateContent xmlns:mc="{mc}"><mc:Choice/><mc:Fallback/></mc:AlternateContent>')
        pic.addprevious(alt)
        alt[1].append(pic)

    out = core.prepare(str(slides(ws, template, preview)), str(ws))
    assert [p["where"] for p in out["pictures"]] == ["the background of slide 1", "slide 2"]


def test_a_damaged_header_does_not_fail_the_review(ws):
    path = word(ws, "Hello.", lambda d: setattr(d.sections[0].header.paragraphs[0], "text", "Top"))
    import zipfile

    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    import re

    rels = "word/_rels/document.xml.rels"
    parts[rels] = re.sub(rb'<Relationship [^>]*relationships/header"[^>]*/>', b"", parts[rels])
    with zipfile.ZipFile(path, "w") as z:
        for n, b in parts.items():
            z.writestr(n, b)
    assert core.prepare(str(path), str(ws))["status"] == "ready"


def test_a_logo_over_different_tables_is_read_once(ws):
    import pymupdf

    def build(page, n):
        page.insert_image(pymupdf.Rect(380, 30, 580, 141), stream=art("Maple Grove"))
        page.insert_text((60, 650), f"Page {n}", fontsize=20)
        page.draw_rect(pymupdf.Rect(40, 200 + 50 * n, 560, 220 + 50 * n), fill=(0.8, 0.8, 0.8))

    assert len(core.prepare(str(pdf(ws, build, pages=3)), str(ws))["pictures"]) == 1


def test_a_huge_file_stops_being_opened_and_one_picture_is_opened_once(ws, monkeypatch):
    opened = []
    real = pictures._flat
    monkeypatch.setattr(pictures, "_flat", lambda img, crop=(0, 0, 0, 0): opened.append(1) or real(img, crop))
    monkeypatch.setattr(pictures, "MAX_OPENED", 3)
    same = art("Same")
    out = core.prepare(str(word(ws, "Hello.", same, same, same, *[art(str(i)) for i in range(6)])), str(ws))
    assert len(opened) == 3 and len(out["pictures"]) == 3
    assert core.prepare(str(ws / "Submissions" / "flyer.docx"), str(ws))["pictures"][0]["id"] == out["pictures"][0]["id"]


def test_a_repeated_picture_does_not_hide_a_different_mistake(ws):
    from pptx.util import Inches

    def last(s):
        s.shapes.add_picture(io.BytesIO(art()), 0, 0, Inches(5))
        s.shapes.title.text = "Galations 2:20"

    path = slides(ws, *[lambda s: s.shapes.add_picture(io.BytesIO(art()), 0, 0, Inches(5))] * 3, last)
    found = [f for f in read(path, ws, "Roamns 5:8")["engine_findings"] if f["rule_id"] == "SCR-5"]
    assert [f["quote"].split()[0] for f in found].count("Roamns") == 3
    assert "Galations" in " ".join(f["quote"] for f in found)
    assert "1 more place" in " ".join(f["message"] for f in found if "Roamns" in f["quote"])


def test_a_picture_in_a_word_text_box_is_found_once(ws):
    from lxml import etree

    def box(d):
        d.add_picture(io.BytesIO(art()), width=914400 * 4)
        inner = d.paragraphs[-1]._p
        outer = d.add_paragraph()._p
        holder = etree.SubElement(etree.SubElement(outer, pictures.W + "r"), pictures.W + "txbxContent")
        holder.append(inner)

    prep = read(word(ws, "Hello.", box), ws, "Roamns 5:8")
    assert len([s for s in prep["segments"] if s["text"] == "Roamns 5:8"]) == 1


def test_pages_that_are_all_picture_are_all_read_and_noted_on_their_own_page(ws, monkeypatch):
    monkeypatch.setattr(pictures, "MAX_PICTURES", 1)

    def build(page, n):
        if n == 0:
            page.insert_text((60, 90), "Cover")
        else:
            page.insert_image(page.rect, stream=art(f"Page {n}"))

    prep = read(pdf(ws, build, pages=5), ws, *["Roamns 5:8"] * 4)
    assert not prep.get("pictures_not_read")
    assert sorted({s["page"] for s in prep["segments"]}) == [1, 2, 3, 4, 5]
    pages = {s["id"]: s["page"] for s in prep["segments"]}
    low = [f for f in prep["engine_findings"] if "page 2" in f["message"]]
    assert low and all(pages[f["segment_id"]] == 2 for f in low)


def test_a_page_whose_only_words_are_a_typed_note_is_read(ws):
    import pymupdf

    def build(page, n):
        if n == 0:
            page.insert_text((60, 90), "Cover")
        else:
            page.add_freetext_annot(pymupdf.Rect(50, 50, 400, 120), "Roamns 5:8", fontsize=30)

    prep = core.prepare(str(pdf(ws, build, pages=2)), str(ws))
    assert "SCR-5" in rules(prep)  # a typed note is text already


def test_the_largest_pictures_are_read_first_and_a_repeated_logo_is_no_burden(ws, monkeypatch):
    import pymupdf
    from docx.shared import Inches

    monkeypatch.setattr(pictures, "MAX_PICTURES", 1)
    monkeypatch.setattr(pictures, "MAX_OPENED", 2)
    small = lambda d: d.add_picture(io.BytesIO(art("Small photo")), width=Inches(1))
    path = word(ws, "Hello.", small, art("Sunday 10 AM"))
    prep = core.prepare(str(path), str(ws))
    assert [p["id"].split("-")[0] for p in prep["pictures"]] == ["2"]

    def build(page, n):
        page.insert_text((60, 650), f"Page {n}", fontsize=20)
        page.insert_image(pymupdf.Rect(100, 100, 400, 266), stream=art("Logo"))

    prep = read(pdf(ws, build, pages=5), ws, "Maple Grove")
    assert not prep.get("pictures_not_read")


def test_template_art_a_slide_hides_is_not_read(ws):
    from pptx.util import Inches

    def template(s):
        rid = s.slide_layout.part.relate_to(
            s.part.package.get_or_add_image_part(io.BytesIO(art("Template"))),
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image")
        pic = s.shapes.add_picture(io.BytesIO(art("Other")), 0, 0, Inches(5))._element
        next(pic.iter(pictures.A + "blip")).set(pictures.R + "embed", rid)
        s.slide_layout.shapes._spTree.append(pic)
        s._element.set("showMasterSp", "0")

    assert core.prepare(str(slides(ws, template)), str(ws))["status"] == "ready"
