"""A born-digital page given to the re-reader (rebar.py) the way the trained detector gives a
scan: detector.Found, but exact, from what the PDF itself sets and draws.

    found = pdfread.found(book, i)    # page i (0-based), or None: not a born-digital page
    found.exact                       # True: nothing in it is a guess

A notation program sets the signs (noteheads, clefs, accidentals, rests, flags, dots) in a
music font: pdftext.PdfText.music has them, each where it stands; they go in as they are,
sure (score 1.0). The rest it draws as vector paths (pdfshapes.py classes them): staff lines,
ledger lines, stems, barlines, beams, ties and slurs. These are drawn here into the masks the
detector would give, on the grid the detector uses (twelve pixels a staff space, every second
pixel a cell), each stroke one or two cells wide: a stem from its heads to its free end, one
stroke a beam (the re-reader counts the beams a stem's free end crosses), a curve along its
bow. Nothing is guessed from pixels, so a stroke the PDF draws is in the mask and nothing else
is: no stem missed beside a head, no beam merged with the next.

MUSICPDF_PDF_FOUND=0 makes found() give None (the hook in signs.py then does what it did before).
"""
import math
import os

import numpy as np

import detector

# SMuFL's below-the-note articulations and fermata as the above ones: the detector has one
# class for each (detector.json), and the code that reads its signs counts those
# (signs.made_up_marks: a MuseScore staccato under a note is E4A3, which it never counted)
AS_DETECTOR = {0xE4A1: 0xE4A0, 0xE4A3: 0xE4A2, 0xE4A5: 0xE4A4, 0xE4A7: 0xE4A6, 0xE4AD: 0xE4AC, 0xE4C1: 0xE4C0}
DETECTOR_CODES = os.environ.get("MUSICPDF_PDF_DETECTOR_CODES", "1") != "0"

SP = 12        # (the detector's pixels a staff space, and its stride: detector.json)
STRIDE = 2


THREES = os.environ.get("MUSICPDF_PDF_THREES", "1") != "0"
EXACT = os.environ.get("MUSICPDF_PDF_EXACT", "1") != "0"   # (0: read as a detector's signs are, every guess open)
# LilyPond sets a head two voices share twice, one on the other (a dot too): on the page, and
# to the detector, one head with two stems. Read as two, a chord's head, the voices were not
# parted. Our own reader with no Audiveris: +54 bars on the born-digital sets (Rimsky-Korsakov
# 32 -> 82). The shipped path, which starts from Audiveris's notes: Mutopia 426 -> 424, so
# off there for now (our own reader, reader/page.py, sets it while it reads). MUSICPDF_PDF_ONE_OF_TWINS=1/0 overrides.
ONE_OF_TWINS = os.environ.get("MUSICPDF_PDF_ONE_OF_TWINS", "0") == "1"


# A brace older LilyPond draws as a path, not a glyph (Minuit): a tall thin shape at the line's
# left spanning two staves or more is one. MUSICPDF_PDF_DRAWN_BRACES
DRAWN_BRACES = os.environ.get("MUSICPDF_PDF_DRAWN_BRACES", "1") != "0"
# A repeat sign's two dots are the font's dot, the one a dotted note has: a pair one space
# apart beside a barline is a repeat's (the detector's repeatDot), not two notes' dots.
# MUSICPDF_PDF_REPEAT_DOTS
REPEAT_DOTS = os.environ.get("MUSICPDF_PDF_REPEAT_DOTS", "1") != "0"
BRACE, DOT, REPEAT_DOT = 0xE000, 0xE1E7, 0xE043


def _drawn_braces(shapes, signs: list[tuple]) -> list[tuple]:
    sp = shapes.space
    out = []
    for x0, y0, x1, y1 in (o[:4] for o in shapes.other):
        if y1 - y0 < 6 * sp or x1 - x0 > 2 * sp:
            continue
        spanned = [st for st in shapes.staves if st[2][0] >= y0 - sp and st[2][-1] <= y1 + sp and -0.5 * sp <= st[0] - x1 <= 3 * sp]
        if len(spanned) < 2 or any(g[4] == BRACE and g[0] < x1 + sp and g[2] > x0 - sp and g[1] < y1 and g[3] > y0 for g in signs):
            continue
        out.append((x0, y0, x1, y1, BRACE, 1.0))
    return out


def _repeat_dots(shapes, signs: list[tuple]) -> list[tuple]:
    dots = [g for g in signs if g[4] == DOT]
    pair = set()
    for a in dots:
        ax, ay = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
        # (the staff's own space: a solo line over a piano is set smaller)
        sp = next(((ys[4] - ys[0]) / 4 for x0, x1, ys in shapes.staves if ys[0] <= ay <= ys[4] and x0 - 10 <= ax <= x1 + 10), shapes.space)
        for b in dots:
            bx, by = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if b is a or abs(ax - bx) > 0.3 * sp or not 0.8 * sp <= by - ay <= 1.2 * sp:
                continue
            if any(abs(x - ax) < 1.5 * sp and top <= ay and by <= bottom for x, top, bottom, _ in shapes.barlines):
                pair |= {id(a), id(b)}
    return [(*g[:4], REPEAT_DOT, g[5]) if id(g) in pair else g for g in signs]


def _one_of_twins(signs: list[tuple], space: float) -> list[tuple]:
    """The signs, a sign set again over one of its own code (centres within 0.15 space) left out."""
    out, seen = [], {}
    tol = 0.15 * space
    for g in signs:
        cx, cy = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        key = (g[4], round(cx / tol), round(cy / tol))
        near = [seen.get((g[4], key[1] + a, key[2] + b)) for a in (-1, 0, 1) for b in (-1, 0, 1)]
        if any(o is not None and abs(o[0] - cx) <= tol and abs(o[1] - cy) <= tol for o in near):
            continue
        seen[key] = (cx, cy)
        out.append(g)
    return out


def found(book, i: int):
    """Page i of a born-digital PDF as detector.Found (signs, masks, space, cell); None for a
    page the PDF does not set and draw itself (a scan, a photo) or when switched off."""
    if os.environ.get("MUSICPDF_PDF_FOUND", "1") == "0":
        return None
    text = getattr(book, "text", None)
    music = getattr(text, "music", None) or {}
    if getattr(text, "pdf", None) is None or not music.get(i):
        return None
    shapes = _shapes(book).get(i)
    if shapes is None or not shapes.space:
        return None
    h, w = _page_size(book, i, text)
    k = SP / shapes.space
    cell = k / STRIDE
    H, W = max(round(h * k), 32), max(round(w * k), 32)
    size = ((H + STRIDE - 1) // STRIDE, (W + STRIDE - 1) // STRIDE)
    masks = {name: np.zeros(size, bool) for name in ("staffLine", "ledgerLine", "stem", "barline", "beam", "slurTie")}
    for x0, x1, y, _ in shapes.staff_lines:
        _line(masks["staffLine"], x0, y, x1, y, cell, 1)
    for x0, x1, y, _ in shapes.ledgers:
        _line(masks["ledgerLine"], x0, y, x1, y, cell, 1)
    for x, top, bottom, _ in shapes.stems:
        _line(masks["stem"], x, top, x, bottom, cell, 1)
    for x, top, bottom, _ in shapes.barlines:
        _line(masks["barline"], x, top, x, bottom, cell, 1)
    for x0, y0, x1, y1, _ in shapes.beams:
        _line(masks["beam"], x0, y0, x1, y1, cell, 2)
    for x0, y0, x1, y1, bulge in shapes.curves:
        _curve(masks["slurTie"], x0, y0, x1, y1, bulge, cell)
    signs = [(*g[:4], AS_DETECTOR.get(g[4], g[4]) if DETECTOR_CODES else g[4], 1.0) for g in music[i]]
    if ONE_OF_TWINS:
        signs = _one_of_twins(signs, shapes.space)
    if DRAWN_BRACES:
        signs += _drawn_braces(shapes, signs)
    if REPEAT_DOTS:
        signs = _repeat_dots(shapes, signs)
    found = detector.Found(signs=signs, space=shapes.space, masks=masks, cell=cell)
    found.exact = EXACT   # (every sign and stroke as printed: the re-reader need not guess at faint or half-seen ones)
    if THREES:
        # (a triplet's 3 a PDF sets in text, not in the music font, as the detector would see
        # it: whoever reads the page gets it with the signs)
        import signs as _signs
        found.signs += _signs._tuplet_threes(book, i)
    return found


def _shapes(book) -> dict:
    """pdfshapes.read for the book's PDF, once a book (it reads every page)."""
    got = getattr(book, "_pdf_shapes", None)
    if got is None:
        import pdfshapes
        text = book.text
        got = pdfshapes.read(text.pdf, text.dpi, text.music)
        book._pdf_shapes = got
    return got


def _page_size(book, i: int, text) -> tuple[int, int]:
    """The page image's height and width in pixels: the one the reader read, else the PDF's
    page at the text's resolution."""
    pages = getattr(book, "pages", None) or []
    if i < len(pages) and pages[i] is not None:
        return pages[i].shape[:2]
    import pypdfium2
    doc = pypdfium2.PdfDocument(str(text.pdf))
    try:
        pw, ph = doc[i].get_size()
    finally:
        doc.close()
    return round(ph * text.dpi / 72), round(pw * text.dpi / 72)


def _line(mask: np.ndarray, x0: float, y0: float, x1: float, y1: float, cell: float, width: int):
    """A straight stroke from page pixel (x0, y0) to (x1, y1), `width` cells across, drawn so
    its cells touch side to side (ndimage.label's default neighbours keep it one stroke)."""
    H, W = mask.shape
    c0, r0, c1, r1 = x0 * cell, y0 * cell, x1 * cell, y1 * cell
    n = max(int(math.ceil(max(abs(c1 - c0), abs(r1 - r0)) * 2)), 1)
    prev = None
    for j in range(n + 1):
        u = j / n
        r, c = int(r0 + (r1 - r0) * u), int(c0 + (c1 - c0) * u)
        cells = [(r, c)]
        if prev is not None and prev[0] != r and prev[1] != c:
            cells.append((prev[0], c))   # (a step on the diagonal: fill its corner)
        for rr, cc in cells:
            if abs(c1 - c0) >= abs(r1 - r0):
                lo, hi = rr - (width - 1) // 2, rr + width // 2   # (across a flat stroke: rows)
                if 0 <= cc < W:
                    mask[max(lo, 0):min(hi + 1, H), cc] = True
            else:
                lo, hi = cc - (width - 1) // 2, cc + width // 2   # (across an upright one: columns)
                if 0 <= rr < H:
                    mask[rr, max(lo, 0):min(hi + 1, W)] = True
        prev = (r, c)


def _curve(mask: np.ndarray, x0: float, y0: float, x1: float, y1: float, bulge: float, cell: float):
    """A tie or slur: from tip to tip through the point `bulge` off the middle of the line
    between them (up where negative), as a parabola in eight straight pieces."""
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2 + bulge
    cx, cy = 2 * mx - (x0 + x1) / 2, 2 * my - (y0 + y1) / 2   # (the control point the curve's middle reaches half way to)
    pts = []
    for j in range(9):
        u = j / 8
        pts.append(((1 - u) ** 2 * x0 + 2 * u * (1 - u) * cx + u * u * x1,
                    (1 - u) ** 2 * y0 + 2 * u * (1 - u) * cy + u * u * y1))
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        _line(mask, ax, ay, bx, by, cell, 1)
