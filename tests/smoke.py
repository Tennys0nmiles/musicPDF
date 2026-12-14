"""End-to-end check that the installed tools work together (Linux, macOS or Windows):
engrave tests/scales.musicxml to a PDF with our engraver, read it back with Audiveris and
our text reader, transpose it up a tone with a main-line practice track and the before/after
audit, and check the result: the notes as read must match the sheet's own score.

    .venv/bin/python tests/smoke.py          (Windows: .venv\\Scripts\\python.exe tests\\smoke.py)
"""
import json, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import audit, engrave, musicpdf  # noqa: E402



def review_ok(page: str) -> bool:
    """The review page holds the original's pages and both scores, each with the same bars."""
    d = json.loads(page.split("<script id=data type=application/json>", 1)[1].split("</script>", 1)[0])
    bars = sorted(b[0] for p in d["pages"] for b in p["bars"])
    return len(bars) > 0 and len(d["scores"]) == 2 and all(bars == list(range(len(s["bars"]))) for s in d["scores"])


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    pdf = tmp / "scales.pdf"
    truth = (ROOT / "tests/scales.musicxml").read_bytes()
    pdf.write_bytes(engrave.engrave_xml(truth).pdf)
    print("engraved test sheet:", pdf.stat().st_size, "bytes")
    r = musicpdf.process(pdf, musicpdf.Options(semitones=2, tracks=("main",)),
                         lambda f, m: print(f"  {f * 100:3.0f}%  {m}", flush=True), audit=True)
    read = audit.check(truth, r.xml, 0, 1, 1)
    (tmp / "audit.html").write_text(r.audit, encoding="utf-8")
    out_xml = r.musicxml.decode("utf-8")
    checks = {
        "PDF written": r.pdf.startswith(b"%PDF"),
        "G major -> A major": (r.from_key, r.to_key) == (1, 3),
        "label G Major renamed A Major": "A Major" in out_xml,
        "label F Major renamed G Major": "G Major" in out_xml,
        "title read": "Test Scales" in out_xml,
        "practice track": len(r.tracks.get("main", b"")) > 10000,
        "no bars flagged": not r.flagged,
        f"every note read right ({read.notes} notes)": read.ok and read.notes > 20,
        "audit: transposition checked": "✓ Transposition:</b> All" in r.audit,
        "audit: original page shown": "alt='Original, line 1'" in r.audit,
        "review: every bar on both sides": review_ok(r.review),
    }
    for name, ok in checks.items():
        print(("ok    " if ok else "FAIL  ") + name)
    if not all(checks.values()):
        import re
        print("texts as read:", re.findall(r"<(?:words|credit-words)[^>]*>([^<]*)<", r.xml.decode("utf-8")))
        print("texts written:", re.findall(r"<(?:words|credit-words)[^>]*>([^<]*)<", out_xml))
        print("harmonies read:", re.findall(r"<root-step>(\w)</root-step>", r.xml.decode("utf-8")))
    sys.exit(0 if all(checks.values()) else 1)
