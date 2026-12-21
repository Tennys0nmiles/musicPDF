"""Check the bar re-reader (rebar.py) on a page whose notes are known: engrave a short piano
piece (chords, a dotted half and its quarter, beamed eighths, two voices on a staff, a whole
note under moving notes, a rest, an accidental carried through a bar, a dotted chord), draw the page as a
picture, find its staves and bars (reader/staves.py), run the detector, and read every bar
again from what it sees. Each bar must read back as written, and once written into the score
(rebar._write) the score must still engrave.

    .venv/bin/python tests/rebar.py          (Windows: .venv\\Scripts\\python.exe tests\\rebar.py)
"""
import copy
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pypdfium2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import detector, engrave, rebar  # noqa: E402
from omr import Stack, System  # noqa: E402
from reader import staves as staff_finder  # noqa: E402

DIV = 12  # divisions per quarter (thirds too: a triplet)
# per bar, per staff, per voice: notes as (pitches or "r", quarters, dots, stem); pitches
# as "C5", "F#4", "Fn4" (a natural printed)
BARS = [
    {1: [[(["G4"], 3, 1, "up"), (["A4"], 1, 0, "up")],
         [(["C4", "E4"], 1, 0, "down")] * 4],
     2: [[(["C3"], 4, 0, None)]]},
    {1: [[(["C5"], .5, 0, "up"), (["D5"], .5, 0, "up"), (["E5"], .5, 0, "up"), (["F#5"], .5, 0, "up"),
          (["G5"], 1, 0, "down"), ("r", 1, 0, None)]],
     2: [[(["C3", "G3"], 2, 0, "down"), (["D3"], 1, 0, "down"), ("r", 1, 0, None)]]},
    {1: [[(["C5", "E5", "G5"], 1, 0, "down"), (["Fn4"], 2, 0, "up"), (["F4"], 1, 0, "up")]],
     2: [[("r", 1, 0, None), (["G2"], 1, 0, "up"), (["G2", "D3"], 2, 0, "up")]]},
    {1: [[(["D5"], 4, 0, None)],
         [(["B4"], 1, 0, "down"), (["A4"], 1, 0, "down"), (["G4"], 1, 0, "down"), (["F#4"], 1, 0, "down")]],
     2: [[(["G2", "B2"], 1.5, 1, "up"), (["A2"], .5, 0, "up"), (["B2"], 2, 0, "up")]]},   # (a dotted chord: a dot by each head)
    {1: [[(["C5"], .5, 0, "down", 1), (["D5"], .5, 0, "down", 1), (["E5"], .5, 0, "down", 1),
          (["F#5"], 1, 0, "down"), (["G5"], 2, 0, "down")]],
     2: [[(["C3"], 4, 0, None)]]},
]
TYPES = {4: "whole", 3: "half", 2: "half", 1.5: "quarter", 1: "quarter", .5: "eighth"}


def score() -> bytes:
    root = ET.Element("score-partwise", version="4.0")
    pl = ET.SubElement(root, "part-list")
    sp = ET.SubElement(pl, "score-part", id="P1")
    ET.SubElement(sp, "part-name").text = "Piano"
    part = ET.SubElement(root, "part", id="P1")
    for i, bar in enumerate(BARS):
        m = ET.SubElement(part, "measure", number=str(i + 1))
        if i == 0:
            a = ET.SubElement(m, "attributes")
            ET.SubElement(a, "divisions").text = str(DIV)
            ET.SubElement(ET.SubElement(a, "key"), "fifths").text = "1"
            t = ET.SubElement(a, "time")
            ET.SubElement(t, "beats").text = "4"
            ET.SubElement(t, "beat-type").text = "4"
            ET.SubElement(a, "staves").text = "2"
            for n, (sign, line) in enumerate((("G", 2), ("F", 4)), 1):
                c = ET.SubElement(a, "clef", number=str(n))
                ET.SubElement(c, "sign").text = sign
                ET.SubElement(c, "line").text = str(line)
        first = True
        for staff, voices in bar.items():
            for v, notes in enumerate(voices):
                if not first:
                    b = ET.SubElement(m, "backup")
                    ET.SubElement(b, "duration").text = str(4 * DIV)
                first = False
                eighths = [k for k, nt in enumerate(notes) if nt[1] == .5 and nt[0] != "r" and nt[2] == 0]
                trip = [k for k, nt in enumerate(notes) if len(nt) > 4]
                for k, (pitches, q, dots, stem, *tup) in enumerate(notes):
                    for j, p in enumerate(["r"] if pitches == "r" else pitches):
                        n = ET.SubElement(m, "note")
                        if j:
                            ET.SubElement(n, "chord")
                        if p == "r":
                            ET.SubElement(n, "rest")
                        else:
                            pe = ET.SubElement(n, "pitch")
                            ET.SubElement(pe, "step").text = p[0]
                            if "#" in p:
                                ET.SubElement(pe, "alter").text = "1"
                            ET.SubElement(pe, "octave").text = p[-1]
                        ET.SubElement(n, "duration").text = str(int(q * DIV * (2 / 3 if tup else 1)))
                        ET.SubElement(n, "voice").text = str(1 + v + 4 * (staff - 1))
                        ET.SubElement(n, "type").text = TYPES[q]
                        for _ in range(dots):
                            ET.SubElement(n, "dot")
                        if p != "r" and "n" in p:
                            ET.SubElement(n, "accidental").text = "natural"
                        if tup:
                            tm = ET.SubElement(n, "time-modification")
                            ET.SubElement(tm, "actual-notes").text = "3"
                            ET.SubElement(tm, "normal-notes").text = "2"
                        if stem and p != "r":
                            ET.SubElement(n, "stem").text = stem
                        ET.SubElement(n, "staff").text = str(staff)
                        group = trip if k in trip else [e for e in eighths if e not in trip]
                        if k in group and len(group) > 1 and j == 0:
                            ET.SubElement(n, "beam", number="1").text = (
                                "begin" if k == group[0] else "end" if k == group[-1] else "continue")
                        if tup and j == 0 and k in (trip[0], trip[-1]):
                            ET.SubElement(ET.SubElement(n, "notations"), "tuplet", type="start" if k == trip[0] else "stop")
                    # (the pitch "Fn4": a natural printed; its pitch is F)
        for n in m.iter("step"):
            n.text = n.text[0]
    return ET.tostring(root)


def main():
    if not detector.available():
        print("FAIL  the detector cannot run (onnxruntime missing, or detector.onnx)")
        sys.exit(1)
    xml = score()
    pdf = engrave.engrave_xml(xml).pdf
    gray = np.asarray(pypdfium2.PdfDocument(pdf)[0].render(scale=300 / 72, grayscale=True).to_pil().convert("L"))
    page = staff_finder.find(gray)
    found = detector.page(gray, page.space)
    # The engraver prints a triplet's 3 as small italic text, not in the music font: the
    # detector, trained on music fonts, does not see it. Put it where the PDF printed it.
    doc = pypdfium2.PdfDocument(pdf)
    tp, h = doc[0].get_textpage(), doc[0].get_height()
    k = 300 / 72
    for i in range(tp.count_chars()):
        if tp.get_text_range(i, 1) == "3":
            l, b, r, t = tp.get_charbox(i)
            box = (l * k, (h - t) * k, r * k, (h - b) * k)
            if not any(g[4] == rebar.TRIPLET and abs(g[0] - box[0]) < 20 and abs(g[1] - box[1]) < 20 for g in found.signs):
                found.signs.append((*box, rebar.TRIPLET, 0.9))
    sy = page.systems[0]
    sts = [page.staves[k] for k in sy.staves]
    x0 = sts[0].x0
    staves = [(s.y(0, x0), s.y(4, x0)) for s in sts]
    cols = sy.measures(page.space)
    system = System(1, staves, [Stack(i, int(a), int(b), []) for i, (a, b) in enumerate(cols)], [(0, 1), (0, 2)])
    book = SimpleNamespace(systems=[system], heads=[], pages=[gray], _found={0: found})
    root = ET.fromstring(xml)
    part = root.find("part")
    checks = {f"the page's bars found ({len(cols)} of {len(BARS)})": len(cols) == len(BARS)}
    joined = sorted((round(x), t, b) for x, t, b in rebar._joined([(100.0, 10.0, 30.0), (100.5, 40.0, 70.0), (130.0, 10.0, 70.0)], 20.0))
    checks[f"a stem the mask breaks at a head joined, the stem beside it kept apart ({joined})"] = \
        joined == [(100, 10.0, 70.0), (130, 10.0, 70.0)]
    out = copy.deepcopy(root)
    for st in system.stacks[:len(BARS)]:
        m = part.findall("measure")[st.measure]
        read = rebar.read_bar(book, system, st, 0, part, Fraction(1))
        ok = read is not None and rebar._ours(read) == rebar._as_read(m, DIV)
        lengths = read is not None and sorted(
            (str(e.onset), str(e.length)) for _, vs in read for g in vs for e in g) == sorted(
            (str(t), str(Fraction(int(n.findtext("duration")), 4 * DIV)))
            for _, t, n in rebar.signs._walk_measure(m, DIV) if n.find("chord") is None)
        checks[f"bar {st.measure + 1} read back: its notes{'' if ok else ' NOT'} as written, "
               f"their times and lengths{'' if lengths else ' NOT'}"] = ok and lengths
        if read is not None:
            rebar._write(out.find("part").findall("measure")[st.measure], read, DIV, st, Fraction(1))
    # one hand read alone (the other hand's staff kept as it stood): bar 2's right hand
    st = system.stacks[1]
    alone = rebar.read_bar(book, system, st, 0, part, Fraction(1), only=0)
    orig = part.findall("measure")[st.measure]
    m2 = out.find("part").findall("measure")[st.measure]
    m2[:] = copy.deepcopy(orig)[:]
    if alone is not None:
        rebar._write(m2, alone, DIV, st, Fraction(1), keep={2})
    ends, t = {}, Fraction(0)
    for el in m2:
        d = Fraction(int(el.findtext("duration") or 0), 4 * DIV)
        if el.tag == "backup":
            t -= d
        elif el.tag in ("note", "forward") and el.find("chord") is None:
            t += d
            ends[(el.findtext("staff"), el.findtext("voice"))] = t
    checks[f"one hand read alone, the other kept: {[s for s, _ in alone] if alone else None}, every voice to the bar's end"] = \
        alone is not None and [s for s, _ in alone] == [1] and rebar._as_read(m2, DIV) == rebar._as_read(orig, DIV) \
        and set(ends.values()) == {Fraction(1)}
    try:
        engrave.engrave_xml(ET.tostring(out))
        drawn = True
    except Exception as e:   # noqa: BLE001
        print("      ", type(e).__name__, e)
        drawn = False
    checks["the bars written back into the score, which still engraves"] = drawn
    timing(checks)
    threes(checks)
    for name, ok in checks.items():
        print(("ok    " if ok else "FAIL  ") + name)
    sys.exit(0 if all(checks.values()) else 1)


def threes(checks: dict):
    """Triplets with no 3 printed: a rest and two beamed eighths, then three (their beam broken
    in two by the mask), make two beats; six eighths under one beam are left alone."""
    E8, head = Fraction(1, 8), (0, 0, 10, 8, rebar.BLACK, 0.9)

    def ev(x, beams, rest=False):
        return rebar.Event(0, x, [] if rest else [head], (x, 0, x + 8, 20, 0xE4E6, 0.9) if rest else None,
                           E8, 0, None if rest else False, beams=frozenset(beams))
    bar = [ev(10, (), True), ev(30, {1}), ev(50, {1}), ev(70, {2}), ev(90, {3}), ev(110, {3})]
    changed = rebar._beamed_threes(bar, 20.0)
    timed = rebar._assemble(bar, Fraction(1, 2), 20.0, None, False) if changed else None
    checks[f"unmarked triplets: a rest and two eighths, then three, as two beats ({len(changed)} made triplets, "
           f"{'timed' if timed else 'not timed'})"] = len(changed) == 6 and timed is not None
    one_beam = [ev(10 + 20 * i, {1}) for i in range(6)]
    checks["... six eighths under one beam left alone"] = rebar._beamed_threes(one_beam, 20.0) == []
    # (a born-digital page: its beams are exact, so a three not under one beam is no triplet,
    # and the search tries only what a printer leaves out)
    split = [ev(10 + 20 * i, {1 + i // 2}) for i in range(6)]
    checks["... on an exact page, threes not under one beam left alone"] = (
        rebar._beamed_threes(split, 20.0, together=True) == []
        and len(rebar._beamed_threes([ev(10 + 20 * i, {1 + i // 3}) for i in range(6)], 20.0, together=True)) == 6)

    class Exact:
        exact, signs, masks = True, (), {}
    names = {f[1] for f in rebar._triplet_readings([ev(10, ()), ev(30, ()), ev(50, ())], 20.0, Exact())}
    checks[f"... on an exact page only print conventions are tried ({sorted(names)})"] = (
        names <= {"runs of triplets", "bar of triplets", "bar of triplets, beat rests plain"})


def timing(checks: dict):
    """When notes start, from where they stand: events made by hand, 10 to a staff space."""
    Q, E, H, W = Fraction(1, 4), Fraction(1, 8), Fraction(1, 2), Fraction(1)

    def ev(staff, x, base, y, up=True, beam=(), shape=None, dots=0):
        shape = shape or {H: rebar.HALF, W: rebar.WHOLE}.get(base, rebar.BLACK)
        return rebar.Event(staff, x + (6 if up else -6), [(x - 6, y - 5, x + 6, y + 5, shape, .9)], None, base, dots,
                           up if shape != rebar.WHOLE else None, beams=frozenset(beam))

    def bar_rest(staff, x):
        return rebar.Event(staff, x, [], (x - 6, 0, x + 6, 5, rebar.WHOLE_REST, .9), W)

    def onsets(events, length=W, fixes=False, found=None):
        return None if rebar._assemble(events, length, 10, found, fixes) is None else [str(e.onset) for e in events]

    # three eighths under one beam, close and a step apart, in the time of two (their 3 not
    # seen): not read by starting two of them together
    got = onsets([ev(0, 20 * k, E, 40 - 5 * k, beam={1}) for k in range(3)], length=Q)
    checks[f"notes under one beam never started together ({got})"] = got is None
    # a whole rest in the middle of its bar, quarters on the other staff
    got = onsets([bar_rest(0, 150)] + [ev(1, 80 * k, Q, 100) for k in range(4)])
    checks[f"a bar's rest counted from its start, wherever it stands ({got})"] = got == ["0", "0", "1/4", "1/2", "3/4"]
    # a line that starts on the lower staff and crosses to the upper at the half bar
    low = [ev(1, 60 * k, E, 100, beam={1}) for k in range(4)] + [ev(1, 0, W, 130)]
    high = [ev(0, 240 + 60 * k, E, 40, beam={2}) for k in range(4)]
    got = onsets(low + high)
    checks[f"a line crossing from one hand's staff to the other's ({got})"] = got == ["0", "1/8", "1/4", "3/8", "0", "1/2", "5/8", "3/4", "7/8"]
    # (with no voice filling the bar: read as one line passing from staff to staff, the
    # staves' voices end to start)
    got = onsets(low[:4] + high)
    checks[f"... and with no voice filling the bar, as one line ({got})"] = got == ["0", "1/8", "1/4", "3/8", "1/2", "5/8", "3/4", "7/8"]
    # a half note's hole filled with ink: read as a quarter, the bar is a beat short
    short = [ev(0, 0, Q, 40, shape=rebar.BLACK)] + [ev(0, 160 + 60 * k, E, 40, beam={1}) for k in range(4)]
    got = onsets(short), onsets(short, fixes=True)
    checks[f"a half note filled with ink read as one ({got})"] = got == (None, ["0", "1/2", "5/8", "3/4", "7/8"])

    class Exact:
        exact, signs = True, ()
    short = [ev(0, 0, Q, 40, shape=rebar.BLACK)] + [ev(0, 160 + 60 * k, E, 40, beam={1}) for k in range(4)]
    got = onsets(short, fixes=True, found=Exact())
    checks[f"... not on a born-digital page, whose heads are as printed ({got})"] = got is None
    two = [ev(0, 80 * k, Q, 40) for k in range(3)]
    got = onsets(two, fixes=True)
    checks[f"... nor where any of three quarters might be the half ({got})"] = got is None
    # a voice's chord pushed aside by the other's half note, both on the second beat of 3/4
    push = [ev(0, 0, Q, 40), ev(0, 100, H, 50, up=False), ev(0, 117, H, 20)]
    got = onsets(push, length=Fraction(3, 4))
    checks[f"a chord pushed aside by another voice's note starts with it ({got})"] = got == ["0", "1/4", "1/4"]

    # ledger lines below a staff (line 0-40, 10 a space): the second hidden by the head on it
    mask = np.zeros((90, 60))
    mask[50:52, 10:50] = 1.0
    found = SimpleNamespace(masks={"ledgerLine": mask}, cell=1.0)
    at = lambda y: rebar._ledger_pos(found, (20, y - 5, 32, y + 5), 0.0, 10.0, 10.0, True)   # noqa: E731
    got = [at(51), at(56), at(58.5)]
    mask[59:61, 20:22] = 1.0   # (a trace of the second line at the head's side)
    got.append(at(59))
    checks[f"ledger lines counted; one hidden by its own head told by its trace ({got})"] = got == [6, 7, 7, 8]


if __name__ == "__main__":
    main()
