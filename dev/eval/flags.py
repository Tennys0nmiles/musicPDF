"""How well the red flags work, and which reason raised each: the repairs run again on kept
readings (no reader needed), every flag's reasons noted, then the flags held against the answer.

    flags.py run KEEPDIR OUTDIR PDF=TRUTH...       -> OUTDIR/<piece>.musicxml, OUTDIR/reasons.json
    flags.py show [--html] NAME=OUTDIR[,OUTDIR][=midi:ARGSFILE] ...    the tables

A wrong bar is one xbars.py finds no equal bar for (pitches and starts, all parts pooled); for a
set whose answer is a MIDI file, midibars.py's. xbars gives the answer's bar numbers and flags are
the reading's, so each wrong bar is paired with the bar read in its place (the bars between two
matched ones, laid side by side by what notes they share): a bar lost early in a page would
otherwise put every later flag one off. A bar never read has no partner: it is wrong and silent.
WEAK reasons are noted but no longer flag (MUSICPDF_FLAG_WEAK=1 brings them back)."""
import collections, json, os, pickle, sys
from pathlib import Path

REPO = os.environ.get('REPO', str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, REPO)
sys.path.insert(1, str(Path(__file__).resolve().parent))
WEAK = ('re-read differently', 'mark the print lacks')
NOTED = 're-read the same'   # (never a flag: the re-reader read the bar as the reader did)


def run(keep: Path, out: Path, args: list[str]):
    import numpy as np
    from PIL import Image
    import xml.etree.ElementTree as ET
    import tempfile
    import omr, fixup, signs, rebar, rhythm, columns
    from musicpdf import Options, process
    if os.environ.get('MUSICPDF_READER') == 'own':
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'own'))
        import foundcache  # noqa: F401  (the detector's pages cached: FOUND_CACHE)
    out.mkdir(parents=True, exist_ok=True)
    cur: dict[str, set] = {}
    marked: list = []   # (bar elements flagged for a reason of their own, until their places are known)

    def bars(s):   # {(part, bar)} or {bar}, 0-based -> {bar}
        return {x[1] if isinstance(x, tuple) else x for x in s or ()}

    def wrap(mod, name, label, pick=lambda r: r):
        f = getattr(mod, name)

        def g(*a, **k):
            r = f(*a, **k)
            cur.setdefault(label, set()).update(bars(pick(r)))
            if f is solve:
                cur.setdefault(NOTED, set()).update(bars(r[1]))
            return r
        setattr(mod, name, g)
    solve = rebar.solve
    wrap(signs, 'fix_clefless', 'clef guessed')
    wrap(signs, 'fix', 'signs doubtful')
    wrap(rhythm, 'solve', 'rhythm guessed')
    wrap(columns, 'solve', 'columns re-timed')
    wrap(signs, 'made_up_marks', 'mark the print lacks')
    wrap(signs, 'unread_accidentals', 'accidental unread')
    wrap(signs, 'unprinted_pitches', 'unprinted pitch')
    wrap(rebar, 'solve', 're-read differently', lambda r: r[0])
    for n, label in (('_unsure_measures', 'reader unsure'), ('_dropped_heads', 'heads dropped'),
                     ('_empty_staves', 'empty staff'), ('_untimed', 'untimed notes'),
                     ('_split_parts', 'split parts'), ('_missed_staves', 'missed staff')):
        wrap(fixup, n, label)
    pack, flag, drop, rests = fixup._pack_voices, fixup._flag, fixup.drop_marked, fixup._multi_rests

    def pack_(m):
        r = pack(m)
        if r:
            marked.append(('voices packed', m))
        return r

    def flag_(m, expected, unsure=False):
        # (the bar's length asked on its own, also where another reason flags it already)
        if m.get('implicit') != 'yes' and expected is not None and fixup._misfilled(m, expected):
            marked.append(('bar length', m))
        return flag(m, expected, unsure)

    def drop_(score, flagged, book=None):
        parts = [p.findall('measure') for p in score.findall('part')]
        place = {id(m): i for ms in parts for i, m in enumerate(ms)}
        for label, m in marked:
            cur.setdefault(label, set()).add(place[id(m)])
        cur.setdefault('heads unread', set()).update(bars(getattr(book, 'unread_heads', set())))
        n = min((len(ms) for ms in parts), default=0)
        gone = [i for i in range(n) if any(ms[i].get(signs.DROP) for ms in parts)]
        for k in cur:
            cur[k] = {i - sum(g < i for g in gone) for i in cur[k] if i not in gone}
        return drop(score, flagged, book)

    def rests_(score, book):
        r = rests(score, book)
        for m, n in sorted(r, reverse=True):
            for k in cur:
                cur[k] = {i + n if i > m else i for i in cur[k]}
        return r
    fixup._pack_voices, fixup._flag, fixup.drop_marked, fixup._multi_rests = pack_, flag_, drop_, rests_
    res = {}
    for arg in args:
        pdf, _ = map(Path, arg.split('='))
        d = keep / pdf.stem
        cur.clear(), marked.clear()
        try:
            pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
            if os.environ.get('MUSICPDF_READER') == 'own':   # (our own reader, from the same pages)
                book = omr.read_own(pages, pdf, Path(tempfile.mkdtemp()))
            else:
                old = pickle.load(open(d / 'book.pkl', 'rb'))
                book = omr.load(d / 'score.mxl', d / 'score.omr', pages)
                book.text = old.text
                if os.environ.get('TEXT'):
                    import pdftext
                    book.text = pdftext.PdfText(pdf, omr.DPI) or None
            omr.run = lambda *a, _b=book, **k: _b
            r = process(pdf, Options(semitones=0))
            flagged, last = list(r.flagged), None
            if (d / 'score-pages').exists():   # (pages past N are a separate part the answer lacks)
                n = int((d / 'score-pages').read_text())
                last = max(st.measure for sy in book.systems if sy.sheet <= n for st in sy.stacks)
                root = ET.fromstring(r.xml)
                for part in root.findall('part'):
                    for m in part.findall('measure')[last + 1:]:
                        part.remove(m)
                r.xml = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root)
                flagged = [f for f in flagged if f <= last + 1]
            (out / f'{pdf.stem}.musicxml').write_bytes(r.xml)
            res[pdf.stem] = {'arg': arg, 'flagged': flagged,
                             'reasons': {k: sorted(i + 1 for i in v if last is None or i <= last)
                                         for k, v in cur.items() if v}}
            print(f'{pdf.stem}: flagged {flagged}', flush=True)
        except Exception as e:
            print(f'{pdf.stem}: ERROR {e!r}'[:200], flush=True)
    json.dump(res, open(out / 'reasons.json', 'w'), indent=1)


def partners(t: list, r: list, right: dict[int, int]) -> dict[int, int]:
    """Each wrong bar of the answer -> the bar read in its place: between two bars matched, the
    bars left on both sides paired in order, most notes shared first, as many as there are."""
    out = {}
    stops = [(-1, -1)] + sorted(right.items()) + [(len(t), len(r))]
    for (a0, b0), (a1, b1) in zip(stops, stops[1:]):
        A, B = range(a0 + 1, a1), range(b0 + 1, b1)
        if not A or not B:
            continue

        def like(i, j):
            both = sum((t[i] & r[j]).values())
            return 1 + 2 * both / max(sum(t[i].values()) + sum(r[j].values()), 1)   # (1: a pair beats none)
        L = [[0.0] * (len(B) + 1) for _ in range(len(A) + 1)]
        for x in range(len(A) - 1, -1, -1):
            for y in range(len(B) - 1, -1, -1):
                L[x][y] = max(L[x + 1][y + 1] + like(A[x], B[y]), L[x + 1][y], L[x][y + 1])
        x = y = 0
        while x < len(A) and y < len(B):
            if L[x][y] == L[x + 1][y + 1] + like(A[x], B[y]):
                out[A[x]] = B[y]
                x, y = x + 1, y + 1
            elif L[x][y] == L[x + 1][y]:
                x += 1
            else:
                y += 1
    return out


def matched(t: list, r: list) -> dict[int, int]:
    """xbars.aligned, with the bar read that each matched bar of the answer equals."""
    n, m = len(t), len(r)
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if t[i] == r[j] else max(L[i + 1][j], L[i][j + 1])
    out, i, j = {}, 0, 0
    while i < n and j < m:
        if t[i] == r[j]:
            out[i] = j; i += 1; j += 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def judge(outs: list[Path], midi: dict[str, str]) -> list[dict]:
    """Per piece: bars, wrong ones (answer's count), read-wrong bars (1-based), never read, flags."""
    import xbars
    rows = []
    for out in outs:
        for stem, p in json.load(open(out / 'reasons.json')).items():
            xml = (out / f'{stem}.musicxml').read_bytes()
            if midi:
                if stem not in midi:
                    continue
                sys.path.insert(0, '/internal/sheets-test/harness')
                import midibars
                n, wrong = midibars.judge(xml, midi[stem])
                bad, lost, extra, total, nread = {i + 1 for i in wrong}, 0, 0, n, n
            else:
                t = xbars.pooled(Path(p['arg'].split('=')[1]).read_bytes())
                r = xbars.pooled(xml)
                right = matched(t, r)
                pair = partners(t, r, right)
                wrong = [i for i in range(len(t)) if i not in right]
                bad = {pair[i] + 1 for i in wrong if i in pair}
                # (a bar read that the answer has no place for is wrong as well, but is no bar of the answer)
                over = {j + 1 for j in range(len(r))} - bad - {j + 1 for j in right.values()}
                lost, extra, total, nread = len(wrong) - len(bad), over, len(t), len(r)
            rows.append({'stem': stem, 'bars': total, 'read': nread, 'bad': bad, 'lost': lost, 'extra': extra or set(),
                         'flags': set(p['flagged']), 'same': set(p['reasons'].get(NOTED, ())),
                         'why': {k: set(v) for k, v in p['reasons'].items() if k != NOTED}})
    return rows


def count(rows: list[dict], flags) -> dict:
    c = collections.Counter()
    for p in rows:
        f = flags(p)
        c['bars'] += p['bars']
        c['wrong'] += len(p['bad']) + p['lost']
        c['lost'] += p['lost']
        c['caught'] += len(f & p['bad'])
        c['flagged'] += len(f)
        c['extra'] += len(f & p['extra'])   # (flags on bars that should not be there: right to flag)
    return c


def show(args: list[str]):
    html = '--html' in args
    args = [a for a in args if a != '--html']
    sets = {}
    for a in args:
        name, outs, *mid = a.split('=', 2)
        midi = dict(x.split('=') for x in Path(mid[0][5:]).read_text().split()) if mid else {}
        sets[name] = judge([Path(o) for o in outs.split(',')], midi)
    now = lambda p: p['flags']
    before = lambda p: p['flags'] | set().union(*(p['why'].get(k, set()) for k in WEAK))
    every = [p for rows in sets.values() for p in rows]

    def line(name, c):
        right, good = c['bars'] - c['wrong'], c['caught'] + c['extra']
        false = c['flagged'] - good
        pc = lambda a, b: f'{100 * a / b:.0f}%' if b else '-'
        if html:
            b, e = ('<b>', '</b>') if name == 'All sets' else ('', '')
            cell = lambda s: f'<td class="n">{b}{s}{e}</td>'
            print(f'<tr><td>{b}{name}{e}</td>' + cell(c['wrong']) + cell(f"{c['caught']} ({pc(c['caught'], c['wrong'])})")
                  + cell(c['wrong'] - c['caught']) + '<td class="meter"><div class="track"><div class="fill" style="width:'
                  + f"{100 * c['caught'] / max(c['wrong'], 1):.1f}" + '%"></div></div></td>' + cell(c['flagged'])
                  + cell(f"{good} ({pc(good, c['flagged'])})") + cell(f'{false} of {right} ({pc(false, right)})') + '</tr>')
        else:
            print(f"{name:30s} bars {c['bars']:5d} wrong {c['wrong']:4d} (not read {c['lost']:3d})  caught {c['caught']:4d} {pc(c['caught'], c['wrong']):>4s}"
                  f"  flags {c['flagged']:4d} right {good:4d} {pc(good, c['flagged']):>4s}  right bars flagged {false:4d}/{right:<5d} {pc(false, right):>4s}")
    for rule, label in ((now, 'as shipped'), (before, 'with the weak reasons')):
        if not html:
            print(f'--- flags {label}')
        for name, rows in sets.items():
            line(name, count(rows, rule))
        line('All sets', count(every, rule))
        if html:
            return
    for name, rows in list(sets.items()) + [('All sets', every)]:
        print(f'\n--- {name}: each reason (a bar may have several); alone: bars only it flags')
        tab = collections.defaultdict(collections.Counter)
        for p in rows:
            wrong = p['bad'] | p['extra']
            for k, v in p['why'].items():
                rest = set().union(*(p['why'][o] for o in p['why'] if o != k and o not in WEAK))
                tab[k].update(n=len(v), w=len(v & wrong), a=len(v - rest), aw=len((v - rest) & wrong))
            tab['(no reason noted)'].update(n=len(p['flags'] - set().union(*p['why'].values())) if p['why'] else len(p['flags']))
        for k, c in sorted(tab.items(), key=lambda kv: -kv[1]['n']):
            if c['n']:
                print(f"  {k + (' *' if k in WEAK else ''):24s} bars {c['n']:4d} wrong {c['w']:4d} {100 * c['w'] / c['n']:3.0f}%   alone {c['a']:4d} wrong {c['aw']:4d}"
                      f" {100 * c['aw'] / max(c['a'], 1):3.0f}%")


if __name__ == '__main__':
    if sys.argv[1] == 'run':
        run(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4:])
    else:
        show(sys.argv[2:])
