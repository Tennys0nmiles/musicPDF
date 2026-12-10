"""Page-image cleanup before OMR: erase guitar chord diagrams. And finding staves in a
page image, to check the reader missed none.

Fretboard grids (and their x/o markers and "3fr" labels) sit between the chord
names and the staff. Audiveris reads the "3" of "3fr" as a triplet and the grid
blocks chord-name linking, so they are removed; the chord names stay.
"""
import numpy as np
from scipy import ndimage


def _line_count(profile: np.ndarray, length: int, frac: float) -> int:
    """Number of separate runs of rows/columns inked over at least `frac` of `length`."""
    full = profile >= frac * length
    return int(np.count_nonzero(full[1:] & ~full[:-1]) + full[0])


def find_fretboards(ink: np.ndarray, dpi: int):
    """Bounding boxes (y0, y1, x0, x1) of chord-diagram grids in a binary page."""
    lab, _ = ndimage.label(ink, structure=np.ones((3, 3)))
    lo, hi = 0.08 * dpi, 0.75 * dpi  # grids are ~0.2-0.4 in. on typical scores
    boxes = []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        if not (lo <= h <= hi and lo <= w <= hi and 0.5 <= w / h <= 2.0):
            continue
        m = lab[sl] == i
        # Strings may be shortened by x/o markers fused on top; frets span the width.
        # Requiring 4+ full-width rows keeps beamed note groups out.
        if _line_count(m.sum(0), h, 0.6) >= 4 and _line_count(m.sum(1), w, 0.8) >= 4:
            boxes.append((sl[0].start, sl[0].stop, sl[1].start, sl[1].stop, i))
    return lab, boxes


def erase_fretboards(gray: np.ndarray, dpi: int) -> tuple[np.ndarray, int]:
    """Return a copy of a grayscale page with chord diagrams whited out."""
    ink = gray < 128
    lab, boxes = find_fretboards(ink, dpi)
    if not boxes:
        return gray, 0
    out = gray.copy()
    objs = ndimage.find_objects(lab)
    for y0, y1, x0, x1, gid in boxes:
        h, w = y1 - y0, x1 - x0
        ry0, ry1 = y0 - int(0.35 * h), y1 + int(0.05 * h)
        rx0, rx1 = x0 - int(0.3 * w), x1 + int(0.65 * w)
        # Erase the grid plus every small mark (dots, x/o, "3fr") wholly inside the margin.
        sub = lab[max(ry0, 0):ry1, max(rx0, 0):rx1]
        for j in np.unique(sub):
            if j == 0:
                continue
            s = objs[j - 1]
            if j == gid or (s[0].start >= ry0 and s[0].stop <= ry1 and s[1].start >= rx0 and s[1].stop <= rx1
                            and s[0].stop - s[0].start < 0.6 * h):
                region = lab[s] == j
                out[s][region] = 255
    return out, len(boxes)


def find_staves(gray: np.ndarray, run: int) -> list[tuple[float, float, int, int]]:
    """Staves in a page image (dark ink on light paper): (top line y, bottom line y, left x,
    right x) for each, top to bottom. A staff is five long, thin, evenly spaced lines across;
    `run` is the shortest piece of line looked for, about two staff spaces. Found in bands
    `4 * run` wide, so a staff shorter than that, or slanted more than about a degree, can be
    missed; nothing else on a page (text, beams, a page's edge) looks like one."""
    band = 4 * run
    out = []
    for samples in staff_samples(gray, run, band):
        top, bottom = samples[-1][1:]
        out.append((top, bottom, int(samples[0][0] - band / 2), int(samples[-1][0] + band / 2)))
    return sorted(out)


def line_ink(gray: np.ndarray) -> np.ndarray:
    """Pixels of thin dark lines (staff lines), faint ones included: dark ones, and ones
    clearly darker than the paper a few rows above or below them. A blurred photo prints
    staff lines in gray that a fixed cut misses (the staff, then the whole page's
    straightening, was lost); a wide dark area, a shadow, has no lighter paper so near."""
    around = ndimage.grey_closing(gray, size=(15, 1)).astype(np.int16)
    return (gray < 128) | (around - gray.astype(np.int16) > 60)


def staff_samples(gray: np.ndarray, run: int, band: int) -> list[list[tuple[float, float, float]]]:
    """For each staff in a page image, where its top and bottom lines are along it:
    (x, top line y, bottom line y) at the middle of each band `band` wide it was seen in,
    left to right (see find_staves)."""
    ink = ndimage.binary_dilation(line_ink(gray), structure=np.ones((3, 1)))  # (a slanted line stays one)
    lines = ndimage.binary_opening(ink, structure=np.ones((1, run)))
    found = []  # (top, bottom, x) per band where five lines were seen
    for x in range(0, lines.shape[1] - band + 1, band // 2):
        rows = np.flatnonzero(lines[:, x:x + band].mean(axis=1) > 0.6)
        if len(rows) < 5:
            continue
        starts = np.r_[0, np.flatnonzero(np.diff(rows) > 1) + 1]
        centers = [rows[a:b].mean() for a, b in zip(starts, np.r_[starts[1:], len(rows)])]
        gaps = np.diff(centers)
        k = 0
        while k + 4 <= len(gaps):
            g = gaps[k:k + 4]
            if run / 6 <= g.min() and g.max() <= 1.3 * g.min() and g.max() <= run:
                # a sixth line at the same spacing: guitar tablature, not a staff
                more = k + 4 < len(gaps) and abs(gaps[k + 4] - g.mean()) <= 0.15 * g.mean()
                if not more:
                    found.append((centers[k], centers[k + 4], x + band / 2))
                while k + 4 < len(gaps) and abs(gaps[k + 4] - g.mean()) <= 0.15 * g.mean():
                    k += 1
                k += 4
            k += 1
    staves: list[list] = []
    for top, bottom, x in sorted(found, key=lambda f: (f[2], f[0])):
        space = (bottom - top) / 4
        # The same staff, seen in a band before: it may slant or bow a little, and dense
        # notes (beams, chords) can hide its lines for a bar or so.
        near = [st for st in staves if 0 < x - st[-1][0] <= 6 * run
                and abs(st[-1][1] - top) < 1.5 * space + 0.05 * (x - st[-1][0])]
        if near:
            min(near, key=lambda st: abs(st[-1][1] - top)).append((x, top, bottom))
        else:
            staves.append([(x, top, bottom)])
    return staves
