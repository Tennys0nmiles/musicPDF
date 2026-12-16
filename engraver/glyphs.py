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

BLACK = Glyph(ellipses=[(0, 0, 0.6, 0.47, 20, None)], width=HEAD_W)          # about 1.17 x 0.97 spaces
HALF = Glyph(ellipses=[(0, 0, 0.6, 0.47, 20, (0.48, 0.22, 30))], width=1.2)
# a wide oval with an upright hole, leaving the sides heavy and the top and bottom thin
# (proportions tuned against the music reader)
WHOLE = Glyph(ellipses=[(0, 0, 0.9, 0.55, 0, (0.4, 0.36, 90))], width=1.8)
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
    # The usual proportions: a round body circling the G line, a heavy diagonal rising
    # from its left side into a narrow top loop, and a thin spine from the top down
    # through the body to a hook and a small ball below the staff. (Tuned against the
    # music reader: a bigger ball, or the spine further right, reads as a worse clef.)
    # Two strokes (a stroke crossing itself would leave pinholes): body and diagonal up
    # to the top, then the spine.
    body = [(1.45, 0.42, 0.14), (1.08, 0.08, 0.2), (1.15, -0.55, 0.22), (1.75, -0.92, 0.22),
            (2.42, -0.58, 0.3), (2.6, 0.05, 0.36), (2.25, 0.78, 0.3), (1.5, 1.05, 0.24),
            (0.72, 0.85, 0.3), (0.22, 0.1, 0.42), (0.45, -0.85, 0.46), (1.2, -1.8, 0.44),
            (1.85, -2.72, 0.34), (2.07, -3.55, 0.25), (1.62, -4.62, 0.1), (1.1, -3.8, 0.17)]
    spine = [(1.62, -4.62, 0.1), (1.1, -3.8, 0.17), (1.0, -2.6, 0.16), (1.25, -1.0, 0.14),
             (1.6, 0.6, 0.14), (1.86, 1.8, 0.15), (1.75, 2.38, 0.17), (1.3, 2.58, 0.18), (0.78, 2.2, 0.16)]
    ball = (0.82, 1.8, 0.3, 0.3, 0, None)
    return Glyph([brush(body, 10), brush(spine, 10)], [ball], width=2.8)


def _f_clef():
    stroke = brush([(0.3, -0.15, 0.12), (0.55, -0.85, 0.16), (1.3, -1.05, 0.28), (2.05, -0.55, 0.42),
                    (2.05, 0.45, 0.4), (1.5, 1.45, 0.3), (0.65, 2.15, 0.16), (0.1, 2.5, 0.06)], 12)
    ball = (0.55, -0.05, 0.42, 0.42, 0, None)
    dots = [(2.65, -0.5, 0.17, 0.17, 0, None), (2.65, 0.5, 0.17, 0.17, 0, None)]
    return Glyph([stroke], [ball] + dots, width=3.0)


def _c_clef():
    # The engraved alto/tenor clef: a heavy bar and a thin one the height of the staff, and
    # beside them two lobes like a "3", meeting at a point on the clef's line. Each lobe
    # runs from that point out and round: thin where it leaves the point, swelling to its
    # full weight down the right side, thin again over the top, and ending in a ball tucked
    # inside the lobe's upper corner.
    bars = [box(0, -2.04, 0.42, 2.04), box(0.6, -2.04, 0.72, 2.04)]
    upper = [(0.74, 0.0, 0.06), (1.0, -0.13, 0.13), (1.45, -0.27, 0.2), (1.95, -0.36, 0.27),
             (2.33, -0.62, 0.36), (2.47, -1.1, 0.42), (2.35, -1.6, 0.34), (2.0, -1.94, 0.2),
             (1.6, -2.0, 0.12), (1.36, -1.82, 0.1)]
    lobes = [brush(upper, 12), brush([(x, -y, w) for x, y, w in upper], 12)]
    balls = [(1.52, -1.47, 0.34, 0.34, 0, None), (1.52, 1.47, 0.34, 0.34, 0, None)]
    return Glyph(bars + lobes, balls, width=2.75)


CLEFS = {"G": _g_clef(), "F": _f_clef(), "C": _c_clef()}


# ------------------------------------------------------------------ rests (origin: staff middle line, x at the left)

def _rests():
    whole = Glyph([box(0, -1.0, 1.2, -0.5)], width=1.2)     # hangs from the line above the middle
    half = Glyph([box(0, -0.5, 1.2, 0.0)], width=1.2)       # sits on the middle line
    # the classic shape, about 1.0 x 2.8 spaces: a thin tail swelling into a rounded
    # shoulder, a bold wedge down to a point at the left, a stroke back down to the right
    # and a curl below it (the point is a separate stroke, to keep it sharp)
    quarter = Glyph([brush([(0.36, -1.58, 0.06), (0.6, -1.25, 0.2), (0.82, -0.98, 0.32), (0.86, -0.74, 0.38),
                            (0.6, -0.52, 0.46), (0.3, -0.38, 0.34), (0.08, -0.3, 0.1)], 6),
                     brush([(0.1, -0.32, 0.12), (0.3, -0.05, 0.3), (0.62, 0.3, 0.32), (0.9, 0.62, 0.1)], 5),
                     brush([(0.78, 0.5, 0.12), (0.45, 0.3, 0.26), (0.15, 0.4, 0.34), (0.12, 0.78, 0.26),
                            (0.36, 1.22, 0.05)], 6)],
                    width=1.0)

    def flagged(k):
        # k hooks, each a round dot joined by a curved stroke to a slanting stem
        # (the stem drifts a quarter space left for every space down)
        polys, ells = [], []
        for j in range(k):
            bx, by = 0.32 - 0.26 * j, -0.55 + 0.93 * j        # the dot
            sx, sy = bx + 0.67, by - 0.12                      # where its hook meets the stem
            ells.append((bx, by, 0.25, 0.25, 0, None))
            polys.append(brush([(bx + 0.05, by + 0.12, 0.2), (bx + 0.3, by + 0.25, 0.17), (sx - 0.12, sy + 0.08, 0.15),
                                (sx + 0.03, sy - 0.1, 0.12)], 6))
        top_x, top_y = 0.32 + 0.67 + 0.02, -0.55 - 0.2
        bot_y = -0.55 + 0.93 * (k - 1) + 1.65
        bot_x = top_x - 0.25 * (bot_y - top_y)
        polys.append([(top_x - 0.12, top_y + 0.05), (top_x + 0.03, top_y), (bot_x + 0.1, bot_y), (bot_x - 0.1, bot_y)])
        return Glyph(polys, ells, width=1.2 + 0.1 * k)
    return {"whole": whole, "breve": whole, "half": half, "quarter": quarter,
            "eighth": flagged(1), "16th": flagged(2), "32nd": flagged(3), "64th": flagged(4)}


RESTS = _rests()


# ------------------------------------------------------------------ flags (origin: stem end, x at the stem's right/left side)

def flag(count: int, up: bool) -> Glyph:
    polys = []
    for j in range(count):
        dy = j * 0.85
        # heavy where it leaves the stem, then a thinner stroke reaching 0.9 spaces out
        f = brush([(0.0, 0.0 + dy, 0.26), (0.25, 0.6 + dy, 0.28), (0.65, 1.3 + dy, 0.2), (0.82, 2.0 + dy, 0.15),
                   (0.72, 2.6 + dy, 0.12), (0.58, 2.88 + dy, 0.07)], 8)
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


FERMATA = Glyph([brush([(-1.15, 0.0, 0.06), (-1.05, -0.55, 0.14), (-0.65, -0.98, 0.24), (0, -1.15, 0.3),
                        (0.65, -0.98, 0.24), (1.05, -0.55, 0.14), (1.15, 0.0, 0.06)], 10)],
                [(0, -0.3, 0.2, 0.2, 0, None)], width=2.3)
# the same upside down, for below the notes (y = 0 its open side)
FERMATA_BELOW = Glyph([[(x, -y) for x, y in poly] for poly in FERMATA.polys],
                      [(x, -y, rx, ry, -rot, hole) for x, y, rx, ry, rot, hole in FERMATA.ellipses], width=2.3)
ACCENT = Glyph([[(-0.6, -0.35), (0.6, 0.0), (-0.6, 0.35), (-0.6, 0.25), (0.35, 0.0), (-0.6, -0.25)]], width=1.2)
TENUTO = Glyph([box(-0.6, -0.07, 0.6, 0.07)], width=1.2)
STACCATO = Glyph(ellipses=[(0, 0, 0.16, 0.16, 0, None)], width=0.3)


# ------------------------------------------------------------------ time-signature digits
# Engraving digits, two spaces tall (centred on 0, 0: y from -1 to 1): heavy upright strokes,
# thin joins, ball ends. The music reader knows digits of this shape; plain text figures
# (narrow, light) it took for others ("2" read as "3", "4" missed).

def _digit_6():
    bowl = (0.02, 0.4, 0.66, 0.6, 0, (0.27, 0.38, 0))
    rise = brush([(-0.6, 0.45, 0.4), (-0.55, -0.35, 0.36), (-0.2, -0.88, 0.22), (0.25, -1.0, 0.15),
                  (0.52, -0.88, 0.12)], 10)
    return Glyph([rise], [bowl, (0.4, -0.66, 0.24, 0.24, 0, None)], width=1.5)


def _turned(g: Glyph) -> Glyph:
    """The glyph turned half round (a 9 from a 6)."""
    return Glyph([[(-x, -y) for x, y in poly] for poly in g.polys],
                 [(-x, -y, rx, ry, rot, hole) for x, y, rx, ry, rot, hole in g.ellipses], width=g.width)


def _digits():
    d = {}
    d["0"] = Glyph(ellipses=[(0, 0, 0.74, 1.0, 0, (0.33, 0.78, 0))], width=1.6)
    d["1"] = Glyph([box(-0.24, -1.0, 0.24, 1.0), para(-0.24, -0.92, -0.72, -0.52, 0.18),
                    box(-0.62, 0.84, 0.62, 1.0)], width=1.3)
    d["2"] = Glyph([brush([(-0.5, -0.5, 0.12), (-0.35, -0.86, 0.17), (0.05, -1.0, 0.2), (0.48, -0.84, 0.32),
                           (0.64, -0.42, 0.42), (0.42, 0.02, 0.4), (-0.15, 0.44, 0.32), (-0.62, 0.86, 0.2)], 10),
                    box(-0.72, 0.78, 0.7, 1.0), para(0.56, 0.86, 0.74, 0.62, 0.2)],
                   [(-0.42, -0.5, 0.26, 0.26, 0, None)], width=1.6)
    d["3"] = Glyph([brush([(-0.5, -0.62, 0.12), (-0.25, -0.93, 0.16), (0.15, -1.0, 0.2), (0.5, -0.8, 0.34),
                           (0.48, -0.34, 0.32), (0.12, -0.07, 0.16), (-0.18, -0.04, 0.12)], 10),
                    brush([(-0.18, -0.04, 0.12), (0.3, 0.02, 0.2), (0.64, 0.38, 0.42), (0.48, 0.85, 0.32),
                           (0.0, 1.0, 0.2), (-0.45, 0.9, 0.15), (-0.6, 0.66, 0.12)], 10)],
                   [(-0.42, -0.6, 0.24, 0.24, 0, None), (-0.46, 0.62, 0.26, 0.26, 0, None)], width=1.55)
    d["4"] = Glyph([box(0.1, -1.0, 0.54, 1.0), [(0.1, -1.0), (0.54, -1.0), (-0.48, 0.4), (-0.86, 0.4)],
                    box(-0.86, 0.3, 0.82, 0.5)], width=1.75)
    d["5"] = Glyph([box(-0.5, -1.0, 0.62, -0.8), box(-0.56, -1.0, -0.32, -0.05),
                    brush([(-0.44, -0.08, 0.12), (0.0, -0.28, 0.18), (0.48, -0.14, 0.34), (0.66, 0.34, 0.42),
                           (0.46, 0.84, 0.32), (0.0, 1.0, 0.2), (-0.45, 0.9, 0.15), (-0.6, 0.66, 0.12)], 10)],
                   [(-0.46, 0.62, 0.26, 0.26, 0, None)], width=1.55)
    d["6"] = _digit_6()
    d["7"] = Glyph([box(-0.68, -1.0, 0.72, -0.78), box(-0.68, -1.0, -0.5, -0.6),
                    brush([(0.7, -0.88, 0.16), (0.3, -0.3, 0.3), (0.02, 0.32, 0.42), (-0.06, 1.0, 0.44)], 10)],
                   width=1.55)
    d["8"] = Glyph(ellipses=[(0, -0.5, 0.54, 0.48, 0, (0.22, 0.28, 0)), (0, 0.47, 0.66, 0.53, 0, (0.28, 0.32, 0))],
                   width=1.55)
    d["9"] = _turned(d["6"])
    return d


DIGITS = _digits()
