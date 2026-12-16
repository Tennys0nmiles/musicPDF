"""ser.py OUTDIR PDF=TRUTH...: a symbol error rate in the style of the OMR papers (SER: edit
distance between the read and the true symbol sequence over the true sequence's length).

Each staff of each part becomes one sequence, bar after bar: its notes and rests in time order
(pitch + length in quarters; a chord's notes low to high; grace notes as pitch only) and a
barline token after every bar. The staves' sequences are joined in score order. A missing
reading (the reader failed) counts as every true symbol deleted (SER 100%)."""
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
import numpy as np

STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def tokens(path: Path) -> list[str]:
    root = ET.parse(path).getroot()
    out = []
    for part in root.findall("part"):
        staves = {}
        div = 1
        for m in part.findall("measure"):
            pos = Fraction(0)
            last = Fraction(0)
            bar = {}
            for el in m:
                if el.tag == "attributes" and el.findtext("divisions"):
                    div = int(float(el.findtext("divisions")))
                elif el.tag in ("backup", "forward"):
                    d = Fraction(int(float(el.findtext("duration") or 0)), div)
                    pos += -d if el.tag == "backup" else d
                elif el.tag == "note":
                    staff = el.findtext("staff") or "1"
                    grace = el.find("grace") is not None
                    d = Fraction(int(float(el.findtext("duration") or 0)), div)
                    if el.find("chord") is not None:
                        at = last
                    else:
                        at = pos
                        last = pos
                        pos += d
                    if el.find("rest") is not None:
                        tok, key = f"r{d}", -1
                    else:
                        p = el.find("pitch") if el.find("pitch") is not None else el.find("unpitched")
                        if p is None:
                            continue
                        step = p.findtext("step") or p.findtext("display-step") or "C"
                        octave = int(p.findtext("octave") or p.findtext("display-octave") or 4)
                        key = 12 * octave + STEPS.get(step, 0) + int(float(p.findtext("alter") or 0))
                        tok = f"n{key}" if grace else f"n{key}:{d}"
                    bar.setdefault(staff, []).append((at, grace is False, key, tok))
            for staff in set(bar) | set(staves):
                staves.setdefault(staff, []).extend(t for *_, t in sorted(bar.get(staff, [])))
                staves[staff].append("|")
        for staff in sorted(staves):
            out.extend(staves[staff])
    return out


def distance(a: list[str], b: list[str]) -> int:
    """Edit distance, a row at a time (numpy)."""
    if not a or not b:
        return max(len(a), len(b))
    ids = {t: i for i, t in enumerate(set(a) | set(b))}
    A = np.array([ids[t] for t in a]); B = np.array([ids[t] for t in b])
    row = np.arange(len(B) + 1)
    ar = np.arange(len(B) + 1)
    for i in range(1, len(A) + 1):
        cand = np.empty_like(row)
        cand[0] = i
        cand[1:] = np.minimum(row[1:] + 1, row[:-1] + (B != A[i - 1]))
        row = np.minimum.accumulate(cand - ar) + ar      # (insertions along the row)
    return int(row[-1])


def main():
    out = Path(sys.argv[1])
    tot_e = tot_n = 0
    for arg in sys.argv[2:]:
        pdf, truth = map(Path, arg.split("="))
        if not truth.exists():   # (an answer that is MIDI: not scored here)
            continue
        t = tokens(truth)
        got = out / f"{pdf.stem}.musicxml"
        r = tokens(got) if got.exists() else []
        e = distance(r, t) if r else len(t)
        tot_e += e; tot_n += len(t)
        print(f"{pdf.stem}: SER {100 * e / max(len(t), 1):.1f}% ({e}/{len(t)}){'' if r else ' (no reading)'}", flush=True)
    print(f"TOTAL SER: {100 * tot_e / max(tot_n, 1):.1f}% ({tot_e}/{tot_n})")


if __name__ == "__main__":
    main()
