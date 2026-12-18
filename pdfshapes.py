"""What a born-digital PDF draws, as against what it sets in a font.

A notation program sets noteheads, clefs, accidentals, rests, flags and dots as characters of
a music font (pdftext.py reads those); the rest it draws as plain vector paths: staff lines,
ledger lines, stems, barlines, beams, ties and slurs. Their geometry is exact, where the music
reader guesses it from pixels: a beam's count settles a note's length, a curve's two ends
whether it ties a note over or phrases several. Each path is classed here by its shape alone,
in page pixels at the reader's resolution (the same place pdftext gives the signs, and the
reader its boxes).

Programs draw these differently: LilyPond fills a box and strokes it again with round joins
(its "blot"), so a stem or beam comes twice and is as wide as box and stroke together;
MuseScore strokes a single line. Both are reduced here to one shape each.
"""
import ctypes
import os
from dataclasses import dataclass, field
from pathlib import Path

FLAT_BEAMS = os.environ.get("MUSICPDF_FLAT_BEAMS", "1") != "0"   # (a level beam, drawn as a box, is a beam)
# A hairpin's line is a thin stroke, slanted: its box is as tall as its slope, half a space
# over a hairpin's length, and was read as a level beam (arioso: every hairpin two beams).
# MUSICPDF_PDF_HAIRPINS
HAIRPINS = os.environ.get("MUSICPDF_PDF_HAIRPINS", "1") != "0"
STEM_HEADS = os.environ.get("MUSICPDF_STEM_HEADS", "1") != "0"   # (a stem as long as a staff is high is no barline)
WHOLE_BEAMS = os.environ.get("MUSICPDF_PDF_WHOLE_BEAMS", "1") != "0"   # (fix_beams changes a beam group whole or not at all)


@dataclass
class Shapes:
    """One page's drawn shapes, in page pixels (y down)."""
    space: float = 0.0                                   # staff space: the staff lines' spacing
    staves: list[tuple] = field(default_factory=list)    # (x0, x1, (y of its five lines, top first))
    staff_lines: list[tuple] = field(default_factory=list)  # (x0, x1, y, thickness)
    ledgers: list[tuple] = field(default_factory=list)   # (x0, x1, y, thickness)
    stems: list[tuple] = field(default_factory=list)     # (x, top, bottom, thickness)
    barlines: list[tuple] = field(default_factory=list)  # (x, top, bottom, thickness)
    beams: list[tuple] = field(default_factory=list)     # (x0, y0, x1, y1, thickness): the middle of each end
    curves: list[tuple] = field(default_factory=list)    # (x0, y0, x1, y1, bulge): its two tips, and how far
                                                         # its middle stands off the line between them
                                                         # (negative: above, as y runs down)
    other: list[tuple] = field(default_factory=list)     # (x0, y0, x1, y1) of what is none of these


def read(pdf: Path, dpi: int, music: dict | None = None) -> dict[int, Shapes]:
    """The drawn shapes of each page with music on it (a page that is a picture, a scan, has
    none of its own: left out, as pdftext leaves its text). music: pdftext's signs of each page
    (PdfText.music), where known: a notehead at one end tells a stem from a barline."""
    import pypdfium2
    import pypdfium2.raw as raw
    k = dpi / 72
    out: dict[int, Shapes] = {}
    doc = pypdfium2.PdfDocument(str(pdf))
    try:
        for i, page in enumerate(doc):
            if page.get_rotation():
                continue
            left, bottom, right, top = page.get_cropbox()
            area = max((right - left) * (top - bottom), 1.0)
            pictures = 0.0
            for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
                a, b, c, d = obj.get_bounds()
                pictures += max(c - a, 0) * max(d - b, 0)
            if pictures > 0.5 * area:
                continue
            paths: list = []
            n = raw.FPDFPage_CountObjects(page.raw)
            _walk([raw.FPDFPage_GetObject(page.raw, j) for j in range(n)], (1, 0, 0, 1, -left, -top), paths, raw)
            # (PDF space runs up from the page's foot: flip it, and scale points to pixels)
            paths = [(kind, [(x * k, -y * k) for x, y in pts], width * k, closed, filled, stroked)
                     for kind, pts, width, closed, filled, stroked in paths]
            shapes = _classify(paths, [g for g in (music or {}).get(i, []) if 0xE0A0 <= g[4] <= 0xE0A4])
            if shapes.staves:
                out[i] = shapes
    finally:
        doc.close()
    return out


def _walk(objs, M, out: list, raw):
    """Every path, in forms too, with its points in page space: (kind, points, stroke width,
    closed, filled, stroked); kind "curve" when any part of it is a Bézier."""
    for o in objs:
        t = raw.FPDFPageObj_GetType(o)
        if t == raw.FPDF_PAGEOBJ_FORM:
            n = raw.FPDFFormObj_CountObjects(o)
            _walk([raw.FPDFFormObj_GetObject(o, j) for j in range(n)], _mul(_matrix(o, raw), M), out, raw)
        elif t == raw.FPDF_PAGEOBJ_PATH:
            m = _mul(_matrix(o, raw), M)
            pts, curve, closed = [], False, False
            segs = raw.FPDFPath_CountSegments(o)
            ctrl = []
            for j in range(segs):
                s = raw.FPDFPath_GetPathSegment(o, j)
                x, y = ctypes.c_float(), ctypes.c_float()
                raw.FPDFPathSegment_GetPoint(s, x, y)
                p = _apply(m, x.value, y.value)
                kind = raw.FPDFPathSegment_GetType(s)
                if kind == raw.FPDF_SEGMENT_BEZIERTO:
                    curve = True
                    ctrl.append(p)
                    if len(ctrl) == 3:   # (two control points, then the end: sample the curve itself)
                        p0 = pts[-1] if pts else p
                        for u in (0.25, 0.5, 0.75):
                            pts.append(_bezier(p0, *ctrl, u))
                        pts.append(ctrl[2])
                        ctrl = []
                else:
                    pts.append(p)
                if raw.FPDFPathSegment_GetClose(s):
                    closed = True
            if not pts:
                continue
            mode, stroke = ctypes.c_int(), ctypes.c_int()
            raw.FPDFPath_GetDrawMode(o, mode, stroke)
            if not mode.value and not stroke.value:
                continue   # (a clipping path: drawn nowhere)
            w = ctypes.c_float()
            raw.FPDFPageObj_GetStrokeWidth(o, w)
            scale = abs(m[0] * m[3] - m[1] * m[2]) ** 0.5
            if len(pts) > 2 and abs(pts[0][0] - pts[-1][0]) < 1e-3 and abs(pts[0][1] - pts[-1][1]) < 1e-3:
                closed = True
            out.append(("curve" if curve else "line", pts, w.value * scale if stroke.value else 0.0,
                        closed, bool(mode.value), bool(stroke.value)))


def _matrix(o, raw) -> tuple:
    m = raw.FS_MATRIX()
    raw.FPDFPageObj_GetMatrix(o, m)
    return (m.a, m.b, m.c, m.d, m.e, m.f)


def _mul(m: tuple, n: tuple) -> tuple:
    """m, then n."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


def _apply(m: tuple, x: float, y: float) -> tuple[float, float]:
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def _bezier(p0, c1, c2, p3, u: float) -> tuple[float, float]:
    v = 1 - u
    return tuple(v ** 3 * p0[j] + 3 * v * v * u * c1[j] + 3 * v * u * u * c2[j] + u ** 3 * p3[j] for j in (0, 1))


def _classify(paths: list, heads: list | None = None) -> Shapes:
    out = Shapes()
    lines, quads, curves = [], [], []
    for kind, pts, w, closed, filled, stroked in paths:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        if kind == "curve":
            curves.append((pts, w))
            continue
        corners = _corners(pts)
        if len(corners) == 2:
            # a stroked line (or a box of no height, stroked): as thick as its stroke
            (ax, ay), (bx, by) = corners
            lines.append((min(ax, bx) - (w / 2 if ay == by else 0), min(ay, by) - (w / 2 if ax == bx else 0),
                          max(ax, bx) + (w / 2 if ay == by else 0), max(ay, by) + (w / 2 if ax == bx else 0),
                          ax, ay, bx, by, w))
        elif len(corners) == 4 and closed:
            quads.append((corners, w))
        else:
            out.other.append((x0 - w / 2, y0 - w / 2, x1 + w / 2, y1 + w / 2))
    # Boxes and parallelograms: an upright box is a line too (a stem, a barline, a staff or
    # ledger line drawn as a filled box); one with two upright sides, slanted, is a beam.
    for corners, w in quads:
        xs, ys = sorted(c[0] for c in corners), sorted(c[1] for c in corners)
        upright = abs(xs[0] - xs[1]) < 0.3 and abs(xs[2] - xs[3]) < 0.3
        flat = abs(ys[0] - ys[1]) < 0.3 and abs(ys[2] - ys[3]) < 0.3
        if upright and flat:
            # (an axis-aligned box: as thick as box and stroke)
            x0, x1, y0, y1 = xs[0] - w / 2, xs[3] + w / 2, ys[0] - w / 2, ys[3] + w / 2
            lines.append((x0, y0, x1, y1, None, None, None, None, None))
        elif upright:
            lf = sorted(c[1] for c in corners if abs(c[0] - xs[0]) < 0.3)
            rt = sorted(c[1] for c in corners if abs(c[0] - xs[3]) < 0.3)
            if len(lf) == 2 and len(rt) == 2:
                out.beams.append((xs[0] - w / 2, (lf[0] + lf[1]) / 2, xs[3] + w / 2, (rt[0] + rt[1]) / 2,
                                  (lf[1] - lf[0] + rt[1] - rt[0]) / 2 + w))
            else:
                out.other.append((xs[0], ys[0], xs[3], ys[3]))
        else:
            out.other.append((xs[0], ys[0], xs[3], ys[3]))
    horiz = [ln for ln in lines if ln[3] - ln[1] < 0.25 * (ln[2] - ln[0])]
    vert = [ln for ln in lines if ln[2] - ln[0] < 0.25 * (ln[3] - ln[1])]
    out.staves = _staves(horiz)
    if FLAT_BEAMS:
        # (a level beam's short stub, a sixteenth's beside an eighth, is a box less than four
        # times as long as it is thick: a filled box, wider than tall)
        horiz += [ln for ln in lines if ln[4] is None and 0.25 * (ln[2] - ln[0]) <= ln[3] - ln[1] < ln[2] - ln[0]]
    if not out.staves:
        return out
    sp = out.space = sorted(ys[k + 1] - ys[k] for _, _, ys in out.staves for k in range(4))[2 * len(out.staves)]
    on_staff = {round(y, 1) for _, _, ys in out.staves for y in ys}
    for ln in horiz:
        x0, y0, x1, y1 = ln[:4]
        y, th = (y0 + y1) / 2, y1 - y0
        slant = HAIRPINS and ln[4] is not None and abs(ln[5] - ln[7]) > 0.3
        if FLAT_BEAMS and not slant and 0.35 * sp <= th <= 0.62 * sp and x1 - x0 >= 0.5 * sp:
            # a level beam: a box, as a slanted one is a parallelogram (MuseScore draws the
            # beams of repeated chords level; half a space thick, as against a line's tenth, and one
            # may lie along a staff line)
            out.beams.append((x0, y, x1, y, th))
        elif th > 0.4 * sp:
            out.other.append(ln[:4])
        elif any(abs(y - s) < 0.6 for s in on_staff) and x1 - x0 > 3 * sp:
            out.staff_lines.append((x0, x1, y, th))
        elif 1.0 * sp <= x1 - x0 <= 4 * sp and _ledger_place(out.staves, (x0 + x1) / 2, y, sp):
            out.ledgers.append((x0, x1, y, th))
        else:
            out.other.append(ln[:4])
    # (a staff's outer lines: a barline runs from one to another, through a staff or, between
    # a piano's two staves, from the upper's foot to the lower's head)
    outer = [(x0, x1, y) for x0, x1, ys in out.staves for y in (ys[0], ys[4])]
    for ln in _merge_verticals(vert):
        x0, y0, x1, y1 = ln
        x, th = (x0 + x1) / 2, x1 - x0
        top_line = any(sx0 - sp <= x <= sx1 + sp and abs(y0 - t) < 0.35 * sp for sx0, sx1, t in outer)
        foot_line = any(sx0 - sp <= x <= sx1 + sp and abs(y1 - b) < 0.35 * sp for sx0, sx1, b in outer)
        if top_line and foot_line and y1 - y0 > 2 * sp and th < 0.9 * sp and not (STEM_HEADS and _headed(x, y0, y1, heads, sp)):
            out.barlines.append((x, y0, y1, th))
        elif th <= 0.3 * sp and y1 - y0 >= 1.5 * sp:
            out.stems.append((x, y0, y1, th))
        else:
            out.other.append(ln)
    out.beams = _dedupe(out.beams, 1.0)
    for pts, w in curves:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        if max(xs) - min(xs) < 0.8 * sp or max(ys) - min(ys) > 2 * (max(xs) - min(xs)):
            out.other.append((min(xs), min(ys), max(xs), max(ys)))   # (a brace, a bracket's hook)
            continue
        a, b = min(pts), max(pts)
        dx = b[0] - a[0]
        off = [p[1] - (a[1] + (b[1] - a[1]) * (p[0] - a[0]) / dx) for p in pts]
        bulge = max(off, key=abs)
        out.curves.append((a[0], a[1], b[0], b[1], bulge + (w / 2 if bulge > 0 else -w / 2)))
    out.curves = _dedupe(out.curves, 0.25 * sp)
    out.beams = sorted(out.beams)
    out.stems.sort()
    out.barlines.sort()
    out.curves.sort()
    return out


def _headed(x: float, y0: float, y1: float, heads: list | None, sp: float) -> bool:
    """A notehead at one end of an upright line, a side of it on the line: the line is that
    note's stem, however exactly it spans a staff (a stem down from a head over the top line
    ends on the bottom one; LilyPond's barlines overrun the outer lines as much). No engraver
    sets a head against a barline."""
    return any(min(abs(h[0] - x), abs(h[2] - x)) < 0.15 * sp
               and min(abs((h[1] + h[3]) / 2 - y0), abs((h[1] + h[3]) / 2 - y1)) < 0.6 * sp for h in heads or ())


def _corners(pts: list) -> list[tuple]:
    """A polygon's distinct corners (its closing point and points along a side left out)."""
    out = []
    for p in pts:
        if not out or abs(p[0] - out[-1][0]) > 1e-3 or abs(p[1] - out[-1][1]) > 1e-3:
            out.append(p)
    if len(out) > 1 and abs(out[0][0] - out[-1][0]) < 1e-3 and abs(out[0][1] - out[-1][1]) < 1e-3:
        out.pop()
    return out


def _staves(horiz: list) -> list[tuple]:
    """Five long lines, evenly spaced, one under another: a staff. A program that draws each
    bar's stretch of staff on its own (MuseScore, some) gives several pieces: one staff."""
    long_ = sorted(((ln[1] + ln[3]) / 2, ln[0], ln[2]) for ln in horiz
                   if ln[2] - ln[0] > 40 and ln[3] - ln[1] < 8)
    used, pieces = set(), []
    for i, (y, x0, x1) in enumerate(long_):
        if i in used:
            continue
        group = [i]
        for j in range(i + 1, len(long_)):
            if j in used:
                continue
            yj, a, b = long_[j]
            last = long_[group[-1]][0]
            if yj - last > 60:
                break
            if abs(a - x0) > 6 or abs(b - x1) > 6:
                continue   # (a staff's lines start and end together: not a ledger line beside one)
            gap = yj - last
            if gap < 6:
                continue
            if len(group) >= 2 and abs(gap - (long_[group[1]][0] - long_[group[0]][0])) > 0.15 * gap + 0.5:
                continue
            group.append(j)
            if len(group) == 5:
                break
        if len(group) == 5:
            used.update(group)
            pieces.append((min(long_[g][1] for g in group), max(long_[g][2] for g in group),
                           tuple(long_[g][0] for g in group)))
    staves: list[tuple] = []
    for x0, x1, ys in sorted(pieces, key=lambda p: (p[2][0], p[0])):
        same = next((k for k, s in enumerate(staves) if all(abs(a - b) < 1 for a, b in zip(s[2], ys))
                     and x0 <= s[1] + 40), None)
        if same is None:
            staves.append((x0, x1, ys))
        else:
            s = staves[same]
            staves[same] = (min(s[0], x0), max(s[1], x1), s[2])
    return sorted(staves, key=lambda s: (s[2][0], s[0]))


def _ledger_place(staves: list, x: float, y: float, sp: float) -> bool:
    """Above or under a staff, by whole spaces from its outer line (where a ledger line goes)."""
    for x0, x1, ys in staves:
        if not x0 - sp <= x <= x1 + sp:
            continue
        for edge, sign in ((ys[0], -1), (ys[4], 1)):
            d = (y - edge) * sign
            if 0.5 * sp < d < 7.5 * sp and abs(d / sp - round(d / sp)) < 0.25:
                return True
    return False


def _merge_verticals(vert: list) -> list[tuple]:
    """One upright line for one drawn twice (LilyPond's box and its stroked outline)."""
    boxes = sorted((ln[0], ln[1], ln[2], ln[3]) for ln in vert)
    out: list[list] = []
    for b in boxes:
        hit = next((o for o in out if abs((o[0] + o[2]) / 2 - (b[0] + b[2]) / 2) < 0.8
                    and min(o[3], b[3]) - max(o[1], b[1]) > 0.8 * min(o[3] - o[1], b[3] - b[1])), None)
        if hit is None:
            out.append(list(b))
        else:
            hit[0], hit[1], hit[2], hit[3] = min(hit[0], b[0]), min(hit[1], b[1]), max(hit[2], b[2]), max(hit[3], b[3])
    return [tuple(o) for o in out]


def _dedupe(items: list[tuple], tol: float) -> list[tuple]:
    """One shape for one drawn twice (filled, then stroked): ends within `tol`; the larger kept."""
    out: list[tuple] = []
    for it in sorted(items, key=lambda t: -abs(t[4])):
        if not any(all(abs(a - b) < tol for a, b in zip(it[:4], o[:4])) for o in out):
            out.append(it)
    return out


def tie_or_slur(shapes: Shapes, heads: list[tuple], c: tuple) -> tuple[str, tuple | None, tuple | None]:
    """What a curve is, by the printed heads at its tips: "tie" (two heads of one pitch, none of
    that pitch between, its tips beside or just over them, within a space, and flat: bulging a
    space at most), "tie-out" / "tie-in" (the half of one broken at a line's end, its other half
    on the next line), "slur" (its tips 1.3 spaces off or more, or bulging more than 1.1), or
    "unsure" between the two (a tied octave's lower tie, under a dot, stands off 1.16; a head
    between, which a chord's own may be). With the heads at its left and right tips (None where none).
    Measured on the Mutopia set: a slur's tips stand off its heads by more than a space, or it
    bulges more; LilyPond starts a tie under or over its head as often as beside it."""
    sp = shapes.space
    x0, y0, x1, y1, bulge = c

    def cands(tipx, tipy, left):
        out = []
        for h in heads:
            yc = (h[1] + h[3]) / 2
            gap = tipx - h[2] if left else h[0] - tipx
            if -0.9 * sp <= gap <= 1.25 * sp and abs(tipy - yc) <= 1.6 * sp:
                out.append((abs(tipy - yc) / sp, h))
        return out

    def staff(x, y):
        near = [(abs(y - (ys[0] + ys[4]) / 2), k) for k, (a, b, ys) in enumerate(shapes.staves) if a - 3 * sp <= x <= b + 3 * sp]
        return min(near)[1] if near and min(near)[0] < 8 * sp else None

    L, R = cands(x0, y0, True), cands(x1, y1, False)
    flat = abs(bulge) <= 1.0 * sp
    k0, k1 = staff(x0, y0), staff(x1, y1)
    pairs = [(dl + dr, max(dl, dr), hl, hr) for dl, hl in L for dr, hr in R
             if abs((hl[1] + hl[3]) / 2 - (hr[1] + hr[3]) / 2) < 0.25 * sp and hl[0] < hr[0]]
    if pairs:
        _, worst, hl, hr = min(pairs, key=lambda t: t[0])
        yl = (hl[1] + hl[3]) / 2
        # (a tie joins one note to the next: no head near its pitch between, of any pitch; a
        # slur over three notes, A-G-A, is no tie of the two A's)
        between = any(hl[2] < (h[0] + h[2]) / 2 < hr[0] and abs((h[1] + h[3]) / 2 - yl) < 1.0 * sp for h in heads)
        if k0 != k1 or worst > 1.3 or abs(bulge) > 1.1 * sp:
            return "slur", hl, hr
        return ("tie" if worst <= 1.05 and flat and not between else "unsure"), hl, hr
    if L and not R and k0 is not None and x1 > shapes.staves[k0][1] - 2.5 * sp:
        dl, hl = min(L, key=lambda t: t[0])
        if dl <= 1.05 and flat:
            return "tie-out", hl, None
    if R and not L and k1 is not None:
        dr, hr = min(R, key=lambda t: t[0])
        first = not any(h[2] < hr[0] and h[0] > shapes.staves[k1][0] + 2 * sp
                        and abs((h[1] + h[3]) / 2 - (hr[1] + hr[3]) / 2) < 4 * sp for h in heads if h is not hr)
        if dr <= 1.05 and flat and first and x0 < hr[0]:
            return "tie-in", None, hr
    return ("slur", min(L, key=lambda t: t[0])[1] if L else None, min(R, key=lambda t: t[0])[1] if R else None)


def fix_ties(score, book) -> set[tuple[int, int]]:
    """Ties as a born-digital PDF draws them: the reader takes a phrase slur from a note to one
    of the same pitch for a tie (the second note then never sounds: Tchaikovsky's January), and
    misses ties (the second sounds again). A curve the PDF draws between two heads of one pitch
    is a tie or a slur by its shape (tie_or_slur): a tie is set on the notes those heads are, a
    tie between notes the PDF joins only by a slur (and by no tie) is taken off; a curve between
    the two ("unsure") changes nothing. Returns the (part, measure) changed."""
    text = getattr(book, "text", None)
    pdf = getattr(text, "pdf", None)
    if pdf is None or not getattr(text, "music", None) or not getattr(text, "lily", False):
        # (LilyPond's ties only, so far: MuseScore draws its ties bulging as much as a slur,
        # 0.6 to 1.6 spaces, and these thresholds took off its OpenScore ties, 25 bars too
        # few ties to 45 against the scores' own MusicXML)
        return set()
    import signs
    pages = read(pdf, text.dpi, text.music)
    _, _, shape = signs._printed_notes(book, signs._music(book))
    where = {(sheet, round(h[0]), round(h[1])): key for key, hs in shape.items() for h, sheet, il in hs}
    notes: dict[tuple, list] = {}
    for pi, part in enumerate(score.findall("part")):
        for m, t, el in signs._walk(part):
            if el.tag == "note" and el.find("pitch") is not None and el.find("grace") is None:
                d = int(el.findtext("pitch/octave")) * 7 + signs.STEPS.index(el.findtext("pitch/step"))
                notes.setdefault((pi, int(el.findtext("staff") or 1), m, t, d), []).append(el)
    ties, slurs, outs, ins = set(), set(), [], []
    for page, s in pages.items():
        heads = [g for g in text.music.get(page, []) if 0xE0A0 <= g[4] <= 0xE0A4]
        for c in s.curves:
            kind, hl, hr = tie_or_slur(s, heads, c)
            kl = where.get((page + 1, round(hl[0]), round(hl[1]))) if hl else None
            kr = where.get((page + 1, round(hr[0]), round(hr[1]))) if hr else None
            if kind == "tie" and kl and kr:
                ties.add((kl, kr))
            elif kind == "slur" and kl and kr and kl[4] == kr[4]:
                slurs.add((kl, kr))
            elif kind == "tie-out" and kl:
                outs.append(kl)
            elif kind == "tie-in" and kr:
                ins.append(kr)
    for kl in outs:   # (a tie broken over the line's end: its other half opens the next bar)
        kr = next((k for k in ins if k[:2] == kl[:2] and k[4] == kl[4] and k[2] == kl[2] + 1), None)
        if kr:
            ties.add((kl, kr))
    changed = set()
    for kl, kr in ties:
        if notes.get(kl) and notes.get(kr):
            for n in notes[kl]:
                if _tie(n, "start", True):
                    changed.add((kl[0], kl[2]))
            for n in notes[kr]:
                if _tie(n, "stop", True):
                    changed.add((kr[0], kr[2]))
    held = {(kl[:3] + kl[4:], kr[:3] + kr[4:]) for kl, kr in ties}
    for kl, kr in slurs:
        if (kl[:3] + kl[4:], kr[:3] + kr[4:]) in held:
            continue   # (a slur over a tie: Chopin's chords)
        nl, nr = notes.get(kl, []), notes.get(kr, [])
        if nl and nr and all(_has(n, "start") for n in nl) and all(_has(n, "stop") for n in nr):
            for n in nl:
                _tie(n, "start", False)
            for n in nr:
                _tie(n, "stop", False)
            changed |= {(kl[0], kl[2]), (kr[0], kr[2])}
    return changed


def _has(note, kind: str) -> bool:
    return any(t.get("type") == kind for t in note.findall("tie"))


def _tie(note, kind: str, on: bool) -> bool:
    """Set (on) or take off a note's tie of this kind, and its notation; whether it changed."""
    import xml.etree.ElementTree as ET
    if _has(note, kind) == on:
        return False
    if on:
        kids = list(note)
        at = max((i for i, c in enumerate(kids) if c.tag in ("duration", "tie", "chord", "pitch", "rest", "grace", "cue")),
                 default=-1) + 1
        note.insert(at, ET.Element("tie", {"type": kind}))
        nots = note.find("notations")
        if nots is None:
            nots = ET.SubElement(note, "notations")
        ET.SubElement(nots, "tied", {"type": kind})
    else:
        for t in [t for t in note.findall("tie") if t.get("type") == kind]:
            note.remove(t)
        for nots in note.findall("notations"):
            for t in [t for t in nots.findall("tied") if t.get("type") == kind]:
                nots.remove(t)
            if not len(nots):
                note.remove(nots)
    return True


TYPE_OF_BEAMS = {1: "eighth", 2: "16th", 3: "32nd", 4: "64th"}


def stem_beams(shapes: Shapes, heads: list[tuple]) -> list[tuple[tuple, list[tuple], int, str]]:
    """Each beamed stem the PDF draws: (stem, the black heads at its foot or head, how many
    beams cross it, which way it points from them). A stem runs from its notes' heads out to the outermost beam, so every
    beam that is the stem's (a full beam, or a sixteenth's stub) crosses it within its length;
    a head is the stem's where its side touches the stem and its middle sits at the stem's
    head end (a chord stacks its heads up the stem from there)."""
    sp = shapes.space
    out = []
    for st in shapes.stems:
        x, top, bot, th = st
        tol = max(th, 0.15 * sp)
        ys = []
        for bx0, by0, bx1, by1, bth in shapes.beams:
            if bx0 - tol <= x <= bx1 + tol and bx1 - bx0 > 0.5 * sp:
                y = by0 + (by1 - by0) * (min(max(x, bx0), bx1) - bx0) / max(bx1 - bx0, 1e-6)
                if top - 0.6 * bth <= y <= bot + 0.6 * bth:
                    ys.append(y)
        # (beams a level apart, 0.75 space; one beam drawn twice, filled and stroked, is one)
        ys.sort()
        n = sum(1 for k, y in enumerate(ys) if k == 0 or y - ys[k - 1] > 0.35 * sp)
        if not n:
            continue
        mine = []
        for h in heads:
            if h[4] != 0xE0A4 or h[3] - h[1] < 0.7 * sp:
                continue   # (a black head, full size: only those take beams; a grace's is small)
            hx0, hy0, hx1, hy1 = h[:4]
            yc = (hy0 + hy1) / 2
            side = min(abs(hx1 - x), abs(hx0 - x))
            if side <= 0.35 * sp and top - 0.6 * sp <= yc <= bot + 0.6 * sp:
                mine.append(h)
        if mine:
            # (the heads sit at one end of the stem, the beams at the other)
            ys = [(h[1] + h[3]) / 2 for h in mine]
            end = bot if abs(max(ys) - bot) < abs(min(ys) - top) else top
            mine = [h for h in mine if abs((h[1] + h[3]) / 2 - end) <= abs((h[1] + h[3]) / 2 - (top + bot - end))]
            out.append((st, mine, n, "up" if end == bot else "down"))
    return out


def beam_groups(shapes: Shapes, stems: list[tuple]) -> list[list[int]]:
    """The stems (indices into `stems`, stem_beams' list) one beam joins, left to right: the
    stems any one beam stroke crosses belong together, and so do two groups a stroke links."""
    sp = shapes.space
    up = list(range(len(stems)))

    def root(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    for bx0, by0, bx1, by1, bth in shapes.beams:
        if bx1 - bx0 <= 0.5 * sp:
            continue
        on = []
        for i, (st, _, _, _) in enumerate(stems):
            x, top, bot, th = st
            tol = max(th, 0.15 * sp)
            if bx0 - tol <= x <= bx1 + tol:
                y = by0 + (by1 - by0) * (min(max(x, bx0), bx1) - bx0) / max(bx1 - bx0, 1e-6)
                if top - 0.6 * bth <= y <= bot + 0.6 * bth:
                    on.append(i)
        for i in on[1:]:
            up[root(i)] = root(on[0])
    groups: dict[int, list[int]] = {}
    for i in range(len(stems)):
        groups.setdefault(root(i), []).append(i)
    return [sorted(g, key=lambda i: stems[i][0][0]) for g in groups.values() if len(g) > 1]


def fix_beams(score, book) -> set[tuple[int, int]]:
    """Note lengths as a born-digital PDF's beams give them: the reader misses a beam (a
    sixteenth's short stub most of all: Mutopia's Prelude bar 4, a whole cello line in the
    arioso) or counts one too many, and the note comes out twice or half as long, the rest
    of its voice late or early. A black head on a stem that n beams cross is an eighth (n = 1),
    a sixteenth (2), a 32nd (3): a note read otherwise takes that length, its dots and tuplet
    kept, the rest of its voice moving with it and the other voices staying where they are.
    A staff's bar where a head under a beam has no note to match (the reader's notes run past
    the bar's end: Strauss's Cäcilie bar 30, ten unmarked triplet eighths read as quarters)
    keeps its lengths (MUSICPDF_PDF_WHOLE_BEAMS): changing some of a beam group's notes and not
    the others leaves the bar neither the reader's nor the print's, past the repairs after
    this one (which make the ten quarters triplet eighths together).
    Returns the (part, measure) changed."""
    text = getattr(book, "text", None)
    pdf = getattr(text, "pdf", None)
    if pdf is None or not getattr(text, "music", None):
        return set()
    import edit
    import signs
    pages = read(pdf, text.dpi, text.music)
    _, _, shape = signs._printed_notes(book, signs._music(book))
    where = {(sheet, round(h[0]), round(h[1])): key for key, hs in shape.items() for h, sheet, il in hs}
    notes: dict[tuple, list] = {}
    parts = score.findall("part")
    for pi, part in enumerate(parts):
        for m, t, el in signs._walk(part):
            if el.tag == "note" and el.find("pitch") is not None and el.find("grace") is None:
                d = int(el.findtext("pitch/octave")) * 7 + signs.STEPS.index(el.findtext("pitch/step"))
                notes.setdefault((pi, int(el.findtext("staff") or 1), m, t, d), []).append(el)
    want: dict[int, tuple] = {}    # id(note) -> (note, part, measure, type, staff)
    held: set[tuple] = set()       # (part, staff, measure) a beam group of which is not all found
    for page, s in pages.items():
        heads = [g for g in text.music.get(page, []) if 0xE0A0 <= g[4] <= 0xE0A4]
        stems = stem_beams(s, heads)
        if WHOLE_BEAMS:
            for g in beam_groups(s, stems):
                keys = [where.get((page + 1, round(h[0]), round(h[1]))) for i in g for h in stems[i][1]]
                if any(k is None or not notes.get(k) for k in keys):
                    held |= {k[:3] for k in keys if k is not None}
        for st, mine, n, way in stems:
            if n not in TYPE_OF_BEAMS:
                continue
            for h in mine:
                key = where.get((page + 1, round(h[0]), round(h[1])))
                els = notes.get(key, []) if key else []
                if len(els) > 1:
                    # (one head two voices share, a quarter stemmed up and an eighth down: the
                    # stem is the voice's that points its way; a voice of that length has it)
                    if any(e.findtext("type") == TYPE_OF_BEAMS[n] for e in els):
                        continue
                    els = [e for e in els if e.findtext("stem") == way]
                for el in els:
                    want[id(el)] = (el, key[0], key[2], TYPE_OF_BEAMS[n], key[1])
    # (each head once: a chord's notes share their head's length)
    changed, done = set(), set()
    for el, pi, mi, typ, staff in want.values():
        if (pi, staff, mi) in held:
            continue
        if el.findtext("type") == typ or el.findtext("type") not in edit.BEAMS and el.findtext("type") != "quarter":
            continue   # (right already; or read as a half or longer: a head the stem is no part of)
        part = score.findall("part")[pi]
        m = part.findall("measure")[mi]
        head = edit._head(m, el)
        if id(head) in done:
            continue
        done.add(id(head))
        try:
            edit._set_length(part, m, head, typ, len(head.findall("dot")), edit._context(part, mi)["divisions"])
        except Exception:
            continue
        changed.add((pi, mi))
    return changed
