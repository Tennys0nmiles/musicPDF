"""specks.py: across the smp scans, how often a tiny isolated speck lies near a reader notehead,
in bars read wrong versus bars read right (bars as xbars.py judged them, rb4 scan, re-reader off)."""
import os
import re, sys
import numpy as np
from pathlib import Path
from PIL import Image
from scipy import ndimage
sys.path.insert(0, '/home/xesun/projects/transposer')
import omr
S = Path(os.environ.get('WORK', '/internal/sheets-test/work'))
wrong = {}
for line in open(S / 'rb/rb4-scan-0-xbars.log'):
    m = re.match(r'(\S+): (\d+)/(\d+) bars \((\d+) read\).* wrong \[([^\]]*)\]', line)
    if m and m.group(3) == m.group(4):
        wrong[m.group(1)] = {int(x) - 1 for x in m.group(5).split(',') if x.strip()}
sizes = []
tot = {True: [0, 0], False: [0, 0]}
for name, bad in wrong.items():
    d = S / 'ext/keep/fork-smp-scan' / name
    page = np.array(Image.open(sorted(d.glob('page-*.png'))[0]).convert('L'))
    book = omr.load(d / 'score.mxl', d / 'score.omr', [page])
    il = book.systems[0].interline
    lab, n = ndimage.label(page < 160, structure=np.ones((3, 3)))
    area = np.bincount(lab.ravel())
    small = [i for i in range(1, n + 1) if 1 <= area[i] <= max(4, (0.25 * il) ** 2)]
    cents = np.array(ndimage.center_of_mass(np.ones_like(lab), lab, small)) if small else np.zeros((0, 2))
    for h in book.heads:
        cy, cx = h.box[1] + h.box[3] / 2, h.box[0] + h.box[2] / 2
        near = len(cents) and np.any((np.abs(cents[:, 0] - cy) < 1.0 * il) & (np.abs(cents[:, 1] - cx) < 1.0 * il))
        k = h.measure in bad
        tot[k][0] += 1; tot[k][1] += bool(near)
    print(f'{name[4:40]}: il {il:.1f}, specks {len(small)}, bars wrong {sorted(b + 1 for b in bad)}')
for k in (True, False):
    print(f'heads in bars read {"WRONG" if k else "right"}: {tot[k][0]}, with a speck within a space: {tot[k][1]} ({100 * tot[k][1] / max(tot[k][0], 1):.1f}%)')
