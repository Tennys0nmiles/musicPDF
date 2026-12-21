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
import os
import itertools
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np
from scipy import ndimage

import signs
from omr import Book, System

BLACK, HALF, WHOLE, BREVE = 0xE0A4, 0xE0A3, 0xE0A2, 0xE0A0
# (heads' widths as engraved, against a black head's: SMuFL's noteheadWhole is 1.69 spaces, a
# black or half head 1.18, a double whole 2.0)
HEAD_WIDTH = {BLACK: 1.0, HALF: 1.0, WHOLE: 1.43, BREVE: 1.69}
HEAD_LENGTH = {BLACK: Fraction(1, 4), HALF: Fraction(1, 2), WHOLE: Fraction(1), BREVE: Fraction(2)}
FLAGS = {0xE240: 1, 0xE241: 1, 0xE242: 2, 0xE243: 2, 0xE244: 3, 0xE245: 3, 0xE246: 4, 0xE247: 4}
WHOLE_REST = 0xE4E3
RESTS = {WHOLE_REST: Fraction(1), 0xE4E4: Fraction(1, 2), 0xE4E5: Fraction(1, 4), 0xE4E6: Fraction(1, 8),
         0xE4E7: Fraction(1, 16), 0xE4E8: Fraction(1, 32), 0xE4E9: Fraction(1, 64)}
TYPES = {Fraction(2): "breve", Fraction(1): "whole", Fraction(1, 2): "half", Fraction(1, 4): "quarter", Fraction(1, 8): "eighth",
         Fraction(1, 16): "16th", Fraction(1, 32): "32nd", Fraction(1, 64): "64th"}
# signs this reading does not know: a bar showing one is left as read
SPLIT = None   # (to measure: a list, given (measure, onset, detector's, reader's diatonic, key, ledger) where a step apart)
TRIPLET = 0xE883
UNKNOWN = {0xE0A5, 0xE4EE, 0xE220, *(set(range(0xE880, 0xE88A)) - {TRIPLET})}
# (a score of our own: the other tuplet numbers, n notes in the time of so many: 2 in 3, 4 in
# 3, 5, 6 and 7 in 4)
TUPLET_NORMAL = {0xE882: 3, 0xE884: 3, 0xE885: 4, 0xE886: 4, 0xE887: 4}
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
    beams: frozenset = frozenset()   # the beam strokes at its stem's free end
    tup: Fraction = Fraction(1)      # 2/3 in a triplet
    group: int = 0                   # which triplet (its first and last are marked)
    clef: tuple | None = None        # a clef changed earlier in the bar: (sign, line, octave)
    flag_right: float | None = None  # a stem up's flag: where it ends on the right (its dot clears it)
    hollow_beams: int = 0            # beams seen at a hollow head's stem, set aside (a hollow head has none)
    hollow_ids: frozenset = frozenset()   # (and which beams they were)

    @property
    def length(self) -> Fraction:
        return self.base * (2 - Fraction(1, 2 ** self.dots)) * self.tup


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


# how far a stem may stop short of its head's middle: the head itself breaks the stem's mask
# (half a space) and a faint print leaves a little more (0.6: old prints' stems 0.7-0.8 short)
REACH = 1.0
BEAM_PAST = 1.0


def _joined(pieces: list, il: float, found=None, between: list = ()) -> list:
    """Pieces of one stroke in a column joined: a stem the mask breaks where a chord's heads or
    a faint print interrupt it (old prints: 135 of 228 refused bars had a stem in pieces).
    On a born-digital page, whose strokes are exact, a gap of more than half a space only where
    a head breaks it: an empty one is two notes' stems in line (one voice's beamed chord over
    another's note). Not on a scan, whose pale stems lose pieces (it cost 2 bars on old
    prints there). (Refusing a join where a beam ends at either facing end too cost 4 bars
    on old prints and found nothing more.)"""
    out = []
    heads = [((g[0] + g[2]) / 2, (g[1] + g[3]) / 2) for g in getattr(found, "signs", ())
             if signs.HEADS[0] <= g[4] <= signs.HEADS[1] and g[5] >= FAINT] \
        if getattr(found, "exact", False) else None

    def bridged(x, y0, y1):
        # (a head inside the gap, not the one a piece ends at: a stem ends at its head's middle)
        return y1 - y0 <= 0.5 * il or heads is None \
            or any(abs(hx - x) <= 1.2 * il and y0 + 0.25 * il < hy < y1 - 0.25 * il for hx, hy in heads)

    boxes = [g for g in getattr(found, "signs", ()) if signs.HEADS[0] <= g[4] <= signs.HEADS[1] and g[5] >= 0.5] \
        if between else []

    def head_in(x, y0, y1):
        # (a stem through another staff's chord: the gap, between two staves (`between`: the
        # spans from one staff's bottom line to the next one's top), holds a head beside it)
        return any(y1 > b and y0 < t for b, t in between) and \
            any(min(abs(g[0] - x), abs(g[2] - x)) <= 0.3 * il and g[1] < y1 and g[3] > y0 for g in boxes)

    def tip_to_tip(x, y0, y1):
        # (between two staves and no head in the gap: two notes' stems that point at each
        # other, one down from the staff above, one up from the staff below)
        return any(y1 > b and y0 < t for b, t in between) and not \
            any(min(abs(g[0] - x), abs(g[2] - x)) <= 0.3 * il and g[1] < y1 + 0.3 * il and g[3] > y0 - 0.3 * il for g in boxes)

    for x, top, bottom in sorted(pieces, key=lambda p: (p[1], p[0])):
        for i, (ox, otop, obottom) in enumerate(out):
            if abs(ox - x) <= 0.3 * il and bottom > obottom and (
                    top - obottom <= 1.2 * il and bridged((ox + x) / 2, obottom, top) and not tip_to_tip((ox + x) / 2, obottom, top)
                    or top - obottom <= THROUGH_GAP * il and head_in((ox + x) / 2, obottom, top)):
                w0, w1 = obottom - otop, bottom - top
                out[i] = ((ox * w0 + x * w1) / max(w0 + w1, 1e-9), otop, bottom)
                break
        else:
            out.append((x, top, bottom))
    return out


FAINT = 0.35   # (the surest a head may fail to be and still be tried, where the bar will not hold together)
# A head between two staves of a line goes to the staff its ledger lines lead to, where only
# one's do, not the nearer (real03-03, gen01-06: a chord low under the treble on four ledger
# lines). MUSICPDF_BETWEEN_LEDGERS
THROUGH_GAP = 2.2   # (spaces of stem a head between two staves may hide)


def _beam_next(e, col, il: float) -> bool:
    """Whether e follows a note of the column under their beam: close as they stand (a stem
    down from the staff above, the next stem up from the one below, the beam between), they
    never start together; unless on one stem's line, a chord the beam's two staves share."""
    return bool(e.beams) and any(e.beams & f.beams and abs(e.x - f.x) >= 0.4 * il for f in col)


def _off(y: float, top: float, bottom: float) -> float:
    """How far y lies outside a staff (0 on it)."""
    return max(top - y, y - bottom, 0.0)


def _ledgers_to(found, g, top: float, bottom: float, il: float) -> bool:
    """Whether the ledger lines seen between a head off the staff and the staff number as many
    as its distance from it asks (a head of this staff, however far out)."""
    yc = (g[1] + g[3]) / 2
    top, sp, _ = _local_staff(found, (g[0] + g[2]) / 2, top, bottom, il)
    below = yc > top + 4 * sp
    gap = yc - top - 4 * sp if below else top - yc
    if gap <= 0 or gap > 8 * sp:
        return False
    pos = _ledger_pos(found, g, top, sp, il, below)
    return pos is not None and abs(abs(pos) - 4 - 2 * gap / sp) < 1


def _elsewhere(book: Book, system: System) -> list[tuple[float, float]]:
    """The staves of the page's other lines (systems)."""
    return [sp for sy in book.systems if sy.sheet == system.sheet and sy is not system for sp in sy.staves]


def _two_way(on: dict[int, list], stems: list, il: float) -> list[tuple[tuple, list]]:
    """Each stem with its heads; a stroke running well past its heads both ways is two
    voices' stems end to end (a melody note stem up, a step above a chord stem down, printed
    side by side: the one's stem at its right edge, the other's at its left, one line): the
    heads left of it are the voice going up, those right of it the one going down."""
    out = []
    for i, hs in on.items():
        x, top, bottom = stems[i]
        mid = [(h[1] + h[3]) / 2 for h in hs]
        left = [h for h in hs if (h[0] + h[2]) / 2 < x]
        right = [h for h in hs if (h[0] + h[2]) / 2 >= x]
        if left and right and min(mid) - top > 2 * il and bottom - max(mid) > 2 * il:
            low, high = max((h[1] + h[3]) / 2 for h in left), min((h[1] + h[3]) / 2 for h in right)
            if low < high + 0.3 * il:   # (the voices do not cross)
                out += [((x, top, low), left), ((x, high, bottom), right)]
                continue
        out.append((stems[i], hs))
    return out


def _beams_at(found, x: float, y_from: float, y_to: float, il: float) -> tuple[int, frozenset]:
    """How many beams cross a stem's free end (separate runs of beam down a column beside
    it), and which beam strokes those are (the notes a beam joins share one)."""
    beam, cell = found.masks["beam"], found.cell
    if not hasattr(found, "beam_labels"):
        found.beam_labels = ndimage.label(beam)[0]
    unit = _beam_unit(found)
    if unit is not None and not 0.25 * il * cell <= unit <= 0.8 * il * cell:
        unit = None   # (no single beam's height: the page's beams not measured)
    best, ids = 0, set()
    lo, hi = sorted((y_from, y_to))
    for dx in (-0.5, -0.3, 0.3, 0.5):
        col = int((x + dx * il) * cell)
        if col < 0 or col >= beam.shape[1]:
            continue
        run = beam[max(0, int(lo * cell)):int(hi * cell) + 1, col]
        d = np.diff(np.concatenate([[0], run.astype(np.int8), [0]]))
        if unit is None:
            best = max(best, int(np.count_nonzero(d == 1)))
        else:
            # (beams run together, a print's two as one black band: as many as its height holds)
            # (by the page's one beam and by a space: two beams and the gap between them stand a
            # space high at the least; a beam alone, slanting or blurred, up to most of one)
            sp = il * cell
            best = max(best, sum(1 + (h >= max(1.8 * unit, 1.1 * sp)) + (h >= max(2.75 * unit, 1.9 * sp)) + (h >= max(3.7 * unit, 2.7 * sp))
                                 for h in np.flatnonzero(d == -1) - np.flatnonzero(d == 1)))
        ids |= set(found.beam_labels[max(0, int(lo * cell)):int(hi * cell) + 1, col].tolist()) - {0}
    return best, frozenset(ids)


def _beam_unit(found) -> int | None:
    """The height of one beam on the page, in mask cells: the commonest height of the beam
    mask's runs down a column (most beams are one alone; as Audiveris measures its beam
    thickness). None with no beams."""
    if not hasattr(found, "beam_unit"):
        beam = found.masks["beam"].astype(np.int8)
        pad = np.zeros((1, beam.shape[1]), np.int8)
        d = np.diff(np.vstack([pad, beam, pad]), axis=0).T   # (per column, down it)
        heights = np.argwhere(d == -1)[:, 1] - np.argwhere(d == 1)[:, 1]
        heights = heights[heights >= 2]
        found.beam_unit = int(np.bincount(heights).argmax()) if len(heights) >= 20 else None
    return found.beam_unit


WHY: list | None = None   # (set to a list to hear why bars are not read)


def _no(reason: str):
    if WHY is not None:
        WHY.append(reason)
    return None


def clef_at(g, top: float, il: float) -> tuple:
    """A clef sign as (sign, line, octave): a C clef tenor where it stands high, else alto (the two in use)."""
    sign, line, octave = signs.CLEFS[g[4]]
    if line is None and sign == "C":
        line = 4 if ((g[1] + g[3]) / 2 - top) / il < 1.6 else 3
    return sign, line, octave


def _events(system: System, st, k: int, found, glyphs: list, il: float, staff_at=None,
            elsewhere: list = ()) -> list[Event] | None:
    """The chords and rests of one staff in one bar; None when the bar shows something this
    reading does not know."""
    top, bottom = system.staves[k]
    reach = 6 * il

    def mine(g, r=6):
        xc, yc = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        if not st.left <= xc < st.right:
            return False
        known = staff_at(xc, yc) if staff_at is not None and signs.HEADS[0] <= g[4] <= signs.HEADS[1] else None
        if known is not None and known != k:
            return False
        if known is None and signs.HEADS[0] <= g[4] <= signs.HEADS[1]:
            # (a head between two staves of the line, off both, is the staff's its ledger lines
            # lead to, if only one's: a chord written low under the treble on ledger lines
            # stands nearer the bass, and was read on the bass staff's lines)
            for i in range(len(system.staves) - 1):
                if system.staves[i][1] + 0.75 * il < yc < system.staves[i + 1][0] - 0.75 * il:
                    up = _ledgers_to(found, g, *system.staves[i], il)
                    if up != _ledgers_to(found, g, *system.staves[i + 1], il):
                        return (i if up else i + 1) == k
        if known is None and signs._staff_of(system, yc, r) != k:
            return False
        # (a sign nearer a staff of the line above or below is that line's: a low note of the
        # line above stands a few spaces over this one's top staff. Unless ledger lines lead
        # from it to this staff: lines sit close, and a note four ledger lines below one can
        # stand nearer the next)
        top_, bottom_ = system.staves[k]
        off = _off(yc, top_, bottom_)
        if not any(_off(yc, t, b) < off for t, b in elsewhere):
            # (nearer this staff, and still the other line's where its ledger lines lead to that
            # line's staff, nearly as near, and none to this one: a high note on four ledger
            # lines over the next line's staff, midway between the lines)
            return not (signs.HEADS[0] <= g[4] <= signs.HEADS[1] and off > 2 * il
                        and not _ledgers_to(found, g, top_, bottom_, il)
                        and any(_off(yc, t, b) < off + 2 * il and _ledgers_to(found, g, t, b, il) for t, b in elsewhere))
        return signs.HEADS[0] <= g[4] <= signs.HEADS[1] and _ledgers_to(found, g, top_, bottom_, il)

    def rest_mine(g):
        # (a rest between two of the line's staves is the nearer one's, up to 4 spaces out: a
        # second voice's rest stands well below its staff)
        if mine(g, 2):
            return True
        yc = (g[1] + g[3]) / 2
        return any(b < yc for _, b in system.staves) and any(t > yc for t, _ in system.staves) and mine(g, 4)

    heads = [g for g in glyphs if signs.HEADS[0] <= g[4] <= signs.HEADS[1] and (
        mine(g) or OWN and mine(g, 9) and _ledgers_to(found, g, top, bottom, il))]   # (a low octave on five ledger lines)
    if OWN:   # (a score of our own: a head of a shape we do not time, or a sign we do not know, passed over)
        heads = [g for g in heads if g[4] in HEAD_LENGTH]
    elif any(g[4] not in HEAD_LENGTH for g in heads) or any(g[4] in UNKNOWN and mine(g) for g in glyphs):
        return _no("unknown head or sign")
    # (each head's width as its shape is printed wide: a whole note's head is wider than a
    # quarter's, so a bar of whole notes does not make its quarter look small)
    width = lambda g: (g[2] - g[0]) / HEAD_WIDTH.get(g[4], 1.0)
    if heads and min(width(g) for g in heads) < 0.75 * float(np.median([width(g) for g in heads])):
        if not OWN:
            return _no("small head")   # (a small head: a grace or cue note)
        # (a score of our own: a small head is a grace note, timed with none)
        wide = 0.75 * float(np.median([width(g) for g in heads]))
        SMALL.extend(Event(k, (g[0] + g[2]) / 2, [g]) for g in heads if width(g) < wide)
        heads = [g for g in heads if width(g) >= wide]
    first = min([g[0] for g in heads] + [g[0] for g in glyphs if g[4] in RESTS and rest_mine(g)], default=st.right)
    changes = sorted(((g[0] + g[2]) / 2, clef_at(g, top, il)) for g in glyphs
                     if g[4] in signs.CLEFS and mine(g, 1) and (g[0] + g[2]) / 2 > first)
    if changes and any(c[1] is None for _, c in changes):
        return _no("clef change")   # a clef changing in the bar (not the line's own, before its notes)
    # (the system's height: a stem from this staff's heads may run through the other
    # staff's chord to a beam past it, the two staves' notes one chord; joined first, then
    # those that reach this staff kept)
    y0, y1 = min(t for t, _ in system.staves) - reach, max(b for _, b in system.staves) + reach
    stems = _components(found.masks["stem"], found.cell, (st.left, y0, st.right, y1))
    between = [(system.staves[i][1], system.staves[i + 1][0]) for i in range(len(system.staves) - 1)]
    stems = _joined(stems, il, found, between)
    stems = [s for s in stems if s[2] >= top - reach and s[1] <= bottom + reach]
    short = [s for s in stems if 0.7 * il < s[2] - s[1] <= 1.5 * il]
    stems = [s for s in stems if s[2] - s[1] > 1.5 * il]
    # each head on the stem nearest it that runs past it, at its left or right edge
    on: dict[int, list] = {}
    for h in heads:
        yc = (h[1] + h[3]) / 2
        near = [(min(abs(s[0] - h[0]), abs(s[0] - h[2])), i) for i, s in enumerate(stems)
                if min(abs(s[0] - h[0]), abs(s[0] - h[2])) < 0.4 * il and s[1] - REACH * il <= yc <= s[2] + REACH * il]
        if h[4] in (WHOLE, BREVE):
            continue
        off = _off(yc, top, bottom)
        if not near and off > 0.5 * il:
            # a note on ledger lines: its stem runs to the staff, but is seen only inside it (in
            # the ledger lines the mask loses it). Stem up from a low note's right edge, down
            # from a high note's left edge, starting between the head and the staff.
            low = yc > bottom
            edge = h[2] if low else h[0]
            got = [(abs(s[0] - edge), i) for i, s in enumerate(stems) if abs(s[0] - edge) < 0.3 * il
                   and ((low and s[2] < yc and yc - s[2] <= off + 1.5 * il and s[1] < bottom)
                        or (not low and s[1] > yc and s[1] - yc <= off + 1.5 * il and s[2] > top))]
            if got:
                i = min(got)[1]
                x, a, b = stems[i]
                stems[i] = (x, min(a, yc), max(b, yc))
                near = [(min(got)[0], i)]
        if not near and _on_staff(found, system, h, il):
            # a faint stem's piece beside the head, running up from its right edge or down from
            # its left: as long as stems are
            got = []
            for x, a, b in short + stems:
                beside = a - 0.5 * il <= yc <= b + 0.5 * il   # (or a head moved across it for a second)
                if min(abs(x - h[0]), abs(x - h[2])) >= 0.4 * il or max(yc - a, b - yc) <= 0.5 * il:
                    continue
                up = yc - a > b - yc
                if beside or (up and abs(x - h[2]) < 0.4 * il and yc - b <= 1.5 * il) or \
                        (not up and abs(x - h[0]) < 0.4 * il and a - yc <= 1.5 * il):
                    got.append((min(abs(x - h[0]), abs(x - h[2])), (x, a, b),
                                (x, min(a, yc - 3.5 * il), max(b, yc)) if up else (x, min(a, yc), max(b, yc + 3.5 * il))))
            if got:
                d, old, new = min(got)
                if old in stems:
                    near = [(d, stems.index(old))]
                    stems[near[0][1]] = (new[0], min(old[1], new[1]), max(old[2], new[2]))
                else:
                    stems.append(new)
                    near = [(d, len(stems) - 1)]
        if not near and OWN:
            # (a score of our own: the stem the head must have, the usual way: up from a head
            # low on the staff, down from a high one)
            up = yc > (top + bottom) / 2
            stems.append((h[2], yc - 3.5 * il, yc) if up else (h[0], yc, yc + 3.5 * il))
            near = [(0.0, len(stems) - 1)]
        if not near:
            return _no("stem not seen")   # a stemmed head whose stem was not seen
        if len(near) > 1:
            # one head, two voices' notes: a stem up from its right edge and one down from its
            # left, both ending at it (a melody's quarter and the first of the eighths under it)
            ups = [i for _, i in sorted(near) if abs(stems[i][0] - h[2]) < 0.4 * il
                   and abs(stems[i][2] - yc) < 0.6 * il and yc - stems[i][1] > 1.5 * il]
            downs = [i for _, i in sorted(near) if abs(stems[i][0] - h[0]) < 0.4 * il
                     and abs(stems[i][1] - yc) < 0.6 * il and stems[i][2] - yc > 1.5 * il]
            alone = not any(g is not h and abs(g[0] + g[2] - h[0] - h[2]) < 1.2 * il and abs((g[1] + g[3]) / 2 - yc) < 1.3 * il
                            for g in heads)   # (a chord's head: the stem's end may be its neighbour's)
            if ups and downs and alone:
                on.setdefault(ups[0], []).append(h)
                on.setdefault(downs[0], []).append(h)
                continue
        on.setdefault(min(near)[1], []).append(h)
    events = []
    chords = []
    for (x, s_top, s_bot), hs in _two_way(on, stems, il):
        hs.sort(key=lambda h: h[1])
        up = abs(s_bot - (hs[-1][1] + hs[-1][3]) / 2) < abs(s_top - (hs[0][1] + hs[0][3]) / 2)
        if (hs[0][1] + hs[0][3]) / 2 - s_top > 1.5 * il and s_bot - (hs[-1][1] + hs[-1][3]) / 2 > 1.5 * il:
            # (a stem on through the heads both ways: the other staff's chord on it at one end,
            # the beam at the other)
            b_up = _beams_at(found, x, s_top - BEAM_PAST * il, s_top + 3.5 * il, il)[0]
            b_down = _beams_at(found, x, s_bot + BEAM_PAST * il, s_bot - 3.5 * il, il)[0]
            if b_up != b_down:
                up = b_up > b_down
        chords.append((x, s_top, s_bot, hs, up))
    near_flag = lambda g, x, free: g[0] - 0.6 * il <= x <= g[2] + 0.6 * il and min(abs(g[1] - free), abs(g[3] - free)) < 2.5 * il
    owner = {}
    # (a flag hangs off one stem's free end, on its right: its top at an up stem's top, its
    # foot at a down stem's foot. Each to the stem it hangs off best, not to every stem near:
    # an eighth's flag, stem up, reaches the next note's head and down stem)
    for gi, g in enumerate(glyphs):
        if g[4] not in FLAGS:
            continue
        cands = [(abs(g[0] - x) + (abs(g[1] - s_top) if up else abs(g[3] - s_bot)), ci)
                 for ci, (x, s_top, s_bot, hs, up) in enumerate(chords) if near_flag(g, x, s_top if up else s_bot)]
        if cands:
            owner[gi] = min(cands)[1]
    for ci, (x, s_top, s_bot, hs, up) in enumerate(chords):
        mixed = len({h[4] for h in hs}) > 1   # (decided below by what the stem carries)
        free = s_top if up else s_bot          # the stem's end away from its heads
        inward = free + (3.5 * il if up else -3.5 * il)
        flag_glyphs = [g for gi, g in enumerate(glyphs) if g[4] in FLAGS and near_flag(g, x, free)
                       and owner.get(gi, ci) == ci]
        flags = [FLAGS[g[4]] for g in flag_glyphs]
        # (counted from a little past the stem's end: a beam group's inner stems stop at the
        # first beam in the mask, so the beams beyond it were missed: 16ths read as 8ths)
        beams, ids = _beams_at(found, x, free - BEAM_PAST * il if up else free + BEAM_PAST * il, inward, il)
        levels = max(max(flags, default=0), beams)
        if mixed and not levels and OWN:
            # (two voices on one stem: black heads all at one end of it, hollow at the other,
            # a melody's quarter over a half-note chord: each its own note)
            kinds = [h[4] for h in hs]   # (top to bottom)
            cut = next((i for i in range(1, len(kinds)) if len(set(kinds[:i])) == 1 and len(set(kinds[i:])) == 1), None)
            if cut is not None:
                for part_ in (hs[:cut], hs[cut:]):
                    if part_[0][4] not in HEAD_LENGTH or max(h[5] for h in part_) < 0.8:
                        break   # (a shape the detector is unsure of: one misread, not two voices)
                else:
                    for part_ in ((hs[:cut], hs[cut:]) if up else (hs[cut:], hs[:cut]))[1:]:
                        xs_ = sorted((h[0] + h[2]) / 2 for h in part_)
                        events.append(Event(k, xs_[len(xs_) // 2], part_, None, HEAD_LENGTH[part_[0][4]], 0, up))
                    hs = hs[:cut] if up else hs[cut:]
                    mixed = False
        if mixed and not levels and OWN:
            # (a score of our own: the shape the detector is surer of, for all)
            shape = max({h[4] for h in hs}, key=lambda c: sum(h[5] for h in hs if h[4] == c))
            hs = [(*h[:4], shape, *h[5:]) for h in hs]
            mixed = False
        if mixed:
            if not levels:
                return _no("heads of two shapes on a stem")
            # a beamed or flagged stem carries black heads only: a hollow one is misread
            hs = [h if h[4] == BLACK else (*h[:4], BLACK, *h[5:]) for h in hs]
        shared = OWN and getattr(found, "printed", False) and beams and not flags \
            and all(h[4] == HALF for h in hs) and not _head_between(glyphs, hs, x, free, il)
        if shared:
            # (a born-digital page's half-note head on a beamed stem: two voices share it, a half
            # note held and the beam's first note; Adam's bass held under its arpeggio)
            xs_ = sorted((h[0] + h[2]) / 2 for h in hs)
            events.append(Event(k, xs_[len(xs_) // 2], hs, None, HEAD_LENGTH[HALF], 0, up))
            events[-1].on_beam = True
        hollow_beams = 0
        hollow_ids = frozenset()
        if hs[0][4] != BLACK and not flags and not shared:
            hollow_beams, hollow_ids = levels, (ids if beams else frozenset())   # (kept: the head may be a black one read hollow)
            levels, ids = 0, frozenset()   # (a hollow head has no beam: a hairpin or slur by its stem's end)
        if hs[0][4] != BLACK and levels and OWN:
            hs = [(*h[:4], BLACK, *h[5:]) for h in hs]   # (a flag or beam on a hollow head: a black one read hollow)
        base = HEAD_LENGTH[hs[0][4]] / 2 ** levels
        if hs[0][4] != BLACK and levels:
            return _no("flagged half or whole")
        # (where its heads stand: the middle one's, of those on the stem's own side (left of a
        # stem up, right of a stem down); a head past the stem was moved aside for a second)
        xs = sorted((h[0] + h[2]) / 2 for h in hs)
        xs = [c for c in xs if (c < x) == up] or xs
        events.append(Event(k, xs[len(xs) // 2], hs, None, base, 0, up, beams=ids if beams and levels else frozenset(),
                            flag_right=max(g[2] for g in flag_glyphs) if up and flag_glyphs and not beams else None,
                            hollow_beams=hollow_beams, hollow_ids=hollow_ids))
    wholes = sorted((h for h in heads if h[4] in (WHOLE, BREVE)), key=lambda h: h[0])
    for h in wholes:   # whole notes (or double wholes) standing together are a chord
        same = next((e for e in events if e.up is None and e.heads and e.heads[0][4] == h[4] and abs(e.x - (h[0] + h[2]) / 2) < 0.6 * il), None)
        if same:
            same.heads.append(h)
            same.heads.sort(key=lambda g: g[1])
        else:
            events.append(Event(k, (h[0] + h[2]) / 2, [h], None, HEAD_LENGTH[h[4]], 0, None))
    for g in glyphs:
        if g[4] in RESTS and rest_mine(g):
            events.append(Event(k, (g[0] + g[2]) / 2, [], g, RESTS[g[4]]))
    # dots: in a row just right of a chord's heads (a dot on a rest: right of it)
    # (and by a head of this staff's however far out: a dotted note on four ledger lines)
    dots = [g for g in glyphs if g[4] == signs.AUGMENTATION_DOT and (mine(g, 2) or any(
        -0.2 * il <= g[0] - h[2] <= 1.2 * il and abs((g[1] + g[3]) / 2 - (h[1] + h[3]) / 2) <= 0.75 * il for h in heads))]
    for e in events:
        # (a head two voices share: its dot is the longer note's)
        longer = {id(g) for f in events if f is not e and f.base > e.base for g in f.heads}
        own = [g for g in e.heads if id(g) not in longer]
        right = max(g[2] for g in (e.heads or [e.rest]))
        if e.heads and not own:
            continue
        ys = [(g[1] + g[3]) / 2 for g in (own or [e.rest])]
        # (a head a step off, pushed aside past this one, a second: the dots of both stand
        # after it, one column; one out there is this note's where its head is the nearer)
        # (a step off: not one of the same pitch, a unison of a black and a hollow head side by
        # side, whose dot is the one it follows. Up or down: two voices a second apart put the
        # upper on the left, stem up, the lower on the right, stem down, their stems one line;
        # a cramped print's next note, a step down and right, looks the same: pol014 bar 21)
        beside = [h for h in heads if all(h is not g for g in e.heads) and h[0] <= right + 0.3 * il and h[2] > right
                  and any(0.25 * il <= abs((h[1] + h[3]) / 2 - y) <= 0.75 * il for y in ys)] if own else []
        reach = max([right] + [h[2] for h in beside])

        def nearer(d):
            yd = (d[1] + d[3]) / 2
            return all(abs((h[1] + h[3]) / 2 - yd) > min(abs(y - yd) for y in ys) for h in beside)
        row = sorted(d[0] for d in dots if -0.2 * il <= d[0] - right <= 2.2 * il + reach - right
                     and any(abs(y - (d[1] + d[3]) / 2) <= 0.75 * il for y in ys)   # (a head on a line: its dot in a space)
                     and (d[0] - right <= 1.2 * il or nearer(d)))
        # (an eighth's flag, stem up, stands where its dot would: the dot is set past it)
        n, last = 0, max(reach, e.flag_right) if e.flag_right is not None else reach
        for dx in row:     # dots one after another, each close to the one before
            if n and dx - last < 0.3 * il:
                continue   # a chord's dots stand in one column, one by each note: one dot
            if dx - last <= 1.2 * il:
                n, last = n + 1, dx
        e.dots = min(n, 2)
    events.sort(key=lambda e: e.x)
    for e in events:   # (the clef in force where it stands)
        e.clef = next((c for x, c in reversed(changes) if x < e.x), None)
    # triplets: the run of notes under (or over) a 3 that makes three of one plain length (the 3
    # as far from the staff as a head: over a beam of high notes, stems up, it stands well above)
    marks = [g for g in glyphs if (g[4] == TRIPLET or OWN and g[4] in TUPLET_NORMAL) and mine(g, 6)]
    for n, g in enumerate(marks):
        gx, gy = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        if g[4] != TRIPLET and any(h[4] == TRIPLET and h[5] >= 0.2 and abs(h[0] + h[2] - g[0] - g[2]) < 1.2 * il
                                   and abs(h[1] + h[3] - g[1] - g[3]) < 1.2 * il for h in found.signs):
            g = (*g[:4], TRIPLET, g[5])   # (a 3 seen there too: triplets are by far the commonest)
        count = 3 if g[4] == TRIPLET else g[4] - 0xE880
        ratio = Fraction(2, 3) if g[4] == TRIPLET else Fraction(TUPLET_NORMAL[g[4]], count)
        side = events      # (the 3 is printed on either side: by the beam or by the heads)
        best = None
        for a in range(len(side)):
            for b in range(a + 1, min(a + max(6, count + 1), len(side))):
                run = side[a:b + 1]
                total = sum(e.length for e in run)
                mid = (run[0].x + run[-1].x) / 2
                if any(e.tup != 1 for e in run) or total / count not in TYPES or abs(mid - gx) > 1.5 * il:
                    continue
                beamed = all(run[i].beams & run[i + 1].beams for i in range(len(run) - 1))
                key_ = (not beamed, abs(mid - gx), len(run))
                if best is None or key_ < best[0]:
                    best = (key_, run)
        if best is None and OWN:
            continue   # (a score of our own: a 3 by no notes it fits is passed over)
        if best is None:
            return _no("a triplet's notes not found")
        for e in best[1]:
            e.tup, e.group = ratio, n + 1
            e.mark = tuple(g[:4])
    # (a half head on a beam's stem that has a half note's stem of its own: the half is that one)
    halves = [e for e in events if e.heads and e.base == HEAD_LENGTH[HALF] and not getattr(e, "on_beam", False)]
    return [e for e in events if not getattr(e, "on_beam", False)
            or not any(abs(h[1] - g[1]) < 0.3 * il and abs(h[0] - g[0]) < 0.6 * il for f in halves for g in f.heads for h in e.heads)]


def _columns(events: list[Event], il: float) -> list[list[Event]]:
    """The events one above the other, left to right: within a space of a column's first
    event (two notes of one beam never), or by its last, as good as under it: a column led by
    a voice's note pushed left of a chord still takes the other staff's note under the chord."""
    cols: list[list[Event]] = []
    for e in sorted(events, key=lambda e: e.x):
        if cols and (e.x - cols[-1][0].x < il or e.x - cols[-1][-1].x < 0.5 * il) \
                and not _beam_next(e, cols[-1], il):
            cols[-1].append(e)
        else:
            cols.append([e])
    return cols


EXACT_PLACES = [True]   # (set as a bar is read: its page born-digital, every sign where the engraver set it)
OWN = False   # (a score read with no Audiveris: a bar that will not hold together is still written, as seen;
              # a clef seen changing in a bar is the score's, which is written as it is read)
LOOSELY = [False]   # (set by the last bar read when it was written loose)
GUESSED = [False]   # (set by the last bar read when a guess made it hold together: its doubts stand)
SMALL: list = []    # (small heads seen as a bar is read, with OWN: grace notes)
GRACES: list = []   # (the last bar read's grace notes, with OWN: (staff number, x, notes))

# A bar's timing is one search. The events stand in columns (_columns), read left to right:
# each column starts when the first note still sounding ends, or with the column before it
# where it is printed beside it (_side_by_side); each event is read as printed or, at a cost,
# misread (_misread). The cheapest partial readings are kept at each column; the voices are
# told at the end (_holds). Of the readings that hold together, one as printed is taken
# before any misreading, one the page shows before a guess, and voices that pause last; then
# the cheapest. Where none holds together, the bar's triplets are read where no 3 is printed.
KEEP = 48      # (partial readings kept at each column, two at most for one set of times still sounding and voices so far)
CLOSE = 0.25   # (two misreadings this near in cost that time the bar unlike: neither is taken)


def _side_by_side(cols: list[list[Event]], il: float) -> dict[int, float]:
    """The columns that start with the column before them though printed beside it, each
    with how unlikely that is: a chord a step from a note it starts with (a second: 0.2); a
    second voice's rest beside the other voice's notes (0.25); two voices' notes that would
    run into each other, one pushed aside, its heads by the other's, closer than the bar's
    notes stand beside them (0.3). Never two notes under one beam."""
    def pos(h, e):
        return round(((h[1] + h[3]) / 2) / (il / 2)), e.staff

    def gap(a, b):
        return min((abs((h[0] + h[2]) / 2 - (g[0] + g[2]) / 2) for e in a for h in e.heads
                    for f in b if f.staff == e.staff and (f.up != e.up or WHOLE in (f.heads[0][4] if f.heads else None, h[4]))
                    for g in f.heads), default=9 * il)
    apart = [b[0].x - a[-1].x for a, b in zip(cols, cols[1:])]
    out = {}
    for j, (a, b) in enumerate(zip(cols, cols[1:])):
        if any(e.beams & f.beams for e in a for f in b):
            continue
        dx = b[0].x - max(e.x for e in a)
        if dx < 2.5 * il and any(abs(p[0] - q[0]) <= 1 and p[1] == q[1] for e in a for h in e.heads for p in [pos(h, e)]
                                 for f in b for g in f.heads for q in [pos(g, f)]):
            out[j + 1] = 0.2
        elif dx < 2 * il and (all(e.rest is not None for e in a) or all(e.rest is not None for e in b)):
            out[j + 1] = 0.25
        elif gap(a, b) < 1.9 * il and all(apart[j] < 0.75 * apart[i] for i in (j - 1, j + 1) if 0 <= i < len(apart)):
            out[j + 1] = 0.3
    return out


def _staves_apart(col: list[Event], il: float) -> list[list[Event]] | None:
    """A column's staves' notes that stand apart (by 0.4 of a space or more), each a column of
    its own, in order; None where none do. Taken (at 0.35) on a page whose signs stand where
    the engraver set them only: a sixteenth after a dotted eighth over triplet eighths."""
    col = sorted(col, key=lambda e: e.x)
    out = [[col[0]]]
    for e in col[1:]:
        if e.x - out[-1][0].x >= 0.4 * il and all(f.staff != e.staff for f in out[-1]):
            out.append([e])
        else:
            out[-1].append(e)
    return out if len(out) > 1 else None


def _misread(e: Event, events: list[Event], il: float, faint: list) -> list[tuple]:
    """How the event may have been misread: [(base, dots, tup, cost, a guess?, what)], the
    cost a rough count of how unlikely the misreading is. Missing ink (a dot or beam not seen,
    a half note's hole filled in) is likelier than ink made up; a faint dot the detector half
    saw makes its correction cheap and no guess. (A beam or flag made up, the note longer:
    right in none of 11 bars on the old prints and simulated scans, so not tried.)"""
    marks = e.heads or [e.rest]
    right = max([g[2] for g in marks] + ([e.flag_right] if e.flag_right is not None else []))
    ys = [(g[1] + g[3]) / 2 for g in marks]
    out = []
    if not e.dots and e.tup == 1 and any(-0.3 * il <= d[0] - right <= 1.2 * il and any(abs(y - (d[1] + d[3]) / 2) <= 0.75 * il for y in ys)
                                         for d in faint):
        out.append((e.base, 1, e.tup, 0.6, False, "dot added"))
    if e.dots == 1:
        out.append((e.base, 0, e.tup, 1.5, True, "dot dropped"))   # (a smudge as a dot)
    if e.heads and e.base == Fraction(1, 4) and not e.dots and not e.beams and e.tup == 1:
        out.append((Fraction(1, 2), 0, e.tup, 1.0, False, "half note filled"))
    if e.heads and e.heads[0][4] == HALF and e.up is not None and e.base == Fraction(1, 2):
        # (a black head read hollow, paper showing through it: a quarter, or shorter by the
        # beams seen at its stem, put aside for a hollow head)
        out.append((Fraction(1, 4) / 2 ** e.hollow_beams, e.dots, e.tup, 0.8 if e.hollow_beams else 1.2, not e.hollow_beams,
                    "black head read hollow"))
    no_mate = e.beams and not any(f is not e and f.beams & e.beams and f.base < e.base for f in events)
    if e.heads and e.up is not None and Fraction(1, 32) <= e.base <= Fraction(1, 4) and not (no_mate and EXACT_PLACES[0]):
        # (a beam or flag not seen; on a beamed note only where a note under its beam has more,
        # never one more than every note of its beam has on a printed page, where no beam is
        # lost, and on a scan, which can lose one along a whole group, dearer)
        out.append((e.base / 2, e.dots, e.tup, (1.2 if e.base < Fraction(1, 4) else 1.6) + (0.8 if no_mate else 0), True, "beam added"))
    return out


def _triplet_readings(events: list[Event], il: float, found) -> list[tuple]:
    """The bar's triplets where no 3 is printed, each a guess: [(cost, what, apply)], apply
    making the events' tuplets so (False if nothing changed). Runs of eighths in threes (the
    3 printed over the first only, the rest "simile"; cheaper on a page that marks triplets
    somewhere); the whole bar (or its notes and short rests, a rest of a beat or more plain);
    every note of the value marked ones have (or, none marked, the bar's shortest beamed notes:
    a 3 printed in a bar before). And a 3 read that is no
    triplet's (a fingering, a 3 under a 5), each marked group in turn as plain notes. A
    born-digital page's notes are as printed: only what a printer leaves out is tried there."""
    born = getattr(found, "exact", False)
    alone = {e.staff for e in events if e.rest is not None and e.rest[4] == WHOLE_REST and sum(f.staff == e.staff for f in events) == 1}
    marked = any(g[4] == TRIPLET and g[5] >= 0.2 for g in getattr(found, "signs", ()))

    def make(which):
        def apply():
            changed = [e for e in events if e.tup == 1 and which(e)]
            for e in changed:
                e.tup = Fraction(2, 3)
            return bool(changed)
        return apply
    out = [(0.8 if marked else 1.0, "runs of triplets", lambda: bool(_beamed_threes(events, il, born))),
           (1.0, "bar of triplets", make(lambda e: not (e.rest is not None and e.staff in alone))),
           (1.3, "bar of triplets, beat rests plain", make(lambda e: not (e.rest is not None and (e.staff in alone or e.base >= Fraction(1, 4)))))]
    if born:
        return out
    valued, cost = {e.base for e in events if e.tup == Fraction(2, 3)}, 1.1
    if not valued and any(e.beams for e in events):
        valued, cost = {min(e.base for e in events if e.beams)}, 1.5
    if valued:
        out.append((cost, "triplets simile", make(lambda e: e.base in valued and not (e.rest is not None and e.staff in alone))))
    for grp in sorted({e.group for e in events if e.tup != 1 and 0 < e.group < 100}):
        def plain(grp=grp):
            for e in events:
                if e.group == grp:
                    e.tup = Fraction(1)
            return True
        out.append((1.2, "no triplet", plain))
    return out


def _holds(events: list[Event], length: Fraction) -> tuple:
    """Whether the timed bar holds together, how unlikely its voices are, whether a voice had
    to pause, and its voices {staff: [voice, ...]}. Each staff's events chain into voices
    (_voices; a beam run across the staves is one voice of its own, _cross_groups). It holds
    together where no note runs past the bar, each staff has three voices at most (four with
    a run across; or, voices let pause, a last resort), its tuplets make whole groups, and its
    time is sounded by its voices end to start (_covered) or, a line crossing between the
    hands, by the other staff's (it has notes only up to, or from, where the other's take over;
    or voices of the staves end to start through the bar, _crossing). The cost: a voice
    starting late or ending early (0.1 each), a beam's notes in two voices (1.5)."""
    cost, holds, paused = 0.0, True, False
    if any(e.onset + e.length > length for e in events):
        holds = False
    cross = _chained(_cross_groups(events, length), events)
    in_cross = {id(e) for g in cross for e in g}
    out, every, spans_of = {}, [], {}
    for k in sorted({e.staff for e in events}):
        own = [e for e in events if e.staff == k and id(e) not in in_cross]
        voices = _voices(own) if own else []
        groups = [g for g in cross if any(e.staff == k for e in g)]
        most = 3 if not groups else 4
        if len(voices) + len(groups) > most:
            # (too many voices kept apart: one that pauses while another sounds through)
            fewer = _voices(own, pauses=True, sounding=groups)
            if len(fewer) + len(groups) <= most:
                voices, paused = fewer, True
        every += voices
        spans = spans_of[k] = [(v[0].onset, v[-1].onset + v[-1].length) for v in voices + groups]
        if len(spans) > most:
            holds = False
        cost += 0.1 * sum((a > 0) + (b < length) for a, b in spans)
        voices.sort(key=lambda v: (v[0].onset != 0 or v[-1].onset + v[-1].length != length, v[0].onset))
        out[k] = voices + [[e for e in g if e.staff == k] for g in groups]
    partial = [k for k in out if not _covered(spans_of[k], length)]
    for g in cross:   # (the staves a run across passes through, as one)
        staves = {e.staff for e in g}
        if _covered([sp for k in staves for sp in spans_of[k]], length):
            partial = [k for k in partial if k not in staves]
    chain = _crossing(out, length) if partial else None
    for k in partial:
        others = [sp for k2, sps in spans_of.items() if k2 != k for sp in sps]
        handed = (0, length) in others and any((a == 0 and any(x == b for x, _ in others)) or (b == length and any(y == a for _, y in others))
                                               for a, b in spans_of[k])
        if not (handed or chain is not None and k in chain):
            holds = False
    voice_of = {id(e): n for n, v in enumerate(every + cross) for e in v}
    beamed = [e for e in events if e.beams]
    for a in beamed:
        if any(b is not a and a.x < b.x and a.beams & b.beams and a.onset != b.onset and voice_of.get(id(a)) != voice_of.get(id(b))
               for b in beamed):
            cost += 1.5
    if any(e.tup != 1 for e in events) and not _whole_tuplets(every + cross):
        holds = False
    return holds, cost, paused, out


def _readings(events: list[Event], cols: list[list[int]], length: Fraction, side: dict, apart: dict, reads: list,
              cost0: float = 0.0) -> list[tuple]:
    """The cheapest timings of the bar: [(cost, path, tick)], path each column's time and
    readings back to the first (_walk), times in ticks. Each column starts at the bar's start
    (the first), when the first note still sounding ends, with the column before it (side:
    its cost), or as its staves' notes apart (apart: their columns, each the next). Its events
    read as printed (reads[i][0]) or misread (the rest of reads[i]): a guess at most in the
    bar, or two misreadings the page shows. No note may run past the bar. The partial
    readings are told apart by the times still sounding and the voices each staff's notes
    make so far; two kept for each."""
    tick = 1
    for d in {length.denominator, *(_dur(*r[:3]).denominator for rs in reads for r in rs)}:
        tick = tick * d // math.gcd(tick, d)
    end = int(length * tick)
    staves = sorted({e.staff for e in events})
    # (a partial reading: its cost, its last column's time, the times still sounding, the
    # guesses and misreadings made, its path, and each staff's voices: how many, where each ends)
    beam = [(cost0, None, (), 0, 0, None, tuple((0, ()) for _ in staves))]
    for j, col in enumerate(cols):
        nxt = {}
        for cost, t0, sounding, ng, nf, path, voices in beam:
            ways = [([col], "start", 0.0)] if t0 is None else []
            if t0 is not None and j in side:
                ways.append(([col], "with", side[j]))
            if sounding:
                ways.append(([col], "next", 0.0))
                if j in apart:
                    ways.append((apart[j], "next", 0.35))
            for subs, how, wc in ways:
                states = [(cost + wc, t0, sounding, ng, nf, path, voices)]
                for sub in subs:
                    grown = []
                    for c, t, snd, g, f, p, vs in states:
                        if how == "next":
                            if not snd:
                                continue
                            t = snd[0]
                        elif how == "start":
                            t = 0
                        for rr, rc, dg, df in _choices(sub, reads, g, f):
                            ends = [t + int(_dur(*r[:3]) * tick) for r in rr]
                            if max(ends) > end:
                                continue
                            vv = [[n, list(e)] for n, e in vs]
                            for i, x in zip(sub, ends):
                                slot = vv[staves.index(events[i].staff)]
                                if t in slot[1]:
                                    slot[1].remove(t)
                                else:
                                    slot[0] += 1
                                slot[1].append(x)
                            left = set(snd) if how == "with" else {x for x in snd if x > t}
                            grown.append((c + rc, t, tuple(sorted(left | set(ends))), g + dg, f + df, (p, tuple(sub), t, tuple(rr)),
                                          tuple((n, tuple(sorted(e))) for n, e in vv)))
                    states = grown
                for s in states:
                    nxt.setdefault((s[1], s[2], s[3], s[4], s[6]), []).append(s)
        beam = sorted((s for same in nxt.values() for s in sorted(same, key=lambda s: s[0])[:2]), key=lambda s: s[0])[:KEEP]
        if not beam:
            return []
    return [(s[0], s[5], tick) for s in beam]


def _walk(path):
    """A timing's events, (index, time in ticks, reading), from its path."""
    while path is not None:
        path, sub, t, rr = path
        yield from ((i, t, r) for i, r in zip(sub, rr))


def _dur(base: Fraction, dots: int, tup: Fraction) -> Fraction:
    return base * (2 - Fraction(1, 2 ** dots)) * tup


def _choices(col: list[int], reads: list, ng: int, nf: int) -> list[tuple]:
    """The column's readings, [(readings, cost, guesses, misreadings)]: as printed; one event
    misread (one guess in the bar at most, alone; two misreadings the page shows at most); two
    events misread the page shows, the bar's only."""
    printed = [reads[i][0] for i in col]
    out = [(printed, 0.0, 0, 0)]
    one = [(k, r) for k, i in enumerate(col) for r in reads[i][1:]]
    for k, r in one:
        g, f = (1, 0) if r[4] else (0, 1)
        if ng + g > 1 or (ng + g and nf + f) or nf + f > 2:
            continue
        rr = list(printed)
        rr[k] = r
        out.append((rr, r[3], g, f))
    if ng == nf == 0:
        for (k1, r1), (k2, r2) in itertools.combinations(one, 2):
            if k1 != k2 and not r1[4] and not r2[4]:
                rr = list(printed)
                rr[k1], rr[k2] = r1, r2
                out.append((rr, r1[3] + r2[3], 0, 2))
    return out


def _assemble(events: list[Event], length: Fraction, il: float, found, fixes: bool, loose: bool = False):
    """The bar's events timed and chained into voices: {staff: [voice, ...]}; None where no
    reading holds together, or two misreadings as likely time it unlike (with `loose`, the bar
    as it stands then, _loose). Misreadings are tried with `fixes` only, where the bar does not
    hold together as printed. Sets GUESSED and LOOSELY."""
    GUESSED[0] = LOOSELY[0] = False
    for e in events:   # (a whole rest alone in its staff fills the bar, whatever the time; printed in
        if _bar_rest(e, events, length):   # its middle, counted from its start: with the first note)
            e.base, e.dots = length, 0
            e.x = min((f.x for f in events if f is not e), default=e.x)
    _beside_seconds(events, il)
    printed = [(e.base, e.dots, e.tup, e.group) for e in events]

    def put(readings):
        for e, (b, d, t, g) in zip(events, readings):
            e.base, e.dots, e.tup, e.group = b, d, t, g
    index = {id(e): i for i, e in enumerate(events)}
    cols = [[index[id(e)] for e in c] for c in _columns(events, il)]
    side = _side_by_side([[events[i] for i in c] for c in cols], il)
    apart = {}
    for j, c in enumerate(cols if EXACT_PLACES[0] else []):
        sub = _staves_apart([events[i] for i in c], il)
        if sub:
            apart[j] = [[index[id(e)] for e in s] for s in sub]
    tried = []   # (holds?, (a guess?, voices paused?, misread?), cost, onsets, path, tick, triplets)

    def timed(reads, triplets=None, cost0=0.0):
        for cost, path, tick in _readings(events, cols, length, side, apart, reads, cost0):
            misread = guess = triplets is not None
            for i, t, r in _walk(path):
                e = events[i]
                e.onset, e.base, e.dots, e.tup = Fraction(t, tick), *r[:3]
                misread |= r[5] is not None
                guess |= r[4]
            holds, more, paused, _ = _holds(events, length)
            tried.append((holds, (guess, paused, misread), cost + more, tuple(e.onset for e in events), path, tick, triplets))
        put(printed)

    def as_printed():
        return [[(e.base, e.dots, e.tup, 0.0, False, None)] for e in events]
    timed(as_printed())
    if fixes and not any(c[0] and c[2] == 0 for c in tried):
        born = getattr(found, "exact", False)
        alone = {e.staff for e in events if e.rest is not None and e.rest[4] == WHOLE_REST and sum(f.staff == e.staff for f in events) == 1}
        faint = [g for g in getattr(found, "signs", ()) if g[4] == signs.AUGMENTATION_DOT and g[5] < SURE]
        reads = [r + ([] if born or e.rest is not None and e.staff in alone else _misread(e, events, il, faint))
                 for r, e in zip(as_printed(), events)]
        timed(reads)
        if not any(c[0] and c[2] < 0.8 for c in tried):
            for cost, what, apply in _triplet_readings(events, il, found):
                if apply():
                    timed(as_printed(), triplets=(what, [(e.base, e.dots, e.tup, e.group) for e in events]), cost0=cost)
                put(printed)
    holding = sorted((c for c in tried if c[0]), key=lambda c: (c[1], c[2]))
    if holding and holding[0][1][2] and any(c[1] == holding[0][1] and c[2] - holding[0][2] < CLOSE and c[3] != holding[0][3]
                                            for c in holding[1:]):
        holding = []   # (two misreadings as likely that time the bar unlike: neither)
    if not holding:
        if not loose:
            return None
        LOOSELY[0] = True
        return _loose(events, length, il)
    _, (guess, _, _), _, _, path, tick, triplets = holding[0]
    put(triplets[1] if triplets else printed)
    for i, t, r in _walk(path):
        e = events[i]
        e.onset, e.base, e.dots, e.tup = Fraction(t, tick), *r[:3]
    if triplets and triplets[0].startswith("bar of triplets"):
        # (each beat's notes a triplet of their own, for its marks)
        unit = Fraction(1, 4) if all(e.base <= Fraction(1, 4) for e in events if e.tup != 1) else Fraction(1, 2)
        for e in events:
            if e.tup != 1:
                e.group = 300 + int(e.onset / unit)
    GUESSED[0] = guess
    return _holds(events, length)[3]


def _loose(events: list[Event], length: Fraction, il: float) -> dict[int, list[list[Event]]]:
    """A bar that holds together however it is read, written as it stands (as Audiveris
    writes one): each column starts when the first note still sounding ends (or, none
    ending later, when the last does), each staff's events chained into voices, however
    many and however long. Never None."""
    for e in events:
        if _bar_rest(e, events, length):
            e.base, e.dots = length, 0
            e.x = min((f.x for f in events if f is not e), default=e.x)
    cols = _columns(events, il)
    t, ends = Fraction(0), []
    for col in cols:
        if ends:
            later = [x for x in ends if x > t]
            t = min(later) if later else max(ends)
        for e in col:
            e.onset = t
        ends += [t + e.length for e in col]
    out: dict[int, list[list[Event]]] = {}
    for staff in sorted({e.staff for e in events}):
        voices = _voices([e for e in events if e.staff == staff])
        voices.sort(key=lambda v: (v[0].onset, -len(v)))
        out[staff] = voices
    return out


def _whole_tuplets(voices: list[list[Event]]) -> bool:
    """Whether the bar's tuplets make whole groups: each run of a voice's tuplet notes (one
    after another, no time between) starts and ends where a plain note could (three triplet
    eighths span a quarter, a sextuplet's six sixteenths a beat); or, where the figure passes
    to another voice or staff (a tuplet note of another voice sounding then), holds a whole
    group of its own (a marked triplet, then the first note of the next, which the other hand
    goes on with). A triplet quarter alone, its time a sixth of a whole, is no reading."""
    def plain(t):
        return t.denominator & (t.denominator - 1) == 0
    runs = []
    for i, v in enumerate(voices):
        start = end = None
        for e in sorted(v, key=lambda e: e.onset):
            if start is not None and (e.tup == 1 or e.onset != end):
                runs.append((i, start, end, bounds))
                start = None
            if e.tup != 1:
                if start is None:
                    start, bounds = e.onset, [e.onset]
                end = e.onset + e.length
                bounds.append(end)
        if start is not None:
            runs.append((i, start, end, bounds))
    starts = {}   # (time -> the voices with a tuplet note starting then)
    for i, v in enumerate(voices):
        for e in v:
            if e.tup != 1:
                starts.setdefault(e.onset, set()).add(i)
    ends = [max((e.onset + e.length for e in v), default=0) for v in voices]   # (each voice's last note's end)
    every = [e for v in voices for e in v]

    def handed(j, a):
        # (voice j's last note ends at a, its beam, if any, going on no further: the figure
        # handed over for good, not a note of another staff put in its beam's run)
        last = max(voices[j], key=lambda e: e.onset)
        return ends[j] == a and not any(f is not last and f.beams & last.beams and f.x > last.x for f in every)
    for i, a, b, bounds in runs:
        if plain(a) and plain(b):
            continue
        if sum(1 for t in bounds if plain(t)) >= 2 and not any(
                not plain(t) and not any(j != i and c <= t <= d for j, c, d, _ in runs) for t in (a, b)):
            continue
        # (or on another voice's tuplets: starting with one of its tuplet notes, a quarter of a
        # triplet on the head of its second eighth, or where another voice's last note ends,
        # the figure handed over for good, bass to treble; ending where another's run starts,
        # passed on, or the voice's last note ending in another's run, which goes on. Not a
        # voice silent a while after it, then going on: a plain quarter on the beat made a
        # triplet's; nor one starting in another's gap: a sixteenth after a dotted eighth over
        # triplet eighths made a triplet's eighth)
        if (plain(a) or starts.get(a, set()) - {i} or any(j != i and d == a and handed(j, a) for j, c, d, _ in runs)) \
                and (plain(b) or any(j != i and c == b for j, c, d, _ in runs)
                     or b == ends[i] and any(j != i and c < b < d for j, c, d, _ in runs)):
            continue
        return False
    return True


def _chained(groups: list[list[Event]], events: list[Event]) -> list[list[Event]]:
    """Runs across the staves with the rest of their value that leads into each (on one of its
    staves, ending where the run starts), chained end to start: one voice, a figure the hands
    pass between them beat after beat (a rest, then the arpeggio up from the bass, each beat)."""
    rests = [e for e in events if not e.heads and e.rest is not None]
    taken, out = set(), []
    for g in sorted(groups, key=lambda g: g[0].onset):
        staves = {e.staff for e in g}
        if any(len({e.staff for e in g if e.onset == f.onset}) > 1 for f in g):
            out.append(list(g))   # (a chord on two staves at a time under one beam: no figure passed between the hands)
            continue
        before = [r for r in rests if id(r) not in taken and r.staff in staves and r.x < g[0].x
                  and r.onset + r.length == g[0].onset and r.base == g[0].base and r.tup == g[0].tup]
        if before:
            r = max(before, key=lambda r: r.x)
            taken.add(id(r))
            g = [r] + g
        if out and out[-1][-1].onset + out[-1][-1].length == g[0].onset and not any(
                len({e.staff for e in out[-1] if e.onset == f.onset}) > 1 for f in out[-1]):
            out[-1] = out[-1] + g
        else:
            out.append(list(g))
    return out


def _cross_groups(events: list[Event], length: Fraction) -> list[list[Event]]:
    """Beam groups with notes on two staves or more that follow one another in time, each
    its notes in order: one voice across the staves."""
    beamed = [e for e in events if e.beams]
    groups, seen = [], set()
    for e in beamed:
        if id(e) in seen:
            continue
        group, todo = [], [e]
        seen.add(id(e))
        while todo:
            f = todo.pop()
            group.append(f)
            for g in beamed:
                if id(g) not in seen and g.beams & f.beams:
                    seen.add(id(g))
                    todo.append(g)
        if len({f.staff for f in group}) < 2:
            continue
        group.sort(key=lambda f: (f.onset, f.staff))
        times = sorted({f.onset for f in group})
        lengths = {t: {f.length for f in group if f.onset == t} for t in times}
        if any(len(v) > 1 for v in lengths.values()):
            continue   # (notes starting together of two lengths: not one voice)
        if all(b == a + next(iter(lengths[a])) for a, b in zip(times, times[1:])):
            groups.append(group)
    return groups


def _covered(spans: list, length: Fraction) -> bool:
    """Spans that run end to start from the bar's start to its end."""
    t, todo = Fraction(0), sorted(spans)
    reach = {Fraction(0)}
    for a, b in todo:
        if a in reach:
            reach.add(b)
    return length in reach


def _crossing(out: dict, length: Fraction) -> set | None:
    """The staves of a line through the bar that passes from staff to staff: voices of two
    staves or more, each starting where the one before ends on the other staff, from the
    bar's start to its end (none filling it alone). None if there is none."""
    vs = [(v[0].onset, v[-1].onset + v[-1].length, s) for s, voices in out.items() for v in voices]
    def walk(t, used, last):   # (each step on another staff than the step before)
        if t == length:
            return used
        for a, b, s in vs:
            if a == t and b > t and s != last and (a, b) != (0, length):
                got = walk(b, used | {s}, s)
                if got is not None and len(got) > 1:
                    return got
        return None
    return walk(Fraction(0), frozenset(), None)


def _voices(events: list[Event], pauses: bool = False, sounding: list = ()) -> list[list[Event]]:
    """One staff's timed events chained into voices, each starting where one before it ends
    (from the bar's start; or later: printed as a second voice once the first has room for
    it). Notes a beam joins are one voice's: at each time a note that goes on under the
    beam of a voice's last note is placed first, so another voice's note there cannot take
    its place (a quarter, stem up, over beamed eighths). With `pauses`, a note no voice
    ends for goes on a voice of its stem's way that ended before it, the time between
    unprinted, where another voice of the staff sounds all through it (a second voice that
    drops out while the first goes on: a pianist's middle voice)."""
    voices: list[list[Event]] = []
    for t in sorted({e.onset for e in events}):
        now = sorted((e for e in events if e.onset == t), key=lambda e: e.x)
        ends = [v[-1] for v in voices if v[-1].onset + v[-1].length == t]
        now.sort(key=lambda e: not any(e.beams & f.beams for f in ends))
        for e in now:
            open_ = [v for v in voices if v[-1].onset + v[-1].length == e.onset]
            if open_:
                min(open_, key=lambda v: _apart(v[-1], e)).append(e)
                continue
            if pauses and e.up is not None:
                def covered(v, a, b):   # (another voice sounding from a to b, no gap in it)
                    for w in [*voices, *sounding]:
                        if w is v:
                            continue
                        t_ = a
                        for f in w:
                            if f.onset <= t_ < f.onset + f.length:
                                t_ = f.onset + f.length
                        if t_ >= b:
                            return True
                    return False
                waited = [v for v in voices if v[-1].onset + v[-1].length < e.onset and v[-1].up == e.up
                          and covered(v, v[-1].onset + v[-1].length, e.onset)]
                if waited:
                    max(waited, key=lambda v: v[-1].onset + v[-1].length).append(e)
                    continue
            voices.append([e])
    return voices


def _apart(a: Event, b: Event) -> float:
    """How unlike two events are as neighbours in one voice: steps apart, more if their
    stems point different ways."""
    ya = (a.heads[0][1] + a.heads[0][3]) / 2 if a.heads else (a.rest[1] + a.rest[3]) / 2
    yb = (b.heads[0][1] + b.heads[0][3]) / 2 if b.heads else (b.rest[1] + b.rest[3]) / 2
    il = max((a.heads or [a.rest])[0][3] - (a.heads or [a.rest])[0][1], 1)   # (a head's height: about a space)
    if a.beams & b.beams:
        return -1.0   # (under one beam: one voice)
    return abs(ya - yb) / (il / 2) + (3 if a.up != b.up and None not in (a.up, b.up) else 0)


def _beamed_threes(events: list[Event], il: float, together: bool = False) -> list[Event]:
    """Triplets printed without their 3 (the first marked and the rest "simile", or none
    marked where the whole piece runs in them): each run of eighths (or sixteenths), rests
    among them, whose count is a multiple of three, cut into threes from its start, made
    triplets, where no beam joins two of the threes (a beam the mask breaks within a three
    is no matter) and each three has two notes. Only tried where the bar does not hold
    together as printed. With `together` (a born-digital page, its beams exact), each three's
    notes must also share a beam: a bar one note too long is no triplet. Returns the notes
    changed (none: nothing to try)."""
    out, n = [], [0]

    def cut(row, across=False):
        i = 0
        while i < len(row):
            base = row[i].base
            if base not in (Fraction(1, 8), Fraction(1, 16)) or row[i].tup != 1 or row[i].dots:
                i += 1
                continue
            run, j = [row[i]], i + 1
            while j < len(row):
                f = row[j]
                if across and abs(f.x - run[-1].x) < 0.5 * il:
                    pass   # (the other hand's note in the same column)
                elif f.base == base and f.tup == 1 and not f.dots:
                    run.append(f)
                elif abs(f.x - run[-1].x) >= 0.5 * il:
                    break   # (another voice's note on the same head is passed over)
                j += 1
            i = j
            if len(run) % 3 and len(run) > 3:
                # (the threes and then a plain beat: an eighth and a rest after them, no beam
                # joining it to the threes)
                k = len(run) - len(run) % 3
                if not frozenset().union(*(e.beams for e in run[k:])) & frozenset().union(*(e.beams for e in run[:k])):
                    run = run[:k]
            if len(run) % 3:
                continue
            threes = [run[a:a + 3] for a in range(0, len(run), 3)]
            beams = [frozenset().union(*(e.beams for e in t)) for t in threes]
            if any(beams[a] & beams[a + 1] for a in range(len(beams) - 1)) or any(
                    sum(1 for e in t if e.heads) < 2 for t in threes):
                continue
            if together and not all(all(a.beams & b.beams for a, b in zip(h, h[1:]))
                                    for h in ([e for e in t if e.heads] for t in threes)):
                continue
            if together and any(e.beams & beams[a] for a, t in enumerate(threes) for e in row if all(e is not f for f in t)):
                continue   # (and a beam of their own: three of six eighths under one beam are no triplet)
            for t in threes:
                n[0] += 1
                for e in t:
                    e.tup, e.group = Fraction(2, 3), 100 + n[0]
                out.extend(t)

    for k in sorted({e.staff for e in events}):
        cut(sorted((e for e in events if e.staff == k), key=lambda e: e.x))
    # (threes running from one staff into the other, a beam joining the two: the eighths
    # left over in both, as one run)
    left = [e for e in events if e.tup == 1 and e.base in (Fraction(1, 8), Fraction(1, 16)) and not e.dots]
    staves_of = {}
    for e in left:
        for b in e.beams:
            staves_of.setdefault(b, set()).add(e.staff)
    if any(len(v) > 1 for v in staves_of.values()):
        cut(sorted((e for e in events if e.tup == 1), key=lambda e: e.x), across=True)
    return out


def _beside_seconds(events: list[Event], il: float):
    """Two voices of a staff a step apart, stems apart: the one stemmed down is printed a head
    to the right, its head against the other's; it starts with it (Tchaikovsky's D and G under
    an E a sixteenth of the left hand on). Its place taken as the other's."""
    for e in events:
        if not e.heads or e.up is not False:
            continue   # (the voice stemmed down is the one set aside, never the one up)
        for f in events:
            if f is e or not f.heads or f.staff != e.staff or f.up is not True or not f.x < e.x:
                continue
            if any(abs(((h[1] + h[3]) - (g[1] + g[3])) / 2) <= 0.75 * il and abs(h[0] - g[2]) <= 0.35 * il
                   and h[0] > (g[0] + g[2]) / 2 for h in e.heads for g in f.heads):
                e.x = f.x
                break


def _bar_rest(e, events, length) -> bool:
    """A whole rest that is a bar's rest: alone in its staff, or (a bar shorter than a whole
    note) one voice's, beside another's notes: Tchaikovsky's left hand resting under a 2/4 bar."""
    if e.rest is None or e.rest[4] != WHOLE_REST:
        return False
    return sum(f.staff == e.staff for f in events) == 1 or length < 1


def _clef_changes(m: ET.Element) -> set[tuple[int, str]]:
    """The clefs a bar changes to after its first note: (staff number, sign)."""
    out, noted = set(), False
    for el in m:
        if el.tag == "note":
            noted = True
        elif el.tag == "attributes" and noted:
            out |= {(int(c.get("number", "1")), c.findtext("sign")) for c in el.findall("clef")}
    return out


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


def _pitches(events: list[Event], system: System, clefs: dict, key: int, staff_no: dict, glyphs: list, il: float,
             st=None, found=None, seen=None, trust=True):
    """Each chord's notes: (step, alter, octave, printed accidental or None), top to bottom."""
    accs = [g for g in glyphs if g[4] in signs.ALTERS and g[5] >= SURE]
    if st is not None and st is system.stacks[0] and key:
        # the line's first bar: its key signature is no accidental of a note
        kind = signs.FLAT if key < 0 else signs.SHARP
        drop = set()
        for k in {e.staff for e in events}:
            # (after this staff's own clef, starting close to it)
            clef_end = max([g[2] for g in glyphs if g[4] in signs.CLEFS and st.left <= g[0] < st.right
                            and signs._staff_of(system, (g[1] + g[3]) / 2, 1) == k], default=st.left)
            row = sorted((a for a in accs if a[4] == kind and a[0] >= clef_end - 0.3 * il and st.left <= a[0] < st.right
                          and signs._staff_of(system, signs._pitch_y(a, il), 6) == k), key=lambda a: a[0])
            run = row[:1] if row and row[0][0] - clef_end < 3 * il else []
            if not run and row[1:abs(key)] and OWN:
                # (a score of our own: the key's signs before the staff's first head, wherever they stand)
                first = min((h[0] for e in events if e.staff == k for h in e.heads), default=st.right)
                run = [a for a in row if a[2] <= first][:1]
            if not run and row[1:abs(key)]:
                _no("key signature not where the clef ends")
                return None   # (the key's accidentals not where the clef ends: they could be read as the notes')
            for a in row[1:abs(key)]:
                if a[0] - run[-1][2] < 1.5 * il:
                    run.append(a)
            drop |= {id(a) for a in run}
        accs = [a for a in accs if id(a) not in drop]
    carry: dict[tuple, int] = {}
    for e in sorted((e for e in events if e.heads), key=lambda e: e.x):
        top, bottom = system.staves[e.staff]
        sp = (bottom - top) / 4     # (this staff's own spacing: a page's staves differ a little)
        clef = e.clef or clefs.get(staff_no[e.staff])
        middle = signs._middle(clef) if clef else None
        if middle is None:
            return False
        e.notes = []
        for h in e.heads:
            yc = (h[1] + h[3]) / 2
            # where the head is measured by the staff lines there (a photo's staves curve)
            # and, beyond the staff, by the ledger lines counted, the detector's place holds
            ltop, lsp, measured = _local_staff(found, (h[0] + h[2]) / 2, top, bottom, il) if found is not None else (top, sp, False)
            diatonic = middle + 4 - round((yc - ltop) / (lsp / 2))
            if measured and abs(middle - diatonic) >= 6:
                pos = _ledger_pos(found, h, ltop, lsp, il, middle - diatonic > 0)
                if pos is not None and abs(pos - (middle - diatonic)) > 1:
                    pos = None   # (the lines counted disagree with the place by more than a step)
                if pos is None:
                    measured = False
                else:
                    diatonic = middle - pos
            theirs = seen((h[0] + h[2]) / 2, yc) if seen else None
            ledger = abs(theirs[1]) > 5 if theirs else False
            if SPLIT is not None and theirs and theirs[0] == e.staff and abs(middle - theirs[1] - diatonic) == 1:
                SPLIT.append((st.measure, e.onset, diatonic, middle - theirs[1], key, ledger))
            if not measured and theirs and theirs[0] == e.staff and abs(middle - theirs[1] - diatonic) == 1 and (trust or not ledger):
                # (where the reader made up a dot, from a ledger line's end beside a head,
                # it counted that ledger line out: its place for a note on ledger lines is not taken)
                # (a step apart: the reader fits heads to the staff and ledger lines; the
                # detector's box is pulled by ink beside the head, a ledger line in a photo)
                diatonic = middle - theirs[1]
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


def read_bar(book: Book, system: System, st, pi: int, part: ET.Element, length: Fraction, trust: bool = True,
             only: int | None = None, fixes: bool = True):
    """The part's bar under stack st read from the detector: [(staff number, voices)], or
    None where it cannot be read so that it holds together. `only`: that one of the
    system's staves alone. Without `fixes`, only as printed: no misreading supposed."""
    found = _found(book, system.sheet - 1)
    if found is None or not found.masks:
        return None
    il = system.interline
    glyphs = [g for g in found.signs if g[5] >= SURE]
    ks = [k for k, (p, _) in enumerate(system.staff_parts) if p == pi and (only is None or k == only)]
    il = _part_spacing(system, ks, il)
    if not ks:
        return None
    GUESSED[0] = LOOSELY[0] = False
    GRACES.clear()
    read = _read_signs(book, system, st, pi, part, length, trust, found, glyphs, ks, il, fixes)
    if not fixes:
        return read
    if (read is None or GUESSED[0]) and not getattr(found, "exact", False):
        # (a head the detector was not sure of may be the one missing, a black head half under
        # another voice's whole note: what the page half shows before a guess)
        faint = [g for g in found.signs if FAINT <= g[5] < SURE and g[4] in HEAD_LENGTH and st.left <= (g[0] + g[2]) / 2 < st.right
                 and not any(signs.HEADS[0] <= h[4] <= signs.HEADS[1] and abs(h[0] + h[2] - g[0] - g[2]) < 1.2 * il
                             and abs(h[1] + h[3] - g[1] - g[3]) < 0.6 * il for h in glyphs)
                 and _on_staff(found, system, g, il)]
        if 0 < len(faint) <= 3:
            was = read, GUESSED[0], list(GRACES)
            again = _read_signs(book, system, st, pi, part, length, trust, found, glyphs + faint, ks, il)
            if again is not None and (read is None or not GUESSED[0]):
                read = again
            else:
                read, GUESSED[0], GRACES[:] = was
    if read is None and OWN:
        read = _read_signs(book, system, st, pi, part, length, trust, found, glyphs, ks, il, False, loose=True)
    return read


def _on_staff(found, system: System, g, il: float) -> bool:
    """A head on a staff, or past it with ledger lines seen on the way (a letter of the words has none)."""
    yc = (g[1] + g[3]) / 2
    for top, bottom in system.staves:
        top, sp, _ = _local_staff(found, (g[0] + g[2]) / 2, top, bottom, il)
        if top - 0.8 * sp <= yc <= top + 4.8 * sp:
            return True
        below = yc > top
        gap = yc - top - 4 * sp if below else top - yc
        pos = _ledger_pos(found, g, top, sp, il, below) if gap < 5 * sp else None
        if pos is not None and abs(abs(pos) - 4 - 2 * gap / sp) < 1:
            return True
    return False


def _head_between(glyphs: list, hs: list, x: float, free: float, il: float) -> bool:
    """A head of another note on the stem's line between its heads and its free end: two stems
    one above the other (a low staff's half under the next staff's beamed note), not one."""
    ys = [(h[1] + h[3]) / 2 for h in hs]
    lo, hi = (free + 0.5 * il, min(ys) - 0.5 * il) if free < min(ys) else (max(ys) + 0.5 * il, free - 0.5 * il)
    return any(signs.HEADS[0] <= g[4] <= signs.HEADS[1] and lo < (g[1] + g[3]) / 2 < hi
               and min(abs(g[0] - x), abs(g[2] - x)) < 0.5 * il for g in glyphs)


def _beam_groups(events: list[Event]) -> list[list[Event]]:
    """Notes joined by beams, on any staff: each group in x order."""
    beamed = [e for e in events if e.beams]
    out, seen = [], set()
    for e in beamed:
        if id(e) in seen:
            continue
        group, todo = [], [e]
        seen.add(id(e))
        while todo:
            f = todo.pop()
            group.append(f)
            for g in beamed:
                if id(g) not in seen and g.beams & f.beams:
                    seen.add(id(g))
                    todo.append(g)
        out.append(sorted(group, key=lambda f: f.x))
    return out


def _tuplets_by_beam(events: list[Event], glyphs: list, st, system: System, ks: list[int], il: float):
    """A tuplet's 3 (or 5, 6...) over a beamed group is that group's, on whichever staves its
    notes stand (a 3 over a beam that crosses from one hand's staff to the other's): each
    staff alone took the run of its own notes nearest the 3, which may be the wrong one.
    Where a group of plain notes that the number divides evenly stands centred under (or over)
    the number, it takes it, and what the number had taken is let go."""
    top, bottom = system.staves[ks[0]][0] - 6 * il, system.staves[ks[-1]][1] + 6 * il
    def nearest(y):
        return min(range(len(system.staves)), key=lambda k: max(system.staves[k][0] - y, y - system.staves[k][1], 0))
    # (a number nearest another part's staff is that part's: a voice's staff over the piano's)
    marks = [g for g in glyphs if (g[4] == TRIPLET or OWN and g[4] in TUPLET_NORMAL)
             and st.left <= (g[0] + g[2]) / 2 <= st.right and top <= (g[1] + g[3]) / 2 <= bottom
             and nearest((g[1] + g[3]) / 2) in ks]
    if not marks:
        return
    groups = _beam_groups(events)
    rests = sorted((e for e in events if not e.heads and e.rest is not None), key=lambda e: e.x)

    def with_rests(grp):
        # (a tuplet may start or end on a rest by its beamed notes, the rest under its number too)
        before = [r for r in rests if r.staff == grp[0].staff and 0 < grp[0].x - r.x < 3 * il]
        after = [r for r in rests if r.staff == grp[-1].staff and 0 < r.x - grp[-1].x < 3 * il]
        out = [grp]
        if before:
            out.append([before[-1]] + grp)
        if after:
            out.append(grp + [after[0]])
        if before and after:
            out.append([before[-1]] + grp + [after[0]])
        return out
    for n, g in enumerate(marks):
        gx, gy = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        count = 3 if g[4] == TRIPLET else g[4] - 0xE880
        ratio = Fraction(2, 3) if g[4] == TRIPLET else Fraction(TUPLET_NORMAL[g[4]], count)
        fits = []
        for grp in [v for grp in groups for v in with_rests(grp)]:
            if len(grp) < 2 or any(e.dots for e in grp):
                continue
            total = sum(e.base for e in grp)
            mid = (grp[0].x + grp[-1].x) / 2
            ys = [y for e in grp for h in e.heads for y in (h[1], h[3])]
            if not ys or total / count not in TYPES or abs(mid - gx) > 1.5 * il or any(e.tup != 1 and getattr(e, "mark", None) is None for e in grp):
                continue
            if not min(ys) - 5 * il <= gy <= max(ys) + 5 * il:
                continue
            fits.append((abs(mid - gx), grp))
        if not fits:
            continue
        grp = min(fits, key=lambda f: f[0])[1]
        if all(e.tup == ratio for e in grp) and len({e.group for e in grp}) == 1:
            continue
        for e in events:   # (what the number took on each staff, let go)
            if getattr(e, "mark", None) == tuple(g[:4]):
                e.tup, e.group, e.mark = Fraction(1), 0, None
        for e in grp:
            e.tup, e.group, e.mark = ratio, 200 + n, tuple(g[:4])
    for n, g in enumerate(marks):
        # (a number left with no notes, those it would have had taken first by another the
        # beams have since put right: the run of one staff's notes centred by it, as before)
        if any(getattr(e, "mark", None) == tuple(g[:4]) for e in events):
            continue
        gx, gy = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        count = 3 if g[4] == TRIPLET else g[4] - 0xE880
        ratio = Fraction(2, 3) if g[4] == TRIPLET else Fraction(TUPLET_NORMAL[g[4]], count)
        k = min(ks, key=lambda k: max(system.staves[k][0] - gy, gy - system.staves[k][1], 0))
        side = sorted((e for e in events if e.staff == k), key=lambda e: e.x)
        best = None
        for a in range(len(side)):
            for b in range(a + 1, min(a + max(6, count + 1), len(side))):
                run = side[a:b + 1]
                mid = (run[0].x + run[-1].x) / 2
                if any(e.tup != 1 for e in run) or sum(e.length for e in run) / count not in TYPES or abs(mid - gx) > 1.5 * il:
                    continue
                beamed = all(run[i].beams & run[i + 1].beams for i in range(len(run) - 1))
                key_ = (not beamed, abs(mid - gx), len(run))
                if best is None or key_ < best[0]:
                    best = (key_, run)
        if best is not None:
            for e in best[1]:
                e.tup, e.group, e.mark = ratio, 300 + n, tuple(g[:4])


def _read_signs(book: Book, system: System, st, pi: int, part: ET.Element, length: Fraction, trust: bool, found, glyphs: list,
                ks: list[int], il: float, fixes: bool = True, loose: bool = False):
    staff_no = {k: system.staff_parts[k][1] for k in ks}
    SMALL.clear()
    EXACT_PLACES[0] = hasattr(found, "exact") or getattr(found, "printed", False)   # (a PDF's own signs: pdfread.found)
    seen, staff_at = _reader_heads(book, system, st)
    allev, empty = [], []
    for k in ks:
        events = _events(system, st, k, found, glyphs, il, staff_at, _elsewhere(book, system))
        if not events and events is not None and len(ks) > 1 and not any(
                (hd.part, hd.staff, hd.measure) == (pi, staff_no[k], st.measure) for hd in book.heads):
            # (nothing printed on it, where the line has crossed to the other hand's staff)
            x = (st.left + st.right) / 2
            top = system.staves[k][0]
            events = [Event(k, x, [], (x - il / 2, top + il, x + il / 2, top + 1.5 * il, WHOLE_REST, 1.0), length)]
            empty.append(k)
        if not events:
            return None if events is None else _no("nothing seen on a staff")   # (or a bar rest not seen)
        allev += events
    if len(empty) == len(ks):
        return _no("every staff empty")
    if not getattr(found, "printed", False):
        # (a scan: a hollow head on a stem whose beam joins it to other stems is the beam's
        # note, as Audiveris reads one: a black head read hollow, or a half sharing the beam's
        # first head; a beam no other stem has is a slur or hairpin by the stem's end)
        for e in allev:
            if e.hollow_beams and e.hollow_ids and any(f is not e and f.beams & e.hollow_ids for f in allev):
                e.heads = [(*h[:4], BLACK, *h[5:]) for h in e.heads]
                e.base, e.beams, e.hollow_beams = HEAD_LENGTH[BLACK] / 2 ** e.hollow_beams, e.hollow_ids, 0
    _tuplets_by_beam(allev, glyphs, st, system, ks, il)
    # (a tuplet's 3 printed over one staff is for every note its beam joins: the other
    # hand's notes under the beam, the two hands taking turns)
    for e in [e for e in allev if e.tup != 1 and e.beams]:
        for f in allev:
            if f.tup == 1 and f.staff != e.staff and f.beams & e.beams:
                f.tup, f.group = e.tup, e.group
    timed = _assemble(allev, length, il, found, fixes, loose)
    if timed is None:
        return _no("does not add up")
    out = [(staff_no[k], timed[k]) for k in ks]
    clefs, key, _ = _clefs_keys(part, st.measure)
    changed = {(staff_no[e.staff], e.clef[0]) for e in allev if e.clef}
    if changed and not OWN and not changed <= _clef_changes(part.findall("measure")[st.measure]):
        return _no("a clef change the score lacks")   # (the bars after would read in the old clef)
    graces = [e for e in SMALL if e.staff in ks]
    if not _pitches(allev + graces, system, clefs, key, staff_no, glyphs, il, st, found, seen, trust):
        return _no("no clef")
    GRACES[:] = [(staff_no[e.staff], e.x, e.notes) for e in graces]
    return out


def _reader_heads(book: Book, system: System, st):
    """Lookups of the heads the reader saw in the bar: seen(x, y) gives (staff, staff
    position) of the one at (x, y), staff_at(x, y) its staff; None where it saw none."""
    il = system.interline
    index = {sp: k for k, sp in enumerate(system.staff_parts)}
    theirs = [((h.box[0] + h.box[2] / 2), (h.box[1] + h.box[3] / 2), index.get((h.part, h.staff)), h.pitch)
              for h in book.heads if h.sheet == system.sheet and h.measure == st.measure]

    def seen(x, y):
        near = [(abs(hx - x) + abs(hy - y), k, pitch) for hx, hy, k, pitch in theirs if k is not None
                and abs(hx - x) < 0.6 * il and abs(hy - y) < 0.6 * il]
        return min(near)[1:] if near else None

    def staff_at(x, y):
        got = seen(x, y)
        return got[0] if got else None

    return seen, staff_at


# Bar lengths tried for a page that prints no time signature, in whole notes: 3/8, 2/4,
# 5/8, 3/4 (and 6/8), 4/4, 9/8, 5/4, 6/4 (and 12/8)
LENGTHS = tuple(Fraction(n, 8) for n in (3, 4, 5, 6, 8, 9, 10, 12))


def bar_fits(book: Book, parts: int) -> tuple[dict[Fraction, int], int]:
    """For a page that prints no time signature: how many of the bars the detector can read
    each bar length (whole notes) fits exactly, one voice from the bar's start to its end (a
    second dot taken off where it does not fit with it); and how many bars were tried."""
    fits: dict[Fraction, int] = {}
    tried = 0
    for system in book.systems:
        found = _found(book, system.sheet - 1)
        if found is None or not found.masks:
            continue
        il = system.interline
        glyphs = [g for g in found.signs if g[5] >= SURE]
        for st in system.stacks:
            _, staff_at = _reader_heads(book, system, st)
            for pi in range(parts):
                ks = [k for k, (p, _) in enumerate(system.staff_parts) if p == pi]
                allev = []
                for k in ks:
                    events = _events(system, st, k, found, glyphs, _part_spacing(system, ks, il), staff_at, _elsewhere(book, system))
                    if not events:
                        allev = []
                        break
                    allev += events
                if not allev or all(e.rest is not None for e in allev):
                    continue   # (a bar of rests fits any length)
                tried += 1
                plain = False
                for length in LENGTHS:
                    trial = [copy.copy(e) for e in allev]
                    ok = _assemble(trial, length, il, None, False) is not None
                    if not ok and any(e.dots == 2 for e in trial):
                        for e in trial:
                            e.dots = 1 if e.dots == 2 else e.dots
                        ok = _assemble(trial, length, il, None, False) is not None
                    if ok:
                        fits[length] = fits.get(length, 0) + 1
                        plain = True
                if not plain:   # (a bar no length fits as printed: its threes made triplets)
                    for length in LENGTHS:
                        trial = [copy.copy(e) for e in allev]
                        if _beamed_threes(trial, il) and _assemble(trial, length, il, None, False) is not None:
                            fits[length] = fits.get(length, 0) + 1
    return fits, tried


def _part_spacing(system: System, ks: list[int], il: float) -> float:
    """The spacing a part's staves are read by: the line's (its top staff's), unless the
    part's own staves are printed a size apart from it (a solo part's smaller staff over its
    piano accompaniment: each read at its own size)."""
    if not ks:
        return il
    own = float(np.median([(system.staves[k][1] - system.staves[k][0]) / 4 for k in ks]))
    return own if abs(own - il) > 0.15 * il else il


def _local_staff(found, x: float, top: float, bottom: float, il: float) -> tuple[float, float, bool]:
    """The staff's top line and spacing where it is at x (a photo's staves curve and tilt):
    the five lines of the detector's staff-line mask in a column two spaces wide. The
    straight staff where they are not found (and False)."""
    mask = found.masks.get("staffLine")
    if mask is None:
        return top, (bottom - top) / 4, False
    c = found.cell
    x0, x1 = max(int((x - il) * c), 0), min(int((x + il) * c) + 1, mask.shape[1])
    y0, y1 = max(int((top - il) * c), 0), min(int((bottom + il) * c) + 1, mask.shape[0])
    if x1 <= x0 or y1 - y0 < 8:
        return top, (bottom - top) / 4, False
    prof = mask[y0:y1, x0:x1].mean(axis=1)
    rows = [i for i in range(1, len(prof) - 1) if prof[i] >= 0.3 and prof[i] >= prof[i - 1] and prof[i] > prof[i + 1]]
    lines = []
    for i in rows:   # (one row a line: the strongest of a run)
        if lines and i - lines[-1] < 0.5 * il * c:
            if prof[i] > prof[lines[-1]]:
                lines[-1] = i
            continue
        lines.append(i)
    if len(lines) != 5:
        return top, (bottom - top) / 4, False
    gaps = np.diff(lines)
    if gaps.std() > 0.25 * gaps.mean():
        return top, (bottom - top) / 4, False
    return (y0 + lines[0] + 0.5) / c, (lines[-1] - lines[0]) / c / 4, True


def _ledger_pos(found, h, top: float, sp: float, il: float, below: bool):
    """A head beyond the staff placed by the ledger lines between it and the staff (the
    detector's ledger-line mask in the head's column): on the last of them when it runs
    through the head's middle, else in the space past it. None where none is seen."""
    mask = found.masks.get("ledgerLine")
    if mask is None:
        return None
    c = found.cell
    yc, hh = (h[1] + h[3]) / 2, h[3] - h[1]
    edge = top + 4 * sp if below else top
    lo, hi = (edge + 0.5 * sp, yc + 0.3 * hh) if below else (yc - 0.3 * hh, edge - 0.5 * sp)
    x0, x1 = max(int(h[0] * c), 0), min(int(h[2] * c) + 1, mask.shape[1])
    y0, y1 = max(int(lo * c), 0), min(int(hi * c) + 1, mask.shape[0])
    if x1 <= x0 or y1 <= y0 + 1:
        return None
    prof = mask[y0:y1, x0:x1].mean(axis=1)
    lines = []
    for i in range(len(prof)):
        if prof[i] < 0.3:
            continue
        if lines and i - lines[-1][-1] < 0.5 * sp * c:   # (one line seen broken: one line)
            lines[-1].append(i)
        else:
            lines.append([i])
    if not lines:
        return None
    # (two lines with specks between them, seen as one)
    lines = [x for g in lines for x in ([g[:1], g[-1:]] if 0.7 * sp * c < g[-1] - g[0] < 1.4 * sp * c else [g])]
    ys = [(y0 + (g[0] + g[-1]) / 2 + 0.5) / c for g in lines]
    last = ys[-1] if below else ys[0]
    k = len(ys)
    if abs(last - yc) > 0.7 * sp:
        # a space or more past the last line seen: on one its own ink hides all but a trace of
        trace = [(y0 + i + 0.5) / c for i in range(len(prof)) if prof[i] >= 0.1]
        trace = [y for y in trace if abs(y - yc) < 0.25 * sp and abs(y - last) > 0.7 * sp]
        if trace:
            last, k = min(trace, key=lambda y: abs(y - yc)), k + 1
    on = abs(last - yc) < 0.25 * hh
    n = 4 + 2 * k + (0 if on else 1)
    return n if below else -n


def _midi(step: str, alter: int, octave: int) -> int:
    return 12 * (octave + 1) + [0, 2, 4, 5, 7, 9, 11][signs.STEPS.index(step)] + alter


def _as_read(m: ET.Element, div: int, staff: int | None = None) -> set:
    """The bar's notes as (onset, midi) pairs, chords and voices pooled (rests left out);
    `staff`: that staff's only."""
    out = set()
    for _, t, el in signs._walk_measure(m, div):
        p = el.find("pitch")
        if p is not None and el.find("grace") is None and (staff is None or el.findtext("staff", "1") == str(staff)):
            out.add((t, _midi(p.findtext("step"), int(float(p.findtext("alter") or 0)), int(p.findtext("octave")))))
    return out


def _as_read_list(m: ET.Element, div: int) -> list:
    """As _as_read, each note counted (a unison in two voices twice)."""
    out = []
    for _, t, el in signs._walk_measure(m, div):
        p = el.find("pitch")
        if p is not None and el.find("grace") is None:
            out.append((t, _midi(p.findtext("step"), int(float(p.findtext("alter") or 0)), int(p.findtext("octave")))))
    return out


def _ours(read) -> set:
    return {(e.onset, _midi(s, a, o)) for _, voices in read for g in voices for e in g if e.heads for s, a, o, _ in e.notes}


NOTE_ORDER = signs.NOTE_ORDER


def _write(m: ET.Element, read, div: int, st, length: Fraction, keep: set = frozenset()):
    """Put the reading in the bar in place of the reader's notes; what was on the reader's
    notes at the same place (lyrics, slurs, ties, articulations) goes over. `keep`: staves
    whose notes stay as the reader had them."""
    kept = _kept_runs(m, div, keep) if keep else []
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

    # (a reading of our own has no places: its notes known by their time in the bar instead)
    at_time: dict = {}

    def old_when(staff_no, onset):
        return at_time.get((str(staff_no), onset), [])

    # (other elements keep their time in the bar: those at its start first, the rest
    # (directions) before the first voice's note at or after their time)
    keep_before, keep_after, later, t = [], [], [], Fraction(0)
    start = t
    for el in list(m):
        m.remove(el)
        if el.tag == "note":
            if el.find("grace") is None:
                if el.find("chord") is None:
                    start = t   # (a chord's other notes at its first's time)
                at_time.setdefault((el.findtext("staff", "1"), start), []).append(el)
            if el.find("chord") is None and el.find("grace") is None:
                t += Fraction(int(el.findtext("duration") or 0), 4 * div)
        elif el.tag == "backup":
            t -= Fraction(int(el.findtext("duration") or 0), 4 * div)
        elif el.tag == "forward":
            t += Fraction(int(el.findtext("duration") or 0), 4 * div)
        elif el.tag == "barline" and el.get("location") == "right":
            keep_after.append(el)
        elif t > 0 and el.tag in ("direction", "attributes"):
            later.append((t, el))   # (a clef changing in the bar stays where it was, not at its start)
        else:
            keep_before.append(el)
    later.sort(key=lambda p: p[0])
    for el in keep_before:
        m.append(el)
    # (a note the reading puts at another time than the reader did: the k-th of its pitch on
    # its staff is the reader's k-th, where both have as many; its tie and marks go over)
    old_times, new_times = {}, {}
    for (sn, t_), els in at_time.items():
        for o in els:
            if o.find("pitch") is not None:
                old_times.setdefault((sn, o.findtext("pitch/step"), o.findtext("pitch/octave")), set()).add(t_)
    for sn, vs in read:
        for g in vs:
            for e in g:
                for nt_ in (e.notes if e.heads else []):
                    new_times.setdefault((str(sn), nt_[0], str(nt_[2])), set()).add(e.onset)

    def old_by_rank(staff_no, note, onset):
        k = (str(staff_no), note[0], str(note[2]))
        a, b = sorted(old_times.get(k, ())), sorted(new_times.get(k, ()))
        if len(a) != len(b) or onset not in b:
            return None
        t_ = a[b.index(onset)]
        got = [o for o in old_when(staff_no, t_) if o.findtext("pitch/step") == note[0] and o.findtext("pitch/octave") == str(note[2])]
        return next((o for o in got if o.find("tie") is not None), got[0] if got else None)

    first_voice, cursor = True, Fraction(0)
    from edit import _beam_group
    for staff_no, voices in read:
        for v, g in enumerate(voices):
            if not first_voice and cursor:
                b = ET.SubElement(m, "backup")
                ET.SubElement(b, "duration").text = str(int(cursor * 4 * div))
            first_voice = False
            if g[0].onset:
                f = ET.SubElement(m, "forward")
                ET.SubElement(f, "duration").text = str(int(g[0].onset * 4 * div))
                ET.SubElement(f, "voice").text = str(1 + v + 4 * (staff_no - 1))
                ET.SubElement(f, "staff").text = str(staff_no)
            cursor = g[-1].onset + g[-1].length
            voice = str(1 + v + 4 * (staff_no - 1))
            firsts, groups = {}, []
            for j, e in enumerate(g):   # notes a beam joins: one after another, sharing a stroke
                if e.beams and e.base <= Fraction(1, 8):
                    if j and groups and groups[-1][-1] is g[j - 1] and e.beams & g[j - 1].beams:
                        groups[-1].append(e)
                    else:
                        groups.append([e])
            pos = g[0].onset
            for e in g:
                while later and v == 0 and first_voice_of_bar(staff_no, read) and later[0][0] <= e.onset:
                    m.append(later.pop(0)[1])
                if e.onset > pos:   # (a voice's notes with others' time between: a beam crossing staves)
                    f = ET.SubElement(m, "forward")
                    ET.SubElement(f, "duration").text = str(int((e.onset - pos) * 4 * div))
                    ET.SubElement(f, "voice").text = voice
                    ET.SubElement(f, "staff").text = str(staff_no)
                pos = e.onset + e.length
                dur = e.length * 4 * div
                if dur.denominator != 1:
                    raise ValueError("length not in divisions")
                head = e.heads[0][0] if e.heads else e.rest[0]
                dx = default_x(head)
                ref = old_at(staff_no, dx) if dx is not None else None
                by_time = dx is None and not any(o.get("default-x") for o in old)
                if by_time:
                    ref = next((o for o in old_when(staff_no, e.onset) if o.find("chord") is None), None)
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
                    if e.tup != 1:
                        tm = ET.SubElement(n, "time-modification")
                        ET.SubElement(tm, "actual-notes").text = str(e.tup.denominator)
                        ET.SubElement(tm, "normal-notes").text = str(e.tup.numerator)
                    if e.up is not None and note is not None:
                        ET.SubElement(n, "stem").text = "up" if e.up else "down"
                    ET.SubElement(n, "staff").text = str(staff_no)
                    if ref is not None and i == 0:
                        for tag in ("lyric",):
                            for el in ref.findall(tag):
                                n.append(copy.deepcopy(el))
                    same = None
                    if ref is not None and note is not None:
                        same = next((o for o in (old_when(staff_no, e.onset) if by_time else old)
                                     if o.findtext("staff", "1") == str(staff_no) and o.get("default-x") == ref.get("default-x")
                                     and o.findtext("pitch/step") == note[0] and o.findtext("pitch/octave") == str(note[2])), None)
                    if same is None and note is not None and by_time:
                        same = old_by_rank(staff_no, note, e.onset)
                    if note is not None and (ref is not None or same is not None):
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
                    if e.tup != 1 and i == 0:
                        same_group = [f for f in g if f.group == e.group]
                        edge = "start" if e is same_group[0] else "stop" if e is same_group[-1] else None
                        if edge:
                            nt = n.find("notations")
                            if nt is None:
                                nt = ET.SubElement(n, "notations")
                            ET.SubElement(nt, "tuplet", type=edge)
                    n[:] = sorted(n, key=lambda el: NOTE_ORDER.index(el.tag) if el.tag in NOTE_ORDER else len(NOTE_ORDER))
                    if i == 0:
                        firsts[id(e)] = n
            for grp in groups:
                _beam_group(m, [firsts[id(e)] for e in grp])
            if v == 0 and first_voice_of_bar(staff_no, read):
                for _, el in later:   # (past the voice's last note)
                    m.append(el)
                later = []
    if kept:   # (the other hand's notes as they were, each run from its own start)
        taken = {n.findtext("voice") for n in m.iter("note")}
        fresh = (str(v) for v in range(1, 99) if str(v) not in taken)
        renamed = {}
        for start, els, end in kept:
            if cursor:
                b = ET.SubElement(m, "backup")
                ET.SubElement(b, "duration").text = str(int(cursor * 4 * div))
            if start:
                f = ET.SubElement(m, "forward")
                ET.SubElement(f, "duration").text = str(int(start * 4 * div))
            for el in els:
                v = el.find("voice")
                if v is not None and v.text in taken:
                    v.text = renamed.setdefault(v.text, next(fresh))
                m.append(el)
            cursor = end
    for el in keep_after:
        m.append(el)


def _finer(score: ET.Element, k: int):
    """Every division of the score cut into k (all lengths times k)."""
    for el in score.iter():
        if el.tag in ("divisions", "duration") and el.text and el.text.strip().lstrip("-").isdigit():
            el.text = str(int(el.text) * k)


def first_voice_of_bar(staff_no: int, read) -> bool:
    return staff_no == read[0][0]


def _hands_alone(score: ET.Element, book: Book, system: System, st, pi: int, part: ET.Element, meter: Fraction,
                 trust: bool) -> bool:
    """A piano bar that cannot be read as a whole, each hand read alone: one hand the detector
    reads (its voices filling the bar by themselves) goes in, the other kept as the reader had
    it. One unreadable hand (a grace note, a clef change, a faint stem) cost the bar both."""
    ks = [k for k, (p, _) in enumerate(system.staff_parts) if p == pi]
    if len(ks) < 2:
        return False
    m = part.findall("measure")[st.measure]
    _, _, div = _clefs_keys(part, st.measure)
    if any(len(staff) > 1 for _, _, _, staff in _kept_runs(m, div, None)):
        return False   # (a voice crossing from one hand's staff to the other's)
    wrote = False
    for k in ks:
        try:
            read = read_bar(book, system, st, pi, part, meter, trust, only=k)
        except Exception:
            read = None
        if read is None:
            continue
        clefs, key, div = _clefs_keys(part, st.measure)
        _octave_lines(read, part, st.measure, div)
        _tied_over(read, part.findall("measure"), st.measure, div)
        staff_no = read[0][0]
        if _ours(read) == _as_read(m, div, staff_no):
            continue
        if any((e.length * 4 * div).denominator != 1 for _, vs in read for g in vs for e in g):
            if any((e.length * 12 * div).denominator != 1 for _, vs in read for g in vs for e in g):
                continue
            _finer(score, 3)
            clefs, key, div = _clefs_keys(part, st.measure)
        others = {system.staff_parts[j][1] for j in ks if j != k}
        _write(m, read, div, st, meter, keep=others)
        wrote = True
    return wrote


def _kept_runs(m: ET.Element, div: int, staves: set | None) -> list[tuple]:
    """The bar's runs of notes (from one backup to the next) on the given staves, as they
    stand: (start, elements, end); staves None: every run, with the staves its notes are on."""
    def dur(el):
        return Fraction(int(el.findtext("duration") or 0), 4 * div)
    runs, cur, t = [], None, Fraction(0)
    for el in m:
        if el.tag == "backup":
            if cur is not None:
                cur[2] = t
                runs.append(cur)
            cur = None
            t -= dur(el)
        elif el.tag in ("note", "forward"):
            if cur is None:
                cur = [t, [], t, set()]
            cur[1].append(el)
            if el.tag == "note":
                cur[3].add(el.findtext("staff", "1"))
            if el.tag == "forward" or (el.find("chord") is None and el.find("grace") is None):
                t += dur(el)
    if cur is not None:
        cur[2] = t
        runs.append(cur)
    if staves is None:
        return runs
    return [(a, els, b) for a, els, b, staff in runs if staff and staff <= {str(n) for n in staves}]


def solve(score: ET.Element, book: Book, doubt: set[tuple[int, int]],
          distrust: set[tuple[int, int]] = frozenset(), plain: set[tuple[int, int]] = frozenset()) -> tuple[set, set]:
    """Read again from the detector the bars in doubt ((part, measure), as the reader
    numbered them) where the reading holds together and differs from the reader's.
    Returns the bars put in place, and the bars it read the same as the reader (two
    readings agreeing: about nine in ten right). In bars in `distrust` (the reader made up
    a sign there, from the ink of one it misread) the reader's note positions are not used.
    Bars in `plain` (read only because every bar is: nothing in them was in doubt) are read
    only as printed: there a misreading supposed was right in none of 5 bars, against 38
    of 55 read as printed. Nor is one hand read alone there."""
    if not doubt or not book.pages:
        return set(), set()
    parts = score.findall("part")
    done, same = set(), set()
    book.partly = set()
    book.exact_read = set()   # (bars read from a born-digital page's own signs, no guess in them)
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
                if m.get("mp-short"):
                    # (a bar printed short by a repeat sign or an ending, as fixup found it: its
                    # own length, the pickup's other part, not the meter's)
                    meter = Fraction(m.get("mp-short"))
                try:
                    read = read_bar(book, system, st, pi, part, meter, (pi, st.measure) not in distrust,
                                    fixes=(pi, st.measure) not in plain)
                except Exception:
                    read = None
                if read is not None:
                    _octave_lines(read, part, st.measure, div)
                    _tied_over(read, ms, st.measure, div)
                if read is not None and _ours(read) == _as_read(m, div):
                    same.add((pi, st.measure))
                if read is not None and not GUESSED[0] and getattr(_found(book, system.sheet - 1), "exact", False):
                    book.exact_read.add((pi, st.measure))
                if read is None and (pi, st.measure) not in plain and _hands_alone(
                        score, book, system, st, pi, part, meter, (pi, st.measure) not in distrust):
                    book.partly.add((pi, st.measure))   # (one hand read again: the other still the reader's, flagged)
                if read is None or _ours(read) == _as_read(m, div):
                    continue
                if any((e.length * 4 * div).denominator != 1 for _, vs in read for g in vs for e in g):
                    if any((e.length * 12 * div).denominator != 1 for _, vs in read for g in vs for e in g):
                        continue
                    _finer(score, 3)       # (thirds of the score's divisions: a triplet)
                    clefs, key, div = _clefs_keys(part, st.measure)
                guessed = GUESSED[0]
                _write(m, read, div, st, meter)
                if not guessed:   # (a guessed reading goes in, its bar still flagged)
                    done.add((pi, st.measure))
    return done, same


def _tied_over(read: list, ms: list, i: int, div: int):
    """A note held over the barline keeps its accidental, printed only in the bar before (read
    from the bar alone a tied G natural came back as the key's G sharp): where the reader tied
    it to the same note there, as it was."""
    if i == 0:
        return
    def pitch(el):
        p = el.find("pitch")
        return p is not None and (int(el.findtext("staff") or 1), p.findtext("step"), int(p.findtext("octave")))
    def ties(el, way):
        return any(x.get("type") == way for x in el.findall("tie"))
    before = {pitch(el): int(float(el.findtext("pitch/alter") or 0)) for el in ms[i - 1].findall("note") if pitch(el) and ties(el, "start")}
    held = {pitch(el) for _, t, el in signs._walk_measure(ms[i], div) if t == 0 and pitch(el) in before and ties(el, "stop")}
    for staff_no, voices in read:
        for e in (e for g in voices for e in g if e.onset == 0 and getattr(e, "notes", None)):
            e.notes = [(step, before[staff_no, step, octave] if printed is None and (staff_no, step, octave) in held else alter, octave, printed)
                       for step, alter, octave, printed in e.notes]


def _octave_lines(read: list, part: ET.Element, mi: int, div: int):
    """The notes read under an octave line (8va, 15ma: the score's octave-shift marks, put
    there by octaves.apply) moved to where they sound, as the reader's notes are: read from
    the staff alone they stood an octave off, and a bar re-read took them back."""
    shift: dict[int, int] = {}       # staff -> octaves, at the bar's start
    changes: list[tuple] = []        # (time in the bar, staff, octaves)
    for i, meas in enumerate(part.findall("measure")[:mi + 1]):
        t = Fraction(0)
        for el in meas:
            if el.tag == "direction":
                o = el.find(".//octave-shift")
                if o is not None:
                    size = int(o.get("size") or 8)
                    n = {"down": 1, "up": -1}.get(o.get("type"), 0) * (2 if size == 15 else 1)
                    staff = int(el.findtext("staff") or 1)
                    if i < mi:
                        shift[staff] = n
                    else:
                        changes.append((t, staff, n))
            elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
                t += Fraction(int(el.findtext("duration") or 0), 4 * div) if i == mi else 0
            elif el.tag in ("backup", "forward") and i == mi:
                d = Fraction(int(el.findtext("duration") or 0), 4 * div)
                t += -d if el.tag == "backup" else d
    if not any(shift.values()) and not changes:
        return
    for staff_no, voices in read:
        for g in voices:
            for e in g:
                n = shift.get(staff_no, 0)
                for t, staff, k in changes:
                    if staff == staff_no and t <= e.onset:
                        n = k
                if n and getattr(e, "notes", None):   # (a rest has none)
                    e.notes = [(step, alter, octave + n, printed) for step, alter, octave, printed in e.notes]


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
