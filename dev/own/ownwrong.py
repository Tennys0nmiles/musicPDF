"""ownwrong.py RUN SET PIECE (a folder of ownpage.py readings under OWN_RUNS): the answer's bars our own reading has wrong, beside ours (aligned as the judge aligns)."""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'eval'))
import flags, xbars
S = Path(os.environ.get('OWN_RUNS', '.'))
SETS = Path('/internal/sheets-test/kept/sets')
run, s, piece = sys.argv[1:4]
args = dict(a.split('=') for a in (SETS / s / 'args.txt').read_text().split())
truth = next(v for k, v in args.items() if Path(k).stem == piece)
t = xbars.pooled(Path(truth).read_bytes())
N = 'C C# D Eb E F F# G Ab A Bb B'.split()
show = lambda c: ' '.join(f"{o}:{N[p % 12]}{p // 12 - 1}{'g' if g else ''}" for (o, p, g) in sorted(c))
r = xbars.pooled((S / run / s / f'{piece}.musicxml').read_bytes())
m = flags.matched(t, r)
inv = sorted(m.items())
for i in range(len(t)):
    if i in m:
        continue
    prev = max((j for a, j in inv if a < i), default=-1)
    j = prev + 1
    print(f'answer bar {i + 1}:', show(t[i]))
    print(f'   ours  bar {j + 1}:', show(r[j]) if j < len(r) else '-')
