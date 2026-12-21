"""addup.py SET OUTDIR: like giveup.py, and for each bar given up as "does not add up", our
events as first timed (staff number, x, heads, rest, length in quarters, dots, tuplet) and
Audiveris's chords in the same bar (staff, length in quarters, dots, tuplet, rest): OUTDIR/SET/addup.jsonl."""
import json, sys
from fractions import Fraction
from pathlib import Path
sys.path.insert(0, '/internal/offload/projects/transposer/dev/eval')
import flags
import rebar

SETS = Path('/internal/sheets-test/kept/sets')
s, out = sys.argv[1], Path(sys.argv[2]) / sys.argv[1]
out.mkdir(parents=True, exist_ok=True)
seen, rows = set(), []
read_bar, timed = rebar.read_bar, rebar._assemble
FIRST = [None]


def timed_(events, length, il, *a, **k):
    if FIRST[0] is None:
        FIRST[0] = [(e.staff, round(e.x), len(e.heads), e.rest is not None, str(e.length * 4), e.dots, str(e.tup)) for e in events]
    return timed(events, length, il, *a, **k)


def audiveris(m, div):
    chords = []
    for n in m.findall('note'):
        if n.find('grace') is not None:
            continue
        if n.find('chord') is not None and chords:
            continue
        d = int(n.findtext('duration') or 0)
        tm = n.find('time-modification')
        chords.append((int(n.findtext('staff') or 1), str(Fraction(d, div)), len(n.findall('dot')),
                       f"{tm.findtext('normal-notes')}/{tm.findtext('actual-notes')}" if tm is not None else '1',
                       n.find('rest') is not None))
    return chords


def logged(book, system, st, pi, part, length, *a, **k):
    rebar.WHY, FIRST[0] = [], None
    try:
        r = read_bar(book, system, st, pi, part, length, *a, **k)
    finally:
        why, rebar.WHY = rebar.WHY, None
    key = (str(book.mxl), st.measure, pi)
    if key not in seen and k.get('only') is None:
        seen.add(key)
        if r is None and why and why[0] == 'does not add up':
            _, _, div = rebar._clefs_keys(part, st.measure)
            m = part.findall('measure')[st.measure]
            staff_no = {kk: system.staff_parts[kk][1] for kk in range(len(system.staff_parts))}
            rows.append({'piece': Path(str(book.mxl)).parent.name, 'bar': st.measure + 1, 'part': pi,
                         'doubt': k.get('fixes', True), 'meter': str(length * 4),
                         'ours': [(staff_no.get(e[0], e[0]),) + e[1:] for e in FIRST[0] or []],
                         'audiveris': audiveris(m, div)})
    return r


rebar.read_bar, rebar._assemble = logged, timed_
flags.run(SETS / s / 'keep', out, (SETS / s / 'args.txt').read_text().split())
with open(out / 'addup.jsonl', 'w') as f:
    for r in rows:
        f.write(json.dumps(r) + '\n')
print(f'{s}: {len(rows)} part-bars that do not add up', flush=True)
