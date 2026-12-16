"""symbols_sum.py SYMBOLS.TXT: from symbols.sh's lines, how often wrong bars also have a sign
read wrong, whether the detector saw it right, and the detector as a flag."""
import re, sys
from collections import defaultdict
rows = defaultdict(list)
for line in open(sys.argv[1]):
    m = re.match(r"(\w+) \S+ BAR \d+ (right|wrong) acc (\d+)/(\d+)/(\d+) dots (\d+)/(\d+)/(\d+) rests (\d+)/(\d+)/(\d+)", line)
    if m:
        g = m.groups(); v = g[0]; ok = g[1] == "right"; n = list(map(int, g[2:]))
        rows[v].append((ok, n[0:3], n[3:6], n[6:9]))
for v, rs in rows.items():
    wrong = [r for r in rs if not r[0]]; right = [r for r in rs if r[0]]
    print(f"== {v}: {len(rs)} bars, {len(wrong)} wrong")
    for name, idx in (("accidentals", 1), ("dots", 2), ("rests", 3), ("accidentals or dots", None)):
        def bad(r):   # ours differs from the answer
            ks = (1, 2) if idx is None else (idx,)
            return any(r[k][1] != r[k][0] for k in ks)
        def det_ok(r):
            ks = [k for k in ((1, 2) if idx is None else (idx,)) if r[k][1] != r[k][0]]
            return all(r[k][2] == r[k][0] for k in ks)
        def det_differs(r):
            ks = (1, 2) if idx is None else (idx,)
            return any(r[k][2] != r[k][1] for k in ks)
        wb = [r for r in wrong if bad(r)]
        print(f"  {name:20s} wrong bars with it read wrong: {len(wb)}/{len(wrong)}; detector right there: {sum(det_ok(r) for r in wb)}/{len(wb)}"
              f" | detector differs from our reading: wrong bars {sum(det_differs(r) for r in wrong)}/{len(wrong)}, right bars {sum(det_differs(r) for r in right)}/{len(right)}")
