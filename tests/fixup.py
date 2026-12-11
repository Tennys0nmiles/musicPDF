"""Check fixup.py's reading of the reader's marks: notes it saw but could not place in time
come with an id "mp-untimed-N"; their bars are flagged and the ids taken off (no Audiveris
needed).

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
for name, ok in checks.items():
    print(("ok    " if ok else "FAIL  ") + name)
sys.exit(0 if all(checks.values()) else 1)
