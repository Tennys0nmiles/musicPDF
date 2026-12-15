"""A bar's rhythm found again from where its notes stand on the page.

Printed music keeps one rule on every staff of a line: notes that stand one above the other
sound together, and a note further right sounds later. A reading that breaks it is wrong
(no right bar of the test sets breaks it, more than half the wrong ones do), and in nearly
every such bar the true times fit the positions the reader already has. So the times can
be found again: the bar's notes and rests, from all its staves and parts, are put into
columns by their place across the page; each column gets a time, from left to right; and
each note's length (as printed, or one likely misreading away: a triplet, a dot lost or
made up, a beam or flag too many or too few, a quarter that was a 16th with all its beams
lost) must end it exactly where a later note of its
part starts, or at the bar's end. The notes then link up into voices that fill the bar.

The search keeps the best few ways of timing the columns at each step (a beam search). For
each finished one, every part's notes are linked into voices all at once, as an assignment
problem: each note followed by a later one (exactly, or with a rest the reader missed
between) or ending its voice; a link that breaks the reader's own voices (mostly right)
costs something, one that hops to the other staff a little (unless the reader's voice
itself goes over: its beams cross the staves). A beam or flag misread over a
run of like notes is one misreading, not one per note. Then each way is scored: what it
changes; the spacing (a longer time never gets clearly less room than a shorter one, nor
hardly more than one a third as long, nor one twice as long beside it no more; the room
from the last note to the barline counts too, with a little slack for the barline's own); a voice hopping between the staves; and the rests put where a voice has a hole (the
reader misses rests; a triplet rest only between two notes of a voice); a note of a quarter
or longer made a triplet (their brackets are rarely lost: unmarked triplets are beamed
eighths and shorter). A way that leaves a note with no voice to come from, a hole no rests
fill, or a triplet group that does not make whole beats is not used. A bar is changed only
when the best way is clearly better than any other; otherwise it is left as read.

Only bars in doubt are looked at, and only when the page itself says the reading is wrong:
notes it times differently stand lined up, or its times disagree with the spacing. A bar
too long whose notes stand as read (a misread time signature, a rest the reader missed in
another voice) is left alone. (fixup.py's own repairs run first; this comes after them.)
"""
import copy
import functools
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np
from scipy.optimize import linear_sum_assignment

import fixup
from signs import PRINTED_DOT

SAME_X = 4          # tenths: noteheads this close stand in one column
ORDER_X = 14        # ... this far apart, the right one is clearly later
BEAM = 128          # ways kept at each column
TRIPLET = 0.5       # cost of a note made a triplet (and TRIPLET_RUN for each group)
TRIPLET_RUN = 1.0
TRIPLET_LONG = 1.5  # each note made a triplet of a quarter or longer (unbeamed: their bracket is
                    # rarely lost)
UNTRIPLET = 1.5
DOT = 1.5           # a dot added or taken off
DOUBLE = 2.5         # twice or half as long (a beam or flag misread)
QUARTER = 3.0        # a quarter that was a 16th: all its beams lost
GAP = 4.0           # a note whose end meets nothing of its part
ORPHAN = 3.0        # a note that nothing of its part leads to (not at the bar's start)
INCOMPLETE = 5.0    # a triplet group that does not add up to a whole beat
FILL = 1.5          # a rest put where a voice has a hole the reader left (a rest it missed)
TRIPLET_FILL = 2.5  # a triplet rest (only between two notes of a voice: one missed inside a group)
HOP = 0.5           # a voice going over to the other staff and on there (it happens, rarely)
SAME_TIME = 0.5     # two columns a notehead apart at one time (voices meeting at a second are
                    # printed side by side)
UNSEEN = 1.0        # a length changed whose new end meets no note of another voice (its room
                    # on the page still counts: see SPACE)
TO_END = 2.0        # a length changed to reach the bar's end (its room to the barline counts)
SPACE = 1.0         # each pair of gaps between columns where the shorter time has clearly more
SLACK, ROOM = 1.15, 4   # room (engravers give a longer time more room, never less); or a time
END = 1.3               # more slack for the room to the barline (it has the barline's padding)
ADJACENT = 0.7          # two gaps side by side, one twice as long or more with no more room (6.4%
                        # of right bars, 52% of wrong ones)
FLAT = 3                # three times as long or more has hardly more room (3.1% of right bars, 39%
                        # of wrong ones)
READ = 0.05         # each note put elsewhere than the reader did (between equals, the reading wins)
MARGIN = 1.0        # the best must beat the next best by this much
TYPES = ["whole", "half", "quarter", "eighth", "16th", "32nd", "64th", "128th"]
PLAIN = {t: Fraction(4, 2 ** k) for k, t in enumerate(TYPES)}


@dataclass
class Rest:
    """A rest put into a voice's hole."""
    part: int
    staff: str
    start: Fraction
    dur: Fraction
    voice: str = ""
    tup: bool = False          # triplet rests (one missed inside a triplet group)
    bracket: str = ""          # "start"/"stop" of a new triplet group's bracket


@functools.lru_cache(maxsize=1 << 16)
def _fill(start: Fraction, dur: Fraction, triplets: bool = False) -> tuple[list, bool] | None:
    """The rests for a hole: plain ones, else (if allowed) triplet ones; (values, triplet)
    or None."""
    plain = _rest_values(start, dur)
    if plain is not None:
        return plain, False
    trip = _rest_values(start, dur, Fraction(2, 3)) if triplets else None
    return (trip, True) if trip is not None else None


def _rest_values(start: Fraction, dur: Fraction, scale: Fraction = Fraction(1)) -> list[tuple[Fraction, str]] | None:
    """The rests that fill dur from start, each on its own beat as written music has them;
    None if plain values (or, with scale 2/3, triplet ones) cannot."""
    out, pos, left = [], start, dur
    while left > 0:
        for k, t in enumerate(TYPES):
            v = PLAIN[t] * scale
            if v <= left and pos % v == 0:
                out.append((v, t))
                pos, left = pos + v, left - v
                break
        else:
            return None
        if len(out) > 6:
            return None
    return out


@dataclass
class Ev:
    """A chord or rest of one voice."""
    part: int
    staff: str
    voice: str
    x: float
    on: Fraction                # as read, quarters
    dur: Fraction
    head: ET.Element
    members: list               # the head and its chord tones
    rest: bool
    type: str | None
    dots: int
    tup: Fraction               # time scale as read: 1, or 2/3 for a triplet
    cands: list = field(default_factory=list)   # (length, cost, change)
    col: int = -1
    run: int = 1   # notes like it in a row in the reader's voice (a beam lost over a group is one misreading)
    full: dict = field(default_factory=dict)    # each change's whole cost
    bcands: list = field(default_factory=list)  # cands at what the search counts (a triplet's group is paid later)


def _q(el: ET.Element, div: int) -> Fraction:
    return Fraction(int(el.findtext("duration") or 0), div)


def _events(m: ET.Element, part: int, div: int) -> list[Ev] | None:
    """The bar's chords and rests (not grace notes, not whole-bar rests); None when one has
    no place on the page."""
    out, pos, last = [], Fraction(0), None
    for el in m:
        if el.tag == "backup":
            pos -= _q(el, div)
        elif el.tag == "forward":
            pos += _q(el, div)
        elif el.tag == "note":
            if el.find("grace") is not None:
                continue
            if el.find("chord") is not None:
                if last is not None:
                    last.members.append(el)
                continue
            d = _q(el, div)
            r = el.find("rest")
            whole = r is not None and (r.get("measure") == "yes" or not el.findtext("type"))
            if not whole:
                tm = el.find("time-modification")
                tup = Fraction(int(tm.findtext("normal-notes", "2")), int(tm.findtext("actual-notes", "3"))) if tm is not None else Fraction(1)
                last = Ev(part, el.findtext("staff", "1"), el.findtext("voice", "1"), 0.0, pos, d, el, [el], r is not None,
                          el.findtext("type"), len(el.findall("dot")), tup)
                out.append(last)
            else:
                last = None
            pos += d
    # a voice of rests alone that does not reach the bar's end is the reader's (rests seen
    # where none are printed): it stays out, as it is
    voices: dict[tuple, list[Ev]] = {}
    for e in out:
        voices.setdefault((e.staff, e.voice), []).append(e)
    stray = {id(e) for v in voices.values() if all(e.rest for e in v) and max(e.on + e.dur for e in v) < pos_max(out)
             for e in v}
    out = [e for e in out if id(e) not in stray]
    # a rest with no place on the page was put in by a repair: the voices' holes are filled
    # again when the bar is re-timed
    out = [e for e in out if not e.rest or e.head.get("default-x") is not None]
    for e in out:
        xs = [float(n.get("default-x")) for n in e.members if n.get("default-x") is not None]
        if not xs:
            return None
        # a chord with a second has heads on both sides of its stem: the stem's side counts
        e.x = max(xs) if e.head.findtext("stem") == "down" else min(xs)
    return out


def pos_max(evs: list[Ev]) -> Fraction:
    return max((e.on + e.dur for e in evs), default=Fraction(0))


def _read_faults(evs: list[Ev], length: Fraction, width: float | None) -> int:
    """Spacing faults of the times as read (the room to the barline counts when the read
    times stay inside the bar)."""
    cols = _columns(evs)
    times = []
    for c in cols:
        v = [e.on for e in c]
        times.append(max(set(v), key=v.count))
    end = (length, width) if width and times[-1] < length else None
    return _inversions(_gaps(cols, times, end))


def clashes(evs: list[Ev]) -> int:
    """Pairs breaking 'one above the other together, further right later'."""
    n = 0
    for i, a in enumerate(evs):
        for b in evs[i + 1:]:
            if abs(a.x - b.x) <= SAME_X - 1 and a.on != b.on and not (a.rest or b.rest):
                n += 1
            elif (a.x + ORDER_X < b.x and a.on > b.on) or (b.x + ORDER_X < a.x and b.on > a.on):
                n += 1
    return n


def _trip(what: str) -> bool:
    """A change that makes the note a triplet."""
    return what.endswith("triplet") and not what.startswith("untriplet")


def _candidates(e: Ev) -> list[tuple[Fraction, float, str]]:
    """The lengths the note may have: as read, or one likely misreading away (with what it
    costs). A misreading repeated along a run of like notes in the reader's voice (beams
    lost over a group, staccato dots taken for dots, a repair applied to the group) is one
    misreading: the candidates share its cost among the run, and the voice that takes it
    pays it once (e.full: each change's whole cost)."""
    full = {e.dur: (0.0, "keep")}
    if e.type in PLAIN:
        plain = PLAIN[e.type] * (2 - Fraction(1, 2 ** e.dots))
        k = TYPES.index(e.type)

        def add(d, cost, what):
            if d > 0 and (d not in full or full[d][0] > cost):
                full[d] = (cost, what)

        def trip(d):   # (a triplet of a quarter or longer: its bracket is rarely lost)
            return TRIPLET + (TRIPLET_LONG if d >= Fraction(2, 3) else 0)
        if e.tup == 1:
            if not e.dots:
                add(plain * Fraction(2, 3), trip(plain * Fraction(2, 3)), "triplet")
                # its beams or flag misread as well
                if k + 1 < len(TYPES):
                    add(plain / 3, DOUBLE + trip(plain / 3), "x1/2+triplet")
                if k > 0:
                    add(plain * Fraction(4, 3), DOUBLE + trip(plain * Fraction(4, 3)), "x2+triplet")
        else:
            add(plain, UNTRIPLET, "untriplet")
        # (where the print shows the chord's dot, it keeps it: read without, it is put in
        # unless that costs what a misreading does)
        printed = any(n.get(PRINTED_DOT) for n in e.members)
        if printed and e.dots == 0:
            full[e.dur] = (DOT, "keep")
            add(plain * Fraction(3, 2) * e.tup, 0.0, "dot+")
        elif printed:
            pass
        elif e.dots == 0:
            add(plain * Fraction(3, 2) * e.tup, DOT, "dot+")
        elif e.dots == 1:
            add(PLAIN[e.type] * e.tup, DOT, "dot-")
        if k > 0:
            add(plain * 2 * e.tup, DOUBLE, "x2")
        if k + 1 < len(TYPES):
            add(plain / 2 * e.tup, DOUBLE, "x1/2")
        if e.type == "quarter" and not e.rest:   # 16ths that lost all their beams
            add(plain / 4 * e.tup, QUARTER, "x1/4")
    e.full = {w: c for c, w in full.values()}

    def shared(c, w):
        t = TRIPLET if _trip(w) else 0   # (a triplet group is paid for as a group)
        own = c - t
        return t + (own / e.run + 0.1 if e.run > 1 and own > 0 else own)
    return [(d, shared(c, w), w) for d, (c, w) in full.items()]


def _columns(evs: list[Ev]) -> list[list[Ev]]:
    cols: list[list[Ev]] = []
    for e in sorted(evs, key=lambda e: e.x):
        if cols and e.x - cols[-1][-1].x <= SAME_X:
            cols[-1].append(e)
        else:
            cols.append([e])
    for k, c in enumerate(cols):
        for e in c:
            e.col = k
    return cols


def _inversions(gaps: list[tuple[Fraction, float]], new: tuple[Fraction, float] | None = None) -> int:
    """Pairs of gaps (time, room) where the shorter time has clearly more room, or the far
    longer none: all pairs, or the new gap's with the others."""
    pairs = ((a, new) for a in gaps) if new is not None else ((gaps[i], b) for i in range(len(gaps)) for b in gaps[i + 1:])
    n = 0
    for a, b in pairs:
        if a[0] == b[0] or not a[0] or not b[0]:
            continue
        if a[0] > b[0]:
            a, b = b, a
        (ta, xa), (tb, xb) = a[:2], b[:2]
        slack = SLACK * END if len(a) > 2 else SLACK   # (the barline's padding)
        n += xa > xb * slack + ROOM or (tb >= FLAT * ta and xb <= xa * 1.1)
    return n


def _adjacent(a: tuple, b: tuple) -> bool:
    """Gaps side by side, the one twice as long or more with no more room."""
    (ta, xa), (tb, xb) = a[:2], b[:2]
    if not ta or not tb or ta == tb:
        return False
    if ta > tb:
        ta, xa, tb, xb = tb, xb, ta, xa
    return tb >= 2 * ta and xb <= xa


def _spacing(gaps: list, new: tuple | None = None) -> float:
    """What the spacing costs: all the gaps' (or the new gap's, against them) inversions and
    flat pairs, and side-by-side pairs that are flat."""
    if new is None:
        return SPACE * _inversions(gaps) + ADJACENT * sum(_adjacent(a, b) for a, b in zip(gaps, gaps[1:]))
    return SPACE * _inversions(gaps, new) + (ADJACENT * _adjacent(gaps[-1], new) if gaps else 0)


def _gaps(cols, times, end=None) -> list[tuple[Fraction, float]]:
    """(time, room) between columns; and, given end = (bar length, bar width), the last
    column's to the barline (in right bars it is about as wide as a gap of that time inside)."""
    out = [(times[k] - times[k - 1], cols[k][0].x - cols[k - 1][0].x) for k in range(1, len(times))]
    if end is not None and end[1] and len(times) == len(cols):
        out.append((end[0] - times[-1], end[1] - cols[-1][0].x, True))
    return out


def _search(cols: list[list[Ev]], length: Fraction, width: float | None = None) -> list[tuple[float, tuple]]:
    """Ways of timing the columns, best first: (cost bound, times). Column 0 is at the bar's
    start; each later one at a time some earlier note of a part in it can end at (or where
    the reader put it). A note's cost so far: the cheapest length that ends it on a later
    column of its part, or could still end it further on; GAP if none can. (Times are
    counted in whole units of the bar's finest value here, for speed.)"""
    inf = float("inf")
    evs = [e for c in cols for e in c]           # (in column order)
    q = length.denominator
    for e in evs:
        q = math.lcm(q, e.on.denominator, *(d.denominator for d, _, _ in e.bcands))
    end = int(length * q)
    cands = [[(int(d * q), c) for d, c, _ in e.bcands] for e in evs]
    on = [int(e.on * q) for e in evs]
    col = [e.col for e in evs]
    part = [e.part for e in evs]
    parts = [{e.part for e in c} for c in cols]
    states = [((0,), tuple(inf for _ in evs), 0.0)]
    for k in range(1, len(cols)):
        nxt = {}
        here = [n for n, e in enumerate(evs) if e.col == k]
        before = [n for n, e in enumerate(evs) if e.col < k]
        room = cols[k][0].x - cols[k - 1][0].x
        close = cols[k][0].x - cols[k - 1][-1].x <= ORDER_X
        for times, matched, fixed in states:
            prev = times[-1]
            opts: dict[int, set] = {}
            for n in before:
                start = times[col[n]]
                for d, _ in cands[n]:
                    t = start + d
                    if prev < t < end:
                        opts.setdefault(t, set()).add(part[n])
            for n in here:
                if prev < on[n] < end:
                    opts.setdefault(on[n], set())
            if close:
                opts.setdefault(prev, set()).update(e.part for e in cols[k - 1])
            gaps = _gaps(cols, times)
            for t, reach in opts.items():
                new = times + (t,)
                if new in nxt:
                    continue
                m = list(matched)
                bound = (fixed + sum(ORPHAN for n in here if part[n] not in reach) + READ * sum(on[n] != t for n in here)
                         + _spacing(gaps, (t - prev, room)) + (SAME_TIME if t == prev else 0))
                f2 = bound
                for n in before:
                    start, best = times[col[n]], m[n]
                    if part[n] in parts[k]:
                        for d, c in cands[n]:
                            if start + d == t and c < best:
                                best = c
                        m[n] = best
                    for d, c in cands[n]:
                        if t < start + d <= end and c < best:
                            best = c
                    bound += GAP if best == inf else best
                nxt[new] = (bound, tuple(m), f2)
        states = [(t, m, f) for t, (b, m, f) in sorted(nxt.items(), key=lambda kv: kv[1][0])[:BEAM]]
        if not states:
            return []
    out = []
    for times, matched, fixed in states:
        cost = fixed
        if width:
            gaps = _gaps(cols, times)
            cost += _spacing(gaps, (end - times[-1], width - cols[-1][0].x, True))
        for n in range(len(evs)):
            best = min([matched[n]] + [c for d, c in cands[n] if times[col[n]] + d == end])
            cost += GAP if best == inf else best
        out.append((cost, tuple(Fraction(t, q) for t in times)))
    return sorted(out, key=lambda s: s[0])


PARTS: dict = {}   # (for study) the last exact cost, by kind


LINK = 1.0   # a link that does not follow the reader's own voice (its voices are mostly right)
BIG = 1e6


def _link(pe: list[Ev], times, length: Fraction, chosen: dict, add, memo: dict | None = None) -> tuple[list[list], float]:
    """One part's notes and rests linked into voices, all at once: each note is followed by
    a later one (where its length, as read or changed, ends it; or with a rest between, on
    its staff: a rest the reader missed) or ends its voice (at the bar's end, or with a
    rest); each is led to by an earlier one or starts a voice (at the bar's start, or after
    a rest). The cheapest such linking (an assignment problem; links only go forward in
    time, so it makes voices). Returns the voices (with the rests put in) and what the
    rests and loose ends cost."""
    n, t = len(pe), [times[e.col] for e in pe]
    after: dict[int, Ev] = {}   # the reader's next note in each voice (a voice keeps its number
    voices: dict[str, list[Ev]] = {}   # when its beams take it over to the other staff)
    for e in sorted(pe, key=lambda e: (e.on, e.x)):
        voices.setdefault(e.voice, []).append(e)
    for v in voices.values():
        for a, b in zip(v, v[1:]):
            after[id(a)] = b
    C = np.full((2 * n, 2 * n), BIG)
    how: dict = {}
    memo = {} if memo is None else memo
    for i, e in enumerate(pe):
        for j, f in enumerate(pe):
            if t[j] <= t[i]:
                continue
            key = (id(e), id(f), t[i], t[j], after.get(id(e)) is f)
            if key in memo:
                if memo[key] is not None:
                    C[i, j], how[i, j] = memo[key]
                continue
            best = None
            for d, c, w in e.cands:
                end = t[i] + d
                if end > t[j]:
                    continue
                hole = None
                if end < t[j]:
                    if e.staff != f.staff:
                        continue   # (a rest stands on one staff)
                    hole = _fill(end, t[j] - end, True)
                    if hole is None:
                        continue
                k = c + (0 if hole is None else TRIPLET_FILL if hole[1] else FILL)
                if best is None or k < best[0]:
                    best = (k, (d, c, w), hole)
            if best is None:
                memo[key] = None
                continue
            own = after.get(id(e)) is f
            C[i, j] = (best[0] + (HOP if e.staff != f.staff and not own else 0) + (0.1 if e.voice != f.voice else 0)
                       + (0 if own else LINK) + 0.001 * float(t[j] - t[i]))
            how[i, j] = best
            memo[key] = (C[i, j], best)
        ends = [(c + (TO_END if w != "keep" else 0), (d, c, w), None) for d, c, w in e.cands if t[i] + d == length]
        stop = t[i] + e.dur
        if stop < length:
            hole = _fill(stop, length - stop)
            if hole is not None:
                ends.append((FILL, (e.dur, 0.0, "keep"), hole))
        how[i, "end"] = min(ends, key=lambda x: x[0]) if ends else (GAP, (e.dur, 0.0, "keep"), None)
        C[i, n:] = how[i, "end"][0]
    for j, f in enumerate(pe):
        hole = _fill(Fraction(0), t[j]) if t[j] > 0 else None
        how["start", j] = (0.0 if t[j] == 0 else FILL if hole is not None else ORPHAN, hole)
        C[n:, j] = how["start", j][0]
    C[n:, n:] = 0.0
    rows, cols = linear_sum_assignment(C)
    succ = {r: c for r, c in zip(rows, cols) if r < n and c < n}
    cost, chains = 0.0, []
    for j in sorted(c for r, c in zip(rows, cols) if r >= n and c < n):
        ch: list = []
        if t[j] > 0:
            hole = how["start", j][1]
            if hole is None:
                cost += add("orphan", ORPHAN)
            else:
                ch.append(Rest(pe[j].part, pe[j].staff, Fraction(0), t[j], tup=hole[1]))
                cost += add("fill", FILL)
        i = j
        while True:
            e = pe[i]
            ch.append(e)
            if i in succ:
                k = succ[i]
                _, cand, hole = how[i, k]
                chosen[id(e)] = cand
                if e.staff != pe[k].staff and after.get(id(e)) is not pe[k]:
                    cost += add("hop", HOP)
                if hole is not None:
                    ch.append(Rest(e.part, e.staff, t[i] + cand[0], t[k] - t[i] - cand[0], tup=hole[1]))
                    cost += add("fill", TRIPLET_FILL if hole[1] else FILL)
                i = k
                continue
            _, cand, hole = how[i, "end"]
            chosen[id(e)] = cand
            if hole is not None:
                ch.append(Rest(e.part, e.staff, t[i] + cand[0], length - t[i] - cand[0], tup=hole[1]))
                cost += add("fill", FILL)
            elif t[i] + cand[0] != length:
                cost += add("gap", GAP)
            break
        chains.append(ch)
    return chains, cost


def _voices_for(times, cols, length, width=None, memo=None):
    """Link each part's chords and rests into voices at these times: the exact cost, and per
    event (length, change) and the voice it joins."""
    evs = sorted((e for c in cols for e in c), key=lambda e: (times[e.col], e.x))
    cost = 0.0
    PARTS.clear()

    def add(kind, c):
        PARTS[kind] = PARTS.get(kind, 0) + c
        return c
    chosen: dict[int, tuple[Fraction, float, str]] = {}
    by_part: dict[int, list[Ev]] = {}
    for e in evs:
        by_part.setdefault(e.part, []).append(e)
    chains = []
    for pe in by_part.values():
        got, c = _link(pe, times, length, chosen, add, memo)
        chains += got
        cost += c
    # what the lengths change: a beam or flag misread over a run of notes in a voice is one
    # misreading (the run's first note pays, the others a little); triplets are paid for by
    # their group (below)
    for ch in chains:
        before = None
        for e in ch:
            w = chosen[id(e)][2] if isinstance(e, Ev) else "keep"
            if w == "keep":
                before = None
                continue
            own = e.full[w] - (TRIPLET if _trip(w) else 0)
            if _trip(w):
                cost += 0.1
            cost += (0.1 if own > 0 else 0) if w == before else own
            before = w
    for e in evs:
        cost += READ * (times[e.col] != e.on)
    cost += add("spacing", _spacing(_gaps(cols, times, (length, width))))
    cost += SAME_TIME * sum(times[k] == times[k - 1] for k in range(1, len(times)))
    # a changed length must end where another voice has a note (a triplet group: one of its
    # notes must)
    of = {id(e): n for n, ch in enumerate(chains) for e in ch}
    starts: dict[Fraction, set] = {}
    for e in evs:
        starts.setdefault(times[e.col], set()).add(of[id(e)])

    def seen(e):   # 2: another voice's note starts where it ends; 1: its own next note; 0: the bar's end
        end = times[e.col] + chosen[id(e)][0]
        return 0 if end == length else 2 if starts.get(end, set()) - {of[id(e)]} else 1
    def kind(e):   # changes seen as a run: a triplet group, a run of one beam change
        if not isinstance(e, Ev):
            return None
        w = chosen[id(e)][2]
        return "triplet" if _trip(w) else None if w == "keep" else w

    def unseen(k):
        return add("unseen", 0 if k == 2 else UNSEEN if k == 1 else TO_END)
    for chain in chains:
        run, rk = [], None
        for e in chain + [None]:
            k = kind(e)
            if k is not None and (not run or k == rk):
                run.append(e)
                rk = k
                continue
            if run:
                cost += unseen(max(seen(r) for r in run))
            run, rk = ([e], k) if k is not None else ([], None)
            if k is None and isinstance(e, Ev) and chosen[id(e)][2] != "keep":
                cost += unseen(seen(e))
    # triplet groups: each run of triplets in a voice must make whole beats, starting on one
    def trip(x):
        if isinstance(x, Rest):
            return x.tup
        return x is not None and (_trip(chosen[id(x)][2]) or (x.tup != 1 and chosen[id(x)][2] == "keep"))

    def dur(x):
        return x.dur if isinstance(x, Rest) else chosen[id(x)][0]
    for chain in chains:
        run = []
        for e in chain + [None]:
            if trip(e):
                run.append(e)
                continue
            if run:
                if any(isinstance(r, Ev) and _trip(chosen[id(r)][2]) for r in run):
                    cost += TRIPLET_RUN
                total = sum(dur(r) for r in run)
                unit = min(dur(r) for r in run) * 3   # (three of the shortest make a beat or less)
                start = run[0].start if isinstance(run[0], Rest) else times[run[0].col]
                if total % unit or start % unit:
                    unit2 = unit / 2
                    if total % unit2 or start % unit2:
                        cost += add("incomplete", INCOMPLETE)
                run = []
    return cost, chosen, chains


WHY: dict = {}   # (for study) why bars were left as read


def _no(why: str):
    WHY[why] = WHY.get(why, 0) + 1
    return None


def _prepare(evs: list[Ev]):
    """Each note's runs (notes like it in a row in the reader's voice) and candidates."""
    voices: dict[tuple, list[Ev]] = {}
    for e in sorted(evs, key=lambda e: (e.on, e.x)):
        voices.setdefault((e.part, e.staff, e.voice), []).append(e)
    for v in voices.values():
        k = 0
        while k < len(v):
            n = k
            while n + 1 < len(v) and not v[k].rest and not v[n + 1].rest and \
                    (v[n + 1].type, v[n + 1].dots, v[n + 1].tup) == (v[k].type, v[k].dots, v[k].tup):
                n += 1
            for e in v[k:n + 1]:
                e.run = n - k + 1
            k = n + 1
    for e in evs:
        e.cands = _candidates(e)
        e.bcands = [(d, c - TRIPLET + 0.1 if _trip(w) else c, w) for d, c, w in e.cands]


def _solve_bar(evs: list[Ev], length: Fraction, width: float | None = None):
    """The best complete re-timing, or None."""
    _prepare(evs)
    cols = _columns(evs)
    if len(cols) > 48:
        return _no("too many columns")
    ways = _search(cols, length, width)
    scored = []
    memo: dict = {}
    for _, times in ways:
        c, chosen, chains = _voices_for(times, cols, length, width, memo)
        whole = not any(PARTS.get(k) for k in ("orphan", "gap", "incomplete"))
        scored.append((c, times, chosen, chains, whole))
    scored.sort(key=lambda s: s[0])
    if not scored:
        return _no("no way found")
    best = scored[0]
    if not best[4]:
        _voices_for(best[1], cols, length, width)
        return _no("not whole: " + "+".join(k for k in ("orphan", "gap", "incomplete") if PARTS.get(k)))
    for other in scored[1:]:
        if other[1] != best[1] and other[0] - best[0] < MARGIN:
            return _no("no clear best")
    # complete: every voice ends at the bar's end, no orphans or gaps (counted in the cost)
    c, times, chosen, chains, _ = best
    for chain in chains:
        last = chain[-1]
        end = last.start + last.dur if isinstance(last, Rest) else times[last.col] + chosen[id(last)][0]
        if end != length:
            return _no("a voice falls short")
    return times, chosen, chains


# ------------------------------------------------------------------ writing it back

def _set_length(e: Ev, d: Fraction, what: str, div: int):
    for n in e.members:
        n.find("duration").text = str(int(d * div))
    for step in what.split("+"):
        for n in e.members:
            if step == "dot+":
                after = [i for i, c in enumerate(n) if c.tag in ("type", "dot")]
                n.insert(after[-1] + 1, ET.Element("dot"))
            elif step == "dot-":
                for dot in n.findall("dot"):
                    n.remove(dot)
            elif step in ("x2", "x1/2", "x1/4") and n.find("type") is not None:
                k = TYPES.index(n.findtext("type")) + {"x2": -1, "x1/2": 1, "x1/4": 2}[step]
                n.find("type").text = TYPES[k]
            elif step == "untriplet":
                tm = n.find("time-modification")
                if tm is not None:
                    n.remove(tm)
                for nots in n.findall("notations"):
                    for t in nots.findall("tuplet"):
                        nots.remove(t)


def _mark_triplets(chain: list, chosen: dict):
    run = []
    for e in chain + [None]:
        if (isinstance(e, Ev) and _trip(chosen[id(e)][2])) or (isinstance(e, Rest) and e.tup):
            run.append(e)
            continue
        if run and not any(isinstance(r, Ev) for r in run):
            run = []   # (rests alone: marked as rests, in _rebuild)
        if run:
            first, last = run[0], run[-1]
            for r in run:
                if isinstance(r, Rest):
                    r.bracket = "start" if r is first else "stop" if r is last else ""
                    continue
                for n in r.members:
                    tm = ET.Element("time-modification")
                    ET.SubElement(tm, "actual-notes").text = "3"
                    ET.SubElement(tm, "normal-notes").text = "2"
                    after = [i for i, c in enumerate(n) if c.tag in ("type", "dot", "accidental")]
                    n.insert(after[-1] + 1 if after else len(n), tm)
            marks = ([(first.head, "start")] if isinstance(first, Ev) else []) + ([(last.head, "stop")] if isinstance(last, Ev) else [])
            for n, kind in marks:
                nots = n.find("notations")
                if nots is None:
                    nots = ET.Element("notations")
                    lyr = [i for i, c in enumerate(n) if c.tag == "lyric"]
                    n.insert(lyr[0] if lyr else len(n), nots)
                ET.SubElement(nots, "tuplet", {"type": kind, "bracket": "yes", "show-number": "actual"} if kind == "start" else {"type": kind})
            run = []


def _rebuild(m: ET.Element, chains: list[list[Ev]], times: tuple, div: int):
    """Lay the measure out again: each voice in turn, its chords at their times; whatever
    stood before a chord (directions, chord names, clef changes, grace notes) still does.
    Whole-bar rests (no chord of any voice) follow, each from the bar's start; the reader's
    other rests that no voice took (rests where none are printed) go."""
    heads = {id(e.head) for ch in chains for e in ch if isinstance(e, Ev)}
    members = {id(n) for ch in chains for e in ch if isinstance(e, Ev) for n in e.members}
    lead, pending, before, loose = [], [], {}, []
    seen_note = False
    for el in list(m):
        if el.tag in ("backup", "forward"):
            continue
        if id(el) in heads:
            before[id(el)] = pending
            pending, seen_note = [], True
        elif id(el) in members:
            continue
        elif el.tag == "note" and el.find("grace") is None:
            r = el.find("rest")
            if r is not None and (r.get("measure") == "yes" or not el.findtext("type")):
                loose.append(el)
        elif not seen_note and el.tag in ("print", "attributes"):
            lead.append(el)
        else:
            pending.append(el)
    out, pos = list(lead), Fraction(0)

    def move(to):
        nonlocal pos
        if to != pos:
            el = ET.Element("backup" if to < pos else "forward")
            ET.SubElement(el, "duration").text = str(int(abs(to - pos) * div))
            out.append(el)
            pos = to
    for ch in chains:
        for e in ch:
            if isinstance(e, Rest):
                move(e.start)
                values = _rest_values(e.start, e.dur, Fraction(2, 3) if e.tup else Fraction(1))
                for k, (v, t) in enumerate(values):
                    r = ET.Element("note")
                    ET.SubElement(r, "rest")
                    ET.SubElement(r, "duration").text = str(int(v * div))
                    ET.SubElement(r, "voice").text = e.voice
                    ET.SubElement(r, "type").text = t
                    if e.tup:
                        tm = ET.SubElement(r, "time-modification")
                        ET.SubElement(tm, "actual-notes").text = "3"
                        ET.SubElement(tm, "normal-notes").text = "2"
                    ET.SubElement(r, "staff").text = e.staff
                    if e.bracket and k == (0 if e.bracket == "start" else len(values) - 1):
                        ET.SubElement(ET.SubElement(r, "notations"), "tuplet",
                                      {"type": "start", "bracket": "yes", "show-number": "actual"} if e.bracket == "start" else {"type": "stop"})
                    out.append(r)
                    pos += v
                continue
            move(times[e.col])
            out.extend(before.get(id(e.head), []))
            out.extend(e.members)
            pos += _q(e.head, div)
    for el in loose:
        move(Fraction(0))
        out.append(el)
        pos += _q(el, div)
    out.extend(pending)
    m[:] = out


def _rest_staves(chains: list[list[Ev]]):
    """A rest linked into a voice of the other staff stands on that voice's staff."""
    for ch in chains:
        ch = [e for e in ch if isinstance(e, Ev)]
        staves = [e.staff for e in ch if not e.rest]
        if not staves:
            continue
        for n, e in enumerate(ch):
            if e.rest and e.staff not in staves:
                near = next((f.staff for f in ch[n + 1:] if not f.rest), None) or next((f.staff for f in reversed(ch[:n]) if not f.rest), None)
                if near and e.head.find("staff") is not None:
                    e.head.find("staff").text = near
                    e.staff = near


def _number_voices(chains: list[list[Ev]]):
    """Each voice a number of its own in its part: the one most of its notes had, if free."""
    by_part: dict[int, list] = {}
    for ch in chains:
        by_part.setdefault(ch[0].part, []).append(ch)
    for chs in by_part.values():
        used = set()
        chs.sort(key=lambda ch: (ch[0].staff, -len(ch)))
        for ch in chs:
            votes = {}
            for e in ch:
                if isinstance(e, Ev):
                    votes[e.voice] = votes.get(e.voice, 0) + 1
            pick = next((v for v, _ in sorted(votes.items(), key=lambda kv: -kv[1]) if v not in used), None)
            if pick is None:
                k = 1
                while str(k) in used:
                    k += 1
                pick = str(k)
            used.add(pick)
            for e in ch:
                if isinstance(e, Rest):
                    e.voice = pick
                    continue
                for n in e.members:
                    v = n.find("voice")
                    if v is None:
                        v = ET.SubElement(n, "voice")
                    v.text = pick


def _check(m: ET.Element, div: int, want: dict) -> bool:
    pos = Fraction(0)
    for el in m:
        if el.tag in ("backup", "forward"):
            pos += _q(el, div) * (-1 if el.tag == "backup" else 1)
        elif el.tag == "note" and el.find("grace") is None and el.find("chord") is None:
            if id(el) in want and want[id(el)] != pos:
                return False
            pos += _q(el, div)
    return True


def _unscale(part: ET.Element, k: int):
    """Undo fixup._scale_divisions(part, k)."""
    for el in part.iter():
        if el.tag in ("divisions", "duration", "offset") and el.text and el.text.strip().lstrip("-").isdigit():
            el.text = str(int(el.text) // k)


def solve(score: ET.Element, log: list | None = None) -> set[tuple[int, int]]:
    """Re-time the bars in doubt that the page's positions settle (see the module's doc);
    returns the (part, bar) changed."""
    parts = score.findall("part")
    scaled = set()
    for pi, part in enumerate(parts):   # (room for triplets; taken back where nothing changes)
        if any(int(d.text) % 3 for d in part.iter("divisions")):
            fixup._scale_divisions(part, 3)
            scaled.add(pi)
    touched: set[int] = set()
    rows = []
    for part in parts:
        state = {"div": 1, "time": Fraction(4, 4)}
        rr = []
        for m in part.findall("measure"):
            e = fixup._measure_len(m, state)
            rr.append((m, Fraction(e, state["div"]) if "meter" in state and m.get("implicit") != "yes" else None, state["div"]))
        rows.append(rr)
    changed = set()
    for i in range(max((len(r) for r in rows), default=0)):
        here = [(pi, rr[i]) for pi, rr in enumerate(rows) if i < len(rr)]
        lengths = {L for _, (_, L, _) in here}
        if None in lengths or len(lengths) != 1:
            continue
        length = lengths.pop()
        evs, ok = [], True
        for pi, (m, L, div) in here:
            got = _events(m, pi, div)
            if got is None:
                _no("a note without a place")
                ok = False
                break
            evs += got
        if not ok or not evs:
            continue
        ends = {}
        for e in evs:
            k = (e.part, e.staff, e.voice)
            ends[k] = max(ends.get(k, Fraction(0)), e.on + e.dur)
        if max(ends.values()) < length:
            continue   # no voice reaches the bar's end: a bar of its own length, not to be forced
        if not clashes(evs) and max(ends.values()) == length:
            continue   # (a voice that stops short, nothing else: left as read, and flagged)
        widths = [float(m.get("width")) for _, (m, _, _) in here if m.get("width")]
        if not clashes(evs) and not _read_faults(evs, length, max(widths) if widths else None):
            _no("the page agrees with the reading")
            continue
        found = _solve_bar(evs, length, max(widths) if widths else None)
        if found is None:
            continue
        times, chosen, chains = found
        if all(times[e.col] == e.on and chosen[id(e)][2] == "keep" for e in evs):
            _no("the reading is the best")
            continue
        # every length must be a whole number of its part's divisions
        divs = {pi: div for pi, (m, L, div) in here}
        if any((chosen[id(e)][0] * divs[e.part]).denominator != 1 or (times[e.col] * divs[e.part]).denominator != 1 for e in evs):
            _no("divisions")
            continue
        saved = {pi: copy.deepcopy(m) for pi, (m, _, _) in here}
        for e in evs:
            d, _, what = chosen[id(e)]
            if what != "keep" or d != e.dur:
                _set_length(e, d, what, divs[e.part])
        for ch in chains:
            _mark_triplets(ch, chosen)
        _rest_staves(chains)
        _number_voices(chains)
        good = True
        for pi, (m, L, div) in here:
            mine = [ch for ch in chains if ch[0].part == pi]
            _rebuild(m, mine, times, div)
            want = {id(e.head): times[e.col] for ch in mine for e in ch if isinstance(e, Ev)}
            if not _check(m, div, want) or any(fixup._voice_end(v) != int(length * div) for v in fixup._voices(m, by_staff=False).values()
                                               if any(n.find("rest") is None for _, n in v)):
                good = False
        if not good:
            _no("did not come out as planned")
            for pi, (m, _, _) in here:
                m[:] = list(saved[pi])
            continue
        for pi, _ in here:
            touched.add(pi)
            if any(e.part == pi and (times[e.col] != e.on or chosen[id(e)][2] != "keep") for e in evs) or \
                    any(isinstance(e, Rest) and e.part == pi for ch in chains for e in ch):
                changed.add((pi, i))
        if log is not None:
            log.append((i, sorted({chosen[id(e)][2] for e in evs} - {"keep"}), sum(times[e.col] != e.on for e in evs)))
    for pi in scaled - touched:
        _unscale(parts[pi], 3)
    return changed
