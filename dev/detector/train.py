"""Train the detector on pages labelled by labels.py (torch and numpy only).

    python train.py DATA_DIR OUT_DIR [--hours H] [--batch B] [--workers W] [--smoke]

DATA_DIR holds the .npz files make_data.py writes (one per print of a score). Songs whose name hashes to
0 mod 20 are kept for validation. Every page is kept in memory compressed; each sample is a
random crop, distorted on the GPU the way scans and photos are (geometry and image both;
the labels follow the geometry). Checkpoints go to OUT_DIR/last.pt every 15 minutes, and a
run started again resumes from it. At the end: OUT_DIR/detector.onnx and OUT_DIR/DONE."""
import argparse, io, json, math, os, random, sys, time, zlib
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from classes import MASKS, N_MASKS, N_SYMBOLS, NAMES, SP  # noqa: E402
from model import Detector, count  # noqa: E402

CROP = 512        # what the network sees
SRC = 640         # what the loader cuts (room for the distortions)
STRIDE = 2


# ------------------------------------------------------------------ data

class Pages(torch.utils.data.Dataset):
    """Random crops of random pages. Pages are held as zlib bytes (about 200 kB each)."""

    def __init__(self, files: list[Path], length: int, seed: int = 0):
        self.pages = []
        for f in files:
            z = np.load(f)
            for i in range(int(z["pages"])):
                self.pages.append((tuple(int(v) for v in z[f"shape{i}"]), z[f"zimg{i}"].tobytes(), z[f"zmask{i}"].tobytes(),
                                   z[f"glyph{i}"]))
        self.length, self.seed = length, seed

    def __len__(self):
        return self.length

    def __getitem__(self, idx):
        rng = random.Random(idx if self.seed else hash((idx, os.getpid(), time.time_ns())))
        shape, zi, zm, gl = self.pages[rng.randrange(len(self.pages))]
        img = np.frombuffer(zlib.decompress(zi), np.uint8).reshape(shape)
        mask = np.frombuffer(zlib.decompress(zm), np.uint8).reshape(shape)
        h, w = shape
        if len(gl) and rng.random() < 0.85:   # mostly where the music is
            g = gl[rng.randrange(len(gl))]
            cx, cy = g[1] + rng.uniform(-SRC / 3, SRC / 3), g[2] + rng.uniform(-SRC / 3, SRC / 3)
        else:
            cx, cy = rng.uniform(0, w), rng.uniform(0, h)
        x0, y0 = int(cx - SRC / 2), int(cy - SRC / 2)
        out_i = np.full((SRC, SRC), 255, np.uint8)
        out_m = np.zeros((SRC, SRC), np.uint8)
        sx0, sy0, sx1, sy1 = max(x0, 0), max(y0, 0), min(x0 + SRC, w), min(y0 + SRC, h)
        if sx1 > sx0 and sy1 > sy0:
            out_i[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = img[sy0:sy1, sx0:sx1]
            out_m[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = mask[sy0:sy1, sx0:sx1]
        sel = (gl[:, 1] >= x0 - 20) & (gl[:, 1] < x0 + SRC + 20) & (gl[:, 2] >= y0 - 20) & (gl[:, 2] < y0 + SRC + 20) \
            if len(gl) else np.zeros(0, bool)
        g = gl[sel].copy() if len(gl) else np.zeros((0, 5), np.float32)
        g[:, 1] -= x0
        g[:, 2] -= y0
        return torch.from_numpy(out_i), torch.from_numpy(out_m), torch.from_numpy(g)


def collate(batch):
    imgs = torch.stack([b[0] for b in batch])
    masks = torch.stack([b[1] for b in batch])
    gl = [torch.cat([torch.full((len(b[2]), 1), i, dtype=torch.float32), b[2]], 1) for i, b in enumerate(batch)]
    return imgs, masks, torch.cat(gl) if gl else torch.zeros((0, 6))


# ------------------------------------------------------------------ distortion (GPU)

def _homographies(n: int, strength: float, dev) -> torch.Tensor:
    """n random maps from the output crop to the source crop (3x3, pixel coordinates):
    scale, tilt, perspective and shift, mostly mild."""
    H = torch.zeros(n, 3, 3, device=dev)
    scale = torch.exp(torch.empty(n, device=dev).uniform_(math.log(0.8), math.log(1.25)))
    ang = torch.randn(n, device=dev) * math.radians(1.5) * strength
    big = torch.rand(n, device=dev) < 0.1 * strength
    ang = torch.where(big, torch.empty(n, device=dev).uniform_(-math.radians(8), math.radians(8)), ang)
    c, s = torch.cos(ang) / scale, torch.sin(ang) / scale
    H[:, 0, 0], H[:, 0, 1], H[:, 1, 0], H[:, 1, 1] = c, -s, s, c
    H[:, 2, 2] = 1
    # perspective: a small random tilt of the image plane
    H[:, 2, 0] = torch.randn(n, device=dev) * 1.5e-4 * strength
    H[:, 2, 1] = torch.randn(n, device=dev) * 1.5e-4 * strength
    # center the output on the source's center, plus a shift
    T_out = torch.eye(3, device=dev).repeat(n, 1, 1)
    T_out[:, 0, 2] = T_out[:, 1, 2] = -CROP / 2
    T_src = torch.eye(3, device=dev).repeat(n, 1, 1)
    T_src[:, 0, 2] = SRC / 2 + torch.empty(n, device=dev).uniform_(-30, 30)
    T_src[:, 1, 2] = SRC / 2 + torch.empty(n, device=dev).uniform_(-30, 30)
    return T_src @ H @ T_out


def distort(imgs, masks, gl, strength: float = 1.0):
    """The crops, warped and degraded; masks warped alike; glyph centers and sizes moved.
    imgs, masks: (B, SRC, SRC) uint8 on the device; gl: (N, 6) rows (batch, class, cx, cy, w, h)."""
    dev = imgs.device
    B = imgs.shape[0]
    Hm = _homographies(B, strength, dev)                  # output -> source (after the curl)
    ys, xs = torch.meshgrid(torch.arange(CROP, device=dev, dtype=torch.float32),
                            torch.arange(CROP, device=dev, dtype=torch.float32), indexing="ij")
    pts = torch.stack([xs.flatten(), ys.flatten(), torch.ones_like(xs.flatten())], 0)  # (3, P)
    src = Hm @ pts                                        # (B, 3, P)
    sx, sy = src[:, 0] / src[:, 2], src[:, 1] / src[:, 2]
    # page curl: rows bend (source y moved by a slow wave along x)
    amp = torch.rand(B, 1, device=dev) * 6 * strength * (torch.rand(B, 1, device=dev) < 0.5)
    lam = torch.empty(B, 1, device=dev).uniform_(500, 2000)
    ph = torch.rand(B, 1, device=dev) * 2 * math.pi
    sy = sy - amp * torch.sin(2 * math.pi * sx / lam + ph)
    grid = torch.stack([sx / (SRC - 1) * 2 - 1, sy / (SRC - 1) * 2 - 1], -1).view(B, CROP, CROP, 2)
    x = imgs.float().unsqueeze(1) / 255.0
    x = F.grid_sample(x, grid, mode="bilinear", padding_mode="border", align_corners=True)
    bits = ((masks.unsqueeze(1) >> torch.arange(N_MASKS, device=dev).view(1, -1, 1, 1)) & 1).float()
    m = F.grid_sample(bits, grid, mode="bilinear", padding_mode="zeros", align_corners=True)
    # glyph centers: source -> output (curl, then the inverse homography)
    if len(gl):
        b = gl[:, 0].long()
        cx, cy = gl[:, 2], gl[:, 3] + (amp[b, 0] * torch.sin(2 * math.pi * gl[:, 2] / lam[b, 0] + ph[b, 0]))
        inv = torch.linalg.inv(Hm)[b]
        p = inv @ torch.stack([cx, cy, torch.ones_like(cx)], 1).unsqueeze(-1)
        ox, oy = p[:, 0, 0] / p[:, 2, 0], p[:, 1, 0] / p[:, 2, 0]
        sc = torch.sqrt(torch.abs(torch.linalg.det(inv[:, :2, :2])))
        gl = torch.stack([gl[:, 0], gl[:, 1], ox, oy, gl[:, 4] * sc, gl[:, 5] * sc], 1)
        gl = gl[(ox >= 0) & (ox < CROP) & (oy >= 0) & (oy < CROP)]
    return degrade(x, strength), m, gl


def _blur(x, sigma):
    """Gaussian blur, a sigma per image (B,)."""
    r = 4
    t = torch.arange(-r, r + 1, device=x.device, dtype=torch.float32)
    k = torch.exp(-t.view(1, -1) ** 2 / (2 * sigma.view(-1, 1).clamp(min=1e-3) ** 2))
    k = k / k.sum(1, keepdim=True)
    B = x.shape[0]
    y = F.conv2d(F.pad(x.transpose(0, 1), (r, r, 0, 0), mode="replicate"), k.view(B, 1, 1, -1), groups=B)
    y = F.conv2d(F.pad(y, (0, 0, r, r), mode="replicate"), k.view(B, 1, -1, 1), groups=B)
    return y.transpose(0, 1)


_DCT = None


def _jpeg(x, q):
    """A JPEG-like loss: 8x8 blocks' DCT coefficients rounded (q: quantization scale per image)."""
    global _DCT
    if _DCT is None or _DCT.device != x.device:
        n = torch.arange(8, dtype=torch.float32)
        D = torch.cos((2 * n.view(1, -1) + 1) * n.view(-1, 1) * math.pi / 16) * math.sqrt(2 / 8)
        D[0] /= math.sqrt(2)
        _DCT = D.to(x.device)
    B, _, H, W = x.shape
    b = x.view(B, H // 8, 8, W // 8, 8).permute(0, 1, 3, 2, 4)
    c = _DCT @ b @ _DCT.T
    freq = (torch.arange(8, device=x.device).view(-1, 1) + torch.arange(8, device=x.device).view(1, -1)).float()
    Q = (1 + freq) * q.view(B, 1, 1, 1, 1)
    c = torch.round(c / Q) * Q
    return (_DCT.T @ c @ _DCT).permute(0, 1, 3, 2, 4).reshape(B, 1, H, W)


def degrade(x, strength: float = 1.0):
    """x: (B, 1, H, W) paper 1, ink 0. Returns ink = 1 (the network's input), degraded like
    print, scans and photos: ink spread or thinned, blur, uneven light, shadow, paper grain,
    noise, JPEG, sometimes cut to black and white."""
    B, _, H, W = x.shape
    dev = x.device
    ink = 1 - x
    r = torch.rand(B, device=dev)
    grow = F.max_pool2d(ink, 3, 1, 1)
    thin = -F.max_pool2d(-ink, 3, 1, 1)
    sel = r.view(B, 1, 1, 1)
    ink = torch.where(sel < 0.15 * strength, grow, torch.where(sel > 1 - 0.1 * strength, thin, ink))
    ink = _blur(ink, torch.rand(B, device=dev) * 1.4 * strength)
    # contrast: ink and paper tones
    paper = 1 - torch.rand(B, 1, 1, 1, device=dev) * 0.35 * strength
    dark = torch.rand(B, 1, 1, 1, device=dev) * 0.45 * strength
    g = paper - ink * (paper - dark)
    # uneven light: a slow field; a shadow across part of some
    field = F.interpolate(torch.rand(B, 1, 3, 3, device=dev), size=(H, W), mode="bicubic", align_corners=True)
    g = g * (1 - 0.35 * strength * torch.rand(B, 1, 1, 1, device=dev) * field)
    yy = torch.linspace(-1, 1, H, device=dev).view(1, 1, -1, 1)
    xx = torch.linspace(-1, 1, W, device=dev).view(1, 1, 1, -1)
    a = torch.rand(B, 1, 1, 1, device=dev) * 2 * math.pi
    edge = torch.cos(a) * xx + torch.sin(a) * yy - torch.empty(B, 1, 1, 1, device=dev).uniform_(-1, 1.5)
    shade = (torch.rand(B, 1, 1, 1, device=dev) < 0.2 * strength) * torch.sigmoid(edge * 20) * 0.35
    g = g * (1 - shade)
    # grain and noise
    grain = F.interpolate(torch.randn(B, 1, H // 4, W // 4, device=dev), size=(H, W), mode="bilinear")
    g = g + grain * 0.03 * strength * torch.rand(B, 1, 1, 1, device=dev)
    g = g + torch.randn_like(g) * 0.06 * strength * torch.rand(B, 1, 1, 1, device=dev)
    # JPEG on some, black and white on some
    jp = torch.rand(B, device=dev) < 0.4 * strength
    if jp.any():
        g[jp] = _jpeg(g[jp], 0.01 + 0.05 * torch.rand(int(jp.sum()), device=dev))
    bw = torch.rand(B, device=dev) < 0.25
    if bw.any():
        cut = torch.empty(int(bw.sum()), 1, 1, 1, device=dev).uniform_(0.35, 0.7)
        g[bw] = (g[bw] > cut).float()
    return (1 - g.clamp(0, 1))


# ------------------------------------------------------------------ targets and loss

def targets(gl, m, B: int, dev):
    """Heatmaps (B, C, h, w), regression targets and their cells, masks at 1/2."""
    h = w = CROP // STRIDE
    hm = torch.zeros(B, N_SYMBOLS, h, w, device=dev)
    if len(gl):
        b, c = gl[:, 0].long(), gl[:, 1].long()
        cx, cy = gl[:, 2] / STRIDE, gl[:, 3] / STRIDE
        ix, iy = cx.floor().long().clamp(0, w - 1), cy.floor().long().clamp(0, h - 1)
        sig = (torch.minimum(gl[:, 4], gl[:, 5]) / STRIDE / 6).clamp(0.6, 2.5)
        r = 4
        off = torch.arange(-r, r + 1, device=dev)
        dy, dx = torch.meshgrid(off, off, indexing="ij")
        px = (ix.view(-1, 1) + dx.flatten().view(1, -1))
        py = (iy.view(-1, 1) + dy.flatten().view(1, -1))
        val = torch.exp(-((px.float() + 0.5 - cx.view(-1, 1)) ** 2 + (py.float() + 0.5 - cy.view(-1, 1)) ** 2)
                        / (2 * sig.view(-1, 1) ** 2))
        val = torch.where((dx.flatten() == 0) & (dy.flatten() == 0), torch.ones_like(val), val)
        ok = (px >= 0) & (px < w) & (py >= 0) & (py < h)
        flat = ((b.view(-1, 1) * N_SYMBOLS + c.view(-1, 1)) * h + py.clamp(0, h - 1)) * w + px.clamp(0, w - 1)
        hm.view(-1).scatter_reduce_(0, flat[ok], val[ok], reduce="amax")
        reg = torch.stack([cx - ix, cy - iy, torch.log(gl[:, 4].clamp(min=1) / SP), torch.log(gl[:, 5].clamp(min=1) / SP)], 1)
        cells = (b, iy, ix)
    else:
        reg, cells = torch.zeros(0, 4, device=dev), None
    mt = F.avg_pool2d(m, STRIDE)
    return hm, reg, cells, mt


def focal(pred, gt):
    """CenterNet's focal loss. The maps are large (a value per class per cell), so the few
    centers are taken out by index and the rest keeps as little as it can for the gradient."""
    x = pred.float()
    at = gt.eq(1)
    c = x[at]
    pos_loss = F.logsigmoid(c) * torch.sigmoid(-c) ** 2
    weight = (1 - gt) ** 4   # 0 at the centers
    neg_loss = F.logsigmoid(-x) * torch.sigmoid(x) ** 2 * weight
    return -(pos_loss.sum() + neg_loss.sum()) / max(c.numel(), 1)


def loss_fn(out, tgt):
    hm_p, reg_p, mask_p = out
    hm, reg, cells, mt = tgt
    l_hm = focal(hm_p, hm)
    if cells is not None:
        b, iy, ix = cells
        r = reg_p.float()[b, :, iy, ix]
        l_reg = F.l1_loss(r[:, :2], reg[:, :2]) + 0.5 * F.l1_loss(r[:, 2:], reg[:, 2:])
    else:
        l_reg = hm_p.sum() * 0
    mp = mask_p.float()
    bce = F.binary_cross_entropy_with_logits(mp, mt, pos_weight=torch.tensor(3.0, device=mp.device))
    s = torch.sigmoid(mp)
    dice = 1 - (2 * (s * mt).sum((0, 2, 3)) + 1) / (s.sum((0, 2, 3)) + mt.sum((0, 2, 3)) + 1)
    l_mask = bce + dice.mean()
    return l_hm + l_reg + l_mask, (l_hm.item(), l_reg.item(), l_mask.item())


# ------------------------------------------------------------------ evaluation

def decode(hm_p, reg_p, thresh: float = 0.3, top: int = 2000):
    """Peaks: list per image of rows (class, cx, cy, w, h, score) in input pixels."""
    p = torch.sigmoid(hm_p.float())
    keep = (F.max_pool2d(p, 3, 1, 1) == p) & (p >= thresh)
    out = []
    for i in range(p.shape[0]):
        c, y, x = torch.nonzero(keep[i], as_tuple=True)
        s = p[i, c, y, x]
        if len(s) > top:
            s, o = s.topk(top)
            c, y, x = c[o], y[o], x[o]
        r = reg_p[i].float()[:, y, x]
        cx, cy = (x.float() + r[0]) * STRIDE, (y.float() + r[1]) * STRIDE
        w, h = torch.exp(r[2]) * SP, torch.exp(r[3]) * SP
        out.append(torch.stack([c.float(), cx, cy, w, h, s], 1))
    return out


def evaluate(model, batches, dev):
    """Per class: found / true / predicted, a find being a peak of the class within half a
    staff space of a true center; per mask: IoU."""
    model.eval()
    tp = torch.zeros(N_SYMBOLS)
    n_true = torch.zeros(N_SYMBOLS)
    n_pred = torch.zeros(N_SYMBOLS)
    inter = torch.zeros(N_MASKS)
    union = torch.zeros(N_MASKS)
    with torch.no_grad():
        for x, gl, mt in batches:
            hm_p, reg_p, mask_p = model(x)
            preds = decode(hm_p, reg_p)
            for i, pr in enumerate(preds):
                g = gl[gl[:, 0] == i]
                for c in range(N_SYMBOLS):
                    gt_c = g[g[:, 1] == c][:, 2:4]
                    pr_c = pr[pr[:, 0] == c][:, 1:3]
                    n_true[c] += len(gt_c)
                    n_pred[c] += len(pr_c)
                    if len(gt_c) and len(pr_c):
                        d = torch.cdist(gt_c, pr_c)
                        used = set()
                        for j in torch.argsort(d.min(1).values).tolist():
                            k = int(d[j].argmin())
                            if d[j, k] <= SP / 2 and k not in used:
                                used.add(k)
                                tp[c] += 1
            s = (torch.sigmoid(mask_p.float()) > 0.5).float()
            t = (mt > 0.5).float()
            inter += (s * t).sum((0, 2, 3)).cpu()
            union += ((s + t) > 0).float().sum((0, 2, 3)).cpu()
    model.train()
    rec = tp.sum() / n_true.sum().clamp(min=1)
    prec = tp.sum() / n_pred.sum().clamp(min=1)
    per = {NAMES[c]: (int(tp[c]), int(n_true[c]), int(n_pred[c])) for c in range(N_SYMBOLS) if n_true[c] or n_pred[c]}
    iou = {MASKS[k]: round(float(inter[k] / union[k].clamp(min=1)), 3) for k in range(N_MASKS)}
    return float(prec), float(rec), per, iou


def val_batches(ds, dev, n: int, strength: float, seed: int, size: int = 16):
    """Fixed validation batches (the same every time: seeded)."""
    torch.manual_seed(seed)
    random.seed(seed)
    out = []
    loader = torch.utils.data.DataLoader(ds, batch_size=size, collate_fn=collate, num_workers=0)
    for k, (imgs, masks, gl) in enumerate(loader):
        if k >= n:
            break
        imgs, masks, gl = imgs.to(dev), masks.to(dev), gl.to(dev)
        x, m, gl2 = distort(imgs, masks, gl, strength)
        _, _, _, mt = targets(gl2, m, x.shape[0], dev)
        out.append((x, gl2, mt))
    return out


# ------------------------------------------------------------------ main

def export(model, path: Path):
    model = model.float().eval().cpu()
    torch.onnx.export(model, torch.zeros(1, 1, 256, 256), str(path), input_names=["ink"],
                      output_names=["heatmap", "regression", "masks"], opset_version=17, dynamo=False,
                      dynamic_axes={"ink": {2: "h", 3: "w"}, "heatmap": {2: "h2", 3: "w2"},
                                    "regression": {2: "h2", 3: "w2"}, "masks": {2: "h2", 3: "w2"}})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("out")
    ap.add_argument("--hours", type=float, default=9.0)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--smoke", action="store_true", help="a few steps on the CPU, to test the code")
    a = ap.parse_args()
    if a.smoke:   # (a batch of 32 takes 8 GB and more: a laptop's memory)
        a.batch = 2
        torch.set_num_threads(4)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    dev = torch.device("cuda" if torch.cuda.is_available() and not a.smoke else "cpu")
    files = sorted(Path(a.data).glob("*.npz"))
    # (a song's prints in other looks, SOURCE-ID-N, all go to the same side)
    val_files = [f for f in files if zlib.crc32(f.stem.rsplit("-", 1)[0].encode()) % 20 == 0] or files[:1]
    train_files = [f for f in files if f not in val_files] or files
    log = open(out / "log.txt", "a")

    def say(*parts):
        line = time.strftime("%H:%M:%S ") + " ".join(str(p) for p in parts)
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    t0 = time.time()
    train_ds = Pages(train_files, 10**9)
    val_ds = Pages(val_files, 10**9, seed=1)
    say(f"pages: train {len(train_ds.pages)} ({len(train_files)} scores), val {len(val_ds.pages)}; loaded in {time.time() - t0:.0f} s")
    model = Detector(N_SYMBOLS, N_MASKS).to(dev)
    say(f"model: {count(model) / 1e6:.2f} M parameters, device {dev}")
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=1e-4)
    ema = torch.optim.swa_utils.AveragedModel(model, multi_avg_fn=torch.optim.swa_utils.get_ema_multi_avg_fn(0.999),
                                              use_buffers=True)
    budget = a.hours * 3600 if not a.smoke else 60
    state = {"step": 0, "elapsed": 0.0}
    ck = out / "last.pt"
    if ck.exists():
        c = torch.load(ck, map_location=dev)
        model.load_state_dict(c["model"])
        opt.load_state_dict(c["opt"])
        ema.load_state_dict(c["ema"])
        state = c["state"]
        say(f"resumed at step {state['step']}, {state['elapsed'] / 3600:.2f} h done")
    use_amp = dev.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)
    loader = torch.utils.data.DataLoader(train_ds, batch_size=a.batch, collate_fn=collate,
                                         num_workers=0 if a.smoke else a.workers, persistent_workers=not a.smoke,
                                         prefetch_factor=None if a.smoke else 4)
    vals = {s: val_batches(val_ds, dev, 1 if a.smoke else 12, s, 7, 2 if a.smoke else 16) for s in (0.0, 1.0)}
    start = time.time() - state["elapsed"]
    last_ck = time.time()
    last_eval = time.time()
    run = [0.0, 0.0, 0.0]
    for imgs, masks, gl in loader:
        elapsed = time.time() - start
        frac = elapsed / budget
        if frac >= 1 or (a.smoke and state["step"] >= 3):
            break
        lr = a.lr * min(1.0, (state["step"] + 1) / 1000) * 0.5 * (1 + math.cos(math.pi * min(frac, 1.0)))
        for g in opt.param_groups:
            g["lr"] = lr
        imgs, masks, gl = imgs.to(dev, non_blocking=True), masks.to(dev, non_blocking=True), gl.to(dev, non_blocking=True)
        strength = 0.0 if random.random() < 0.15 else random.uniform(0.3, 1.0)
        with torch.no_grad():
            x, m, gl2 = distort(imgs, masks, gl, strength)
            tgt = targets(gl2, m, x.shape[0], dev)
        with torch.autocast(dev.type, dtype=torch.bfloat16, enabled=use_amp):
            outp = model(x)
        loss, parts = loss_fn(outp, tgt)
        opt.zero_grad(set_to_none=True)
        scaler.scale(loss).backward()
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
        scaler.step(opt)
        scaler.update()
        if state["step"] >= 1000 or a.smoke:
            ema.update_parameters(model)
        state["step"] += 1
        state["elapsed"] = time.time() - start
        run = [0.98 * r + 0.02 * p for r, p in zip(run, parts)] if state["step"] > 1 else list(parts)
        if state["step"] % 200 == 0 or a.smoke:
            say(f"step {state['step']} {state['elapsed'] / 3600:.2f} h lr {lr:.2e} loss hm {run[0]:.3f} reg {run[1]:.3f} "
                f"mask {run[2]:.3f} ({state['step'] / max(state['elapsed'], 1):.1f} steps/s)")
        if time.time() - last_eval > (1800 if not a.smoke else 0):
            last_eval = time.time()
            for s, vb in vals.items():
                p, r, per, iou = evaluate(ema.module, vb, dev)
                say(f"val strength {s}: precision {p:.3f} recall {r:.3f} masks {iou}")
            say("per class (found/true/predicted): " + json.dumps(per))
        if time.time() - last_ck > 900 or a.smoke:
            last_ck = time.time()
            torch.save({"model": model.state_dict(), "ema": ema.state_dict(), "opt": opt.state_dict(), "state": state}, ck.with_suffix(".tmp"))
            os.replace(ck.with_suffix(".tmp"), ck)
    torch.save({"model": model.state_dict(), "ema": ema.state_dict(), "opt": opt.state_dict(), "state": state}, ck)
    for s, vb in vals.items():
        p, r, per, iou = evaluate(ema.module, vb, dev)
        say(f"final val strength {s}: precision {p:.3f} recall {r:.3f} masks {iou}")
        say("per class (found/true/predicted): " + json.dumps(per))
    export(ema.module, out / "detector.onnx")
    (out / "classes.json").write_text(json.dumps({"symbols": NAMES, "masks": MASKS, "sp": SP, "stride": STRIDE}))
    say("exported", out / "detector.onnx")
    (out / "DONE").write_text(time.strftime("%F %T\n"))


if __name__ == "__main__":
    main()
