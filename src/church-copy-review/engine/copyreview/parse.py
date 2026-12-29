"""Turns a submission into a list of text segments, plus the design details the checks need.

A segment is one paragraph or text block, with its page (PDFs) or slide (PowerPoint), the section heading it
sits under, and a locator used later to place comments.

Formats: Word (.docx, including headers, footers, text boxes and tables), PDF, PowerPoint (.pptx), plain text
and Markdown (.txt, .md: also how email-body copy arrives), and JPEG/PNG images (which Claude transcribes).
Formats the engine can't read (Publisher, old .doc, Keynote, ...) raise AskSender with a line for the sender.
"""
from __future__ import annotations

import io
import re
import statistics
from pathlib import Path

IMAGE_EXT = {".jpg", ".jpeg", ".png"}
TEXT_EXT = {".txt", ".md"}
TEXT_COPY_EXT = {".pptx"} | TEXT_EXT  # reviewed in a Word "text copy", since the original can't hold comments
SUPPORTED = {".docx", ".pdf", ".pptx"} | TEXT_EXT | IMAGE_EXT
# Files people send that the engine can't read: ask for a PDF (or Word file) instead.
ASK_FOR = {
    ".pub": "Publisher", ".doc": "an older Word format", ".ppt": "an older PowerPoint format", ".key": "Keynote",
    ".pages": "Pages", ".odt": "OpenDocument", ".rtf": "Rich Text", ".heic": "an iPhone photo format (HEIC)",
    ".psd": "Photoshop", ".ai": "Illustrator", ".indd": "InDesign", ".xlsx": "Excel", ".xls": "Excel",
}
QR_DPI = 200
MAX_QR_PAGES = 12
# One page rendering stays under this many pixels (about 120 MB): a PDF can declare a page hundreds of inches
# wide, which at full resolution would exhaust memory. A 24 x 36 in poster at QR_DPI still fits.
MAX_RENDER_PIXELS = 40_000_000


def render_dpi(page, dpi: float) -> float:
    """dpi, lowered as needed so rendering this page stays under MAX_RENDER_PIXELS."""
    pixels = (page.rect.width / 72 * dpi) * (page.rect.height / 72 * dpi)
    return dpi if pixels <= MAX_RENDER_PIXELS else 0.99 * dpi * (MAX_RENDER_PIXELS / pixels) ** 0.5  # pixels round up


def _zoom(dpi: float):
    import pymupdf

    return pymupdf.Matrix(dpi / 72, dpi / 72)  # one number would mean a rotation


class AskSender(ValueError):
    """A file the engine can't read. The message is a plain line Claude can send the sender."""


def _all_caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 8 and sum(c.isupper() for c in letters) / len(letters) > 0.9


def _segment(seg_id, text, section, kind, page=None, origin="text", locator=None, fonts=None, breaks=None,
             page_label=None):
    text = re.sub(r"[ \t]*\n[ \t]*", " ", text).strip()
    seg = {
        "fonts": fonts or [],
        "breaks": breaks or [],
        "id": seg_id,
        "page": page,
        "section": section,
        "kind": kind,
        "text": text,
        "all_caps": _all_caps(text),
        "origin": origin,
        "locator": locator or {},
    }
    if page_label:
        seg["page_label"] = page_label
    return seg


def _empty(fmt: str, **extra) -> dict:
    """Every parse result has the same keys, so checks never need to guess."""
    return {"format": fmt, "segments": [], "fonts": [], "needs_transcription": [], "hyphen_breaks": [],
            "images": [], "links": [], "qr_codes": [], "text_colors": [], "print": {}, **extra}


def live_text(parsed: dict) -> list[dict]:
    """The segments that are text in the file, for placing notes about the file itself (a font, a missing
    description). Such a note mustn't quote words from inside a picture unless its page has nothing else."""
    live = {s["page"] for s in parsed["segments"] if not s.get("picture")}
    return [s for s in parsed["segments"] if not s.get("picture") or s["page"] not in live]


# ---------------------------------------------------------------- QR codes


def decode_qr(image) -> list[str]:
    """Text of every QR code (or other barcode) in a PIL image. Empty if the decoder isn't installed."""
    try:
        import zxingcpp
    except ImportError:  # pragma: no cover - the engine's lock file includes it
        return []
    try:
        return [b.text for b in zxingcpp.read_barcodes(image) if b.text]
    except Exception:  # noqa: BLE001 - an odd image never stops a review
        return []


def _qr_from_bytes(blob: bytes) -> list[str]:
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(blob))
        img.load()
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        return decode_qr(img)
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------- DOCX

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _docx_para_text(p) -> str:
    parts: list[str] = []

    def walk(el):
        for child in el:
            tag = child.tag
            if tag == W + "p":  # nested paragraph inside a text box: handled on its own
                continue
            if isinstance(tag, str) and tag.endswith("}Fallback"):
                continue
            if tag == W + "t":
                parts.append(child.text or "")
            elif tag in (W + "tab",):
                parts.append(" ")
            elif tag in (W + "br", W + "cr"):
                parts.append(" ")
            else:
                walk(child)

    walk(p)
    return "".join(parts)


def docx_paragraphs(document):
    """All w:p elements in reading order, including text boxes and tables,
    skipping the duplicate copies Word keeps for older readers."""
    body = document.element.body
    out = []
    for p in body.iter(W + "p"):
        if any(isinstance(a.tag, str) and a.tag.endswith("}Fallback") for a in p.iterancestors()):
            continue
        out.append(p)
    return out


def _docx_is_heading(p, document, text: str) -> bool:
    ppr = p.find(W + "pPr")
    if ppr is not None:
        st = ppr.find(W + "pStyle")
        if st is not None:
            sid = st.get(W + "val") or ""
            name = sid
            try:
                name = document.styles.get_by_id(sid, 1).name or sid  # 1 = paragraph style
            except Exception:
                pass
            if re.match(r"(?i)(heading|title)", name) or re.match(r"(?i)(heading|title)", sid):
                return True
    words = text.split()
    if 0 < len(words) <= 8 and not re.search(r"[.!?,;:]$", text):
        runs = p.findall(W + "r")
        texted = [r for r in runs if "".join(t.text or "" for t in r.iter(W + "t")).strip()]
        if texted and all(
            r.find(W + "rPr") is not None and r.find(W + "rPr").find(W + "b") is not None for r in texted
        ):
            return True
    return False


R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
EMU_PER_INCH = 914400


class _DocxStyle:
    """Works out the font and colour Word actually shows for a run: the run's own formatting, then its
    character style, then the paragraph style and the styles it's based on, then the document defaults.
    Theme fonts ("+Body", "+Headings") resolve to the theme's typefaces."""

    def __init__(self, document):
        from lxml import etree

        self.document = document
        self.theme = {}
        try:
            from docx.opc.constants import RELATIONSHIP_TYPE as RT

            root = etree.fromstring(document.part.part_related_by(RT.THEME).blob)
            for kind in ("major", "minor"):
                latin = root.find(f".//{A}{kind}Font/{A}latin")
                if latin is not None and latin.get("typeface"):
                    self.theme[kind] = latin.get("typeface")
        except Exception:  # noqa: BLE001 - no theme part
            pass
        self.default_rpr = document.styles.element.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr")
        self.styles = {}
        for s in document.styles.element.findall(W + "style"):
            self.styles[s.get(W + "styleId")] = s
        self.default_para = next((sid for sid, s in self.styles.items()
                                  if s.get(W + "type") == "paragraph" and s.get(W + "default") in ("1", "true")), None)

    def _font_of(self, rpr):
        if rpr is None:
            return None
        rf = rpr.find(W + "rFonts")
        if rf is None:
            return None
        name = rf.get(W + "ascii") or rf.get(W + "hAnsi")
        if name:
            return name
        theme = rf.get(W + "asciiTheme") or rf.get(W + "hAnsiTheme")
        if theme:
            return self.theme.get("major" if theme.startswith("major") else "minor")
        return None

    @staticmethod
    def _color_of(rpr):
        if rpr is None:
            return None
        c = rpr.find(W + "color")
        if c is None:
            return None
        val = (c.get(W + "val") or "").upper()
        return val if re.fullmatch(r"[0-9A-F]{6}", val) else None

    def _chain(self, style_id):
        seen = set()
        while style_id and style_id in self.styles and style_id not in seen:
            seen.add(style_id)
            s = self.styles[style_id]
            yield s.find(W + "rPr")
            based = s.find(W + "basedOn")
            style_id = based.get(W + "val") if based is not None else None

    def run_look(self, p, r) -> tuple[str | None, str | None, bool]:
        """(font, colour hex, chosen) for run r in paragraph p. chosen is True when the font or colour was set
        on the text itself (or a character style), not inherited from Word's defaults: a file typed in the
        default font is a manuscript, and only chosen fonts and colours get checked."""
        ppr = p.find(W + "pPr")
        pstyle = None
        if ppr is not None and ppr.find(W + "pStyle") is not None:
            pstyle = ppr.find(W + "pStyle").get(W + "val")
        rpr = r.find(W + "rPr")
        rstyle = rpr.find(W + "rStyle").get(W + "val") if rpr is not None and rpr.find(W + "rStyle") is not None else None
        own = [rpr, *self._chain(rstyle)]
        layers = [*own, *self._chain(pstyle or self.default_para), self.default_rpr]
        font = next((f for f in (self._font_of(x) for x in layers) if f), None) or self.theme.get("minor")
        own_font = next((f for f in (self._font_of(x) for x in own) if f), None)
        own_color = next((c for c in (self._color_of(x) for x in own) if c), None)
        return font, own_color, bool(own_font or own_color)


def _docx_image(document, holder, rels_part) -> dict:
    """Size, effective resolution and any QR code of a picture in a Word file."""
    out = {}
    ext = holder.find(WP + "extent")
    blip = next(iter(holder.iter(A + "blip")), None)
    if blip is None:
        return out
    rid = blip.get(R + "embed")
    try:
        part = rels_part.related_parts[rid]
        img = part.image
        out["px"] = [img.px_width, img.px_height]
        if ext is not None and int(ext.get("cx") or 0) > 0:
            inches = int(ext.get("cx")) / EMU_PER_INCH
            out["inches"] = [round(inches, 2), round(int(ext.get("cy") or 0) / EMU_PER_INCH, 2)]
            out["dpi"] = round(img.px_width / inches) if inches else None
        out["qr"] = _qr_from_bytes(part.blob)
    except Exception:  # noqa: BLE001 - linked or unusual pictures
        pass
    return out


def _docx_headers_footers(document) -> list[tuple[str, list]]:
    """(label, paragraphs) for each distinct header and footer."""
    out, seen = [], set()
    for sec in document.sections:
        for label, attr in (("Header", "header"), ("Footer", "footer"), ("First-page header", "first_page_header"),
                            ("First-page footer", "first_page_footer"), ("Even-page header", "even_page_header"),
                            ("Even-page footer", "even_page_footer")):
            try:
                hf = getattr(sec, attr)
                if hf.is_linked_to_previous:
                    continue
                el = hf._element
            except Exception:  # noqa: BLE001
                continue
            paras = list(el.iter(W + "p"))
            key = "\n".join(_docx_para_text(p) for p in paras)
            if not key.strip() or key in seen:
                continue
            seen.add(key)
            out.append((label, paras))
    return out


def parse_docx(path: Path) -> dict:
    import docx

    document = docx.Document(str(path))
    look = _DocxStyle(document)
    out = _empty("docx")
    segments, images, links = out["segments"], out["images"], out["links"]
    fonts: dict[str, dict] = {}
    colors: dict[str, dict] = {}
    rels = document.part.rels

    designed = False

    def runs_look(p, text, p_index, part="body"):
        nonlocal designed
        seg_fonts = []
        for r in p.iter(W + "r"):
            if any(isinstance(a.tag, str) and a.tag.endswith("}Fallback") for a in r.iterancestors()):
                continue
            rt = "".join(t.text or "" for t in r.iter(W + "t")).strip()
            if not rt:
                continue
            font, color, chosen = look.run_look(p, r)
            designed = designed or chosen
            if font:
                if font not in seg_fonts:
                    seg_fonts.append(font)
                fonts.setdefault(font, {"font": font, "page": None, "sample": rt[:40]})
            if color and color not in ("000000", "FFFFFF"):
                colors.setdefault(color, {"hex": "#" + color, "sample": rt[:40], "p_index": p_index, "part": part})
        return seg_fonts

    section = "Document"
    for i, p in enumerate(docx_paragraphs(document)):
        for holder in p.iter(WP + "inline", WP + "anchor"):
            pr = holder.find(WP + "docPr")
            uris = [g.get("uri") or "" for g in holder.iter(A + "graphicData")]
            if pr is None or not any(u.endswith("/picture") for u in uris):
                continue  # text boxes, shapes and charts aren't pictures
            info = _docx_image(document, holder, document.part)
            for q in info.pop("qr", []):
                out["qr_codes"].append({"text": q, "p_index": i})
            if any(isinstance(e.tag, str) and e.tag.endswith("}decorative") and e.get("val") in ("1", "true")
                   for e in pr.iter()):
                info["decorative"] = True  # marked decorative in Word: no alt text needed
            images.append({"p_index": i, "alt": (pr.get("descr") or pr.get("title") or "").strip(), **info})
        for h in p.iter(W + "hyperlink"):
            rid = h.get(R + "id")
            if rid and rid in rels and rels[rid].is_external:
                anchor = "".join(t.text or "" for t in h.iter(W + "t"))
                links.append({"url": rels[rid].target_ref, "anchor": anchor, "p_index": i})
        text = _docx_para_text(p)
        if not text.strip():
            continue
        kind = "heading" if _docx_is_heading(p, document, text.strip()) else "body"
        if kind == "heading":
            section = text.strip()
        segments.append(_segment(len(segments), text, section, kind, locator={"p_index": i},
                                 fonts=runs_look(p, text, i)))
    # headers and footers go last, so body segment numbers don't depend on them
    for label, paras in _docx_headers_footers(document):
        for p in paras:
            text = _docx_para_text(p)
            if text.strip():
                part = label.lower()
                segments.append(_segment(len(segments), text, label, "body", locator={"part": part},
                                         fonts=runs_look(p, text, None, part)))
    out["text_colors"] = list(colors.values())
    out["designed"] = designed
    if designed:
        out["fonts"] = list(fonts.values())
    else:  # typed in Word's defaults: a manuscript for the designer, so fonts aren't checked
        for seg in segments:
            seg["fonts"] = []
    return out


# ---------------------------------------------------------------- PowerPoint


def parse_pptx(path: Path) -> dict:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

    prs = Presentation(str(path))
    out = _empty("pptx", page_count=len(prs.slides))
    segments, fonts = out["segments"], {}

    def shapes(coll):
        for sh in coll:
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from shapes(sh.shapes)
            else:
                yield sh

    for sno, slide in enumerate(prs.slides, 1):
        title_shape = slide.shapes.title
        section = (title_shape.text_frame.text.strip() if title_shape is not None and title_shape.has_text_frame
                   else "") or f"Slide {sno}"
        for sh in shapes(slide.shapes):
            is_title = False
            try:
                is_title = sh.is_placeholder and sh.placeholder_format.type in (
                    PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE, PP_PLACEHOLDER.SUBTITLE)
            except Exception:  # noqa: BLE001
                pass
            frames = []
            if sh.has_text_frame:
                frames.append(sh.text_frame)
            if getattr(sh, "has_table", False) and sh.has_table:
                frames += [c.text_frame for row in sh.table.rows for c in row.cells]
            for tf in frames:
                for para in tf.paragraphs:
                    text = "".join(r.text for r in para.runs) or para.text
                    if not text.strip():
                        continue
                    seg_fonts = []
                    for r in para.runs:
                        if r.font.name and r.font.name not in seg_fonts:
                            seg_fonts.append(r.font.name)
                            fonts.setdefault(r.font.name, {"font": r.font.name, "page": sno, "sample": r.text.strip()[:40]})
                        if r.hyperlink and r.hyperlink.address:
                            out["links"].append({"url": r.hyperlink.address, "anchor": r.text, "page": sno})
                    segments.append(_segment(len(segments), text, section, "heading" if is_title else "body",
                                             page=sno, locator={"slide": sno}, fonts=seg_fonts, page_label="slide"))
            if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
                info = {"page": sno, "alt": (sh._element.nvPicPr.cNvPr.get("descr") or "").strip()}
                try:
                    px_w = sh.image.size[0]
                    inches = sh.width / EMU_PER_INCH
                    info.update(px=list(sh.image.size), inches=[round(inches, 2), round(sh.height / EMU_PER_INCH, 2)],
                                dpi=round(px_w / inches) if inches else None)
                    for q in _qr_from_bytes(sh.image.blob):
                        out["qr_codes"].append({"text": q, "page": sno})
                except Exception:  # noqa: BLE001
                    pass
                out["images"].append(info)
    out["fonts"] = list(fonts.values())
    return out


# ---------------------------------------------------------------- plain text and Markdown

MD_LINK = re.compile(r"\[([^\]]+)\]\((\S+?)\)")
LIST_ITEM = re.compile(r"^\s*(?:[-*+•]|\d{1,2}[.)])\s+")


def parse_text(path: Path) -> dict:
    """Plain text or Markdown. Blank lines separate paragraphs; list items and Markdown headings stand alone."""
    raw = path.read_bytes().decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    md = path.suffix.lower() == ".md"
    out = _empty("text")
    segments = out["segments"]
    section = "Document"
    block: list[str] = []

    def flush():
        nonlocal block
        if block:
            text = " ".join(x.strip() for x in block)
            segments.append(_segment(len(segments), text, section, "body"))
        block = []

    for line in raw.split("\n"):
        if md:
            for m in MD_LINK.finditer(line):
                out["links"].append({"url": m.group(2), "anchor": m.group(1)})
            line = MD_LINK.sub(r"\1", line)
            line = re.sub(r"(\*\*|__)(.+?)\1", r"\2", line)
        if not line.strip():
            flush()
            continue
        h = re.match(r"^\s*#{1,6}\s+(.*)$", line) if md else None
        if h:
            flush()
            section = h.group(1).strip()
            segments.append(_segment(len(segments), section, section, "heading"))
            continue
        if LIST_ITEM.match(line):
            flush()
            block = [line]
            flush()
            continue
        block.append(line)
    flush()
    return out


# ---------------------------------------------------------------- PDF


def _font_family(name: str) -> str:
    name = re.sub(r"^[A-Z]{6}\+", "", name or "")
    return re.sub(r"[^a-z0-9]", "", name.lower())


def parse_pdf(path: Path, page_transcriptions: dict | None = None) -> dict:
    import pymupdf

    page_transcriptions = {str(k): v for k, v in (page_transcriptions or {}).items()}
    doc = pymupdf.open(str(path))
    raw_blocks = []
    raw_links = []
    sizes = []
    fonts: dict[str, dict] = {}
    needs = []
    for pno, page in enumerate(doc, start=1):
        d = page.get_text("dict")
        blocks = [b for b in d["blocks"] if b.get("type") == 0]
        page_text = "".join(s["text"] for b in blocks for l in b["lines"] for s in l["spans"]).strip()
        if not page_text:
            if str(pno) in page_transcriptions:
                raw_blocks.append({"page": pno, "text": page_transcriptions[str(pno)], "image": True})
            else:
                needs.append(pno)
            continue
        for link in page.get_links():
            if link.get("uri"):
                anchor = page.get_textbox(link["from"]).strip() if link.get("from") else ""
                raw_links.append({"url": link["uri"], "anchor": anchor, "page": pno})
        for b in blocks:
            lines = []
            bsizes = []
            bfams = []
            bold = True
            for l in b["lines"]:
                lt = "".join(s["text"] for s in l["spans"])
                if not lt.strip():
                    continue
                lines.append(lt)
                for s in l["spans"]:
                    if not s["text"].strip():
                        continue
                    bsizes.append(round(s["size"], 1))
                    fam = _font_family(s["font"])
                    if fam and fam not in bfams:
                        bfams.append(fam)
                    if fam and fam not in fonts:
                        fonts[fam] = {"font": re.sub(r"^[A-Z]{6}\+", "", s["font"]), "page": pno, "sample": s["text"].strip()[:40]}
                    if not ("bold" in s["font"].lower() or "black" in s["font"].lower() or s["flags"] & 16):
                        bold = False
            if not lines:
                continue
            sizes.extend(bsizes)
            raw_blocks.append(
                {"page": pno, "lines": lines, "size": max(bsizes) if bsizes else 0, "bold": bold, "bbox": list(b["bbox"]),
                 "fonts": [fonts[f]["font"] for f in bfams]}
            )
    body_size = statistics.median(sizes) if sizes else 0
    segments = []
    hyphen_breaks = []
    section = "Document"
    for rb in raw_blocks:
        if rb.get("image"):
            segments.append(_segment(len(segments), rb["text"], f"Page {rb['page']}", "body", page=rb["page"], origin="image"))
            continue
        text = ""
        breaks = []
        for line in rb["lines"]:
            line = line.strip()
            if not text:
                text = line
            elif re.search(r"[A-Za-z]-$", text) and re.match(r"[a-z]", line):
                hyphen_breaks.append({"segment": len(segments), "quote": text.split()[-1] + line.split()[0]})
                breaks.append(len(text))
                text = text + line
            else:
                breaks.append(len(text))
                text = text + " " + line
        words = text.split()
        is_heading = bool(words) and len(words) <= 8 and not re.search(r"[.!?,;]$", text) and (
            (body_size and rb["size"] >= body_size * 1.25) or rb["bold"]
        )
        kind = "heading" if is_heading else "body"
        if kind == "heading":
            section = text
        segments.append(
            _segment(len(segments), text, section, kind, page=rb["page"], locator={"page": rb["page"], "bbox": rb["bbox"]},
                     fonts=rb["fonts"], breaks=breaks)
        )
    out = _empty("pdf", page_count=len(doc), segments=segments, links=raw_links, fonts=list(fonts.values()),
                 needs_transcription=needs, hyphen_breaks=hyphen_breaks)
    out["print"], out["images"] = pdf_print_info(doc)
    out["qr_codes"], out["qr_pages_not_scanned"] = pdf_qr_codes(doc)
    return out


def pdf_print_info(doc, max_pages: int = MAX_QR_PAGES) -> tuple[dict, list]:
    """What a print shop checks: image resolution and colour, bleed, and embedded fonts."""

    images, pages, not_embedded = [], [], []
    for pno in range(min(len(doc), max_pages)):
        page = doc[pno]
        for info in page.get_image_info(xrefs=True):
            x0, y0, x1, y1 = info["bbox"]
            w_in, h_in = (x1 - x0) / 72, (y1 - y0) / 72
            if w_in < 0.75 and h_in < 0.75:
                continue  # icons and bullets
            images.append({"page": pno + 1, "px": [info["width"], info["height"]], "inches": [round(w_in, 2), round(h_in, 2)],
                           "dpi": round(info["width"] / w_in) if w_in > 0 else None,
                           "colorspace": {1: "gray", 3: "RGB", 4: "CMYK"}.get(info.get("colorspace"), "other"),
                           "bbox": [round(v, 1) for v in info["bbox"]]})
        media, trim = page.mediabox, page.trimbox
        has_bleed = trim.width < media.width - 1 or trim.height < media.height - 1
        # Does the artwork run to the edge of the page? Sample the outermost pixels at low resolution.
        # None means it couldn't be checked, which the print check reports rather than passing.
        edge = None
        try:
            pix = page.get_pixmap(matrix=_zoom(render_dpi(page, 20)), alpha=False)
            w, h, n, s = pix.width, pix.height, pix.n, pix.samples
            if w and h:
                inked = lambda x, y: min(s[(y * w + x) * n:(y * w + x) * n + 3]) < 235
                sides = [[inked(x, 0) for x in range(w)], [inked(x, h - 1) for x in range(w)],
                         [inked(0, y) for y in range(h)], [inked(w - 1, y) for y in range(h)]]
                edge = round(max(sum(side) / len(side) for side in sides), 2)  # the most-covered edge
        except Exception:  # noqa: BLE001 - reported as "couldn't check" below
            pass
        pages.append({"page": pno + 1, "size_in": [round(media.width / 72, 2), round(media.height / 72, 2)],
                      "has_bleed": has_bleed, "edge_coverage": edge})
        for f in doc.get_page_fonts(pno):
            name = re.sub(r"^[A-Z]{6}\+", "", f[3] or "")
            if f[1] == "n/a" and f[2] != "Type3" and name and name not in not_embedded:
                not_embedded.append(name)
    return {"pages": pages, "fonts_not_embedded": not_embedded}, images


def pdf_qr_codes(doc, max_pages: int = MAX_QR_PAGES) -> tuple[list[dict], list[int]]:
    """QR codes on the first pages, read from a rendering so drawn (vector) codes count too, and the pages
    among them that couldn't be scanned properly (a failed render, or a page so large it rendered below
    QR_DPI), so the link check asks for a look instead of reporting "no QR code"."""
    pages = range(min(len(doc), max_pages))
    try:
        import zxingcpp  # noqa: F401
        from PIL import Image
    except ImportError:  # pragma: no cover - the engine's lock file includes both
        return [], [p + 1 for p in pages]
    out, unscanned = [], []
    for pno in pages:
        try:
            page = doc[pno]
            dpi = render_dpi(page, QR_DPI)
            pix = page.get_pixmap(matrix=_zoom(dpi), alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        except Exception:  # noqa: BLE001 - recorded as not scanned
            unscanned.append(pno + 1)
            continue
        if dpi < QR_DPI:
            unscanned.append(pno + 1)  # scanned, but small codes may not read at this resolution
        for text in decode_qr(img):
            out.append({"text": text, "page": pno + 1})
    return out, unscanned


# ---------------------------------------------------------------- images


def parse_image(path: Path, transcription: str = "") -> dict:
    out = _empty("image")
    if transcription.strip():
        for block in re.split(r"\n\s*\n", transcription.strip()):
            if block.strip():
                out["segments"].append(_segment(len(out["segments"]), block, "Image", "body", page=1, origin="image"))
    out["needs_transcription"] = [] if out["segments"] else [1]
    try:
        from PIL import Image

        with Image.open(path) as img:
            out["qr_codes"] = [{"text": t, "page": 1} for t in decode_qr(img.convert("RGB"))]
    except Exception:  # noqa: BLE001
        pass
    return out


def parse(path: str | Path, transcription: str = "", page_transcriptions: dict | None = None) -> dict:
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".docx":
        return parse_docx(path)
    if ext == ".pdf":
        return parse_pdf(path, page_transcriptions)
    if ext == ".pptx":
        return parse_pptx(path)
    if ext in TEXT_EXT:
        return parse_text(path)
    if ext in IMAGE_EXT:
        return parse_image(path, transcription)
    kind = ASK_FOR.get(ext)
    if kind:
        raise AskSender(f"{path.name} is in {kind}, which the checker can't read. Please send it as a PDF "
                        "(or a Word file for text that's still being written).")
    raise AskSender(f"{path.name} isn't a file type the checker can read. Please send it as a PDF, Word, "
                    "PowerPoint, JPEG or PNG file.")


# ---------------------------------------------------------------- transcription check


def _words(text: str) -> list[str]:
    return re.findall(r"[\w'’@./:-]+|[^\w\s]", text or "")


def transcription_differences(first: str, second: str, limit: int = 20) -> list[dict]:
    """Where two transcriptions of the same image disagree, word by word. Each difference is a spot to look
    at again: a name, a number, a date or a typo one reading quietly fixed."""
    import difflib

    a, b = _words(first), _words(second)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        ctx = " ".join(a[max(0, i1 - 4):i1])
        out.append({"near": ctx, "first": " ".join(a[i1:i2]), "second": " ".join(b[j1:j2])})
        if len(out) >= limit:
            break
    return out
