"""The score as the engraver and the synthesizer see it, read from MusicXML.

Times are Fractions of a quarter note from the start of the bar. Pitches keep their
spelling (step, alter, octave): the engraver needs it, the synthesizer only the MIDI number.
"""
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction

STEPS = "CDEFGAB"
PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
TYPES = {"maxima": 32, "long": 16, "breve": 8, "whole": 4, "half": 2, "quarter": 1, "eighth": Fraction(1, 2),
         "16th": Fraction(1, 4), "32nd": Fraction(1, 8), "64th": Fraction(1, 16), "128th": Fraction(1, 32)}


@dataclass
class Pitch:
    step: str
    alter: int
    octave: int

    @property
    def midi(self) -> int:
        return 12 * (self.octave + 1) + PC[self.step] + self.alter

    @property
    def diatonic(self) -> int:
        """Steps from C0: one per line or space on the staff."""
        return 7 * self.octave + STEPS.index(self.step)


@dataclass
class Note:
    pitch: Pitch
    tie_start: bool = False
    tie_stop: bool = False
    accidental: str | None = None   # an accidental the source asks to show ("sharp", "natural"...)
    color: str | None = None
    head: str = ""                  # notehead shape if not normal ("x", "slash", "diamond")
    index: int = -1                 # which of its measure's <note> elements it is (for the editor)


@dataclass
class Lyric:
    number: str
    text: str
    syllabic: str = "single"        # single, begin, middle, end
    extend: bool = False


@dataclass
class Event:
    """A chord (one or more notes) or a rest in one voice."""
    onset: Fraction
    duration: Fraction              # as played (tuplets included)
    type: str                       # whole, half, quarter, eighth...
    dots: int
    notes: list[Note]               # empty: a rest
    staff: int = 1
    voice: str = "1"
    grace: bool = False
    cue: bool = False
    measure_rest: bool = False
    stem: str | None = None         # up / down / none, if the source says
    beams: dict[int, str] = field(default_factory=dict)  # level -> begin/continue/end/forward hook/backward hook
    tuplet: tuple[int, int] | None = None                # (actual, normal) notes
    tuplet_start: bool = False
    tuplet_stop: bool = False
    tuplet_show: bool = True
    slur_start: list[tuple[str, str]] = field(default_factory=list)   # (number, placement)
    slur_stop: list[str] = field(default_factory=list)
    lyrics: list[Lyric] = field(default_factory=list)
    articulations: list[str] = field(default_factory=list)  # staccato, accent, tenuto, fermata
    color: str | None = None
    print_object: bool = True
    index: int = -1                 # which of its measure's <note> elements it starts with

    @property
    def rest(self) -> bool:
        return not self.notes


@dataclass
class Direction:
    onset: Fraction
    staff: int
    kind: str                       # words, dynamics, wedge, octave, tempo, segno, coda, rehearsal, pedal
    text: str = ""
    placement: str = "above"
    value: object = None            # wedge type, octave (type, size), tempo (beat unit, dots, per minute)
    sound_tempo: float | None = None
    italic: bool = True


@dataclass
class Harmony:
    onset: Fraction
    text: str                       # as printed: F♯m7/C♯
    root: tuple[str, int] | None = None
    staff: int = 1


@dataclass
class Measure:
    number: str
    events: list[Event] = field(default_factory=list)
    directions: list[Direction] = field(default_factory=list)
    harmonies: list[Harmony] = field(default_factory=list)
    clefs: dict[int, tuple[Fraction, str, int, int]] = field(default_factory=dict)  # staff -> (onset, sign, line, octave change)
    mid_clefs: list[tuple[Fraction, int, str, int, int]] = field(default_factory=list)  # clef changes inside the bar
    key: int | None = None           # fifths, if a key signature starts here
    time: tuple[int, int] | None = None
    time_symbol: str = ""            # common / cut
    left_bar: str = ""               # heavy-light (repeat start) ...
    right_bar: str = ""              # light-heavy, light-light...
    repeat_start: bool = False
    repeat_end: bool = False
    repeat_times: int = 2
    ending: tuple[str, str] | None = None   # (number, start/stop/discontinue)
    ending_stop: str = ""
    new_system: bool = False
    new_page: bool = False
    implicit: bool = False
    length: Fraction = Fraction(0)   # actual length (longest voice), quarters
    sound_tempo: float | None = None


@dataclass
class Part:
    id: str
    name: str
    abbreviation: str
    staves: int
    measures: list[Measure]


@dataclass
class Score:
    title: str = ""
    subtitle: str = ""
    composer: str = ""
    lyricist: str = ""
    other_credits: list[str] = field(default_factory=list)
    parts: list[Part] = field(default_factory=list)
    page: tuple[float, float, float] | None = None   # width, height, side margin, in staff spaces


# ------------------------------------------------------------------ chord symbols

KIND_TEXT = {"major": "", "minor": "m", "augmented": "+", "diminished": "dim", "dominant": "7",
             "major-seventh": "maj7", "minor-seventh": "m7", "diminished-seventh": "dim7",
             "augmented-seventh": "+7", "half-diminished": "m7♭5", "major-minor": "m(maj7)",
             "major-sixth": "6", "minor-sixth": "m6", "dominant-ninth": "9", "major-ninth": "maj9",
             "minor-ninth": "m9", "dominant-11th": "11", "major-11th": "maj11", "minor-11th": "m11",
             "dominant-13th": "13", "major-13th": "maj13", "minor-13th": "m13", "suspended-second": "sus2",
             "suspended-fourth": "sus4", "power": "5", "pedal": "ped", "none": "", "other": ""}
ACC = {-2: "𝄫", -1: "♭", 0: "", 1: "♯", 2: "𝄪"}


def harmony_text(h: ET.Element) -> tuple[str, tuple[str, int] | None]:
    root = h.find("root")
    kind = h.find("kind")
    ktext = kind.get("text") if kind is not None else None
    kval = (kind.text or "").strip() if kind is not None else ""
    if kval == "none" and (ktext or "").upper().startswith("N.C") or kval == "none" and root is None:
        return "N.C.", None
    if root is None:
        return "", None
    step = root.findtext("root-step", "C")
    alter = round(float(root.findtext("root-alter") or 0))
    s = step + ACC.get(alter, "")
    s += ktext if ktext is not None else KIND_TEXT.get(kval, "")
    if ktext is None:
        for d in h.findall("degree"):
            val, alt, typ = d.findtext("degree-value", ""), round(float(d.findtext("degree-alter") or 0)), d.findtext("degree-type", "add")
            s += ("add" if typ == "add" else "omit" if typ == "subtract" else "") + ACC.get(alt, "") + val
    b = h.find("bass")
    if b is not None:
        s += "/" + b.findtext("bass-step", "C") + ACC.get(round(float(b.findtext("bass-alter") or 0)), "")
    return s, (step, alter)


# ------------------------------------------------------------------ reading

def _credits(root: ET.Element, score: Score):
    by_type = {}
    for c in root.findall("credit"):
        t = c.findtext("credit-type") or ""
        words = " ".join((w.text or "").strip() for w in c.findall("credit-words")).strip()
        if words:
            by_type.setdefault(t, []).append(words)
    score.title = (by_type.pop("title", [""])[0] or root.findtext("work/work-title") or root.findtext("movement-title") or "").strip()
    score.subtitle = (by_type.pop("subtitle", [""])[0]).strip()
    score.composer = " ".join(by_type.pop("composer", [])).strip()
    score.lyricist = " ".join(by_type.pop("lyricist", [])).strip()
    score.other_credits = [w for t, ws in by_type.items() if t not in ("rights", "page number") for w in ws]
    if not score.composer:
        for c in root.findall("identification/creator"):
            if c.get("type") == "composer" and c.text:
                score.composer = c.text.strip()
    # the composer read twice, once as a subtitle: print it once, as the composer
    if score.subtitle and score.subtitle.casefold() == score.composer.casefold():
        score.subtitle = ""


def _type_of(duration: Fraction) -> tuple[str, int]:
    """Note type and dots for a plain duration (when the source gives none)."""
    for name, q in TYPES.items():
        for dots in range(3):
            if q * (2 - Fraction(1, 2 ** dots)) == duration:
                return name, dots
    return "quarter", 0


def read(xml: bytes | ET.Element) -> Score:
    root = ET.fromstring(xml) if isinstance(xml, (bytes, str)) else xml
    score = Score()
    _credits(root, score)
    d = root.find("defaults")
    if d is not None and d.find("page-layout/page-width") is not None:
        try:   # tenths: a staff space is 10
            score.page = (float(d.findtext("page-layout/page-width")) / 10, float(d.findtext("page-layout/page-height")) / 10,
                          float(d.findtext("page-layout/page-margins/left-margin") or 80) / 10)
        except (TypeError, ValueError):
            pass
    names = {}
    for sp in root.iter("score-part"):
        names[sp.get("id")] = (sp.findtext("part-name") or "", sp.findtext("part-abbreviation") or "")
    for part in root.findall("part"):
        name, abbr = names.get(part.get("id"), ("", ""))
        if part.find("measure/attributes/staves") is not None:
            staves = int(part.find("measure/attributes/staves").text)
        else:
            staves = max([int(s.text) for s in part.iter("staff") if (s.text or "").isdigit()] or [1])
        p = Part(part.get("id"), name.strip(), abbr.strip(), staves, [])
        divisions = 1
        for m in part.findall("measure"):
            meas = Measure(m.get("number", ""), implicit=m.get("implicit") == "yes")
            t, last_onset, end = Fraction(0), Fraction(0), Fraction(0)
            last_event: Event | None = None
            nk = -1   # <note> elements so far
            for el in m:
                tag = el.tag
                if tag == "print":
                    meas.new_system = el.get("new-system") == "yes"
                    meas.new_page = el.get("new-page") == "yes"
                elif tag == "attributes":
                    d = int(el.findtext("divisions") or 0)
                    divisions = d or divisions
                    k = el.find("key")
                    if k is not None and k.find("fifths") is not None:
                        meas.key = int(k.findtext("fifths"))
                    ti = el.find("time")
                    if ti is not None and ti.find("beats") is not None:
                        try:
                            meas.time = (int(ti.findtext("beats").split("+")[0]), int(ti.findtext("beat-type")))
                        except ValueError:
                            pass
                        meas.time_symbol = ti.get("symbol", "")
                    for c in el.findall("clef"):
                        staff = int(c.get("number", "1"))
                        clef = (c.findtext("sign", "G"), int(c.findtext("line") or {"G": 2, "F": 4, "C": 3}.get(c.findtext("sign", "G"), 2)),
                                int(c.findtext("clef-octave-change") or 0))
                        if t == 0:
                            meas.clefs[staff] = (t, *clef)
                        else:
                            meas.mid_clefs.append((t, staff, *clef))
                elif tag in ("backup", "forward"):
                    d = Fraction(int(el.findtext("duration") or 0), divisions)
                    t += -d if tag == "backup" else d
                    t = max(t, Fraction(0))
                elif tag == "note":
                    nk += 1
                    ev = _note(el, divisions, t, last_onset, last_event, nk)
                    if ev is None:   # a chord tone, added to the previous event
                        continue
                    if el.find("chord") is None:
                        last_onset = t
                        if not ev.grace:
                            t += ev.duration
                    meas.events.append(ev)
                    last_event = ev
                elif tag == "direction":
                    meas.directions += _direction(el, t, divisions)
                    snd = el.find("sound")
                    if snd is not None and snd.get("tempo") and meas.sound_tempo is None:
                        meas.sound_tempo = float(snd.get("tempo"))
                elif tag == "sound" and el.get("tempo") and meas.sound_tempo is None:
                    meas.sound_tempo = float(el.get("tempo"))
                elif tag == "harmony":
                    text, rootp = harmony_text(el)
                    off = Fraction(int(el.findtext("offset") or 0), divisions)
                    if text:
                        meas.harmonies.append(Harmony(t + off, text, rootp, int(el.findtext("staff") or 1)))
                elif tag == "barline":
                    _barline(el, meas)
                end = max(end, t)
            meas.length = end
            p.measures.append(meas)
        score.parts.append(p)
    return score


def _note(el: ET.Element, divisions: int, t: Fraction, last_onset: Fraction, last: "Event | None",
          index: int = -1) -> "Event | None":
    pitch = el.find("pitch")
    unpitched = el.find("unpitched")
    note = None
    if pitch is not None or unpitched is not None:
        if pitch is not None:
            pp = Pitch(pitch.findtext("step", "C"), round(float(pitch.findtext("alter") or 0)), int(pitch.findtext("octave", "4")))
        else:
            pp = Pitch(unpitched.findtext("display-step", "B"), 0, int(unpitched.findtext("display-octave", "4")))
        note = Note(pp, color=el.get("color"), index=index)
        for tie in el.findall("tie"):
            if tie.get("type") == "start":
                note.tie_start = True
            elif tie.get("type") == "stop":
                note.tie_stop = True
        for tie in el.iter("tied"):
            if tie.get("type") == "start":
                note.tie_start = True
            elif tie.get("type") == "stop":
                note.tie_stop = True
        acc = el.find("accidental")
        if acc is not None and acc.text:
            note.accidental = acc.text.strip()
        nh = el.findtext("notehead")
        if nh and nh not in ("normal", "none"):
            note.head = nh
    if el.find("chord") is not None and last is not None:
        if note:
            last.notes.append(note)
        return None
    grace = el.find("grace") is not None
    dur = Fraction(0) if grace else Fraction(int(el.findtext("duration") or 0), divisions)
    typ = el.findtext("type")
    dots = len(el.findall("dot"))
    rest = el.find("rest")
    tm = el.find("time-modification")
    tup = (int(tm.findtext("actual-notes", "3")), int(tm.findtext("normal-notes", "2"))) if tm is not None else None
    if not typ:
        if rest is not None and rest.get("measure") == "yes":
            typ, dots = "whole", 0
        else:
            plain = dur * Fraction(tup[0], tup[1]) if tup else dur
            typ, dots = _type_of(plain) if plain else ("eighth", 0)
    ev = Event(t, dur, typ, dots, [note] if note else [], int(el.findtext("staff") or 1), el.findtext("voice") or "1",
               grace=grace, cue=el.find("cue") is not None or el.find("type") is not None and el.find("type").get("size") == "cue",
               measure_rest=rest is not None and rest.get("measure") == "yes", stem=el.findtext("stem"),
               tuplet=tup, color=el.get("color"), print_object=el.get("print-object") != "no", index=index)
    for b in el.findall("beam"):
        ev.beams[int(b.get("number", "1"))] = (b.text or "").strip()
    for n in el.findall("notations"):
        for tp in n.findall("tuplet"):
            if tp.get("type") == "start":
                ev.tuplet_start = True
                ev.tuplet_show = tp.get("show-number") != "none"
            elif tp.get("type") == "stop":
                ev.tuplet_stop = True
        for s in n.findall("slur"):
            if s.get("type") == "start":
                ev.slur_start.append((s.get("number", "1"), s.get("placement", "")))
            elif s.get("type") == "stop":
                ev.slur_stop.append(s.get("number", "1"))
        f = n.find("fermata")
        if f is not None:
            ev.articulations.append("fermata-below" if f.get("type") == "inverted" else "fermata")
        for a in n.findall("articulations"):
            for x in a:
                ev.articulations.append(x.tag)
    for ly in el.findall("lyric"):
        text = "".join((x.text or "") for x in ly.findall("text"))
        if text or ly.find("extend") is not None:
            ev.lyrics.append(Lyric(ly.get("number", "1"), text, ly.findtext("syllabic") or "single",
                                   ly.find("extend") is not None))
    return ev


DYN = re.compile(r"^(p+|f+|m[pf]|sf+z?|fp|rfz?|sfp|fz)$")


def _direction(el: ET.Element, t: Fraction, divisions: int) -> list[Direction]:
    off = Fraction(int(el.findtext("offset") or 0), divisions)
    staff = int(el.findtext("staff") or 1)
    placement = el.get("placement", "above")
    out = []
    snd = el.find("sound")
    tempo = float(snd.get("tempo")) if snd is not None and snd.get("tempo") else None
    for dt in el.findall("direction-type"):
        for x in dt:
            d = None
            if x.tag == "words" and (x.text or "").strip():
                d = Direction(t + off, staff, "words", x.text.strip(), placement,
                              italic=x.get("font-style") == "italic")
            elif x.tag == "dynamics":
                txt = "".join(c.tag if c.tag != "other-dynamics" else (c.text or "") for c in x)
                d = Direction(t + off, staff, "dynamics", txt, el.get("placement", "below"))
            elif x.tag == "wedge":
                d = Direction(t + off, staff, "wedge", "", el.get("placement", "below"), value=(x.get("type"), x.get("number", "1")))
            elif x.tag == "octave-shift":
                d = Direction(t + off, staff, "octave", "", placement,
                              value=(x.get("type"), int(x.get("size", "8")), x.get("number", "1")))
            elif x.tag == "metronome":
                unit = x.findtext("beat-unit", "quarter")
                dots = len(x.findall("beat-unit-dot"))
                pm = x.findtext("per-minute", "")
                d = Direction(t + off, staff, "tempo", pm, "above", value=(unit, dots))
            elif x.tag in ("segno", "coda"):
                d = Direction(t + off, staff, x.tag, "", "above")
            elif x.tag == "rehearsal" and (x.text or "").strip():
                d = Direction(t + off, staff, "rehearsal", x.text.strip(), "above")
            elif x.tag == "pedal":
                d = Direction(t + off, staff, "pedal", x.get("type", ""), "below")
            if d:
                d.sound_tempo = tempo
                out.append(d)
    if not out and tempo is not None:
        out.append(Direction(t + off, staff, "sound", "", "above", sound_tempo=tempo))
    return out


def _barline(el: ET.Element, meas: Measure):
    loc = el.get("location", "right")
    style = el.findtext("bar-style", "")
    rep = el.find("repeat")
    if loc == "left":
        meas.left_bar = style
        if rep is not None and rep.get("direction") == "forward":
            meas.repeat_start = True
    else:
        meas.right_bar = style
        if rep is not None and rep.get("direction") == "backward":
            meas.repeat_end = True
            meas.repeat_times = int(rep.get("times") or 2)
    e = el.find("ending")
    if e is not None:
        if e.get("type") == "start":
            meas.ending = (e.get("number", "1"), "start")
        else:
            meas.ending_stop = e.get("type", "stop")
