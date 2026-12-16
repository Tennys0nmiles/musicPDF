"""barsdiff.py READ.musicxml ANSWER.musicxml: every wrong bar (pooled onset+pitch, LCS-aligned as
xbars.py), what the reading has too many and too few, per part, in beats from the bar's start."""
import os
import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, '/home/xesun/projects/transposer'); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit, xbars
NAMES = ['C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B']
def name(m): return f'{NAMES[m % 12]}{m // 12 - 1}'
read, ans = Path(sys.argv[1]).read_bytes(), Path(sys.argv[2]).read_bytes()
t, r = xbars.pooled(ans), xbars.pooled(read)
right = xbars.aligned(t, r)
pa, pr = audit.bars(ans), audit.bars(read)
same_count = len(t) == len(r)
print(f'{len(right)}/{len(t)} right ({len(r)} bars read)')
for i in range(len(t)):
    if i in right:
        continue
    if not same_count or i >= len(r):
        print(f'bar {i + 1}: (bar counts differ: compare by eye)'); continue
    a = Counter((o, m) for (o, m, g), c in t[i].items() if not g for _ in range(c))
    b = Counter((o, m) for (o, m, g), c in r[i].items() if not g for _ in range(c))
    extra, missing = b - a, a - b
    fmt = lambda c: ', '.join(f'{name(m)}@{float(o) + 1:g}' for (o, m) in sorted(c.elements()))
    out = [f'extra [{fmt(extra)}] missing [{fmt(missing)}]'] if extra or missing else []
    print(f'bar {i + 1}: ' + ('; '.join(out) if out else '(same notes per part; pooled differs)'))
