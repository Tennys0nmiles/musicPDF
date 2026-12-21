"""why.py KEEPDIR: per bar of a kept reading, what the re-reader reads or why it gives up."""
import os, sys, pickle
import numpy as np
from pathlib import Path
from PIL import Image
sys.path.insert(0, os.environ.get('REPO', '/internal/offload/projects/transposer'))
os.environ['MUSICPDF_REBAR'] = '0'
import omr, fixup, rebar, signs
d = Path(sys.argv[1])
old = pickle.load(open(d / 'book.pkl', 'rb'))
pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
book = omr.load(d / 'score.mxl', d / 'score.omr', pages); book.text = old.text
tree, flagged = fixup.fix(book, [])
score = tree.getroot()
why = {}
def wrap(name):
    f = getattr(rebar, name)
    def g(*a, **k):
        r = f(*a, **k)
        if r is None: why.setdefault('cur', name)
        return r
    setattr(rebar, name, g)
for n in ('_events', '_assemble'): wrap(n)


parts = score.findall('part')
rebar.WHY = []
for system in book.systems:
    for st in system.stacks:
        for pi, part in enumerate(parts):
            why.clear(); rebar.WHY.clear()
            meter = rebar._meter(part, st.measure)
            _, _, div = rebar._clefs_keys(part, st.measure)
            try:
                r = rebar.read_bar(book, system, st, pi, part, meter)
            except Exception as e:
                r = None; why['cur'] = f'{type(e).__name__}: {e}'
            m = part.findall('measure')[st.measure]
            if r is None:
                print(f'bar {st.measure} part {pi}: no ({why.get("cur", "?")} {rebar.WHY})')
            else:
                same = rebar._ours(r) == rebar._as_read(m, div)
                print(f'bar {st.measure} part {pi}: read, {"same as" if same else "DIFFERS from"} the score',
                      '' if same else sorted(rebar._ours(r) ^ rebar._as_read(m, div)))

if os.environ.get('BAR'):
    want = [int(x) for x in os.environ['BAR'].split(',')]
    for system in book.systems:
        for st in system.stacks:
            if st.measure not in want: continue
            found = rebar._found(book, system.sheet - 1); il = system.interline
            glyphs = [g for g in found.signs if g[5] >= rebar.SURE]
            pi = int(os.environ.get('PART', '1'))
            ks = [k for k, (p, _) in enumerate(system.staff_parts) if p == pi]
            evs = []
            for k in ks:
                ev = rebar._events(system, st, k, found, glyphs, il)
                print(f'-- bar {st.measure} staff {k}:', 'None' if ev is None else len(ev))
                evs += ev or []
            meter = rebar._meter(score.findall('part')[pi], st.measure)
            t = rebar._assemble(evs, meter, il, found, False) if evs else None
            print('   timed:', 'FAIL' if t is None else 'ok')
            for e in sorted(evs, key=lambda e: e.x):
                top, bot = system.staves[e.staff]
                pos = [round(((h[1] + h[3]) / 2 - top) / (il / 2)) for h in e.heads]
                print(f'   st{e.staff} x {e.x:6.0f} {"rest " + hex(e.rest[4]) if e.rest else "heads " + str(pos)} {e.base}{"." * e.dots} up {e.up} onset {e.onset}')

if os.environ.get('CROP'):
    for system in book.systems:
        for st in system.stacks:
            if st.measure == int(os.environ['CROP']):
                il = system.interline
                im = Image.fromarray(book.pages[system.sheet - 1])
                im.crop((int(st.left - il), int(system.staves[0][0] - 5 * il), int(st.right + il), int(system.staves[-1][1] + 5 * il))).save(f'{os.path.dirname(__file__)}/crop.png')

if os.environ.get('NOTES'):
    b = int(os.environ['NOTES']); pi = int(os.environ.get('PART', '1'))
    part = score.findall('part')[pi]
    m = part.findall('measure')[b]
    _, key, div = rebar._clefs_keys(part, b)
    print('key', key, 'score:', sorted((str(t), n.findtext('pitch/step') + (n.findtext('pitch/alter') or '') + n.findtext('pitch/octave'), n.findtext('accidental')) for _, t, n in signs._walk_measure(m, div) if n.find('pitch') is not None))
    for system in book.systems:
        for st in system.stacks:
            if st.measure == b:
                r = rebar.read_bar(book, system, st, pi, part, rebar._meter(part, b))
                print('ours:', sorted((str(e.onset), s + (str(a) if a else "") + str(o), str(acc)) for _, vs in r for g in vs for e in g if e.heads for s, a, o, acc in e.notes) if r else r)
