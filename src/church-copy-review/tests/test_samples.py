"""The sample pieces setup reviews: they ship with the engine, match the test fixtures, and their reviews stay
out of the church's own records."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

import build_fixtures  # noqa: E402
from copyreview import config, core, gate  # noqa: E402

SHIPPED = ROOT / "engine" / "data" / "samples"


@pytest.fixture(autouse=True)
def local_data(tmp_path, monkeypatch):
    monkeypatch.setenv("COPY_REVIEW_DATA", str(tmp_path / "local-data"))


def _words(text: str) -> str:
    return " ".join(text.split())


def test_shipped_samples_match_the_fixtures_and_embed_a_free_font():
    import docx
    import pymupdf

    assert sorted(p.name for p in SHIPPED.iterdir()) == sorted(
        ["Booklet page 7.pdf", "Harbor card back.pdf", "Rekindle flyer.pdf", "Rekindle invitation letter.docx"])
    letter = docx.Document(str(SHIPPED / "Rekindle invitation letter.docx"))
    assert [p.text for p in letter.paragraphs] == build_fixtures.REKINDLE_LETTER
    for name, blocks in [("Rekindle flyer.pdf", [t for t, _ in build_fixtures.REKINDLE_FLYER]),
                         ("Booklet page 7.pdf", [t for t, _ in build_fixtures.BOOKLET_P7]),
                         ("Harbor card back.pdf", build_fixtures.HARBOR_BACK)]:
        doc = pymupdf.open(SHIPPED / name)
        # Exact text, so a font that drops curly quotes, Greek or hyphens can't slip in.
        assert _words("".join(p.get_text() for p in doc)) == _words(" ".join(blocks)), name
        fonts = {f[3] for p in doc for f in p.get_fonts()}
        assert fonts and all("DejaVu" in f for f in fonts), (name, fonts)  # free to redistribute, embedded
        assert all(f[1] == "ttf" for p in doc for f in p.get_fonts()), name


def _luminance(rgb) -> float:
    lin = [c / 255 / 12.92 if c / 255 <= 0.03928 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def test_every_line_in_the_shipped_samples_is_readable():
    """Each sample line contrasts with what's behind it (WCAG 4.5:1): no black type on the flyer's navy band,
    no white type off it. The samples carry mistakes on purpose, but not unreadable ones."""
    from collections import Counter

    import pymupdf

    for name in ["Rekindle flyer.pdf", "Booklet page 7.pdf", "Harbor card back.pdf"]:
        for page in pymupdf.open(SHIPPED / name):
            pix = page.get_pixmap(alpha=False)
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    x0, y0, x1, y1 = (int(v) for v in line["bbox"])
                    background = Counter(pix.pixel(x, y) for x in range(x0, x1) for y in range(y0, y1)).most_common(1)[0][0]
                    c = line["spans"][0]["color"]
                    ink = (c >> 16 & 255, c >> 8 & 255, c & 255)
                    hi, lo = sorted([_luminance(ink), _luminance(background)], reverse=True)
                    text = "".join(s["text"] for s in line["spans"])
                    assert (hi + 0.05) / (lo + 0.05) >= 4.5, (name, text)


def test_rebuilding_the_samples_gives_the_shipped_files(tmp_path):
    """The samples are built, not hand-edited: a rebuild reproduces them byte for byte."""
    if not build_fixtures._dejavu(bundled_only=True):
        pytest.skip(f"needs matplotlib {build_fixtures.MATPLOTLIB} (CI installs it)")
    built = build_fixtures.build(tmp_path, shipped=True)
    for path in built.values():
        assert path.read_bytes() == (SHIPPED / path.name).read_bytes(), path.name


def _church(tmp_path) -> Path:
    ws = tmp_path / "Comms Review"
    ws.mkdir()
    core.house_style(str(ws), install_starter=True, details={"name": "Grace Chapel"})
    return ws


def _records(ws: Path) -> Path:
    return ws / "Review" / ".copy-review"


@pytest.mark.parametrize("passed", ["sandbox", "review folder"])
def test_sample_reviews_stay_out_of_the_churchs_records(tmp_path, passed):
    """Whichever workspace Claude passes (the one sample_reviews returned, or the review folder the review and
    change-list skills default to), a sample's review, log entry and rule stats stay in Sample reviews."""
    ws = _church(tmp_path)
    out = core.sample_reviews(str(ws))
    sandbox = (ws / core.SAMPLE_FOLDER).resolve()
    assert out["workspace"] == str(sandbox)
    assert sorted(out["added"]) == sorted(f"SAMPLE - {p.name}" for p in SHIPPED.iterdir())
    assert len(out["to_review"]) == 4 and not out["review_copies"]
    assert core.pending(str(ws))["pending"] == []  # the church's own Submissions stays empty

    workspace = out["workspace"] if passed == "sandbox" else str(ws)
    booklet = next(f for f in out["to_review"] if "Booklet" in f)
    prep = core.prepare(booklet, workspace)
    assert prep["workspace"] == str(sandbox)
    assert config.profile().get("name") != "Grace Chapel"  # samples use the starter, not the church's style
    assert {"SCR-5", "SPL-1"} <= {f["rule_id"] for f in prep["engine_findings"]}
    done = core.finish(prep["doc_id"], workspace, mode="direct")
    assert Path(done["review_copy"]).parent == sandbox / "Review"
    core.change_list(done["review_copy"], workspace)  # the next thing setup invites them to try

    assert core.review_log(str(ws))["rounds"] == 0  # nothing in the church's log
    assert core.review_log(out["workspace"])["rounds"] == 1
    assert (_records(sandbox) / "stats.json").exists()  # the change list recorded its decisions...
    assert not (_records(ws) / "stats.json").exists()  # ...in the sample records, not the church's
    assert core.house_style(str(ws))["church"] == "Grace Chapel"  # the church's next operation uses its style

    again = core.sample_reviews(str(ws))  # running setup again adds nothing and points at the copies
    assert again["added"] == [] and len(again["to_review"]) == 3
    assert again["review_copies"] == [done["review_copy"]]


def test_church_files_still_use_the_church_records(tmp_path):
    ws = _church(tmp_path)
    core.sample_reviews(str(ws))
    piece = ws / "Submissions" / "Notice.docx"
    piece.parent.mkdir(exist_ok=True)
    import docx

    d = docx.Document()
    d.add_paragraph("Join us Friday, March 6, 2026 at 6:30PM.")
    d.save(str(piece))
    prep = core.prepare(str(piece), str(ws))
    assert prep["workspace"] == str(ws.resolve())
    core.finish(prep["doc_id"], str(ws), mode="direct")
    assert config.profile()["name"] == "Grace Chapel"  # the finish ran under the church's style, not the starter's
    assert core.review_log(str(ws))["rounds"] == 1
    assert core.review_log(str(ws / core.SAMPLE_FOLDER))["rounds"] == 0


@pytest.mark.parametrize("linked", ["Submissions", "Review", ""])
def test_a_linked_sample_folder_is_refused(tmp_path, linked):
    """A Sample reviews folder (or its Submissions or Review) that links to the church's own: no samples land
    in the church's folders. "" links Sample reviews itself to the review folder."""
    ws = _church(tmp_path)
    (ws / "Submissions").mkdir(exist_ok=True)
    before = sorted(p.relative_to(ws) for p in ws.rglob("*"))
    if linked:
        (ws / core.SAMPLE_FOLDER).mkdir()
        (ws / core.SAMPLE_FOLDER / linked).symlink_to(ws / linked, target_is_directory=True)
    else:
        (ws / core.SAMPLE_FOLDER).symlink_to(ws, target_is_directory=True)
    with pytest.raises(ValueError, match="shortcut"):
        core.sample_reviews(str(ws))
    assert not list(ws.rglob("SAMPLE - *"))
    after = sorted(p.relative_to(ws) for p in ws.rglob("*") if core.SAMPLE_FOLDER not in p.relative_to(ws).parts)
    assert after == before  # nothing created in the church's folders


def test_sample_reviews_refuses_a_linked_sample_folder_passed_by_name(tmp_path):
    """Sample reviews linked into the church's Submissions, then passed by its own path: the samples would have
    become the church's pending pieces."""
    ws = _church(tmp_path)
    (ws / "Submissions").mkdir(exist_ok=True)
    (ws / core.SAMPLE_FOLDER).symlink_to(ws / "Submissions", target_is_directory=True)
    with pytest.raises(ValueError, match="shortcut"):
        core.sample_reviews(str(ws / core.SAMPLE_FOLDER))
    assert not list((ws / "Submissions").rglob("SAMPLE - *")) and core.pending(str(ws))["pending"] == []


def test_a_broken_link_at_a_sample_is_left_alone(tmp_path):
    ws = _church(tmp_path)
    sub = ws / core.SAMPLE_FOLDER / "Submissions"
    sub.mkdir(parents=True)
    target = tmp_path / "elsewhere" / "planted.pdf"
    (sub / "SAMPLE - Booklet page 7.pdf").symlink_to(target)
    (tmp_path / "elsewhere").mkdir()
    for name in ("Harbor card back.pdf", "Rekindle flyer.pdf"):  # planted where a temporary copy might go
        (sub / f".SAMPLE - {name}.part").symlink_to(tmp_path / "elsewhere" / name)
    out = core.sample_reviews(str(ws))
    assert "SAMPLE - Booklet page 7.pdf" not in out["added"] and len(out["added"]) == 3
    assert not list((tmp_path / "elsewhere").iterdir())  # nothing written through either kind of link
    assert not list(sub.glob(".sample-*"))  # no temporary copies left behind


@pytest.mark.parametrize("linked", ["Review", "Review/.copy-review", "Submissions", ""])
@pytest.mark.parametrize("passed", ["sandbox", "review folder"])
def test_a_sample_folder_linked_after_setup_is_refused_when_reviewing(tmp_path, linked, passed):
    """Someone swaps a sample folder for a link to the church's own after setup: reviewing a sample then
    refuses instead of writing into the church's records."""
    import shutil

    ws = _church(tmp_path)
    out = core.sample_reviews(str(ws))
    sandbox = Path(out["workspace"])
    booklet = sandbox / "Submissions" / "SAMPLE - Booklet page 7.pdf"
    prep = core.prepare(str(booklet), out["workspace"])  # prepared before the link appears
    real = ws / (linked or "Spare") if linked != "Submissions" else ws / "Submissions"
    target = (sandbox / linked) if linked else sandbox
    if linked == "Review/.copy-review":
        real = _records(ws)
    real.mkdir(parents=True, exist_ok=True)
    if linked == "Submissions":
        shutil.copy(booklet, real / booklet.name)
    if not linked:
        shutil.copytree(sandbox, real, dirs_exist_ok=True)
    shutil.rmtree(target)
    target.symlink_to(real, target_is_directory=True)

    workspace = str(sandbox) if passed == "sandbox" else str(ws)
    with pytest.raises(ValueError, match="shortcut"):
        core.prepare(str(sandbox / "Submissions" / booklet.name), workspace)
    with pytest.raises(ValueError, match="shortcut"):
        core.finish(prep["doc_id"], workspace, mode="direct")
    assert core.review_log(str(ws))["rounds"] == 0


def test_repeating_finish_for_a_sample_returns_the_first_result(tmp_path):
    """A lost reply makes Claude call review_finish again, maybe with the review folder: it gets the first
    result back instead of "run review_prepare first"."""
    ws = _church(tmp_path)
    out = core.sample_reviews(str(ws))
    booklet = next(f for f in out["to_review"] if "Booklet" in f)
    prep = core.prepare(booklet, out["workspace"])
    first = core.finish(prep["doc_id"], out["workspace"], mode="direct")
    for workspace in (str(ws), out["workspace"]):
        again = core.finish(prep["doc_id"], workspace, mode="direct")
        assert again["already_finished"] and again["review_copy"] == first["review_copy"]
    assert core.review_log(out["workspace"])["rounds"] == 1 and core.review_log(str(ws))["rounds"] == 0


def test_a_church_copy_of_a_sample_is_the_churchs_review(tmp_path):
    """Same name and bytes give the same doc_id in both folders; the church's own prepared copy wins."""
    import shutil

    ws = _church(tmp_path)
    out = core.sample_reviews(str(ws))
    sample = Path(next(f for f in out["to_review"] if "Booklet" in f))
    core.prepare(str(sample), out["workspace"])  # a sample prepared and never finished
    mine = ws / "Submissions" / sample.name
    mine.parent.mkdir(exist_ok=True)
    shutil.copy(sample, mine)
    prep = core.prepare(str(mine), str(ws))
    done = core.finish(prep["doc_id"], str(ws), mode="direct")
    assert Path(done["review_copy"]).parent == (ws / "Review").resolve()
    assert core.review_log(str(ws))["rounds"] == 1


def test_sample_reviews_given_the_sample_folder_uses_its_review_folder(tmp_path):
    ws = _church(tmp_path)
    out = core.sample_reviews(str(ws))
    again = core.sample_reviews(out["workspace"])
    assert again["workspace"] == out["workspace"] and again["added"] == []
    assert not (Path(out["workspace"]) / core.SAMPLE_FOLDER).exists()


def test_missing_samples_say_so(tmp_path, monkeypatch):
    ws = _church(tmp_path)
    monkeypatch.setattr(core, "SAMPLES", tmp_path / "nowhere")
    with pytest.raises(ValueError, match="missing from this install"):
        core.sample_reviews(str(ws))


def test_every_page_render_respects_the_pixel_cap(tmp_path, monkeypatch):
    """The QR scan, the bleed check and the colour check all render through render_dpi: with a tiny cap,
    no render asks for more pixels, and a large QR code still reads."""
    import io

    import pymupdf
    import segno

    from copyreview import checks, parse

    path = tmp_path / "Card.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    png = io.BytesIO()
    segno.make("https://example.org/sign-up").save(png, kind="png", scale=10, border=4)
    page.insert_image(pymupdf.Rect(150, 200, 462, 512), stream=png.getvalue())
    page.draw_rect(pymupdf.Rect(0, 0, 612, 80), color=None, fill=(0.9, 0.1, 0.1))
    page.insert_text((72, 600), "Sign up today.")
    doc.save(str(path))

    monkeypatch.setattr(parse, "MAX_RENDER_PIXELS", 600_000)  # letter at 200 dpi would be 3.7M
    asked = []
    real = pymupdf.Page.get_pixmap

    def spy(self, *a, matrix=None, **k):
        r = self.rect * (matrix or pymupdf.Identity)
        asked.append(r.width * r.height)  # recorded before rendering, so a refused render still counts
        return real(self, *a, matrix=matrix, **k)

    monkeypatch.setattr(pymupdf.Page, "get_pixmap", spy)
    monkeypatch.setattr(config, "brand", lambda: {"colors": {"blue": "#1a3c8c"}})
    parsed = parse.parse(path)
    checks.check_colors(path, parsed)
    assert len(asked) >= 3 and max(asked) <= 600_000, asked  # QR scan, edge sample, colour sample
    assert [q["text"] for q in parsed["qr_codes"]] == ["https://example.org/sign-up"]
    assert parsed["qr_pages_not_scanned"] == [1]  # read below QR_DPI, so it asks for a look as well

    monkeypatch.setattr(parse, "MAX_RENDER_PIXELS", 20_000)  # below the bleed (20 dpi) and colour (30 dpi) renders
    asked.clear()
    checks.check_colors(path, parse.parse(path))
    assert len(asked) >= 3 and max(asked) <= 20_000, asked


def test_a_page_that_cant_be_rendered_is_not_reported_as_checked(tmp_path, monkeypatch):
    """A render failure used to read as "no QR code" and "no colour at the edge"."""
    import pymupdf

    from copyreview import checks, parse, published

    path = tmp_path / "Poster.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Join us Sunday at 10am.")
    doc.save(str(path))

    real = pymupdf.Page.get_pixmap

    def broken(self, *a, matrix=None, **k):  # the QR (200 dpi) and edge (20 dpi) renders fail; page images don't
        if matrix is not None and abs(matrix.a - 100 / 72) > 0.01:
            raise RuntimeError("render failed")
        return real(self, *a, matrix=matrix, **k)

    monkeypatch.setattr(pymupdf.Page, "get_pixmap", broken)
    parsed = parse.parse(path)
    assert parsed["qr_pages_not_scanned"] == [1]
    assert parsed["print"]["pages"][0]["edge_coverage"] is None
    status, _ = checks.verify_publication_links(parsed)
    assert status["status"] == "manual_review_required" and status["qr_pages_scanned_poorly"] == [1]
    assert not [f for f in published.check_print(parsed) if f["rule_id"] == "PRN-2"]  # not the bleed rule's stats
    ws = _church(tmp_path)
    prep = core.prepare(str(path), str(ws))
    assert prep["bleed_not_checked"] == [1]  # the review tells a person to look instead
    assert prep["link_verification"]["qr_pages_scanned_poorly"] == [1]


def test_sample_reviews_needs_an_existing_review_folder(tmp_path):
    with pytest.raises(ValueError):
        core.sample_reviews("")
    with pytest.raises(ValueError):
        core.sample_reviews(str(tmp_path / "missing"))


@pytest.mark.parametrize("fix, where, line", [
    ("Coming doesn't commit you.", None, "Change “There is none.” to “Coming doesn't commit you.”"),
    ("Who?", None, "Change “There is none.” to “Who?”"),
    ("class", None, "Change “There is none.” to “class”."),
    ("Done.", 2, "Change “There is none.” to “Done.” (page 2)."),
    ("He said “Go.”", None, "Change “There is none.” to “He said “Go.””"),
    ("(see page 2.)", None, "Change “There is none.” to “(see page 2.)”"),
    ("and so on…", None, "Change “There is none.” to “and so on…”"),
    ("   ", None, "Change “There is none.” to “   ”."),
])
def test_fix_line_ends_with_one_sentence_mark(fix, where, line):
    f = {"quote": "There is none.", "fix": fix, "message": "", "page": where, "section": None}
    assert gate.fix_line(f) == line


def test_a_huge_page_is_rendered_within_the_pixel_cap(tmp_path, monkeypatch):
    """A PDF can declare a 200-inch page; rendering it at full resolution would take gigabytes."""
    import pymupdf

    from copyreview import parse

    path = tmp_path / "Banner.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=14400, height=14400)  # 200 x 200 in, the PDF format's maximum without UserUnit
    page.draw_rect(pymupdf.Rect(0, 0, 14400, 14400), color=None, fill=(0.2, 0.3, 0.5))
    page.insert_text((720, 720), "Join us Sunday", fontsize=400, color=(1, 1, 1))
    doc.save(str(path))

    sizes = []
    real = pymupdf.Page.get_pixmap
    monkeypatch.setattr(pymupdf.Page, "get_pixmap",
                        lambda self, *a, **k: sizes.append(real(self, *a, **k)) or sizes[-1])
    parsed = parse.parse(path)
    assert sizes and all(p.width * p.height <= parse.MAX_RENDER_PIXELS for p in sizes)
    assert parsed["print"]["pages"][0]["edge_coverage"] == 1.0  # the edge check still ran on the small render
    assert parsed["qr_pages_not_scanned"] == [1]  # QR codes there were read below QR_DPI: ask for a look
    assert parse.render_dpi(pymupdf.open(path)[0], 200) < 200
    letter = pymupdf.open().new_page()  # an ordinary page keeps its full resolution
    assert parse.render_dpi(letter, 200) == 200
