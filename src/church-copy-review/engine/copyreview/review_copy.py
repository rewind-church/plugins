"""Write the review copy (comments in the file), read the reviewer's decisions back,
and write the designer change list."""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

from . import gate
from .parse import IMAGE_EXT, docx_paragraphs

AUTHOR = "Copy Review"
INITIALS = "CR"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
TAG = re.compile(r"\[(RP-\d+)\b")
# Only short, unmistakable replies are read automatically. Anything else ("No problem, fixed", "Not only here,
# also page 2", "Keep the comma but fix the date") is handed to Claude to classify, so a stray "no" at the start
# of a sentence can't count as an overrule.
OVERRULE = re.compile(
    r"^\s*(no|nope|wrong|disagree|ignore(?: (?:this|it))?|reject(?:ed)?|n/?a|not needed|not an issue|"
    r"leave(?: it)?(?: as is)?|keep(?: it)?(?: as is)?|skip(?: it)?|disregard|(?:this|that|it)(?:'s|’s| is) fine|"
    r"fine as is)\s*[.!]*\s*$", re.I)
# The rule is right in general, but this piece is a deliberate exception. Exceptions don't count against a
# rule's record; overrules do.
EXCEPTION = re.compile(
    r"^\s*(intentional(?:ly)?|on purpose|deliberate(?:ly)?|(?:an? )?exception(?: here)?|stet|"
    r"(?:it'?s |that'?s |this is )?fine here|ok(?:ay)? here|keep(?: it)? here|leave(?: it)? here|"
    r"(?:a |the )?(?:brand|design|style) choice)\s*[.!]*\s*$", re.I)
ACCEPT = re.compile(
    r"^\s*(yes|yep|yeah|ok|okay|agreed?|accept(?:ed)?|good catch|done|fixed|thanks|thank you|will do|correct)"
    r"\s*[.!]*\s*$", re.I)
VERDICTS = ("overrule", "exception", "accept", "change", "note")
REPLY_HINT = ("Reply to a note: \u201cNo\u201d if it's wrong, \u201cFine here\u201d if it's right in general but not "
              "for this piece, or type what to change. Fix the text or mark a note resolved to accept it.")


def classify_reply(text: str) -> str | None:
    if EXCEPTION.match(text):
        return "exception"
    if OVERRULE.match(text):
        return "overrule"
    if ACCEPT.match(text):
        return "accept"
    return None


def comment_text(f: dict) -> str:
    who = "" if f["audience"] == "submitter" else " (reviewer only)"
    fix = f" Suggested: “{f['fix']}”." if f.get("fix") else ""
    where = f"In the {f['section'].lower()}: " if f.get("section") in HEADER_FOOTER else ""
    return f"{where}{f['message']}{fix} [{f['id']} {f['rule_id']}{who}]"


HEADER_FOOTER = ("Header", "Footer", "First-page header", "First-page footer", "Even-page header", "Even-page footer")


def _norm(s):
    return gate._norm(s).lower()


def _exact(s):
    """Whitespace and quote style normalized, case kept: a capitalization fix counts as a change."""
    return gate._norm(s)


# ---------------------------------------------------------------- write


def _split_run(run, offset: int):
    """Split a plain-text run at offset so a comment can cover exactly the quoted words."""
    import copy

    from docx.text.run import Run

    r = run._r
    kids = [k for k in r if k.tag != W + "rPr"]
    if len(kids) != 1 or kids[0].tag != W + "t" or not (0 < offset < len(kids[0].text or "")):
        return None
    new_r = copy.deepcopy(r)
    r.addnext(new_r)
    text = kids[0].text
    left = kids[0]
    right = [k for k in new_r if k.tag == W + "t"][0]
    left.text, right.text = text[:offset], text[offset:]
    for t in (left, right):
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return Run(new_r, run._parent)


def _runs(para) -> list:
    """Runs in a paragraph, including those inside links and tracked insertions (python-docx's
    para.runs leaves those out, and Word turns every typed URL and email into a link)."""
    from docx.text.run import Run

    return [Run(r, para) for r in para._p.xpath(
        "./w:r | ./w:hyperlink/w:r | ./w:ins/w:r | ./w:smartTag/w:r | ./w:fldSimple/w:r")]


def _isolate(para, start: int, end: int) -> list:
    """Return the runs covering exactly [start, end) of the paragraph's run text, splitting runs as needed."""
    for cut in (start, end):
        pos = 0
        for run in _runs(para):
            n = len(run.text)
            if pos < cut < pos + n:
                _split_run(run, cut - pos)
                break
            pos += n
    chosen, pos = [], 0
    for run in _runs(para):
        n = len(run.text)
        if pos >= start and pos + n <= end and n:
            chosen.append(run)
        pos += n
    return chosen


def write_docx(src: Path, dst: Path, parsed: dict, findings: list[dict], summary: str = "") -> dict:
    import docx
    from docx.text.paragraph import Paragraph

    document = docx.Document(str(src))
    paras = docx_paragraphs(document)
    segs = {s["id"]: s for s in parsed["segments"]}
    fallback_runs = None
    for p in paras:
        para = Paragraph(p, document._body)
        if _runs(para):
            fallback_runs = _runs(para)
            break
    anchored = {}
    if summary and fallback_runs:
        document.add_comment(fallback_runs, text=summary, author=AUTHOR, initials=INITIALS)
    for f in findings:
        seg = segs.get(f["segment_id"])
        runs, exact = [], False
        if seg and "p_index" in seg["locator"] and seg["locator"]["p_index"] < len(paras):
            para = Paragraph(paras[seg["locator"]["p_index"]], document._body)
            joined = "".join(r.text for r in _runs(para))
            idx = joined.find(f["quote"]) if f["quote"] else -1
            chosen = _isolate(para, idx, idx + len(f["quote"])) if idx >= 0 else []
            exact = bool(chosen)
            runs = chosen or _runs(para)
        if not runs:
            runs = fallback_runs  # e.g. text only in a shape; the comment says what it's about
        if not runs:
            continue
        try:
            document.add_comment(runs, text=comment_text(f), author=AUTHOR, initials=INITIALS)
        except Exception:
            if not fallback_runs or runs is fallback_runs:
                continue
            document.add_comment(fallback_runs, text=comment_text(f), author=AUTHOR, initials=INITIALS)
            exact = False
        anchored[f["id"]] = exact
    document.save(str(dst))
    return anchored


def _annotate_pdf(doc, parsed: dict, findings: list[dict], image_mode=False, summary: str = "") -> dict:
    import pymupdf

    anchored = {}
    if summary and len(doc):
        a = doc[0].add_text_annot(pymupdf.Point(4, 4), summary, icon="Note")
        a.set_info(title=AUTHOR, content=summary)
        a.update()
    segs = {s["id"]: s for s in parsed["segments"]}
    stack_y: dict[int, float] = {}
    for f in findings:
        seg = segs.get(f["segment_id"])
        pno = (seg.get("page") or 1) - 1 if seg else 0
        pno = min(max(pno, 0), len(doc) - 1)
        page = doc[pno]
        annot = None
        if not image_mode and f["quote"]:
            clip = pymupdf.Rect(seg["locator"]["bbox"]) if seg and seg["locator"].get("bbox") else None
            quads = page.search_for(f["quote"], clip=clip, quads=True) or page.search_for(f["quote"], quads=True)
            if quads:
                annot = page.add_highlight_annot(quads[0])
                anchored[f["id"]] = True
        if annot is None:
            if seg and seg["locator"].get("bbox") and not image_mode:
                x, y = seg["locator"]["bbox"][0], seg["locator"]["bbox"][1]
            else:
                y = stack_y.get(pno, 20)
                stack_y[pno] = y + 24
                x = 10
            annot = page.add_text_annot(pymupdf.Point(x, y), comment_text(f))
        annot.set_info(title=AUTHOR, content=comment_text(f))
        annot.update()
        anchored.setdefault(f["id"], False)
    return anchored


def write_pdf(src: Path, dst: Path, parsed: dict, findings: list[dict], summary: str = "") -> dict:
    import pymupdf

    doc = pymupdf.open(str(src))
    anchored = _annotate_pdf(doc, parsed, findings, summary=summary)
    doc.save(str(dst), garbage=3, deflate=True)
    return anchored


def write_image(src: Path, dst: Path, parsed: dict, findings: list[dict], summary: str = "") -> dict:
    import pymupdf

    img = pymupdf.open(str(src))
    pdf_bytes = img.convert_to_pdf()
    doc = pymupdf.open("pdf", pdf_bytes)
    anchored = _annotate_pdf(doc, parsed, findings, image_mode=True, summary=summary)
    doc.save(str(dst), garbage=3, deflate=True)
    return anchored


def write_text_copy(src: Path, dst: Path, parsed: dict, findings: list[dict], summary: str = "") -> dict:
    """PowerPoint, text and email copy can't hold Word comments, so the review copy is a Word file of the
    piece's text, slide by slide, with the comments on it. Changes still go into the original."""
    import tempfile

    import docx

    d = docx.Document()
    d.add_paragraph(f"Text of {src.name} for review. Make the changes in the original file.")
    paras = {}
    last_page = None
    for seg in parsed["segments"]:
        if seg.get("page_label") == "slide" and seg["page"] != last_page:
            d.add_heading(f"Slide {seg['page']}", level=2)
            last_page = seg["page"]
        p = d.add_heading(seg["text"], level=3) if seg["kind"] == "heading" else d.add_paragraph(seg["text"])
        paras[seg["id"]] = p._p
    index = {id(p): i for i, p in enumerate(docx_paragraphs(d))}
    mapped = {**parsed, "segments": [{**seg, "locator": {"p_index": index[id(paras[seg["id"]])]}}
                                     for seg in parsed["segments"]]}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "text.docx"
        d.save(str(base))
        return write_docx(base, dst, mapped, findings, summary)


def write_review_copy(src: Path, review_dir: Path, round_no: int, parsed: dict, findings: list[dict],
                      summary: str = "", *, submission_key: str | None = None) -> tuple[Path, dict]:
    """Returns the review copy's path and, per finding id, whether its comment sits exactly on the quote."""
    from .parse import TEXT_COPY_EXT

    ext = src.suffix.lower()
    out_ext = ".docx" if ext in {".docx"} | TEXT_COPY_EXT else ".pdf"
    name = f"{submission_key}-r{round_no} - review" if submission_key else f"{src.stem} - review r{round_no}"
    dst = review_dir / f"{name}{out_ext}"
    summary = f"{summary} {REPLY_HINT}".strip() if summary else summary
    anchored = {}
    if ext in TEXT_COPY_EXT:
        anchored = write_text_copy(src, dst, parsed, findings, summary)
    elif ext == ".docx":
        anchored = write_docx(src, dst, parsed, findings, summary)
    elif ext == ".pdf":
        anchored = write_pdf(src, dst, parsed, findings, summary)
    elif ext in IMAGE_EXT:
        anchored = write_image(src, dst, parsed, findings, summary)
    return dst, anchored


# ---------------------------------------------------------------- read decisions


def _docx_comments(path: Path):
    from lxml import etree as ET

    z = zipfile.ZipFile(str(path))
    names = set(z.namelist())
    comments = {}
    if "word/comments.xml" in names:
        root = ET.fromstring(z.read("word/comments.xml"))
        for c in root.iter(W + "comment"):
            cid = c.get(W + "id")
            pids = [p.get(W14 + "paraId") for p in c.iter(W + "p") if p.get(W14 + "paraId")]
            comments[cid] = {
                "id": cid,
                "author": c.get(W + "author") or "",
                "text": "".join(t.text or "" for t in c.iter(W + "t")).strip(),
                "pids": pids,
                "parent": None,
                "done": False,
                "anchor": "",
            }
    if "word/commentsExtended.xml" in names:
        root = ET.fromstring(z.read("word/commentsExtended.xml"))
        by_pid = {pid: c for c in comments.values() for pid in c["pids"]}
        for ce in root.iter(W15 + "commentEx"):
            pid, parent = ce.get(W15 + "paraId"), ce.get(W15 + "paraIdParent")
            c = by_pid.get(pid)
            if not c:
                continue
            if ce.get(W15 + "done") == "1":
                c["done"] = True
            if parent and parent in by_pid:
                c["parent"] = by_pid[parent]["id"]
    # anchored text
    root = ET.fromstring(z.read("word/document.xml"))
    open_ids: set[str] = set()
    doc_text = []
    for el in root.iter():
        if el.tag == W + "commentRangeStart":
            open_ids.add(el.get(W + "id"))
        elif el.tag == W + "commentRangeEnd":
            open_ids.discard(el.get(W + "id"))
        elif el.tag == W + "t":
            doc_text.append(el.text or "")
            for cid in open_ids:
                if cid in comments:
                    comments[cid]["anchor"] += el.text or ""
        elif el.tag == W + "p":
            doc_text.append(" ")
    return comments, "".join(doc_text)


def _pdf_annots(path: Path):
    import pymupdf

    doc = pymupdf.open(str(path))
    annots, text = [], []
    for page in doc:
        text.append(page.get_text())
        for a in page.annots() or []:
            if a.type[1] == "Popup":
                continue
            info = a.info
            state = ""
            try:
                state = (doc.xref_get_key(a.xref, "State")[1] or "").lstrip("/")
            except Exception:
                pass
            annots.append({
                "xref": a.xref,
                "irt": a.irt_xref,
                "author": info.get("title", ""),
                "text": (info.get("content") or "").strip(),
                "state": state,
                "anchor": page.get_textbox(a.rect).strip() if a.type[1] != "Text" else "",
                "page": page.number + 1,
            })
    return annots, " ".join(text)


CLOSED = ("overruled", "exception")


def read_decisions(review_copy: Path, findings: list[dict], verdicts: dict | None = None) -> dict:
    """Map each finding to a decision, and collect reviewer-added items. Decisions:

    - accepted: the reviewer said so (a reply, their own instruction, or marking the note resolved)
    - accepted_fixed: the quoted text was changed
    - overruled: the reviewer said the note is wrong
    - exception: the rule is right in general, but not for this piece ("Fine here")
    - accepted_silent: no sign either way. It stays on the change list, but doesn't count for or against the
      rule's record: only explicit decisions tune the rules.

    Replies to the checker's comments are read automatically only when they're unmistakable; the rest come
    back in "unclear" for Claude to classify, and are applied when their verdicts are passed in."""
    by_id = {f["id"]: f for f in findings}
    decisions = {fid: "accepted_silent" for fid in by_id}
    misses, unclear, changes = [], [], {}
    verdicts = {k: str(v).strip().lower() for k, v in (verdicts or {}).items()}

    def reply(reply_id: str, fid: str, text: str, rejected: bool = False):
        f = by_id.get(fid)
        if not f:
            return
        v = "overrule" if rejected else (verdicts.get(reply_id) or classify_reply(text))
        if v not in VERDICTS:
            unclear.append({"reply_id": reply_id, "finding": fid, "rule_id": f["rule_id"], "quote": f["quote"],
                            "comment": f["message"], "reply": text})
            return
        if v == "overrule":
            decisions[fid] = "overruled"
        elif v == "exception":
            decisions[fid] = "exception"
        elif v in ("accept", "change"):
            if decisions[fid] not in CLOSED:
                decisions[fid] = "accepted"
            if v == "change":
                changes[fid] = text
    if review_copy.suffix.lower() == ".docx":
        comments, doc_text = _docx_comments(review_copy)
        ours = {}
        for c in comments.values():
            m = TAG.search(c["text"])
            if c["author"] == AUTHOR and m:
                ours[c["id"]] = m.group(1)
        for c in comments.values():
            if c["parent"] in ours and c["author"] != AUTHOR and c["text"]:
                reply(f"c{c['id']}", ours[c["parent"]], c["text"])
        found_ids = set(ours.values())
        for cid, fid in ours.items():
            f = by_id.get(fid)
            if not f or decisions[fid] in CLOSED:
                continue
            anchor = comments[cid]["anchor"]
            where = anchor if (f.get("anchored") and anchor.strip()) else doc_text
            if f["quote"] and _exact(f["quote"]) not in _exact(where):
                decisions[fid] = "accepted_fixed"
            elif comments[cid]["done"] and decisions[fid] == "accepted_silent":
                decisions[fid] = "accepted"  # marked resolved in Word
        for fid, f in by_id.items():
            if fid not in found_ids and decisions[fid] not in CLOSED:
                if f["quote"] and _exact(f["quote"]) not in _exact(doc_text):
                    decisions[fid] = "accepted_fixed"
        notes = {c["id"] for c in comments.values() if c["author"] == AUTHOR and not TAG.search(c["text"])}
        for c in comments.values():
            # the reviewer's own comments, and their replies to the scorecard note, are things the checker missed
            if c["author"] != AUTHOR and c["text"] and (not c["parent"] or c["parent"] in notes):
                quote = "" if c["parent"] in notes else c["anchor"].strip()
                misses.append({"quote": quote, "comment": c["text"], "author": c["author"]})
    else:
        annots, _ = _pdf_annots(review_copy)
        ours = {}
        for a in annots:
            m = TAG.search(a["text"])
            if a["author"] == AUTHOR and m:
                ours[a["xref"]] = m.group(1)
        notes = {a["xref"] for a in annots if a["author"] == AUTHOR and not TAG.search(a["text"])}
        for a in annots:
            if a["irt"] in ours:
                fid = ours[a["irt"]]
                if a["state"] in ("Rejected", "Cancelled"):  # a status set in Acrobat ("Rejected set by Ann")
                    reply(f"a{a['xref']}", fid, a["text"], rejected=True)
                elif a["state"] in ("Accepted", "Completed"):
                    if decisions.get(fid) == "accepted_silent":
                        decisions[fid] = "accepted"
                elif a["text"]:
                    reply(f"a{a['xref']}", fid, a["text"])
            elif a["author"] != AUTHOR and a["text"] and (not a["irt"] or a["irt"] in notes):
                quote = "" if a["irt"] in notes else a["anchor"]
                misses.append({"quote": quote, "comment": a["text"], "author": a["author"], "page": a["page"]})
    return {"decisions": decisions, "misses": misses, "unclear": unclear, "changes": changes}


# ---------------------------------------------------------------- change list


def build_change_list(findings: list[dict], decisions: dict, misses: list[dict], changes: dict | None = None,
                      include_fixed: bool = False) -> dict:
    """include_fixed: the review copy was a text copy (PowerPoint, text), so text fixed there still has to be
    changed in the original."""
    items = []
    skip = set(CLOSED) | (set() if include_fixed else {"accepted_fixed"})
    for f in findings:
        d = decisions.get(f["id"], "accepted")
        if d in skip:
            continue
        if f["id"] in (changes or {}):  # the reviewer replied with their own instruction
            items.append({
                "order": (f.get("page") or 0, f["segment_id"]),
                "where": gate.location(f),
                "quote": f["quote"],
                "fix": None,
                "text": f"At “{f['quote']}”: {changes[f['id']]}",
                "source": "reviewer",
            })
            continue
        items.append({
            "order": (f.get("page") or 0, f["segment_id"]),
            "where": gate.location(f),
            "quote": f["quote"],
            "fix": f.get("fix"),
            "text": gate.fix_line({**f, "page": None, "section": None}),
            "source": "engine",
        })
    for m in misses:
        items.append({
            "order": (m.get("page") or 9999, 9999),
            "where": f"page {m['page']}" if m.get("page") else "",
            "quote": m.get("quote", ""),
            "fix": None,
            "text": (f"At “{m['quote']}”: {m['comment']}" if m.get("quote") else m["comment"]),
            "source": "reviewer",
        })
    items.sort(key=lambda i: i["order"])
    merged, conflicts = [], []
    by_quote: dict[str, dict] = {}
    said: set[tuple[str, str]] = set()
    for it in items:
        k = _norm(it["quote"]) if it["quote"] else None
        if k and k in by_quote:
            prev = by_quote[k]
            if prev["fix"] and it["fix"] and _norm(prev["fix"]) != _norm(it["fix"]):
                conflicts.append({"quote": it["quote"], "options": [prev["text"], it["text"]]})
            elif (k, it["text"]) not in said:  # a second note on the same words still counts; only a repeat doesn't
                said.add((k, it["text"]))
                merged.append(it)
                if it["fix"] and not prev["fix"]:
                    by_quote[k] = it  # a later, different fix for these words conflicts with this one
            continue
        if k:
            by_quote[k] = it
            said.add((k, it["text"]))
        merged.append(it)
    return {"items": merged, "conflicts": conflicts}


def write_change_list(path: Path, title: str, cl: dict) -> Path:
    import docx

    d = docx.Document()
    d.add_heading(f"Change list: {title}", level=1)
    if cl["conflicts"]:
        d.add_heading("Resolve before sending", level=2)
        for c in cl["conflicts"]:
            d.add_paragraph(f"“{c['quote']}” has two different instructions:", style="List Bullet")
            for o in c["options"]:
                d.add_paragraph(o, style="List Bullet 2")
    d.add_heading("Changes", level=2)
    for it in cl["items"]:
        where = f" ({it['where']})" if it["where"] else ""
        d.add_paragraph(f"{it['text'].rstrip('.')}{where}.", style="List Number")
    d.save(str(path))
    return path


def change_list_text(title: str, cl: dict) -> str:
    out = [f"Change list: {title}", ""]
    if cl["conflicts"]:
        out.append("RESOLVE BEFORE SENDING")
        for c in cl["conflicts"]:
            out.append(f"- “{c['quote']}” has two different instructions:")
            out += [f"    - {o}" for o in c["options"]]
        out.append("")
    for i, it in enumerate(cl["items"], 1):
        where = f" ({it['where']})" if it["where"] else ""
        out.append(f"{i}. {it['text'].rstrip('.')}{where}.")
    return "\n".join(out)
