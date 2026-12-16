"""causes.py RESULTS XBARSLOG ARGSFILE: every wrong bar of a run sorted by what is wrong in it
(from the notes extra and missing, as barsdiff.py gives them, and what the answer's bar holds)."""
import re, subprocess, sys, os
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
res, log, args = Path(sys.argv[1]), sys.argv[2], open(sys.argv[3]).read().split()
STEPS = "CDEFGAB"


def parse(item):
    m = re.match(r"([A-G])(#|b|##|bb)?(-?\d+)@([\d.]+)", item)
    if not m:
        return None
    step, acc, octave, beat = m.groups()
    return STEPS.index(step) + 7 * int(octave), acc or "", float(beat)


def features(truth, n):
    bars = ET.parse(truth).getroot().find("part").findall("measure")
    out = set()
    for part in ET.parse(truth).getroot().findall("part"):
        ms = part.findall("measure")
        if n - 1 < len(ms):
            m = ms[n - 1]
            if m.find(".//grace") is not None:
                out.add("grace")
            if m.find(".//time-modification") is not None:
                out.add("tuplet")
    return out


def kind(extra, missing):
    e, mi = [parse(x) for x in extra], [parse(x) for x in missing]
    e, mi = [x for x in e if x], [x for x in mi if x]
    if not e and mi:
        return "notes missing"
    if e and not mi:
        return "extra notes"
    if sorted((d, a) for d, a, _ in e) == sorted((d, a) for d, a, _ in mi):
        return "timing (right notes, wrong beats)"
    if len(e) == len(mi):
        diffs = Counter()
        for (d1, a1, b1), (d2, a2, b2) in zip(sorted(e, key=lambda x: (x[2], x[0])), sorted(mi, key=lambda x: (x[2], x[0]))):
            diffs[("same" if d1 == d2 else "step" if abs(d1 - d2) == 1 else "octave" if abs(d1 - d2) == 7 else "other", b1 == b2)] += 1
        if len(e) >= 3 and len({d1 - d2 for (d1, _, _), (d2, _, _) in zip(sorted(e), sorted(mi))}) == 1 and e[0][0] != mi[0][0]:
            return "whole staff shifted (clef/staff)"
        (what, same_beat), _ = diffs.most_common(1)[0]
        if what == "same" and same_beat:
            return "accidental"
        if what == "step":
            return "note a step off"
        if what == "octave":
            return "octave"
        return "wrong pitches"
    return "several things (notes missing/extra/moved)"


tally, where = Counter(), defaultdict(list)
for line in open(log):
    m = re.match(r"(\S+): (\d+)/(\d+) bars \((\d+) read\).*wrong \[([^\]]*)\]", line)
    if not m:
        continue
    name, nbars, nread = m.group(1), int(m.group(3)), int(m.group(4))
    wrong = [int(x) for x in m.group(5).split(",") if x.strip()]
    truth = next(a.split("=", 1)[1] for a in args if f"/{name}.pdf=" in a)
    if nread != nbars:
        tally["bars found wrong (layout: bars split/merged/missed)"] += len(wrong)
        where["bars found wrong (layout: bars split/merged/missed)"].append(f"{name}({len(wrong)})")
        continue
    out = subprocess.run([sys.executable, "-I", f"{HERE}/barsdiff.py", str(res / f"{name}.musicxml"), truth],
                         capture_output=True, text=True).stdout
    diff = {}
    for l in out.splitlines():
        mm = re.match(r"bar (\d+): extra \[([^\]]*)\] missing \[([^\]]*)\]", l)
        if mm:
            diff[int(mm.group(1))] = ([x.strip() for x in mm.group(2).split(",") if x.strip()],
                                      [x.strip() for x in mm.group(3).split(",") if x.strip()])
    for b in wrong:
        f = features(truth, b)
        k = kind(*diff[b]) if b in diff else "rests/ties/other (no note differs)"
        if f:
            k += " [" + ",".join(sorted(f)) + " in bar]"
        tally[k] += 1
        where[k].append(f"{name[4:20]} {b}")
for k, n in tally.most_common():
    print(f"{n:3d}  {k}: {', '.join(where[k][:6])}{' …' if len(where[k]) > 6 else ''}")
print(f"{sum(tally.values()):3d}  TOTAL wrong")
