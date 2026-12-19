"""A score's words other than its lyrics, for our own reader: the title and byline over the
first page's music, words over, between and under the staves (a tempo, "rit.", "dolce",
"D.C. al Fine", a scale's key) and dynamics.

The words: on a born-digital page the PDF's own letters, in rows by their middles, a row
parted where its words stand far apart; on a picture our OCR's, over rows of ink with the
music's strokes taken out (as reader/words.py reads lyrics), and only where they are sure
and a music word is among them or every one is a word the dictionary knows. A row the
lyrics took, chord names, numbers (fingering, bar numbers, tuplets) and words left of a
line's first bar (its instrument) are passed over. Over the first system of page 1 a row is
a page credit (fixup keeps its title, subtitle and byline, as it does Audiveris's); over
another page's first system or under its last it is a running head or a footer; anywhere
else a direction on the nearest staff, in the bar where it starts, before the note nearest
it. Each goes into book.texts as well, for fixup's steps after (a tempo's "= 80", a key's
name kept over its line).

Dynamics: the detector's (or the PDF's) signs p m f r s z n, run together where they stand
side by side (m f: mf), and the SMuFL signs for whole dynamics; near a staff, on no lyric
row and in no line of words. Each a direction on the staff it stands nearest, before the
note nearest it, and in book.dynamics.

OWN_TEXTS=0, OWN_DYNAMICS=0: none."""
import os
import re
import unicodedata
import xml.etree.ElementTree as ET

import numpy as np

TEXTS = os.environ.get("OWN_TEXTS", "1") != "0"
DYNAMICS = os.environ.get("OWN_DYNAMICS", "1") != "0"
DYN_SURE = float(os.environ.get("OWN_DYN_SURE", "0.5"))
OCR_SURE = float(os.environ.get("OWN_TEXT_OCR_SURE", "75"))
LETTERS = {0xE520: "p", 0xE521: "m", 0xE522: "f", 0xE523: "r", 0xE524: "s", 0xE525: "z", 0xE526: "n"}
WHOLE = dict(zip(range(0xE527, 0xE53E), (
    "pppppp", "ppppp", "pppp", "ppp", "pp", "mp", "mf", "pf", "ff", "fff", "ffff", "fffff", "ffffff",
    "fp", "fz", "sf", "sfp", "sfpp", "sfz", "sfzp", "sffz", "rf", "rfz")))
# (MusicXML's own dynamics elements; a lone "n", "r", "s" or "z" is a misreading more likely)
MUSICXML = {"p", "pp", "ppp", "pppp", "ppppp", "pppppp", "f", "ff", "fff", "ffff", "fffff", "ffffff", "mp", "mf",
            "sf", "sfp", "sfpp", "fp", "rf", "rfz", "sfz", "sffz", "fz", "pf", "sfzp"}
# Words a score uses for tempo, expression and form (a picture's words are kept with one of
# these, or every word known to the dictionary and read surely).
TERMS = set("""rit ritard ritardando riten ritenuto rall rallentando accel accelerando cresc crescendo dim
dimin diminuendo decresc decrescendo tempo poco più piu meno molto sempre subito dolce legato staccato
espr espress espressivo cantabile con moto senza sostenuto sost ten tenuto marcato marc simile sim fine
coda dc ds segno andante andantino allegro allegretto moderato adagio lento largo larghetto presto
prestissimo vivace vivo grave maestoso animato agitato tranquillo leggiero leggero morendo smorz smorzando
calando perdendosi rubato pesante risoluto misterioso mosso assai ma non troppo quasi primo tempo
giocoso grazioso scherzando sotto voce mezza piano forte pianissimo fortissimo
slowly slow moderately gently freely lively fast brightly steady swing rock ballad feel feeling with
expression rubato
langsam mässig massig ruhig bewegt lebhaft innig zart sehr nicht zu schnell etwas mit ausdruck
lent modéré modere très tres doux animé anime cédez cedez retenu en dehors un peu plus moins vif""".split())


def add(book, pages, line_notes, parts, root) -> int:
    """Titles, words and dynamics into the score (root, and parts: its part elements), as
    the module says; the number placed."""
    import omr
    first = {}   # (a chord's notes: its first, before which a direction goes)
    for part in parts:
        for m in part.findall("measure"):
            lead = None
            for n in m.findall("note"):
                if n.find("chord") is None:
                    lead = n
                first[id(n)] = lead if lead is not None else n
    rows = getattr(book, "lyric_rows", [])
    placed, boxes = 0, {}
    if TEXTS:
        for page in range(len(pages)):
            systems = [sy for sy in book.systems if sy.sheet == page + 1 and sy.stacks]
            if not systems:
                continue
            il = float(np.median([sy.interline for sy in systems]))
            for text, box, size, italic in _items(book, pages, page, systems, il):
                x0, y0, x1, y1 = box
                cy = (y0 + y1) / 2
                if any(s == page + 1 and a - 0.2 * il <= cy <= b + 0.2 * il for s, a, b in rows):
                    continue   # (a lyric line's)
                if re.search(r"=\s*\d{2,3}\b", text):   # (a tempo, its note sign not a letter: fixup's _add_tempo)
                    book.texts.append(omr.Mark(page + 1, None, None, "Direction", text, (x0, y0, x1 - x0, y1 - y0)))
                if _chordlike(text) or len(text.split()) > 10:
                    continue
                dyn = text.strip() in MUSICXML   # (a dynamic set in a text font)
                if not dyn and not re.search(r"[^\W\d_]{2}", text):
                    continue
                top = min(sy.staves[0][0] for sy in systems)
                bottom = max(sy.staves[-1][1] for sy in systems)
                # (a tempo or expression just over a page's first system is its first bar's)
                near = y1 >= top - 5 * il and any(re.sub(r"[^\w]", "", w.lower()) in TERMS for w in text.split())
                if y1 < top - 0.8 * il and not near:
                    if page == 0 and not dyn:
                        _credit(root, text, box, size, pages[0].shape)
                        book.texts.append(omr.Mark(1, None, None, "Credit", text, (x0, y0, x1 - x0, y1 - y0)))
                        placed += 1
                    continue   # (on a later page: its running head)
                if y0 > bottom + 6 * il:
                    continue   # (a footer: copyright, a page number)
                sy, k = _staff_near(systems, cy)
                if sy is None or x1 < sy.stacks[0].left:
                    continue   # (left of the line: its instrument's name)
                d = ET.Element("direction", placement="above" if cy < sy.staves[k][0] else "below")
                if dyn:
                    ET.SubElement(ET.SubElement(ET.SubElement(d, "direction-type"), "dynamics"), text.strip())
                else:
                    w = ET.SubElement(ET.SubElement(d, "direction-type"), "words")
                    w.text = text
                    if italic:
                        w.set("font-style", "italic")
                st = _place(sy, k, x0, d, parts, line_notes, first, il)
                if st is not None:
                    boxes.setdefault(page, []).append(box)
                    pi = sy.staff_parts[k][0]
                    book.texts.append(omr.Mark(page + 1, st.measure, pi, "Direction", text, (x0, y0, x1 - x0, y1 - y0)))
                    placed += 1
    if DYNAMICS:
        for page, found in sorted(book._found.items()):
            systems = [sy for sy in book.systems if sy.sheet == page + 1 and sy.stacks]
            if found is None or not systems:
                continue
            for text, box in _dynamics(found):
                x0, y0, x1, y1 = box
                cy = (y0 + y1) / 2
                sy, k = _staff_near(systems, cy)
                if sy is None:
                    continue
                il = sy.interline
                t, b = sy.staves[0][0], sy.staves[-1][1]
                if not t - 3.5 * il <= cy <= b + 4.5 * il:
                    continue
                if any(s == page + 1 and a - 0.3 * il <= cy <= b_ + 0.3 * il for s, a, b_ in rows):
                    continue   # (letters of a lyric line)
                if any(bx[0] - 0.3 * il <= (x0 + x1) / 2 <= bx[2] + 0.3 * il and bx[1] - 0.3 * il <= cy <= bx[3] + 0.3 * il
                       for bx in boxes.get(page, [])):
                    continue   # (letters of words)
                d = ET.Element("direction", placement="above" if cy < sy.staves[k][0] else "below")
                dyn = ET.SubElement(ET.SubElement(d, "direction-type"), "dynamics")
                ET.SubElement(dyn, text)
                st = _place(sy, k, x0, d, parts, line_notes, first, il)
                if st is not None:
                    book.dynamics.append(omr.Mark(page + 1, st.measure, sy.staff_parts[k][0], "DYNAMICS_" + text.upper(), "",
                                                  (x0, y0, x1 - x0, y1 - y0)))
                    placed += 1
    return placed


def _chordlike(text: str) -> bool:
    import chords
    words = text.replace("♭", "b").replace("♯", "#").split()
    return bool(words) and all(chords.CHORD_RE.match(w) or w in ("N.C.", "NC", "N.C") for w in words)


def _staff_near(systems, y):
    """(system, staff index) of the staff line nearest the height y, if within 6 spaces."""
    best = None
    for sy in systems:
        il = sy.interline
        for k, (t, b) in enumerate(sy.staves):
            d = 0 if t <= y <= b else min(abs(y - t), abs(y - b))
            if d <= 6 * il and (best is None or d < best[0]):
                best = (d, sy, k)
    return (best[1], best[2]) if best else (None, None)


def _place(sy, k, x, d, parts, line_notes, first, il):
    """The direction d into the bar of system sy at x, on staff k's part (and its staff
    number there, the part having two), before the chord nearest x on it, at or after it; at
    the bar's start if the staff has no note there. The stack, or None."""
    st = next((s for s in sy.stacks if s.left <= x < s.right), None)
    if st is None:
        st = sy.stacks[0] if x < sy.stacks[0].left else None
    if st is None or k >= len(sy.staff_parts):
        return None
    pi, sn = sy.staff_parts[k]
    if pi >= len(parts):
        return None
    ms = parts[pi].findall("measure")
    if st.measure is None or st.measure >= len(ms):
        return None
    m = ms[st.measure]
    if sum(1 for p_, _ in sy.staff_parts if p_ == pi) > 1 or sn > 1:
        ET.SubElement(d, "staff").text = str(sn)
    notes = [(abs((h[0] + h[2]) / 2 - x) + (0 if (h[0] + h[2]) / 2 >= x - 0.5 * il else 2 * il), n)
             for key, h, n, _ in line_notes.get(id(sy), []) if key == (pi, sn) and st.left <= (h[0] + h[2]) / 2 < st.right]
    kids = list(m)
    if notes:
        n = first.get(id(min(notes, key=lambda t: t[0])[1]))
        if n is not None and n in kids:
            m.insert(kids.index(n), d)
            return st
    at = next((i for i, c in enumerate(kids) if c.tag in ("note", "backup", "forward", "direction")), len(kids))
    m.insert(at, d)
    return st


def _credit(root, text, box, size, shape):
    """A page-1 credit as Audiveris writes one: its words, where they stand (tenths from the
    page's bottom left) and their size in points."""
    x0, y0, x1, y1 = box
    h = shape[0]
    c = ET.Element("credit", page="1")
    cw = ET.SubElement(c, "credit-words", {"default-x": str(round(x0)), "default-y": str(round(h - y1)),
                                           "font-size": str(round(size, 1)), "justify": "left", "valign": "bottom"})
    cw.text = text
    pl = root.find("part-list")
    root.insert(list(root).index(pl) if pl is not None else 0, c)


def _items(book, pages, page, systems, il):
    """The page's rows of words, each parted where its words stand far apart: (text, box,
    size in points, italic)."""
    import omr
    text = getattr(book, "text", None)
    if text is not None and text.chars.get(page):
        return _pdf_items(text.chars[page], omr.DPI)
    return _ocr_items(book, pages, page, systems, il)


def _pdf_items(cs, dpi):
    from reader import words
    if not cs:
        return []
    h = sorted(c[3] - c[1] for c in cs)[len(cs) // 2]
    rows = []
    for c in sorted(cs, key=lambda c: (c[1] + c[3]) / 2):
        y = (c[1] + c[3]) / 2
        hit = next((r for r in reversed(rows[-6:]) if abs(y - r[0]) <= 0.45 * max(c[3] - c[1], r[2])), None)
        if hit is not None:
            hit[1].append(c)
            hit[0] = sum((d[1] + d[3]) / 2 for d in hit[1]) / len(hit[1])
        else:
            rows.append([y, [c], c[3] - c[1]])
    out = []
    for _, letters, _ in rows:
        run = words._runs(letters)
        if not run:
            continue
        size = sorted(c[3] - c[1] for c in letters)[len(letters) // 2]
        group = [run[0]]
        for w in run[1:] + [None]:
            if w is not None and w[1] - group[-1][2] <= 1.5 * size:
                group.append(w)
                continue
            ls = [c for c in letters if group[0][1] - 1 <= c[0] and c[2] <= group[-1][2] + 1]
            if ls:
                box = (group[0][1], min(c[1] for c in ls), group[-1][2], max(c[3] for c in ls))
                t = unicodedata.normalize("NFC", " ".join(g[0] for g in group))
                hh = sorted(c[3] - c[1] for c in ls)[len(ls) // 2]
                out.append((t, box, hh * 72 / dpi * 1.4, sum(g[3] for g in group) > len(group) / 2))
            if w is not None:
                group = [w]
    return out


def _ocr_items(book, pages, page, systems, il):
    """On a picture: rows of ink over page 1's first system (the title's, up to four spaces
    tall), over each system and between and under its staves, the music's strokes out, read
    by our OCR."""
    from reader import words
    import lyrics, omr
    g = pages[page]
    W = g.shape[1]
    bands = []
    first = min(systems, key=lambda s: s.staves[0][0])
    if page == 0:
        bands.append(((0, 0, W, first.staves[0][0] - 1.2 * il), 8.0))
    for sy in systems:
        x0, x1 = sy.stacks[0].left - 2 * il, sy.stacks[-1].right + il
        t = sy.staves[0][0]
        above = [o.staves[-1][1] for o in systems if o.staves[-1][1] < t]
        bands.append(((x0, max(above + [t - 5 * il]) + 0.5 * il, x1, t - 0.6 * il), 3.0))
        for k in range(len(sy.staves)):
            b = sy.staves[k][1]
            nxt = sy.staves[k + 1][0] if k + 1 < len(sy.staves) else b + 5 * il
            bands.append(((x0, b + 0.6 * il, x1, nxt - 0.6 * il), 3.0))
    out, seen = [], set()
    for (x0, y0, x1, y1), tallest in bands:
        x0, y0, x1, y1 = (int(round(v)) for v in (max(x0, 0), max(y0, 0), min(x1, W), min(y1, g.shape[0])))
        if x1 - x0 < 3 * il or y1 - y0 < 0.8 * il:
            continue
        ink = g[y0:y1, x0:x1] < 128
        found = book._found.get(page)
        if found is not None:
            c = found.cell
            for name in words.MUSIC_MASKS:
                mk = found.masks.get(name)
                if mk is None:
                    continue
                sub = mk[int(y0 * c):int(np.ceil(y1 * c)), int(x0 * c):int(np.ceil(x1 * c))] > 0
                if sub.size:
                    big = np.kron(sub, np.ones((int(np.ceil(1 / c)), int(np.ceil(1 / c))), bool))[:ink.shape[0], :ink.shape[1]]
                    ink[:big.shape[0], :big.shape[1]] &= ~big
        on = ink.sum(1) > max(3, 0.004 * ink.shape[1])
        y = 0
        while y < len(on):
            if not on[y]:
                y += 1
                continue
            start = y
            while y < len(on) and on[y]:
                y += 1
            h = y - start
            if not 0.7 * il <= h <= tallest * il:
                continue
            box = (x0, y0 + start - int(0.3 * h), x1, y0 + y + int(0.2 * h))
            if (y0 + start, y0 + y) in seen:   # (a row two bands share: read once)
                continue
            seen.add((y0 + start, y0 + y))
            got = [(t, a, b, conf) for t, a, b, conf in words._ocr_line(book, page + 1, box) if re.search(r"[^\W\d_]", t)]
            group = []
            for wd in got + [None]:
                if wd is not None and (not group or wd[1] - group[-1][2] <= 2.0 * h):
                    group.append(wd)
                    continue
                if group:
                    norm = [re.sub(r"[^\w]", "", t.lower()) for t, _, _, _ in group]
                    sure = all(conf >= OCR_SURE for *_, conf in group)
                    music = any(n in TERMS for n in norm)
                    known = all(lyrics.is_word(t.strip(".,;:!?()")) for t, _, _, _ in group)
                    # (over page 1's music, a title or a name, words read very surely, known or not)
                    title = page == 0 and tallest > 3 and all(conf >= 90 for *_, conf in group) and sum(map(len, norm)) >= 4
                    if (music and min(conf for *_, conf in group) >= 50) or (sure and known and len(group) >= 2) or title:
                        out.append((" ".join(t for t, _, _, _ in group), (group[0][1], box[1], group[-1][2], box[3]),
                                    h * 72 / omr.DPI * 1.4, False))
                group = [wd] if wd is not None else []
    return out


def _dynamics(found):
    """The page's dynamics: (text, box) of each run of dynamics letters standing side by side."""
    signs = sorted((g for g in found.signs if (g[4] in LETTERS or g[4] in WHOLE) and g[5] >= DYN_SURE), key=lambda g: g[0])
    runs = []
    for g in signs:
        h = g[3] - g[1]
        cy = (g[1] + g[3]) / 2
        hit = next((r for r in runs if abs(r[1] - cy) <= 0.5 * h and 0 <= g[0] - r[0][-1][2] <= 0.6 * h), None)
        if hit is not None:
            hit[0].append(g)
        else:
            runs.append([[g], cy])
    out = []
    for gs, _ in runs:
        text = "".join(LETTERS.get(g[4]) or WHOLE[g[4]] for g in gs)
        if text in MUSICXML:
            out.append((text, (min(g[0] for g in gs), min(g[1] for g in gs), max(g[2] for g in gs), max(g[3] for g in gs))))
    return out
