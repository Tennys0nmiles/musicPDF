"""Check pdfshapes.py on a PDF drawn here: a staff, a stem drawn twice as LilyPond draws it (a
filled box and its stroked outline), a beam, a ledger line, a barline and a tie; then whether
a curve is a tie or a slur by the heads at its tips, the beams a stem takes, and a tie set
and taken off a note.

    .venv/bin/python tests/pdfshapes.py          (Windows: .venv\\Scripts\\python.exe tests\\pdfshapes.py)
"""
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pdfshapes  # noqa: E402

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

    def path(points, close=False, fill=False, stroke=0.0, curve=None):
        p = raw.FPDFPageObj_CreateNewPath(*points[0])
        for x, y in points[1:]:
            raw.FPDFPath_LineTo(p, x, y)
        if curve:
            for c1, c2, end in curve:
                raw.FPDFPath_BezierTo(p, *c1, *c2, *end)
        if close:
            raw.FPDFPath_Close(p)
        if stroke:
            raw.FPDFPageObj_SetStrokeWidth(p, stroke)
        raw.FPDFPath_SetDrawMode(p, raw.FPDF_FILLMODE_WINDING if fill else raw.FPDF_FILLMODE_NONE, bool(stroke))
        raw.FPDFPage_InsertObject(page.raw, p)

    for k in range(5):   # staff lines, stroked
        path([(72, 700 - 5 * k), (520, 700 - 5 * k)], stroke=0.4)
    path([(150, 680), (150.6, 680), (150.6, 698), (150, 698)], close=True, fill=True)   # a stem: a box,
    path([(150, 680), (150.6, 680), (150.6, 698), (150, 698)], close=True, stroke=0.3)  # and its outline
    path([(150, 698), (200, 702), (200, 704.5), (150, 700.5)], close=True, fill=True)   # a beam
    path([(300, 698.75), (350, 698.75), (350, 701.25), (300, 701.25)], close=True, fill=True)  # a level beam, on the top line
    path([(330, 694.75), (334, 694.75), (334, 697.25), (330, 697.25)], close=True, fill=True)  # a level stub under it
    path([(420, 688), (470, 688), (470, 692), (420, 692)], close=True, fill=True)       # a bar's rest bar: too thick
    path([(296, 665), (306, 665)], stroke=0.6)                                          # a ledger line
    path([(400, 680), (400, 700)], stroke=0.8)                                          # a barline
    path([(90, 650), (130, 647.5)], stroke=0.3)                                         # a hairpin's two lines,
    path([(90, 650), (130, 652.5)], stroke=0.3)                                         # slanting half a space
    path([(250, 701.2), (250, 680)], stroke=0.6)        # a stem down from a head over the staff, to its bottom line
    path([(230, 676)], fill=True, curve=[((240, 672), (260, 672), (270, 676)),          # a tie: two curves
                                         ((260, 673.5), (240, 673.5), (230, 676))])
    raw.FPDFPage_GenerateContent(page.raw)
    doc.save(str(pdf))
    doc.close()


with tempfile.TemporaryDirectory() as tmp:
    pdf = Path(tmp) / "shapes.pdf"
    draw(pdf)
    k = 300 / 72
    over = (250 * k, (842 - 704) * k, 255.5 * k, (842 - 701) * k, 0xE0A4)   # (the head that stem is down from)
    pages = pdfshapes.read(pdf, 300, {0: [over]})   # (the reader's resolution: points times 300/72, y down from 842)
    s = pages.get(0)
    check("a staff of five lines found", s is not None and len(s.staves) == 1 and abs(s.space - 5 * k) < 0.5)
    if s is not None:
        check("staff lines", len(s.staff_lines) == 5)
        check("the stem drawn twice is one stem", len(s.stems) == 2 and abs(s.stems[0][0] - 150.3 * k) < 2)
        check("a stem as long as the staff is high, a head at its end, is a stem (MUSICPDF_STEM_HEADS)",
              len(s.stems) == 2 and abs(s.stems[1][0] - 250 * k) < 2 and not any(abs(b[0] - 250 * k) < 2 for b in s.barlines))
        bare = pdfshapes.read(pdf, 300).get(0)
        check("without the heads it passes for a barline", bare is not None and any(abs(b[0] - 250 * k) < 2 for b in bare.barlines))
        slanted = [b for b in s.beams if b[1] != b[3]]
        level = sorted(b for b in s.beams if b[1] == b[3])
        check("the beam, slanting up to the right",
              len(slanted) == 1 and slanted[0][0] < 151 * k and slanted[0][2] > 199 * k and slanted[0][3] < slanted[0][1])
        check("a level beam lying on a staff line, and its short stub, are beams (MUSICPDF_FLAT_BEAMS)",
              len(level) == 2 and abs(level[0][0] - 300 * k) < 2 and abs(level[0][1] - (842 - 700) * k) < 2
              and abs(level[1][0] - 330 * k) < 2 and level[1][2] - level[1][0] < 5 * k)
        check("a bar's thick rest bar is no beam", not any(abs(b[0] - 420 * k) < 2 for b in s.beams))
        check("a hairpin's lines are no beams (MUSICPDF_PDF_HAIRPINS)", not any(b[0] < 135 * k for b in s.beams))
        check("the staff lines are still five, the beam on one of them not counted",
              len(s.staff_lines) == 5)
        check("the ledger line under the staff", len(s.ledgers) == 1 and abs(s.ledgers[0][2] - (842 - 665) * k) < 2)
        check("the barline through the staff", len(s.barlines) == 1 and abs(s.barlines[0][0] - 400 * k) < 2)
        check("the tie: its tips, bulging down", len(s.curves) == 1 and abs(s.curves[0][0] - 230 * k) < 2
              and abs(s.curves[0][2] - 270 * k) < 2 and s.curves[0][4] > 0)

# tie or slur, by the heads at the tips (pixels, y down; staff space 20)
sh = pdfshapes.Shapes(space=20.0, staves=[(0, 2000, (100, 120, 140, 160, 180))])
head = lambda x, y: (x, y - 9, x + 25, y + 9, 0xE0A4)   # noqa: E731
a, b = head(100, 150), head(300, 150)
check("a flat curve beside two heads of one pitch is a tie",
      pdfshapes.tie_or_slur(sh, [a, b], (130, 163, 295, 163, 10))[0] == "tie")
check("a curve a space and a half over them is a slur",
      pdfshapes.tie_or_slur(sh, [a, b], (112, 120, 312, 120, -25))[0] == "slur")
check("a note of another pitch between: not a tie",
      pdfshapes.tie_or_slur(sh, [a, head(200, 140), b], (130, 163, 295, 163, 10))[0] != "tie")
check("heads of two pitches: a slur",
      pdfshapes.tie_or_slur(sh, [a, head(300, 130)], (130, 163, 295, 143, 10))[0] == "slur")

# beams on a stem: a sixteenth's two beams (one drawn twice, filled and stroked), a grace's
# small head, and a stem pointing down from its head
st = pdfshapes.Shapes(space=20.0, staves=[(0, 2000, (100, 120, 140, 160, 180))],
                      stems=[(125, 80, 150, 2), (325, 150, 220, 2)],
                      beams=[(120, 82, 400, 82, 10), (120, 83, 400, 83, 10), (120, 97, 400, 97, 10),
                             (320, 215, 500, 215, 10)])
got = pdfshapes.stem_beams(st, [head(100, 150), head(325, 150), (100, 100, 115, 110, 0xE0A4)])
check("two beam levels on the stem (one beam drawn twice counted once), its head at the foot",
      len(got) == 2 and got[0][2] == 2 and got[0][1] == [head(100, 150)] and got[0][3] == "up")
check("a stem pointing down, one beam", got[1][2] == 1 and got[1][3] == "down")

# beam groups: three stems one beam joins, a stem it passes over (its free end far from the
# beam) and a stem on a beam of its own: one group of three, the others in none
grp = pdfshapes.Shapes(space=20.0, staves=st.staves,
                       stems=[(100, 80, 150, 2), (160, 80, 150, 2), (220, 80, 150, 2), (190, 130, 200, 2),
                              (400, 80, 150, 2)],
                       beams=[(100, 82, 220, 82, 10), (395, 82, 420, 82, 10)])
hs = [head(100, 150), head(160, 150), head(220, 150), head(190, 205), head(400, 150)]
got = pdfshapes.stem_beams(grp, hs)
groups = pdfshapes.beam_groups(grp, got)
check("one beam's stems a group, left to right; a stem under it but not on it, and a lone beamed stem, in none",
      [[got[i][0][0] for i in g] for g in groups] == [[100, 160, 220]])

note = ET.fromstring("<note><pitch><step>E</step><octave>3</octave></pitch><duration>2</duration>"
                     "<voice>1</voice><type>half</type></note>")
pdfshapes._tie(note, "start", True)
kids = [c.tag for c in note]
check("a tie set after the duration, and its notation",
      kids.index("tie") == kids.index("duration") + 1 and note.find("notations/tied").get("type") == "start")
pdfshapes._tie(note, "start", False)
check("and taken off again", note.find("tie") is None and note.find("notations") is None)

sys.exit(1 if failed else 0)
