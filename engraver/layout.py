"""Engraving: lay a score out on pages and draw it.

The page is built in staff spaces (SP points each). Bars are spaced by the time between
notes (longer notes get more room, logarithmically), widened where accidentals, lyrics
or chord symbols need it, then stretched to fill each line. Lines break where the source
broke them (so the result lines up with the original page), or as they fill otherwise.
"""
import html
import math
from dataclasses import dataclass, field
from fractions import Fraction

from . import glyphs as G
from .model import Event, Measure, Part, Score, STEPS
from .pdf import Page, text_width, write

SP = 5.0                      # points per staff space: a staff is 20 pt tall
PAGE_W, PAGE_H = 612.0, 792.0  # US Letter
MARGIN = 42.0
TEXT_FONT, LYRIC_SIZE, CHORD_SIZE = "Times-Roman", 10.5, 12.0
RED = (204, 0, 0)
SQUEEZE = 0.85                # the most a line's springs are squeezed (more crowds notes: the reader loses them)
START = 1.9                   # bar start to the first notehead's centre, staff spaces

# Key signature positions: steps above the staff's bottom line, treble clef.
SHARP_POS = [8, 5, 9, 6, 3, 7, 4]
MIN_STAFF_GAP = 6.0          # spaces at least from one line of music's last staff to the next one's first
KEY_STEP = {True: 1.15, False: 1.05}   # sharps / flats in a key signature, spaces apart (clear of each other)
CHANGE_CLEF = 0.95           # a clef changing within a line, against the line's first (smaller ones
                             # often go unread by the music reader)
CLEF_ROOM = 3.0 * CHANGE_CLEF + 0.4   # spaces it takes
FLAG_ROOM = 0.8              # spaces kept after a flagged note beyond its time's spring
FLAT_POS = [4, 7, 3, 6, 2, 5, 1]
SHARP_ORDER, FLAT_ORDER = "FCGDAEB", "BEADGCF"


def _color(c: str | None):
    if not c or not c.startswith("#") or len(c) < 7:
        return None
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


@dataclass
class Clef:
    sign: str = "G"
    line: int = 2
    octave: int = 0

    def bottom(self) -> int:
        """Diatonic step number of the staff's bottom line."""
        ref = {"G": 4 * 7 + 4, "F": 3 * 7 + 3, "C": 4 * 7 + 0}.get(self.sign, 4 * 7 + 4)  # G4, F3, C4
        return ref + 7 * self.octave - 2 * (self.line - 1)

    def key_offset(self) -> int:
        """Shift of key-signature positions from the treble clef's."""
        if self.sign == "F":
            return -2
        if self.sign == "C":
            return -1 - 2 * (self.line - 3) if self.line != 4 else -3
        return 0


@dataclass
class StaffRef:
    part: int
    number: int                     # staff number within the part (1-based)


@dataclass
class Column:
    onset: Fraction
    x: float = 0.0                  # position within the bar (staff spaces), then on the page (points)
    space: float = 0.0              # springy room after it (staff spaces)
    fixed_before: float = 0.0       # room it needs before its noteheads (accidentals, grace notes)
    fixed_after: float = 0.0        # extra room after (dots, second-interval heads)


@dataclass
class BarLayout:
    index: int
    columns: list[Column]
    prefix: float = 0.0             # clef/key/time changes at its start
    width: float = 0.0              # natural width, staff spaces
    springs: float = 0.0
    x: float = 0.0                  # on the page, points
    w: float = 0.0
    col_at: dict = field(default_factory=dict)
    repeat_at: float | None = None   # a start-repeat sign here (staff spaces from the bar's start)


@dataclass
class System:
    bars: list[int]
    staves: list[int] = field(default_factory=list)     # visible staff indices (into Layout.staves)
    y: dict = field(default_factory=dict)              # staff index -> top line y (points)
    top: float = 0.0
    bottom: float = 0.0
    page: int = 0
    x0: float = 0.0
    x1: float = 0.0
    header: float = 0.0
    courtesy: float = 0.0


@dataclass
class Engraving:
    pdf: bytes
    bars: list[tuple[int, float, float, float, float]]   # per bar: page, x, y, w, h (points, y down)
    pages: int
    page_size: tuple[float, float] = (PAGE_W, PAGE_H)
    missing: dict[int, int] = field(default_factory=dict)  # bar index -> notes not drawn
    # every notehead and rest drawn: page, x, y, w, h (points), part, bar, <note> index in the
    # bar, the pitch drawn (step, alter, octave; None for a rest) and staff, for the editor to pick
    notes: list[tuple] = field(default_factory=list)


def _space(d: Fraction) -> float:
    """Room after a column, staff spaces, for the time `d` (quarters) to the next one:
    a quarter gets 3.2, each halving or doubling of the time about 0.85 less or more."""
    q = float(d)
    if q <= 0:
        return 1.2
    return max(1.7, 3.2 + 0.85 * math.log2(q))


def _figures_width(time) -> float:
    """Width of a time signature's wider number, staff spaces."""
    return max(sum(G.DIGITS[c].width for c in str(n) if c in G.DIGITS) for n in time)


def _time_room(time) -> float:
    return 3.0 + max(0.0, _figures_width(time) - 1.8)


class Engraver:
    def __init__(self, score: Score, hide_empty: bool = False):
        self.score = score
        self.hide_empty = hide_empty
        self.staves = [StaffRef(pi, s) for pi, p in enumerate(score.parts) for s in range(1, p.staves + 1)]
        self.nbars = max((len(p.measures) for p in score.parts), default=0)
        self.pages: list[Page] = []
        self.page_w, self.page_h, self.margin = PAGE_W, PAGE_H, MARGIN
        if score.page:   # the source's page, in staff spaces: same proportions as the original
            w, h, m = score.page
            if 80 <= w <= 200 and 80 <= h <= 260:
                self.page_w, self.page_h, self.margin = w * SP, h * SP, max(m * SP, 30.0)
        self._state()

    # ---------------------------------------------------------- per-bar state (clef, key, time)
    def _state(self):
        """Clef per staff, key and time per bar, as they stand at each bar's start."""
        self.clef_at: list[dict[int, Clef]] = []
        self.key_at: list[int] = []
        self.time_at: list[tuple[int, int] | None] = []
        clefs = {i: Clef() for i in range(len(self.staves))}
        for i, s in enumerate(self.staves):  # default: bass clef for a piano's lower staff
            if s.number == 2:
                clefs[i] = Clef("F", 4)
        key, time = 0, None
        for b in range(self.nbars):
            for i, s in enumerate(self.staves):
                m = self._measure(s.part, b)
                if m and s.number in m.clefs:
                    _, sign, line, octv = m.clefs[s.number]
                    clefs[i] = Clef(sign, line, octv)
            m0 = self._measure(0, b)
            for p in range(len(self.score.parts)):
                m = self._measure(p, b)
                if m and m.key is not None:
                    key = m.key
                    break
            if m0 and m0.time:
                time = m0.time
            self.clef_at.append(dict(clefs))
            self.key_at.append(key)
            self.time_at.append(time)
            # clef changes inside the bar carry on into the next
            for i, s in enumerate(self.staves):
                m = self._measure(s.part, b)
                if m:
                    for t, staff, sign, line, octv in m.mid_clefs:
                        if staff == s.number:
                            clefs[i] = Clef(sign, line, octv)

    def _measure(self, part: int, b: int) -> Measure | None:
        ms = self.score.parts[part].measures
        return ms[b] if b < len(ms) else None

    def _events(self, b: int, staff_index: int | None = None):
        for si, s in enumerate(self.staves):
            if staff_index is not None and si != staff_index:
                continue
            m = self._measure(s.part, b)
            if m:
                for e in m.events:
                    if e.staff == s.number:
                        yield si, e

    # ---------------------------------------------------------- horizontal spacing
    def _bar_layout(self, b: int) -> BarLayout:
        onsets: dict[Fraction, Column] = {}
        length = max((self._measure(p, b).length for p in range(len(self.score.parts)) if self._measure(p, b)), default=Fraction(0))
        for si, e in self._events(b):
            col = onsets.setdefault(e.onset, Column(e.onset))
            if e.grace:
                col.fixed_before = max(col.fixed_before, 1.0 + 0.9 * self._graces_before(b, si, e))
                continue
            if any(self._shows_accidental(b, si, e, n) for n in e.notes):
                col.fixed_before = max(col.fixed_before, 1.25 * min(3, len([n for n in e.notes if n.accidental or True])) if len(e.notes) > 1 else 1.3)
            flag = not e.rest and not e.beams and self._flags(e.type)
            if flag:
                # a flag reaches about a space right of its stem: room so it clears the next note
                col.fixed_after = max(col.fixed_after, FLAG_ROOM)
            if e.dots:
                # (a flag may stand in the way: the dot goes past it)
                col.fixed_after = max(col.fixed_after, 0.45 + 0.5 * e.dots + (0.9 if flag else 0))
            if self._has_second(e):
                col.fixed_after = max(col.fixed_after, 1.0)
        if not onsets:
            onsets[Fraction(0)] = Column(Fraction(0))
        cols = sorted(onsets.values(), key=lambda c: c.onset)
        for i, c in enumerate(cols):
            nxt = cols[i + 1].onset if i + 1 < len(cols) else max(length, c.onset + Fraction(1, 4))
            c.space = _space(nxt - c.onset)
        # A whole-bar rest alone: a fixed comfortable width.
        if len(cols) == 1 and all(e.rest for _, e in self._events(b)):
            cols[0].space = 6.0
        bl = BarLayout(b, cols)
        bl.prefix = self._prefix_width(b)
        if any((m := self._measure(p, b)) and (m.repeat_start or m.left_bar == "heavy-light") for p in range(len(self.score.parts))):
            bl.repeat_at = bl.prefix + (0.4 if bl.prefix else 0.0)
            bl.prefix = bl.repeat_at + 2.0
        self._text_room(b, bl)
        x = START + bl.prefix
        for c in cols:
            x += c.fixed_before
            c.x = x
            x += c.space + c.fixed_after
        bl.width = x + 0.4
        bl.springs = sum(c.space for c in cols)
        bl.col_at = {c.onset: c for c in cols}
        return bl

    def _graces_before(self, b, si, e) -> int:
        return sum(1 for s2, e2 in self._events(b, si) if e2.grace and e2.onset == e.onset and e2.voice == e.voice)

    def _has_second(self, e: Event) -> bool:
        ds = sorted(n.pitch.diatonic for n in e.notes)
        return any(b - a == 1 for a, b in zip(ds, ds[1:]))

    def _text_room(self, b: int, bl: BarLayout):
        """Widen springs so lyrics and chord symbols don't collide."""
        cols = bl.columns
        idx = {c.onset: i for i, c in enumerate(cols)}

        def need(i: int, j: int, gap: float):
            # columns i < j must be at least `gap` apart (staff spaces), even on a line
            # squeezed as far as it goes (springs at SQUEEZE)
            have = SQUEEZE * sum(cols[k].space for k in range(i, j)) + sum(cols[k].fixed_after for k in range(i, j)) + \
                sum(cols[k].fixed_before for k in range(i + 1, j + 1))
            if have < gap:
                cols[j - 1].fixed_after += gap - have

        for si, s in enumerate(self.staves):
            lines: dict[str, list[tuple[int, float, str]]] = {}
            for _, e in self._events(b, si):
                if e.grace:
                    continue
                for ly in e.lyrics:
                    if ly.text:
                        lines.setdefault(ly.number, []).append((idx[e.onset], text_width(ly.text, TEXT_FONT, LYRIC_SIZE) / SP, ly.syllabic))
            for items in lines.values():
                items.sort()
                for (i, w1, syl), (j, w2, _) in zip(items, items[1:]):
                    if j > i:
                        need(i, j, w1 / 2 + w2 / 2 + (1.6 if syl in ("begin", "middle") else 0.7))
            m = self._measure(s.part, b)
            if m and s.number == 1:
                hs = sorted((idx.get(h.onset, self._nearest(cols, h.onset)), self._chord_width(h.text)) for h in m.harmonies)
                for (i, w1), (j, w2) in zip(hs, hs[1:]):
                    if j > i:
                        need(i, j, w1 + 1.0)
                if hs:  # the last chord symbol must fit before the bar's end
                    i, w = hs[-1]
                    have = SQUEEZE * sum(cols[k].space for k in range(i, len(cols))) + sum(cols[k].fixed_after for k in range(i, len(cols)))
                    if have < w + 0.5:
                        cols[-1].fixed_after += w + 0.5 - have

    @staticmethod
    def _nearest(cols, onset):
        return min(range(len(cols)), key=lambda i: abs(cols[i].onset - onset))

    def _chord_width(self, text: str) -> float:
        return text_width(text.replace("♯", "#").replace("♭", "b"), TEXT_FONT, CHORD_SIZE) / SP

    def _prefix_width(self, b: int) -> float:
        """Clef, key and time changes at the start of bar b (not the first bar of a line;
        that is the line's header)."""
        if b == 0:
            return 0.0
        w = 0.0
        if any(self.clef_at[b][i] != self.clef_at[b - 1][i] for i in range(len(self.staves))):
            w += CLEF_ROOM
        if self.key_at[b] != self.key_at[b - 1]:
            w += self._key_width(self.key_at[b], self.key_at[b - 1]) + 0.2
        if self.time_at[b] != self.time_at[b - 1] and self._measure(0, b) and self._measure(0, b).time:
            w += 2.8
        return w

    @staticmethod
    def _cancelled(old: int, new: int) -> int:
        if new == 0 or (old > 0) != (new > 0):
            return abs(old)
        return max(0, abs(old) - abs(new)) if abs(new) < abs(old) else 0

    def _key_change(self, b: int) -> int | None:
        """The key before bar b, if the key changes at b."""
        return self.key_at[b - 1] if b > 0 and self.key_at[b] != self.key_at[b - 1] else None

    def _time_shown(self, b: int, first: bool) -> bool:
        return bool(self.time_at[b]) and (first or (b > 0 and self.time_at[b] != self.time_at[b - 1]))

    def _key_width(self, key: int, old: int | None) -> float:
        cancels = self._cancelled(old, key) if old is not None else 0
        if not key and not cancels:
            return 0.4
        return KEY_STEP[key > 0] * abs(key) + 0.95 * cancels + (0.4 if cancels else 0) + 0.8

    def _header_width(self, b: int, first: bool) -> float:
        w = 1.0 + 3.2 + self._key_width(self.key_at[b], None)   # (no cancelling: the line before showed it)
        if self._time_shown(b, first):
            w += _time_room(self.time_at[b])
        return w

    def _courtesy_width(self, nb: int) -> float:
        """Room at the end of a line for the next line's new key or time signature."""
        w = 0.0
        if self._key_change(nb) is not None:
            w += self._key_width(self.key_at[nb], self._key_change(nb)) + 0.6
        if self._time_shown(nb, False):
            w += _time_room(self.time_at[nb])
        return w

    # ---------------------------------------------------------- accidentals
    def _key_alter(self, key: int, step: str) -> int:
        if key > 0 and step in SHARP_ORDER[:key]:
            return 1
        if key < 0 and step in FLAT_ORDER[:-key]:
            return -1
        return 0

    def _accidentals(self, b: int, si: int) -> dict[int, set[int]]:
        """For each event (by id) the indexes of its notes that show an accidental."""
        key = self.key_at[b]
        state: dict[tuple[str, int], int] = {}
        shown: dict[int, set[int]] = {}
        evs = sorted((e for _, e in self._events(b, si)), key=lambda e: (e.onset, not e.grace))
        for e in evs:
            for k, n in enumerate(e.notes):
                p = n.pitch
                cur = state.get((p.step, p.octave), self._key_alter(key, p.step))
                if (p.alter != cur and not (n.tie_stop and k is not None and False)) or n.accidental:
                    shown.setdefault(id(e), set()).add(k)
                state[(p.step, p.octave)] = p.alter
        return shown

    def _shows_accidental(self, b, si, e, n) -> bool:
        cache = self._acc_cache.setdefault((b, si), None) if hasattr(self, "_acc_cache") else None
        if not hasattr(self, "_acc_cache"):
            self._acc_cache = {}
        if (b, si) not in self._acc_cache or self._acc_cache[(b, si)] is None:
            self._acc_cache[(b, si)] = self._accidentals(b, si)
        k = e.notes.index(n)
        return k in self._acc_cache[(b, si)].get(id(e), set())

    # ---------------------------------------------------------- lines and pages
    def layout(self) -> Engraving:
        self.bar_layouts = [self._bar_layout(b) for b in range(self.nbars)]
        width = self.page_w - 2 * self.margin
        names = [p.name for p in self.score.parts if p.name]
        indent0 = (max(text_width(n, TEXT_FONT, 10) for n in names) / SP + 3.1) if names else 0.0
        systems = [System(bars) for bars in self._breaks(width / SP, indent0)]
        self._justify(systems, indent0)
        self._vertical(systems)
        self._paginate(systems)
        self.systems = systems
        for s in systems:
            self._draw_system(s)
        self._draw_ties_and_slurs(systems)
        bars = []
        for b in range(self.nbars):
            s = next(s for s in systems if b in s.bars)
            bl = self.bar_layouts[b]
            top = s.y[s.staves[0]]
            bottom = s.y[s.staves[-1]] + 4 * SP
            bars.append((s.page, bl.x, top, bl.w, bottom - top))
        title = html.unescape(self.score.title)
        missing = {}
        for b in range(self.nbars):
            n = sum(len(e.notes) for _, e in self._events(b) if e.print_object)
            if self.drawn.get(b, 0) < n:
                missing[b] = n - self.drawn.get(b, 0)
        return Engraving(write(self.pages, title), bars, len(self.pages), (self.page_w, self.page_h), missing,
                         getattr(self, "_note_boxes", []))

    def _pick_box(self, s: System, si: int, b: int, index: int, g: G.Glyph, x: float, y: float, scale: float, pitch):
        """Note where a head or rest was drawn (glyph g at x, y), for the editor."""
        if index < 0:
            return
        k = SP * scale
        xs = [px for poly in g.polys for px, _ in poly] + [c for e in g.ellipses for c in (e[0] - max(e[2], e[3]), e[0] + max(e[2], e[3]))]
        ys = [py for poly in g.polys for _, py in poly] + [c for e in g.ellipses for c in (e[1] - max(e[2], e[3]), e[1] + max(e[2], e[3]))]
        if not xs:
            return
        x0, x1, y0, y1 = x + min(xs) * k, x + max(xs) * k, y + min(ys) * k, y + max(ys) * k
        self.__dict__.setdefault("_note_boxes", []).append(
            (s.page, x0, y0, x1 - x0, y1 - y0, self.staves[si].part, b, index,
             (pitch.step, pitch.alter, pitch.octave) if pitch is not None else None, self.staves[si].number))

    def _fits(self, bars: list[int], avail: float) -> bool:
        """Do these bars fit on a line, squeezed by at most a fifth of their springs?"""
        natural = sum(self.bar_layouts[b].width for b in bars)
        springs = sum(self.bar_layouts[b].springs for b in bars)
        return natural - (1 - SQUEEZE) * springs * 0.7 <= avail

    def _breaks(self, width: float, indent0: float) -> list[list[int]]:
        """Bars of each line. Where the source marks its line breaks, the lines follow them
        (so the result lines up with the original page), a line too full for the page
        being split evenly; otherwise lines fill up as they go."""
        avail = lambda first_line, b: width - (indent0 if first_line else 0) - self._header_width(b, first_line)
        marks = [b for b in range(1, self.nbars) if (m := self._measure(0, b)) and (m.new_system or m.new_page)]
        lines: list[list[int]] = []
        if marks:
            for a, z in zip([0] + marks, marks + [self.nbars]):
                seg = list(range(a, z))
                k = 1
                while True:
                    parts = [seg[round(i * len(seg) / k):round((i + 1) * len(seg) / k)] for i in range(k)]
                    if k >= len(seg) or all(self._fits(pt, avail(not lines and i == 0, pt[0])) for i, pt in enumerate(parts)):
                        break
                    k += 1
                lines += [pt for pt in parts if pt]
            return lines
        cur: list[int] = []
        for b in range(self.nbars):
            if cur and not self._fits(cur + [b], avail(not lines, cur[0])):
                lines.append(cur)
                cur = []
            cur.append(b)
        if cur:
            lines.append(cur)
        return lines

    def _justify(self, systems: list[System], indent0: float):
        width = self.page_w - 2 * self.margin
        for n, s in enumerate(systems):
            indent = indent0 * SP if n == 0 else 0.0
            s.x0 = self.margin + indent
            s.x1 = self.margin + width
            s.header = self._header_width(s.bars[0], n == 0) * SP
            natural = sum(self.bar_layouts[b].width for b in s.bars) * SP
            springs = sum(self.bar_layouts[b].springs for b in s.bars) * SP
            s.courtesy = self._courtesy_width(systems[n + 1].bars[0]) * SP if n + 1 < len(systems) else 0.0
            room = s.x1 - s.x0 - s.header - s.courtesy
            last = n == len(systems) - 1
            if last and natural < 0.65 * room:
                stretch = 1.0 + min(0.35, (room - natural) / max(springs, 1))
                s.x1 = s.x0 + s.header + natural + (stretch - 1) * springs
            else:
                stretch = max(SQUEEZE, 1.0 + (room - natural) / max(springs, 1))
            x = s.x0 + s.header
            for b in s.bars:
                bl = self.bar_layouts[b]
                bl.x = x
                cx = x + START * SP + bl.prefix * SP
                for c in bl.columns:
                    cx += c.fixed_before * SP
                    c.x = cx
                    cx += c.space * SP * stretch + c.fixed_after * SP
                bl.w = cx + 0.4 * SP - x
                x += bl.w
            s.x1 = x + s.courtesy

    def _staff_visible(self, s: System, si: int) -> bool:
        """With hide_empty, a part is left out of a line where it only rests."""
        if not self.hide_empty:
            return True
        part = self.staves[si].part
        return any(not e.rest for b in s.bars for k, st in enumerate(self.staves) if st.part == part
                   for _, e in self._events(b, k))

    def _vertical(self, systems: list[System]):
        """Staff positions inside each line of music, from what sticks out above and below."""
        for s in systems:
            s.staves = [i for i in range(len(self.staves)) if self._staff_visible(s, i)] or \
                [i for i, st in enumerate(self.staves) if st.part == 0]
            y = 0.0
            prev = None
            for si in s.staves:
                above, below = self._extent(s, si)
                if prev is None:
                    y = above
                else:
                    same_part = self.staves[prev].part == self.staves[si].part
                    y += max(self._clearance(s, prev, si) + 0.8 * SP, (9.5 if same_part else 10.0) * SP)
                s.y[si] = y
                prev, prev_below = si, below
            s.top = -self._extent(s, s.staves[0])[0]
            s.bottom = s.y[s.staves[-1]] + 4 * SP + prev_below

    def _clearance(self, s: System, upper: int, lower: int) -> float:
        """How far below the upper staff's top line the lower staff's must be so that,
        column by column, nothing of the one runs into the other."""
        a, b = self._metrics(s, upper), self._metrics(s, lower)
        need = b["floor_up"] * -1 + a["floor_down"]
        for k in set(a["sky_down"]) | set(b["sky_up"]):
            need = max(need, max(a["sky_down"].get(k, 4 * SP), a["floor_down"]) - min(b["sky_up"].get(k, 0.0), b["floor_up"]))
        return need

    def _metrics(self, s: System, si: int) -> dict:
        """Where things go around a staff in a line, as y offsets from its top line (down
        is positive): the highest and lowest ink of the notes (stems included), the
        baselines of chord symbols, of text above, of lyrics and of dynamics below."""
        key = (id(s), si)
        if key in self._metric_cache:
            return self._metric_cache[key]
        st = self.staves[si]
        top_ink, bottom_ink = 0.0, 4 * SP
        lyric_numbers: set[str] = set()
        chords = above_text = below_text = False
        sky_up: dict[int, float] = {}       # per staff-space column of the page: highest ink of notes
        sky_down: dict[int, float] = {}     # and lowest
        spans = {"chord": [], "above": [], "below": []}   # where text is along the line (x0, x1)
        wedge_from: dict = {}
        for b in s.bars:
            voices = self._voices(b, si)
            multi = len(voices) > 1
            evs = [e for _, e in self._events(b, si)]
            # stem directions as _draw_staff_bar sets them (two voices, the higher up; one
            # voice, by its notes, a beamed group as one), and each stem's far end: a beam
            # runs at the level of its group's farthest stem end
            dirs: dict[int, bool] = {}
            ends: dict[int, float] = {}
            for e in evs:
                if not e.rest and e.notes:
                    pos = [self._pos(b, si, e, n) for n in e.notes]
                    dirs[id(e)] = (voices.index(e.voice) % 2 == 0) if multi and e.voice in voices else self._natural_up(pos)
            for g in self._beam_groups(evs):
                notes_g = [e for e in g if id(e) in dirs]
                if not notes_g:
                    continue
                if not multi:
                    up = self._natural_up([self._pos(b, si, e, n) for e in notes_g for n in e.notes])
                    for e in notes_g:
                        dirs[id(e)] = up
                if len(notes_g) > 1:
                    far = []
                    for e in notes_g:
                        pos = [self._pos(b, si, e, n) for n in e.notes]
                        k = 0.65 if e.grace or e.cue else 1.0
                        far.append(((8 - max(pos)) * SP / 2 - 3.5 * SP * k) if dirs[id(e)] else ((8 - min(pos)) * SP / 2 + 3.5 * SP * k))
                    end = min(far) if dirs[id(notes_g[0])] else max(far)
                    for e in notes_g:
                        ends[id(e)] = end
            for e in evs:
                if e.rest or not e.notes:
                    continue
                pos = [self._pos(b, si, e, n) for n in e.notes]
                hi, lo = max(pos), min(pos)
                up = dirs[id(e)]
                k = 0.65 if e.grace or e.cue else 1.0
                head_top = (8 - hi) * SP / 2 - 0.6 * SP
                head_bottom = (8 - lo) * SP / 2 + 0.6 * SP
                stem = 0 if e.type in ("whole", "breve") else 3.5 * SP * k
                tip_up = ends.get(id(e), (8 - hi) * SP / 2 - stem)
                tip_down = ends.get(id(e), (8 - lo) * SP / 2 + stem)
                top = min(head_top, tip_up) if up and stem else head_top
                bottom = max(head_bottom, tip_down) if not up and stem else head_bottom
                top_ink, bottom_ink = min(top_ink, top), max(bottom_ink, bottom)
                col = self.bar_layouts[b].col_at.get(e.onset)
                if col is not None:
                    for k in range(int((col.x - 1.6 * SP) // SP), int((col.x + 1.6 * SP) // SP) + 1):
                        sky_up[k] = min(sky_up.get(k, 0.0), top)
                        sky_down[k] = max(sky_down.get(k, 4 * SP), bottom)
                # (where _draw_chord puts fermatas, and their height)
                if "fermata" in e.articulations:
                    clear = 4.2 if up and stem else 2.2
                    top_ink = min(top_ink, min(-SP, (8 - hi) * SP / 2 - clear * SP) - 1.25 * SP)
                if "fermata-below" in e.articulations:
                    clear = 4.2 if not up and stem else 2.2
                    bottom_ink = max(bottom_ink, max(5 * SP, (8 - lo) * SP / 2 + clear * SP) + 1.25 * SP)
                for ly in e.lyrics:
                    lyric_numbers.add(ly.number)
            m = self._measure(st.part, b)
            if m:
                bl = self.bar_layouts[b]
                at = lambda onset: (bl.col_at.get(onset) or bl.columns[self._nearest(bl.columns, onset)]).x - 0.6 * SP
                if st.number == 1 and m.harmonies:
                    chords = True
                    for h in m.harmonies:
                        x = at(h.onset)
                        spans["chord"].append((x, x + text_width(h.text, TEXT_FONT, CHORD_SIZE) + SP))
                for d in m.directions:
                    if d.staff != st.number or d.kind == "sound":
                        continue
                    x = at(d.onset)
                    if d.kind == "wedge":
                        typ, num = d.value
                        if typ == "stop":
                            spans["below"].append((wedge_from.pop(num, s.x0 + s.header), x + 1.8 * SP))
                        else:
                            wedge_from[num] = x
                    width = text_width(d.text or "", "Times-BoldItalic", 12) + SP if d.kind != "wedge" else 0
                    if d.kind in ("dynamics", "wedge", "pedal") or d.placement == "below":
                        below_text = True
                        if width:
                            spans["below"].append((x, x + max(width, 3 * SP)))
                    elif d.kind != "octave":
                        above_text = True
                        spans["above"].append((x, x + max(width, 3 * SP)))
        spans["below"] += [(x0, s.x1) for x0 in wedge_from.values()]
        has_8va = any(sp[0] == si and sp[1] <= s.bars[-1] and sp[3] >= s.bars[0] and sp[5] < 0 for sp in self._ottava_spans)
        has_8vb = any(sp[0] == si and sp[1] <= s.bars[-1] and sp[3] >= s.bars[0] and sp[5] > 0 for sp in self._ottava_spans)
        m = {"top_ink": top_ink, "bottom_ink": bottom_ink}
        y = min(-1.0 * SP, top_ink - 0.8 * SP)              # going up from the notes
        if has_8va:
            m["octave_y"] = y
            y -= 2.4 * SP
        m["chord_y"] = min(y, -2.0 * SP)
        if chords:
            y = m["chord_y"] - 3.0 * SP
        m["above_y"] = min(y, -2.0 * SP)
        top = m["above_y"] - 2.3 * SP if above_text else (m["chord_y"] - 2.3 * SP if chords else top_ink - 0.3 * SP)
        if has_8va:
            top = min(top, m["octave_y"] - 2.0 * SP)
        y = max(4 * SP + 1.0 * SP, bottom_ink + 0.8 * SP)    # going down
        if has_8vb:
            m["octave_below_y"] = y + 1.6 * SP
            y += 2.4 * SP
        nums = self._lyric_numbers(si) if lyric_numbers else []
        m["lyric_y"] = y + 2.0 * SP
        if nums:
            y = m["lyric_y"] + 2.8 * SP * (len(nums) - 1) + 0.8 * SP
        m["below_y"] = y + 2.4 * SP
        bottom = m["below_y"] + 0.8 * SP if below_text else y
        m["above"], m["below"] = -top, bottom - 4 * SP
        # The same, column by column: what reaches up and down where (y from the top line).
        cols = lambda spans_: {k for x0, x1 in spans_ for k in range(int(x0 // SP), int(x1 // SP) + 1)}
        up, down = dict(sky_up), dict(sky_down)
        m["notes_up"] = sky_up
        m["above_all_along"] = chords or has_8va     # text above sits over chord names / an 8va line
        for k in cols(spans["chord"]):
            up[k] = min(up.get(k, 0.0), m["chord_y"] - 2.3 * SP)
        for x0, x1 in spans["above"]:
            ya = self._above_offset(m, x0, x1) - 2.3 * SP
            for k in cols([(x0, x1)]):
                up[k] = min(up.get(k, 0.0), ya)
        m["notes_down"] = sky_down
        m["all_along"] = bool(nums) or has_8vb       # text below sits under lyrics / an 8vb line
        for x0, x1 in spans["below"]:
            yb = self._below_offset(m, x0, x1) + 0.8 * SP
            for k in cols([(x0, x1)]):
                down[k] = max(down.get(k, 4 * SP), yb)
        m["sky_up"], m["sky_down"] = up, down
        m["floor_up"] = min(top_ink - 0.3 * SP, m["octave_y"] - 2.0 * SP) if has_8va else 0.0   # all along
        m["floor_down"] = (m["lyric_y"] + 2.8 * SP * (len(nums) - 1) + 0.8 * SP) if nums else 4 * SP
        # what the line needs above and below, from the skylines
        m["below"] = max([m["floor_down"], bottom_ink] + list(down.values())) - 4 * SP
        m["above"] = -min([m["floor_up"], top_ink - 0.3 * SP] + list(up.values()))
        self._metric_cache[key] = m
        return m

    def _below_offset(self, m: dict, x0: float, x1: float) -> float:
        """Baseline of a dynamic or hairpin below a staff between x0 and x1 (offset from the
        top line): just under the notes there, unless lyrics or an 8vb line run all along."""
        if m["all_along"]:
            return m["below_y"]
        low = max([4 * SP] + [m["notes_down"].get(k, 4 * SP) for k in range(int(x0 // SP), int(x1 // SP) + 1)])
        return max(5.0 * SP, low + 0.8 * SP) + 2.4 * SP

    def _above_offset(self, m: dict, x0: float, x1: float) -> float:
        """Baseline of words above a staff between x0 and x1 (offset from the top line): just
        over the notes there, unless chord names or an 8va line run all along."""
        if m["above_all_along"]:
            return m["above_y"]
        high = min([0.0] + [m["notes_up"].get(k, 0.0) for k in range(int(x0 // SP), int(x1 // SP) + 1)])
        return min(-2.0 * SP, high - 0.8 * SP)

    def _above_y_at(self, s, si, x0: float, x1: float) -> float:
        return s.y[si] + self._above_offset(self._metrics(s, si), x0, x1)

    def _below_y_at(self, s, si, x0: float, x1: float) -> float:
        return s.y[si] + self._below_offset(self._metrics(s, si), x0, x1)

    def _extent(self, s: System, si: int) -> tuple[float, float]:
        """Room needed above the top line and below the bottom line of a staff in a line."""
        m = self._metrics(s, si)
        return m["above"], m["below"]

    @staticmethod
    def _system_gap(prev: System, s: System) -> float:
        """2 spaces between what sticks out, and MIN_STAFF_GAP at least between the staves."""
        out = (prev.bottom - (prev.y[prev.staves[-1]] + 4 * SP)) + (s.y[s.staves[0]] - s.top)
        return max(2.0 * SP, MIN_STAFF_GAP * SP - out)

    def _page_turns(self, systems: list[System], top0: float) -> set[int]:
        """The lines that start a page because the source's did, so that each page holds the
        music of the same page of the original: none unless all of its pages fit."""
        turns = {n for n, s in enumerate(systems) if n and (m := self._measure(0, s.bars[0])) and m.new_page}
        y = top0
        for n, s in enumerate(systems):
            y = self.margin if n in turns else y + (self._system_gap(systems[n - 1], s) if n else 0.0)
            y += s.bottom - s.top
            if y > self.page_h - self.margin:
                return set()
        return turns

    def _paginate(self, systems: list[System]):
        top0 = self.margin + self._title_height()
        y, page = top0, 0
        page_systems: list[list[System]] = [[]]
        turns = self._page_turns(systems, top0)
        for n, s in enumerate(systems):
            h = s.bottom - s.top
            gap = self._system_gap(page_systems[-1][-1], s) if page_systems[-1] else 0.0
            if page_systems[-1] and (n in turns or y + gap + h > self.page_h - self.margin):
                page += 1
                page_systems.append([])
                y, gap = self.margin, 0.0
            s.page = page
            shift = y + gap - s.top
            s.y = {k: v + shift for k, v in s.y.items()}
            s.top += shift
            s.bottom += shift
            y = s.bottom
            page_systems[-1].append(s)
        # Spread the lines of full pages over the page.
        for i, ps in enumerate(page_systems[:-1]):
            if len(ps) < 2:
                continue
            spare = self.page_h - self.margin - ps[-1].bottom
            if spare <= 0:
                continue
            step = min(spare / (len(ps) - 1), 6 * SP)
            for k, s in enumerate(ps):
                d = step * k
                s.y = {a: v + d for a, v in s.y.items()}
                s.top += d
                s.bottom += d
        self.pages = [Page(self.page_w, self.page_h) for _ in page_systems]
        self._draw_titles()

    def _title_height(self) -> float:
        h = 0.0
        if self.score.title:
            h += 34
        if self.score.subtitle:
            h += 18
        if self.score.composer or self.score.lyricist:
            h += 16
        return h + (8 if h else 0)

    def _draw_titles(self):
        p = self.pages[0]
        y = self.margin
        sc = self.score
        if sc.title:
            y += 24
            p.text(self.page_w / 2, y, html.unescape(sc.title), "Times-Roman", 22, anchor="center")
            y += 10
        if sc.subtitle:
            y += 14
            p.text(self.page_w / 2, y, html.unescape(sc.subtitle), "Times-Roman", 12, anchor="center")
            y += 4
        if sc.composer or sc.lyricist:
            y += 12
            if sc.composer:
                p.text(self.page_w - self.margin, y, html.unescape(sc.composer), "Times-Roman", 10, anchor="right")
            if sc.lyricist:
                p.text(self.margin, y, html.unescape(sc.lyricist), "Times-Roman", 10)
        for i, pg in enumerate(self.pages[1:], 2):
            pg.text(self.page_w / 2, self.page_h - self.margin / 2, str(i), "Times-Roman", 10, anchor="center")

    # ---------------------------------------------------------- drawing helpers
    def _glyph(self, p: Page, g: G.Glyph, x: float, y: float, scale: float = 1.0, color=None, flip: bool = False):
        k = SP * scale
        for poly in g.polys:
            p.polygon([(x + px * k, y + (-py if flip else py) * k) for px, py in poly], color=color)
        for cx, cy, rx, ry, ang, hole in g.ellipses:
            p.ellipse(x + cx * k, y + (-cy if flip else cy) * k, rx * k, ry * k, -ang if flip else ang, color=color,
                      hole=(hole[0] * k, hole[1] * k, hole[2]) if hole else None)

    def _ypos(self, s: System, si: int, pos: float) -> float:
        """y of a staff position (0 = bottom line, 8 = top line, a step per line or space)."""
        return s.y[si] + 4 * SP - pos * SP / 2

    def _staff_lines(self, p: Page, s: System, si: int):
        for k in range(5):
            y = s.y[si] + k * SP
            p.line(s.x0, y, s.x1, y, 0.5)

    # ---------------------------------------------------------- one line of music
    def _draw_system(self, s: System):
        p = self.pages[s.page]
        first = s is self.systems[0]
        for si in s.staves:
            self._staff_lines(p, s, si)
        # system start line and braces
        top, bot = s.y[s.staves[0]], s.y[s.staves[-1]] + 4 * SP
        if len(s.staves) > 1:
            p.line(s.x0, top, s.x0, bot, 0.9)
        for pi, part in enumerate(self.score.parts):
            vis = [si for si in s.staves if self.staves[si].part == pi]
            name_x = s.x0 - 2.3 * SP
            if len(vis) > 1 and part.staves > 1:
                y0, y1 = s.y[vis[0]], s.y[vis[-1]] + 4 * SP
                brace = G.brace((y1 - y0) / SP)        # (wider as it grows taller)
                self._glyph(p, brace, s.x0 - (brace.width + 0.2) * SP, (y0 + y1) / 2)
                name_x = min(name_x, s.x0 - (brace.width + 0.9) * SP)
            if first and part.name and vis:
                y0, y1 = s.y[vis[0]], s.y[vis[-1]] + 4 * SP
                p.text(name_x, (y0 + y1) / 2 + 3.5, part.name, TEXT_FONT, 10, anchor="right")
        b0 = s.bars[0]
        if not first:
            num = self._measure(0, b0).number if self._measure(0, b0) else ""
            if num and num.isdigit():
                p.text(s.x0, top - 2.2 * SP, num, "Times-Italic", 8)
        # header: clef, key, time
        for si in s.staves:
            x = s.x0 + 1.0 * SP
            clef = self.clef_at[b0][si]
            self._draw_clef(p, s, si, clef, x)
            x += 3.4 * SP
            # a new key at the start of a line: just the key (the naturals cancelling the old
            # one were shown with it at the end of the line before)
            x = self._draw_key(p, s, si, clef, self.key_at[b0], 0, x)
            if self._time_shown(b0, first):
                self._draw_time(p, s, si, x + 0.4 * SP, self._measure(0, b0))
        for b in s.bars:
            self._draw_bar(p, s, b, b == s.bars[0])
        if s.courtesy:   # the next line's new key or time, after this line's last barline
            nb = s.bars[-1] + 1
            for si in s.staves:
                x = s.x1 - s.courtesy + 0.6 * SP
                if self._key_change(nb) is not None:
                    x = self._draw_key(p, s, si, self.clef_at[nb][si], self.key_at[nb], self._key_change(nb), x)
                if self._time_shown(nb, False):
                    self._draw_time(p, s, si, x + 0.2 * SP, self._measure(0, nb))
        self._draw_octave_lines(p, s)

    def _draw_clef(self, p, s, si, clef: Clef, x, scale=1.0):
        g = G.CLEFS.get(clef.sign, G.CLEFS["G"])
        y = self._ypos(s, si, 2 * (clef.line - 1))
        self._glyph(p, g, x, y, scale)
        if clef.octave:
            ypos = y - 4.8 * SP if clef.octave > 0 else y + (3.4 if clef.sign == "G" else 3.2) * SP
            p.text(x + 1.3 * SP * scale, ypos, "8", "Times-Italic", 7 * scale, anchor="center")

    def _draw_key(self, p, s, si, clef: Clef, key: int, old: int, x: float) -> float:
        off = clef.key_offset()
        cancel = self._cancelled(old, key) if old else 0
        if cancel:
            order, pos = (SHARP_ORDER, SHARP_POS) if old > 0 else (FLAT_ORDER, FLAT_POS)
            keep = abs(key) if (key > 0) == (old > 0) and key else 0
            for k in range(keep, abs(old)):
                self._glyph(p, G.ACCIDENTALS[0], x + 0.85 * SP, self._ypos(s, si, pos[k] + off))
                x += 0.95 * SP
            x += 0.4 * SP
        if key:
            g, pos = (G.ACCIDENTALS[1], SHARP_POS) if key > 0 else (G.ACCIDENTALS[-1], FLAT_POS)
            for k in range(abs(key)):
                self._glyph(p, g, x + 0.95 * SP, self._ypos(s, si, pos[k] + off))
                x += KEY_STEP[key > 0] * SP
        return x + 0.6 * SP

    def _draw_time(self, p, s, si, x, m: Measure | None):
        if m is None or not m.time:
            return
        beats, unit = m.time
        y_mid = s.y[si] + 2 * SP
        if m.time_symbol in ("common", "cut"):
            p.text(x + 1.1 * SP, y_mid + 1.4 * SP, "C", "Times-Bold", 4.2 * SP, anchor="center")
            if m.time_symbol == "cut":
                p.line(x + 1.1 * SP, y_mid - 2.4 * SP, x + 1.1 * SP, y_mid + 2.4 * SP, 0.8)
            return
        cx = x + max(1.1, _figures_width(m.time) / 2 + 0.2) * SP
        for text, y in ((str(beats), s.y[si] + SP), (str(unit), s.y[si] + 3 * SP)):
            w = sum(G.DIGITS[c].width for c in text if c in G.DIGITS)
            gx = cx - w / 2 * SP
            for c in text:
                if c in G.DIGITS:
                    self._glyph(p, G.DIGITS[c], gx + G.DIGITS[c].width / 2 * SP, y)
                    gx += G.DIGITS[c].width * SP

    def _draw_bar(self, p: Page, s: System, b: int, starts_line: bool):
        bl = self.bar_layouts[b]
        x = bl.x + 1.2 * SP
        # changes at the bar's start (not at a line's start: the header shows them)
        if not starts_line and b > 0:
            for si in s.staves:
                xx = x
                if self.clef_at[b][si] != self.clef_at[b - 1][si]:
                    self._draw_clef(p, s, si, self.clef_at[b][si], xx - 0.6 * SP, CHANGE_CLEF)
                    xx += CLEF_ROOM * SP
                if self.key_at[b] != self.key_at[b - 1]:
                    xx = self._draw_key(p, s, si, self.clef_at[b][si], self.key_at[b], self.key_at[b - 1], xx)
                if self.time_at[b] != self.time_at[b - 1] and self._measure(0, b) and self._measure(0, b).time:
                    self._draw_time(p, s, si, xx, self._measure(0, b))
        elif starts_line and b > 0 and self.time_at[b] != self.time_at[b - 1] and s is not self.systems[0]:
            pass
        # barlines
        m0 = self._measure(0, b)
        for pi, part in enumerate(self.score.parts):
            vis = [si for si in s.staves if self.staves[si].part == pi]
            if not vis:
                continue
            y0, y1 = s.y[vis[0]], s.y[vis[-1]] + 4 * SP
            m = self._measure(pi, b)
            nxt = self.bar_layouts[b + 1] if b + 1 in s.bars else None
            style = m.right_bar if m else ""
            if not (nxt and nxt.repeat_at == 0 and style in ("", "regular") and not (m and m.repeat_end)):
                # (a plain barline gives way to the next bar's start-repeat sign in its place)
                self._barline(p, bl.x + bl.w, y0, y1, style, m.repeat_end if m else False, s, vis, end=True)
            if m and (m.repeat_start or m.left_bar == "heavy-light") and bl.repeat_at is not None:
                self._barline(p, bl.x + bl.repeat_at * SP + (0.3 * SP if starts_line else 0), y0, y1, "heavy-light",
                              m.repeat_start, s, vis, end=False)
        if m0 and m0.ending:
            self._ending(p, s, b, m0.ending[0])
        for si in s.staves:
            self._draw_staff_bar(p, s, b, si)
        self._draw_harmonies_and_directions(p, s, b)

    def _barline(self, p, x, y0, y1, style, repeat, s, vis, end=True, at_line_start=False):
        thin, thick = 0.6, 2.2
        if style in ("light-heavy",) or (end and repeat):
            p.line(x - 0.5 * SP, y0, x - 0.5 * SP, y1, thin)
            p.rect(x - thick, y0, thick, y1 - y0)
            if repeat:
                for si in vis:
                    for pos in (3, 5):
                        p.ellipse(x - 1.3 * SP, self._ypos(s, si, pos), 0.22 * SP, 0.22 * SP)
        elif style == "heavy-light" or (not end and repeat):
            p.rect(x, y0, thick, y1 - y0)
            p.line(x + thick + 0.45 * SP, y0, x + thick + 0.45 * SP, y1, thin)
            if repeat:
                for si in vis:
                    for pos in (3, 5):
                        p.ellipse(x + thick + 1.15 * SP, self._ypos(s, si, pos), 0.22 * SP, 0.22 * SP)
        elif style == "light-light":
            p.line(x - 0.45 * SP, y0, x - 0.45 * SP, y1, thin)
            p.line(x, y0, x, y1, thin)
        elif style == "none":
            pass
        else:
            p.line(x, y0, x, y1, thin)

    def _ending(self, p, s, b, number):
        bl = self.bar_layouts[b]
        y = self._above_y(s, s.staves[0]) - 1.0 * SP
        # runs to the bar where the ending stops
        last = b
        for bb in s.bars[s.bars.index(b):]:
            last = bb
            m = self._measure(0, bb)
            if m and m.ending_stop:
                break
        x1 = self.bar_layouts[last].x + self.bar_layouts[last].w - 0.5 * SP
        p.line(bl.x + 0.3 * SP, y + 2 * SP, bl.x + 0.3 * SP, y, 0.6)
        p.line(bl.x + 0.3 * SP, y, x1, y, 0.6)
        m = self._measure(0, last)
        if m and m.ending_stop == "stop":
            p.line(x1, y, x1, y + 2 * SP, 0.6)
        p.text(bl.x + 0.8 * SP, y + 1.8 * SP, f"{number}.", "Times-Bold", 9)

    # ---------------------------------------------------------- notes
    def _voices(self, b: int, si: int) -> list[str]:
        """The voices with notes on a staff in a bar, highest first (stems up)."""
        pitches: dict[str, list[int]] = {}
        for _, e in self._events(b, si):
            if not e.rest and e.print_object:
                pitches.setdefault(e.voice, []).extend(n.pitch.diatonic for n in e.notes)
        return sorted(pitches, key=lambda v: -sum(pitches[v]) / len(pitches[v]))

    def _octave_shift_at(self, b: int, si: int, onset: Fraction) -> int:
        """Display shift (in steps) from octave lines active at this point."""
        return self._ottava_map.get(si, {}).get((b, onset), 0) if hasattr(self, "_ottava_map") else 0

    def _prepare_ottavas(self):
        """Which notes sit under an 8va/8vb line: they print an octave from where they sound."""
        self._ottava_map: dict[int, dict] = {}
        self._ottava_spans: list[tuple[int, int, Fraction, int, Fraction, int]] = []  # staff, bar0, t0, bar1, t1, shift
        for si, st in enumerate(self.staves):
            active, start = 0, None
            cur = {}
            for b in range(self.nbars):
                m = self._measure(st.part, b)
                if not m:
                    continue
                marks = sorted(((d.onset, d) for d in m.directions if d.kind == "octave" and d.staff == st.number), key=lambda x: x[0])
                evs = sorted(((e.onset, e) for e in m.events if e.staff == st.number), key=lambda x: x[0])
                k = 0
                for t, e in evs:
                    while k < len(marks) and marks[k][0] <= t:
                        typ, size, _ = marks[k][1].value
                        if typ == "stop":
                            if start:
                                self._ottava_spans.append((si, start[0], start[1], b, t, active))
                            active, start = 0, None
                        else:
                            steps = 7 if size == 8 else 14
                            active = -steps if typ == "down" else steps
                            start = (b, marks[k][0])
                        k += 1
                    if active:
                        cur[(b, t)] = active
                        last = (b, t)
                while k < len(marks):
                    typ, size, _ = marks[k][1].value
                    if typ == "stop" and start:
                        self._ottava_spans.append((si, start[0], start[1], b, marks[k][0], active))
                        active, start = 0, None
                    elif typ != "stop":
                        active = -(7 if size == 8 else 14) if typ == "down" else (7 if size == 8 else 14)
                        start = (b, marks[k][0])
                    k += 1
            if start:
                self._ottava_spans.append((si, start[0], start[1], self.nbars - 1, None, active))
            self._ottava_map[si] = cur

    def _pos(self, b, si, e: Event, n) -> int:
        return n.pitch.diatonic - self.clef_at[b][si].bottom() + self._octave_shift_at(b, si, e.onset) + \
            self._mid_clef_shift(b, si, e.onset)

    def _mid_clef_shift(self, b, si, onset) -> int:
        st = self.staves[si]
        m = self._measure(st.part, b)
        if not m or not m.mid_clefs:
            return 0
        shift = 0
        for t, staff, sign, line, octv in m.mid_clefs:
            if staff == st.number and t <= onset:
                shift = self.clef_at[b][si].bottom() - Clef(sign, line, octv).bottom()
        return shift

    def _draw_staff_bar(self, p: Page, s: System, b: int, si: int):
        bl = self.bar_layouts[b]
        voices = self._voices(b, si)
        multi = len(voices) > 1
        evs = [e for _, e in self._events(b, si)]
        if not evs and self._measure(self.staves[si].part, b) is not None:
            # nothing at all in the bar: a whole-bar rest, as printed music shows it
            g = G.RESTS["whole"]
            self._glyph(p, g, bl.x + bl.w / 2 - 0.6 * SP - g.width * SP / 2, self._ypos(s, si, 4))
            return
        acc = self._accidentals(b, si)
        # stem directions
        stem_up: dict[int, bool] = {}
        groups = self._beam_groups(evs)
        for e in evs:
            if e.rest or not e.print_object:
                continue
            if multi:   # the higher voice up, the lower down (as engravers do; a source's own
                # stems may be misread, and two voices stemmed alike share a stem line)
                stem_up[id(e)] = voices.index(e.voice) % 2 == 0 if e.voice in voices else True
            else:
                stem_up[id(e)] = self._natural_up([self._pos(b, si, e, n) for n in e.notes])
        for g in groups:
            if not multi:
                allpos = [self._pos(b, si, e, n) for e in g for n in e.notes]
                up = self._natural_up(allpos)
            else:
                up = stem_up.get(id(g[0]), True)
            for e in g:
                stem_up[id(e)] = up
        heads: dict[int, tuple] = {}
        beamed = {id(x) for g in groups for x in g}
        self._flagged_up = {id(e) for e in evs if id(e) not in beamed and self._flags(e.type) and stem_up.get(id(e), True)}
        for e in evs:
            col = bl.col_at.get(e.onset)
            if col is None or not e.print_object:
                continue
            x = col.x
            if e.grace:
                n_before = [g for g in evs if g.grace and g.onset == e.onset and g.voice == e.voice]
                x -= (len(n_before) - n_before.index(e)) * 0.95 * SP + 0.3 * SP
            color = _color(e.color)
            if e.rest:
                self._draw_rest(p, s, si, b, e, x, multi, voices, bl)
                continue
            up = stem_up.get(id(e), True)
            heads[id(e)] = self._draw_chord(p, s, si, b, e, x, up, acc.get(id(e), set()), color)
        for g in groups:
            self._draw_beam(p, s, si, b, g, heads, stem_up)
        for e in evs:
            if id(e) in heads and e not in [x for g in groups for x in g]:
                self._draw_stem_flag(p, e, heads[id(e)], stem_up[id(e)])
        self._draw_tuplets(p, s, si, b, evs, heads, stem_up)
        self._draw_lyrics(p, s, si, b, evs, heads)
        self._heads.update(heads)
        for e in evs:
            if id(e) in heads:
                self._event_place[id(e)] = (s, si, b, stem_up.get(id(e), True))

    @staticmethod
    def _natural_up(pos: list[int]) -> bool:
        if not pos:
            return True
        hi, lo = max(pos), min(pos)
        return (hi - 4) < (4 - lo) if hi != lo else hi < 4

    def _beam_groups(self, evs: list[Event]) -> list[list[Event]]:
        groups, cur = [], {}
        for e in sorted(evs, key=lambda e: e.onset):
            if e.grace or not e.print_object:
                continue
            key = e.voice
            b1 = e.beams.get(1)
            if b1 == "begin":
                cur[key] = [e]
            elif b1 in ("continue", "end") and key in cur:
                cur[key].append(e)
                if b1 == "end":
                    if len(cur[key]) > 1:
                        groups.append(cur[key])
                    del cur[key]
        for g in cur.values():
            if len(g) > 1:
                groups.append(g)
        return [g for g in groups if any(not e.rest for e in g)]

    def _draw_chord(self, p, s, si, b, e: Event, x, up: bool, acc_idx: set, color):
        """Noteheads, ledger lines, accidentals, dots, articulations. Returns the stem anchor:
        (x of stem, y of the head nearest the stem's free end, y of the far head, scale)."""
        scale = 0.65 if e.grace or e.cue else 1.0
        hw = G.HEAD_W * SP * scale
        notes = sorted(e.notes, key=lambda n: n.pitch.diatonic)
        pos = [self._pos(b, si, e, n) for n in notes]
        head = G.WHOLE if e.type in ("whole", "breve") else G.HALF if e.type == "half" else G.BLACK
        # seconds: the head on the far side
        side = [0] * len(notes)
        order = range(len(notes)) if up else range(len(notes) - 1, -1, -1)
        prev = None
        for k in order:
            if prev is not None and abs(pos[k] - pos[prev]) == 1 and side[prev] == 0:
                side[k] = 1 if up else -1
            prev = k
        stem_x = x + (hw / 2 - 0.06 * SP if up else -hw / 2 + 0.06 * SP)
        # ledger lines
        lo, hi = min(pos), max(pos)
        lw = hw + 0.7 * SP
        extra = hw if any(side) else 0
        for lp in range(-2, lo - 1, -2):
            p.line(x - lw / 2 - (extra if not up else 0), self._ypos(s, si, lp), x + lw / 2 + (extra if up else 0), self._ypos(s, si, lp), 0.8)
        for lp in range(10, hi + 1, 2):
            p.line(x - lw / 2 - (extra if not up else 0), self._ypos(s, si, lp), x + lw / 2 + (extra if up else 0), self._ypos(s, si, lp), 0.8)
        self.drawn[b] = self.drawn.get(b, 0) + len(notes)
        # heads
        for k, n in enumerate(notes):
            hx = x + side[k] * (hw - 0.1 * SP)
            ncolor = _color(n.color) or color
            self._glyph(p, head, hx, self._ypos(s, si, pos[k]), scale, ncolor)
            self._pick_box(s, si, b, n.index, head, hx, self._ypos(s, si, pos[k]), scale, n.pitch)
        # accidentals: from the top down, each as far right as it goes without touching another
        # (closer than a seventh) or a ledger line beside it (touching ink reads as one symbol)
        ax = x - hw / 2 - 0.25 * SP * scale - (hw if any(side) and not up else 0)
        ledgers = list(range(-2, lo - 1, -2)) + list(range(10, hi + 1, 2))
        ledger_x = x - lw / 2 - (extra if not up else 0) - 0.25 * SP
        placed: list[tuple[float, float, int]] = []          # (left, right, pos)
        for k in sorted((k for k, n in enumerate(notes) if e.notes.index(n) in acc_idx), key=lambda k: -pos[k]):
            n = notes[k]
            g = G.ACCIDENTALS.get(n.pitch.alter, G.ACCIDENTALS[0])
            w = g.width * SP * scale
            col_x = min(ax, ledger_x) if any(abs(lp - pos[k]) <= 3 for lp in ledgers) else ax
            while True:
                hit = [l for l, r, pp in placed if abs(pp - pos[k]) < 6 and l - 0.1 * SP < col_x and col_x - w < r + 0.1 * SP]
                if not hit:
                    break
                col_x = min(hit) - 0.12 * SP
            self._glyph(p, g, col_x, self._ypos(s, si, pos[k]), scale, _color(n.color) or color)
            placed.append((col_x - w, col_x, pos[k]))
        # dots
        if e.dots:
            dx = x + hw / 2 + (hw if any(s_ == 1 for s_ in side) else 0) + 0.45 * SP
            if id(e) in getattr(self, "_flagged_up", ()):
                dx += 0.9 * SP * scale      # past the flag hanging from the stem (touching, it reads as part of it)
            for k in range(len(notes)):
                dp = pos[k] if pos[k] % 2 else pos[k] + 1
                for d in range(e.dots):
                    p.ellipse(dx + d * 0.55 * SP, self._ypos(s, si, dp), 0.2 * SP, 0.2 * SP, color=color)
        # articulations
        far = self._ypos(s, si, lo if up else hi)
        for a in e.articulations:
            if a in ("fermata", "fermata-below"):
                # clear of the staff, and of the stem when it points the fermata's way
                stem = e.type not in ("whole", "breve")
                if a == "fermata":
                    clear = 4.2 if up and stem else 2.2
                    yy = min(self._ypos(s, si, max(hi + 3, 10)), self._ypos(s, si, hi) - clear * SP)
                    self._glyph(p, G.FERMATA, x, yy)
                else:
                    clear = 4.2 if not up and stem else 2.2
                    yy = max(self._ypos(s, si, min(lo - 3, -2)), self._ypos(s, si, lo) + clear * SP)
                    self._glyph(p, G.FERMATA_BELOW, x, yy)
            elif a in ("staccato", "accent", "tenuto", "strong-accent"):
                g = {"staccato": G.STACCATO, "accent": G.ACCENT, "tenuto": G.TENUTO, "strong-accent": G.ACCENT}[a]
                yy = far + (1.3 * SP if up else -1.3 * SP)
                self._glyph(p, g, x, yy)
        near_y = self._ypos(s, si, hi if up else lo)
        far_y = self._ypos(s, si, lo if up else hi)
        return (stem_x, near_y, far_y, scale, x, color, e.type)

    def _stem_end(self, s, si, near_y, up: bool, scale: float, mid_y: float) -> float:
        length = 3.4 * SP * scale
        end = near_y - length if up else near_y + length
        # reach the middle line from far ledger notes
        if up and end > mid_y and scale == 1.0:
            end = mid_y
        if not up and end < mid_y and scale == 1.0:
            end = mid_y
        return end

    def _flags(self, typ: str) -> int:
        return {"eighth": 1, "16th": 2, "32nd": 3, "64th": 4, "128th": 5}.get(typ, 0)

    def _draw_stem_flag(self, p, e: Event, h, up: bool):
        stem_x, near_y, far_y, scale, x, color, typ = h
        if typ in ("whole", "breve"):
            return
        s, si = self._cur_staff
        mid = s.y[si] + 2 * SP
        end = self._stem_end(s, si, near_y, up, scale, mid)
        p.line(stem_x, far_y, stem_x, end, 0.65 * scale + 0.15, color=color)
        nf = self._flags(typ)
        if nf:
            self._glyph(p, G.flag(nf, up), stem_x - 0.05 * SP, end, scale, color)
        if e.grace and typ == "eighth":
            yy = end + (1.6 if up else -1.6) * SP * scale
            p.line(stem_x - 0.7 * SP * scale, yy + 0.6 * SP * scale * (1 if up else -1), stem_x + 0.8 * SP * scale,
                   yy - 0.6 * SP * scale * (1 if up else -1), 0.5, color=color)

    def _draw_beam(self, p, s, si, b, g: list[Event], heads, stem_up):
        hs = [heads[id(e)] for e in g if id(e) in heads]
        if len(hs) < 2:
            for e in g:
                if id(e) in heads:
                    self._draw_stem_flag(p, e, heads[id(e)], stem_up[id(e)])
            return
        up = stem_up[id(g[0])]
        xs = [h[0] for h in hs]
        nears = [h[1] for h in hs]
        x0, x1 = xs[0], xs[-1]
        mid = s.y[si] + 2 * SP
        slope = (nears[-1] - nears[0]) / (x1 - x0) if x1 != x0 else 0.0
        slope = max(-0.18, min(0.18, slope * 0.5))
        levels = max((max(e.beams) if e.beams else 1) for e in g)
        min_len = (3.1 + 0.6 * max(0, levels - 1)) * SP
        # place the beam so every stem is at least min_len long
        base = nears[0] - min_len if up else nears[0] + min_len
        def beam_y(x):
            return base + slope * (x - x0)
        shift = 0.0
        for x, ny in zip(xs, nears):
            if up:
                shift = min(shift, (ny - min_len) - beam_y(x))
            else:
                shift = max(shift, (ny + min_len) - beam_y(x))
        base += shift
        # long stems towards the middle line for notes far off the staff
        if up and beam_y(x0) > mid and beam_y(x1) > mid:
            base -= max(beam_y(x0), beam_y(x1)) - mid
        if not up and beam_y(x0) < mid and beam_y(x1) < mid:
            base += mid - min(beam_y(x0), beam_y(x1))
        th = 0.5 * SP
        color = None
        for e, h in zip([e for e in g if id(e) in heads], hs):
            stem_x, near_y, far_y, scale, x, ecolor, typ = h
            p.line(stem_x, far_y, stem_x, beam_y(stem_x), 0.8, color=ecolor)
        sign = 1 if up else -1
        evs = [e for e in g if id(e) in heads]
        for level in range(1, levels + 1):
            off = (level - 1) * 0.75 * SP * sign
            k = 0
            while k < len(evs):
                kind = evs[k].beams.get(level, "")
                if level == 1:
                    seg = (0, len(evs) - 1)
                    k = len(evs)
                elif kind in ("begin",):
                    j = k
                    while j + 1 < len(evs) and evs[j + 1].beams.get(level) in ("continue", "end"):
                        j += 1
                        if evs[j].beams.get(level) == "end":
                            break
                    seg = (k, j)
                    k = j + 1
                elif kind in ("forward hook", "backward hook"):
                    xa = xs[k]
                    xb = xa + (1.1 * SP if kind == "forward hook" else -1.1 * SP)
                    ya, yb = beam_y(xa) + off, beam_y(xb) + off
                    p.polygon([(xa, ya), (xb, yb), (xb, yb + th * sign), (xa, ya + th * sign)])
                    k += 1
                    continue
                else:
                    k += 1
                    continue
                a, c = seg
                if a == c:
                    continue
                xa, xb = xs[a] - 0.3, xs[c] + 0.3
                ya, yb = beam_y(xa) + off, beam_y(xb) + off
                p.polygon([(xa, ya), (xb, yb), (xb, yb + th * sign), (xa, ya + th * sign)])
        self._beam_y[id(g[0])] = (beam_y(x0), beam_y(x1), x0, x1, up)
        for e in g:
            self._beam_of[id(e)] = id(g[0])

    def _draw_rest(self, p, s, si, b, e: Event, x, multi, voices, bl: BarLayout):
        typ = e.type
        if e.measure_rest or (typ == "whole" and len(bl.columns) == 1):
            x = bl.x + bl.w / 2 - 0.6 * SP
            typ = "whole"
        g = G.RESTS.get(typ, G.RESTS["quarter"])
        pos = 4
        if multi:
            if e.voice in voices:
                above = e.voice == voices[0]
            else:   # a voice that only rests here: above if numbered before the top voice
                above = (int(e.voice) if e.voice.isdigit() else 0) < (int(voices[0]) if voices[0].isdigit() else 0)
            pos = self._rest_pos(b, si, e, g, above)
        y = self._ypos(s, si, pos)
        self._glyph(p, g, x - g.width * SP / 2, y, color=_color(e.color))
        self._pick_box(s, si, b, e.index, g, x - g.width * SP / 2, y, 1.0, None)
        for d in range(e.dots):
            p.ellipse(x + g.width * SP / 2 + 0.5 * SP + d * 0.55 * SP, y - 0.5 * SP, 0.2 * SP, 0.2 * SP)

    def _rest_pos(self, b: int, si: int, e: Event, g: G.Glyph, above: bool) -> int:
        """Staff position of a rest when two voices share the staff: the middle line, moved
        up (or down) by whole spaces only as far as the other voices' notes sounding with it
        need, so it stays in the staff where it can (where readers look for rests)."""
        ys = [py for poly in g.polys for _, py in poly] + \
             [cy + k * ry for cx, cy, rx, ry, *_ in g.ellipses for k in (-1, 1)]
        top, bottom = min(ys), max(ys)              # staff spaces from the origin, y down
        end = e.onset + e.duration
        others = [self._pos(b, si, o, n) for _, o in self._events(b, si)
                  if o.voice != e.voice and not o.rest and o.print_object
                  and o.onset < end and o.onset + o.duration > e.onset for n in o.notes]
        if not others:
            # another voice resting at the same time: the two rests apart, above and below
            # the middle line (drawn in one place they read as one symbol)
            resting = any(o.voice != e.voice and o.rest and o.print_object and not o.measure_rest
                          and o.onset < end and o.onset + o.duration > e.onset for _, o in self._events(b, si))
            return (8 if above else 0) if resting else 4
        if above:   # its bottom 1.5 steps over the highest note (a head reaches 1 step)
            need = max(others) + 1.5 + 2 * bottom
            return 4 + 2 * max(0, math.ceil((need - 4) / 2))
        need = min(others) - 1.5 + 2 * top
        return 4 - 2 * max(0, math.ceil((4 - need) / 2))

    def _draw_tuplets(self, p, s, si, b, evs, heads, stem_up):
        group = []
        for e in sorted(evs, key=lambda e: e.onset):
            if e.tuplet and e.tuplet_start:
                group = [e]
            elif e.tuplet and group:
                group.append(e)
            if e.tuplet_stop and group:
                ev0 = group[0]
                if ev0.tuplet_show:
                    xs = [heads[id(x)][4] for x in group if id(x) in heads] or \
                         [self.bar_layouts[b].col_at[x.onset].x for x in group if x.onset in self.bar_layouts[b].col_at]
                    if xs:
                        up = stem_up.get(id(group[0]), True)
                        bid = self._beam_of.get(id(group[0]))
                        if bid in self._beam_y:
                            ya, yb, xa, xb, bup = self._beam_y[bid]
                            y = min(ya, yb) - 1.0 * SP if bup else max(ya, yb) + 2.4 * SP
                        else:
                            y = s.y[si] - 1.5 * SP if up else s.y[si] + 6.5 * SP
                        p.text((xs[0] + xs[-1]) / 2, y, str(ev0.tuplet[0]), "Times-Italic", 9, anchor="center")
                group = []

    def _draw_lyrics(self, p, s, si, b, evs, heads):
        lines = sorted({ly.number for e in evs for ly in e.lyrics})
        if not lines and not any(self._lyric_pending.get((si, n)) for n in self._lyric_numbers(si)):
            return
        base = self._lyric_base(s, si)
        all_numbers = self._lyric_numbers(si)
        for e in sorted(evs, key=lambda e: e.onset):
            if e.grace or e.rest:
                continue
            x = heads[id(e)][4] if id(e) in heads else None
            if x is None:
                continue
            for ly in e.lyrics:
                k = all_numbers.index(ly.number) if ly.number in all_numbers else 0
                y = base + k * 2.8 * SP
                key = (si, ly.number)
                pend = self._lyric_pending.get(key)
                if pend and pend[0] == "hyphen":
                    _, px, py, ps = pend
                    if ps is s:
                        left = px
                        w = text_width(ly.text, TEXT_FONT, LYRIC_SIZE)
                        right = x - w / 2
                        if right - left > 0.8 * SP:
                            p.text((left + right) / 2, y, "-", TEXT_FONT, LYRIC_SIZE, anchor="center")
                elif pend and pend[0] == "extend":
                    _, px, py, ps = pend
                    if ps is s and self._last_note_x.get(key, px) > px + 0.5 * SP:
                        p.line(px + 0.3 * SP, y + 0.5, self._last_note_x[key] + 0.6 * SP, y + 0.5, 0.6)
                if ly.text:
                    w = text_width(ly.text, TEXT_FONT, LYRIC_SIZE)
                    p.text(x, y, ly.text, TEXT_FONT, LYRIC_SIZE, anchor="center")
                    if ly.syllabic in ("begin", "middle"):
                        self._lyric_pending[key] = ("hyphen", x + w / 2, y, s)
                    elif ly.extend:
                        self._lyric_pending[key] = ("extend", x + w / 2, y, s)
                        self._last_note_x[key] = x
                    else:
                        self._lyric_pending.pop(key, None)
            # a note without a syllable continues a melisma
            for num in all_numbers:
                key = (si, num)
                pend = self._lyric_pending.get(key)
                if pend and pend[0] == "extend" and not any(ly.number == num for ly in e.lyrics):
                    self._last_note_x[key] = x
        # an extender running to the end of this bar/line
        for num in all_numbers:
            key = (si, num)
            pend = self._lyric_pending.get(key)
            if pend and pend[0] == "extend" and b == s.bars[-1] and pend[3] is s:
                k = all_numbers.index(num)
                y = base + k * 2.8 * SP
                if self._last_note_x.get(key, pend[1]) > pend[1] + 0.5 * SP:
                    p.line(pend[1] + 0.3 * SP, y + 0.5, self._last_note_x[key] + 0.6 * SP, y + 0.5, 0.6)
                self._lyric_pending.pop(key, None)

    def _lyric_numbers(self, si: int) -> list[str]:
        if si not in self._lyric_nums:
            st = self.staves[si]
            nums = []
            for m in self.score.parts[st.part].measures:
                for e in m.events:
                    if e.staff == st.number:
                        for ly in e.lyrics:
                            if ly.number not in nums:
                                nums.append(ly.number)
            self._lyric_nums[si] = sorted(nums, key=lambda n: int(n) if n.isdigit() else 99)
        return self._lyric_nums[si]

    def _lyric_base(self, s: System, si: int) -> float:
        return s.y[si] + self._metrics(s, si)["lyric_y"]

    # ---------------------------------------------------------- above and below the staff
    def _draw_harmonies_and_directions(self, p, s, b):
        for pi, part in enumerate(self.score.parts):
            m = self._measure(pi, b)
            if not m:
                continue
            bl = self.bar_layouts[b]
            for h in m.harmonies:
                si = next((i for i in s.staves if self.staves[i].part == pi and self.staves[i].number == h.staff), None)
                if si is None:
                    continue
                col = bl.col_at.get(h.onset) or bl.columns[self._nearest(bl.columns, h.onset)]
                y = self._chord_y(s, si)
                self._chord_text(p, col.x - 0.6 * SP, y, h.text)
            for d in m.directions:
                si = next((i for i in s.staves if self.staves[i].part == pi and self.staves[i].number == d.staff), None)
                if si is None:
                    continue
                col = bl.col_at.get(d.onset) or bl.columns[self._nearest(bl.columns, d.onset)]
                x = col.x - 0.6 * SP
                above_y = self._above_y(s, si)
                below_y = self._below_y(s, si)
                if d.kind == "words":
                    w = text_width(d.text or "", "Times-BoldItalic", 12) + SP
                    below = d.placement == "below"
                    y = self._above_y_at(s, si, x, x + max(w, 3 * SP)) if not below else self._below_y_at(s, si, x, x + max(w, 3 * SP))
                    y = self._clear_text(s, si, below, x, x + w, y)
                    p.text(x, y, d.text, "Times-Italic" if d.italic else "Times-Roman", 10)
                elif d.kind == "dynamics":
                    w = text_width(d.text or "", "Times-BoldItalic", 12) + SP
                    y = self._clear_text(s, si, True, x, x + max(w, 1.5 * SP), self._below_y_at(s, si, x, x + max(w, 3 * SP)))
                    p.text(x, y, d.text, "Times-BoldItalic", 12)
                elif d.kind == "tempo":
                    self._tempo_mark(p, x, above_y, d)
                elif d.kind == "rehearsal":
                    w = text_width(d.text, "Times-Bold", 12)
                    p.text(x, above_y, d.text, "Times-Bold", 12)
                    for (xa, ya, xb, yb) in ((x - 2, above_y - 11, x + w + 2, above_y - 11), (x - 2, above_y + 3, x + w + 2, above_y + 3),
                                             (x - 2, above_y - 11, x - 2, above_y + 3), (x + w + 2, above_y - 11, x + w + 2, above_y + 3)):
                        p.line(xa, ya, xb, yb, 0.6)
                elif d.kind in ("segno", "coda"):
                    p.text(x, above_y, d.kind.capitalize(), "Times-BoldItalic", 11)
                elif d.kind == "pedal":
                    p.text(x, self._below_y_at(s, si, x, x + 3 * SP), "Ped." if d.text in ("start", "change") else "*" if d.text == "stop" else "", "Times-BoldItalic", 10)
                elif d.kind == "wedge":
                    typ, num = d.value
                    k = (si, num)
                    if typ in ("crescendo", "diminuendo"):
                        self._wedges[k] = (typ, x, s)
                    elif typ == "stop" and k in self._wedges:
                        typ0, x0, s0 = self._wedges.pop(k)
                        x1 = col.x + 0.5 * SP
                        if s0 is not s:
                            x0 = s.x0 + s.header
                        if x1 - x0 > 1.5 * SP:
                            yc, hh = self._below_y_at(s, si, x0, x1 + 0.7 * SP) - 1.0 * SP, 0.7 * SP
                            if typ0 == "crescendo":
                                p.line(x0, yc, x1, yc - hh, 0.6); p.line(x0, yc, x1, yc + hh, 0.6)
                            else:
                                p.line(x0, yc - hh, x1, yc, 0.6); p.line(x0, yc + hh, x1, yc, 0.6)

    def _clear_text(self, s, si, below: bool, x0: float, x1: float, y: float) -> float:
        """y for a text from x0 to x1 that does not overprint the texts already beside the
        staff on that side: a line further out while it would."""
        placed = self._text_boxes.setdefault((id(s), si, below), [])
        step = 12.0 if below else -12.0
        while any(a < x1 and x0 < b and abs(y - yy) < 11 for a, b, yy in placed):
            y += step
        placed.append((x0, x1, y))
        return y

    def _chord_y(self, s, si) -> float:
        return s.y[si] + self._metrics(s, si)["chord_y"]

    def _above_y(self, s, si) -> float:
        return s.y[si] + self._metrics(s, si)["above_y"]

    def _below_y(self, s, si) -> float:
        return s.y[si] + self._metrics(s, si)["below_y"]

    def _chord_text(self, p: Page, x: float, y: float, text: str):
        """A chord symbol: letters in Times, sharps and flats drawn as music symbols."""
        size = CHORD_SIZE
        for ch in text:
            if ch in "♯♭𝄪𝄫":
                alter = {"♯": 1, "♭": -1, "𝄪": 2, "𝄫": -2}[ch]
                g = G.ACCIDENTALS[alter]
                k = 0.62
                self._glyph(p, g, x + g.width * SP * k + 0.5, y - 0.45 * size, k)
                x += g.width * SP * k + 1.2
            else:
                p.text(x, y, ch, TEXT_FONT, size)
                x += text_width(ch, TEXT_FONT, size)

    def _tempo_mark(self, p, x, y, d):
        unit, dots = d.value
        g = {"half": G.HALF, "whole": G.WHOLE}.get(unit, G.BLACK)
        k = 0.7
        hx, hy = x + 0.6 * SP, y - 0.3 * SP
        self._glyph(p, g, hx, hy, k)
        if unit != "whole":
            p.line(hx + 0.38 * SP, hy, hx + 0.38 * SP, hy - 2.6 * SP, 0.6)
            nf = self._flags(unit)
            if nf:
                self._glyph(p, G.flag(nf, True), hx + 0.36 * SP, hy - 2.6 * SP, k)
        xx = hx + 1.3 * SP
        for _ in range(dots):
            p.ellipse(xx, hy, 0.16 * SP, 0.16 * SP)
            xx += 0.5 * SP
        if d.text:
            p.text(xx + 0.3 * SP, y, f"= {d.text}", TEXT_FONT, 10)

    def _draw_octave_lines(self, p, s: System):
        for si, b0, t0, b1, t1, shift in self._ottava_spans:
            if si not in s.staves:
                continue
            if b1 < s.bars[0] or b0 > s.bars[-1]:
                continue
            bl0 = self.bar_layouts[max(b0, s.bars[0])]
            x0 = (bl0.col_at[t0].x if b0 >= s.bars[0] and t0 in bl0.col_at else s.x0 + s.header) - 0.5 * SP
            if b1 <= s.bars[-1]:
                bl1 = self.bar_layouts[b1]
                x1 = (bl1.col_at[t1].x if t1 is not None and t1 in bl1.col_at else bl1.x + bl1.w) + 0.6 * SP
                hook = True
            else:
                x1, hook = s.x1 - s.courtesy - 0.5 * SP, False
            label = ("8va" if shift == -7 else "15ma") if shift < 0 else ("8vb" if shift == 7 else "15mb")
            above = shift < 0
            m = self._metrics(s, si)
            y = s.y[si] + (m.get("octave_y", m["chord_y"]) if above else m.get("octave_below_y", m["below_y"]))
            p.text(x0, y, label if b0 >= s.bars[0] else f"({label[:-2]})", "Times-BoldItalic", 9)
            xs = x0 + text_width(label, "Times-BoldItalic", 9) + 1.5
            p.line(xs, y - 3, x1, y - 3, 0.5, dash=(3, 2.5))
            if hook:
                p.line(x1, y - 3, x1, y - 3 + (4 if above else -4), 0.5)

    def _draw_ties_and_slurs(self, systems: list[System]):
        """Ties to the next note of the same pitch; slurs between their start and stop."""
        for si, st in enumerate(self.staves):
            seq = []   # (bar, event) in time order for this staff
            for b in range(self.nbars):
                m = self._measure(st.part, b)
                if m:
                    seq += [(b, e) for e in sorted(m.events, key=lambda e: e.onset) if e.staff == st.number and not e.grace]
            for i, (b, e) in enumerate(seq):
                for n in e.notes:
                    if not n.tie_start or id(e) not in self._heads:
                        continue
                    nxt = next(((b2, e2) for b2, e2 in seq[i + 1:] if e2.voice == e.voice and e2.onset + b2 * 1000 > e.onset + b * 1000
                                and any(n2.pitch.midi == n.pitch.midi for n2 in e2.notes)), None)
                    self._tie(e, n, nxt[1] if nxt else None)
            open_slurs: dict[str, tuple] = {}
            for b, e in seq:
                for num in e.slur_stop:
                    if num in open_slurs:
                        self._slur(open_slurs.pop(num), e)
                for num, place in e.slur_start:
                    open_slurs[num] = (e, place)

    def _tie(self, e: Event, n, e2: Event | None):
        s, si, b, up = self._event_place[id(e)]
        h = self._heads[id(e)]
        y = self._ypos(s, si, self._pos(b, si, e, n))
        below = up
        if len(e.notes) > 1:
            below = n.pitch.diatonic <= sorted(x.pitch.diatonic for x in e.notes)[len(e.notes) // 2 - (1 if len(e.notes) % 2 == 0 else 0)]
        dy = 0.55 * SP if below else -0.55 * SP
        x0 = h[4] + 0.7 * SP
        page = self.pages[s.page]
        if e2 is not None and id(e2) in self._event_place:
            s2 = self._event_place[id(e2)][0]
            x1 = self._heads[id(e2)][4] - 0.7 * SP
            if s2 is s:
                self._arc(page, x0, y + dy, x1, y + dy, below, color=None)
                return
            self._arc(page, x0, y + dy, s.x1 - 0.3 * SP, y + dy, below)
            s2_, si2, b2, _ = self._event_place[id(e2)]
            y2 = self._ypos(s2, si2, self._pos(b2, si2, e2, n))
            self._arc(self.pages[s2.page], s2.x0 + s2.header - 1.0 * SP, y2 + dy, x1, y2 + dy, below)
        else:
            self._arc(page, x0, y + dy, x0 + 2.5 * SP, y + dy, below)

    def _arc(self, p: Page, x0, y0, x1, y1, below: bool, color=None, height: float | None = None):
        L = max(x1 - x0, 1.0)
        h = height if height is not None else min(0.5 * SP + L * 0.06, 1.6 * SP)
        d = 1 if below else -1
        pts = []
        for k in range(13):
            t = k / 12
            x = x0 + (x1 - x0) * t
            yy = y0 + (y1 - y0) * t + d * h * 4 * t * (1 - t)
            pts.append((x, yy, 0.02 * SP + 0.32 * SP * 4 * t * (1 - t)))
        poly = G.brush([(x, y, w) for x, y, w in pts], 2)
        p.polygon(poly, color=color)

    def _slur(self, start: tuple, e2: Event):
        e, place = start
        if id(e) not in self._event_place or id(e2) not in self._event_place:
            return
        s, si, b, up = self._event_place[id(e)]
        s2, si2, b2, up2 = self._event_place[id(e2)]
        above = place == "above" or (place != "below" and not up)
        h1, h2 = self._heads[id(e)], self._heads[id(e2)]
        def end_y(h, sys_, si_, up_, eid):
            stem_x, near_y, far_y, scale, x, color, typ = h
            if above == up_ and typ not in ("whole", "breve"):
                # on the stem side: past the stem's end (a slur crossing the stem hides the
                # chord from a reader)
                tip = self._stem_end(sys_, si_, near_y, up_, scale, sys_.y[si_] + 2 * SP)
                bid = self._beam_of.get(eid)
                if bid in self._beam_y:
                    ya, yb, xa, xb, _ = self._beam_y[bid]
                    tip = ya + (yb - ya) * (stem_x - xa) / max(xb - xa, 1)
                return tip - 0.6 * SP if above else tip + 0.6 * SP
            return (min(near_y, far_y) - 1.0 * SP) if above else (max(near_y, far_y) + 1.0 * SP)
        y0 = end_y(h1, s, si, up, id(e))
        if s2 is s:
            y1 = end_y(h2, s, si, up2, id(e2))
            x0, x1 = h1[4], h2[4]
            # clear the notes in between
            inner = [(k, v[3]) for k, v in self._event_place.items() if v[0] is s and v[1] == si
                     and x0 < self._heads[k][4] < x1]
            h = 1.2 * SP + (x1 - x0) * 0.04
            for k, up_k in inner:
                hh = self._heads[k]
                yy = end_y(hh, s, si, up_k, k)      # (their stems too, on the slur's side)
                t = (hh[4] - x0) / max(x1 - x0, 1)
                lin = y0 + (y1 - y0) * t
                need = (lin - yy) if above else (yy - lin)
                h = max(h, need / max(4 * t * (1 - t), 0.3))
            # deeper than 3 spaces: the whole slur moves out instead (no closer anywhere)
            deep = min(h, 8 * SP) - 3.0 * SP
            if deep > 0:
                y0, y1 = (y0 - deep, y1 - deep) if above else (y0 + deep, y1 + deep)
            self._arc(self.pages[s.page], x0, y0, x1, y1, not above, height=min(h, 3.0 * SP))
        else:
            self._arc(self.pages[s.page], h1[4], y0, s.x1 - 0.5 * SP, y0, not above)
            y1 = end_y(h2, s2, si2, up2, id(e2))
            self._arc(self.pages[s2.page], s2.x0 + s2.header, y1, h2[4], y1, not above)


def engrave(score: Score, hide_empty: bool = False) -> Engraving:
    e = Engraver(score, hide_empty)
    e._heads, e._event_place, e._beam_y, e._beam_of = {}, {}, {}, {}
    e._lyric_pending, e._last_note_x, e._lyric_nums, e._metric_cache, e._wedges = {}, {}, {}, {}, {}
    e._text_boxes = {}
    e.drawn = {}
    e._prepare_ottavas()
    # _draw_stem_flag needs the staff being drawn
    orig = e._draw_staff_bar

    def staff_bar(p, s, b, si):
        e._cur_staff = (s, si)
        orig(p, s, b, si)
    e._draw_staff_bar = staff_bar
    return e.layout()
