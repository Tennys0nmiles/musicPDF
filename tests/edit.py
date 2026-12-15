"""Check the review page's editor (edit.py): each change it can make to a score keeps the
score whole (voices in time, beams that start and end, text where the engraver prints it)
and still engraves.

    .venv/bin/python tests/edit.py          (Windows: .venv\\Scripts\\python.exe tests\\edit.py)
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import edit, engrave  # noqa: E402

# One bar of 4/4, two voices on one staff: voice 1 a quarter, four beamed eighths, a
# quarter with a lyric; voice 2 a whole note. The reader flagged the bar (red notes).
SCORE = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><work><work-title>Old title</work-title></work>
<part-list><score-part id="P1"><part-name>Voice</part-name></score-part></part-list>
<part id="P1"><measure number="1">
<attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
<clef><sign>G</sign><line>2</line></clef></attributes>
<direction placement="below"><direction-type><words>espr.</words></direction-type><staff>1</staff></direction>
<note color="#E0201B"><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff>
 <lyric number="1"><syllabic>single</syllabic><text>???</text></lyric></note>
<note color="#E0201B"><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type><staff>1</staff><beam number="1">begin</beam></note>
<note color="#E0201B"><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type><staff>1</staff><beam number="1">continue</beam></note>
<note color="#E0201B"><pitch><step>F</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type><staff>1</staff><beam number="1">continue</beam></note>
<note color="#E0201B"><pitch><step>G</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type><staff>1</staff><beam number="1">end</beam></note>
<note color="#E0201B"><pitch><step>A</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
<backup><duration>8</duration></backup>
<note color="#E0201B"><pitch><step>C</step><octave>4</octave></pitch><duration>8</duration><voice>2</voice><type>whole</type><staff>1</staff></note>
</measure></part></score-partwise>"""


def voices(xml: bytes) -> dict[str, tuple[float, float]]:
    """voice -> (onset, end) in quarters, from the bar view."""
    v = edit.bar(xml, 0)["parts"][0]["staves"][0]["voices"]
    return {x["voice"]: (min(n["onset"] for n in x["notes"]), x["length"]) for x in v}


def beams(xml: bytes) -> list[str]:
    m = ET.fromstring(xml).find("part/measure")
    return [",".join(b.text for b in n.findall("beam")) or "-" for n in m.findall("note") if n.find("chord") is None]


def engraves(xml: bytes) -> bool:
    return engrave.engrave_xml(xml).pdf.startswith(b"%PDF")


checks = {}
view = edit.bar(SCORE, 0, flagged=[1])
checks["bar view: two voices, the bar flagged, its words"] = (
    sorted(voices(SCORE)) == ["1", "2"] and view["flagged"] and view["words"][0]["text"] == "espr.")

x = edit.apply(SCORE, [{"op": "pitch", "part": 0, "bar": 0, "note": 0, "step": "C", "alter": 1, "octave": 5}])
p = edit.bar(x, 0)["parts"][0]["staves"][0]["voices"][0]["notes"][0]["pitch"]
checks["pitch: C5 -> C#5"] = p == {"step": "C", "alter": 1, "octave": 5}

# The first eighth made a quarter: voice 1 runs a half beat over; voice 2 still starts at 0
# (the backup grew with it); the beam keeps the other three eighths.
x = edit.apply(SCORE, [{"op": "length", "part": 0, "bar": 0, "note": 1, "type": "quarter", "dots": 0}])
checks[f"length: voice 1 4.5 beats, voice 2 still at 0 ({voices(x)})"] = voices(x) == {"1": (0, 4.5), "2": (0, 4.0)}
checks[f"length: beams regrouped ({beams(x)})"] = beams(x) == ["-", "-", "begin", "continue", "end", "-", "-"]

# A sixteenth needs finer divisions (2 a quarter): the part is rescaled, timing kept.
x = edit.apply(SCORE, [{"op": "length", "part": 0, "bar": 0, "note": 2, "type": "16th", "dots": 0}])
checks[f"16th: divisions rescaled, voice 2 at 0 ({voices(x)})"] = voices(x) == {"1": (0, 3.75), "2": (0, 4.0)}
checks[f"16th: a hook under the beam ({beams(x)})"] = beams(x)[2] == "continue,backward hook"

x = edit.apply(SCORE, [{"op": "rest", "part": 0, "bar": 0, "note": 5}])
n = edit.bar(x, 0)["parts"][0]["staves"][0]["voices"][0]["notes"][5]
checks["rest: the quarter A5 made a rest, length kept"] = n["rest"] and voices(x)["1"] == (0, 4.0)
x = edit.apply(x, [{"op": "note", "part": 0, "bar": 0, "note": 5}])
n = edit.bar(x, 0)["parts"][0]["staves"][0]["voices"][0]["notes"][5]
checks["note: back from a rest, on the middle line (B4)"] = not n["rest"] and n["pitch"]["step"] == "B"

x = edit.apply(SCORE, [{"op": "chord", "part": 0, "bar": 0, "note": 0, "step": "E", "alter": 0, "octave": 5}])
ns = edit.bar(x, 0)["parts"][0]["staves"][0]["voices"][0]["notes"]
checks["chord: E5 added on C5, timing kept"] = ns[1]["chord"] and ns[1]["pitch"]["step"] == "E" and voices(x)["1"] == (0, 4.0)
x = edit.apply(x, [{"op": "delete", "part": 0, "bar": 0, "note": 0}])
ns = edit.bar(x, 0)["parts"][0]["staves"][0]["voices"][0]["notes"]
checks["delete: the chord's head goes, E5 heads it with the lyric"] = (
    not ns[0]["chord"] and ns[0]["pitch"]["step"] == "E" and ns[0]["lyrics"] and not ns[1]["chord"])
x = edit.apply(SCORE, [{"op": "delete", "part": 0, "bar": 0, "note": 5}])
checks["delete: a lone note becomes a rest"] = edit.bar(x, 0)["parts"][0]["staves"][0]["voices"][0]["notes"][5]["rest"]

x = edit.apply(SCORE, [{"op": "lyric", "part": 0, "bar": 0, "note": 0, "number": "1", "text": "Нет,"},
                       {"op": "lyric", "part": 0, "bar": 0, "note": 5, "number": "1", "text": "ко", "syllabic": "end"},
                       {"op": "words", "part": 0, "bar": 0, "index": 0, "text": "espressivo"},
                       {"op": "text", "field": "title", "text": "Нет, только тот, кто знал"},
                       {"op": "text", "field": "composer", "text": "P. I. Tchaikovsky"},
                       {"op": "checked", "bar": 0}])
ns = edit.bar(x, 0)["parts"][0]["staves"][0]["voices"][0]["notes"]
t = edit.texts(x)
checks["lyrics: set and added"] = ns[0]["lyrics"][0]["text"] == "Нет," and ns[5]["lyrics"][0] == {
    "number": "1", "text": "ко", "syllabic": "end"}
checks["words, title and composer set"] = (edit.bar(x, 0)["words"][0]["text"] == "espressivo"
                                           and t["title"] == "Нет, только тот, кто знал" and t["composer"] == "P. I. Tchaikovsky")
checks["checked: the red taken off"] = b"#E0201B" not in x
checks["every edited score engraves"] = all(engraves(y) for y in (x, SCORE))
x = edit.apply(SCORE, [{"op": "words", "part": 0, "bar": 0, "index": 0, "text": ""}])
checks["words removed"] = edit.bar(x, 0)["words"] == [] and engraves(x)
try:
    edit.apply(SCORE, [{"op": "pitch", "part": 0, "bar": 0, "note": 0, "step": "H", "octave": 4}])
    checks["a bad change refused"] = False
except edit.EditError:
    checks["a bad change refused"] = True

# a click on the new score finds the note: every head and rest drawn is the <note> it says
from engraver import layout, model
drawn = layout.engrave(model.read(x2 := edit.apply(SCORE, [{"op": "chord", "part": 0, "bar": 0, "note": 0, "step": "E", "octave": 5},
                                                          {"op": "rest", "part": 0, "bar": 0, "note": 3}])))
root = ET.fromstring(x2)
els = {(pi, bi, k): el for pi, part in enumerate(root.findall("part")) for bi, m in enumerate(part.findall("measure"))
       for k, el in enumerate(edit._notes(m))}
def same(box) -> bool:
    el = els.get(tuple(box[5:8]))
    if el is None:
        return False
    if box[8] is None:
        return el.find("rest") is not None
    return (el.findtext("pitch/step"), int(float(el.findtext("pitch/alter") or 0)), int(el.findtext("pitch/octave"))) == box[8]
checks["every note drawn can be picked, and is the note it says"] = (
    len(drawn.notes) == len(els) and all(same(b) for b in drawn.notes))

for name, ok in checks.items():
    print("ok  " if ok else "FAIL", name)
if not all(checks.values()):
    sys.exit(1)
print("all good")
