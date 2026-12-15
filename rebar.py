"""Bars read again from what the trained detector sees (detector.py), where the reader's bar
is in doubt.

The detector marks every sign on the page (noteheads, rests, dots, flags, sharps and flats)
and the strokes between them (stems, beams). From these a bar can be read on its own:

- heads on one stem are a chord; a head with no stem is a whole note;
- a chord's length is its head's (black, half, whole) halved for each flag or beam at its
  stem's free end, and longer by half for each dot after it;
- its pitch is its place on the staff under the clef and key the score has there (put
  right already from the print, signs.py), and the sharp or flat before it, or one
  earlier in the bar on its line or space;
- a staff whose stems all point one way is one voice; with stems both ways, the stems up
  are one voice and the stems down another (rests go with the voice on their side);
- each voice's notes follow one another from the bar's start.

Such a reading is used in place of the reader's only when it holds together: every voice
fills the bar exactly; every head and rest the detector is sure of is in it; and notes that
stand one above the other start together, a note further right later (the rule of
columns.py, over all the part's staves). Anything it cannot read (a triplet's number, a
grace note, a clef changing in the bar, a head of an odd shape) leaves the bar as it was.
Lyrics, slurs, ties and articulations go over from the reader's notes at the same place.
"""
import copy
import itertools
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np
from scipy import ndimage

import signs
from omr import Book, System

BLACK, HALF, WHOLE = 0xE0A4, 0xE0A3, 0xE0A2
HEAD_LENGTH = {BLACK: Fraction(1, 4), HALF: Fraction(1, 2), WHOLE: Fraction(1)}
FLAGS = {0xE240: 1, 0xE241: 1, 0xE242: 2, 0xE243: 2, 0xE244: 3, 0xE245: 3, 0xE246: 4, 0xE247: 4}
WHOLE_REST = 0xE4E3
RESTS = {WHOLE_REST: Fraction(1), 0xE4E4: Fraction(1, 2), 0xE4E5: Fraction(1, 4), 0xE4E6: Fraction(1, 8),
         0xE4E7: Fraction(1, 16), 0xE4E8: Fraction(1, 32), 0xE4E9: Fraction(1, 64)}
TYPES = {Fraction(1): "whole", Fraction(1, 2): "half", Fraction(1, 4): "quarter", Fraction(1, 8): "eighth",
         Fraction(1, 16): "16th", Fraction(1, 32): "32nd", Fraction(1, 64): "64th"}
# signs this reading does not know: a bar showing one is left as read
UNKNOWN = {0xE0A5, 0xE0A0, 0xE4EE, 0xE220, *range(0xE880, 0xE88A)}
SURE = signs.SURE


@dataclass
class Event:
    staff: int                # index into the system's staves
    x: float                  # where it stands (a stemmed chord: its stem)
    heads: list = field(default_factory=list)   # head glyphs, top to bottom; none for a rest
    rest: object = None       # the rest glyph
    base: Fraction = Fraction(0)  # length without dots
    dots: int = 0
    up: bool | None = None    # stem up, down, or no stem
    onset: Fraction = Fraction(0)
    voice: int = 0

    @property
    def length(self) -> Fraction:
        return self.base * (2 - Fraction(1, 2 ** self.dots))


def _found(book: Book, page: int):
    """What the detector saw on a page: on scans and photos (signs.py ran it); None on a
    born-digital page, whose signs the PDF itself gives."""
    return getattr(book, "_found", {}).get(page)


def _components(mask: np.ndarray, cell: float, box: tuple) -> list[tuple[float, float, float]]:
    """The strokes of a mask within a page box (x0, y0, x1, y1): (x, top, bottom) in page pixels."""
    x0, y0, x1, y1 = (max(0, int(v * cell)) for v in box)
    part = mask[y0:y1 + 1, x0:x1 + 1]
    lab, n = ndimage.label(part)
    out = []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        ys, xs = np.nonzero(lab[sl] == i)
        out.append(((x0 + sl[1].start + xs.mean() + 0.5) / cell, (y0 + sl[0].start) / cell, (y0 + sl[0].stop) / cell))
    return out


def _beams_at(beam: np.ndarray, cell: float, x: float, y_from: float, y_to: float, il: float) -> int:
    """How many beams cross a stem's free end: separate runs of beam down a column beside it."""
    best = 0
    lo, hi = sorted((y_from, y_to))
    for dx in (-0.5, -0.3, 0.3, 0.5):
        col = int((x + dx * il) * cell)
        if col < 0 or col >= beam.shape[1]:
            continue
        run = beam[max(0, int(lo * cell)):int(hi * cell) + 1, col]
        best = max(best, int(np.count_nonzero(np.diff(np.concatenate([[0], run.astype(np.int8), [0]])) == 1)))
    return best


def _events(system: System, st, k: int, found, glyphs: list, il: float) -> list[Event] | None:
    """The chords and rests of one staff in one bar; None when the bar shows something this
    reading does not know."""
    top, bottom = system.staves[k]
    reach = 6 * il

    def mine(g, r=6):
        xc, yc = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        return st.left <= xc < st.right and signs._staff_of(system, yc, r) == k

    heads = [g for g in glyphs if signs.HEADS[0] <= g[4] <= signs.HEADS[1] and mine(g)]
    if any(g[4] not in HEAD_LENGTH for g in heads) or any(g[4] in UNKNOWN and mine(g) for g in glyphs):
        return None
    if heads and min(g[2] - g[0] for g in heads) < 0.75 * float(np.median([g[2] - g[0] for g in heads])):
        return None   # (a small head: a grace or cue note)
    if any(g[4] in signs.CLEFS and mine(g, 1) and (g[0] + g[2]) / 2 > st.left + il for g in glyphs):
        return None   # a clef changing in the bar
    stems = [s for s in _components(found.masks["stem"], found.cell, (st.left, top - reach, st.right, bottom + reach))
             if s[2] - s[1] > 1.5 * il]
    # each head on the stem nearest it that runs past it, at its left or right edge
    on: dict[int, list] = {}
    for h in heads:
        yc = (h[1] + h[3]) / 2
        near = [(min(abs(s[0] - h[0]), abs(s[0] - h[2])), i) for i, s in enumerate(stems)
                if min(abs(s[0] - h[0]), abs(s[0] - h[2])) < 0.4 * il and s[1] - 0.6 * il <= yc <= s[2] + 0.6 * il]
        if h[4] == WHOLE:
            continue
        if not near:
            return None   # a stemmed head whose stem was not seen
        on.setdefault(min(near)[1], []).append(h)
    events = []
    for i, hs in on.items():
        x, s_top, s_bot = stems[i]
        hs.sort(key=lambda h: h[1])
        if len({h[4] for h in hs}) > 1:
            return None
        up = abs(s_bot - (hs[-1][1] + hs[-1][3]) / 2) < abs(s_top - (hs[0][1] + hs[0][3]) / 2)
        free = s_top if up else s_bot          # the stem's end away from its heads
        inward = free + (3.5 * il if up else -3.5 * il)
        flags = [FLAGS[g[4]] for g in glyphs if g[4] in FLAGS and g[0] - 0.6 * il <= x <= g[2] + 0.6 * il
                 and min(abs(g[1] - free), abs(g[3] - free)) < 2.5 * il]
        beams = _beams_at(found.masks["beam"], found.cell, x, free, inward, il)
        levels = max(max(flags, default=0), beams)
        base = HEAD_LENGTH[hs[0][4]] / 2 ** levels
        if hs[0][4] != BLACK and levels:
            return None
        events.append(Event(k, x, hs, None, base, 0, up))
    wholes = sorted((h for h in heads if h[4] == WHOLE), key=lambda h: h[0])
    for h in wholes:   # whole notes standing together are a chord
        same = next((e for e in events if e.up is None and e.heads and abs(e.x - (h[0] + h[2]) / 2) < 0.6 * il), None)
        if same:
            same.heads.append(h)
            same.heads.sort(key=lambda g: g[1])
        else:
            events.append(Event(k, (h[0] + h[2]) / 2, [h], None, Fraction(1), 0, None))
    for g in glyphs:
        if g[4] in RESTS and mine(g, 2):
            events.append(Event(k, (g[0] + g[2]) / 2, [], g, RESTS[g[4]]))
    # dots: in a row just right of a chord's heads (a dot on a rest: right of it)
    dots = [g for g in glyphs if g[4] == signs.AUGMENTATION_DOT and mine(g, 2)]
    for e in events:
        right = max(g[2] for g in (e.heads or [e.rest]))
        ys = [(g[1] + g[3]) / 2 for g in (e.heads or [e.rest])]
        row = sorted(d[0] for d in dots if -0.2 * il <= d[0] - right <= 2.2 * il
                     and any(-0.8 * il <= y - (d[1] + d[3]) / 2 <= 0.35 * il for y in ys))
        n, last = 0, right
        for dx in row:     # dots one after another, each close to the one before
            if dx - last <= 1.2 * il:
                n, last = n + 1, dx
        e.dots = min(n, 2)
    return sorted(events, key=lambda e: e.x)


def _voices(events: list[Event], length: Fraction, middle: float) -> list[list[Event]] | None:
    """The staff's events as voices that each fill the bar; None if they do not."""
    ups = {e.up for e in events if e.heads and e.up is not None}
    if len(ups) <= 1:
        groups = [events]
    else:
        def side(e):
            if e.up is not None:
                return 0 if e.up else 1
            y = (e.rest[1] + e.rest[3]) / 2 if e.rest else (e.heads[0][1] + e.heads[0][3]) / 2
            return 0 if y < middle else 1
        groups = [[e for e in events if side(e) == 0], [e for e in events if side(e) == 1]]
    out = []
    for g in groups:
        if not g:
            continue
        # a whole rest alone fills its voice's bar, whatever the time
        if len(g) == 1 and g[0].rest is not None and g[0].rest[4] == WHOLE_REST:
            g[0].base, g[0].dots = length, 0
        t = Fraction(0)
        for e in g:
            e.onset = t
            t += e.length
        if t != length:
            # a dot seen faintly may be a smudge: the bar's arithmetic says
            fix = _drop_a_dot(g, length)
            if fix is None:
                return None
        out.append(g)
    return out


def _drop_a_dot(g: list[Event], length: Fraction) -> list[Event] | None:
    for e in g:
        if e.dots == 2:
            e.dots = 1
            t = Fraction(0)
            for f in g:
                f.onset = t
                t += f.length
            if t == length:
                return g
            e.dots = 2
    return None


def _in_columns(events: list[Event], il: float) -> bool:
    """Notes one above the other start together; one further right starts later."""
    for a, b in itertools.combinations(events, 2):
        if a.voice == b.voice and a.staff == b.staff:
            continue
        dx = abs(a.x - b.x)
        if dx < 0.4 * il and a.onset != b.onset:
            return False
        if dx > 1.5 * il and (a.x < b.x) != (a.onset < b.onset):
            return False
    return True


def _clefs_keys(part: ET.Element, m: int):
    """The clef of each staff and the key at the start of bar m, as the score has them."""
    clefs: dict[int, tuple] = {}
    key, div = 0, 1
    for i, meas in enumerate(part.findall("measure")):
        if i > m:
            break
        for a in meas.findall("attributes"):
            if i == m and list(meas).index(a) > 0 and any(e.tag == "note" for e in list(meas)[:list(meas).index(a)]):
                continue   # (set after the bar's first note: not at its start)
            d = a.findtext("divisions")
            if d and d.isdigit() and int(d) > 0:
                div = int(d)
            f = a.findtext("key/fifths")
            if f and f.lstrip("-").isdigit():
                key = int(f)
            for c in a.findall("clef"):
                line = c.findtext("line")
                octave = c.findtext("clef-octave-change")
                clefs[int(c.get("number", "1"))] = (c.findtext("sign"), int(line) if line and line.isdigit() else None,
                                                     int(octave) if octave and octave.lstrip("-").isdigit() else 0)
    return clefs, key, div


def _pitches(events: list[Event], system: System, clefs: dict, key: int, staff_no: dict, glyphs: list, il: float):
    """Each chord's notes: (step, alter, octave, printed accidental or None), top to bottom."""
    accs = [g for g in glyphs if g[4] in signs.ALTERS and g[5] >= SURE]
    carry: dict[tuple, int] = {}
    for e in sorted((e for e in events if e.heads), key=lambda e: e.x):
        top, _ = system.staves[e.staff]
        clef = clefs.get(staff_no[e.staff])
        middle = signs._middle(clef) if clef else None
        if middle is None:
            return False
        e.notes = []
        for h in e.heads:
            yc = (h[1] + h[3]) / 2
            diatonic = middle + 4 - round((yc - top) / (il / 2))
            near = [a for a in accs if abs(signs._pitch_y(a, il) - yc) < 0.4 * il and -0.3 * il <= h[0] - a[2] <= 4 * il
                    and signs._staff_of(system, signs._pitch_y(a, il), 6) == e.staff]
            acc = max(near, key=lambda a: a[2]) if near else None
            step, octave = signs.STEPS[diatonic % 7], diatonic // 7
            where = (e.staff, diatonic)
            if acc is not None:
                alter = signs.ALTERS[acc[4]]
                carry[where] = alter
            else:
                alter = carry.get(where, signs._key_alter(key, step))
            e.notes.append((step, alter, octave, signs.ACCIDENTALS[signs.ALTERS[acc[4]]] if acc is not None else None))
    return True


def read_bar(book: Book, system: System, st, pi: int, part: ET.Element, length: Fraction):
    """The part's bar under stack st read from the detector: [(staff number, voices)], or
    None where it cannot be read so that it holds together."""
    found = _found(book, system.sheet - 1)
    if found is None or not found.masks:
        return None
    il = system.interline
    glyphs = [g for g in found.signs if g[5] >= SURE]
    ks = [k for k, (p, _) in enumerate(system.staff_parts) if p == pi]
    if not ks:
        return None
    staff_no = {k: system.staff_parts[k][1] for k in ks}
    allev, out = [], []
    for k in ks:
        events = _events(system, st, k, found, glyphs, il)
        if events is None:
            return None
        top, bottom = system.staves[k]
        if not events:
            return None   # (an empty staff: a bar rest the detector did not see, or nothing read)
        voices = _voices(events, length, (top + bottom) / 2)
        if voices is None:
            return None
        for v, g in enumerate(voices):
            for e in g:
                e.voice = v
        allev += events
        out.append((staff_no[k], voices))
    if not _in_columns(allev, il):
        return None
    clefs, key, _ = _clefs_keys(part, st.measure)
    if not _pitches(allev, system, clefs, key, staff_no, glyphs, il):
        return None
    return out


def _midi(step: str, alter: int, octave: int) -> int:
    return 12 * (octave + 1) + [0, 2, 4, 5, 7, 9, 11][signs.STEPS.index(step)] + alter


def _as_read(m: ET.Element, div: int) -> set:
    """The bar's notes as (onset, midi) pairs, chords and voices pooled (rests left out)."""
    out = set()
    for _, t, el in signs._walk_measure(m, div):
        p = el.find("pitch")
        if p is not None and el.find("grace") is None:
            out.add((t, _midi(p.findtext("step"), int(float(p.findtext("alter") or 0)), int(p.findtext("octave")))))
    return out


def _ours(read) -> set:
    return {(e.onset, _midi(s, a, o)) for _, voices in read for g in voices for e in g if e.heads for s, a, o, _ in e.notes}


NOTE_ORDER = signs.NOTE_ORDER


def _write(m: ET.Element, read, div: int, st, length: Fraction):
    """Put the reading in the bar in place of the reader's notes; what was on the reader's
    notes at the same place (lyrics, slurs, ties, articulations) goes over."""
    old = [el for el in m if el.tag == "note"]
    width = float(m.get("width") or 0) or None
    scale = width / (st.right - st.left) if width else None

    def default_x(x):
        return None if scale is None else round((x - st.left) * scale)

    def old_at(staff_no, x_tenths):
        best = None
        for n in old:
            if n.find("chord") is not None or n.findtext("staff", "1") != str(staff_no) or n.get("default-x") is None:
                continue
            d = abs(float(n.get("default-x")) - x_tenths)
            if d < 12 and (best is None or d < best[0]):
                best = (d, n)
        return best[1] if best else None

    # (elements other than notes keep their order; the notes go where the first note was)
    keep_before, keep_after, seen_note = [], [], False
    for el in list(m):
        if el.tag in ("note", "backup", "forward"):
            seen_note = True
            m.remove(el)
            continue
        (keep_after if seen_note and el.tag == "barline" else keep_before).append(el)
        m.remove(el)
    for el in keep_before:
        m.append(el)
    first_voice = True
    for staff_no, voices in read:
        for v, g in enumerate(voices):
            if not first_voice:
                b = ET.SubElement(m, "backup")
                ET.SubElement(b, "duration").text = str(int(length * 4 * div))
            first_voice = False
            voice = str(1 + v + 4 * (staff_no - 1))
            for e in g:
                dur = e.length * 4 * div
                if dur.denominator != 1:
                    raise ValueError("length not in divisions")
                head = e.heads[0][0] if e.heads else e.rest[0]
                dx = default_x(head)
                ref = old_at(staff_no, dx) if dx is not None else None
                for i, note in enumerate(e.notes if e.heads else [None]):
                    n = ET.SubElement(m, "note")
                    if dx is not None:
                        n.set("default-x", str(dx))
                    if i:
                        ET.SubElement(n, "chord")
                    if note is None:
                        r = ET.SubElement(n, "rest")
                        if e.rest[4] == WHOLE_REST and e.base == length:
                            r.set("measure", "yes")
                    else:
                        step, alter, octave, printed = note
                        p = ET.SubElement(n, "pitch")
                        ET.SubElement(p, "step").text = step
                        if alter:
                            ET.SubElement(p, "alter").text = str(alter)
                        ET.SubElement(p, "octave").text = str(octave)
                    ET.SubElement(n, "duration").text = str(int(dur))
                    ET.SubElement(n, "voice").text = voice
                    if not (note is None and e.rest[4] == WHOLE_REST and e.base == length):
                        ET.SubElement(n, "type").text = TYPES.get(e.base, "quarter")
                        for _ in range(e.dots):
                            ET.SubElement(n, "dot")
                    if note is not None and note[3]:
                        ET.SubElement(n, "accidental").text = note[3]
                    if e.up is not None and note is not None:
                        ET.SubElement(n, "stem").text = "up" if e.up else "down"
                    ET.SubElement(n, "staff").text = str(staff_no)
                    if ref is not None and i == 0:
                        for tag in ("lyric",):
                            for el in ref.findall(tag):
                                n.append(copy.deepcopy(el))
                    if ref is not None and note is not None:
                        same = next((o for o in old if o.findtext("staff", "1") == str(staff_no) and o.get("default-x") == ref.get("default-x")
                                     and o.findtext("pitch/step") == note[0] and o.findtext("pitch/octave") == str(note[2])), None)
                        src = same if same is not None else (ref if i == 0 else None)
                        if src is not None:
                            for tag in ("tie",):
                                if same is not None:
                                    for el in src.findall(tag):
                                        n.append(copy.deepcopy(el))
                            nt = src.find("notations")
                            if nt is not None:
                                keep = [c for c in nt if c.tag != "tied" or same is not None]
                                if keep:
                                    new = ET.SubElement(n, "notations")
                                    new.extend(copy.deepcopy(c) for c in keep)
                    n[:] = sorted(n, key=lambda el: NOTE_ORDER.index(el.tag) if el.tag in NOTE_ORDER else len(NOTE_ORDER))
    for el in keep_after:
        m.append(el)


def solve(score: ET.Element, book: Book, doubt: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """Read again from the detector the bars in doubt ((part, measure), as the reader
    numbered them) where the reading holds together and differs from the reader's.
    Returns the bars put in place."""
    if not doubt or not book.pages:
        return set()
    parts = score.findall("part")
    done = set()
    for system in book.systems:
        for st in system.stacks:
            for pi, part in enumerate(parts):
                if (pi, st.measure) not in doubt:
                    continue
                ms = part.findall("measure")
                if st.measure >= len(ms):
                    continue
                m = ms[st.measure]
                clefs, key, div = _clefs_keys(part, st.measure)
                meter = _meter(part, st.measure)
                if meter is None:
                    continue
                try:
                    read = read_bar(book, system, st, pi, part, meter)
                except Exception:
                    read = None
                if read is None or _ours(read) == _as_read(m, div):
                    continue
                if any((e.length * 4 * div).denominator != 1 for _, vs in read for g in vs for e in g):
                    continue
                _write(m, read, div, st, meter)
                done.add((pi, st.measure))
    return done


def _meter(part: ET.Element, m: int) -> Fraction | None:
    meter = None
    for i, meas in enumerate(part.findall("measure")):
        if i > m:
            break
        for a in meas.findall("attributes"):
            b, t = a.findtext("time/beats"), a.findtext("time/beat-type")
            if b and t and b.isdigit() and t.isdigit():
                meter = Fraction(int(b), int(t))
    return meter
