"""missing.py KEEPDIR OURS.musicxml TRUTH: per bar with notes missing, how many the answer has
that we lack, and how many sure detector heads stand where the reader has no head."""
import os, sys
from collections import Counter
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, os.path.expanduser('~/projects/transposer'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import omr, detector, xbars
d, ours_f, truth = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
pages = [np.array(Image.open(p).convert('L')) for p in sorted(d.glob('page-*.png'))]
book = omr.load(d / 'score.mxl', d / 'score.omr', pages)
plain = lambda b: Counter({(t, m): c for (t, m, g), c in b.items() if not g})
ours = [plain(b) for b in xbars.pooled(ours_f.read_bytes())]
ans = [plain(b) for b in xbars.pooled(Path(truth).read_bytes())]
shifts = [0] + ([1] if len(ours) == len(ans) + 1 else [-1] if len(ours) == len(ans) - 1 else [])
shift = max(shifts, key=lambda s: sum(1 for i in range(len(ans)) if 0 <= i + s < len(ours) and ours[i + s] == ans[i]))
found = {i: detector.page(g) for i, g in enumerate(pages)}
unmatched = Counter()
for system in book.systems:
    il = system.interline
    f = found[system.sheet - 1]
    top, bottom = system.staves[0][0] - 3 * il, system.staves[-1][1] + 3 * il
    mine = [(hd.box[0] + hd.box[2] / 2, hd.box[1] + hd.box[3] / 2) for hd in book.heads if hd.sheet == system.sheet]
    for g in f.signs:
        if not (0xE0A2 <= g[4] <= 0xE0A4) or g[5] < 0.5:
            continue
        x, y = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        if not top <= y <= bottom or any(abs(x - a) < 0.6 * il and abs(y - b) < 0.75 * il for a, b in mine):
            continue
        st = next((st for st in system.stacks if st.left <= x < st.right), None)
        if st:
            unmatched[st.measure] += 1
for a in range(len(ans)):
    o = a + shift
    if not 0 <= o < len(ours):
        continue
    miss, extra = ans[a] - ours[o], ours[o] - ans[a]
    if miss:
        print(f"bar {a + 1}: missing {sum(miss.values())}, extra {sum(extra.values())}, detector heads the reader lacks {unmatched[o]}")
