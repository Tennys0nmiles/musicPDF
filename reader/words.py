"""A song's words, for our own reader: the lyric lines under a staff, each word on its note.

Under each staff, the lines of text in the band before the next staff (or line) are looked
at, top to bottom: on a born-digital page the PDF's own letters, on a picture our OCR's
words (confident dictionary words only, as lyrics.py keeps them), over a row of ink with
the music (stems, beams, ledger lines, slurs) taken out. A line is a verse when most of its
words stand under a note of the staff above it, as sung syllables do and performance words
("cresc.", "dolce") do not; a line in italics (a translation, sung to the same notes) needs
four such words. Each of its words goes on the nearest note, verse 1, 2, ... in the order
the lines come. A syllable's hyphen joins it to the next (begin, middle, end).
"""
import os, re, sys
import xml.etree.ElementTree as ET

import numpy as np

HYPHENS = "-_‐‑‒–—―"
OCR_SURE = float(os.environ.get("OWN_WORDS_OCR_SURE", "70"))   # (a word no dictionary knows: how sure the OCR must be)
MUSIC_MASKS = ("staffLine", "ledgerLine", "stem", "beam", "slurTie", "barline")


def add(book, pages, line_notes, parts) -> int:
    """Lyrics into the notes of line_notes (per system id: ((part, staff), head, note, at));
    the number of words placed."""
    first = {}   # (a chord's notes: its first, which MusicXML gives the words)
    for part in parts:
        for m in part.findall("measure"):
            lead = None
            for n in m.findall("note"):
                if n.find("chord") is None:
                    lead = n
                first[id(n)] = lead if lead is not None else n
    placed = 0
    book.lyric_rows = []
    for si, sy in enumerate(book.systems):
        notes = line_notes.get(id(sy), [])
        if not notes or not sy.staff_parts:
            continue
        for k, (t, b) in enumerate(sy.staves):
            if k >= len(sy.staff_parts):
                continue
            key = sy.staff_parts[k]
            heads = [(h, n) for key_, h, n, _ in notes if key_ == key and h is not None]
            if len(heads) < 3:
                continue
            il = (b - t) / 4
            below = [st for st, _ in sy.staves if st > b]
            if below:
                y1 = min(below) - 0.6 * il
            else:
                nxt = [o.staves[0][0] for o in book.systems if o.sheet == sy.sheet and o.staves[0][0] > b]
                y1 = min(nxt + [b + 10 * il]) - 1.5 * il
            band = (sy.stacks[0].left - 3 * il, b + 0.8 * il, sy.stacks[-1].right + il, y1)
            if band[3] - band[1] < 1.5 * il:
                continue
            verse = 0
            for words, italic, rows in _lines(book, pages, sy.sheet - 1, band, il):
                words = _parted(words, heads, il)
                hits = [(w, _nearest(heads, w, il)) for w in words]
                if os.environ.get("OWN_WORDS_TRACE"):
                    print("WORDS", sy.sheet, k, [round(v) for v in band], [(w[0], round(w[1]), h is not None) for w, h in hits], file=sys.stderr)
                if len(words) < (4 if italic else 2) or sum(h is not None for _, h in hits) < max(2, 0.7 * len(words)):
                    continue
                verse += 1
                book.lyric_rows.append((sy.sheet, rows[0], rows[1]))   # (for reader/texts.py: no title or dynamics in it)
                for (text, a, b_, kind), hit in hits:
                    if hit is None:
                        continue
                    note = first.get(id(hit[1]), hit[1])
                    if any(ly.get("number") == str(verse) for ly in note.findall("lyric")):
                        continue
                    ly = ET.SubElement(note, "lyric", number=str(verse))
                    ET.SubElement(ly, "syllabic").text = kind
                    ET.SubElement(ly, "text").text = text
                    placed += 1
    return placed


def _nearest(heads, word, il):
    """The (head, note) the word stands under: its letters over or beside the head's middle."""
    _, a, b, _ = word
    best = None
    for h, n in heads:
        x = (h[0] + h[2]) / 2
        d = 0 if a <= x <= b else min(abs(x - a), abs(x - b))
        if d <= 1.0 * il and (best is None or d < best[0]):
            best = (d, (h, n))
    return best[1] if best else None


def _syllables(words):
    """(text, left, right, syllabic) from (text, left, right) with hyphens kept on the text
    or standing alone between words."""
    out = []
    for k, (t, a, b, *ls) in enumerate(words):
        core = t.strip(HYPHENS)
        if not core or not re.search(r"[^\W\d_]", core):
            continue
        before = t[0] in HYPHENS or (k > 0 and words[k - 1][0][-1:] in HYPHENS)
        after = t[-1] in HYPHENS or (k + 1 < len(words) and words[k + 1][0][:1] in HYPHENS)
        letters = [x for x in ls[0] if x[0] not in HYPHENS] if ls and ls[0] else None
        out.append((core, a, b, {(False, False): "single", (False, True): "begin",
                                 (True, True): "middle", (True, False): "end"}[before, after], letters))
    return out


def _parted(words, heads, il):
    """A word over two notes or more is two syllables or more run together ("row" and "beau"
    set close): cut at the widest gap between letters between each two notes' middles, where
    that gap stands out from the word's others (a long syllable over a quick run is not cut)."""
    xs = sorted((h[0] + h[2]) / 2 for h, _ in heads)
    out = []
    for w in words:
        text, a, b, kind, letters = (*w, None)[:5]
        inside = [x for x in xs if a + 0.2 * il < x < b - 0.2 * il]
        if not letters or len(inside) < 2 or len(letters) < 2 or len(letters) != len(text):
            out.append((text, a, b, kind))
            continue
        gaps = [(letters[i][1] - letters[i - 1][2], i) for i in range(1, len(letters))]
        usual = sorted(g for g, _ in gaps)[len(gaps) // 2]
        cuts = set()
        for x1, x2 in zip(inside, inside[1:]):
            between = [(g, i) for g, i in gaps if x1 < (letters[i - 1][2] + letters[i][1]) / 2 < x2]
            if between:
                g, i = max(between)
                if g > 1.5 * usual + 0.02 * il:
                    cuts.add(i)
        if not cuts:
            out.append((text, a, b, kind))
            continue
        edges = [0, *sorted(cuts), len(letters)]
        for i, j in zip(edges, edges[1:]):
            out.append(("".join(x[0] for x in letters[i:j]), letters[i][1], letters[j - 1][2], "single"))
    return out


def _lines(book, pages, page, band, il):
    """The band's lines of words, top to bottom: (words, in italics, (top, bottom))."""
    x0, y0, x1, y1 = band
    text = getattr(book, "text", None)
    if text is not None and text.chars.get(page):
        cs = [c for c in text.chars[page] if x0 <= (c[0] + c[2]) / 2 <= x1 and y0 <= (c[1] + c[3]) / 2 <= y1]
        if not cs:
            return []
        # (lines by their letters' middles, top to bottom: a capital or a descender stands a
        # little off its line's middle, the next line a whole line off)
        h = sorted(c[3] - c[1] for c in cs)[len(cs) // 2]
        rows: list[list] = []   # [middle, letters]
        for c in sorted(cs, key=lambda c: (c[1] + c[3]) / 2):
            y = (c[1] + c[3]) / 2
            if rows and y - rows[-1][0] <= 0.45 * h:
                rows[-1][1].append(c)
                rows[-1][0] = sum((d[1] + d[3]) / 2 for d in rows[-1][1]) / len(rows[-1][1])
            else:
                rows.append([y, [c]])
        out = []
        for _, letters in rows:
            run = _runs(letters)
            words = [(t, a, b, ls) for t, a, b, italic, ls in run]
            # (italic: a translation sung to the same notes, or performance words, "cresc.")
            out.append((_syllables(words), sum(w[3] for w in run) > len(run) / 2,
                        (min(c[1] for c in letters), max(c[3] for c in letters))))
        return out
    return _ocr_lines(book, pages, page, band, il)


def _runs(cs):
    """A line's letters as words, with their letters: apart where the PDF writes a space or
    where letters stand well apart (a lyric font may set a word's letters a quarter of their
    height apart: Feeling Good's "high"). Syllables closer than that are parted by the notes
    they stand under (`_parted`)."""
    import pdftext, unicodedata
    cs = sorted(cs, key=lambda c: (c[0] + c[2]) / 2)
    if not cs:
        return []
    height = sorted(c[3] - c[1] for c in cs)[len(cs) // 2]
    words, prev = [], None
    for c in cs:
        if prev is not None and pdftext._accent(c[4]):
            words[-1][0] += pdftext.COMBINING.get(c[4], c[4])
            continue
        if prev is None or c[6] or c[0] - prev[2] > 0.3 * height:
            words.append([c[4], c[0], c[2], c[8], [(c[4], c[0], c[2])]])
        else:
            words[-1][0] += c[4]
            words[-1][2] = c[2]
            words[-1][3] = words[-1][3] and c[8]
            words[-1][4].append((c[4], c[0], c[2]))
        prev = c
    return [(unicodedata.normalize("NFC", t), a, b, it, letters) for t, a, b, it, letters in words]


def _ocr_lines(book, pages, page, band, il):
    import lyrics
    x0, y0, x1, y1 = (int(round(v)) for v in band)
    g = pages[page]
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, g.shape[1]), min(y1, g.shape[0])
    if x1 - x0 < 4 * il or y1 - y0 < 1.5 * il:
        return []
    ink = g[y0:y1, x0:x1] < 128
    found = book._found.get(page)
    if found is not None:
        # (the music's strokes out: what is left in the band is text, dynamics, heads)
        c = found.cell
        for name in MUSIC_MASKS:
            m = found.masks.get(name)
            if m is None:
                continue
            sub = m[int(y0 * c):int(np.ceil(y1 * c)), int(x0 * c):int(np.ceil(x1 * c))] > 0
            if sub.size:
                big = np.kron(sub, np.ones((int(np.ceil(1 / c)), int(np.ceil(1 / c))), bool))[:ink.shape[0], :ink.shape[1]]
                ink[:big.shape[0], :big.shape[1]] &= ~big
    rows = ink.sum(1) > max(3, 0.004 * ink.shape[1])
    out, y = [], 0
    while y < len(rows):
        if not rows[y]:
            y += 1
            continue
        start = y
        while y < len(rows) and rows[y]:
            y += 1
        h = y - start
        if 0.8 * il <= h <= 3.5 * il:
            box = (x0, y0 + start - int(0.3 * h), x1, y0 + y + int(0.2 * h))
            # (a sung line is syllables, few of them dictionary words, and in any language:
            # a word read surely enough is kept, and the notes over the line decide if it is
            # sung; a word lyrics.py's dictionary knows may be read less surely)
            words = []
            for text, a, b, conf in _ocr_line(book, page + 1, box):
                core = re.sub(r"[_\-—–|]+$", "", re.sub(r"^[_\-—–|]+", "", text))
                if not re.search(r"[^\W\d_]", core) or conf < (50 if lyrics.is_word(core) else OCR_SURE):
                    continue
                kind = {(False, False): "single", (False, True): "begin", (True, True): "middle",
                        (True, False): "end"}[text[:1] in HYPHENS, text[-1:] in HYPHENS]
                words.append((core, a, b, kind))
            out.append((words, False, (box[1], box[3])))
    return out


def _ocr_line(book, sheet, box):
    """lyrics._ocr_line's words, a word read with a digit in it read again without one: no
    sung syllable has one ("1rein" for "mein", "s1ch" for "sich")."""
    import unicodedata
    import lyrics, ocr
    x0, y0, x1, y1 = box
    crop = book.pages[sheet - 1][max(y0, 0):y1, max(x0, 0):x1]
    if crop.size == 0:
        return []
    out = []
    for w in ocr.read_line(crop):
        text = lyrics._word(w)
        if re.search(r"\d", text):
            text = ocr.best([w], lambda t: not re.search(r"\d", t)) or text
        out.append((unicodedata.normalize("NFKC", text), w.x0 + max(x0, 0), w.x1 + max(x0, 0), 100 * w.confidence))
    return out
