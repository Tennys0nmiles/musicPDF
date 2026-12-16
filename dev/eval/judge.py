"""judge.py KEEPDIR TRUTH: bars the re-reader reads differently from the score, and whether
its reading or the score's matches the answer (onset in whole notes, midi; all parts pooled)."""
import os, sys
from collections import Counter
from fractions import Fraction
from pathlib import Path
keep, truth = sys.argv[1], sys.argv[2]
sys.argv = [sys.argv[0], keep]
exec(open(os.path.join(os.path.dirname(__file__), 'why.py')).read().split("parts = score.findall('part')")[0])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xbars
if os.environ.get('NODRIFT'): rebar._drift = lambda *a, **k: 0.0
ans = [Counter({(t / 4, m): c for (t, m, g), c in bar.items() if not g}) for bar in xbars.pooled(Path(truth).read_bytes())]
parts = score.findall('part')
# the score's bars pooled the same way, ours put in where read
def pooled_bar(i, replace=None):
    c = Counter()
    for pi, part in enumerate(parts):
        if replace and pi in replace:
            c.update(replace[pi]); continue
        _, _, div = rebar._clefs_keys(part, i)
        c.update(rebar._as_read_list(part.findall('measure')[i], div))
    return c
made_up = {m for _, m in signs.made_up_marks(score, book)}
tally = Counter()
for system in book.systems:
    for st in system.stacks:
        i = st.measure
        ours = {}
        for pi, part in enumerate(parts):
            r = rebar.read_bar(book, system, st, pi, part, rebar._meter(part, i))
            if r is not None:
                _, _, div = rebar._clefs_keys(part, i)
                o = Counter((e.onset, rebar._midi(s, a, oc)) for _, vs in r for g in vs for e in g if e.heads for s, a, oc, _ in e.notes)
                if set(o) != rebar._as_read(part.findall('measure')[i], div):
                    ours[pi] = o
        if os.environ.get('CLASSIFY'):
            a = ans[i] if i < len(ans) else Counter()
            read_any = any(rebar.read_bar(book, system, st, pi, part, rebar._meter(part, i)) is not None for pi, part in enumerate(parts))
            cat = 'disagree' if ours else 'agree' if read_any else 'unread'
            s0 = pooled_bar(i); s1 = pooled_bar(i, ours) if ours else s0
            print(f'CLS {cat} made_up={i in made_up} flagged={i + 1 in flagged} score_ok={s0 == a} ours_ok={s1 == a}')
        if not ours:
            continue
        a = ans[i] if i < len(ans) else Counter()
        s0, s1 = pooled_bar(i), pooled_bar(i, ours)
        verdict = 'both right' if s0 == a == s1 else 'OURS right' if s1 == a else 'score right' if s0 == a else 'neither'
        tally[verdict] += 1
        print(f'bar {i + 1} (parts {sorted(ours)}): {verdict}', '' if verdict in ('OURS right', 'both right') else f'  ours-answer {sorted((str(k[0]), k[1]) for k in (s1 - a))} answer-ours {sorted((str(k[0]), k[1]) for k in (a - s1))}')
print('TALLY', dict(tally))
