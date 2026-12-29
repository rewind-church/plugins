"""Words in Word and PowerPoint charts and SmartArt. They are text in the file, so nobody reads them by eye."""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from lxml import etree
from test_pictures import art, finish, rules, word, ws  # noqa: F401 - ws is a fixture

from copyreview import core, gate, pictures, review_copy

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
DGM = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WPD = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
WNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CNS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
CXNS = "http://schemas.microsoft.com/office/drawing/2014/chartex"
C15 = "http://schemas.microsoft.com/office/drawing/2012/chart"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"


def deck(ws, categories, series=(("Attendance", (3, 4)),), title="Weekend attendance", legend=True, kind="COLUMN_CLUSTERED"):
    """A PowerPoint file with a chart, built the way PowerPoint stores one (embedded workbook and all)."""
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "How we're growing"
    data = CategoryChartData()
    data.categories = categories
    for name, values in series:
        data.add_series(name, values)
    chart = slide.shapes.add_chart(getattr(XL_CHART_TYPE, kind), Inches(1), Inches(1.5), Inches(8), Inches(5), data).chart
    chart.has_legend = legend
    chart.has_title = bool(title)
    if title:
        chart.chart_title.text_frame.text = title
    path = ws / "Submissions" / "deck.pptx"
    prs.save(str(path))
    return path


def chart_xml(ws, *args, **kw) -> bytes:
    from pptx import Presentation

    slide = Presentation(str(deck(ws, *args, **kw))).slides[0]
    return next(s.chart.part.blob for s in slide.shapes if s.has_chart)


def smartart_xml(*nodes) -> bytes:
    """(id, parent, order, words). Points are stored in the order given, which isn't the order shown."""
    pts = "".join(f'<dgm:pt modelId="{i}"><dgm:prSet/><dgm:spPr/><dgm:t><a:bodyPr/><a:p><a:r><a:t>{w}</a:t></a:r></a:p></dgm:t></dgm:pt>'
                  for i, _, _, w in nodes)
    cxn = "".join(f'<dgm:cxn modelId="c{i}" srcId="{p}" destId="{i}" srcOrd="{o}" destOrd="0"/>' for i, p, o, _ in nodes)
    return (f'<dgm:dataModel xmlns:dgm="{DGM}" xmlns:a="{A}"><dgm:ptLst><dgm:pt modelId="0" type="doc"/>{pts}'
            f'</dgm:ptLst><dgm:cxnLst>{cxn}</dgm:cxnLst></dgm:dataModel>').encode()


def placed(blob: bytes, kind="chart", fallback: bytes | None = None, where=None):
    """Adds a chart or SmartArt graphic to a Word document, in a paragraph of its own."""
    def add(d):
        home = where(d) if where else d
        part = home.part
        folder, name = ("charts", "chart") if kind != "diagram" else ("diagrams", "data")
        n = len([r for r in part.rels.values() if "charts/" in str(r.target_ref) or "diagrams/" in str(r.target_ref)]) + 1
        target = Part(PackURI(f"/word/{folder}/{name}{n}.xml"), "application/xml", blob, part.package)
        rid = part.relate_to(target, f"{RELS}/{'diagramData' if kind == 'diagram' else 'chart'}")
        inner = {"chart": f'<c:chart xmlns:c="{CNS}" r:id="{rid}"/>', "newer": f'<cx:chart xmlns:cx="{CXNS}" r:id="{rid}"/>',
                 "diagram": f'<dgm:relIds xmlns:dgm="{DGM}" r:dm="{rid}"/>'}[kind]
        drawing = (f'<w:drawing><wp:inline xmlns:wp="{WPD}"><wp:extent cx="5000000" cy="3000000"/><wp:docPr id="{n}" name="g{n}"/>'
                   f'<a:graphic xmlns:a="{A}"><a:graphicData uri="{kind}">{inner}</a:graphicData></a:graphic></wp:inline></w:drawing>')
        p = home.add_paragraph()
        run = etree.fromstring(f'<w:r xmlns:w="{WNS}" xmlns:r="{RELS}">{drawing}</w:r>')
        if fallback:
            p.add_run().add_picture(io.BytesIO(fallback), width=3000000)
            picture = p.runs[0]._r[0]
            both = etree.SubElement(run, f"{{{MC}}}AlternateContent")
            etree.SubElement(both, f"{{{MC}}}Choice", Requires="cx1").append(run[0])
            etree.SubElement(both, f"{{{MC}}}Fallback").append(picture)
        p._p.append(run)
    return add


def words(prep, picture_too=False):
    return [s["text"] for s in prep["segments"]]


def test_powerpoint_chart_words_are_checked_without_reading_anything(ws):
    path = deck(ws, ["Roamns 5:8", "Thursday, April 17, 2027"], title="Weekend attendence")
    prep = core.prepare(str(path), str(ws))
    assert prep["status"] == "ready"
    assert words(prep) == ["How we're growing", "Weekend attendence", "Attendance", "Roamns 5:8", "Thursday, April 17, 2027"]
    assert {"SCR-5", "DAT-2"} <= rules(prep)
    done = finish(prep, ws)
    import docx

    copy = docx.Document(done["review_copy"])
    text = "\n".join(p.text for p in copy.paragraphs)
    assert "Words in a chart:" in text and "picture" not in text
    notes = [c.text for c in copy.comments]
    assert any("In the chart, “Roamns 5:8”" in n for n in notes)
    assert "in a chart" in core.change_list(done["review_copy"], str(ws))["change_list"]


def test_an_untouched_note_on_a_word_chart_stays_open_and_sits_on_the_chart(ws):
    path = word(ws, "Our groups", placed(chart_xml(ws, ["Roamns 5:8", "Psalm 23"])), "Roamns is a word in this line too.")
    prep = core.prepare(str(path), str(ws))
    done = finish(prep, ws)
    record = next(p for p in (ws / "Review").rglob("*.json") if p.parent.name == "findings")
    saved = next(f for f in json.loads(record.read_text())["findings"] if f["quote"] == "Roamns 5:8")
    assert saved["in_picture"] == "chart" and saved["audience"] == "submitter"
    got = review_copy.read_decisions(Path(done["review_copy"]), [saved])
    assert got["decisions"][saved["id"]] == "accepted_silent"
    import docx

    copy = docx.Document(done["review_copy"])
    n = next(c.comment_id for c in copy.comments if "Roamns 5:8" in c.text)
    start = next(e for e in copy.element.body.iter(f"{{{WNS}}}commentRangeStart") if e.get(f"{{{WNS}}}id") == str(n))
    assert next(start.getparent().iter(f"{{{CNS}}}chart"), None) is not None


@pytest.mark.parametrize("saved,said", [(True, "in a picture"), ("picture", "in a picture"), ("diagram", "in a diagram")])
def test_reviews_saved_before_charts_still_say_picture(saved, said):
    assert gate.location({"in_picture": saved, "page": 2}) == f"page 2, {said}"


def test_ordinary_chart_labels_raise_nothing(ws):
    labels = ["25 to 34 years old", "65 years and older", "4 or more times a month", "2027"]
    prep = core.prepare(str(deck(ws, labels, [("Men", (1, 2, 3, 4)), ("Women", (2, 3, 4, 5))])), str(ws))
    assert prep["engine_findings"] == []
    assert words(prep)[2:] == ["Men", "Women", *labels[:3]]  # each once, and no bare numbers


def said(xml: bytes, kind="chart") -> list[str]:
    root = etree.fromstring(xml)
    return pictures._chart_words(root) if kind == "chart" else pictures._diagram_words(root)


def edit(xml: bytes, find: str, put: str) -> bytes:
    assert xml.count(find.encode()) >= 1, find
    return xml.replace(find.encode(), put.encode(), 1)


def test_names_and_labels_the_chart_keeps_to_itself_are_left_out(ws):
    one, two = [("Hidden", (1, 2))], [("Hidden", (1, 2)), ("Other", (2, 3))]
    cats = ["Kids", "Students"]
    assert "Hidden" in said(chart_xml(ws, cats, two))  # in the legend
    assert "Hidden" not in said(chart_xml(ws, cats, two, legend=False))
    bare = chart_xml(ws, cats, one, title="", legend=False)
    assert "Hidden" not in said(bare)  # PowerPoint was told to show no title
    assert "Hidden" in said(edit(bare, '<c:autoTitleDeleted val="1"/>', '<c:autoTitleDeleted val="0"/>'))
    assert "Hidden" not in said(chart_xml(ws, cats, one, legend=False))  # it has a title of its own
    assert "Hidden" not in said(chart_xml(ws, cats, one, kind="PIE"))  # a pie's legend lists its slices
    quiet = chart_xml(ws, cats, two, legend=False)
    for shown in ('<c:dTable><c:showHorzBorder val="1"/></c:dTable>', '<c:dLbls><c:showSerName val="1"/></c:dLbls>'):
        assert "Hidden" in said(edit(quiet, "</c:plotArea>", shown + "</c:plotArea>"))
    assert "Kids" in said(quiet)
    axis = quiet[quiet.index(b"<c:catAx>"):quiet.index(b"</c:catAx>")]
    assert "Kids" not in said(quiet.replace(axis, axis.replace(b'<c:delete val="0"/>', b'<c:delete val="1"/>')))
    assert "Kids" not in said(quiet.replace(axis, re.sub(b'<c:tickLblPos val="[a-zA-Z]+"/>', b'<c:tickLblPos val="none"/>', axis)))
    assert "Kids" in said(chart_xml(ws, cats, one, kind="PIE")) and "Kids" not in said(chart_xml(ws, cats, one, kind="PIE", legend=False))
    depth = '<c:serAx><c:delete val="0"/></c:serAx>'
    assert "Hidden" in said(edit(quiet, "</c:plotArea>", depth + "</c:plotArea>"))
    filtered = f'<c:extLst><c:ext><x:filteredBarSeries xmlns:x="{C15}"><x:ser><c:tx><c:strRef><c:strCache><c:pt idx="0"><c:v>Gone</c:v></c:pt></c:strCache></c:strRef></c:tx></x:ser></x:filteredBarSeries></c:ext></c:extLst>'
    assert "Gone" not in said(edit(chart_xml(ws, cats, two), "</c:barChart>", filtered + "</c:barChart>"))


def test_labels_in_levels_from_cells_and_on_trend_lines_are_read(ws):
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE

    data = CategoryChartData()
    group = data.add_category("Weekend")
    group.add_sub_category("Vollunteers")
    group.add_sub_category("Guests")
    data.add_series("Attendance", (1, 2))

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, 5000000, 4000000, data)
    path = ws / "Submissions" / "levels.pptx"
    prs.save(str(path))
    assert {"Weekend", "Vollunteers", "Guests"} <= set(words(core.prepare(str(path), str(ws))))

    label = (f'<c:dLbls><c:dLbl><c:idx val="0"/><c:tx><c:rich><a:p xmlns:a="{A}"><a:fld type="CELLRANGE"><a:t>[CELLRANGE]</a:t></a:fld>'
             '<a:r><a:t> this year</a:t></a:r></a:p></c:rich></c:tx></c:dLbl></c:dLbls>'
             f'<x:showDataLabelsRange xmlns:x="{C15}" val="1"/><x:dlblRangeCache xmlns:x="{C15}"><c:pt idx="0"><c:v>Roamns 5:8</c:v></c:pt></x:dlblRangeCache>'
             '<c:trendline><c:name>Growth trend</c:name></c:trendline>')
    got = said(edit(chart_xml(ws, ["Kids"], [("Attendance", (1,))]), "</c:ser>", label + "</c:ser>"))
    assert {" this year", "Roamns 5:8", "Growth trend"} <= set(got) and not any("CELLRANGE" in w for w in got)


def test_a_newer_charts_series_name_counts_only_when_it_shows():
    chart = (f'<cx:chartSpace xmlns:cx="{CXNS}"><cx:chart><cx:title><cx:tx><cx:txData><cx:v>Steps</cx:v></cx:txData></cx:tx></cx:title>'
             '<cx:plotArea><cx:series><cx:tx><cx:txData><cx:v>Series 1</cx:v></cx:txData></cx:tx></cx:series></cx:plotArea>%s</cx:chart></cx:chartSpace>')
    assert said((chart % "").encode()) == ["Steps"]
    assert said((chart % "<cx:legend/>").encode()) == ["Steps", "Series 1"]
    axis = ('<cx:axis hidden="1"><cx:catScaling/></cx:axis><cx:strDim><cx:lvl><cx:pt>Visited</cx:pt></cx:lvl></cx:strDim>'
            '<cx:visibility categoryName="%s"/>')
    assert said((chart % (axis % 0)).encode()) == ["Steps"]
    assert said((chart % (axis % 1)).encode()) == ["Steps", "Visited"]


def test_a_word_split_by_formatting_stays_whole_and_axis_titles_count(ws):
    from pptx import Presentation

    path = deck(ws, ["Kids", "Students"])
    prs = Presentation(str(path))
    chart = next(s.chart for s in prs.slides[0].shapes if s.has_chart)
    chart.value_axis.has_title = True
    p = chart.value_axis.axis_title.text_frame.paragraphs[0]
    p.add_run().text, p.add_run().text = "Volun", "teers"
    prs.save(str(path))
    assert "Volunteers" in words(core.prepare(str(path), str(ws)))


def test_smartart_reads_in_the_order_it_shows(ws):
    xml = smartart_xml(("b", "0", 1, "Serve"), ("a1", "a", 0, "Come any Sunday, 9:00 AM"), ("a", "0", 0, "Visit"))
    path = word(ws, "Next steps", placed(xml, "diagram"), "See you soon.")
    prep = core.prepare(str(path), str(ws))
    assert words(prep) == ["Next steps", "Visit", "Come any Sunday, 9:00 AM", "Serve", "See you soon."]
    finding = next(f for f in prep["engine_findings"] if "9:00" in f["quote"])
    assert finding["segment_id"] == 2


def test_smartart_keeps_phone_numbers_and_times_and_skips_empty_prompts(ws):
    xml = smartart_xml(("a", "0", 0, "(602) 555-1234"), ("b", "0", 1, "9:00"), ("c", "0", 2, "[Text]"))
    xml = xml.replace(b'<dgm:pt modelId="c"><dgm:prSet/>', b'<dgm:pt modelId="c"><dgm:prSet phldrT="[Text]" phldr="1"/>')
    xml = edit(xml, '<dgm:pt modelId="b"><dgm:prSet/>', '<dgm:pt modelId="b"><dgm:prSet phldrT="9:00"/>')  # typed over a prompt
    prep = core.prepare(str(word(ws, "Call us", placed(xml, "diagram"))), str(ws))
    assert words(prep) == ["Call us", "(602) 555-1234", "9:00"] and "PHN-1" in rules(prep)


def test_a_sentence_in_smartart_is_checked_as_a_sentence(ws):
    xml = smartart_xml(("a", "0", 0, "25 people were baptized this weekend."))
    assert "NUM-2" in rules(core.prepare(str(word(ws, "News", placed(xml, "diagram"))), str(ws)))


def test_a_picture_inside_smartart_or_behind_a_chart_is_read(ws):
    def filled(xml, kind):
        def add(d):
            placed(xml, kind)(d)
            part = next(r.target_part for r in d.part.rels.values() if "charts/" in str(r.target_ref) or "diagrams/" in str(r.target_ref))
            image = d.part.package.get_or_add_image_part(io.BytesIO(art()))
            rid = part.relate_to(image, RT.IMAGE)
            fill = f'<a:blipFill xmlns:a="{A}"><a:blip xmlns:r="{RELS}" r:embed="{rid}"/></a:blipFill>'.encode()
            end = part.blob.rindex(b"</")
            part._blob = part.blob[:end] + fill + part.blob[end:]
        return add
    for n, (xml, kind) in enumerate([(smartart_xml(("a", "0", 0, "Visit")), "diagram"), (chart_xml(ws, ["Kids"], [("A", (1,))]), "chart")]):
        first = core.prepare(str(word(ws, "Hello.", filled(xml, kind), name=f"{n}.docx")), str(ws))
        assert first["status"] == "read_pictures" and len(first["pictures"]) == 1


def test_a_broken_newer_chart_falls_back_to_its_backup_picture(ws):
    first = core.prepare(str(word(ws, "Hello.", placed(b"<broken", "newer", fallback=art()))), str(ws))
    assert first["status"] == "read_pictures" and len(first["pictures"]) == 1
    # A blank backup shows nothing, so the chart itself is named.
    blank = core.prepare(str(word(ws, "Hello.", placed(b"<broken", "newer", fallback=art("")), name="b.docx")), str(ws))
    assert blank["status"] == "ready" and blank["pictures_not_read"][0]["kind"] == "chart"


def test_a_photo_beside_a_broken_chart_in_a_text_box_does_not_hide_it(ws):
    def boxed(d):
        placed(b"<broken")(d)
        inner = d.paragraphs[-1]._p
        d.add_picture(io.BytesIO(art()), width=3000000)
        photo = d.paragraphs[-1]._p
        host = d.add_paragraph()._p
        both = etree.SubElement(etree.SubElement(host, f"{{{WNS}}}r"), f"{{{MC}}}AlternateContent")
        box = etree.SubElement(etree.SubElement(both, f"{{{MC}}}Choice", Requires="wps"), f"{{{WNS}}}txbxContent")
        box.append(inner)
        box.append(photo)
    path = word(ws, "Hello.", boxed)
    first = core.prepare(str(path), str(ws))
    pid = first["pictures"][0]["id"]
    prep = core.prepare(str(path), str(ws), picture_transcriptions={pid: ""}, picture_transcriptions_2={pid: ""})
    assert prep["pictures_not_read"][0]["kind"] == "chart"


def test_a_chart_with_too_many_labels_says_so(ws, monkeypatch):
    monkeypatch.setattr(pictures, "MAX_LABELS", 2)
    prep = core.prepare(str(word(ws, "Hello.", placed(chart_xml(ws, ["Kids", "Students"])))), str(ws))
    assert len(words(prep)) == 3 and "first 2" in prep["pictures_not_read"][0]["why"]


def test_a_file_full_of_charts_stops_being_read_and_one_chart_is_opened_once(ws, monkeypatch):
    opened = []
    real = pictures._chart_words
    monkeypatch.setattr(pictures, "_chart_words", lambda root: opened.append(1) or real(root))
    xml = chart_xml(ws, ["Kids", "Students"])

    def again(d):
        placed(xml)(d)
        import copy

        for _ in range(9):
            d.element.body.insert(1, copy.deepcopy(d.paragraphs[-1]._p))
    core.prepare(str(word(ws, "Hello.", again)), str(ws))
    assert len(opened) == 1
    monkeypatch.setattr(pictures, "MAX_ALL_LABELS", 8)  # two of the ten, at four labels each
    prep = core.prepare(str(word(ws, "Hello.", again, name="b.docx")), str(ws))
    assert words(prep).count("Kids") == 2 and len(prep["pictures_not_read"]) == 8
    monkeypatch.undo()
    monkeypatch.setenv("COPY_REVIEW_DATA", str(ws.parent / "data"))
    for limit, value in (("MAX_GRAPHICS", 2), ("MAX_GRAPHIC_BYTES", int(len(xml) * 2.5))):
        with monkeypatch.context() as m:
            m.setattr(pictures, limit, value)
            prep = core.prepare(str(word(ws, "Hello.", placed(xml), placed(xml), placed(xml), name=f"{limit}.docx")), str(ws))
            assert words(prep).count("Kids") == 2 and "more charts" in prep["pictures_not_read"][0]["why"]


def test_smartart_on_a_slide(ws):
    from pptx import Presentation
    from pptx.opc.package import Part as SlidePart
    from pptx.opc.packuri import PackURI as SlideURI

    prs = Presentation(str(deck(ws, ["Kids"], [("Attendance", (1,))])))
    slide = prs.slides[0]
    frame = next(s._element for s in slide.shapes if s.has_chart)
    part = SlidePart(SlideURI("/ppt/diagrams/data1.xml"), "application/xml", prs.part.package, smartart_xml(("a", "0", 0, "Roamns 5:8")))
    rid = slide.part.relate_to(part, f"{RELS}/diagramData")
    data = next(frame.iter(f"{{{A}}}graphicData"))
    data.remove(data[0])
    data.append(etree.fromstring(f'<dgm:relIds xmlns:dgm="{DGM}" xmlns:r="{RELS}" r:dm="{rid}"/>'))
    path = ws / "Submissions" / "steps.pptx"
    prs.save(str(path))
    prep = core.prepare(str(path), str(ws))
    assert words(prep)[-1] == "Roamns 5:8" and "SCR-5" in rules(prep)


def test_a_newer_chart_is_read_once_not_again_from_its_backup_picture(ws):
    xml = (f'<cx:chartSpace xmlns:cx="{CXNS}" xmlns:a="{A}"><cx:chartData><cx:data id="0"><cx:strDim type="cat"><cx:f>S!A1</cx:f>'
           '<cx:lvl ptCount="2"><cx:pt idx="0">Visited</cx:pt><cx:pt idx="1">Joined a group</cx:pt></cx:lvl></cx:strDim>'
           '<cx:numDim type="val"><cx:lvl ptCount="1"><cx:pt idx="0">5</cx:pt></cx:lvl></cx:numDim></cx:data></cx:chartData>'
           '<cx:chart><cx:title><cx:tx><cx:rich><a:p><a:r><a:t>First steps</a:t></a:r></a:p></cx:rich></cx:tx></cx:title>'
           '</cx:chart></cx:chartSpace>').encode()
    prep = core.prepare(str(word(ws, "Hello.", placed(xml, "newer", fallback=art()))), str(ws))
    assert prep["status"] == "ready"
    assert words(prep) == ["Hello.", "First steps", "Visited", "Joined a group"]


def test_a_chart_in_a_header_and_text_drawn_on_a_chart(ws):
    xml = chart_xml(ws, ["Kids"], [("Attendance", (1,))], title="Year in review")
    prep = core.prepare(str(word(ws, "Hello.", placed(xml, where=lambda d: d.sections[0].header))), str(ws))
    assert "Year in review" in words(prep)
    assert next(s for s in prep["segments"] if s["text"] == "Year in review")["section"] == "Header"

    def drawn(d):
        placed(xml)(d)
        chart = next(r.target_part for r in d.part.rels.values() if "charts/" in str(r.target_ref))
        shapes = Part(PackURI("/word/drawings/drawing1.xml"), "application/xml",
                      f'<c:userShapes xmlns:c="{CNS}" xmlns:a="{A}"><a:p><a:r><a:t>Easter</a:t></a:r></a:p></c:userShapes>'.encode(), d.part.package)
        chart.relate_to(shapes, f"{RELS}/chartUserShapes")
    assert "Easter" in words(core.prepare(str(word(ws, "Hello.", drawn, name="b.docx")), str(ws)))

    def pictured(d):
        drawn(d)
        chart = next(r.target_part for r in d.part.rels.values() if "charts/" in str(r.target_ref))
        shapes = next(r.target_part for r in chart.rels.values() if r.reltype.endswith("/chartUserShapes"))
        rid = shapes.relate_to(d.part.package.get_or_add_image_part(io.BytesIO(art())), RT.IMAGE)
        shapes._blob = shapes.blob.replace(b"</c:userShapes>", f'<a:blip xmlns:r="{RELS}" r:embed="{rid}"/></c:userShapes>'.encode())
    assert core.prepare(str(word(ws, "Hello.", pictured, name="c.docx")), str(ws))["status"] == "read_pictures"


def test_a_chart_that_cannot_be_opened_is_named_and_charts_do_not_use_up_the_picture_limit(ws, monkeypatch):
    monkeypatch.setattr(pictures, "MAX_PICTURES", 1)
    good = chart_xml(ws, ["Kids"], [("Attendance", (1,))])
    path = word(ws, "Hello.", placed(b"<broken"), placed(good), placed(good), art())
    first = core.prepare(str(path), str(ws))
    assert len(first["pictures"]) == 1
    prep = core.prepare(str(path), str(ws), picture_transcriptions={first["pictures"][0]["id"]: ""},
                        picture_transcriptions_2={first["pictures"][0]["id"]: ""})
    assert words(prep).count("Weekend attendance") == 2
    done = finish(prep, ws)
    assert "1 chart: the checker couldn't open it" in done["pictures_not_read"]
