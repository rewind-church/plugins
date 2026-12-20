"""The made-up sample pieces, as DOCX and PDF. Tests build them into a temp folder; running this file rebuilds
the copies the engine ships for setup's sample reviews (engine/data/samples). The church and its ministries are
made up; the mistakes are the kind real print pieces carry, left in on purpose.
"""
from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent

HARBOR_BACK = [
    "THANK YOU FOR BEING INTERESTED IN PARTICIPATING IN THE HARBOR!",
    "I'M EXCITED TO INVITE YOU TO BE PART OF SOMETHING MEANINGFUL AS WE CONTINUE BUILDING A SPACE WHERE YOUTH "
    "LIVES CAN GROW, HEAL, AND CONNECT. I BELIEVE YOU CAN MAKE A REAL IMPACT IN THE LIVES OF THE YOUTH WE SERVE.",
    "WE'RE HAVING AN INTEREST MEETING WHERE YOU'LL HEAR THE VISION AND WHAT IT LOOKS LIKE TO BE A FACILITATOR. "
    "I'D LOVE FOR YOU TO JOIN US.",
    "MEETING MONDAY, MAY 18 AT 6:30PM- 8:30PM IN MAPLEGROVES BLDG 2 YOUTH ROOM",
]

REKINDLE_LETTER = [
    "As the Family Care Ministry prepares to launch Re:kindle at Maple Grove, your names came to mind as a couple "
    "who could make a meaningful impact in the lives of others. Because of your faith, relationship, and heart for "
    "people, we believe you may have the potential to serve as facilitators in this class.",
    "Re:kindle is a marriage enrichment and restoration calss designed to help couples grow in connection, pursue "
    "healing, and experience God's grace in every season of marriage. Through honest conversations, biblical "
    "encouragement, and supportive community, couples are reminded that they do not have to walk through challenges alone.",
    "We would love to invite you to an informational meeting on Monday, July 6, at 6:30pm in the K-1 Room of Building C. "
    "This gathering is simply an opportunity to learn more about the vision of Re:kindle, what facilitation looks like, "
    "and how God can use Maple Grove couples to help create a safe place where marriages can find hope, healing, and "
    "growth. There is no commitment required by attending. We simply want to share the heart behind the class, answer "
    "questions, and explore whether this might be a good fit for you.",
    "Thank you for taking the time to prayerfully consider this invitation. We are grateful for the ways you already "
    "invest in others, and we look forward to sharing more about this exciting new opportunity to help marriages grow "
    "in biblical community.",
]

REKINDLE_FLYER = [
    ("Helping cultivate better marriages", True),
    ("Whether your marriage needs to be reignited or completely resurrected, Re|kindle is a safe place for you and "
     "your spouse to reconnect.", False),
    ("Informational Meeting", True),
    ("Monday, July 6 at 6:30 pm", False),
    ("Maple Grove Church 12345 S. Main Street, Springfield, IL 62701 Building C ~ Room K-1", False),
    ("Questions...email Care@maplegrovechurch.example", False),
]

BOOKLET_P7 = [
    ("What is the Gospel", True),
    ("The word “Gospel” comes from the Greek word εὐαγγέλιον "
     "which literally means “Good News!” The Gospel is the core of our faith and the beginning of a life with "
     "Jesus. Saying “Yes” to Jesus means entering into His grand story of redemption and relationship.", False),
    ("“Now I declare to you, brothers, the gospel which I preached to you, which also you received, in which you "
     "also stand, by which also you are saved, if you hold firmly the word which I preached to you—unless you "
     "believed in vain.” 1 Corinthians 15:1-2", False),  # World English Bible (public domain)
    ("CREATION", True),
    ("God created the world perfectly and made humans in His image to be in close realtionship with Him (Genesis 1:27).", False),
    ("FALL", True),
    ("Humanity Chose sin, which broke our relationship with God and introduced death, pain, and separation "
     "(Romans 3:23, Isaiah 59:2)", False),
    ("SIN’S CONSEQUENCES", True),
    ("Shame, broken relationships, slavery, fear, and ultimately, death (Roamns 5:12).", False),
    ("A SAVIOR WAS BORN", True),
    ("God sent Jesus to restore whay was broken.", False),
    ("WHY JESUS HAD TO DIE", True),
    ("God´s justice demanded a payment for sin. Jesus paid that price because of His love (2 Corintians 5:21).", False),
    ("SALVATION & RESURRECTION THROUGH JESUS", True),
    ("Jesus lived perfectly, died on the cross for our sins, and rose again. By trusting in Him, we are saved ( romans 6:23).", False),
    ("NEW LIFE BEGINS NOW", True),
    ("Eternal life is nor just after death-it stars today (Ephesians 1:13-14; Galatians 2:20).", False),
]


# Embedded fonts for the sample PDFs, as (regular, bold). A font is used only if text written with it reads
# back unchanged: Arial, for one, reads hyphens back as soft hyphens, which hides the samples' dash mistakes.
# The shipped samples use the DejaVu bundled with matplotlib 3.11.2 (see _dejavu), free to redistribute; these
# system fonts are fallbacks for local test runs.
FONT_PAIRS = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf",) * 2,  # macOS
    ("/Library/Fonts/Arial Unicode.ttf",) * 2,  # macOS with Microsoft Office
    ("C:/Windows/Fonts/ARIALUNI.TTF",) * 2,  # Windows with Microsoft Office
]
ROUND_TRIP = "1:1-2 a—b “Q” it’s εὐαγγέλιον 6:30PM- 8:30PM"


MATPLOTLIB = "3.11.2"  # its bundled DejaVu builds the shipped samples, so every machine embeds the same font


def _dejavu(bundled_only: bool = False) -> tuple[str, str] | None:
    """matplotlib's bundled DejaVu (exactly MATPLOTLIB when bundled_only, any version otherwise); else, unless
    bundled_only, the Linux system DejaVu; else None."""
    try:
        import matplotlib

        if matplotlib.__version__ == MATPLOTLIB or not bundled_only:
            ttf = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
            pair = (str(ttf / "DejaVuSans.ttf"), str(ttf / "DejaVuSans-Bold.ttf"))
            if all(Path(f).is_file() for f in pair):
                return pair
    except ImportError:
        pass
    linux = FONT_PAIRS[0]
    return linux if not bundled_only and all(Path(f).is_file() for f in linux) else None


def _reads_back(font: str) -> bool:
    import pymupdf

    doc = pymupdf.open()
    doc.new_page().insert_textbox(pymupdf.Rect(20, 20, 580, 200), ROUND_TRIP, fontsize=11, fontname="t", fontfile=font)
    text = pymupdf.open("pdf", doc.tobytes())[0].get_text()
    return " ".join(text.split()) == ROUND_TRIP


def _unicode_fonts(dejavu_only: bool = False) -> tuple[str | None, str | None]:
    """The first installed font pair that keeps curly quotes, dashes and Greek; else (None, None) for base-14."""
    pairs = [p for p in [_dejavu(bundled_only=dejavu_only)] if p] + ([] if dejavu_only else FONT_PAIRS[1:])
    for regular, bold in pairs:
        if Path(regular).is_file() and Path(bold).is_file() and _reads_back(regular) and _reads_back(bold):
            return regular, bold
    return None, None


def _pdf(path: Path, blocks: list[tuple[str, bool]], band: tuple | None = None, fonts=None):
    import pymupdf

    regular, bold = fonts or _unicode_fonts()
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    if band:  # a solid color band across the top, like the re|kindle flyer's navy header
        page.draw_rect(pymupdf.Rect(0, 0, 612, 260), color=None, fill=band)
    y = 60
    for text, heading in blocks:
        size = 18 if heading else 11
        if regular:
            name, file = ("dvb", str(bold)) if heading else ("dv", str(regular))
        else:  # base-14 fallback: curly quotes and Greek won't survive
            name, file = ("hebo" if heading else "helv"), None
        rect = pymupdf.Rect(60, y, 552, y + 400)
        on_band = band and page.number == 0 and y + size <= 260  # white type on the band, as a real flyer sets it
        rc = page.insert_textbox(rect, text, fontsize=size, fontname=name, fontfile=file,
                                 color=(1, 1, 1) if on_band else None)
        used = 400 - rc if rc >= 0 else 400
        y += used + 18
        if y > 720:
            page = doc.new_page(width=612, height=792)
            y = 60
    doc.subset_fonts()
    doc.save(str(path), garbage=4, deflate=True, use_objstms=1, no_new_id=True)


def _stable_zip(path: Path):
    """Pin every entry's timestamp so rebuilding a .docx gives the same bytes (the shipped copy doesn't churn)."""
    import zipfile

    with zipfile.ZipFile(path) as z:
        entries = [(i, z.read(i)) for i in z.infolist()]
    with zipfile.ZipFile(path, "w") as z:
        for info, data in entries:
            fixed = zipfile.ZipInfo(info.filename, date_time=(2026, 1, 1, 0, 0, 0))
            fixed.compress_type, fixed.external_attr = zipfile.ZIP_DEFLATED, info.external_attr
            z.writestr(fixed, data)


def build(out: Path = HERE, shipped: bool = False) -> dict[str, Path]:
    """Write the four samples to out. shipped=True requires matplotlib MATPLOTLIB's bundled DejaVu, so every
    machine writes the same bytes as the copies the engine ships."""
    import docx

    fonts = None
    if shipped:
        fonts = _unicode_fonts(dejavu_only=True)
        if not fonts[0]:
            raise SystemExit("The shipped samples need matplotlib's DejaVu: uv run --with-requirements engine/server.py "
                             f"--with matplotlib=={MATPLOTLIB} python tests/fixtures/build_fixtures.py")

    out.mkdir(parents=True, exist_ok=True)
    files = {}
    d = docx.Document()
    for p in REKINDLE_LETTER:
        d.add_paragraph(p)
    files["letter"] = out / "Rekindle invitation letter.docx"
    d.save(str(files["letter"]))
    _stable_zip(files["letter"])
    files["flyer"] = out / "Rekindle flyer.pdf"
    _pdf(files["flyer"], REKINDLE_FLYER, band=(0.17, 0.25, 0.45), fonts=fonts)
    files["booklet"] = out / "Booklet page 7.pdf"
    _pdf(files["booklet"], BOOKLET_P7, fonts=fonts)
    files["harbor"] = out / "Harbor card back.pdf"
    _pdf(files["harbor"], [(t, False) for t in HARBOR_BACK], fonts=fonts)
    return files


SHIPPED = HERE.parents[1] / "engine" / "data" / "samples"

if __name__ == "__main__":
    # Rebuild the samples the engine ships (setup's sample reviews):
    #   uv run --with-requirements engine/server.py --with matplotlib==3.11.2 python tests/fixtures/build_fixtures.py
    for k, v in build(SHIPPED, shipped=True).items():
        print(k, v)
