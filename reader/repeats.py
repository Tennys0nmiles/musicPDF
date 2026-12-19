"""Repeats and endings, for our own reader: where a section is played twice.

A repeat sign is its two dots, one space apart in a staff's middle spaces, beside a thick
barline: dots with no note after them in the bar end a repeat, dots with none before them
start one (at a line's start, after its clef and key). An ending (a volta) is a bracket over
the system's top staff: a long thin level line with a hook a space or more long at its left
end (a tuplet's bracket is short, its hooks a fraction of a space). Endings are numbered in
the order they come, a run of brackets bar after bar counting 1, 2, ...: their printed
numbers are not read.
"""
import os
import numpy as np

REPEAT_DOTS = (0xE043, 0xE044)


WHOLE_LINE = os.environ.get('OWN_REPEAT_WHOLE_LINE', '1') != '0'   # (a repeat's way told by the line's notes)

def find(book, pages, heads_rests) -> dict:
    """{(system index, stack index): {'forward', 'backward', 'ending': (number, 'start'),
    'ending_stop': 'stop'/'discontinue'}}; heads_rests(code) tells a note's or rest's sign."""
    out = {}
    for si, sy in enumerate(book.systems):
        if not sy.stacks:
            continue
        il = sy.interline
        signs = book._found[sy.sheet - 1].signs
        for j, side in _repeats(sy, signs, il, heads_rests):
            out.setdefault((si, j), {})[side] = True
    number, last, open_end = 0, None, False
    for si, sy in enumerate(book.systems):
        if not sy.stacks:
            continue
        above = max((b for o in book.systems[:si] if o.sheet == sy.sheet for _, b in o.staves), default=None)
        found = _brackets(sy, pages[sy.sheet - 1], book._found[sy.sheet - 1].signs, heads_rests, above)
        if any(h and j0 == 0 for j0, _, h, _ in found):   # (a new bracket at the line's start: nothing carried on)
            found = [b for b in found if b[2]]
        for j0, j1, hooked, closed in found:
            at_end = lambda: last is not None and last[1] == len(book.systems[last[0]].stacks) - 1
            if not hooked:
                # (a bracket carried on from the line before, open at its end: no hook again)
                if not (j0 == 0 and open_end and last[0] + 1 == si):
                    continue
                out[last].pop('ending_stop'), out[last].pop('ending_number')   # (it ends on this line)
            else:
                follows = last is not None and (last[0] == si and last[1] + 1 == j0 or last[0] + 1 == si and j0 == 0 and at_end())
                number = number + 1 if follows else 1
                out.setdefault((si, j0), {})['ending'] = (str(number), 'start')
            end = out.setdefault((si, j1), {})
            end['ending_stop'], end['ending_number'] = 'stop' if closed or end.get('backward') else 'discontinue', str(number)
            last = (si, j1)
            open_end = not closed and j1 == len(sy.stacks) - 1
    return out


def _repeats(sy, signs, il, heads_rests):
    x0, x1 = sy.stacks[0].left - il, sy.stacks[-1].right + il
    found = []
    for t, b in sy.staves:
        il = (b - t) / 4   # (this staff's own: a solo line over a piano is set smaller)
        dots = sorted(((g[0] + g[2]) / 2, (g[1] + g[3]) / 2) for g in signs if g[4] in REPEAT_DOTS and g[5] >= 0.5
                      and x0 <= (g[0] + g[2]) / 2 <= x1 and t < (g[1] + g[3]) / 2 < b)
        for k, (ax, ay) in enumerate(dots):
            for bx, by in dots[k + 1:]:
                if bx - ax > 0.5 * il:
                    break
                if 0.7 * il <= abs(by - ay) <= 1.3 * il:
                    found.append(((ax + bx) / 2, t, b))
    hits = set()
    for x, t, b in found:
        il = (b - t) / 4
        for j, st in enumerate(sy.stacks):
            if not st.left - 0.5 * il <= x <= st.right + 0.5 * il:
                continue
            # (the notes of the whole line: a staff empty in the bar, its dots past the bar's
            # middle behind the line's clef and key, is no repeat back)
            lo, hi = (sy.staves[0][0] - 4 * il, sy.staves[-1][1] + 4 * il) if WHOLE_LINE else (t - 4 * il, b + 4 * il)
            xs = [(g[0] + g[2]) / 2 for g in signs if heads_rests(g[4]) and g[5] >= 0.5
                  and st.left <= (g[0] + g[2]) / 2 <= st.right and lo < (g[1] + g[3]) / 2 < hi]
            if not any(v > x for v in xs) and x > (st.left + st.right) / 2:
                hits.add((j, 'backward'))
            elif not any(v < x for v in xs):
                hits.add((j, 'forward'))
    return sorted(hits)


def _brackets(sy, page, signs, heads_rests, above=None):
    """(first stack, last stack, hooked, closed) of each ending bracket over the system's top
    staff (above: the foot of the system over it on the page; a bracket stands below that)."""
    il = sy.interline
    top = sy.staves[0][0]
    y0, y1 = int(max(0, top - 10 * il, (above or 0) + 1.5 * il)), int(max(0, top - 0.8 * il))
    xa, xb = int(max(0, sy.stacks[0].left)), int(min(page.shape[1], sy.stacks[-1].right + 1))
    if y1 - y0 < 2 or xb - xa < 4 * il:
        return []
    dark = page[y0:int(min(page.shape[0], top + 2 * il)), xa:xb] < 128
    band = dark[:y1 - y0]
    runs = []
    for y in range(band.shape[0]):
        d = np.diff(np.concatenate(([0], band[y].astype(np.int8), [0])))
        for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
            if b - a >= 3 * il:
                runs.append((y, int(a), int(b)))
    lines = []
    for y, a, b in runs:
        for ln in lines:
            if ln[1] >= y - 1 and min(ln[3], b) - max(ln[2], a) > 0.5 * (b - a):
                ln[1], ln[2], ln[3] = y, min(ln[2], a), max(ln[3], b)
                break
        else:
            lines.append([y, y, a, b])
    out = []
    for ya, yb, a, b in lines:
        if yb - ya + 1 > 0.35 * il:
            continue
        hook = lambda x: max(_down(dark, yb + 1, c) for c in range(max(0, x - 2), min(dark.shape[1], x + 3)))
        hooked = hook(a) >= 1.0 * il
        left, right = a + xa, b + xa
        js = [j for j, st in enumerate(sy.stacks) if left - 1.5 * il <= (st.left + st.right) / 2 <= right + 1.5 * il
              and min(st.right, right) - max(st.left, left) > 0.4 * (st.right - st.left)]
        if not js:
            continue
        st = sy.stacks[js[0]]
        first_head = min(((g[0] + g[2]) / 2 for g in signs if heads_rests(g[4]) and st.left <= (g[0] + g[2]) / 2 <= st.right
                          and sy.staves[0][0] - 4 * il < (g[1] + g[3]) / 2 < sy.staves[-1][1] + 4 * il), default=st.right)
        if not (abs(left - st.left) < 1.5 * il or js[0] == 0 and left < first_head):
            continue
        if not hooked and not (js[0] == 0 and left < first_head):
            continue
        out.append((js[0], js[-1], hooked, hook(b - 1) >= 1.0 * il))
    return sorted(out)


def _down(dark, y, x) -> int:
    n = 0
    while y + n < dark.shape[0] and dark[y + n, x]:
        n += 1
    return n
