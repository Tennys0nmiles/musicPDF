"""giveup.py SET OUTDIR: flags.py run on SET's kept readings (MUSICPDF_REBAR as set), noting
why the re-reader gave up on each part-bar it was asked to read: OUTDIR/SET/giveup.jsonl,
one line per bar given up: piece, bar (1-based, the reader's numbering), part, whether the
bar was in doubt (fixes tried) and the reasons rebar.WHY heard."""
import json, sys
from pathlib import Path
sys.path.insert(0, '/internal/offload/projects/transposer/dev/eval')
import flags
import rebar

SETS = Path('/internal/sheets-test/kept/sets')
s, out = sys.argv[1], Path(sys.argv[2]) / sys.argv[1]
out.mkdir(parents=True, exist_ok=True)
seen, rows = set(), []
read_bar = rebar.read_bar


def logged(book, system, st, pi, part, length, *a, **k):
    rebar.WHY = []
    try:
        r = read_bar(book, system, st, pi, part, length, *a, **k)
    finally:
        why, rebar.WHY = rebar.WHY, None
    key = (str(book.mxl), st.measure, pi)
    if key not in seen and k.get('only') is None:   # (the first, whole-part read of the bar)
        seen.add(key)
        if r is None:
            rows.append({'piece': Path(str(book.mxl)).parent.name, 'bar': st.measure + 1, 'part': pi,
                         'doubt': k.get('fixes', True), 'why': why or ['(no page or staff)']})
    return r


rebar.read_bar = logged
args = (SETS / s / 'args.txt').read_text().split()
flags.run(SETS / s / 'keep', out, args)
with open(out / 'giveup.jsonl', 'w') as f:
    for r in rows:
        f.write(json.dumps(r) + '\n')
print(f'{s}: {len(rows)} part-bars given up', flush=True)
