"""The trained symbol detector on a page image: what it finds, in the page's own pixels.

    d = Detector(Path("detector.onnx"))       # classes.json beside it (train.py writes both)
    found = d.page(gray)                      # gray: uint8 page, dark ink on light paper
    found.signs   # (x0, y0, x1, y1, code, score): code a SMuFL code point, as
                  # pdftext.PdfText.music gives them for a born-digital PDF
    found.masks   # {name: bool array at half the page's size}: staff lines, stems, beams...

The page is scaled so a staff space is classes.SP pixels (the size the network learned),
run in overlapping tiles, and each symbol is kept from the tile whose middle is nearest it.

    python detect.py MODEL PAGE.png [OUT.png]      (OUT.png: the page with what was found)
"""
import json, sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent.parent)]
from classes import CLASS_CODE, NAMES  # noqa: E402

TILE = 1024      # pixels, a multiple of 32 (the network halves the size five times)
MARGIN = 96      # tiles overlap by twice this: eight staff spaces of context each side


@dataclass
class Found:
    signs: list = field(default_factory=list)
    masks: dict = field(default_factory=dict)
    space: float = 0.0     # the page's staff space, in its pixels


class Detector:
    def __init__(self, model: Path, threads: int = 2, threshold: float = 0.3):
        import onnxruntime as ort
        meta = json.loads((model.parent / "classes.json").read_text())
        if meta["symbols"] != NAMES:
            raise ValueError(f"{model}: trained with other classes than classes.py's")
        self.sp, self.stride, self.mask_names = meta["sp"], meta["stride"], meta["masks"]
        self.threshold = threshold
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = threads
        opt.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model), opt, providers=["CPUExecutionProvider"])

    def page(self, gray: np.ndarray, space: float | None = None) -> Found:
        """What the network finds on one page (space: its staff space in pixels, if known)."""
        if space is None:
            from reader.staves import binarize, run_lengths
            space = run_lengths(binarize(gray))[1]
        if not space or space < 3:
            return Found()
        k = self.sp / space
        h, w = gray.shape
        H, W = max(round(h * k), 32), max(round(w * k), 32)
        small = np.asarray(Image.fromarray(gray).resize((W, H), Image.BILINEAR), np.float32)
        ink = 1 - small / 255.0
        signs, masks = self._tiles(ink)
        out = Found(space=space)
        for c, cx, cy, bw, bh, s in signs:
            code = CLASS_CODE[c]
            if code:
                out.signs.append(((cx - bw / 2) / k, (cy - bh / 2) / k, (cx + bw / 2) / k, (cy + bh / 2) / k,
                                  code, float(s)))
        # masks back at half the page's own size
        for name, m in zip(self.mask_names, masks):
            out.masks[name] = np.asarray(Image.fromarray(m).resize((max(w // 2, 1), max(h // 2, 1)), Image.NEAREST)) > 0
        return out

    def _tiles(self, ink: np.ndarray):
        H, W = ink.shape
        s = self.stride
        ph, pw = max(H, TILE), max(W, TILE)
        pad = np.zeros((ph, pw), np.float32)
        pad[:H, :W] = ink
        ys, xs = _origins(ph), _origins(pw)
        cy_t, cx_t = np.array(ys) + TILE / 2, np.array(xs) + TILE / 2
        masks = np.zeros((len(self.mask_names), ph // s, pw // s), np.uint8)
        signs = []
        for ty in ys:
            for tx in xs:
                hm, reg, mk = self.session.run(None, {"ink": pad[None, None, ty:ty + TILE, tx:tx + TILE]})
                p = 1 / (1 + np.exp(-hm[0]))
                peak = (ndimage.maximum_filter(p, size=(1, 3, 3)) == p) & (p >= self.threshold)
                c, y, x = np.nonzero(peak)
                r = reg[0][:, y, x]
                px, py = (x + r[0]) * s + tx, (y + r[1]) * s + ty
                # the tile whose middle is nearest owns the symbol
                own = (np.abs(cx_t[None, :] - px[:, None]).argmin(1) == xs.index(tx)) & \
                      (np.abs(cy_t[None, :] - py[:, None]).argmin(1) == ys.index(ty)) & (px < W) & (py < H)
                bw, bh = np.exp(r[2]) * self.sp, np.exp(r[3]) * self.sp
                signs += list(zip(c[own].tolist(), px[own].tolist(), py[own].tolist(), bw[own].tolist(),
                                  bh[own].tolist(), p[c, y, x][own].tolist()))
                # masks: the same rule, cell by cell
                gy = np.arange(TILE // s) * s + ty + s / 2
                gx = np.arange(TILE // s) * s + tx + s / 2
                oy = np.abs(cy_t[None, :] - gy[:, None]).argmin(1) == ys.index(ty)
                ox = np.abs(cx_t[None, :] - gx[:, None]).argmin(1) == xs.index(tx)
                sel = np.ix_(oy, ox)
                block = masks[:, ty // s:(ty + TILE) // s, tx // s:(tx + TILE) // s]
                for i in range(len(self.mask_names)):
                    block[i][sel] = (mk[0, i][sel] > 0).astype(np.uint8)
        return signs, masks[:, :(H + s - 1) // s, :(W + s - 1) // s]


def _origins(n: int) -> list[int]:
    """Tile starts along a side n long (n >= TILE): overlapping by 2 * MARGIN, the last flush."""
    step = TILE - 2 * MARGIN
    out = list(range(0, max(n - TILE, 0) + 1, step))
    if out[-1] + TILE < n:
        out.append(n - TILE)
    return out


def main():
    from PIL import ImageDraw
    model, src = Path(sys.argv[1]), Path(sys.argv[2])
    gray = np.asarray(Image.open(src).convert("L"))
    import time
    t = time.time()
    found = Detector(model).page(gray)
    print(f"{len(found.signs)} signs, staff space {found.space:.1f} px, {time.time() - t:.1f} s")
    counts = {}
    for g in found.signs:
        counts[g[4]] = counts.get(g[4], 0) + 1
    print({NAMES[CLASS_CODE.index(c)]: n for c, n in sorted(counts.items(), key=lambda kv: -kv[1])})
    if len(sys.argv) > 3:
        im = Image.fromarray(gray).convert("RGB")
        d = ImageDraw.Draw(im)
        for x0, y0, x1, y1, code, s in found.signs:
            d.rectangle([x0, y0, x1, y1], outline=(255, 0, 160))
        im.save(sys.argv[3])


if __name__ == "__main__":
    main()
