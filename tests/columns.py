"""Check columns.py: bars in doubt timed again from where their notes stand on the page
(further right is later; notes lined up across the staves sound together). No Audiveris
needed.

    .venv/bin/python tests/columns.py          (Windows: .venv\\Scripts\\python.exe tests\\columns.py)
"""
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import columns, fixup  # noqa: E402

TYPE = {"q": ("quarter", 2), "e": ("eighth", 1), "h": ("half", 4)}


def note(kind, step, x, voice, staff=1, beam=None):
    t, d = TYPE[kind]
    b = f'<beam number="1">{beam}</beam>' if beam else ""
    return (f'<note default-x="{x}"><pitch><step>{step}</step><octave>4</octave></pitch><duration>{d}</duration>'
            f"<voice>{voice}</voice><type>{t}</type><staff>{staff}</staff>{b}</note>")


def score(body, beats, width):
    return ET.fromstring(f"""<score-partwise><part id="P1"><measure number="1" width="{width}">
<attributes><divisions>2</divisions><time><beats>{beats}</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>
{body}</measure></part></score-partwise>""")


def back(d):
    return f"<backup><duration>{d}</duration></backup>"


def voices(s):
    m = s.find("part/measure")
    div = int(s.findtext(".//divisions"))
    return {k: [(Fraction(o, div), n.findtext("type"), n.find("time-modification") is not None, n.find("rest") is not None)
                for o, n in v] for k, v in fixup._voices(m).items()}


def onsets(v):
    return [o for o, *_ in v]


checks = {}

# 4/4: the right hand's four quarters, the second read as an eighth; the left hand's two
# halves. The third quarter stands over the second half, so it is on beat 3: the eighth
# was a quarter.
s = score(note("q", "C", 10, 1) + note("e", "D", 60, 1) + note("q", "E", 110, 1) + note("q", "F", 160, 1) + back(7)
          + note("h", "A", 10, 5, 2) + note("h", "B", 110, 5, 2), 4, 210)
changed = columns.solve(s)
v = voices(s)
rh = v[("1", "1")]
checks[f"a quarter read as an eighth, set right by the notes it stands over ({[(float(o), t) for o, t, *_ in rh]})"] = \
    changed == {(0, 0)} and onsets(rh) == [0, 1, 2, 3] and [t for _, t, *_ in rh] == ["quarter"] * 4 \
    and onsets(v[("2", "5")]) == [0, 2]

# 2/4: three eighths with no "3" printed, then a quarter; the left hand's quarters stand
# under the first eighth and the quarter. The eighths fill the first beat: a triplet.
s = score(note("e", "E", 10, 1, beam="begin") + note("e", "F", 30, 1, beam="continue") + note("e", "G", 50, 1, beam="end")
          + note("q", "A", 70, 1) + back(5) + note("q", "C", 10, 5, 2) + note("q", "D", 70, 5, 2), 2, 110)
changed = columns.solve(s)
rh = voices(s)[("1", "1")]
checks[f"three eighths in a beat made a triplet ({[(float(o), tm) for o, _, tm, _ in rh]})"] = \
    changed == {(0, 0)} and onsets(rh) == [0, Fraction(1, 3), Fraction(2, 3), 1] and [tm for _, _, tm, _ in rh] == [True] * 3 + [False]

# A bar that runs over its 3/4 but whose notes stand evenly and line up as read (the time
# signature was misread, or the bar is longer): nothing on the page says the reading is
# wrong, so it is left as read.
s = score(note("q", "C", 10, 1) + note("q", "D", 60, 1) + note("q", "E", 110, 1) + note("q", "F", 160, 1) + back(8)
          + note("h", "A", 10, 5, 2) + note("h", "B", 110, 5, 2), 3, 210)
before = ET.tostring(s)
changed = columns.solve(s)
checks["a bar too long whose page agrees with the reading: left as read"] = not changed and ET.tostring(s) == before

# A bar that adds up: untouched, to the byte (its divisions too).
s = score(note("q", "C", 10, 1) + note("q", "D", 60, 1) + note("h", "E", 110, 1) + back(8)
          + note("h", "A", 10, 5, 2) + note("h", "B", 110, 5, 2), 4, 210)
before = ET.tostring(s)
checks["a bar that adds up: untouched"] = not columns.solve(s) and ET.tostring(s) == before

for what, good in checks.items():
    print(("ok    " if good else "FAIL  ") + what)
sys.exit(0 if all(checks.values()) else 1)
