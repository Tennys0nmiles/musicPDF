"""maskframe.py SET [N]: a page's frame (staves, systems, bar columns: reader/frame.py) from the
detector's staffLine and barline masks, against Audiveris's, per page; and the answer's bar count."""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import omr, detector  # noqa: E402
from reader.frame import frame, DETAIL  # noqa: E402


SETS = Path('/internal/sheets-test/kept/sets')
s = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 999
args = (SETS / s / 'args.txt').read_text().split()
tot = [0, 0, 0, 0, 0, 0]
for arg in args[:n]:
    pdf, truth = arg.split('=')
    d = SETS / s / 'keep' / Path(pdf).stem
    if not (d / 'score.omr').exists():
        continue
    pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
    try:
        book = omr.load(d / 'score.mxl', d / 'score.omr', pages)
    except Exception as e:
        print(Path(pdf).stem, 'load failed', e)
        continue
    t = ET.parse(truth).getroot() if truth.endswith('xml') else None
    nt = len(t.find('part').findall('measure')) if t is not None else None
    au = {}
    for sy in book.systems:
        au.setdefault(sy.sheet, []).append((len(sy.staves), len(sy.stacks)))
    ours, detail, aud = {}, {}, {}
    for i, g in enumerate(pages, 1):
        if g.ndim == 3:
            g = np.array(Image.fromarray(g).convert('L'))
        il = float(np.median([sy.interline for sy in book.systems if sy.sheet == i])) if any(sy.sheet == i for sy in book.systems) else None
        DETAIL.clear()
        ours[i] = frame(detector.page(g, il))
        detail[i] = list(DETAIL)
        aud[i] = [[round(x.right) for x in sy.stacks] for sy in book.systems if sy.sheet == i]
    na = sum(b for v in au.values() for _, b in v)
    no = sum(b for v in ours.values() for _, b in v)
    same = sum(1 for i in au if au[i] == ours.get(i))
    tot[0] += na; tot[1] += no; tot[2] += nt or 0; tot[3] += same; tot[4] += len(au)
    tot[5] += (nt is not None and no == nt)
    print(f'{Path(pdf).stem[:34]:34} answer {nt}  audiveris {na}  ours {no}  pages same {same}/{len(au)}', flush=True)
    for i in sorted(set(au) | set(ours)):
        if au.get(i) != ours.get(i):
            print(f'    p{i} audiveris {au.get(i)}')
            print(f'    p{i} ours      {ours.get(i)}')
            for a_, o_ in zip(aud.get(i, []), detail.get(i, [])):
                if len(a_) != len(o_):
                    print('      audiveris bar ends', a_, '\n      ours           ', o_)
print('TOTAL answer', tot[2], 'audiveris', tot[0], 'ours', tot[1], 'pages same', tot[3], '/', tot[4], 'pieces ours = answer', tot[5])
