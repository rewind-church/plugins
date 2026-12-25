"""The plugin's small records: processed log, findings per round, rule stats, draft cases.

Shared records live in <workspace>/Review/.copy-review/ next to the files, so the team sees them in
OneDrive. They hold findings with short quotes, never whole documents. A document's full text and page images
are working files: they stay in a local folder on the reviewing computer and are deleted once its review is
finished.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
from pathlib import Path

import yaml

def _submit_ext() -> set[str]:
    from .parse import ASK_FOR, SUPPORTED

    return set(SUPPORTED) | set(ASK_FOR)


SUBMIT_EXT = _submit_ext()  # files the engine reads, plus ones it asks the sender to resend as PDF
FINISHED = "Finished"  # Review/Finished: a reviewer moves a review copy here when they're done with it
WORK_TTL_DAYS = 2  # unfinished working files (a review that never finished) are cleared after this


class Busy(Exception):
    """Another review is writing the records right now, or a file is locked. Safe to try again."""


def local_data_dir() -> Path:
    """The engine's folder on this computer (the launcher passes it in). Never in OneDrive."""
    if os.environ.get("COPY_REVIEW_DATA"):
        return Path(os.environ["COPY_REVIEW_DATA"])
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "ChurchCopyReview"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "ChurchCopyReview"
    return Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "church-copy-review"


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def is_link(p: Path) -> bool:
    return p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())


_QUOTES = str.maketrans("\u2018\u2019\u201c\u201d", "''\"\"")


def real_path(path: Path, top: Path) -> Path:
    """The path with every part below top spelled as it is on disk. Claude may pass back "Niños", a curly quote or a
    screenshot's narrow space in another form, which would look like a different file."""
    same = lambda s: unicodedata.normalize("NFKC", s).translate(_QUOTES)
    try:
        parts, here = path.relative_to(top).parts, top
    except ValueError:
        return path
    for part in parts:
        try:
            names = os.listdir(here)
        except OSError:
            names = [part]
        found = [part] if part in names else [n for n in names if same(n) == same(part)]
        here = here / (found[0] if len(found) == 1 else part)
    return here


def resolve_workspace(workspace: str = "", file_path: str = "") -> Path:
    if workspace:
        return Path(workspace).expanduser().resolve()
    if file_path:
        parent = Path(file_path).expanduser().resolve().parent
        if parent.name == FINISHED and parent.parent.name.lower() == "review":
            return parent.parent.parent
        if parent.name.lower() in ("submissions", "review"):
            return parent.parent
        return parent
    return Path.cwd()


class Store:
    def __init__(self, workspace: Path):
        from . import config

        workspace = workspace.resolve()
        self.workspace = workspace
        config.activate(workspace)  # this review folder's own house style, when it has one
        self.submissions = workspace / "Submissions"
        self.review = workspace / "Review"
        self.dir = self.review / ".copy-review"
        for d in (self.review, self.dir, self.dir / "findings", self.dir / "draft-cases"):
            d.mkdir(parents=True, exist_ok=True)
        self.log_path = self.dir / "log.json"
        self.stats_path = self.dir / "stats.json"
        self.work = Store.work_dir(workspace)
        self.pages = self.work / "pages"
        for d in (self.work / "docs", self.pages):
            d.mkdir(parents=True, exist_ok=True)
        # Earlier versions kept full text and page images in the shared folder; remove them.
        for old in ("docs", "pages"):
            shutil.rmtree(self.dir / old, ignore_errors=True)

    @staticmethod
    def work_dir(workspace: Path) -> Path:
        """This review folder's local working folder (prepared documents, page images), outside OneDrive."""
        return local_data_dir() / "work" / hashlib.sha1(str(workspace.resolve()).encode()).hexdigest()[:12]

    @staticmethod
    def holds_doc(workspace: Path, doc_id: str) -> bool:
        """Whether this review folder prepared doc_id or already finished it, read without creating any folders."""
        import json

        if (Store.work_dir(workspace) / "docs" / f"{doc_id}.json").exists():
            return True
        try:
            log = json.loads((workspace / "Review" / ".copy-review" / "log.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return any(f"|{doc_id}|" in r.get("call_id", "") for sub in log.get("submissions", {}).values()
                   for r in sub.get("rounds", []))

    # -- one writer at a time (a scheduled run and a person can overlap)
    @contextlib.contextmanager
    def lock(self, wait: float = 30.0):
        path = self.work / "records.lock"
        deadline = time.time() + wait
        while True:
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"{os.getpid()} {now()}".encode())
                os.close(fd)
                break
            except FileExistsError:
                try:
                    if time.time() - path.stat().st_mtime > 600:  # left behind by a crash
                        path.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue
                if time.time() > deadline:
                    raise Busy("Another review is saving its records right now. Try again in a minute.")
                time.sleep(0.5)
        try:
            yield
        finally:
            path.unlink(missing_ok=True)

    # -- json helpers
    def _read(self, path: Path, default):
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return default

    def _write(self, path: Path, data):
        tmp = path.with_suffix(path.suffix + f".{os.getpid()}-{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        for attempt in range(5):  # OneDrive or antivirus can hold a file for a moment
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if attempt == 4:
                    tmp.unlink(missing_ok=True)
                    raise
                time.sleep(0.4 * (attempt + 1))

    # -- working copies of documents (local only)
    def save_doc(self, doc_id: str, data: dict):
        self._write(self.work / "docs" / f"{doc_id}.json", data)
        self.prune_work()

    def load_doc(self, doc_id: str) -> dict:
        p = self.work / "docs" / f"{doc_id}.json"
        if not p.exists():
            raise FileNotFoundError(f"No prepared document {doc_id}. Run review_prepare first.")
        return self._read(p, {})

    def drop_doc(self, doc_id: str):
        (self.work / "docs" / f"{doc_id}.json").unlink(missing_ok=True)
        for p in self.pages.glob(f"{doc_id}-p*"):
            p.unlink(missing_ok=True)

    def prune_work(self):
        cutoff = time.time() - WORK_TTL_DAYS * 86400
        for p in list((self.work / "docs").glob("*.json")) + list(self.pages.glob("*")):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
            except OSError:
                pass

    # -- log
    def log(self) -> dict:
        return self._read(self.log_path, {"submissions": {}, "files": {}, "review_copies": {}})

    def save_log(self, log: dict):
        self._write(self.log_path, log)

    def _file_identity(self, path: Path) -> str:
        path = path.resolve()
        try:
            return "workspace:" + path.relative_to(self.workspace).as_posix()
        except ValueError:
            return "local:" + str(path)

    def file_fingerprint(self, path: Path, content: bytes | None = None) -> str:
        # Distinct files may contain identical bytes; an edit at the same path is a new revision.
        if content is None:
            content = path.read_bytes()
        identity = self._file_identity(path)
        digest = hashlib.sha256(identity.encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        return digest.hexdigest()

    def _was_handled(self, path: Path, log: dict) -> bool:
        content = path.read_bytes()
        if self.file_fingerprint(path, content) in log["files"]:
            return True
        # A legacy content-only marker is usable only when the old round identifies this same file.
        old = log["files"].get(hashlib.sha1(content).hexdigest()[:16]) or {}
        rounds = log["submissions"].get(old.get("key"), {}).get("rounds", [])
        return any(r.get("round") == old.get("round") and r.get("file")
                   and self._file_identity(Path(r["file"])) == self._file_identity(path)
                   for r in rounds)

    def pending(self) -> list[dict]:
        log = self.log()
        out = []
        if self.submissions.is_symlink():
            raise ValueError("Submissions must be a folder inside the selected review workspace, not a link.")
        if not self.submissions.exists():
            self.submissions.mkdir(parents=True, exist_ok=True)
            return out
        candidates = []
        for p in self.submissions.rglob("*"):
            if (p.is_symlink() or not p.is_file() or p.suffix.lower() not in SUBMIT_EXT
                    or p.name.startswith((".", "~$")) or not p.resolve().is_relative_to(self.submissions)):
                continue
            candidates.append((p.stat().st_mtime, p))
        for _, p in sorted(candidates):
            if self._was_handled(p, log):
                continue
            out.append(self._pending_item(p, log))
        return out

    def _pending_item(self, p: Path, log: dict) -> dict:
        key = self.open_key(self.default_submission_key(p), log)
        prior = log["submissions"].get(key, {})
        return {"file_path": str(p), "suggested_key": key, "next_round": len(prior.get("rounds", [])) + 1}

    def default_submission_key(self, path: Path) -> str:
        # Keep existing root-level revision chains. Independent folders may reuse the same filename.
        path = path.resolve()
        primary = submission_key_for(path.name)
        if path.parent in (self.workspace, self.submissions):
            return primary
        parent_mark = hashlib.sha256(self._file_identity(path.parent).encode("utf-8")).hexdigest()[:12]
        return f"{primary}-folder-{parent_mark}"

    def mark_handled(self, path: Path, note: str):
        """Record a file that won't get a review (an unreadable format), so it isn't picked up again."""
        log = self.log()
        if path.exists():
            log["files"][self.file_fingerprint(path)] = {"key": None, "note": note, "at": now()}
            self.save_log(log)

    def open_key(self, base: str, log: dict | None = None) -> str:
        """The submission a file belongs to. A name reused after approval, or after three quiet weeks,
        starts a new submission instead of becoming another round of the old one."""
        log = log or self.log()
        base = safe_key(base)
        key, n = base, 1
        while key in log["submissions"] and _closed(log["submissions"][key]):
            n += 1
            key = f"{base}-{n}"
        return key

    def next_round(self, key: str) -> int:
        return len(self.log()["submissions"].get(key, {}).get("rounds", [])) + 1

    def find_call(self, call_id: str) -> dict | None:
        """The round an identical review_finish call already produced, if any."""
        for sub in self.log()["submissions"].values():
            for r in sub.get("rounds", []):
                if r.get("call_id") == call_id:
                    return r
        return None

    def finish_round(self, key: str, file_path: Path, round_no: int, findings_file: str, route: str,
                     review_copy: str | None, sender: str | None, title: str = "", call_id: str = "",
                     email_id: str | None = None, *, prepared_fingerprint: str, content: str = ""):
        log = self.log()
        sub = log["submissions"].setdefault(key, {"rounds": [], "status": "received"})
        if title:
            sub["title"] = title
        if sender:
            sub["sender"] = sender
        sub["rounds"].append({
            "round": round_no, "file": str(file_path), "findings": findings_file, "route": route,
            "review_copy": review_copy, "call_id": call_id, "at": now(),
            **({"email": {"id": email_id, "status": "awaiting_confirmation"}} if email_id else {}),
        })
        sub["status"] = "in review" if route == "review" else "feedback awaiting confirmation"
        log["files"][prepared_fingerprint] = {"key": key, "round": round_no, "at": now(), "file": str(file_path),
                                              "content": content}
        if review_copy:
            log["review_copies"][Path(review_copy).name] = {"key": key, "round": round_no, "findings": findings_file}
        self.save_log(log)

    def review_copy_entry(self, name: str, log: dict | None = None) -> dict | None:
        """The record for a review copy, also when it was saved under a longer name: "... AB", OneDrive's
        "...-DESKTOP123" or "... (1)". Never picks between two pieces."""
        copies = (log or self.log())["review_copies"]
        if name in copies:
            return copies[name]
        same = lambda s: unicodedata.normalize("NFKC", s).casefold()
        stem = same(Path(name).stem)
        matches = [v for k, v in copies.items() if Path(k).suffix.lower() == Path(name).suffix.lower() and re.match(re.escape(same(Path(k).stem)) + r"($|[ \-_(])", stem)]
        if len(matches) > 1:
            raise ValueError("Several review copies match this filename. Use the original review copy name.")
        return matches[0] if matches else None

    def mark_listed(self, name: str, content: str):
        """Which version of a finished review copy already has its change list."""
        log = self.log()
        log.setdefault("listed", {})[name] = content
        self.save_log(log)

    def mark_approved(self, key: str):
        log = self.log()
        if key in log["submissions"]:
            log["submissions"][key]["status"] = "approved"
            self.save_log(log)

    # -- findings
    def save_findings(self, name: str, data: dict) -> str:
        p = self.dir / "findings" / name
        self._write(p, data)
        return str(p)

    def load_findings(self, path: str) -> dict:
        return self._read(Path(path), {})

    # -- rule stats
    def stats(self) -> dict:
        return self._read(self.stats_path, {})

    def record_decisions(self, decisions: dict[str, dict[str, int]], publication_type: str = ""):
        """Add decisions to each rule's record, overall and for this kind of piece (flyer, letter, ...)."""
        st = self.stats()
        for rule, d in decisions.items():
            r = st.setdefault(rule, {"accepted": 0, "overruled": 0, "missed": 0})
            for k, v in d.items():
                r[k] = r.get(k, 0) + v
            if publication_type and not rule.startswith("_"):
                t = st.setdefault("_by_type", {}).setdefault(publication_type.lower(), {}).setdefault(rule, {})
                for k, v in d.items():
                    t[k] = t.get(k, 0) + v
        self._write(self.stats_path, st)

    # -- draft cases
    def add_draft_case(self, case: dict) -> str:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        name = f"{case.get('rule', 'unassigned')}-{stamp}.yaml"
        p = self.dir / "draft-cases" / name
        p.write_text(yaml.safe_dump(case, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return str(p)


def _closed(sub: dict) -> bool:
    if sub.get("status") == "approved":
        return True
    rounds = sub.get("rounds") or []
    if not rounds:
        return False
    last = dt.datetime.fromisoformat(rounds[-1]["at"])
    return (dt.datetime.now().astimezone() - last).days >= 21


def safe_key(key: str) -> str:
    """Keys become file names: keep them short and filesystem-safe (email thread IDs can hold '/')."""
    slug = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")
    if slug == key and 0 < len(key) <= 48:
        return key
    return (slug[:40].strip("-") or "submission") + "-" + hashlib.sha1(key.encode()).hexdigest()[:8]


def submission_key_for(filename: str) -> str:
    stem = Path(filename).stem.lower()
    stem = re.sub(r"\s*\(\d+\)$", "", stem)
    stem = re.sub(r"[\s_-]*(v\d+|r\d+|rev\d*|final|draft|updated|copy|fixed|new)$", "", stem)
    stem = re.sub(r"[\s_-]*(v\d+|r\d+|rev\d*|final|draft|updated|copy|fixed|new)$", "", stem)
    return re.sub(r"[^a-z0-9]+", "-", stem).strip("-") or "submission"
