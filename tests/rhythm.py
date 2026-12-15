"""Check rhythm.py: bars whose voices do not add up, read again so that they do, only when
one reading is clearly best (no Audiveris needed).

    .venv/bin/python tests/rhythm.py          (Windows: .venv\\Scripts\\python.exe tests\\rhythm.py)
"""
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import fixup, rhythm  # noqa: E402

TYPE = {"q": ("quarter", 2), "e": ("eighth", 1), "h.": ("half", 6), "h": ("half", 4)}


def note(kind, step, x, voice, staff=1, beam=None):
    t, d = TYPE[kind]
    dot = "<dot/>" if kind.endswith(".") else ""
    b = f'<beam number="1">{beam}</beam>' if beam else ""
    return (f'<note default-x="{x}"><pitch><step>{step}</step><octave>4</octave></pitch><duration>{d}</duration>'
            f"<voice>{voice}</voice><type>{t}</type>{dot}<staff>{staff}</staff>{b}</note>")


def score(body, beats=3, staves=1):
    return ET.fromstring(f"""<score-partwise><part id="P1"><measure number="1">
<attributes><divisions>2</divisions><time><beats>{beats}</beats><beat-type>4</beat-type></time><staves>{staves}</staves></attributes>
{body}</measure></part></score-partwise>""")


def voices(s):
    m = s.find("part/measure")
    div = int(s.findtext(".//divisions"))
    return {k: [(Fraction(o, div), n.findtext("type"), n.find("time-modification") is not None) for o, n in v]
            for k, v in fixup._voices(m).items()}


checks = {}

# 3/4: quarter, then quarter + eighth twice, no "3" printed: a beat too long. Read again as
# two triplets of a quarter and an eighth, the only reading that fills the bar.
s = score(note("q", "C", 10, 1) + note("q", "D", 20, 1) + note("e", "E", 30, 1) + note("q", "F", 40, 1) + note("e", "G", 50, 1))
rhythm.solve(s)
v = voices(s)[("1", "1")]
checks[f"quarter-eighth figures made triplets ({[(float(o), t, tm) for o, t, tm in v]})"] = \
    [o for o, _, _ in v] == [0, 1, Fraction(5, 3), 2, Fraction(8, 3)] and [tm for *_, tm in v] == [False] + [True] * 4

# 4/4: five quarters, nothing else in the bar to say which three are the triplet: left as read.
s = score("".join(note("q", st, 10 * k, 1) for k, st in enumerate("CDEFG")), beats=4)
rhythm.solve(s)
v = voices(s)[("1", "1")]
checks["five quarters with no clue which three are a triplet: left as read"] = not any(tm for *_, tm in v)

# 3/4, two staves: the right hand's six eighths; the left hand's six eighths, read as
# quarters in three voices (one of them filling the bar), beside a dotted half. Merged by
# place into one line of eighths, confirmed by the right hand's notes above them.
rh = "".join(note("e", "C", 10 * (k + 1), 1, 1, beam) for k, beam in
             enumerate(["begin", "continue", "end", "begin", "continue", "end"]))
lh = (note("q", "A", 10, 5, 2) + note("q", "A", 30, 5, 2) + note("q", "A", 50, 5, 2) + "<backup><duration>6</duration></backup>"
      + note("h.", "B", 10, 6, 2) + "<backup><duration>5</duration></backup>"
      + note("q", "A", 20, 7, 2) + note("q", "A", 40, 7, 2) + "<backup><duration>3</duration></backup>"
      + note("q", "A", 60, 8, 2))
s = score(rh + "<backup><duration>6</duration></backup>" + lh, staves=2)
rhythm.solve(s)
v = voices(s)
left = {k: x for k, x in v.items() if k[0] == "2"}
line = next((x for x in left.values() if len(x) == 6), None)
checks[f"a left hand split in three voices merged into one line of eighths ({sorted(left)})"] = \
    line is not None and [o for o, _, _ in line] == [Fraction(k, 2) for k in range(6)] \
    and all(t == "eighth" for _, t, _ in line) and len(left) == 2 \
    and all(Fraction(fixup._voice_end(n), int(s.findtext(".//divisions"))) == 3
            for n in fixup._voices(s.find("part/measure")).values())

for what, good in checks.items():
    print(("ok    " if good else "FAIL  ") + what)
sys.exit(0 if all(checks.values()) else 1)
