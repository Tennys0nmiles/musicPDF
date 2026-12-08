#!/usr/bin/env python3
"""Train ocr.py's character recognizer: render every character in the typefaces found on
this computer (serif, sans, italic, bold), roughen them like print and scans (blur, ink
spread, threshold), and fit a small neural network. Writes ocr_model.npz (the weights;
no font is copied). About a minute on a laptop.

    .venv/bin/python dev/train_ocr.py [--fonts N] [--epochs N]
"""
import argparse, glob, sys, time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import ocr  # noqa: E402
from engraver import glyphs  # noqa: E402

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
PUNCT = ".,;:'\"!?-()&/#+*%[]=_"
ACCENTED = "éèêàáâäçíîïñóôöúûüÉ"
MUSIC = "♯♭♮"
CHARS = LETTERS + PUNCT + ACCENTED + MUSIC + "\x00"     # \x00: not one character
TOUCHING = ["fl", "fi", "ff", "ft", "fr", "rn", "ri", "rt", "ry", "rv", "tt", "ir", "in", "ll", "li", "il", "nt",
            "ry", "vy", "wy", "yi", "gi", "gh", "Th", "Wh", "To", "Te", "ar", "or", "er", "ur", "re", "ra", "fe", "fo",
            # slash chords print tight: Fm/Eb, C/G
            "m/", "/A", "/B", "/C", "/D", "/E", "/F", "/G", "7/", "9/", ")/"]
SAME = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-"}

# Latin text typefaces of the kinds printed music uses: Times/Century/Palatino-like serifs,
# Helvetica/Gill-like sans, a typewriter face; upright, italic and bold.
PATTERNS = ["urw-base35/NimbusRoman-*.otf", "urw-base35/NimbusSans-*.otf", "urw-base35/NimbusSansNarrow-Regular.otf",
            "urw-base35/C059-*.otf", "urw-base35/P052-*.otf", "urw-base35/URWBookman-*.otf",
            "urw-base35/URWGothic-*.otf", "urw-base35/NimbusMonoPS-Regular.otf", "urw-base35/NimbusMonoPS-Bold.otf",
            "dejavu/DejaVuSans.ttf", "dejavu/DejaVuSans-Bold.ttf", "dejavu/DejaVuSans-Oblique.ttf",
            "dejavu/DejaVuSerif.ttf", "dejavu/DejaVuSerif-Bold.ttf", "dejavu/DejaVuSerif-Italic.ttf",
            "dejavu/DejaVuSansCondensed.ttf", "liberation/LiberationSans-*.ttf", "liberation/LiberationSerif-*.ttf",
            "liberation/LiberationMono-Regular.ttf", "lato/Lato-Regular.ttf", "lato/Lato-Bold.ttf",
            "lato/Lato-Italic.ttf", "lato/Lato-Light.ttf", "ubuntu/Ubuntu-R.ttf", "ubuntu/Ubuntu-B.ttf",
            "ubuntu/Ubuntu-RI.ttf", "noto/NotoSerif-Regular.ttf", "noto/NotoSerif-Bold.ttf", "noto/NotoSerif-Italic.ttf",
            "noto/NotoSans-Regular.ttf", "noto/NotoSans-Bold.ttf", "noto/NotoSans-Italic.ttf"]
LM = ["lmroman10-regular", "lmroman10-italic", "lmroman10-bold", "lmsans10-regular", "lmsans10-bold", "lmsans10-oblique"]


def fonts(limit: int) -> list[str]:
    files = []
    for pat in PATTERNS:
        files += sorted(glob.glob(f"/usr/share/fonts/**/{pat.split('/')[-1]}", recursive=True))
    files += [f"/usr/share/texmf/fonts/opentype/public/lm/{n}.otf" for n in LM]
    files = [f for f in dict.fromkeys(files) if Path(f).exists()]
    return files[:limit]


def has_glyph(font, ch: str, missing) -> bool:
    m = font.getmask(ch)
    if m.getbbox() is None:
        return False
    return bytes(m) != missing


def render(font, text: str, rng) -> tuple[np.ndarray, int, int, float, float] | None:
    """Ink mask of `text`, its top and bottom row, the baseline row and capital height."""
    size = font.size
    W, H = int(size * (1.6 + 0.9 * len(text))), int(size * 2.4)
    base = int(size * 1.6)
    im = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(im)
    d.text((size // 3, base), text, font=font, fill=255, anchor="ls")
    cap = float(-font.getbbox("H", anchor="ls")[1])
    if rng.random() < 0.7:
        im = im.filter(ImageFilter.GaussianBlur(rng.uniform(0.2, 0.9) * size / 28))
    a = np.asarray(im, np.float32) / 255
    if rng.random() < 0.3:
        a = a + rng.normal(0, 0.08, a.shape)
    mask = a > rng.uniform(0.3, 0.65)
    if not mask.any():
        return None
    rows = np.nonzero(mask.any(1))[0]
    cols = np.nonzero(mask.any(0))[0]
    crop = mask[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    return crop, rows[0], rows[-1] + 1, base, cap


def sample(font, ch: str, rng):
    r = render(font, ch, rng)
    if r is None:
        return None
    crop, top, bottom, base, cap = r
    cap_j = cap * rng.uniform(0.9, 1.1)
    base_j = base + rng.normal(0, 0.03 * cap)
    return ocr.features(crop.astype(np.float32), top, bottom, base_j, cap_j)


def music_sample(alter: int, rng):
    """Sharps, flats and naturals as engraved music symbols (ours), at chord-symbol size."""
    g = glyphs.ACCIDENTALS[alter]
    k = rng.uniform(5, 14)                  # pixels per staff space
    cap = k * rng.uniform(2.6, 3.6)         # letters beside them
    pts = [p for poly in g.polys for p in poly]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    W, H = int((max(xs) - min(xs)) * k + 8), int((max(ys) - min(ys)) * k + 8)
    im = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(im)
    for poly in g.polys:
        d.polygon([((x - min(xs)) * k + 4, (y - min(ys)) * k + 4) for x, y in poly], fill=255)
    if rng.random() < 0.6:
        im = im.filter(ImageFilter.GaussianBlur(rng.uniform(0.2, 0.8)))
    mask = np.asarray(im) > rng.uniform(80, 170)
    rows = np.nonzero(mask.any(1))[0]
    cols = np.nonzero(mask.any(0))[0]
    crop = mask[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    # placed as in a chord symbol: its foot near the letters' baseline, often a little raised
    return ocr.features(crop.astype(np.float32), 0, crop.shape[0], crop.shape[0] - rng.uniform(-0.1, 0.35) * cap, cap)


def dataset(font_files, rng, per_font: int):
    X, Y = [], []
    for fi, f in enumerate(font_files):
        for size in rng.choice(np.arange(16, 64), per_font, replace=False):
            try:
                font = ImageFont.truetype(f, int(size))
            except OSError:
                continue
            missing = bytes(font.getmask("￿"))
            for ci, ch in enumerate(CHARS[:-1]):
                if ch in MUSIC:
                    continue
                if not has_glyph(font, ch, missing):
                    continue
                s = sample(font, ch, rng)
                if s is not None:
                    X.append(s); Y.append(ci)
            for src, dst in SAME.items():
                if has_glyph(font, src, missing):
                    s = sample(font, src, rng)
                    if s is not None:
                        X.append(s); Y.append(CHARS.index(dst))
            # not one character: touching pairs
            for k in range(30):   # half of them pairs that print touching (fl, rn, ri, tt...)
                pair = TOUCHING[rng.integers(len(TOUCHING))] if k % 2 else "".join(rng.choice(list(LETTERS[:62]), 2))
                r = render(font, pair, rng)
                if r is None:
                    continue
                crop, top, bottom, base, cap = r
                X.append(ocr.features(crop.astype(np.float32), top, bottom, base, cap)); Y.append(len(CHARS) - 1)
        print(f"  {fi + 1}/{len(font_files)} {Path(f).name}", flush=True)
    for _ in range(300 * per_font // 3):
        alter = int(rng.choice([1, -1, 0]))
        X.append(music_sample(alter, rng)); Y.append(CHARS.index({1: "♯", -1: "♭", 0: "♮"}[alter]))
    return np.array(X, np.float32), np.array(Y)


def train(X, Y, classes: int, epochs: int, rng):
    mean, std = X.mean(0), X.std(0) + 1e-3
    Xn = (X - mean) / std
    sizes = [X.shape[1], 384, 256, classes]
    W = [rng.normal(0, np.sqrt(2 / a), (a, b)).astype(np.float32) for a, b in zip(sizes, sizes[1:])]
    B = [np.zeros(b, np.float32) for b in sizes[1:]]
    m = [np.zeros_like(w) for w in W + B]
    v = [np.zeros_like(w) for w in W + B]
    t, lr, n = 0, 1e-3, len(X)
    for ep in range(epochs):
        order = rng.permutation(n)
        loss = 0.0
        for k in range(0, n, 256):
            idx = order[k:k + 256]
            x, y = Xn[idx], Y[idx]
            h1 = np.maximum(x @ W[0] + B[0], 0)
            h2 = np.maximum(h1 @ W[1] + B[1], 0)
            z = h2 @ W[2] + B[2]
            z -= z.max(1, keepdims=True)
            p = np.exp(z); p /= p.sum(1, keepdims=True)
            loss += -np.log(p[np.arange(len(y)), y] + 1e-9).sum()
            g = p; g[np.arange(len(y)), y] -= 1; g /= len(y)
            gW2, gB2 = h2.T @ g, g.sum(0)
            g2 = (g @ W[2].T) * (h2 > 0)
            gW1, gB1 = h1.T @ g2, g2.sum(0)
            g1 = (g2 @ W[1].T) * (h1 > 0)
            gW0, gB0 = x.T @ g1, g1.sum(0)
            grads = [gW0, gW1, gW2, gB0, gB1, gB2]
            params = W + B
            t += 1
            for i, (pp, gg) in enumerate(zip(params, grads)):
                gg = gg + (1e-5 * pp if i < 3 else 0)
                m[i] = 0.9 * m[i] + 0.1 * gg
                v[i] = 0.999 * v[i] + 0.001 * gg * gg
                pp -= lr * (m[i] / (1 - 0.9 ** t)) / (np.sqrt(v[i] / (1 - 0.999 ** t)) + 1e-8)
        if ep == epochs - 3:
            lr /= 4
        print(f"  epoch {ep + 1}: loss {loss / n:.3f}", flush=True)
    return dict(mean=mean, std=std, w1=W[0], b1=B[0], w2=W[1], b2=B[1], w3=W[2], b3=B[2])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fonts", type=int, default=60)
    ap.add_argument("--per-font", type=int, default=5)
    ap.add_argument("--epochs", type=int, default=14)
    a = ap.parse_args()
    rng = np.random.default_rng(1)
    t0 = time.time()
    ff = fonts(a.fonts)
    print(len(ff), "typefaces")
    X, Y = dataset(ff, rng, a.per_font)
    print(len(X), "samples", f"{time.time() - t0:.0f} s")
    # hold out a tenth to report accuracy
    idx = rng.permutation(len(X))
    test, tr = idx[: len(X) // 10], idx[len(X) // 10:]
    model = train(X[tr], Y[tr], len(CHARS), a.epochs, rng)
    np.savez_compressed(ocr.MODEL, chars=np.array(list(CHARS)), **model)
    ocr._model.cache_clear()
    pred = ocr.classify(X[test]).argmax(1)
    acc = (pred == Y[test]).mean()
    wrong = {}
    for p_, y_ in zip(pred, Y[test]):
        if p_ != y_:
            wrong[(CHARS[y_], CHARS[p_])] = wrong.get((CHARS[y_], CHARS[p_]), 0) + 1
    print(f"held-out accuracy {acc:.3f}; most confused:", sorted(wrong.items(), key=lambda kv: -kv[1])[:15])
    print(f"done in {time.time() - t0:.0f} s -> {ocr.MODEL}")
