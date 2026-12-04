"""Scripture reference checks: SCR-5, SCR-6, SCR-8, SCR-10, SCR-11."""
from __future__ import annotations

import re
from functools import lru_cache

from . import config

DAYS_MONTHS = {
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "mon", "tue", "tues", "wed",
    "thu", "thur", "thurs", "fri", "sat", "sun", "jan", "feb", "mar", "apr", "jun",
    "jul", "aug", "sep", "sept", "oct", "nov", "dec", "at", "and", "or", "to", "on",
    "from", "by", "room", "grade", "grades", "page", "pages", "chapter", "verse", "verses",
}

# number prefix, book word(s), chapter, optional :verse and range
REF = re.compile(
    r"(?<![\w|])(?P<book>(?:[1-3]\s?)?[A-Za-z][A-Za-z]+\.?(?:\s(?:of\s)?[A-Z][a-z]+)?)"
    r"\s+(?P<ch>\d{1,3})(?::(?P<v1>\d{1,3})(?:(?P<pre>\s*)(?P<dash>[-–—])(?P<post>\s*)(?P<v2>\d{1,3}))?)?"
    r"(?P<chlist>(?:\s*(?:,|and|&)\s*\d{1,3}(?!:))*)"
)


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


@lru_cache(maxsize=1)
def _canon() -> dict[str, str]:
    """lowercase name -> canonical display name"""
    data = config.bible_books()
    out = {}
    for name in data["books"]:
        out[name.lower()] = name
    for alias, name in data.get("also_accept", {}).items():
        out[alias.lower()] = name
    return out


@lru_cache(maxsize=1)
def _pythonbible_books():
    try:
        import pythonbible as pb

        return pb, {b.title.lower(): b for b in pb.Book}
    except Exception:  # pragma: no cover
        return None, {}


def _split_num(token: str):
    m = re.match(r"([1-3])\s?(.*)", token)
    return (m.group(1), m.group(2)) if m else ("", token)


def resolve_book(token: str):
    """Return (canonical_name, problem) where problem is None, 'case', 'abbrev' or 'spelling'.
    Returns (None, None) when the token is not a Bible book."""
    raw = token.strip()
    has_period = raw.endswith(".")
    t = raw.rstrip(".")
    canon = _canon()
    if t in canon.values() or t == "Psalm":
        return (t, None)
    if t.lower() in canon:
        return (canon[t.lower()], "case")
    num, word = _split_num(t)
    wl = word.lower()
    if wl in DAYS_MONTHS or len(wl) < 2:
        return (None, None)
    if not word[:1].isupper():
        return (None, None)  # "is 7:00" is a sentence, not "Is 7:00"
    abbrevs = {k.lower(): v for k, v in config.bible_books().get("abbreviations", {}).items()}
    key = (num + " " + wl).strip() if num else wl
    if key in abbrevs:
        return (abbrevs[key], "abbrev")
    candidates = [name for low, name in canon.items() if _split_num(low)[0] == num]
    # prefix abbreviation like "Gal." or "Corinth"
    if has_period or len(wl) >= 3:
        pref = {name for name in candidates if _split_num(name.lower())[1].startswith(wl) and _split_num(name.lower())[1] != wl}
        if len(pref) == 1:
            return (pref.pop(), "abbrev")
    if len(wl) >= 5:
        scored = sorted((_lev(wl, _split_num(name.lower())[1]), name) for name in candidates)
        if scored and scored[0][0] <= 2 and (len(scored) == 1 or scored[1][0] > scored[0][0]):
            return (scored[0][1], "spelling")
    return (None, None)


def check(segments: list[dict]) -> list[dict]:
    findings = []
    pb, pb_books = _pythonbible_books()
    for seg in segments:
        text = seg["text"]
        prev_end = None
        prev_ref = None
        pos = 0
        while True:
            m = REF.search(text, pos)
            if not m:
                break
            pos = m.end()
            book_tok = m.group("book")
            # A two-word grab like "Corinthians Romans" can swallow a word; retry on the last words.
            name, problem = resolve_book(book_tok)
            start = m.start("book")
            if name is None and " " in book_tok:
                tail = book_tok.split()[-1]
                name, problem = resolve_book(tail)
                start = m.start("book") + book_tok.rfind(tail)
                book_tok = tail
            if problem == "case" and book_tok.isupper():
                problem = None  # "ACTS 2:42" set in capitals is styling, not a misspelled book
            if name is None:
                # not a book ("place. 1 Corinthians"): look again just past the first word
                first = m.group("book").split()[0]
                pos = m.start("book") + len(first)
                prev_end = None
                continue
            has_verse = m.group("v1") is not None
            # clock times ("Youth 6:30pm", "is 7:00") aren't references
            if has_verse and (m.group("v1").startswith("0")
                              or re.match(r"\s*[AaPp]\.?\s?[Mm]\b", text[m.end("v1"):])):
                prev_end = None
                continue
            if problem and has_verse and pb and name.lower() in pb_books:
                if not pb.is_valid_verse(pb_books[name.lower()], int(m.group("ch")), int(m.group("v1"))):
                    prev_end = None
                    continue  # "Games 4:30" isn't James 4:30
            ref_text = text[start:m.end()].rstrip(" ,&")
            if problem and has_verse:
                fixed = name + text[start + len(book_tok):m.end()].rstrip(" ,&")
                findings.append({
                    "rule_id": "SCR-5",
                    "segment_id": seg["id"],
                    "quote": ref_text,
                    "fix": fixed,
                    "message": {
                        "case": f"Capitalize the book name: {name}.",
                        "abbrev": f"Spell out the book name: {name}.",
                        "spelling": f"Book name looks misspelled: {name}.",
                    }[problem],
                })
            book_word = name
            chlist = (m.group("chlist") or "").strip()
            # SCR-6 Psalm vs Psalms
            if book_word == "Psalms" and not chlist and (book_tok.rstrip(".") == "Psalms"):
                findings.append({
                    "rule_id": "SCR-6", "segment_id": seg["id"], "quote": ref_text,
                    "fix": "Psalm" + ref_text[len(book_tok):],
                    "message": "Use “Psalm” for a single psalm.",
                })
            if book_tok.rstrip(".") == "Psalm" and chlist and not has_verse:
                findings.append({
                    "rule_id": "SCR-6", "segment_id": seg["id"], "quote": ref_text,
                    "fix": "Psalms" + ref_text[len(book_tok):],
                    "message": "Use “Psalms” for more than one psalm.",
                })
            # SCR-8 en dash in verse ranges
            if m.group("dash") == "-":
                findings.append({
                    "rule_id": "SCR-8", "segment_id": seg["id"], "quote": ref_text,
                    "fix": (name if problem else book_tok) + text[start + len(book_tok):m.start("pre")]
                    + "–" + text[m.start("v2"):start + len(ref_text)],
                    "message": "Use an en dash (–) in verse ranges.",
                })
            # SCR-11 reference exists
            if pb and has_verse and name.lower() in pb_books:
                bk = pb_books[name.lower()]
                ch, v1 = int(m.group("ch")), int(m.group("v1"))
                ok = pb.is_valid_verse(bk, ch, v1)
                if ok and m.group("v2"):
                    ok = pb.is_valid_verse(bk, ch, int(m.group("v2")))
                if not ok:
                    findings.append({
                        "rule_id": "SCR-11", "segment_id": seg["id"], "quote": ref_text, "fix": None,
                        "message": f"{name} {ch}:{m.group('v1')}{'–' + m.group('v2') if m.group('v2') else ''} doesn't exist. Check the reference.",
                    })
            # SCR-10 semicolons between references
            if prev_end is not None and prev_ref is not None:
                between = text[prev_end:start]
                if re.fullmatch(r"\s*,\s*", between):
                    findings.append({
                        "rule_id": "SCR-10", "segment_id": seg["id"],
                        "quote": text[prev_ref:m.end()].rstrip(" ,&"),
                        "fix": text[prev_ref:prev_end] + "; " + text[start:m.end()].rstrip(" ,&"),
                        "message": "Separate Scripture references with a semicolon.",
                    })
            # GFX-3: a reference broken across two lines of a PDF
            if any(start < b < start + len(ref_text) for b in seg.get("breaks", [])):
                findings.append({
                    "rule_id": "GFX-3", "segment_id": seg["id"], "quote": ref_text, "fix": None,
                    "message": "This Scripture reference breaks across two lines. Keep it on one line.",
                })
            prev_end = start + len(ref_text)
            prev_ref = start
    return findings


# ---------------------------------------------------------------- SCR-12: quoted wording matches the translation

# Public-domain translations the engine has offline. Others (NLT, NIV, ESV, CSB...) are licensed and not bundled,
# so their wording isn't checked.
OFFLINE = {"KJV": "KING_JAMES", "ASV": "AMERICAN_STANDARD", "WEB": "WORLD_ENGLISH"}
VERSION_NAMES = {"KJV": "King James", "ASV": "American Standard", "WEB": "World English"}
_QUOTE = r"[“\"](?P<q>[^”\"]{15,600})[”\"]"
_VER = r"(?P<ver>KJV|ASV|WEB|NLT|NIV|ESV|CSB|NKJV|NASB|MSG|AMP|NRSV|RSV|CEB|NIRV|ERV|TPT)"
QUOTE_THEN_REF = re.compile(_QUOTE + r"\s*[(\-–—]?\s*(?P<ref>(?:[1-3]\s?)?[A-Z][a-z]+\.?(?:\s(?:of\s)?[A-Z][a-z]+)?"
                            r"\s+\d{1,3}:\d{1,3}(?:\s*[-–]\s*\d{1,3})?)(?:,?\s*\(?" + _VER + r"\)?)?")
REF_THEN_QUOTE = re.compile(r"(?P<ref>(?:[1-3]\s?)?[A-Z][a-z]+\.?(?:\s(?:of\s)?[A-Z][a-z]+)?\s+\d{1,3}:\d{1,3}"
                            r"(?:\s*[-–]\s*\d{1,3})?)(?:,?\s*\(?" + _VER + r"\)?)?\s*[:\-–—]?\s*" + _QUOTE)


def _plain(s: str) -> list[str]:
    s = s.replace("’", "'").replace("‘", "'").lower()
    s = re.sub(r"[\[\]]", "", s)  # KJV marks supplied words in brackets
    # British and American spellings count as the same word ("Saviour", "Savior")
    return [re.sub(r"(?<=\w{3})our$", "or", w) for w in re.findall(r"[a-z0-9']+", s)]


def verse_text(ref: str, version: str) -> str | None:
    """Text of a reference like "Romans 8:28-29" in an offline translation, or None."""
    pb, _ = _pythonbible_books()
    if pb is None or version not in OFFLINE:
        return None
    try:
        refs = pb.get_references(ref)
        ids = pb.convert_references_to_verse_ids(refs) if refs else []
        if not ids or len(ids) > 12:
            return None
        v = getattr(pb.Version, OFFLINE[version])
        return " ".join(pb.get_verse_text(i, version=v) for i in ids)
    except Exception:  # noqa: BLE001 - the translation's data isn't installed, or an odd reference
        return None


def _differences(quote: list[str], verse: list[str]) -> tuple[int, int]:
    """(quote words not in the verse, verse words left out from the middle of the quoted stretch). The quote
    may be any part of the verse; leaving words out should be marked with an ellipsis."""
    import difflib

    if not quote:
        return 0, 0
    blocks = [b for b in difflib.SequenceMatcher(a=quote, b=verse, autojunk=False).get_matching_blocks() if b.size]
    if not blocks:
        return len(quote), 0
    matched = sum(b.size for b in blocks)
    span = blocks[-1].b + blocks[-1].size - blocks[0].b
    return len(quote) - matched, span - matched


def check_wording(segments: list[dict], default_version: str = "") -> list[dict]:
    """SCR-12: a quoted verse that doesn't match the translation it names (or the house default), for the
    translations the engine has offline."""
    out = []
    default_version = (default_version or "").upper()
    for seg in segments:
        seen = set()
        for rx in (QUOTE_THEN_REF, REF_THEN_QUOTE):
            for m in rx.finditer(seg["text"]):
                version = (m.group("ver") or default_version).upper()
                if version not in OFFLINE or (m.start("q"), m.end("q")) in seen:
                    continue
                seen.add((m.start("q"), m.end("q")))
                verse = verse_text(m.group("ref"), version)
                if not verse:
                    continue
                parts = [p for p in re.split(r"\s*(?:\.\.\.|…)\s*", m.group("q")) if p.strip()]
                vwords = _plain(verse)
                diffs = [_differences(_plain(p), vwords) for p in parts]
                if any(extra or left_out for extra, left_out in diffs):
                    short = verse if len(verse) <= 220 else verse[:217].rsplit(" ", 1)[0] + "..."
                    short = re.sub(r"[\[\]]", "", short)
                    out.append({
                        "rule_id": "SCR-12", "segment_id": seg["id"], "quote": m.group("q").strip()[:120],
                        "fix": None,
                        "message": f"This doesn't match the {VERSION_NAMES[version]} ({version}) wording of "
                                   f"{m.group('ref')}: “{short}”. Check the quote or the translation noted.",
                    })
    return out
