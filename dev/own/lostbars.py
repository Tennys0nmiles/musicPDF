"""lostbars.py FILE: for each 'LIST kind set piece bar' line (bar: 1-based in run B), the answer's
bar beside run B's (ours) and run A's (Audiveris): what ours lacks and adds against the answer."""
import json, sys
from pathlib import Path
sys.path.insert(0, '/internal/offload/projects/transposer/dev/eval')
import flags, xbars
W = Path('/internal/sheets-test/work/flags')
A, B = sys.argv[2], sys.argv[3]
NAMES = 'C C# D Eb E F F# G Ab A Bb B'.split()


def name(m):
    return f'{NAMES[m % 12]}{m // 12 - 1}'


def show(c):
    return ' '.join(f'{float(o):g}:{name(m)}{"g" if g else ""}' + (f'x{n}' if n > 1 else '') for (o, m, g), n in sorted(c.items()))


for line in open(sys.argv[1]):
    if not line.startswith('LIST'):
        continue
    _, kind, s, piece, j = line.split()
    j = int(j) - 1
    arg = json.load(open(W / B / s / 'reasons.json'))[piece]['arg']
    t = xbars.pooled(Path(arg.split('=')[1]).read_bytes())
    rb = xbars.pooled((W / B / s / f'{piece}.musicxml').read_bytes())
    ra = xbars.pooled((W / A / s / f'{piece}.musicxml').read_bytes())
    mb = flags.matched(t, rb)
    pair = flags.partners(t, rb, mb)
    i = next((i for i, b in pair.items() if b == j), None)
    if i is None:
        print(f'{kind} {s} {piece} bar {j + 1}: no answer bar paired'); continue
    ma = flags.matched(t, ra)
    print(f'{kind} {s} {piece} bar {j + 1} (answer bar {i + 1}); Audiveris right: {i in ma}')
    print(f'   lacks: {show(t[i] - rb[j])}')
    print(f'   adds:  {show(rb[j] - t[i])}')
