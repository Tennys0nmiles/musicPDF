"""Check pdfread.py on a PDF drawn here: a staff, two stems that a sixteenth's two beams join
(one slanted, one level), a ledger line. The page given to the re-reader must hold the PDF's
own signs, sure, and strokes it reads back as drawn: five staff lines where they are, each
stem one stroke, two beams at each stem's free end, the same two beams at both.

    .venv/bin/python tests/pdfread.py          (Windows: .venv\\Scripts\\python.exe tests\\pdfread.py)
"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pdfread  # noqa: E402
import rebar  # noqa: E402
from scipy import ndimage  # noqa: E402

failed = []


def check(name: str, ok: bool):
    print(("ok    " if ok else "FAIL  ") + name)
    if not ok:
        failed.append(name)


def draw(pdf: Path):
    """A4, in points; y up from the foot. Staff lines 5 points apart from y=700 down."""
    import pypdfium2
    import pypdfium2.raw as raw
    doc = pypdfium2.PdfDocument.new()
    page = doc.new_page(595, 842)

    def path(points, close=False, fill=False, stroke=0.0):
        p = raw.FPDFPageObj_CreateNewPath(*points[0])
        for x, y in points[1:]:
            raw.FPDFPath_LineTo(p, x, y)
        if close:
            raw.FPDFPath_Close(p)
        if stroke:
            raw.FPDFPageObj_SetStrokeWidth(p, stroke)
        raw.FPDFPath_SetDrawMode(p, raw.FPDF_FILLMODE_WINDING if fill else raw.FPDF_FILLMODE_NONE, bool(stroke))
        raw.FPDFPage_InsertObject(page.raw, p)

    for k in range(5):   # staff lines, stroked
        path([(72, 700 - 5 * k), (520, 700 - 5 * k)], stroke=0.4)
    path([(150, 682), (150, 712)], stroke=0.6)    # two stems, up from heads on the staff
    path([(200, 682), (200, 714)], stroke=0.6)
    path([(150, 710.75), (200, 712.75), (200, 715.25), (150, 713.25)], close=True, fill=True)   # the beam, slanted
    path([(150, 707), (200, 707), (200, 709.5), (150, 709.5)], close=True, fill=True)           # the second, level
    path([(296, 670), (306, 670)], stroke=0.6)    # a ledger line
    raw.FPDFPage_GenerateContent(page.raw)
    doc.save(str(pdf))
    doc.close()


with tempfile.TemporaryDirectory() as tmp:
    pdf = Path(tmp) / "page.pdf"
    draw(pdf)
    k = 300 / 72
    px = lambda x, y: (x * k, (842 - y) * k)   # noqa: E731  (points to the reader's pixels, y down)
    (hx, hy) = px(145, 682)
    head = (hx, hy - 2.5 * k, hx + 5 * k, hy + 2.5 * k, 0xE0A4)
    text = SimpleNamespace(pdf=pdf, dpi=300, music={0: [head]})
    book = SimpleNamespace(text=text, pages=[np.zeros((round(842 * k), round(595 * k)), np.uint8)])
    found = pdfread.found(book, 0)
    check("a page the PDF draws is given", found is not None)
    if found is not None:
        il = found.space
        check("staff space from the PDF's staff lines", abs(il - 5 * k) < 0.5)
        check("the PDF's own signs, sure", found.signs == [(*head, 1.0)])
        check("marked exact (the re-reader makes no scan guesses on it)", getattr(found, "exact", False) is True)
        text.music[0] = [head, (hx, hy + 4 * k, hx + 2 * k, hy + 6 * k, 0xE4A3)]
        book.__dict__.pop("_pdf_shapes", None)
        got = pdfread.found(book, 0)
        check("a staccato under its note in the detector's code (it has one class, above's)",
              got is not None and got.signs[1][4] == (0xE4A2 if pdfread.DETECTOR_CODES else 0xE4A3))
        text.music[0] = [head]
        top = px(72, 700)[1]
        got = rebar._local_staff(found, px(300, 0)[0], top, top + 4 * il, il)
        check("the re-reader finds the staff's five lines where they are", got[2] and abs(got[0] - top) < 2 and abs(got[1] - il) < 0.5)
        stems = sorted(rebar._components(found.masks["stem"], found.cell, (0, 0, 595 * k, 842 * k)))
        check("each stem one stroke, from its head to its free end",
              len(stems) == 2 and abs(stems[0][0] - 150 * k) < 3 and abs(stems[1][0] - 200 * k) < 3
              and abs(stems[0][2] - px(0, 682)[1]) < 5 and abs(stems[0][1] - px(0, 712)[1]) < 5)   # (a cell is 3.5 pixels)
        n1, ids1 = rebar._beams_at(found, 150 * k, px(0, 704)[1], px(0, 716)[1], il)
        n2, ids2 = rebar._beams_at(found, 200 * k, px(0, 704)[1], px(0, 718)[1], il)
        check("two beams at each stem's free end, the level one too", n1 == 2 and n2 == 2)
        check("the same two beams at both stems (the notes they join)", ids1 == ids2 and len(ids1) == 2)
        row = int(px(0, 670)[1] * found.cell)
        check("the ledger line in its own mask", found.masks["ledgerLine"][row - 1:row + 2, int(301 * k * found.cell)].any())
        check("no slurs or barlines where the PDF draws none",
              not found.masks["slurTie"].any() and not found.masks["barline"].any())
        check("one beam stroke per beam", ndimage.label(found.masks["beam"])[1] == 2)
    check("a page with no signs of its own (a scan) is not given", pdfread.found(book, 1) is None)
    os.environ["MUSICPDF_PDF_FOUND"] = "0"
    check("MUSICPDF_PDF_FOUND=0: none given", pdfread.found(book, 0) is None)

# a head LilyPond sets twice for two voices is read once; a chord's second, a step off, is kept
head = (100.0, 100.0, 113.0, 111.0, 0xE0A4, 1.0)
twins = pdfread._one_of_twins([head, tuple(head), (100.0, 105.0, 113.0, 116.0, 0xE0A4, 1.0),
                               (100.0, 100.0, 113.0, 111.0, 0xE0A3, 1.0)], 10.0)
check("a head set twice read once, a step away and another shape kept", len(twins) == 3)

# a repeat's two dots, one space apart beside a barline, are a repeat's; a dotted note's kept
class _S: pass
sh = _S(); sh.space = 10.0; sh.barlines = [(200.0, 100.0, 140.0, 1.0)]; sh.staves = []; sh.other = []
got = pdfread._repeat_dots(sh, [(206.0, 113.0, 210.0, 117.0, 0xE1E7, 1.0), (206.0, 123.0, 210.0, 127.0, 0xE1E7, 1.0),
                                (120.0, 113.0, 124.0, 117.0, 0xE1E7, 1.0)])
check("a repeat's dots read as such, a note's dot kept", [g[4] for g in got] == [0xE043, 0xE043, 0xE1E7])
# a brace drawn as a path: a tall thin shape left of two staves
sh.staves = [(50.0, 900.0, (100.0, 110.0, 120.0, 130.0, 140.0)), (50.0, 900.0, (200.0, 210.0, 220.0, 230.0, 240.0))]
sh.other = [(30.0, 95.0, 42.0, 245.0)]
check("a brace drawn as a path read as a brace", [g[4] for g in pdfread._drawn_braces(sh, [])] == [0xE000])

# a tempo mark's note, set in the music font before its "=", is no note
import pdftext
chars = [(706.0, 337.0, 732.0, 351.0, "=", 0, True, -1, False)]
music = [(670.0, 290.0, 688.0, 352.0, 0xE240), (644.0, 335.0, 671.0, 357.0, 0xE0A4), (644.0, 600.0, 671.0, 622.0, 0xE0A4)]
check("a tempo mark's note and flag dropped, a note of the music kept", pdftext._tempo_notes(music, chars) == music[2:])

sys.exit(1 if failed else 0)
