"""Checks about the piece as something people will act on: facts against the church's own source of truth,
private contact details, dates that have passed or don't add up, QR codes, and print readiness.

Rules: SRC-1 (facts), PRV-1 (personal contact details), DAT-3 (date has passed), DAT-4 (deadline after the
event), QR-1 (QR code opens), QR-2 (QR code matches the printed link), PRN-1..4 (print readiness), and CLR-1 for
text colours in Word files.
"""
from __future__ import annotations

import colorsys
import datetime as dt
import re

from . import config
from .checks import EMAIL, MER, MONTHS, WEEKDAYS, _color_name, _f, _hex, _mer, _parse_clock

MONTH_LIST = MONTHS.split("|")
DATE = re.compile(
    rf"\b(?:(?P<wd>{'|'.join(WEEKDAYS)}),?\s+)?(?P<mon>{MONTHS})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?"
    r"(?:,?\s+(?P<y>(?:19|20)\d\d))?\b", re.I)
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?(\d{3})\)?[\s.-]?(\d{3})[.\s-](\d{4})(?!\d)")
_SUFFIXES = ("St|Street|Rd|Road|Ave|Avenue|Ln|Lane|Dr|Drive|Ct|Court|Way|Blvd|Boulevard|Pl|Place|Cir|Circle|"
             "Trl|Trail|Pkwy|Parkway|Hwy|Highway")
# Capitalized street words only ("10 people will drive" isn't an address); ALL CAPS addresses count too.
STREET = re.compile(
    r"\b(?P<num>\d{2,6})\s+(?P<name>(?:[NSEW]\.?\s+)?(?:[A-Z][A-Za-z]+\s+){1,3}?)"
    rf"(?P<suffix>{_SUFFIXES}|{_SUFFIXES.upper()})\b\.?")
PERSONAL_DOMAINS = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com", "aol.com", "msn.com",
                    "live.com", "me.com", "mac.com", "comcast.net", "cox.net", "att.net", "sbcglobal.net",
                    "verizon.net", "protonmail.com", "proton.me", "ymail.com", "rocketmail.com", "gmx.com"}
DIGITAL = {"email", "social", "instagram", "facebook", "web", "website", "app", "screen", "slides"}
PRINT_DPI_MIN = 150


def _seg_near(parsed, page=None, p_index=None) -> dict | None:
    segs = parsed["segments"]
    if not segs:
        return None
    if p_index is not None:
        before = [s for s in segs if s["locator"].get("p_index") is not None and s["locator"]["p_index"] <= p_index]
        return before[-1] if before else segs[0]
    if page is not None:
        on_page = [s for s in segs if s.get("page") == page]
        if on_page:
            return next((s for s in on_page if s["kind"] == "heading"), on_page[0])
    return segs[0]


def _lead(seg) -> str:
    return " ".join(seg["text"].split()[:6])


def _lev(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _digits(s: str) -> str:
    d = re.sub(r"\D", "", s)
    return d[-10:] if len(d) >= 10 else d


def _church_domains() -> set[str]:
    p = config.profile()
    doms = {p.get("email_domain") or ""} | set(p.get("other_email_domains") or [])
    return {d.lower() for d in doms if d}


# ---------------------------------------------------------------- SRC-1: the church's own facts


def _street_key(m) -> tuple[str, str]:
    name = re.sub(r"^[NSEW]\.?\s+", "", m.group("name").strip(), flags=re.I)
    return m.group("num"), name.split()[0].lower() if name.split() else ""


def check_facts(segments) -> list[dict]:
    """SRC-1: a phone number, email address, street address or service time that's close to the church's
    own but different (a typo), using facts.yaml in the house style. Nothing set, nothing checked."""
    f = config.facts()
    out = []
    phones = {_digits(p): p for p in f["phones"] if len(_digits(p)) == 10}
    emails = [e.lower() for e in f["emails"]]
    domains = _church_domains()
    address = f.get("address") or ""
    known_streets = [_street_key(m) for a in [address, *f["other_addresses"]] for m in STREET.finditer(a)]
    zip_m = re.search(r"\b(\d{5})(?:-\d{4})?\b\s*$", address.strip())
    city = (f.get("city") or "").strip()
    service = set()
    for t in f["service_times"]:
        m = re.match(rf"\s*(\d{{1,2}}(?::\d{{2}})?)\s*({MER})", t)
        if m and _parse_clock(m.group(1)):
            h, mi = _parse_clock(m.group(1))
            service.add((h, mi, _mer(m.group(2), False)))
    for seg in segments:
        text = seg["text"]
        for m in PHONE.finditer(text):
            d = "".join(m.groups())
            if phones and d not in phones:
                close = [(sum(a != b for a, b in zip(d, k)), v) for k, v in phones.items()]
                n, right = min(close)
                if 0 < n <= 2:
                    out.append(_f("SRC-1", seg, m.group(0).strip(), right,
                                  f"This number is close to the church's ({right}) but different. Check it."))
        for m in EMAIL.finditer(text):
            addr = m.group(0).rstrip(".").lower()
            local, _, dom = addr.partition("@")
            if dom not in domains or addr in emails or not emails:
                continue
            near = sorted((_lev(local, e.partition("@")[0]), e) for e in emails if e.partition("@")[2] == dom)
            if near and 0 < near[0][0] <= 2:
                out.append(_f("SRC-1", seg, m.group(0).rstrip("."), near[0][1],
                              f"This address isn't one of the church's, but {near[0][1]} is close. Check it."))
            elif f.get("emails_complete"):
                out.append(_f("SRC-1", seg, m.group(0).rstrip("."), None,
                              "This church address isn't in the house style's list of addresses. Check it."))
        for m in STREET.finditer(text):
            num, street = _street_key(m)
            for k_num, k_street in known_streets:
                if street == k_street and num != k_num and _lev(num, k_num) <= 2:
                    out.append(_f("SRC-1", seg, m.group(0).strip(), m.group(0).strip().replace(num, k_num, 1),
                                  f"The church's address is {address}. Check the street number."))
        if zip_m and city:
            for m in re.finditer(re.escape(city) + r",?\s+(?:[A-Z]{2}|[A-Z][a-z]+)?,?\s*(\d{5})\b", text):
                if m.group(1) != zip_m.group(1):
                    out.append(_f("SRC-1", seg, m.group(0), m.group(0).replace(m.group(1), zip_m.group(1)),
                                  f"The church's ZIP code is {zip_m.group(1)}."))
        if service and re.search(r"\b(?:services?|worship)\b", text, re.I) and re.search(r"\b(?:Saturdays?|Sundays?|weekends?)\b", text, re.I):
            for m in re.finditer(rf"(?<![\d:])(\d{{1,2}}(?::\d{{2}})?)\s*({MER})", text):
                c = _parse_clock(m.group(1))
                if c and (c[0], c[1], _mer(m.group(2), False)) not in service:
                    out.append(_f("SRC-1", seg, m.group(0), None,
                                  "This isn't one of the regular service times in the house style ("
                                  + ", ".join(f["service_times"]) + "). Check it, unless it's a special service."))
    return out


# ---------------------------------------------------------------- PRV-1: private contact details


def check_privacy(segments) -> list[dict]:
    """PRV-1: a personal email address, a mobile number, or a home address in something the church publishes."""
    f = config.facts()
    allowed = {e.lower() for e in f["emails"]}
    church_phones = {_digits(p) for p in f["phones"]}
    known_streets = [_street_key(m) for a in [f.get("address") or "", *f["other_addresses"]] for m in STREET.finditer(a)]
    out = []
    for seg in segments:
        text = seg["text"]
        for m in EMAIL.finditer(text):
            addr = m.group(0).rstrip(".").lower()
            dom = addr.partition("@")[2]
            if dom in PERSONAL_DOMAINS and addr not in allowed:
                out.append(_f("PRV-1", seg, m.group(0).rstrip("."), None,
                              f"This looks like a personal email address ({dom}). Use a church address unless "
                              "the person agreed to share theirs."))
        for m in PHONE.finditer(text):
            d = "".join(m.groups())
            if d in church_phones:
                continue
            cue = re.search(r"\b(?:cell|mobile|my number|text me|call me|personal|home)\b[^.]{0,25}$",
                            text[:m.start()], re.I)
            if cue or church_phones:
                out.append(_f("PRV-1", seg, m.group(0).strip(), None,
                              "Is this someone's personal number? Check they agreed to have it shared, or use the "
                              "church's number."))
        if known_streets:
            for m in STREET.finditer(text):
                num, street = _street_key(m)
                if any(street == ks for _, ks in known_streets):
                    continue  # the church's own street (SRC-1 checks the number)
                out.append(_f("PRV-1", seg, m.group(0).strip(), None,
                              "A street address that isn't the church's. If it's someone's home, check they agreed "
                              "to share it."))
    return out


# ---------------------------------------------------------------- DAT-3 and DAT-4: dates that don't add up


def _dates(text: str, default_year: int | None):
    """(match, date or None, explicit year?) for every month-and-day date in text."""
    out = []
    for m in DATE.finditer(text):
        if m.group("mon").islower():
            continue
        month = MONTH_LIST.index(m.group("mon").capitalize()) + 1
        year = int(m.group("y")) if m.group("y") else default_year
        try:
            d = dt.date(year, month, int(m.group("d"))) if year else None
        except ValueError:
            d = None
        out.append((m, d, bool(m.group("y"))))
    return out


PAST_CUE = re.compile(r"\b(?:since|founded|established|began|started|held|was|were|last|ago|back in|revised|"
                      r"updated|effective|as of|dated|copyright|\u00a9)\s+"
                      r"(?:on\s+)?(?:\w+,?\s+){0,2}$", re.I)
DEADLINE = re.compile(r"\b(?:register|registration|sign[- ]?ups?|signups?|rsvp|deadline|due|apply|applications?|"
                      r"tickets?|order|orders|forms?)\b(?:(?!\.\s)[^!?]){0,50}?\b(?:by|before|until|closes?|ends?|deadline)\b"
                      r"[:\s]*$|\b(?:deadline|due|rsvp|register by|sign up by)[:\s]*$", re.I)


def check_dates_in_time(segments, today: dt.date | None = None) -> list[dict]:
    from . import checks

    today = today or checks.current_date()
    text_all = " ".join(s["text"] for s in segments)
    years = [int(y) for y in re.findall(r"\b(20\d\d)\b", text_all)]
    default_year = max(set(years), key=years.count) if years else None
    out, deadlines, events = [], [], []
    for seg in segments:
        for m, d, explicit in _dates(seg["text"], default_year):
            if d is None:
                continue
            before = seg["text"][max(0, m.start() - 60):m.start()]
            if DEADLINE.search(before):
                deadlines.append((seg, m, d))
            else:
                events.append(d)
            # A date that passed in the last two years is a likely typo (last year's year) or a stale page;
            # older dates are history ("On April 30, 2003, Congress passed...").
            if explicit and today - dt.timedelta(days=730) <= d < today and not PAST_CUE.search(before):
                # a range that ends later ("January 5 - February 9, 2027") is still running
                after = seg["text"][m.end():m.end() + 30]
                if not re.match(r"\s*[-–—]|\s+(?:to|through|thru)\b", after, re.I):
                    out.append(_f("DAT-3", seg, m.group(0), None,
                                  f"{m.group(0)} has already passed. If this piece announces it, check the date "
                                  "(and the year)."))
    if events:
        last = max(events)
        for seg, m, d in deadlines:
            if d > last:
                out.append(_f("DAT-4", seg, m.group(0), None,
                              f"The deadline ({m.group(0)}) is after the event's last date "
                              f"({last.strftime('%B')} {last.day}, {last.year}). Check both dates."))
    return out


# ---------------------------------------------------------------- QR codes (QR-1, QR-2)


# ---------------------------------------------------------------- print readiness (PRN-1..4)


def check_print(parsed) -> list[dict]:
    """PRN-1 low-resolution images, PRN-2 no bleed, PRN-3 RGB images, PRN-4 fonts not embedded. They're dropped
    for pieces classified as email, social or web (see drop_for_channel)."""
    out = []
    low = [im for im in parsed.get("images") or [] if im.get("dpi") and im["dpi"] < PRINT_DPI_MIN
           and max(im.get("inches") or [0]) >= 1 and min(im.get("inches") or [0]) >= 0.5
           and min(im.get("px") or [0]) >= 32]  # a stretched 2-pixel image is a rule or a fill, not a photo
    for im in low[:3]:
        seg = _seg_near(parsed, im.get("page"), im.get("p_index"))
        if seg is None:
            continue
        where = f" on page {im['page']}" if im.get("page") and parsed["format"] == "pdf" else ""
        out.append(_f("PRN-1", seg, _lead(seg), None,
                      f"An image{where} prints at about {im['dpi']} dpi ({im['px'][0]}×{im['px'][1]} px at "
                      f"{im['inches'][0]}×{im['inches'][1]} in). Print needs about 300; under {PRINT_DPI_MIN} "
                      "looks soft. Ask for a larger original."))
    if len(low) > 3:
        out[-1]["message"] += f" {len(low) - 3} more images are low resolution too."
    info = parsed.get("print") or {}
    no_bleed = [p for p in info.get("pages") or [] if not p["has_bleed"]]
    edge = [p for p in no_bleed if (p["edge_coverage"] or 0) >= 0.5]
    unchecked = [p for p in no_bleed if p["edge_coverage"] is None]
    if unchecked and not edge:
        seg = _seg_near(parsed, unchecked[0]["page"])
        pages = ", ".join(str(p["page"]) for p in unchecked[:6])
        out.append(_f("PRN-2", seg, _lead(seg), None,
                      f"Couldn't check whether color runs to the edge of page{'s' if len(unchecked) > 1 else ''} "
                      f"{pages}, and the file has no bleed. If it does, export with 0.125 in bleed and crop marks."))
    if edge:
        seg = _seg_near(parsed, edge[0]["page"])
        pages = ", ".join(str(p["page"]) for p in edge[:6])
        out.append(_f("PRN-2", seg, _lead(seg), None,
                      f"Color runs to the edge of page{'s' if len(edge) > 1 else ''} {pages}, but the file has no "
                      "bleed. For print, export with 0.125 in bleed and crop marks."))
    rgb = [im for im in parsed.get("images") or [] if im.get("colorspace") == "RGB"]
    if rgb:
        seg = _seg_near(parsed, rgb[0].get("page"))
        out.append(_f("PRN-3", seg, _lead(seg), None,
                      f"{len(rgb)} image{'s are' if len(rgb) > 1 else ' is'} RGB. If the printer asks for CMYK, "
                      "export the PDF for print (PDF/X)."))
    if info.get("fonts_not_embedded"):
        seg = parsed["segments"][0] if parsed["segments"] else None
        if seg:
            out.append(_f("PRN-4", seg, _lead(seg), None,
                          "Fonts aren't embedded: " + ", ".join(info["fonts_not_embedded"][:5])
                          + ". Export the PDF with fonts embedded (“High quality print” or PDF/X)."))
    return out


def drop_for_channel(findings: list[dict], channel: str) -> list[dict]:
    """Print checks don't apply to a piece that's only going on a screen."""
    if (channel or "").lower() in DIGITAL:
        return [f for f in findings if not f["rule_id"].startswith("PRN-")]
    return findings


# ---------------------------------------------------------------- CLR-1 for Word and PowerPoint text colours


def check_text_colors(parsed) -> list[dict]:
    b = config.brand()
    allowed = [_hex(c) for c in list((b.get("colors") or {}).values()) + list(b.get("accent_colors") or [])]
    if not allowed or not parsed.get("text_colors") or not parsed["segments"]:
        return []
    off = []
    for c in parsed["text_colors"]:
        rgb = _hex(c["hex"])
        _, sat, val = colorsys.rgb_to_hsv(*(v / 255 for v in rgb))
        if sat < 0.35 or val < 0.2:
            continue  # black, white and grays are always fine
        if min(sum((x - y) ** 2 for x, y in zip(rgb, a)) ** 0.5 for a in allowed) < 80:
            continue
        off.append(c)
    if not off:
        return []
    seg = _seg_near(parsed, p_index=off[0].get("p_index")) if off[0].get("p_index") is not None else parsed["segments"][0]
    names = ", ".join(f"{_color_name(_hex(c['hex']))} {c['hex'].lower()} (“{c['sample'][:24]}”)" for c in off[:4])
    return [_f("CLR-1", seg, _lead(seg), None, f"Text colors outside the brand palette: {names}.")]


def run(parsed: dict, today: dt.date | None = None) -> list[dict]:
    """Run offline checks for publication details."""
    segs = parsed["segments"]
    return (check_facts(segs) + check_privacy(segs) + check_dates_in_time(segs, today) + check_print(parsed)
            + check_text_colors(parsed))
