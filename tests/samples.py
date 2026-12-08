#!/usr/bin/env python3
"""Run several sheets through musicPDF and write an index of their before/after audits.

  .venv/bin/python tests/samples.py song.pdf:+2 scales.pdf:-5 ... -o audits/

Each PDF is transposed by its number of semitones (+2 if none is given); OUT gets the
transposed PDFs, an audit page per sheet and index.html.

--roundtrip SCORE.musicxml ... measures the reading itself: each score is engraved to a
PDF with MuseScore, read back, and compared bar by bar with what it was made from.
"""
import argparse, html, shutil, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import audit, engrave  # noqa: E402
from musicpdf import Options, process  # noqa: E402


def transpose(pdf: Path, semitones: int, out: Path) -> str:
    t0 = time.monotonic()
    name = f"{pdf.stem}_{semitones:+d}"
    try:
        r = process(pdf, Options(semitones=semitones), audit=True)
    except Exception as e:
        return f"<tr><td>{html.escape(pdf.name)}<td>{semitones:+d}<td colspan=3 class=bad>failed: {html.escape(str(e))}"
    (out / f"{name}.pdf").write_bytes(r.pdf)
    (out / f"{name}_audit.html").write_text(r.audit, encoding="utf-8")
    verdict = r.audit.split("Transposition:</b> ", 1)[1].split("</p>", 1)[0] if "Transposition:" in r.audit else ""
    ok = "✓ All" in r.audit or verdict.startswith("All")
    print(f"{name}: {html.unescape(verdict)}  unsure bars: {r.flagged}", flush=True)
    return (f"<tr><td><a href='{name}_audit.html'>{html.escape(pdf.name)}</a><td>{engrave.key_name(r.from_key)} → "
            f"{engrave.key_name(r.to_key)} ({semitones:+d})<td class={'good' if ok else 'bad'}>{verdict}"
            f"<td>{', '.join(map(str, r.flagged)) or '–'}<td><a href='{name}.pdf'>PDF</a> · {time.monotonic() - t0:.0f} s")


def roundtrip(score: Path, out: Path) -> str:
    """Engrave `score`, read the PDF back, and compare with `score` (semitones 0)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        pdf = tmp / f"{score.stem}.pdf"
        engrave._run("-S", str(engrave.STYLE), "-o", str(pdf), str(score))
        shutil.copy(pdf, out / f"{score.stem}_engraved.pdf")
        r = process(pdf, Options(semitones=0), keep=tmp / "work")
        truth = (tmp / "truth.musicxml")
        engrave._run("-o", str(truth), str(score))  # MuseScore's own export, as the reader's goes through it too
        c = audit.check(truth.read_bytes(), r.xml, 0, 0, 0)
        n = audit.check(truth.read_bytes(), r.xml, 0, 0, 0, notes_only=True)
    right, notes_right = c.bars - len(c.wrong), n.bars - len(n.wrong)
    print(f"{score.name}: notes right in {notes_right}/{n.bars} bars; with chord symbols and keys "
          f"{right}/{c.bars}", flush=True)
    details = "".join(f"<li>Bar {i + 1}: {html.escape('; '.join(p))}</li>" for i, p in sorted(c.wrong.items())[:60])
    return (f"<tr><td>{html.escape(score.name)}<td>notes exactly right in {notes_right} of {n.bars} bars "
            f"({100 * notes_right / max(n.bars, 1):.0f}%, {n.notes} notes); counting chord symbols and key "
            f"signatures too, {right} ({100 * right / max(c.bars, 1):.0f}%)"
            f"<td><details><summary>differences</summary><ul>{details}</ul></details>")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sheets", nargs="*", help="PDF[:SEMITONES]")
    ap.add_argument("--roundtrip", nargs="*", type=Path, default=[], metavar="SCORE")
    ap.add_argument("-o", "--out", type=Path, default=Path("audits"))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for spec in a.sheets:
        path, _, n = spec.rpartition(":") if spec.rpartition(":")[2].lstrip("+-").isdigit() else (spec, "", "2")
        rows.append(transpose(Path(path), int(n), a.out))
    trips = [roundtrip(s, a.out) for s in a.roundtrip]
    page = ["<!doctype html><meta charset=utf-8><title>musicPDF sample audit</title><style>"
            "body{font:15px system-ui;margin:2rem auto;max-width:70rem;padding:0 1rem}"
            "table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ddd;padding:.4rem;text-align:left;vertical-align:top}"
            ".good{color:#1e8e3e}.bad{color:#c8281e}</style><h1>musicPDF sample audit</h1>"]
    if rows:
        page.append("<h2>Transposed sheets</h2><p>Open a sheet to compare each line of the original with the same bars "
                    "as read and as transposed.</p><table><tr><th>Sheet<th>Keys<th>Transposition check"
                    "<th>Bars the reader was unsure of<th>" + "".join(rows) + "</table>")
    if trips:
        page.append("<h2>Reading accuracy on clean engraving</h2><p>Each score was engraved to a PDF, read back, "
                    "and compared with the original score note by note.</p><table><tr><th>Score<th>Result<th>"
                    + "".join(trips) + "</table>")
    (a.out / "index.html").write_text("".join(page), encoding="utf-8")
    print(a.out / "index.html")
