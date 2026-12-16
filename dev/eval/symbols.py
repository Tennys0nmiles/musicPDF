"""symbols.py KEEPDIR TRUTH: per bar, the accidentals, augmentation dots and rests printed
(the answer), read (our reading after all repairs) and seen by the detector (score 0.5 up;
key signatures left out), and whether the bar's notes are right. One line a bar:
BAR i right|wrong acc A/O/D dots A/O/D rests A/O/D (answer/ours/detector)."""
import os, sys, pickle
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, os.path.expanduser('~/projects/transposer'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import omr, fixup, signs, xbars

ACC = {0xE260, 0xE261, 0xE262, 0xE263, 0xE264}
DOT = {0xE1E7}
REST = {0xE4E3, 0xE4E4, 0xE4E5, 0xE4E6, 0xE4E7, 0xE4E8}

d, truth = Path(sys.argv[1]), sys.argv[2]
old = pickle.load(open(d / 'book.pkl', 'rb'))
pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
book = omr.load(d / 'score.mxl', d / 'score.omr', pages); book.text = old.text
tree, _ = fixup.fix(book, [])
score = tree.getroot()


def counts(root):
    """Per measure index: (accidentals, dots, rests) printed, grace notes and hidden rests aside."""
    out = []
    for part in root.findall('part'):
        for i, m in enumerate(part.findall('measure')):
            while len(out) <= i:
                out.append([0, 0, 0])
            for n in m.iter('note'):
                if n.find('grace') is not None or n.get('print-object') == 'no':
                    continue
                out[i][0] += n.find('accidental') is not None
                out[i][1] += len(n.findall('dot'))
                out[i][2] += n.find('rest') is not None and n.find('rest').get('measure') != 'yes'
    return out


plain = lambda b: Counter({(t, m): c for (t, m, g), c in b.items() if not g})
ours_n = [plain(b) for b in xbars.pooled(ET.tostring(score))]
ans_n = [plain(b) for b in xbars.pooled(Path(truth).read_bytes())]
shifts = [0] + ([1] if len(ours_n) == len(ans_n) + 1 else [-1] if len(ours_n) == len(ans_n) - 1 else [])
shift = max(shifts, key=lambda s: sum(1 for i in range(len(ans_n)) if 0 <= i + s < len(ours_n) and ours_n[i + s] == ans_n[i]))
ours_c, ans_c = counts(score), counts(ET.parse(truth).getroot())

for system in book.systems:
    found = book._found.get(system.sheet - 1)
    if found is None:
        continue
    il = system.interline
    top, bottom = system.staves[0][0] - 3 * il, system.staves[-1][1] + 3 * il
    sure = [g for g in found.signs if g[5] >= 0.5 and top <= (g[1] + g[3]) / 2 <= bottom]
    for si, st in enumerate(system.stacks):
        mine = [g for g in sure if st.left <= (g[0] + g[2]) / 2 < st.right]
        acc = [g for g in mine if g[4] in ACC]
        if si == 0:   # (the key signature after each staff's clef is not counted)
            keep = []
            for k, (t, b) in enumerate(system.staves):
                on = [g for g in acc if signs._staff_of(system, (g[1] + g[3]) / 2, 6) == k]
                clef_end = max([g[2] for g in mine if g[4] in signs.CLEFS and signs._staff_of(system, (g[1] + g[3]) / 2, 1) == k], default=st.left)
                run, last = [], clef_end
                for g in sorted(on, key=lambda g: g[0]):
                    if g[0] - last < 1.5 * il and len(run) < 7:
                        run.append(g); last = g[2]
                keep += [g for g in on if g not in run]
            acc = keep
        det = (len(acc), sum(1 for g in mine if g[4] in DOT), sum(1 for g in mine if g[4] in REST))
        i = st.measure
        a = i - shift
        if not (0 <= a < len(ans_n)) or i >= len(ours_n):
            continue
        ok = ours_n[i] == ans_n[a]
        A, O = ans_c[a], ours_c[i]
        print(f"BAR {a + 1} {'right' if ok else 'wrong'} acc {A[0]}/{O[0]}/{det[0]} dots {A[1]}/{O[1]}/{det[1]} rests {A[2]}/{O[2]}/{det[2]}")
