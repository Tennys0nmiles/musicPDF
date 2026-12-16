"""causes.py RESULTS ARGSFILE: every wrong bar of a run sorted by what is wrong in it.
Bars are compared pooled (onset, MIDI pitch), grace notes aside. Where the reading has one
bar more or fewer than the answer, the alignment with the most bars right is taken (the
answer key of Mister Gallagher puts p3's first bar at the end of p2)."""
import sys, os
from collections import Counter, defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xbars

res, args = Path(sys.argv[1]), open(sys.argv[2]).read().split()


def plain(bar):
    return Counter({(t, m): c for (t, m, g), c in bar.items() if not g})


def kind(ours, ans):
    extra, missing = ours - ans, ans - ours
    if not extra and missing:
        return "notes missing"
    if extra and not missing:
        return "extra notes"
    if sorted(m for _, m in extra.elements()) == sorted(m for _, m in missing.elements()):
        return "timing (right notes, wrong beats)"
    e, mi = sorted(extra.elements()), sorted(missing.elements())
    if len(e) == len(mi):
        diffs = {a[1] - b[1] for a, b in zip(e, mi)}
        if len(e) >= 3 and len(diffs) == 1:
            return "whole staff shifted (clef/staff)"
        same_beat = all(a[0] == b[0] for a, b in zip(e, mi))
        if same_beat and all(abs(d) in (1, 2) for d in diffs):
            return "note a step off / accidental"
        if same_beat and all(abs(d) == 12 for d in diffs):
            return "octave"
        if same_beat:
            return "wrong pitches"
    return "several things (notes missing/extra/moved)"


def features(truth):
    out = []
    for part in ET.parse(truth).getroot().findall("part"):
        for i, m in enumerate(part.findall("measure")):
            while len(out) <= i:
                out.append(set())
            if m.find(".//grace") is not None:
                out[i].add("grace")
            if m.find(".//time-modification") is not None:
                out[i].add("tuplet")
    return out


tally, where = Counter(), defaultdict(list)
total = right = 0
for a in args:
    pdf, truth = a.split("=", 1)
    name = Path(pdf).stem
    ans = [plain(b) for b in xbars.pooled(Path(truth).read_bytes())]
    total += len(ans)
    f = res / f"{name}.musicxml"
    if not f.exists():
        tally["page not read"] += len(ans)
        where["page not read"].append(name)
        continue
    ours = [plain(b) for b in xbars.pooled(f.read_bytes())]
    shifts = [0] + ([1] if len(ours) == len(ans) + 1 else [-1] if len(ours) == len(ans) - 1 else [])
    best = max(shifts, key=lambda s: sum(1 for i in range(len(ans)) if 0 <= i + s < len(ours) and ours[i + s] == ans[i]))
    if len(ours) != len(ans) and abs(len(ours) - len(ans)) > 1:
        tally["bars found wrong (layout)"] += len(ans)
        where["bars found wrong (layout)"].append(name)
        continue
    feats = features(truth)
    for i in range(len(ans)):
        j = i + best
        o = ours[j] if 0 <= j < len(ours) else Counter()
        if o == ans[i]:
            right += 1
            continue
        k = "bar missing (answer key's page split)" if not o else kind(o, ans[i])
        if i < len(feats) and feats[i]:
            k += " [" + ",".join(sorted(feats[i])) + " in bar]"
        tally[k] += 1
        where[k].append(f"{name[4:20]} {i + 1}")
print(f"right {right}/{total}")
for k, n in tally.most_common():
    print(f"{n:3d}  {k}: {', '.join(where[k][:5])}{' …' if len(where[k]) > 5 else ''}")
