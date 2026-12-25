"""What a scheduled run should do when nobody is watching: new files in Submissions to review, and review
copies moved to Review/Finished to turn into change lists.

The team only sees the folder, so anything that can't be done has to say so there. One bad file never holds up
the others, a try is counted only when work on a file actually starts, and giving up on a file here never hides
it from someone who reviews it by hand. What this keeps (auto.json) is local: one computer runs reviews.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import time
from pathlib import Path

import yaml

from . import checks, config, parse
from .state import FINISHED, Busy, Store, is_link

NOT_RUNNING = "Copy Review isn't running.txt"  # left in Review by a run whose engine wouldn't work
MAX_TRIES = 3  # then a person has to look at the file
MAX_PER_RUN = 5  # the rest wait for the next run
SETTLE_SECONDS = 120  # a file saved this recently may still be being worked on
STUCK_SECONDS = 86400  # a file that can't be opened for this long gets a note
MAX_HANDED = 10  # handed out this often without finishing, whatever the reason: tell the team, then try once a day
_SCRAP = (".tmp", ".part", ".partial", ".crdownload", ".download", ".ini", ".db", ".lnk")

UNREADABLE = ("The checker can't read this kind of file. Save the piece as a PDF and put the PDF in Submissions.")
GAVE_UP = ("The checker tried several times and couldn't finish this one. Open it to be sure it isn't damaged or "
           "password-protected, then save it again in the same folder. If that doesn't work, ask the person who "
           "set up Copy Review.")
STUCK = ("The checker hasn't been able to open this file for a day. Close it on every computer, and check that "
         "OneDrive has finished syncing.")
STALLED = ("The checker keeps being interrupted before it can finish this one. If a file with the same name is open in "
           "Word, close it. It will keep trying once a day. If it still isn't done in two days, ask the person who "
           "set up Copy Review.")
NOT_OURS = ("This isn't a review copy that Copy Review made, so there are no notes to turn into a change list. If "
            "it's a piece to review, put it in Submissions instead. If it's a review copy someone renamed, give it "
            "back its original name.")


def folder_check(store: Store) -> dict:
    """The next few things to do. Call under store.lock()."""
    _can_review()
    with contextlib.suppress(OSError):
        (store.review / NOT_RUNNING).unlink(missing_ok=True)  # it is now
    log, before, after = store.log(), store._read(store.work / "auto.json", {}), {}
    reviewed = {f["content"] for f in log["files"].values() if f.get("content")}  # also when moved or renamed
    # Reviews from before 0.7.0 didn't record contents; an earlier check that found the file finished did.
    reviewed |= {r["version"] for r in before.values() if "settled" in r and "told" not in r}
    listed = set(log.get("listed", {}).values())
    out = {"to_review": [], "to_list": [], "needs_a_person": [], "not_ready": [], "waiting": 0}
    for kind, path in ([("to_review", p) for p in _files(store.submissions, deep=True)]
                       + [("to_list", p) for p in _files(store.review / FINISHED)]):
        name = path.relative_to(store.workspace).as_posix()
        rec = after[name] = before.get(name, {})
        try:
            stat = path.stat()
            stamp = [stat.st_size, stat.st_mtime_ns]
            if rec.get("settled") == stamp:  # nothing to do since last time: don't make OneDrive fetch it again
                continue
            digest = "folder" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
            done = digest != "folder" and (digest in listed if kind == "to_list" else
                                           digest in reviewed or store._was_handled(path, log))
        except OSError:  # open in Word, or OneDrive hasn't brought it down yet
            rec.setdefault("blocked_since", time.time())
            out["not_ready"].append(path.name)
            if time.time() - rec["blocked_since"] > STUCK_SECONDS and rec.get("told") != STUCK:
                _tell(store, path, STUCK, rec, out)
            continue
        rec.pop("blocked_since", None)
        if rec.get("version") != digest:  # a new version gets a fresh start
            rec.clear()
            rec["version"] = digest
        if done or rec.get("told") in (UNREADABLE, GAVE_UP, NOT_OURS):
            rec["settled"] = stamp
        elif 0 <= time.time() - stat.st_mtime < SETTLE_SECONDS:
            out["not_ready"].append(path.name)
        elif kind == "to_review" and path.suffix.lower() not in parse.SUPPORTED:
            _tell(store, path, UNREADABLE, rec, out)
        elif kind == "to_list" and not _ours(store, path, log):
            _tell(store, path, NOT_OURS, rec, out)
        elif rec.get("tries", 0) >= MAX_TRIES:
            _tell(store, path, GAVE_UP, rec, out)
        elif rec.get("handed", 0) >= MAX_HANDED and rec.get("told") != STALLED:
            _tell(store, path, STALLED, rec, out)
            rec["not_before"] = time.time() + STUCK_SECONDS
        elif time.time() < rec.get("not_before", 0):
            continue
        elif len(out["to_review"]) + len(out["to_list"]) >= MAX_PER_RUN:
            out["waiting"] += 1
        else:
            rec.update(offered=True, charged=False, handed=rec.get("handed", 0) + 1)
            if rec.get("told") == STALLED:
                rec["not_before"] = time.time() + STUCK_SECONDS
            out[kind].append(store._pending_item(path, log) if kind == "to_review" else {"review_copy_path": str(path)})
    store._write(store.work / "auto.json", after)
    return out


@contextlib.contextmanager
def attempt(store: Store, path: Path, locked: bool = False):
    """Count one try for a file a scheduled run was given, once work on it starts. One review can take several
    calls; they share the try. A lock or an engine fault, in whichever call, gives the try back: only a file
    that fails on its own counts. locked: the caller already holds store.lock()."""
    _charge(store, path, True, locked)
    try:
        yield
    except Exception as e:
        if any(isinstance(x, (Busy, PermissionError, checks.EngineUnavailable, yaml.YAMLError)) for x in (e, e.__cause__)):
            _charge(store, path, False, locked)
        raise


def _charge(store: Store, path: Path, charge: bool, locked: bool):
    file = store.work / "auto.json"
    with contextlib.nullcontext() if locked else store.lock():
        try:
            records, name = store._read(file, {}), path.relative_to(store.workspace).as_posix()
        except ValueError:  # not in the review folder
            return
        rec = records.get(name)
        if not rec or not rec.get("offered") or rec["charged"] == charge:
            return
        rec["charged"], rec["tries"] = charge, max(0, rec.get("tries", 0) + (1 if charge else -1))
        store._write(file, records)


def _can_review():
    """Fail now, once and out loud, rather than on every file."""
    checks.vale_binary()
    try:
        if not config.rules():
            raise ValueError("The House Style folder has no rules in rules.yaml, so nothing can be reviewed.")
        for load in (config.gate, config.rubric, config.names, config.brand, config.facts, config.profile, config.cases):
            load()
        checks.run_vale([{"id": "s1", "text": "Join us for lunch."}])
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f"{Path(mark.name).name}, line {mark.line + 1}," if mark else "A file"
        raise ValueError(f"{where} in the House Style folder has a typing mistake, so nothing can be reviewed "
                         "until it's fixed.") from e


def _files(folder: Path, deep: bool = False) -> list[Path]:
    """The visible files in a folder, oldest first. Anything that vanishes or can't be listed is left out."""
    if is_link(folder):
        raise ValueError(f"The {folder.name} folder must be a real folder in the review folder, not a link.")
    folder.mkdir(parents=True, exist_ok=True)
    found = []
    for where, dirs, names in os.walk(folder):
        bundles = [d for d in dirs if Path(d).suffix.lower() in parse.ASK_FOR]  # a Mac "file" that is really a folder
        dirs[:] = [d for d in dirs if deep and d not in bundles and not d.startswith(".") and not is_link(Path(where, d))]
        for n in names + bundles:
            p = Path(where, n)
            if n.startswith((".", "~")) or n == "Icon\r" or p.suffix.lower() in _SCRAP or " - change list r" in n:
                continue
            with contextlib.suppress(OSError):
                if (p.is_file() or n in bundles) and not is_link(p):
                    found.append((p.stat().st_mtime, p))
    return [p for _, p in sorted(found)]


def _ours(store: Store, path: Path, log: dict) -> bool:
    try:
        return store.review_copy_entry(path.name, log) is not None
    except ValueError:  # could be more than one piece
        return False


def _tell(store: Store, path: Path, why: str, rec: dict, out: dict):
    """Tell the team, in the folder they already look in, that a person has to deal with this file."""
    where = path.relative_to(store.workspace).as_posix()
    short = path.name if len(path.name) <= 60 else (f"{path.stem[:45]} {hashlib.sha256(where.encode()).hexdigest()[:6]}"
                                                    f"{path.suffix[:9]}")
    note = store.review / f"{short} - needs attention.txt"
    try:
        note.write_text(f"{where}\n\n{why}\n\nYou can delete this note.\n", encoding="utf-8")
    except OSError:
        note = None  # still reported by the run, and tried again next time
    else:
        rec["told"] = why
    out["needs_a_person"].append({"file": path.name, "why": why, "note": str(note) if note else None})
