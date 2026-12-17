"""Two runs of flags.sh held against each other, set by set: bars right before and after, how many
bars the change touched, and which were won and lost.
    compare.py RUN_A RUN_B [-v]     (folders under $WORK/flags)"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import flags, xbars

SETS = Path('/internal/sheets-test/kept/sets')
NAMES = {'scan': 'Real scans', 'photo': 'Real phone photos', 'gp1': 'iPhone photos 1', 'gp2': 'iPhone photos 2', 'old': 'Old prints',
         'devos': 'Simulated scans, OpenScore', 'devmu': 'Simulated scans, Mutopia', 'os5': 'Born-digital, OpenScore',
         'ms': 'Born-digital, MuseScore', 'set3': 'Born-digital, set 3', 'mut5': 'Born-digital, Mutopia', 'song': "The owner's song", 'shen': "The owner's song 2"}
a, b = (Path(p) for p in sys.argv[1:3])
midi = dict(x.split('=') for x in (SETS / 'mid-mut.txt').read_text().split())
for s, name in NAMES.items():
    if not (a / s / 'reasons.json').exists() or not (b / s / 'reasons.json').exists():
        continue
    ra, rb = ({r['stem']: r for r in flags.judge([d / s], midi if s in ('devmu', 'mut5') else {})} for d in (a, b))
    ok = [sum(r['bars'] - len(r['bad']) - r['lost'] for r in x.values()) for x in (ra, rb)]
    touched = won = lost = 0
    detail = []
    for stem in sorted(set(ra) | set(rb)):
        if stem not in ra or stem not in rb:
            detail.append(f'{stem}: read in one run only')
            continue
        pa, pb = (xbars.pooled((d / s / f'{stem}.musicxml').read_bytes()) for d in (a, b))
        t = sum(x != y for x, y in zip(pa, pb)) + abs(len(pa) - len(pb))
        w, l = sorted(ra[stem]['bad'] - rb[stem]['bad']), sorted(rb[stem]['bad'] - ra[stem]['bad'])
        touched, won, lost = touched + t, won + len(w), lost + len(l)
        if t:
            detail.append(f'{stem}: {t} bars touched, won {w} lost {l}')
    fl = [sum(len(r['flags']) for r in x.values()) for x in (ra, rb)]
    ca = [sum(len(r['flags'] & r['bad']) for r in x.values()) for x in (ra, rb)]
    n = sum(r['bars'] for r in ra.values())
    print(f'{name:28s} {ok[0]:5d} -> {ok[1]:5d} of {n:<5d} ({ok[1] - ok[0]:+d})  touched {touched:4d}, won {won}, lost {lost};  flags {fl[0]} -> {fl[1]}, wrong bars caught {ca[0]} -> {ca[1]}')
    if '-v' in sys.argv:
        for d in detail:
            print('     ', d)
