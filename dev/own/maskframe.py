"""maskframe.py SET [N]: a page's frame (staves, systems, bar columns) from the detector's
staffLine and barline masks, against Audiveris's, per page; and the answer's bar count."""
import sys, pickle
import xml.etree.ElementTree as ET
from pathlib import Path
import os
import numpy as np
from PIL import Image
from scipy import ndimage
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import omr, detector


INK_LINES = os.environ.get("OWN_INK_LINES", "1") != "0"
ALIGNED = os.environ.get("OWN_ALIGNED", "1") != "0"


def _follow(gray, y, xa, xb, thin, gap):
    """A staff line followed along the page's ink from a piece of it (xa..xb at height y,
    page px): column by column, the dark run nearest where it last stood, if thin (shorter
    than `thin` and not reaching the window's edge), or any ink just there (a head, a slur
    along it: the line keeps its height); a break of up to `gap` columns. (x0, x1, [(x, y)])."""
    h, w = gray.shape
    pts = []
    for step, start in ((1, xb), (-1, xa - 1)):
        yc, miss, x = y, 0, start
        while 0 <= x < w and miss <= gap:
            lo, hi = int(yc) - thin, int(yc) + thin + 1
            if lo < 0 or hi > h:
                break
            col = gray[lo:hi, x] < 140
            got = None
            if col.any() and not col[0] and not col[-1]:
                edges = np.flatnonzero(np.diff(np.r_[0, col.astype(np.int8), 0]))
                runs = list(zip(edges[::2], edges[1::2]))
                r0, r1 = min(runs, key=lambda r: abs((r[0] + r[1] - 1) / 2 + lo - yc))
                if r1 - r0 < thin and abs((r0 + r1 - 1) / 2 + lo - yc) <= 2:
                    got = (r0 + r1 - 1) / 2 + lo
            if got is not None:
                yc, miss = got, 0
                pts.append((x, yc))
            elif col[thin - 2:thin + 3].any():
                miss = 0   # (ink where the line runs, a head or a slur over it: it goes on)
                pts.append((x, yc))
            else:
                miss += 1
            x += step
    if not pts:
        return None
    xs = [x for x, _ in pts]
    return min(xs), max(xs) + 1, sorted(pts)


def lines_of(mask, sp, gray=None, cell=None):
    """Staff lines: long runs of the staffLine mask, small breaks closed. Each as (y at sample
    columns, x0, x1), in mask cells. With the page (gray, page px; cell: mask cells a pixel),
    a piece of line too short to count is followed along the ink: a staff printed smaller
    than the rest (a solo part over its piano accompaniment) the network half sees."""
    closed = ndimage.binary_closing(mask, structure=np.ones((1, max(3, int(2 * sp)))))
    lab, n = ndimage.label(closed)
    out, short = [], []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None:
            continue
        x0, x1 = sl[1].start, sl[1].stop
        if x1 - x0 < 0.15 * mask.shape[1] and sl[0].stop - sl[0].start <= 0.5 * sp and x1 - x0 >= sp:
            short.append((i, sl))
        if x1 - x0 < 0.15 * mask.shape[1] or sl[0].stop - sl[0].start > 3 * sp + (x1 - x0) * 0.08:
            continue
        sub = lab[sl] == i
        ys, xs = np.nonzero(sub)
        cols = {}
        for y, x in zip(ys, xs):
            cols.setdefault(x, []).append(y)
        xy = sorted((x + x0, np.mean(v) + sl[0].start) for x, v in cols.items())
        out.append((np.array(xy), x0, x1))
    if INK_LINES and gray is not None and short:
        thin, gap = max(3, int(0.3 * sp / cell)), int(1.5 * sp / cell)
        done = []   # (y, x0, x1) page px of the lines followed
        # (only away from the staves the mask gives whole: by one, a piece is a ledger line's)
        whole = [(y_at(t, (a + b) / 2) - 1.5 * sp, y_at(bt, (a + b) / 2) + 1.5 * sp, a, b) for t, bt, a, b in staves_of(out, sp)]
        for i, sl in sorted(short, key=lambda t: -(t[1][1].stop - t[1][1].start)):
            y = (sl[0].start + sl[0].stop) / 2
            if any(lo <= y <= hi and a < sl[1].stop and sl[1].start < b for lo, hi, a, b in whole):
                continue
            if any(abs(y_at(l, (sl[1].start + sl[1].stop) / 2) - y) < 0.3 * sp and l[1] <= sl[1].start and sl[1].stop <= l[2] for l in out):
                continue   # (a piece of a line already found)
            ya, xa, xb = y / cell, int(sl[1].start / cell), int(sl[1].stop / cell)
            if any(abs(dy - ya) < 0.3 * sp / cell and dx0 <= xa and xb <= dx1 for dy, dx0, dx1 in done):
                continue
            got = _follow(gray, ya, xa, xb, thin, gap)
            if got is None or (got[1] - got[0]) * cell < 0.15 * mask.shape[1]:
                continue
            done.append((ya, got[0], got[1]))
            xy = np.array([(x * cell, yy * cell) for x, yy in got[2][::max(1, int(1 / cell))]])
            out.append((xy, int(got[0] * cell), int(got[1] * cell) + 1))
    return out


def y_at(line, x):
    xy = line[0]
    return float(np.interp(x, xy[:, 0], xy[:, 1]))


def staves_of(lines, sp):
    """Five lines a space apart where they overlap: a staff (top, bottom as functions of x).
    Of a run of more than five so spaced (ledger lines over a run of high chords, closed into
    one long line), the five longest together: a staff's lines run its whole width."""
    lines = sorted(lines, key=lambda l: y_at(l, (l[1] + l[2]) / 2))
    used, staves = set(), []
    for i, l in enumerate(lines):
        if i in used:
            continue
        group = [i]
        for j in range(i + 1, len(lines)):
            if j in used:
                continue
            a, b = lines[group[-1]], lines[j]
            lo, hi = max(a[1], b[1]), min(a[2], b[2])
            if hi - lo < 0.3 * min(a[2] - a[1], b[2] - b[1]):
                continue
            x = (lo + hi) / 2
            d = y_at(b, x) - y_at(a, x)
            if 0.6 * sp <= d <= 1.5 * sp:
                group.append(j)
                if len(group) == 7:
                    break
            elif d > 1.5 * sp:
                break
        if len(group) > 5 and FIVE_LONGEST:
            k = max(range(len(group) - 4), key=lambda k: sum(lines[g][2] - lines[g][1] for g in group[k:k + 5]))
            if k:
                continue   # (this line is not the staff's top: the staff starts at a later one)
            group = group[:5]
        group = group[:5]
        if len(group) == 5:
            used |= set(group)
            g = [lines[k] for k in group]
            staves.append((g[0], g[4], min(l[1] for l in g), max(l[2] for l in g)) if UNION else (g[0], g[4], max(l[1] for l in g), min(l[2] for l in g)))
    return staves


import os
DETAIL = []
FULL = []   # per system: (its staves, its bar ends' x, its left edge), mask cells
STEMS = os.environ.get('STEMS', '1') == '1'
CONTENT = os.environ.get('CONTENT', '1') == '1'
END = os.environ.get('END', '1') == '1'
BRACES = os.environ.get('BRACES', '1') == '1'
UNION = os.environ.get('UNION', '1') == '1'
UNIFORM = os.environ.get('UNIFORM', '1') == '1'
FIVE_LONGEST = os.environ.get('FIVE_LONGEST', '1') == '1'
MARK_REACH = float(os.environ.get('MARK_REACH', '5'))   # (spaces past a line's staves a bar's notes may stand)


def frame(found, gray=None):
    c, sp = found.cell, found.space * found.cell
    lines = lines_of(found.masks['staffLine'], sp, gray, c)
    staves = staves_of(lines, sp)
    bar = found.masks['barline']
    lab, n = ndimage.label(ndimage.binary_closing(bar, structure=np.ones((max(3, int(0.6 * sp)), 1))))
    bars = []   # (x, y0, y1) of each barline stroke
    for sl in ndimage.find_objects(lab):
        if sl is None:
            continue
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        if h >= 2.5 * sp and w <= 1.5 * sp:
            bars.append(((sl[1].start + sl[1].stop) / 2, sl[0].start, sl[0].stop))
    staves.sort(key=lambda s: y_at(s[0], (s[2] + s[3]) / 2))
    # (a barline the detector drew as a stem: one that starts on a staff's top line and ends on
    # a staff's bottom line, no head at either end)
    heads = [((g[0] + g[2]) / 2 * c, (g[1] + g[3]) / 2 * c) for g in found.signs if 0xE0A0 <= g[4] <= 0xE0FF and g[5] >= 0.5]
    rests = [((g[0] + g[2]) / 2 * c, (g[1] + g[3]) / 2 * c) for g in found.signs if 0xE4E0 <= g[4] <= 0xE4FF and g[5] >= 0.5]
    # (a number over a bar: the bar count of a multi-bar rest, whose bar the detector may not see)
    numbers = [((g[0] + g[2]) / 2 * c, (g[1] + g[3]) / 2 * c) for g in found.signs if 0xE080 <= g[4] <= 0xE089 and g[5] >= 0.5]
    slab, _ = ndimage.label(ndimage.binary_closing(found.masks['stem'], structure=np.ones((max(3, int(0.6 * sp)), 1))))
    if STEMS:
        for sl in ndimage.find_objects(slab):
            if sl is None or sl[0].stop - sl[0].start < 3 * sp or sl[1].stop - sl[1].start > 1.5 * sp:
                continue
            x, y0, y1 = (sl[1].start + sl[1].stop) / 2, sl[0].start, sl[0].stop
            tops = [y_at(st[0], x) for st in staves if st[2] - sp <= x <= st[3] + sp]
            bots = [y_at(st[1], x) for st in staves if st[2] - sp <= x <= st[3] + sp]
            if any(abs(y0 - t) <= 0.5 * sp for t in tops) and any(abs(y1 - b) <= 0.5 * sp for b in bots) \
                    and not any(abs(hx - x) <= 1.2 * sp and (abs(hy - y0) <= sp or abs(hy - y1) <= sp) for hx, hy in heads):
                bars.append((x, y0, y1))
    # the staves a stroke spans (its ends within a space of a staff's outer lines)
    def touches(b, s):
        top, bot = y_at(s[0], b[0]), y_at(s[1], b[0])
        return b[1] <= top + sp and b[2] >= bot - sp and s[2] - sp <= b[0] <= s[3] + sp
    parent = list(range(len(staves)))
    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    on = [[k for k, s in enumerate(staves) if touches(b, s)] for b in bars]
    for ks in on:
        for a, b in zip(ks, ks[1:]):
            parent[root(b)] = root(a)
    if BRACES:
        # (a brace at the line's left joins the staves it spans: on old prints the barlines
        # stop at each staff, and the gap between a piano's staves can be wide)
        for g in found.signs:
            if g[4] != 0xE000 or g[5] < 0.5:
                continue
            x, y0, y1 = (g[0] + g[2]) / 2 * c, g[1] * c, g[3] * c
            ks = [k for k, st in enumerate(staves) if y_at(st[0], st[2]) >= y0 - sp and y_at(st[1], st[2]) <= y1 + sp
                  and abs(st[2] - x) < 6 * sp]
            for a_, b_ in zip(ks, ks[1:]):
                parent[root(b_)] = root(a_)
    systems = {}
    for k in range(len(staves)):
        systems.setdefault(root(k), []).append(k)
    if UNIFORM:
        # (a page's lines have the same staves: loose staves joined into the usual size where
        # their spacing is that of the lines found whole)
        groups = sorted(systems.values())
        sizes = [len(g) for g in groups]
        n = max(set(sizes), key=sizes.count) if sizes else 1
        mid = lambda k: y_at(staves[k][0], (staves[k][2] + staves[k][3]) / 2)
        inner = [mid(g[i + 1]) - mid(g[i]) for g in groups if len(g) == n for i in range(n - 1)]
        if n > 1 and inner:
            gap = float(np.median(inner))
            out_g, run = [], []
            for g in groups + [None]:
                if g is not None and len(g) == 1:
                    run.append(g[0])
                    continue
                while len(run) >= n:
                    cand = run[:n]
                    if all(mid(b) - mid(a) <= 1.3 * gap for a, b in zip(cand, cand[1:])):
                        out_g.append(cand)
                        run = run[n:]
                    else:
                        out_g.append(run[:1])
                        run = run[1:]
                out_g += [[k] for k in run]
                run = []
                if g is not None:
                    out_g.append(g)
            systems = {i: g for i, g in enumerate(out_g)}
    if ALIGNED:
        # (a group of staves over another whose barlines stand where its own do, together the
        # page's usual size: one line, its barlines broken between them, a voice's over its
        # piano's with the words between)
        groups = sorted(systems.values())
        sizes = [len(g) for g in groups]
        n = max(set(sizes), key=sizes.count) if sizes else 1
        xs_of = lambda g: sorted(b[0] for b, o in zip(bars, on) if set(o) & set(g))
        merged = []
        for g in groups:
            if merged and len(merged[-1]) + len(g) == n and len(merged[-1]) < n and len(g) < n:
                a, b = xs_of(merged[-1]), xs_of(g)
                top_b = y_at(staves[g[0]][0], (staves[g[0]][2] + staves[g[0]][3]) / 2)
                bot_a = y_at(staves[merged[-1][-1]][1], (staves[merged[-1][-1]][2] + staves[merged[-1][-1]][3]) / 2)
                hits = sum(1 for x in a if any(abs(x - y) <= 0.6 * sp for y in b))
                if top_b - bot_a <= 10 * sp and len(a) >= 2 and hits >= max(2, 0.8 * len(a)):
                    merged[-1] = merged[-1] + g
                    continue
            merged.append(list(g))
        systems = {i: g for i, g in enumerate(merged)}
    out = []
    for ks in sorted(systems.values()):
        xs = sorted(b[0] for b, o in zip(bars, on) if set(o) & set(ks))
        cols = []
        for x in xs:
            if cols and x - cols[-1][-1] <= 1.6 * sp:
                cols[-1].append(x)
            else:
                cols.append([x])
        left = min(staves[k][2] for k in ks)
        cols = [col for col in cols if np.mean(col) - left > 2 * sp]   # (the line's opening stroke)
        y0 = min(y_at(staves[k][0], left) for k in ks) - 2 * sp
        y1 = max(y_at(staves[k][1], left) for k in ks) + 2 * sp
        # (notes high or low on ledger lines count too: a bar of them is still a bar)
        reach = (MARK_REACH - 2) * sp
        marks = sorted(x for x, y in heads + rests if y0 - reach <= y <= y1 + reach)
        counts = sorted(x for x, y in numbers if y0 <= y <= y1)   # (a multi-bar rest's count, a time signature)
        if END:
            # (notes past the last barline found: the staff's end closes their bar, its barline
            # unseen, as the final one of a piece often is)
            right = max(staves[k][3] for k in ks)
            last = np.mean(cols[-1]) if cols else left
            over = [x for x, y in numbers if y0 <= y < y0 + 2 * sp]   # (a multi-bar rest's count; not a courtesy time signature)
            if right - last > 2 * sp and any(last < m < right for m in marks + over):
                cols.append([right])
        if CONTENT:
            # (a column with no note or rest since the one before ends no bar: a repeat sign
            # after the line's clef and key)
            marks = sorted(marks + counts)
            kept, prev = [], left
            for col in cols:
                x = np.mean(col)
                if any(prev < m < x for m in marks):
                    kept.append(col)
                    prev = x
            cols = kept
        out.append((len(ks), len(cols)))
        DETAIL.append([round(np.mean(col) / c) for col in cols])
        FULL.append(([staves[k] for k in ks], [float(np.mean(col)) for col in cols], left))
    return out


SETS = Path('/internal/sheets-test/kept/sets')
s = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 999
args = (SETS / s / 'args.txt').read_text().split()
tot = [0, 0, 0, 0, 0, 0]
for arg in args[:n]:
    pdf, truth = arg.split('=')
    d = SETS / s / 'keep' / Path(pdf).stem
    if not (d / 'score.omr').exists():
        continue
    pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
    try:
        book = omr.load(d / 'score.mxl', d / 'score.omr', pages)
    except Exception as e:
        print(Path(pdf).stem, 'load failed', e)
        continue
    t = ET.parse(truth).getroot() if truth.endswith('xml') else None
    nt = len(t.find('part').findall('measure')) if t is not None else None
    au = {}
    for sy in book.systems:
        au.setdefault(sy.sheet, []).append((len(sy.staves), len(sy.stacks)))
    ours, detail, aud = {}, {}, {}
    for i, g in enumerate(pages, 1):
        if g.ndim == 3:
            g = np.array(Image.fromarray(g).convert('L'))
        il = float(np.median([sy.interline for sy in book.systems if sy.sheet == i])) if any(sy.sheet == i for sy in book.systems) else None
        DETAIL.clear()
        ours[i] = frame(detector.page(g, il))
        detail[i] = list(DETAIL)
        aud[i] = [[round(x.right) for x in sy.stacks] for sy in book.systems if sy.sheet == i]
    na = sum(b for v in au.values() for _, b in v)
    no = sum(b for v in ours.values() for _, b in v)
    same = sum(1 for i in au if au[i] == ours.get(i))
    tot[0] += na; tot[1] += no; tot[2] += nt or 0; tot[3] += same; tot[4] += len(au)
    tot[5] += (nt is not None and no == nt)
    print(f'{Path(pdf).stem[:34]:34} answer {nt}  audiveris {na}  ours {no}  pages same {same}/{len(au)}', flush=True)
    for i in sorted(set(au) | set(ours)):
        if au.get(i) != ours.get(i):
            print(f'    p{i} audiveris {au.get(i)}')
            print(f'    p{i} ours      {ours.get(i)}')
            for a_, o_ in zip(aud.get(i, []), detail.get(i, [])):
                if len(a_) != len(o_):
                    print('      audiveris bar ends', a_, '\n      ours           ', o_)
print('TOTAL answer', tot[2], 'audiveris', tot[0], 'ours', tot[1], 'pages same', tot[3], '/', tot[4], 'pieces ours = answer', tot[5])
