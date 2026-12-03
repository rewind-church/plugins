"""The team's knobs: deciding pending policies, the church's facts, suggestions from the record, the weekly
tuning report and the dashboard."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from copyreview import config, core  # noqa: E402


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("COPY_REVIEW_DATA", str(tmp_path / "local"))
    ws = tmp_path / "Comms Review"
    (ws / "Submissions").mkdir(parents=True)
    core.house_style(str(ws), install_starter=True, details={"name": "Grace Community Church"})
    return ws


def test_deciding_a_pending_policy_keeps_the_file_readable(folder):
    path = folder / "House Style" / "rules.yaml"
    before = path.read_text(encoding="utf-8")
    out = core.house_style(str(folder), decide={"SCR-8": "active", "GFX-1": "off"})
    assert {d["rule_id"]: d["now"] for d in out["decided"]} == {"SCR-8": "active", "GFX-1": "off"}
    assert all(d["was_pending"] for d in out["decided"])
    after = path.read_text(encoding="utf-8")
    assert after.splitlines()[0] == before.splitlines()[0]  # comments kept
    rules = {r["id"]: r for r in yaml.safe_load(after)["rules"]}
    assert rules["SCR-8"]["state"] == "active" and not rules["SCR-8"].get("pending")
    assert rules["GFX-1"]["state"] == "off"  # quoted, so YAML doesn't read it as false
    assert "SCR-8" not in {p["rule_id"] for p in out["pending_policies"]}
    activity = (folder / "Review" / ".copy-review" / "activity.jsonl").read_text()
    assert '"rule_decided"' in activity


def test_bad_decisions_are_refused(folder):
    assert core.house_style.__name__  # the engine raises; the server turns it into status error
    with pytest.raises(ValueError, match="minor"):
        core.house_style(str(folder), decide={"HYP-1": "active"})
    with pytest.raises(ValueError, match="Unknown rule"):
        core.house_style(str(folder), decide={"XYZ-9": "off"})


def test_facts_are_set_and_used(folder):
    out = core.house_style(str(folder), facts={"address": "100 Main St, Springfield, IL 62701", "city": "Springfield",
                                               "emails": ["hello@grace.org"], "service_times": ["9:00am", "11:00am"]})
    assert out["facts"]["emails"] == ["hello@grace.org"]
    text = (folder / "House Style" / "facts.yaml").read_text()
    assert text.startswith("# The church's facts")
    import docx

    d = docx.Document()
    d.add_paragraph("Join us at 100 Main St, Springfield, IL 62710 for Sunday services at 10:00am.")
    f = folder / "Submissions" / "Invite.docx"
    d.save(str(f))
    prep = core.prepare(str(f), str(folder))
    src = [x for x in prep["engine_findings"] if x["rule_id"] == "SRC-1"]
    assert any("62701" in (x["fix"] or "") for x in src) and any("10:00am" in x["quote"] for x in src)
    assert prep["house_style"]["facts"]["city"] == "Springfield"


def test_suggestions_and_tuning_report(folder):
    store_dir = folder / "Review" / ".copy-review"
    store_dir.mkdir(parents=True, exist_ok=True)
    (store_dir / "stats.json").write_text(json.dumps({
        "ACR-1": {"accepted": 19, "overruled": 1},   # auto, reviewer only, proven: ready to promote
        "SCR-8": {"accepted": 12, "overruled": 0},   # pending, proven: ready to decide (active)
        "VOI-4": {"accepted": 2, "overruled": 12},   # often wrong: consider turning off
    }))
    st = core.rule_stats(str(folder))
    assert [x["rule_id"] for x in st["ready_to_promote"]] == ["ACR-1"]
    assert st["ready_to_promote"][0]["do"] == {"decide": {"ACR-1": "active"}}
    assert [(x["rule_id"], x["suggest"]) for x in st["ready_to_decide"]] == [("SCR-8", "active")]
    assert [x["rule_id"] for x in st["consider_turning_off"]] == ["VOI-4"]

    import docx

    d = docx.Document()
    d.add_paragraph("Doors open at 6:30PM.")
    f = folder / "Submissions" / "Night.docx"
    d.save(str(f))
    prep = core.prepare(str(f), str(folder))
    core.finish(prep["doc_id"], str(folder), mode="direct", title="Night",
                classification={"publication_type": "flyer", "channel": "print"})
    rep = core.tuning_report(str(folder), days=7)
    assert rep["reviews"] == 1 and rep["to_comms_team"] == 1
    assert rep["waiting_on_comms_team"][0]["title"] == "Night"
    assert rep["most_common"][0]["rule_id"] == "TIM-1"
    assert {p["rule_id"] for p in rep["pending_policies"]} >= {"SCR-8"}
    assert [x["rule_id"] for x in rep["ready_to_promote"]] == ["ACR-1"]
    page = (folder / "Review" / "Review dashboard.html").read_text()
    assert "Copy review dashboard" in page and "TIM-1" in page and "Night" in page and "<script" not in page
    row = next(r for r in __import__("csv").DictReader(
        (folder / "Review" / "Review log.csv").read_text(encoding="utf-8-sig").splitlines()))
    assert row["publication_type"] == "flyer" and row["channel"] == "print"


def test_starter_ships_an_empty_facts_file():
    f = yaml.safe_load((config.STARTER / "facts.yaml").read_text())
    assert f["address"] == "" and f["phones"] == [] and f["service_times"] == []
