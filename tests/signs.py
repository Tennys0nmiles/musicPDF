"""Check signs.py on a made-up page: the print shows a key of two flats and a small treble
clef in the bass staff before bar 2; the reading has one flat and no clef change. The bass
notes of bar 2 must be read again under the treble clef, and every note keyed to B and E
flat. Then a bar of 16ths where the print shows a sharp and a 16th rest the reading lacks
(no Audiveris needed). And a line whose bass clef the reader missed, and a clef change
and its return the reader wrote at one time. And a LilyPond PDF's font encoding. And a
photo's line whose clef and key the detector missed.

    .venv/bin/python tests/signs.py          (Windows: .venv\\Scripts\\python.exe tests\\signs.py)
"""
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import signs  # noqa: E402
from omr import Book, Head, Stack, System  # noqa: E402

IL = 20.0
TREBLE, BASS = (100.0, 180.0), (300.0, 380.0)   # staff top and bottom lines


class Print:
    """What PdfText gives signs.py: SMuFL glyphs by page."""
    def __init__(self, music):
        self.music = music

    def __bool__(self):
        return True


def glyph(x, y_mid, cp, w=20.0, h=40.0):
    return (x, y_mid - h / 2, x + w, y_mid + h / 2, cp)


def flat_at(x, pitch_y):   # a flat's bowl, 0.7 space above its foot
    foot = pitch_y + 0.7 * IL
    return (x, foot - 2.5 * IL, x + 14, foot, signs.FLAT)


music = [
    glyph(20, 150, 0xE050, h=150), glyph(20, 320, 0xE062, h=70),          # treble, bass clefs
    flat_at(70, 140), flat_at(90, 110),                                    # B4, E5 (treble)
    flat_at(70, 360), flat_at(90, 330),                                    # B2, E3 (bass)
    glyph(450, 340, 0xE050, w=16, h=110),                                  # small treble clef, bass staff
    glyph(200, 340, 0xE0A4), glyph(560, 340, 0xE0A4),                      # noteheads
]
system = System(sheet=1, staves=[TREBLE, BASS],
                stacks=[Stack(0, 10, 480, [(200, Fraction(0))]), Stack(1, 480, 900, [(560, Fraction(0))])],
                staff_parts=[(0, 1), (0, 2)])
book = Book(mxl=Path("x"), pages=[], systems=[system], text=Print({0: music}),
            heads=[Head(1, 0, 0, 2, 0, 0.9, (200, 330, 20, 20)), Head(1, 1, 0, 2, 0, 0.9, (560, 330, 20, 20))])

reading = """<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>-1</fifths></key>
<time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
<note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><staff>1</staff></note>
<backup><duration>4</duration></backup>
<note><pitch><step>B</step><alter>-1</alter><octave>2</octave></pitch><duration>4</duration><voice>5</voice><staff>2</staff></note>
</measure>
<measure number="2">
<note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><staff>1</staff></note>
<backup><duration>4</duration></backup>
<note><pitch><step>D</step><octave>3</octave></pitch><duration>4</duration><voice>5</voice><staff>2</staff></note>
</measure></part></score-partwise>"""
score = ET.fromstring(reading)
signs.fix(score, book)

ms = score.find("part").findall("measure")
def pitch(m, staff):
    n = next(n for n in ms[m].findall("note") if n.findtext("staff") == str(staff))
    return n.findtext("pitch/step") + {"-1": "b", "1": "#"}.get(n.findtext("pitch/alter") or "", "") + n.findtext("pitch/octave")
clefs2 = [(i + 1, c.findtext("sign")) for i, m in enumerate(ms) for c in m.iter("clef") if c.get("number") == "2"]
checks = {
    f"key of two flats ({ms[0].findtext('attributes/key/fifths')})": ms[0].findtext("attributes/key/fifths") == "-2",
    f"bar 1 treble E flat ({pitch(0, 1)})": pitch(0, 1) == "Eb5",
    f"bar 1 bass B flat, under the bass clef ({pitch(0, 2)})": pitch(0, 2) == "Bb2",
    f"bar 2 bass under the treble clef: B flat 4 ({pitch(1, 2)})": pitch(1, 2) == "Bb4",
    f"bass clefs F then G ({clefs2})": clefs2 == [(1, "F"), (2, "G")],
}

# A bar of 2/4 on one treble staff: C#5 D5 (16th rest) E5 16ths, F5 quarter. The reader
# missed the sharp and the rest: its chords stand at 0, 1/16, 2/16, 3/16.
music2 = [glyph(20, 150, 0xE050, h=150),
          glyph(176, 130, signs.SHARP, w=16, h=50),                     # sharp before C5
          glyph(200, 130, 0xE0A4), glyph(260, 120, 0xE0A4),            # C5, D5
          glyph(320, 140, 0xE4E7, w=14, h=50),                          # 16th rest
          glyph(380, 110, 0xE0A4), glyph(440, 100, 0xE0A4)]            # E5, F5
system2 = System(sheet=1, staves=[TREBLE], staff_parts=[(0, 1)],
                 stacks=[Stack(0, 10, 500, [(210, Fraction(0)), (270, Fraction(1, 16)),
                                            (390, Fraction(2, 16)), (450, Fraction(3, 16))])])
book2 = Book(mxl=Path("x"), pages=[], systems=[system2], text=Print({0: music2}))
note = "<note><pitch><step>%s</step><octave>5</octave></pitch><duration>%d</duration><voice>1</voice><type>%s</type></note>"
score2 = ET.fromstring("""<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>4</divisions><key><fifths>0</fifths></key>
<time><beats>2</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
%s</measure></part></score-partwise>""" % "".join(note % n for n in [("C", 1, "16th"), ("D", 1, "16th"), ("E", 1, "16th"), ("F", 4, "quarter")]))
signs.fix(score2, book2)
got = [("r" if n.find("rest") is not None else n.findtext("pitch/step") + {"1": "#"}.get(n.findtext("pitch/alter") or "", ""))
       + n.findtext("duration") for n in score2.iter("note")]
checks[f"sharp and rest put in ({' '.join(got)})"] = got == ["C#1", "D1", "r1", "E1", "F4"]

# A line where the reader read no clef on the bass staff (bar 2): it pitched that staff's
# notes as under a treble clef (the middle line's D3 as B4, flat by the key) while its score
# goes on in the bass clef. No print to go by: they move to the bass clef, and stay flagged.
score3 = ET.fromstring("""<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>-1</fifths></key>
<time><beats>2</beats><beat-type>4</beat-type></time><staves>2</staves>
<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
<note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note>
<backup><duration>2</duration></backup>
<note><pitch><step>F</step><octave>3</octave></pitch><duration>2</duration><voice>5</voice><staff>2</staff></note>
</measure>
<measure number="2">
<note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note>
<backup><duration>2</duration></backup>
<note><pitch><step>B</step><alter>-1</alter><octave>4</octave></pitch><duration>1</duration><voice>5</voice><staff>2</staff></note>
<note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>5</voice><staff>2</staff></note>
</measure></part></score-partwise>""")
book3 = Book(mxl=Path("x"), pages=[], clef_missed=[(0, 2, [1])], clefless={(0, 1)})
guessed = signs.fix_clefless(score3, book3)
got = [n.findtext("pitch/step") + {"-1": "b"}.get(n.findtext("pitch/alter") or "", "") + n.findtext("pitch/octave")
       for n in score3.findall("part/measure")[1].findall("note")]
checks[f"clefless bass line moved to the bass clef ({' '.join(got)}), flagged {sorted(guessed)}"] = \
    got == ["A4", "D3", "Bb2"] and guessed == {(0, 1)}

# The print changes the bass staff to a small treble clef in mid-bar and back to the bass
# clef further on; the reader pitched each note under its clef, but wrote both clefs before
# the first of them (Schumann, "Zum Schluss"). Pitches stay; the clefs go where printed.
music4 = [
    glyph(20, 150, 0xE050, h=150), glyph(20, 320, 0xE062, h=70),          # treble, bass clefs
    glyph(470, 340, 0xE050, w=16, h=110),                                  # small treble clef
    glyph(700, 320, 0xE062, w=16, h=50),                                   # small bass clef
    glyph(200, 340, 0xE0A4), glyph(500, 340, 0xE0A4), glyph(760, 340, 0xE0A4),
]
system4 = System(sheet=1, staves=[TREBLE, BASS],
                 stacks=[Stack(0, 10, 420, [(200, Fraction(0))]),
                         Stack(1, 420, 900, [(500, Fraction(0)), (760, Fraction(1, 4))])],
                 staff_parts=[(0, 1), (0, 2)])
book4 = Book(mxl=Path("x"), pages=[], systems=[system4], text=Print({0: music4}),
             heads=[Head(1, 0, 0, 2, 0, 0.9, (200, 330, 20, 20)), Head(1, 1, 0, 2, 0, 0.9, (500, 330, 20, 20)),
                    Head(1, 1, 0, 2, 0, 0.9, (760, 330, 20, 20))])
score4 = ET.fromstring("""<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key>
<time><beats>2</beats><beat-type>4</beat-type></time><staves>2</staves>
<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
<note><pitch><step>B</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note>
<backup><duration>2</duration></backup>
<note><pitch><step>D</step><octave>3</octave></pitch><duration>2</duration><voice>5</voice><staff>2</staff></note>
</measure>
<measure number="2">
<note><pitch><step>B</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note>
<backup><duration>2</duration></backup>
<attributes><clef number="2"><sign>G</sign><line>2</line></clef></attributes>
<attributes><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
<note><pitch><step>B</step><octave>4</octave></pitch><duration>1</duration><voice>5</voice><staff>2</staff></note>
<note><pitch><step>D</step><octave>3</octave></pitch><duration>1</duration><voice>5</voice><staff>2</staff></note>
</measure></part></score-partwise>""")
signs.fix(score4, book4)
m2 = score4.findall("part/measure")[1]
seq = []
for el in m2:
    if el.tag == "attributes":
        seq += [c.findtext("sign") for c in el.findall("clef") if c.get("number") == "2"]
    elif el.tag == "note" and el.findtext("staff") == "2":
        seq.append(el.findtext("pitch/step") + el.findtext("pitch/octave"))
checks[f"two clefs read at one time: pitches kept, clefs as printed ({' '.join(seq)})"] = \
    seq == ["G", "B4", "F", "D3"]

# A LilyPond PDF names its music font's signs in the font's encoding: read as SMuFL signs
# (the older numbered names too), and a clef with a small 8 under it is one an octave down.
import tempfile  # noqa: E402
import pdftext  # noqa: E402
pdf = (b"%PDF-1.4\n5 0 obj\n<< /Type/Font/Subtype/Type1/BaseFont/ABCDEF+Emmentaler-20/Encoding 6 0 R >>\nendobj\n"
       b"6 0 obj\n<< /Type/Encoding/Differences[0/noteheads.s2/accidentals.2 7/clefs.G/accidentals.M2] >>\nendobj\n"
       b"7 0 obj\n<< /Type/Font/Subtype/Type1/BaseFont/GHIJKL+feta-alphabet20/Encoding 8 0 R >>\nendobj\n"
       b"8 0 obj\n<< /Differences[56/eight] >>\nendobj\n%%EOF\n")
with tempfile.TemporaryDirectory() as tmp:
    f = Path(tmp) / "lily.pdf"
    f.write_bytes(pdf)
    enc = pdftext.lily_encodings(f)
names = {c: pdftext.LILY.get(n) for c, n in enc.get("Emmentaler-20", {}).items()}
checks[f"LilyPond's music font read by its glyph names ({names})"] = \
    names == {0: 0xE0A4, 1: 0xE262, 7: 0xE050, 8: 0xE260} and "ABCDEF+Emmentaler-20" in enc
clef = (100, 50, 130, 150, 0xE050)
eight = (110, 152, 120, 165, "8")
lone = (100, 400, 130, 500, 0xE050)
got = pdftext._octave_clefs([clef, lone], [eight])
checks[f"a treble clef with a small 8 under it: an octave down ({[hex(g[4]) for g in got]})"] = \
    [g[4] for g in got] == [0xE052, 0xE050]

# A bar of 2/4 on one treble staff: a quarter rest, then a quarter C5. The reader saw an
# eighth rest too, which the print does not show, and put the C5 an eighth late.
music5 = [glyph(20, 150, 0xE050, h=150), glyph(200, 140, 0xE4E5, w=14, h=60), glyph(330, 130, 0xE0A4)]
system5 = System(sheet=1, staves=[TREBLE], staff_parts=[(0, 1)],
                 stacks=[Stack(0, 10, 500, [(205, Fraction(0)), (270, Fraction(1, 4)), (340, Fraction(3, 8))])])
book5 = Book(mxl=Path("x"), pages=[], systems=[system5], text=Print({0: music5}))
rest = "<note><rest/><duration>%d</duration><voice>1</voice><type>%s</type></note>"
score5 = ET.fromstring("""<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>2</divisions><key><fifths>0</fifths></key>
<time><beats>2</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
%s%s%s</measure></part></score-partwise>""" % (rest % (2, "quarter"), rest % (1, "eighth"), note % ("C", 2, "quarter")))
signs.fix(score5, book5)
got = [("r" if n.find("rest") is not None else n.findtext("pitch/step")) + n.findtext("duration") for n in score5.iter("note")]
checks[f"a rest the print does not show, which made the bar run over, taken out ({' '.join(got)})"] = got == ["r2", "C2"]

# A chord E4 G4 C5 on one treble staff; the reader saw the E and the C, not the G. The
# print's G head joins the chord, pitched from the heads read beside it.
def head(x, y, cp=0xE0A4):
    return glyph(x, y, cp, w=20, h=16)


system6 = System(sheet=1, staves=[TREBLE], staff_parts=[(0, 1)], stacks=[Stack(0, 10, 500, [(210, Fraction(0))])])
book6 = Book(mxl=Path("x"), pages=[], systems=[system6],
             text=Print({0: [glyph(20, 150, 0xE050, h=150), head(200, 180), head(200, 160), head(200, 130)]}),
             heads=[Head(1, 0, 0, 1, 4, 0.9, (200, 172, 20, 16)), Head(1, 0, 0, 1, -1, 0.9, (200, 122, 20, 16))])
chord = "<note>%s<pitch><step>%s</step><octave>%d</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>"
score6 = ET.fromstring("""<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key>
<time><beats>1</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
%s%s</measure></part></score-partwise>""" % (chord % ("", "E", 4), chord % ("<chord/>", "C", 5)))
signs.fix(score6, book6)
got = sorted(n.findtext("pitch/step") + n.findtext("pitch/octave") for n in score6.iter("note"))
checks[f"a head of a chord the reader dropped put back ({' '.join(got)})"] = got == ["C5", "E4", "G4"]

# Two lines of a piano part in no key. The second opens on a chord whose flats (B, E: the
# order of a key of two flats) stand near the clef, on the treble staff only; the reader
# took them for a key. The part keeps its key: the chord keeps its flats, the B of the
# next bar is natural.
T2, B2 = (600.0, 680.0), (800.0, 880.0)
system7a = System(sheet=1, staves=[TREBLE, BASS], staff_parts=[(0, 1), (0, 2)], stacks=[Stack(0, 10, 900, [(210, Fraction(0))])])
system7b = System(sheet=1, staves=[T2, B2], staff_parts=[(0, 1), (0, 2)],
                  stacks=[Stack(1, 10, 480, [(210, Fraction(0))]), Stack(2, 480, 900, [(570, Fraction(0))])])
music7 = [glyph(20, 150, 0xE050, h=150), glyph(20, 320, 0xE062, h=70), head(200, 140), head(200, 340),
          glyph(20, 650, 0xE050, h=150), glyph(20, 820, 0xE062, h=70),
          (140, 640 + 0.7 * IL - 2.5 * IL, 154, 640 + 0.7 * IL, signs.FLAT),
          (160, 610 + 0.7 * IL - 2.5 * IL, 174, 610 + 0.7 * IL, signs.FLAT),
          head(200, 640), head(200, 610), head(200, 840), head(560, 640), head(560, 840)]
book7 = Book(mxl=Path("x"), pages=[], systems=[system7a, system7b], text=Print({0: music7}))
n7 = "<note>%s<pitch><step>%s</step>%s<octave>%d</octave></pitch><duration>4</duration><voice>%d</voice><type>whole</type><staff>%d</staff></note>"
back = "<backup><duration>4</duration></backup>"
score7 = ET.fromstring("""<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key>
<time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
%s%s%s</measure>
<measure number="2"><attributes><key><fifths>-2</fifths></key></attributes>%s%s%s%s</measure>
<measure number="3">%s%s%s</measure></part></score-partwise>""" % (
    n7 % ("", "B", "", 4, 1, 1), back, n7 % ("", "D", "", 3, 5, 2),
    n7 % ("", "B", "<alter>-1</alter>", 4, 1, 1), n7 % ("<chord/>", "E", "<alter>-1</alter>", 5, 1, 1), back, n7 % ("", "D", "", 3, 5, 2),
    n7 % ("", "B", "<alter>-1</alter>", 4, 1, 1), back, n7 % ("", "D", "", 3, 5, 2)))
signs.fix(score7, book7)
def named(n):
    return n.findtext("pitch/step") + {"-1": "b"}.get(n.findtext("pitch/alter") or "", "") + n.findtext("pitch/octave")
ms7 = score7.find("part").findall("measure")
fifths = [int(f.text) for f in score7.iter("fifths")]
got = [named(n) for n in ms7[1].findall("note") if n.findtext("staff") == "1"] + [named(ms7[2].find("note"))]
checks[f"a chord's flats by the clef not taken for a key (keys {fifths}, notes {' '.join(got)})"] = \
    set(fifths) == {0} and got == ["Bb4", "Eb5", "B4"]

# A line that opens with a cut C the reader took for a whole note: with the repeat sign
# after it, a bar of its own. The bar goes; what it set moves to the next.
import fixup  # noqa: E402
system8 = System(sheet=1, staves=[TREBLE], staff_parts=[(0, 1)],
                 stacks=[Stack(0, 10, 120, [(90, Fraction(0))]), Stack(1, 120, 900, [(210, Fraction(0))])])
book8 = Book(mxl=Path("x"), pages=[], systems=[system8],
             text=Print({0: [glyph(20, 150, 0xE050, h=150), (75, 120, 105, 160, signs.CUT), head(200, 130)]}),
             heads=[Head(1, 0, 0, 1, -1, 0.5, (80, 132, 20, 16)), Head(1, 1, 0, 1, -1, 0.9, (200, 122, 20, 16))])
whole = "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>"
score8 = ET.fromstring("""<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key>
<time symbol="cut"><beats>2</beats><beat-type>2</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
<direction><direction-type><words>CHORUS</words></direction-type></direction>%s</measure>
<measure number="2"><barline location="left"><repeat direction="forward"/></barline>%s</measure>
</part></score-partwise>""" % (whole, whole))
signs.fix(score8, book8)
fixup.drop_marked(score8, set(), book8)
ms8 = score8.find("part").findall("measure")
got = [(m.get("number"), m.findtext("attributes/divisions"), m.findtext("attributes/time/beats"),
        m.findtext("direction/direction-type/words"), len(m.findall("note"))) for m in ms8]
checks[f"a cut C read as a bar of its own: the bar dropped, its settings kept ({got})"] = \
    got == [("1", "1", "2", "CHORUS", 1)] and ms8[0].find("barline/repeat") is not None
# (the original's bar boxes, which the review draws, numbered as the score is now: bar 1
# from the line's head, the clef and the C in it)
cols = [(st.measure, st.left, st.right) for st in system8.stacks]
checks[f"the page's bar columns numbered to match ({cols})"] = cols == [(0, 10, 900)]

# A bar of 4/4: a dotted half G4, then a quarter C5. The reader took the dot for a head
# (an A4 halves chord with the G) and put the C in a voice of its own, three beats in, so
# the bar came out a beat short ('Taint So, bar 6). The A goes, the G gets its dot back.
system9 = System(sheet=1, staves=[TREBLE], staff_parts=[(0, 1)],
                 stacks=[Stack(0, 10, 900, [(210, Fraction(0)), (570, Fraction(3, 4))])])
book9 = Book(mxl=Path("x"), pages=[], systems=[system9],
             text=Print({0: [glyph(20, 150, 0xE050, h=150), head(200, 160, 0xE0A3),
                             (225, 145, 231, 151, signs.AUGMENTATION_DOT), head(560, 130)]}),
             heads=[Head(1, 0, 0, 1, 2, 0.6, (200, 152, 20, 16)), Head(1, 0, 0, 1, 1, 0.2, (218, 142, 20, 16)),
                    Head(1, 0, 0, 1, -1, 0.9, (560, 122, 20, 16))])
n9 = "<note>%s<pitch><step>%s</step><octave>%d</octave></pitch><duration>%d</duration><voice>%d</voice><type>%s</type></note>"
score9 = ET.fromstring("""<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key>
<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
%s%s<backup><duration>2</duration></backup><forward><duration>3</duration></forward>%s</measure>
</part></score-partwise>""" % (n9 % ("", "G", 4, 2, 1, "half"), n9 % ("<chord/>", "A", 4, 2, 1, "half"),
                               n9 % ("", "C", 5, 1, 2, "quarter")))
signs.fix(score9, book9)
got = [n.findtext("pitch/step") + n.findtext("pitch/octave") + ":" + n.findtext("duration") + "." * len(n.findall("dot"))
       for n in score9.iter("note")]
back9 = score9.findtext(".//backup/duration")
checks[f"a dot read as a head of the chord: the head goes, the dot comes back ({' '.join(got)}, backup {back9})"] = \
    got == ["G4:3.", "C5:1"] and back9 == "3"

# A photo (no PDF text: the detector's signs) of three lines in a key of two flats, whose
# middle line's clef and key the detector missed (a curl). The middle line takes the clef and
# key printed on the line before it, and the rest of the page is still checked. A born-digital
# page whose line shows no clef gives no signs at all (the strict rule).
def line_at(top):
    return (top, top + 80.0)


lines10 = [line_at(100.0), line_at(300.0), line_at(500.0)]
systems10 = [System(sheet=1, staves=[st], staff_parts=[(0, 1)], stacks=[Stack(i, 10, 900, [(210, Fraction(0))])])
             for i, st in enumerate(lines10)]
music10 = []
for i, (top, _) in enumerate(lines10):
    if i != 1:
        music10 += [glyph(20, top + 50, 0xE050, h=150), flat_at(70, top + 40), flat_at(90, top + 10)]
    music10.append(head(200, top + 40))
photo10 = Book(mxl=Path("x"), pages=[], systems=systems10, text=None)
clefs10, keys10, _ = signs._printed(photo10, {0: music10})
got10 = None if clefs10 is None else ([c for _, _, c in clefs10[0][1]], [f for _, f in keys10[0]])
checks[f"a photo's line with no clef or key seen: those of the line before it ({got10})"] = \
    got10 == ([("G", 2, 0)] * 3, [-2, -2, -2])
pdf10 = Book(mxl=Path("x"), pages=[], systems=systems10, text=Print({0: music10}))
checks["a born-digital line with no clef: no signs taken"] = signs._printed(pdf10, {0: music10})[0] is None
# The first line's clef missed (a curl at the page's top), its key seen: the key is read under
# the clef the staff shows first, on a later line (a page in three flats read with none).
music11 = []
for i, (top, _) in enumerate(lines10):
    if i:
        music11.append(glyph(20, top + 50, 0xE050, h=150))
    music11 += [flat_at(70, top + 40), flat_at(90, top + 10), head(200, top + 40)]
clefs11, keys11, _ = signs._printed(Book(mxl=Path("x"), pages=[], systems=systems10, text=None), {0: music11})
got11 = None if clefs11 is None else ([c for _, _, c in clefs11[0][1]], [f for _, f in keys11[0]])
checks[f"a photo's first line with no clef seen: its key read under the staff's first clef shown ({got11})"] = \
    got11 == ([("G", 2, 0)] * 3, [-2, -2, -2])
# A curl moves a line's key signs off their lines (a flat read on D, not B): signs all of the
# key in force's kind, no more of them, keep that key; a sharp under a key of flats does not.
music12 = []
for i, (top, _) in enumerate(lines10):
    music12.append(glyph(20, top + 50, 0xE050, h=150))
    if i == 0:
        music12 += [flat_at(70, top + 40), flat_at(90, top + 10)]
    elif i == 1:
        music12.append(flat_at(70, top + 20))
    else:
        music12.append(glyph(70, top + 20, signs.SHARP))
    music12.append(head(200, top + 40))
photo12 = Book(mxl=Path("x"), pages=[], systems=systems10, text=None)
from types import SimpleNamespace
photo12._found = {0: SimpleNamespace(masks={})}
_, keys12, _ = signs._printed(photo12, {0: music12})
got12 = None if keys12 is None else [f for _, f in keys12[0]]
checks[f"a photo's line-head flats moved off their lines: the key in force; a sharp: not known ({got12})"] = \
    got12 == [-2, -2, None]

# a rest the reader missed, printed after the note that the reader's times (off for want of
# it) put at its place: goes by where it stands on the page
bar13 = ET.fromstring("""<score-partwise><part id="P1"><measure number="1" width="200">
<attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"""
    + "".join(f'<note default-x="{x}"><pitch><step>{p}</step><octave>4</octave></pitch><duration>{d}</duration><voice>1</voice></note>'
              for x, p, d in ((10, "A", 1), (40, "G", 3), (110, "G", 1), (160, "C", 1), (180, "B", 1)))
    + "</measure></part></score-partwise>")
signs._fix_rests(bar13, [(0, 1, 0, Fraction(1, 2), Fraction(1, 8), False, 0.7)])
got13 = [n.findtext("pitch/step") or "r" for n in bar13.iter("note")]
checks[f"a missed rest put in where it stands ({' '.join(got13)})"] = got13 == ["A", "G", "G", "r", "C", "B"]

for name, ok in checks.items():
    print(("ok    " if ok else "FAIL  ") + name)
sys.exit(0 if all(checks.values()) else 1)
