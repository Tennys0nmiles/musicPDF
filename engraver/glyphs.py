"""Music symbols, drawn here from scratch as filled outlines.

Units are staff spaces (the distance between two staff lines), y pointing down. Most
shapes are pen strokes: a smooth centre line through a few points, each with its own pen
width, so strokes swell and taper like engraved ones (`brush`).

Each glyph is a list of polygons (lists of (x, y)), drawn filled with the even-odd rule
(so a stroke crossing itself, or a hole, stays clean), plus optional ellipses
(cx, cy, rx, ry, angle).
"""
import math
from dataclasses import dataclass, field


@dataclass
class Glyph:
    polys: list[list[tuple[float, float]]] = field(default_factory=list)
    ellipses: list[tuple] = field(default_factory=list)
    width: float = 1.0          # advance, staff spaces

    def __add__(self, other: "Glyph") -> "Glyph":
        return Glyph(self.polys + other.polys, self.ellipses + other.ellipses, max(self.width, other.width))


def _catmull(pts, n=10):
    """Smooth curve through the points (Catmull-Rom), with the third value interpolated too."""
    if len(pts) < 2:
        return list(pts)
    ext = [pts[0]] + list(pts) + [pts[-1]]
    out = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for k in range(n):
            t = k / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * (2 * p1[j] + (-p0[j] + p2[j]) * t + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2
                                    + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3) for j in range(len(p1))))
    out.append(tuple(pts[-1]))
    return out


def brush(points, n: int = 10) -> list[tuple[float, float]]:
    """Outline of a pen stroke along the points (x, y, width)."""
    c = _catmull(points, n)
    left, right = [], []
    for i, (x, y, w) in enumerate(c):
        xa, ya = c[max(i - 1, 0)][:2]
        xb, yb = c[min(i + 1, len(c) - 1)][:2]
        dx, dy = xb - xa, yb - ya
        d = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / d, dx / d
        left.append((x + nx * w / 2, y + ny * w / 2))
        right.append((x - nx * w / 2, y - ny * w / 2))
    return left + right[::-1]


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def para(x0, y0, x1, y1, h):
    """A thick slanted bar from (x0, y0) to (x1, y1), h thick (sharp and natural bars, beams)."""
    return [(x0, y0 - h / 2), (x1, y1 - h / 2), (x1, y1 + h / 2), (x0, y0 + h / 2)]


# ------------------------------------------------------------------ noteheads (centered on 0, 0)

HEAD_W = 1.18  # width of a black notehead

BLACK = Glyph(ellipses=[(0, 0, 0.59, 0.41, 22, None)], width=HEAD_W)
HALF = Glyph(ellipses=[(0, 0, 0.6, 0.42, 22, (0.47, 0.2, 30))], width=1.2)
WHOLE = Glyph(ellipses=[(0, 0, 0.8, 0.48, 0, (0.36, 0.27, -55))], width=1.6)
BREVE = WHOLE


# ------------------------------------------------------------------ accidentals (origin at the note's height, x at the right edge)

def _sharp():
    v = 0.15   # standard proportions: thin uprights, heavy bars rising to the right
    return Glyph([box(-0.86, -1.3, -0.86 + v, 1.45), box(-0.36, -1.45, -0.36 + v, 1.3),
                  para(-1.05, -0.22, -0.05, -0.62, 0.44), para(-1.05, 0.78, -0.05, 0.38, 0.44)], width=1.1)


def _flat():
    stem = box(-0.92, -1.95, -0.92 + 0.14, 0.55)
    bowl = brush([(-0.82, -0.02, 0.06), (-0.5, -0.4, 0.16), (-0.14, -0.42, 0.26), (-0.1, -0.05, 0.28),
                  (-0.45, 0.33, 0.18), (-0.82, 0.55, 0.08)], 8)
    return Glyph([stem, bowl], width=1.0)


def _natural():
    v = 0.14
    return Glyph([box(-0.8, -1.4, -0.8 + v, 0.6), box(-0.3, -0.6, -0.3 + v, 1.4),
                  para(-0.8, -0.2, -0.16, -0.45, 0.42), para(-0.8, 0.5, -0.16, 0.25, 0.42)], width=0.9)


def _double_sharp():
    a = 0.12
    return Glyph([para(-0.95, -0.42, -0.15, 0.42, a), para(-0.95, 0.42, -0.15, -0.42, a),
                  box(-1.0, -0.45, -0.8, -0.25), box(-0.3, -0.45, -0.1, -0.25),
                  box(-1.0, 0.25, -0.8, 0.45), box(-0.3, 0.25, -0.1, 0.45)], width=1.05)


def _double_flat():
    f = _flat()
    shifted = [[(x - 0.75, y) for x, y in p] for p in f.polys]
    return Glyph(f.polys + shifted, width=1.7)


ACCIDENTALS = {1: _sharp(), -1: _flat(), 0: _natural(), 2: _double_sharp(), -2: _double_flat()}


# ------------------------------------------------------------------ clefs (origin: left edge, on the clef's line)

def _g_clef():
    # Two strokes (a stroke crossing itself would leave pinholes): the spine from the
    # bottom hook up to the top, and the loop from the top down into the bowl's spiral.
    pts = [(0.95, 2.25, 0.16), (1.45, 2.75, 0.16), (1.85, 2.3, 0.16), (1.7, 1.0, 0.14),
           (1.5, -0.6, 0.14), (1.45, -2.0, 0.16), (1.65, -3.0, 0.22), (1.85, -3.9, 0.2),
           (1.6, -4.5, 0.12), (1.05, -4.0, 0.16), (0.75, -3.1, 0.3), (0.45, -2.1, 0.42),
           (0.12, -0.9, 0.4), (0.2, 0.3, 0.32), (0.8, 0.98, 0.22), (1.65, 1.02, 0.24),
           (2.3, 0.35, 0.32), (2.2, -0.5, 0.24), (1.55, -0.85, 0.14), (0.95, -0.45, 0.1),
           (0.9, 0.1, 0.08)]
    ball = (0.95, 2.05, 0.38, 0.38, 0, None)
    return Glyph([brush(pts[:9], 12), brush(pts[7:], 12)], [ball], width=2.6)


def _f_clef():
    stroke = brush([(0.3, -0.15, 0.12), (0.55, -0.85, 0.16), (1.3, -1.05, 0.28), (2.05, -0.55, 0.42),
                    (2.05, 0.45, 0.4), (1.5, 1.45, 0.3), (0.65, 2.15, 0.16), (0.1, 2.5, 0.06)], 12)
    ball = (0.55, -0.05, 0.42, 0.42, 0, None)
    dots = [(2.65, -0.5, 0.17, 0.17, 0, None), (2.65, 0.5, 0.17, 0.17, 0, None)]
    return Glyph([stroke], [ball] + dots, width=3.0)


def _c_clef():
    bars = [box(0, -2, 0.45, 2), box(0.65, -2, 0.78, 2)]
    top = brush([(0.85, -0.1, 0.12), (1.3, -0.6, 0.16), (1.6, -1.3, 0.2), (2.1, -1.95, 0.24),
                 (2.6, -1.6, 0.26), (2.55, -0.9, 0.22), (2.0, -0.8, 0.14)], 10)
    bottom = [(x, -y) for x, y in top]
    return Glyph(bars + [top, bottom], [(2.1, -0.95, 0.3, 0.3, 0, None), (2.1, 0.95, 0.3, 0.3, 0, None)], width=2.8)


CLEFS = {"G": _g_clef(), "F": _f_clef(), "C": _c_clef()}


# ------------------------------------------------------------------ rests (origin: staff middle line, x at the left)

def _rests():
    whole = Glyph([box(0, -1.0, 1.2, -0.5)], width=1.2)     # hangs from the line above the middle
    half = Glyph([box(0, -0.5, 1.2, 0.0)], width=1.2)       # sits on the middle line
    # the classic shape, about 1.05 x 2.8 spaces: a thin tail, a bold slab down to the left,
    # a stroke back down to the right and a solid curl (sharp corners: separate strokes)
    quarter = Glyph([brush([(0.36, -1.62, 0.07), (0.7, -1.2, 0.3), (0.98, -0.86, 0.42)], 4),
                     brush([(0.98, -0.86, 0.42), (0.55, -0.56, 0.56), (0.17, -0.3, 0.42)], 4),
                     brush([(0.17, -0.3, 0.42), (0.5, 0.1, 0.3), (0.95, 0.63, 0.08)], 4),
                     brush([(0.58, 0.33, 0.1), (0.25, 0.28, 0.3), (0.07, 0.5, 0.34), (0.2, 0.9, 0.2),
                            (0.37, 1.18, 0.05)], 6)],
                    width=1.1)

    def flagged(k):
        polys, ells = [], []
        for j in range(k):
            y = -0.5 + j * 1.0
            polys.append(brush([(0.3 + 0.0, y + 0.15, 0.08), (0.7, y + 0.25, 0.12), (1.05, y - 0.05, 0.1)], 6))
            ells.append((0.32 - 0.25 * j, y - 0.05, 0.26, 0.24, 0, None))
        stem_top, stem_bot = -0.55, 0.6 + (k - 1) * 1.0
        polys.append([(1.05, stem_top - 0.05), (1.15, stem_top), (0.55 - 0.25 * (k - 1), stem_bot + 0.6),
                      (0.45 - 0.25 * (k - 1), stem_bot + 0.6)])
        return Glyph(polys, ells, width=1.2 + 0.1 * k)
    return {"whole": whole, "breve": whole, "half": half, "quarter": quarter,
            "eighth": flagged(1), "16th": flagged(2), "32nd": flagged(3), "64th": flagged(4)}


RESTS = _rests()


# ------------------------------------------------------------------ flags (origin: stem end, x at the stem's right/left side)

def flag(count: int, up: bool) -> Glyph:
    polys = []
    for j in range(count):
        dy = j * 0.85
        f = brush([(0.0, 0.0 + dy, 0.22), (0.3, 0.75 + dy, 0.3), (0.95, 1.6 + dy, 0.22), (1.0, 2.5 + dy, 0.12),
                   (0.75, 3.1 + dy, 0.05)], 8)
        polys.append(f)
    if not up:
        polys = [[(x, -y) for x, y in p] for p in polys]
    return Glyph(polys, width=1.0)


# ------------------------------------------------------------------ others

def brace(height: float) -> Glyph:
    """The curly bracket joining a piano's two staves; height in staff spaces. Origin at
    its middle point (the tip on the left); it reaches about 1.7-1.9 spaces to the right.

    Beside each staff the stroke is an arc of radius 7 spaces, however tall the brace:
    a reader tells a brace from a bracket or barline by that curve (Audiveris wants its
    radius under 25 spaces), and a fixed-width brace grows straighter as the gap between
    the staves grows."""
    h = height / 2
    R, x_body = 7.0, 0.5
    y_body = min(-h + 4.2, -0.35 * h)            # where the arc meets the body: by the staff's inner line

    def arc(y):
        return x_body + R - math.sqrt(R * R - (y - y_body) ** 2)

    pts = [(arc(-h), -h, 0.08), (arc(-h + 0.5), -h + 0.5, 0.4), (arc(-h + 1.25), -h + 1.25, 0.7),
           (arc(-h + 2.0), -h + 2.0, 0.85), (arc(-h + 3.0), -h + 3.0, 0.9)]
    if -h + 4.0 < y_body - 0.3:
        pts.append((arc(-h + 4.0), -h + 4.0, 0.9))
    pts += [(x_body, y_body, 0.85), (0.32, -0.15 * h, 0.5), (0.0, 0.0, 0.26), (0.0, 0.03 * h, 0.24)]
    upper = brush(pts, 12)
    lower = [(x, -y) for x, y in upper]
    return Glyph([upper, lower], width=arc(-h) + 0.15)


def augmentation_dot() -> Glyph:
    return Glyph(ellipses=[(0, 0, 0.2, 0.2, 0, None)], width=0.4)


FERMATA = Glyph([brush([(-1.1, 0.0, 0.08), (-0.75, -0.75, 0.16), (0, -1.0, 0.2), (0.75, -0.75, 0.16),
                        (1.1, 0.0, 0.08)], 10)], [(0, -0.15, 0.2, 0.2, 0, None)], width=2.2)
ACCENT = Glyph([[(-0.6, -0.35), (0.6, 0.0), (-0.6, 0.35), (-0.6, 0.25), (0.35, 0.0), (-0.6, -0.25)]], width=1.2)
TENUTO = Glyph([box(-0.6, -0.07, 0.6, 0.07)], width=1.2)
STACCATO = Glyph(ellipses=[(0, 0, 0.16, 0.16, 0, None)], width=0.3)
