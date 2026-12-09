#!/usr/bin/env python3
"""How well the music reader sees each of our engraver's symbols.

Each score is engraved with our engraver, which notes where it drew every symbol (rests,
accidentals, clefs, noteheads, dots...); the PDF is read back, and each drawn symbol is
looked for among what the reader found at that spot. Prints, per kind of symbol, how
many were found and the reader's confidence (its grade, 0-1), plus the misses' places,
and the bars that came back wrong.

    .venv/bin/python dev/symbols.py SCORE.musicxml ... [-o DIR] [--keep]

--keep leaves each score's work folder (pages, the reader's .omr) in DIR.
"""
import argparse, re, shutil, sys, tempfile, zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import audit  # noqa: E402
from engraver import glyphs as G, layout as L, model  # noqa: E402
from musicpdf import Options, process  # noqa: E402

PX = 300 / 72        # page points to pixels at the reader's resolution

# our glyph -> the reader's name for it (Audiveris shapes)
NAMES = {id(G.BLACK): "NOTEHEAD_BLACK", id(G.HALF): "NOTEHEAD_VOID", id(G.WHOLE): "WHOLE_NOTE",
         id(G.FERMATA): "FERMATA", id(G.FERMATA_BELOW): "FERMATA_BELOW",
         id(G.ACCENT): "ACCENT", id(G.TENUTO): "TENUTO", id(G.STACCATO): "STACCATO"}
NAMES.update({id(g): {"whole": "WHOLE_REST", "half": "HALF_REST", "quarter": "QUARTER_REST", "eighth": "EIGHTH_REST",
                      "16th": "ONE_16TH_REST", "32nd": "ONE_32ND_REST", "64th": "ONE_64TH_REST"}.get(k, "")
              for k, g in G.RESTS.items() if k != "breve"})
NAMES.update({id(g): {1: "SHARP", -1: "FLAT", 0: "NATURAL", 2: "DOUBLE_SHARP", -2: "DOUBLE_FLAT"}[k]
              for k, g in G.ACCIDENTALS.items()})
NAMES.update({id(g): f"{k}_CLEF" for k, g in G.CLEFS.items()})
SAME = {"FERMATA": ("FERMATA", "FERMATA_BELOW"), "FERMATA_BELOW": ("FERMATA_BELOW", "FERMATA"),
        "G_CLEF": ("G_CLEF", "G_CLEF_SMALL", "G_CLEF_8VA", "G_CLEF_8VB"),
        "F_CLEF": ("F_CLEF", "F_CLEF_SMALL", "F_CLEF_8VA", "F_CLEF_8VB"), "C_CLEF": ("C_CLEF",)}
# time-signature digits: the reader names a digit alone, or a whole common signature at once
WORDS = ["ZERO", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE"]
WHOLE_TIMES = ("TIME_TWO_TWO", "TIME_TWO_FOUR", "TIME_THREE_FOUR", "TIME_FOUR_FOUR", "TIME_FIVE_FOUR",
               "TIME_SIX_FOUR", "TIME_THREE_EIGHT", "TIME_SIX_EIGHT", "TIME_TWELVE_EIGHT")
NAMES.update({id(G.DIGITS[str(i)]): f"TIME_{w}" for i, w in enumerate(WORDS)})
SAME.update({f"TIME_{w}": (f"TIME_{w}",) + tuple(t for t in WHOLE_TIMES if w in t.split("_")[1:]) for w in WORDS})


def _tagged(fn, name):
    def make(*a, **k):
        g = fn(*a, **k)
        g.mark = name(*a, **k) if callable(name) else name
        return g
    return make


G.flag = _tagged(G.flag, lambda count, up: f"FLAG_{count}" + ("" if up else "_DOWN"))
G.augmentation_dot = _tagged(G.augmentation_dot, "AUGMENTATION_DOT")
G.brace = _tagged(G.brace, "BRACE")

MARKS: list = []     # (engraver, page, shape, box in px); a page can be laid out more than once
_draw = L.Engraver._glyph


def _glyph(self, p, g, x, y, scale=1.0, color=None, flip=False):
    name = getattr(g, "mark", None) or NAMES.get(id(g))
    if name:
        k = L.SP * scale
        xs, ys = [], []
        for poly in g.polys:
            xs += [px for px, _ in poly]
            ys += [py for _, py in poly]
        for cx, cy, rx, ry, *_ in g.ellipses:
            xs += [cx - rx, cx + rx]
            ys += [cy - ry, cy + ry]
        if flip:
            ys = [-v for v in ys]
        MARKS.append((self, p, name, ((x + min(xs) * k) * PX, (y + min(ys) * k) * PX,
                                      (x + max(xs) * k) * PX, (y + max(ys) * k) * PX)))
    return _draw(self, p, g, x, y, scale, color, flip)


L.Engraver._glyph = _glyph


def found(omr: Path) -> dict[int, list[tuple[str, float, tuple]]]:
    """What the reader found, per page: (shape, grade, box)."""
    z = zipfile.ZipFile(omr)
    out = {}
    for name in z.namelist():
        m = re.fullmatch(r"sheet#(\d+)/sheet#\d+\.xml", name)
        if not m:
            continue
        s = z.read(name).decode()
        out[int(m.group(1))] = [
            (g[1], float(g[2] or 1.0), tuple(map(int, g[3:7])))
            for g in re.findall(r'<([a-z-]+) [^>]*?shape="([A-Z_0-9]+)"(?:[^>]*?grade="([\d.]+)")?[^>]*>\s*'
                                r'<bounds x="(\d+)" y="(\d+)" w="(\d+)" h="(\d+)"', s)]
    return out


def match(marks, reads):
    """Per shape: [(mark, grade or None, what was read there instead)]."""
    res = defaultdict(list)
    used = set()
    for page, name, (x0, y0, x1, y1) in marks:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        best, other = None, []
        for i, (shape, grade, (bx, by, bw, bh)) in enumerate(reads.get(page, [])):
            if bx <= cx <= bx + bw and by <= cy <= by + bh or (abs(bx + bw / 2 - cx) < 12 and abs(by + bh / 2 - cy) < 12):
                if shape in SAME.get(name, (name,)) and (page, i) not in used:
                    best = ((page, i), grade)
                    break
                other.append(shape)
        if best and reads[best[0][0]][best[0][1]][0] not in WHOLE_TIMES:   # (both digits match a whole one)
            used.add(best[0])
        res[name].append(((page, round(cx), round(cy)), best[1] if best else None, other))
    return res


def run(score: Path, out: Path, keep: bool) -> dict:
    MARKS.clear()
    truth = score.read_bytes()
    eng = L.engrave(model.read(truth))
    last = MARKS[-1][0]
    pages = {id(pg): i + 1 for i, pg in enumerate(last.pages)}
    marks = [(pages[id(p)], name, box) for e, p, name, box in MARKS if e is last and id(p) in pages]
    work = out / score.stem
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    pdf = work / f"{score.stem}.pdf"
    pdf.write_bytes(eng.pdf)
    r = process(pdf, Options(semitones=0), keep=work)
    res = match(marks, found(work / "score.omr"))
    c = audit.check(truth, r.xml, 0, 0, 0, notes_only=True)
    print(f"\n== {score.name}: notes right in {c.bars - len(c.wrong)}/{c.bars} bars")
    for name, rows in sorted(res.items(), key=lambda kv: -len(kv[1])):
        hits = [g for _, g, _ in rows if g is not None]
        miss = [(where, other) for where, g, other in rows if g is None]
        mean = sum(hits) / len(hits) if hits else 0
        print(f"  {name:16s} {len(hits):4d}/{len(rows):<4d} grade {mean:.2f}" +
              (f"   missed at {', '.join(f'p{p}({x},{y})' + ('=' + '/'.join(o) if o else '') for (p, x, y), o in miss[:6])}"
               if miss else ""))
    for i, p in sorted(c.wrong.items())[:20]:
        print(f"  bar {i + 1}: {'; '.join(p)[:150]}")
    if not keep:
        shutil.rmtree(work)
    return {name: (sum(g is not None for _, g, _ in rows), len(rows)) for name, rows in res.items()} | \
        {"_bars": (c.bars - len(c.wrong), c.bars)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scores", nargs="+", type=Path)
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    out = a.out or Path(tempfile.mkdtemp())
    total = defaultdict(lambda: [0, 0])
    for s in a.scores:
        for k, (h, n) in run(s, out, a.keep).items():
            total[k][0] += h
            total[k][1] += n
    print("\n== all")
    for k, (h, n) in sorted(total.items(), key=lambda kv: -kv[1][1]):
        print(f"  {k:16s} {h:4d}/{n:<4d} ({100 * h / max(n, 1):.0f}%)")
