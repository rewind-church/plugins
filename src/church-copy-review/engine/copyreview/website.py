"""Website check: read the church's own pages, check their text with the same rules as a submission, compare the
facts on them (phones, emails, address, service times) with facts.yaml, and write Review/Website check.html for
the comms team.

The pages come from the house style: profile.yaml's `references` (the church's sites or pages), or its `website`
when none are listed. The check reads those pages and the pages on the same sites they link to, up to MAX_PAGES,
under public_links' address policy. It only reads: nothing is sent, and no link a submitter wrote is ever opened.
A page that needs JavaScript (an app-style site) can't be read this way; Claude reads it in a browser and passes
its text back as page_texts.
"""
from __future__ import annotations

import concurrent.futures as cf
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from . import checks, config, public_links
from .checks import EMAIL, MER, _mer, _parse_clock
from .parse import _segment

REPORT = "Website check.html"
MAX_PAGES = 30          # pages and PDFs read in one check
MAX_PDFS = 8
MAX_PDF_BYTES = 10_000_000
MAX_PAGE_TEXTS = 10     # pages Claude read in a browser
MAX_PAGE_TEXT = 60_000
TIME_BUDGET = 45.0      # seconds for all the reading
WORKERS = 4
# Checks about print files, Word files, Instagram or links a sender wrote, not a live page's words.
SKIP_RULES = {"ACC-1", "HYP-1", "LNK-2", "URL-3", "CLR-1", "TYP-1", "TYP-2"}
SKIP_PREFIXES = ("PRN-", "QR-", "GFX-")
ASSET = re.compile(r"\.(?:jpe?g|png|gif|svg|webp|avif|ico|css|js|mjs|json|xml|rss|zip|mp3|mp4|m4a|mov|avi|wav|"
                   r"woff2?|ttf|otf|eot|docx?|pptx?|xlsx?|ics|vcf|txt)$", re.I)
SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "iframe", "head", "select", "canvas", "video",
             "audio", "object"}
BLOCK_TAGS = {"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "tr", "table",
              "section", "article", "header", "footer", "main", "aside", "blockquote", "figcaption", "dt", "dd",
              "address", "form", "label", "button", "summary", "details", "pre", "hr", "br"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# Pages that list past dates on purpose (sermon archives, news): "this date has passed" is noise there.
ARCHIVE = re.compile(r"/(?:archives?|sermons?|messages?|blog|news|podcasts?|past)(?:/|$)", re.I)
# A block in Spanish (a bilingual page): the English spelling check doesn't apply.
SPANISH = re.compile(r"\b(?:el|la|los|las|una?|que|para|con|por|todos|nuestra?s?|iglesia|dios|en)\b", re.I)
CAPS_WORD = re.compile(r"[A-Z][A-Z'’]+s?")
NEEDS_JS = re.compile(r"enable javascript|javascript (?:is )?(?:required|disabled)|requires javascript", re.I)


# ---------------------------------------------------------------- which pages


def _url(value: str) -> str:
    value = str(value).strip()
    if not re.match(r"https?://", value, re.I):
        value = "https://" + value.lstrip("/")
    parts = urlsplit(value)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def references() -> list[str]:
    """The church's own sites or pages to check: profile.yaml's references, else its website."""
    p = config.profile()
    listed = p.get("references") or ([p["website"]] if p.get("website") else [])
    out = []
    for item in listed:
        try:
            u = _url(item)
        except ValueError:
            continue
        if u not in out:
            out.append(u)
    return out


def check_reference(value: str) -> str:
    """A reference the website check is allowed to read, or ValueError with a plain reason."""
    u = _url(value)
    try:
        return public_links.target(u).url
    except public_links.PolicyBlocked as exc:
        raise ValueError(f"{value!r} can't be a reference page ({str(exc).replace('_', ' ')}). Use the church's "
                         "own public page address, without anything after a question mark.") from None


def _site(host: str | None) -> str:
    return (host or "").lower().removeprefix("www.")


# ---------------------------------------------------------------- reading a page


class _Page(HTMLParser):
    """Visible text as blocks (headings apart), the page title, and its links."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.links: list[str] = []
        self.titles: list[str] = []
        self.scripts = 0
        self.noscript = ""
        self._hidden: list[str] = []
        self._in_title = False
        self._buf: list[str] = []
        self._kind = "body"

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self.scripts += 1
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag == "title":
            self._in_title = "svg" not in self._hidden  # an icon's <title> isn't the page's
            if self._in_title:
                self.titles.append("")
            return
        if tag in BLOCK_TAGS:
            self._flush()
            if tag in HEADINGS:
                self._kind = "heading"
        if tag in SKIP_TAGS or "hidden" in a or a.get("aria-hidden") == "true":
            if tag not in {"br", "hr", "img", "input", "meta", "link"}:
                self._hidden.append(tag)

    def handle_startendtag(self, tag, attrs):
        if tag in BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
            return
        if self._hidden and tag == self._hidden[-1]:
            self._hidden.pop()
        if tag in BLOCK_TAGS:
            self._flush()
            if tag in HEADINGS:
                self._kind = "body"

    def handle_data(self, data):
        if self._in_title:
            self.titles[-1] += data
        elif "noscript" in self._hidden:
            self.noscript += data
        elif not self._hidden:
            self._buf.append(data)

    def _flush(self):
        text = " ".join("".join(self._buf).split())
        if text:
            self.blocks.append((self._kind, text))
        self._buf = []

    def close(self):
        super().close()
        self._flush()


def read_html(body: bytes, charset: str = "utf-8") -> dict:
    try:
        text = body.decode(charset or "utf-8", errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    page = _Page()
    try:
        page.feed(text)
        page.close()
    except Exception:  # noqa: BLE001 - a broken page still gives what was read
        page._flush()
    words = sum(len(t.split()) for _, t in page.blocks)
    # An app-style page: almost no text without JavaScript, and scripts or a "turn on JavaScript" notice.
    needs_js = words < 20 and (page.scripts > 0 or NEEDS_JS.search(page.noscript + " " + " ".join(t for _, t in page.blocks)))
    titles = [" ".join(t.split()) for t in page.titles if t.strip()]
    # Some sites print a general <title> and then the page's own: the last one names the page.
    return {"title": titles[-1] if titles else "", "blocks": page.blocks, "links": page.links,
            "needs_browser": bool(needs_js)}


def _links(base: str, hrefs: list[str], sites: set[str]) -> list[str]:
    out = []
    for href in hrefs:
        href = href.strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "sms:", "javascript:", "data:")):
            continue
        try:
            u = urljoin(base, href)
            parts = urlsplit(u)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or _site(parts.hostname) not in sites or parts.query:
            continue
        if ASSET.search(parts.path or ""):
            continue
        u = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", "", ""))
        if u not in out:
            out.append(u)
    return out


def _is_pdf(url: str, content_type: str = "") -> bool:
    return content_type == "application/pdf" or urlsplit(url).path.lower().endswith(".pdf")


# ---------------------------------------------------------------- the check


def _crawl(refs: list[str], max_pages: int, deadline: float, work: Path) -> tuple[list[dict], list[dict]]:
    """Read the reference pages, then the same-site pages and PDFs they link to (one level), in order."""
    sites = {_site(urlsplit(u).hostname) for u in refs}
    pages, skipped, seen = [], [], set()

    def read(url):
        limit = MAX_PDF_BYTES if _is_pdf(url) else public_links._MAX_PAGE_BYTES
        return url, public_links.fetch(url, min(deadline, time.monotonic() + 10.0), limit)

    def run_round(urls, first=False):
        urls = [u for u in urls if u not in seen][: max(0, max_pages - len(seen))]
        seen.update(urls)
        found = []
        if not urls:
            return found
        with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            results = list(pool.map(read, urls))
        for url, r in results:
            if r.get("status") != "ok":
                skipped.append({"url": url, "reason": r.get("reason") or r.get("status")})
                continue
            final = r.get("final_url") or url
            if first:  # a listed site that moved (example.org -> www.example.church) is still the church's
                sites.add(_site(urlsplit(final).hostname))
            elif _site(urlsplit(final).hostname) not in sites:
                skipped.append({"url": url, "reason": "leaves_the_church_site"})  # a giving or sign-up service
                continue
            if _is_pdf(final, r.get("content_type", "")):
                if r.get("truncated"):
                    skipped.append({"url": url, "reason": "too_large"})
                    continue
                pages.append({"url": url, "kind": "pdf", "body": r["body"]})
            elif r.get("content_type") in ("text/html", "application/xhtml+xml", ""):
                h = read_html(r["body"], r.get("charset") or "utf-8")
                pages.append({"url": url, "kind": "html", **h})
                found.extend(_links(final, h["links"], sites))
            else:
                skipped.append({"url": url, "reason": "not_a_web_page"})
        return found

    linked = run_round(refs, first=True)
    pdfs = [u for u in linked if _is_pdf(u)][:MAX_PDFS]
    run_round([u for u in linked if not _is_pdf(u)] + pdfs)
    unread = [u for u in linked if u not in seen and (not _is_pdf(u) or u in pdfs)]
    if unread:
        skipped.append({"url": unread[0], "reason": f"page_limit ({len(unread)} more linked pages not read)"})
    if time.monotonic() > deadline:
        skipped.append({"url": "", "reason": "time_limit"})
    for p in pages:
        if p["kind"] == "pdf":
            path = work / f"page-{len(list(work.glob('page-*.pdf')))}.pdf"
            path.write_bytes(p.pop("body"))
            p["path"] = path
    return pages, skipped


def _segments(blocks: list[tuple[str, str]], section: str, page_no: int) -> list[dict]:
    return [_segment(f"w{page_no}-{i}", text, section, kind, page=page_no) for i, (kind, text) in enumerate(blocks)]


def _page_text_blocks(text: str) -> list[tuple[str, str]]:
    blocks = []
    for part in re.split(r"\n\s*\n|\n", text[:MAX_PAGE_TEXT]):
        part = " ".join(part.split())
        if part:
            blocks.append(("body", part))
    return blocks


def _keep(f: dict, rules: dict, url: str, texts: dict) -> bool:
    rule_id = f["rule_id"]
    r = rules.get(rule_id)
    if not r or r.get("state") == "off" or rule_id in SKIP_RULES or rule_id.startswith(SKIP_PREFIXES):
        return False
    text = texts.get(f.get("segment_id"), "")
    if rule_id == "DAT-3" and ARCHIVE.search(urlsplit(url).path):
        return False
    if rule_id in ("SPL-1", "ACR-1") and len(SPANISH.findall(text)) >= 3:
        return False
    if rule_id == "ACR-1" and f.get("quote"):
        # Web pages set buttons and labels in capitals (LEARN MORE, KNOW GROW GO): a capitalized word next
        # to another one is styling, not an acronym.
        words = re.findall(r"[\w'\u2019&]+", text)
        for i, w in enumerate(words):
            if w == f["quote"]:
                near = [words[j] for j in (i - 1, i + 1) if 0 <= j < len(words)]
                if any(len(n) > 1 and CAPS_WORD.fullmatch(n) for n in near):
                    return False
    return True


def _facts_check(all_blocks: list[str]) -> dict:
    from .published import PHONE, STREET, _church_domains, _digits, _street_key

    f = config.facts()
    text = "\n".join(all_blocks)
    site_phones = {}
    for m in PHONE.finditer(text):
        d = "".join(m.groups())
        site_phones.setdefault(d, m.group(0).strip())
    fact_phones = {_digits(p)[-10:]: p for p in f["phones"]}
    domains = _church_domains()
    site_emails = sorted({m.group(0).rstrip(".").lower() for m in EMAIL.finditer(text)
                          if m.group(0).rstrip(".").lower().partition("@")[2] in domains})
    fact_emails = [e.lower() for e in f["emails"]]
    clock = rf"(?<![\d:])(\d{{1,2}}(?::\d{{2}})?)\s*({MER})"

    def norm(tok, mer):
        c = _parse_clock(tok)
        return (c[0], c[1], _mer(mer, False)) if c else None

    site_times = {}
    for i, block in enumerate(all_blocks):
        # Pages often set the day, the times and "services" in separate lines: look a few lines around.
        days = " ".join(all_blocks[max(0, i - 2):i + 1])
        near = " ".join(all_blocks[max(0, i - 4):i + 3])
        if re.search(r"\b(?:services?|worship|join us)\b", near, re.I) and \
                re.search(r"\b(?:saturdays?|sundays?|weekends?)\b", days, re.I):
            for m in re.finditer(clock, block):
                k = norm(m.group(1), m.group(2))
                if k:
                    site_times.setdefault(k, m.group(0))
    fact_times = {}
    for t in f["service_times"]:
        m = re.match(rf"\s*(\d{{1,2}}(?::\d{{2}})?)\s*({MER})", t)
        if m and norm(m.group(1), m.group(2)):
            fact_times[norm(m.group(1), m.group(2))] = t
    address = (f.get("address") or "").strip()
    street_found = None
    if address:
        keys = [_street_key(m) for m in STREET.finditer(address)]
        street_found = any(_street_key(m) in keys for m in STREET.finditer(text)) if keys else None
    return {
        "on_site_not_in_facts": {
            "phones": [v for d, v in site_phones.items() if d not in fact_phones],
            "emails": [e for e in site_emails if e not in fact_emails],
            "service_times": [v for k, v in site_times.items() if k not in fact_times] if fact_times else [],
            "service_times_seen": list(site_times.values()) if not fact_times else [],
        },
        "in_facts_not_on_site": {
            "phones": [v for d, v in fact_phones.items() if d not in site_phones],
            "emails": [e for e in fact_emails if e not in site_emails],
            "service_times": [v for k, v in fact_times.items() if k not in site_times] if site_times else [],
            "address": address if street_found is False else None,
        },
    }


def run(store, page_texts: list[dict] | None = None, max_pages: int = MAX_PAGES) -> dict:
    from . import parse

    rules = config.rules()
    refs = references()
    page_texts = [p for p in (page_texts or []) if isinstance(p, dict) and str(p.get("text") or "").strip()]
    if not refs and not page_texts:
        return {"status": "no_references",
                "message": "The house style lists no website. Add the church's website (house_style details "
                           "website) or reference pages (house_style references)."}
    max_pages = max(1, min(int(max_pages or MAX_PAGES), 60))
    work = store.work / "website"
    work.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    pages, skipped = _crawl(refs, max_pages, started + TIME_BUDGET, work) if refs else ([], [])
    browser_read = set()
    for p in page_texts[:MAX_PAGE_TEXTS]:
        url = str(p.get("url") or "page read in a browser")
        try:
            browser_read.add(_url(url))
        except ValueError:
            pass
        pages.append({"url": url, "kind": "browser", "title": str(p.get("title") or ""),
                      "blocks": _page_text_blocks(str(p["text"]))})
    issues, seen_blocks, all_blocks, needs_browser, checked = [], set(), [], [], []
    for n, p in enumerate(pages, start=1):
        if p["kind"] == "html" and p["needs_browser"]:
            if p["url"] not in browser_read:
                needs_browser.append(p["url"])
            continue
        label = p.get("title") or p["url"]
        if p["kind"] == "pdf":
            try:
                parsed = parse.parse(p["path"])
            except Exception:  # noqa: BLE001 - an unreadable PDF is listed, not fatal
                skipped.append({"url": p["url"], "reason": "pdf_not_readable"})
                continue
            finally:
                p["path"].unlink(missing_ok=True)
            segs = [s for s in parsed["segments"] if s.get("text")]
            for s in segs:
                s["section"] = f"{label}: {s.get('section') or ''}".strip(": ")
            all_blocks += [s["text"] for s in segs]
        else:
            all_blocks += [t for _, t in p["blocks"]]
            fresh = [(k, t) for k, t in p["blocks"] if t not in seen_blocks]  # menus and footers once
            seen_blocks.update(t for _, t in p["blocks"])
            segs = _segments(fresh, label, n)
            parsed = {"segments": segs, "fonts": [], "hyphen_breaks": [], "format": "html"}
        checked.append({"url": p["url"], "title": p.get("title") or "", "kind": p["kind"]})
        if not segs:
            continue
        texts = {s["id"]: s["text"] for s in segs}
        for f in checks.run_auto(parsed):
            if not _keep(f, rules, p["url"], texts):
                continue
            issues.append({"url": p["url"], "page": label, "rule_id": f["rule_id"],
                           "title": rules[f["rule_id"]]["title"], "severity": rules[f["rule_id"]]["severity"],
                           "quote": f.get("quote") or "", "message": f.get("message") or "", "fix": f.get("fix")})
    # A capitalized word the site also writes in lowercase (LEARN about, KNOW / know) is emphasis, not an acronym.
    vocab = {w.lower() for b in all_blocks for w in re.findall(r"\b[a-z][a-z'\u2019]+\b", b)}
    issues = [i for i in issues if not (i["rule_id"] == "ACR-1" and
                                        re.sub(r"s$", "", i["quote"]).lower() in vocab)]
    order = {"blocker": 0, "major": 1, "minor": 2}
    issues.sort(key=lambda i: order.get(i["severity"], 3))
    facts = _facts_check(all_blocks) if all_blocks else None
    by_rule: dict[str, int] = {}
    for i in issues:
        by_rule[i["rule_id"]] = by_rule.get(i["rule_id"], 0) + 1
    report = write_report(store, refs, checked, skipped, needs_browser, issues, facts)
    status = "ok" if checked else ("needs_browser" if needs_browser else "nothing_read")
    return {
        "status": status,
        "references": refs,
        "pages_checked": len(checked),
        "pages": [c["url"] for c in checked],
        "not_checked": skipped,
        "needs_browser": needs_browser,
        "issues": len(issues),
        "by_rule": dict(sorted(by_rule.items(), key=lambda kv: -kv[1])),
        "top_issues": issues[:30],
        "facts_check": facts,
        "report": str(report),
        "seconds": round(time.monotonic() - started, 1),
    }


# ---------------------------------------------------------------- the report


def write_report(store, refs, checked, skipped, needs_browser, issues, facts) -> Path:
    from .state import now
    from .tracker import _esc

    def items(values):
        return "".join(f"<li>{_esc(v)}</li>" for v in values) or "<li class=none>None</li>"

    fact_rows = ""
    if facts:
        a, b = facts["on_site_not_in_facts"], facts["in_facts_not_on_site"]
        fact_rows = (
            f"<h2>Facts to confirm</h2><p class=note>Compared with the House Style's facts.yaml. Say "
            f"“update our facts” to go through them; nothing changes until someone says yes.</p>"
            f"<div class=grid><div class=card><h3>On the site, not in the facts</h3><ul>"
            f"{items(['Phone ' + v for v in a['phones']] + ['Email ' + v for v in a['emails']] + ['Possible service time ' + v + ' (near a weekend day)' for v in a['service_times'] + a['service_times_seen']])}"
            f"</ul></div><div class=card><h3>In the facts, not found on these pages</h3><ul>"
            f"{items(['Phone ' + v for v in b['phones']] + ['Email ' + v for v in b['emails']] + ['Service time ' + v for v in b['service_times']] + (['Address ' + b['address']] if b['address'] else []))}"
            f"</ul></div></div>")
    pages: dict[str, list[dict]] = {}
    for i in issues:
        pages.setdefault(i["url"], []).append(i)
    sections = []
    for url, rows in pages.items():
        body = "".join(
            f"<tr><td>{_esc(r['title'])}</td><td class=q>{_esc(r['quote'])}</td><td>{_esc(r['message'])}"
            + (f"<div class=fix>Fix: {_esc(r['fix'])}</div>" if r.get("fix") else "") + "</td></tr>" for r in rows)
        sections.append(f"<h3>{_esc(rows[0]['page'])}</h3><p class=url><a href=\"{_esc(url)}\">{_esc(url)}</a></p>"
                        f"<div class=wrap><table><thead><tr><th>Rule</th><th>On the page</th><th>What to fix</th>"
                        f"</tr></thead><tbody>{body}</tbody></table></div>")
    unread = [f"{s['url'] or 'The rest'}: {s['reason'].replace('_', ' ')}" for s in skipped]
    unread += [f"{u}: needs JavaScript (an app-style site). Ask Claude to read it in a browser." for u in needs_browser]
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Website check</title>
<style>
:root{{--bg:#fbfbfa;--fg:#1d1d1f;--mute:#66666b;--line:#e3e3e0;--card:#fff;--accent:#8a5a00}}
@media (prefers-color-scheme:dark){{:root{{--bg:#161618;--fg:#ececec;--mute:#a0a0a6;--line:#2c2c30;--card:#1f1f22;--accent:#e2b35c}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:1000px;margin:0 auto;padding:24px 16px 48px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:18px;margin:32px 0 8px}} h3{{font-size:16px;margin:24px 0 2px}}
p.sub,p.note,p.url{{color:var(--mute);margin:0 0 12px}} p.url{{font-size:13px;overflow-wrap:anywhere}} a{{color:inherit}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}}
.card,.wrap{{background:var(--card);border:1px solid var(--line);border-radius:10px}} .card{{padding:4px 16px}}
.wrap{{overflow-x:auto}} table{{border-collapse:collapse;width:100%;font-size:14px}}
th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{color:var(--mute);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.03em}}
td.q{{font-style:italic;overflow-wrap:anywhere}} .fix{{color:var(--accent);margin-top:4px}} li.none{{color:var(--mute)}}
</style></head><body><main>
<h1>Website check</h1>
<p class="sub">{_esc(config.profile().get('name'))} · {_esc(now()[:16].replace('T', ' '))} · {len(checked)} pages read ·
{len(issues)} things to look at</p>
<p class="note">The same checks as a review, run on the church's own pages: {_esc(', '.join(refs) or 'pages read in a browser')}
and the pages they link to on the same site. These notes are for the comms team; nothing was sent to anyone.</p>
{fact_rows}
<h2>On the pages</h2>
{''.join(sections) or '<p class=note>Nothing to fix on the pages read.</p>'}
<h2>Not read</h2><ul>{items(unread)}</ul>
</main></body></html>
"""
    store.review.mkdir(parents=True, exist_ok=True)
    path = store.review / REPORT
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(path)
    return path
