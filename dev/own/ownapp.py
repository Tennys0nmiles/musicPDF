"""ownapp.py SET PIECE...: our reader's page through the app's steps after reading (chords.detect,
fixup.fix, engraving as musicpdf.process runs them, omr.run standing in with our book), each
piece's score judged as ownpage.py judges it, beside our reader's own score. OUT: where the
readings go (summary.jsonl, a line a piece: ours, app, flagged). OWN_REPO: the code (a
snapshot), default this one. The detector's pages cached as in ownc.py."""
import json, os, sys, tempfile, traceback
from pathlib import Path
HERE = Path(__file__).resolve().parent
REPO = os.environ.get('OWN_REPO', str(HERE.parents[1]))
sys.path[:0] = [REPO, REPO + '/dev/own', REPO + '/dev/eval']
import foundcache  # noqa: F401,E402  (patches detector.page)
import ownpage, omr, xbars, flags  # noqa: E402
from musicpdf import Options, process  # noqa: E402

SETS = Path('/internal/sheets-test/kept/sets')
s = sys.argv[1]
args = dict(a.split('=') for a in (SETS / s / 'args.txt').read_text().split())
midi = dict(x.split('=') for x in (SETS / 'mid-mut.txt').read_text().split()) if s in ('devmu', 'mut5') else {}
out = Path(os.environ.get('OUT', '/tmp/ownapp')) / s
out.mkdir(parents=True, exist_ok=True)


def judge(xml, piece, truth):
    if midi:
        sys.path.insert(0, '/internal/sheets-test/harness')
        import midibars
        total, wrong = midibars.judge(xml, midi[piece])
        return total, total - len(wrong)
    t = xbars.pooled(Path(truth).read_bytes())
    return len(t), len(flags.matched(t, xbars.pooled(xml)))


for piece in sys.argv[2:]:
    d = SETS / s / 'keep' / piece
    pdf = next(Path(k) for k in args if Path(k).stem == piece)
    truth = args[str(pdf)]
    row = {'set': s, 'piece': piece}
    try:
        xml, n, nread = ownpage.read_page(d)
        book = ownpage.LAST['book']
        unsure = sorted(ownpage.UNSURE)
        total, ours = judge(xml, piece, truth)
        with tempfile.TemporaryDirectory() as tmp:
            import zipfile
            book.mxl = Path(tmp) / 'score.mxl'   # (as Audiveris writes it, what fixup reads)
            with zipfile.ZipFile(book.mxl, 'w') as z:
                z.writestr('META-INF/container.xml', '<?xml version="1.0"?><container><rootfiles>'
                           '<rootfile full-path="score.musicxml"/></rootfiles></container>')
                z.writestr('score.musicxml', xml)
            for k in ('chord_names', 'lyrics', 'texts', 'dynamics', 'clef_missed'):
                setattr(book, k, getattr(book, k, None) or [])
            book.clefless = getattr(book, 'clefless', None) or set()
            if getattr(book, 'text', None) is None:
                import pdftext
                try:
                    book.text = pdftext.PdfText(pdf, omr.DPI) or None
                except Exception:
                    book.text = None
            omr.run = lambda *a, _b=book, **k: _b
            r = process(pdf, Options(semitones=0))
        (out / f'{piece}.musicxml').write_bytes(r.xml)
        _, app = judge(r.xml, piece, truth)
        row.update(bars=total, ours=ours, app=app, flagged=list(r.flagged), unsure=[u + 1 for u in unsure])
    except Exception as e:
        row.update(error=f'{type(e).__name__}: {e}'[:160])
        traceback.print_exc()
    ownpage.WHYS.clear()
    ownpage.UNSURE.clear()
    print(json.dumps(row), flush=True)
    with open(out / 'summary.jsonl', 'a') as f:
        f.write(json.dumps(row) + '\n')
