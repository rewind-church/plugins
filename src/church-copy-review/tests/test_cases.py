"""Every example case for an Auto rule runs as a test.
A bad case must produce its rule (and its fix, when given). A good case must not."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

from copyreview import checks, config  # noqa: E402
from copyreview.parse import _segment  # noqa: E402

AUTO = {rid for rid, r in config.rules().items() if r["check"] == "auto"}
CASES = [(rule, c) for rule, cs in config.cases().items() if rule in AUTO for c in cs]


def run(text: str) -> list[dict]:
    seg = _segment(0, text, "Test", "body")
    return checks.run_auto({"segments": [seg], "fonts": [], "hyphen_breaks": []})


@pytest.mark.parametrize("rule,case", CASES, ids=[c["id"] for _, c in CASES])
def test_case(rule, case):
    hits = [f for f in run(case["text"]) if f["rule_id"] == rule]
    if case["polarity"] == "good":
        assert not hits, f"{rule} fired on a good case: {hits}"
    else:
        assert hits, f"{rule} missed: {case['text']!r}"
        if case.get("fix"):
            fixes = [h.get("fix") for h in hits]
            assert case["fix"] in fixes, f"expected fix {case['fix']!r}, got {fixes}"


def test_cases_name_real_rules():
    unknown = sorted(r for r in config.cases() if r not in config.rules())
    assert not unknown, unknown


def test_rule_fields_are_valid():
    for rid, r in config.rules().items():
        assert r["state"] in ("active", "reviewer_only", "off"), f"{rid} state {r['state']!r} (quote off in YAML)"
        assert r["check"] in ("auto", "assisted", "judgment", "visual"), rid
        assert r["severity"] in ("blocker", "major", "minor"), rid
        if r["severity"] == "blocker":
            assert r["check"] == "auto", f"{rid}: only auto rules can be blockers"
