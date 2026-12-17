"""Keys, and engraving: transpose a MusicXML score and draw it as a PDF (our own code, in
transpose.py and engraver/)."""
import re
from dataclasses import dataclass
import xml.etree.ElementTree as ET
from pathlib import Path

import transpose
from engraver import layout, model

# Key signatures by number of sharps (+) or flats (-), with their major and minor keys.
MAJOR = {-7: "C♭", -6: "G♭", -5: "D♭", -4: "A♭", -3: "E♭", -2: "B♭", -1: "F", 0: "C",
         1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F♯", 7: "C♯"}
KEYS = list(range(-7, 8))  # every key signature, 7 flats .. 7 sharps
MINOR = {-7: "A♭", -6: "E♭", -5: "B♭", -4: "F", -3: "C", -2: "G", -1: "D", 0: "A",
         1: "E", 2: "B", 3: "F♯", 4: "C♯", 5: "G♯", 6: "D♯", 7: "A♯"}


def key_name(fifths: int) -> str:
    return f"{MAJOR[fifths]} major / {MINOR[fifths]} minor"


def parse_key(text: str) -> int:
    """Key signature (fifths) for a key name: "Am", "A minor", "Bb", "F# major", "E♭m",
    or a pair like "C major / A minor"."""
    t = text.split("/")[0].strip().replace("♯", "#").replace("♭", "b")
    m = re.fullmatch(r"([A-Ga-g])([#b]?)\s*(m|min|minor|maj|major|M)?", t)
    if not m:
        raise ValueError(f"not a key: {text!r} (try e.g. Am, Bb, F# major)")
    tonic = m.group(1).upper() + m.group(2)
    minor = (m.group(3) or "") in ("m", "min", "minor")
    table = MINOR if minor else MAJOR
    for fifths, name in table.items():
        if name.replace("♯", "#").replace("♭", "b") == tonic:
            return fifths
    # Spelled with more than 7 accidentals (D# major): use the enharmonic key.
    pc = ("C D EF G A B".index(tonic[0]) + {"#": 1, "b": -1}.get(tonic[1:], 0)) % 12
    if minor:
        pc = (pc + 3) % 12  # relative major
    return target_key(0, pc)


def semitones_between(src: int, dst: int, direction: str = "closest") -> int:
    """Semitones from key signature src to dst: up, down, or whichever is nearer."""
    up = (7 * (dst - src)) % 12
    if up == 0:
        return 0
    if direction == "up":
        return up
    if direction == "down":
        return up - 12
    return up if up <= 6 else up - 12


def target_key(fifths: int, semitones: int) -> int:
    """Key signature (in fifths) after transposing, spelled with the fewest accidentals."""
    pc = (fifths * 7 + semitones) % 12
    options = [f for f in range(-7, 8) if (f * 7) % 12 == pc]
    return min(options, key=lambda f: (abs(f), f > 0))


def first_key(xml: Path) -> int:
    return start_key(ET.parse(xml).getroot())


def start_key(root: ET.Element) -> int:
    """The key the piece starts in: each part's signature at its own first note, the parts
    voting (a tie to the part that sounds first). A piece in C often has no <key> (Audiveris
    writes none), so a <key> found later is a key change, not the start. The first part alone
    misleads when its opening bars are rests with no key written (a voice that comes in later,
    or a staff the reader split off a system): a song in D-flat was read as in C and, asked
    for A major, came out in B-flat."""
    votes: dict[int, list] = {}
    for p in root.findall("part"):
        key, found = 0, None
        for i, m in enumerate(p.findall("measure")):
            for el in m.iter():
                if el.tag == "key" and el.find("fifths") is not None:
                    key = int(el.findtext("fifths"))
                elif el.tag == "note" and el.find("rest") is None and el.find("pitch") is not None:
                    found = i
                    break
            if found is not None:
                break
        if found is not None:
            v = votes.setdefault(key, [0, found])
            v[0], v[1] = v[0] + 1, min(v[1], found)
    if votes:
        return min(votes, key=lambda k: (-votes[k][0], votes[k][1]))
    key = root.find("part/measure/attributes/key/fifths")   # (no notes: the first signature)
    return int(key.text) if key is not None and key.text else 0

def _hands_separately(xml: Path) -> bool:
    """True when, in at least half of the systems, some part has nothing but rests: one
    line per hand or instrument, the others silent (scale books, exercise sheets)."""
    parts = [p.findall("measure") for p in ET.parse(xml).getroot().findall("part")]
    if len(parts) < 2:
        return False
    starts = [i for i, m in enumerate(parts[0]) if i == 0 or m.find("print[@new-system='yes']") is not None
              or m.find("print[@new-page='yes']") is not None]
    systems = [range(a, b) for a, b in zip(starts, starts[1:] + [len(parts[0])])]
    sparse = sum(any(all(n.find("rest") is not None for i in rng if i < len(ms) for n in ms[i].iter("note"))
                     for ms in parts) for rng in systems)
    return sparse >= max(len(systems) / 2, 1)


@dataclass
class Engraved:
    pdf: bytes
    xml: bytes                       # the score engraved (transposed if asked): MusicXML
    to_key: int
    engraving: layout.Engraving      # bar positions, notes it could not draw


def engrave(xml: Path, semitones: int = 0, key: int | None = None) -> Engraved:
    """Transpose `xml` by `semitones` (into key signature `key` if given, which fixes the
    spelling, e.g. G-flat vs F-sharp major) and engrave it: our own transposer and
    engraver, no other program."""
    src = first_key(xml)
    root = ET.parse(xml).getroot()
    if key is None:
        key = src if abs(semitones) == 12 else target_key(src, semitones)
    if semitones or key != src:
        root = transpose.transpose(root, semitones, src, key)
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    eng = layout.engrave(model.read(root), hide_empty=_hands_separately(xml))
    return Engraved(eng.pdf, data, key, eng)


def engrave_xml(xml: bytes, hide_empty: bool = False) -> layout.Engraving:
    """Engrave a score as it is."""
    return layout.engrave(model.read(xml), hide_empty=hide_empty)
