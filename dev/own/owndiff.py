"""owndiff.py SET PIECE RUN_A RUN_B (folders of ownpage.py readings under OWN_RUNS): answer bars right in run A's own reading and not in B's (and back), with notes."""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'eval'))
import flags, xbars
S = Path(os.environ.get('OWN_RUNS', '.'))
SETS = Path('/internal/sheets-test/kept/sets')
s, piece, A, B = sys.argv[1:5]
args = dict(a.split('=') for a in (SETS / s / 'args.txt').read_text().split())
truth = next(v for k, v in args.items() if Path(k).stem == piece)
t = xbars.pooled(Path(truth).read_bytes())
N = 'C C# D Eb E F F# G Ab A Bb B'.split()
show = lambda c: ' '.join(f"{o}:{N[p % 12]}{p // 12 - 1}{'g' if g else ''}" for (o, p, g) in sorted(c))
ra, rb = (xbars.pooled((S / r / s / f'{piece}.musicxml').read_bytes()) for r in (A, B))
ma, mb = flags.matched(t, ra), flags.matched(t, rb)
for i in sorted(set(ma) - set(mb)):
    print(f'bar {i + 1}: right in {A}, not in {B}')
    print('   answer', show(t[i]))
    near = [j for j in range(max(0, i - 1), min(len(rb), i + 2))]
    for j in near:
        print(f'   {B} bar {j + 1}', show(rb[j]))
print('right in B not A:', [i + 1 for i in sorted(set(mb) - set(ma))])
