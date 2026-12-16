"""review_wrong.py KEEPDIR PDF MIDI OUT.html: the Review page of a kept reading with the bars
that are wrong against the answer MIDI marked (red), each with what is wrong: the notes it
lacks and the notes it has that the MIDI does not play, by beat. The app's own doubt is left
out so that only confirmed errors show. KEEPDIR/score-pages (N) limits the check to pages 1..N.

Two passes of the app's repairs on the kept reading: one to get the MusicXML, one to draw."""
import os, sys, pickle, shutil, tempfile
from collections import Counter
from fractions import Fraction
from pathlib import Path
sys.path.insert(0, os.environ.get('REPO', os.path.expanduser('~/projects/transposer')))
sys.path.insert(0, '/internal/sheets-test/harness')
import numpy as np
from PIL import Image
import omr, review
import midibars
from musicpdf import Options, process

NAMES = 'C C# D D# E F F# G G# A A# B'.split()


def name(p: int) -> str:
    return f"{NAMES[p % 12]}{p // 12 - 1}"


def our_notes(xml: bytes) -> dict[int, list[tuple]]:
    """{bar index: [(part, <note> index in the bar, onset, midi)]}, onsets as midibars takes them
    (tied-to notes, rests and grace notes left out: they are not struck)."""
    import xml.etree.ElementTree as ET
    out: dict[int, list[tuple]] = {}
    for pi, part in enumerate(ET.fromstring(xml).findall('part')):
        div = 1
        for i, m in enumerate(part.findall('measure')):
            t = last = Fraction(0)
            k = -1
            for el in m:
                if el.tag == 'attributes' and el.findtext('divisions'):
                    div = int(el.findtext('divisions'))
                elif el.tag == 'backup':
                    t -= Fraction(int(el.findtext('duration')), div)
                elif el.tag == 'forward':
                    t += Fraction(int(el.findtext('duration')), div)
                elif el.tag == 'note':
                    k += 1
                    dur = Fraction(int(el.findtext('duration') or 0), div)
                    grace = el.find('grace') is not None
                    on = last if el.find('chord') is not None else t
                    if el.find('chord') is None:
                        last = t
                        if not grace:
                            t += dur
                    if grace or el.find('pitch') is None or any(x.get('type') == 'stop' for x in el.findall('tie')):
                        continue
                    st, octv = el.findtext('pitch/step'), int(el.findtext('pitch/octave'))
                    alt = int(float(el.findtext('pitch/alter') or 0))
                    midi = 12 * (octv + 1) + {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}[st] + alt
                    out.setdefault(i, []).append((pi, k, midibars.q(on), midi))
    return out


ALIGN: dict[int, Counter] = {}   # bar index -> the MIDI's notes it was judged against (wrong bars)


def errors(xml: bytes, mid: Path, limit: int | None) -> dict[int, list[str]]:
    """{bar number: [what is wrong]} as midibars judges it (the same alignment)."""
    midi = midibars.midi_notes(mid)
    lengths, notes, ms = midibars.bars_of(xml)
    if limit is not None:
        lengths, notes = lengths[:limit], notes[:limit]
    best = None
    for unfold in (True, False):
        order = (midibars.synth.playing_order(midibars.model.read(xml).parts[0].measures)
                 if unfold and ms else list(range(len(lengths))))
        order = [i for i in order if i < len(lengths)]
        start, k, right, out, align = Fraction(0), 0, 0, {}, {}
        for i in order:
            L = lengths[i]
            beat = Fraction(1) if L >= 1 else L
            got = None
            for s in (start, start - beat, start + beat, start - L, start + L):
                lo = k
                while lo > 0 and midi[lo - 1][0] >= s:
                    lo -= 1
                while lo < len(midi) and midi[lo][0] < s:
                    lo += 1
                hi = lo
                while hi < len(midi) and midi[hi][0] < s + L:
                    hi += 1
                if Counter((t - s, p) for t, p in midi[lo:hi]) == notes[i]:
                    got = (s, hi)
                    break
            if got is None:
                hi = k
                while hi < len(midi) and midi[hi][0] < start + L:
                    hi += 1
                want = Counter((t - start, p) for t, p in midi[k:hi] if t >= start)
                miss, extra = want - notes[i], notes[i] - want
                align.setdefault(i, want)
                say = []
                if miss:
                    say.append("missing " + ", ".join(f"{name(p)} (beat {float(t) + 1:g})" for t, p in sorted(miss)[:8]))
                if extra:
                    say.append("not in the music " + ", ".join(f"{name(p)} (beat {float(t) + 1:g})" for t, p in sorted(extra)[:8]))
                if miss and extra and Counter(p for _, p in miss.elements()) == Counter(p for _, p in extra.elements()):
                    say = ["right notes on the wrong beats: " + "; ".join(say)]
                out.setdefault(i + 1, say or ["wrong"])
                got = (start, hi)
            else:
                right += 1
            start, k = got[0] + L, got[1]
        score = right / max(len(order), 1)
        if best is None or score > best[0]:
            best = (score, out, align)
    ALIGN.clear()
    ALIGN.update(best[2])
    return best[1]


def marks(xml: bytes) -> dict[str, str]:
    """{"part:bar:note": "bad" | "late"} for our notes in wrong bars: a note the MIDI does not
    play there (bad), or plays at another time in the bar (late: right note, wrong beat)."""
    ours, out = our_notes(xml), {}
    for i, want in ALIGN.items():
        left = Counter(want)
        mine = ours.get(i, [])
        for pi, k, on, midi in mine:
            if left[(on, midi)]:
                left[(on, midi)] -= 1
        pitches = Counter(p for (_, p), c in left.items() for _ in range(c))
        got = Counter((on, midi) for _, _, on, midi in mine)
        for pi, k, on, midi in mine:
            if got[(on, midi)] > want[(on, midi)]:
                got[(on, midi)] -= 1
                kind = 'late' if pitches[midi] else 'bad'
                if pitches[midi]:
                    pitches[midi] -= 1
                out[f"{pi}:{i}:{k}"] = kind
    return out


INJECT = """<style>.b.unsure{background:none!important;outline:1.5px dashed rgba(211,47,47,.55)}
.mk{position:absolute;pointer-events:none;border-radius:3px}.mk.bad{outline:2.5px solid #d32f2f;background:rgba(211,47,47,.18)}
.mk.late{outline:2.5px solid #1565c0;background:rgba(21,101,192,.13)}
#legend{font-size:.85rem;margin:.3rem 0}#legend span{padding:0 .4rem;margin-right:.6rem;border-radius:3px}</style>
<script>
const MARKS = __MARKS__;
document.querySelector('#info')?.insertAdjacentHTML('beforebegin', '<div id=legend><span style="outline:2px solid #d32f2f">wrong note (not in the music)</span><span style="outline:2px solid #1565c0">right note, wrong time (rhythm)</span><span style="outline:1.5px dashed rgba(211,47,47,.6)">bar with an error (missing notes: point at it)</span></div>');
afterDraw = () => {
  const S = D.scores[score];
  document.querySelectorAll('#right .sheet').forEach(el => {
    const q = +el.dataset.page, p = el._p;
    for (const h of S.heads) {
      const kind = h[0] === q && MARKS[h[5] + ':' + h[6] + ':' + h[7]];
      if (!kind) continue;
      const m = document.createElement('div'); m.className = 'mk ' + kind;
      m.style.cssText = `left:${100 * (h[1] - 3) / p.w}%;top:${100 * (h[2] - 3) / p.h}%;width:${100 * (h[3] + 6) / p.w}%;height:${100 * (h[4] + 6) / p.h}%`;
      el.append(m);
    }
  });
};
draw();
</script>"""


def run(d: Path, pdf: Path, work: Path):
    old = pickle.load(open(d / 'book.pkl', 'rb'))
    pages = [np.array(Image.open(p)) for p in sorted(d.glob('page-*.png'))]
    book = omr.load(d / 'score.mxl', d / 'score.omr', pages)
    import pdftext
    book.text = pdftext.PdfText(pdf, omr.DPI) or None   # (the PDF's text read again, as rescore.py does)
    omr.run = lambda *a, _b=book, **k: _b
    for p in sorted(d.glob('page-*.png')):
        shutil.copy(p, work / p.name)
    return book, process(pdf, Options(semitones=0), audit=True, keep=work)


if __name__ == '__main__':
    d, pdf, mid, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    work = Path(tempfile.mkdtemp(dir=out.parent))
    book, r = run(d, pdf, work)
    xml = r.musicxml if isinstance(r.musicxml, bytes) else Path(r.musicxml).read_bytes()
    limit = None
    if (d / 'score-pages').exists():
        n = int((d / 'score-pages').read_text())
        limit = max(st.measure for sy in book.systems if sy.sheet <= n for st in sy.stacks) + 1
    wrong = errors(xml, mid, limit)
    mk = marks(xml)
    import fixup
    fixup.FLAG_COLOR = '#000000'   # (the app's red for bars the reader doubted: off, only confirmed errors show)
    review.notes = lambda f: {i - 1: ["wrong against the answer: " + s for s in say] for i, say in wrong.items()}
    book, r = run(d, pdf, work)
    import json
    heads = {f"{h[5]}:{h[6]}:{h[7]}": h for h in r.review_data['scores'][0]['heads']}
    pitch = {f"{pi}:{i}:{k}": midi for i, ns in our_notes(xml).items() for pi, k, _, midi in ns}
    def drawn(h):
        return 12 * (h[10] + 1) + {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}[h[8]] + int(h[9] or 0) if h[8] else None
    on = sum(1 for key in mk if key in heads and drawn(heads[key]) == pitch.get(key))
    print(f"marks: {len(mk)} ({sum(v == 'bad' for v in mk.values())} wrong, {sum(v == 'late' for v in mk.values())} wrong time); "
          f"on a drawn head of the same pitch: {on}")
    add = INJECT.replace('__MARKS__', json.dumps(mk))
    page = r.review.replace('</body>', add + '</body>') if '</body>' in r.review else r.review + add
    out.write_text(page, encoding='utf-8')
    shutil.rmtree(work, ignore_errors=True)
    total = limit or len(midibars.bars_of(xml)[0])
    print(f"{pdf.stem}: {total - len(wrong)}/{total} right; wrong bars {sorted(wrong)}")
    for i in sorted(wrong):
        print(f"  bar {i}: {' | '.join(wrong[i])}")
