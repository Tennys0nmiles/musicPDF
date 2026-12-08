"""Transposing a MusicXML score: notes, key signatures and chord symbols.

An interval is a number of letter names (diatonic steps) and a number of semitones:
G major -> A major is one letter up and two semitones up, so F♯ becomes G♯ (not A♭).
Each passage is spelled in its new key: the key signature moves around the circle of
fifths, and where it would pass 7 sharps or flats it is respelled (G♯ major, 8 sharps,
becomes A♭ major), the notes in that passage with it. A double sharp or flat left over is
respelled as the neighbouring letter (F𝄪 -> G).
"""
import copy
import xml.etree.ElementTree as ET

import keynames

STEPS = "CDEFGAB"
PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
MAJOR_TONIC = {-7: "Cb", -6: "Gb", -5: "Db", -4: "Ab", -3: "Eb", -2: "Bb", -1: "F", 0: "C",
               1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F#", 7: "C#"}
ACC_NAMES = {-2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp"}


def wrap_key(fifths: int) -> int:
    """A key signature in -7..7 (an enharmonic key past 7 sharps or flats)."""
    while fifths > 7:
        fifths -= 12
    while fifths < -7:
        fifths += 12
    return fifths


def letters(src_key: int, dst_key: int, semitones: int) -> int:
    """Letter names the music moves by from key src to key dst: the tonic's move, taken in
    the octave that fits the semitones (G -> G♭ by 11 semitones up: 7 letters, a diminished
    octave; by 1 down: 0 letters)."""
    base = (STEPS.index(MAJOR_TONIC[dst_key][0]) - STEPS.index(MAJOR_TONIC[src_key][0])) % 7
    target = semitones * 7 / 12
    return min((base + 7 * k for k in range(-3, 3)), key=lambda d: (abs(d - target), d * semitones < 0))


def move(step: str, alter: int, octave: int, steps: int, semitones: int) -> tuple[str, int, int]:
    """A spelled pitch moved by `steps` letters and `semitones` semitones."""
    i = STEPS.index(step) + steps
    new_step, new_oct = STEPS[i % 7], octave + i // 7
    before = 12 * octave + PC[step] + alter + semitones
    alt = before - (12 * new_oct + PC[new_step])
    # Past a double sharp/flat: the neighbouring letter (keeps the pitch).
    while alt > 2 or alt == 2:
        i += 1
        new_step, new_oct = STEPS[i % 7], octave + i // 7
        alt = before - (12 * new_oct + PC[new_step])
    while alt < -2 or alt == -2:
        i -= 1
        new_step, new_oct = STEPS[i % 7], octave + i // 7
        alt = before - (12 * new_oct + PC[new_step])
    return new_step, alt, new_oct


def _opening_key(part: ET.Element, fifths: int):
    """Write out the opening key signature if the part leaves it implicit (C major often
    has none), so that it can change."""
    first = part.find("measure")
    if first is None:
        return
    for el in first.iter():
        if el.tag == "key":
            return
        if el.tag == "note":
            break
    attrs = first.find("attributes")
    if attrs is None:
        attrs = ET.Element("attributes")
        first.insert(next((i for i, c in enumerate(first) if c.tag != "print"), len(first)), attrs)
    key = ET.Element("key")
    ET.SubElement(key, "fifths").text = str(fifths)
    at = 1 if attrs.find("divisions") is not None else 0
    attrs.insert(at, key)


def transpose(root: ET.Element, semitones: int, src_key: int, dst_key: int) -> ET.Element:
    """A transposed copy of the score: from key signature src_key into dst_key (the opening
    key), by `semitones`. Later key changes move by the same number of fifths."""
    score = copy.deepcopy(root)
    shift = dst_key - src_key
    for part in score.findall("part"):
        _opening_key(part, src_key)
        key_old = src_key
        for m in part.findall("measure"):
            for el in m.iter():
                if el.tag == "key" and el.find("fifths") is not None:
                    key_old = int(el.findtext("fifths"))
                    el.find("fifths").text = str(wrap_key(key_old + shift))
            key_new = wrap_key(key_old + shift)
            steps = letters(key_old, key_new, semitones)
            for el in m.iter():
                if el.tag == "pitch":
                    st, al, oc = move(el.findtext("step"), round(float(el.findtext("alter") or 0)),
                                      int(el.findtext("octave")), steps, semitones)
                    el.find("step").text = st
                    el.find("octave").text = str(oc)
                    a = el.find("alter")
                    if al:
                        if a is None:
                            a = ET.Element("alter")
                            el.insert(1, a)
                        a.text = str(al)
                    elif a is not None:
                        el.remove(a)
                elif el.tag == "note":
                    acc = el.find("accidental")
                    if acc is not None:   # an accidental the source shows: shown again, re-spelled
                        el.remove(acc)
                        el.set("_show_accidental", "1")
                elif el.tag == "harmony":
                    for tag, sub in (("root", "root"), ("bass", "bass")):
                        r = el.find(tag)
                        if r is None or r.find(f"{sub}-step") is None:
                            continue
                        kind = el.find("kind")
                        if tag == "root" and kind is not None and kind.text == "none":
                            continue      # N.C.: nothing to move
                        st, al, _ = move(r.findtext(f"{sub}-step"), round(float(r.findtext(f"{sub}-alter") or 0)), 4,
                                         steps, semitones)
                        r.find(f"{sub}-step").text = st
                        a = r.find(f"{sub}-alter")
                        if al:
                            if a is None:
                                a = ET.SubElement(r, f"{sub}-alter")
                            a.text = str(al)
                        elif a is not None:
                            r.remove(a)
                elif el.tag == "words" and el.text:
                    el.text = keynames.transpose_text(el.text, shift)
    for el in score.iter():
        if el.tag in ("credit-words", "work-title", "movement-title") and el.text:
            el.text = keynames.transpose_text(el.text, shift)
    # Shown accidentals: written with the new spelling.
    for note in score.iter("note"):
        if note.attrib.pop("_show_accidental", None):
            p = note.find("pitch")
            if p is not None:
                acc = ET.Element("accidental")
                acc.text = ACC_NAMES[round(float(p.findtext("alter") or 0))]
                later = ("time-modification", "stem", "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play")
                at = next((i for i, c in enumerate(note) if c.tag in later), len(note))
                note.insert(at, acc)
    return score
