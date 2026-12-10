"""Photos or scans of sheet music (from a phone camera, say) -> a PDF the reader can take.

A phone photo is unevenly lit: one corner darker than another, a shadow from the hand.
That gray would read as ink, so each photo is flattened first: the paper's brightness is
estimated everywhere (the notes removed by a gray closing, then blurred) and divided out,
leaving black ink on white paper. Each image becomes one Letter-width page.
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage

try:  # iPhone photos (HEIC); optional
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff", ".bmp")
WIDTH = 2550  # pixels across a page: Letter width at 300 dpi, what the reader is tuned for


def flatten(gray: np.ndarray) -> np.ndarray:
    """Black ink on white paper, however the page was lit."""
    small = np.asarray(Image.fromarray(gray).resize((gray.shape[1] // 4, gray.shape[0] // 4), Image.BILINEAR),
                       dtype=np.float32)
    # Paper brightness: close over anything darker and smaller than a few staff spaces
    # (notes, stems, lines of text), then smooth.
    size = max(5, small.shape[1] // 60)
    paper = ndimage.gaussian_filter(ndimage.grey_closing(small, size=(size, size)), size)
    paper = np.asarray(Image.fromarray(paper).resize((gray.shape[1], gray.shape[0]), Image.BILINEAR), dtype=np.float32)
    flat = gray.astype(np.float32) / np.maximum(paper, 1) * 255
    # Stretch: paper to white, the darkest ink to black.
    ink = np.percentile(flat, 0.5)
    flat = (flat - ink) / max(235 - ink, 1) * 255
    flat = np.clip(flat, 0, 255).astype(np.uint8)
    # Only the sheet: a photo often shows the table around it (darker than paper).
    box = _sheet(paper)
    return flat[box[1]:box[3], box[0]:box[2]] if box else flat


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
    return page.resize((WIDTH, round(page.height * WIDTH / page.width)), Image.LANCZOS)


def to_pdf(images: list[Path], out: Path) -> Path:
    """The pictures, in order, as the pages of one PDF at 300 dpi."""
    pages = [load(p) for p in images]
    pages[0].save(out, "PDF", resolution=300.0, save_all=True, append_images=pages[1:])
    return out
