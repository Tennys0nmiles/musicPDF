"""Photos or scans of sheet music (from a phone camera, say) -> a PDF the reader can take.

A phone photo is unevenly lit: one corner darker than another, a shadow from the hand.
That gray would read as ink, so each photo is flattened first: the paper's brightness is
estimated everywhere (the notes removed by a gray closing, then smoothed a little) and
divided out, leaving black ink on white paper. A picture showing the table round the page
is cropped to the page, never cutting away a staff. Each image becomes one Letter-width page.
"""
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage

from clean import line_ink, staff_samples

try:  # iPhone photos (HEIC); optional
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff", ".bmp")
CREATOR = "musicPDF photos"  # marks a PDF made here: its pages are cleaned already
PAPER_SHARP = 4  # the paper-brightness blur is the closing size over this
WIDTH = 2550  # pixels across a page: Letter width at 300 dpi, what the reader is tuned for


def flatten(gray: np.ndarray) -> np.ndarray:
    """Black ink on white paper, however the page was lit."""
    small = np.asarray(Image.fromarray(gray).resize((gray.shape[1] // 4, gray.shape[0] // 4), Image.BILINEAR),
                       dtype=np.float32)
    # Paper brightness: close over anything darker and smaller than a few staff spaces
    # (notes, stems, lines of text), then smooth.
    size = max(5, small.shape[1] // 60)
    closed = ndimage.grey_closing(small, size=(size, size))
    # Smoothed only a little: the closing keeps a hard shadow's edge where it is, and a blur
    # as wide as the closing smeared it, leaving a pale streak along it that took ink away.
    paper = ndimage.gaussian_filter(closed, size / PAPER_SHARP)
    paper = np.asarray(Image.fromarray(paper).resize((gray.shape[1], gray.shape[0]), Image.BILINEAR), dtype=np.float32)
    flat = gray.astype(np.float32) / np.maximum(paper, 1) * 255
    # Stretch: paper to white, the darkest ink to black.
    ink = np.percentile(flat, 0.5)
    flat = (flat - ink) / max(235 - ink, 1) * 255
    flat = np.clip(flat, 0, 255).astype(np.uint8)
    # Only the sheet: a photo often shows the table around it (darker than paper). Judged
    # on the paper's brightness smoothed as wide as the closing (what _sheet is tuned to).
    smooth = ndimage.gaussian_filter(closed, size)
    box = _sheet(np.asarray(Image.fromarray(smooth).resize((gray.shape[1], gray.shape[0]), Image.BILINEAR),
                            dtype=np.float32))
    if box:
        box = _keep_staves(flat, box)
    return flat[box[1]:box[3], box[0]:box[2]] if box else flat


def _keep_staves(flat: np.ndarray, box: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    """The crop box, grown to take in every staff with room around it: a shadow across the
    page cut away the music in its shade with the table, and a cut through a staff, or just
    before it, took its clef and key. Only that room: more table at the sides misleads the
    reader."""
    h, w = flat.shape
    x0, y0, x1, y1 = box
    run = max(8, w // 60)
    for samples in staff_samples(flat, run, 2 * run):  # (narrow bands: the page may slant)
        if len(samples) < 3:
            continue
        xs, tops, bottoms = np.asarray(samples).T
        height = float(np.median(bottoms - tops))
        x0 = min(x0, max(0, int(xs.min() - run - height)))       # its start, a brace
        x1 = max(x1, min(w, int(xs.max() + run + height / 2)))
        y0 = min(y0, max(0, int(tops.min() - 5 * height)))        # notes above, a title
        y1 = max(y1, min(h, int(bottoms.max() + 3 * height)))
    return (x0, y0, x1, y1) if (x0, y0, x1, y1) != (0, 0, w, h) else None


def _sheet(paper: np.ndarray) -> tuple[int, int, int, int] | None:
    """Bounding box (left, top, right, bottom) of the paper, if the picture shows more.

    The table round a sheet meets the paper at a sharp border; light falling off across
    the page (a shadow, a lamp to one side) is a gentle slope, and cropping by it cut
    lines' clefs and key signatures away. So the picture is cropped only where the
    brightness has a step (in test photos: 60+ levels per smoothing width at a table's
    edge, under 10 for uneven light)."""
    lo, hi = np.percentile(paper, [2, 98])
    if hi - lo < 40:  # evenly bright: a scan, or a photo filled by the page
        return None
    step = max(5, paper.shape[1] // 240)          # (the smoothing width, as in flatten)
    sub = paper[::4, ::4]
    gy, gx = np.gradient(sub)
    if float(np.hypot(gx, gy).max()) * step < 25:
        return None
    mask = ndimage.binary_opening(paper > (lo + hi) / 2, iterations=3)
    labels, n = ndimage.label(mask)
    if not n:
        return None
    biggest = 1 + int(np.argmax(ndimage.sum(mask, labels, range(1, n + 1))))
    ys, xs = np.nonzero(labels == biggest)
    if len(xs) < 0.25 * paper.size:
        return None
    pad = paper.shape[1] // 200  # stay just inside the paper's edge
    return xs.min() + pad, ys.min() + pad, xs.max() - pad, ys.max() - pad


def straighten(page: np.ndarray, photo: bool = False) -> np.ndarray:
    """The page turned and bent back so its staves run straight across: a photo taken at a
    slant, of a page that curls, shows staff lines that tilt, bow and close in on one side.
    The reader takes a stem or barline to be square to the staff lines and a staff to keep
    one height; off by a few pixels down a system, it lost the barline joining a piano's two
    staves, and with it the brace (the piano came out as two parts). Measured on the staff
    lines themselves, so it needs no page edge in view. Unchanged if no staff is found.
    `photo`: a camera photo (the app's own photo upload), whose page curls: each staff is
    followed out to its ends always; on a scanned PDF only where it bends away from its fit."""
    h, w = page.shape
    run = max(8, w // 60)
    # 1. Turn: the slope of the pieces of staff line, longest counting most.
    ink = ndimage.binary_dilation(line_ink(page), structure=np.ones((3, 1)))
    lines = ndimage.binary_opening(ink, structure=np.ones((1, run)))
    lab, n = ndimage.label(lines)
    slopes, weights = [], []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        width = sl[1].stop - sl[1].start
        if width < 3 * run:
            continue
        ys, xs = np.nonzero(lab[sl] == i)
        if len(xs) > width * run / 5:  # thick: a beam, or lines run together; not one line
            continue
        slopes.append(np.polyfit(xs, ys, 1)[0])
        weights.append(len(xs))
    slope = 0.0
    if len(slopes) >= 5:
        order = np.argsort(slopes)
        cum = np.cumsum(np.asarray(weights)[order])
        slope = float(np.asarray(slopes)[order][np.searchsorted(cum, cum[-1] / 2)])
    if abs(slope) > 0.002:
        page = np.asarray(Image.fromarray(page).rotate(np.degrees(np.arctan(slope)), Image.BICUBIC, fillcolor=255))
    # 2. Bend: each staff's top and bottom lines, followed along it, are moved to where they
    # are on average; between and beyond staves each column of the page moves with them.
    staves = []
    ink = ndimage.binary_dilation(line_ink(page), structure=np.ones((3, 1)))
    for samples in staff_samples(page, run, 2 * run):
        if len(samples) < 4:
            continue
        deg = 2 if len(samples) >= 6 else 1
        if os.environ.get("MUSICPDF_FOLLOW_STAVES", "1") != "0":
            followed = _follow(ink, samples, run)
            # (taken only where the staff bends away beyond its samples, a curl: on a flat page
            # its ends lie on the fit already, and a looser fit there only moved the print,
            # costing an old print 28 -> 16 bars)
            x0, t0, b0 = np.asarray(samples).T
            x1, t1, _ = np.asarray(followed).T
            if photo or os.environ.get("MUSICPDF_FOLLOW_GATE", "1") == "0":
                # (a photo's curl: 31 curled iPhone photos 728 -> 802/1026 bars followed always)
                samples = followed
                deg = 3 if len(samples) >= 12 else deg
            elif len(followed) > len(samples) and len(samples) >= 3:
                c = np.polyfit(x0, t0, min(deg, len(samples) - 1))
                if np.abs(np.polyval(c, x1) - t1).max() > float(np.median(b0 - t0)) / 8:
                    samples = followed
                    deg = 3 if len(samples) >= 12 else deg
        x, top, bottom = np.asarray(samples).T
        order = np.argsort(x)
        x, top, bottom = x[order], top[order], bottom[order]
        fits = []
        for y in (top, bottom):
            c = np.polyfit(x, y, deg)
            keep = np.abs(np.polyval(c, x) - y) < (np.median(bottom - top) / 8)
            fit = np.polyfit(x[keep], y[keep], deg) if keep.sum() > deg + 1 else c
            if photo and len(x) >= 12 and KINKS:
                # A page creased or curled hard at its foot bends a staff in kinks no smooth
                # curve follows (a quarter space off and more): followed piece by piece there.
                smooth = ndimage.median_filter(y, size=5, mode="nearest")
                if np.abs(np.polyval(fit, x) - smooth).max() > np.median(bottom - top) / 16:
                    ok = np.abs(y - smooth) < np.median(bottom - top) / 8
                    fit = (x[ok], ndimage.uniform_filter1d(y[ok], 3, mode="nearest"))
            fits.append(fit)
        staves.append((x.min(), x.max(), fits[0], fits[1], float(np.median(top)), float(np.median(bottom - top))))
    # Two pieces of one staff not joined up (or not a staff at all): keep the longer.
    kept = []
    for st in sorted(staves, key=lambda st: st[0] - st[1]):
        if all(st[4] + st[5] < k[4] or k[4] + k[5] < st[4] for k in kept):
            kept.append(st)
    staves = sorted(kept, key=lambda st: st[4])
    if not staves:
        return page
    target = np.array([y for st in staves for y in (st[4], st[4] + st[5])])
    cols = np.arange(w, dtype=np.float64)
    src = np.empty((len(target), w))
    for i, (left, right, ftop, fbottom, _, _) in enumerate(staves):
        xc = np.clip(cols, left, right)  # (past a staff's ends, as at its ends)
        src[2 * i], src[2 * i + 1] = _along(ftop, xc), _along(fbottom, xc)
    if np.any(np.diff(src, axis=0) <= 0):
        return page
    rows = np.arange(h, dtype=np.float64)
    ysrc = np.empty((h, w))
    for c in range(w):
        s_ = src[:, c]
        y = np.interp(rows, target, s_)
        y[rows < target[0]] = rows[rows < target[0]] + (s_[0] - target[0])
        y[rows > target[-1]] = rows[rows > target[-1]] + (s_[-1] - target[-1])
        ysrc[:, c] = y
    xsrc = np.broadcast_to(cols, (h, w))
    out = ndimage.map_coordinates(page.astype(np.float32), [ysrc, xsrc], order=1, cval=255)
    out = np.clip(out, 0, 255).astype(np.uint8)
    # 3. Stand up: a page seen at a slant from the side has its verticals leaning, more on
    # one side than the other. Stems and barlines are upright on paper; their lean, measured
    # across the page, gives how far each row is to move sideways.
    space = float(np.median([st[5] for st in staves])) / 4
    lean = _lean(out, space)
    if lean is not None:
        c0, c1, c2 = lean
        mid = h / 2
        rows2 = rows[:, None]
        xsrc = cols[None, :] + (c0 + c1 * cols[None, :]) * (rows2 - mid) + c2 * (rows2 ** 2 - mid ** 2) / 2
        if np.abs(xsrc - cols[None, :]).max() >= 0.5:
            out = ndimage.map_coordinates(out.astype(np.float32), [np.broadcast_to(rows2, (h, w)), xsrc], order=1, cval=255)
            out = np.clip(out, 0, 255).astype(np.uint8)
    if os.environ.get("MUSICPDF_EVEN_STAVES", "1") != "0":
        out = _even_staves(out, run)
    return out


def _even_staves(page: np.ndarray, run: int) -> np.ndarray:
    """4. Even out: a page seen at a slant from its foot has its far staves smaller, the top
    ones of a phone photo a third shorter than the bottom ones (squashed upright: the turn
    and lean leave every staff as wide). The reader takes one staff size for the page and
    lost those lines. Where the staves' height grows steadily down the page, the rows are
    stretched so each staff is as tall as the tallest. (Staves printed smaller, a voice's
    over a piano's, alternate rather than grow: left alone.)"""
    h = page.shape[0]
    found = []
    for samples in staff_samples(page, run, 2 * run):
        if len(samples) < 6:
            continue
        x, top, bottom = np.asarray(samples).T
        found.append((float(np.median(top)), float(np.median(bottom - top))))
    if len(found) < 3:
        return page
    ys, hs = np.asarray(sorted(found)).T
    if np.corrcoef(ys, hs)[0, 1] < 0.9:
        return page
    a, b = np.polyfit(ys, hs, 1)[::-1]   # staff height a + b y
    rows = np.arange(h, dtype=np.float64)
    height = np.clip(a + b * rows, hs.min() * 0.8, hs.max() * 1.2)
    if hs.max() / hs.min() < 1.35:
        # (a photo at a slant: its staves 1.5 to 1.7 times as tall at the foot as at the head
        # (iPhone photos, 10 pages). A curled or flat page varies up to 1.25 times, from its
        # bends, not its distance: stretched, it read worse)
        return page
    scale = hs.max() / height          # each row stretched by
    ynew = np.concatenate([[0.0], np.cumsum(scale)])[:-1]
    out_h = int(np.ceil(ynew[-1] + scale[-1]))
    src = np.interp(np.arange(out_h, dtype=np.float64), ynew, rows)
    w = page.shape[1]
    out = ndimage.map_coordinates(page.astype(np.float32),
                                  [np.broadcast_to(src[:, None], (out_h, w)), np.broadcast_to(np.arange(w, dtype=np.float64), (out_h, w))],
                                  order=1, cval=255)
    return np.clip(out, 0, 255).astype(np.uint8)


KINKS = os.environ.get("MUSICPDF_KINKS", "1") != "0"
FOLLOW_MISSES = int(os.environ.get("MUSICPDF_FOLLOW_MISSES", "5"))
FOLLOW_FILLED = int(os.environ.get("MUSICPDF_FOLLOW_FILLED", "1"))
FOLLOW_SCALE = os.environ.get("MUSICPDF_FOLLOW_SCALE", "1") != "0"


def _along(fit, x: np.ndarray) -> np.ndarray:
    """A staff line's height along the page: a polynomial, or points followed piece by piece."""
    if isinstance(fit, tuple):
        return np.interp(x, fit[0], fit[1])
    return np.polyval(fit, x)


def _follow(ink: np.ndarray, samples: list, run: int) -> list:
    """A staff's samples carried on to its ends. They are taken where its lines run level
    across a band some 40 pixels wide; where a page curls (most near its edges), the lines
    climb too steeply for that and the staff's ends went unseen, unstraightened (the first
    and last lines of a curled photo were lost). From each end the staff is followed in
    narrow steps: its five lines looked for near where they were heading, light paper
    between them; a few steps without them (a dense chord, the staff's end) and it stops."""
    h, w = ink.shape
    pts = sorted(samples)
    gap = float(np.median([b - t for _, t, b in pts])) / 4
    step, half, reach = max(4, run // 2), max(3, run // 4), max(2, int(0.6 * gap))
    for way in (1, -1):
        seq = pts if way > 0 else pts[::-1]
        tail = seq[-4:]
        x, top, _ = seq[-1]
        slope = float(np.polyfit([p[0] for p in tail], [p[1] for p in tail], 1)[0]) if len(tail) >= 2 else 0.0
        found, misses, g = [], 0, gap
        while misses <= FOLLOW_MISSES:
            x2 = x + way * step
            guess = top + slope * (x2 - x)
            lo, hi = int(guess - 1.3 * gap - reach), int(guess + 5.3 * gap + reach) + 2
            if x2 - half < 0 or x2 + half >= w or lo < 0 or hi >= h:
                break
            prof = ink[lo:hi, int(x2 - half):int(x2 + half) + 1].mean(axis=1)
            best, at, size = 0.0, None, g
            # (where a page curls away its staff is seen foreshortened, its lines closer: the
            # gap between them is followed too, as the slope is)
            for gs in ((g * f for f in (0.94, 0.97, 1.0, 1.03, 1.06)) if FOLLOW_SCALE else (g,)):
                if not 0.75 * gap <= gs <= 1.25 * gap:
                    continue
                for d in range(-reach, reach + 1):
                    ys = [int(round(guess + d + k * gs)) - lo for k in range(5)]
                    mids = [int(round(guess + d + (k + 0.5) * gs)) - lo for k in range(4)]
                    on = [prof[y - 1:y + 2].max() for y in ys]
                    if min(on) < 0.6 or sorted(prof[m] for m in mids)[-1 - FOLLOW_FILLED] > 0.4:
                        continue
                    score = sum(on) - 0.01 * abs(gs - g)
                    if score > best:
                        best, at, size = score, guess + d, gs
            if at is None:
                misses += 1
                x, top = x2, guess
                continue
            misses = 0
            slope = 0.6 * slope + 0.4 * (at - top) / (x2 - x)
            g = 0.6 * g + 0.4 * size
            x, top = x2, at
            found.append((x2, at, at + 4 * size))
        pts = sorted(pts + found)
    return pts


def _lean(page: np.ndarray, space: float) -> tuple[float, float, float] | None:
    """How stems and barlines lean (x moved per row) across a page: c0 + c1 x + c2 y, fitted
    to every long thin upright stroke; None if there are too few to tell."""
    tall = max(8, int(2.5 * space))
    dark = page < 128
    ink = ndimage.binary_dilation(dark, structure=np.ones((1, 3)))  # (a leaning stroke stays one)
    # The strokes are found as what is left after an opening by an upright line, but that
    # leaves them upright too: each one's lean is measured on the ink itself, row by row.
    strokes = ndimage.binary_opening(ink, structure=np.ones((tall, 1)))
    lab, _ = ndimage.label(strokes)
    pts = []  # (x, y, lean, weight)
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        height = sl[0].stop - sl[0].start
        if height < tall or np.count_nonzero(lab[sl] == i) > height * space / 2:  # thick: not a stem or barline
            continue
        x0, x1 = max(0, sl[1].start - 4), min(page.shape[1], sl[1].stop + 4)   # (a stroke at the page's edge)
        box = dark[sl[0], x0:x1]
        width = box.sum(axis=1)
        plain = (width > 0) & (width <= 1.5 * np.median(width[width > 0]))  # rows the stroke has alone
        if plain.sum() < tall / 2:
            continue
        ys = np.flatnonzero(plain)
        xs = (box[plain] * np.arange(x1 - x0)).sum(axis=1) / width[plain]
        b = np.polyfit(ys, xs, 1)[0]
        if abs(b) < 0.1:
            pts.append((x0 + xs.mean(), sl[0].start + ys.mean(), b, plain.sum()))
    if len(pts) < 20:
        return None
    x, y, b, wt = np.asarray(pts).T
    keep = np.ones(len(b), bool)
    for _ in range(3):
        A = np.c_[np.ones(keep.sum()), x[keep], y[keep]] * np.sqrt(wt[keep])[:, None]
        c = np.linalg.lstsq(A, b[keep] * np.sqrt(wt[keep]), rcond=None)[0]
        resid = np.abs(c[0] + c[1] * x + c[2] * y - b)
        keep = resid < max(0.01, 2.5 * np.median(resid[keep]))
        if keep.sum() < 20:
            return None
    return float(c[0]), float(c[1]), float(c[2])


def load(path: Path) -> Image.Image:
    """One page, upright (phones store the rotation separately), gray, flattened, WIDTH across."""
    try:
        im = ImageOps.exif_transpose(Image.open(path))
    except Exception:
        raise RuntimeError(f"couldn't open {path.name} as a picture") from None
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        im = Image.alpha_composite(bg, im)
    gray = im.convert("L")
    if gray.width > 2 * WIDTH:  # (a 48-megapixel photo: shrink before the slower steps)
        gray = gray.resize((2 * WIDTH, round(gray.height * 2 * WIDTH / gray.width)), Image.LANCZOS)
    page = Image.fromarray(flatten(np.asarray(gray)))
    page = page.resize((WIDTH, round(page.height * WIDTH / page.width)), Image.LANCZOS)
    return Image.fromarray(straighten(np.asarray(page), photo=True))


def to_pdf(images: list[Path], out: Path) -> Path:
    """The pictures, in order, as the pages of one PDF at 300 dpi."""
    pages = [load(p) for p in images]
    pages[0].save(out, "PDF", resolution=300.0, save_all=True, append_images=pages[1:], creator=CREATOR)
    return out
