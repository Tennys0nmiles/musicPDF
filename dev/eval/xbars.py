"""xbars.py OUTDIR PDF=TRUTH...: bars right against an outside answer key whose parts are laid out
differently (a piano as two parts, or one part of two staves): each bar's notes from every part
pooled, a bar right when their starts and pitches equal the answer's (as audit.check notes_only)."""
import sys
from collections import Counter
from pathlib import Path
# (the code this file came with: a snapshot under test, not the working copy, whose modules
# would otherwise stand in for the snapshot's when imported after this)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import audit


def pooled(xml: bytes) -> list[Counter]:
    parts = audit.bars(xml)
    n = max((len(p) for p in parts), default=0)
    out = [Counter() for _ in range(n)]
    for p in parts:
        for i, bar in enumerate(p):
            out[i].update((n.onset, n.midi, n.grace) for n in bar.notes)
    return out


def aligned(t: list, r: list) -> set[int]:
    """The answer's bars matched by an equal bar read, in order, a bar lost or added between
    them allowed (the longest common subsequence of bars): one bar read too many or too few
    costs that bar, not every bar after it."""
    n, m = len(t), len(r)
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if t[i] == r[j] else max(L[i + 1][j], L[i][j + 1])
    out, i, j = set(), 0, 0
    while i < n and j < m:
        if t[i] == r[j]:
            out.add(i); i += 1; j += 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def main():
    out = Path(sys.argv[1]); ok_all = n_all = 0
    for arg in sys.argv[2:]:
        pdf, truth = map(Path, arg.split('='))
        if not truth.exists():
            continue
        t = pooled(truth.read_bytes())
        got = out / f'{pdf.stem}.musicxml'
        r = pooled(got.read_bytes()) if got.exists() else []
        right = aligned(t, r)
        ok = len(right)
        wrong = [i + 1 for i in range(len(t)) if i not in right]
        ok_all += ok; n_all += len(t)
        print(f'{pdf.stem}: {ok}/{len(t)} bars ({len(r)} read){"" if got.exists() else " NO READING"} wrong {wrong}', flush=True)
    print(f'TOTAL pooled bars: {ok_all}/{n_all} ({100 * ok_all / max(n_all, 1):.1f}%)')


if __name__ == '__main__':
    main()
