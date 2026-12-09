"""Check our own music reader (stage by stage as it grows; no Audiveris): engrave
tests/scales.musicxml with our engraver, render it with PDFium and find the staves,
systems and measures again.

    .venv/bin/python tests/reader.py          (Windows: .venv\\Scripts\\python.exe tests\\reader.py)
"""
import sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engrave, omr  # noqa: E402
from reader import staves  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    pdf = tmp / "scales.pdf"
    pdf.write_bytes(engrave.engrave_xml((ROOT / "tests/scales.musicxml").read_bytes()).pdf)
    pages = omr.rasterize(pdf, tmp)
    page = staves.find(pages[0])
    bars = [len(s.measures(page.space)) for s in page.systems]
    checks = {
        "one page": len(pages) == 1,
        f"2 staves ({len(page.staves)})": len(page.staves) == 2,
        f"staff height about 0.28 inch ({4 * page.space / omr.DPI:.2f})": 0.2 * omr.DPI < 4 * page.space < 0.4 * omr.DPI,
        f"2 systems of 4 measures ({bars})": bars == [4, 4],
    }
    for name, ok in checks.items():
        print(("ok    " if ok else "FAIL  ") + name)
    if not all(checks.values()):
        print(f"space {page.space:.2f} thickness {page.thickness}")
        for s in page.systems:
            print(f"system x {s.x0}..{s.x1}  barlines", [[(round(b.x), b.width) for b in g] for g in s.barlines])
    sys.exit(0 if all(checks.values()) else 1)
