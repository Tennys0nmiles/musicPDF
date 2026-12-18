"""ownvs.py RUN_OFF RUN_ALL [SET...]: bar by bar, the reader's reading (MUSICPDF_REBAR=0) against
the re-reader's on every bar it can read (MUSICPDF_REBAR=all), both from flags.py run.
Per set: bars the re-reader read (put in, or read the same) and gave up on; of those put in,
which reading was right."""
import json, os, sys
LISTED = []
from pathlib import Path
sys.path.insert(0, '/internal/offload/projects/transposer/dev/eval')
import flags

SETS = Path('/internal/sheets-test/kept/sets')
NAMES = ['scan', 'photo', 'gp1', 'gp2', 'old', 'devos', 'devmu', 'os5', 'ms', 'set3', 'mut5', 'song', 'shen']
a, b = Path(sys.argv[1]), Path(sys.argv[2])
want = sys.argv[3:] or NAMES
midi = dict(x.split('=') for x in (SETS / 'mid-mut.txt').read_text().split())


def right(r):
    return set(range(1, r['read'] + 1)) - r['bad'] - r['extra']


tot = {}
print(f"{'set':6} {'bars':>5} {'off':>5} {'all':>5} | {'read':>5} {'same':>5} {'put':>5} {'gave':>5} | put: {'won':>4} {'lost':>4} {'both':>4} {'none':>4} | same ok | gave: off ok")
for s in want:
    if not (a / s / 'reasons.json').exists() or not (b / s / 'reasons.json').exists():
        continue
    m = midi if s in ('devmu', 'mut5') else {}
    ra = {r['stem']: r for r in flags.judge([a / s], m)}
    rb = {r['stem']: r for r in flags.judge([b / s], m)}
    reasons = json.load(open(b / s / 'reasons.json'))
    c = dict(bars=0, off=0, all=0, same=0, put=0, gave=0, won=0, lost=0, both=0, none=0, same_ok=0, gave_ok=0)
    for k in ra:
        if k not in rb:
            continue
        A, B = ra[k], rb[k]
        okA, okB = right(A), right(B)
        c['bars'] += A['bars']
        c['off'] += A['bars'] - len(A['bad']) - A['lost']
        c['all'] += B['bars'] - len(B['bad']) - B['lost']
        why = reasons[k]['reasons']
        put = set(why.get('re-read differently', ())) & set(range(1, B['read'] + 1))
        same = set(why.get(flags.NOTED, ())) - put
        gave = set(range(1, B['read'] + 1)) - put - same
        c['same'] += len(same); c['put'] += len(put); c['gave'] += len(gave)
        for j in sorted(put):
            ia, ib = j in okA, j in okB
            kind = 'both' if ia and ib else 'won' if ib else 'lost' if ia else 'none'
            c[kind] += 1
            if kind in os.environ.get('LIST', '').split(','):
                LISTED.append((kind, s, k, j))
        c['same_ok'] += len(same & okB)
        c['gave_ok'] += len(gave & okA)
    read = c['same'] + c['put']
    print(f"{s:6} {c['bars']:5} {c['off']:5} {c['all']:5} | {read:5} {c['same']:5} {c['put']:5} {c['gave']:5} |      "
          f"{c['won']:4} {c['lost']:4} {c['both']:4} {c['none']:4} | {c['same_ok']:4}/{c['same']:<4} | {c['gave_ok']:4}/{c['gave']}")
    for x in c:
        tot[x] = tot.get(x, 0) + c[x]
if tot:
    c = tot
    read = c['same'] + c['put']
    print(f"{'all':6} {c['bars']:5} {c['off']:5} {c['all']:5} | {read:5} {c['same']:5} {c['put']:5} {c['gave']:5} |      "
          f"{c['won']:4} {c['lost']:4} {c['both']:4} {c['none']:4} | {c['same_ok']:4}/{c['same']:<4} | {c['gave_ok']:4}/{c['gave']}")

for row in LISTED:
    print('LIST', *row)
