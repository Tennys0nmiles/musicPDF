"""own_tally.py OUTDIR: per set, bars right with no Audiveris (ownpage.py) against what ships
(s11-all) and Audiveris with no re-reader (ha7z-0); why bars were not read."""
import collections, json, sys
from pathlib import Path
rows = [json.loads(l) for f in sorted(Path(sys.argv[1]).glob('*/summary.jsonl')) for l in open(f)]
tot = collections.defaultdict(lambda: collections.Counter())
gave = collections.defaultdict(collections.Counter)
errs = collections.Counter()
for r in rows:
    t = tot[r['set']]
    t['pieces'] += 1
    if 'error' in r:
        errs[r['error'][:70]] += 1; t['errors'] += 1
    t['bars'] += r.get('bars') or 0
    t['ours'] += r.get('ours') or 0
    t['ships'] += r.get('s11-all') or 0
    t['audiveris'] += r.get('ha7z-0') or 0
    t['ha7'] += r.get('ha7z-0') is not None
    gave[r['set']].update(r.get('gave', {}))
print(f"{'set':6} {'pieces':>6} {'bars':>6} {'ours alone':>11} {'ships':>6} {'Audiveris':>10}")
for s, t in tot.items():
    a = t['audiveris'] if t['ha7'] else '-'
    print(f"{s:6} {t['pieces']:6} {t['bars']:6} {t['ours']:6} ({t['ours'] / max(t['bars'], 1):4.0%}) {t['ships']:6} {a:>10}   errors {t['errors']}")
all_ = sum(tot.values(), collections.Counter())
print(f"{'all':6} {all_['pieces']:6} {all_['bars']:6} {all_['ours']:6} ({all_['ours'] / max(all_['bars'], 1):4.0%}) {all_['ships']:6}")
print('gave up (part-bars):', dict(sum(gave.values(), collections.Counter()).most_common(10)))
for e, n in errs.most_common(5):
    print('error', n, e)
