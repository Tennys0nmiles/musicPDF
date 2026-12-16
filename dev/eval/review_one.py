"""review_one.py KEEPDIR PDF OUT.html: the app's Review page for a kept reading (no reader run)."""
import os, sys, pickle
sys.path.insert(0, os.environ.get('REPO', '/home/xesun/projects/transposer'))
from pathlib import Path
import numpy as np
from PIL import Image
import omr
from musicpdf import Options, process
d, pdf, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
old = pickle.load(open(d / 'book.pkl', 'rb'))
pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
book = omr.load(d / 'score.mxl', d / 'score.omr', pages)
book.text = old.text
omr.run = lambda *a, _b=book, **k: _b
import shutil, tempfile
work = Path(tempfile.mkdtemp(dir=out.parent))
for p in sorted(d.glob('page-*.png')):
    shutil.copy(p, work / p.name)
r = process(pdf, Options(semitones=0), audit=True, keep=work, title=os.environ.get('TITLE', ''))
out.write_text(r.review, encoding='utf-8')
print('flagged', r.flagged, 'review bytes', len(r.review))
if os.environ.get('DUMP'):
    import json
    d = r.review_data
    Path(os.environ['DUMP']).write_text(json.dumps({'originals': [{'bars': p['bars'], 'w': p['w'], 'h': p['h']} for p in d['pages']],
                                                    'scores': [{k: v for k, v in sc.items() if k not in ('pages', 'pics', 'img')} for sc in d['scores']]}, default=str))
if os.environ.get('XML'):
    Path(os.environ['XML']).write_bytes(r.musicxml if isinstance(r.musicxml, bytes) else Path(r.musicxml).read_bytes())
