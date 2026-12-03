"""Tuning: what the reviewers' decisions say about each rule, the weekly report, and the team's decisions
about rules (turn a rule on for senders, keep it for reviewers, or turn it off)."""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from . import config, gate

STATES = ("active", "reviewer_only", "off")
STATE_WORDS = {"active": "reaches senders", "reviewer_only": "reviewers only", "off": "off"}


def suggestions(rows: list[dict], g: dict) -> dict:
    """Changes the record supports. Nothing changes until the team says so (house_style decide), except what
    the house style's settings already let happen on its own."""
    rules = config.rules()
    promote, decide, turn_off = [], [], []
    for r in rows:
        rule = rules.get(r["rule_id"], {})
        decided = r["accepted"] + r["overruled"]
        p = r["precision"]
        if decided < g["min_decisions"] or p is None:
            continue
        target = r["target"] or 0.75
        item = {"rule_id": r["rule_id"], "title": r["title"], "precision": p, "decisions": decided}
        if rule.get("pending"):
            to = "active" if p >= target else ("off" if p < 0.5 else None)
            if to:
                decide.append({**item, "suggest": to, "do": {"decide": {r["rule_id"]: to}}})
        elif r["state"] == "reviewer_only" and r["check"] == "auto" and p >= target:
            promote.append({**item, "do": {"decide": {r["rule_id"]: "active"}}})
        elif r["state"] != "off" and p < 0.5:
            turn_off.append({**item, "do": {"decide": {r["rule_id"]: "off"}}})
    return {"ready_to_promote": promote, "ready_to_decide": decide, "consider_turning_off": turn_off}


# ---------------------------------------------------------------- the team's decisions about rules


def _rule_block(text: str, rule_id: str) -> tuple[int, int] | None:
    m = re.search(rf"^  - id: {re.escape(rule_id)}\s*$", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^  - id: |^  # |^\S", text[m.end():], re.M)
    return m.start(), m.end() + (nxt.start() if nxt else len(text) - m.end())


def decide(decisions: dict[str, str]) -> list[dict]:
    """Set rules' states in the church's own rules.yaml, keeping its comments and layout. A decided rule is no
    longer pending. Returns what changed."""
    if not config.in_workspace():
        raise ValueError("This review folder has no House Style folder yet; install the starter first.")
    path = config.profile_dir() / "rules.yaml"
    text = path.read_text(encoding="utf-8")
    rules = config.rules()
    changed = []
    for rid, state in decisions.items():
        state = str(state).strip().lower().replace(" ", "_").replace("-", "_")
        state = {"on": "active", "senders": "active", "reviewer": "reviewer_only", "reviewers": "reviewer_only"}.get(state, state)
        if rid not in rules:
            raise ValueError(f"Unknown rule {rid}.")
        if state not in STATES:
            raise ValueError(f"{rid}: state must be active (reaches senders), reviewer_only or off.")
        if state == "active" and rules[rid]["severity"] == "minor":
            raise ValueError(f"{rid} is a minor rule: minor notes only ever go to reviewers. Use reviewer_only or off.")
        span = _rule_block(text, rid)
        if span is None:
            raise ValueError(f"Couldn't find {rid} in rules.yaml.")
        block = text[span[0]:span[1]]
        line = '    state: "off"' if state == "off" else f"    state: {state}"  # a bare off reads as false
        new = re.sub(r"^    state: .*$", line, block, count=1, flags=re.M)
        new = re.sub(r"^    pending: .*\n", "", new, flags=re.M)
        text = text[:span[0]] + new + text[span[1]:]
        changed.append({"rule_id": rid, "title": rules[rid]["title"], "was": rules[rid].get("state"),
                        "was_pending": bool(rules[rid].get("pending")), "now": state})
    path.write_text(text, encoding="utf-8")
    return changed


FACT_KEYS = {"address", "city", "other_addresses", "phones", "emails", "emails_complete", "rooms", "service_times",
             "events_url"}


def set_facts(facts: dict) -> dict:
    """Update the church's facts.yaml (keeps its explanatory comments at the top)."""
    import yaml

    if not config.in_workspace():
        raise ValueError("This review folder has no House Style folder yet; install the starter first.")
    unknown = sorted(set(facts) - FACT_KEYS)
    if unknown:
        raise ValueError(f"Unknown facts {unknown}; use {sorted(FACT_KEYS)}.")
    path = config.profile_dir() / "facts.yaml"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    head = "".join(line + "\n" for line in text.splitlines() if line.startswith("#"))
    data = (yaml.safe_load(text) or {}) if text else {}
    for k, v in facts.items():
        if k in ("other_addresses", "phones", "emails", "rooms", "service_times"):
            v = [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x).strip()]
        elif k == "emails_complete":
            v = bool(v) and str(v).lower() not in ("false", "no", "0")
        else:
            v = str(v).strip()
        data[k] = v
    path.write_text(head + "\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return config.facts()


# ---------------------------------------------------------------- the weekly report


def _when(s: str | None):
    try:
        return dt.datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def report(store, days: int = 7) -> dict:
    """What happened in the last `days` days and what the record suggests changing."""
    import json

    from . import core, tracker

    since = dt.datetime.now().astimezone() - dt.timedelta(days=days)
    rows = [r for r in tracker.rows(store) if (_when(r["finished_at"]) or since) >= since]
    fired: dict[str, int] = {}
    overrules, exceptions, misses = [], [], []
    for p in sorted((store.dir / "findings").glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        at = _when(data.get("at"))
        if at and at >= since:
            for f in data.get("findings") or []:
                fired[f["rule_id"]] = fired.get(f["rule_id"], 0) + 1
        decided = _when(data.get("decided_at"))
        if decided and decided >= since:
            for f in data.get("findings") or []:
                if f.get("decision") == "overruled":
                    overrules.append({"rule_id": f["rule_id"], "quote": f["quote"][:80], "title": data.get("title")})
                elif f.get("decision") == "exception":
                    exceptions.append({"rule_id": f["rule_id"], "quote": f["quote"][:80], "title": data.get("title")})
            for m in data.get("misses") or []:
                misses.append({"title": data.get("title"), "quote": (m.get("quote") or "")[:80], "comment": m["comment"][:200]})
    stats = core.rule_stats(str(store.workspace))
    rules = config.rules()
    waiting = [{"submission": k, "title": s.get("title"), "since": (s.get("rounds") or [{}])[-1].get("at")}
               for k, s in store.log()["submissions"].items() if s.get("status") == "in review"]
    decided_rows = [r for r in rows if r["change_list_at"]]
    unreviewed = sum(int(r["unreviewed"] or 0) for r in decided_rows)
    total_notes = sum(int(r[k] or 0) for r in decided_rows
                      for k in ("accepted", "fixed_by_reviewer", "overruled", "exceptions", "unreviewed"))
    return {
        "days": days,
        "reviews": len(rows),
        "submissions": len({r["submission"] for r in rows}),
        "back_to_sender": sum(r["route"] == tracker.SENDER_FEEDBACK_ROUTE for r in rows),
        "to_comms_team": sum(r["route"] == "comms team" for r in rows),
        "change_lists": len(decided_rows),
        "waiting_on_comms_team": waiting,
        "notes_left_unreviewed": f"{unreviewed} of {total_notes}" if total_notes else "0",
        "most_common": sorted(({"rule_id": k, "title": rules.get(k, {}).get("title", k), "count": v}
                               for k, v in fired.items()), key=lambda x: -x["count"])[:8],
        "overruled": overrules[:20],
        "exceptions": exceptions[:20],
        "reviewer_added": misses[:20],
        "pending_policies": [{"rule_id": rid, "title": r["title"]} for rid, r in rules.items() if r.get("pending")],
        "ready_to_promote": stats["ready_to_promote"],
        "ready_to_decide": stats["ready_to_decide"],
        "consider_turning_off": stats["consider_turning_off"],
        "dashboard": str(store.review / "Review dashboard.html"),
    }
