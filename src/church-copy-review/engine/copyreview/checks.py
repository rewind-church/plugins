"""Auto checks: the house style's Vale rules plus Python checks that need context."""
from __future__ import annotations

import colorsys
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import bible, config, parse

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
MONTH_ABBR = {"jan": "January", "feb": "February", "mar": "March", "apr": "April", "jun": "June", "jul": "July",
              "aug": "August", "sep": "September", "sept": "September", "oct": "October", "nov": "November",
              "dec": "December"}
DAY_ABBR = {"mon": "Monday", "tue": "Tuesday", "tues": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
            "thur": "Thursday", "thurs": "Thursday", "fri": "Friday", "sat": "Saturday", "sun": "Sunday"}
MER = r"[AaPp](?:\.\s?[Mm]\.|\s?[Mm])"  # am, a m, a.m. (a sentence's period after "am" isn't part of it)


class EngineUnavailable(RuntimeError):
    pass


# "Today" for date checks. None means the real date; the corpus report pins it so its baseline doesn't drift.
TODAY: dt.date | None = None


def current_date() -> dt.date:
    return TODAY or dt.date.today()


# ---------------------------------------------------------------- Vale


def vale_binary() -> str:
    """The launcher downloads a pinned, checksum-verified Vale and passes it in VALE_BIN. For development,
    fall back to a vale next to Python or on PATH."""
    pinned = os.environ.get("VALE_BIN")
    if pinned and Path(pinned).exists():
        return pinned
    here = Path(sys.executable).parent
    for name in ("vale", "vale.exe"):
        cand = here / name
        if cand.exists():
            return str(cand)
    found = shutil.which("vale")
    if found:
        return found
    raise EngineUnavailable("Vale isn't available in the engine's environment.")


def run_vale(segments: list[dict]) -> list[dict]:
    if not segments:
        return []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ini = tmp / ".vale.ini"
        styles = config.styles_path().as_posix()
        ini.write_text(
            f"StylesPath = {styles}\nMinAlertLevel = suggestion\nVocab = House\n\n[*.txt]\nBasedOnStyles = House\n",
            encoding="utf-8",
        )
        doc = tmp / "doc.txt"
        lines = [s["text"].replace("\n", " ") for s in segments]
        doc.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [vale_binary(), "--config", str(ini), "--output=JSON", "--no-exit", str(doc)],
            capture_output=True, text=True, encoding="utf-8", timeout=120,
            env={**os.environ, "NO_COLOR": "1"},
        )
        if proc.returncode not in (0, 1) and not proc.stdout.strip():
            raise EngineUnavailable(f"Vale failed: {proc.stderr.strip()[:300]}")
        try:
            data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError as e:
            raise EngineUnavailable(f"Vale returned unreadable output: {proc.stdout[:200]}") from e
    findings = []
    for alerts in data.values():
        for a in alerts:
            line = a["Line"] - 1
            if line < 0 or line >= len(segments) or "\n" in a["Match"]:
                continue  # a repeat across a heading and its paragraph isn't a typo
            seg = segments[line]
            rule_id = a["Check"].split(".", 1)[-1]
            findings.append({
                "rule_id": rule_id,
                "segment_id": seg["id"],
                "quote": a["Match"],
                "fix": None,
                "message": a["Message"],
            })
    return findings


# ---------------------------------------------------------------- helpers


BULLET = re.compile(r"(?:^|\s)(?:[\u2022\u25e6\u25aa\u25cf\u2023\u2043\u2013\u2014*\-]|o|\d{1,2}[.)])$")


def _domain(key: str) -> str:
    return config.profile().get(key) or ("yourchurch.org" if key == "website" else "yourchurch.org")


def _sentence_start(text: str, idx: int) -> bool:
    before = text[:idx].rstrip(" \"\u201c\u2018'(")
    # a list item starts a sentence too: "• Spiritual Health", "o Biblical Authority", "2) Godly ..."
    return before == "" or before[-1] in ".!?:" or bool(BULLET.search(before))


def _f(rule, seg, quote, fix, message, severity=None):
    d = {"rule_id": rule, "segment_id": seg["id"], "quote": quote, "fix": fix, "message": message}
    if severity:
        d["severity"] = severity
    return d


def _parse_clock(tok: str):
    tok = tok.strip()
    if ":" in tok:
        h, m = tok.split(":")
    elif len(tok) in (3, 4):
        h, m = tok[:-2], tok[-2:]
    else:
        h, m = tok, "00"
    h, m = int(h), int(m)
    if not (1 <= h <= 12 and 0 <= m < 60):
        return None
    return h, m


def _mer(tok: str | None, caps: bool):
    if not tok:
        return None
    t = re.sub(r"[.\s]", "", tok).lower()
    return t.upper() if caps else t


# ---------------------------------------------------------------- time and date


RANGE = re.compile(
    rf"(?<![\d:])(?P<t1>\d{{1,4}}(?::\d{{2}})?)(?P<s1>\s*)(?P<m1>{MER})?(?P<pre>\s*)(?P<dash>[-\u2013\u2014])"
    rf"(?P<post>\s*)(?P<t2>\d{{1,4}}(?::\d{{2}})?)(?P<s2>\s*)(?P<m2>{MER})(?!\w)"
)
SINGLE = re.compile(rf"(?<![\d:\-\u2013])(?P<t>\d{{1,2}}(?::\d{{2}})?)(?P<s>\s*)(?P<m>{MER})(?!\w)")


def check_times(seg) -> list[dict]:
    text, caps = seg["text"], seg["all_caps"]
    out, covered = [], []
    for m in RANGE.finditer(text):
        a, b = _parse_clock(m.group("t1")), _parse_clock(m.group("t2"))
        if not a or not b:
            continue
        m2 = _mer(m.group("m2"), caps)
        m1 = _mer(m.group("m1"), caps)
        if not m1:
            # "9-12pm" is 9am to noon; "11:30-1pm" starts in the morning; "8-9pm" is all evening
            flip = {"am": "pm", "pm": "am", "AM": "PM", "PM": "AM"}[m2]
            if a[0] == 12:
                m1 = m2
            elif b[0] == 12 or a[0] > b[0]:
                m1 = flip
            else:
                m1 = m2
        dash = "-" if m.group("dash") == "\u2014" else m.group("dash")
        canonical = f"{a[0]}:{a[1]:02d}{m1} {dash} {b[0]}:{b[1]:02d}{m2}"
        quote = m.group(0)
        covered.append((m.start(), m.end()))
        if quote != canonical:
            out.append(_f("TIM-2", seg, quote, canonical,
                          "Write time ranges with full times, "
                          f"{'' if caps else 'lowercase am/pm, '}and a space on each side of the dash."))
    for m in SINGLE.finditer(text):
        if any(s <= m.start() < e for s, e in covered):
            continue
        tok = m.group("t")
        mer = _mer(m.group("m"), caps)
        canonical = f"{tok}{mer}"
        if m.group(0) != canonical:
            out.append(_f("TIM-1", seg, m.group(0), canonical, "Use lowercase am/pm with no space after the time."))
    return out


def check_dates(seg) -> list[dict]:
    text, out = seg["text"], []
    for m in re.finditer(r"\b([A-Z][a-z]{2,4}|[A-Z]{3,5})\.(?=[\s,])", text):
        w = m.group(1).lower()
        full = DAY_ABBR.get(w) or MONTH_ABBR.get(w)
        if full:
            fix = full.upper() if m.group(1).isupper() else full
            out.append(_f("DAT-1", seg, m.group(0), fix, "Spell out days and months."))
    for m in re.finditer(rf"\b(?P<mon>{MONTHS})\s+(?P<d>\d{{1,2}})(?P<suf>st|nd|rd|th)\b", text, re.I):
        out.append(_f("DAT-1", seg, m.group(0), f"{m.group('mon')} {m.group('d')}", "Leave off \u201cst,\u201d \u201cnd,\u201d \u201crd\u201d and \u201cth\u201d in dates."))
    for m in re.finditer(rf"\b(?P<mon>{MONTHS})\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\b", text, re.I):
        after = text[m.end():m.end() + 14]
        if re.match(r"\s*(?:[-\u2013]\s*\d{1,2})?\s*,?\s*(?:19|20)\d{2}", after):
            continue
        # a range whose year comes at its end: "June 1 - Thursday, June 3, 2027", "FEBRUARY 23 - MAY 18, 2027"
        rest = re.split(r"(?<=[.!?])\s", text[m.end():], maxsplit=1)[0][:60]
        if re.match(r"\s*[-\u2013\u2014]|\s+(?:to|through|thru)\b", rest, re.I) and re.search(r"\b(?:19|20)\d{2}\b", rest):
            continue
        if m.group("mon").islower():
            continue  # "march 5 miles", "may 3 people"
        out.append(_f("DAT-1", seg, m.group(0), None,
                      "Add the year, and the day of the week when you can (for example, Monday, May 18, 2026).",
                      severity="major"))
    return out


WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WD_DATE = re.compile(
    rf"\b(?P<wd>{'|'.join(WEEKDAYS)}),?\s+(?P<mon>{MONTHS})\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?"
    r"(?:,?\s+(?P<y>(?:19|20)\d\d))?\b", re.I)


def check_weekday(seg, today: dt.date | None = None) -> list[dict]:
    """DAT-2: 'Monday, July 7, 2026' when July 7, 2026 is a Tuesday."""
    today = today or current_date()
    out = []
    months = MONTHS.split("|")
    for m in WD_DATE.finditer(seg["text"]):
        wd = m.group("wd").capitalize()
        month = months.index(m.group("mon").capitalize()) + 1
        day = int(m.group("d"))
        if m.group("y"):
            years = [int(m.group("y"))]
        elif month > today.month:
            years = [today.year - 1, today.year, today.year + 1]  # a January recap of last December
        else:
            years = [today.year, today.year + 1]
        actual = {}
        for y in years:
            try:
                actual[y] = WEEKDAYS[dt.date(y, month, day).weekday()]
            except ValueError:
                actual[y] = None
        if wd in actual.values():
            continue
        mon = m.group("mon").capitalize()
        if m.group("y"):
            y = years[0]
            msg = (f"{mon} {day}, {y} isn't a real date." if actual[y] is None
                   else f"{mon} {day}, {y} is a {actual[y]}, not a {wd}. Check the day or the date.")
            out.append(_f("DAT-2", seg, m.group(0), None, msg))
        else:
            seen = ", ".join(f"a {v} in {y}" for y, v in actual.items() if v)
            msg = (f"{mon} {day} is {seen}, not a {wd}. Check the day or the date, and add the year." if seen
                   else f"{mon} {day} isn't a real date in {' or '.join(str(y) for y in years)}. Check the date.")
            out.append(_f("DAT-2", seg, m.group(0), None, msg, severity="major"))
    return out


def check_acronyms(segments) -> list[dict]:
    """ACR-1: acronyms a first-time reader may not know, unless spelled out somewhere in the piece."""
    ok = set(config.names().get("acronyms_ok", [])) | set(config.names().get("caps_words_ok", []))
    full = " ".join(s["text"] for s in segments)
    out, seen = [], set()
    for seg in segments:
        if seg["all_caps"] or seg["kind"] == "heading" or seg["text"] == seg["text"].upper():
            continue
        for m in re.finditer(r"(?<![|'\u2019])\b[A-Z]{2,5}s?\b(?![|'\u2019])", seg["text"]):
            a = m.group(0)
            if re.search(r"(?:Pastor|Ps|Rev|Dr|Mr|Mrs|Ms|[Tt]ext)\.?\s+$", seg["text"][:m.start()]):
                continue  # "Pastor Sam", "text HOPE to 55555"
            if re.match(r"[A-Z]{2},?\s+\d{5}\b", seg["text"][m.start():]):
                continue  # the state in an address
            base = a[:-1] if a.endswith("s") and a[:-1].isupper() else a
            if a in ok or base in ok or base in seen:
                continue
            if re.search(r"\(" + re.escape(base) + r"s?\)", full) or re.search(re.escape(base) + r"\s*\([A-Z][a-z]", full):
                continue
            seen.add(base)
            out.append(_f("ACR-1", seg, a, None, f"Spell out \u201c{base}\u201d the first time, or use a plain name."))
    return out


def check_long_sentences(seg) -> list[dict]:
    out = []
    if seg["kind"] == "heading" or seg["text"].lstrip().startswith(("\u201c", '"')):
        return out  # quoted Scripture keeps its own sentences
    if "___" in seg["text"] or seg.get("scripture"):
        return out  # a form's fill-in lines, or quoted Scripture
    for sent in re.split(r"(?<=[.!?])\s+", seg["text"]):
        words = sent.split()
        if not re.search(r"[.!?][\"\u201d')]*$", sent.strip()):
            continue  # address blocks, schedules and lists aren't sentences
        if sent.count(",") >= 4:
            continue  # a list of five or more items
        if len(words) > 30:
            out.append(_f("VOI-4", seg, " ".join(words[:8]), None,
                          f"This sentence runs {len(words)} words. Split it in two."))
    return out


def check_images_alt(parsed) -> list[dict]:
    """ACC-1: pictures in a Word file need a description for screen readers."""
    out = []
    segs = parse.live_text(parsed)
    for img in parsed.get("images", []):
        if img.get("alt") or img.get("decorative") or parsed.get("format") == "pdf":
            continue  # PDFs carry alt text in tags most tools don't write; Claude checks those by eye
        if "p_index" in img:
            near = [s for s in segs if (s["locator"].get("p_index") if s["locator"].get("p_index") is not None
                                        else -1) <= img["p_index"]] or segs[:1]
        else:
            near = [s for s in segs if s.get("page") == img.get("page")][:1] or segs[:1]
        if not near:
            continue
        seg = near[-1]
        out.append(_f("ACC-1", seg, " ".join(seg["text"].split()[:6]), None,
                      "A picture near here has no alt text (a short description for screen readers)."))
    return out


# ---------------------------------------------------------------- links (LNK-2)


_PUBLICATION_URL = re.compile(
    r'(?<![@\w./:\-])(?:https?://[^\s<>"“”]+|www\.[^\s<>"“”]+|'
    r'[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|church|ly)(?![\w.])(?:[/?#][^\s<>"“”]+)?)',
    re.I,
)


def _web_candidate(value: str, *, printed=False) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if printed:
        value = value.rstrip(".,;:!?")
        while value.endswith(")") and value.count(")") > value.count("("):
            value = value[:-1]
    if re.match(r"https?://", value, re.I):
        return value
    if value.lower().startswith("www.") or URL.fullmatch(value):
        return "https://" + value
    return None


def verify_publication_links(parsed) -> tuple[dict, list[dict]]:
    """One bounded HTTP pass for printed links, hyperlinks, and decoded QR targets."""
    from concurrent.futures import ThreadPoolExecutor
    from time import monotonic

    from . import public_links

    max_targets, max_records = 20, 80
    end = monotonic() + 8.0
    links, qrs, printed_by_page = {}, {}, {}
    segments = parsed.get("segments", [])
    overflow = False

    def add(records, key, record):
        nonlocal overflow
        if key in records:
            return
        if len(records) >= max_records:
            overflow = True
            return
        records[key] = record

    for seg in segments:
        for match in _PUBLICATION_URL.finditer(seg["text"]):
            url = _web_candidate(match[0], printed=True)
            if url:
                page = seg.get("page")
                add(links, (url, page), (url, page, seg, match[0], url))
                print_set = printed_by_page.setdefault(page, set())
                if len(print_set) < 2:
                    print_set.add(url)
    for link in parsed.get("links") or []:
        value, page, anchor = link.get("url"), link.get("page"), link.get("anchor")
        if not isinstance(value, str) or not value.strip():
            continue
        seg = next((s for s in segments if anchor and anchor in s["text"]), None)
        if seg is None and link.get("p_index") is not None:
            seg = next((s for s in segments if s.get("locator", {}).get("p_index") == link["p_index"]), None)
        if seg is None and page is not None:
            seg = next((s for s in segments if s.get("page") == page), None)
        url = _web_candidate(value)
        add(links, (url or value, page), (value, page, seg, anchor, url))
    for code in parsed.get("qr_codes") or []:
        value, page = code.get("text"), code.get("page")
        if isinstance(value, str) and value.strip():
            p_index = code.get("p_index")
            seg = next((s for s in segments if p_index is not None
                        and p_index == s.get("locator", {}).get("p_index")), None)
            if seg is None and page is not None:
                seg = next((s for s in segments if s.get("page") == page), None)
            seg = seg or next(iter(segments), None)
            add(qrs, (value, page, p_index), (value, page, seg, None, _web_candidate(value)))

    # One request per normalized target, with distinct page locations retained.
    approved = {}
    for collection in (qrs, links):
        for record in collection.values():
            url = record[4]
            if url and url not in approved:
                try:
                    approved[url] = public_links.target(url).url
                except public_links.PolicyBlocked as exc:
                    approved[url] = {"status": "blocked", "reason": str(exc)}
    candidates = list(dict.fromkeys(u for u in approved.values() if isinstance(u, str)))
    attempted = candidates[:max_targets]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(attempted, pool.map(lambda url: public_links.probe(url, end), attempted)))

    def outcome(url):
        if not url:
            return {"status": "not_a_web_url"}
        key = approved[url]
        if isinstance(key, dict):
            return key
        return results.get(key, {"status": "not_checked", "reason": "target_limit"})

    def report(collection, rule):
        records = []
        for value, page, seg, quote, url in collection.values():
            result = outcome(url)
            # A blocked target may contain a credential. Keep the source
            # page for follow-up without duplicating its value in the report.
            display = value[:2048]
            if result["status"] in {"blocked", "not_a_web_url"}:
                display = "[Inspect target in original publication]"
            records.append({"target": display, "page": page, **result})
            if seg is not None and result["status"] == "broken":
                findings.append(_f(rule, seg, quote or seg["text"][:40], None,
                                   f"This {'QR code' if rule == 'QR-1' else 'link'} returned HTTP "
                                   f"{result['http_status']}. Check the publication destination."))
        return records

    findings = []
    link_records, qr_records = report(links, "LNK-2"), report(qrs, "QR-1")
    for _, page, seg, _, url in qrs.values():
        # A mismatch is meaningful when there is just one printed candidate and
        # both publication targets were reached. Preserve case and query semantics.
        printed = printed_by_page.get(page, set()) | printed_by_page.get(None, set())
        if len(printed) != 1 or seg is None:
            continue
        shown = next(iter(printed))
        left, right = outcome(url), outcome(shown)
        if left["status"] == right["status"] == "reachable" and left["final_url"] != right["final_url"]:
            findings.append(_f("QR-2", seg, seg["text"][:40], None,
                               "The QR code and the printed URL resolved to different destinations. "
                               "Check that they are meant to be different."))
    all_records = link_records + qr_records
    unscanned_pdf_pages = (max(0, parsed.get("page_count", 0) - parse.MAX_QR_PAGES)
                           + len(parsed.get("qr_pages_not_scanned") or [])
                           if parsed.get("format") == "pdf" else 0)
    unresolved = (overflow or unscanned_pdf_pages
                  or any(x["status"] not in {"reachable", "broken"} for x in all_records))
    status = "manual_review_required" if unresolved else "checked" if all_records else "no_targets_detected"
    return {"status": status, "links": link_records, "qr_codes": qr_records,
            "record_limit_reached": overflow, "pdf_pages_not_qr_scanned": unscanned_pdf_pages,
            "qr_pages_scanned_poorly": parsed.get("qr_pages_not_scanned") or []}, findings


# ---------------------------------------------------------------- colors (CLR-1)


def _hex(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _color_name(rgb) -> str:
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    deg = h * 360
    names = [(15, "red"), (40, "orange"), (65, "yellow"), (170, "green"), (200, "teal"), (250, "blue"),
             (290, "purple"), (345, "pink"), (361, "red")]
    name = next(n for limit, n in names if deg < limit)
    if v < 0.45:
        name = "navy" if name == "blue" else f"dark {name}"
    return name


def check_colors(path, parsed, max_pages: int = 12) -> list[dict]:
    if parsed["format"] != "pdf":
        return []  # a photo or scan is mostly picture; Claude checks those by eye
    import pymupdf
    from collections import Counter


    b = config.brand()
    allowed = [_hex(c) for c in list((b.get("colors") or {}).values()) + list(b.get("accent_colors") or [])]
    out = []
    if not allowed:
        return out  # no brand colors set
    doc = pymupdf.open(str(path))
    for pno in range(min(len(doc), max_pages)):
        page_segs = [s for s in parse.live_text(parsed) if (s["page"] or 1) == pno + 1]
        if not page_segs:
            continue
        page = doc[pno]
        k = parse.render_dpi(page, 30) / 72
        pix = page.get_pixmap(matrix=pymupdf.Matrix(k, k), colorspace=pymupdf.csRGB, alpha=False)
        sm, w = pix.samples, pix.width
        photos = [tuple(v * k for v in info["bbox"]) for info in page.get_image_info()]

        def in_photo(i):
            x, y = (i // 3) % w, (i // 3) // w
            return any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in photos)

        idx = [i for i in range(0, len(sm), 3) if not (photos and in_photo(i))]
        n = len(idx) or 1
        counts = Counter((sm[i] // 32, sm[i + 1] // 32, sm[i + 2] // 32) for i in idx)
        off = []
        for bin_, c in counts.most_common(10):
            share = c / n
            if share < 0.06:
                break
            rgb = tuple(v * 32 + 16 for v in bin_)
            _, sat, val = colorsys.rgb_to_hsv(*(v / 255 for v in rgb))
            if sat < 0.35 or val < 0.2:
                continue
            if min(sum((x - y) ** 2 for x, y in zip(rgb, a)) ** 0.5 for a in allowed) < 80:
                continue
            off.append(f"{_color_name(rgb)} #{''.join(f'{v:02x}' for v in rgb)} ({share:.0%} of the page)")
        if off:
            seg = next((s for s in page_segs if s["kind"] == "heading"), page_segs[0])
            out.append(_f("CLR-1", seg, " ".join(seg["text"].split()[:6]), None,
                          "Large areas use colors outside the brand palette: " + ", ".join(off) + "."))
    return out


# ---------------------------------------------------------------- facts for cross-piece checks (CON-1)


def _TU(alts: str) -> str:
    """Title Case or ALL CAPS forms of a|b|c, so "may 5" and "march 3" aren't dates."""
    return alts + "|" + alts.upper()


def extract_facts(segments) -> dict:
    text = " ".join(s["text"] for s in segments)
    def uniq(pattern, flags=0):
        seen = []
        for m in re.finditer(pattern, text, flags):
            v = m.group(0).strip(" ,.")
            if v not in seen:
                seen.append(v)
        return seen[:10]
    return {
        "dates": uniq(rf"(?:(?:{_TU('|'.join(WEEKDAYS))}),?\s+)?(?:{_TU(MONTHS)})\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s*(?:19|20)\d\d)?"),
        "times": uniq(rf"(?:\d{{1,2}}(?::\d{{2}})?\s*(?:{MER})?\s*[-\u2013]\s*)?\d{{1,2}}(?::\d{{2}})?\s*{MER}"),
        "places": uniq(r"\b(?:Building|BUILDING|Bldg\.?|BLDG\.?|Room|ROOM|Rm\.?)\s+[A-Z0-9][\w-]*"),
        "emails": uniq(EMAIL.pattern),
        "phones": uniq(r"\(?\d{3}\)?[\s.-]\d{3}[.-]\d{4}"),
        "links": uniq(URL.pattern, re.I),
    }


# ---------------------------------------------------------------- other context checks

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL = re.compile(r"(?<![@\w.])(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|church|ly)(?:/[\w./?=&%#-]*)?", re.I)


def _ends_sentence(text: str, end: int) -> bool:
    rest = text[end:]
    return re.match(r"[.!?]?\s*(?:$|(?<=[.!?])\s)", rest) is not None or re.match(r"[.!?](\s|$)", rest) is not None


def check_endings(seg) -> list[dict]:
    text, out = seg["text"], []
    for m in EMAIL.finditer(text):
        q = m.group(0).rstrip(".")
        end = m.start() + len(q)
        if _ends_sentence(text, end):
            out.append(_f("EML-2", seg, q, None,
                          f"Don't end a sentence with an email address. Put it mid-sentence: \u201cEmail name@{_domain('email_domain')} with any questions.\u201d"))
    for m in URL.finditer(text):
        q = m.group(0).rstrip(".")
        if "@" in text[max(0, m.start() - 1):m.start() + 1]:
            continue
        end = m.start() + len(q)
        if _ends_sentence(text, end):
            out.append(_f("URL-4", seg, q, None,
                          f"Don't end a sentence with a web address: \u201cVisit {_domain('website')}/events to learn more.\u201d"))
    return out


VERSE_RUN = re.compile(r"(?:^|\s)\d{1,3}\s+[A-Z\u201c\"]")
CALENDAR_GRID = re.compile(r"\bS M T W T F S\b")


def check_numbers(seg) -> list[dict]:
    out = []
    if seg["kind"] == "heading" or seg.get("picture_kind") == "chart" or CALENDAR_GRID.search(seg["text"]):
        return out  # a chart label like "25 to 34 years old" isn't a sentence
    if seg.get("scripture") or len(VERSE_RUN.findall(seg["text"])) >= 2:
        return out  # "4 So Moses chiseled ... 5 Then the Lord came": verse numbers, not sentence starts
    for sm in re.finditer(r"(?:^|(?<=[.!?])\s+)(\d+)\b(?![:.,\d%])", seg["text"]):
        rest = seg["text"][sm.end(1):sm.end(1) + 30]
        if len(rest.split()) < 3:
            continue
        if re.fullmatch(r"(19|20)\d\d", sm.group(1)):
            continue  # "2026 Women's Retreat"
        if re.match(r"\s+(?:[NSEW]\.?|North|South|East|West)\s+\w+", rest) or len(sm.group(1)) >= 5:
            continue  # a street address: "12345 S Main St"
        before = seg["text"][:sm.start(1)].rstrip().split()
        if before and before[-1].endswith(".") and len(before[-1].rstrip(".")) <= 6:
            continue  # "Approx. 30 people", "Rm. 4 is open"
        # "1 Corinthians 15:1" starts with a number but is a Bible book
        nxt = rest.split()[0]
        if bible.resolve_book(f"{sm.group(1)} {nxt}")[0]:
            continue
        out.append(_f("NUM-2", seg, sm.group(1), None, "Spell out a number at the start of a sentence."))
    return out


def check_spacing(seg, fmt: str = "docx") -> list[dict]:
    text, out = seg["text"], []
    for m in re.finditer(r"\(\s+(?=\S)", text):
        word = re.match(r"\S+", text[m.end():]).group(0).rstrip(".,;:)")
        out.append(_f("PUN-2", seg, text[m.start():m.end()] + word, "(" + word, "Remove the space after the opening parenthesis."))
    for m in re.finditer(r"(?<=\S)\s+\)", text):
        out.append(_f("PUN-2", seg, text[m.start() - 1:m.end()], text[m.start() - 1] + ")", "Remove the space before the closing parenthesis."))
    for m in re.finditer(r"(?<=\w)\s+([,;!?])(?!\S*\.\.)", text):
        out.append(_f("PUN-2", seg, text[m.start() - 1:m.end()], text[m.start() - 1] + m.group(1), "Remove the space before the punctuation."))
    if seg["origin"] == "text" and fmt == "docx":
        for m in re.finditer(r"(?<=\S)  +(?=\S)", text):
            w1 = text[:m.start()].split()[-1]
            w2 = text[m.end():].split()[0]
            out.append(_f("PUN-2", seg, text[m.start() - len(w1):m.end() + len(w2)], f"{w1} {w2}", "Use one space, not two."))
    for m in re.finditer(r"(?<=\S)(\.\.\.|\u2026)(?=\S)", text):
        w1 = text[:m.start()].split()[-1] if text[:m.start()].split() else ""
        w2 = text[m.end():].split()[0] if text[m.end():].split() else ""
        out.append(_f("PUN-5", seg, w1 + m.group(1) + w2, None,
                      "Use an ellipsis only for words left out of a quote, with a space on each side ( ... )."))
    return out


def check_scripture_words(seg) -> list[dict]:
    text, out = seg["text"], []
    if seg["kind"] == "heading" or seg["all_caps"]:
        return out
    for m in re.finditer(r"\b(Biblical|Scriptural|Spiritual|Godly)\b", text):
        if not _sentence_start(text, m.start()):
            out.append(_f("SCR-1", seg, m.group(0), m.group(0).lower(), f"Write \u201c{m.group(0).lower()}\u201d in lowercase."))
    if text.lstrip().startswith(("\u201c", '"')):
        return out  # block quote of Scripture keeps the translation's capitals
    for m in re.finditer(r"\b(Gospel|Good News)\b", text):
        if _sentence_start(text, m.start()):
            continue
        if re.match(r"\s+of\s+(Matthew|Mark|Luke|John)\b", text[m.end():]):
            continue
        out.append(_f("SCR-9", seg, m.group(0), m.group(0).lower(), f"Write \u201c{m.group(0).lower()}\u201d in lowercase in body text."))
    return out


def check_names(segments) -> list[dict]:
    out = []
    groups = config.names().get("consistent_spelling", [])
    for g in groups:
        forms = g["forms"]
        seen: dict[str, list] = {}
        for seg in segments:
            for form in forms:
                for m in re.finditer(r"(?<![\w|:])" + re.escape(form) + r"(?![\w|:])", seg["text"]):
                    seen.setdefault(form, []).append((seg, m.group(0)))
        if len(seen) > 1:
            counts = sorted(seen.items(), key=lambda kv: -len(kv[1]))
            main = counts[0][0]
            for form, hits in counts[1:]:
                for seg, q in hits:
                    out.append(_f("NAM-2", seg, q, main,
                                  f"{g['name']} is spelled more than one way in this piece ({', '.join(seen)}). Pick one."))
    return out


def check_layout_text(parsed) -> list[dict]:
    out = []
    segs = {s["id"]: s for s in parsed["segments"]}
    for hb in parsed.get("hyphen_breaks", []):
        seg = segs.get(hb["segment"])
        if seg:
            out.append(_f("HYP-1", seg, hb["quote"], None, "A word is split with a hyphen at the end of a line."))
    caps = [s for s in parsed["segments"] if s["all_caps"] and s["kind"] == "body" and len(s["text"].split()) >= 12]
    if caps:  # one note per piece, not one per paragraph
        seg = caps[0]
        more = f" ({len(caps)} paragraphs)" if len(caps) > 1 else ""
        out.append(_f("GFX-1", seg, " ".join(seg["text"].split()[:6]), None, f"Body text is set in all caps{more}, which is hard to read."))
    titles = [f.lower() for f in config.brand().get("title_families") or []]
    shown = config.brand().get("title_fonts_label") or ", ".join(config.brand().get("title_families") or [])
    off_title: dict[str, list] = {}
    for seg in (parsed["segments"] if titles else []):  # no brand title fonts set: nothing to check
        if seg["kind"] == "heading" and seg.get("fonts"):
            fams = [re.sub(r"[^a-z0-9]", "", f.lower()) for f in seg["fonts"]]
            if not any(any(fam.startswith(t) for t in titles) for fam in fams):
                off_title.setdefault(", ".join(seg["fonts"]), []).append(seg)
    for fonts, segs_ in off_title.items():  # one note per font, not one per heading
        seg = segs_[0]
        n = f" ({len(segs_)} titles)" if len(segs_) > 1 else ""
        out.append(_f("TYP-2", seg, " ".join(seg["text"].split()[:6]), None,
                      f"Titles are set in {fonts}{n}. Titles use the brand title fonts ({shown})."))
    allowed = [f.lower() for f in config.brand().get("font_families") or []]
    live = parse.live_text(parsed)
    first_seg = live[0] if live else None
    for font in (parsed.get("fonts", []) if allowed else []):  # no brand fonts set: nothing to check
        fam = re.sub(r"[^a-z0-9]", "", font["font"].lower())
        if not any(fam.startswith(a) for a in allowed) and first_seg is not None:
            page_seg = next((s for s in live if s["page"] == font["page"] and font["sample"][:10] in s["text"]), first_seg)
            out.append(_f("TYP-1", page_seg, font["sample"] if font["sample"] in page_seg["text"] else page_seg["text"][:30], None,
                          f"Font {font['font']} isn't one of the approved typefaces."))
    return out


def channel_checks(segments, channel: str) -> list[dict]:
    out = []
    if (channel or "").lower() != "instagram":
        return out
    for seg in segments:
        for m in URL.finditer(seg["text"]):
            out.append(_f("URL-3", seg, m.group(0).rstrip("."), "Link in bio", "On Instagram, say \u201cLink in bio\u201d instead of a web address."))
    return out


# ---------------------------------------------------------------- fixers for Vale findings


def _fix_vale(f: dict, seg: dict) -> dict:
    q, rule = f["quote"], f["rule_id"]
    if rule in ("PUN-6", "PUN-1"):
        # quote the whole word so the fix reads "God´s" -> "God's", not "´" -> "'"
        m = re.search(r"\S*" + re.escape(q) + r"\S*", seg["text"])
        if m and m.group(0) != q:
            word = m.group(0).rstrip(".,;:")
            f["quote"] = word
            f["fix"] = word.replace(q, "'" if rule == "PUN-6" else q[0])
            return f
    if rule == "PHN-1":
        digits = re.sub(r"\D", "", q)[-10:]
        if len(digits) == 10:
            f["fix"] = f"{digits[:3]}.{digits[3:6]}.{digits[6:]}"
    elif rule == "EML-1":
        dom = config.profile().get("email_domain") or ""
        fix = q.lower()
        if dom and "." in dom:
            base = dom.rsplit(".", 1)[0]
            fix = re.sub(r"@" + re.escape(base) + r"\.(?:org|net)$", "@" + dom, fix)
        f["fix"] = fix
    elif rule == "URL-1":
        f["fix"] = re.sub(r"^https?://(www\.)?", "", q).lower() if q.lower().startswith("http") else q.lower()
    elif rule == "MON-1":
        f["fix"] = re.sub(r"\.00\b", "", q) if "$" in q else "$" + re.sub(r"\D", "", q)
    elif rule == "PUN-1":
        f["fix"] = q[0]
    elif rule == "PUN-4":
        f["fix"] = re.sub(r"['\u2019]s$", "s", q)
    elif rule == "PUN-6":
        f["fix"] = "'"
    elif rule == "NAM-1":
        short = config.profile().get("short_name") or ""  # the church's name as it should be written
        if not short:
            f["fix"] = None
        else:
            poss = q.rstrip().endswith(("'s", "’s", "'S", "’S")) or (q.isupper() and q.endswith("S"))
            base = short.upper() if q.isupper() else short
            f["fix"] = base + ("'S" if q.isupper() else "'s") if poss else base
    elif rule == "SCR-2":
        f["fix"] = {"god": "God", "bible": "Bible", "scripture": "Scripture", "scriptures": "Scriptures",
                    "holy spirit": "Holy Spirit", "holy Spirit": "Holy Spirit", "Holy spirit": "Holy Spirit",
                    "god's word": "God's Word", "God's word": "God's Word"}.get(q, q[:1].upper() + q[1:])
    elif rule == "SCR-4":
        f["fix"] = re.sub(r"['\u2019]s$", "\u2019", q)
    elif rule == "LNK-1":
        f["fix"] = None
    return f


def mark_scripture(segments: list[dict]):
    """Flag segments that are quoted Bible text in sermon notes: they start with a verse number and come just
    after a reference ("Exodus 34:4-8" then "4 So Moses chiseled ..."). Their numbers and long sentences
    belong to the translation, not the writer."""
    recent = 0
    for seg in segments:
        has_ref = any(m.group("v1") and bible.resolve_book(m.group("book"))[0]
                      for m in bible.REF.finditer(seg["text"]))
        if re.match(r"\s*\d{1,3}\s+[A-Z\u201c\"]", seg["text"]) and recent:
            seg["scripture"] = True
            recent = 3
        recent = 3 if has_ref else max(0, recent - 1)


def run_auto(parsed: dict) -> list[dict]:
    segments = parsed["segments"]
    segs = {s["id"]: s for s in segments}
    mark_scripture(segments)
    findings = []
    for f in run_vale(segments):
        findings.append(_fix_vale(f, segs[f["segment_id"]]))
    for seg in segments:
        findings += check_times(seg)
        findings += check_dates(seg)
        findings += check_endings(seg)
        findings += check_numbers(seg)
        findings += check_spacing(seg, parsed.get("format", "docx"))
        findings += check_scripture_words(seg)
        findings += check_weekday(seg)
        findings += check_long_sentences(seg)
    findings += bible.check(segments)
    findings += check_acronyms(segments)
    findings += check_images_alt(parsed)
    findings += check_names(segments)
    findings += check_layout_text(parsed)
    findings += bible.check_wording(segments, config.profile().get("bible_translation") or "")
    from . import published

    findings += published.run(parsed)
    # A misspelled or lowercase Bible book is reported once, as SCR-5, not also as a spelling error.
    book_spans = {(f["segment_id"], w.lower()) for f in findings if f["rule_id"] == "SCR-5" for w in f["quote"].split()}
    findings = [f for f in findings
                if not (f["rule_id"] == "SPL-1" and (f["segment_id"], f["quote"].lower()) in book_spans)]
    # a domain inside an email address is the email's finding, not a web address
    findings = [f for f in findings
                if not (f["rule_id"] == "URL-1" and "@" + f["quote"] in segs[f["segment_id"]]["text"])]
    # A semicolon fix retypes whole references, so it would type back a mistake another note corrects in one of
    # them ("Roamns 5:8; Isaiah 59:2"). Leave the message to say it.
    fixed = [(f["segment_id"], f["quote"]) for f in findings if f.get("fix") and f["rule_id"] != "SCR-10"]
    findings = [{**f, "fix": None} if f["rule_id"] == "SCR-10"
                and any(sid == f["segment_id"] and quote in f["quote"] for sid, quote in fixed) else f
                for f in findings]
    # "S S" and "H H" in a calendar grid aren't doubled words
    findings = [f for f in findings if not (f["rule_id"] == "SPL-3" and len(f["quote"].split()[0]) == 1)]
    return collapse_repeats(findings, {s["id"]: s.get("picture") for s in segments})


REPEAT_LIMIT = 3


def _fonts_summary(findings: list[dict]) -> list[dict]:
    typ = [f for f in findings if f["rule_id"] == "TYP-1"]
    if len(typ) <= 1:
        return findings
    fonts = []
    for f in typ:
        m = re.search(r"Font (.+?) isn't", f["message"])
        if m and m.group(1) not in fonts:
            fonts.append(m.group(1))
    first = {**typ[0], "message": "Fonts not on the approved list: " + ", ".join(fonts) + "."}
    return [first if f is typ[0] else f for f in findings if f["rule_id"] != "TYP-1" or f is typ[0]]


def collapse_repeats(findings: list[dict], picture_of: dict | None = None) -> list[dict]:
    """The same fix repeated through a document (hyphens in every verse range, one font everywhere) is
    marked three times, and the third note says how many more there are, like a copy editor's "throughout".
    One mistake in a picture used in many places (picture_of: segment id to picture) counts once toward its
    rule's three, so it can't crowd out a different mistake."""
    findings = _fonts_summary(findings)
    rules: dict[str, dict] = {}
    for i, f in enumerate(findings):
        pic = (picture_of or {}).get(f["segment_id"])
        same = (pic, f["quote"], f.get("fix"), f["message"]) if pic else i
        rules.setdefault(f["rule_id"], {}).setdefault(same, []).append(i)
    keep, more = set(), {}
    for groups in rules.values():
        shown = list(groups.values())[:REPEAT_LIMIT]
        for places in shown:
            keep.update(places[:REPEAT_LIMIT])
            more[places[:REPEAT_LIMIT][-1]] = len(places[REPEAT_LIMIT:])
        last = max(places[:REPEAT_LIMIT][-1] for places in shown)
        more[last] += sum(len(places) for places in list(groups.values())[REPEAT_LIMIT:])
    for i, n in more.items():
        if n:
            f = findings[i]
            f["message"] = f"{f['message']} The same applies in {n} more place{'s' if n != 1 else ''} in this document."
    return [f for i, f in enumerate(findings) if i in keep]
