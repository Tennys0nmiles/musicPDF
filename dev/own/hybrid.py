"""hybrid.py OWNRUN (a folder of ownpage.py readings under OWN_RUNS): per set, our own bars read cleanly against those written loose or guessed;
and a hybrid: ours where clean, else the shipped run's bar (s11-all) or Audiveris alone's (ha7z-0)."""
import json, os, sys, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'eval'))
sys.path.append('/internal/sheets-test/harness'); sys.path.append(str(Path(__file__).resolve().parents[2]))
import flags, xbars
S = Path(os.environ.get('OWN_RUNS', '.')); W = Path(os.environ.get('FLAGS_RUNS', '/internal/sheets-test/work/flags'))
SETS = Path('/internal/sheets-test/kept/sets')
run = sys.argv[1]
midi = dict(x.split('=') for x in (SETS / 'mid-mut.txt').read_text().split())
tot = collections.Counter()
PIECES = []
print(f"{'set':6} {'bars':>5} {'clean':>11} {'unsure':>11} | ours {'ships':>5} hybrid | {'Aud':>4} hybrid")
for summ in sorted((S / run).glob('*/summary.jsonl')):
    s = summ.parent.name
    args = dict(a.split('=') for a in (SETS / s / 'args.txt').read_text().split())
    c = collections.Counter()
    for line in open(summ):
        r = json.loads(line)
        if 'error' in r:
            continue
        p = r['piece']
        unsure = set(r.get('unsure', []))
        runs = {'ours': S / run / s / f'{p}.musicxml', 'ships': W / 's11-all' / s / f'{p}.musicxml', 'aud': W / 'ha7z-0' / s / f'{p}.musicxml'}
        right = {}
        if s in ('devmu', 'mut5'):
            import midibars
            for k, f in runs.items():
                if f.exists():
                    n, wrong = midibars.judge(f.read_bytes(), midi[p])
                    right[k] = {i for i in range(n) if i not in wrong}
            n = r['bars']
            ours_of = {i: i for i in range(n)}   # (by index: a reading's bar i)
        else:
            truth = next(v for k, v in args.items() if Path(k).stem == p)
            t = xbars.pooled(Path(truth).read_bytes())
            n = len(t)
            for k, f in runs.items():
                if f.exists():
                    right[k] = set(flags.matched(t, xbars.pooled(f.read_bytes())))
            mo = flags.matched(t, xbars.pooled(runs['ours'].read_bytes()))
            ours_of, last = {}, (-1, -1)
            for i in range(n):   # (our bar for each answer bar: matched, or counted on from the last matched)
                if i in mo:
                    last = (i, mo[i])
                ours_of[i] = mo.get(i, last[1] + i - last[0])
        before = c.copy()
        for i in range(n):
            ok = i in right['ours']
            sure = ours_of[i] not in unsure
            c['bars'] += 1
            c['clean' if sure else 'unsure'] += 1
            c['clean_ok' if sure else 'unsure_ok'] += ok
            c['ours'] += ok
            for k in ('ships', 'aud'):
                if k in right:
                    c[k] += i in right[k]
                    c['hy_' + k] += ok if sure else i in right[k]
                    c['has_' + k] += 1
        d = c - before
        PIECES.append((s, p, d['bars'], d['unsure'], d['ours'], d['ships'], d['hy_ships']))
    tot += c
    def pct(a, b): return f"{a:5d} {a / max(b, 1):4.0%}"
    aud = f"{c['aud']:5d} {c['hy_aud']:5d}" if c['has_aud'] else '    -     -'
    print(f"{s:6} {c['bars']:5d} {c['clean']:5d} {c['clean_ok'] / max(c['clean'], 1):4.0%} {c['unsure']:5d} {c['unsure_ok'] / max(c['unsure'], 1):4.0%} | {c['ours']:5d} {c['ships']:5d} {c['hy_ships']:5d} | {aud}")
c = tot
print(f"{'all':6} {c['bars']:5d} {c['clean']:5d} {c['clean_ok'] / c['clean']:4.0%} {c['unsure']:5d} {c['unsure_ok'] / c['unsure']:4.0%} | {c['ours']:5d} {c['ships']:5d} {c['hy_ships']:5d}")

import pickle; pickle.dump(PIECES, open(S / 'hybrid-pieces.pkl', 'wb'))
