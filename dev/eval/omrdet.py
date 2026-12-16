"""omrdet.py SRC OUT [READER]: rerun Audiveris (READER: its bin/Audiveris) on each kept page folder
in SRC, with the detector's symbols given (MUSICPDF_DETECTED), into OUT/<name>/ as SRC keeps them
(score.mxl, score.omr, page PNGs, book.pkl with the old OCR text). DET=0: no detector given."""
import os, sys, shutil, pickle
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, os.environ.get('REPO', os.path.expanduser('~/projects/transposer')))
import omr, tools, detector, signs

src, out = Path(sys.argv[1]), Path(sys.argv[2])
if len(sys.argv) > 3:
    omr.AUDIVERIS = tools.AUDIVERIS = Path(sys.argv[3])
only = os.environ.get('ONLY')
for d in sorted(p for p in src.iterdir() if p.is_dir()):
    if only and only not in d.name:
        continue
    o = out / d.name
    if (o / 'score.mxl').exists():
        continue
    o.mkdir(parents=True, exist_ok=True)
    pngs = sorted(d.glob('page-*.png'))
    pages = [np.array(Image.open(p).convert('L')) for p in pngs]
    for p in pngs:
        shutil.copy(p, o / p.name)
    det = o / 'detected'
    det.mkdir(exist_ok=True)
    if os.environ.get('DET', '1') != '0':
        for i, g in enumerate(pages, 1):
            f = detector.page(g)
            with open(det / f'sheet-{i}.tsv', 'w') as fh:
                for s in f.signs:
                    fh.write(f'{s[0]:.1f} {s[1]:.1f} {s[2]:.1f} {s[3]:.1f} {s[4]} {s[5]:.3f}\n')
    os.environ['MUSICPDF_DETECTED'] = str(det)
    imgs = [omr._binarize(p) for p in pages]
    try:
        omr._audiveris(imgs, o, None)
    except Exception as e:
        print(d.name, 'FAILED', e, flush=True)
        continue
    old = pickle.load(open(d / 'book.pkl', 'rb'))
    pickle.dump(old, open(o / 'book.pkl', 'wb'))
    print(d.name, 'done', flush=True)
