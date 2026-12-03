"""Health check for first-time setup: proves the engine works on this computer without touching real records."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from . import __version__, checks, core
from .state import Store, resolve_workspace

# A short sample with known mistakes: "6:30PM" (time style) and "Roamns" (Bible book).
SAMPLE = [
    "Join us for Family Night on Friday, March 6, 2026 at 6:30PM in the gym.",
    "Read Roamns 5:8 before you come, and bring a friend.",
]
EXPECT = {"TIM-1", "SCR-5"}


def run(workspace: str = "") -> dict:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str = "", required: bool = True):
        results.append({"check": name, "ok": bool(ok), "required": required, "detail": detail})

    # The style checker downloads its program the first time it runs.
    try:
        r = subprocess.run([checks.vale_binary(), "--version"], capture_output=True, text=True, timeout=300)
        add("Style checker", r.returncode == 0, (r.stdout or r.stderr).strip()[:160])
    except Exception as e:  # noqa: BLE001 - every failure becomes a plain message
        add("Style checker", False, f"Couldn't start the style checker: {e}"[:300])

    # Review a sample in a throwaway folder so the real records and tuning stats don't change.
    with tempfile.TemporaryDirectory() as tmp:
        try:
            import docx

            d = docx.Document()
            for line in SAMPLE:
                d.add_paragraph(line)
            sample = Path(tmp) / "Setup test.docx"
            d.save(str(sample))
            prep = core.prepare(str(sample), tmp)
            found = {f["rule_id"] for f in prep.get("engine_findings", [])}
            missed = EXPECT - found
            add("Catches mistakes in a sample", not missed,
                "Caught the sample's time style and misspelled Bible book." if not missed
                else f"Missed {', '.join(sorted(missed))} in the sample.")
            out = core.finish(prep["doc_id"], tmp, mode="direct", title="Setup test")
            copy = out.get("review_copy")
            add("Writes a review copy with comments", bool(copy) and Path(copy).exists())
        except Exception as e:  # noqa: BLE001
            add("Catches mistakes in a sample", False, f"The sample review failed: {e}"[:300])

    add("Link and QR handling", True,
        "Public links and QR codes in documents get a light check that the page answers; private addresses "
        "are never visited. Anything it can't check is listed for a person to verify.",
        required=False)

    if workspace:
        try:
            ws = resolve_workspace(workspace)
            Store(ws)  # creates Review/ and its records folder
            (ws / "Submissions").mkdir(parents=True, exist_ok=True)
            probe = ws / "Review" / ".copy-review-write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            add("Review folder", True, f"{ws} (Submissions and Review are ready)")
            shared = any(k in str(ws) for k in ("OneDrive", "SharePoint", "CloudStorage"))
            add("Shared with the team", shared,
                "In OneDrive, so reviewers see review copies on their own computers." if shared
                else "This folder isn't in OneDrive, so only this computer will see the review copies.",
                required=False)
        except Exception as e:  # noqa: BLE001
            add("Review folder", False, f"Couldn't use {workspace}: {e}"[:300])

    ok = all(r["ok"] for r in results if r["required"])
    return {"status": "ok" if ok else "problems", "engine_version": __version__, "checks": results}
