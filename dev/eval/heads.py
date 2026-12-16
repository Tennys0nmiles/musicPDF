"""heads.py KEEPDIR TRUTH: where the detector and Audiveris put a head a step apart (in the bars
the re-reader reads), which one the answer has. Prints one line a head and a total.
(Pitches from the key only: an accidental in the bar is not counted; ledger = on ledger lines.)"""
import os, sys, pickle
from collections import Counter
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, os.path.expanduser('~/projects/transposer'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ['MUSICPDF_REBAR'] = '0'
import omr, fixup, rebar, xbars

d, truth = Path(sys.argv[1]), sys.argv[2]
old = pickle.load(open(d / 'book.pkl', 'rb'))
pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
book = omr.load(d / 'score.mxl', d / 'score.omr', pages); book.text = old.text
tree, _ = fixup.fix(book, [])
score = tree.getroot()
ans = [Counter({(t / 4, m): c for (t, m, g), c in bar.items() if not g}) for bar in xbars.pooled(Path(truth).read_bytes())]
SHARPS, FLATS = "FCGDAEB", "BEADGCF"
NAT = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def midi(diatonic, key):
    step, octave = "CDEFGAB"[diatonic % 7], diatonic // 7
    alter = (1 if step in SHARPS[:key] else 0) if key >= 0 else (-1 if step in FLATS[:-key] else 0)
    return 12 * (octave + 1) + NAT[step] + alter


tally = Counter()
parts = score.findall('part')
for system in book.systems:
    for st in system.stacks:
        for pi, part in enumerate(parts):
            rebar.SPLIT = []
            try:
                rebar.read_bar(book, system, st, pi, part, rebar._meter(part, st.measure))
            except Exception:
                pass
            for m, onset, det, aud, key, ledger in rebar.SPLIT:
                a = ans[m] if m < len(ans) else Counter()
                hd, ha = (onset, midi(det, key or 0)) in a, (onset, midi(aud, key or 0)) in a
                who = 'both' if hd and ha else 'detector' if hd else 'audiveris' if ha else 'neither'
                tally[(ledger, who)] += 1
                print(f'bar {m + 1} beat {float(onset) * 4 + 1:g}: detector {det}, audiveris {aud}, ledger {ledger}: {who}')
rebar.SPLIT = None
for ledger in (True, False):
    print('TOTAL', 'ledger' if ledger else 'staff ', {w: tally[(ledger, w)] for w in ('detector', 'audiveris', 'both', 'neither')})
