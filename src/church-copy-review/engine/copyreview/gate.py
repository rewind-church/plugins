"""Merge findings, decide where each one goes, and write the submitter email."""
from __future__ import annotations

import re

from . import config

SEV_ORDER = {"blocker": 0, "major": 1, "minor": 2}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("’", "'").replace("‘", "'")
                  .replace("“", '"').replace("”", '"')).strip()


def precision(s: dict) -> tuple[int, float | None]:
    """(decisions, precision) from a rule's record. Only explicit decisions count: a reviewer accepting,
    fixing or resolving a note, or overruling it. Exceptions ("fine here") and untouched notes don't."""
    decided = s.get("accepted", 0) + s.get("overruled", 0)
    return decided, (s.get("accepted", 0) / decided if decided else None)


def effective_state(rule: dict, stats: dict, publication_type: str = "") -> str:
    """Rules move between reviewer_only and active on their own record, except pending policy rules.
    A rule that's often wrong for one kind of piece (letters, say) stops reaching senders for that kind only."""
    state = rule.get("state", "reviewer_only")
    if state == "off" or rule.get("pending"):
        return state
    g = config.gate()
    target = g["precision_targets"].get(rule["check"], 0.75)
    decided, p = precision(stats.get(rule["id"], {}))
    if decided >= g["min_decisions"]:
        if state == "reviewer_only" and rule["check"] != "auto" and p >= target:
            state = "active"
        elif state == "active" and p < target:
            state = "reviewer_only"
    if state == "active" and publication_type:
        by_type = ((stats.get("_by_type") or {}).get(publication_type.lower()) or {}).get(rule["id"], {})
        decided, p = precision(by_type)
        if decided >= g["min_decisions"] and p < target:
            state = "reviewer_only"
    return state


def merge(parsed: dict, engine_findings: list[dict], model_findings: list[dict], fixes: dict,
          stats: dict, model_rule_ids: set | None = None, publication_type: str = "") -> tuple[list[dict], list[dict]]:
    """Return (kept, dropped). Every kept finding has id, rule, severity, audience and location.

    Claude's findings are accepted only under the rules it was handed for this document (model_rule_ids), and
    never as blockers, whatever rule or severity they name: only the engine's own checks can hold a piece."""
    rules = config.rules()
    segs = {s["id"]: s for s in parsed["segments"]}
    full = _norm(" ".join(s["text"] for s in parsed["segments"]))
    kept, dropped, seen = [], [], set()

    def add(f, source):
        rule = rules.get(f.get("rule_id"))
        if not rule:
            dropped.append({**f, "why": "unknown rule"})
            return
        if source == "model" and model_rule_ids is not None and rule["id"] not in model_rule_ids:
            dropped.append({**f, "why": "not one of the rules Claude was asked to check for this document"})
            return
        state = effective_state(rule, stats, publication_type)
        if state == "off":
            return
        seg = segs.get(f.get("segment_id"))
        quote = f.get("quote") or ""
        if seg is not None and quote and _norm(quote) not in _norm(seg["text"]):
            seg = None  # wrong segment given; find the one that holds the quote
        if seg is None:
            seg = next((s for s in parsed["segments"] if _norm(quote) and _norm(quote) in _norm(s["text"])), None)
        if source == "model":
            if not quote or _norm(quote) not in full or seg is None:
                dropped.append({**f, "why": "quote not found in the document"})
                return
        if seg is None:
            dropped.append({**f, "why": "no location"})
            return
        severity = f.get("severity") if f.get("severity") in SEV_ORDER else rule["severity"]
        if severity == "blocker" and (source == "model" or rule["check"] != "auto"):
            severity = "major"  # only the engine's own checks can hold a document
        audience = "submitter"
        if state != "active" or severity == "minor" or seg.get("origin") == "image":
            audience = "reviewer"
        key = (rule["id"], _norm(quote).lower(), seg["id"])
        if key in seen:
            return
        seen.add(key)
        kept.append({
            "rule_id": rule["id"],
            "rule_title": rule["title"],
            "check": rule["check"],
            "severity": severity,
            "audience": audience,
            "quote": quote,
            "fix": f.get("fix"),
            "message": f.get("message") or rule.get("message", rule["title"]),
            "segment_id": seg["id"],
            "page": seg.get("page"),
            **({"page_label": seg["page_label"]} if seg.get("page_label") else {}),
            "section": seg.get("section"),
            "source": source,
        })

    for f in engine_findings:
        add(f, "engine")
    for f in model_findings:
        add(f, "model")
    kept.sort(key=lambda f: (f["segment_id"], SEV_ORDER[f["severity"]]))
    for i, f in enumerate(kept, 1):
        f["id"] = f"RP-{i}"
    for fid, fix in (fixes or {}).items():
        for f in kept:
            if f["id"] == fid and not f.get("fix"):
                f["fix"] = fix
    _combine_fixes(kept)
    return kept, dropped


def _combine_fixes(findings: list[dict]) -> None:
    """A correction whose text covers a smaller one includes it, so the change list never tells the designer to
    type back a mistake another note fixes ("Roamns 5:8; Isaiah 59:2" beside "Roamns" -> "Romans")."""
    changes = {f["id"]: f["fix"] for f in findings}  # as written, before any are combined
    for f in findings:
        if not f.get("fix"):
            continue
        inner = [g for g in findings if g["segment_id"] == f["segment_id"] and changes[g["id"]]
                 and len(g["quote"]) < len(f["quote"]) and g["quote"] in f["quote"]]
        for g in sorted(inner, key=lambda g: -len(g["quote"])):
            whole = re.compile(rf"(?<!\w){re.escape(g['quote'])}(?!\w)")  # never part of a longer word
            if len(whole.findall(f["fix"])) == 1:  # twice could mean the other one
                f["fix"] = whole.sub(lambda _: changes[g["id"]], f["fix"])


LEVELS = ["ready", "light_touch", "needs_work"]
LABELS = {"ready": "Ready", "light_touch": "Light touch", "needs_work": "Needs work"}


def scorecard(findings: list[dict], ratings: dict | None = None) -> list[dict]:
    """The rubric: one rating per dimension. Findings set the floor; Claude's rating can only make it stricter."""
    out = []
    for d in config.rubric()["dimensions"]:
        fs = [f for f in findings if f["rule_id"] in d["rules"]]
        blockers = sum(f["severity"] == "blocker" for f in fs)
        # only proven rules (the ones that reach submitters) can push a dimension to Needs work
        major = sum(f["severity"] == "major" and f["audience"] == "submitter" for f in fs)
        level = "needs_work" if blockers or major >= 3 else ("light_touch" if fs else "ready")
        note = ""
        r = (ratings or {}).get(d["id"]) or {}
        if r.get("rating") is not None:
            r = {**r, "rating": normalize_rating(r["rating"])}
        if r.get("rating") in LEVELS:
            if LEVELS.index(r["rating"]) > LEVELS.index(level):
                level = r["rating"]
            note = (r.get("note") or "").strip()
        out.append({"dimension": d["name"], "question": d["question"], "rating": LABELS[level],
                    "blockers": blockers, "major": major, "findings": len(fs), "note": note})
    return out


def normalize_rating(value) -> str | None:
    """Accept "Needs work", "needs-work", "needs_work" and so on."""
    v = re.sub(r"[\s-]+", "_", str(value).strip().lower())
    return v if v in LEVELS else None


def rating_warnings(ratings: dict | None) -> list[str]:
    ids = {d["id"] for d in config.rubric()["dimensions"]}
    out = []
    for k, r in (ratings or {}).items():
        if k not in ids:
            out.append(f"Unknown rubric dimension {k!r}; use one of {', '.join(sorted(ids))}.")
        elif normalize_rating((r or {}).get("rating")) is None:
            out.append(f"Rating for {k} must be ready, light_touch or needs_work; got {(r or {}).get('rating')!r}.")
    return out


def scorecard_text(sc: list[dict]) -> str:
    parts = []
    for s in sc:
        counts = f" ({s['findings']} finding{'s' if s['findings'] != 1 else ''})" if s["findings"] else ""
        note = f": {s['note']}" if s["note"] else ""
        parts.append(f"{s['dimension']}: {s['rating']}{counts}{note}")
    return "Scorecard. " + " | ".join(parts)


def route(findings: list[dict], round_no: int, asked_for_review: bool, direct: bool) -> str:
    blockers = [f for f in findings if f["audience"] == "submitter" and f["severity"] == "blocker"]
    if direct or asked_for_review or not blockers or round_no >= config.gate()["max_rounds"]:
        return "review"
    return "submitter"


def location(f: dict) -> str:
    parts = []
    label = f.get("page_label") or "page"
    if f.get("page"):
        parts.append(f"{label} {f['page']}")
    if f.get("section") and f["section"] not in ("Document", "Image", f"Page {f.get('page')}", f"Slide {f.get('page')}"):
        parts.append(f["section"])
    return ", ".join(parts)


_LINKISH = re.compile(r"https?://|www\.|\S+@\S+|\.(?:com|org|net|church)\b", re.I)


def fix_line(f: dict, for_sender: bool = False) -> str:
    """One line describing a finding. In email to a sender, Claude's free text is never used: the rule's own
    title stands in for its message, and its suggested fix is used only when it's short and holds no link or
    address (a submitted document can't put words of its choosing into the church's email)."""
    where = location(f)
    where = f" ({where})" if where else ""
    fix, message = f.get("fix"), f["message"]
    if for_sender and f.get("source") == "model":
        message = f.get("rule_title") or message
        if fix and (len(fix) > 120 or _LINKISH.search(fix)):
            fix = None
    if fix:
        last = fix.rstrip().rstrip("”’\"')]").rstrip()[-1:]  # look past closing quotes and brackets
        end = "" if not where and last and last in ".!?…" else "."  # the fix already ends a sentence: no second full stop
        return f"Change “{f['quote']}” to “{fix}”{where}{end}"
    return f"“{f['quote']}”{where}: {message}"


def email(findings: list[dict], route_to: str, title: str, sender_name: str = "") -> dict:
    """The reply to the sender. Like a copy desk: ask the sender only what only they can answer (blockers);
    the comms team fixes style itself, and the sender sees those as notes for next time."""
    g = config.gate()
    cap = g["fix_cap"]
    hello = f"Hi {sender_name.split()[0]}," if sender_name.strip() else "Hi,"
    sign = f"Thanks,\n{g['sender_name']}"
    items = sorted((f for f in findings if f["audience"] == "submitter"), key=lambda f: SEV_ORDER[f["severity"]])
    asks = [f for f in items if f["severity"] == "blocker"]
    notes = [f for f in items if f["severity"] != "blocker"]
    shown_asks = asks[:cap]
    shown_notes = notes[:max(0, cap - len(shown_asks))]
    numbered = lambda fs, start=1: [f"{i}. {fix_line(f, for_sender=True)}" for i, f in enumerate(fs, start)]
    body = [hello, ""]
    if route_to == "submitter":
        n = len(asks)
        subject = f"Got it: {title}. {n} thing{'s' if n != 1 else ''} to check"
        body += [f"Thanks for sending {title}. Before it goes to the comms team, please check "
                 f"{'this' if n == 1 else 'these'}:", "", *numbered(shown_asks)]
        if len(asks) > len(shown_asks):
            body += ["", f"There {'is' if len(asks) - len(shown_asks) == 1 else 'are'} "
                     f"{len(asks) - len(shown_asks)} more like these; the comms team will check them with you."]
        if notes:
            body += ["", "The comms team will take care of any small style fixes, so you don't need to change anything else."]
        body += ["", "Reply to this email with the updated file. If it's right as it is, just reply “send it on.”", "", sign]
    else:
        subject = f"Got it: {title}. It's with the comms team."
        body += [f"Thanks for sending {title}. It's with the comms team now, and we'll be in touch if anything needs changing."]
        if shown_asks:
            body += ["", "The comms team may check these with you:", "", *numbered(shown_asks)]
        if shown_notes:
            body += ["", "A few style notes for next time (we'll fix these for you):", "",
                     *numbered(shown_notes, len(shown_asks) + 1)]
        more = len(items) - len(shown_asks) - len(shown_notes)
        if more:
            body += ["", f"There {'is' if more == 1 else 'are'} {more} more small note{'s' if more != 1 else ''}; "
                     "the comms team will handle them."]
        body += ["", sign]
    shown = shown_asks + (shown_notes if route_to != "submitter" else [])
    # rule IDs in small print, for tuning
    if shown:
        body += ["", "Ref: " + ", ".join(f"{f['id']} {f['rule_id']}" for f in shown)]
    return {"subject": subject, "body": "\n".join(body)}
