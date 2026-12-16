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


def test_sample_reviews_stay_out_of_the_churchs_records(tmp_path):
    ws = tmp_path / "Comms Review"
    ws.mkdir()
    core.house_style(str(ws), install_starter=True, details={"name": "Grace Chapel"})
    out = core.sample_reviews(str(ws))
    sandbox = ws / core.SAMPLE_FOLDER
    assert out["workspace"] == str(sandbox.resolve())
    assert sorted(out["added"]) == sorted(f"SAMPLE - {p.name}" for p in SHIPPED.iterdir())
    assert len(out["to_review"]) == 4 and not out["review_copies"]
    assert core.pending(str(ws))["pending"] == []  # the church's own Submissions stays empty

    booklet = next(f for f in out["to_review"] if "Booklet" in f)
    prep = core.prepare(booklet, out["workspace"])
    assert config.profile().get("name") != "Grace Chapel"  # samples use the starter, not the church's style
    assert {"SCR-5", "SPL-1"} <= {f["rule_id"] for f in prep["engine_findings"]}
    done = core.finish(prep["doc_id"], out["workspace"], mode="direct")
    assert Path(done["review_copy"]).parent == sandbox.resolve() / "Review"

    assert core.review_log(str(ws))["rounds"] == 0  # nothing in the church's log
    assert core.review_log(out["workspace"])["rounds"] == 1
    assert core.rule_stats(str(ws)) == core.rule_stats(str(tmp_path / "untouched"))

    again = core.sample_reviews(str(ws))  # running setup again adds nothing and points at the copies
    assert again["added"] == [] and len(again["to_review"]) == 3
    assert again["review_copies"] == [done["review_copy"]]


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
])
def test_fix_line_ends_with_one_sentence_mark(fix, where, line):
    f = {"quote": "There is none.", "fix": fix, "message": "", "page": where, "section": None}
    assert gate.fix_line(f) == line
