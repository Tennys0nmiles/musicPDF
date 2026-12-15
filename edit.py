"""Hand corrections to a score as read: what the review page's editor shows of a bar, and
the changes it asks for, made to the MusicXML.

A bar is shown part by part, staff by staff, voice by voice: each note (or rest) with its
pitch, its length, its lyrics. A note is addressed by its place among the bar's <note>
elements in its part. Changes keep the other voices in time: a note made longer or shorter
moves the <backup> after its voice by as much.

    view = bar(xml, 12)                       # bar 13, for the editor
    xml = apply(xml, [{"op": "pitch", "part": 0, "bar": 12, "note": 3, "step": "F", "alter": 1, "octave": 4}])
"""
import copy, math, re
import xml.etree.ElementTree as ET
from fractions import Fraction

TYPES = {"whole": Fraction(4), "half": Fraction(2), "quarter": Fraction(1), "eighth": Fraction(1, 2),
         "16th": Fraction(1, 4), "32nd": Fraction(1, 8), "64th": Fraction(1, 16), "breve": Fraction(8)}
BEAMS = {"eighth": 1, "16th": 2, "32nd": 3, "64th": 4}   # beams a note of each length takes
STEPS = "CDEFGAB"
FLAGGED = "#E0201B"   # (fixup.FLAG_COLOR: the red of bars the reader was unsure of)
# Children of <note>, in the order MusicXML wants them
NOTE_ORDER = ["grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument", "footnote",
              "level", "voice", "type", "dot", "accidental", "time-modification", "stem", "notehead",
              "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen"]


class EditError(ValueError):
    pass


# ---------------------------------------------------------------- reading

def _parts(root: ET.Element) -> list[ET.Element]:
    return root.findall("part")


def _measure(root: ET.Element, part: int, bar: int) -> ET.Element:
    parts = _parts(root)
    if not 0 <= part < len(parts):
        raise EditError(f"no part {part}")
    ms = parts[part].findall("measure")
    if not 0 <= bar < len(ms):
        raise EditError(f"no bar {bar + 1}")
    return ms[bar]


def _notes(m: ET.Element) -> list[ET.Element]:
    return [el for el in m if el.tag == "note"]


def _context(part: ET.Element, bar: int) -> dict:
    """Divisions, meter and clefs in force at the start of `bar`, and the bar's own."""
    ctx = {"divisions": 1, "time": None, "clefs": {}, "key": 0}
    for i, m in enumerate(part.findall("measure")):
        for a in m.findall("attributes"):
            if a.findtext("divisions"):
                ctx["divisions"] = int(a.findtext("divisions"))
            t = a.find("time")
            if t is not None and t.findtext("beats") and t.findtext("beat-type"):
                try:
                    ctx["time"] = (int(t.findtext("beats").split("+")[0]), int(t.findtext("beat-type")))
                except ValueError:
                    pass
            for c in a.findall("clef"):
                ctx["clefs"][c.get("number", "1")] = (c.findtext("sign", "G"), int(c.findtext("line") or 2))
            if a.findtext("key/fifths"):
                try:
                    ctx["key"] = int(a.findtext("key/fifths"))
                except ValueError:
                    pass
        if i == bar:
            break
    return ctx


def _pitch_of(n: ET.Element) -> dict | None:
    p = n.find("pitch")
    if p is None:
        return None
    return {"step": p.findtext("step", "C"), "alter": round(float(p.findtext("alter") or 0)),
            "octave": int(p.findtext("octave", "4"))}


def _length(n: ET.Element, divisions: int) -> Fraction:
    return Fraction(int(n.findtext("duration") or 0), divisions)


def _type_of(n: ET.Element, divisions: int) -> tuple[str, int]:
    """The note's written length: its <type> and dots, else from its duration."""
    if n.findtext("type"):
        return n.findtext("type"), len(n.findall("dot"))
    q = _length(n, divisions)
    tm = n.find("time-modification")
    if tm is not None:
        q = q * int(tm.findtext("actual-notes", "3")) / int(tm.findtext("normal-notes", "2"))
    for name, base in sorted(TYPES.items(), key=lambda kv: -kv[1]):
        for dots in (0, 1, 2):
            if q == base * (2 - Fraction(1, 2 ** dots)):
                return name, dots
    return "quarter", 0


def bar(xml: bytes, index: int, flagged=()) -> dict:
    """What the editor shows of bar `index` (0-based): every part's staves and voices with
    their notes, the bar's words, and whether each voice fills the bar."""
    root = ET.fromstring(xml)
    parts = _parts(root)
    names = {sp.get("id"): (sp.findtext("part-name") or "").strip() for sp in root.iter("score-part")}
    out = {"bar": index, "flagged": index + 1 in set(flagged), "parts": [], "words": []}
    for pi, part in enumerate(parts):
        ms = part.findall("measure")
        if index >= len(ms):
            continue
        m = ms[index]
        if pi == 0:
            out["number"] = m.get("number", str(index + 1))
        ctx = _context(part, index)
        div = ctx["divisions"]
        expected = None
        if ctx["time"] and m.get("implicit") != "yes":
            beats, beat_type = ctx["time"]
            expected = Fraction(beats * 4, beat_type)
        voices: dict[tuple[str, str], dict] = {}
        pos, last = Fraction(0), None
        k = -1
        for el in m:
            if el.tag == "backup":
                pos -= Fraction(int(el.findtext("duration") or 0), div)
                continue
            if el.tag == "forward":
                pos += Fraction(int(el.findtext("duration") or 0), div)
                continue
            if el.tag != "note":
                continue
            k += 1
            grace = el.find("grace") is not None
            chord = el.find("chord") is not None
            staff, voice = el.findtext("staff", "1"), el.findtext("voice", "1")
            onset = last if chord and last is not None else pos
            length = Fraction(0) if grace else _length(el, div)
            typ, dots = _type_of(el, div)
            tm = el.find("time-modification")
            rest = el.find("rest")
            v = voices.setdefault((staff, voice), {"staff": int(staff) if staff.isdigit() else 1, "voice": voice,
                                                   "end": Fraction(0), "notes": []})
            v["notes"].append({
                "note": k, "chord": chord, "grace": grace, "rest": rest is not None,
                "whole_bar": rest is not None and rest.get("measure") == "yes",
                "pitch": _pitch_of(el), "type": typ, "dots": dots,
                "tuplet": f"{tm.findtext('actual-notes', '3')}:{tm.findtext('normal-notes', '2')}" if tm is not None else None,
                "onset": float(onset), "tied": any(t.get("type") == "start" for t in el.findall("tie")),
                "unsure": el.get("color") is not None,
                "lyrics": [{"number": ly.get("number", "1"), "text": "".join(t.text or "" for t in ly.findall("text")),
                            "syllabic": ly.findtext("syllabic") or "single"} for ly in el.findall("lyric")],
            })
            if not chord:
                last = onset
                if not grace:
                    pos = onset + length
                    v["end"] = max(v["end"], pos)
        for w_i, w in enumerate(m.iter("words")):
            out["words"].append({"part": pi, "index": w_i, "text": w.text or ""})
        staves = {}
        for (staff, voice), v in sorted(voices.items(), key=lambda kv: (kv[1]["staff"], kv[0][1])):
            v["length"] = float(v.pop("end"))
            v["expected"] = float(expected) if expected is not None else None
            staves.setdefault(v["staff"], []).append(v)
        clefs = {s: {"sign": c[0], "line": c[1]} for s, c in ctx["clefs"].items()}
        out["parts"].append({"part": pi, "name": names.get(part.get("id"), "") or f"Part {pi + 1}", "key": ctx["key"],
                             "staves": [{"staff": s, "clef": clefs.get(str(s), {"sign": "G", "line": 2}),
                                         "voices": vs} for s, vs in sorted(staves.items())]})
    return out


# ---------------------------------------------------------------- texts

TEXT_FIELDS = ("title", "subtitle", "composer", "lyricist")


def texts(xml: bytes) -> dict:
    """The score's title, subtitle, composer and lyricist as the engraver prints them."""
    root = ET.fromstring(xml)
    out = {f: "" for f in TEXT_FIELDS}
    for c in root.findall("credit"):
        t = c.findtext("credit-type") or ""
        if t in out and not out[t]:
            out[t] = " ".join((w.text or "").strip() for w in c.findall("credit-words")).strip()
    if not out["title"]:
        out["title"] = (root.findtext("work/work-title") or root.findtext("movement-title") or "").strip()
    if not out["composer"]:
        for c in root.findall("identification/creator"):
            if c.get("type") == "composer" and c.text:
                out["composer"] = c.text.strip()
                break
    return out


def _set_text(root: ET.Element, field: str, text: str):
    if field not in TEXT_FIELDS:
        raise EditError(f"no text {field}")
    text = text.strip()
    credits = [c for c in root.findall("credit") if (c.findtext("credit-type") or "") == field]
    if credits:
        for c in credits[1:]:
            root.remove(c)
        c = credits[0]
        if not text:
            root.remove(c)
        else:
            ws = c.findall("credit-words")
            ws[0].text = text
            for w in ws[1:]:
                c.remove(w)
    elif text:
        c = ET.Element("credit", {"page": "1"})
        ET.SubElement(c, "credit-type").text = field
        ET.SubElement(c, "credit-words").text = text
        # credits come after <defaults> (or <identification>, <work>...) and before <part-list>
        pl = root.find("part-list")
        root.insert(list(root).index(pl) if pl is not None else len(root), c)
    if field == "title":
        for tag in ("work/work-title", "movement-title"):
            el = root.find(tag)
            if el is not None:
                el.text = text
    if field == "composer":
        for cr in root.findall("identification/creator"):
            if cr.get("type") == "composer":
                cr.text = text


# ---------------------------------------------------------------- changes

def _place(n: ET.Element, el: ET.Element):
    """Put a child into a <note> where MusicXML's order wants it."""
    rank = NOTE_ORDER.index(el.tag) if el.tag in NOTE_ORDER else len(NOTE_ORDER)
    for i, c in enumerate(n):
        if (NOTE_ORDER.index(c.tag) if c.tag in NOTE_ORDER else len(NOTE_ORDER)) > rank:
            n.insert(i, el)
            return
    n.append(el)


def _set_pitch(n: ET.Element, step: str, alter: int, octave: int):
    step = str(step).upper()
    if step not in STEPS or not -2 <= int(alter) <= 2 or not 0 <= int(octave) <= 9:
        raise EditError("not a pitch")
    p = n.find("pitch")
    if p is None:
        r = n.find("rest")
        if r is not None:
            n.remove(r)
        p = ET.Element("pitch")
        _place(n, p)
    for c in list(p):
        p.remove(c)
    ET.SubElement(p, "step").text = step
    if int(alter):
        ET.SubElement(p, "alter").text = str(int(alter))
    ET.SubElement(p, "octave").text = str(int(octave))
    acc = n.find("accidental")   # the engraver shows the accidentals the key and bar call for
    if acc is not None:
        n.remove(acc)


def _chord_of(m: ET.Element, n: ET.Element) -> list[ET.Element]:
    """The note and the chord notes that follow it (n must head the chord)."""
    els = list(m)
    i = els.index(n)
    out = [n]
    for el in els[i + 1:]:
        if el.tag == "note" and el.find("chord") is not None:
            out.append(el)
        else:
            break
    return out


def _head(m: ET.Element, n: ET.Element) -> ET.Element:
    els = list(m)
    i = els.index(n)
    while i > 0 and els[i].find("chord") is not None:
        i -= 1
    return els[i]


def _scale_part(part: ET.Element, k: int):
    """Multiply the part's divisions (and every duration) by k, for a length its divisions
    cannot spell."""
    for el in part.iter():
        if el.tag in ("divisions", "duration") and el.text and el.text.strip().isdigit():
            el.text = str(int(el.text) * k)
        elif el.tag == "offset" and el.text and el.text.strip().lstrip("-").isdigit():
            el.text = str(int(el.text) * k)


def _shift_after(m: ET.Element, n: ET.Element, delta: int):
    """The note n's voice got `delta` longer: keep what comes after it in the other voices
    in time (the <backup> that ends its voice, or a <forward> gap in it)."""
    if not delta:
        return
    els = list(m)
    voice = n.findtext("voice", "1")
    for el in els[els.index(n) + 1:]:
        if el.tag == "backup":
            d = el.find("duration")
            d.text = str(max(int(d.text or 0) + delta, 0))
            return
        if el.tag == "forward" and el.findtext("voice", voice) == voice:
            d = el.find("duration")
            left = int(d.text or 0) - delta
            if left > 0:
                d.text = str(left)
                return
            if left == 0:
                m.remove(el)
                return
            m.remove(el)
            delta = -left
        if el.tag == "note" and el.find("chord") is None and el.findtext("voice", "1") != voice:
            return   # (voices written one after another without a backup)


def _set_length(part: ET.Element, m: ET.Element, n: ET.Element, typ: str, dots: int, divisions: int):
    if typ not in TYPES or not 0 <= int(dots) <= 3:
        raise EditError("not a note length")
    head = _head(m, n)
    chord = _chord_of(m, head)
    q = TYPES[typ] * (2 - Fraction(1, 2 ** int(dots)))
    tm = head.find("time-modification")
    if tm is not None:
        q = q * int(tm.findtext("normal-notes", "2")) / int(tm.findtext("actual-notes", "3"))
    units = q * divisions
    if units.denominator != 1:
        k = units.denominator
        _scale_part(part, k)
        divisions *= k
        units *= k
    old = int(head.findtext("duration") or 0)
    for c in chord:
        if c.find("grace") is None:
            d = c.find("duration")
            if d is None:
                d = ET.Element("duration")
                _place(c, d)
            d.text = str(int(units))
        t = c.find("type")
        if t is None:
            t = ET.Element("type")
            _place(c, t)
        t.text = typ
        for dot in c.findall("dot"):
            c.remove(dot)
        for _ in range(int(dots)):
            _place(c, ET.Element("dot"))
        r = c.find("rest")
        if r is not None and r.get("measure") == "yes":
            del r.attrib["measure"]
    if head.find("grace") is None:
        _shift_after(m, chord[-1], int(units) - old)
    _rebeam(m)


def _rest_to_note(m: ET.Element, n: ET.Element, clef: tuple[str, int]):
    """A rest made a note: on the staff's middle line unless a pitch is given."""
    middle = {"G": ("B", 4), "F": ("D", 3), "C": ("C", 4)}.get(clef[0], ("B", 4))
    _set_pitch(n, *(middle[0], 0, middle[1]))


def _note_to_rest(m: ET.Element, n: ET.Element):
    for tag in ("pitch", "unpitched", "accidental", "stem", "notehead", "beam", "tie"):
        for c in n.findall(tag):
            n.remove(c)
    for nt in n.findall("notations"):
        for c in list(nt):
            if c.tag in ("tied", "slur", "articulations", "technical", "arpeggiate"):
                nt.remove(c)
        if not len(nt):
            n.remove(nt)
    _place(n, ET.Element("rest"))
    _rebeam(m)


def _delete(m: ET.Element, n: ET.Element):
    """A chord's note goes; a lone note becomes a rest of its length (the voice keeps time)."""
    head = _head(m, n)
    chord = _chord_of(m, head)
    if n.find("rest") is not None:
        raise EditError("a rest is deleted by making it longer or shorter, or turned into a note")
    if len(chord) == 1:
        _note_to_rest(m, n)
        return
    if n is head:   # the next chord note takes over as the head: give the head its pitch
        nxt = chord[1]
        for tag in ("pitch", "accidental", "tie"):
            for c in n.findall(tag):
                n.remove(c)
            for c in nxt.findall(tag):
                _place(n, copy.deepcopy(c))
        m.remove(nxt)
    else:
        m.remove(n)


def _add_chord_note(m: ET.Element, n: ET.Element, step: str, alter: int, octave: int):
    head = _head(m, n)
    if head.find("rest") is not None:
        raise EditError("a rest has no chord")
    chord = _chord_of(m, head)
    new = copy.deepcopy(head)
    for tag in ("lyric", "beam", "notations", "accidental", "tie", "chord"):
        for c in new.findall(tag):
            new.remove(c)
    _place(new, ET.Element("chord"))
    _set_pitch(new, step, alter, octave)
    els = list(m)
    m.insert(els.index(chord[-1]) + 1, new)


def _rebeam(m: ET.Element):
    """Beams after lengths changed: groups keep their members while those are still eighths
    or shorter; each group's beams (and hooks) are worked out again from its notes'
    lengths. A note left alone in its group gets a flag instead."""
    heads: dict[str, list[ET.Element]] = {}
    for el in m:
        if el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
            heads.setdefault(el.findtext("voice", "1"), []).append(el)
    for notes in heads.values():
        groups, cur = [], []
        for n in notes:
            b1 = next((b.text for b in n.findall("beam") if b.get("number", "1") == "1"), None)
            ok = n.find("rest") is None and n.findtext("type") in BEAMS
            if b1 is None or b1 == "begin" or not ok:
                if cur:
                    groups.append(cur)
                cur = []
            if b1 is not None and ok:
                cur.append(n)
            elif b1 is not None:
                for b in n.findall("beam"):   # no longer beamable
                    n.remove(b)
            if b1 == "end" and cur:
                groups.append(cur)
                cur = []
        if cur:
            groups.append(cur)
        for g in groups:
            _beam_group(m, g)


def _beam_group(m: ET.Element, g: list[ET.Element]):
    for n in g:
        for c in _chord_of(m, n):
            for b in c.findall("beam"):
                c.remove(b)
    if len(g) < 2:
        return
    levels = [BEAMS[n.findtext("type")] for n in g]
    marks: list[list[tuple[int, str]]] = [[] for _ in g]
    for level in range(1, max(levels) + 1):
        k = 0
        while k < len(g):
            if levels[k] < level:
                k += 1
                continue
            j = k
            while j + 1 < len(g) and levels[j + 1] >= level:
                j += 1
            if j > k:
                marks[k].append((level, "begin"))
                for x in range(k + 1, j):
                    marks[x].append((level, "continue"))
                marks[j].append((level, "end"))
            else:
                marks[k].append((level, "forward hook" if k == 0 else "backward hook"))
            k = j + 1
    for n, ms in zip(g, marks):
        for level, text in ms:
            b = ET.Element("beam", {"number": str(level)})
            b.text = text
            _place(n, b)


def _set_lyric(n: ET.Element, number: str, text: str, syllabic: str | None):
    number = str(number or "1")
    ly = next((x for x in n.findall("lyric") if x.get("number", "1") == number), None)
    text = text.strip()
    if not text:
        if ly is not None:
            n.remove(ly)
        return
    if n.find("rest") is not None:
        raise EditError("a rest takes no lyric")
    if ly is None:
        ly = ET.Element("lyric", {"number": number})
        ET.SubElement(ly, "syllabic").text = "single"
        ET.SubElement(ly, "text")
        _place(n, ly)
    ts = ly.findall("text")
    ts[0].text = text
    for t in ts[1:]:   # (elided syllables: one text now)
        ly.remove(t)
    for el in ly.findall("elision"):
        ly.remove(el)
    if syllabic in ("single", "begin", "middle", "end"):
        s = ly.find("syllabic")
        if s is None:
            s = ET.Element("syllabic")
            ly.insert(0, s)
        s.text = syllabic


def _set_words(m: ET.Element, index: int, text: str):
    found = None
    for d in m.iter("direction"):
        for dt in d.findall("direction-type"):
            for w in dt.findall("words"):
                if index == 0:
                    found = (d, dt, w)
                index -= 1
    if found is None:
        raise EditError("no such words")
    d, dt, w = found
    text = text.strip()
    if text:
        w.text = text
        return
    dt.remove(w)
    if not len(dt):
        d.remove(dt)
    if d.find("direction-type") is None:
        for parent in m.iter():
            if d in list(parent):
                parent.remove(d)
                break


def _checked(root: ET.Element, index: int):
    """The reader's doubt about bar `index` cleared: its notes print black again."""
    for part in _parts(root):
        ms = part.findall("measure")
        if index < len(ms):
            for n in ms[index].iter("note"):
                if n.get("color"):
                    del n.attrib["color"]


def apply(xml: bytes, ops: list[dict]) -> bytes:
    """Make the changes `ops` (see the module's doc) to the score; EditError if one can't be."""
    root = ET.fromstring(xml)
    for op in ops:
        kind = op.get("op")
        if kind == "text":
            _set_text(root, op.get("field", ""), str(op.get("text", "")))
            continue
        if kind == "checked":
            _checked(root, int(op["bar"]))
            continue
        pi, bi = int(op.get("part", 0)), int(op.get("bar", -1))
        m = _measure(root, pi, bi)
        part = _parts(root)[pi]
        if kind == "words":
            _set_words(m, int(op.get("index", -1)), str(op.get("text", "")))
            continue
        notes = _notes(m)
        k = int(op.get("note", -1))
        if not 0 <= k < len(notes):
            raise EditError("no such note")
        n = notes[k]
        ctx = _context(part, bi)
        if kind == "pitch":
            _set_pitch(n, op["step"], int(op.get("alter", 0)), int(op["octave"]))
        elif kind == "length":
            _set_length(part, m, n, op["type"], int(op.get("dots", 0)), ctx["divisions"])
        elif kind == "rest":
            if _chord_of(m, _head(m, n)) != [n]:
                raise EditError("a chord's note is deleted, not made a rest")
            _note_to_rest(m, n)
        elif kind == "note":
            if n.find("rest") is None:
                raise EditError("that is a note already")
            if op.get("step"):
                _set_pitch(n, op["step"], int(op.get("alter", 0)), int(op["octave"]))
            else:
                _rest_to_note(m, n, ctx["clefs"].get(n.findtext("staff", "1"), ("G", 2)))
            if not n.findtext("type"):
                typ, dots = _type_of(n, ctx["divisions"])
                _place(n, ET.Element("type"))
                n.find("type").text = typ
                for _ in range(dots):
                    _place(n, ET.Element("dot"))
            r = n.find("rest")
            if r is not None:
                n.remove(r)
        elif kind == "delete":
            _delete(m, n)
        elif kind == "chord":
            _add_chord_note(m, n, op["step"], int(op.get("alter", 0)), int(op["octave"]))
        elif kind == "lyric":
            _set_lyric(n, op.get("number", "1"), str(op.get("text", "")), op.get("syllabic"))
        else:
            raise EditError(f"unknown change {kind!r}")
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)
