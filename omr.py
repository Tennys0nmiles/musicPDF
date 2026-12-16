"""Run Audiveris on cleaned page images and read back its geometry (.omr book)."""
import os, re, shutil, subprocess, unicodedata, zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

import pdftext
import photos
import tools
from clean import erase_fretboards

AUDIVERIS = tools.AUDIVERIS
DPI = 300
SWITCHES = "org.audiveris.omr.sheet.ProcessingSwitches"
MUSIC_FONT = "org.audiveris.omr.ui.symbol.MusicFont.defaultMusicFamily"
# Music fonts the reader has shapes for, besides its default (Bravura), by the name a PDF
# gives them. MuseScore prints in Leland, whose whole notes are narrower against its
# black noteheads than Bravura's: read with Bravura's shapes, every whole note was missed.
FONT_FAMILIES = {"Leland": "Leland", "FinaleJazz": "FinaleJazz"}
# A staff shorter than this many staff spaces, or than this share of a typical staff's
# length, is dropped as noise. The defaults, 30 and 0.2, dropped a short last line (MuseScore
# does not stretch the last line of a piece: two bars of half notes come to under 30, one bar
# of a whole note to 0.15 of a full line), and with it the piece's last bars, silently.
# 10 spaces still leaves out a chord diagram's grid (3-5).
SHORT_STAFF = [("org.audiveris.omr.sheet.grid.LinesRetriever.minStaffLength", 10),
               ("org.audiveris.omr.sheet.grid.ClustersRetriever.minClusterLengthRatio", 0.08)]
STEPS = 20  # Audiveris logs 20 steps per page (LOAD ... PAGE)
STEP_LINE = re.compile(r"\[\w+#(\d+)\]\s+StepMonitoring\b.*\|\s*([A-Z_]+)\s*$")


@dataclass
class Stack:
    """One measure column of a system, in page pixels."""
    measure: int                      # 0-based index into the exported MusicXML measures
    left: int
    right: int
    slots: list[tuple[int, Fraction]]  # (absolute x, time offset in whole notes)


@dataclass
class System:
    sheet: int                        # 1-based page number
    staves: list[tuple[float, float]]  # (top line y, bottom line y) per staff, top to bottom
    stacks: list[Stack]
    staff_parts: list[tuple[int, int]] = field(default_factory=list)  # per staff: (part index, staff number)

    @property
    def interline(self) -> float:
        top, bottom = self.staves[0]
        return (bottom - top) / 4


@dataclass
class LyricItem:
    sheet: int
    system: int    # index into Book.systems
    x: int
    y: int         # baseline
    kind: str      # Syllable | Hyphen | Number ... (Audiveris files "_" extenders as Hyphen too)
    value: str
    box: tuple[int, int, int, int]  # x, y, w, h of the ink


@dataclass
class Head:
    """A notehead as Audiveris saw it, with its own confidence (grade 0..1)."""
    sheet: int
    measure: int   # 0-based MusicXML measure index
    part: int      # 0-based MusicXML part index
    staff: int     # 1-based staff number within the part
    pitch: int     # staff position: 0 = middle line, +1 per step downward
    grade: float
    box: tuple[int, int, int, int]
    time: Fraction | None = None   # its chord's time in the bar, in whole notes, as the reader timed it


@dataclass
class Mark:
    """A text line or a dynamics sign as Audiveris placed it on the page."""
    sheet: int
    measure: int | None  # 0-based MusicXML measure index under it, if any
    part: int | None
    kind: str            # sentence role (Direction, Title...) or dynamics shape (DYNAMICS_P...)
    text: str
    box: tuple[int, int, int, int]


@dataclass
class Book:
    mxl: Path
    pages: list[np.ndarray]           # cleaned grayscale page images at DPI
    systems: list[System] = field(default_factory=list)
    chord_names: list[tuple[int, str, tuple[int, int, int, int]]] = field(default_factory=list)  # (sheet, text, x,y,w,h)
    lyrics: list[LyricItem] = field(default_factory=list)
    heads: list[Head] = field(default_factory=list)
    texts: list[Mark] = field(default_factory=list)      # sentences other than lyrics/chord names
    dynamics: list[Mark] = field(default_factory=list)
    text: object = None   # pdftext.PdfText: the words a born-digital PDF prints, else None
    clefless: set[tuple[int, int]] = field(default_factory=set)  # (part, measure) on a line where a staff had no clef read
    # (part, staff, measures of the line): that staff's notes were pitched as in a treble clef
    clef_missed: list[tuple[int, int, list[int]]] = field(default_factory=list)


CLEAN_SCANS = True  # pages that are a picture (a scan) go through the photo cleanup


def rasterize(pdf: Path, workdir: Path) -> list[np.ndarray]:
    """Page images at DPI, gray (PDFium, a library). A page that is mostly one picture (a
    scan, or a phone scanner app's PDF) is cleaned up as a photo is (photos.py: light evened
    out, the page straightened), unless the PDF was made of photos already cleaned."""
    import pypdfium2
    import pypdfium2.raw as raw
    try:
        doc = pypdfium2.PdfDocument(str(pdf))
    except pypdfium2.PdfiumError:
        raise RuntimeError("couldn't open that file as a PDF") from None
    scans = CLEAN_SCANS and doc.get_metadata_dict().get("Creator") != photos.CREATOR
    for i, page in enumerate(doc, 1):
        im = page.render(scale=DPI / 72, grayscale=True).to_pil().convert("L")
        if scans and _picture_share(page, raw) > 0.5:
            im = Image.fromarray(photos.straighten(photos.flatten(np.asarray(im))))
        im.save(workdir / f"page-{i:03d}.png")
    doc.close()
    return [np.array(Image.open(p).convert("L")) for p in sorted(workdir.glob("page-*.png"))]


def _picture_share(page, raw) -> float:
    """How much of a PDF page its pictures cover."""
    w, h = page.get_size()
    covered = 0.0
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        l, b, r, t = obj.get_bounds() if hasattr(obj, "get_bounds") else obj.get_pos()
        covered += max(0.0, min(r, w) - max(l, 0)) * max(0.0, min(t, h) - max(b, 0))
    return covered / max(w * h, 1)


def _binarize(gray: np.ndarray) -> Image.Image:
    """Black and white for Audiveris. Black print is cut at a fixed gray level: PDFium's
    smooth edges, dithered, read worse (bars and chords lost). Pages with colored or gray
    print (a purple title, a gray instrument name) are cut lower, below the page's
    typical gray, so those letters stay whole. Such print shows as solid mid-tone areas;
    black print has mid-tones only on its antialiased edges."""
    ink = gray < 200
    solid = ndimage.binary_erosion((gray >= 25) & ink, np.ones((5, 5)))
    if solid.sum() <= 0.02 * max(ink.sum(), 1):
        threshold = 145.0
    else:
        threshold = min(158.0, float(np.median(gray)) - 35)   # 170 thickened PDFium's soft edges: bars lost
    return Image.fromarray(np.where(gray < threshold, 0, 255).astype(np.uint8)).convert("1", dither=Image.Dither.NONE)


def music_font(pdf: Path) -> str | None:
    """The reader's name for the music font the PDF's notes are printed in, if it has
    shapes for that font (other than its default). A scan or photo names no font."""
    import ctypes
    import pypdfium2
    import pypdfium2.raw as raw
    seen: dict[str, int] = {}
    try:
        doc = pypdfium2.PdfDocument(str(pdf))
        for page in list(doc)[:3]:
            for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT]):
                font = raw.FPDFTextObj_GetFont(obj.raw)
                n = raw.FPDFFont_GetBaseFontName(font, None, 0)
                buf = ctypes.create_string_buffer(n)
                raw.FPDFFont_GetBaseFontName(font, buf, n)
                name = buf.value.decode("latin-1").split("+")[-1]
                for key in FONT_FAMILIES:
                    if name.replace(" ", "").startswith(key):
                        seen[key] = seen.get(key, 0) + 1
        doc.close()
    except Exception:   # an odd PDF: read it with the default shapes
        return None
    return FONT_FAMILIES[max(seen, key=seen.get)] if seen else None


def run(pdf: Path, workdir: Path, progress=None) -> Book:
    """`progress(fraction, message)` is called as Audiveris works through the pages."""
    pages = [erase_fretboards(g, DPI)[0] for g in rasterize(pdf, workdir)]
    imgs = [_binarize(p) for p in pages]
    font = music_font(pdf)
    sheets = list(range(1, len(pages) + 1))
    try:
        _audiveris(imgs, workdir, font, progress)
    except RuntimeError:
        # Audiveris gives up on the whole score when one page has no staff (a page of the
        # song's words, a title page): try again without such pages.
        from clean import find_staves
        music = [i for i, g in enumerate(pages) if find_staves(g, g.shape[1] // 60)]
        if not music or len(music) == len(pages):
            raise
        for f in workdir.glob("score*.mxl"):
            f.unlink()
        sheets = [i + 1 for i in music]
        _audiveris([imgs[i] for i in music], workdir, font, progress)
    if not (workdir / "score.mxl").exists():
        if any(workdir.glob("score.mvt*.mxl")):
            raise RuntimeError("Audiveris split the score into several movements; this tool reads one")
        raise RuntimeError("Audiveris found no music in the PDF")
    book = load(workdir / "score.mxl", workdir / "score.omr", pages, sheets)
    try:
        book.text = pdftext.PdfText(pdf, DPI) or None
    except Exception:   # no usable text layer: what was read from the page stands
        book.text = None
    return book


def _audiveris(imgs: list, workdir: Path, font, progress=None):
    """Run Audiveris on the page images (as one TIFF); RuntimeError if it fails."""
    tif = workdir / "score.tif"
    imgs[0].save(tif, save_all=True, append_images=imgs[1:], compression="group4", dpi=(DPI, DPI))
    # One score even when systems are indented: Audiveris otherwise starts a new "movement"
    # at each indented system (common on scale and exercise sheets) and exports each alone.
    proc = subprocess.Popen([str(AUDIVERIS), "-batch", "-export", "-constant", f"{SWITCHES}.indentations=false",
                             *[a for c in SHORT_STAFF for a in ("-constant", "%s=%s" % c)],
                             *(["-constant", f"{MUSIC_FONT}={font}"] if font else []),
                             "-output", str(workdir), "--", str(tif)],
                            # Its text OCR (titles, lyrics) reads the bundled English model.
                            env=dict(os.environ, TESSDATA_PREFIX=str(tools.TESSDATA / "tessdata")),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **tools.TEXT, **tools.NO_WINDOW)
    done: dict[int, int] = {}  # page -> steps finished
    for line in proc.stdout:
        m = STEP_LINE.search(line)
        if m and progress:
            page = int(m.group(1))
            done[page] = done.get(page, 0) + 1
            progress(min(sum(done.values()) / (STEPS * len(imgs)), 1.0),
                     f"Reading the music: page {page} of {len(imgs)}")
    if proc.wait():
        raise RuntimeError(f"Audiveris failed (exit code {proc.returncode})")


def load(mxl: Path, omr: Path, pages: list[np.ndarray], sheets: list[int] | None = None) -> Book:
    """`sheets`: the page number (1-based) of each sheet Audiveris read, when it was given
    only some of the pages."""
    book = Book(mxl=mxl, pages=pages)
    _read_book(omr, book, sheets)
    return book


def _text(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def _chord_times(sysx: ET.Element) -> dict[str, Fraction]:
    """Each chord's time in its bar as the reader timed it: a part's measures pair with the
    system's stacks in order, a voice's slots name the chord that begins at each of them."""
    out: dict[str, Fraction] = {}
    stacks = sysx.findall("stack")
    for part in sysx.findall("part"):
        measures = part.findall("measure")
        if len(measures) != len(stacks):
            continue
        for m, st in zip(measures, stacks):
            at = {sl.get("id"): Fraction(sl.get("time-offset")) for sl in st.findall("slot")}
            for v in m.findall("voice"):
                for e in v.iter("entry"):
                    val = e.find("value")
                    if val is not None and val.get("status") == "BEGIN" and e.findtext("key") in at:
                        out.setdefault(val.get("chord"), at[e.findtext("key")])
    return out


def _read_book(omr: Path, book: Book, sheets: list[int] | None = None):
    z = zipfile.ZipFile(omr)
    offset = 0
    sheets = sheets or list(range(1, len(book.pages) + 1))
    for k, sheet in enumerate(sheets, 1):
        name = f"sheet#{k}/sheet#{k}.xml"
        if name not in z.namelist():
            continue  # Audiveris skipped this page (no staves)
        root = ET.fromstring(z.read(name))
        page = root.find(".//page")
        # Stack ids count a page's measures from 1, or from 0 when it opens with a pickup.
        first = 0 if any(st.get("id") == "0" for st in root.iter("stack")) else 1
        halves = 0   # (a bar split in two by a repeat, its halves sharing an id, exports as two bars)
        for sysx in root.iter("system"):
            stacks = []
            for st in sysx.findall("stack"):
                # A cautionary key/time "measure" at a line's end is merged on export. (A
                # pickup, a measure's two halves across lines, a multi-measure rest are
                # "special" too, but bars of their own: skipping the pickup put every
                # chord name and note check of the piece one bar early.)
                if st.get("special") == "CAUTIONARY":
                    continue
                if st.get("special") == "SECOND_HALF":
                    halves += 1
                left = int(st.get("left"))
                slots = [(left + int(sl.get("x-offset")), Fraction(sl.get("time-offset")))
                         for sl in st.findall("slot")]
                stacks.append(Stack(offset + int(st.get("id")) - first + halves, left, int(st.get("right")), slots))
            staff_of = {}  # Audiveris staff id -> (part index, staff number in part)
            for pi, part in enumerate(sysx.findall("part")):
                # A system's part names the score's part it belongs to (id 1 = the first):
                # a system may leave parts out (a hidden empty staff), or hold them in
                # another order, so its own order is not the score's.
                pid = part.get("id", "")
                pi = int(pid) - 1 if pid.isdigit() and int(pid) > 0 else pi
                for si, staff in enumerate(part.findall("staff"), 1):
                    staff_of[staff.get("id")] = (pi, si)
            staves, staff_parts = [], []
            for staff in sysx.iter("staff"):
                lines = staff.find("lines")
                if lines is None:
                    continue
                ls = lines.findall("line")
                top = min(float(p.get("y")) for p in ls[0].findall("point"))
                bottom = max(float(p.get("y")) for p in ls[-1].findall("point"))
                staves.append((top, bottom))
                staff_parts.append(staff_of.get(staff.get("id"), (0, 1)))
            if staves and stacks:
                book.systems.append(System(sheet, staves, stacks, staff_parts))
            # A staff with no clef read at the line's start (a photo's shaded edge can take
            # it; some prints' clefs go unread): its notes' pitches are a guess, up to a clef
            # read further on the line. A clef counts here when it stands before the line's
            # first note.
            head = min(stacks, key=lambda st: st.left) if stacks else None
            start = (min(x for x, _ in head.slots) if head.slots else head.right) if head else None
            with_clef = set()
            for c in sysx.iter("clef"):
                b = c.find("bounds")
                if c.get("staff") and b is not None and (start is None or int(b.get("x")) < start):
                    with_clef.add(c.get("staff"))
            for staff in sysx.iter("staff"):
                lines = staff.find("lines")
                if (lines is not None and len(lines.findall("line")) == 5 and staff.get("id") in staff_of
                        and staff.get("id") not in with_clef):
                    book.clefless |= {(staff_of[staff.get("id")][0], st.measure) for st in stacks}
                    book.clef_missed.append((*staff_of[staff.get("id")], sorted({st.measure for st in stacks})))
            for cn in sysx.iter("chord-name"):
                b = cn.find("bounds")
                if b is None:
                    continue
                box = tuple(int(b.get(k)) for k in ("x", "y", "w", "h"))
                book.chord_names.append((sheet, _text(cn.get("value")), box))
            for li in sysx.iter("lyric-item"):
                loc, b = li.find("location"), li.find("bounds")
                box = tuple(int(b.get(k)) for k in ("x", "y", "w", "h")) if b is not None else (0, 0, 0, 0)
                book.lyrics.append(LyricItem(sheet, len(book.systems) - 1, int(loc.get("x")), int(loc.get("y")),
                                             li.get("kind", ""), _text(li.get("value", "")), box))
            def measure_at(box):
                cx = box[0] + box[2] // 2
                st = next((s for s in stacks if s.left <= cx < s.right), None)
                return st.measure if st else None

            words = []  # Audiveris links words to sentences by relation; match by position
            for w in sysx.iter("word"):
                b = w.find("bounds")
                if b is not None:
                    words.append((tuple(int(b.get(k)) for k in ("x", "y", "w", "h")), _text(w.get("value", ""))))
            for el in sysx.iter():
                b = el.find("bounds")
                if b is None:
                    continue
                box = tuple(int(b.get(k)) for k in ("x", "y", "w", "h"))
                part = staff_of.get(el.get("staff"), (None,))[0]
                if el.tag == "sentence" and el.get("role") not in ("Lyrics", "ChordName"):
                    inside = sorted((wb[0], t) for wb, t in words
                                    if box[0] <= wb[0] + wb[2] / 2 <= box[0] + box[2]
                                    and box[1] <= wb[1] + wb[3] / 2 <= box[1] + box[3])
                    text = " ".join(t for _, t in inside)
                    book.texts.append(Mark(sheet, measure_at(box), part, el.get("role", ""), text, box))
                elif el.tag == "dynamics":
                    book.dynamics.append(Mark(sheet, measure_at(box), part, el.get("shape", ""), "", box))
            chord_time = _chord_times(sysx)
            chords = [(c.get("staff"), tuple(int(cb.get(k)) for k in ("x", "y", "w", "h")), chord_time.get(c.get("id")))
                      for c in sysx.iter("head-chord") if (cb := c.find("bounds")) is not None]
            for h in sysx.iter("head"):
                b = h.find("bounds")
                if b is None or h.get("staff") not in staff_of or not stacks:
                    continue
                box = tuple(int(b.get(k)) for k in ("x", "y", "w", "h"))
                cx = box[0] + box[2] // 2
                st = next((s for s in stacks if s.left <= cx < s.right), None)
                if st is not None:
                    hx, hy = cx, box[1] + box[3] / 2
                    t = next((t for cs, cb, t in chords if cs == h.get("staff") and t is not None
                              and cb[0] <= hx <= cb[0] + cb[2] and cb[1] - 2 <= hy <= cb[1] + cb[3] + 2), None)
                    book.heads.append(Head(sheet, st.measure, *staff_of[h.get("staff")], int(h.get("pitch", 0)),
                                           float(h.get("grade", 1)), box, t))
        offset += int(page.get("measure-count", 0)) if page is not None else 0
