"""The review log: what happened to every document, for the team and for whoever maintains the setup.

Two files, each kept in two places:

- `activity.jsonl`: one line per step (prepared, finished, email sent, change list), appended as it happens.
- `Review log.csv`: one row per review round, rebuilt from the records after every step. Opens in Excel.

The shared copies live in the OneDrive review folder (`Review/Review log.csv`, `Review/.copy-review/
activity.jsonl`) so the team sees them; local copies live in the engine's folder on the reviewing computer,
so there's a record even if OneDrive is syncing or someone has the spreadsheet open.

Only document details and process details are logged (file name, type, pages, words, counts, ratings,
timings): never the document's text.
"""
from __future__ import annotations

import csv
import io
import json
import time
from pathlib import Path

from . import __version__, config
from .state import local_data_dir, now

COLUMNS = [
    "submission", "round", "title", "file", "format", "pages", "words", "file_kb", "publication_type", "channel",
    "ministry", "sender", "mode", "prepared_at", "finished_at", "check_seconds", "route", "sender_questions",
    "sender_notes", "reviewer_notes", "claude_findings", "claude_dropped", "accuracy", "mechanics", "house_style",
    "voice", "design", "review_copy", "email_status", "email_sent_at", "change_list_at", "accepted", "fixed_by_reviewer",
    "overruled", "exceptions", "unreviewed", "reviewer_added", "status", "house_style_name", "engine_version",
]
SHARED_TABLE = "Review log.csv"
DASHBOARD = "Review dashboard.html"
SENDER_FEEDBACK_ROUTE = "sender feedback recommended"


def local_dir(store) -> Path:
    d = local_data_dir() / "logs" / store.work.name
    d.mkdir(parents=True, exist_ok=True)
    return d


def doc_meta(path: Path, parsed: dict) -> dict:
    """Facts about a document, without its text."""
    words = sum(len(s["text"].split()) for s in parsed["segments"])
    pages = parsed.get("page_count") or len({s.get("page") for s in parsed["segments"] if s.get("page")}) or None
    return {
        "file": path.name,
        "format": parsed["format"],
        "pages": pages,
        "words": words,
        "file_kb": round(path.stat().st_size / 1024, 1) if path.exists() else None,
        "text_blocks": len(parsed["segments"]),
        "images": len(parsed.get("images") or []),
        "links": len(parsed.get("links") or []),
        "transcribed": any(s.get("origin") == "image" for s in parsed["segments"]),
    }


def event(store, kind: str, **data) -> dict:
    """Append one step to both activity logs. Logging never stops a review."""
    entry = {"at": now(), "event": kind, "engine": __version__, "house_style": config.profile().get("name"),
             **{k: v for k, v in data.items() if v is not None}}
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    for path in (store.dir / "activity.jsonl", local_dir(store) / "activity.jsonl"):
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass
    return entry


def rows(store) -> list[dict]:
    """One row per review round, from the shared records."""
    log = store.log()
    out = []
    for key, sub in log["submissions"].items():
        for r in sub.get("rounds", []):
            data = store.load_findings(str(store.dir / "findings" / Path(r["findings"]).name)) if r.get("findings") else {}
            meta = data.get("doc") or {}
            fs = data.get("findings") or []
            sc = {s["dimension"]: s["rating"] for s in data.get("scorecard") or []}
            dec = [f.get("decision") for f in fs]
            res = data.get("result") or {}
            out.append({
                "submission": key,
                "round": r.get("round"),
                "title": data.get("title") or sub.get("title"),
                "file": meta.get("file") or Path(r.get("file", "")).name,
                "format": meta.get("format"),
                "pages": meta.get("pages"),
                "words": meta.get("words"),
                "file_kb": meta.get("file_kb"),
                "publication_type": (data.get("classification") or {}).get("publication_type"),
                "channel": (data.get("classification") or {}).get("channel"),
                "ministry": (data.get("classification") or {}).get("ministry"),
                "sender": sub.get("sender"),
                "mode": data.get("mode"),
                "prepared_at": data.get("prepared_at"),
                "finished_at": r.get("at"),
                "check_seconds": data.get("check_seconds"),
                "route": SENDER_FEEDBACK_ROUTE if r.get("route") == "submitter" else "comms team",
                "sender_questions": sum(f["severity"] == "blocker" and f["audience"] == "submitter" for f in fs),
                "sender_notes": sum(f["severity"] != "blocker" and f["audience"] == "submitter" for f in fs),
                "reviewer_notes": sum(f["audience"] == "reviewer" for f in fs),
                "claude_findings": sum(f.get("source") == "model" for f in fs),
                "claude_dropped": len(data.get("dropped") or []),
                "accuracy": sc.get("Accuracy"),
                "mechanics": sc.get("Mechanics"),
                "house_style": sc.get("House style"),
                "voice": sc.get("Voice"),
                "design": sc.get("Design"),
                "review_copy": Path(r["review_copy"]).name if r.get("review_copy") else "",
                "email_status": ("confirmed_sent" if (r.get("email") or {}).get("status") == "confirmed_sent"
                                 else "awaiting_confirmation" if r.get("email") else ""),
                "email_sent_at": ((r.get("email") or {}).get("sent_at", "")
                                   if (r.get("email") or {}).get("status") == "confirmed_sent" else ""),
                "change_list_at": data.get("decided_at", ""),
                "accepted": dec.count("accepted") if data.get("decided_at") else "",
                "fixed_by_reviewer": dec.count("accepted_fixed") if data.get("decided_at") else "",
                "overruled": dec.count("overruled") if data.get("decided_at") else "",
                "exceptions": dec.count("exception") if data.get("decided_at") else "",
                "unreviewed": dec.count("accepted_silent") + dec.count("disputed") if data.get("decided_at") else "",
                "reviewer_added": len(data.get("misses") or []) if data.get("decided_at") else "",
                "status": ("feedback awaiting confirmation" if sub.get("status") == "feedback sent"
                            and (r.get("email") or {}).get("status") != "confirmed_sent" else sub.get("status")),
                "house_style_name": data.get("house_style_name") or res.get("house_style_name"),
                "engine_version": data.get("engine_version"),
            })
    out.sort(key=lambda x: (x.get("finished_at") or "", x["submission"], x["round"] or 0))
    return out


def _csv_cell(value):
    """Write untrusted text as a literal cell, without changing ordinary values or number types."""
    if value is None:
        return ""
    if isinstance(value, str):
        if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
            return "'" + value
    return value


def write_table(store) -> dict:
    """Rebuild the tracker in both places. If the shared copy is open in Excel, the local copy still updates
    and the shared one catches up on the next step."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, extrasaction="ignore")
    w.writeheader()
    table = rows(store)
    for r in table:
        w.writerow({k: _csv_cell(v) for k, v in r.items()})
    text = "\ufeff" + buf.getvalue()  # the byte-order mark makes Excel read it as UTF-8
    written = {}
    try:
        page = dashboard_html(store, table)
    except Exception:  # noqa: BLE001 - the dashboard never stops the log
        page = None
    for name, folder in (("shared", store.review), ("local", local_dir(store))):
        for fname, content in ((SHARED_TABLE, text), (DASHBOARD, page)):
            if content is None:
                continue
            path = folder / fname
            for attempt in range(3):
                try:
                    tmp = path.with_name(path.name + ".tmp")
                    tmp.write_text(content, encoding="utf-8")
                    tmp.replace(path)
                    if fname == SHARED_TABLE:
                        written[name] = str(path)
                    break
                except OSError:
                    time.sleep(0.3)
    return {"rows": len(table), **written, "dashboard": str(store.review / DASHBOARD)}


def summary(store, recent: int = 10) -> dict:
    """The review log in brief, for "how are reviews going?"."""
    table = rows(store)
    done = [r for r in table if r["change_list_at"]]
    return {
        "rounds": len(table),
        "submissions": len({r["submission"] for r in table}),
        "back_to_sender": sum(r["route"] == SENDER_FEEDBACK_ROUTE for r in table),
        "to_comms_team": sum(r["route"] == "comms team" for r in table),
        "change_lists": len(done),
        "overruled": sum(int(r["overruled"] or 0) for r in done),
        "reviewer_added": sum(int(r["reviewer_added"] or 0) for r in done),
        "shared_log": str(store.review / SHARED_TABLE),
        "local_log": str(local_dir(store) / SHARED_TABLE),
        "dashboard": str(store.review / DASHBOARD),
        "recent": table[-recent:],
    }


# ---------------------------------------------------------------- dashboard


def _esc(v) -> str:
    import html

    return html.escape("" if v is None else str(v))


def dashboard_html(store, table: list[dict]) -> str:
    """A one-page dashboard next to the review log: same layout every time, plain words, no scripts."""
    from . import gate

    g = config.gate()
    stats = store.stats()
    rules = config.rules()
    now_ = now()
    month = [r for r in table if (r.get("finished_at") or "") >= _days_ago(30)]
    decided = [r for r in month if r["change_list_at"]]
    secs = sorted(int(r["check_seconds"]) for r in month if str(r.get("check_seconds") or "").isdigit())
    kpis = [
        ("Reviews, last 30 days", len(month)),
        ("Sender feedback recommended", sum(r["route"] == SENDER_FEEDBACK_ROUTE for r in month)),
        ("Went to the comms team", sum(r["route"] == "comms team" for r in month)),
        ("Change lists made", len(decided)),
        ("Typical check time", f"{secs[len(secs) // 2]} s" if secs else "\u2014"),
    ]
    import json

    rule_rows = [(rid, r, stats.get(rid, {}), *gate.precision(stats.get(rid, {}))) for rid, r in rules.items()]
    fired: dict[str, int] = {}

    for f in (store.dir / "findings").glob("*.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (data.get("at") or "") >= _days_ago(30):
            for x in data.get("findings") or []:
                fired[x["rule_id"]] = fired.get(x["rule_id"], 0) + 1
    state_word = {"active": "Senders", "reviewer_only": "Reviewers", "off": "Off"}
    body_rules = []
    for rid, r, st, n, p in sorted(rule_rows, key=lambda x: (-fired.get(x[0], 0), x[0])):
        if not (fired.get(rid) or n or st.get("exception") or st.get("unreviewed")):
            continue
        target = g["precision_targets"].get(r["check"], 0.75)
        pct = "\u2014" if p is None else f"{p:.0%}"
        flag = "" if p is None or n < g["min_decisions"] else (" ok" if p >= target else " low")
        state = state_word.get(gate.effective_state(r, stats), r.get("state"))
        if r.get("pending"):
            state += " (waiting on a decision)"
        bar = "" if p is None else f'<span class="bar"><span style="width:{p * 100:.0f}%"></span></span>'
        body_rules.append(
            f"<tr><td>{_esc(rid)}</td><td>{_esc(r['title'])}</td><td>{_esc(state)}</td>"
            f"<td class=n>{fired.get(rid, 0)}</td><td class=n>{st.get('accepted', 0)}</td>"
            f"<td class=n>{st.get('overruled', 0)}</td><td class=n>{st.get('exception', 0)}</td>"
            f"<td class=n>{st.get('unreviewed', 0)}</td><td class='n{flag}'>{bar}{pct}</td></tr>")
    recent = []
    for r in reversed(table[-20:]):
        ratings = " \u00b7 ".join(f"{k}: {_esc(r[c])}" for k, c in (("Acc", "accuracy"), ("Mech", "mechanics"),
                                    ("Style", "house_style"), ("Voice", "voice"), ("Design", "design")) if r.get(c))
        recent.append(f"<tr><td>{_esc((r['finished_at'] or '')[:10])}</td><td>{_esc(r['title'])}</td>"
                      f"<td>{_esc(r.get('publication_type'))}</td><td>{_esc(r['route'])}</td>"
                      f"<td class=n>{_esc(r['sender_questions'])}</td><td>{ratings}</td><td>{_esc(r['status'])}</td></tr>")
    kpi_html = "".join(f'<div class="kpi"><div class="v">{_esc(v)}</div><div class="k">{_esc(k)}</div></div>'
                       for k, v in kpis)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Copy review dashboard</title>
<style>
:root{{--bg:#fbfbfa;--fg:#1d1d1f;--mute:#66666b;--line:#e3e3e0;--card:#fff;--ok:#1f7a3f;--low:#b3261e;--bar:#8aa4c8}}
@media (prefers-color-scheme:dark){{:root{{--bg:#161618;--fg:#ececec;--mute:#a0a0a6;--line:#2c2c30;--card:#1f1f22;--ok:#6fcf8f;--low:#ff8a80;--bar:#5d7aa3}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:1100px;margin:0 auto;padding:24px 16px 48px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:17px;margin:32px 0 8px}} p.sub{{color:var(--mute);margin:0 0 20px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}}
.kpi{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}}
.kpi .v{{font-size:26px;font-weight:650}} .kpi .k{{color:var(--mute);font-size:13px}}
.wrap{{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:10px}}
table{{border-collapse:collapse;width:100%;font-size:14px}} th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{color:var(--mute);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.03em}}
td.n{{text-align:right;white-space:nowrap}} td.ok{{color:var(--ok)}} td.low{{color:var(--low);font-weight:650}}
.bar{{display:inline-block;width:60px;height:8px;background:var(--line);border-radius:4px;margin-right:8px;vertical-align:middle}}
.bar span{{display:block;height:100%;background:var(--bar);border-radius:4px}}
p.note{{color:var(--mute);font-size:13px}}
</style></head><body><main>
<h1>Copy review dashboard</h1>
<p class="sub">{_esc(config.profile().get('name'))} \u00b7 updated {_esc(now_[:16].replace('T', ' '))} \u00b7 the full log is Review log.csv in this folder</p>
<div class="kpis">{kpi_html}</div>
<h2>Rules, last 30 days</h2>
<div class="wrap"><table><thead><tr><th>Rule</th><th>What it checks</th><th>Goes to</th><th>Fired</th><th>Accepted</th>
<th>Overruled</th><th>Fine here</th><th>Untouched</th><th>Right</th></tr></thead>
<tbody>{''.join(body_rules) or '<tr><td colspan=9>No reviews yet.</td></tr>'}</tbody></table></div>
<p class="note">"Right" is accepted \u00f7 (accepted + overruled), from reviewers' decisions on review copies. "Fine here" and
untouched notes don't count. A rule needs {g['min_decisions']} decisions before it moves on its own.</p>
<h2>Recent reviews</h2>
<div class="wrap"><table><thead><tr><th>Date</th><th>Piece</th><th>Type</th><th>Went to</th><th>Sender questions</th>
<th>Scorecard</th><th>Status</th></tr></thead>
<tbody>{''.join(recent) or '<tr><td colspan=7>No reviews yet.</td></tr>'}</tbody></table></div>
</main></body></html>
"""


def _days_ago(n: int) -> str:
    import datetime as dt

    return (dt.datetime.now().astimezone() - dt.timedelta(days=n)).isoformat(timespec="seconds")
