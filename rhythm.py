"""Bars whose voices do not add up to the time signature: find the reading that does.

fixup.py's rhythm repairs each fix one figure they recognise. What they leave is searched
here, in two ways, both judged by the bar's length and by where the notes stand on the
page (Audiveris writes each note's horizontal place, default-x; notes printed one above
the other sound together):

- A voice longer than its bar: every way to read it again with a few likely changes (a
  run of notes made a triplet, on the beat; a dot added or taken off) that makes it fill
  the bar exactly, the likeliest first. Debussy's "Les cloches": five quarters in 4/4,
  the last three a triplet whose "3" the reader did not see.
- A line the reader split into voices: the notes of some of a staff's voices, taken in
  order of their place, as one line, at their length or at half of it (a figure whose
  beams the reader lost), with the same changes, filling the bar exactly. Fauré's "Après
  un rêve": the left hand's six eighths, their beams drawn across from the other staff,
  read as quarters in three voices.

A reading is used only when it is the single best, and contradicts no note of a voice
that fills the bar at the same place; a line is merged only when such notes confirm it.
"""
import copy
import itertools
import xml.etree.ElementTree as ET
from fractions import Fraction

import fixup

# Costs of the changes a reading makes: the likeliest reading costs least.
TRIPLET = 1.0          # a run of notes beamed together made a triplet
TRIPLET_LOOSE = 1.6    # ... not beamed together
DOT = 1.8              # a dot added or taken off
HALVE = 1.5            # a whole line read at twice its length
MOST = 6.0             # readings costing more are not tried
X_TOL = 3              # tenths: notes this close stand one above the other
TYPES = ["breve", "whole", "half", "quarter", "eighth", "16th", "32nd", "64th"]


def _dur(el: ET.Element) -> int:
    return int(el.findtext("duration", "0"))


def _beam(el: ET.Element) -> str | None:
    return el.findtext("beam[@number='1']")


def _readings(notes: list[tuple[int, ET.Element]], expected: int, beat: int) -> list[tuple]:
    """Every way, (cost, changes, onsets), to read a voice so that it ends at `expected`,
    cheapest first. changes: ("tuplet", first, last) | ("dot", i, +1 or -1)."""
    n, out = len(notes), []
    gaps = [notes[k + 1][0] - notes[k][0] - _dur(notes[k][1]) for k in range(n - 1)] + [0]

    def go(i, t, cost, changes, onsets):
        if cost > MOST or len(out) > 400 or t > expected:
            return
        if i == n:
            if t == expected:
                out.append((cost, changes, onsets))
            return
        el = notes[i][1]
        d = _dur(el)
        go(i + 1, t + d + gaps[i], cost, changes, onsets + [t])
        if el.find("time-modification") is not None or not d:
            return
        dots = len(el.findall("dot"))
        if dots == 0 and d % 2 == 0:
            go(i + 1, t + d * 3 // 2 + gaps[i], cost + DOT, changes + [("dot", i, 1)], onsets + [t])
        elif dots == 1 and d % 3 == 0:
            go(i + 1, t + d * 2 // 3 + gaps[i], cost + DOT, changes + [("dot", i, -1)], onsets + [t])
        # a triplet from here: two to six notes in the time of two thirds of them, starting
        # on its beat (or on its half beat, a triplet of sixteenths)
        total = 0
        for j in range(i, min(n, i + 6)):
            ej = notes[j][1]
            if ej.find("time-modification") is not None or (j > i and gaps[j - 1]) or _dur(ej) * 2 % 3:
                break
            total += _dur(ej)
            span = total * 2 // 3
            if j == i or total % 3 or span not in (beat // 2, beat, 2 * beat) or t % min(span, beat):
                continue
            run = [notes[k][1] for k in range(i, j + 1)]
            beamed = _beam(run[0]) == "begin" and _beam(run[-1]) == "end"
            if span < beat and not beamed:
                continue   # (a triplet of sixteenths is always beamed together)
            ons, tt = [], t
            for el2 in run:
                ons.append(tt)
                tt += _dur(el2) * 2 // 3
            go(j + 1, t + span + gaps[j], cost + (TRIPLET if beamed or span >= beat else TRIPLET_LOOSE),
               changes + [("tuplet", i, j)], onsets + ons)

    go(0, notes[0][0], 0.0, [], [])
    return sorted(out, key=lambda r: r[0])


def _against(xs: list[float | None], onsets: list[int], div: int, anchors: list) -> tuple[int, int]:
    """(notes whose onset differs from an anchor's at their place, notes that match one)."""
    bad = good = 0
    for x, on in zip(xs, onsets):
        if x is None:
            continue
        near = {a_on for a_x, a_on in anchors if abs(a_x - x) <= X_TOL}
        if near:
            if Fraction(on, div) in near:
                good += 1
            else:
                bad += 1
    return bad, good


def _x(el: ET.Element) -> float | None:
    x = el.get("default-x")
    return float(x) if x else None


def _change(m: ET.Element, notes: list[tuple[int, ET.Element]], changes: list[tuple]):
    for kind, i, j in changes:
        if kind == "tuplet":
            fixup._make_tuplet(m, [notes[k][1] for k in range(i, j + 1)], 3, 2)
            continue
        for c in fixup._chord_of(m, notes[i][1]):
            d = c.find("duration")
            if j > 0:
                d.text = str(_dur(c) * 3 // 2)
                fixup._insert_after(c, ET.Element("dot"), ("type", "dot"))
            else:
                d.text = str(_dur(c) * 2 // 3)
                c.remove(c.find("dot"))


def _fit_voices(m: ET.Element, expected: int, beat: int, div: int, anchors_of) -> list[tuple]:
    """Voices longer than the bar, read again to fill it (see the module notes)."""
    done = []
    for key, notes in fixup._voices(m).items():
        end = fixup._voice_end(notes)
        if end <= expected:
            continue
        anchors = anchors_of({key})
        xs = [_x(el) for _, el in notes]
        ranked = sorted(((*_against(xs, ons, div, anchors), cost, ch, ons) for cost, ch, ons in
                         _readings(notes, expected, beat)), key=lambda r: (r[0], r[2], -r[1]))
        if not ranked or ranked[0][0]:
            continue
        best = ranked[0]
        if any(r[0] == best[0] and r[2] == best[2] and r[4] != best[4] for r in ranked[1:]):
            continue   # two readings as likely: left as read
        saved, others = copy.deepcopy(m), _layout(m, {key})
        _change(m, notes, best[3])
        fixup._grow_backup_after(m, notes[-1][1], expected - end)
        got = fixup._voices(m).get(key, [])
        if [o for o, _ in got] != list(best[4]) or fixup._voice_end(got) != expected or _layout(m, {key}) != others:
            m[:] = list(saved)   # (the measure's layout did not allow it: left as read)
            continue
        done.append((key, best[1]))
    return done


def _layout(m: ET.Element, leave: set) -> dict:
    """Each voice's onsets, but those of `leave`: what a change to those must not move."""
    return {k: [o for o, _ in v] for k, v in fixup._voices(m).items() if k not in leave}


def _remove_keeping_time(m: ET.Element, els: list[ET.Element]):
    """Take notes out of a measure, a <forward> in each chord's place, so that every other
    element keeps its time; then join each run of backups and forwards into one."""
    for el in els:
        if el.find("chord") is None:
            f = ET.Element("forward")
            ET.SubElement(f, "duration").text = str(_dur(el))
            m.insert(list(m).index(el), f)
        m.remove(el)
    _join_moves(m)


def _join_moves(m: ET.Element):
    """Join each run of backups and forwards (with no voice of their own) into one."""
    kids, net, joined = list(m), 0, []
    for el in kids + [None]:
        if el is not None and el.tag in ("backup", "forward") and el.find("voice") is None:
            net += _dur(el) if el.tag == "forward" else -_dur(el)
            m.remove(el)
            continue
        if net:
            e = ET.Element("forward" if net > 0 else "backup")
            ET.SubElement(e, "duration").text = str(abs(net))
            joined.append((el, e))
        net = 0
    for el, e in joined:
        if el is None:
            fixup._append_before_barline(m, e)
        else:
            m.insert(list(m).index(el), e)


def _cursor(m: ET.Element) -> int:
    """Where the count stands after the measure's last element."""
    pos = 0
    for el in m:
        if el.tag in ("backup", "forward"):
            pos += _dur(el) if el.tag == "forward" else -_dur(el)
        elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
            pos += _dur(el)
    return pos


def _line(m: ET.Element, voices: dict, keys: list) -> list[list[ET.Element]] | None:
    """The notes of `keys` in order of place, notes at one place joined as a chord: a list
    of chords (head first). None if two notes at one place differ in length, or a rest
    stands at a place with anything else."""
    heads = [el for k in keys for _, el in voices[k]]
    if any(_x(h) is None or h.find("time-modification") is not None for h in heads):
        return None
    heads.sort(key=_x)
    line = []
    for h in heads:
        if line and abs(_x(line[-1][0]) - _x(h)) <= X_TOL:
            if _dur(line[-1][0]) != _dur(h) or h.find("rest") is not None or line[-1][0].find("rest") is not None:
                return None
            line[-1] += fixup._chord_of(m, h)
        else:
            line.append(fixup._chord_of(m, h))
    return line


def _changed(line: list, onsets: list, expected: int, div: int, read_on: dict, anchors: list) -> tuple[int, int]:
    """(notes of a merged line that the merge moves or makes longer or shorter, those of
    them with no note of another voice at their place starting when the merge says)."""
    moved = unconfirmed = 0
    for k, (chord, on) in enumerate(zip(line, onsets)):
        length = (onsets[k + 1] if k + 1 < len(onsets) else expected) - on
        head = chord[0]
        if read_on.get(id(head)) == on and _dur(head) == length:
            continue
        moved += 1
        near = {a_on for a_x, a_on in anchors if abs(a_x - _x(head)) <= X_TOL}
        unconfirmed += Fraction(on, div) not in near
    return moved, unconfirmed


def _merge_lines(m: ET.Element, expected: int, beat: int, div: int, anchors_of) -> list[tuple]:
    """Voices of a staff the reader split from one line, merged (see the module notes)."""
    voices = fixup._voices(m)
    read_on = {id(el): o for v in voices.values() for o, el in v}
    done = []
    for staff in sorted({k[0] for k in voices}):
        short = [k for k in voices if k[0] == staff and fixup._voice_end(voices[k]) != expected]
        if not short:
            continue
        others = [k for k in voices if k[0] == staff and k not in short]
        plans = []
        for r in range(len(others) + 1):
            for extra in itertools.combinations(others, r):
                keys = short + list(extra)
                line = _line(m, voices, keys) if len(keys) > 1 else None
                if not line or len(line) < 3:
                    continue
                anchors = anchors_of(set(keys))
                xs = [_x(c[0]) for c in line]
                uniform = len({(c[0].findtext("type"), len(c[0].findall("dot"))) for c in line}) == 1 \
                    and not line[0][0].findall("dot")
                for factor, fcost in ((1, 0.0), (Fraction(1, 2), HALVE)):
                    if any((_dur(c[0]) * factor).denominator != 1 for c in line):
                        continue
                    if factor != 1 and not uniform:
                        continue   # (lost beams halve a run of like notes: not a held note among them)
                    proxy, t = [], 0
                    for c in line:
                        p = copy.deepcopy(c[0])
                        p.find("duration").text = str(int(_dur(c[0]) * factor))
                        proxy.append((t, p))
                        t += _dur(p)
                    for cost, ch, ons in _readings(proxy, expected, beat):
                        if factor != 1 and any(c[0] == "dot" for c in ch):
                            continue
                        bad, good = _against(xs, ons, div, anchors)
                        moved, unconfirmed = _changed(line, ons, expected, div, read_on, anchors)
                        if not moved:
                            continue   # (only joined, nothing put right: the bar's doubt stays)
                        if not bad and unconfirmed:
                            bad = 1   # (a note moved or made longer or shorter with nothing to say so)
                        plans.append((bad, -good, cost + fcost, ons, keys, line, factor, ch))
        if not plans:
            continue
        plans.sort(key=lambda p: p[:3])
        best = plans[0]
        if best[0] or -best[1] < 2 or any(p[:3] == best[:3] and (p[3], p[4]) != (best[3], best[4]) for p in plans[1:]):
            continue   # contradicted, not confirmed by two notes, or not the single best
        _, _, _, onsets, keys, line, factor, changes = best
        saved, others = copy.deepcopy(m), _layout(m, set(keys))
        voice = keys[0][1]
        _remove_keeping_time(m, [el for c in line for el in c])
        end = _cursor(m)
        if end:
            b = ET.Element("backup")
            ET.SubElement(b, "duration").text = str(end)
            fixup._append_before_barline(m, b)
        notes, t = [], 0
        for c in line:
            for k, el in enumerate(c):
                if k and el.find("chord") is None:   # (joined from another voice at its place)
                    el.insert(0, ET.Element("chord"))
                el.find("duration").text = str(int(_dur(el) * factor))
                if factor != 1 and el.findtext("type") in TYPES[:-1]:
                    el.find("type").text = TYPES[TYPES.index(el.findtext("type")) + 1]
                if el.find("voice") is not None:
                    el.find("voice").text = voice
                for b in el.findall("beam"):
                    el.remove(b)
                fixup._append_before_barline(m, el)
            notes.append((t, c[0]))
            t += _dur(c[0])
        _change(m, notes, changes)
        _join_moves(m)
        got = fixup._voices(m).get((staff, voice), [])
        if [o for o, _ in got] != list(onsets) or fixup._voice_end(got) != expected or _layout(m, set(keys)) != others:
            m[:] = list(saved)   # (it did not come out as planned: left as read)
            continue
        done.append((staff, [k[1] for k in keys], str(factor), changes))
    return done


def solve(score: ET.Element) -> set[tuple[int, int]]:
    """Read again the bars of a simple meter whose voices do not fill them. Returns the
    (part, bar) pairs changed without notes at the same place confirming it: guesses, to
    be checked like any doubtful bar."""
    parts = score.findall("part")
    rows = []
    for part in parts:
        if any(int(d.text or 1) % 3 for d in part.iter("divisions")):
            fixup._scale_divisions(part, 3)   # (so that triplets come out whole)
        state, row = {"div": 1, "time": Fraction(3, 4)}, []
        for m in part.findall("measure"):
            expected = fixup._measure_len(m, state)
            meter = state.get("meter")
            row.append((m, expected if meter and meter[1] in (2, 4) else None, meter, state["div"]))
        rows.append(row)
    guessed = set()
    for i in range(max((len(r) for r in rows), default=0)):
        def anchors_of(excluded: set, pi: int = 0, i: int = i) -> list:
            """(place, onset in quarters) of the notes of voices filling bar i."""
            out = []
            for pj, row in enumerate(rows):
                if i >= len(row) or row[i][1] is None:
                    continue
                mm, length, _, d = row[i]
                for key, notes in fixup._voices(mm).items():
                    if (pj == pi and key in excluded) or fixup._voice_end(notes) != length:
                        continue
                    out += [(_x(el), Fraction(o, d)) for o, el in notes if _x(el) is not None and el.find("rest") is None]
            return out
        for pi, row in enumerate(rows):
            if i >= len(row) or row[i][1] is None:
                continue
            m, expected, meter, div = row[i]
            beat = expected // meter[0] if meter[1] == 4 else expected // (2 * meter[0])
            if beat <= 0 or expected % meter[0]:
                continue
            if all(fixup._voice_end(v) == expected for v in fixup._voices(m).values()):
                continue
            mine = lambda excluded, pi=pi: anchors_of(excluded, pi)
            for _, confirmed in _fit_voices(m, expected, beat, div, mine):
                if not confirmed:
                    guessed.add((pi, i))
            _merge_lines(m, expected, beat, div, mine)
    return guessed
