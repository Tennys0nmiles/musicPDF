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

for name, ok in checks.items():
    print(("ok    " if ok else "FAIL  ") + name)
sys.exit(0 if all(checks.values()) else 1)
