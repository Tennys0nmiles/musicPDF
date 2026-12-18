"""addup_tally.py OUTDIR [SET...]: why our reading of a bar does not add up where Audiveris's does,
staff by staff against Audiveris's chords: a note or rest not seen, one too many, a dot or a
beam not seen or too many, an unmarked triplet, or every length right but the voices not fitting.
Counted for all such bars and for those where Audiveris's reading is right."""
import collections, json, sys
from fractions import Fraction as F
from pathlib import Path
sys.path.insert(0, '/internal/offload/projects/transposer/dev/eval')
import flags

SETS = Path('/internal/sheets-test/kept/sets')
midi = dict(x.split('=') for x in (SETS / 'mid-mut.txt').read_text().split())
out = Path(sys.argv[1])
want = sys.argv[2:] or sorted(p.name for p in out.iterdir() if (p / 'addup.jsonl').exists())
EXAMPLES = int(__import__('os').environ.get('EXAMPLES', '0'))


def kind(row):
    ours = collections.defaultdict(list)
    for st, x, nh, rest, ln, dots, tup in row['ours']:
        ours[st].append(F(ln))
    aud = collections.defaultdict(list)
    tups = collections.defaultdict(int)
    for st, ln, dots, tm, rest in row['audiveris']:
        aud[st].append(F(ln))
        tups[st] += tm != '1'
    kinds = []
    for st in sorted(set(ours) | set(aud)):
        o, a = sorted(ours[st]), sorted(aud[st])
        if tups[st] and not any(e[6] != '1' for e in row['ours'] if e[0] == st):
            kinds.append('a triplet with no 3 printed'); continue
        if len(o) < len(a):
            kinds.append('a note or rest not seen'); continue
        if len(o) > len(a):
            kinds.append('a sign too many (or a chord split)'); continue
        co, ca = collections.Counter(o), collections.Counter(a)
        lo, la = sorted((co - ca).elements()), sorted((ca - co).elements())
        if not lo:
            continue
        r = collections.Counter(b / x for x, b in zip(lo, la))
        if tups[st] and any(q == F(2, 3) for q in r):
            kinds.append('a triplet with no 3 printed')
        elif F(3, 2) in r:
            kinds.append('a dot not seen')
        elif F(2, 3) in r:
            kinds.append('a dot too many')
        elif F(1, 2) in r or F(1, 4) in r:
            kinds.append('a beam or flag not seen')
        elif F(2) in r or F(4) in r:
            kinds.append('a beam or flag too many')
        else:
            kinds.append('a length otherwise wrong')
    if kinds:
        return kinds[0]
    meter = F(row['meter'])
    if all(sum(aud[st]) < meter for st in aud):
        return 'the bar is short as printed'
    return 'lengths right, voices do not fit'


tot = collections.defaultdict(lambda: [0, 0, collections.Counter()])
ex = collections.defaultdict(list)
for s in want:
    d = out / s
    if not (d / 'addup.jsonl').exists():
        continue
    judged = {r['stem']: r for r in flags.judge([d], midi if s in ('devmu', 'mut5') else {})}
    right = {k: set(range(1, r['read'] + 1)) - r['bad'] - r['extra'] for k, r in judged.items()}
    for line in open(d / 'addup.jsonl'):
        r = json.loads(line)
        k = kind(r)
        ok = r['bar'] in right.get(r['piece'], set())
        t = tot[k]
        t[0] += 1; t[1] += ok; t[2][f"{s}/{r['piece']}"] += 1
        if ok:
            ex[k].append((s, r['piece'], r['bar'], r['part']))
print(f"{'why ours does not add up':36} {'part-bars':>9} {'Audiveris right':>15}  most in")
for k, (n, ok, where) in sorted(tot.items(), key=lambda x: -x[1][0]):
    print(f"{k:36} {n:9} {ok:9} ({ok / n:4.0%})  {', '.join(f'{p} {c}' for p, c in where.most_common(3))}")
    for e in ex[k][:EXAMPLES]:
        print('      e.g.', *e)
