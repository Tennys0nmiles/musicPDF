"""Repair Audiveris MusicXML before engraving.

- chord symbols: replace Audiveris' few <harmony> with the ones read by chords.py
- lyrics: see lyrics.py (extenders, junk, misread words)
- notes: an accidental touching its note is sometimes read as a second notehead
- rhythm: quadruplets in compound meter whose "4" Audiveris ignores, false triplets
  (a "3" from nearby text), lost or extra augmentation dots, whole-bar rests
- octave lines (8va): see octaves.py
- dynamics that are really misread text (lyric letters, chord names) are dropped
- flag measures whose voices still don't add up, or whose notes Audiveris was
  unsure of (colored red, reported back)
"""
import copy
import os, sys, difflib, itertools, re, unicodedata, zipfile
import xml.etree.ElementTree as ET
from fractions import Fraction

import numpy as np
from scipy import ndimage

import clean, keynames, lyrics, octaves, signs
from chords import Chord, CHORD_RE
from omr import Book, Head

FLAG_COLOR = "#E0201B"
SCALE = 4  # durations are multiplied so quadruplet eighths stay integral
LOW_GRADE = 0.35  # Audiveris' own confidence in a notehead below which it is likely wrong


def load_xml(mxl) -> ET.ElementTree:
    z = zipfile.ZipFile(mxl)
    root = ET.fromstring(z.read("META-INF/container.xml"))
    name = root.find(".//{*}rootfile").get("full-path")
    return ET.ElementTree(ET.fromstring(z.read(name)))


def fix(book: Book, chords: list[Chord]) -> tuple[ET.ElementTree, list[int]]:
    """Return the repaired score and the (1-based) numbers of measures still flagged."""
    if getattr(book, "own", False) and os.environ.get("OWN_FIXUP", "1") != "0":
        return fix_own(book, chords)
    tree = load_xml(book.mxl)
    score = tree.getroot()
    _scale_durations(score)
    _zero_divisions(score)
    _infer_meter(score)
    _mark_short_bars(score)
    guessed = signs.fix_clefless(score, book)   # (while bars are numbered as the reader's)
    clefless = set(guessed)
    doubtful = signs.fix(score, book)
    _detected_meter(score, book)   # (after signs.fix: the detector has run)
    _drop_courtesy_slivers(score)
    _fix_text(score)
    _use_pdf_text(score, book)
    _fix_credits(score)
    _fix_part_names(score)
    _drop_footer_lyrics(score, book)
    lyrics.fix(score, book)
    _drop_text_dynamics(score)
    _drop_symbols_in_text(score, book)
    _reread_directions(score, book)
    _drop_symbols_in_text(score, book)     # again: a re-read text may have grown over one
    _add_tempo(score, book)
    _repeat_counts(score)
    _slurs_to_ties(score)
    if os.environ.get("MUSICPDF_PDF_TIES", "1") != "0":
        import pdfshapes
        pdfshapes.fix_ties(score, book)   # (born-digital: ties and slurs as the PDF draws them)
    if os.environ.get("MUSICPDF_PDF_BEAMS", "1") != "0":
        import pdfshapes
        pdfshapes.fix_beams(score, book)   # (born-digital: note lengths as the PDF's beams give them)
    used = _fix_glued_accidentals(score, book)
    if not getattr(book, "own", False):   # (our own reader sets the notes under an octave line as it reads)
        octaves.apply(score, book, octaves.find(book),
                      lambda system, k: system.staff_parts[k] if k < len(system.staff_parts) else None)
    _key_labels(score, book)
    _text_to_played_part(score)
    pickup = os.environ.get("MUSICPDF_PICKUP", "1") != "0" and _agreed_pickup(score)
    for part in score.findall("part"):
        if _thirds_wanted(part):
            _scale_divisions(part, 3)
        state = {"div": 1, "time": Fraction(3, 4)}
        for i, m in enumerate(part.findall("measure")):
            _double_heads(m)
            expected = _measure_len(m, state)
            if i == 0 and pickup:
                continue   # (short as printed: no dots to fill it out)
            if "meter" not in state:
                # No time signature (scale and exercise sheets): bars have no set length
                # to repair towards, and a lone "3" there is a fingering, not a triplet.
                _drop_tuplets(m)
                continue
            _split_staves(m, expected)
            _repair_tuplets(m, expected, state.get("meter", (3, 4)))
            figures = _unmarked_sextuplets(m, state.get("meter", (3, 4)))
            if figures:
                _sextuplet_bar(m, figures, expected, state.get("meter", (3, 4)))
            _implied_triplets(m, expected, state.get("meter", (3, 4)))
            _beat_triplets(m, expected, state.get("meter", (3, 4)), state["div"])
            _stretched_lines(m, expected, state.get("meter", (3, 4)), state["div"])
            _chain_voices(m, expected)
            _repair_rhythm(m, expected, state.get("meter", (3, 4)))
    import rhythm   # (here: it builds on this module's helpers)
    guessed_rhythm = rhythm.solve(score)
    import columns   # the bars still in doubt, timed from where their notes stand
    retimed = columns.solve(score)
    if os.environ.get("MUSICPDF_KEY_VOTE", "1") != "0":
        _vote_keys(score)
    import rebar     # ... or read again from what the trained detector sees
    mode = os.environ.get("MUSICPDF_REBAR", "all")   # (0: off; doubt: only bars in doubt; all: every bar it can read)
    marks = signs.made_up_marks(score, book)   # (dots the print lacks: the reader misread there)
    accidentals = signs.unread_accidentals(score, book)   # (accidentals printed that found no note)
    unread = accidentals | getattr(book, "unread_heads", set())   # (and heads printed that found no note)
    unprinted = signs.unprinted_pitches(score, book)   # (born-digital: notes other than the printed heads)
    made_up = unread | unprinted | marks
    reread, agreed = set(), set()
    if mode != "0":
        doubt = guessed_rhythm | retimed | doubtful | _unfilled(score) | made_up
        plain = set()
        if mode == "all":   # (every bar it can read; those not in doubt only as printed)
            every = {(pi, i) for pi, part in enumerate(score.findall("part")) for i in range(len(part.findall("measure")))}
            doubt, plain = every, every - doubt
        try:
            reread, agreed = rebar.solve(score, book, doubt, made_up, plain)
            guessed |= getattr(book, "partly", set())   # (one hand read again, the other not: flagged)
        except Exception as e:   # (a fault in re-reading costs the re-reading, not the score)
            if os.environ.get("MUSICPDF_STRICT") == "1":
                raise
            print(f"musicPDF: re-reading doubtful bars stopped: {e!r}", file=sys.stderr)
    _shared_ties(score)
    _set_harmony(score, chords)
    shaky = _unsure_measures(book, used)
    unsure = shaky | retimed | unprinted
    packed = set()
    for pi, part in enumerate(score.findall("part")):
        for i, m in enumerate(part.findall("measure")):
            if _pack_voices(m):
                packed.add((pi, i))
    unsure |= packed
    dropped, untimed = _dropped_heads(score, book, used), _untimed(score)
    stale = unread | guessed_rhythm | dropped | untimed
    split = _split_parts(score)
    unsure |= guessed | split | doubtful
    missed = _missed_staves(book)
    unsure |= {(pi, i) for i in missed for pi in range(len(score.findall("part")))}
    if os.environ.get("MUSICPDF_FLAG_EMPTY", "0") == "1":
        # (a staff with neither note nor rest. Not flagged: of the 24 bars in 7118 that only
        # this marked, none was wrong)
        unsure |= _empty_staves(score)
    if os.environ.get("MUSICPDF_SETTLED", "1") != "0":
        # What was in doubt about the reader's notes (heads and accidentals it left out, notes
        # it could not time, a rhythm guessed) is settled in a bar read again: it is the
        # re-reader's now, every head the detector is sure of in it. On a page that reads
        # well, that is: heads unread were a wrong bar 5 times in 46 there, 54 in 114 on old
        # prints, where the detector misses as much as the reader.
        bars = max((len(p.findall("measure")) for p in score.findall("part")), default=0)
        if len({i for _, i in (stale | unsure) - reread}) < bars / 3:
            stale -= reread
        # (read from a born-digital page's own signs, every head printed is in it: the reader's
        # heads left out or untimed say nothing of it. 11 bars flagged so, none wrong)
        stale -= getattr(book, "exact_read", set())
    unsure |= stale
    # A bar read again differently, or with a sign the print lacks (the reader took the ink
    # of what it misread for a dot), is checked by eye. (Two readings agreeing do not clear
    # a doubt: both take the page's layout from the reader, and share its mistakes there.)
    # (Not flagged, on 81 iPhone photos and the real photos and scans: bars read again
    # differently, right 33% of the time, and marks the print lacks, 15%; together 204 of
    # 501 flags, of which dropping them lost 7 caught wrong bars. They still mark bars to
    # read again.)
    if os.environ.get("MUSICPDF_FLAG_WEAK", "0") == "1":
        unsure |= reread | made_up
    # On a bar the re-reader read, a reason right less than a third of the time there flags
    # it only with a second one agreeing (the owner's call, 2026-12-18). On 13 sets, flags
    # 1306 -> 992, on a wrong bar 41% -> 51% of the time, wrong bars caught 531 -> 503.
    # Over a third, they stand alone: the bar's length, heads unread, the reader unsure,
    # voices packed, parts split, one hand read again. MUSICPDF_WEAK_ALONE=1: as before.
    quiet, weakness = set(), {}
    if os.environ.get("MUSICPDF_WEAK_ALONE", "0") != "1":
        def at(bars):
            return {x[1] if isinstance(x, tuple) else x for x in bars or ()}
        # (Notes the reader left untimed, and a rhythm guessed for them, tell one thing: one
        # reason, not two. On bars read again the same, the two together were 36 flags, none
        # on a wrong bar. A bar then re-timed from where its notes stand is one the guess did
        # not settle: a reason of its own (taking it in too lost 4 wrong bars' flags).
        # MUSICPDF_FLAG_TIMING_ONCE)
        timing = (guessed_rhythm, untimed)
        if os.environ.get("MUSICPDF_FLAG_TIMING_ONCE", "1") != "0":
            timing = (at(guessed_rhythm) | at(untimed),)
        weak = [at(b) for b in (clefless, doubtful, retimed, *timing, marks, accidentals, unprinted, dropped, missed)]
        strong = at(shaky) | at(packed) | at(getattr(book, "unread_heads", set())) | at(split) \
            | at(getattr(book, "partly", set()))
        weakness = {i: sum(i in b for b in weak) for i in at(reread | agreed)}
        quiet = {i for i in at(reread | agreed) - strong if weakness[i] < 2}
    # On a bar read again, staves ending short of the bar's end (no voice running past it) is a
    # weak reason too: a rest unread, a staff with no rests printed around its notes, a last
    # note short; the notes start where they should. On bars read again the same, 86 flags
    # so, 10% on a wrong bar; a voice too long, 57%. MUSICPDF_FLAG_SHORT_WEAK
    short_weak = bool(quiet) and os.environ.get("MUSICPDF_FLAG_SHORT_WEAK", "1") != "0"
    flagged = set()
    for pi, part in enumerate(score.findall("part")):
        state = {"div": 1, "time": Fraction(3, 4)}
        measures = part.findall("measure")
        usual = None if any(m.find("attributes/time") is not None for m in measures) else _usual_length(measures)
        for i, m in enumerate(measures):
            expected = _measure_len(m, state)
            if "meter" not in state:
                # No time signature read: bars are checked against the length most of them
                # have (the first and last may be short).
                expected = int(usual * state["div"]) if usual and 0 < i < len(measures) - 1 else None
            doubted = (pi, i) in unsure and i not in quiet
            if short_weak and i in quiet and expected is not None and _short_only(m, expected):
                # (one weak reason: flagged only with another)
                if _flag(m, None, doubted or weakness.get(i, 0) >= 1):
                    flagged.add(i + 1)
                continue
            if _flag(m, expected, doubted):
                flagged.add(i + 1)
    flagged = drop_marked(score, flagged, book)
    for n in score.iter("note"):
        n.attrib.pop(signs.PRINTED_DOT, None)
    for m in score.iter("measure"):
        m.attrib.pop(SHORT, None)
    _even_bars(score)
    if os.environ.get("MUSICPDF_FULL_FIRST", "1") != "0":
        _full_first_bar(score)
    if os.environ.get("MUSICPDF_MULTI_RESTS", "1") != "0":
        for m, n in sorted(_multi_rests(score, book), reverse=True):
            flagged = {f + n if f > m + 1 else f for f in flagged}
    if os.environ.get("MUSICPDF_JOIN_PARTS", "1") != "0":
        _join_split_parts(score)
    return tree, sorted(flagged)


def fix_own(book: Book, chords: list[Chord]) -> tuple[ET.ElementTree, list[int]]:
    """fix() for our own reader's score (reader/page.py, book.own). It reads notes, rhythm,
    clefs, ties, octave lines, repeats, bars of rest, words, dynamics and lyrics itself, from
    the same detector fix()'s repairs look at, so those repairs, made for Audiveris's readings,
    are not made here: on ours they put few bars right and some wrong (the signs' corrections,
    the rhythm repairs) that a second reading of every bar then put back; bars of rest were
    written out twice, and the credits' clean-up dropped titles our reader had found.
    On 15 sets (11109 bars, 2026-12-21; fix() as of 6e9375e): our reader alone 854 wrong bars;
    fix() 826, and 124 bars the answer has no place for; this 821 and 14, no set worse.
    Titles right 109 of 181 (fix() 92), words 397 of 893 (386); dynamics and lyrics as fix().
    Flags: 260 of the wrong bars, 89 right bars (fix(): 206 and 195).
    Kept: keys read short of their signs put right and voted by line, chord notes checked
    against the print, bars our reader could not read read again, key labels, tempo marks and
    repeat counts, chord names, voices packed for MuseScore, the flags. OWN_FIXUP=0: fix()."""
    tree = load_xml(book.mxl)
    score = tree.getroot()
    _scale_durations(score)
    _mark_short_bars(score)
    signs.fix_own(score, book)   # (keys put right, chord notes checked, the heads no note took noted)
    accidentals = signs.unread_accidentals(score, book)
    unprinted = signs.unprinted_pitches(score, book)
    if os.environ.get("OWN_REREAD", "1") != "0":
        # Bars our reader left unfilled, or with a staff empty (it could not read them), read
        # again with what the rest of the score now holds: 4 bars put right (15 sets), as
        # many as reading every bar again.
        import rebar
        made_up = accidentals | getattr(book, "unread_heads", set()) | unprinted | signs.made_up_marks(score, book)
        # (the re-reader takes the reader's heads for a second reading's, to tell which staff
        # a head is on: our reader's own heads are no second reading)
        heads, book.heads = getattr(book, "heads", None), []
        try:
            rebar.solve(score, book, _unfilled(score) | _empty_hands(score), made_up)
        except Exception as e:   # (a fault in re-reading costs the re-reading, not the score)
            if os.environ.get("MUSICPDF_STRICT") == "1":
                raise
            print(f"musicPDF: re-reading bars stopped: {e!r}", file=sys.stderr)
        finally:
            book.heads = heads
    _add_tempo(score, book)
    _repeat_counts(score)
    _key_labels(score, book)
    if os.environ.get("MUSICPDF_KEY_VOTE", "1") != "0":
        _vote_keys(score)
    _set_harmony(score, chords)
    # Flagged: a bar with a head the detector is sure of that no note took (72% of such bars
    # wrong), voices packed (97%), or the wrong length (88%); an accidental printed that no note
    # took (28%) and a note on no printed head (45%) only together, and staves only ending
    # short with one of them. (Our reader's own unsure bars: 11%, not flagged.)
    packed = set()
    for pi, part in enumerate(score.findall("part")):
        for i, m in enumerate(part.findall("measure")):
            if _pack_voices(m):
                packed.add((pi, i))

    def at(bars):
        return {x[1] if isinstance(x, tuple) else x for x in bars or ()}
    strong = at(packed) | at(getattr(book, "unread_heads", set()))
    weak = (at(accidentals), at(unprinted))
    flagged = set()
    for pi, part in enumerate(score.findall("part")):
        state = {"div": 1, "time": Fraction(3, 4)}
        measures = part.findall("measure")
        usual = None if any(m.find("attributes/time") is not None for m in measures) else _usual_length(measures)
        for i, m in enumerate(measures):
            expected = _measure_len(m, state)
            if "meter" not in state:
                expected = int(usual * state["div"]) if usual and 0 < i < len(measures) - 1 else None
            weakness = sum(i in w for w in weak)
            doubted = i in strong or weakness >= 2
            if not doubted and expected is not None and _short_only(m, expected):
                if _flag(m, None, weakness >= 1):
                    flagged.add(i + 1)
                continue
            if _flag(m, expected, doubted):
                flagged.add(i + 1)
    flagged = drop_marked(score, flagged, book)
    for m in score.iter("measure"):
        m.attrib.pop(SHORT, None)
    _even_bars(score)
    if os.environ.get("MUSICPDF_FULL_FIRST", "1") != "0":
        _full_first_bar(score)
    if os.environ.get("MUSICPDF_JOIN_PARTS", "1") != "0":
        _join_split_parts(score)
    return tree, sorted(flagged)


def _join_split_parts(score: ET.Element):
    """A line whose staves the reader took for parts of their own (it missed the piano's
    brace there, or the line down the system's left edge joining the voice to the piano)
    given back to the parts the other lines have: its staves, top to bottom, are those
    parts' staves in order, when as many and each in the same clef. The piano is otherwise
    hidden on that line and its bars there lost, played on the new parts' instruments (a
    song's opening bars came out sung by "Voice" parts). Parts left with nothing are
    dropped. Done last: every repair before goes by the reader's parts."""
    parts = score.findall("part")
    if len(parts) < 2:
        return
    staves, shown, clefs = [], [], []
    for part in parts:
        n, cur, vis, cl, now = 1, True, [], [], {}
        for m in part.findall("measure"):
            n = max(n, int(m.findtext("attributes/staves") or 1))
            for sd in m.iter("staff-details"):
                if sd.get("print-object") in ("yes", "no"):
                    cur = sd.get("print-object") == "yes"
            for c in m.findall("attributes/clef"):
                now[int(c.get("number") or 1)] = c.findtext("sign")
            vis.append(cur)
            cl.append(dict(now))
        staves.append(n)
        shown.append(vis)
        clefs.append(cl)
    bars = min(len(v) for v in shown)
    lines: dict[tuple, list[int]] = {}
    for i in range(bars):
        lines.setdefault(tuple(pi for pi in range(len(parts)) if shown[pi][i]), []).append(i)
    usual = max(lines, key=lambda k: len(lines[k]))
    target = [(pi, k) for pi in usual for k in range(1, staves[pi] + 1)]
    joined = set()
    for key, bars_ in lines.items():
        if not key or set(key) & set(usual):
            continue
        # (staves of one each, two or more on the line: one staff alone may be a part taking
        # its turn, a hand per line; and parts never shown with the usual ones)
        source = [(pi, 1) for pi in key]
        if len(source) != len(target) or len(source) < 2 or any(staves[pi] != 1 for pi in key) or \
                any(shown[pi][j] and shown[u][j] for pi in key for u in usual for j in range(bars)):
            continue
        # (each staff in the clef the part's own staff has on the lines around)
        near = [j for j in range(bars) if j not in bars_ and shown[usual[0]][j]]
        def clef_near(pi, k, i):
            j = min(near, key=lambda j: abs(j - i), default=None)
            return clefs[pi][j].get(k) if j is not None else None
        i0 = bars_[0]
        if any(clefs[sp][i0].get(sk) != clef_near(tp, tk, i0) for (sp, sk), (tp, tk) in zip(source, target)):
            continue
        for i in bars_:
            for tp in usual:
                _join_bar(parts, i, tp, [(sp, sk, tk) for (sp, sk), (t, tk) in zip(source, target) if t == tp])
        for pi in key:   # (the source's bars left as rests, hidden: they are played here now)
            for i in bars_:
                m = parts[pi].findall("measure")[i]
                at = most = 0
                for el in [c for c in m if c.tag in ("note", "backup", "forward", "direction", "harmony")]:
                    d = int(el.findtext("duration") or 0) if el.tag != "direction" else 0
                    if el.tag == "backup":
                        at -= d
                    elif el.tag == "forward" or (el.tag == "note" and el.find("chord") is None
                                                 and el.find("grace") is None):
                        at += d
                    most = max(most, at)
                    m.remove(el)
                n = ET.SubElement(m, "note")
                ET.SubElement(n, "rest", measure="yes")
                ET.SubElement(n, "duration").text = str(most or _divisions_at(parts[pi], i) * 4)
                ET.SubElement(n, "voice").text = "1"
                for sd in m.iter("staff-details"):
                    sd.set("print-object", "no")
        joined |= set(key)
    if not joined:
        return
    plist = score.find("part-list")
    for pi in sorted(joined, reverse=True):
        part = parts[pi]
        if any(n.find("rest") is None for n in part.iter("note")):
            continue   # (still sings somewhere: kept)
        score.remove(part)
        for sp in list(plist) if plist is not None else ():
            if sp.tag == "score-part" and sp.get("id") == part.get("id"):
                plist.remove(sp)


def _divisions_at(part: ET.Element, i: int) -> int:
    div = 1
    for m in part.findall("measure")[:i + 1]:
        d = m.findtext("attributes/divisions")
        div = int(d) if d and d.strip().isdigit() and int(d) > 0 else div
    return div


def _join_bar(parts: list, i: int, tp: int, sources: list[tuple[int, int, int]]):
    """Part tp's bar i made of the source parts' bars: (source part, its staff, staff here)."""
    import math
    t = parts[tp]
    tdiv = _divisions_at(t, i)
    want = tdiv
    for sp, _, _ in sources:
        sd = _divisions_at(parts[sp], i)
        want = want * sd // math.gcd(want, sd)
    if want != tdiv:
        _scale_divisions(t, want // tdiv)
        tdiv = want
    tm = t.findall("measure")[i]
    att = tm.find("attributes")
    for sd in tm.iter("staff-details"):
        if sd.get("print-object") == "no":
            sd.set("print-object", "yes")
    for el in [c for c in tm if c.tag in ("note", "backup", "forward", "direction", "harmony", "barline", "figured-bass")]:
        tm.remove(el)
    at, ends, first = 0, [], True
    for sp, sk, tk in sources:
        sm = parts[sp].findall("measure")[i]
        k = tdiv // _divisions_at(parts[sp], i)
        for c in sm.findall("attributes/clef"):
            if int(c.get("number") or 1) == sk:
                if att is None:
                    att = ET.Element("attributes")
                    tm.insert(1 if tm.find("print") is not None else 0, att)
                new = copy.deepcopy(c)
                new.set("number", str(tk))
                att.append(new)
        if not first and at:
            b = ET.SubElement(tm, "backup")
            ET.SubElement(b, "duration").text = str(at)
        at = 0
        for c in sm:
            if c.tag == "barline":
                if first and c.get("location", "right") == "right":
                    ends.append(c)
                continue
            if c.tag not in ("note", "backup", "forward", "direction", "harmony", "figured-bass"):
                continue
            if c.tag in ("note", "direction") and (c.findtext("staff") or "1").strip() != str(sk):
                continue
            new = copy.deepcopy(c)
            for d in new.iter("duration"):
                if d.text and d.text.strip().isdigit():
                    d.text = str(int(d.text) * k)
            for o in new.iter("offset"):
                if o.text and o.text.strip().lstrip("-").isdigit():
                    o.text = str(int(o.text) * k)
            if new.tag in ("note", "direction"):
                st = new.find("staff")
                if st is None:
                    st = ET.Element("staff")
                    later = [j for j, e in enumerate(new) if e.tag in ("beam", "notations", "lyric", "play", "sound")]
                    new.insert(later[0] if later else len(new), st)
                st.text = str(tk)
            if new.tag == "note":
                v = new.find("voice")
                if v is not None and v.text and v.text.strip().isdigit():
                    v.text = str(int(v.text) % 4 or 4) if tk == 1 else str((int(v.text) - 1) % 4 + 1 + 4 * (tk - 1))
                dur = int(new.findtext("duration") or 0)
                if new.find("chord") is None and new.find("grace") is None:
                    at += dur
            elif new.tag == "backup":
                at -= int(new.findtext("duration") or 0)
            elif new.tag == "forward":
                at += int(new.findtext("duration") or 0)
            tm.append(new)
        first = False
    for b in ends:
        tm.append(copy.deepcopy(b))


def _multi_rests(score: ET.Element, book: Book) -> list[tuple[int, int]]:
    """Bars of rest printed as one (an H-bar, its count above the staff), which the reader
    takes for a single bar: written out as that many bars, as
    MusicXML has them (a part waiting out 4 bars played 1). The count is the PDF's own
    digits standing above a staff in a bar with no notes (a time signature's digits stand
    on the staff); or left of every head of a bar the reader ran together with the rest's
    (the bars of rest then go before it). The page's bar columns after are renumbered with
    them, so the review still finds them. Done last: every repair before goes by the
    reader's bar numbers. On a scan or photo the count is the detector's digits. Returns
    (first bar after which the bars counted shift, by how many), by the bar numbers before."""
    music = getattr(book.text, "music", None) if getattr(book, "text", None) else None
    music = music or {}
    # a scan or photo: the detector's signs (photos of parts: 2-4 bars of rest printed as one)
    detected = getattr(book, "_found", {}) if os.environ.get("MUSICPDF_DETECTED_MULTI_RESTS", "1") != "0" else {}
    parts = score.findall("part")
    if not (music or detected) or not parts:
        return []
    found: dict[int, tuple[int, bool]] = {}   # bar -> (count, before the bar's notes)
    for system in book.systems:
        il = system.interline
        glyphs = music.get(system.sheet - 1)
        pictured = glyphs is None
        if pictured:
            f = detected.get(system.sheet - 1)
            glyphs = [g for g in f.signs if g[5] >= signs.SURE] if f is not None else []
        digits = sorted((g for g in glyphs if 0xE080 <= g[4] <= 0xE089), key=lambda g: g[0])
        for k, (top, bottom) in enumerate(system.staves):
            above = [g for g in digits if top - 4 * il < (g[1] + g[3]) / 2 < top - 0.3 * il]
            groups: list[list] = []
            for g in above:   # (a count of two digits, side by side)
                if groups and g[0] - groups[-1][-1][2] < 0.5 * il and abs(g[1] - groups[-1][-1][1]) < 0.3 * il:
                    groups[-1].append(g)
                else:
                    groups.append([g])
            for grp in groups:
                n = int("".join(str(g[4] - 0xE080) for g in grp))
                cx = (grp[0][0] + grp[-1][2]) / 2
                st = next((st for st in system.stacks if st.left <= cx < st.right), None)
                if not 2 <= n <= 999:
                    continue
                if st is None and pictured and system.stacks and cx > system.stacks[-1].right:
                    # a line's last bar an H-bar the reader made no bar of (a photo of a
                    # part): the bars of rest go after the line's last bar
                    if _h_bar(book, system, top, bottom, cx):
                        found[system.stacks[-1].measure] = (n, "after")
                    continue
                if st is None:
                    continue
                notes = any(st.measure < len(part.findall("measure")) and any(
                    x.find("rest") is None for x in part.findall("measure")[st.measure].findall("note"))
                    for part in parts)
                if not notes:
                    found[st.measure] = (n, False)
                    continue
                heads = [g for g in glyphs if 0xE0A0 <= g[4] <= 0xE0FF and st.left <= g[0] < st.right
                         and top - 6 * il < (g[1] + g[3]) / 2 < bottom + 6 * il]
                if heads and min(g[0] for g in heads) > grp[-1][2] + 2 * il:
                    found[st.measure] = (n, True)
    out = []
    state_of = {}
    for m in sorted(found, reverse=True):
        n, before = found[m]
        after = before == "after"
        if after:
            before = False
        for part in parts:
            ms = part.findall("measure")
            if m >= len(ms):
                continue
            shift = n if before or after else n - 1
            for later in ms[m if before else m + 1:]:
                if (later.get("number") or "").isdigit():
                    later.set("number", str(int(later.get("number")) + shift))
            at = list(part).index(ms[m])
            if before:
                rests = [_rest_bar(part, m) for _ in range(n)]
                first = rests[0]
                for el in list(ms[m]):
                    if el.tag in ("attributes", "print"):
                        ms[m].remove(el)
                        first.insert(len([c for c in first if c.tag in ("attributes", "print")]), el)
                num = ms[m].get("number")
                for k, r in enumerate(rests):
                    if num and num.isdigit():
                        r.set("number", str(int(num) - n + k))
                    part.insert(at + k, r)
            elif after:
                num = ms[m].get("number")
                for k in range(n):
                    r = _rest_bar(part, m)
                    if num and num.isdigit():
                        r.set("number", str(int(num) + 1 + k))
                    part.insert(at + 1 + k, r)
            else:
                for k in range(1, n):
                    c = copy.deepcopy(ms[m])
                    for el in list(c):
                        if el.tag in ("attributes", "direction", "print", "barline", "harmony", "sound"):
                            c.remove(el)
                    if (ms[m].get("number") or "").isdigit():
                        c.set("number", str(int(ms[m].get("number")) + k))
                    part.insert(at + k, c)
        shift = n if before or after else n - 1
        for system in book.systems:
            for st in system.stacks:
                if st.measure > m or (before and st.measure == m):
                    st.measure += shift
        out.append((m - 1 if before else m, shift))
    return sorted(out)


def _h_bar(book: Book, system, top: float, bottom: float, cx: float) -> bool:
    """An H-bar (bars of rest printed as one) under a count at cx: a band of ink on the
    staff's middle line about a space tall, at least two spaces wide, nothing above or
    below it in the staff (the detector seldom names one: few prints it learned from had
    them)."""
    if not 0 < system.sheet <= len(book.pages):
        return False
    page = book.pages[system.sheet - 1]
    il = (bottom - top) / 4
    mid = (top + bottom) / 2
    x0, x1 = int(cx - 1.0 * il), int(cx + 1.0 * il)
    def ink(y0, y1):
        y0, y1 = max(int(y0), 0), min(int(y1), page.shape[0])
        if y1 <= y0 or x1 <= x0 or x0 < 0 or x1 > page.shape[1]:
            return 0.0
        return float((page[y0:y1, x0:x1] < 128).mean())
    band = ink(mid - 0.3 * il, mid + 0.3 * il)
    clear = max(ink(top + 0.25 * il, top + 0.75 * il), ink(bottom - 0.75 * il, bottom - 0.25 * il))
    return band > 0.8 and clear < 0.25


def _rest_bar(part: ET.Element, m: int) -> ET.Element:
    """A bar of rest for each of a part's staves, as long as its bar m."""
    state = {"div": 1, "time": Fraction(4, 4)}
    staves = 1
    for i, meas in enumerate(part.findall("measure")):
        length = _measure_len(meas, state)
        staves = max(staves, int(meas.findtext("attributes/staves") or staves))
        if i == m:
            break
    bar = ET.Element("measure")
    for k in range(1, staves + 1):
        if k > 1:
            ET.SubElement(ET.SubElement(bar, "backup"), "duration").text = str(length)
        note = ET.SubElement(bar, "note")
        ET.SubElement(note, "rest", {"measure": "yes"})
        ET.SubElement(note, "duration").text = str(length)
        ET.SubElement(note, "voice").text = str(1 if k == 1 else 5)
        if staves > 1:
            ET.SubElement(note, "staff").text = str(k)
    return bar

def _vote_keys(score: ET.Element) -> None:
    """A line whose key signature was read with some of its sharps or flats missing (or none):
    on an old print the signs fade, and one line of a page in four sharps came out in one.
    Where the lines before and after it are in the part's usual key, and its own key is that
    key short of signs, it is in that key, and its notes are spelled again under it. A real
    change of key holds on the lines after it, and is rarely to the same kind of key with
    fewer signs for one line only."""
    for part in score.findall("part"):
        ms = part.findall("measure")
        keys, cur, starts, changes = [], 0, [0], set()
        for i, m in enumerate(ms):
            f = m.find("attributes/key/fifths")
            if f is not None and (f.text or "").lstrip("-").isdigit():
                cur = int(f.text)
                changes.add(i)
            keys.append(cur)
            pr = m.find("print")
            if i and pr is not None and (pr.get("new-system") == "yes" or pr.get("new-page") == "yes"):
                starts.append(i)
        if len(starts) < 3:
            continue
        usual = max(set(keys), key=keys.count)
        if usual == 0 or keys.count(usual) < 0.5 * len(keys):
            continue
        spans = list(zip(starts, starts[1:] + [len(ms)]))
        line_key = [keys[a] for a, _ in spans]
        fixed = []
        for j, (a, b) in enumerate(spans):
            k = line_key[j]
            short = k != usual and (k == 0 or (k > 0) == (usual > 0)) and abs(k) < abs(usual)
            if not short or any(i in changes for i in range(a + 1, b)):
                continue
            before = line_key[j - 1] == usual if j > 0 else line_key[1] == usual and line_key[2] == usual
            after = line_key[j + 1] == usual if j + 1 < len(spans) else False
            if before and after:
                fixed.append((a, b))
        for a, b in fixed:
            f = ms[a].find("attributes/key/fifths")
            if f is None:
                at = signs._attributes_at_start(ms[a])
                k_el = ET.Element("key")
                f = ET.SubElement(k_el, "fifths")
                at.insert(max((n + 1 for n, c in enumerate(at) if c.tag in ("footnote", "level", "divisions")), default=0), k_el)
            f.text = str(usual)
        if not fixed:
            continue
        keyed = []
        for i, m in enumerate(ms):
            f = m.find("attributes/key/fifths")
            if f is not None and (f.text or "").lstrip("-").isdigit():
                keyed.append((i, Fraction(0), int(f.text)))
        notes, rekey = [], set()
        for a, b in fixed:
            for i in range(a, b):
                for _, t, el in signs._walk_measure(ms[i], 1):
                    if el.find("pitch") is not None and el.find("grace") is None:
                        notes.append((i, t, el))
                        rekey.add(id(el))
        signs._repitch(notes, {}, rekey, keyed)


def _empty_hands(score: ET.Element) -> set[tuple[int, int]]:
    """(part, measure) pairs where a staff holds no note or rest at all (the reader could not
    read it) while another staff of the bar does."""
    out = set()
    for pi, part in enumerate(score.findall("part")):
        staves = int(part.findtext("measure/attributes/staves") or 1)
        for i, m in enumerate(part.findall("measure")):
            held = {n.findtext("staff") or "1" for n in m.findall("note")}
            if held and len(held) < staves or not held:
                out.add((pi, i))
    return out


def _unfilled(score: ET.Element) -> set[tuple[int, int]]:
    """(part, measure) pairs where some voice does not fill the bar."""
    out = set()
    for pi, part in enumerate(score.findall("part")):
        state = {"div": 1, "time": Fraction(3, 4)}
        for i, m in enumerate(part.findall("measure")):
            expected = _measure_len(m, state)
            if "meter" in state and any(_voice_end(notes) != expected for notes in _voices(m).values()):
                out.add((pi, i))
    return out


def _slurs_to_ties(score: ET.Element):
    """The reader takes some ties for slurs (a chord held over the barline, each of its
    notes tied: Mahler's "Nun seh' ich wohl"). A slur from a note to the next one of the
    same pitch on the same staff is a tie, the note going on: in one bar the second starts
    as the first ends; over a barline the first ends its voice's bar and the second starts
    the next bar. Not when the second has a syllable of its own or either is marked
    (staccato under a slur: played again)."""
    for part in score.findall("part"):
        at: dict[int, tuple] = {}   # id(note) -> (bar, onset, end, voice key)
        ends: dict[tuple, int] = {}  # (bar, voice key) -> where the voice's last note ends
        order = []
        for i, m in enumerate(part.findall("measure")):
            pos = last = 0
            for el in m:
                if el.tag in ("backup", "forward"):
                    d = int(el.findtext("duration") or 0)
                    pos += -d if el.tag == "backup" else d
                elif el.tag == "note" and el.find("grace") is None:
                    d = int(el.findtext("duration") or 0)
                    if el.find("chord") is None:
                        last = pos
                        pos += d
                    key = (el.findtext("staff", "1"), el.findtext("voice", "1"))
                    at[id(el)] = (i, last, last + d, key)
                    ends[(i, key)] = max(ends.get((i, key), 0), last + d)
                    order.append(el)
        open_: dict[str, tuple] = {}
        pairs = []
        for n in order:
            for nots in n.findall("notations"):
                for sl in nots.findall("slur"):
                    num = sl.get("number", "1")
                    if sl.get("type") == "start":
                        open_[num] = (n, nots, sl)
                    elif sl.get("type") == "stop" and num in open_:
                        pairs.append((open_.pop(num), (n, nots, sl)))
        chord_of: dict[int, list[ET.Element]] = {}
        for n in order:
            if n.find("chord") is None or not chord_of:
                group = [n]
            else:
                group = chord_of[id(prev)]
                group.append(n)
            chord_of[id(n)] = group
            prev = n
        def pitch(n):
            return tuple(n.findtext(f"pitch/{k}", "0") for k in ("step", "octave", "alter")) if n.find("pitch") is not None else None
        for (a, a_nots, a_sl), (b, b_nots, b_sl) in pairs:
            if pitch(a) is None or pitch(b) is None or a is b:
                continue
            cands = [(a, b)]
            if pitch(a) != pitch(b):
                # a level curve hung on the wrong note of a chord: the chord's note of the
                # other end's pitch is the one it ties
                try:
                    level = abs(float(a_sl.get("default-y")) - float(b_sl.get("default-y"))) <= 4
                except (TypeError, ValueError):
                    level = False
                if not level:
                    continue
                cands = ([(x, b) for x in chord_of[id(a)] if pitch(x) == pitch(b)]
                         + [(a, y) for y in chord_of[id(b)] if pitch(y) == pitch(a)])
            for x, y in cands[:1]:
                if x.findtext("staff", "1") != y.findtext("staff", "1"):
                    continue
                (bar_x, _, end_x, key_x), (bar_y, on_y, _, _) = at[id(x)], at[id(y)]
                if not ((bar_y == bar_x and on_y == end_x)
                        or (bar_y == bar_x + 1 and on_y == 0 and end_x == ends[(bar_x, key_x)])):
                    continue
                if any(t.get("type") == "start" for t in x.findall("tie")) or any(t.get("type") == "stop" for t in y.findall("tie")):
                    continue
                if y.find("lyric") is not None or x.find("notations/articulations") is not None \
                        or y.find("notations/articulations") is not None:
                    continue   # a new syllable, or notes marked (portato): played again
                a_nots.remove(a_sl)
                b_nots.remove(b_sl)
                for note, kind in ((x, "start"), (y, "stop")):
                    nots = note.find("notations")
                    if nots is None:
                        nots = ET.SubElement(note, "notations")
                    ET.SubElement(nots, "tied", {"type": kind})
                    kids = list(note)
                    at_ = max(i for i, c in enumerate(kids) if c.tag in ("duration", "tie", "chord", "pitch", "rest", "unpitched", "grace", "cue")) + 1
                    note.insert(at_, ET.Element("tie", {"type": kind}))


def _shared_ties(score: ET.Element):
    """Two voices on a staff sharing a head, one tied on into it and the other not: the
    reader drew the tie for one voice only. One key cannot be held and struck again at
    once, so where the other voice's note before has that pitch too and ends there, it is
    tied on as well (Rimsky-Korsakov's op. 11 no. 1, inner voices in triplets)."""
    for part in score.findall("part"):
        for m in part.findall("measure"):
            pos = last = 0
            notes = []   # (note, staff, voice, onset, end, pitch)
            for el in m:
                if el.tag == "backup":
                    pos -= int(el.findtext("duration") or 0)
                elif el.tag == "forward":
                    pos += int(el.findtext("duration") or 0)
                elif el.tag == "note" and el.find("grace") is None and el.find("cue") is None:
                    d = int(el.findtext("duration") or 0)
                    if el.find("chord") is None:
                        last, pos = pos, pos + d
                    p = el.find("pitch")
                    if p is not None:
                        notes.append((el, el.findtext("staff", "1"), el.findtext("voice", "1"), last, last + d,
                                      (p.findtext("step"), float(p.findtext("alter") or 0), p.findtext("octave"))))
            for y, s, v, on, _, k in notes:
                if any(t.get("type") == "stop" for t in y.findall("tie")) or y.find("lyric") is not None:
                    continue
                if not any(z[1] == s and z[2] != v and z[3] == on and z[5] == k
                           and any(t.get("type") == "stop" for t in z[0].findall("tie")) for z in notes):
                    continue
                before = [x for x in notes if x[1] == s and x[2] == v and x[4] == on and x[3] < on and x[5] == k]
                if not before or any(t.get("type") == "start" for t in before[0][0].findall("tie")):
                    continue
                for note, kind in ((before[0][0], "start"), (y, "stop")):
                    nots = note.find("notations")
                    if nots is None:
                        nots = ET.SubElement(note, "notations")
                    ET.SubElement(nots, "tied", {"type": kind})
                    kids = list(note)
                    at_ = max(i for i, c in enumerate(kids) if c.tag in ("duration", "tie", "chord", "pitch", "rest", "unpitched", "grace", "cue")) + 1
                    note.insert(at_, ET.Element("tie", {"type": kind}))


def _double_heads(m: ET.Element):
    """A chord holding the same pitch twice on one staff: one notehead read twice (two
    voices sharing a stem, both given the head). The second goes, keeping a tie if only
    it had one."""
    def pitch(n):
        p = n.find("pitch")
        return None if p is None else (p.findtext("step"), float(p.findtext("alter") or 0),
                                       p.findtext("octave"), n.findtext("staff"))
    chord: list[ET.Element] = []
    groups = []
    for el in m:
        if el.tag != "note":
            continue
        if el.find("chord") is None:
            chord = [el]
            groups.append(chord)
        else:
            chord.append(el)
    for chord in groups:
        seen: dict = {}
        for n in chord:
            k = pitch(n)
            if k is None or n.find("grace") is not None:
                continue
            if k not in seen:
                seen[k] = n
                continue
            if n.find("chord") is None:
                continue
            first = seen[k]
            if first.find("tie") is None and n.find("tie") is not None:
                for t in n.findall("tie"):
                    first.insert(list(first).index(first.find("duration")) + 1 if first.find("duration") is not None else 0, t)
                nt = n.find("notations")
                if nt is not None:
                    for t in nt.findall("tied"):
                        fn = first.find("notations")
                        if fn is None:
                            fn = ET.SubElement(first, "notations")
                        fn.append(t)
            m.remove(n)


def _chain_voices(m: ET.Element, expected: int) -> bool:
    """One line of notes that the reader split into pieces (voices) and timed against the
    other hand: when it lost a dot there, the pieces come out overlapping or apart by a
    note or two. Where some of a staff's voices, each without gaps, add up to exactly one
    bar and each starts within an eighth of the bar of where the one before ends, play
    them one after another as one voice. A voice that is only a rest may have been put
    anywhere (Mahler's quarter rest read a beat early, under its voice's last note): it
    may be moved any distance. True if anything moved."""
    t, info = 0, {}
    for el in m:
        if el.tag in ("backup", "forward"):
            d = int(el.findtext("duration") or 0)
            t += -d if el.tag == "backup" else d
        elif el.tag == "note" and el.find("grace") is None:
            key = (el.findtext("staff", "1"), el.findtext("voice", "1"))
            v = info.get(key)
            if el.find("chord") is not None:
                if v is not None:
                    v["last"] = el
                continue
            d = int(el.findtext("duration") or 0)
            if v is None:
                v = info[key] = {"start": t, "end": t, "len": 0, "first": el, "last": el, "gaps": False, "rests": True}
            elif t != v["end"]:
                v["gaps"] = True
            v["end"], v["len"], v["last"] = t + d, v["len"] + d, el
            v["rests"] = v["rests"] and el.find("rest") is not None
            t += d
    moved = False
    for staff in sorted({k[0] for k in info}):
        keys = [k for k in info if k[0] == staff and not info[k]["gaps"]]
        plan = None
        for r in range(len(keys), 1, -1):
            for combo in itertools.combinations(keys, r):
                order = sorted(combo, key=lambda k: info[k]["start"])
                if sum(info[k]["len"] for k in order) != expected:
                    continue
                cum, shifts = 0, []
                for k in order:
                    if abs(cum - info[k]["start"]) > expected / 8 and not (info[k]["rests"] and k != order[0]):
                        break
                    shifts.append(cum - info[k]["start"])
                    cum += info[k]["len"]
                else:
                    if any(shifts):
                        plan = (order, shifts)
                        break
            if plan:
                break
        if not plan:
            continue
        order, shifts = plan
        for k, sh in zip(order, shifts):
            if sh:
                before, after = ET.Element("forward" if sh > 0 else "backup"), ET.Element("backup" if sh > 0 else "forward")
                for e in (before, after):
                    ET.SubElement(e, "duration").text = str(abs(sh))
                kids = list(m)
                m.insert(kids.index(info[k]["first"]), before)
                kids = list(m)
                m.insert(kids.index(info[k]["last"]) + 1, after)
            if k != order[0]:
                for el in m:
                    if el.tag == "note" and (el.findtext("staff", "1"), el.findtext("voice", "1")) == k:
                        el.find("voice").text = order[0][1]
        moved = True
    return moved


def _split_staves(m: ET.Element, expected: int) -> bool:
    """A voice the reader ran from one staff to the other, its notes one after another and
    past the end of the bar, where each staff's notes on their own fill the bar exactly
    (Mahler: the left hand's whole-bar chord read between the right hand's two halves):
    each staff's notes play from the start of the bar, the other staff's in a voice of its
    own. True if anything moved."""
    changed = False
    for (_, v), notes in _voices(m, by_staff=False).items():
        staves = list(dict.fromkeys(n.findtext("staff", "1") for _, n in notes))
        if len(staves) != 2 or notes[0][0] != 0 or _voice_end(notes) <= expected or not all(
                notes[i + 1][0] == _voice_end(notes[:i + 1]) for i in range(len(notes) - 1)):
            continue
        desired, fills = {}, True
        for st in staves:
            t = 0
            for _, n in notes:
                if n.findtext("staff", "1") == st:
                    desired[id(n)] = t
                    t += int(n.findtext("duration", "0"))
            fills = fills and t == expected
        if not fills:
            continue
        mine = {id(n) for _, n in notes}
        other = staves[1]
        relabel, owner = [], None   # (in note order) the other staff's notes, chord notes too
        for el in m.iter("note"):
            if el.find("chord") is None:
                owner = el
            relabel.append(owner is not None and id(owner) in mine and el.findtext("staff", "1") == other)
        added = []
        for el in list(m):
            if id(el) in mine:
                i = list(m).index(el)
                if i == 0 or m[i - 1].tag not in ("backup", "forward"):
                    b = ET.Element("backup")
                    ET.SubElement(b, "duration").text = "0"
                    m.insert(i, b)
                    added.append(b)
        if not _move_notes(m, desired):
            for b in added:
                m.remove(b)
            continue
        used = {el.findtext("voice") for el in m.iter("note")}
        base = 4 * (int(other) - 1) if other.isdigit() else 4
        new = next((str(base + k) for k in range(1, 5) if str(base + k) not in used),
                   str(max(int(u) for u in used if u and u.isdigit()) + 1))
        for el, flip in zip(m.iter("note"), relabel):   # (_move_notes put copies in m)
            if flip and el.find("voice") is not None:
                el.find("voice").text = new
        changed = True
    return changed


def _pack_voices(m: ET.Element) -> bool:
    """MuseScore keeps at most 4 voices per staff and drops the notes of any more. The
    reader sometimes splits one line into many voices of a note or two each (a fast scale
    whose beams it lost); put voices that never overlap in time back together. True if
    the bar needed it (its reading is then doubtful)."""
    spans: dict[tuple[str, str], list[tuple[Fraction, Fraction]]] = {}
    t = Fraction(0)
    for el in m:
        if el.tag in ("backup", "forward"):
            d = Fraction(int(el.findtext("duration") or 0))
            t += -d if el.tag == "backup" else d
        elif el.tag == "note":
            if el.find("chord") is not None or el.find("grace") is not None:
                continue
            d = Fraction(int(el.findtext("duration") or 0))
            key = (el.findtext("staff", "1"), el.findtext("voice", "1"))
            spans.setdefault(key, []).append((t, t + d))
            t += d
    changed = False
    for staff in {k[0] for k in spans}:
        voices = sorted((k for k in spans if k[0] == staff), key=lambda k: spans[k][0][0])
        if len(voices) <= 4:
            continue
        groups: list[list[tuple[str, str]]] = []
        for v in voices:
            for g in groups:
                if all(b0 >= a1 or a0 >= b1 for u in g for a0, a1 in spans[u] for b0, b1 in spans[v]):
                    g.append(v)
                    break
            else:
                groups.append([v])
        rename = {v: g[0][1] for g in groups for v in g}
        for el in m:
            if el.tag in ("note", "forward") and el.findtext("staff", "1") == staff:
                v = el.find("voice")
                if v is not None and (staff, v.text) in rename:
                    v.text = rename[(staff, v.text)]
        changed = True
    return changed


def _agreed_pickup(score: ET.Element) -> bool:
    """Whether the score starts with a pickup: a first bar numbered 0 in which two voices or
    more all end together, short of the time."""
    ends, full = [], None
    for part in score.findall("part"):
        m = part.find("measure")
        if m is None or m.get("implicit") != "yes":
            return False
        state = {"div": 1, "time": Fraction(3, 4)}
        full = _measure_len(m, state) / Fraction(state["div"])
        if "meter" not in state:
            return False
        ends += [Fraction(_voice_end(notes), state["div"]) for notes in _voices(m).values()]
    return len(ends) > 1 and len(set(ends)) == 1 and 0 < ends[0] < full


def _full_first_bar(score: ET.Element):
    """A first bar numbered 0, as a pickup, that fills its time: the reader had read too little
    of it. It is bar 1, and every bar's number one more (they stood one behind the print's)."""
    parts = score.findall("part")
    firsts = [p.find("measure") for p in parts]
    if not firsts or any(m is None or m.get("implicit") != "yes" or m.get("number") != "0" for m in firsts):
        return
    for m in firsts:
        state = {"div": 1, "time": Fraction(3, 4)}
        expected = _measure_len(m, state)
        if "meter" in state and any(_voice_end(notes) >= expected and any(n.find("pitch") is not None for _, n in notes)
                                    for notes in _voices(m).values()):
            break
    else:
        return
    for p in parts:
        for m in p.findall("measure"):
            if (m.get("number") or "").isdigit():
                m.set("number", str(int(m.get("number")) + 1))
        p.find("measure").attrib.pop("implicit", None)


def _even_bars(score: ET.Element):
    """Give every part the same length in each bar. A bar whose rhythm could not be
    repaired may come out longer in one part than in the others; MuseScore then stretches
    the bar, but times octave lines (8va) in the other parts as if it had not, so from
    there on their notes sound and print an octave off. Padding the shorter parts with
    a <forward> (MuseScore shows a rest there anyway) keeps the timing consistent."""
    parts = score.findall("part")
    if len(parts) < 2:
        return
    lengths, divs = [], []
    for part in parts:
        div, row, drow = 1, [], []
        for m in part.findall("measure"):
            for a in m.findall("attributes"):
                div = int(a.findtext("divisions") or 0) or div  # (Audiveris may write 0 in an empty bar)
            t = end = Fraction(0)
            for el in m:
                if el.tag in ("backup", "forward"):
                    d = Fraction(int(el.findtext("duration") or 0), div)
                    t += -d if el.tag == "backup" else d
                elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
                    t += Fraction(int(el.findtext("duration") or 0), div)
                end = max(end, t)
            row.append(end)
            drow.append(div)
        lengths.append(row)
        divs.append(drow)
    for i in range(min(len(r) for r in lengths)):
        longest = max(r[i] for r in lengths)
        for part, row, drow in zip(parts, lengths, divs):
            gap = (longest - row[i]) * drow[i]
            if gap > 0 and gap.denominator == 1 and row[i] > 0:
                m = part.findall("measure")[i]
                # move the cursor to the bar's end first (the last element may follow a backup)
                t = Fraction(0)
                for el in m:
                    if el.tag in ("backup", "forward"):
                        d = Fraction(int(el.findtext("duration") or 0), drow[i])
                        t += -d if el.tag == "backup" else d
                    elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
                        t += Fraction(int(el.findtext("duration") or 0), drow[i])
                fwd = ET.Element("forward")
                ET.SubElement(fwd, "duration").text = str(int((longest - t) * drow[i]))
                _append_before_barline(m, fwd)


def _append_before_barline(m: ET.Element, el: ET.Element):
    """Add `el` at the end of the bar's music (a right barline stays last)."""
    items = list(m)
    k = len(items)
    while k and items[k - 1].tag == "barline":
        k -= 1
    m.insert(k, el)


# ------------------------------------------------------------------ durations

TYPE_QUARTERS = {"breve": 8, "whole": 4, "half": 2, "quarter": 1, "eighth": Fraction(1, 2), "16th": Fraction(1, 4),
                 "32nd": Fraction(1, 8), "64th": Fraction(1, 16)}


def _zero_divisions(score: ET.Element):
    """Audiveris may write <divisions>0</divisions> (an unmetered line of notes, say), which
    other programs refuse: put back the value the notes' own durations imply."""
    for part in score.findall("part"):
        notes = [n for n in part.iter("note") if n.findtext("type") in TYPE_QUARTERS and not n.findall("dot")
                 and n.find("time-modification") is None and int(n.findtext("duration") or 0) > 0]
        implied = [Fraction(int(n.findtext("duration"))) / TYPE_QUARTERS[n.findtext("type")] for n in notes]
        div = next((int(d) for d in implied if d.denominator == 1 and d >= 1), 1)
        for d in part.iter("divisions"):
            if int(d.text or 0) <= 0:
                d.text = str(div)


def _scale_durations(score: ET.Element):
    for el in score.iter():
        if el.tag in ("divisions", "duration") and el.text:
            el.text = str(int(el.text) * SCALE)


def _measure_len(m: ET.Element, state: dict) -> int:
    """Expected measure length in divisions; `state` carries divisions/time across measures.
    A bar printed short at a repeat or an ending (marked by _mark_short_bars): its own."""
    for a in m.findall("attributes"):
        if a.find("divisions") is not None:
            state["div"] = int(a.findtext("divisions"))
        t = a.find("time")
        if t is not None and t.find("beats") is not None:
            state["meter"] = (int(t.findtext("beats")), int(t.findtext("beat-type")))  # 6/8 stays 6/8
            state["time"] = Fraction(*state["meter"])
    if m.get(SHORT):
        return int(Fraction(m.get(SHORT)) * 4 * state["div"])
    return int(state["time"] * 4 * state["div"])


SHORT = "mp-short"   # (a bar's own length in whole notes, while the repairs run)


def _mark_short_bars(score: ET.Element) -> None:
    """Bars printed shorter than the meter by design: a first or second ending, or the bar a
    repeat starts or ends with (its other half is across the repeat sign). Taken where the
    reader made the bar the same length in every part, a whole number of beats, shorter than
    the meter, beside a repeat sign or under an ending; the repairs then keep that length."""
    parts = score.findall("part")
    if not parts:
        return
    rows = []
    for part in parts:
        state, row = {"div": 1, "time": Fraction(4, 4)}, []
        for m in part.findall("measure"):
            meter = Fraction(_measure_len(m, state), state["div"] * 4)
            ends, pos = {}, 0
            for el in m:
                if el.tag == "backup":
                    pos -= int(el.findtext("duration") or 0)
                elif el.tag == "forward":
                    pos += int(el.findtext("duration") or 0)
                elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
                    pos += int(el.findtext("duration") or 0)
                    ends[el.findtext("voice", "1")] = Fraction(pos, state["div"] * 4)
            beat = Fraction(1, state.get("meter", (4, 4))[1])
            row.append((m, list(ends.values()), meter, beat, "meter" in state))
        rows.append(row)
    n = min(len(r) for r in rows)

    def has(j, path):
        return 0 <= j < n and any(r[j][0].find(path) is not None for r in rows)

    def agreed(i):
        # (the bar's own length, where the reader made it the same in every part: most of its
        # voices end there, and every sounding part has one ending there; else None)
        sounding = [h for h in (r[i] for r in rows) if any(x.find("pitch") is not None for x in h[0].iter("note"))]
        if not sounding:
            return None   # (a part silent here, as a part printed on later pages only, has no say)
        ends = [e for h in sounding for e in h[1]]   # (every voice's end: most agree, a misread one not)
        own = max(set(ends), key=ends.count) if ends else 0
        if ends.count(own) * 3 < len(ends) * 2 or any(own not in h[1] for h in sounding):
            return None
        return own

    owns = [agreed(i) for i in range(n)]
    for i in range(n):
        here = [r[i] for r in rows]
        sounding = [h for h in here if any(x.find("pitch") is not None for x in h[0].iter("note"))]
        if not sounding or owns[i] is None:
            continue
        m0, _, meter, beat, known = sounding[0]
        own = owns[i]
        if not known or m0.get("implicit") == "yes" or not 0 < own < meter:
            continue
        if not (has(i, "barline/ending") or has(i, "barline/repeat") or has(i - 1, "barline/repeat[@direction='backward']")
                or has(i + 1, "barline/repeat[@direction='forward']")):
            continue
        if (own / beat).denominator != 1:
            # (part of a beat: taken where the bar across the repeat sign is its other part, the
            # two one bar: a sixteenth's upbeat after the sign, fifteen sixteenths before it)
            across = []
            if has(i, "barline/repeat[@direction='backward']") or has(i + 1, "barline/repeat[@direction='forward']"):
                across.append(i + 1)
            if has(i, "barline/repeat[@direction='backward']"):   # (and the bar it goes back to: the section's upbeat)
                across.append(next((j for j in range(i, -1, -1) if has(j, "barline/repeat[@direction='forward']")), 0))
            if has(i - 1, "barline/repeat[@direction='backward']") or has(i, "barline/repeat[@direction='forward']"):
                across.append(i - 1)
            if not SHORT_HALVES or not any(0 <= j < n and owns[j] is not None and own + owns[j] == meter for j in across):
                continue
        for h in here:
            h[0].set(SHORT, str(own))


SHORT_HALVES = os.environ.get("MUSICPDF_SHORT_HALVES", "1") != "0"   # (a short bar part of a beat, its other part across the sign)


def _voices(m: ET.Element, by_staff: bool = True) -> dict[tuple, list[tuple[int, ET.Element]]]:
    """(staff, voice) -> [(onset, note)] for non-chord, non-grace notes, in order ("*" for
    the staff when not by_staff)."""
    pos, out = 0, {}
    for el in m:
        if el.tag == "backup":
            pos -= int(el.findtext("duration"))
        elif el.tag == "forward":
            pos += int(el.findtext("duration"))
        elif el.tag == "note" and el.find("grace") is None:
            if el.find("chord") is not None:
                continue
            key = (el.findtext("staff", "1") if by_staff else "*", el.findtext("voice", "1"))
            out.setdefault(key, []).append((pos, el))
            pos += int(el.findtext("duration", "0"))
    return out


def _lines(m: ET.Element) -> list[list[tuple[int, ET.Element]]]:
    """The voices as _voices gives them, but a voice that crosses between the staves, its
    notes one after another without a gap (a piano figure beamed across), as one line."""
    joined, used = [], set()
    for (_, v), notes in _voices(m, by_staff=False).items():
        staves = {n.findtext("staff", "1") for _, n in notes}
        if len(staves) > 1 and all(notes[i + 1][0] == _voice_end(notes[:i + 1]) for i in range(len(notes) - 1)):
            joined.append(notes)
            used |= {(st, v) for st in staves}
    return joined + [notes for k, notes in _voices(m).items() if k not in used]


METERS = {Fraction(3, 2): (3, 8), Fraction(2): (2, 4), Fraction(3): (3, 4), Fraction(4): (4, 4),
          Fraction(5, 2): (5, 8), Fraction(9, 2): (9, 8), Fraction(5): (5, 4), Fraction(6): (6, 4)}
COMPOUND = {Fraction(3): (6, 8), Fraction(6): (12, 8)}


def _infer_meter(score: ET.Element) -> None:
    """A page that prints no time signature (a middle page of a piece, scanned or
    photographed alone; a part's later page) still has bars of one length, and every
    rhythm repair works towards it: without one they all stood aside (two old prints'
    pages in three). The length most staves' bars come to, as read, if at least 4 bars
    and three in ten of the staves' bars agree, is taken for the meter (x/8 where the
    eighths are beamed in threes), written into the first bar. Scales and exercises, bars
    of free length, agree less and are left without."""
    parts = score.findall("part")
    if not parts or any(score.iter("time")):
        return
    lengths, bars, threes, twos = [], 0, 0, 0
    for part in parts:
        div = 1
        for m in part.findall("measure"):
            for a in m.findall("attributes"):
                if a.findtext("divisions"):
                    div = int(a.findtext("divisions")) or div
            voices = _voices(m)
            if not voices:
                continue
            bars += 1
            ends: dict = {}
            for (staff, _), notes in voices.items():
                ends[staff] = max(ends.get(staff, 0), _voice_end(notes))
                run = 0
                for _, n in notes:
                    b = n.findtext("beam")
                    if n.findtext("type") == "eighth" and b in ("begin", "continue", "end"):
                        run = 1 if b == "begin" else run + 1
                        if b == "end":
                            threes += run == 3
                            twos += run in (2, 4)
            lengths += [Fraction(e, div) for e in ends.values() if e]
    if bars < 4 or not lengths:
        return
    best = max(set(lengths), key=lengths.count)
    if best not in METERS or lengths.count(best) < 0.3 * len(lengths):
        return
    _write_meter(score, best, threes > twos)


def _eighths_in_threes(score: ET.Element) -> bool:
    """Whether the score's beamed eighths run in threes more often than in twos or fours."""
    threes = twos = 0
    for part in score.findall("part"):
        for m in part.findall("measure"):
            for notes in _voices(m).values():
                run = 0
                for _, n in notes:
                    b = n.findtext("beam")
                    if n.findtext("type") == "eighth" and b in ("begin", "continue", "end"):
                        run = 1 if b == "begin" else run + 1
                        if b == "end":
                            threes += run == 3
                            twos += run in (2, 4)
    return threes > twos


def _detected_meter(score: ET.Element, book: Book) -> None:
    """A page with no time signature, printed or inferred from the reader's bars (whose
    lengths may scatter too widely to show one: an old print's page whose rhythm it misread,
    2 1/2, 3, 4, 2 beats about as often): the bar length most of the bars the detector can
    read fill exactly (rebar.bar_fits), ties going to the length more of the reader's bars
    come to. With no meter the rhythm repairs and the re-reading all stood aside (4 of 19 old
    prints' pages). None where fewer than 4 bars fit it."""
    if any(score.iter("time")) or os.environ.get("MUSICPDF_DETECTED_METER", "1") == "0":
        return
    import rebar
    fits, _ = rebar.bar_fits(book, len(score.findall("part")))
    if not fits:
        return
    read = _bar_lengths(score)
    ranked = sorted(fits, key=lambda L: (fits[L], read.count(L * 4)), reverse=True)
    best = ranked[0]
    if fits[best] < 4 or best * 4 not in METERS:
        return
    if len(ranked) > 1 and (fits[ranked[1]], read.count(ranked[1] * 4)) == (fits[best], read.count(best * 4)):
        return
    _write_meter(score, best * 4, _eighths_in_threes(score))
    _mark_short_bars(score)


def _bar_lengths(score: ET.Element) -> list[Fraction]:
    """Each staff's bar length as read, in quarters (bars with notes)."""
    lengths = []
    for part in score.findall("part"):
        div = 1
        for m in part.findall("measure"):
            for a in m.findall("attributes"):
                if a.findtext("divisions"):
                    div = int(a.findtext("divisions")) or div
            ends: dict = {}
            for (staff, _), notes in _voices(m).items():
                ends[staff] = max(ends.get(staff, 0), _voice_end(notes))
            lengths += [Fraction(e, div) for e in ends.values() if e]
    return lengths


def _write_meter(score: ET.Element, best: Fraction, compound: bool) -> None:
    """The meter of bars `best` quarters long written into every part's first bar."""
    parts = score.findall("part")
    beats, unit = COMPOUND[best] if best in COMPOUND and compound else METERS[best]
    for part in parts:
        ms = part.findall("measure")
        if not ms:
            continue
        a = ms[0].find("attributes")
        if a is None:
            a = ET.Element("attributes")
            ms[0].insert(0, a)
        t = ET.Element("time")
        ET.SubElement(t, "beats").text = str(beats)
        ET.SubElement(t, "beat-type").text = str(unit)
        # (MusicXML's order: divisions, key, time, staves, clef)
        kids = list(a)
        at = max((i + 1 for i, c in enumerate(kids) if c.tag in ("footnote", "level", "divisions", "key")), default=0)
        a.insert(at, t)


def _usual_length(measures: list[ET.Element]) -> Fraction | None:
    """The length, in quarters, most bars of a part have, when it has no time signature:
    if at least 4 bars between the first and the last and 60% of them agree (a page whose
    time signature went unread); else None (bars of free length: scales, exercises)."""
    div, lengths = 1, []
    for m in measures:
        if m.find("attributes/divisions") is not None:
            div = int(m.findtext("attributes/divisions")) or div
        voices = _voices(m)
        if voices:
            lengths.append(Fraction(max(_voice_end(n) for n in voices.values()), div))
    inner = lengths[1:-1]
    if len(inner) < 4:
        return None
    best = max(set(inner), key=inner.count)
    return best if best > 0 and inner.count(best) >= 0.6 * len(inner) else None


def _misfilled(m: ET.Element, expected: int) -> bool:
    """A bar whose rhythm does not hold: a voice running past it, or a staff none of whose
    voices fills it. A second voice that ends early (its last note sounding on, no rests
    written after it) is how printed music often stands, and is not taken for a fault."""
    ends: dict[str, list[int]] = {}
    for (staff, _), notes in _voices(m).items():
        ends.setdefault(staff, []).append(_voice_end(notes))
    return any(max(es) != expected or min(es) > expected for es in ends.values())


def _short_only(m: ET.Element, expected: int) -> bool:
    """The bar's rhythm fails only by staves ending early: no voice runs past the bar."""
    ends = [_voice_end(notes) for notes in _voices(m).values()]
    return bool(ends) and max(ends) <= expected and _misfilled(m, expected)


def _voice_end(notes: list[tuple[int, ET.Element]]) -> int:
    onset, last = notes[-1]
    return onset + int(last.findtext("duration", "0"))


# ------------------------------------------------------------------ tuplets

def _repair_tuplets(m: ET.Element, expected: int, meter: tuple[int, int]):
    """Turn 4 beamed eighths filling a dotted-quarter beat into a quadruplet when
    the voice is otherwise too long (Audiveris drops the "4" tuplet mark)."""
    if meter[1] != 8 or meter[0] % 3:
        return  # only compound meters (6/8, 9/8, 12/8)
    for notes in _voices(m).values():
        excess = _voice_end(notes) - expected
        i = 0
        while excess > 0 and i + 4 <= len(notes):
            group = [n for _, n in notes[i:i + 4]]
            durs = {int(n.findtext("duration")) for n in group}
            dur = durs.pop() if len(durs) == 1 else 0
            if (dur and dur % 4 == 0 and dur <= excess
                    and len({n.findtext("type") for n in group}) == 1
                    and all(n.find("time-modification") is None for n in group)
                    and group[0].findtext("beam") == "begin" and group[-1].findtext("beam") == "end"):
                _make_tuplet(m, group, 4, 3)  # 4 notes in the time of 3: saves one note value
                _grow_backup_after(m, group[-1], -dur)
                excess -= dur
                i += 4
            else:
                i += 1


def _triplet_groups(notes: list[tuple[int, ET.Element]]) -> list[list[ET.Element]]:
    """Beamed groups of three like notes, no tuplet mark and no rest, in a voice's notes;
    or of six, two such triplets under one beam (Minuit, chrétiens)."""
    out, i = [], 0
    while i + 3 <= len(notes):
        group = [n for _, n in notes[i:i + 6]]
        if (len(group) == 6 and group[0].find("rest") is not None and group[0].find("beam") is None
                and len({n.findtext("duration") for n in group}) == 1 and int(group[0].findtext("duration") or 0) > 0
                and len({n.findtext("type") for n in group}) == 1
                and all(n.find("time-modification") is None for n in group)
                and all(n.find("rest") is None for n in group[1:])
                and [n.findtext("beam") for n in group[1:]] == ["begin"] + ["continue"] * 3 + ["end"]):
            out.append(group)   # (a rest, then five beamed: six to a beat, the first silent: Tchaikovsky's January)
            i += 6
            continue
        for k in (3, 6):
            group = [n for _, n in notes[i:i + k]]
            if (len(group) == k and len({n.findtext("duration") for n in group}) == 1
                    and int(group[0].findtext("duration") or 0) > 0
                    and len({n.findtext("type") for n in group}) == 1
                    and all(n.find("time-modification") is None and n.find("rest") is None for n in group)
                    and [n.findtext("beam") for n in group] == ["begin"] + ["continue"] * (k - 2) + ["end"]):
                out.append(group)
                i += k
                break
        else:
            i += 1
    return out


def _thirds_wanted(part: ET.Element) -> bool:
    """Whether a bar may hold implied triplets (see _implied_triplets) whose notes the part's
    divisions cannot split in three."""
    state = {"div": 1, "time": Fraction(3, 4)}
    for m in part.findall("measure"):
        expected = _measure_len(m, state)
        meter = state.get("meter")
        if not meter or (meter[1] == 8 and meter[0] % 3 == 0):
            continue
        if any(int(g[0].findtext("duration")) * 4 % 6 for g in _sextuplet_figures(m, meter)):
            return True
        for notes in _lines(m):
            if _voice_end(notes) > expected and any(int(g[0].findtext("duration")) % 3 for g in _triplet_groups(notes)):
                return True
            groups = _beat_groups(notes, expected, meter, state["div"])
            if groups and any(int(n.findtext("duration")) % 3 for g in groups for n in g):
                return True
            plan = _offbeat_groups(notes, expected, meter) if _voice_end(notes) <= expected else None
            if plan and any(int(g[0].findtext("duration")) % 3 for g in plan[0]):
                return True
        if state["div"] % 3 and _stretched_chains(m, expected, meter, state["div"]):
            return True
    return False


def _scale_divisions(part: ET.Element, k: int):
    """Count the part's time in k times finer divisions (every duration and offset with it)."""
    for el in part.iter():
        if el.tag in ("divisions", "duration", "offset") and el.text and el.text.strip().lstrip("-").isdigit():
            el.text = str(int(el.text) * k)


def _sextuplet_figures(m: ET.Element, meter: tuple[int, int]) -> list[list[ET.Element]]:
    """Six sixteenths to a beat, their "6" left unprinted: in a meter of quarters, a sixteenth
    rest and five sixteenths beamed after it, or six beamed, no tuplet mark (Tchaikovsky's
    January: an arpeggio across the staves, every beat). Plain sixteenths are never so
    beamed (a beam of five after a rest, or of six, would cross a beat). Five beamed with no
    rest before them (the reader took the rest for a note of another voice, or missed it)
    count where the bar holds such a figure with its rest or six. The figures' notes (their
    first heads), rest first."""
    if meter[1] != 4:
        return []
    sure, loose = [], []
    for notes in _voices(m, by_staff=False).values():
        i = 0
        while i < len(notes):
            o, n = notes[i]
            if n.findtext("beam") != "begin" or n.findtext("type") != "16th" or n.find("rest") is not None:
                i += 1
                continue
            j, group = i, [n]
            while j + 1 < len(notes) and group[-1].findtext("beam") in ("begin", "continue"):
                j += 1
                group.append(notes[j][1])
            d = n.findtext("duration")
            if (group[-1].findtext("beam") != "end" or int(d or 0) <= 0
                    or any(g.findtext("type") != "16th" or g.findtext("duration") != d or g.find("rest") is not None
                           or g.find("time-modification") is not None for g in group)
                    or any(notes[k + 1][0] != notes[k][0] + int(d) for k in range(i, j))):
                i = j + 1
                continue
            lead = None
            if i > 0:
                po, pn = notes[i - 1]
                if (pn.find("rest") is not None and pn.findtext("type") == "16th" and pn.find("beam") is None
                        and pn.findtext("duration") == d and pn.find("time-modification") is None and po + int(d) == o):
                    lead = pn
            if lead is not None and len(group) == 5:
                sure.append([lead] + group)
            elif lead is None and len(group) == 6:
                sure.append(group)
            elif lead is None and len(group) == 5:
                loose.append(group)
            i = j + 1
    return sure + loose if sure else []


def _unmarked_sextuplets(m: ET.Element, meter: tuple[int, int]):
    """Make the figures _sextuplet_figures finds six in the time of four. Their voice's later
    notes come earlier by what they saved; every other note stays where it was read (the
    other voices are timed again from the page later, columns.py, where they disagree)."""
    figures = _sextuplet_figures(m, meter)
    if not figures or any(int(g[0].findtext("duration")) * 4 % 6 for g in figures):
        return []
    saved_copy = copy.deepcopy(m)
    onset = {id(n): o for notes in _voices(m, by_staff=False).values() for o, n in notes}
    voice_of = {id(n): k for k, notes in _voices(m, by_staff=False).items() for _, n in notes}
    cuts: dict[tuple, list[tuple[int, int]]] = {}   # voice -> (onset after which, saved)
    for g in figures:
        d = int(g[0].findtext("duration"))
        cuts.setdefault(voice_of[id(g[0])], []).append((onset[id(g[0])], len(g) * (d - d * 4 // 6)))
    for g in figures:
        _make_tuplet(m, g, 6, 4)
    desired = {}
    for k, notes in _voices(m, by_staff=False).items():
        for _, n in notes:
            o = onset[id(n)]
            desired[id(n)] = o - sum(sv for at, sv in cuts.get(k, []) if at < o)   # (after a figure)
    # (a figure's own notes: each a third shorter than read, one after another from its start)
    for g in figures:
        start = onset[id(g[0])] - sum(sv for at, sv in cuts.get(voice_of[id(g[0])], []) if at < onset[id(g[0])])
        for k_, n in enumerate(g):
            desired[id(n)] = start + k_ * int(n.findtext("duration"))
    if not _move_notes(m, desired):
        m[:] = list(saved_copy)
        return []
    return figures


def _sextuplet_bar(m: ET.Element, figures: list[list[ET.Element]], expected: int, meter: tuple[int, int]) -> bool:
    """A bar whose every beat is a figure of six (see _sextuplet_figures), timed again from
    where its notes stand: the figures give the beats' columns (each of their notes one
    sixth of a beat after the last); every other note sounds with the figure note it stands
    over or under (a melody note over a figure's rest, a bass note on its first note's head,
    stem down), or, standing just before a figure whose rest the reader missed, on that
    beat. Notes inside a beat are six to it too. The bar's voices are written again: the
    figures as one, the other notes of each staff as few as do not overlap. False (and the
    bar left as it was) where a note stands nowhere such."""
    beats = meter[0]
    if len(figures) != beats or expected % beats:
        return False
    beat = expected // beats
    if beat % 6:
        return False
    u = beat // 6

    def x_of(n):
        v = n.get("default-x")
        return float(v) if v is not None else None
    figs = sorted(figures, key=lambda g: x_of(g[0]) if x_of(g[0]) is not None else 1e9)
    if any(x_of(n) is None for g in figs for n in g if n.find("rest") is None):
        return False
    at: dict[int, int] = {}
    grid: list[tuple[float, int]] = []
    missing_rest = []
    for i, g in enumerate(figs):
        first = 0 if g[0].find("rest") is not None else 1
        if first:
            missing_rest.append((i, g[0]))
        for j, n in enumerate(g):
            at[id(n)] = i * beat + (j + first) * u
            if x_of(n) is not None:
                grid.append((x_of(n), at[id(n)]))
    member = {id(n) for g in figs for n in g}
    heads = [n for n in m.findall("note") if n.find("chord") is None and n.find("grace") is None]
    others = []
    for n in heads:
        if id(n) in member:
            continue
        x = x_of(n)
        if x is None:
            if n.find("rest") is not None:
                continue   # (a rest a repair put in: holes are filled again below)
            return False
        near = min(grid, key=lambda c: abs(c[0] - x))
        if abs(near[0] - x) <= 6:
            at[id(n)] = near[1]
        else:
            # just before a figure with its rest unread: on that beat
            k = next((i for i, g in missing_rest if x < x_of(g) and x_of(g) - x <= 40
                      and (i == 0 or x > max(x_of(n2) for n2 in figs[i - 1] if x_of(n2) is not None))), None)
            if k is None:
                return False
            at[id(n)] = k * beat
        others.append(n)
    saved = copy.deepcopy(m)
    # a note inside a beat (not on it, nor on a plain sixteenth) is six to the beat too
    for n in others:
        t, d = at[id(n)], int(n.findtext("duration") or 0)
        if t % (beat // 4) and n.find("time-modification") is None and d * 4 % 6 == 0:
            _make_tuplet(m, [n], 6, 4)
            notations = n.find("notations")   # (one note alone: no bracket to print)
            if notations is not None:
                for tu in notations.findall("tuplet"):
                    notations.remove(tu)
    # voices: the figures as one; the rest of each staff in as few as do not overlap
    chains: list[list[ET.Element]] = [[n for g in figs for n in g]]
    by_staff: dict[str, list[list[ET.Element]]] = {}
    for n in sorted(others, key=lambda n: at[id(n)]):
        vs = by_staff.setdefault(n.findtext("staff", "1"), [])
        v = next((v for v in vs if at[id(v[-1])] + int(v[-1].findtext("duration")) <= at[id(n)]), None)
        if v is None:
            vs.append([n])
        else:
            v.append(n)
    for st in sorted(by_staff):
        chains += by_staff[st]
    if any(at[id(v[-1])] + int(v[-1].findtext("duration")) > expected for v in chains):
        m[:] = list(saved)
        return False
    # the rests the reader missed before figures, six to the beat
    rests = {}
    for i, first in missing_rest:
        r = ET.Element("note")
        ET.SubElement(r, "rest")
        ET.SubElement(r, "duration").text = str(u)
        ET.SubElement(r, "voice").text = first.findtext("voice", "1")
        ET.SubElement(r, "type").text = "16th"
        tm = ET.SubElement(r, "time-modification")
        ET.SubElement(tm, "actual-notes").text = "6"
        ET.SubElement(tm, "normal-notes").text = "4"
        ET.SubElement(r, "staff").text = first.findtext("staff", "1")
        rests[id(first)] = r
        at[id(r)] = i * beat
    # write the bar again: what stood before a note goes before it; what follows the last, last
    kids = list(m)
    chord_of = {}
    before: dict[int, list] = {}
    pending, cur = [], None
    for el in kids:
        if el.tag == "note" and el.find("chord") is not None and cur is not None:
            chord_of.setdefault(id(cur), []).append(el)
        elif el.tag == "note" and el.find("grace") is None:
            if el.find("rest") is not None and el.get("default-x") is None and id(el) not in member:
                cur = None   # (a rest a repair put in: dropped, holes are filled again)
                continue
            before[id(el)] = pending
            pending, cur = [], el
        elif el.tag in ("backup", "forward"):
            continue
        else:
            pending.append(el)
    tail = pending
    out, pos = [], 0
    used_voices = set()
    for k, v in enumerate(chains):
        if k == 0:
            voice = v[0].findtext("voice", "1")
        else:
            voice = next((n.findtext("voice", "1") for n in v if n.findtext("voice", "1") not in used_voices), None)
            if voice is None:
                voice = str(next(i for i in range(1, 99) if str(i) not in used_voices))
        used_voices.add(voice)
        if k:
            out.append(_shift(-pos))
            pos = 0
        seq = []
        for n in v:
            if id(n) in rests:
                seq.append(rests[id(n)])
            seq.append(n)
        for n in seq:
            t = at[id(n)]
            if t < pos:
                m[:] = list(saved)
                return False
            if t > pos:
                holes = _hidden_rests(pos, t, beat, u, n.findtext("staff", "1"), voice) if k else None
                if k and holes is None:
                    m[:] = list(saved)
                    return False
                out += holes if k else [_shift(t - pos)]
            out += before.get(id(n), [])
            for el in [n] + chord_of.get(id(n), []):
                vv = el.find("voice")
                if vv is not None:
                    vv.text = voice
                out.append(el)
            pos = t + int(n.findtext("duration"))
        if pos < expected:
            holes = _hidden_rests(pos, expected, beat, u, v[-1].findtext("staff", "1"), voice)
            if holes is None:
                m[:] = list(saved)
                return False
            out += holes
    m[:] = [el for el in out if el is not None] + tail
    return True


def _hidden_rests(start: int, end: int, beat: int, u: int, staff: str, voice: str) -> list[ET.Element] | None:
    """Rests not printed that fill a voice's hole in a bar of beats of six (see
    _sextuplet_bar): a whole beat a quarter; inside a beat, sixths of it (six to the beat).
    None where the hole is not made of sixths."""
    out, t = [], start
    while t < end:
        if t % beat == 0 and end - t >= beat:
            out.append(_rest(beat, "quarter", 0, None, staff, voice))
            t += beat
            continue
        to = min(end, (t // beat + 1) * beat)
        if (to - t) % u:
            return None
        k = (to - t) // u
        while k:
            size, kind, dots = next(c for c in ((4, "quarter", 0), (3, "eighth", 1), (2, "eighth", 0), (1, "16th", 0)) if c[0] <= k)
            out.append(_rest(size * u, kind, dots, (6, 4), staff, voice))
            k -= size
        t = to
    return out


def _rest(duration: int, kind: str, dots: int, tuplet, staff: str, voice: str) -> ET.Element:
    r = ET.Element("note", {"print-object": "no"})
    ET.SubElement(r, "rest")
    ET.SubElement(r, "duration").text = str(duration)
    ET.SubElement(r, "voice").text = voice
    ET.SubElement(r, "type").text = kind
    for _ in range(dots):
        ET.SubElement(r, "dot")
    if tuplet:
        tm = ET.SubElement(r, "time-modification")
        ET.SubElement(tm, "actual-notes").text = str(tuplet[0])
        ET.SubElement(tm, "normal-notes").text = str(tuplet[1])
    ET.SubElement(r, "staff").text = staff
    return r


def _shift(d: int) -> ET.Element | None:
    """A <forward> (d > 0) or <backup> (d < 0) by |d|."""
    if d == 0:
        return None
    el = ET.Element("forward" if d > 0 else "backup")
    ET.SubElement(el, "duration").text = str(abs(d))
    return el


def _implied_triplets(m: ET.Element, expected: int, meter: tuple[int, int]):
    """In a simple meter (2/4, 3/4, 4/4, 2/2), a voice too long for its bar whose beamed
    groups of three like notes carry no tuplet mark: triplets whose "3" the engraver left
    off after the first few, the figure going on (Minuit, chrétiens; Rimsky-Korsakov's
    Impromptu: a bar of twelve eighths read in 4/4). Made triplets only when that makes the
    voice fill its bar exactly; else it is left as read."""
    if meter[1] == 8 and meter[0] % 3 == 0:
        return  # compound meters: three eighths are the beat
    for notes in _lines(m):
        excess = _voice_end(notes) - expected
        if excess <= 0:
            plan = _offbeat_groups(notes, expected, meter)
            if plan and all(int(g[0].findtext("duration")) % 3 == 0 for g in plan[0]):
                groups, end = plan
                old_end = _voice_end(notes)
                for group in groups:
                    _make_tuplet(m, group, len(group), 2 * len(group) // 3)
                _grow_backup_after(m, notes[-1][1], end - old_end)
            continue
        groups, saved = [], 0
        for group in _triplet_groups(notes):
            # three notes in the time of two: one note's length saved a triplet
            dur = int(group[0].findtext("duration")) * len(group) // 3
            if dur % len(group) == 0 and saved + dur <= excess:
                groups.append((group, dur))
                saved += dur
        if saved != excess:
            continue
        before = _voices(m)
        line = {id(n) for _, n in notes}
        old_on = {id(n): o for o, n in notes}
        for group, dur in groups:
            _make_tuplet(m, group, len(group), 2 * len(group) // 3)
        _grow_backup_after(m, notes[-1][1], -saved)
        _follow_line(m, before, line, old_on, expected)


def _offbeat_groups(notes: list[tuple[int, ET.Element]], expected: int,
                    meter: tuple[int, int]) -> tuple[list[list[ET.Element]], int] | None:
    """A voice that fits its bar but whose beamed groups of three eighths (see
    _triplet_groups) stand off the beat as read (or follow triplets marked so), and each
    on a beat as triplets: in a meter of quarters three eighths beamed together are a
    triplet, its "3" left off (Strauss's Cäcilie: a left hand of triplets, one voice of
    the reader's from beat 1, read as plain eighths, ending at beat 4). The groups and
    where the voice then ends."""
    if meter[1] != 4 or not notes:
        return None
    beat = expected // meter[0]
    groups = _triplet_groups(notes)
    if not groups or any(2 * int(g[0].findtext("duration")) != beat for g in groups):
        return None
    members = {id(n) for g in groups for n in g}
    new, pos = {}, notes[0][0]
    for o, n in notes:
        if o != pos and not new:
            return None
        if new and o != old_end:
            return None   # a gap in the voice: left as read
        new[id(n)] = pos
        d = int(n.findtext("duration", "0"))
        old_end = o + d
        pos += d * 2 // 3 if id(n) in members else d
    old = {id(n): o for o, n in notes}
    # (the voice's own triplets, their "3" printed, say so too: the figure goes on unmarked)
    marked = any(n.findtext("time-modification/actual-notes") == "3" for _, n in notes)
    if pos > expected or not (marked or any(old[id(g[0])] % beat for g in groups)) \
            or any(new[id(g[0])] % beat for g in groups):
        return None
    return groups, pos


def _follow_line(m: ET.Element, before: dict, line: set, old_on: dict, expected: int):
    """The reader times a voice's notes by the line they stand over: when that line was
    retimed (made triplets), a voice that ran past the bar's end and started only where
    the line's notes started goes where those notes went (Minuit, chrétiens: a bass chord
    on beat 3, under the arpeggio's seventh note, read as on beat 4)."""
    now = {id(n): o for notes in _voices(m).values() for o, n in notes}
    moved = {old_on[i]: now[i] for i in old_on if i in now}
    desired = {}
    for key, notes in before.items():
        if any(id(n) in line for _, n in notes) or _voice_end(notes) <= expected:
            continue
        if not all(o in moved for o, _ in notes):
            continue
        last_o, last = notes[-1]
        if moved[last_o] + int(last.findtext("duration", "0")) > expected:
            continue
        desired.update({id(n): moved[o] for o, n in notes})
    if desired:
        _move_notes(m, desired)


def _move_notes(m: ET.Element, desired: dict[int, int]) -> bool:
    """Put the notes named (by id) at the onsets given, every other note staying where it
    is, by changing the measure's <backup>/<forward>s. False (and nothing changed) if its
    layout does not allow it."""
    cur = _onsets(m)
    trial = copy.deepcopy(m)
    kids, orig = list(trial), list(m)
    pos = 0
    for i, el in enumerate(kids):
        if el.tag in ("backup", "forward"):
            nxt = next((j for j in range(i + 1, len(kids)) if kids[j].tag in ("note", "backup", "forward")), None)
            target = cur[i + 1] if i + 1 < len(kids) else pos
            if nxt is not None and kids[nxt].tag == "note" and id(orig[nxt]) in desired:
                target = desired[id(orig[nxt])]
            delta = target - pos
            el.tag = "forward" if delta > 0 else "backup"
            el.find("duration").text = str(abs(delta))
            pos = target
        elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
            pos += int(el.findtext("duration", "0"))
    new = _onsets(trial)
    for i, el in enumerate(orig):
        if el.tag == "note" and el.find("chord") is None and new[i] != desired.get(id(el), cur[i]):
            return False
    # Change the measure in place (its notes stay the same elements: callers hold them).
    for el, new_el in zip(orig, kids):
        if el.tag in ("backup", "forward"):
            el.tag = new_el.tag
            el.find("duration").text = new_el.findtext("duration")
            if el.findtext("duration") == "0":
                m.remove(el)
    return True


def _beat_groups(notes: list[tuple[int, ET.Element]], expected: int, meter: tuple[int, int],
                 div: int) -> list[list[ET.Element]] | None:
    """A voice of a simple meter in quarters, read half as long again as its bar, that
    splits at every three eighths into figures of two notes or more with no tuplet mark: a
    triplet on every beat, its "3" left unprinted, of unlike notes (a quarter and an
    eighth: Rimsky-Korsakov's Impromptu). The figures, or None."""
    if meter[1] != 4 or not notes or notes[0][0] != 0 or 2 * _voice_end(notes) != 3 * expected:
        return None
    third = 3 * div  # three eighths, in half-divisions (an eighth may be an odd count)
    groups, cur, end = [], [], 0
    for onset, n in notes:
        if onset != end or n.find("time-modification") is not None:
            return None
        cur.append(n)
        end = onset + int(n.findtext("duration", "0"))
        if 2 * end % third == 0:
            if len(cur) < 2:
                return None
            groups.append(cur)
            cur = []
        elif 2 * end // third != 2 * onset // third:
            return None  # a note across a beat's end
    return groups if not cur and len(groups) == meter[0] else None


def _beat_triplets(m: ET.Element, expected: int, meter: tuple[int, int], div: int):
    """Triplets on every beat of a voice (see _beat_groups), applied when its notes' lengths
    split in three; the voice then fills its bar."""
    for notes in _voices(m).values():
        groups = _beat_groups(notes, expected, meter, div)
        if not groups or any(int(n.findtext("duration")) % 3 for g in groups for n in g):
            continue
        end = _voice_end(notes)
        for group in groups:
            _make_tuplet(m, group, 3, 2)
        _grow_backup_after(m, notes[-1][1], expected - end)


def _stretched_chains(m: ET.Element, expected: int, meter: tuple[int, int],
                      div: int) -> list[list[ET.Element]]:
    """Lines of a simple-meter bar that run on a triplet grid with no "3" printed on them:
    the bar holds triplets elsewhere (another voice in triplet eighths), and the line,
    a voice or voices on one staff that follow on without a gap (the reader may split
    it), runs on the plain eighth grid to half as long again as the bar. Rimsky-Korsakov's
    Impromptu: a melody of quarter + eighth over triplet eighths, and a left hand's held
    notes (apart, between them, by an unprinted rest). Every such voice of the staff
    joins the line, and none may overlap another. The lines' notes, in order."""
    if meter[1] != 4 or div % 2 or not any(
            n.findtext("time-modification/actual-notes") == "3" for n in m.iter("note")):
        return []
    eighth = div // 2
    pieces: dict[str, list[list[tuple[int, ET.Element]]]] = {}
    for (staff, _), notes in _voices(m).items():
        if any(n.find("time-modification") is not None for _, n in notes):
            continue
        if any(o % eighth or int(n.findtext("duration", "0")) % eighth or int(n.findtext("duration", "0")) <= 0
               for o, n in notes):
            continue
        pieces.setdefault(staff, []).append(notes)
    out = []
    for staff, ps in pieces.items():
        ps.sort(key=lambda notes: notes[0][0])
        chain = ps[0]
        for notes in ps[1:]:
            if notes[0][0] < _voice_end(chain):
                chain = None
                break
            chain = chain + notes
        if chain and 2 * _voice_end(chain) == 3 * expected:
            out.append([n for _, n in chain])
    return out


def _stretched_lines(m: ET.Element, expected: int, meter: tuple[int, int], div: int):
    """Put the lines _stretched_chains finds on the triplet grid: every onset and length
    two thirds of what it was, as 3:2 notes."""
    chains = _stretched_chains(m, expected, meter, div)
    if not chains or div % 3:
        return
    before = _onsets(m)
    members = {id(c) for chain in chains for n in chain for c in _chord_of(m, n)}
    trial = copy.deepcopy(m)
    kids = list(trial)
    old_onset = _onsets(m)
    scaled = {i for i, el in enumerate(m) if id(el) in members}
    for i in scaled:
        n = kids[i]
        d = n.find("duration")
        d.text = str(int(d.text) * 2 // 3)
        tm = ET.Element("time-modification")
        ET.SubElement(tm, "actual-notes").text = "3"
        ET.SubElement(tm, "normal-notes").text = "2"
        after = [j for j, c in enumerate(n) if c.tag in ("type", "dot", "accidental")]
        n.insert(after[-1] + 1 if after else len(n), tm)
    # Each <backup>/<forward> moves the count to the next note: to two thirds of where it
    # went for a note of the lines, to where it went for any other.
    pos = 0
    for i, el in enumerate(kids):
        if el.tag in ("backup", "forward"):
            nxt = next((j for j in range(i + 1, len(kids)) if kids[j].tag in ("note", "backup", "forward")), None)
            target = old_onset[i + 1] if i + 1 < len(kids) else None
            if target is None:
                target = old_onset[i] + (int(el.findtext("duration")) * (1 if el.tag == "forward" else -1))
            if nxt is not None and kids[nxt].tag == "note" and nxt in scaled:
                target = target * 2 // 3
            delta = target - pos
            el.tag = "forward" if delta > 0 else "backup"
            el.find("duration").text = str(abs(delta))
            pos = target
        elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
            pos += int(el.findtext("duration", "0"))
    after_ = _onsets(trial)
    for i, el in enumerate(m):
        if el.tag != "note" or el.find("chord") is not None:
            continue
        want = before[i] * 2 // 3 if i in scaled else before[i]
        if after_[i] != want:
            return  # the bar is laid out in a way this cannot follow: leave it
    for el in list(trial):
        if el.tag in ("backup", "forward") and el.findtext("duration") == "0":
            trial.remove(el)
    m[:] = list(trial)


def _onsets(m: ET.Element) -> list[int]:
    """The count at each child of a measure (where a note starts)."""
    out, pos = [], 0
    for el in m:
        out.append(pos)
        if el.tag == "backup":
            pos -= int(el.findtext("duration") or 0)
        elif el.tag == "forward":
            pos += int(el.findtext("duration") or 0)
        elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
            pos += int(el.findtext("duration", "0"))
    return out


def _make_tuplet(m: ET.Element, group: list[ET.Element], actual: int, normal: int):
    members = []
    for n in group:
        members.append(n)
        # chord tones stacked on this note follow it with <chord/>
        idx = list(m).index(n)
        for el in list(m)[idx + 1:]:
            if el.tag == "note" and el.find("chord") is not None:
                members.append(el)
            else:
                break
    for n in members:
        d = n.find("duration")
        d.text = str(int(d.text) * normal // actual)
        tm = ET.Element("time-modification")
        ET.SubElement(tm, "actual-notes").text = str(actual)
        ET.SubElement(tm, "normal-notes").text = str(normal)
        # schema order: ... type, dot*, accidental?, time-modification?, stem? ...
        after = [i for i, c in enumerate(n) if c.tag in ("type", "dot", "accidental")]
        n.insert(after[-1] + 1 if after else len(n), tm)
    for n, kind in ((group[0], "start"), (group[-1], "stop")):
        nots = n.find("notations")
        if nots is None:
            nots = ET.Element("notations")
            pos = [i for i, c in enumerate(n) if c.tag == "lyric"]
            n.insert(pos[0] if pos else len(n), nots)
        ET.SubElement(nots, "tuplet", {"type": kind, "bracket": "yes", "show-number": "actual"} if kind == "start"
                      else {"type": kind})


def _grow_backup_after(m: ET.Element, last: ET.Element, delta: int):
    """A voice changed length by `delta`; the <backup> that rewinds to the measure start must too."""
    children = list(m)
    for el in children[children.index(last) + 1:]:
        if el.tag == "backup":
            d = el.find("duration")
            d.text = str(int(d.text) + delta)
            return
        if el.tag == "forward":
            return


def _chord_of(m: ET.Element, note: ET.Element) -> list[ET.Element]:
    """The note plus the chord tones stacked on it (following notes marked <chord/>)."""
    children = list(m)
    out = [note]
    for el in children[children.index(note) + 1:]:
        if el.tag == "note" and el.find("chord") is not None:
            out.append(el)
        else:
            break
    return out


def _insert_after(n: ET.Element, el: ET.Element, tags: tuple[str, ...]):
    """Insert el right after the last child of n whose tag is in tags (MusicXML order matters)."""
    pos = [i for i, c in enumerate(n) if c.tag in tags]
    n.insert(pos[-1] + 1 if pos else len(n), el)


def _drop_tuplets(m: ET.Element):
    """Give every tuplet note of the measure its plain value back."""
    for notes in _voices(m).values():
        gain = 0
        for _, n in notes:
            tm = n.find("time-modification")
            if tm is None:
                continue
            actual, normal = int(tm.findtext("actual-notes")), int(tm.findtext("normal-notes"))
            for c in _chord_of(m, n):
                d = c.find("duration")
                new = int(d.text) * actual // normal
                if c is n:
                    gain += new - int(d.text)
                d.text = str(new)
                c.remove(c.find("time-modification"))
                for nots in c.findall("notations"):
                    for t in nots.findall("tuplet"):
                        nots.remove(t)
                    if len(nots) == 0:
                        c.remove(nots)
        if gain:
            _grow_backup_after(m, notes[-1][1], gain)


def _repair_rhythm(m: ET.Element, expected: int, meter: tuple[int, int] = (4, 4)):
    """Small fixes that make a voice fill its bar exactly; each applied only when it is
    the single change that does so."""
    for notes in _voices(m).values():
        total = _voice_end(notes)
        if total == expected:
            continue
        last = notes[-1][1]
        # A whole-bar rest keeps the bar length Audiveris guessed before other repairs.
        rest = last.find("rest")
        if len(notes) == 1 and rest is not None and (rest.get("measure") == "yes"
                                                     or last.findtext("type") in (None, "whole")):
            last.find("duration").text = str(expected)
            _grow_backup_after(m, last, expected - total)
            continue
        if total < expected:
            # A tuplet mark Audiveris invented (e.g. the "3" of "Play 3 times").
            group, groups = [], []
            for _, n in notes:
                tm = n.find("time-modification")
                if tm is not None:
                    group.append(n)
                if group and (tm is None or n.find(".//tuplet[@type='stop']") is not None):
                    groups.append(group)
                    group = []
            for g in groups + ([group] if group else []):
                tm = g[0].find("time-modification")
                actual, normal = int(tm.findtext("actual-notes")), int(tm.findtext("normal-notes"))
                gain = sum(int(n.findtext("duration")) * (actual - normal) // normal for n in g)
                if total + gain == expected:
                    for n in g:
                        for c in _chord_of(m, n):
                            d = c.find("duration")
                            d.text = str(int(d.text) * actual // normal)
                            c.remove(c.find("time-modification"))
                            for nots in c.findall("notations"):
                                for t in nots.findall("tuplet"):
                                    nots.remove(t)
                                if len(nots) == 0:
                                    c.remove(nots)
                    _grow_backup_after(m, last, gain)
                    total += gain
                    break
        if total != expected:
            # A lost or extra augmentation dot (dot = +half the note's value).
            diff = expected - total
            undotted = [n for _, n in notes if not n.findall("dot") and n.find("time-modification") is None]
            if diff > 0:
                cands = [n for n in undotted if int(n.findtext("duration")) == 2 * diff]
                if len(cands) != 1:
                    # several dots lost alike (a figure repeated in the bar): every undotted
                    # note (not rest) of one length, all dotted, fill the bar, and no other
                    # length does
                    played = [n for n in undotted if n.find("rest") is None]
                    fits = [[n for n in played if int(n.findtext("duration")) == d]
                            for d in sorted({int(n.findtext("duration")) for n in played})]
                    fits = [g for g in fits if len(g) > 1 and len(g) * int(g[0].findtext("duration")) == 2 * diff]
                    cands = fits[0] if len(fits) == 1 else []
                    if cands and cands[0].findtext("type") in ("eighth", "16th", "32nd") and not (meter[1] >= 8 and meter[0] % 3 == 0) \
                            and os.environ.get("MUSICPDF_DOTS_APART", "1") != "0":
                        # (but not eighths one right after the other: a dotted one is filled out by
                        # a shorter note; the bar is short for another reason. In 6/8 or 9/8 two
                        # dotted eighths fill a beat: there they do follow one another)
                        order = [n for _, n in notes]
                        at = [order.index(n) for n in cands]
                        if any(b - a == 1 for a, b in zip(at, at[1:])):
                            cands = []
            else:
                cands = [n for _, n in notes if len(n.findall("dot")) == 1
                         and int(n.findtext("duration")) == -3 * diff]
                cands = cands if len(cands) == 1 else []
            if cands:
                for cand in cands:
                    for c in _chord_of(m, cand):
                        d = c.find("duration")
                        gain = int(d.text) // 2 if diff > 0 else diff
                        d.text = str(int(d.text) + gain)
                        if diff > 0:
                            _insert_after(c, ET.Element("dot"), ("type", "dot"))
                        else:
                            c.remove(c.find("dot"))
                _grow_backup_after(m, last, diff)


# ------------------------------------------------------------------ notes

def _clef_steps(part: ET.Element, measure: int) -> dict[int, int]:
    """Staff number -> diatonic step number (octave*7 + step) of the staff's middle line."""
    clefs = {}
    for m in part.findall("measure")[:measure + 1]:
        for c in m.iter("clef"):
            clefs[int(c.get("number", "1"))] = (c.findtext("sign"), int(c.findtext("line", "2")),
                                                 int(c.findtext("clef-octave-change", "0")))
    out = {}
    for staff, (sign, line, octv) in clefs.items():
        ref = {"G": 4 * 7 + 4, "F": 3 * 7 + 3, "C": 4 * 7 + 0}.get(sign)  # G4, F3, C4 sit on `line`
        if ref is not None:
            out[staff] = ref + 2 * (3 - line) + 7 * octv
    return out


def _step_number(note: ET.Element) -> int | None:
    p = note.find("pitch")
    if p is None:
        return None
    return int(p.findtext("octave")) * 7 + STEPS.index(p.findtext("step"))


def _accidental_glyph(page: np.ndarray, low: Head, high: Head) -> str | None:
    """What a 'notehead' glued to the left of a real note actually is: flat, sharp or natural.
    Judged by its vertical strokes: a flat has one stem rising well above its bowl; a sharp
    has two reaching above and below; a natural two, the left one higher."""
    x, y, w, h = low.box
    il = h  # a notehead is about one staff space tall
    x0, x1 = max(int(x - 0.4 * il), 0), high.box[0] - 2
    y0, y1 = max(int(y - 2.5 * il), 0), int(y + h + 1.5 * il)
    win = page[y0:y1, x0:x1] < 128
    if win.size == 0:
        return None
    win = ndimage.binary_closing(win, np.ones((5, 1)))  # bridge staff-line gaps in stems
    strokes = []
    for cx in range(win.shape[1]):
        col = np.concatenate([[0], win[:, cx].astype(int), [0]])
        e = np.flatnonzero(np.diff(col))
        runs = list(zip(e[::2], e[1::2]))
        top, bot = max(runs, key=lambda r: r[1] - r[0], default=(0, 0))
        if bot - top >= 1.5 * il:
            if strokes and strokes[-1][1] == cx - 1:
                strokes[-1][1:] = [cx, min(strokes[-1][2], top), max(strokes[-1][3], bot)]
            else:
                strokes.append([cx, cx, top, bot])
    head_top, head_bot = y - y0, y + h - y0
    if len(strokes) == 1:
        _, _, top, bot = strokes[0]
        if top < head_top - 0.8 * il and abs(bot - head_bot) < 0.6 * il:
            return "flat"
    if len(strokes) == 2:
        (_, _, t1, b1), (_, _, t2, b2) = strokes
        if t1 < head_top and t2 < head_top and b1 > head_bot and b2 > head_bot and abs(t1 - t2) < 0.4 * il:
            return "sharp"
        if t1 < t2 - 0.4 * il and b2 > b1 + 0.4 * il:
            return "natural"
    return None


def _fix_glued_accidentals(score: ET.Element, book: Book) -> set[int]:
    """Audiveris sometimes reads an accidental touching its note as a second notehead
    (D-flat -> a C+D chord). Such a 'head' has a very low grade and hugs a confident head
    on the same or next staff step. Returns the ids of heads explained this way."""
    used = set()
    parts = score.findall("part")
    for low in book.heads:
        if low.grade >= 0.3:
            continue
        x, y, w, h = low.box
        high = next((r for r in book.heads if r.sheet == low.sheet and r.part == low.part
                     and r.staff == low.staff and r.measure == low.measure and r.grade >= 0.4
                     and abs(r.pitch - low.pitch) <= 1 and 0 < r.box[0] - x <= 1.6 * w
                     and abs(r.box[1] - y) < h), None)
        if high is None or low.part >= len(parts):
            continue
        acc = _accidental_glyph(book.pages[low.sheet - 1], low, high)
        part = parts[low.part]
        measures = part.findall("measure")
        if acc is None or low.measure >= len(measures):
            continue
        middle = _clef_steps(part, low.measure).get(low.staff)
        if middle is None:
            continue
        m = measures[low.measure]
        on_staff = [n for n in m.findall("note") if int(n.findtext("staff", "1")) == low.staff]
        ln = next((n for n in on_staff if _step_number(n) == middle - low.pitch), None)
        hn = next((n for n in on_staff if _step_number(n) == middle - high.pitch and n is not ln), None)
        if ln is None or hn is None:
            continue
        head = ln if ln.find("chord") is None else hn if hn.find("chord") is None else None
        chord = _chord_of(m, head) if head is not None else []
        if ln not in chord or hn not in chord:
            continue  # not one chord: leave it alone
        if ln is head:  # keep the element carrying beams/lyrics; give it the real pitch
            old = ln.find("pitch")
            idx = list(ln).index(old)
            ln.remove(old)
            ln.insert(idx, hn.find("pitch"))
            m.remove(hn)
            keep = ln
        else:
            m.remove(ln)
            keep = hn
        pitch = keep.find("pitch")
        for al in pitch.findall("alter"):
            pitch.remove(al)
        alter = {"flat": -1, "sharp": 1, "natural": 0}[acc]
        if alter:
            al = ET.Element("alter")
            al.text = str(alter)
            pitch.insert(1, al)
        for old in keep.findall("accidental"):
            keep.remove(old)
        el = ET.Element("accidental")
        el.text = acc
        _insert_after(keep, el, ("type", "dot"))
        used.add(id(low))
    return used


def _unsure_measures(book: Book, explained: set[int]) -> set[tuple[int, int]]:
    """(part, measure) pairs where Audiveris itself doubted many of the noteheads."""
    stats: dict[tuple[int, int], list[int]] = {}
    for hd in book.heads:
        if id(hd) in explained:
            continue
        s = stats.setdefault((hd.part, hd.measure), [0, 0])
        s[0] += 1
        s[1] += hd.grade < LOW_GRADE
    return {k for k, (n, low) in stats.items() if low >= 2 and low >= 0.3 * n}


def _dropped_heads(score: ET.Element, book: Book, explained: set[int]) -> set[tuple[int, int]]:
    """(part, measure) pairs where Audiveris saw more noteheads than it wrote notes: notes
    it found no time for and left out, though the bar may still add up (a beam lost, so
    two eighths became quarters and filled the room of the notes dropped after them)."""
    heads: dict[tuple[int, int], int] = {}
    for hd in book.heads:
        if id(hd) not in explained:
            heads[(hd.part, hd.measure)] = heads.get((hd.part, hd.measure), 0) + 1
    out = set()
    for pi, part in enumerate(score.findall("part")):
        for i, m in enumerate(part.findall("measure")):
            notes = sum(1 for n in m.iter("note") if n.find("rest") is None)
            if heads.get((pi, i), 0) > notes:
                out.add((pi, i))
    return out


def _untimed(score: ET.Element) -> set[tuple[int, int]]:
    """(part, measure) pairs holding notes the reader saw but could not place in time: it
    writes them where their place on the page suggests (after the voice they follow, or
    under the notes they stand under), marked with an id "mp-untimed-N", taken off here.
    Their pitches are read; their rhythm is a guess."""
    out = set()
    for pi, part in enumerate(score.findall("part")):
        for i, m in enumerate(part.findall("measure")):
            for n in m.iter("note"):
                if n.get("id", "").startswith("mp-untimed-"):
                    out.add((pi, i))
                    del n.attrib["id"]
    return out


def _missed_staves(book: Book) -> set[int]:
    """Measures (0-based) on either side of a staff the page shows but the reader did not
    read: a whole line of music left out (it dropped a short last line, and a line too faint
    or bent in a photo), which no bar's notes would show."""
    if not book.pages:
        return set()
    systems = sorted(book.systems, key=lambda s: (s.sheet, s.staves[0][0]))
    out = set()
    for sheet, page in enumerate(book.pages, 1):
        read = [st for s in systems if s.sheet == sheet for st in s.staves]
        for top, bottom, _, _ in clean.find_staves(page, page.shape[1] // 60):
            space = (bottom - top) / 4
            if any(t - space <= bottom and top <= b + space for t, b in read):
                continue
            above = [s for s in systems if (s.sheet, s.staves[-1][1]) < (sheet, top)]
            below = [s for s in systems if (s.sheet, s.staves[0][0]) > (sheet, bottom)]
            if above:
                out.add(above[-1].stacks[-1].measure)
            if below:
                out.add(below[0].stacks[0].measure)
    return out


def _empty_staves(score: ET.Element) -> set[tuple[int, int]]:
    """(part, measure) pairs where a staff has neither a note nor a rest. Printed music
    never leaves a bar bare (an empty one gets a rest), so the reader missed what was
    there: on MuseScore pages, whole notes it did not know."""
    out = set()
    for pi, part in enumerate(score.findall("part")):
        staves = 1
        for i, m in enumerate(part.findall("measure")):
            if m.find("attributes/staves") is not None:
                staves = int(m.findtext("attributes/staves"))
            have = {int(n.findtext("staff") or 1) for n in m.iter("note")}
            if any(st not in have for st in range(1, staves + 1)):
                out.add((pi, i))
    return out


def _split_parts(score: ET.Element) -> set[tuple[int, int]]:
    """Every part's bars on the lines where the reader split a part: a part of two or more
    staves hidden there, and two or more parts shown there together that are never shown
    with it. When it misses the brace of a piano, or the barline joining its staves, on one
    line, that line's staves come out as parts of their own (the piano hidden there, the new
    parts hidden everywhere else), and its bars are lost from the piano. (Parts a score
    hides when empty share some line with the others; one-staff parts may take turns, a
    hand per line.)"""
    parts = score.findall("part")
    shown, staves = [], []
    for part in parts:
        vis, cur, n = [], True, 1
        for m in part.findall("measure"):
            n = max(n, int(m.findtext("attributes/staves") or 1))
            for sd in m.iter("staff-details"):
                if sd.get("print-object") in ("yes", "no"):
                    cur = sd.get("print-object") == "yes"
            vis.append(cur)
        shown.append({i for i, v in enumerate(vis) if v})
        staves.append(n)
    out = set()
    for a in range(len(parts)):
        if staves[a] < 2 or not shown[a]:
            continue
        others = [b for b in range(len(parts)) if b != a and shown[b] and not shown[b] & shown[a]]
        for i in set().union(*(shown[b] for b in others)) if others else ():
            if sum(i in shown[b] for b in others) >= 2:
                out |= {(pi, i) for pi in range(len(parts))}
    return out


# ------------------------------------------------------------------ flagging

def _flag(m: ET.Element, expected: int | None, unsure: bool = False) -> bool:
    """Color every note of a measure whose voices don't fill the time signature,
    or whose noteheads Audiveris itself was unsure of."""
    if m.get("implicit") == "yes" and not unsure:
        return False
    bad = unsure or (expected is not None and _misfilled(m, expected))
    if bad:
        for n in m.iter("note"):
            n.set("color", FLAG_COLOR)
    return bad


# ------------------------------------------------------------------ text

_clean = lyrics.clean_text


def _fix_text(score: ET.Element):
    for tag in ("text", "credit-words", "words", "work-title", "movement-title"):
        for el in score.iter(tag):
            if el.text:
                el.text = _clean(_clean(el.text))


def _use_pdf_text(score: ET.Element, book: Book):
    """Titles, words and part names as a born-digital PDF prints them, in place of what
    was read from its pixels ("Ma'or Scales" -> "Major Scales"), where the two are alike
    (the reader's box may have caught something else)."""
    if getattr(book, "text", None) is None:
        return
    norm = lambda t: " ".join((t or "").split())
    fixes = {}
    for mk in book.texts:
        old = norm(_clean(mk.text))
        new = norm(book.text.in_box(mk.sheet - 1, mk.box, pad=mk.box[3] / 4))
        # (the reader knows the Latin alphabet only: "Нет" comes out as "HeT")
        if old and new and new != old and \
                difflib.SequenceMatcher(None, old.casefold(), _latin_look(new).casefold()).ratio() >= 0.5:
            fixes[old] = new
    for tag in ("credit-words", "words", "work-title", "movement-title", "part-name", "part-abbreviation"):
        for el in score.iter(tag):
            if norm(el.text) in fixes:
                el.text = fixes[norm(el.text)]


# Cyrillic and Greek letters as a reader that knows only Latin letters takes them
LOOKS_LATIN = str.maketrans({
    "А": "A", "В": "B", "Е": "E", "З": "3", "И": "N", "К": "K", "Л": "JI", "М": "M", "Н": "H", "О": "O", "П": "N",
    "Р": "P", "С": "C", "Т": "T", "У": "Y", "Х": "X", "Ь": "b", "Я": "R", "Ы": "bI", "Ю": "IO", "Ш": "III", "Г": "r",
    "а": "a", "в": "B", "е": "e", "ё": "e", "з": "3", "и": "u", "й": "u", "к": "K", "л": "JI", "м": "M", "н": "H",
    "о": "o", "п": "n", "р": "p", "с": "c", "т": "T", "у": "y", "х": "x", "ь": "b", "я": "R", "ы": "bI",
    "ю": "IO", "ш": "III", "г": "r", "д": "A", "ж": "x", "ц": "u", "щ": "III", "ч": "y", "ф": "o", "Д": "A",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P",
    "Τ": "T", "Υ": "Y", "Χ": "X", "α": "a", "β": "B", "ε": "e", "η": "n", "ι": "i", "κ": "k", "ν": "v",
    "ο": "o", "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ω": "w"})


def _latin_look(text: str) -> str:
    return text.translate(LOOKS_LATIN)


NOT_A_TITLE = re.compile(r"copyright|©|typeset|\(c\)|all rights|www\.|\.com\b|\bfor use\b|permission", re.I)


def _wordy(text: str) -> bool:
    """Real words rather than fingering digits ("3 2 1 4 3") or stray marks."""
    t = re.sub(r"\s", "", text)
    return sum(c.isalpha() for c in t) >= 2 and sum(c.isalpha() for c in t) >= 0.5 * len(t)


def _fix_credits(score: ET.Element):
    """Audiveris files every stray text (chord names, page numbers, fingerings, tuplet
    numbers) as a page credit. Keep from page 1 the title (the largest words near the
    top), the line under it (subtitle) and the byline; drop the rest, copyright included.
    "Original key ..." is dropped too: it is wrong once transposed."""
    page1 = []
    for c in score.findall("credit"):
        w = c.find("credit-words")
        if (c.get("page", "1") == "1" and w is not None and w.text and _wordy(w.text)
                and not NOT_A_TITLE.search(w.text)):
            page1.append(w)
        score.remove(c)
    height = float(score.findtext("defaults/page-layout/page-height") or 0)
    y = lambda w: float(w.get("default-y", 0))
    size = lambda w: float(w.get("font-size", 0))
    top = [w for w in page1 if not height or y(w) > 0.65 * height] or page1
    if not top:
        return
    # A key label ("A harmonic minor") heads its exercise; the page title is another line.
    title = max(top, key=lambda w: (not keynames.is_label(w.text), size(w), y(w)))
    is_byline = lambda w: re.search(r"\b(by|words|music|arr)\b", w.text, re.I)
    byline = next((w for w in sorted(page1, key=size, reverse=True) if w is not title and is_byline(w)), None)
    under = sorted((w for w in top if w is not title and w is not byline and y(w) < y(title)
                    and y(title) - y(w) <= 6 * max(size(title), 1) and size(w) < size(title)), key=y, reverse=True)
    subtitle = under[0] if under else None
    work = score.find("work")
    if work is None:
        work = ET.Element("work")
        score.insert(0, work)
    if work.find("work-title") is None:
        ET.SubElement(work, "work-title").text = title.text
    credits = [("title", title)]
    if subtitle is not None:
        credits.append(("subtitle", subtitle))
    if byline is not None:
        credits.append(("composer" if subtitle is not None else "subtitle", byline))
    for kind, w in reversed(credits):
        c = ET.Element("credit", {"page": "1"})
        ET.SubElement(c, "credit-type").text = kind
        w.attrib.update({"justify": "left", "valign": "bottom"})  # Audiveris gives the left baseline
        if kind != "title":  # MuseScore reads these as rich text (a bare "&" cuts the line); the title as plain
            w.text = w.text.replace("&", "&amp;")
        c.append(w)
        score.insert(list(score).index(score.find("part-list")), c)
    # Chord names Audiveris kept as plain text; real chord symbols replace them.
    for m in score.iter("measure"):
        for d in m.findall("direction"):
            words = [w.text or "" for w in d.iter("words")]
            if words and all(_is_chordlike(t) for t in words):
                m.remove(d)


def _key_labels(score: ET.Element, book: Book):
    """Keep every key label ("G Major", "A harmonic minor") as text over its line, so it
    can be renamed when transposing. Audiveris drops those printed over the clef at the
    start of a line (they lie left of the first bar), common on scale sheets."""
    parts = score.findall("part")
    if not parts:
        return
    for t in book.texts:
        if not keynames.is_label(t.text):
            continue
        mi = t.measure
        if mi is None:  # over the clef: the first bar of the system below
            below = [s for s in book.systems if s.sheet == t.sheet and s.staves[0][0] > t.box[1]]
            if not below:
                continue
            mi = min(below, key=lambda s: s.staves[0][0]).stacks[0].measure
        part = parts[t.part] if t.part is not None and t.part < len(parts) else parts[0]
        measures = part.findall("measure")
        if mi >= len(measures):
            continue
        m = measures[mi]
        have = [w for w in m.iter("words") if w.text and (keynames.is_label(w.text)
                or difflib.SequenceMatcher(None, w.text, t.text).ratio() >= 0.6)]
        if have:
            continue
        d = ET.Element("direction", {"placement": "above"})
        ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = t.text
        if part.find(".//attributes/staves") is not None:
            ET.SubElement(d, "staff").text = "1"
        m.insert(next((i for i, c in enumerate(m) if c.tag in ("note", "harmony", "direction", "backup")), len(m)), d)


def _fix_part_names(score: ET.Element):
    """OCR leaves quote marks and dots around instrument names ("‘Trumpet")."""
    for el in score.iter("part-name"):
        if el.text:
            el.text = re.sub(r"^[^\w(]+|[^\w).]+$", "", el.text)


def _drop_footer_lyrics(score: ET.Element, book: Book):
    """A page footer under the last staff ("www.... This arrangement copyright 2014") is
    read as a lyric line; drop it from the score and from the lines lyrics.fix re-reads."""
    measures = [p.findall("measure") for p in score.findall("part")]
    for line in lyrics._lines(book):
        text = " ".join(li.value for li in line)
        if not NOT_A_TITLE.search(text) and not re.search(r"\bcopyright\b|\barrangement\b", text, re.I):
            continue
        values = {li.value for li in line}
        book.lyrics = [li for li in book.lyrics if li not in line]
        system = book.systems[line[0].system] if 0 <= line[0].system < len(book.systems) else None
        if system is None:
            continue
        for ms in measures:
            for st in system.stacks:
                if st.measure < len(ms):
                    for note in ms[st.measure].iter("note"):
                        for ly in note.findall("lyric"):
                            if ly.findtext("text") in values:
                                note.remove(ly)


def _rests_only(m: ET.Element) -> bool:
    return all(n.find("rest") is not None for n in m.iter("note"))


SLIVER = 60          # tenths of a staff space: narrower than any bar of music
COURTESY = 160       # ... or than a courtesy key change of up to seven sharps or flats


def _drop_courtesy_slivers(score: ET.Element):
    """A courtesy key or time signature printed after a line's last barline is read as a
    bar of its own: a sliver at the end of the line, with only a rest Audiveris put in to
    fill it, or accidentals misread as a chord. Mark it (in every part) to be dropped once
    the repairs are done (drop_marked), the key/time/clef it carries moving to the next
    bar: until then bars stay numbered as the reader numbered them, as the page's
    geometry (book.systems, book.heads) counts them."""
    parts = [p.findall("measure") for p in score.findall("part")]
    if not parts:
        return
    n = min(len(ms) for ms in parts)
    lengths = []                       # per part, each bar's length by the time signature
    for ms in parts:
        state = {"div": 1, "time": Fraction(4, 4)}
        lengths.append([_measure_len(m, state) for m in ms])

    def stray(pi: int, m: ET.Element) -> bool:
        """Nothing, or a single chord too short to fill the bar: a courtesy key's
        accidentals read as notes (a natural's box as a hollow head, its side as a stem)."""
        notes = [x for x in m.findall("note") if x.find("grace") is None]
        if not notes:
            return True
        firsts = [x for x in notes if x.find("chord") is None]
        return (len(firsts) == 1 and firsts[0].find("rest") is None
                and int(firsts[0].findtext("duration") or 0) < lengths[pi][list(parts[pi]).index(m)])

    drop = []
    for i in range(1, n):
        ms = [p[i] for p in parts]
        widths = [float(m.get("width", "inf")) for m in ms]
        last_of_line = i + 1 == n or any(pr.get("new-system") == "yes" or pr.get("new-page") == "yes"
                                         for pr in parts[0][i + 1].findall("print"))
        # (wider when the next bar changes key or time and the sliver holds nothing, or one
        # stray chord that does not fill it: the courtesy signature fills it; a real bar of
        # rest has its rest, a real last chord its full length)
        changes = i + 1 < n and any(a.find("key") is not None or a.find("time") is not None
                                    for p in parts for a in p[i + 1].findall("attributes"))
        empty = all(stray(pi, m) for pi, m in enumerate(ms))
        if last_of_line and (max(widths) < SLIVER and all(_rests_only(m) for m in ms)
                             or max(widths) < COURTESY and changes and empty):
            drop.append(i)
    for i in drop:
        for ms in parts:
            ms[i].set(signs.DROP, "yes")


ATTRIBUTE_ORDER = ("footnote", "level", "divisions", "key", "time", "staves", "part-symbol", "instruments",
                   "clef", "staff-details", "transpose", "for-part", "directive", "measure-style")


def drop_marked(score: ET.Element, flagged: set[int], book: Book | None = None) -> set[int]:
    """Take out the bars marked to go (signs.DROP: a courtesy signature or a time signature
    read as a bar), now that no repair counts bars as the reader did. What the bar set
    (divisions, key, time, clefs), its words and its line or page break move to the next
    bar kept. The page's bar columns (book.systems) are numbered again to match, a dropped
    bar's room going to its neighbour on the line (the review and the before/after check
    box each bar on the original by them). Returns the flagged bar numbers (1-based) as
    they are after."""
    parts = [p.findall("measure") for p in score.findall("part")]
    if not parts:
        return flagged
    n = min(len(ms) for ms in parts)
    drop = [i for i in range(n) if any(ms[i].get(signs.DROP) for ms in parts)]
    gone = set(drop)
    for part, ms in zip(score.findall("part"), parts):
        for i in reversed(drop):
            m = ms[i]
            nxt = next((ms[j] for j in range(i + 1, len(ms)) if j not in gone), None)
            if nxt is not None:
                carried = m.find("attributes")
                if carried is not None:
                    attrs = nxt.find("attributes")
                    if attrs is None:
                        attrs = ET.Element("attributes")
                        nxt.insert(next((k for k, c in enumerate(nxt) if c.tag != "print"), len(nxt)), attrs)
                    have = {c.tag for c in attrs}
                    kids = list(attrs) + [c for c in carried if c.tag not in have]
                    attrs[:] = sorted(kids, key=lambda c: ATTRIBUTE_ORDER.index(c.tag) if c.tag in ATTRIBUTE_ORDER else 99)
                pr = m.find("print")
                if pr is not None and nxt.find("print") is None:
                    nxt.insert(0, pr)
                left = [b for b in m.findall("barline") if b.get("location") == "left"]
                if left and not any(b.get("location") == "left" for b in nxt.findall("barline")):
                    nxt.insert(next((k for k, c in enumerate(nxt) if c.tag not in ("print", "attributes")), len(nxt)), left[0])
                at = next((k for k, c in enumerate(nxt) if c.tag not in ("print", "attributes", "barline")), len(nxt))
                for d in reversed(m.findall("direction")):
                    off = d.find("offset")
                    if off is not None:
                        d.remove(off)
                    nxt.insert(at, d)
            part.remove(m)
    for ms in (p.findall("measure") for p in score.findall("part")):
        for k, m in enumerate(ms, 1):
            m.attrib.pop(signs.DROP, None)
            if drop and (m.get("number") or "").isdigit():
                m.set("number", str(k))
    if drop and book is not None:
        _renumber_columns(book, drop)
    return {f - sum(1 for i in drop if i + 1 < f) for f in flagged if f - 1 not in gone}


def _renumber_columns(book: Book, drop: list[int]):
    """The page's bar columns numbered as the score is after the bars in `drop` (indices as
    the reader numbered them) are taken out. A dropped bar's column joins the next bar on
    its line (a time signature read as a bar at the line's head), else the one before it
    (a courtesy signature at the line's end)."""
    gone = set(drop)
    for system in book.systems:
        stacks = system.stacks
        for k, st in enumerate(stacks):
            if st.measure not in gone:
                continue
            after = next((o for o in stacks[k + 1:] if o.measure not in gone), None)
            before = next((o for o in reversed(stacks[:k]) if o.measure not in gone), None)
            if after is not None:
                after.left = min(after.left, st.left)
            elif before is not None:
                before.right = max(before.right, st.right)
        system.stacks = [st for st in stacks if st.measure not in gone]
        for st in system.stacks:
            st.measure -= sum(1 for i in drop if i < st.measure)
    book.systems = [s for s in book.systems if s.stacks]
    for h in book.heads:
        if h.measure not in gone:
            h.measure -= sum(1 for i in drop if i < h.measure)


def _text_to_played_part(score: ET.Element):
    """Where a bar is silent in one part (a hands-separately exercise: right-hand lines,
    then left-hand lines), move its text (labels, directions) to a part that plays there,
    so it isn't lost when MuseScore hides the empty staff."""
    parts = [p.findall("measure") for p in score.findall("part")]
    if len(parts) < 2:
        return
    for i in range(min(len(ms) for ms in parts)):
        playing = next((ms[i] for ms in parts if not _rests_only(ms[i])), None)
        if playing is None:
            continue
        for ms in parts:
            m = ms[i]
            if m is playing or not _rests_only(m):
                continue
            for d in m.findall("direction"):
                if any((w.text or "").strip() for w in d.iter("words")):
                    m.remove(d)
                    st = d.find("staff")
                    if st is not None:
                        d.remove(st)
                    playing.insert(next((k for k, c in enumerate(playing)
                                         if c.tag in ("note", "harmony", "direction", "backup")), len(playing)), d)


def _drop_text_dynamics(score: ET.Element):
    """Audiveris reads letters as dynamics: the f of "for" on the lyric line, or bits of
    the next system's chord names far below/above a staff. Real dynamics sit near the staff.
    default-y is in tenths from the staff's top line (a staff is 40 tenths tall)."""
    for part in score.findall("part"):
        lyric_y = [float(l.get("default-y")) for l in part.iter("lyric") if l.get("default-y")]
        lyric_y = sorted(lyric_y)[len(lyric_y) // 2] if lyric_y else None
        staves = int(part.findtext(".//attributes/staves", "1"))
        for m in part.findall("measure"):
            for d in m.findall("direction"):
                dyn = d.find(".//dynamics")
                if dyn is None or len(list(d.find("direction-type"))) != 1 or dyn.get("default-y") is None:
                    continue
                y, staff = float(dyn.get("default-y")), int(d.findtext("staff", "1"))
                on_lyrics = lyric_y is not None and staff == 1 and abs(y - lyric_y) <= 12
                if on_lyrics or (staff == staves and y < -80) or (staff == 1 and y > 60):
                    m.remove(d)


DYNAMICS = {"DYNAMICS_" + k.upper(): k for k in ("p", "pp", "ppp", "mp", "mf", "f", "ff", "fff", "sf", "sfz", "fp", "rf", "rfz", "fz", "sfp")}


def _inside(inner: tuple, outer: tuple, slack: int = 3) -> bool:
    cx, cy = inner[0] + inner[2] / 2, inner[1] + inner[3] / 2
    return (outer[0] - slack <= cx <= outer[0] + outer[2] + slack
            and outer[1] - slack <= cy <= outer[1] + outer[3] + slack)


def _drop_symbols_in_text(score: ET.Element, book: Book):
    """A dynamics sign Audiveris found inside a line of text is a letter of that text
    (the "p" in "Play 3 times ad lib.")."""
    parts = score.findall("part")
    for d in book.dynamics:
        if d.measure is None or not any(t.sheet == d.sheet and _inside(d.box, t.box) for t in book.texts):
            continue
        for part in [parts[d.part]] if d.part is not None and d.part < len(parts) else parts:
            measures = part.findall("measure")
            if d.measure >= len(measures):
                continue
            m = measures[d.measure]
            hit = next((el for el in m.findall("direction") if el.find(".//dynamics") is not None
                        and any(c.tag == DYNAMICS.get(d.kind) for c in el.find(".//dynamics"))), None)
            if hit is not None:
                m.remove(hit)
                break


MODE_FIRST = re.compile(r"(?:major|minor|harmonic|melodic|natural)\b", re.I)


def _reread_directions(score: ET.Element, book: Book):
    """Read text directions ("Play 3 times ad lib.") again with the accurate OCR model:
    Audiveris' reading loses words when it mistakes some for symbols."""
    parts = score.findall("part")
    for pi, part in enumerate(parts):
        for mi, m in enumerate(part.findall("measure")):
            # (not the words lyrics.py moved out of the lyric line: those are as printed)
            for w in [w for d in m.iter("direction") if not (d.get("id") or "").startswith("mp-printed")
                      for w in d.iter("words")]:
                old = (w.text or "").strip()
                if len(old) < 3:
                    continue
                if keynames.respace(old) != old:
                    w.text = old = keynames.respace(old)
                marks = [t for t in book.texts if t.measure == mi and t.part == pi and t.text]
                best = max(marks, key=lambda t: difflib.SequenceMatcher(None, t.text, old).ratio(), default=None)
                if best is None or difflib.SequenceMatcher(None, best.text, old).ratio() < 0.6:
                    continue
                new = lyrics.ocr_box(book, best.sheet, best.box)
                x, y, bw, bh = best.box
                if MODE_FIRST.match(old) and not keynames.is_label(new):
                    # "Major" whose key letter was lost (often taken for a dynamic f):
                    # look a little further left for it.
                    wider = lyrics.ocr_box(book, best.sheet, (max(x - 2 * bh, 0), y, bw + 2 * bh, bh))
                    if keynames.is_label(wider) and wider.lower().endswith(old.lower()):
                        w.text = best.text = wider
                        best.box = (max(x - 2 * bh, 0), y, bw + 2 * bh, bh)
                        continue
                new = keynames.respace(new)
                same_letters = new.replace(" ", "") == old.replace(" ", "")
                if ((len(new.split()) >= len(old.split()) or same_letters)
                        and difflib.SequenceMatcher(None, new.lower(), old.lower()).ratio() >= 0.6
                        and (keynames.is_label(new) or not keynames.is_label(old))):
                    w.text = new


def _add_tempo(score: ET.Element, book: Book):
    """Turn a tempo text ("a tempo = 80", the note glyph lost to OCR) into a metronome mark
    that MuseScore shows and plays. In compound meter (6/8...) the beat is a dotted quarter; in 3/8 an eighth."""
    parts = score.findall("part")
    if not parts:
        return
    measures = parts[0].findall("measure")
    marks = []
    for t in book.texts:
        mt = re.search(r"=\s*(\d{2,3})\b", t.text)
        if not mt or not 30 <= int(mt.group(1)) <= 260:
            continue
        # Text between two systems belongs to the one below it.
        below = [s for s in book.systems if s.sheet == t.sheet and s.staves[0][0] > t.box[1] + t.box[3]]
        if not below:
            continue
        system = min(below, key=lambda s: s.staves[0][0])
        cx = t.box[0] + t.box[2] / 2
        stack = next((st for st in system.stacks if st.left <= cx < st.right), system.stacks[0])
        marks.append((stack.measure, int(mt.group(1))))
    state = {"div": 1, "time": Fraction(3, 4)}
    meters = []
    for m in measures:
        _measure_len(m, state)
        meters.append(state.get("meter", (3, 4)))
    for mi, bpm in sorted(set(marks)):
        if mi >= len(measures):
            continue
        beats, unit = meters[mi]
        dotted = unit == 8 and beats % 3 == 0 and beats > 3
        eighth = unit == 8 and not dotted  # 3/8, 5/8, 7/8 are counted in eighths
        d = ET.Element("direction", {"placement": "above"})
        met = ET.SubElement(ET.SubElement(d, "direction-type"), "metronome")
        ET.SubElement(met, "beat-unit").text = "eighth" if eighth else "quarter"
        if dotted:
            ET.SubElement(met, "beat-unit-dot")
        ET.SubElement(met, "per-minute").text = str(bpm)
        ET.SubElement(d, "sound", {"tempo": str(round(bpm * (1.5 if dotted else 0.5 if eighth else 1), 2))})
        m = measures[mi]
        first = next((i for i, c in enumerate(m) if c.tag in ("note", "harmony", "direction")), len(m))
        m.insert(first, d)
    if marks and min(marks)[0] > 0:
        # Before the first mark, play at that tempo too, not MuseScore's default 120.
        mi, bpm = min(marks)
        beats, unit = meters[mi]
        tempo = bpm * (1.5 if unit == 8 and beats % 3 == 0 and beats > 3 else 0.5 if unit == 8 else 1)
        d = ET.Element("direction")
        ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = ""
        ET.SubElement(d, "sound", {"tempo": str(round(tempo, 2))})
        m0 = measures[0]
        m0.insert(next((i for i, c in enumerate(m0) if c.tag in ("note", "harmony", "direction")), len(m0)), d)


def _repeat_counts(score: ET.Element):
    """"Play 3 times" before a repeat sign: make the repeat play that many times."""
    parts = score.findall("part")
    if not parts:
        return
    measures = parts[0].findall("measure")
    for mi, m in enumerate(measures):
        for w in m.iter("words"):
            mt = re.search(r"(?:play|repeat)\s+(\d+)\s*(?:x|times)|(\d+)\s*x\b", w.text or "", re.I)
            if not mt:
                continue
            times = mt.group(1) or mt.group(2)
            end = next((k for k in range(mi, len(measures))
                        if measures[k].find(".//repeat[@direction='backward']") is not None), None)
            if end is None:
                continue
            for p in parts:
                pm = p.findall("measure")
                if end < len(pm):
                    for r in pm[end].iter("repeat"):
                        if r.get("direction") == "backward":
                            r.set("times", times)


def _is_chordlike(text: str) -> bool:
    t = text.strip()
    return bool(re.fullmatch(r"N\.?C\.?", t) or CHORD_RE.match(t))


# ------------------------------------------------------------------ harmony

STEPS = "CDEFGAB"
KINDS = {  # suffix (quality + plain extension) -> MusicXML kind
    "": "major", "m": "minor", "min": "minor", "7": "dominant", "maj7": "major-seventh",
    "m7": "minor-seventh", "dim": "diminished", "o": "diminished", "dim7": "diminished-seventh",
    "o7": "diminished-seventh", "aug": "augmented", "+": "augmented", "7aug": "augmented-seventh",
    "aug7": "augmented-seventh", "+7": "augmented-seventh", "m7b5": "half-diminished",
    "6": "major-sixth", "m6": "minor-sixth", "9": "dominant-ninth", "maj9": "major-ninth",
    "m9": "minor-ninth", "11": "dominant-11th", "m11": "minor-11th", "13": "dominant-13th",
    "maj13": "major-13th", "m13": "minor-13th", "sus4": "suspended-fourth", "sus": "suspended-fourth",
    "sus2": "suspended-second", "5": "power", "69": "major-sixth", "6/9": "major-sixth",
}


WHOLE_KINDS = {"m7b5": "half-diminished", "7aug": "augmented-seventh", "aug7": "augmented-seventh",
               "+7": "augmented-seventh", "7#5": "augmented-seventh", "dim7": "diminished-seventh",
               "o7": "diminished-seventh", "mmaj7": "major-minor"}


def _alter(acc: str) -> int:
    return {"#": 1, "b": -1}.get(acc, 0)


def harmony(text: str) -> ET.Element:
    h = ET.Element("harmony", {"print-frame": "no"})
    if text == "N.C.":
        r = ET.SubElement(h, "root")
        ET.SubElement(r, "root-step", {"text": ""}).text = "C"
        ET.SubElement(h, "kind", {"text": "N.C."}).text = "none"
        return h
    m = CHORD_RE.match(text)
    r = ET.SubElement(h, "root")
    ET.SubElement(r, "root-step").text = m.group("r")
    if m.group("a"):
        ET.SubElement(r, "root-alter").text = str(_alter(m.group("a")))
    q, e = m.group("q") or "", m.group("e") or ""
    suffix = q + e
    if suffix in WHOLE_KINDS:  # one MusicXML kind covers the whole suffix
        kind, text, degrees = WHOLE_KINDS[suffix], suffix, []
    else:
        # Plain part -> kind; altered/added tones (b9, #11, add9) -> <degree>. The kind text
        # holds only the plain part: MuseScore prints text + degrees when it has no exact
        # chord-list match, so a full "7b9" text would come out as "7b9b9".
        plain = re.match(r"(?:6/?9|13|11|9|7|6|5|4|2)?(?:aug|sus[24]?)?", e).group(0)
        kind, text = KINDS.get(q + plain) or KINDS.get(q) or "major", q + plain
        degrees = re.findall(r"([#b]|add)(\d+)", e[len(plain):])
        if plain in ("69", "6/9"):
            degrees.append(("add", "9"))
    ET.SubElement(h, "kind", {"text": text}).text = kind
    if m.group("br"):
        b = ET.SubElement(h, "bass")
        ET.SubElement(b, "bass-step").text = m.group("br")
        if m.group("ba"):
            ET.SubElement(b, "bass-alter").text = str(_alter(m.group("ba")))
    for acc, num in degrees:
        d = ET.SubElement(h, "degree")
        ET.SubElement(d, "degree-value").text = num
        ET.SubElement(d, "degree-alter").text = str(_alter(acc))
        ET.SubElement(d, "degree-type").text = "alter" if num == "5" and acc != "add" else "add"
    return h


def _set_harmony(score: ET.Element, chords: list[Chord]):
    for part in score.findall("part"):
        for m in part.findall("measure"):
            for h in m.findall("harmony"):
                m.remove(h)
    if not chords:
        return
    part = score.findall("part")[0]
    measures = part.findall("measure")
    state = {"div": 1, "time": Fraction(3, 4)}
    divs = []
    for m in measures:
        _measure_len(m, state)
        divs.append(state["div"])
    for c in sorted(chords, key=lambda c: (c.measure, c.offset), reverse=True):
        if not 0 <= c.measure < len(measures):
            continue
        m = measures[c.measure]
        at = int(c.offset * 4 * divs[c.measure])
        voices = _voices(m)
        if not voices:
            continue
        notes = voices[min(voices)]  # top staff, first voice
        onset, note = next(((o, n) for o, n in notes if o >= at), notes[-1])
        h = harmony(c.text)
        if onset != at:
            ET.SubElement(h, "offset").text = str(at - onset)
        m.insert(list(m).index(note), h)
