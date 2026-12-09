"""Staves, systems and barlines on a page: the frame everything else is read in.

1. Line thickness and staff-space size from the most common vertical run lengths of
   ink and of ink plus the gap after it (Fujinaga's method).
2. Staff lines: ink that survives an opening with a long horizontal bar, found strip
   by strip across the page (lines may be slightly tilted or interrupted); five
   evenly spaced lines make a staff.
3. Systems: staves joined by a line at their left end (or by a brace or bracket).
4. Barlines: thin vertical strokes running from a staff's top line to its bottom line
   and no further (or on into the next staff of a system, as piano barlines do);
   stems stick out past the staff or end in a notehead.
"""
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage
from scipy.signal import find_peaks


@dataclass
class Staff:
    x0: int
    x1: int
    lines: list[tuple[float, float]]     # per line, top to bottom: y at x0 and at x1
    space: float                         # distance between lines, pixels
    thickness: float

    def y(self, line: float, x: float) -> float:
        """y of a line (0 = top ... 4 = bottom; fractions in between, and beyond) at x."""
        k = min(max(int(line), 0), 3)
        f = line - k
        ya = self._y(k, x)
        yb = self._y(k + 1, x)
        return ya + (yb - ya) * f

    def _y(self, k: int, x: float) -> float:
        a, b = self.lines[k]
        t = (x - self.x0) / max(self.x1 - self.x0, 1)
        return a + (b - a) * t

    @property
    def top(self) -> float:
        return min(self.lines[0])

    @property
    def bottom(self) -> float:
        return max(self.lines[4])


@dataclass
class Barline:
    x: float
    width: float
    staves: tuple[int, int]               # first and last staff (page index) it crosses


@dataclass
class System:
    staves: list[int]                     # page staff indices, top to bottom
    x0: int = 0
    x1: int = 0
    barlines: list[list[Barline]] = field(default_factory=list)  # groups (a double or repeat barline is one group)

    def measures(self, space: float) -> list[tuple[float, float]]:
        """(left, right) of each measure, between barline groups. The line at the very
        start of a system (joining its staves), and a start-repeat sign just after the
        clef and key, open the first measure rather than close one; what follows the
        last barline is a measure only if it is wider than a courtesy key or time."""
        if not self.barlines:
            return [(self.x0, self.x1)]
        thin = min(b.width for g in self.barlines for b in g)
        out, left = [], float(self.x0)
        start = 1 if self.barlines[0][0].x - self.x0 < 1.0 * space else 0    # the line joining the staves
        for k, g in enumerate(self.barlines):
            opening = k < start or (k == start and g[0].x - self.x0 < 14 * space and g[0].width > 1.8 * thin + 1)
            if not opening:
                out.append((left, g[0].x))
            left = g[-1].x
        if self.x1 - left > 12 * space:        # (a line nearly always ends with a barline)
            out.append((left, float(self.x1)))
        return out


@dataclass
class Page:
    staves: list[Staff]
    systems: list[System]
    space: float
    thickness: float


def binarize(gray: np.ndarray) -> np.ndarray:
    return gray < 160


def run_lengths(ink: np.ndarray, step: int = 3) -> tuple[float, float]:
    """(line thickness, staff space) from columns of the page."""
    cols = ink[:, ::step].T.astype(np.int8)
    black, pair = np.zeros(64, int), np.zeros(128, int)
    for c in cols:
        d = np.diff(np.concatenate(([0], c, [0])))
        starts, ends = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
        if len(starts) < 2:
            continue
        b = ends - starts
        w = starts[1:] - ends[:-1]
        np.add.at(black, np.minimum(b, 63), 1)
        np.add.at(pair, np.minimum(b[:-1] + w, 127), 1)
    black[63] = pair[127] = 0
    thick = float(np.argmax(black[1:]) + 1)
    pair[: int(thick) + 3] = 0
    space = float(np.argmax(pair))
    # refine to sub-pixel with the neighbours
    lo, hi = pair[int(space) - 1], pair[int(space) + 1]
    if lo + hi:
        space += (hi - lo) / (lo + hi + pair[int(space)])
    return thick, space


def find(gray: np.ndarray) -> Page:
    ink = binarize(gray)
    thick, space = run_lengths(ink)
    staves = _staves(ink, thick, space)
    systems = _systems(ink, staves, space)
    for sy in systems:
        sy.barlines = _barlines(ink, staves, sy, space, thick)
    return Page(staves, systems, space, thick)


def _staves(ink: np.ndarray, thick: float, space: float) -> list[Staff]:
    h, w = ink.shape
    horiz = ndimage.binary_opening(ink, np.ones((1, max(int(2.5 * space), 8)), bool))
    ys, xs = np.nonzero(horiz)
    if len(ys) == 0:
        return []
    if len(ys) > 400_000:
        pick = np.random.default_rng(0).choice(len(ys), 400_000, replace=False)
        ys, xs = ys[pick], xs[pick]
    # the page's tilt: the slope that makes the line projection sharpest
    best = (-1.0, 0.0)
    for slope in np.linspace(-0.02, 0.02, 41):
        prof = np.bincount(np.clip(np.round(ys - slope * (xs - w / 2)).astype(int), 0, h - 1), minlength=h)
        best = max(best, (float((prof.astype(float) ** 2).sum()), slope))
    slope = best[1]
    prof = np.bincount(np.clip(np.round(ys - slope * (xs - w / 2)).astype(int), 0, h - 1), minlength=h).astype(float)
    prof = ndimage.uniform_filter1d(prof, 3)
    floor = 0.25 * np.percentile(prof[prof > 0], 99.5) if (prof > 0).any() else 1.0
    # lines are sharp peaks of the profile (a beam lying on one makes a broad hump under it)
    peaks, _ = find_peaks(prof, height=floor, distance=max(int(0.6 * space), 2))
    centers, strength = [], []
    for pk in peaks:
        r = np.arange(max(pk - int(thick) - 1, 0), min(pk + int(thick) + 2, h))
        centers.append(float((r * prof[r]).sum() / prof[r].sum()))
        strength.append(float(prof[pk]))
    staves, used = [], set()
    for i, c in enumerate(centers):
        if i in used:
            continue
        # a chain of evenly spaced lines (one may be hidden under beams); a beam lying
        # flat a space above or below a staff can lengthen it: keep the strongest five
        seq, ys, st_, last, skipped = [i], [c], [strength[i]], c, False
        for j in range(i + 1, len(centers)):
            d = centers[j] - last
            if abs(d - space) <= 0.2 * space:
                seq.append(j); ys.append(centers[j]); st_.append(strength[j]); last = centers[j]
            elif not skipped and abs(d - 2 * space) <= 0.3 * space:
                skipped = True
                ys += [(last + centers[j]) / 2, centers[j]]; st_ += [0.0, strength[j]]
                seq.append(j); last = centers[j]
            elif d > 2.3 * space:
                break
            if len(ys) >= 7:
                break
        if len(ys) < 5:
            continue
        k = max(range(len(ys) - 4), key=lambda k: sum(st_[k:k + 5]))
        keep = ys[k:k + 5]
        used.update(j for j in seq if keep[0] - 1 <= centers[j] <= keep[-1] + 1)
        st = _fit(ink, horiz, keep, slope, w, space, thick)
        if st is not None and not any(abs(o.top - st.top) < 0.5 * space and o.x0 < st.x1 and st.x0 < o.x1
                                      for o in staves):
            staves.append(st)
    staves.sort(key=lambda s: s.top)
    return staves


def _fit(ink, horiz, ys0: list[float], slope: float, w: int, space: float, thick: float) -> Staff | None:
    """A staff from its five line heights (at the page's middle): its ends, and each line
    refitted strip by strip."""
    line_y = lambda k, x: ys0[k] + slope * (x - w / 2)
    # columns where at least four of the five lines have ink
    xs = np.arange(w)
    hits = np.zeros(w, int)
    for k in range(5):
        yy = np.clip(np.round(line_y(k, xs)).astype(int), 1, ink.shape[0] - 2)
        hits += ink[yy, xs] | ink[yy - 1, xs] | ink[yy + 1, xs]
    on = hits >= 4
    # the longest run of such columns, bridging gaps under half a space
    gap = max(int(0.5 * space), 2)
    on = ndimage.binary_closing(on, np.ones(gap, bool))
    lab, n = ndimage.label(on)
    if not n:
        return None
    sizes = ndimage.sum(on, lab, range(1, n + 1))
    k = int(np.argmax(sizes)) + 1
    run = np.nonzero(lab == k)[0]
    x0, x1 = int(run[0]), int(run[-1])
    if x1 - x0 < 8 * space:
        return None
    # real staff lines run along the staff; rows of beams do not
    present = 0
    cols = np.arange(x0, x1 + 1)
    for k in range(5):
        yy = np.clip(np.round(line_y(k, cols)).astype(int), 1, ink.shape[0] - 2)
        along = horiz[yy, cols] | horiz[yy - 1, cols] | horiz[yy + 1, cols]
        present += along.mean() > 0.5
    if present < 4:
        return None
    # refit each line through strips
    lines = []
    strip = max(int(4 * space), 30)
    for k in range(5):
        pts = []
        for a in range(x0, x1, strip):
            b = min(a + strip, x1)
            yc = line_y(k, (a + b) / 2)
            ya, yb = int(yc - 0.35 * space), int(yc + 0.35 * space) + 1
            col = horiz[max(ya, 0):yb, a:b].sum(1).astype(float)
            if col.max() > 0.5 * (b - a):
                r = np.arange(len(col)) + max(ya, 0)
                pts.append(((a + b) / 2, float((r * col).sum() / col.sum())))
        if len(pts) >= 2:
            px, py = np.array(pts).T
            m, c = np.polyfit(px, py, 1)
            lines.append((m * x0 + c, m * x1 + c))
        else:
            lines.append((line_y(k, x0), line_y(k, x1)))
    return Staff(x0, x1, lines, space, thick)


def _vertical_run(ink: np.ndarray, x: int, y0: float, y1: float, half: int = 1) -> float:
    """Fraction of the rows from y0 to y1 with ink in columns x-half..x+half."""
    a, b = int(round(y0)), int(round(y1))
    if b <= a:
        return 0.0
    col = ink[a:b + 1, max(x - half, 0):x + half + 1].any(1)
    return float(col.mean())


def _systems(ink: np.ndarray, staves: list[Staff], space: float) -> list[System]:
    """Staves joined at their left end by a line (or a brace/bracket just left of it)."""
    systems: list[System] = []
    for i, st in enumerate(staves):
        prev = staves[i - 1] if i else None
        joined = False
        if prev is not None and abs(prev.x0 - st.x0) < 2 * space:
            x = min(prev.x0, st.x0)
            gap0, gap1 = prev.bottom, st.top
            for dx in range(-int(2.5 * space), int(0.6 * space)):
                if _vertical_run(ink, x + dx, gap0, gap1, 0) > 0.97:
                    joined = True
                    break
        if joined:
            systems[-1].staves.append(i)
        else:
            systems.append(System([i]))
    for sy in systems:
        sy.x0 = min(staves[i].x0 for i in sy.staves)
        sy.x1 = max(staves[i].x1 for i in sy.staves)
    return systems


def _barlines(ink: np.ndarray, staves: list[Staff], sy: System, space: float, thick: float) -> list[list[Barline]]:
    """Barlines of a system, left to right; strokes close together form one group."""
    cands: dict[int, list[tuple[float, float]]] = {}    # staff -> [(x, width)]
    for si in sy.staves:
        st = staves[si]
        # columns with ink over the whole staff height (each column between its own top
        # and bottom line: the page may be a little tilted), scan speckle allowed
        xs_ = np.arange(st.x0, st.x1 + 1)
        ya = np.round([st.y(0, x) for x in xs_]).astype(int)
        yb = np.round([st.y(4, x) for x in xs_]).astype(int)
        cs = _colsum(ink, st)
        filled = (cs[yb - ya.min() + 1, xs_ - st.x0] - cs[ya - ya.min(), xs_ - st.x0]) / (yb - ya + 1)
        full = filled >= 0.94
        full_x = set((np.nonzero(full)[0] + st.x0).tolist())
        lab, n = ndimage.label(full)
        for k in range(1, n + 1):
            xs = np.nonzero(lab == k)[0] + st.x0
            x, width = float(xs.mean()), float(len(xs))
            if width > 1.2 * space:            # a filled block, not a line
                continue
            xi = int(round(x))
            top, bot = st.y(0, x), st.y(4, x)
            # stems go on past the staff or end in a head; barlines stop at the outer lines
            # (piano barlines go on through the gap into the next staff: allowed)
            k = sy.staves.index(si)
            # how far the stroke goes on unbroken past the outer lines (text just above
            # a barline is not part of it: there is a gap)
            above = _unbroken(ink, xi, top, -1, space) / space
            below = _unbroken(ink, xi, bot, 1, space) / space
            # going on past the staff is fine only all the way into the next one
            if above > 0.5 and not (k > 0 and _vertical_run(ink, xi, staves[sy.staves[k - 1]].bottom, top, 1) > 0.97):
                continue
            if below > 0.5 and not (k + 1 < len(sy.staves) and
                                    _vertical_run(ink, xi, bot, staves[sy.staves[k + 1]].top, 1) > 0.97):
                continue
            if _head_at_end(ink, xi, top, bot, space, full_x):
                continue
            side = _side_ink(ink, st, x, width, space, thick, full_x)
            if DEBUG:
                print(f"cand staff {si} x {x:.0f} w {width:.0f} side {side[0]:.2f} {side[1]:.2f}")
            # a barline stands clear on one side at least (a slur may cross it)
            if min(side) > 0.12 or max(side) > 0.3:
                continue
            cands.setdefault(si, []).append((x, width, max(side)))
    # A stem or a clef's stroke spans the staff in a pixel column or two; a barline is
    # wider. A stroke much wider than the others with nothing thin beside it is a
    # barline drawn thick or doubled only if it stands clear (a time signature's 4 does not).
    widths = [w for c in cands.values() for _, w, _ in c]
    if widths:
        typical = float(np.median(widths))
        if DEBUG:
            print("typical width", typical, {si: [(round(x), w, round(sd, 2)) for x, w, sd in c] for si, c in cands.items()})
        for si in cands:
            keep = []
            for x, w, sd in cands[si]:
                if w <= max(2.0, 0.09 * space):
                    continue
                at_end = abs(x - staves[si].x1) < 1.0 * space      # a final or end-repeat barline
                if w > 1.4 * typical and sd > 0.08 and not at_end and not any(
                        0 < abs(x2 - x) < 1.8 * space and w2 <= 1.3 * typical for x2, w2, _ in cands[si]):
                    continue
                keep.append((x, w))
            cands[si] = keep
    # a barline at the same x in every staff of the system (or in the staves it joins)
    xs = sorted(x for si in cands for x, _ in cands[si])
    groups: list[list[Barline]] = []
    used: list[float] = []
    for x in xs:
        if any(abs(x - u) < 0.5 * space for u in used):
            continue
        hits = [(si, w) for si in sy.staves for cx, w in cands.get(si, []) if abs(cx - x) < 0.5 * space]
        if len({si for si, _ in hits}) < (len(sy.staves) if len(sy.staves) <= 2 else len(sy.staves) - 1):
            continue                     # not in every staff: a stem
        used.append(x)
        bar = Barline(x, max(w for _, w in hits), (hits[0][0], hits[-1][0]))
        if groups and x - groups[-1][-1].x < 1.6 * space:
            groups[-1].append(bar)
        else:
            groups.append([bar])
    return groups


DEBUG = False


def _unbroken(ink: np.ndarray, x: int, y: float, step: int, space: float) -> float:
    """Pixels of ink going on from row y (an outer staff line) up (step -1) or down
    (+1) at column x (or a neighbour), without a break, up to 3 spaces."""
    y0 = int(round(y)) + step * int(round(0.12 * space + 1))    # past the line's own thickness
    n = 0
    for k in range(int(3 * space)):
        yy = y0 + step * k
        if not (0 <= yy < ink.shape[0]) or not ink[yy, max(x - 1, 0):x + 2].any():
            break
        n += 1
    return float(n)


def _side_ink(ink: np.ndarray, st: Staff, x: float, width: float, space: float, thick: float,
              strokes: set) -> tuple[float, float]:
    """How much ink is just left and just right of a vertical stroke, between the staff's
    top and bottom line, staff lines and other full-height strokes left out."""
    out = []
    for side in (-1, 1):
        a = x + side * (width / 2 + 2)
        b = a + side * 0.8 * space
        cols = [c for c in range(int(min(a, b)), int(max(a, b)) + 1)
                if 0 <= c < ink.shape[1] and c not in strokes]
        if not cols:
            out.append(0.0)
            continue
        rows = []
        y0, y1 = st.y(0, x), st.y(4, x)
        lines = [st.y(k, x) for k in range(5)]
        for y in range(int(y0) + 1, int(y1)):
            if all(abs(y - ly) > thick / 2 + 1.5 for ly in lines):
                rows.append(y)
        out.append(float(ink[np.ix_(rows, cols)].mean()) if rows else 0.0)
    return out[0], out[1]


def _colsum(ink: np.ndarray, st: Staff) -> np.ndarray:
    """Running count of ink down each column of a staff's band (one pixel of tilt or a
    stroke a pixel off vertical forgiven: each column takes its neighbours' ink too)."""
    ya = int(np.floor(min(st.lines[0]))) - 1
    yb = int(np.ceil(max(st.lines[4]))) + 2
    band = ink[max(ya, 0):yb, st.x0:st.x1 + 1]
    wide = band.copy()
    wide[:, 1:] |= band[:, :-1]
    wide[:, :-1] |= band[:, 1:]
    band = wide
    return np.vstack([np.zeros((1, band.shape[1]), int), band.cumsum(0)])


def _head_at_end(ink: np.ndarray, x: int, top: float, bot: float, space: float, strokes: set) -> bool:
    """A notehead (a blob about a space tall) at or just beside either end of a vertical
    stroke from top to bottom line: it is a stem. Other full-height strokes beside it
    (the thick half of a final barline) do not count."""
    for yc in (top, bot):
        for dy in (-0.5, 0.0, 0.5):
            for side in (-1, 1):
                xa, xb = (x - int(1.2 * space), x - 1) if side < 0 else (x + 2, x + int(1.2 * space))
                ya, yb = int(yc + (dy - 0.4) * space), int(yc + (dy + 0.4) * space)
                cols = [c for c in range(max(xa, 0), min(xb, ink.shape[1])) if c not in strokes and abs(c - x) > 1]
                if len(cols) < 0.5 * space:
                    continue
                box = ink[max(ya, 0):yb, cols]
                if box.size and box.mean() > 0.5:
                    return True
                # a void head (half note): its hole filled, closed by the stem and the lines
                pad = int(0.35 * space)
                ra, rb = max(ya - pad, 0), min(yb + pad, ink.shape[0])
                ca, cb = (max(xa, 0), x + 2) if side < 0 else (x - 1, min(xb, ink.shape[1]))
                region = ndimage.binary_fill_holes(ink[ra:rb, ca:cb])
                box = region[max(ya, 0) - ra:yb - ra, [c - ca for c in cols]]
                if box.size and box.mean() > 0.5:
                    return True
    return False
