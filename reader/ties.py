"""Ties, read from the detector's tie-and-slur mask (a score read with no Audiveris has none
otherwise, and a tied note played twice is a wrong bar to the ear and to the MIDI judge).

An arc whose left end stands by a note's head and whose right end by the head of a later
note of the same pitch, on the same staff, is a tie between them (a slur joins different
pitches, or reaches past the next note). An arc that leaves a note at a line's end and
finds no head is tied on to that pitch at the next line's start. The note tied on keeps the
first's alteration (across a barline the key or an accidental may say otherwise) and shows
no accidental."""
import numpy as np
from scipy import ndimage

import os
JOIN = os.environ.get('OWN_TIE_JOIN', '1') != '0'
VOICED = os.environ.get('OWN_TIE_VOICED', '1') != '0'
INTO_HEAD = os.environ.get('OWN_TIE_INTO_HEAD', '1') != '0'   # (an arc's end inside its head, to the middle)
LINE_END_VOICE = os.environ.get('OWN_TIE_LINE_END', '1') != '0'   # (a tie on at a line's end: its voice's last note)
NEAREST_END = os.environ.get('OWN_TIE_NEAREST_END', '1') != '0'   # (a tie leaving the line: from the head it starts by)
SHORT_END = os.environ.get('OWN_TIE_SHORT_END', '1') != '0'   # (an arc that stops short of its note)
NEAREST_PAIR = os.environ.get('OWN_TIE_NEAREST_PAIR', '1') != '0'   # (of two heads of a pitch, the one at the arc's end)
OWN_HEAD = os.environ.get('OWN_TIE_OWN_HEAD', '1') != '0'   # (a tied head's other voice's copy is not between)
PDF_CURVES = os.environ.get('OWN_TIE_PDF_CURVES', '1') != '0'   # (a PDF's own curves for its arcs, not the mask's)
CHAINED = os.environ.get('OWN_TIE_CHAINED', '1') != '0'   # (a joined arc making no tie: its pieces each)
ONCE = os.environ.get('OWN_TIE_ONCE', '1') != '0'   # (a head tied on once and into once: two ties stacked, two pairs)
MIN_ARC = float(os.environ.get('OWN_TIE_MIN_ARC', '0.7'))   # (a scan's shortest arc, in spaces)
BAR_HANG = os.environ.get('OWN_TIE_BAR_HANG', '1') != '0'   # (a tie broken at a barline: on to the next bar's first note)
STEP = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}


def arcs(found, il: float, parts: bool = False) -> list[tuple]:
    """The mask's arcs: (x0, y at the left end, x1, y at the right end, height), page px; with
    parts, each as (arc, the pieces it was joined from)."""
    curves = getattr(found, 'curves', None) if PDF_CURVES else None
    if curves is not None:
        # (a born-digital page's own curves, each whole: a tie the mask would join to a slur it
        # touches stands apart, its tips where they are drawn)
        got = [(x0, y0, x1, y1, abs(b)) for x0, y0, x1, y1, b in curves if x1 - x0 >= 0.7 * il]
        return [(a, []) for a in got] if parts else got
    m = found.masks.get('slurTie') if found is not None and found.masks else None
    if m is None:
        return []
    c = found.cell
    lab, _ = ndimage.label(m)
    pieces = []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        ys, xs = np.nonzero(lab[sl] == i)
        xs, ys = xs + sl[1].start, ys + sl[0].start
        a, b = xs.min(), xs.max()
        end = max(1, 0.12 * (b - a))
        pieces.append([a / c, ys[xs <= a + end].mean() / c, (b + 1) / c, ys[xs >= b - end].mean() / c, ys.min() / c, (ys.max() + 1) / c])
    # (an arc the mask breaks in pieces, a thin one most: a piece that goes on where another
    # ends, at its height, under a space on, is the same arc; two ties on one pitch stand a
    # head apart, a space or more)
    out = []
    for q in sorted(pieces):
        near = [o for o in out if 0 <= q[0] - o[2] <= 0.8 * il and abs(q[1] - o[3]) <= 0.5 * il] if JOIN else []
        if near:
            o = min(near, key=lambda o: q[0] - o[2] + abs(q[1] - o[3]))
            o[2], o[3], o[4], o[5] = q[2], q[3], min(o[4], q[4]), max(o[5], q[5])
            o[6].append(q)
            continue
        out.append(list(q) + [[q]])
    arc = lambda a, y0, b, y1, lo, hi, *_: (a, y0, b, y1, hi - lo)
    least = MIN_ARC * il
    if parts:
        return [(arc(*o), [arc(*q) for q in o[6] if q[2] - q[0] >= least] if len(o[6]) > 1 else [])
                for o in out if o[2] - o[0] >= least]
    return [arc(*o) for o in out if o[2] - o[0] >= least]


def _into(x, il: float, y=None) -> float:
    """How far an arc's end may reach into a head: 0.8 of a space, or to the head's middle.
    (Anywhere along it for an end under or over the head was tried: -4 on the Mutopia sets.)"""
    return max(0.8 * il, (x[1][2] - x[1][0]) / 2 + 0.2 * il) if INTO_HEAD else 0.8 * il


def _one_head(x, y, il: float) -> bool:
    """Two notes on one printed head (two voices share it): not a note between a tie's ends."""
    return x[0] == y[0] and abs(x[1][0] - y[1][0]) < 0.3 * il and abs(x[1][1] - y[1][1]) < 0.3 * il


def _pitch(n):
    return n.findtext('pitch/step'), n.findtext('pitch/octave')


def _same(a, b) -> bool:
    """Two notes a tie may join: one step and octave, and no accidental printed on the second
    that alters it otherwise (a tied note is not marked again: an arc to D sharp from D is a slur)."""
    if _pitch(a) != _pitch(b):
        return False
    return b.find('accidental') is None or (a.findtext('pitch/alter') or '0') == (b.findtext('pitch/alter') or '0')


def _mark(n, way: str):
    if any(t.get('type') == way for t in n.findall('tie')):
        return
    import signs
    t = n.makeelement('tie', {'type': way})
    n.append(t)
    nt = n.find('notations')
    if nt is None:
        nt = n.makeelement('notations', {})
        n.append(nt)
    nt.append(nt.makeelement('tied', {'type': way}))
    n[:] = sorted(n, key=lambda el: signs.NOTE_ORDER.index(el.tag) if el.tag in signs.NOTE_ORDER else len(signs.NOTE_ORDER))


def _tie(a, b):
    _mark(a, 'start')
    _mark(b, 'stop')
    alter = a.findtext('pitch/alter')
    p = b.find('pitch')
    el = p.find('alter')
    if alter and alter != '0':
        if el is None:
            el = p.makeelement('alter', {})
            p.insert(1, el)
        el.text = alter
    elif el is not None:
        p.remove(el)
    acc = b.find('accidental')
    if acc is not None:
        b.remove(acc)


def tie(lines: list[dict]) -> int:
    """lines: a dict a line: 'found', 'il', 'right' (where its staves end), and 'notes':
    [(staff key, head box, note element, onset order)] in reading order. Lines in order; a
    staff key (part, staff number) is the same staff from line to line. Returns the ties made."""
    made, hanging = 0, {}
    for ln in lines:
        il, notes = ln['il'], ln['notes']
        # a tie left hanging at the last line's end: to the same pitch at this line's start
        for (key, _), a in hanging.items():
            firsts = [x for x in notes if x[0] == key]
            if not firsts:
                continue
            x0 = min(x[1][0] for x in firsts)
            b = next((x for x in firsts if x[1][0] - x0 < 1.5 * il and _same(a, x[2])), None)
            if b is not None:
                _tie(a, b[2])
                made += 1
        hanging = {}
        todo = list(arcs(ln['found'], il, parts=True)) if CHAINED else [(a, []) for a in arcs(ln['found'], il)]
        while todo:
            (ax0, ay0, ax1, ay1, h), pieces = todo.pop(0)
            if pieces:
                # (an arc joined from pieces making no tie whole: each piece on its own; two
                # ties in a chain meet under the middle head, a PDF's drawn under its bottom)
                if not _one(ln, notes, il, (ax0, ay0, ax1, ay1), hanging, try_only=True):
                    todo[:0] = [(q, []) for q in pieces]
                    continue
            made += _one(ln, notes, il, (ax0, ay0, ax1, ay1), hanging)
    return made


def _one(ln, notes, il, arc, hanging, try_only=False) -> int:
    """The tie one arc makes, 1 or 0; a tie left hanging at the line's end noted in hanging.
    With try_only, whether it makes one or hangs, nothing marked."""
    ax0, ay0, ax1, ay1 = arc

    def free(a, b):
        # (a note is tied on once and into once: of two ties stacked between two chords, each
        # nearer the upper notes, the second takes the next pair, not the first again)
        return not ONCE or not (any(t.get('type') == 'start' for t in a[2].findall('tie'))
                                or any(t.get('type') == 'stop' for t in b[2].findall('tie')))
    # (an arc starts by its head, or past the note's dot; its ends curve off the head's
    # middle by up to a space and a half, over or under it)
    # (or from inside its head, up to its middle: a PDF's tie leaves the head there)
    left = [x for x in notes if -_into(x, il, ay0) <= ax0 - x[1][2] <= 2.8 * il and abs((x[1][1] + x[1][3]) / 2 - ay0) < 1.6 * il]
    if not left:
        return 0
    right = [x for x in notes if -_into(x, il, ay1) <= x[1][0] - ax1 <= 1.5 * il and abs((x[1][1] + x[1][3]) / 2 - ay1) < 1.6 * il]
    # (by how far each head is off its end of the arc: up or down, and, two heads of a pitch
    # one after another, along: the one the arc leaves from ends where it starts)
    along = (lambda a, b: abs(ax0 - a[1][2]) + abs(b[1][0] - ax1)) if NEAREST_PAIR else (lambda a, b: 0)
    pairs = [(abs((a[1][1] + a[1][3]) / 2 - ay0) + abs((b[1][1] + b[1][3]) / 2 - ay1) + along(a, b), a, b) for a in left for b in right
             if a[0] == b[0] and b[1][0] > a[1][2] and _same(a[2], b[2]) and b[3] > a[3] and free(a, b)]
    ends_at = [x for x in notes if abs((x[1][0] + x[1][2]) / 2 - ax1) <= il and abs((x[1][1] + x[1][3]) / 2 - ay1) < 2.5 * il]
    pdf = getattr(ln['found'], 'curves', None) is not None
    if not pairs and not right and not ends_at and SHORT_END:
        # (a scan's tie thins to nothing before it reaches the next head: what is left of it
        # ends short of that note of its pitch, by up to two spaces and a half, in empty space
        # (a head within a space of its end, over or under it, is the one the arc reached: a
        # slur's); a PDF's own curve ends where it is drawn to, short only of the accidentals
        # its chord has before it)
        far = [x for x in notes if 1.5 * il < x[1][0] - ax1 <= 2.5 * il and abs((x[1][1] + x[1][3]) / 2 - ay1) < 1.6 * il]
        pairs = [(abs((a[1][1] + a[1][3]) / 2 - ay0) + abs((b[1][1] + b[1][3]) / 2 - ay1) + along(a, b), a, b) for a in left for b in far
                 if a[0] == b[0] and b[1][0] > a[1][2] and _same(a[2], b[2]) and b[3] > a[3] and free(a, b)
                 and not (pdf and not any(x[0] == b[0] and x[3] == b[3] and x[2].find('accidental') is not None for x in notes))]
        if pairs:
            right = right + far
    if not pairs and not right and not ends_at and BAR_HANG and not pdf:
        # (a tie the scan breaks at the barline it crosses, over a clef, key or time sign there:
        # what is left of it leaves its voice's last note and runs past the bar's other notes
        # on the staff to nothing; it goes on to that pitch at the next bar's first time, a few
        # spaces on, as a tie hanging at a line's end goes on to the next line's start. Not a
        # PDF's own curve: drawn whole across the barline, one ending at nothing is a slur's)
        def last(a):
            v = a[2].findtext('voice')
            return not any(x[0] == a[0] and x[3][0] == a[3][0] and x[3][1] > a[3][1] and x[2].findtext('voice') == v for x in notes)
        def past(a):
            return all(x[1][2] < ax1 + il for x in notes if x[0] == a[0] and x[3][0] == a[3][0])
        nxt = [x for x in notes if 0 < x[1][0] - ax1 <= 6 * il and x[3][1] == 0 and abs((x[1][1] + x[1][3]) / 2 - ay1) < 2.5 * il]
        pairs = [(abs((a[1][1] + a[1][3]) / 2 - ay0) + abs(b[1][0] - ax1) / il, a, b) for a in left for b in nxt
                 if a[0] == b[0] and b[3][0] == a[3][0] + 1 and _same(a[2], b[2]) and last(a) and past(a) and free(a, b)]
    if pairs:
        _, a, b = min(pairs, key=lambda p: p[0])
        # (the next note of that pitch on the staff: an arc past it is a slur; and the
        # next of its voice: an arc over another of its notes, from a chord to the same
        # chord with a note between, is a slur. Of each voice a shared head is in)
        between = [x for x in notes if x[0] == a[0] and a[3] < x[3] < b[3]
                   and not (OWN_HEAD and (_one_head(x, a, il) or _one_head(x, b, il)))]
        voices = {x[2].findtext('voice') for x in notes if x[0] == a[0] and x[1] == a[1]}
        if any(_pitch(x[2]) == _pitch(a[2]) for x in between) or (
                VOICED and all(any(x[2].findtext('voice') == v for x in between) for v in voices)):
            return 0
        if try_only:
            return 1
        _tie(a[2], b[2])
        # (a head two voices share is one key: each voice's copy is tied too)
        for x in notes:
            if x[0] == a[0] and x[2] is not a[2] and x[1] == a[1]:
                _mark(x[2], 'start')
            if x[0] == b[0] and x[2] is not b[2] and x[1] == b[1]:
                _tie(a[2], x[2])
        return 1
    if not right and ax1 > ln['right'] - 1.5 * il:
        # (the note it leaves: by its height, and by how close its head ends to the arc's start,
        # the arc between two heights; Rimsky's G after an F a step below)
        a = min(left, key=lambda x: abs((x[1][1] + x[1][3]) / 2 - ay0) + (abs(ax0 - x[1][2]) if NEAREST_END else 0))
        if LINE_END_VOICE:
            # (no later note on its staff of its pitch or of its voice: another voice may
            # go on past it, Handel's sixteenths under a tied quarter)
            later = [x for x in notes if x[0] == a[0] and x[1][0] > a[1][2]
                     and (_pitch(x[2]) == _pitch(a[2]) or x[2].findtext('voice') == a[2].findtext('voice'))]
        else:
            later = [x for x in notes if x[0] == a[0] and x[1][0] > a[1][2]]   # (its staff's last note)
        if not later:
            if try_only:
                return 1
            hanging[(a[0], _pitch(a[2]))] = a[2]
    return 0
