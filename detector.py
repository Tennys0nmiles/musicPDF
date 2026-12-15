"""The trained symbol detector (dev/detector) on a page image: the signs a scan or a photo
shows, as pdftext.PdfText.music gives them for a born-digital PDF.

    found = page(gray)      # gray: uint8 page, dark ink on light paper
    found.signs             # [(x0, y0, x1, y1, code, score)]: code a SMuFL code point
    found.space             # the page's staff space, in its pixels
    found.masks             # {name: bool array}: the strokes no sign stands for (stems, beams,
                            # ties and slurs, ledger and staff lines, barlines), on the
                            # network's grid: page pixel (x, y) is cell (y * found.cell, x * found.cell)

The page is scaled so a staff space is the size the network learned (detector.json beside
the model gives it, with the classes), run in overlapping tiles, and each sign is kept from
the tile whose middle is nearest it. Needs onnxruntime; without it (or the model) the app
goes on without the detector: page() gives None.
"""
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

HERE = Path(__file__).resolve().parent
MODEL = HERE / "detector.onnx"
TILE = 1024      # pixels, a multiple of 32 (the network halves the size five times)
MARGIN = 96      # tiles overlap by twice this: eight staff spaces of context each side
THRESHOLD = 0.3


@dataclass
class Found:
    signs: list = field(default_factory=list)
    space: float = 0.0
    masks: dict = field(default_factory=dict)
    cell: float = 0.0    # mask cells per page pixel


@lru_cache(maxsize=1)
def _session():
    try:
        import onnxruntime as ort
    except ImportError:
        return None
    if not MODEL.exists():
        return None
    meta = json.loads(MODEL.with_suffix(".json").read_text())
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 2
    opt.inter_op_num_threads = 1
    return ort.InferenceSession(str(MODEL), opt, providers=["CPUExecutionProvider"]), meta


def available() -> bool:
    return _session() is not None


def page(gray: np.ndarray, space: float | None = None) -> Found | None:
    """What the network finds on one page (space: its staff space in pixels, if known);
    None when there is no detector."""
    got = _session()
    if got is None:
        return None
    session, meta = got
    if space is None:
        from reader.staves import binarize, run_lengths
        space = run_lengths(binarize(gray))[1]
    if not space or space < 3:
        return Found()
    k = meta["sp"] / space
    h, w = gray.shape
    H, W = max(round(h * k), 32), max(round(w * k), 32)
    small = np.asarray(Image.fromarray(gray).resize((W, H), Image.BILINEAR), np.float32)
    out = Found(space=space, cell=k / meta["stride"])
    signs, masks = _tiles(session, meta, 1 - small / 255.0)
    out.masks = dict(zip(meta["masks"], masks))
    for c, cx, cy, bw, bh, s in signs:
        code = meta["codes"][c]
        if code:
            out.signs.append(((cx - bw / 2) / k, (cy - bh / 2) / k, (cx + bw / 2) / k, (cy + bh / 2) / k, code, s))
    out.signs = _one_head(out.signs, space)
    return out


HEADS = (0xE0A0, 0xE0FF)


def _one_head(signs: list, space: float) -> list:
    """Heads of different shapes found at one place are one head, of the likelier shape,
    scored by their sum: on an old print the network may split a head between black and
    half (0.48 and 0.47), each under the score a sign is taken from, though it is sure there
    is a head. (Two heads are never so close: a step apart is half a staff space.)"""
    heads = sorted((g for g in signs if HEADS[0] <= g[4] <= HEADS[1]), key=lambda g: -g[5])
    rest = [g for g in signs if not HEADS[0] <= g[4] <= HEADS[1]]
    kept: list[list] = []
    for g in heads:
        x, y = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        same = next((o for o in kept if abs(o[6] - x) < 0.3 * space and abs(o[7] - y) < 0.3 * space), None)
        if same is None:
            kept.append([*g, x, y])
        else:
            same[5] = min(1.0, same[5] + g[5])
    return rest + [tuple(o[:6]) for o in kept]


def _tiles(session, meta, ink: np.ndarray) -> tuple[list, np.ndarray]:
    H, W = ink.shape
    s, sp = meta["stride"], meta["sp"]
    ph, pw = max(H, TILE), max(W, TILE)
    pad = np.zeros((ph, pw), np.float32)
    pad[:H, :W] = ink
    ys, xs = _origins(ph), _origins(pw)
    cy_t, cx_t = np.array(ys) + TILE / 2, np.array(xs) + TILE / 2
    masks = np.zeros((len(meta["masks"]), ph // s, pw // s), bool)
    signs = []
    for ty in ys:
        for tx in xs:
            heat, reg, mk = session.run(None, {"ink": pad[None, None, ty:ty + TILE, tx:tx + TILE]})[:3]
            p = 1 / (1 + np.exp(-np.clip(heat[0], -60, 60)))
            peak = (ndimage.maximum_filter(p, size=(1, 3, 3)) == p) & (p >= THRESHOLD)
            c, y, x = np.nonzero(peak)
            r = reg[0][:, y, x]
            px, py = (x + r[0]) * s + tx, (y + r[1]) * s + ty
            # the tile whose middle is nearest owns the sign
            own = (np.abs(cx_t[None, :] - px[:, None]).argmin(1) == xs.index(tx)) & \
                  (np.abs(cy_t[None, :] - py[:, None]).argmin(1) == ys.index(ty)) & (px < W) & (py < H)
            bw, bh = np.exp(r[2]) * sp, np.exp(r[3]) * sp
            signs += list(zip(c[own].tolist(), px[own].tolist(), py[own].tolist(), bw[own].tolist(),
                              bh[own].tolist(), p[c, y, x][own].tolist()))
            # masks: the same rule, cell by cell
            gy = np.arange(TILE // s) * s + ty + s / 2
            gx = np.arange(TILE // s) * s + tx + s / 2
            sel = np.ix_(np.abs(cy_t[None, :] - gy[:, None]).argmin(1) == ys.index(ty),
                         np.abs(cx_t[None, :] - gx[:, None]).argmin(1) == xs.index(tx))
            block = masks[:, ty // s:(ty + TILE) // s, tx // s:(tx + TILE) // s]
            for i in range(len(block)):
                block[i][sel] = mk[0, i][sel] > 0
    return signs, masks[:, :(H + s - 1) // s, :(W + s - 1) // s]


def _origins(n: int) -> list[int]:
    """Tile starts along a side n long (n >= TILE): overlapping by 2 * MARGIN, the last flush."""
    step = TILE - 2 * MARGIN
    out = list(range(0, max(n - TILE, 0) + 1, step))
    if out[-1] + TILE < n:
        out.append(n - TILE)
    return out
