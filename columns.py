"""A bar's rhythm found again from where its notes stand on the page.

Printed music keeps one rule on every staff of a line: notes that stand one above the other
sound together, and a note further right sounds later. A reading that breaks it is wrong
(no right bar of the test sets breaks it, more than half the wrong ones do), and in nearly
every such bar the true times fit the positions the reader already has. So the times can
be found again: the bar's notes and rests, from all its staves and parts, are put into
columns by their place across the page; each column gets a time, from left to right; and
each note's length (as printed, or one likely misreading away: a triplet, a dot lost or
made up, a beam or flag too many or too few) must end it exactly where a later note of its
part starts, or at the bar's end. The notes then link up into voices that fill the bar.

The search keeps the best few ways of timing the columns at each step (a beam search) and
scores each finished one: what it changes; the spacing (a longer time never gets clearly
less room than a shorter one, nor hardly more than one a third as long; the room from the
last note to the barline counts too); a voice hopping between the staves; and the rests
put where a voice has a hole (the reader misses rests). A way that leaves a note with no
voice to come from, a hole no rests fill, or a triplet group that does not make whole
beats is not used. A bar is changed only when the best way is clearly better than any other;
otherwise it is left as read.

Only bars in doubt are looked at, and only when the page itself says the reading is wrong:
notes it times differently stand lined up, or its times disagree with the spacing. A bar
too long whose notes stand as read (a misread time signature, a rest the reader missed in
another voice) is left alone. (fixup.py's own repairs run first; this comes after them.)
"""
import copy
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction

import fixup

SAME_X = 4          # tenths: noteheads this close stand in one column
ORDER_X = 14        # ... this far apart, the right one is clearly later
BEAM = 128          # ways kept at each column
TRIPLET = 0.5       # cost of a note made a triplet (and TRIPLET_RUN for each group)
TRIPLET_RUN = 1.0
UNTRIPLET = 1.5
DOT = 1.5           # a dot added or taken off
DOUBLE = 2.5        # twice or half as long (a beam or flag misread)
GAP = 4.0           # a note whose end meets nothing of its part
ORPHAN = 3.0        # a note that nothing of its part leads to (not at the bar's start)
INCOMPLETE = 5.0    # a triplet group that does not add up to a whole beat
FILL = 1.5          # a rest put where a voice has a hole the reader left (a rest it missed)
HOP = 0.5           # a voice going over to the other staff and on there (it happens, rarely)
SAME_TIME = 0.5     # two columns a notehead apart at one time (voices meeting at a second are
                    # printed side by side)
UNSEEN = 1.0        # a length changed whose new end meets no note of another voice (its room
                    # on the page still counts: see SPACE)
TO_END = 2.0        # a length changed to reach the bar's end (its room to the barline counts)
SPACE = 1.0         # each pair of gaps between columns where the shorter time has clearly more
SLACK, ROOM = 1.15, 4   # room (engravers give a longer time more room, never less); or a time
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


def _rest_values(start: Fraction, dur: Fraction) -> list[tuple[Fraction, str]] | None:
    """The rests that fill dur from start, each on its own beat as written music has them;
    None if plain values cannot."""
    out, pos, left = [], start, dur
    while left > 0:
        for k, t in enumerate(TYPES):
            v = PLAIN[t]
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
    out = {e.dur: (0.0, "keep")}
    if e.type in PLAIN:
        plain = PLAIN[e.type] * (2 - Fraction(1, 2 ** e.dots))
        k = TYPES.index(e.type)

        def add(d, cost, what):
            if d > 0 and (d not in out or out[d][0] > cost):
                out[d] = (cost, what)
        if e.tup == 1:
            if not e.dots:
                add(plain * Fraction(2, 3), TRIPLET, "triplet")
        else:
            add(plain, UNTRIPLET, "untriplet")
        if e.dots == 0:
            add(plain * Fraction(3, 2) * e.tup, DOT, "dot+")
        elif e.dots == 1:
            add(PLAIN[e.type] * e.tup, DOT, "dot-")
        if k > 0:
            add(plain * 2 * e.tup, DOUBLE, "x2")
        if k + 1 < len(TYPES):
            add(plain / 2 * e.tup, DOUBLE, "x1/2")
    return [(d, c, w) for d, (c, w) in out.items()]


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
    for (ta, xa), (tb, xb) in pairs:
        if ta == tb or not ta or not tb:
            continue
        if ta > tb:
            ta, xa, tb, xb = tb, xb, ta, xa
        n += xa > xb * SLACK + ROOM or (tb >= FLAT * ta and xb <= xa * 1.1)
    return n


def _gaps(cols, times, end=None) -> list[tuple[Fraction, float]]:
    """(time, room) between columns; and, given end = (bar length, bar width), the last
    column's to the barline (in right bars it is about as wide as a gap of that time inside)."""
    out = [(times[k] - times[k - 1], cols[k][0].x - cols[k - 1][0].x) for k in range(1, len(times))]
    if end is not None and end[1] and len(times) == len(cols):
        out.append((end[0] - times[-1], end[1] - cols[-1][0].x))
    return out


def _search(cols: list[list[Ev]], length: Fraction, width: float | None = None) -> list[tuple[float, tuple]]:
    """Ways of timing the columns, best first: (cost bound, times). Column 0 is at the bar's
    start; each later one at a time some earlier note of a part in it can end at (or where
    the reader put it). A note's cost so far: the cheapest length that ends it on a later
    column of its part, or could still end it further on; GAP if none can."""
    inf = float("inf")
    evs = [e for c in cols for e in c]           # (in column order)
    parts = [{e.part for e in c} for c in cols]
    states = [((Fraction(0),), tuple(inf for _ in evs), 0.0)]
    for k in range(1, len(cols)):
        nxt = {}
        for times, matched, fixed in states:
            prev = times[-1]
            opts: dict[Fraction, set] = {}
            for e in evs:
                if e.col >= k:
                    break
                for d, _, _ in e.cands:
                    t = times[e.col] + d
                    if prev < t < length:
                        opts.setdefault(t, set()).add(e.part)
            for e in cols[k]:
                if prev < e.on < length:
                    opts.setdefault(e.on, set())
            if cols[k][0].x - cols[k - 1][-1].x <= ORDER_X and k > 0:
                opts.setdefault(prev, set()).update(e.part for e in cols[k - 1])
            gaps = _gaps(cols, times)
            for t, reach in opts.items():
                new = times + (t,)
                if new in nxt:
                    continue
                m = list(matched)
                bound = (fixed + sum(ORPHAN for e in cols[k] if e.part not in reach) + READ * sum(e.on != t for e in cols[k])
                         + SPACE * _inversions(gaps, (t - prev, cols[k][0].x - cols[k - 1][0].x)) + (SAME_TIME if t == prev else 0))
                f2 = bound
                for n, e in enumerate(evs):
                    if e.col >= k:
                        break
                    start, best = times[e.col], m[n]
                    if e.part in parts[k]:
                        for d, c, _ in e.cands:
                            if start + d == t and c < best:
                                best = c
                        m[n] = best
                    for d, c, _ in e.cands:
                        if t < start + d <= length and c < best:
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
            cost += SPACE * _inversions(gaps, (length - times[-1], width - cols[-1][0].x))
        for n, e in enumerate(evs):
            best = min([matched[n]] + [c for d, c, _ in e.cands if times[e.col] + d == length])
            cost += GAP if best == inf else best
        out.append((cost, times))
    return sorted(out, key=lambda s: s[0])


PARTS: dict = {}   # (for study) the last exact cost, by kind


def _voices_for(times, cols, length, width=None):
    """Link each part's chords and rests into voices at these times: the exact cost, and per
    event (length, change) and the voice it joins."""
    evs = sorted((e for c in cols for e in c), key=lambda e: (times[e.col], e.x))
    cost = 0.0
    PARTS.clear()

    def add(kind, c):
        PARTS[kind] = PARTS.get(kind, 0) + c
        return c
    chosen: dict[int, tuple[Fraction, float, str]] = {}
    succ: dict[int, Ev] = {}
    pred: dict[int, Ev] = {}
    by_part: dict[int, list[Ev]] = {}
    for e in evs:
        by_part.setdefault(e.part, []).append(e)
    for p, pe in by_part.items():
        # at each time, the links from the notes that can end there to those that start
        # there: the cheapest first (a link to the other staff or voice costs a little)
        at: dict[Fraction, list[Ev]] = {}
        for f in pe:
            if times[f.col] > 0:
                at.setdefault(times[f.col], []).append(f)
        for t in sorted(at):
            links = []
            for f in at[t]:
                for e in pe:
                    if id(e) in succ or times[e.col] >= t:
                        continue
                    for d, c, w in e.cands:
                        if times[e.col] + d == t:
                            links.append(((c + (0 if e.staff == f.staff else 0.3) + (0 if e.voice == f.voice else 0.1),
                                           -times[e.col], f.x, e.x), f, e, (d, c, w)))
            links.sort(key=lambda k: k[0])
            for _, f, e, ch in links:
                if id(e) in succ or id(f) in pred:
                    continue
                succ[id(e)] = f
                pred[id(f)] = e
                chosen[id(e)] = ch
        for e in pe:
            if id(e) in chosen:
                continue
            # its voice's last: made to reach the bar's end, or kept and followed by a rest
            end = [(c + (TO_END if w != "keep" else 0), (d, c, w)) for d, c, w in e.cands if times[e.col] + d == length]
            stop = times[e.col] + e.dur
            if stop < length and _rest_values(stop, length - stop) is not None:
                end.append((FILL, (e.dur, 0.0, "keep")))
            chosen[id(e)] = min(end, key=lambda x: x[0])[1] if end else (e.dur, 0.0, "keep")
    # chains
    chains = []
    for e in evs:
        if id(e) in pred:
            continue
        chain, cur = [], e
        while cur is not None:
            chain.append(cur)
            cur = succ.get(id(cur))
        chains.append(chain)
    # holes: a voice that stops short, one that starts late (rests the reader missed). One
    # that stops is joined to one of its staff that starts later, by a rest; the others get
    # a rest from the bar's start or to its end. A hole no plain rests fill is a gap.
    def first(ch):
        return times[ch[0].col]

    def last(ch):
        return times[ch[-1].col] + chosen[id(ch[-1])][0]
    for ch in chains:
        if last(ch) > length:
            cost += add("gap", GAP)
    late = [ch for ch in chains if first(ch) > 0]
    joined: set[int] = set()
    for ch in sorted((c for c in chains if last(c) < length), key=last):
        if id(ch) in joined:
            continue
        nxt = min((b for b in late if b[0].part == ch[0].part and b[0].staff == ch[-1].staff and first(b) >= last(ch)
                   and id(b) not in joined and b is not ch), key=first, default=None)
        if nxt is None or _rest_values(last(ch), first(nxt) - last(ch)) is None:
            continue
        joined.add(id(nxt))
        ch.append(Rest(ch[0].part, ch[-1].staff, last(ch), first(nxt) - last(ch)))
        ch.extend(nxt)
        cost += add("fill", FILL)
    chains = [ch for ch in chains if id(ch) not in joined]
    for ch in chains:
        if first(ch) > 0:
            if _rest_values(Fraction(0), first(ch)) is None:
                cost += add("orphan", ORPHAN)
            else:
                ch.insert(0, Rest(ch[0].part, ch[0].staff, Fraction(0), first(ch)))
                cost += add("fill", FILL)
        end = times[ch[-1].col] + chosen[id(ch[-1])][0] if isinstance(ch[-1], Ev) else ch[-1].start + ch[-1].dur
        if end < length:
            if _rest_values(end, length - end) is None:
                cost += add("gap", GAP)
            else:
                ch.append(Rest(ch[0].part, ch[-1].staff, end, length - end))
                cost += add("fill", FILL)
    for ch in chains:
        notes = [e for e in ch if isinstance(e, Ev)]
        cost += add("hop", HOP * sum(a.staff != b.staff for a, b in zip(notes, notes[1:])))
    for e in evs:
        c, w = chosen[id(e)][1], chosen[id(e)][2]
        cost += c - TRIPLET + 0.1 if _trip(w) else c   # (triplets are paid for by the group)
        cost += READ * (times[e.col] != e.on)
    cost += add("spacing", SPACE * _inversions(_gaps(cols, times, (length, width))))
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
    for chain in chains:
        run = []
        for e in [x for x in chain if isinstance(x, Ev)] + [None]:
            if e is not None and _trip(chosen[id(e)][2]):
                run.append(e)
                continue
            if run:
                best = max(seen(r) for r in run)
                cost += add("unseen", 0 if best == 2 else UNSEEN if best == 1 else TO_END)
            run = []
            if e is not None and chosen[id(e)][2] != "keep" and not _trip(chosen[id(e)][2]):
                k = seen(e)
                cost += add("unseen", 0 if k == 2 else UNSEEN if k == 1 else TO_END)
    # triplet groups: each run of triplets in a voice must make whole beats, starting on one
    for chain in chains:
        run = []
        for e in [x for x in chain if isinstance(x, Ev)] + [None]:
            if e is not None and (_trip(chosen[id(e)][2]) or (e.tup != 1 and chosen[id(e)][2] == "keep")):
                run.append(e)
                continue
            if run:
                if any(_trip(chosen[id(r)][2]) for r in run):
                    cost += TRIPLET_RUN
                total = sum(chosen[id(r)][0] for r in run)
                unit = min(chosen[id(r)][0] for r in run) * 3   # (three of the shortest make a beat or less)
                start = times[run[0].col]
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


def _solve_bar(evs: list[Ev], length: Fraction, width: float | None = None):
    """The best complete re-timing, or None."""
    for e in evs:
        e.cands = _candidates(e)
    cols = _columns(evs)
    if len(cols) > 48:
        return _no("too many columns")
    ways = _search(cols, length, width)
    scored = []
    for _, times in ways:
        c, chosen, chains = _voices_for(times, cols, length, width)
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
    what = what.replace("+triplet", "")
    if what in ("dot+", "dot-", "x2", "x1/2"):
        for n in e.members:
            if what == "dot+":
                after = [i for i, c in enumerate(n) if c.tag in ("type", "dot")]
                n.insert(after[-1] + 1, ET.Element("dot"))
            elif what == "dot-":
                for dot in n.findall("dot"):
                    n.remove(dot)
            elif n.find("type") is not None:
                k = TYPES.index(n.findtext("type")) + (-1 if what == "x2" else 1)
                n.find("type").text = TYPES[k]
    if what == "untriplet":
        for n in e.members:
            tm = n.find("time-modification")
            if tm is not None:
                n.remove(tm)
            for nots in n.findall("notations"):
                for t in nots.findall("tuplet"):
                    nots.remove(t)


def _mark_triplets(chain: list, chosen: dict):
    run = []
    for e in [x for x in chain if isinstance(x, Ev)] + [None]:
        if e is not None and _trip(chosen[id(e)][2]):
            run.append(e)
            continue
        if run:
            for r in run:
                for n in r.members:
                    tm = ET.Element("time-modification")
                    ET.SubElement(tm, "actual-notes").text = "3"
                    ET.SubElement(tm, "normal-notes").text = "2"
                    after = [i for i, c in enumerate(n) if c.tag in ("type", "dot", "accidental")]
                    n.insert(after[-1] + 1 if after else len(n), tm)
            for n, kind in ((run[0].head, "start"), (run[-1].head, "stop")):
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
                for v, t in _rest_values(e.start, e.dur):
                    r = ET.Element("note")
                    ET.SubElement(r, "rest")
                    ET.SubElement(r, "duration").text = str(int(v * div))
                    ET.SubElement(r, "voice").text = e.voice
                    ET.SubElement(r, "type").text = t
                    ET.SubElement(r, "staff").text = e.staff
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
