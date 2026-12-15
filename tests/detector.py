"""Check the trained symbol detector (detector.py) on a page whose signs are known: engrave
tests/scales.musicxml, draw the page as a picture, and count what the detector sees there:
a notehead for every note of the score, a clef on every staff, and the key signatures'
sharps and flats. Fails when the detector cannot run (onnxruntime, which setup installs, or
detector.onnx missing): the app then reads scans and photos without it.

    .venv/bin/python tests/detector.py          (Windows: .venv\\Scripts\\python.exe tests\\detector.py)
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pypdfium2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import clean, detector, engrave, signs  # noqa: E402


def main():
    if not detector.available():
        print("FAIL  the detector cannot run (onnxruntime missing, or detector.onnx)")
        sys.exit(1)
    xml = (ROOT / "tests/scales.musicxml").read_bytes()
    notes = sum(1 for n in ET.fromstring(xml).iter("note") if n.find("rest") is None)
    pdf = engrave.engrave_xml(xml).pdf
    page = np.asarray(pypdfium2.PdfDocument(pdf)[0].render(scale=300 / 72, grayscale=True).to_pil().convert("L"))
    staves = clean.find_staves(page, page.shape[1] // 60)
    found = detector.page(page)
    sure = [g for g in found.signs if g[5] >= signs.SURE]
    heads = [g for g in sure if signs.HEADS[0] <= g[4] <= signs.HEADS[1]]
    clefs = [g for g in sure if g[4] in signs.CLEFS]
    keys = [g for g in sure if g[4] in (signs.SHARP, signs.FLAT, signs.NATURAL)]
    # each head on a line or in a space of its staff
    tops = [t for t, *_ in staves]
    def step(g):
        y = (g[1] + g[3]) / 2
        top = min(tops, key=lambda t: abs(y + 2 * found.space - t - 4 * found.space))
        return (y - top) / (found.space / 2)
    off = max((abs(step(g) - round(step(g))) for g in heads), default=1)
    checks = {
        f"the page's staff space measured ({found.space:.1f} px)": 15 < found.space < 40,
        f"a head for every note ({len(heads)} of {notes})": len(heads) == notes,
        f"heads on their lines and spaces (at most {off:.2f} of a step off)": off < 0.3,
        f"a clef on every staff ({len(clefs)} of {len(staves)})": len(clefs) == len(staves),
        f"key signatures' sharps and flats seen ({len(keys)})": len(keys) >= 2,
    }
    for name, ok in checks.items():
        print(("ok    " if ok else "FAIL  ") + name)
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
