"""ownpage.py SET PIECE...: a piece read by our own reader (reader/page.py), with no Audiveris in
it, from the pages kept for it, judged against the answer as flags.py judges a run; beside it,
the scoring run's own result. OWN_EXACT=1: a born-digital piece read from its PDF's own signs."""
import os, sys, json
from pathlib import Path
import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = str(HERE.parents[1])
sys.path.insert(0, REPO)
sys.path.insert(0, REPO + '/dev/eval')
import omr, xbars, flags  # noqa: E402
from reader import page  # noqa: E402
from reader.page import UNSURE, WHYS  # noqa: E402,F401

EXACT = os.environ.get('OWN_EXACT', '0') == '1'
LAST = {}   # ('book': the last piece's book, its frame and parts, for the app's steps after: ownapp.py)


def read_page(d: Path):
    pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
    pages = [p if p.ndim == 2 else np.array(Image.fromarray(p).convert('L')) for p in pages]
    text = None
    if EXACT:
        import pdftext
        for a in (d.parent.parent / 'args.txt').read_text().split():
            if Path(a.split('=')[0]).stem == d.name:
                text = pdftext.PdfText(Path(a.split('=')[0]), omr.DPI) or None
    xml, LAST['book'], number, read = page.read(pages, text)
    return xml, number, read


if __name__ == '__main__':
    # ownpage.py SET [PIECE...]: every piece of the set when none is named. BEFORE: runs to set
    # beside ours (default s11-all,ha7z-0: what ships, and Audiveris with no re-reader); OUT:
    # where the readings go, with summary.jsonl, a line a piece.
    import collections, traceback
    SETS = Path('/internal/sheets-test/kept/sets')
    s = sys.argv[1]
    args = dict(a.split('=') for a in (SETS / s / 'args.txt').read_text().split())
    midi = dict(x.split('=') for x in (SETS / 'mid-mut.txt').read_text().split()) if s in ('devmu', 'mut5') else {}
    runs = os.environ.get('BEFORE', 's11-all,ha7z-0').split(',')
    before = {}
    for run in runs:
        d = Path(f'/internal/sheets-test/work/flags/{run}/{s}')
        if (d / 'reasons.json').exists():
            before[run] = {r['stem']: r for r in flags.judge([d], midi)}
    out = Path(os.environ.get('OUT', '/tmp/ownpage')) / s
    out.mkdir(parents=True, exist_ok=True)
    pieces = sys.argv[2:] or sorted(Path(k).stem for k in args if (SETS / s / 'keep' / Path(k).stem).is_dir())
    for piece in pieces:
        d = SETS / s / 'keep' / piece
        truth = next(v for k, v in args.items() if Path(k).stem == piece)
        row = {'set': s, 'piece': piece}
        try:
            xml, n, nread = read_page(d)
            (out / f'{piece}.musicxml').write_bytes(xml)
            if midi:
                sys.path.insert(0, '/internal/sheets-test/harness')
                import midibars
                total, wrong = midibars.judge(xml, midi[piece])
                ours = total - len(wrong)
            else:
                t = xbars.pooled(Path(truth).read_bytes())
                total, ours = len(t), len(flags.matched(t, xbars.pooled(xml)))
            row.update(bars=total, ours=ours, found=n, read=nread, gave=dict(collections.Counter(WHYS)), unsure=sorted(UNSURE))
        except Exception as e:
            row.update(error=f'{type(e).__name__}: {e}'[:120])
            traceback.print_exc()
        for run, b in before.items():
            r = b.get(piece)
            row[run] = r['bars'] - len(r['bad']) - r['lost'] if r else None
        WHYS.clear()
        UNSURE.clear()
        print(json.dumps(row), flush=True)
        with open(out / 'summary.jsonl', 'a') as f:
            f.write(json.dumps(row) + '\n')
