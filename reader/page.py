"""Our own reader: pages read with no Audiveris in them. The frame from the detector's masks
(reader/frame.py); a score skeleton (parts from the page's line pattern; clef, key and time
from the detector's signs at each line's start); every bar read by rebar.read_bar; then
octave lines, ties (reader/ties.py), a song's words (reader/words.py) and repeats
(reader/repeats.py). A born-digital page is read from the PDF's own signs and strokes
(pdfread), every other page from the trained detector. Each switch is an OWN_ environment
variable."""
import os
import sys
from fractions import Fraction
import xml.etree.ElementTree as ET

import numpy as np

import omr, detector, rebar, signs  # noqa: E401
from reader import ties
from reader.frame import frame, FULL, y_at

DIV = 24
UNSURE = set()   # (bars, 0-based, a part of which was not read, written as it stands or guessed)
TIES = os.environ.get('OWN_TIES', '1') != '0'
LYRICS = os.environ.get('OWN_LYRICS', '1') != '0'   # (a song's words: reader/words.py)
REPEATS = os.environ.get('OWN_REPEATS', '1') != '0'   # (repeat signs and endings written: reader/repeats.py)
OCTAVES = os.environ.get('OWN_OCTAVES', '1') != '0'
OCTAVE_MARKS = os.environ.get('OWN_OCTAVE_MARKS', '1') != '0'   # (an octave line's start and stop written)
LINE_BREAKS = os.environ.get('OWN_LINE_BREAKS', '1') != '0'   # (each line's first bar marked new-system or new-page)
SLOTS = os.environ.get('OWN_SLOTS', '1') != '0'   # (each bar's note columns, for signs.py's checks)
HEADS_KEPT = os.environ.get('OWN_HEADS_KEPT', '1') != '0'   # (the heads our notes stand on, in book.heads, for fixup's checks)
OCTAVE_WORDS = os.environ.get('OWN_OCTAVE_WORDS', '1') != '0'   # (the PDF's words seen by octaves.find)
TIME_AFTER_KEY = os.environ.get('OWN_TIME_AFTER_KEY', '1') != '0'   # (a time change looked for after a key change)
CLEFS_IN_ORDER = os.environ.get('OWN_CLEFS_IN_ORDER', '1') != '0'   # (a bar's last clef holds at the next)
KEEP_KEY = os.environ.get('OWN_KEEP_KEY', '1') != '0'   # (staves tied on a line's key: the key before)
C_LINES = os.environ.get('OWN_C_LINES', '1') != '0'   # (a C clef on any line)
SECTION_PICKUP = os.environ.get('OWN_SECTION_PICKUP', '1') != '0'   # (the bar after a repeat sign short too: an upbeat)
FIRST_BAR_CLEF = os.environ.get('OWN_FIRST_BAR_CLEF', '1') != '0'   # (a clef before the line's first note, after its key: the first bar's)
KEY_IN_CLEF = os.environ.get('OWN_KEY_IN_CLEF', '1') != '0'   # (a key changed in the line placed by the clef then)
PICKUP = os.environ.get('OWN_PICKUP', '1') != '0'   # (a first bar that holds together short of its time: a pickup)
CLOSING = os.environ.get('OWN_CLOSING', '1') != '0'   # (the bar a repeat sign closes: the time less the section's upbeat)
BRACED = os.environ.get('OWN_BRACED', '1') != '0'
KEYS_LATER = os.environ.get('OWN_KEYS_LATER', '1') != '0'
UNSEEN_START = os.environ.get('OWN_UNSEEN_START', '1') != '0'
WHYS = []
TIME_DIGITS = {0xE080 + d: d for d in range(10)}


def line_start(found, top, bottom, x0, il, kinds, least=0.5):
    """Signs of the given codes on a staff from its start, before the first head (page px)."""
    heads = [g for g in found.signs if signs.HEADS[0] <= g[4] <= signs.HEADS[1] and g[5] >= 0.5
             and top - 3 * il <= (g[1] + g[3]) / 2 <= bottom + 3 * il and g[0] > x0]
    first = min((g[0] for g in heads), default=x0 + 30 * il)
    return [g for g in found.signs if g[4] in kinds and g[5] >= least and x0 - 2 * il <= g[0] < first
            and top - 1.5 * il <= (g[1] + g[3]) / 2 <= bottom + 1.5 * il]


def clef_of(found, top, bottom, x0, il):
    # (every line opens with a clef: the likeliest at its start, however faint the detector's score)
    cs = [g for g in line_start(found, top, bottom, x0, il, signs.CLEFS, 0.15) if g[0] < x0 + 4 * il]
    if not cs:
        return None
    g = max(cs, key=lambda g: g[5])
    sign, line, octave = signs.CLEFS[g[4]]
    if line is None:   # (a C clef: on the line through its middle, as signs._clef reads one:
        # soprano and mezzo too, Bach in his clefs; tenor or alto only read Contrapunctus I's
        # soprano a fifth low)
        if C_LINES and g[3] - g[1] >= 3.3 * il:
            # (a whole clef's box, four spaces tall: one the detector half saw, in a photo's
            # shadow, has its middle elsewhere, and is read as tenor or alto as before)
            # (measured from the staff's lines where the clef stands: on a curved photo the
            # line's ends sit off its middle by half a space, and an alto clef read as mezzo)
            dy = _staff_shift(found, top, g[0], g[2], il)
            line = max(1, min(5, round((bottom + dy - (g[1] + g[3]) / 2) / il) + 1))
        else:
            line = 4 if ((g[1] + g[3]) / 2 - top) / il < 1.6 else 3
    return (sign, line, octave), g[2]


def _staff_shift(found, top, x0, x1, il):
    """How far the staff's five lines stand below `top` by x0..x1 (page px): the shift that best
    lays five lines a space apart on the detector's staff-line mask there; 0 without one."""
    m = found.masks.get('staffLine') if getattr(found, 'masks', None) else None
    if m is None:
        return 0.0
    c = found.cell
    xa, xb = max(0, int((x0 - 2 * il) * c)), int((x1 + il) * c)
    ya = max(0, int((top - 1.5 * il) * c))
    prof = m[ya:int((top + 5.5 * il) * c), xa:xb].sum(1)
    if xb <= xa or not prof.size or prof.max() == 0:
        return 0.0
    def fit(dy):
        rows = [int(round((top + (k + dy) * il) * c)) - ya for k in range(5)]
        return sum(prof[max(0, r - 1):r + 2].max() if 0 <= r < len(prof) else 0 for r in rows)
    shifts = [d / 20 for d in range(-14, 15)]   # (within 0.7 of a space: a whole space lays four lines too)
    best = max(shifts, key=lambda d: (fit(d), -abs(d)))
    return best * il


# where a key signature's sharps and flats stand, in order, in half-spaces under the top line
# of a treble staff; under another clef the same, lower by its shift (tenor: not checked)
KEY_PLACES = {signs.SHARP: (0, 3, -1, 2, 5, 1, 4), signs.FLAT: (4, 1, 5, 2, 6, 3, 7)}
CLEF_SHIFT = {('G', 2): 0, ('F', 4): 2, ('C', 3): 1, ('F', 3): 4, ('C', 1): -2, ('C', 2): -1}
KEY_PLACED = os.environ.get('OWN_KEY_PLACED', '1') != '0'


def key_of(found, top, bottom, after, il, clef=None, seen=True, notes_own=False, old=0):
    """The key signature after the clef: a run of sharps or of flats, each where the key puts
    it (a sharp elsewhere is a note's). Where the clef was not seen, the key may start a clef's
    width further on."""
    cancelled = False
    shift = CLEF_SHIFT.get(tuple(clef[:2])) if clef and KEY_PLACED else None
    if notes_own and old and shift is not None:
        # (a key changed in the line: the old one's signs cancelled first, a run of naturals;
        # the new key's after them)
        nats = sorted((g for g in line_start(found, top, bottom, after, il, (signs.NATURAL,)) if g[0] >= after - 0.3 * il), key=lambda g: g[0])
        end, places = after, list(KEY_PLACES[signs.SHARP if old > 0 else signs.FLAT][:abs(old)])
        for g in nats:
            at = (signs._pitch_y(g, il) - top) / (il / 2) - shift
            near = [q for q in places if abs(at - q) <= 0.8]
            if not near:
                break   # (not where one of the old key's signs stood)
            places.remove(near[0])
            if g[0] - end > (3 if end == after else 1.5) * il or any(
                    signs.HEADS[0] <= h[4] <= signs.HEADS[1] and h[5] >= 0.5 and 0 <= h[0] - g[2] < 1.2 * il
                    and abs((h[1] + h[3]) / 2 - signs._pitch_y(g, il)) < 0.3 * il for h in found.signs):
                break
            end, cancelled = g[2], True
        after = end
    accs = [g for g in line_start(found, top, bottom, after, il, (signs.SHARP, signs.FLAT)) if g[0] >= after - 0.3 * il]
    accs.sort(key=lambda g: g[0])
    run = []
    for g in accs:
        if run and (g[4] != run[-1][4] or g[0] - run[-1][2] > 1.5 * il):
            break
        if not run and g[0] - after > (3 if seen else 5.5) * il:
            break
        if notes_own and any(signs.HEADS[0] <= h[4] <= signs.HEADS[1] and h[5] >= 0.5 and 0 <= h[0] - g[2] < 1.2 * il
                             and abs((h[1] + h[3]) / 2 - signs._pitch_y(g, il)) < 0.3 * il for h in found.signs):
            break   # (a note's accidental)
        if notes_own and shift is None:
            break   # (a key in the line read only where the clef says where its signs stand)
        if shift is not None:
            k = len(run)
            if k >= 7 or abs((signs._pitch_y(g, il) - top) / (il / 2) - KEY_PLACES[g[4]][k] - shift) > 0.8:
                break   # (not where the key's next sign stands: a note's accidental, or nothing)
        run.append(g)
    if not run:
        return (0 if cancelled else None) if notes_own else 0, after
    return (len(run) if run[0][4] == signs.SHARP else -len(run)), run[-1][2]


def time_of(found, top, bottom, after, il):
    gs = line_start(found, top, bottom, after, il, set(TIME_DIGITS) | {0xE08A, 0xE08B})
    gs = [g for g in gs if g[0] - after < 4 * il]
    if any(g[4] == 0xE08A for g in gs):
        return Fraction(4, 4), (4, 4)
    if any(g[4] == 0xE08B for g in gs):
        return Fraction(2, 2), (2, 2)
    mid = (top + bottom) / 2
    # (two numbers stacked, each in its half of the staff: not a fingering by a note)
    up = sorted((g for g in gs if g[4] in TIME_DIGITS and top - 0.3 * il <= (g[1] + g[3]) / 2 < mid), key=lambda g: g[0])
    down = sorted((g for g in gs if g[4] in TIME_DIGITS and mid <= (g[1] + g[3]) / 2 <= bottom + 0.3 * il), key=lambda g: g[0])
    if not up or not down or abs((up[0][0] + up[-1][2]) / 2 - (down[0][0] + down[-1][2]) / 2) > il:
        return None
    b = int(''.join(str(TIME_DIGITS[g[4]]) for g in up))
    t = int(''.join(str(TIME_DIGITS[g[4]]) for g in down))
    if b == 0 or t not in (2, 4, 8, 16):
        return None
    return Fraction(b, t), (b, t)


def read(pages: list, text=None, progress=None):
    """The pages (grayscale, at omr.DPI) read: (the score as MusicXML bytes, the book: its frame
    and parts, the detector's pages in book._found; the number of bars, the bars read). `text`:
    a born-digital PDF's words and signs (pdftext.PdfText), its pages read from them.
    `progress(fraction, message)` as the pages and then the lines are read."""
    UNSURE.clear(), WHYS.clear()
    book = omr.Book(mxl=None, pages=pages)
    book.heads, book.systems, book._found, book.partly, book.text = [], [], {}, set(), text
    sizes = []
    import pdfread
    saved = pdfread.ONE_OF_TWINS, pdfread.EXACT
    if os.environ.get("MUSICPDF_PDF_ONE_OF_TWINS", "1") != "0":
        pdfread.ONE_OF_TWINS = True   # (a head LilyPond sets twice read once: +54 bars here)
    if os.environ.get("OWN_EXACT_FIXES", "0") != "1":
        # (every correction open to the re-reader on these pages too, not only a printer's
        # conventions as in the shipped path: the corrections stand in for what this reader
        # does not yet read, cross-staff chords and the like. +19 bars on the born-digital
        # sets, Tchaikovsky +11, Debussy +4; the shipped path is mixed, -2 +2, and keeps it)
        pdfread.EXACT = False
    try:
        for i, g in enumerate(pages):
            if progress:
                progress(0.6 * i / len(pages), f"Reading the music: page {i + 1} of {len(pages)}")
            f = pdfread.found(book, i) if text is not None else None
            if f is not None:
                f.printed = True   # (the PDF's own signs: a head's shape as printed, whatever exact says)
                f.curves = pdfread._shapes(book)[i].curves   # (and its ties and slurs, each whole)
            book._found[i] = f or detector.page(g, None)
    finally:   # (each page's reading keeps its own: found.exact)
        pdfread.ONE_OF_TWINS, pdfread.EXACT = saved
    for i, g in enumerate(pages):
        found = book._found[i]
        FULL.clear()
        frame(found, g)
        c = found.cell
        for sts, cols, left in FULL:
            staves = []
            for s_ in sts:
                xm = (s_[2] + s_[3]) / 2
                staves.append((y_at(s_[0], xm) / c, y_at(s_[1], xm) / c))
            sizes.append(len(staves))
            x0 = left / c
            stacks = []
            for x in cols:
                stacks.append(omr.Stack(measure=0, left=int(x0), right=int(x / c), slots=[]))
                x0 = x / c
            book.systems.append(omr.System(sheet=i + 1, staves=staves, stacks=stacks))
    # multi-bar rests: a number over a bar with no head in it (its rest bar the detector may miss)
    multi = {}
    for sy in book.systems:
        found = book._found[sy.sheet - 1]
        il = sy.interline
        top, bottom = sy.staves[0][0], sy.staves[-1][1]
        for st in sy.stacks:
            inside = lambda g: st.left < (g[0] + g[2]) / 2 < st.right
            if any(signs.HEADS[0] <= g[4] <= signs.HEADS[1] and g[5] >= 0.5 and inside(g)
                   and top - 3 * il <= (g[1] + g[3]) / 2 <= bottom + 3 * il for g in found.signs):
                continue
            ds = sorted((g for g in found.signs if g[4] in TIME_DIGITS and g[5] >= 0.5 and inside(g)
                         and top - 4 * il <= (g[1] + g[3]) / 2 < top), key=lambda g: g[0])
            if ds and ds[0][0] > sy.stacks[0].left + 3 * il:   # (not at the line's start: a bar number)
                multi[id(st)] = int(''.join(str(TIME_DIGITS[g[4]]) for g in ds))
    # parts: lines of n staves, n the usual: a keyboard's two staves one part; else a part a staff
    n = max(set(sizes), key=sizes.count)
    nparts = 1 if n == 2 else n
    usual = [(0, k + 1) for k in range(n)] if nparts == 1 else [(k, 1) for k in range(n)]
    if BRACED and n > 2:
        # (the staves a brace joins at the line's start are one part, a keyboard's: a voice
        # over a piano is two parts, the piano's two staves timed together, as Audiveris does)
        def braced(sy):
            il, x0 = sy.interline, sy.stacks[0].left if sy.stacks else 0
            return tuple(sorted({tuple(ks) for g in book._found[sy.sheet - 1].signs if g[4] == 0xE000 and g[5] >= 0.5
                                 and abs(g[2] - x0) < 6 * il and (g[1] + g[3]) / 2 > sy.staves[0][0] - 2 * il
                                 and (g[1] + g[3]) / 2 < sy.staves[-1][1] + 2 * il
                                 for ks in [[k for k, (t, b) in enumerate(sy.staves) if t >= g[1] - il and b <= g[3] + il]]
                                 if len(ks) >= 2}))
        shapes = [braced(sy) for sy in book.systems if len(sy.staves) == n]
        shape = max(set(shapes), key=shapes.count) if shapes else ()
        if shape and all(not set(a) & set(b) for a in shape for b in shape if a != b):
            usual, k, pi = [], 0, 0
            while k < n:
                group = next((g for g in shape if g[0] == k), (k,))
                usual += [(pi, j + 1) for j in range(len(group))]
                k, pi = k + len(group), pi + 1
            nparts = pi
    extra = max(max(sizes, default=n) - n, 0)
    for sy in book.systems:
        L = len(sy.staves)
        if L >= n:
            # (staves over the usual ones: a part that joins on this line, a voice over the
            # piano, each a part of its own, so no staff takes another's clef)
            sy.staff_parts = [(nparts + k, 1) for k in range(L - n)] + usual
        elif nparts > 1:
            sy.staff_parts = usual[n - L:]   # (a part resting off the line: the lowest ones stay)
        else:
            sy.staff_parts = [(0, k + 1) for k in range(L)]
    nparts += extra
    # the skeleton
    root = ET.Element('score-partwise', version='3.1')
    pl = ET.SubElement(root, 'part-list')
    parts = []
    for p in range(nparts):
        sp = ET.SubElement(pl, 'score-part', id=f'P{p + 1}')
        ET.SubElement(sp, 'part-name').text = f'P{p + 1}'
        parts.append(ET.SubElement(root, 'part', id=f'P{p + 1}'))
    meter, number = None, 0
    clefs_now, keys_now, later_clefs, later_times, seen_clefs = {}, {}, {}, {}, {}
    later_keys = {}   # (stack id, part): a key changed at that bar, in the line
    guess = None
    attrs = []
    for sy in book.systems:
        found = book._found[sy.sheet - 1]
        il = sy.interline
        x0 = sy.stacks[0].left if sy.stacks else 0
        first_attrs, keys, line_keys = {}, [], {}
        attrs.append(first_attrs)
        for k, (top, bottom) in enumerate(sy.staves):
            il = rebar._part_spacing(sy, [k], sy.interline)
            pi, sn = sy.staff_parts[k]
            got = clef_of(found, top, bottom, x0, il)
            after = got[1] if got else x0
            # a clef later in the line holds from where it stands until the next (at the bar
            # after it when it stands past the bar's notes, a courtesy clef; in the bar, its
            # notes after it are read in it). Left to right: of two in a bar, the later holds at
            # the next (Chopin's left hand, in treble after the beat and back in bass by the bar line)
            for g in (sorted(found.signs, key=lambda g: g[0]) if CLEFS_IN_ORDER else found.signs):
                xc = (g[0] + g[2]) / 2
                if g[4] not in signs.CLEFS or g[5] < rebar.SURE or g[0] < after + il \
                        or not top - 1.5 * il <= (g[1] + g[3]) / 2 <= bottom + 1.5 * il:
                    continue
                j = next((j for j, st in enumerate(sy.stacks) if st.left <= xc < st.right), None)
                if j is None:
                    continue   # (past the line's end: the next line opens with it)
                st = sy.stacks[j]
                xs = [(h[0] + h[2]) / 2 for h in found.signs if (signs.HEADS[0] <= h[4] <= signs.HEADS[1] or h[4] in rebar.RESTS)
                      and h[5] >= 0.5 and st.left <= (h[0] + h[2]) / 2 < st.right and top - 3 * il <= (h[1] + h[3]) / 2 <= bottom + 3 * il]
                at = j if not any(x < xc for x in xs) else j + 1
                if at < len(sy.stacks):
                    later_clefs[(id(sy.stacks[at]), pi, sn)] = rebar.clef_at(g, top, il)
            key, after = key_of(found, top, bottom, after, il, got[0] if got else clefs_now.get(sy.staff_parts[k]) or seen_clefs.get(sy.staff_parts[k]), got is not None)
            weak = line_start(found, top, bottom, after - 0.3 * il, il, (signs.SHARP, signs.FLAT), 0.15)
            weak = [g for g in weak if g[0] - after < 3 * il]
            tm = time_of(found, top, bottom, after, il)
            key_ends = {}
            if KEYS_LATER:
                # (a key changing at a barline in the line: a run of sharps or flats just after
                # it, each where the key puts it, none a note's own: just before its head)
                clef_here = got[0] if got else clefs_now.get(sy.staff_parts[k]) or seen_clefs.get(sy.staff_parts[k])
                for st in sy.stacks[1:]:
                    # (in the clef then: one changed earlier in the line, Rimsky-Korsakov's right
                    # hand back in treble by the double bar where five sharps come in)
                    if KEY_IN_CLEF and later_clefs.get((id(st), pi, sn)):
                        clef_here = later_clefs[(id(st), pi, sn)]
                    k2, end = key_of(found, top, bottom, st.left, il, clef_here, True, notes_own=True, old=key)
                    if k2 is not None:
                        line_keys.setdefault(id(st), []).append(k2)
                        key_ends[id(st)] = end
            for st in sy.stacks[1:]:   # (a time signature changing later in the line: after the
                # key, where that changes too: Alkan's cut time after three naturals and a flat)
                t2 = time_of(found, top, bottom, key_ends.get(id(st), st.left) if TIME_AFTER_KEY else st.left, il)
                if t2:
                    later_times[id(st)] = t2
            a = first_attrs.setdefault(pi, {'clefs': {}, 'key': None, 'time': None})
            if got:
                a['clefs'][sn] = got[0]
                seen_clefs[(pi, sn)] = got[0]
            if a['key'] is None or abs(key) > abs(a['key']):
                a['key'] = key
            a.setdefault('weak', set()).update(g[4] for g in weak)
            if tm and a['time'] is None:
                a['time'] = tm
            keys.append(key)
        # (a key changed in the line is every staff's: two staves at least must show it, or the
        # line's one; a sign one staff shows alone is a note's)
        for st in sy.stacks[1:]:
            ks2 = line_keys.get(id(st), [])
            if ks2:
                k2 = max(set(ks2), key=ks2.count)
                if ks2.count(k2) >= min(2, len(sy.staves)):
                    for pi_ in {p_ for p_, _ in sy.staff_parts}:
                        later_keys[(id(st), pi_)] = k2
        # (one key for the line: the one most of its staves show; on a tie, the one with signs,
        # a key missed on a staff being likelier than one made up; a sharp seen on one staff
        # of three is a misreading)
        if len(keys) > 1 and len(set(keys)) > 1:
            # (and before that, on a tie, the key the line before had: a first note's sharp where
            # the key's next would stand, Tchaikovsky's G sharp after F and C sharps, is no change)
            before = {a_.get('key') for a_ in attrs[-2].values()} if KEEP_KEY and len(attrs) > 1 else set()
            best = max(set(keys), key=lambda k_: (keys.count(k_), k_ in before, abs(k_)))
            for a in first_attrs.values():
                a['key'] = best
    if not any(a['time'] for fa in attrs for a in fa.values()):
        # (no time signature printed: the bar length the most bars the detector reads fit)
        for sy in book.systems:
            for st in sy.stacks:
                st.measure = 0
        fits, _ = rebar.bar_fits(book, nparts)
        if fits:
            best = max(fits, key=fits.get)
            k = 1
            while (best * k).denominator not in (2, 4, 8, 16) or (best * k).denominator < 4:
                k *= 2
                if k > 16:
                    break
            guess = (best.numerator * (4 // best.denominator if best.denominator < 4 else 1), max(best.denominator, 4))
            print('   no time signature; bar lengths that fit:', {str(f): n for f, n in sorted(fits.items(), key=lambda x: -x[1])[:4]})
    sheet = None
    for sy, first_attrs in zip(book.systems, attrs):
        for j, st in enumerate(sy.stacks):
            st.measure = number
            for pi, part in enumerate(parts):
                m = ET.SubElement(part, 'measure', number=str(number + 1))
                if j == 0 and number and LINE_BREAKS:
                    # (a line's first bar marked so, as Audiveris marks it: fixup's key vote and
                    # the engraver find the lines by it)
                    ET.SubElement(m, 'print', {'new-page' if sy.sheet != sheet else 'new-system': 'yes'})
                if j == 0:
                    a = first_attrs.get(pi, {'clefs': {}, 'key': 0, 'time': None})
                    at = ET.SubElement(m, 'attributes')
                    ET.SubElement(at, 'divisions').text = str(DIV)
                    # (a line where no key is read keeps the last: a key signature missed is likelier than C major)
                    # (only where the detector half sees the key's accidentals: a key change to C
                    # shows none, and its naturals the detector may miss as well)
                    last = keys_now.get(pi, 0)
                    kind = signs.SHARP if last > 0 else signs.FLAT
                    keys_now[pi] = a['key'] or (last if last and (kind in a.get('weak', ()) or UNSEEN_START and not a['clefs']) else 0)
                    # (or where the line's clef was not seen either: its start unreadable, a
                    # photo's washed out, its key unread rather than gone)
                    ET.SubElement(ET.SubElement(at, 'key'), 'fifths').text = str(keys_now[pi])
                    if a['time']:
                        meter = a['time'][1]
                    if meter is None:
                        meter = guess or (4, 4)
                    t = ET.SubElement(at, 'time')
                    ET.SubElement(t, 'beats').text = str(meter[0])
                    ET.SubElement(t, 'beat-type').text = str(meter[1])
                    nst = sum(1 for p_, _ in sy.staff_parts if p_ == pi)
                    if nst > 1:
                        ET.SubElement(at, 'staves').text = str(nst)
                    for sn in range(1, nst + 1):
                        # (a clef after the line's key, before its first note: the bar's, Rimsky-
                        # Korsakov's left hand gone up to treble at once)
                        cl = FIRST_BAR_CLEF and later_clefs.get((id(st), pi, sn)) or a['clefs'].get(sn) or clefs_now.get((pi, sn)) \
                            or (('G', 2, 0) if sn == 1 else ('F', 4, 0))
                        clefs_now[(pi, sn)] = cl
                        ce = ET.SubElement(at, 'clef', number=str(sn))
                        ET.SubElement(ce, 'sign').text = cl[0]
                        ET.SubElement(ce, 'line').text = str(cl[1])
                        if cl[2]:
                            ET.SubElement(ce, 'clef-octave-change').text = str(cl[2])
                else:
                    new = {sn: cl for (sid, p_, sn), cl in later_clefs.items() if sid == id(st) and p_ == pi}
                    if later_keys.get((id(st), pi)) is not None and later_keys[(id(st), pi)] != keys_now.get(pi, 0):
                        keys_now[pi] = later_keys[(id(st), pi)]
                        at = m.find('attributes')
                        at = ET.SubElement(m, 'attributes') if at is None else at
                        ET.SubElement(ET.SubElement(at, 'key'), 'fifths').text = str(keys_now[pi])
                    if id(st) in later_times:
                        meter = later_times[id(st)][1]
                        at = ET.SubElement(m, 'attributes')
                        t = ET.SubElement(at, 'time')
                        ET.SubElement(t, 'beats').text = str(meter[0])
                        ET.SubElement(t, 'beat-type').text = str(meter[1])
                    if new:
                        at = m.find('attributes')
                        at = ET.SubElement(m, 'attributes') if at is None else at
                        for sn, cl in sorted(new.items()):
                            clefs_now[(pi, sn)] = cl
                            ce = ET.SubElement(at, 'clef', number=str(sn))
                            ET.SubElement(ce, 'sign').text = cl[0]
                            ET.SubElement(ce, 'line').text = str(cl[1])
                            if cl[2]:
                                ET.SubElement(ce, 'clef-octave-change').text = str(cl[2])
            sheet = sy.sheet
            number += 1
            for _ in range(multi.get(id(st), 1) - 1):   # (the rest's further bars, empty)
                for part in parts:
                    ET.SubElement(part, 'measure', number=str(number + 1))
                number += 1
    read, line_notes, pickups = 0, {}, {}
    upbeat = {}   # (part -> the last upbeat read short: the piece's first bar's, or a section's after its repeat sign)
    rebar.OWN = True
    found_repeats = None
    if REPEATS:
        from reader import repeats
        is_note = lambda c: signs.HEADS[0] <= c <= signs.HEADS[1] or c in rebar.RESTS
        found_repeats = repeats.find(book, pages, is_note)
    for si, sy in enumerate(book.systems):
        if progress:
            progress(0.6 + 0.4 * si / len(book.systems), f"Reading the music: line {si + 1} of {len(book.systems)}")
        for j, st in enumerate(sy.stacks):
            for pi, part in enumerate(parts):
                if not any(p_ == pi for p_, _ in sy.staff_parts) or id(st) in multi:
                    continue
                m = part.findall('measure')[st.measure]
                length = rebar._meter(part, st.measure)
                rebar.WHY = []
                try:
                    r = rebar.read_bar(book, sy, st, pi, part, length, False)
                except Exception as e:
                    r = None
                    rebar.WHY.append(f'{type(e).__name__}: {e}'[:60])
                was = (rebar.LOOSELY[0], rebar.GUESSED[0])
                section = SECTION_PICKUP and st.measure > 0 and (found_repeats or {}).get((si, j), {}).get('forward')
                closing = CLOSING and st.measure > 0 and not section and (found_repeats or {}).get((si, j), {}).get('backward')
                if closing and pi in upbeat and (r is None or rebar.LOOSELY[0] or rebar.GUESSED[0]) and 0 < length - upbeat[pi] < length:
                    # (the bar a repeat sign closes, not holding together at the time: as long as
                    # the time less the section's upbeat, the two one bar when played through)
                    own = length - upbeat[pi]
                    r2 = rebar.read_bar(book, sy, st, pi, part, own, False)
                    if r2 is not None and not rebar.LOOSELY[0] and not rebar.GUESSED[0]:
                        r, length = r2, own
                    else:   # (the flags as the first reading left them)
                        rebar.LOOSELY[0], rebar.GUESSED[0] = (r is not None and was[0]), (r is not None and was[1])
                if PICKUP and (st.measure == 0 or section) and r is not None and rebar.LOOSELY[0]:
                    # (the piece's first bar, its voices all ending together short of the time:
                    # read again as long as that, a pickup if so it holds together; so too the
                    # first bar after a repeat sign, the second half's upbeat in a dance)
                    # (a staff's bar rest, or none there, fills whatever the bar is: not counted)
                    rest = lambda v: len(v) == 1 and not v[0].heads and v[0].rest is not None and v[0].rest[4] == rebar.WHOLE_REST
                    # (each voice's own length: laid out loose, one may start after a bar rest's end)
                    ends = {sum(e.length for e in v) for _, voices in r for v in voices if v and not rest(v)}
                    if len(ends) == 1 and 0 < min(ends) < length:
                        own = min(ends)
                        r2 = rebar.read_bar(book, sy, st, pi, part, own, False)
                        if r2 is not None and not rebar.LOOSELY[0] and not rebar.GUESSED[0]:
                            r, length = r2, own
                            upbeat[pi] = own
                            if st.measure == 0:
                                pickups[pi] = (own, sum(not rest(v) for _, voices in r for v in voices))
                if r is None:
                    WHYS.append(rebar.WHY[0] if rebar.WHY else '?')
                    UNSURE.add(st.measure)
                    continue
                if rebar.LOOSELY[0] or rebar.GUESSED[0]:
                    UNSURE.add(st.measure)   # (written as it stands, or with a guess: a bar to check)
                _, _, div = rebar._clefs_keys(part, st.measure)
                saved = list(m)
                try:
                    rebar._write(m, r, div, st, length)
                except ValueError:   # (a length the divisions cannot hold: the bar left empty)
                    m[:] = saved
                    WHYS.append('length not in divisions')
                    continue
                read += 1
                # (each note written beside its head, for the ties)
                written = [n for n in m if n.tag == 'note']
                heads = [(sn, h, (st.measure, e.onset)) for sn, voices in r for v in voices for e in v
                         for h in (e.heads or [None])]
                if len(written) == len(heads):
                    line_notes.setdefault(id(sy), []).extend(
                        ((pi, sn), h, n, at) for (sn, h, at), n in zip(heads, written) if h is not None)
                    for sn, gx, notes in rebar.GRACES:   # (each before the note it leads to)
                        nxt = [(h[0], k) for k, ((s_, h, _), n) in enumerate(zip(heads, written)) if s_ == sn and h is not None and h[0] >= gx]
                        if not nxt:
                            continue
                        k = min(nxt)[1]
                        while k and written[k].find('chord') is not None:
                            k -= 1
                        to = written[k]
                        for i, (step, alter, octave, printed) in enumerate(notes):
                            g = ET.Element('note')
                            ET.SubElement(g, 'grace', slash='yes')
                            if i:
                                ET.SubElement(g, 'chord')
                            pe = ET.SubElement(g, 'pitch')
                            ET.SubElement(pe, 'step').text = step
                            if alter:
                                ET.SubElement(pe, 'alter').text = str(alter)
                            ET.SubElement(pe, 'octave').text = str(octave)
                            ET.SubElement(g, 'voice').text = to.findtext('voice') or '1'
                            ET.SubElement(g, 'type').text = 'eighth'
                            if printed:
                                ET.SubElement(g, 'accidental').text = printed
                            ET.SubElement(g, 'staff').text = str(sn)
                            m.insert(list(m).index(to), g)
    if len({own for own, _ in pickups.values()}) == 1 and sum(n for _, n in pickups.values()) > 1 and all(
            pi in pickups for pi, part in enumerate(parts)
            if any(n.find('pitch') is not None for n in part.find('measure').iter('note'))):
        # (every part sounding in it read its first bar as the same pickup, two voices or more
        # ending together, a misread full bar seldom: numbered 0, the
        # next bar 1, as Audiveris writes one and fixup reads it)
        for part in parts:
            for k, m in enumerate(part.findall('measure')):
                m.set('number', str(k))
            part.find('measure').set('implicit', 'yes')
    if OCTAVES:
        # (an octave line, 8va or 15ma, found on the page as the shipped path finds it: the
        # notes under it, on the staff below it, sound an octave or two above where they stand)
        import octaves
        pdf_text = getattr(book, 'text', None)
        if not OCTAVE_WORDS:
            book.text = None
        # (with the PDF's words kept, octaves.find drops a dashed line led by one: "dim. - - -",
        # which its OCR read "15", moved Debussy's bass two octaves up)
        for o in octaves.find(book):
            sy = book.systems[o.system]
            moved = []
            for key, h, n, at in line_notes.get(id(sy), []):
                if key == sy.staff_parts[o.staff] and o.x0 <= (h[0] + h[2]) / 2 <= o.x1 and n.find('pitch/octave') is not None:
                    n.find('pitch/octave').text = str(int(n.findtext('pitch/octave')) + (2 if o.size == 15 else 1))
                    moved.append((at, key, n))
            if moved and OCTAVE_MARKS:
                # (and the line itself, as the shipped path writes it: start before the first note
                # moved, stop after the last. The re-reader moves a bar it reads again by these
                # marks; without them it took Feeling Good's 35 bars under an 8va back down)
                (pi, sn) = moved[0][1]
                ms = parts[pi].findall('measure')
                for kind, (at, _, n) in (('start', min(moved, key=lambda t: t[0])), ('stop', max(moved, key=lambda t: t[0]))):
                    m = ms[at[0]]
                    kids = list(m)
                    if n not in kids:
                        continue
                    idx = kids.index(n)
                    if kind == 'start':
                        while idx > 0 and kids[idx].find('chord') is not None:
                            idx -= 1
                    else:
                        while idx + 1 < len(kids) and kids[idx + 1].tag == 'note' and kids[idx + 1].find('chord') is not None:
                            idx += 1
                        idx += 1
                    d = ET.Element('direction', placement='above')
                    ET.SubElement(ET.SubElement(d, 'direction-type'), 'octave-shift',
                                  type='down' if kind == 'start' else 'stop', size=str(o.size))
                    ET.SubElement(d, 'staff').text = str(sn)
                    m.insert(idx, d)
        if OCTAVE_MARKS:
            for part in parts:
                octaves._join_continued(part)
        book.text = pdf_text   # (the PDF's words, for the lyrics)
    if TIES:
        ties.tie([{'found': book._found[sy.sheet - 1], 'il': float(np.median([(b - t) / 4 for t, b in sy.staves])),
                   'right': sy.stacks[-1].right if sy.stacks else 0,
                   'notes': line_notes.get(id(sy), [])} for sy in book.systems])
    if LYRICS:
        # (a song's words under its notes: reader/words.py)
        from reader import words
        try:
            words.add(book, pages, line_notes, parts)
        except Exception as e:   # (a fault in the words costs the words, not the notes)
            print(f'   words not read: {e!r}', file=sys.stderr)
    # (the signs of each page as signs.py works them out for the steps after, from the pages
    # read here: else it reads every page again, the detector run twice on a picture and a
    # born-digital page's signs taken again with the PDF route's own switches)
    music = dict(getattr(text, "music", None) or {}) if text is not None else {}
    seen = {}
    for i, f in book._found.items():
        if f is not None and not music.get(i):
            music[i] = [g[:5] for g in f.signs if g[5] >= signs.SURE]
            seen[i] = [g[:5] for g in f.signs if signs.HEADS[0] <= g[4] <= signs.HEADS[1]]
    book._signs, book._heads_seen = music, seen
    # (titles, words over and between the staves, dynamics: reader/texts.py, OWN_TEXTS, OWN_DYNAMICS)
    from reader import texts
    try:
        texts.add(book, pages, line_notes, parts, root)
    except Exception as e:
        print(f'   texts not read: {e!r}', file=sys.stderr)
    if REPEATS:
        # (repeats and endings, so the score plays as printed: reader/repeats.py)
        for (si, j), r in found_repeats.items():
            st = book.systems[si].stacks[j]
            for part in parts:
                ms = part.findall('measure')
                if st.measure is None or st.measure >= len(ms):
                    continue
                m = ms[st.measure]
                if r.get('forward') or r.get('ending'):
                    bl = ET.Element('barline', location='left')
                    if r.get('forward'):
                        ET.SubElement(bl, 'bar-style').text = 'heavy-light'
                    if r.get('ending'):
                        ET.SubElement(bl, 'ending', number=r['ending'][0], type='start')
                    if r.get('forward'):
                        ET.SubElement(bl, 'repeat', direction='forward')
                    at = m.find('attributes')
                    m.insert(list(m).index(at) + 1 if at is not None else 0, bl)
                if r.get('backward') or r.get('ending_stop'):
                    bl = ET.SubElement(m, 'barline', location='right')
                    if r.get('backward'):
                        ET.SubElement(bl, 'bar-style').text = 'light-heavy'
                    if r.get('ending_stop'):
                        ET.SubElement(bl, 'ending', number=r['ending_number'], type=r['ending_stop'])
                    if r.get('backward'):
                        ET.SubElement(bl, 'repeat', direction='backward')
    if SLOTS:
        # (each bar's note columns, (x, time in the bar), as Audiveris's reading gives them:
        # signs.py finds where a line's clef, key and time end by them, and with none it
        # checked nothing on our pages)
        for sy in book.systems:
            cols = {}
            for _, h, n, at in line_notes.get(id(sy), []):
                if h is not None:
                    cols.setdefault(at, []).append((h[0] + h[2]) / 2)
            for st in sy.stacks:
                st.slots = sorted((int(round(min(xs))), t) for (mi, t), xs in cols.items() if mi == st.measure)
    if HEADS_KEPT:
        # (the heads our notes stand on, listed as Audiveris's reading lists its own: fixup's
        # checks against the page's heads, a head no note took, a note on no printed head,
        # need them; with none listed every head on the page was unread)
        for sy in book.systems:
            for (pi, sn), h, n, at in line_notes.get(id(sy), []):
                if h is None or (pi, sn) not in sy.staff_parts:
                    continue
                top, bottom = sy.staves[sy.staff_parts.index((pi, sn))]
                sp = (bottom - top) / 4
                pos = round(((h[1] + h[3]) / 2 - top) / (sp / 2)) - 4
                book.heads.append(omr.Head(sy.sheet, at[0], pi, sn, pos, float(h[5]) if len(h) > 5 else 1.0,
                                           (int(h[0]), int(h[1]), int(h[2] - h[0]), int(h[3] - h[1])), at[1]))
    return ET.tostring(root), book, number, read
