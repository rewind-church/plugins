"""The four operations the skill calls: prepare, finish, change list, add case."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory

from . import __version__, checks, config, gate, parse, pictures, published, review_copy, tracker, tuning, unattended
from .state import Store, is_link as _is_link, now, real_path, resolve_workspace

MAX_MODEL_CASES = 3
# How each reviewer decision counts in a rule's record. Untouched notes and exceptions don't count for or
# against precision; they're kept so the record shows how much went unreviewed.
BUCKETS = {"accepted": "accepted", "accepted_fixed": "accepted", "overruled": "overruled",
           "exception": "exception", "accepted_silent": "unreviewed", "disputed": "unreviewed"}
# Made-up pieces with mistakes left in, for trying the reviewer before real documents (Maple Grove Church).
SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
SAMPLE_FOLDER = "Sample reviews"
# For photos of pages the engine can't read fonts or colours, so Claude checks these by eye as well.
IMAGE_EYE_RULES = ("TYP-1", "TYP-2", "CLR-1", "GFX-3")


def _title_from(path: Path) -> str:
    stem = path.stem
    for junk in (" - review", "_", "-"):
        stem = stem.replace(junk, " ")
    return " ".join(stem.split()) or path.name


def _file_label(store, title: str, key: str, round_no: int) -> str:
    """What a piece's files are called: its title, made safe for a file name. A name belongs to one piece for
    good, across rounds; a different piece with the same title gets a number."""
    base = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title).split())[:80].strip(" .") or "Untitled"
    base = re.sub(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)\.", r"\1", base)  # names Windows keeps for itself
    same = lambda s: unicodedata.normalize("NFC", s).casefold()
    copies = {same(k): v for k, v in store.log()["review_copies"].items()}
    owners: dict[str, set] = {}
    for name, entry in copies.items():
        label, mark, _ = Path(name).stem.rpartition(" - review r")
        if mark:
            owners.setdefault(label, set()).add(entry["key"])
    for n in range(1, 1000):
        label = base if n == 1 else f"{base} ({n})"
        if owners.get(same(label), {key}) != {key}:
            continue
        files = [f"{label} - review r{round_no}{ext}" for ext in (".docx", ".pdf")]
        if all(same(f) in copies or not (store.review / f).exists() for f in files):  # not a file someone else put there
            return label
    raise ValueError(f"Too many pieces are called “{base}”. Give this one a different title.")


def model_rule_briefs(stats: dict, has_pages: bool = True, fmt: str = "") -> list[dict]:
    out = []
    all_cases = config.cases()
    for rid, r in config.rules().items():
        if rid in {"LNK-2", "QR-1", "QR-2"}:
            continue  # The engine owns reachability/QR evidence; the model must not browse.
        vision = r.get("by") == "claude" or (fmt == "image" and rid in IMAGE_EYE_RULES)
        if r["check"] not in ("assisted", "judgment") and not vision:
            continue
        if vision and not has_pages:
            continue
        if gate.effective_state(r, stats) == "off":
            continue
        cs = all_cases.get(rid, [])
        out.append({
            "rule_id": rid,
            "title": r["title"],
            "guidance": r.get("guidance", r["title"]),
            "bad": [{"text": c["text"], "fix": c.get("fix")} for c in cs if c["polarity"] == "bad"][:MAX_MODEL_CASES],
            "good": [c["text"] for c in cs if c["polarity"] == "good"][:MAX_MODEL_CASES],
            **({"look_at_page_images": True} if vision else {}),
        })
    return out


MAX_PAGES = 12


def render_pages(path: Path, parsed: dict, store, doc_id: str) -> list[str]:
    """Page images for Claude's visual checks, kept in the local working folder (never OneDrive) and deleted
    when the review finishes. An image submission is its own page; PDF pages are rendered as JPEGs no larger
    than 1600 px. Word files have no fixed layout, so they get none."""
    if parsed["format"] == "image":
        return [str(path)]
    if parsed["format"] != "pdf":
        return []
    import pymupdf

    doc = pymupdf.open(str(path))
    paths = []
    for pno in range(min(len(doc), MAX_PAGES)):
        p = store.pages / f"{doc_id}-p{pno + 1}.jpg"
        if not p.exists():
            page = doc[pno]
            zoom = min(100 / 72, 1600 / max(page.rect.width, page.rect.height))
            page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(str(p), jpg_quality=85)
        paths.append(str(p))
    return paths


def related_pieces(store, path: Path | None = None, limit: int = 8, days: int = 45) -> list[dict]:
    """Recent reviewed pieces and their facts, for the cross-piece consistency check (CON-1).
    Earlier rounds of the same piece are left out: their facts are the ones the submitter just fixed."""
    import datetime as dt
    import json

    cutoff = dt.datetime.now().astimezone() - dt.timedelta(days=days)
    rows = []
    for p in (store.dir / "findings").glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            at = dt.datetime.fromisoformat(d.get("at", ""))
        except Exception:
            continue
        if path is not None and d.get("file") and store.default_submission_key(Path(d["file"])) == store.default_submission_key(path):
            continue
        if at >= cutoff and d.get("facts"):
            rows.append((at, {"title": d.get("title"), "ministry": (d.get("classification") or {}).get("ministry"),
                              "reviewed": at.date().isoformat(), "facts": d["facts"]}))
    rows.sort(key=lambda r: r[0], reverse=True)
    seen, out = set(), []
    for _, r in rows:
        if r["title"] in seen:
            continue
        seen.add(r["title"])
        out.append(r)
    return out[:limit]


TRANSCRIBE = ("This file has no text layer. Read the image(s) twice and pass both readings. First reading: "
              "transcribe every word exactly as printed (keep typos, capitals and punctuation; one blank line "
              "between blocks). Second reading: go line by line, letter by letter, especially names, numbers, "
              "dates, times, emails and links, and write it out again without looking at the first. Then call "
              "review_prepare again with transcription and transcription_2 (images) or page_transcriptions and "
              "page_transcriptions_2 (PDF pages).")


def _transcription_check(transcription, transcription_2, page_transcriptions, page_transcriptions_2,
                         picture_transcriptions=None, picture_transcriptions_2=None) -> list[dict]:
    """Where the two readings of an image disagree."""
    diffs = []
    if transcription and transcription_2:
        diffs += [{"page": 1, **d} for d in parse.transcription_differences(transcription, transcription_2)]
    for pg, text in (page_transcriptions or {}).items():
        second = (page_transcriptions_2 or {}).get(str(pg)) or (page_transcriptions_2 or {}).get(pg)
        if text and second:
            diffs += [{"page": int(pg), **d} for d in parse.transcription_differences(text, second)]
    for pid, text in (picture_transcriptions or {}).items():
        second = (picture_transcriptions_2 or {}).get(pid)
        if second is not None:  # one reading found words and the other none is a difference too
            diffs += [{"picture": pid, **d} for d in parse.transcription_differences(text, second)]
    return diffs


def prepare(file_path: str, workspace: str = "", transcription: str = "", page_transcriptions: dict | None = None,
            transcription_2: str = "", page_transcriptions_2: dict | None = None,
            picture_transcriptions: dict | None = None, picture_transcriptions_2: dict | None = None) -> dict:
    path = Path(file_path).expanduser().resolve()
    path = real_path(path, _workspace(workspace, str(path)))
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    store = Store(_route(_workspace(workspace, str(path)), path, file_path))
    with unattended.attempt(store, path):
        return _prepare(store, path, transcription, page_transcriptions, transcription_2, page_transcriptions_2,
                        picture_transcriptions or {}, picture_transcriptions_2 or {})


def _prepare(store, path: Path, transcription, page_transcriptions, transcription_2, page_transcriptions_2,
             picture_transcriptions, picture_transcriptions_2) -> dict:
    doc_id = store.file_fingerprint(path)
    diffs = _transcription_check(transcription, transcription_2, page_transcriptions, page_transcriptions_2,
                                 picture_transcriptions, picture_transcriptions_2)
    if diffs:
        _log(store, "transcription_checked", file=path.name, differences=len(diffs))
        return {
            "status": "check_transcription",
            "differences": diffs,
            "instructions": "Your two readings disagree at these spots. Look at each spot in the image again and "
                            "settle the exact printed wording (keep the piece's own typos). Then call review_prepare "
                            "with the settled text as both transcription and transcription_2 (or both page or picture sets).",
        }
    try:
        parsed = parse.parse(path, transcription, page_transcriptions)
    except parse.AskSender as e:
        with store.lock():
            store.mark_handled(path, "unsupported format flagged for human follow-up")
        _log(store, "unsupported_format_flagged", file=path.name, format=path.suffix.lower().lstrip("."))
        g = config.gate()
        return {
            "status": "ask_sender",
            "message": str(e),
            "email": {"subject": f"Got it: {_title_from(path)}. Can you send a PDF?",
                      "body": f"Hi,\n\nThanks for sending {path.name}. {e}\n\nThanks,\n{g['sender_name']}"},
            "instructions": "Tell the reviewer this file needs conversion. Do not send an email or infer a sender. "
                            "This item has been flagged for human follow-up.",
        }
    if parsed["needs_transcription"] and not parsed["segments"]:
        return {
            "status": "needs_transcription",
            "pages": parsed["needs_transcription"],
            "instructions": TRANSCRIBE,
        }
    found = pictures.find(path, parsed)
    waiting = pictures.unread(found, picture_transcriptions)
    if waiting:
        return {"status": "read_pictures", "pictures": pictures.export(waiting, store.pages, doc_id),
                "instructions": pictures.READ}
    pictures.add_words(parsed, found, picture_transcriptions)
    engine = checks.run_auto(parsed) + checks.check_colors(path, parsed)
    network_targets, link_findings = checks.verify_publication_links(parsed)
    engine.extend(link_findings)
    if store.file_fingerprint(path) != doc_id:
        raise ValueError("The file changed during review. Wait for it to finish syncing and review it again.")
    facts = checks.extract_facts(parsed["segments"])
    pages = render_pages(path, parsed, store, doc_id)
    if store.file_fingerprint(path) != doc_id:
        raise ValueError("The file changed during review. Wait for it to finish syncing and review it again.")
    stats = store.stats()
    briefs = model_rule_briefs(stats, has_pages=bool(pages), fmt=parsed["format"])
    meta = tracker.doc_meta(path, parsed)
    store.save_doc(doc_id, {"file_path": str(path), "parsed": parsed, "engine_findings": engine, "facts": facts,
                            "model_rule_ids": [b["rule_id"] for b in briefs], "prepared_at": now(), "doc": meta,
                            "link_verification_status": network_targets["status"]})
    _log(store, "prepared", doc_id=doc_id, **meta, engine_findings=len(engine),
         engine_rules=sorted({f["rule_id"] for f in engine}), page_images=len(pages), claude_rules=len(briefs))
    v = config.voice()
    return {
        "status": "ready",
        "doc_id": doc_id,
        "workspace": str(store.workspace),
        "format": parsed["format"],
        "pages_needing_transcription": parsed["needs_transcription"],
        "link_verification": network_targets,
        "bleed_not_checked": [p["page"] for p in (parsed.get("print") or {}).get("pages") or []
                              if p.get("edge_coverage", 0) is None and not p["has_bleed"]],
        **({"transcription_checked": bool(transcription_2 or page_transcriptions_2 or picture_transcriptions_2)}
           if (transcription or page_transcriptions or any(picture_transcriptions.values())) else {}),
        **({"pictures_not_read": parsed["pictures"]["not_read"]} if parsed["pictures"]["not_read"] else {}),
        "segments": [
            {k: s[k] for k in ("id", "page", "section", "kind", "text")} | ({"from_image": True} if s["origin"] == "image" else {})
            for s in parsed["segments"]
        ],
        "engine_findings": [
            {"n": i, "rule_id": f["rule_id"], "segment_id": f["segment_id"], "quote": f["quote"], "fix": f["fix"],
             "message": f["message"]}
            for i, f in enumerate(engine)
        ],
        "model_rules": briefs,
        "house_style": house_style_brief(),
        **({"pages_not_shown": parsed["page_count"] - MAX_PAGES,
            "pages_note": f"Only the first {MAX_PAGES} pages have page images and colour checks; say so in the report."}
           if parsed.get("page_count", 0) > MAX_PAGES else {}),
        "page_images": pages,
        "voice_profile": v["profile"],
        "voice_exemplars": v["exemplars"],
        "related_pieces": related_pieces(store, path),
        "rubric": [{"id": d["id"], "name": d["name"], "question": d["question"]} for d in config.rubric()["dimensions"]],
    }


def finish(doc_id: str, workspace: str = "", model_findings: list | None = None, fixes: dict | None = None,
           classification: dict | None = None, submission_key: str = "", sender: str = "", sender_name: str = "",
           title: str = "", mode: str = "direct", asked_for_review: bool = False,
           rubric_ratings: dict | None = None) -> dict:
    """Finish one review. Safe to call twice: the same call returns the first result and writes nothing new."""
    if not re.fullmatch(r"(?:[0-9a-f]{12}|[0-9a-f]{64})", doc_id):
        raise ValueError("Use the document ID returned by review_prepare.")
    store = _store_for_doc(_workspace(workspace), doc_id)
    if mode not in {"direct", "submission"}:
        raise ValueError("Unsupported review mode. Choose direct or submission.")
    if mode == "submission" and (not sender or not submission_key):
        raise ValueError("Submission mode requires a verified sender and submission key. Use direct for folder items.")
    direct = mode == "direct"
    call_id = f"{submission_key}|{doc_id}|{'direct' if direct else 'submission'}|{'asked' if asked_for_review else 'first'}"
    with store.lock():
        prior = store.find_call(call_id)
        if prior:
            _log(store, "finish_repeated", doc_id=doc_id, submission=prior.get("findings", "").rsplit("-r", 1)[0])
            return _repeat(store, prior)
        if len(doc_id) == 12:
            raise ValueError("This review began with an older checker. Review the file again before making a copy.")
        doc = store.load_doc(doc_id)
        src = Path(doc["file_path"])
        with unattended.attempt(store, src, locked=True):
            source_bytes = src.read_bytes()
            if store.file_fingerprint(src, source_bytes) != doc_id:
                raise ValueError("The file changed after review started. Review the updated file before making a copy.")
            result = _finish(store, doc_id, doc, call_id, model_findings, fixes, classification or {}, submission_key,
                             sender, sender_name, title, direct, asked_for_review, rubric_ratings, source_bytes)
        store.drop_doc(doc_id)
    return result


def _repeat(store, prior: dict) -> dict:
    data = store.load_findings(str(store.dir / "findings" / Path(prior["findings"]).name))
    res = dict(data.get("result") or {})
    delivery = prior.get("email") or {}
    res["email"] = None  # Replaying a review cannot replay a mail action.
    res["already_finished"] = True
    res["email_status"] = ("confirmed_sent" if delivery.get("status") == "confirmed_sent"
                           else "awaiting_confirmation" if delivery.get("id") else "not_applicable")
    res["note"] = "This document was already finished. Nothing new was written."
    if res["email_status"] == "awaiting_confirmation":
        res["note"] += " Check the original draft and sent mail manually. Do not send or draft again automatically."
    return res


def _finish(store, doc_id, doc, call_id, model_findings, fixes, classification, submission_key, sender,
            sender_name, title, direct, asked_for_review, rubric_ratings, source_bytes) -> dict:
    path = Path(doc["file_path"])
    parsed = doc["parsed"]
    engine = list(doc["engine_findings"]) + checks.channel_checks(parsed["segments"], classification.get("channel", ""))
    # fixes may be keyed by the prepare-time index "n"
    engine_fixes = {}
    for k, v in (fixes or {}).items():
        if str(k).isdigit() and int(k) < len(engine) and v and not engine[int(k)].get("fix"):
            engine[int(k)] = {**engine[int(k)], "fix": v}
        else:
            engine_fixes[k] = v
    engine = published.drop_for_channel(engine, classification.get("channel", ""))  # after "n" is used
    stats = store.stats()
    allowed = set(doc["model_rule_ids"]) if "model_rule_ids" in doc else None
    kept, dropped = gate.merge(parsed, engine, model_findings or [], engine_fixes, stats, allowed,
                               publication_type=classification.get("publication_type") or "")
    title = title or classification.get("title") or _title_from(path)
    key = store.open_key(submission_key or store.default_submission_key(path))
    round_no = store.next_round(key)
    to = gate.route(kept, round_no, asked_for_review, direct)
    sc = gate.scorecard(kept, rubric_ratings)
    review_path = None
    note = pictures.not_read_note(parsed)
    if to == "review":
        # Annotate only the bytes matched to prepare, even if a sync replaces the original now.
        with TemporaryDirectory(prefix="church-copy-review-") as tmp:
            snapshot = Path(tmp) / path.name
            snapshot.write_bytes(source_bytes)
            review_path, anchored = review_copy.write_review_copy(snapshot, store.review, round_no, parsed, kept,
                                                                  " ".join(x for x in (gate.scorecard_text(sc), note) if x),
                                                                  label=_file_label(store, title, key, round_no))
        for f in kept:
            f["anchored"] = anchored.get(f["id"], False)
    mail = None if direct else gate.email(kept, to, title, sender_name)
    email_id = f"{key}-r{round_no}" if mail else None
    warnings = gate.rating_warnings(rubric_ratings)
    result = {
        "route": to,
        "round": round_no,
        "submission_key": key,
        "title": title,
        "review_copy": str(review_path) if review_path else None,
        "scorecard": sc,
        **({"warnings": warnings} if warnings else {}),
        **({"pictures_not_read": note} if note else {}),
        "email": mail,
        "email_id": email_id,
        "email_status": "awaiting_confirmation" if mail else "not_applicable",
        "link_verification_status": doc.get("link_verification_status", "not_verified"),
        "reply_to": sender if not direct else None,
        "counts": {
            "submitter": sum(f["audience"] == "submitter" for f in kept),
            "reviewer_only": sum(f["audience"] == "reviewer" for f in kept),
            "blockers": sum(f["severity"] == "blocker" and f["audience"] == "submitter" for f in kept),
            "dropped_model_findings": len(dropped),
        },
        "findings": [
            {"id": f["id"], "rule_id": f["rule_id"], "severity": f["severity"], "audience": f["audience"],
             "line": gate.fix_line(f)} for f in kept
        ],
    }
    findings_name = f"{key}-r{round_no}.json"
    finished = now()
    check_seconds = None
    try:
        import datetime as dt

        check_seconds = round((dt.datetime.fromisoformat(finished)
                               - dt.datetime.fromisoformat(doc["prepared_at"])).total_seconds())
    except (KeyError, ValueError, TypeError):
        pass
    store.save_findings(findings_name, {
        "key": key, "round": round_no, "title": title, "file": str(path), "classification": classification,
        "route": to, "review_copy": str(review_path) if review_path else None, "findings": kept,
        "dropped": dropped, "scorecard": sc, "facts": doc.get("facts"), "at": finished, "result": result,
        "doc": doc.get("doc"), "prepared_at": doc.get("prepared_at"), "check_seconds": check_seconds,
        "mode": "direct" if direct else "submission", "house_style_name": config.profile().get("name"),
        "engine_version": __version__,
    })
    store.finish_round(key, path, round_no, findings_name, to, str(review_path) if review_path else None,
                       sender if not direct else None, title, call_id, email_id, prepared_fingerprint=doc_id,
                       content=hashlib.sha256(source_bytes).hexdigest())
    _log(store, "finished", doc_id=doc_id, submission=key, round=round_no, file=path.name, route=to,
         mode="direct" if direct else "submission", publication_type=classification.get("publication_type"),
         channel=classification.get("channel"), ministry=classification.get("ministry"),
         sender_questions=result["counts"]["blockers"], sender_notes=result["counts"]["submitter"] - result["counts"]["blockers"],
         reviewer_notes=result["counts"]["reviewer_only"], claude_findings=sum(f["source"] == "model" for f in kept),
         claude_dropped=len(dropped), scorecard={s["dimension"]: s["rating"] for s in sc},
         review_copy=review_path.name if review_path else None, email_id=email_id, check_seconds=check_seconds,
         table=True)
    return result


def _log(store, kind: str, table: bool = False, **data):
    """Record a step in the review log. A logging problem never fails a review."""
    try:
        tracker.event(store, kind, **data)
        if table:
            tracker.write_table(store)
    except Exception:  # noqa: BLE001
        pass


def review_log(workspace: str = "", recent: int = 10) -> dict:
    store = Store(resolve_workspace(workspace))
    written = tracker.write_table(store)
    return {**tracker.summary(store, recent), "written": written}


def tuning_report(workspace: str = "", days: int = 7) -> dict:
    """The weekly tuning report: what happened, what reviewers overruled or added, and the rule changes the
    record supports. Also refreshes the review log and dashboard."""
    store = Store(resolve_workspace(workspace))
    out = tuning.report(store, days)
    tracker.write_table(store)
    _log(store, "tuning_report", days=days, reviews=out["reviews"])
    return out


def record_email_sent(email_id: str, workspace: str = "") -> dict:
    # Compatibility only: the old connector API cannot prove sent vs. draft. Never claim either.
    return {"email_id": email_id, "recorded": False, "status": "awaiting_confirmation",
            "message": "Check Outlook manually. This tool does not record a draft as sent."}


def change_list(review_copy_path: str, workspace: str = "", reply_verdicts: dict | None = None) -> dict:
    path = Path(review_copy_path).expanduser().resolve()
    path = real_path(path, _workspace(workspace, str(path)))
    store = Store(_route(_workspace(workspace, str(path)), path, review_copy_path))
    with store.lock(), unattended.attempt(store, path, locked=True):
        return _change_list(store, path, reply_verdicts)


def _change_list(store, path: Path, reply_verdicts: dict | None) -> dict:
    log = store.log()
    entry = store.review_copy_entry(path.name, log)
    if entry is None:
        raise FileNotFoundError(f"{path.name} isn't a review copy this plugin made, so there are no findings to match.")
    findings_path = store.dir / "findings" / Path(entry["findings"]).name
    if not findings_path.exists():
        raise FileNotFoundError(f"The records for {path.name} are missing from Review/.copy-review/findings.")
    data = store.load_findings(str(findings_path))
    findings = data["findings"]
    content = hashlib.sha256(path.read_bytes()).hexdigest()  # before reading, so a later save is listed again
    result = review_copy.read_decisions(path, findings, reply_verdicts)
    if result["unclear"]:
        return {
            "status": "needs_classification",
            "replies": result["unclear"],
            "instructions": "Classify each reviewer reply by what the reviewer meant (earlier_replies shows what it may "
                            "be answering), then call change_list again "
                            "with reply_verdicts {reply_id: verdict}. Verdicts: overrule (the checker was wrong "
                            "or the text should stay), exception (right in general, but fine in this piece), accept (agrees "
                            "with the comment), change (agrees something "
                            "should change but gives their own instruction, or asks for something else to be changed or "
                            "checked), note (needs nothing done, such as thanks). Nothing has "
                            "been written or recorded yet.",
        }
    decisions, misses = result["decisions"], result["misses"]
    text_copy = Path(data["file"]).suffix.lower() in parse.TEXT_COPY_EXT
    cl = review_copy.build_change_list(findings, decisions, misses, result["changes"], include_fixed=text_copy)
    copy_name = next((k for k, v in log["review_copies"].items() if v is entry), "")
    label, mark, _ = Path(copy_name).stem.rpartition(" - review r")
    # Review copies made before 0.6.4 were named by their record key.
    out_path = store.review / (f"{label} - change list r{data['round']}.docx" if mark else
                               f"{data['key']}-r{data['round']} - change list.docx")
    # Two reviewers can each finish their own copy of the same piece: neither list may replace the other.
    lists = data.setdefault("lists", {})
    shared = len(set(lists) | {path.name}) > 1
    if lists and path.name not in lists:
        out_path = out_path.with_name(f"{out_path.stem} ({len(lists) + 1}){out_path.suffix}")
    elif path.name in lists:
        out_path = out_path.with_name(lists[path.name])
    try:
        review_copy.write_change_list(out_path, data["title"], cl)
    except PermissionError as e:
        raise ValueError(f"Close {out_path.name} and run the change list again.") from e
    # Record only what changed since the last run on this review copy, so reruns don't double-count.
    bucket = lambda d: None if d is None else BUCKETS.get(d, "accepted")
    tally: dict[str, dict[str, int]] = {}
    origin = f"{data['key']} r{data['round']}"
    for f in findings:
        if shared and decisions[f["id"]] == "accepted_silent":
            continue  # a note left alone in this copy doesn't undo what the other reviewer decided
        old, new = bucket(f.get("decision")), bucket(decisions[f["id"]])
        if old != new:
            t = tally.setdefault(f["rule_id"], {})
            if old:
                t[old] = t.get(old, 0) - 1
            t[new] = t.get(new, 0) + 1
            if new == "overruled":
                store.add_draft_case({
                    "rule": f["rule_id"], "polarity": "good", "text": f["quote"],
                    "note": f"Reviewer overruled {f['id']} on {data['title']} round {data['round']}: {f['message']}",
                    "origin": origin, "added": now(),
                })
        f["decision"] = decisions[f["id"]]
    seen = {(m.get("quote", ""), m["comment"]) for m in data.get("misses", [])}
    new_misses = [m for m in misses if (m.get("quote", ""), m["comment"]) not in seen]
    for m in new_misses:
        store.add_draft_case({
            "rule": "unassigned", "polarity": "bad", "text": m.get("quote", ""),
            "note": f"Reviewer caught this on {data['title']}: {m['comment']}",
            "origin": origin, "added": now(),
        })
    if new_misses:
        tally.setdefault("_missed", {"missed": 0})["missed"] = len(new_misses)
    store.record_decisions(tally, (data.get("classification") or {}).get("publication_type") or "")
    data["decided_at"] = now()
    data["misses"] = data.get("misses", []) + new_misses if shared else misses
    lists[path.name] = out_path.name
    store.save_findings(findings_path.name, data)
    if data["round"] >= store.next_round(data["key"]) - 1:  # an old round doesn't close a piece with a newer one open
        store.mark_approved(data["key"])
    store.mark_listed(path.name, content)
    _log(store, "change_list", submission=data["key"], round=data["round"], file=out_path.name,
         accepted=sum(v == "accepted" for v in decisions.values()),
         fixed_by_reviewer=sum(v == "accepted_fixed" for v in decisions.values()),
         overruled=sum(v == "overruled" for v in decisions.values()),
         exceptions=sum(v == "exception" for v in decisions.values()),
         unreviewed=sum(v == "accepted_silent" for v in decisions.values()), reviewer_added=len(misses),
         conflicts=len(cl["conflicts"]), items=len(cl["items"]), table=True)
    return {
        "title": data["title"],
        "change_list_file": str(out_path),
        "change_list": review_copy.change_list_text(data["title"], cl),
        "scorecard": data.get("scorecard"),
        "conflicts": cl["conflicts"],
        "decisions": {**{k: sum(1 for v in decisions.values() if v == k)
                         for k in ("accepted", "accepted_fixed", "overruled", "exception", "disputed")},
                      "unreviewed": sum(1 for v in decisions.values() if v == "accepted_silent")},
        "reviewer_added": len(misses),
        "other_replies": result["other"],
        "draft_cases_folder": str(store.dir / "draft-cases"),
    }


def add_case(rule_id: str, polarity: str, text: str, workspace: str = "", fix: str = "", note: str = "") -> dict:
    """Teach the checker an example. In the church's own house style (in the review folder) the example goes
    straight into House Style/cases and Claude uses it on the next review; otherwise it's saved as a draft."""
    store = Store(resolve_workspace(workspace))
    if rule_id not in config.rules() and rule_id != "unassigned":
        raise ValueError(f"Unknown rule {rule_id}.")
    if polarity not in ("good", "bad"):
        raise ValueError("polarity must be good or bad")
    case = {"polarity": polarity, "text": text, **({"fix": fix} if fix else {}), **({"note": note} if note else {})}
    with store.lock():
        if config.in_workspace() and rule_id != "unassigned":
            import yaml

            path = config.profile_dir() / "cases" / f"{rule_id}.yaml"
            path.parent.mkdir(parents=True, exist_ok=True)
            data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None
            data = data or {"rule": rule_id, "cases": []}
            data.setdefault("cases", []).append(case)
            path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
            _log(store, "example_added", rule=rule_id, polarity=polarity, in_use=True)
            return {"saved_to": str(path), "in_use": True}
        p = store.add_draft_case({"rule": rule_id, **case, "added": now()})
    return {"draft_case": p, "in_use": False}


def house_style(workspace: str = "", install_starter: bool = False, details: dict | None = None,
                list_rules: bool = False, decide: dict | None = None, facts: dict | None = None,
                references: list | None = None) -> dict:
    """Which house style this review folder uses, and where to edit it. install_starter copies the starter
    house style into <review folder>/House Style when there isn't one. details updates its profile.yaml
    (name, short_name, team_name, website, email_domain, bible_translation). decide sets rules' states
    {rule_id: active | reviewer_only | off} (the team's policy decisions). facts updates facts.yaml.
    references replaces the church's own sites or pages the website check reads (an empty list falls back to
    the website)."""
    import shutil

    import yaml

    ws = resolve_workspace(workspace)
    target = ws / config.HOUSE_STYLE
    installed = False
    if target.is_symlink():
        raise ValueError("The review folder's House Style must be a real folder, not a link.")
    if install_starter and not (target / "profile.yaml").is_file():
        if target.exists():
            raise ValueError("House Style exists but has no profile.yaml. The installer left it unchanged.")
        try:
            shutil.copytree(config.STARTER, target)
        except FileExistsError:
            raise ValueError("A House Style folder appeared during setup. Nothing was replaced.") from None
        installed = True
    store = Store(ws)  # activates the house style
    if installed:
        _log(store, "house_style_installed", source="starter")
    if details:
        if not config.in_workspace():
            raise ValueError("This review folder has no House Style folder yet; install the starter first.")
        allowed = {"name", "short_name", "team_name", "website", "email_domain", "bible_translation"}
        path = config.profile_dir() / "profile.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        data.update({k: str(v).strip() for k, v in details.items() if k in allowed and str(v).strip()})
        with store.lock():
            path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    if references is not None:
        from . import website

        if not config.in_workspace():
            raise ValueError("This review folder has no House Style folder yet; install the starter first.")
        if not isinstance(references, list) or len(references) > 20:
            raise ValueError("references is a list of up to 20 web addresses.")
        urls = list(dict.fromkeys(website.check_reference(u) for u in references if str(u).strip()))
        path = config.profile_dir() / "profile.yaml"
        with store.lock():
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if urls:
                data["references"] = urls
            else:
                data.pop("references", None)
            path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        _log(store, "references_updated", count=len(urls))
    decided = []
    if decide:
        with store.lock():
            decided = tuning.decide(decide)
        for d in decided:
            _log(store, "rule_decided", **d)
    if facts:
        with store.lock():
            tuning.set_facts(facts)
        _log(store, "facts_updated", keys=sorted(facts))
    p = config.profile()
    rules = config.rules()
    return {
        "house_style": str(config.profile_dir()),
        "own_folder": config.in_workspace(),
        "installed_starter": installed,
        "church": p.get("name"),
        "signs_emails_as": p.get("team_name"),
        "website": p.get("website"),
        "website_check_reads": _references(),
        "rules": len(rules),
        "rules_reaching_senders": sum(r.get("state") == "active" for r in rules.values()),
        "examples": sum(len(v) for v in config.cases().values()),
        "has_voice_profile": bool(config.voice()["profile"].strip()),
        "has_brand": bool((config.brand().get("font_families") or []) or (config.brand().get("colors") or {})),
        "facts": {k: v for k, v in config.facts().items() if v not in ("", [], None, False)},
        "pending_policies": [{"rule_id": rid, "title": r["title"]} for rid, r in rules.items() if r.get("pending")],
        **({"decided": decided} if decided else {}),
        **({"rule_list": [{"rule_id": rid, "title": r["title"], "check": r["check"], "state": r.get("state"),
                           **({"pending": True} if r.get("pending") else {})}
                          for rid, r in rules.items()]} if list_rules else {}),
    }


def _references() -> list[str]:
    from . import website

    return website.references()


def website_check(workspace: str = "", page_texts: list | None = None, max_pages: int = 30) -> dict:
    """Read the church's own pages, check them with the house style's rules, compare their facts with facts.yaml,
    and write Review/Website check.html for the comms team."""
    from . import website

    store = Store(resolve_workspace(workspace))
    result = website.run(store, page_texts, max_pages)
    if result.get("status") != "no_references":
        _log(store, "website_checked", pages=result.get("pages_checked"), issues=result.get("issues"))
    return result


def house_style_brief() -> dict:
    """What Claude needs from the house style while reviewing one piece."""
    p, b = config.profile(), config.brand()
    return {
        "church": p.get("name"),
        "facts": {k: v for k, v in config.facts().items() if v not in ("", [], None, False)},
        "bible_translation": p.get("bible_translation") or None,
        "brand": {"fonts": b.get("font_families") or [], "title_fonts": b.get("title_fonts_label") or
                  ", ".join(b.get("title_families") or []), "colors": b.get("colors") or {}},
    }


def _check_sandbox(sandbox: Path):
    """Refuse a Sample reviews folder with a link anywhere in it: a link could put sample rounds in the
    church's own log, rule stats or weekly summary."""
    for p in (sandbox, sandbox / "Submissions", sandbox / "Review", sandbox / "Review" / ".copy-review"):
        if _is_link(p):
            where = SAMPLE_FOLDER if p == sandbox else f"{SAMPLE_FOLDER} > {p.relative_to(sandbox).as_posix()}"
            raise ValueError(f"The {where} folder is a shortcut to another folder, so sample reviews could mix "
                             f"with your church's records. Delete the {SAMPLE_FOLDER} folder and run setup again.")


def _workspace(workspace: str, file_path: str = "") -> Path:
    """resolve_workspace, after refusing a Sample reviews folder passed by a path that a link redirects."""
    given = Path(workspace).expanduser() if workspace else None
    if given is not None and given.name == SAMPLE_FOLDER:
        _check_sandbox(given)
    return resolve_workspace(workspace, file_path) if file_path else resolve_workspace(workspace)


def _route(ws: Path, path: Path, given: str = "") -> Path:
    """The workspace whose records a file belongs to: a file in <review folder>/Sample reviews keeps the
    sample records, whether the caller passed the review folder or the Sample reviews folder. The file path
    as given counts as well as the resolved one, so a link inside Sample reviews can't redirect a sample."""
    import os

    if ws.name == SAMPLE_FOLDER:
        _check_sandbox(ws)
        return ws
    sandbox = ws / SAMPLE_FOLDER
    named = given and any(a.name == SAMPLE_FOLDER and a.parent.resolve() == ws
                          for a in Path(os.path.abspath(os.path.expanduser(given))).parents)
    if named or (sandbox.is_dir() and path.resolve().is_relative_to(sandbox.resolve())):  # resolve() follows links
        _check_sandbox(sandbox)
        return sandbox
    return ws


def _store_for_doc(ws: Path, doc_id: str) -> "Store":
    """The store that prepared (or already finished) doc_id: the review folder's own first, else its
    Sample reviews'. A repeated finish for a sample therefore still finds the first result."""
    if ws.name == SAMPLE_FOLDER:
        _check_sandbox(ws)
    else:
        sandbox = ws / SAMPLE_FOLDER
        if (sandbox.is_dir() or _is_link(sandbox)) and not Store.holds_doc(ws, doc_id):
            _check_sandbox(sandbox)
            if Store.holds_doc(sandbox, doc_id):
                return Store(sandbox)
    return Store(ws)  # constructed last, so its house style is the active one


def sample_reviews(workspace: str) -> dict:
    """Put the sample pieces in <review folder>/Sample reviews/Submissions to review like real ones. That folder
    is its own workspace with its own records, so sample reviews never reach the church's log, rule stats or
    weekly summary, and they use the starter house style (the samples are from a made-up church). Copies any
    sample that isn't there yet; refuses a missing review folder and a Sample reviews folder with a link in it."""
    import os
    import shutil
    import tempfile

    if not workspace:
        raise ValueError("Choose the review folder first.")
    given = Path(workspace).expanduser()
    if given.name == SAMPLE_FOLDER:  # passed the sample folder itself: check it as given, use its review folder
        _check_sandbox(given)
        given = given.parent
    ws = resolve_workspace(str(given))
    if not ws.is_dir():
        raise ValueError(f"The review folder {ws} doesn't exist yet. Run setup first.")
    samples = sorted(p for p in SAMPLES.glob("*") if p.is_file() and not p.name.startswith("."))
    if not samples:
        raise ValueError("The sample pieces are missing from this install. Reinstall Church Copy Review.")
    sandbox = ws / SAMPLE_FOLDER
    _check_sandbox(sandbox)
    store = Store(sandbox)
    store.submissions.mkdir(parents=True, exist_ok=True)
    added = []
    for src in samples:
        dst = store.submissions / f"SAMPLE - {src.name}"
        if not (dst.exists() or _is_link(dst)):
            fd, part = tempfile.mkstemp(dir=store.submissions, prefix=".sample-")  # a new file, never a link
            with os.fdopen(fd, "wb") as out, open(src, "rb") as data:
                shutil.copyfileobj(data, out)
            os.replace(part, dst)  # renamed into place: never a half-written sample
            added.append(dst.name)
    return {
        "workspace": str(sandbox),
        "added": added,
        "to_review": [p["file_path"] for p in store.pending()],
        "review_copies": sorted(str(p) for g in ("* - review.*", "* - review r*.*") for p in store.review.glob(g)),
        "house_style": "this folder's own" if (sandbox / "House Style").is_dir() else "starter",
        "note": "Made-up pieces from Maple Grove Church with real-world mistakes left in. They're checked "
                "against the starter house style, not yours, and stay out of your church's review log and the "
                f"counts that tune its rules. The review copies go in {SAMPLE_FOLDER} > Review. Delete the "
                f"{SAMPLE_FOLDER} folder any time.",
    }


def pending(workspace: str = "") -> dict:
    store = Store(resolve_workspace(workspace))
    return {"workspace": str(store.workspace), "submissions_folder": str(store.submissions),
            "pending": store.pending()}


def folder_check(workspace: str) -> dict:
    """What a scheduled run should do now: new pieces to review and finished review copies to list."""
    ws = resolve_workspace(workspace)
    if not workspace or not any((ws / d).is_dir() for d in ("Submissions", "House Style")):
        raise FileNotFoundError(f"The review folder isn't at {ws}. It may have been moved or renamed, or OneDrive may "
                                "be signed out. Put it back, or set up automatic reviews again in its new place.")
    store = Store(ws)
    with store.lock():
        found = unattended.folder_check(store)
    busy = bool(found["to_review"] or found["to_list"])
    if busy or found["needs_a_person"]:
        _log(store, "folder_check", reviews=len(found["to_review"]), lists=len(found["to_list"]),
             needs_a_person=len(found["needs_a_person"]))
    return {"status": "work" if busy else "nothing_to_do", "workspace": str(store.workspace), **found}


def rule_stats(workspace: str = "") -> dict:
    store = Store(resolve_workspace(workspace))
    st = store.stats()
    g = config.gate()
    rows = []
    for rid, r in config.rules().items():
        s = st.get(rid, {})
        decided, p = gate.precision(s)
        by_type = {}
        for ptype, rules in (st.get("_by_type") or {}).items():
            n, tp = gate.precision(rules.get(rid, {}))
            if n:
                by_type[ptype] = {"decisions": n, "precision": round(tp, 2)}
        rows.append({
            "rule_id": rid, "title": r["title"], "check": r["check"], "state": gate.effective_state(r, st),
            **({"pending": True} if r.get("pending") else {}),
            "accepted": s.get("accepted", 0), "overruled": s.get("overruled", 0),
            "exceptions": s.get("exception", 0), "unreviewed": s.get("unreviewed", 0),
            "precision": round(p, 2) if p is not None else None,
            "target": g["precision_targets"].get(r["check"]),
            **({"by_type": by_type} if by_type else {}),
        })
    active = [r for r in rows if r["accepted"] or r["overruled"] or r["exceptions"] or r["unreviewed"]]
    return {"rules": active, "reviewer_added_total": st.get("_missed", {}).get("missed", 0),
            **tuning.suggestions(rows, g)}
