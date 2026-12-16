"""Check the photo cleanup (photos.py) without the reader: engrave tests/scales.musicxml, make
a phone-photo-like picture of the page (turned, bowed, on a darker table, a hard shadow across
the clefs), and check that cleanup crops to the page, keeps every staff and leaves them level.

    .venv/bin/python tests/photo.py          (Windows: .venv\\Scripts\\python.exe tests\\photo.py)
"""
import sys, tempfile
from pathlib import Path

import numpy as np
import pypdfium2
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import clean, engrave, photos  # noqa: E402


def curled_staff(h: int = 420, w: int = 1600):
    """A staff's ink as a curled page shows it: climbing, and toward its right end closing up
    (seen foreshortened where the page curls away), with notes and rests in its spaces."""
    ink = np.zeros((h, w), bool)
    xs = np.arange(w)
    top = 160 + 0.06 * (xs - 800)
    gap = 20 * (1 - 0.2 * np.clip((xs - 800) / 800, 0, 1))
    for k in range(5):
        for t in (-1, 0, 1):
            ink[np.round(top + k * gap + t).astype(int), xs] = True
    for x in range(40, w - 40, 55):          # a notehead filling one space
        y = top[x] + ((x // 55) % 4 + 0.5) * gap[x]
        ink[int(y - 6):int(y + 7), x - 9:x + 10] = True
    for x in range(100, w - 60, 230):         # a rest across three spaces
        ink[int(top[x] + 0.6 * gap[x]):int(top[x] + 3.4 * gap[x]), x - 5:x + 6] = True
    return ink, top, gap


def photograph(page: np.ndarray) -> np.ndarray:
    """The page as a phone might see it: bowed rows, turned 2 degrees, on a table with a
    margin round it, a hard-edged shadow over its left third, light falling off."""
    h, w = page.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dy = 0.01 * h * np.sin(np.pi * xx / w) * (yy / h - 0.5) * 2          # bow
    a = ndimage.map_coordinates(page.astype(np.float32), [yy + dy, xx], order=1, cval=255)
    table = np.full((int(h * 1.2), int(w * 1.25)), 100, np.float32)
    y0, x0 = (table.shape[0] - h) // 2, (table.shape[1] - w) // 2
    table[y0:y0 + h, x0:x0 + w] = a
    im = Image.fromarray(table.astype(np.uint8)).rotate(2.0, Image.BICUBIC, fillcolor=100)
    a = np.asarray(im, dtype=np.float32)
    H, W = a.shape
    shade = ndimage.gaussian_filter((np.arange(W) < x0 + w // 3).astype(np.float32), 8)
    a = a * (1 - 0.4 * shade)[None, :] * (1 - 0.15 * np.linspace(0, 1, H))[:, None]
    return np.clip(a, 0, 255).astype(np.uint8)


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    pdf = engrave.engrave_xml((ROOT / "tests/scales.musicxml").read_bytes()).pdf
    page = np.asarray(pypdfium2.PdfDocument(pdf)[0].render(scale=300 / 72, grayscale=True).to_pil().convert("L"))
    run = page.shape[1] // 60
    printed = clean.find_staves(page, run)
    shot = tmp / "photo.jpg"
    Image.fromarray(photograph(page)).save(shot, quality=85)
    out = np.asarray(photos.load(shot))
    found = clean.find_staves(out, out.shape[1] // 60)
    space = np.median([(b - t) / 4 for t, b, _, _ in found]) if found else 1
    # each staff's top line, followed along it: how far it strays from level
    stray = max((np.ptp([s[1] for s in samples]) for samples in clean.staff_samples(out, out.shape[1] // 60, out.shape[1] // 30)
                 if len(samples) > 3), default=99)
    checks = {
        f"test page has staves ({len(printed)})": len(printed) >= 2,
        f"every staff kept ({len(found)} of {len(printed)})": len(found) == len(printed),
        "table cropped away": out.shape[0] / out.shape[1] < 1.4,
        f"staves level (top line strays {stray:.1f} px, a space is {space:.1f})": stray < 0.5 * space,
    }
    # The far end of a photo taken at an angle is out of focus: its staff lines a soft gray
    # that the cut to black and white loses (and with them the line), the rest sharp.
    import omr
    t0, b0, l0, r0 = printed[0]
    sp0 = (b0 - t0) / 4
    y0, y1 = int(t0 - 2 * sp0), int(b0 + 2 * sp0)
    soft = np.vstack([page, page]).astype(np.float32)   # (four staves: one soft is a page's few)
    soft[y0:y1] = 255 - (255 - ndimage.gaussian_filter(soft[y0:y1], 2.5)) * 0.55
    black = np.asarray(omr._binarize(soft.clip(0, 255).astype(np.uint8), picture=True).convert("L")) < 128
    kept = min(black[int(round(t0 + k * sp0)) - 2:int(round(t0 + k * sp0)) + 3, int(l0):int(r0)].any(axis=0).mean()
               for k in range(5))
    checks[f"an out-of-focus staff's lines kept whole in black and white ({kept:.2f} of their length)"] = kept >= 0.9
    # A staff found in the middle of a curled page is followed out to both its ends, past notes
    # and rests in its spaces, its lines closing up where the page curls away.
    ink, top, gap = curled_staff()
    run = ink.shape[1] // 60
    followed = photos._follow(ink, [(float(x), float(top[x]), float(top[x] + 4 * gap[x]))
                                    for x in range(700, 901, 2 * run)], run)
    end = max(followed)
    off = abs(end[2] - (top[int(end[0])] + 4 * gap[int(end[0])]))
    checks[f"a curled staff followed to its ends ({min(followed)[0]:.0f}-{end[0]:.0f} of 0-1600, "
           f"bottom line {off:.1f} px off)"] = min(followed)[0] < 100 and end[0] > 1500 and off < 3
    for name, ok in checks.items():
        print(("ok    " if ok else "FAIL  ") + name)
    if not all(checks.values()):
        sys.exit(1)
