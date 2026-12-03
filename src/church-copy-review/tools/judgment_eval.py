"""Measure Claude's own checks (assisted and judgment rules) against the house style's example cases.

    uv run --with-requirements engine/server.py tools/judgment_eval.py --house-style "path/to/House Style" \
        --out judgment-eval.md [--rules VOI-5,AIS-2] [--per-rule 4]

For each rule Claude checks, it takes up to --per-rule bad and good cases, writes them into a few Word files
(one case per paragraph), and runs a real review of each file with the built plugin through `claude -p`, in
a throwaway review folder that uses the house style. It then grades Claude's findings from the engine's own
records: a bad case is caught when a finding for its rule quotes text from that paragraph; a good case is a
false alarm when one does.

Writes --out (per rule: caught, missed, false alarms) and prints the same table. Costs one
`claude -p` run per file, so run it after changing a rule's guidance or cases, not on every commit.

Needs: the `claude` CLI signed in, and the built plugin (uv run tools/build.py).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
PLUGIN = ROOT.parents[1] / "church-copy-review"  # the built plugin at the repository root
TOOLS = ["review_prepare", "review_finish", "house_style", "pending_submissions"]
PREFIX = "mcp__plugin_church-copy-review_copy-review-engine__"
PER_FILE = 6


def cases_for(rules: list[str], per_rule: int) -> list[dict]:
    from copyreview import config

    out = []
    for rid in rules:
        cs = config.cases().get(rid, [])
        for pol in ("bad", "good"):
            for c in [c for c in cs if c["polarity"] == pol][:per_rule]:
                out.append({"rule": rid, "polarity": pol, "text": c["text"].strip()})
    return out


def write_docs(cases: list[dict], sub: Path) -> list[tuple[Path, list[dict]]]:
    import docx

    files = []
    for i in range(0, len(cases), PER_FILE):
        batch = cases[i:i + PER_FILE]
        d = docx.Document()
        d.add_heading("Announcements", level=1)
        for c in batch:
            d.add_paragraph(c["text"])
        path = sub / f"Eval {i // PER_FILE + 1:02d}.docx"
        d.save(str(path))
        files.append((path, batch))
    return files


def review(path: Path, ws: Path, model: str | None) -> dict:
    prompt = (f"/church-copy-review:review Review Submissions/{path.name} in direct mode. Workspace: {ws}. "
              "Check every rule in model_rules. Don't ask questions.")
    cmd = ["claude", "-p", prompt, "--plugin-dir", str(PLUGIN), "--output-format", "json",
           "--allowedTools", ",".join(PREFIX + t for t in TOOLS) + ",Read"]
    if model:
        cmd += ["--model", model]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SKIP_PLUGIN_MCP_SERVERS"}
    proc = subprocess.run(cmd, cwd=ws, capture_output=True, text=True, timeout=900, env=env)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"error": (proc.stderr or proc.stdout)[-500:]}


def grade(ws: Path, files: list[tuple[Path, list[dict]]]) -> dict[str, dict]:
    from copyreview.gate import _norm

    found = []
    for p in (ws / "Review" / ".copy-review" / "findings").glob("*.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        found.append((Path(data["file"]).name, [f for f in data["findings"] if f.get("source") == "model"]))
    score: dict[str, dict] = {}
    for path, batch in files:
        fs = next((f for name, f in found if name == path.name), None)
        for c in batch:
            s = score.setdefault(c["rule"], {"caught": 0, "missed": 0, "false_alarms": 0, "clean": 0, "not_run": 0})
            if fs is None:
                s["not_run"] += 1
                continue
            hit = any(f["rule_id"] == c["rule"] and _norm(f["quote"]).lower() in _norm(c["text"]).lower() for f in fs)
            key = ("caught" if hit else "missed") if c["polarity"] == "bad" else ("false_alarms" if hit else "clean")
            s[key] += 1
    return score


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", default="")
    ap.add_argument("--per-rule", type=int, default=3)
    ap.add_argument("--house-style", required=True, help="a House Style folder with cases")
    ap.add_argument("--model", default=None)
    ap.add_argument("--out", required=True, help="where to write the results table (Markdown)")
    args = ap.parse_args()
    os.environ["COPY_REVIEW_PROFILE"] = args.house_style
    from copyreview import config

    config.activate(None)
    rules = [r.strip() for r in args.rules.split(",") if r.strip()] or [
        rid for rid, r in config.rules().items() if r["check"] in ("assisted", "judgment") and r.get("state") != "off"]
    if not PLUGIN.exists():
        sys.exit("Build the plugin first: uv run tools/build.py")
    cases = cases_for(rules, args.per_rule)
    if not cases:
        sys.exit("No cases for those rules.")
    with tempfile.TemporaryDirectory(prefix="judgment-eval-") as tmp:
        ws = Path(tmp) / "Comms Review"
        (ws / "Submissions").mkdir(parents=True)
        shutil.copytree(args.house_style, ws / "House Style")
        files = write_docs(cases, ws / "Submissions")
        errors = []
        for path, _ in files:
            print(f"reviewing {path.name} ...", flush=True)
            res = review(path, ws, args.model)
            if res.get("error") or res.get("is_error"):
                errors.append(f"{path.name}: {res.get('error') or res.get('result', '')[:300]}")
        score = grade(ws, files)
    lines = ["# Judgment eval", "", f"House style: {Path(args.house_style).name}. Cases per rule and polarity: "
             f"{args.per_rule}. One case per paragraph, {PER_FILE} per file.", "",
             "| Rule | Caught | Missed | False alarms | Clean | Not run |", "| --- | --- | --- | --- | --- | --- |"]
    for rid in rules:
        s = score.get(rid)
        if s:
            lines.append(f"| {rid} | {s['caught']} | {s['missed']} | {s['false_alarms']} | {s['clean']} | {s['not_run']} |")
    if errors:
        lines += ["", "## Errors", "", *[f"- {e}" for e in errors]]
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
