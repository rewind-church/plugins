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
    if f.get("in_picture"):  # its words can't be highlighted, so say which ones
        where += f"In the {gate.inside(f)}, “{f['quote']}”: "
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


def _picture_runs(para) -> list:
    return [r for r in _runs(para) if next(r._r.iter(W + "drawing", W + "pict", W + "object"), None) is not None]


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
            idx = joined.find(f["quote"]) if f["quote"] and not seg.get("picture") else -1
            chosen = _isolate(para, idx, idx + len(f["quote"])) if idx >= 0 else []
            exact = bool(chosen)
            runs = chosen or (_picture_runs(para) if seg.get("picture") else None) or _runs(para)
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
    in_pictures: dict[int, int] = {}
    for f in findings:
        seg = segs.get(f["segment_id"])
        pno = (seg.get("page") or 1) - 1 if seg else 0
        pno = min(max(pno, 0), len(doc) - 1)
        page = doc[pno]
        annot = None
        in_picture = bool(seg and seg.get("picture"))
        if not image_mode and not in_picture and f["quote"]:
            clip = pymupdf.Rect(seg["locator"]["bbox"]) if seg and seg["locator"].get("bbox") else None
            quads = page.search_for(f["quote"], clip=clip, quads=True) or page.search_for(f["quote"], quads=True)
            if quads:
                annot = page.add_highlight_annot(quads[0])
                anchored[f["id"]] = True
        if annot is None:
            if seg and seg["locator"].get("bbox") and not image_mode:
                x, y = seg["locator"]["bbox"][0], seg["locator"]["bbox"][1]
                if in_picture:  # a picture's notes sit under each other, clear of the scorecard and the page's end
                    n = in_pictures[pno] = in_pictures.get(pno, -1) + 1
                    top = min(max(y + 4, 28 if pno == 0 and summary else 4), page.rect.height - 24)
                    rows = max(1, int((page.rect.height - top) // 24))
                    x, y = x + 4 + 24 * (n // rows), top + 24 * (n % rows)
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
    last_page = last_picture = None
    for seg in parsed["segments"]:
        if seg.get("page_label") == "slide" and seg["page"] != last_page:
            d.add_heading(f"Slide {seg['page']}", level=2)
            last_page = seg["page"]
        picture = (seg["picture"], seg["page"]) if seg.get("picture") else None
        if picture and picture != last_picture:
            d.add_paragraph().add_run(f"Words in a {seg.get('picture_kind', 'picture')}:").italic = True
        last_picture = picture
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
                      summary: str = "", *, label: str = "") -> tuple[Path, dict]:
    """Returns the review copy's path and, per finding id, whether its comment sits exactly on the quote."""
    from .parse import TEXT_COPY_EXT

    ext = src.suffix.lower()
    out_ext = ".docx" if ext in {".docx"} | TEXT_COPY_EXT else ".pdf"
    dst = review_dir / f"{label or src.stem} - review r{round_no}{out_ext}"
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


def _marked_text(annot, chars: list) -> str:
    """Exactly the characters under a highlight or strikeout. Its rectangle would also take in nearby lines."""
    points = annot.vertices or []
    parts = []
    for i in range(0, len(points) - 3, 4):  # one box per line of text
        xs, ys = [x for x, _ in points[i:i + 4]], [y for _, y in points[i:i + 4]]
        parts.append("".join(c for c, x, y in chars if min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys)))
    return " ".join(" ".join(parts).split())


def _pdf_annots(path: Path):
    import pymupdf

    doc = pymupdf.open(str(path))
    annots, text = [], []
    for page in doc:
        text.append(page.get_text())
        chars = [(c["c"], (c["bbox"][0] + c["bbox"][2]) / 2, (c["bbox"][1] + c["bbox"][3]) / 2)
                 for block in page.get_text("rawdict")["blocks"] for line in block.get("lines", [])
                 for span in line["spans"] for c in span["chars"]]
        for a in page.annots() or []:
            if a.type[1] == "Popup":
                continue
            info = a.info
            state = ""
            try:
                kind, value = doc.xref_get_key(a.xref, "State")
                state = "" if kind == "null" else (value or "").lstrip("/")
            except Exception:
                pass
            annots.append({
                "xref": a.xref,
                "irt": a.irt_xref,
                "author": info.get("title", ""),
                "text": (info.get("content") or "").strip(),
                "state": state,
                "type": a.type[1],
                "anchor": (_marked_text(a, chars) if a.type[1] in MARKUP else
                           page.get_textbox(a.rect).strip() if a.type[1] not in ("Text", "Caret") else ""),
                "page": page.number + 1,
            })
    return annots, " ".join(text)


CLOSED = ("overruled", "exception")
# Review statuses from Acrobat's menu, and what each one says about a note. "None" clears an earlier status;
# the check mark (Marked) is a private reminder.
STATUSES = {"Accepted": "accept", "Completed": "accept", "Rejected": "overrule", "Cancelled": "overrule",
            "None": None, "Marked": None, "Unmarked": None}
MARKUP = ("Highlight", "Underline", "Squiggly", "StrikeOut")


def _thread(item, parents: dict):
    """The comment that started a thread."""
    seen = set()
    while parents.get(item) and item not in seen:
        seen.add(item)
        item = parents[item]
    return item


def read_decisions(review_copy: Path, findings: list[dict], verdicts: dict | None = None) -> dict:
    """Map each finding to a decision, and collect reviewer-added items. Decisions:

    - accepted: the reviewer said so (a reply, their own instruction, or marking the note resolved)
    - accepted_fixed: the quoted text was changed
    - overruled: the reviewer said the note is wrong
    - exception: the rule is right in general, but not for this piece ("Fine here")
    - disputed: reviewers disagree, so a person decides before the list goes out
    - accepted_silent: no sign either way. It stays on the change list, but doesn't count for or against the
      rule's record: only explicit decisions tune the rules.

    Replies to the checker's comments are read automatically only when they're unmistakable; the rest come
    back in "unclear" for Claude to classify, and are applied when their verdicts are passed in."""
    by_id = {f["id"]: f for f in findings}
    decisions = {fid: "accepted_silent" for fid in by_id}
    misses, unclear, changes, other = [], [], {}, []  # changes: {finding: [each reviewer's own instruction]}
    verdicts = {k: str(v).strip().lower() for k, v in (verdicts or {}).items()}

    said: dict[str, dict] = {fid: {} for fid in by_id}  # {finding: {reviewer: their latest verdict}}
    status: dict[str, dict] = {fid: {} for fid in by_id}  # the same, from Acrobat's status menu
    replies: dict[str, list] = {fid: [] for fid in by_id}

    def reply(reply_id: str, fid: str, text: str, author: str):
        f = by_id.get(fid)
        if not f:
            return
        earlier = list(replies[fid])
        replies[fid].append({"author": author, "reply": text})
        # "No" means the note is wrong only when it answers the note. After another reply, it may answer that.
        v = verdicts.get(reply_id) or (None if earlier else classify_reply(text))
        if v not in VERDICTS:
            unclear.append({"reply_id": reply_id, "finding": fid, "rule_id": f["rule_id"], "quote": f["quote"],
                            "comment": f["message"], "earlier_replies": earlier, "reply": text})
            return
        if v == "note":
            other.append({"quote": f["quote"], "reply": text})
            return
        who = author or reply_id
        said[fid][who] = v
        if v == "change":
            changes.setdefault(fid, []).append((who, text))
        elif v in ("overrule", "exception"):  # a later "no" takes back the same reviewer's earlier instruction
            changes[fid] = [c for c in changes.get(fid, []) if c[0] != who]

    def settle():
        """Turn what the reviewers said about each note into one decision."""
        for fid in by_id:
            votes = set({**status[fid], **said[fid]}.values())  # words win over a status from the same person
            no, yes = votes & {"overrule", "exception"}, votes & {"accept", "change"}
            if no and yes:
                decisions[fid] = "disputed"
            elif no:
                decisions[fid] = "overruled" if "overrule" in no else "exception"
            elif yes:
                decisions[fid] = "accepted"
        for fid in list(changes):
            changes[fid] = [text for _, text in changes[fid]]
            if not changes[fid]:
                del changes[fid]

    def added(root, comment: dict, thread: dict):
        """A reviewer's own comment. A reply to it stays with it."""
        if root in thread:
            thread[root].setdefault("replies", []).append(comment["comment"])
        else:
            thread[root] = comment
            misses.append(comment)

    if review_copy.suffix.lower() == ".docx":
        comments, doc_text = _docx_comments(review_copy)
        ours = {}
        for c in comments.values():
            m = TAG.search(c["text"])
            if c["author"] == AUTHOR and m:
                ours[c["id"]] = m.group(1)
        parents = {c["id"]: c["parent"] for c in comments.values()}
        for c in comments.values():
            root = _thread(c["id"], parents)
            if root in ours and c["id"] != root and c["author"] != AUTHOR and c["text"]:
                reply(f"c{c['id']}", ours[root], c["text"], c["author"])
        settle()
        found_ids = set(ours.values())
        for cid, fid in ours.items():
            f = by_id.get(fid)
            if not f or decisions[fid] in (*CLOSED, "disputed"):
                continue
            anchor = comments[cid]["anchor"]
            where = anchor if (f.get("anchored") and anchor.strip()) else doc_text
            if f.get("in_picture"):  # its words were never text here, so a missing quote proves nothing
                if comments[cid]["done"] and decisions[fid] == "accepted_silent":
                    decisions[fid] = "accepted"
            elif f["quote"] and _exact(f["quote"]) not in _exact(where):
                decisions[fid] = "accepted_fixed"
            elif comments[cid]["done"] and decisions[fid] == "accepted_silent":
                decisions[fid] = "accepted"  # marked resolved in Word
        for fid, f in by_id.items():
            if fid not in found_ids and not f.get("in_picture") and decisions[fid] not in (*CLOSED, "disputed"):
                if f["quote"] and _exact(f["quote"]) not in _exact(doc_text):
                    decisions[fid] = "accepted_fixed"
        notes = {c["id"] for c in comments.values() if c["author"] == AUTHOR and not TAG.search(c["text"])}
        thread = {}
        for c in sorted(comments.values(), key=lambda c: bool(c["parent"])):  # comments before their replies
            # the reviewer's own comments, and their replies to the scorecard note, are things the checker missed
            root = _thread(c["id"], parents)
            if c["author"] != AUTHOR and c["text"] and root not in ours:
                quote = "" if root in notes else comments[root]["anchor"].strip()
                added(c["id"] if root in notes else root,
                      {"quote": quote, "comment": c["text"], "author": c["author"]}, thread)
    else:
        annots, _ = _pdf_annots(review_copy)
        ours = {}
        for a in annots:
            m = TAG.search(a["text"])
            if a["author"] == AUTHOR and m:
                ours[a["xref"]] = m.group(1)
        notes = {a["xref"] for a in annots if a["author"] == AUTHOR and not TAG.search(a["text"])}
        by_xref = {a["xref"]: a for a in annots}
        parents = {a["xref"]: a["irt"] if a["irt"] in by_xref else None for a in annots}
        # Some apps put "Unmarked" on ordinary replies, so a check mark with words of its own is a reply.
        is_status = lambda a: (a["state"] in STATUSES and parents[a["xref"]] is not None and not (
            a["state"] in ("Marked", "Unmarked") and a["text"] and not a["text"].startswith(f"{a['state']} set by")))

        def depth(a) -> int:
            n, seen, x = 0, set(), parents[a["xref"]]
            while x and x not in seen:
                n, x = n + 1, parents[seen.add(x) or x]
            return n

        thread, struck = {}, {}
        for a in annots:  # Acrobat's Replace Text: a caret with the new words, and the crossed-out words grouped to it
            parent = by_xref.get(parents[a["xref"]])
            if a["type"] == "StrikeOut" and not a["text"] and parent and parent["type"] == "Caret":
                struck[parent["xref"]] = a["anchor"]
        for a in sorted(annots, key=depth):  # comments before their replies, and each status before the one replacing it
            root = _thread(a["xref"], parents)
            if a["author"] == AUTHOR:
                continue
            if is_status(a):
                at, seen = by_xref[parents[a["xref"]]], set()
                while is_status(at) and at["xref"] not in seen:  # Acrobat adds a new status under the last one
                    seen.add(at["xref"])
                    at = by_xref[parents[at["xref"]]]
                fid = ours.get(at["xref"])
                if fid in status and a["state"] not in ("Marked", "Unmarked"):
                    status[fid].pop(a["author"], None)
                    if STATUSES[a["state"]]:
                        status[fid][a["author"]] = STATUSES[a["state"]]
            elif root in ours:
                if a["text"]:
                    reply(f"a{a['xref']}", ours[root], a["text"], a["author"])
            elif a["text"] or a["xref"] in struck or (a["type"] in MARKUP and root == a["xref"]):
                quote = "" if root in notes else by_xref[root]["anchor"]
                comment = a["text"]
                if a["xref"] in struck:
                    quote = struck[a["xref"]]
                    comment = f"Replace with “{comment}”" if comment else ""
                if not comment and (a["type"] == "StrikeOut" or a["xref"] in struck):
                    comment = ("Crossed out by the reviewer. Delete it" if quote else
                               "Something is crossed out in the review copy. Delete it")
                elif not comment:  # marked, with no word about why
                    other.append({"quote": quote, "reply": f"({a['type'].lower()} on page {a['page']}, with no comment)"})
                    continue
                added(a["xref"] if root in notes else root,
                      {"quote": quote, "comment": comment, "author": a["author"], "page": a["page"]}, thread)
        settle()
    return {"decisions": decisions, "misses": misses, "unclear": unclear, "changes": changes, "other": other}


# ---------------------------------------------------------------- change list


# Added to a note's message by checks.collapse_repeats when a rule fires too often to mark every place.
MORE = re.compile(r" The same applies in (\d+) more places? in this document\.$")


def _places(wheres: list[str], more: int) -> str:
    """Where to make a change, for example "page 1 twice; page 5, and 3 more like this"."""
    out = []
    for w in dict.fromkeys(wheres):
        n = wheres.count(w)
        name = w or ("before the first heading" if any(wheres) else "")
        out.append(" ".join(x for x in (name, {1: "", 2: "twice"}.get(n, f"{n} times")) if x))
    text = "; ".join(x for x in out if x)
    return ", ".join(x for x in (text, f"and {more} more like this" if more else "") if x)


def build_change_list(findings: list[dict], decisions: dict, misses: list[dict], changes: dict | None = None,
                      include_fixed: bool = False) -> dict:
    """Every note the reviewers didn't turn down ends up under "Changes" or "Resolve before sending".

    changes: {finding id: [each reviewer's own instruction]}
    include_fixed: the review copy was a text copy (PowerPoint, text), so text fixed there still has to be
    changed in the original."""
    items: list[dict] = []
    conflicts: dict[tuple, dict] = {}

    def conflict(key: tuple, quote: str, where: str, *options: str):
        c = conflicts.setdefault(key, {"quote": quote, "where": where, "options": []})
        c["options"] += [o for o in options if o not in c["options"]]

    def unmarked(item: dict, here: str):
        """The last marked note speaks for the places that weren't marked. Settling that one doesn't settle them."""
        if item["more"]:
            n = item["more"]
            items.append({**item, "more": 0, "source": "unmarked", "text":
                          f"“{item['quote']}”: {here}, but {n} more like this {'was' if n == 1 else 'were'}n't marked. "
                          "Check whether they need the change"})

    decided = lambda f: decisions.get(f["id"], "accepted")
    wanted = {f["rule_id"] for f in findings if decided(f) not in CLOSED}
    for f in findings:
        d = decided(f)
        more = MORE.search(f["message"])
        item = {"order": (f.get("page") or 0, f["segment_id"]), "where": gate.location(f), "quote": f["quote"],
                "fix": None, "source": "reviewer", "more": int(more.group(1)) if more else 0}
        own = [f"At “{f['quote']}”: {t}" for t in dict.fromkeys((changes or {}).get(f["id"], []))]
        line = gate.fix_line({**f, "message": MORE.sub("", f["message"]), "page": None, "section": None, "in_picture": None})
        if d == "disputed":  # one reviewer turned the note down and another agrees with it or wants a change
            conflict((f["id"],), f["quote"], item["where"], f"Leave “{f['quote']}” as it is.", *(own or [line]))
            unmarked(item, "still to be decided here")
        elif own:
            items.append({**item, "text": own[0]})
            if len(own) > 1:
                conflict((f["id"],), f["quote"], item["where"], *own)
        elif d == "accepted_fixed" and not include_fixed:
            unmarked(item, "fixed in the review copy")
        elif d == "exception" or (d == "overruled" and f["rule_id"] in wanted):
            unmarked(item, "fine here")
        elif d != "overruled":
            items.append({**item, "fix": f.get("fix"), "text": line, "source": "engine"})
    for i, m in enumerate(misses):
        text = f"At “{m['quote']}”: {m['comment']}" if m.get("quote") else m["comment"]
        for r in m.get("replies", []):
            text = f"{text.rstrip('.')}. Reply: {r}"
        items.append({"order": (m.get("page") or 9999, 9999 + i), "where": f"page {m['page']}" if m.get("page") else "",
                      "quote": m.get("quote", ""), "fix": None, "text": text, "source": "added", "more": 0})
    items.sort(key=lambda i: i["order"])
    merged: list[dict] = []
    said: dict[tuple, dict] = {}  # the same note again: one line that names every place
    fixes: dict[tuple, dict] = {}  # two corrections for the same words in the same place: a conflict
    items, unplaced = [], items
    for it in unplaced:
        it["places"] = [(it["order"], it["where"])]
        k = _norm(it["quote"]) if it["quote"] else None
        if k and it["fix"]:
            first = fixes.setdefault((k, it["where"]), it)
            if _exact(first["fix"]) != _exact(it["fix"]):
                conflict((k, it["where"]), it["quote"], it["where"], first["text"], it["text"])
                unmarked(it, "two corrections here")
                continue
        same = said.setdefault((k, it["text"], it["source"]), it) if k else it
        if same is it:
            merged.append(it)
        else:
            same["places"] += [p for p in it["places"] if p not in same["places"]]
            same["more"] += it["more"]
    for it in items:  # added by unmarked() above
        merged.append({**it, "places": [(it["order"], it["where"])]})
    for it in merged:
        it["where"] = _places([where for _, where in it.pop("places")], it.pop("more"))
    return {"items": merged, "conflicts": list(conflicts.values())}


def _conflict_line(c: dict) -> str:
    where = f" ({c['where']})" if c["where"] else ""
    n = {2: "two", 3: "three"}.get(len(c["options"]), len(c["options"]))
    return f"“{c['quote']}”{where} has {n} different instructions:"


def write_change_list(path: Path, title: str, cl: dict) -> Path:
    import docx

    d = docx.Document()
    d.add_heading(f"Change list: {title}", level=1)
    if cl["conflicts"]:
        d.add_heading("Resolve before sending", level=2)
        for c in cl["conflicts"]:
            d.add_paragraph(_conflict_line(c), style="List Bullet")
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
            out.append(f"- {_conflict_line(c)}")
            out += [f"    - {o}" for o in c["options"]]
        out.append("")
    for i, it in enumerate(cl["items"], 1):
        where = f" ({it['where']})" if it["where"] else ""
        out.append(f"{i}. {it['text'].rstrip('.')}{where}.")
    return "\n".join(out)
