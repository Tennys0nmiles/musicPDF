"""Check fixup.py's reading of the reader's marks: notes it saw but could not place in time
come with an id "mp-untimed-N"; their bars are flagged and the ids taken off (no Audiveris
needed). And a chord holding one pitch twice, and triplets of unlike notes left unmarked.

    .venv/bin/python tests/fixup.py          (Windows: .venv\\Scripts\\python.exe tests\\fixup.py)
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import fixup  # noqa: E402

score = ET.fromstring("""<score-partwise><part id="P1">
<measure number="1"><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice></note></measure>
<measure number="2"><note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice></note>
<note id="mp-untimed-1"><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice></note></measure>
</part></score-partwise>""")
got = fixup._untimed(score)
left = [n.get("id") for n in score.iter("note") if n.get("id")]
checks = {
    f"bar 2 flagged ({sorted(got)})": got == {(0, 1)},
    f"ids taken off ({left})": left == [],
}
# A chord holding G3 twice on one staff (one head read twice): one G3 stays, with the tie.
m = ET.fromstring("""<measure>
<note><pitch><step>B</step><octave>2</octave></pitch><duration>4</duration><voice>5</voice><staff>2</staff></note>
<note><chord/><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>5</voice><staff>2</staff></note>
<note><chord/><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><tie type="start"/><voice>5</voice><staff>2</staff><notations><tied type="start"/></notations></note>
<note><chord/><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>5</voice><staff>2</staff></note>
</measure>""")
fixup._double_heads(m)
got = [n.findtext("pitch/step") + n.findtext("pitch/octave") + ("~" if n.find("tie") is not None and n.find("notations/tied") is not None else "")
       for n in m.findall("note")]
checks[f"a head read twice in a chord dropped, tie kept ({' '.join(got)})"] = got == ["B2", "G3~", "G4"]

# 2/4, a quarter and an eighth on each beat, no "3" printed (Rimsky-Korsakov's Impromptu):
# read as 3/8 a beat, the voice is too long by half; each beat becomes a triplet.
m = ET.fromstring("""<measure>
<note><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
<note><pitch><step>G</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type></note>
<note><pitch><step>A</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
<note><pitch><step>A</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type></note>
<backup><duration>6</duration></backup>
<note><pitch><step>B</step><octave>3</octave></pitch><duration>4</duration><voice>5</voice><type>half</type></note>
</measure>""")
groups = fixup._beat_groups(list(fixup._voices(m).values())[0], 4, (2, 4), 2)
fixup._scale_divisions(m, 3)   # (the part's divisions, made to split in three)
fixup._beat_triplets(m, 12, (2, 4), 6)
durs = [int(n.findtext("duration")) for n in m.findall("note")]
checks[f"unlike notes made triplets on each beat ({durs}, backup {m.findtext('backup/duration')})"] = \
    groups is not None and durs == [4, 2, 4, 2, 12] and m.findtext("backup/duration") == "12"

# The same over triplet eighths in another voice, the melody split by the reader into two
# voices (the last eighth apart) and a held note in a third after an unprinted rest:
# every onset and length of those becomes two thirds of what it was.
TM = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>"
def note(step, d, v, tm=""):
    return (f"<note><pitch><step>{step}</step><octave>5</octave></pitch><duration>{d}</duration><voice>{v}</voice>"
            f"<type>x</type>{tm}<staff>{2 if v == 4 else 1}</staff></note>")
m = ET.fromstring("<measure>" + note("F", 6, 1) + note("E", 3, 1) + note("A", 6, 1) + "<backup><duration>15</duration></backup>"
                  + "".join(note("B", 2, 2, TM) for _ in range(6)) + "<backup><duration>12</duration></backup>"
                  + "<forward><duration>15</duration></forward>" + note("G", 3, 3) + "<backup><duration>18</duration></backup>"
                  + "<forward><duration>3</duration></forward>" + note("C", 6, 4) + "<forward><duration>3</duration></forward>"
                  + note("D", 6, 4) + "</measure>")
fixup._stretched_lines(m, 12, (2, 4), 6)
got = {k[1]: [(o, int(n.findtext("duration"))) for o, n in v] for k, v in fixup._voices(m).items()}
checks[f"a line on a triplet grid with no 3 printed, put on it ({got})"] = got == {
    "1": [(0, 4), (4, 2), (6, 4)], "2": [(i, 2) for i in range(0, 12, 2)], "3": [(10, 2)], "4": [(2, 4), (8, 4)]}

# 4/4, twelve eighths beamed six at a time, crossing between the staves, no "3" printed,
# and a bass half note the reader put under the figure's seventh note (Minuit, chrétiens):
# the figure becomes triplets and the half note goes where that note went (beat 3).
def eighth(i):
    beam = "begin" if i % 6 == 0 else "end" if i % 6 == 5 else "continue"
    return (f"<note><pitch><step>C</step><octave>4</octave></pitch><duration>3</duration><voice>5</voice>"
            f"<type>eighth</type><staff>{1 + i % 2}</staff><beam number=\"1\">{beam}</beam></note>")
def half(v):
    return (f"<note><pitch><step>C</step><octave>2</octave></pitch><duration>12</duration><voice>{v}</voice>"
            f"<type>half</type><staff>2</staff></note>")
m = ET.fromstring("<measure>" + "".join(eighth(i) for i in range(12)) + "<backup><duration>36</duration></backup>"
                  + half(6) + "<backup><duration>12</duration></backup><forward><duration>18</duration></forward>"
                  + half(7) + "</measure>")
fixup._implied_triplets(m, 24, (4, 4))
got = {k: [(o, int(n.findtext("duration"))) for o, n in v] for k, v in fixup._voices(m, by_staff=False).items()}
checks[f"a figure beamed across the staves made triplets, its bass following ({got})"] = got == {
    ("*", "5"): [(2 * i, 2) for i in range(12)], ("*", "6"): [(0, 12)], ("*", "7"): [(12, 12)]}

# 4/4, a voice of two groups of three eighths beamed, from beat 1, read as plain eighths:
# it fits the bar, but its second group starts off the beat; as triplets both are on beats.
# And a group with no "3" after one marked a triplet, in the same voice.
def beamed(i, d, tm=""):
    beam = ("begin", "continue", "end")[i % 3]
    return (f"<note><pitch><step>C</step><octave>3</octave></pitch><duration>{d}</duration><voice>5</voice>"
            f"<type>eighth</type>{tm}<staff>2</staff><beam number=\"1\">{beam}</beam></note>")
m = ET.fromstring("<measure>" + "".join(beamed(i, 3) for i in range(6)) + "<backup><duration>18</duration></backup></measure>")
fixup._implied_triplets(m, 24, (4, 4))
a = [(o, int(n.findtext("duration"))) for o, n in list(fixup._voices(m).values())[0]]
m = ET.fromstring("<measure>" + "".join(beamed(i, 2, TM) for i in range(3)) + "".join(beamed(i, 3) for i in range(3))
                  + "<backup><duration>15</duration></backup></measure>")
fixup._implied_triplets(m, 24, (4, 4))
b = [(o, int(n.findtext("duration"))) for o, n in list(fixup._voices(m).values())[0]]
checks[f"beamed threes off the beat, or after marked ones, made triplets ({a}; {b})"] = \
    a == [(2 * i, 2) for i in range(6)] and b == [(2 * i, 2) for i in range(6)] \
    and [el.findtext("duration") for el in m if el.tag == "backup"] == ["12"]

# A chord held over the barline whose ties the reader took for slurs: ties again; a slur
# to a note of another pitch, or to the same one carrying a syllable, stays a slur.
def sl(step, kind, d=4, lyric=""):
    return (f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>{d}</duration><voice>1</voice>"
            f"<type>half</type>{lyric}<notations><slur type=\"{kind}\" number=\"1\"/></notations></note>")
score = ET.fromstring("<score-partwise><part id=\"P1\"><measure number=\"1\">"
                      "<attributes><divisions>2</divisions></attributes>" + sl("D", "start") + sl("D", "stop")
                      + "</measure><measure number=\"2\">" + sl("D", "start", 4) + sl("E", "stop", 4)
                      + "</measure><measure number=\"3\">" + sl("E", "start", 8) + "</measure><measure number=\"4\">"
                      + sl("E", "stop", 8, "<lyric><text>la</text></lyric>") + "</measure></part></score-partwise>")
fixup._slurs_to_ties(score)
got = [(n.findtext("pitch/step"), [t.get("type") for t in n.findall("tie")], [x.get("type") for x in n.findall("notations/slur")])
       for n in score.iter("note")]
checks[f"a slur from a note to the same one after it is a tie ({got})"] = got == [
    ("D", ["start"], []), ("D", ["stop"], []), ("D", [], ["start"]), ("E", [], ["stop"]), ("E", [], ["start"]), ("E", [], ["stop"])]

# A level tie the reader hung on the wrong note of a chord (on E flat, not C): the chord's C
# is tied to the C after it.
score = ET.fromstring("""<score-partwise><part id="P1"><measure number="1"><attributes><divisions>2</divisions></attributes>
<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
<note><chord/><pitch><step>E</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type>
<notations><slur type="start" number="4" default-y="-41"/></notations></note>
<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type>
<notations><slur type="stop" number="4" default-y="-41"/></notations></note>
</measure></part></score-partwise>""")
fixup._slurs_to_ties(score)
got = [(n.findtext("pitch/step"), [t.get("type") for t in n.findall("tie")], len(n.findall("notations/slur"))) for n in score.iter("note")]
checks[f"a tie hung on a chord's other note moved to the note it ties ({got})"] = \
    got == [("C", ["start"], 0), ("E", [], 0), ("C", ["stop"], 0)]

# A quarter rest the reader put a beat early, in a voice of its own, under the last note of
# a line one beat short: it goes after that note, and the line's eighths keep no dots.
def bn(step, d, v="5", rest=False):
    body = "<rest/>" if rest else f"<pitch><step>{step}</step><octave>3</octave></pitch>"
    return f"<note>{body}<duration>{d}</duration><voice>{v}</voice><staff>2</staff></note>"
m = ET.fromstring("<measure>" + "".join(bn(s, 1) for s in "GGDF") + bn("B", 2)
                  + "<backup><duration>6</duration></backup><forward><duration>4</duration></forward>"
                  + bn("", 2, "6", True) + "<backup><duration>6</duration></backup></measure>")
fixup._chain_voices(m, 8)
t, got = 0, []
for el in m:
    if el.tag in ("backup", "forward"):
        t += int(el.findtext("duration")) * (-1 if el.tag == "backup" else 1)
    elif el.tag == "note":
        got.append((el.findtext("pitch/step") or "r", t, el.findtext("voice")))
        t += int(el.findtext("duration"))
checks[f"a rest read a beat early in a voice of its own put after its line ({got[-1]})"] = got[-1] == ("r", 6, "5")

# The right hand's two halves with the left hand's whole-bar chord read between them, all
# as one voice: each hand plays from the start of the bar, the left in a voice of its own.
def hn(step, d, staff, chord=False):
    return (f"<note>{'<chord/>' if chord else ''}<pitch><step>{step}</step><octave>3</octave></pitch>"
            f"<duration>{d}</duration><voice>1</voice><staff>{staff}</staff></note>")
m = ET.fromstring("<measure>" + hn("D", 4, 1) + hn("G", 8, 2) + hn("B", 8, 2, True) + hn("E", 4, 1)
                  + "<backup><duration>16</duration></backup></measure>")
fixup._split_staves(m, 8)
t, got = 0, []
for el in m:
    if el.tag in ("backup", "forward"):
        t += int(el.findtext("duration")) * (-1 if el.tag == "backup" else 1)
    elif el.tag == "note":
        if el.find("chord") is None:
            start = t
            t += int(el.findtext("duration"))
        got.append((el.findtext("pitch/step"), start, el.findtext("voice")))
checks[f"a voice run from one hand to the other and back split, each from the bar's start ({got})"] = \
    sorted(got) == [("B", 0, "5"), ("D", 0, "1"), ("E", 4, "1"), ("G", 0, "5")]

def page(bars, beamed3=False):
    """A one-part score of bars of quarters (n quarters each), no time signature."""
    ms = []
    for i, n in enumerate(bars):
        div = "<attributes><divisions>2</divisions></attributes>" if i == 0 else ""
        if beamed3:
            notes = "".join(f"<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice>"
                            f"<type>eighth</type><beam number='1'>{b}</beam></note>"
                            for _ in range(n * 2 // 3) for b in ("begin", "continue", "end"))
        else:
            notes = "".join("<note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice></note>"
                            for _ in range(n))
        ms.append(f"<measure number='{i + 1}'>{div}{notes}</measure>")
    return ET.fromstring("<score-partwise><part id='P1'>" + "".join(ms) + "</part></score-partwise>")
got = []
for bars, b3 in (([3, 3, 2, 3, 3, 4, 3], False), ([3, 3, 3, 3, 3], True), ([3, 5, 2, 4, 1, 6], False)):
    sc = page(bars, b3)
    fixup._infer_meter(sc)
    t = sc.find(".//time")
    got.append(None if t is None else f"{t.findtext('beats')}/{t.findtext('beat-type')}")
checks[f"a page with no time signature takes the bar length most bars have, x/8 if beamed in threes ({got})"] = \
    got == ["3/4", "6/8", None]

from types import SimpleNamespace as NS
def rest_score():
    bars = ["<measure number='1'><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
            "</attributes><note><rest measure='yes'/><duration>4</duration><voice>1</voice></note></measure>",
            "<measure number='2'><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice></note></measure>"]
    return ET.fromstring("<score-partwise><part id='P1'>" + "".join(bars) + "</part></score-partwise>")
def rest_book(stacks, digit_x, head_x):
    staff = (100.0, 180.0)
    music = {0: [(digit_x, 60.0, digit_x + 30, 90.0, 0xE084), (head_x, 130.0, head_x + 25, 150.0, 0xE0A4)]}
    return NS(text=NS(music=music), systems=[NS(sheet=1, interline=20.0, staves=[staff],
                                                stacks=[NS(measure=i, left=l, right=r) for i, (l, r) in enumerate(stacks)])])
sc, bk = rest_score(), rest_book([(0, 400), (400, 800)], 150, 500)
fixup._multi_rests(sc, bk)
got = [len(sc.findall(".//measure")), [m.get("number") for m in sc.findall(".//measure")], [st.measure for st in bk.systems[0].stacks]]
sc, bk = rest_score(), rest_book([(0, 800)], 150, 500)   # (the reader ran the rest and the next bar together)
sc.find("part").remove(sc.findall(".//measure")[0])
sc.findall(".//measure")[0].insert(0, ET.fromstring("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"))
fixup._multi_rests(sc, bk)
ms = sc.findall(".//measure")
got += [len(ms), ms[0].find("attributes") is not None, ms[-1].find("note/pitch") is not None, [st.measure for st in bk.systems[0].stacks]]
checks[f"a bar of rest counted 4 above the staff made 4 bars, before the notes if run into them ({got})"] = \
    got == [5, ["1", "2", "3", "4", "5"], [0, 4], 5, True, True, [4]]

def photo_rest_book(h_bar):
    """A photo (the detector's signs): a count of 4 above the staff past the line's last bar
    the reader made, over an H-bar in the picture or over nothing."""
    import numpy as np
    page = np.full((300, 1000), 255, np.uint8)
    for y in (100, 120, 140, 160, 180):
        page[y - 1:y + 1, :] = 0
    if h_bar:
        page[133:148, 830:900] = 0
    return NS(text=None, pages=[page], _found={0: NS(signs=[(850.0, 60.0, 880.0, 90.0, 0xE084, 0.9)])},
              systems=[NS(sheet=1, interline=20.0, staves=[(100.0, 180.0)],
                          stacks=[NS(measure=i, left=l, right=r) for i, (l, r) in enumerate([(0, 400), (400, 800)])])])
got = []
for h in (True, False):
    sc, bk = rest_score(), photo_rest_book(h)
    fixup._multi_rests(sc, bk)
    ms = sc.findall(".//measure")
    got.append((len(ms), [m.get("number") for m in ms][-1], ms[-1].find("note/rest") is not None))
checks[f"a photo's line ending in an H-bar the reader skipped: its count of rest bars added after the line ({got})"] = \
    got == [(6, "6", True), (2, "2", False)]

def keyed_lines(line_keys, bars_per_line=2):
    """A part of len(line_keys) lines; each line's first bar states its key as read and
    holds F4 and G4 (spelled under that key) and an F4 with its own natural."""
    ms = []
    for j, k in enumerate(line_keys):
        for b in range(bars_per_line):
            i = j * bars_per_line + b
            head = ("<print new-system='yes'/>" if j and not b else "") + \
                   (f"<attributes>{'<divisions>1</divisions>' if not i else ''}<key><fifths>{k}</fifths></key></attributes>" if not b else "")
            alt = lambda st: {"F": 1 if k >= 1 else 0, "C": 1 if k >= 2 else 0, "G": 1 if k >= 3 else 0}.get(st, 0)
            notes = "".join(f"<note><pitch><step>{st}</step>{f'<alter>{alt(st)}</alter>' if alt(st) else ''}<octave>4</octave></pitch>"
                            f"<duration>1</duration><voice>1</voice></note>" for st in ("F", "G"))
            notes += "<note><pitch><step>F</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><accidental>natural</accidental></note>"
            ms.append(f"<measure number='{i + 1}'>{head}{notes}</measure>")
    return ET.fromstring("<score-partwise><part id='P1'>" + "".join(ms) + "</part></score-partwise>")
def line_state(sc):
    out = []
    for m in sc.findall(".//measure"):
        f = m.find("attributes/key/fifths")
        n = m.findall("note")
        out.append((f.text if f is not None else "", n[0].findtext("pitch/alter") or "0", n[1].findtext("pitch/alter") or "0",
                    n[2].findtext("pitch/alter") or "0"))
    return out
sc = keyed_lines([3, 1, 3, 3]); fixup._vote_keys(sc)
got = line_state(sc)[2:4]
sc = keyed_lines([3, 1, 1, 1]); fixup._vote_keys(sc)   # (a real change: it holds on)
got += line_state(sc)[2:3]
checks[f"a line read short of its key's sharps, between lines in the usual key, takes that key ({got})"] = \
    got == [("3", "1", "1", "0"), ("", "1", "1", "0"), ("1", "1", "0", "0")]

import rebar
part = ET.fromstring("<part><measure><attributes><divisions>1</divisions></attributes>"
                     "<direction><direction-type><octave-shift type='down' size='8'/></direction-type><staff>1</staff></direction>"
                     "<note><pitch><step>C</step><octave>6</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note>"
                     "<direction><direction-type><octave-shift type='stop' size='8'/></direction-type><staff>1</staff></direction>"
                     "<note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note>"
                     "</measure></part>")
from fractions import Fraction as Fr
evs = [NS(onset=Fr(0), notes=[("C", 0, 5, None)]), NS(onset=Fr(1, 2), notes=[("D", 0, 5, None)])]
rebar._octave_lines([(1, [evs])], part, 0, 1)
got = [e.notes[0][2] for e in evs]
checks[f"a bar read again under an octave line: its notes where they sound, those after the line's end not ({got})"] = got == [6, 5]

# The key a piece starts in: a voice whose first bars are rests with no key written (it
# comes in later) does not make a song in D-flat read as in C; a C-major intro before the
# voice comes in under a new key stays in C.
import engrave
def two_parts(voice_key_at, piano_key):
    pk = f"<key><fifths>{piano_key}</fifths></key>" if piano_key is not None else ""
    vbars = "".join(f"<measure>{'<attributes><key><fifths>%d</fifths></key></attributes>' % voice_key_at[1] if i == voice_key_at[0] else ''}"
                    + ("<note><rest/><duration>4</duration><voice>1</voice></note>" if i < voice_key_at[0] else
                       "<note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice></note>")
                    + "</measure>" for i in range(4))
    pbars = "".join(f"<measure>{'<attributes>' + pk + '</attributes>' if i == 0 else ''}"
                    "<note><pitch><step>D</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice></note></measure>"
                    for i in range(4))
    return ET.fromstring(f"<score-partwise><part id='P1'>{vbars}</part><part id='P2'>{pbars}</part></score-partwise>")
got = (engrave.start_key(two_parts((2, -5), -5)), engrave.start_key(two_parts((2, -3), None)))
checks[f"the key a song starts in: a voice coming in later with its key, a C intro before a key change ({got})"] = got == (-5, 0)

# A line whose staves the reader took for parts of their own (a voice and the piano's two
# hands, the brace and the system's left line missed) given back to the voice and piano.
def bar(attrs, body):
    return f"<measure><attributes>{attrs}</attributes>{body}</measure>"
HIDE, SHOW = "<staff-details print-object='no'/>", "<staff-details print-object='yes'/>"
def whole(step, octv, d=4, staff=1, voice=1):
    return (f"<note><pitch><step>{step}</step><octave>{octv}</octave></pitch><duration>{d}</duration>"
            f"<voice>{voice}</voice><staff>{staff}</staff></note>")
REST = "<note><rest measure='yes'/><duration>4</duration><voice>1</voice></note>"
G, F = "<clef><sign>G</sign><line>2</line></clef>", "<clef><sign>F</sign><line>4</line></clef>"
sc = ET.fromstring(
    "<score-partwise><part-list>" + "".join(f"<score-part id='P{i}'><part-name>{n}</part-name></score-part>"
                                            for i, n in enumerate(("Voice", "Piano", "Voice", "Voice", "Voice"), 1))
    + "</part-list>"
    + "<part id='P1'>" + bar("<divisions>1</divisions>" + G + HIDE, REST) + bar(SHOW, whole("C", 5)) + bar("", whole("D", 5)) + "</part>"
    + "<part id='P2'>" + bar("<divisions>1</divisions><staves>2</staves><clef number='1'><sign>G</sign><line>2</line></clef>"
                             "<clef number='2'><sign>F</sign><line>4</line></clef>" + HIDE, REST)
    + bar(SHOW, whole("E", 4) + "<backup><duration>4</duration></backup>" + whole("C", 3, staff=2, voice=5))
    + bar("", whole("E", 4) + "<backup><duration>4</duration></backup>" + whole("C", 3, staff=2, voice=5)) + "</part>"
    + "<part id='P3'>" + bar("<divisions>1</divisions>" + G + SHOW, whole("A", 4)) + bar(HIDE, REST) + bar("", REST) + "</part>"
    + "<part id='P4'>" + bar("<divisions>2</divisions>" + G + SHOW, whole("F", 4, d=8)) + bar(HIDE, REST) + bar("", REST) + "</part>"
    + "<part id='P5'>" + bar("<divisions>1</divisions>" + F + SHOW, whole("D", 3)) + bar(HIDE, REST) + bar("", REST) + "</part>"
    + "</score-partwise>")
fixup._join_split_parts(sc)
parts = sc.findall("part")
first = [[(n.findtext("pitch/step") + n.findtext("pitch/octave"), n.findtext("staff"), n.findtext("voice"), n.findtext("duration"))
          for n in p.find("measure").iter("note") if n.find("pitch") is not None] for p in parts]
got = ([p.get("id") for p in parts], [sp.get("id") for sp in sc.iter("score-part")], first,
       parts[1].find("measure/attributes/staff-details").get("print-object") if len(parts) > 1 else None)
checks[f"a line split into parts of their own given back to the voice and the piano's two staves ({got})"] = got == (
    ["P1", "P2"], ["P1", "P2"], [[("A4", "1", "1", "4")], [("F4", "1", "1", "8"), ("D3", "2", "5", "8")]], "yes")

# 4/4, a quarter and four beamed eighths: a beat short, but not by four lost dots
def short(types):
    return ET.fromstring("<measure>" + "".join(
        f"<note><pitch><step>E</step><octave>4</octave></pitch><duration>{d}</duration><voice>1</voice><type>{t}</type></note>"
        for t, d in types) + "</measure>")
m = short([("quarter", 4)] + [("eighth", 2)] * 4)
fixup._repair_rhythm(m, 16)
m2 = short([("quarter", 4), ("eighth", 2)] * 2)
fixup._repair_rhythm(m2, 16)
m3 = short([("quarter", 6)] + [("eighth", 2)] * 4)
m3.find("note").append(ET.Element("dot"))
fixup._repair_rhythm(m3, 18, (9, 8))
got = [len(list(x.iter("dot"))) for x in (m, m2, m3)]
checks[f"a bar short of a beat: eighths in a row not dotted, but in 9/8; quarters each before an eighth are ({got})"] = got == [0, 2, 1 + 4]

# a first bar taken for a pickup that fills its time is bar 1; a real pickup stays bar 0
def numbered(first):
    sc = ET.fromstring('<score-partwise><part id="P1"><measure number="0" implicit="yes"><attributes><divisions>4</divisions>'
                       '<time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>4</octave></pitch>'
                       f'<duration>{first}</duration><voice>1</voice></note></measure><measure number="1"/></part></score-partwise>')
    fixup._full_first_bar(sc)
    return [(m.get("number"), m.get("implicit")) for m in sc.iter("measure")]
def pickup(*lengths):
    return fixup._agreed_pickup(ET.fromstring('<score-partwise>' + "".join(
        '<part><measure number="0" implicit="yes"><attributes><divisions>4</divisions><time><beats>3</beats><beat-type>4</beat-type></time>'
        f'</attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>{d}</duration><voice>1</voice></note></measure></part>'
        for d in lengths) + "</score-partwise>"))
got = pickup(8, 8), pickup(8, 4), pickup(12, 12)
checks[f"a pickup of two beats in every voice known for one ({got})"] = got == (True, False, False)
got = numbered(16), numbered(4)
checks[f"a full first bar numbered 1, a pickup 0 ({got})"] = got == ([("1", None), ("2", None)], [("0", "yes"), ("1", None)])

# Our own reader's bars it could not read (a staff left empty, a voice short) are the ones
# read again: a full bar, a bar with the left hand empty, a short one, an empty one.
sc = ET.fromstring("""<score-partwise><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><time><beats>2</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>
<note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note><backup><duration>2</duration></backup>
<note><pitch><step>C</step><octave>3</octave></pitch><duration>2</duration><voice>5</voice><staff>2</staff></note></measure>
<measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note></measure>
<measure number="3"><note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><staff>1</staff></note><backup><duration>1</duration></backup>
<note><rest/><duration>2</duration><voice>5</voice><staff>2</staff></note></measure>
<measure number="4"/>
</part></score-partwise>""")
got = sorted(fixup._unfilled(sc) | fixup._empty_hands(sc))
checks[f"our reader's bars read again: a staff empty, a voice short, none read ({got})"] = got == [(0, 1), (0, 2), (0, 3)]

for name, ok in checks.items():
    print(("ok    " if ok else "FAIL  ") + name)
sys.exit(0 if all(checks.values()) else 1)
