"""Reading printed text from a picture of one line: our own OCR.

1. The line is cut into marks (connected ink); marks stacked over each other (the dot
   of an i, an accent, the halves of a colon) are one character.
2. A mark much wider than its height, or one the network calls "not one character",
   is several letters touching ("rn", "ff"): cuts are tried where the ink is thinnest,
   and the few splits whose pieces look most like letters are kept, likeliest first.
3. Each character is recognized by a small neural network (ocr_model.npz, trained by
   dev/train_ocr.py on letters rendered in many typefaces, blurred and thickened like
   print): its shape scaled into a 20x20 box, plus its size and height against the
   line's baseline and capital height, which tell "o" from "O" and "," from "'".
4. Gaps wider than about a third of the capital height separate words.

Callers that know what to expect (a chord symbol, a dictionary word) pick among each
character's runners-up, and each mark's other splits, with `best`.
"""
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

HERE = Path(__file__).resolve().parent
MODEL = HERE / "ocr_model.npz"
BOX = 20


@dataclass
class Char:
    x0: int
    x1: int
    options: list[tuple[str, float]]   # (character, probability), best first
    weight: float = 0.0                 # log of how much the network thinks it is any allowed letter

    @property
    def text(self) -> str:
        return self.options[0][0]


@dataclass
class Word:
    chars: list[Char] = field(default_factory=list)                 # as read
    marks: list[list[list[Char]]] = field(default_factory=list)     # per mark: its splits, likeliest first

    @property
    def text(self) -> str:
        return _ligatures("".join(c.text for c in self.chars))

    @property
    def x0(self) -> int:
        return self.chars[0].x0

    @property
    def x1(self) -> int:
        return self.chars[-1].x1

    @property
    def confidence(self) -> float:
        return float(np.prod([c.options[0][1] for c in self.chars]) ** (1 / max(len(self.chars), 1)))


def _ligatures(s: str) -> str:
    return s.replace("''", '"').replace("’’", "”").replace("‘‘", "“").replace(",,", "„")


@lru_cache(maxsize=1)
def _model():
    d = np.load(MODEL, allow_pickle=False)
    return {k: d[k] for k in d.files}


def features(mask: np.ndarray, top: float, bottom: float, baseline: float, cap: float) -> np.ndarray:
    """A character's description: its shape in a BOX x BOX square (aspect kept, centered)
    and four numbers for its size and place on the line, in capital heights."""
    h, w = mask.shape
    side = max(h, w)
    sq = np.zeros((side, side), np.float32)
    sq[(side - h) // 2:(side - h) // 2 + h, (side - w) // 2:(side - w) // 2 + w] = mask
    img = np.asarray(Image.fromarray((sq * 255).astype(np.uint8)).resize((BOX, BOX), Image.BILINEAR), np.float32) / 255
    geo = np.array([h / cap, w / cap, (baseline - top) / cap, (baseline - bottom) / cap], np.float32)
    return np.concatenate([img.ravel(), geo])


def classify(feats: np.ndarray) -> np.ndarray:
    """Probabilities over the model's characters, one row per feature row."""
    m = _model()
    x = (feats - m["mean"]) / m["std"]
    h = np.maximum(x @ m["w1"] + m["b1"], 0)
    h = np.maximum(h @ m["w2"] + m["b2"], 0)
    z = h @ m["w3"] + m["b3"]
    z -= z.max(1, keepdims=True)
    p = np.exp(z)
    return p / p.sum(1, keepdims=True)


JUNK = "\x00"   # the model's answer for "not one character" (letters touching)


@lru_cache(maxsize=1)
def alphabet() -> list[str]:
    return [str(c) or JUNK for c in _model()["chars"]]     # (numpy drops the \x00)


# ------------------------------------------------------------------ the line

def _binarize(img: np.ndarray) -> np.ndarray:
    """Ink as True. Accepts a boolean mask (ink True) or a grey image (ink dark)."""
    if img.dtype == bool:
        return img
    g = img.astype(np.float32)
    if g.ndim == 3:
        g = g.mean(2)
    hist = np.histogram(g, 64, (0, 256))[0].astype(float)
    centers = np.arange(64) * 4 + 2
    best, t = -1, 128
    for k in range(1, 64):     # Otsu
        w0, w1 = hist[:k].sum(), hist[k:].sum()
        if not w0 or not w1:
            continue
        m0, m1 = (hist[:k] * centers[:k]).sum() / w0, (hist[k:] * centers[k:]).sum() / w1
        v = w0 * w1 * (m0 - m1) ** 2
        if v > best:
            best, t = v, k * 4
    return g < min(t, 200)


@dataclass
class _Mark:
    x0: int
    x1: int
    y0: int
    y1: int
    mask: np.ndarray            # ink, cropped to the box


def _marks(ink: np.ndarray) -> list[_Mark]:
    lab, n = ndimage.label(ink, np.ones((3, 3)))
    marks = []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None:
            continue
        m = lab[sl] == i
        # A small piece cut off by the picture's top or bottom edge (the tail of a j or g
        # under the next letter) is not a character: merged with that letter it reads as q.
        h = sl[0].stop - sl[0].start
        if (sl[0].start == 0 or sl[0].stop == ink.shape[0]) and h < 0.3 * ink.shape[0]:
            continue
        marks.append(_Mark(sl[1].start, sl[1].stop, sl[0].start, sl[0].stop, m))
    marks.sort(key=lambda m: m.x0)
    # Marks over one another are one character (i, j, accents, :, ;, %, ", =).
    out: list[_Mark] = []
    for m in marks:
        prev = out[-1] if out else None
        if prev is not None:
            ov = min(prev.x1, m.x1) - max(prev.x0, m.x0)
            # (an italic i's dot sits up and to the right of its slanted stem: a small mark
            # wholly above a taller one, overlapping it at all, is its dot or accent)
            small, big = (m, prev) if m.y1 - m.y0 < prev.y1 - prev.y0 else (prev, m)
            dot = ov > 0 and small.y1 <= big.y0 + 1 and small.y1 - small.y0 <= 0.35 * (big.y1 - big.y0) \
                and small.x1 - small.x0 <= 0.6 * (big.y1 - big.y0)
            if ov > 0.5 * min(prev.x1 - prev.x0, m.x1 - m.x0) or dot:
                x0, x1, y0, y1 = min(prev.x0, m.x0), max(prev.x1, m.x1), min(prev.y0, m.y0), max(prev.y1, m.y1)
                mask = np.zeros((y1 - y0, x1 - x0), bool)
                for q in (prev, m):
                    mask[q.y0 - y0:q.y1 - y0, q.x0 - x0:q.x1 - x0] |= q.mask
                out[-1] = _Mark(x0, x1, y0, y1, mask)
                continue
        out.append(m)
    return out


def _metrics(marks: list[_Mark]) -> tuple[float, float]:
    """(baseline y, capital height) of a line, from its marks."""
    hs = np.array([m.y1 - m.y0 for m in marks], float)
    cap = float(np.percentile(hs, 80)) if len(hs) else 10.0
    tall = [m for m in marks if m.y1 - m.y0 > 0.45 * cap] or marks
    baseline = float(np.median([m.y1 for m in tall]))
    # Descender letters (g, p, y) end below the line: take the lower quartile of the bottoms
    # when they spread.
    bottoms = np.array([m.y1 for m in tall], float)
    if len(bottoms) > 3 and bottoms.max() - np.percentile(bottoms, 25) > 0.15 * cap:
        baseline = float(np.percentile(bottoms, 35))
    return baseline, max(cap, 4.0)


def _cuts(mask: np.ndarray, cap: float) -> list[int]:
    """Columns where letters may touch: thin ink, at least a narrow letter apart."""
    col = mask.sum(0).astype(float)
    w = mask.shape[1]
    cand = []
    lo = max(2, int(0.15 * cap))
    for x in range(lo, w - lo):
        if col[x] <= col[max(0, x - 2):x + 3].min() and col[x] <= max(2.0, 0.3 * cap):
            if not cand or x - cand[-1] >= lo:
                cand.append(x)
            elif col[x] < col[cand[-1]]:
                cand[-1] = x
    return cand[:8]


def read_line(img: np.ndarray, allowed: str | None = None, space: float = 0.33,
              letter_cost: float = 0.7) -> list[Word]:
    """The words on a picture of one line of text. `allowed`: the only characters it may
    contain (others are never guessed). `space`: the gap, in capital heights, that
    separates words. `letter_cost`: how reluctantly touching letters are split apart
    (a log-probability per letter): fragments of one letter often read confidently as
    narrower ones (m as "rn", D as "I)"), and two touching letters as one (/E as m)."""
    ink = _binarize(img)
    marks = [m for m in _marks(ink) if m.mask.sum() >= 3]
    if not marks:
        return []
    baseline, cap = _metrics(marks)
    marks = [m for m in marks if (m.y1 - m.y0) > 0.08 * cap or (m.x1 - m.x0) > 0.15 * cap]
    chars = alphabet()
    keep = np.array([allowed is None or c in allowed for c in chars])
    junk = chars.index(JUNK)

    def probs(pieces: list[tuple[np.ndarray, int, int]]) -> np.ndarray:
        f = np.stack([features(pm, py0, py1, baseline, cap) for pm, py0, py1 in pieces])
        p = classify(f)
        return p

    def char(x0: int, x1: int, p: np.ndarray) -> Char:
        p = p * keep
        p[junk] = 0
        total = p.sum()
        p = p / total if total > 0 else p
        top = np.argsort(-p)[:4]
        return Char(x0, x1, [(chars[k], float(p[k])) for k in top if p[k] > 0.0005] or [("?", 0.0)],
                    float(np.log(total + 1e-6)))

    out: list[tuple[int, int, list[list[Char]]]] = []    # per mark: x0, x1, splits
    for m in marks:
        w = m.x1 - m.x0
        whole = probs([(m.mask, m.y0, m.y1)])[0]
        splits = [[(m.x0, m.x1, whole)]]
        if whole[junk] > 0.3 or (w > 0.95 * cap and w > 1.15 * (m.y1 - m.y0)):
            splits = _split(m, cap, probs, keep, junk, whole, letter_cost) or splits
        out.append((m.x0, m.x1, [[char(*piece) for piece in sp] for sp in splits]))
    # Words: split at wide gaps.
    words: list[Word] = []
    for x0, x1, splits in out:
        if words and x0 - words[-1].chars[-1].x1 < space * cap:
            words[-1].chars += splits[0]
            words[-1].marks.append(splits)
        else:
            words.append(Word(list(splits[0]), [splits]))
    return words


def _split(m: _Mark, cap: float, probs, keep, junk, whole: np.ndarray, cost: float, k: int = 5):
    """The k likeliest ways to read a mark as one or several touching letters, best first,
    each a list of (x0, x1, probabilities); None if it cannot be cut."""
    cuts = [0] + _cuts(m.mask, cap) + [m.mask.shape[1]]
    if len(cuts) <= 2:
        return None
    n = len(cuts)
    pieces, index = [], {}
    for i in range(n - 1):
        # pieces up to the widest letter (an M or W is about 1.4 capital heights)
        for j in [j for j in range(i + 1, n) if j == i + 1 or cuts[j] - cuts[i] <= 1.7 * cap]:
            if (i, j) == (0, n - 1):
                continue
            sub = m.mask[:, cuts[i]:cuts[j]]
            rows = np.nonzero(sub.any(1))[0]
            if not len(rows):
                continue
            index[(i, j)] = len(pieces)
            pieces.append((sub[rows[0]:rows[-1] + 1], m.y0 + rows[0], m.y0 + rows[-1] + 1))
    P = probs(pieces) if pieces else np.zeros((0, len(whole)))
    letter = lambda p: float(np.log(np.delete(p * keep, junk).max() + 1e-6)) - cost
    score = {ij: letter(P[k_]) for ij, k_ in index.items()}
    best: dict[int, list] = {0: [(0.0, [])]}
    for j in range(1, n):
        cand = [(sc + score[(i, j)], path + [(i, j)]) for i in range(j) if (i, j) in score for sc, path in best.get(i, [])]
        if cand:
            best[j] = sorted(cand, key=lambda c: -c[0])[:k]
    ways = [(letter(whole), [(m.x0, m.x1, whole)])]
    ways += [(sc, [(m.x0 + cuts[i], m.x0 + cuts[j], P[index[(i, j)]]) for i, j in path]) for sc, path in best.get(n - 1, [])]
    ways.sort(key=lambda w: -w[0])
    return [w for _, w in ways[:k]]


def read_text(img: np.ndarray, allowed: str | None = None) -> str:
    return " ".join(w.text for w in read_line(img, allowed))


def best(words: list[Word], accept, cost: float = 0.7, beam: int = 120, reach: float = 9.0) -> str | None:
    """The likeliest reading of these words (each character from its runners-up, each mark
    split any of the kept ways) that `accept` takes; None if it takes none, or only
    readings more than `reach` (log-probability) less likely than the likeliest."""
    paths = [("", 0.0)]
    for n, w in enumerate(words):
        if n:
            paths = [(s + " ", lp) for s, lp in paths]
        for splits in w.marks:
            nxt = []
            for sp in splits:
                sub = [("", 0.0)]
                for c in sp:
                    sub = sorted(((t + ch, lt + c.weight + np.log(max(p, 1e-6)) - cost) for t, lt in sub
                                  for ch, p in c.options), key=lambda x: -x[1])[:12]
                nxt += [(s + t, lp + lt) for s, lp in paths for t, lt in sub]
            nxt.sort(key=lambda x: -x[1])
            paths = nxt[:beam]
    for s, lp in paths:
        if lp < paths[0][1] - reach:
            break
        s = _ligatures(s)
        if accept(s):
            return s
    return None