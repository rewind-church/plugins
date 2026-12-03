"""The plugin is church-agnostic: everything about one church lives in its house style."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from copyreview import config, core  # noqa: E402

@pytest.fixture()
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("COPY_REVIEW_DATA", str(tmp_path / "data"))
    ws = tmp_path / "Comms Review"
    (ws / "Submissions").mkdir(parents=True)
    return ws


def test_starter_installs_into_the_review_folder_and_wins(folder):
    before = core.house_style(str(folder))
    assert not before["own_folder"]  # the tests' reference house style, until the folder has its own
    out = core.house_style(str(folder), install_starter=True,
                           details={"name": "Grace Community Church", "team_name": "Grace Communications",
                                    "website": "gracecommunity.org", "bible_translation": "NIV"})
    assert out["own_folder"] and out["installed_starter"] and out["church"] == "Grace Community Church"
    assert (folder / "House Style" / "README.md").exists()
    rules = core.house_style(str(folder), list_rules=True)["rule_list"]
    assert next(r for r in rules if r["rule_id"] == "NAM-1")["state"] == "off"


def test_reviews_use_the_folders_house_style(folder):
    import docx

    core.house_style(str(folder), install_starter=True, details={"team_name": "Grace Communications"})
    d = docx.Document()
    d.add_paragraph("Join us Friday, March 6, 2026 at 6:30PM. Read Roamns 8:28 before you come.")
    p = folder / "Submissions" / "Family night.docx"
    d.save(str(p))
    prep = core.prepare(str(p), str(folder))
    assert prep["house_style"]["church"] in ("", None)  # name not set yet
    assert {"TIM-1", "SCR-5"} <= {f["rule_id"] for f in prep["engine_findings"]}
    out = core.finish(prep["doc_id"], str(folder), sender="a@grace.org", sender_name="Sam", mode="submission",
                      submission_key="family-night")
    assert out["email"]["body"].rstrip().splitlines()[-3] == "Grace Communications"


def test_team_edits_apply_on_the_next_review(folder):
    import docx

    core.house_style(str(folder), install_starter=True)
    vocab = folder / "House Style" / "vale" / "config" / "vocabularies" / "House" / "accept.txt"
    d = docx.Document()
    d.add_paragraph("Bring a friend and some snackables on Sunday.")
    p = folder / "Submissions" / "kids.docx"
    d.save(str(p))
    first = core.prepare(str(p), str(folder))
    assert any(f["quote"] == "snackables" for f in first["engine_findings"])
    vocab.write_text(vocab.read_text() + "snackables\n")
    again = core.prepare(str(p), str(folder))
    assert not any(f["quote"] == "snackables" for f in again["engine_findings"])


def test_teaching_an_example_goes_straight_into_the_house_style(folder):
    core.house_style(str(folder), install_starter=True)
    res = core.add_case("VOI-5", "bad", "Meet us in the Loft after Fusion.", str(folder),
                        note="Guests don't know the Loft or Fusion")
    assert res["in_use"] and Path(res["saved_to"]).exists()
    config.activate(folder)
    assert any(c["text"].startswith("Meet us in the Loft") for c in config.cases()["VOI-5"])


def test_no_brand_means_no_font_or_colour_notes(folder, tmp_path):
    import pymupdf

    core.house_style(str(folder), install_starter=True)
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(0, 0, 600, 300), fill=(0.1, 0.4, 0.9))
    page.insert_text((40, 400), "Baptism Sunday is June 7, 2026.", fontsize=14, fontname="cour")
    p = folder / "Submissions" / "poster.pdf"
    doc.save(str(p))
    prep = core.prepare(str(p), str(folder))
    assert not {"TYP-1", "TYP-2", "CLR-1"} & {f["rule_id"] for f in prep["engine_findings"]}


def test_starter_house_style_is_complete():
    starter = config.STARTER
    for name in ["profile.yaml", "rules.yaml", "settings.yaml", "names.yaml", "brand.yaml", "rubric.yaml",
                 "voice/profile.md", "voice/exemplars.md", "README.md",
                 "vale/config/vocabularies/House/accept.txt"]:
        assert (starter / name).exists(), name
    import yaml

    rules = {r["id"] for r in yaml.safe_load((starter / "rules.yaml").read_text())["rules"]}
    placed = [r for d in yaml.safe_load((starter / "rubric.yaml").read_text())["dimensions"] for r in d["rules"]]
    assert set(placed) == rules and len(placed) == len(set(placed))
