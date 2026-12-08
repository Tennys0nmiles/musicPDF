"""End-to-end check that the installed tools work together (Linux or Windows):
engrave tests/scales.musicxml to a PDF with MuseScore, read it back with Audiveris and
Tesseract, transpose it up a tone with a main-line practice track, and check the result.

    .venv/bin/python tests/smoke.py          (Windows: .venv\\Scripts\\python.exe tests\\smoke.py)
"""
import sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engrave, musicpdf  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    pdf = tmp / "scales.pdf"
    engrave._run("-o", str(pdf), str(ROOT / "tests/scales.musicxml"))
    print("engraved test sheet:", pdf.stat().st_size, "bytes")
    r = musicpdf.process(pdf, musicpdf.Options(semitones=2, tracks=("main",)),
                         lambda f, m: print(f"  {f * 100:3.0f}%  {m}", flush=True))
    with zipfile.ZipFile(__import__("io").BytesIO(r.mscz)) as z:
        mscx = next(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".mscx"))
    checks = {
        "PDF written": r.pdf.startswith(b"%PDF"),
        "G major -> A major": (r.from_key, r.to_key) == (1, 3),
        "label G Major renamed A Major": "A Major" in mscx,
        "label F Major renamed G Major": "G Major" in mscx,
        "title read": "Test Scales" in mscx,
        "practice track": len(r.tracks.get("main", b"")) > 10000,
        "no bars flagged": not r.flagged,
    }
    for name, ok in checks.items():
        print(("ok    " if ok else "FAIL  ") + name)
    sys.exit(0 if all(checks.values()) else 1)
