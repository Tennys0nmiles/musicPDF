"""Clefs, keys, times, accidentals and rests as a born-digital PDF prints them.

A notation program prints its music signs as characters of a music font. In a font laid out
by SMuFL (MuseScore's Leland, Bravura, Finale's Maestro...) each sign has a fixed character,
so the PDF says exactly which sign stands where. The music reader misses some (a small clef
change in mid-line, a key change of naturals, a 6/8 in mid-line whose digits it reads as
whole notes, a sharp, a 16th rest in a run of 16ths) and misreads others (a key of five
flats read as one); then the pitches under them, or the bar's rhythm, come out wrong. Here
the reading is checked against the print and put right: the clef, key or time, with the
pitches read under it; each note's alteration (its own accidental, one earlier in the bar,
the key); a missed rest, where the bar then adds up. A bar where a time signature's digits
were read as notes is flagged.

Only when the print is clear: every line of music opens with a clef character on every staff
(so the font is one this reads right), a sign is taken only where it sits on a staff, a key
only in a key signature's order, and a note is matched to the reading by its bar, its time
and its line or space; a note not matched is left as read.
"""
from collections import Counter
from fractions import Fraction
import copy, os
import xml.etree.ElementTree as ET

from omr import Book, System

# SMuFL clefs: sign, line (None: where it sits), octave
CLEFS = {0xE050: ("G", 2, 0), 0xE051: ("G", 2, -2), 0xE052: ("G", 2, -1), 0xE053: ("G", 2, 1),
         0xE054: ("G", 2, 2), 0xE055: ("G", 2, -1), 0xE056: ("G", 2, -1), 0xE057: ("G", 2, -1),
         0xE05C: ("C", None, 0), 0xE05D: ("C", None, -1),
         0xE062: ("F", 4, 0), 0xE063: ("F", 4, -2), 0xE064: ("F", 4, -1), 0xE065: ("F", 4, 1),
         0xE066: ("F", 4, 2),
         0xE07A: ("G", 2, 0), 0xE07B: ("C", None, 0), 0xE07C: ("F", 4, 0)}  # (clef changes)
FLAT, NATURAL, SHARP = 0xE260, 0xE261, 0xE262
DOUBLE_FLAT = 0xE264
DIGITS = (0xE080, 0xE089)   # timeSig0 ... timeSig9
COMMON, CUT = 0xE08A, 0xE08B
HEADS = (0xE0A0, 0xE0FF)
STEPS = "CDEFGAB"
SHARPS_ORDER = "FCGDAEB"


SURE = 0.5   # a detected sign is taken from this score on (the detector's own threshold is lower)
SEED_CLEFS = os.environ.get("MUSICPDF_SEED_CLEFS", "1") != "0"
KEEP_BENT_KEYS = os.environ.get("MUSICPDF_KEEP_BENT_KEYS", "1") != "0"


def _tuplet_threes(book: Book, page: int) -> list[tuple]:
    """A tuplet's number as a PDF sets it, in text: an italic digit standing alone (a
    fingering is upright; a digit in a number or a word has neighbours), as the sign the
    re-reader reads: a 3 a triplet, a 6 a sextuplet, and the others (2, 4, 5, 7) as well."""
    chars = getattr(book.text, "chars", {}).get(page, []) if book.text else []
    out = []
    digits = "234567" if ALL_TUPLET_DIGITS else "3"
    for c in chars:
        if c[4] not in digits or len(c) < 9 or not c[8]:
            continue
        w = c[2] - c[0]
        if not any(o is not c and o[1] < c[3] and c[1] < o[3] and -w < o[0] - c[2] < w * 1.5 or
                   o is not c and o[1] < c[3] and c[1] < o[3] and -w < c[0] - o[2] < w * 1.5 for o in chars):
            out.append((c[0], c[1], c[2], c[3], 0xE880 + int(c[4]), 1.0))
    return out


ALL_TUPLET_DIGITS = os.environ.get("MUSICPDF_ALL_TUPLET_DIGITS", "1") != "0"


def _music(book: Book) -> dict[int, list[tuple]]:
    """The signs of each page: those a born-digital PDF draws; for a page with none (a scan,
    a photo, a PDF made of pictures) what the trained detector (detector.py) sees on the
    page image the reader read, where the app has it. Worked out once per book."""
    got = getattr(book, "_signs", None)
    if got is not None:
        return got
    music = dict(getattr(book.text, "music", None) or {}) if book.text else {}
    seen: dict[int, list[tuple]] = {}
    book._found = {}
    need = sorted({s.sheet - 1 for s in book.systems if not music.get(s.sheet - 1)})
    if need and book.pages and os.environ.get("MUSICPDF_DETECTOR", "1") != "0":
        import detector
        for i in need:
            if i < len(book.pages):
                found = detector.page(book.pages[i])
                if found is None:
                    break
                book._found[i] = found    # (all it saw, strokes too: rebar.py reads bars from it)
                music[i] = [g[:5] for g in found.signs if g[5] >= SURE]
                # (a head of any shape it reports at all: whether ink is a head at all is
                # surer than which head it is, and on old prints the network often splits a
                # head between black and half, each under SURE)
                seen[i] = [g[:5] for g in found.signs if HEADS[0] <= g[4] <= HEADS[1]]
    # A born-digital page: its signs and the strokes it draws (stems, beams, ledger and staff
    # lines, barlines, ties and slurs) are the PDF's own, exact (pdfread.py), so the re-reader
    # (rebar.py) reads a bar in doubt from them as from the detector's on a scan, with no
    # detector run. MUSICPDF_PDF_FOUND=0: not given (pdfread.found then gives None).
    import pdfread
    for i in sorted(set(music) - set(book._found)):
        got = pdfread.found(book, i)
        if got is not None:
            if not pdfread.THREES:   # (pdfread gives a triplet's 3 itself)
                got.signs += _tuplet_threes(book, i)
            book._found[i] = got
    if book.pages and os.environ.get("MUSICPDF_BD_DETECT", "0") == "1":
        # A born-digital page: its signs are the PDF's own, exact; what the PDF draws as lines
        # (stems, beams, ledger lines, ties and slurs) the detector's strokes give, so that a
        # bar in doubt can be read again from both (rebar.py) as on a scan.
        import dataclasses, detector
        for i in sorted(set(music) - set(book._found)):
            if i < len(book.pages):
                found = detector.page(book.pages[i])
                if found is None:
                    break
                book._found[i] = dataclasses.replace(found, signs=[(*g[:5], 1.0) for g in music[i]] + _tuplet_threes(book, i))
    book._signs = music
    book._heads_seen = seen
    return music


def fix(score: ET.Element, book: Book) -> set[tuple[int, int]]:
    """Put right clefs, keys and times read wrong; return the (part, measure) to flag: where
    a time signature's digits were read as notes, or a dot printed or not disagrees with the
    reading."""
    music = _music(book)
    if not music or not book.systems or any(not music.get(s.sheet - 1) for s in book.systems):
        return set()
    clefs, keys, times = _printed(book, music)
    if clefs is None:
        return set()
    # A time printed on some parts' staves holds for the parts that show none there (a
    # line's cue or ossia staves often print no time), where the parts that show one agree.
    shown: dict[int, set] = {}
    for events in times.values():
        for m, ts in events:
            shown.setdefault(m, set()).add(ts)
    for pi in range(len(score.findall("part"))):
        own = {m for m, _ in times.get(pi, [])}
        extra = [(m, next(iter(ts))) for m, ts in shown.items() if len(ts) == 1 and m not in own]
        if extra:
            times[pi] = sorted(times.get(pi, []) + extra)
    for pi, part in enumerate(score.findall("part")):
        _read_clefs_for_unknown(part, clefs.get(pi, {}))
        _fix_part(part, clefs.get(pi, {}), keys.get(pi))
        _fix_by_heads(part, pi, clefs.get(pi, {}), book)
        _fix_times(part, times.get(pi, []))
    stepped = _fix_steps_by_detector(score, book)
    _ADDED.clear()
    book.unread_heads = unread_heads(score, book)   # (dropped chord notes put back first)
    book.heads.extend(_ADDED)
    printed, dots, shapes = _printed_notes(book, music)
    doubtful = set()
    for pi, part in enumerate(score.findall("part")):
        _drop_chord_notes(part, pi, shapes, book, music)
        _add_chord_notes(part, pi, shapes, book)
        _fix_accidentals(part, pi, printed)
        doubtful |= {(pi, mi) for mi in _fix_dots(part, pi, dots)}
    _fix_rests(score, _missed_rests(book, music))
    _drop_rests(score, _printed_rests(book, music))
    digits = {}
    for page, glyphs in music.items():
        digits[page] = [g for g in glyphs if DIGITS[0] <= g[4] <= CUT]
    in_time = [h for h in book.heads
               if any(g[0] <= h.box[0] + h.box[2] / 2 <= g[2] and g[1] <= h.box[1] + h.box[3] / 2 <= g[3]
                      for g in digits.get(h.sheet - 1, []))]
    dropped = _time_bars(score, book, in_time)
    return doubtful | {(h.part, h.measure) for h in in_time if h.measure not in dropped}


DROP = "mp-drop"
PRINTED_DOT = "mp-dot"   # on a note found in print whose chord's dot is printed: "1"   # a bar to take out once the repairs that count bars as the reader did are done


def fix_own(score: ET.Element, book: Book) -> None:
    """fix() for our own reader's score (book.own). Our reader reads clefs, pitches,
    accidentals, dots and rests from the detector these checks look at, and each of fix()'s
    corrections of them alone made bars wrong on its reading (15 sets, 2026-12-21: pitches
    by the detector's steps 91 bars, clefs by heads 52, accidentals 20; dots, rests, times
    and heads added to chords none either way). Kept: a line's key read short of its signs
    put right (old prints' faded sharps and flats), and chord notes the print does not hold
    dropped or held ones added (one bar). The heads the detector is sure of that no note
    took are noted (book.unread_heads), to flag their bars."""
    music = _music(book)
    if not music or not book.systems or any(not music.get(s.sheet - 1) for s in book.systems):
        return
    clefs, keys, times = _printed(book, music)
    if clefs is None:
        return
    for pi, part in enumerate(score.findall("part")):
        _fix_part(part, {}, keys.get(pi))
    book.unread_heads = unread_heads(score, book, add=False)
    printed, dots, shapes = _printed_notes(book, music)
    for pi, part in enumerate(score.findall("part")):
        _drop_chord_notes(part, pi, shapes, book, music)
        _add_chord_notes(part, pi, shapes, book)


def _time_bars(score: ET.Element, book: Book, in_time: list) -> set[int]:
    """Bars that hold nothing but a time signature read as notes. The reader can take a C
    or a cut C for a whole note, and when a barline follows (a repeat's start) it makes a
    bar of its own of it, a bar too many at the head of the line. Such a bar, where every
    note of every part is a head standing in a printed time signature, at a line's head,
    is emptied and marked to be dropped (fixup.drop_marked). Returns their indices."""
    count: dict[tuple, int] = {}
    for h in in_time:
        count[(h.part, h.measure)] = count.get((h.part, h.measure), 0) + 1
    firsts = {s.stacks[0].measure for s in book.systems if s.stacks}
    parts = [p.findall("measure") for p in score.findall("part")]
    out = set()
    for i in sorted({m for _, m in count} & firsts):
        if any(i >= len(ms) for ms in parts) or i + 1 >= min(len(ms) for ms in parts):
            continue
        bars = [ms[i] for ms in parts]
        ok = True
        for pi, m in enumerate(bars):
            notes = [n for n in m.iter("note") if n.find("grace") is None]
            heads = [n for n in notes if n.find("rest") is None]
            rests = [n for n in notes if n.find("rest") is not None]
            if len(heads) != count.get((pi, i), 0) or any(r.find("rest").get("measure") != "yes" for r in rests):
                ok = False
                break
        if not ok:
            continue
        for m in bars:
            for el in list(m):
                if el.tag in ("note", "backup", "forward"):
                    m.remove(el)
            m.set(DROP, "yes")
        out.add(i)
    return out


def fix_clefless(score: ET.Element, book: Book) -> set[tuple[int, int]]:
    """Notes on a line where the reader read no clef on their staff: it pitched them as under
    a treble clef (up to a clef in the line), while its score goes on in the clef the staff
    had, which printed music repeats at the head of every line. They are moved to that clef.
    Return the (part, measure) where that is a guess: not confirmed by the print's clefs."""
    missed = getattr(book, "clef_missed", None)
    if missed is None:
        return set(getattr(book, "clefless", ()))
    music = _music(book)
    printed = None
    if music and book.systems and all(music.get(s.sheet - 1) for s in book.systems):
        printed, _, _ = _printed(book, music)
    parts = score.findall("part")
    guessed = set()
    treble = ("G", 2, 0)
    for pi, part in enumerate(parts):
        lines = [(st, ms) for p, st, ms in missed if p == pi and ms]
        if not lines:
            continue
        walk = _walk(part)
        clefs: dict[int, list] = {}
        keys: list = []
        for m, t, el in walk:
            if el.tag != "attributes":
                continue
            for c in el.findall("clef"):
                line = c.findtext("line")
                clefs.setdefault(int(c.get("number", "1")), []).append(
                    (m, t, (c.findtext("sign"), int(line) if line and line.isdigit() else {"G": 2, "F": 4, "C": 3}.get(c.findtext("sign"), 0),
                            int(c.findtext("clef-octave-change") or 0))))
            for k in el.findall("key"):
                f = k.findtext("fifths")
                if f is not None and f.lstrip("-").isdigit():
                    keys.append((m, t, int(f)))
        shifts: dict[int, int] = {}
        for staff, ms in lines:
            first, last = ms[0], ms[-1]
            # a clef the reader did read in the line: the notes after it are pitched under it
            changes = [(m, t) for m, t, _ in clefs.get(staff, []) if first <= m <= last and (m, t) > (first, Fraction(0))]
            until = min(changes) if changes else (last + 1, Fraction(0))
            for m, t, el in walk:
                if (el.tag != "note" or el.find("pitch") is None or not first <= m <= last
                        or int(el.findtext("staff") or 1) != staff or (m, t) >= until):
                    continue
                now = _at(clefs.get(staff, []), m, t)
                if now and _middle(now) is not None and now != treble:
                    shifts[id(el)] = _middle(now) - _middle(treble)
            sure = printed is not None and any(e[2] is not None for e in printed.get(pi, {}).get(staff, []))
            if not sure:
                guessed |= {(pi, m) for m in ms}
        if shifts:
            _repitch([(m, t, el) for m, t, el in walk if el.tag == "note" and el.find("pitch") is not None],
                     shifts, set(), keys)
    return guessed


# ---------------------------------------------------------------- the print

def _printed(book: Book, music: dict[int, list[tuple]], seed: dict | None = None):
    """Clef events per part and staff, key and time events per part: {part: {staff:
    [(measure, time, clef)]}}, {part: [(measure, fifths)]}, {part: [(measure, (beats,
    beat type))]}; Nones when the lines do not all open with clefs. seed: (part, staff) ->
    the clef a photo's clef-less line reads its key under when no line before it showed one
    (the staff's first clef shown: a page whose curled first lines the detector half missed)."""
    unseeded = False   # (a clef-less line with no clef before it: its key not read)
    clefs: dict[int, dict[int, list]] = {}
    keys: dict[int, list] = {}
    times: dict[int, dict[int, set]] = {}   # part -> measure -> times its staves show
    staves = opened = 0
    pdf_pages = set((getattr(book.text, "music", None) or {}) if book.text else {})
    for system in book.systems:
        il = system.interline
        glyphs = [g for g in music[system.sheet - 1] if _on_system(book, system, g)]
        first = system.stacks[0] if system.stacks else None
        head_end = _head_end(system)
        if first is None or head_end is None:
            continue   # (a line of nothing but rests: nothing printed there to check against)
        heads = [g for g in glyphs if HEADS[0] <= g[4] <= HEADS[1]]
        found = getattr(book, "_found", {}).get(system.sheet - 1) if system.sheet - 1 not in pdf_pages else None
        line_keys: dict[int, list] = {}  # part -> [(measure, fifths)] seen on its staves
        clefless: set[int] = set()       # parts with a staff whose clef the photo did not show
        for k, (top, bottom) in enumerate(system.staves):
            if k >= len(system.staff_parts):
                return None, None, None
            part, staff = system.staff_parts[k]
            mine = [g for g in glyphs if _staff_of(system, (g[1] + g[3]) / 2) == k]
            staves += 1

            def here(x, top=top, bottom=bottom):
                """The staff (top, bottom, spacing) where it is at x: on a photo, as the
                detector's staff lines run there (a curled line's head sits off the straight
                staff: an alto clef read as tenor)."""
                if found is not None and LOCAL_STAFF:
                    import rebar
                    t, sp, ok = rebar._local_staff(found, x, top, bottom, il)
                    if ok:
                        return t, t + 4 * sp, sp
                return top, bottom, il
            # (by its left edge: the reader may put a chord on the clef itself)
            header = [g for g in mine if g[4] in CLEFS and g[0] < head_end]
            carried = None
            if not header:
                if system.sheet - 1 in pdf_pages:
                    continue
                # A photo's curled or slanted line whose clef the detector missed (22 of 81
                # iPhone photos lacked one or more, and lost every check). Each line repeats the
                # clef in force, so the line takes the clef printed on this staff's nearest line
                # (filled in below); its key is read under the one before it, if any.
                clefless.add(part)
                events = clefs.setdefault(part, {}).setdefault(staff, [])
                carried = next((e[2] for e in reversed(events) if e[2] is not None), None)
                if carried is None and seed:
                    carried = seed.get((part, staff))
                events.append((first.measure, Fraction(0), None, -1))
                staves -= 1
                if carried is None:
                    unseeded = True
                    continue
            else:
                opened += 1
            clef_end = max(g[2] for g in header) if header else 0
            for g in mine:
                if g[4] in CLEFS:
                    when = (first.measure, Fraction(0)) if g in header else _when(system, (g[0] + g[2]) / 2, head_end)
                    if when and g not in header:
                        when = _clef_when(book, system, k, g, when)
                    if when:
                        clefs.setdefault(part, {}).setdefault(staff, []).append((*when, _clef(g, *here((g[0] + g[2]) / 2)), g[0]))
            # key signatures: at the head of the line after the clef, or in a bar before its
            # first note, leaving out a note's own accidental (just before its head)
            clef_at = sorted((g for g in mine if g[4] in CLEFS), key=lambda g: g[0])
            groups: dict[int, list[tuple]] = {}
            for g in mine:
                if g[4] not in (FLAT, NATURAL, SHARP) or _note_accidental(g, heads, il):
                    continue
                x = (g[0] + g[2]) / 2
                if x < head_end:
                    if x > clef_end:
                        groups.setdefault(first.measure, []).append(g)
                    continue
                for st in system.stacks:
                    if st.left <= x < st.right and st.slots and x < st.slots[0][0] - il and st is not first:
                        groups.setdefault(st.measure, []).append(g)
            groups.setdefault(first.measure, [])  # no accidentals at the head: no flats or sharps
            # time signatures: at the head of the line, or in a bar before any note
            tgroups: dict[int, list[tuple]] = {}
            for g in mine:
                if not DIGITS[0] <= g[4] <= CUT:
                    continue
                x = (g[0] + g[2]) / 2
                if x < head_end:
                    tgroups.setdefault(first.measure, []).append(g)
                    continue
                for st in system.stacks:
                    if st.left <= x < st.right and not any(st.left <= (h[0] + h[2]) / 2 < g[0] for h in heads):
                        tgroups.setdefault(st.measure, []).append(g)
            for m, digits in tgroups.items():
                ts = _time_of(digits, top, bottom)
                if ts:
                    times.setdefault(part, {}).setdefault(m, set()).add(ts)
            for m, signs in groups.items():
                signs.sort(key=lambda g: g[0])
                before = [c for c in clef_at if c[0] < (signs[0][0] if signs else head_end)]
                clef = _clef(before[-1], *here((before[-1][0] + before[-1][2]) / 2)) if before else carried
                # (None: signs that are no key in order, as a chord's accidentals set
                # apart: the key from here to the next one printed is not known)
                ktop, _, kil = here((signs[0][0] + signs[-1][2]) / 2) if signs else (top, bottom, il)
                key = _key_of(signs, clef, ktop, kil) if clef else None
                if key is None and found is not None and m == first.measure and signs and KEEP_BENT_KEYS:
                    # A photo's line-head key whose signs stand out of order (a curl moves them
                    # off their lines; some go unseen) but are all of the key in force's kind
                    # and no more of them: that key (a change would read in order).
                    held = next((f for _, f in reversed(keys.get(part, [])) if f is not None), None)
                    kind = {g[4] for g in signs}
                    if held and kind == {SHARP if held > 0 else FLAT} and len(signs) <= abs(held):
                        key = held
                if not signs and m == first.measure and not header:
                    key = None   # (no key signs seen on a line whose clef went unseen too: not known)
                if m != first.measure and (key is None or len(signs) < 2):
                    # In mid-line, a lone sign, or signs that make no key, may be a chord's
                    # accidentals stacked in columns left of it (LilyPond sets them so): those
                    # with a head of their own just after are the notes'.
                    rest = [g for g in signs if not _note_accidental(g, heads, il, 3)]
                    if not rest:
                        continue
                    if len(rest) < len(signs):
                        key = _key_of(rest, clef, top, il) if clef else None
                line_keys.setdefault(part, []).append((m, key, k))
        # A key change in mid-line is printed on every staff of the line; signs before a
        # bar's first note on some staves only are notes' own accidentals set apart.
        shown: dict[int, set] = {}
        for events in line_keys.values():
            for m, _, k in events:
                shown.setdefault(m, set()).add(k)
        # The key each part had before this line, and whether some part shows a change at
        # its head (a key change is for every part of the line).
        before = {part: next((f for _, f in reversed(keys.get(part, [])) if f is not None), None) for part in line_keys}
        heads_of = {part: {f for m, f, _ in events if m == first.measure} for part, events in line_keys.items()}
        changed = {part for part, fs in heads_of.items()
                   if len(fs - {None}) == 1 and before[part] is not None and (fs - {None}) != {before[part]}}
        for part, events in line_keys.items():
            by_m: dict[int, set] = {}
            for m, f, _ in events:
                if m != first.measure and len(shown[m]) < len(system.staves):
                    continue
                by_m.setdefault(m, set()).add(f)
            for m, fs in by_m.items():
                known = fs - {None}
                if len(known) > 1 and m == first.measure and before[part] in known and not changed - {part}:
                    # The staves of one part carry one key. Where they disagree at a line's head
                    # and no other part changes key there, the part keeps the key it had: the
                    # other "key" is a chord's accidentals set close to the clef.
                    known = {before[part]}
                if not known and m == first.measure and part in clefless and before[part] is not None:
                    # (a line the detector half missed, its clef and its key: the key in force
                    # goes on, as the clef does; the reader may have missed the signs too)
                    known = {before[part]}
                # (staves of one part that disagree otherwise: not known)
                keys.setdefault(part, []).append((m, known.pop() if len(known) == 1 else None))
    if not staves or opened < staves:
        return None, None, None
    if unseeded and seed is None and SEED_CLEFS:
        first_shown = {(pi, staff): next(e[2] for e in sorted(events, key=lambda e: (e[0], e[1], e[3])) if e[2] is not None)
                       for pi, staves_ in clefs.items() for staff, events in staves_.items()
                       if any(e[2] is not None for e in events)}
        if first_shown:
            return _printed(book, music, first_shown)
    for part in clefs.values():
        for staff, events in part.items():
            # (a line's clef the photo did not show: the one printed before it on the staff,
            # or else after it; with none on the staff, not known, and the reader's stands)
            events.sort(key=lambda e: (e[0], e[1], e[3]))
            known = [e[2] for e in events if e[2] is not None]
            prev = known[0] if known else None
            for i, e in enumerate(events):
                if e[2] is None:
                    events[i] = (e[0], e[1], prev, e[3])
                else:
                    prev = e[2]
            # (two at once, as a line that opens with the old clef and changes it at once:
            # the later one, to the right, holds)
            part[staff] = [e[:3] for e in sorted(events, key=lambda e: (e[0], e[1], e[3]))]
    for events in keys.values():
        events.sort()
    # (staves of a part that show different times: none taken)
    return clefs, keys, {p: sorted((m, ts.pop()) for m, ts in by_m.items() if len(ts) == 1) for p, by_m in times.items()}


def _time_of(digits: list[tuple], top: float, bottom: float) -> tuple[int, int] | None:
    """(beats, beat type) of a time signature's glyphs: digits over digits, or C or cut C."""
    if len(digits) == 1 and digits[0][4] in (COMMON, CUT):
        return (4, 4) if digits[0][4] == COMMON else (2, 2)
    mid = (top + bottom) / 2
    if any(g[4] > DIGITS[1] for g in digits):
        return None
    up = sorted((g for g in digits if (g[1] + g[3]) / 2 < mid), key=lambda g: g[0])
    down = sorted((g for g in digits if (g[1] + g[3]) / 2 > mid), key=lambda g: g[0])
    if not up or not down or len(up) + len(down) != len(digits):
        return None
    beats = int("".join(str(g[4] - DIGITS[0]) for g in up))
    kind = int("".join(str(g[4] - DIGITS[0]) for g in down))
    return (beats, kind) if 1 <= beats <= 64 and kind in (1, 2, 4, 8, 16, 32, 64) else None


def _on_system(book: Book, system: System, g: tuple) -> bool:
    """Whether a glyph's middle is nearer this system's staves than any other's on the page."""
    y = (g[1] + g[3]) / 2
    def dist(s):
        return min(abs(y - (t + b) / 2) for t, b in s.staves)
    best = min((s for s in book.systems if s.sheet == system.sheet), key=dist)
    # (within six spaces beyond the nearest staff, as far as a head is taken (_staff_of), by that
    # staff's own spacing: a part printed small above a piano, arioso's cello, would set too short
    # a reach for the piano's ledger notes; a low octave three spaces under the bass, Chopin's)
    t, b = min(system.staves, key=lambda tb: abs(y - (tb[0] + tb[1]) / 2))
    return (best is system and abs(y - (t + b) / 2) < 6 * (b - t) / 4 + (b - t) / 2
            and not _in_text(book, system, g))


def _in_text(book: Book, system: System, g: tuple) -> bool:
    """A note drawn in a line of words: a metronome mark's, "(♩ = 63)", not one played."""
    if not HEADS[0] <= g[4] <= HEADS[1] or not book.text:
        return False
    il, y = system.interline, (g[1] + g[3]) / 2
    return any(c[4] in "(=)" and c[1] <= y <= c[3] and -0.5 * il <= g[0] - c[2] <= 2.5 * il or
               c[4] in "(=)" and c[1] <= y <= c[3] and -0.5 * il <= c[0] - g[2] <= 2.5 * il
               for c in getattr(book.text, "chars", {}).get(system.sheet - 1, []))


def _staff_of(system: System, y: float, reach: float = 1) -> int | None:
    """The staff a sign whose middle is at y sits on (within `reach` spaces of its lines)."""
    il = system.interline
    near = [(abs(y - (t + b) / 2), k) for k, (t, b) in enumerate(system.staves) if t - reach * il <= y <= b + reach * il]
    return min(near)[1] if near else None


def _head_end(system: System) -> float | None:
    """Where a line's clef, key and time end: an interline before its first note. A line can
    open on a bar of rests (a string part's multi-bar rest has no note column): then before
    the first bar that has one; None on a line with no note at all."""
    for st in system.stacks:
        if st.slots:
            return st.slots[0][0] - system.interline
    return None


def _when(system: System, x: float, head_end: float):
    """(measure, time in whole notes) a sign at x takes effect from."""
    first = system.stacks[0]
    if x < head_end:
        return first.measure, Fraction(0)
    for st in system.stacks:
        if st.left <= x < st.right:
            later = [t for sx, t in st.slots if sx > x]
            return (st.measure, min(later)) if later else (st.measure + 1, Fraction(0))
    return None   # past the line's last barline: a courtesy sign for the next line


def _clef_when(book: Book, system: System, k: int, g: tuple, when: tuple) -> tuple:
    """A clef change in mid-bar takes effect from the first note of its own staff after it.
    That note stands pushed right by the clef, past where its time's column stands (the
    other staves' notes of that time are left of the clef): its time is the last column at
    or left of it, which may be earlier than the first column right of the clef."""
    part, staff = system.staff_parts[k]
    st = next((st for st in system.stacks if st.left <= g[2] < st.right), None)
    if st is None or st.measure != when[0]:
        return when
    after = [(hd.box[0] + hd.box[2] / 2, hd.time) for hd in book.heads if hd.sheet == system.sheet and hd.measure == st.measure
             and (hd.part, hd.staff) == (part, staff) and hd.box[0] >= g[2] - 0.2 * system.interline]
    if not after:
        return when
    first = min(after, key=lambda h: h[0])
    if first[1] is not None and first[1] < when[1]:
        return st.measure, first[1]   # (the reader's own time for it: pushed right of its column)
    return when


LOCAL_STAFF = os.environ.get("MUSICPDF_LOCAL_STAFF", "1") == "1"


def _clef(g: tuple, top: float, bottom: float, il: float) -> tuple[str, int, int]:
    sign, line, octave = CLEFS[g[4]]
    if line is None:  # a C clef: on the line through its middle
        line = max(1, min(5, round((bottom - (g[1] + g[3]) / 2) / il) + 1))
    return sign, line, octave


def _pitch_y(g: tuple, il: float) -> float:
    """Where on the staff an accidental stands: a flat or double flat by its bowl, 0.7 space
    above its foot (SMuFL draws them so), a sharp, natural or double sharp by its middle."""
    return g[3] - 0.7 * il if g[4] in (FLAT, DOUBLE_FLAT) else (g[1] + g[3]) / 2


def _note_accidental(g: tuple, heads: list[tuple], il: float, reach: float = 0.6) -> bool:
    """Whether a notehead on the accidental's line or space follows it within `reach` spaces."""
    y = _pitch_y(g, il)
    return any(-0.3 * il <= h[0] - g[2] <= reach * il and abs((h[1] + h[3]) / 2 - y) < 0.5 * il for h in heads)


def _key_of(signs: list[tuple], clef: tuple, top: float, il: float) -> int | None:
    """The key a key signature's accidentals make (sharps > 0, flats < 0), or None unless they
    stand in a key signature's order: sharps on F C G D A E B, flats on B E A D G C F."""
    middle = _middle(clef)
    if middle is None:
        return None
    kinds = [g[4] for g in signs if g[4] != NATURAL]
    if not kinds:
        # naturals alone cancel a key in its own order (F C G... or B E A...); others are a
        # chord's accidentals set apart from it (LilyPond stacks them in columns)
        cancels = [STEPS[(middle + 4 - round((_pitch_y(g, il) - top) / (il / 2))) % 7] for g in signs]
        n = len(cancels)
        return 0 if n == 0 or cancels in (list(SHARPS_ORDER[:n]), list(SHARPS_ORDER[::-1][:n])) else None
    if len(set(kinds)) > 1:
        return None
    letters = [STEPS[(middle + 4 - round((_pitch_y(g, il) - top) / (il / 2))) % 7] for g in signs if g[4] != NATURAL]
    order = SHARPS_ORDER if kinds[0] == SHARP else SHARPS_ORDER[::-1]
    if letters != list(order[:len(letters)]) or len(letters) > 7:
        return None
    return len(letters) if kinds[0] == SHARP else -len(letters)


ALTERS = {FLAT: -1, NATURAL: 0, SHARP: 1, 0xE263: 2, 0xE264: -2}
ACCIDENTALS = {-1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp", -2: "flat-flat"}


def _printed_notes(book: Book, music: dict[int, list[tuple]]) -> tuple[dict, dict, dict]:
    """Each notehead the PDF prints, by (part, staff, measure, time, diatonic number): the
    alteration its accidental gives (None: it has none; "?" when two heads share the key),
    whether an augmentation dot follows it, and the heads themselves (glyph, page, staff space)."""
    out: dict[tuple, object] = {}
    order: dict[tuple, list] = {}
    dotted: dict[tuple, object] = {}
    shape: dict[tuple, int] = {}
    every: dict[tuple, Counter] = {}
    book._every_printed = every
    for system in book.systems:
        il = system.interline
        glyphs = [g for g in music[system.sheet - 1] if _on_system(book, system, g)]
        head_end = _head_end(system)
        if head_end is None:
            continue
        # the reader's heads on this page: a printed head on one of them is that note (its
        # place as the reader has it; on a photo the staff bends, and a place measured from
        # the staff's ends can be a step off the note the score holds)
        theirs = [(hd.box[0] + hd.box[2] / 2, hd.box[1] + hd.box[3] / 2, hd) for hd in book.heads if hd.sheet == system.sheet]
        for k, (top, bottom) in enumerate(system.staves):
            part, staff = system.staff_parts[k]
            mine = [g for g in glyphs if _staff_of(system, (g[1] + g[3]) / 2) == k]
            # (notes and their accidentals: on ledger lines too)
            heads = [g for g in glyphs if HEADS[0] <= g[4] <= HEADS[1] and _staff_of(system, (g[1] + g[3]) / 2, 6) == k]
            seen_heads: list[tuple] = []
            dots = [g for g in glyphs if g[4] == AUGMENTATION_DOT]
            accs = [g for g in glyphs if g[4] in ALTERS and _staff_of(system, _pitch_y(g, il), 6) == k]
            clef_at = sorted((g for g in mine if g[4] in CLEFS), key=lambda g: g[0])
            for h in heads:
                xc, yc = (h[0] + h[2]) / 2, (h[1] + h[3]) / 2
                before = [c for c in clef_at if c[2] <= h[0]]
                st = next((st for st in system.stacks if st.left <= xc < st.right), None)
                if xc < head_end or not before or st is None:
                    continue
                middle = _middle(_clef(before[-1], top, bottom, il))
                if middle is None:
                    continue
                # (every head the bar prints, timed or not: its place under the clef, by its own
                # staff's spacing, is its pitch; two voices' unison drawn twice is one head)
                if h[3] - h[1] >= 0.7 * (bottom - top) / 4 and not any(
                        abs((o[0] + o[2]) / 2 - xc) < 0.3 * il and abs((o[1] + o[3]) / 2 - yc) < 0.3 * il
                        for o in seen_heads):
                    every.setdefault((part, st.measure), Counter())[middle + 4 - round((yc - top) / ((bottom - top) / 8))] += 1
                seen_heads.append(h)
                if not st.slots:
                    continue
                sx, t = min(st.slots, key=lambda sl: abs(sl[0] - xc))
                if abs(sx - xc) > 1.5 * il:
                    continue
                diatonic = middle + 4 - round((yc - top) / ((bottom - top) / 8))
                on = [(abs(x - xc) + abs(y - yc), hd) for x, y, hd in theirs
                      if abs(x - xc) < 0.6 * il and abs(y - yc) < 0.75 * il and (hd.part, hd.staff) == (part, staff)]
                if on:
                    diatonic = middle - min(on, key=lambda o: o[0])[1].pitch
                # its accidental: on its line or space, to its left, no other head between
                near = [a for a in accs if abs(_pitch_y(a, il) - yc) < 0.4 * il and -0.3 * il <= h[0] - a[2] <= 4 * il
                        and not any(o is not h and abs((o[1] + o[3]) / 2 - yc) < 0.4 * il and a[2] <= o[0] < h[0]
                                    for o in heads)]
                acc = max(near, key=lambda a: a[2]) if near else None
                key = (part, staff, st.measure, t, diatonic)
                out[key] = "?" if key in out else ALTERS[acc[4]] if acc else None
                order.setdefault((part, staff, st.measure, diatonic), []).append((xc, ALTERS[acc[4]] if acc else None))
                shape.setdefault(key, []).append((h, system.sheet, il))
                # its dot: just right of it, in its space or (on a line) the space above
                dot = any(0 <= d[0] - h[2] <= 1.5 * il and yc - 0.8 * il <= (d[1] + d[3]) / 2 <= yc + 0.3 * il
                          for d in dots)
                dotted[key] = "?" if key in dotted else dot
    # (and by order: the k-th head of a line or space in a bar, left to right, for notes the
    # reader timed otherwise; used where the bar holds as many of them as print)
    for (part, staff, m, diatonic), hs in order.items():
        out[("order", part, staff, m, diatonic)] = [a for _, a in sorted(hs, key=lambda h: h[0])]
    return out, dotted, shape


def _fix_dots(part: ET.Element, pi: int, dotted: dict[tuple, object]) -> set[int]:
    """A dot the reader lost or made up (a dotted eighth read as an eighth), where the chord
    is found in print and its voice then fills the bar exactly. Returns the measures where
    a dot printed or not still disagrees with the reading: a bar that adds up as read may
    still be wrong there (a lost dot and a note read too long, say), so it is to be checked."""
    div, meter, left = 1, None, Counter()
    for mi, m in enumerate(part.findall("measure")):
        for a in m.findall("attributes"):
            d = a.findtext("divisions")
            if d and d.isdigit() and int(d) > 0:
                div = int(d)
            b, k = a.findtext("time/beats"), a.findtext("time/beat-type")
            if b and k and b.isdigit() and k.isdigit():
                meter = Fraction(int(b), int(k))
        if meter is None:
            continue
        full = meter * 4 * div
        chords: list[list] = []   # [onset, notes] per chord, in the stream's order
        for _, t, el in _walk_measure(m, div):
            if el.find("grace") is not None or el.find("rest") is not None:
                continue
            if el.find("chord") is not None and chords:
                chords[-1][1].append(el)
            elif el.find("chord") is None:
                chords.append([t, [el]])
        for t, notes in chords:
            staff = int(notes[0].findtext("staff") or 1)
            seen = [dotted.get((pi, staff, mi, t, int(n.findtext("pitch/octave") or 4) * 7 + STEPS.index(n.findtext("pitch/step"))), "?")
                    for n in notes if n.find("pitch") is not None]
            if not seen or "?" in seen:
                continue
            if all(x is True for x in seen):
                # (the chord's dot is printed, for the repairs that follow: columns.py does not
                # time it otherwise. A dot not seen is no such word: a small dot is easily
                # lost on a photo)
                for n in notes:
                    n.set(PRINTED_DOT, "1")
            want, have = any(seen), len(notes[0].findall("dot"))
            if have > 1 or want == bool(have):
                continue
            left[mi] += 1   # (unless put right below)
            dur = int(notes[0].findtext("duration") or 0)
            new = Fraction(dur * 3, 2) if want else Fraction(dur * 2, 3)
            if new.denominator != 1 or any(int(n.findtext("duration") or 0) != dur for n in notes):
                continue
            staff_s, voice = notes[0].findtext("staff") or "1", notes[0].findtext("voice") or "1"
            if _fills(m, staff_s, voice, div, full):
                continue   # the bar adds up as read
            last = list(m).index(notes[-1])
            back = next((el for el in list(m)[last + 1:] if el.tag == "backup"), None)
            old_back = back.findtext("duration") if back is not None else None
            for n in notes:
                n.find("duration").text = str(int(new))
                if want:
                    after = n.find("type")
                    n.insert(list(n).index(after) + 1 if after is not None else len(n), ET.Element("dot"))
                else:
                    n.remove(n.find("dot"))
            if back is not None:
                back.find("duration").text = str(int(old_back) + int(new) - dur)
            if _fills(m, staff_s, voice, div, full):
                left[mi] -= 1
            else:   # does not add up: as read
                for n in notes:
                    n.find("duration").text = str(dur)
                    if want:
                        n.remove(n.find("dot"))
                    else:
                        after = n.find("type")
                        n.insert(list(n).index(after) + 1 if after is not None else len(n), ET.Element("dot"))
                if back is not None:
                    back.find("duration").text = old_back
    return {mi for mi, n in left.items() if n > 0}


RESTS = {0xE4E4: Fraction(1, 2), 0xE4E5: Fraction(1, 4), 0xE4E6: Fraction(1, 8), 0xE4E7: Fraction(1, 16),
         0xE4E8: Fraction(1, 32)}
REST_TYPES = {Fraction(1, 2): "half", Fraction(1, 4): "quarter", Fraction(1, 8): "eighth",
              Fraction(1, 16): "16th", Fraction(1, 32): "32nd"}
AUGMENTATION_DOT = 0xE1E7


def _missed_rests(book: Book, music: dict[int, list[tuple]]) -> list[tuple]:
    """Rests the PDF prints where the reader has no chord at all (in no staff):
    (part, staff, measure, time of the next chord in the bar, value, dotted, how far along
    the bar it stands, 0 to 1)."""
    out = []
    for system in book.systems:
        il = system.interline
        glyphs = [g for g in music[system.sheet - 1] if _on_system(book, system, g)]
        dots = [g for g in glyphs if g[4] == AUGMENTATION_DOT]
        for g in glyphs:
            if g[4] not in RESTS:
                continue
            k = _staff_of(system, (g[1] + g[3]) / 2, 2)
            xc = (g[0] + g[2]) / 2
            st = next((st for st in system.stacks if st.left <= xc < st.right), None)
            if k is None or k >= len(system.staff_parts) or st is None or not st.slots \
                    or any(abs(sx - xc) < 0.8 * il for sx, _ in st.slots):
                continue
            later = sorted(t for sx, t in st.slots if sx > xc)
            if not later:
                continue
            dotted = any(0 <= d[0] - g[2] <= il and g[1] - il / 2 <= (d[1] + d[3]) / 2 <= g[3] for d in dots)
            out.append((*system.staff_parts[k], st.measure, later[0], RESTS[g[4]], dotted, (xc - st.left) / (st.right - st.left)))
    return out


def _printed_rests(book: Book, music: dict[int, list[tuple]]) -> dict[tuple, Counter]:
    """How many rests of each value the PDF prints on each staff of each bar:
    {(part, staff, measure): Counter(value)}."""
    out: dict[tuple, Counter] = {}
    for system in book.systems:
        for st in system.stacks:
            for k in range(len(system.staff_parts)):
                out.setdefault((*system.staff_parts[k], st.measure), Counter())
        glyphs = [g for g in music[system.sheet - 1] if g[4] in RESTS and _on_system(book, system, g)]
        for g in glyphs:
            k = _staff_of(system, (g[1] + g[3]) / 2, 2)
            xc = (g[0] + g[2]) / 2
            st = next((st for st in system.stacks if st.left <= xc < st.right), None)
            if k is not None and k < len(system.staff_parts) and st is not None:
                out[(*system.staff_parts[k], st.measure)][RESTS[g[4]]] += 1
    return out


def _drop_rests(score: ET.Element, printed: dict[tuple, Counter]):
    """Take out a rest the PDF does not print (more rests of its value on its staff than
    the bar shows) where it makes its voice run past the bar by exactly its length: the
    reader saw one where there is none, and timed the notes after it late."""
    inverse = {v: k for k, v in REST_TYPES.items()}
    for pi, part in enumerate(score.findall("part")):
        div, meter = 1, None
        for mi, m in enumerate(part.findall("measure")):
            for a in m.findall("attributes"):
                d = a.findtext("divisions")
                if d and d.isdigit() and int(d) > 0:
                    div = int(d)
                b, k = a.findtext("time/beats"), a.findtext("time/beat-type")
                if b and k and b.isdigit() and k.isdigit():
                    meter = Fraction(int(b), int(k))
            if meter is None:
                continue
            full = meter * 4 * div
            read: dict[str, Counter] = {}
            for el in m.findall("note"):
                if el.find("rest") is not None and el.findtext("type") in inverse:
                    read.setdefault(el.findtext("staff") or "1", Counter())[inverse[el.findtext("type")]] += 1
            for staff, counts in read.items():
                shown = printed.get((pi, int(staff) if staff.isdigit() else 1, mi))
                if shown is None:
                    continue
                for value in [v for v in counts if counts[v] > shown[v]]:
                    for el in [el for el in m.findall("note") if el.find("rest") is not None
                               and el.findtext("type") == REST_TYPES[value] and (el.findtext("staff") or "1") == staff]:
                        voice = el.findtext("voice") or "1"
                        dur = int(el.findtext("duration") or 0)
                        if not dur or _voice_end(m, staff, voice, div) != full + dur:
                            continue
                        kids = list(m)
                        others = _other_onsets(m, el, div)
                        i = kids.index(el)
                        back = next((e for e in kids[i + 1:] if e.tag in ("backup", "forward")), None)
                        was = back.findtext("duration") if back is not None else None
                        m.remove(el)
                        if back is not None and back.tag == "backup":
                            left = int(back.findtext("duration") or 0) - dur
                            if left > 0:
                                back.find("duration").text = str(left)
                            else:
                                m.remove(back)
                        elif back is not None:
                            back.find("duration").text = str(int(back.findtext("duration") or 0) + dur)
                        if _voice_end(m, staff, voice, div) != full or _other_onsets(m, None, div, staff, voice) != others:
                            m[:] = kids   # the other voices no longer line up: leave the bar
                            if back is not None:
                                back.find("duration").text = was
                            continue
                        counts[value] -= 1
                        break


def _other_onsets(m: ET.Element, el: ET.Element | None, div: int, staff: str = "", voice: str = "") -> list:
    """The onsets of the notes of every voice but el's (or but staff/voice's), in order."""
    if el is not None:
        staff, voice = el.findtext("staff") or "1", el.findtext("voice") or "1"
    return [(id(n), t) for _, t, n in _walk_measure(m, div)
            if ((n.findtext("staff") or "1"), (n.findtext("voice") or "1")) != (staff, voice)]


REST_PLACE = os.environ.get("MUSICPDF_REST_PLACE", "1") != "0"
MOVE_HEAD = os.environ.get("MUSICPDF_MOVE_HEAD", "1") != "0"


def _fix_rests(score: ET.Element, missed: list[tuple]):
    """Put in the rests the reader missed (a 16th rest in a run of 16ths): each before the
    next note of its staff, in that note's voice, where the voices then fill their bar
    exactly."""
    parts = score.findall("part")
    groups: dict[tuple, list] = {}
    for part, staff, m, t, value, dotted, along in missed:
        groups.setdefault((part, m), []).append((staff, t, value * (Fraction(3, 2) if dotted else 1), value, dotted, along))
    for (pi, mi), rests in groups.items():
        if pi >= len(parts):
            continue
        measures = parts[pi].findall("measure")
        if mi >= len(measures):
            continue
        div, meter = 1, None
        for m in measures[:mi + 1]:
            for a in m.findall("attributes"):
                d = a.findtext("divisions")
                if d and d.isdigit() and int(d) > 0:
                    div = int(d)
                b, k = a.findtext("time/beats"), a.findtext("time/beat-type")
                if b and k and b.isdigit() and k.isdigit():
                    meter = Fraction(int(b), int(k))
        m = measures[mi]
        if meter is None:
            continue
        kept = list(m)
        rewinds = []   # (backup element, its duration as read)
        inserted = []
        for staff, t, length, value, dotted, along in rests:
            dur = length * 4 * div
            if dur.denominator != 1:
                continue
            onsets = {id(el): tt for mm, tt, el in _walk_measure(m, div)}
            ours = [el for el in m if el.tag == "note" and el.find("chord") is None and el.find("grace") is None
                    and int(el.findtext("staff") or 1) == staff]
            nxt = [el for el in ours if onsets.get(id(el)) == t]
            x = along * float(m.get("width") or 0)
            if REST_PLACE and x and any(float(el.get("default-x") or x) < x for el in nxt):
                # (the bar's times are off for want of this very rest: the note at that time
                # stands before it on the page; the next one is the first printed after it)
                after = [el for el in ours if float(el.get("default-x") or 0) > x]
                nxt = [el for el in after if float(el.get("default-x")) - min(float(a.get("default-x")) for a in after) < 5]
            if len({el.findtext("voice") for el in nxt}) != 1:
                continue
            before = nxt[0]
            rest = ET.Element("note")
            ET.SubElement(rest, "rest")
            ET.SubElement(rest, "duration").text = str(int(dur))
            ET.SubElement(rest, "voice").text = before.findtext("voice") or "1"
            ET.SubElement(rest, "type").text = REST_TYPES[value]
            if dotted:
                ET.SubElement(rest, "dot")
            if before.find("staff") is not None:
                ET.SubElement(rest, "staff").text = str(staff)
            i = list(m).index(before)
            m.insert(i, rest)
            back = next((el for el in list(m)[i + 1:] if el.tag == "backup"), None)
            if back is not None:   # the voice's run now ends later: rewind further
                rewinds.append((back, back.findtext("duration")))
                back.find("duration").text = str(int(back.findtext("duration") or 0) + int(dur))
            inserted.append((rest, before.findtext("staff") or "1", before.findtext("voice") or "1"))
        full = meter * 4 * div
        if inserted and all(_voice_end(m, sv[1], sv[2], div) == full for sv in inserted):
            continue
        m[:] = kept   # it does not add up: leave the bar as read
        for back, text in reversed(rewinds):
            back.find("duration").text = text


def _walk_measure(m: ET.Element, div: int):
    t = Fraction(0)
    last = Fraction(0)
    for el in m:
        if el.tag == "note":
            dur = Fraction(int(el.findtext("duration") or 0), 4 * div)
            if el.find("chord") is not None:
                yield 0, last, el
                continue
            yield 0, t, el
            last = t
            if el.find("grace") is None:
                t += dur
        elif el.tag == "backup":
            t -= Fraction(int(el.findtext("duration") or 0), 4 * div)
        elif el.tag == "forward":
            t += Fraction(int(el.findtext("duration") or 0), 4 * div)


def _fills(m: ET.Element, staff: str, voice: str, div: int, full) -> bool:
    """Whether a voice fills the bar: it ends at the bar's end, or where another voice of
    its staff starts that does (the reader split one line of notes in two where it lost a
    dot; fixup._chain_voices makes them one again)."""
    end = _voice_end(m, staff, voice, div)
    if end == full:
        return True
    starts: dict[str, Fraction] = {}
    for _, t, el in _walk_measure(m, div):
        if (el.findtext("staff") or "1") == staff and el.find("grace") is None:
            v = el.findtext("voice") or "1"
            starts.setdefault(v, t * 4 * div)
    return any(v != voice and start == end and _voice_end(m, staff, v, div) == full for v, start in starts.items())


def _voice_end(m: ET.Element, staff: str, voice: str, div: int) -> Fraction:
    """Where a voice's last note ends, in divisions."""
    end = Fraction(0)
    for _, t, el in _walk_measure(m, div):
        if (el.findtext("staff") or "1") == staff and (el.findtext("voice") or "1") == voice and el.find("grace") is None:
            end = max(end, t * 4 * div + int(el.findtext("duration") or 0))
    return end


def _set_alter(note: ET.Element, alter: int, printed: bool):
    pitch = note.find("pitch")
    a = pitch.find("alter")
    if alter:
        if a is None:
            a = ET.Element("alter")
            pitch.insert(1, a)
        a.text = str(alter)
    elif a is not None:
        pitch.remove(a)
    acc = note.find("accidental")
    if printed:
        if acc is None:
            acc = ET.Element("accidental")
            later = ("time-modification", "stem", "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play")
            i = next((i for i, el in enumerate(note) if el.tag in later), len(note))
            note.insert(i, acc)
        acc.text = ACCIDENTALS[alter]


# The note values a head of each shape can have (black: a quarter or shorter)
HEAD_TYPES = {0xE0A4: {"quarter", "eighth", "16th", "32nd", "64th", "128th"}, 0xE0A3: {"half"},
              0xE0A2: {"whole"}, 0xE0A0: {"breve"}}
NOTE_ORDER = ("grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument", "footnote",
              "level", "voice", "type", "dot", "accidental", "time-modification", "stem", "notehead",
              "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen")


def _diatonic(n: ET.Element) -> int:
    return int(n.findtext("pitch/octave") or 4) * 7 + STEPS.index(n.findtext("pitch/step") or "C")


def _drop_chord_notes(part: ET.Element, pi: int, shapes: dict[tuple, list], book: Book,
                      music: dict[int, list[tuple]]) -> int:
    """Notes of a chord whose head the print does not show. The reader takes other ink
    beside a chord for a head of it: a dotted note's dot (a dotted half read as two halves
    a step apart), an accidental, a stem's end. Where the print (the PDF's glyphs, or the
    detector on a scan) shows heads of the chord, each head the reader saw in it is matched
    to a printed head on the page at its place, one to one; a note whose head has none
    goes, with the head. Only notes of a chord that keeps others, alone on its staff at
    its time: the chord's time and length stay as read. Returns how many went."""
    chords: dict[tuple, list] = {}
    for m, t, el in _walk(part):
        if el.tag == "note" and el.find("pitch") is not None and el.find("grace") is None and el.find("cue") is None:
            chords.setdefault((int(el.findtext("staff") or 1), el.findtext("voice") or "1", m, t), []).append(el)
    printed: dict[tuple, list] = {}
    for (p, staff, m, t, _), found in shapes.items():
        if p == pi:
            printed.setdefault((staff, m, t), []).extend(found)
    read: dict[tuple, list] = {}
    for hd in book.heads:
        if hd.part == pi:
            read.setdefault((hd.sheet, hd.staff, hd.measure), []).append(hd)
    on_page: dict[int, list] = {}
    for page, glyphs in music.items():
        glyphs = getattr(book, "_heads_seen", {}).get(page, glyphs)   # (a scan: every head the detector saw)
        on_page[page + 1] = [((g[0] + g[2]) / 2, (g[1] + g[3]) / 2) for g in glyphs if HEADS[0] <= g[4] <= HEADS[1]]
    measures = part.findall("measure")
    dropped = 0
    for (staff, _, m, t), notes in chords.items():
        found = printed.get((staff, m, t))
        if len(notes) < 2 or not found:
            continue
        sheet, il = found[0][1], found[0][2]
        xc = sorted((h[0] + h[2]) / 2 for h, _, _ in found)[len(found) // 2]
        # (every head the reader saw there: another voice's head at this place makes the
        # count differ, and the chord is left alone)
        column = [hd for hd in read.get((sheet, staff, m), []) if abs(hd.box[0] + hd.box[2] / 2 - xc) < 1.2 * il]
        if len(column) != len(notes):
            continue
        heads_down = sorted(column, key=lambda hd: hd.box[1] + hd.box[3] / 2)
        notes_down = sorted(notes, key=_diatonic, reverse=True)
        if len({_diatonic(n) + hd.pitch for n, hd in zip(notes_down, heads_down)}) != 1:
            continue   # the reading's notes and the heads it saw do not line up
        # each head the reader saw matched to a printed head at its place, nearest first
        centres = [(hd.box[0] + hd.box[2] / 2, hd.box[1] + hd.box[3] / 2) for hd in heads_down]
        # (a step is half a space: a head a step off is the reader's misreading of a printed
        # one, as one head read in the middle of two that touch, and goes; the printed ones
        # are put in by _add_chord_notes)
        near = sorted((abs(x - px) / il + abs(y - py) / il, i, j) for i, (x, y) in enumerate(centres)
                      for j, (px, py) in enumerate(on_page.get(sheet, []))
                      if abs(x - px) < 0.6 * il and abs(y - py) < 0.3 * il)
        matched, used = set(), set()
        for _, i, j in near:
            if i not in matched and j not in used:
                matched.add(i)
                used.add(j)
        false = [notes_down[i] for i in range(len(notes_down)) if i not in matched]
        if not false or len(false) == len(notes):
            continue
        # (the heads go too: a printed head the reader then lacks can join the chord in
        # _add_chord_notes, a head it read at the wrong pitch so put right)
        for i in range(len(heads_down)):
            if i not in matched:
                # (two voices' chords at one place share the heads there: one may be gone)
                k = next((k for k, hd in enumerate(book.heads) if hd is heads_down[i]), None)
                if k is not None:
                    del book.heads[k]
        bar = measures[m]
        first = next((n for n in notes if n.find("chord") is None), None)
        if first is None:
            continue
        if any(n is first for n in false):
            # The chord's first note goes: it keeps its place in the bar (its lyric, beams,
            # slurs) and takes the pitch and ties of a note of the chord that stays.
            heir = next(n for n in notes if n.find("chord") is not None and not any(n is f for f in false))
            for el in [el for el in first if el.tag in ("pitch", "accidental", "tie")]:
                first.remove(el)
            for tied in [(nt, x) for nt in first.findall("notations") for x in nt.findall("tied")]:
                tied[0].remove(tied[1])
            for el in heir:
                if el.tag in ("pitch", "accidental", "tie"):
                    first.append(copy.deepcopy(el))
            ties = [copy.deepcopy(x) for nt in heir.findall("notations") for x in nt.findall("tied")]
            if ties:
                nt = first.find("notations")
                if nt is None:
                    nt = ET.SubElement(first, "notations")
                nt.extend(ties)
            first[:] = sorted(first, key=lambda el: NOTE_ORDER.index(el.tag) if el.tag in NOTE_ORDER else len(NOTE_ORDER))
            bar.remove(heir)
            false = [n for n in false if n is not first]
            dropped += 1
        for n in false:
            bar.remove(n)
            dropped += 1
    return dropped


def _add_chord_notes(part: ET.Element, pi: int, shapes: dict[tuple, list], book: Book) -> int:
    """Notes printed in a chord that the reader left out of it. The reader often drops a head
    from a thick chord in old engraving (most notes missed on real scans are of this kind:
    the rest of the chord read, one head lost). A head printed (in the PDF, or seen by the
    detector on a scan) where no head the reader saw stands, on a staff and at a time where
    the reading has a chord of that head's note value, joins the chord: a copy of its note.
    Its pitch is counted in staff steps from the chord's nearest head the reader saw, a few
    pixels away, so that a page still slightly tilted or bent (a photo) cannot put it a step
    off, onto a note the chord has. Its accidental is then set as any note's is (see
    _fix_accidentals). Returns how many were added."""
    walk = _walk(part)
    measures = part.findall("measure")
    chords: dict[tuple, list] = {}
    for m, t, el in walk:
        if el.tag == "note" and el.find("pitch") is not None and el.find("grace") is None and el.find("cue") is None:
            chords.setdefault((int(el.findtext("staff") or 1), m, t), []).append(el)
    read: dict[tuple, list] = {}
    anywhere: dict[int, list] = {}   # every head the reader saw on a page, whatever staff it put it on
    for hd in book.heads:
        anywhere.setdefault(hd.sheet, []).append((hd.box[0] + hd.box[2] / 2, hd.box[1] + hd.box[3] / 2))
        if hd.part == pi:
            read.setdefault((hd.sheet, hd.staff, hd.measure), []).append(hd)

    def diatonic_of(n):
        return int(n.findtext("pitch/octave") or 4) * 7 + STEPS.index(n.findtext("pitch/step") or "C")

    added, mine = 0, set()
    for (p, staff, m, t, _), found in sorted(shapes.items(), key=lambda kv: kv[0][1:]):
        notes = chords.get((staff, m, t)) if p == pi else None
        if not notes:
            continue
        for h, sheet, il in found:
            if h[4] not in HEAD_TYPES:
                continue
            xc, yc = (h[0] + h[2]) / 2, (h[1] + h[3]) / 2
            theirs = [(hd, (hd.box[0] + hd.box[2] / 2, hd.box[1] + hd.box[3] / 2)) for hd in read.get((sheet, staff, m), [])]
            if any(abs(x - xc) < 0.6 * il and abs(y - yc) < 0.5 * il for x, y in anywhere.get(sheet, [])):
                continue   # the reader has a head here (whatever pitch or staff it gave it)
            column = [(hd, x, y) for hd, (x, y) in theirs if abs(x - xc) < 1.2 * il]
            same = [n for n in notes if (n.findtext("type") or "") in HEAD_TYPES[h[4]]]
            if not column or not same:
                continue
            # The staff's diatonic number at position 0 (its middle line), from the chord's notes
            # set against the heads the reader saw at that spot, top to bottom.
            heads_down = sorted(column, key=lambda c: c[2])
            notes_down = sorted((n for n in notes if id(n) not in mine), key=diatonic_of, reverse=True)
            if len(heads_down) != len(notes_down):
                continue
            zero = {diatonic_of(n) + hd.pitch for n, (hd, _, _) in zip(notes_down, heads_down)}
            if len(zero) != 1:
                continue
            near_hd, _, near_y = min(column, key=lambda c: abs(c[2] - yc))
            position = near_hd.pitch + round((yc - near_y) / (il / 2))
            diatonic = zero.pop() - position
            if diatonic in {diatonic_of(n) for n in notes}:
                continue
            like = min(same, key=lambda n: abs(diatonic - diatonic_of(n)))
            voice = like.findtext("voice")
            group = [n for n in notes if n.findtext("voice") == voice]
            new = ET.Element("note")
            for el in like:
                if el.tag in ("tie", "accidental", "beam", "notations", "lyric", "play", "listen", "chord"):
                    continue
                new.append(copy.deepcopy(el))
            pitch = new.find("pitch")
            for el in list(pitch):
                pitch.remove(el)
            ET.SubElement(pitch, "step").text = STEPS[diatonic % 7]
            ET.SubElement(pitch, "octave").text = str(diatonic // 7)
            new.insert(0, ET.Element("chord"))
            new[:] = sorted(new, key=lambda el: NOTE_ORDER.index(el.tag) if el.tag in NOTE_ORDER else len(NOTE_ORDER))
            m_el = measures[m]
            kids = list(m_el)
            i = max(kids.index(n) for n in group)
            while i + 1 < len(kids) and kids[i + 1].tag == "note" and kids[i + 1].find("chord") is not None:
                i += 1
            m_el.insert(i + 1, new)
            notes.append(new)
            mine.add(id(new))
            added += 1
    return added


def _fix_accidentals(part: ET.Element, pi: int, printed: dict[tuple, object]):
    """Alterations as printed: a note's own accidental, then one earlier in the bar on its
    line or space, then a tie into the bar, then the key. Notes not found in print are left
    as read (their accidentals still count for the notes after them)."""
    walk = _walk(part)
    keys = [(m, t, int(f)) for m, t, el in walk if el.tag == "attributes"
            for k in el.findall("key") if (f := k.findtext("fifths")) and f.lstrip("-").isdigit()]
    by_measure: dict[int, list] = {}
    for m, t, el in walk:
        if el.tag == "note" and el.find("pitch") is not None and el.find("grace") is None:
            by_measure.setdefault(m, []).append((t, el))
    held: dict[tuple, int] = {}
    for m in sorted(by_measure):
        carry: dict[tuple, int] = {}
        rank: dict[tuple, list] = {}
        for t, el in sorted(by_measure[m], key=lambda e: e[0]):
            p = el.find("pitch")
            rank.setdefault((int(el.findtext("staff") or 1), int(p.findtext("octave") or 4) * 7 + STEPS.index(p.findtext("step"))), []).append(el)
        for t, el in sorted(by_measure[m], key=lambda e: e[0]):
            staff = int(el.findtext("staff") or 1)
            pitch = el.find("pitch")
            step, octave = pitch.findtext("step"), int(pitch.findtext("octave") or 4)
            alter = int(float(pitch.findtext("alter") or 0))
            where = (staff, step, octave)
            seen = printed.get((pi, staff, m, t, octave * 7 + STEPS.index(step)), "?")
            if seen == "?":   # (not where the reader timed it: the same head by order)
                same = rank.get((staff, octave * 7 + STEPS.index(step)), [])
                inprint = printed.get(("order", pi, staff, m, octave * 7 + STEPS.index(step)))
                if inprint and len(inprint) == len(same):
                    seen = inprint[same.index(el)]
            if seen == "?":           # not found in print: as read
                if el.find("accidental") is not None:
                    carry[where] = alter
            elif seen is not None:    # its own accidental
                carry[where] = seen
                if alter != seen or el.find("accidental") is None:
                    _set_alter(el, seen, True)
                alter = seen
            elif el.find("accidental") is not None:   # none seen in print: as read
                carry[where] = alter
            else:
                tied = any(tie.get("type") == "stop" for tie in el.findall("tie")) and where in held
                want = carry[where] if where in carry else held[where] if tied else _key_alter(_at(keys, m, t) or 0, step)
                if want != alter:
                    _set_alter(el, want, False)
                    alter = want
            held[where] = alter

def _middle(clef: tuple[str, int, int]) -> int:
    """Diatonic number (C0 = 0) of the middle line under a clef."""
    sign, line, octave = clef
    base = {"G": 4 * 7 + 4, "F": 3 * 7 + 3, "C": 4 * 7 + 0}.get(sign)
    return None if base is None else base + 2 * (3 - line) + 7 * octave


def _key_alter(fifths: int, step: str) -> int:
    if fifths > 0:
        return 1 if step in SHARPS_ORDER[:fifths] else 0
    if fifths < 0:
        return -1 if step in SHARPS_ORDER[::-1][:-fifths] else 0
    return 0


def _walk(part: ET.Element):
    """Notes and attributes of a part in time: (measure, time in whole notes, element)."""
    div = 1
    out = []
    for i, m in enumerate(part.findall("measure")):
        t = Fraction(0)
        last = Fraction(0)
        for el in m:
            if el.tag == "attributes":
                d = el.findtext("divisions")
                if d and d.strip().isdigit() and int(d) > 0:
                    div = int(d)
                out.append((i, t, el))
            elif el.tag == "note":
                dur = Fraction(int(el.findtext("duration") or 0), 4 * div)
                if el.find("chord") is not None:
                    out.append((i, last, el))
                    continue
                out.append((i, t, el))
                last = t
                if el.find("grace") is None:
                    t += dur
            elif el.tag == "backup":
                t -= Fraction(int(el.findtext("duration") or 0), 4 * div)
            elif el.tag == "forward":
                t += Fraction(int(el.findtext("duration") or 0), 4 * div)
    return out


def _at(events: list, m: int, t: Fraction):
    """The value of the last (measure, time, value) event at or before (m, t)."""
    v = None
    for em, et, val in events:
        if (em, et) <= (m, t):
            v = val
        else:
            break
    return v


def _read_clefs_for_unknown(part: ET.Element, printed_clefs: dict[int, list]):
    """A line's clef the page did not show (None): the one the reader has in force there,
    so that line's notes stand as read; dropped where the reader has none either."""
    read: dict[int, list] = {}
    for m, t, el in _walk(part):
        if el.tag == "attributes":
            for c in el.findall("clef"):
                line = c.findtext("line")
                read.setdefault(int(c.get("number", "1")), []).append(
                    (m, t, (c.findtext("sign"), int(line) if line and line.isdigit() else {"G": 2, "F": 4, "C": 3}.get(c.findtext("sign"), 0),
                            int(c.findtext("clef-octave-change") or 0))))
    for staff, events in printed_clefs.items():
        filled = []
        for m, t, clef in events:
            if clef is None:
                clef = _at(read.get(staff, []), m, t)
                if clef is None:
                    continue
            filled.append((m, t, clef))
        printed_clefs[staff] = filled


def _fix_part(part: ET.Element, printed_clefs: dict[int, list], printed_keys: list | None) -> set[int]:
    walk = _walk(part)
    read_clefs: dict[int, list] = {}
    read_keys: list = []
    for m, t, el in walk:
        if el.tag != "attributes":
            continue
        for c in el.findall("clef"):
            line = c.findtext("line")
            read_clefs.setdefault(int(c.get("number", "1")), []).append(
                (m, t, (c.findtext("sign"), int(line) if line and line.isdigit() else {"G": 2, "F": 4, "C": 3}.get(c.findtext("sign"), 0),
                        int(c.findtext("clef-octave-change") or 0))))
        for k in el.findall("key"):
            f = k.findtext("fifths")
            if f is not None and f.lstrip("-").isdigit():
                read_keys.append((m, t, int(f)))
    pkeys = [(m, Fraction(0), f) for m, f in printed_keys] if printed_keys else None
    # A staff the reader read no clef on at all (arioso's left hand): it pitched its notes
    # as under a treble clef, which is what MusicXML takes when none is written.
    noted = {int(el.findtext("staff") or 1) for _, _, el in walk if el.tag == "note" and el.find("pitch") is not None}
    for s in set(printed_clefs) & noted - set(read_clefs):
        read_clefs[s] = [(0, Fraction(0), ("G", 2, 0))]
    # which staves and keys to put right
    clef_staves = {s for s, ev in printed_clefs.items()
                   if s in read_clefs and all(_middle(c) is not None for _, _, c in ev)}
    notes = [(m, t, el) for m, t, el in walk if el.tag == "note" and el.find("pitch") is not None]
    shifts: dict[int, int] = {}     # id(note) -> diatonic shift
    rekey: set[int] = set()         # id(note) whose key was read wrong
    changed: set[int] = set()
    clef_wrong: set[int] = set()
    key_wrong = False
    # The reader may write two clefs of a staff at one time (a clef change in mid-bar and
    # the one back, both before the notes between them): it pitched those notes under the
    # first, so which one held is not known from the score; that staff's clefs are written
    # again as printed, its pitches left as read.
    doubled = {s for s, ev in read_clefs.items() if s in clef_staves
               and len({(m, t) for m, t, _ in ev}) < len({(m, t, c) for m, t, c in ev})}
    for m, t, el in notes:
        staff = int(el.findtext("staff") or 1)
        if staff in clef_staves and staff not in doubled:
            p, r = _at(printed_clefs[staff], m, t), _at(read_clefs[staff], m, t)
            if p and r and p != r and _middle(r) is not None:
                shifts[id(el)] = _middle(p) - _middle(r)
                clef_wrong.add(staff)
                changed.add(m)
        if pkeys is not None:
            p, r = _at(pkeys, m, t), _at(read_keys, m, t)
            if p is not None and p != (r or 0):
                rekey.add(id(el))
                key_wrong = True
                changed.add(m)
    if not changed and not doubled:
        return set()
    keyed = _merged_keys(pkeys, read_keys) if key_wrong else read_keys
    _repitch(notes, shifts, rekey, keyed)
    # the signs
    measures = part.findall("measure")
    for staff in clef_wrong | doubled:
        _rewrite_clefs(part, measures, staff, printed_clefs[staff], walk)
    if key_wrong:
        _rewrite_keys(measures, keyed)
    return changed


def _fix_by_heads(part: ET.Element, pi: int, printed_clefs: dict[int, list], book: Book) -> set[int]:
    """Notes pitched under a clef the line does not print. The reader pitches each line's
    notes by the clef it saw on that line; what it writes as the score's clefs may differ
    (a clef it made up beside the printed one, kept in force over later lines). Each note's
    head says where it stands on the staff: paired with the staff's notes, highest with
    highest, a bar's heads give the clef its notes were pitched under. Where nearly all of a
    line's bars agree on one that is not the printed clef, the line's notes on that staff
    move by the difference (and the staff's clefs are written as printed)."""
    measures = part.findall("measure")
    walk = _walk(part)
    notes = [(m, t, el) for m, t, el in walk if el.tag == "note" and el.find("pitch") is not None]
    by_bar: dict[tuple, list] = {}
    for m, t, el in notes:
        by_bar.setdefault((m, int(el.findtext("staff") or 1)), []).append(el)
    heads: dict[tuple, list] = {}
    for h in book.heads:
        if h.part == pi:
            heads.setdefault((h.measure, h.staff), []).append(h.pitch)
    shifts: dict[int, int] = {}
    moved: set[int] = set()
    fixed_staves: set[int] = set()
    for system in book.systems:
        bars = [st.measure for st in system.stacks if st.measure < len(measures)]
        for staff in sorted({s for p, s in system.staff_parts if p == pi}):
            printed = printed_clefs.get(staff)
            if not printed or not bars:
                continue
            votes: Counter = Counter()
            for m in bars:
                clef = _at(printed, m, Fraction(0))
                ns, hs = by_bar.get((m, staff), []), heads.get((m, staff), [])
                if (clef is None or _middle(clef) is None or not ns or len(ns) != len(hs)
                        or any(em == m and et > 0 for em, et, _ in printed)):
                    continue   # (a clef changing in the bar, or notes and heads not one to one)
                pairs = Counter(d + p for d, p in zip(sorted(_diatonic(n) for n in ns), sorted(hs, reverse=True)))
                mid, agree = pairs.most_common(1)[0]
                if agree >= 0.8 * len(ns):
                    votes[mid - _middle(clef)] += len(ns)
            if not votes:
                continue
            off, n = votes.most_common(1)[0]
            if off == 0 or n < 6 or n < 0.8 * sum(votes.values()):
                continue
            for m in bars:
                for el in by_bar.get((m, staff), []):
                    shifts[id(el)] = -off
                moved.add(m)
            fixed_staves.add(staff)
    if not shifts:
        return set()
    read_keys = [(m, t, int(k.findtext("fifths"))) for m, t, el in walk if el.tag == "attributes"
                 for k in el.findall("key") if (k.findtext("fifths") or "").lstrip("-").isdigit()]
    _repitch(notes, shifts, set(), read_keys)
    for staff in fixed_staves:
        _rewrite_clefs(part, measures, staff, printed_clefs[staff], walk)
    return moved


STACCATO = 0xE4A2


def _fix_steps_by_detector(score: ET.Element, book: Book) -> set[tuple[int, int]]:
    """Notes the reader put a step off: where the detector's head on the same spot, placed by
    the staff lines where it stands (a photo's staves bend) and the ledger lines counted beside
    it, is one step from the reader's. The note (the k-th of its line or space in the bar, as
    the k-th such head left to right) and the reader's head move. Pages the detector read only.
    Returns the (part, measure) changed."""
    found_all = getattr(book, "_found", None)
    if not found_all:
        return set()
    import rebar
    parts = score.findall("part")
    moves: dict[tuple, list] = {}   # (part, staff, measure, position) -> [(x, step, head)]
    for system in book.systems:
        found = found_all.get(system.sheet - 1)
        if found is None:
            continue
        il = system.interline
        dheads = [g for g in found.signs if HEADS[0] <= g[4] <= HEADS[1] and g[5] >= SURE]
        for hd in book.heads:
            if hd.sheet != system.sheet or (hd.part, hd.staff) not in system.staff_parts:
                continue
            k = system.staff_parts.index((hd.part, hd.staff))
            top, bottom = system.staves[k]
            xc, yc = hd.box[0] + hd.box[2] / 2, hd.box[1] + hd.box[3] / 2
            near = [g for g in dheads if abs((g[0] + g[2]) / 2 - xc) < 0.6 * il and abs((g[1] + g[3]) / 2 - yc) < 0.75 * il]
            if len(near) != 1:
                continue
            g = near[0]
            ltop, lsp, measured = rebar._local_staff(found, (g[0] + g[2]) / 2, top, bottom, il)
            if not measured:
                continue
            pos = round(((g[1] + g[3]) / 2 - ltop) / (lsp / 2)) - 4
            if abs(pos) >= 6:
                lp = rebar._ledger_pos(found, g, ltop, lsp, il, pos > 0)
                if lp is None or abs(lp - pos) > 1:
                    continue
                pos = lp
            moves.setdefault((hd.part, hd.staff, hd.measure, hd.pitch), []).append((xc, pos - hd.pitch, hd, (g[1] + g[3]) / 2))
    changed = set()
    for (pi, staff, mi, pitch), hs in moves.items():
        if pi >= len(parts) or not any(d for _, d, *_ in hs):
            continue
        ms = parts[pi].findall("measure")
        if mi >= len(ms):
            continue
        clefs, fifths, _ = rebar._clefs_keys(parts[pi], mi)
        clef = clefs.get(staff)
        middle = _middle(clef) if clef else None
        if middle is None:
            continue
        want = middle - pitch
        notes = [n for n in ms[mi].iter("note") if n.find("pitch") is not None and n.find("grace") is None
                 and int(n.findtext("staff") or 1) == staff
                 and int(n.findtext("pitch/octave")) * 7 + STEPS.index(n.findtext("pitch/step")) == want]
        if len(notes) != len(hs):
            continue
        for n, (_, d, hd, y) in zip(notes, sorted(hs, key=lambda h: h[0])):
            if abs(d) != 1:
                continue
            new = want - d
            n.find("pitch/step").text, n.find("pitch/octave").text = STEPS[new % 7], str(new // 7)
            _set_alter(n, _key_alter(fifths or 0, STEPS[new % 7]), False)   # (its accidental: see _fix_accidentals)
            hd.pitch += d
            if MOVE_HEAD:   # (left where it was, _drop_chord_notes found no head printed there)
                hd.box = (hd.box[0], round(y - hd.box[3] / 2), *hd.box[2:])
            changed.add((pi, mi))
    return changed


def _detector_place(found, g, top: float, bottom: float, il: float):
    """A detected head's staff position (0 = middle line, + downward) by the staff lines where
    it stands and the ledger lines beside it; None where they cannot be measured."""
    import rebar
    ltop, lsp, measured = rebar._local_staff(found, (g[0] + g[2]) / 2, top, bottom, il)
    if not measured:
        return None
    pos = round(((g[1] + g[3]) / 2 - ltop) / (lsp / 2)) - 4
    if abs(pos) >= 6:
        lp = rebar._ledger_pos(found, g, ltop, lsp, il, pos > 0)
        if lp is None or abs(lp - pos) > 1:
            return None
        pos = lp
    return pos


def unread_heads(score: ET.Element, book: Book, add: bool = True) -> set[tuple[int, int]]:
    """(part, measure) where the detector is sure of a head (full size) on which the reader has
    none: a note dropped. A head on the stem of a chord the reader has, of the chord's kind
    (black, half, whole), is put in that chord. The bars where heads stay unread are returned
    (in doubt: re-read, flagged). Pages the detector read only."""
    found_all = getattr(book, "_found", None) or {}
    pdf = (getattr(book.text, "music", None) or {}) if book.text else {}
    if not found_all and not pdf:
        return set()
    import rebar
    parts = score.findall("part")
    out = set()
    for system in book.systems:
        found = found_all.get(system.sheet - 1)
        exact = bool(pdf.get(system.sheet - 1))
        if exact:
            # (a born-digital page: its heads are the PDF's own, each where it is printed)
            mine = [g for g in pdf[system.sheet - 1] if _on_system(book, system, g)]
            signs_ = [(*g[:5], 1.0) for g in mine]
            accs = [g for g in mine if g[4] in ALTERS]
        elif found is not None:
            signs_, accs = found.signs, None
        else:
            continue
        il = system.interline
        theirs = [hd for hd in book.heads if hd.sheet == system.sheet]
        for g in signs_:
            if not (0xE0A2 <= g[4] <= 0xE0A4) or g[5] < SURE:
                continue
            x, y = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
            k = _staff_of(system, y, 6)
            if k is None or k >= len(system.staff_parts):
                continue
            top, bottom = system.staves[k]
            sp = (bottom - top) / 4 if exact else il    # (a staff printed small: its own spacing)
            if g[3] - g[1] < 0.7 * sp:
                continue    # (a cue or grace note's small head)
            if any(abs(x - (hd.box[0] + hd.box[2] / 2)) < 0.6 * sp and abs(y - (hd.box[1] + hd.box[3] / 2)) < 0.75 * sp
                   for hd in theirs):
                continue
            st = next((st for st in system.stacks if st.left <= x < st.right), None)
            if st is None:
                continue
            pi, staff = system.staff_parts[k]
            if pi >= len(parts) or st.measure >= len(parts[pi].findall("measure")):
                continue
            pos = round((y - top) / (sp / 2)) - 4 if exact else None
            alter = None
            if exact:
                near = [a for a in accs if abs(_pitch_y(a, sp) - y) < 0.4 * sp and -0.3 * sp <= g[0] - a[2] <= 4 * sp]
                alter = ALTERS[max(near, key=lambda a: a[2])[4]] if near else None
            if not add or not _add_to_chord(parts[pi], pi, staff, st.measure, g, x, system, k, found, theirs, sp, pos, alter):
                out.add((pi, st.measure))
    return out


def _add_to_chord(part, pi, staff, mi, g, x, system, k, found, theirs, il, pos=None, alter=None) -> bool:
    """Put a detected head in the chord of the reader's head on its stem (same column, same
    staff, the chord's kind of head); False where there is none or it cannot be placed.
    `pos`: its staff position where it is known exactly (a PDF's own head); `alter`: its own
    accidental's, printed beside it."""
    import rebar
    top, bottom = system.staves[k]
    if pos is None:
        pos = _detector_place(found, g, top, bottom, il) if found is not None else None
    if pos is None:
        return False
    mates = [hd for hd in theirs if (hd.part, hd.staff) == (pi, staff) and hd.measure == mi
             and abs(x - (hd.box[0] + hd.box[2] / 2)) < 0.6 * il and hd.pitch != pos]
    if not mates:
        return False
    m = part.findall("measure")[mi]
    clefs, fifths, _ = rebar._clefs_keys(part, mi)
    middle = _middle(clefs[staff]) if clefs.get(staff) else None
    if middle is None:
        return False
    mate = mates[0]
    want = middle - mate.pitch
    same = sorted((hd for hd in theirs if (hd.part, hd.staff, hd.measure, hd.pitch) == (pi, staff, mi, mate.pitch)),
                  key=lambda hd: hd.box[0])
    notes = [n for n in m.iter("note") if n.find("pitch") is not None and n.find("grace") is None
             and int(n.findtext("staff") or 1) == staff
             and int(n.findtext("pitch/octave")) * 7 + STEPS.index(n.findtext("pitch/step")) == want]
    if len(notes) != len(same):
        return False
    note = notes[same.index(mate)]
    kind = {"whole": 0xE0A2, "half": 0xE0A3}.get(note.findtext("type"), 0xE0A4)
    if kind != g[4]:
        return False
    chord = [note]   # (the chord's notes follow its first: put the new one after the last)
    kids = list(m)
    i = kids.index(note)
    while i > 0 and kids[i].find("chord") is not None:
        i -= 1
    j = i + 1
    while j < len(kids) and kids[j].tag == "note" and kids[j].find("chord") is not None:
        j += 1
    new = copy.deepcopy(note)
    for tag in ("lyric", "notations", "accidental", "beam", "tie"):
        for el in new.findall(tag):
            new.remove(el)
    if new.find("chord") is None:
        new.insert(0, ET.Element("chord"))
    d = middle - pos
    new.find("pitch/step").text, new.find("pitch/octave").text = STEPS[d % 7], str(d // 7)
    if alter is None:
        # (no accidental of its own: one on its line or space earlier in the bar holds, else the key)
        same_place = [n for n in m.iter("note") if n.find("pitch") is not None and int(n.findtext("staff") or 1) == staff
                      and n.findtext("pitch/step") == STEPS[d % 7] and n.findtext("pitch/octave") == str(d // 7)]
        alter = (int(float(same_place[0].findtext("pitch/alter") or 0)) if same_place
                 else _key_alter(fifths or 0, STEPS[d % 7]))
    _set_alter(new, alter, False)
    m.insert(j, new)
    from omr import Head
    book_head = Head(system.sheet, mi, pi, staff, pos, g[5], (int(g[0]), int(g[1]), int(g[2] - g[0]), int(g[3] - g[1])))
    theirs.append(book_head)
    _ADDED.append(book_head)
    return True


_ADDED: list = []


def unprinted_pitches(score: ET.Element, book: Book) -> set[tuple[int, int]]:
    """(part, measure) on a born-digital page whose notes differ from its printed heads: the PDF
    draws every head exactly, and its place on the staff under the clef gives its letter and
    octave for certain; a bar lacking a printed one, or holding one at a place no head is
    printed, is wrong whatever else holds (two voices sharing a head: one head, two notes)."""
    pdf_pages = set((getattr(book.text, "music", None) or {}) if book.text else {})
    if not pdf_pages:
        return set()
    _printed_notes(book, _music(book))
    printed = book._every_printed
    pages_of = {}
    for system in book.systems:
        for st in system.stacks:
            pages_of.setdefault(st.measure, set()).add(system.sheet - 1)
    out = set()
    for pi, part in enumerate(score.findall("part")):
        shift: dict[str, int] = {}   # staff -> steps an octave line (8va, 8vb) moves its notes from print
        for mi, m in enumerate(part.findall("measure")):
            # (the part's staves together: a note beamed across from the other staff sounds the
            # same; each where it is printed, under any octave line; grace notes apart, as the
            # small heads are: a cue note the reader leaves out is not a note dropped)
            got = Counter()
            for el in m:
                o = el.find(".//octave-shift") if el.tag == "direction" else None
                if o is not None:
                    size = int(o.get("size") or 8)
                    steps = 7 if size == 8 else 14 if size == 15 else 0
                    shift[el.findtext("staff") or "1"] = {"down": steps, "up": -steps}.get(o.get("type"), 0)
                elif el.tag == "note" and el.find("pitch") is not None and el.find("grace") is None:
                    d = int(el.findtext("pitch/octave")) * 7 + STEPS.index(el.findtext("pitch/step"))
                    got[d - shift.get(el.findtext("staff") or "1", 0)] += 1
            if not pages_of.get(mi) or not pages_of[mi] <= pdf_pages:
                continue
            want = printed.get((pi, mi), Counter())
            if any(got[d] < c for d, c in want.items()) or any(d not in want for d in got):
                out.add((pi, mi))
    return out


def unread_accidentals(score: ET.Element, book: Book) -> set[tuple[int, int]]:
    """(part, measure) where the page prints more accidentals (sharps, flats, naturals the
    detector is sure of, key signatures aside) than the reading has: a note there is missing
    or misplaced, so its accidental found no note (photos: 12 of 42 wrong bars, 3 of 78 right)."""
    music = _music(book)
    out = set()
    parts = score.findall("part")
    for system in book.systems:
        glyphs = music.get(system.sheet - 1) if music else None
        if not glyphs:
            continue
        il = system.interline
        for k, (top, bottom) in enumerate(system.staves):
            pi, staff = system.staff_parts[k]
            if pi >= len(parts):
                continue
            ms = parts[pi].findall("measure")
            accs = [g for g in glyphs if g[4] in ALTERS and _staff_of(system, _pitch_y(g, il), 6) == k]
            clef_end = max([g[2] for g in glyphs if g[4] in CLEFS and _staff_of(system, (g[1] + g[3]) / 2, 1) == k
                            and g[0] < system.stacks[0].right], default=system.stacks[0].left)
            run, last = [], clef_end   # (the key signature after the clef)
            for g in sorted((g for g in accs if g[0] >= clef_end - 0.3 * il), key=lambda g: g[0]):
                if g[0] - last < 1.5 * il and len(run) < 7:
                    run.append(g)
                    last = g[2]
            for st in system.stacks:
                if st.measure >= len(ms):
                    continue
                seen = sum(1 for g in accs if g not in run and st.left <= (g[0] + g[2]) / 2 < st.right)
                read = sum(1 for n in ms[st.measure].iter("note") if n.find("accidental") is not None
                           and int(n.findtext("staff") or 1) == staff)   # (grace notes' too)
                if seen > read:
                    out.add((pi, st.measure))
    return out


def made_up_marks(score: ET.Element, book: Book) -> set[tuple[int, int]]:
    """(part, measure) where the reading has more staccato dots than the detector sees on
    the page there: a speck, or the ink of another sign (a triplet's 3, a ledger line, a
    head) the reader took for a dot. Where it did, it often misread what was there: the
    bar is in doubt. (Pages the detector read only.)"""
    found = getattr(book, "_found", {})
    out = set()
    parts = score.findall("part")
    for system in book.systems:
        f = found.get(system.sheet - 1)
        if f is None:
            continue
        il = system.interline
        dots = [g for g in f.signs if g[4] == STACCATO and g[5] >= 0.3]
        for st in system.stacks:
            for pi, part in enumerate(parts):
                ms = part.findall("measure")
                ks = [k for k, (p_, _) in enumerate(system.staff_parts) if p_ == pi]
                if st.measure >= len(ms) or not ks:
                    continue
                read = sum(1 for n in ms[st.measure].iter("note") for _ in n.iter("staccato"))
                if not read:
                    continue
                top, bottom = system.staves[ks[0]][0] - 4 * il, system.staves[ks[-1]][1] + 4 * il
                seen = sum(1 for g in dots if st.left <= (g[0] + g[2]) / 2 < st.right and top <= (g[1] + g[3]) / 2 <= bottom)
                if read > seen:
                    out.add((pi, st.measure))
    return out


def _merged_keys(printed: list, read: list) -> list:
    """Key events (measure, time, fifths): the printed ones, and where the print's key is not
    known (None), the reading's keys there."""
    out = []
    for k, (m, t, f) in enumerate(printed):
        if f is not None:
            out.append((m, t, f))
            continue
        end = printed[k + 1][:2] if k + 1 < len(printed) else (float("inf"), 0)
        held = _at(read, m, t)
        out.append((m, t, held if held is not None else 0))
        out += [(rm, rt, rf) for rm, rt, rf in read if (m, t) < (rm, rt) < end]
    return out


def _repitch(notes: list, shifts: dict[int, int], rekey: set[int], keyed: list):
    """Move notes (measure, time, note) by their diatonic shift, and spell again the
    alteration of each note moved or under a key put right: its own accidental, one earlier
    in the bar on that line or space, a tie, else the key."""
    held: dict[tuple, int] = {}    # (staff, step, octave) -> alter, carried by a tie
    by_measure: dict[int, list] = {}
    for m, t, el in notes:
        by_measure.setdefault(m, []).append((t, el))
    for m in sorted(by_measure):
        local: dict[tuple, int] = {}
        for t, el in sorted(by_measure[m], key=lambda e: e[0]):
            staff = int(el.findtext("staff") or 1)
            pitch = el.find("pitch")
            step, octave = pitch.findtext("step"), int(pitch.findtext("octave") or 4)
            if id(el) in shifts:
                n = octave * 7 + STEPS.index(step) + shifts[id(el)]
                step, octave = STEPS[n % 7], n // 7
                pitch.find("step").text, pitch.find("octave").text = step, str(octave)
            if id(el) not in shifts and id(el) not in rekey:
                alter = int(float(pitch.findtext("alter") or 0))
                if el.find("accidental") is not None:
                    local[(staff, step, octave)] = alter
                held[(staff, step, octave)] = alter
                continue
            if el.find("accidental") is not None:
                alter = int(float(pitch.findtext("alter") or 0))
                local[(staff, step, octave)] = alter
            elif (staff, step, octave) in local:
                alter = local[(staff, step, octave)]
            elif any(tie.get("type") == "stop" for tie in el.findall("tie")) and (staff, step, octave) in held:
                alter = held[(staff, step, octave)]
            else:
                alter = _key_alter(_at(keyed, m, t) or 0, step)
            a = pitch.find("alter")
            if alter:
                if a is None:
                    a = ET.Element("alter")
                    pitch.insert(1, a)
                a.text = str(alter)
            elif a is not None:
                pitch.remove(a)
            held[(staff, step, octave)] = alter


def _attributes_at_start(m: ET.Element) -> ET.Element:
    """The measure's <attributes> at its start, made if it has none."""
    for i, el in enumerate(m):
        if el.tag == "attributes":
            return el
        if el.tag in ("note", "backup", "forward"):
            a = ET.Element("attributes")
            m.insert(i, a)
            return a
    a = ET.Element("attributes")
    m.append(a)
    return a


def _put(attrs: ET.Element, child: ET.Element):
    """Into an <attributes>, in MusicXML's order (divisions, key, time, staves, ..., clef)."""
    order = ["footnote", "level", "divisions", "key", "time", "staves", "part-symbol",
             "instruments", "clef", "staff-details", "transpose", "directive", "measure-style"]
    rank = order.index(child.tag)
    pos = len(attrs)
    for i, el in enumerate(attrs):
        if el.tag in order and order.index(el.tag) > rank:
            pos = i
            break
    attrs.insert(pos, child)


def _clef_el(clef: tuple, staff: int) -> ET.Element:
    c = ET.Element("clef", number=str(staff))
    ET.SubElement(c, "sign").text = clef[0]
    ET.SubElement(c, "line").text = str(clef[1])
    if clef[2]:
        ET.SubElement(c, "clef-octave-change").text = str(clef[2])
    return c


def _rewrite_clefs(part: ET.Element, measures: list, staff: int, events: list, walk: list):
    """The staff's clefs as printed: the first, then each change."""
    single = len({int(n.findtext("staff") or 1) for n in part.iter("note")}) <= 1
    for m in measures:
        for a in m.findall("attributes"):
            for c in a.findall("clef"):
                if int(c.get("number", "1")) == staff:
                    a.remove(c)
    times = {id(el): (mi, t) for mi, t, el in walk}
    prev = None
    for mi, t, clef in events:
        if clef == prev or mi >= len(measures):
            prev = clef
            continue
        prev = clef
        m = measures[mi]
        c = _clef_el(clef, staff)
        if single:
            del c.attrib["number"]
        if t == 0:
            _put(_attributes_at_start(m), c)
            continue
        # mid-bar: before the first note of the staff from then on
        for i, el in enumerate(list(m)):
            if (el.tag == "note" and el.find("chord") is None and int(el.findtext("staff") or 1) == staff
                    and id(el) in times and times[id(el)][1] >= t):
                a = ET.Element("attributes")
                a.append(c)
                m.insert(i, a)
                break
        else:
            a = ET.Element("attributes")
            a.append(c)
            m.append(a)
    for m in measures:
        for a in m.findall("attributes"):
            if len(a) == 0:
                m.remove(a)


def _fix_times(part: ET.Element, events: list):
    """A time signature printed where the reading has another (or none): put in."""
    measures = part.findall("measure")
    read = []
    for i, m in enumerate(measures):
        for t in m.iter("time"):
            b, k = t.findtext("beats"), t.findtext("beat-type")
            if b and k and b.isdigit() and k.isdigit():
                read.append((i, Fraction(0), (int(b), int(k))))
    for mi, ts in events:
        if mi >= len(measures) or _at(read, mi, Fraction(0)) == ts:
            continue
        m = measures[mi]
        for a in m.findall("attributes"):
            for t in a.findall("time"):
                a.remove(t)
        t = ET.Element("time")
        ET.SubElement(t, "beats").text = str(ts[0])
        ET.SubElement(t, "beat-type").text = str(ts[1])
        _put(_attributes_at_start(m), t)
        read = sorted([e for e in read if e[0] != mi] + [(mi, Fraction(0), ts)], key=lambda e: (e[0], e[1]))


def _rewrite_keys(measures: list, events: list):
    for m in measures:
        for a in m.findall("attributes"):
            for k in a.findall("key"):
                a.remove(k)
    prev = None
    for mi, _, fifths in events:
        if fifths == prev or mi >= len(measures):
            continue
        prev = fifths
        k = ET.Element("key")
        ET.SubElement(k, "fifths").text = str(fifths)
        _put(_attributes_at_start(measures[mi]), k)
    for m in measures:
        for a in m.findall("attributes"):
            if len(a) == 0:
                m.remove(a)
