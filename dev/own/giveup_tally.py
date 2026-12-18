"""giveup_tally.py OUTDIR [SET...]: from giveup.py's runs, why the re-reader gave up, per reason:
part-bars, how many of them Audiveris's reading (kept there) has right, and on which sets."""
import collections, json, sys
from pathlib import Path
sys.path.insert(0, '/internal/offload/projects/transposer/dev/eval')
import flags

SETS = Path('/internal/sheets-test/kept/sets')
midi = dict(x.split('=') for x in (SETS / 'mid-mut.txt').read_text().split())
out = Path(sys.argv[1])
want = sys.argv[2:] or sorted(p.name for p in out.iterdir() if (p / 'giveup.jsonl').exists())
tot = collections.defaultdict(lambda: [0, 0, 0, collections.Counter()])   # reason -> [n, in doubt, Audiveris right, sets]
n_all = ok_all = 0
for s in want:
    d = out / s
    if not (d / 'giveup.jsonl').exists():
        continue
    judged = {r['stem']: r for r in flags.judge([d], midi if s in ('devmu', 'mut5') else {})}
    right = {k: set(range(1, r['read'] + 1)) - r['bad'] - r['extra'] for k, r in judged.items()}
    for line in open(d / 'giveup.jsonl'):
        r = json.loads(line)
        why = r['why'][0]
        ok = r['bar'] in right.get(r['piece'], set())
        t = tot[why]
        t[0] += 1; t[1] += r['doubt']; t[2] += ok; t[3][s] += 1
        n_all += 1; ok_all += ok
print(f"{'reason':34} {'part-bars':>9} {'in doubt':>8} {'Audiveris right':>15}  sets")
for why, (n, dbt, ok, sets) in sorted(tot.items(), key=lambda x: -x[1][0]):
    print(f"{why:34} {n:9} {dbt:8} {ok:9} ({ok / n:4.0%})  {', '.join(f'{k} {v}' for k, v in sets.most_common(4))}")
print(f"{'all':34} {n_all:9} {'':8} {ok_all:9} ({ok_all / max(n_all, 1):4.0%})")
