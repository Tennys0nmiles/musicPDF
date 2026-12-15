"""Repair lyrics in Audiveris MusicXML.

Audiveris gets most syllables right but:
- files the "___" line after a held syllable as a hyphen, gluing "high," to the
  next word ("high,-you"); the two differ in height: a hyphen sits at mid-letter
  height, an extender lies on the baseline;
- reads other markings on the lyric line as text (an 8va "- - -" line, "(8)");
- splits a thin first letter off as a number ("it's" -> "1" + "t's");
- misreads some words ("mine" -> "mme", "butterflies" -> "But-tor-flies").
Words that are not in the dictionary are re-read from the page image.
"""
import difflib, gzip, os, re, unicodedata
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

import numpy as np

import ocr
from omr import Book, LyricItem

BUNDLED = Path(__file__).resolve().parent / "words.txt.gz"   # SCOWL (see WORDS-LICENSE.txt): the same on every system
DICTIONARIES = ["/usr/share/dict/words", "/usr/share/dict/american-english", "/usr/share/dict/british-english"]


# Two-letter words that occur in lyrics; word lists also hold abbreviations ("pm", "ft")
# that an OCR slip easily produces ("pm" for "I'm").
SHORT_WORDS = {"a", "i", "o", "am", "an", "as", "at", "be", "by", "do", "go", "he", "hi", "if", "in", "is",
               "it", "me", "my", "no", "of", "oh", "ok", "on", "or", "ow", "so", "to", "uh", "up", "us",
               "we", "ya", "yo", "la", "da", "na", "ah", "ha", "ho", "oo", "ay"}


@lru_cache(maxsize=1)
def dictionary() -> frozenset[str]:
    """Lower-case English words, or empty if the system has no word list. Letter plurals
    ("t's") and short abbreviations are left out: they are what OCR slips look like."""
    for path in [BUNDLED] + DICTIONARIES:
        if os.path.exists(path):
            opener = gzip.open if str(path).endswith(".gz") else open
            with opener(path, "rt", encoding="utf-8", errors="ignore") as f:
                words = {w.strip().lower().replace("’", "'") for w in f}
            return frozenset(w for w in words
                             if (len(w) > 2 or w in SHORT_WORDS) and not re.fullmatch(r"[a-z]'s", w))
    return frozenset()


def clean_text(s: str) -> str:
    """Slips of reading text from pixels that can be undone without the page."""
    s = unicodedata.normalize("NFKC", s)          # "ﬂy" -> "fly"
    s = re.sub(r"(?<=[a-z])\|(?=[a-z])", "l", s)    # "Les|ie" -> "Leslie": a thin l read as a bar
    s = re.sub(r"(?<=[A-Z])\|(?=[A-Z])", "I", s)    # "W|LL" -> "WILL"
    # OCR "G00d" -> "Good": zeros after a letter, within a word or ending it
    return re.sub(r"(?<=[A-Za-z])0+(?=[A-Za-z]|\b)", lambda m: "o" * len(m.group()), s)


# Performance words a lyric line may carry; set in italics, they are directions, not lyrics.
DIRECTION_WORD = re.compile(
    r"(cresc|decresc|dim|dimin|rit|ritard|riten|rall|allarg|accel|string|stringendo|espr|espress|"
    r"marc|marcato|ten|sost|dolce|leg|legato|stacc|poco|molto|più|piu|meno|sempre|subito|sub|a tempo|tempo|"
    r"morendo|smorz|perdendosi|calando|animato|agitato|cantabile|sotto voce|mezza voce|simile|sim|"
    r"ad lib|colla voce|rubato|tranquillo|lento|largo|andante|allegro|moderato)\b\.?(\s.*)?", re.I)


def _norm(text: str) -> str:
    """Comparable form of a word: lower case, straight apostrophes, letters only."""
    t = unicodedata.normalize("NFKC", text).replace("’", "'").lower()
    return re.sub(r"[^a-z']", "", t).strip("'")


def is_word(text: str) -> bool:
    words = dictionary()
    return not words or _norm(text) in words


# ---------------------------------------------------------------- page geometry

def _lines(book: Book) -> list[list[LyricItem]]:
    """Lyric items grouped into text lines (a verse line under one staff), left to right.
    Baselines within half a staff space of each other are one line."""
    by_system: dict[tuple, list[LyricItem]] = {}
    for li in book.lyrics:
        by_system.setdefault((li.sheet, li.system), []).append(li)
    lines = []
    for key in sorted(by_system):
        il = book.systems[key[1]].interline if 0 <= key[1] < len(book.systems) else 20
        current: list[LyricItem] = []
        for li in sorted(by_system[key], key=lambda li: li.y):
            if current and li.y - current[0].y > 0.5 * il:
                lines.append(current)
                current = []
            current.append(li)
        if current:
            lines.append(current)
    return [sorted(line, key=lambda li: li.x) for line in lines]


def _is_extender(conn: LyricItem, syl: LyricItem) -> bool:
    """A connector on the baseline is an extender; a hyphen floats at mid-letter height."""
    gap = conn.y - (conn.box[1] + conn.box[3])  # baseline minus the connector's bottom edge
    return gap < 0.15 * max(syl.box[3], 1)


def _syllables(book: Book) -> list[dict]:
    """Syllables in reading order with what follows them and any glued-on prefix digit."""
    out = []
    for items in _lines(book):
        pending_prefix = None
        for i, li in enumerate(items):
            if li.kind == "Number" and li.value in ("1", "l", "I") and i + 1 < len(items):
                nxt = items[i + 1]
                if nxt.kind == "Syllable" and nxt.box[0] - (li.box[0] + li.box[2]) < 0.3 * nxt.box[3]:
                    pending_prefix = li  # e.g. the "i" of "it's" read as "1"
                continue
            if li.kind != "Syllable":
                continue
            nxt = items[i + 1] if i + 1 < len(items) else None
            ext = nxt is not None and nxt.kind not in ("Syllable", "Number") and _is_extender(nxt, li)
            out.append({"item": li, "extender": ext, "prefix": pending_prefix})
            pending_prefix = None
    return out


# ---------------------------------------------------------------- OCR

def _reread(book: Book, li: LyricItem, prefix: LyricItem | None = None) -> str:
    """OCR one syllable again from the page with the more accurate model and a dictionary."""
    x, y, w, h = li.box
    if prefix is not None:
        w += x - prefix.box[0]
        x = prefix.box[0]
    return ocr_box(book, li.sheet, (x, y, w, h), psm=8)


def ocr_box(book: Book, sheet: int, box: tuple[int, int, int, int], psm: int = 7) -> str:
    """Read a box of the page (x, y, w, h): each word the likeliest dictionary word its
    letters can be read as, else as read."""
    x, y, w, h = box
    if getattr(book, "text", None) is not None:   # a born-digital PDF: its own words
        printed = book.text.in_box(sheet - 1, box, pad=h / 4)
        if printed:
            return printed
    pad = max(h // 4, 3)
    page = book.pages[sheet - 1]
    # room below for descenders: Audiveris' box may end at the baseline
    crop = page[max(y - pad, 0):y + h + 2 * pad, max(x - pad, 0):x + w + pad]
    if crop.size == 0:
        return ""
    return " ".join(_word(wd) for wd in ocr.read_line(crop))


# (as read, as printed) pairs of letters that touch in print and read as something else
LOOKALIKES = [("/i", "ft"), (")i", "ft"), ("/i", "fi"), (")i", "fi"), ("/l", "fl"), (")l", "fl"),
              ("rn", "m"), ("vv", "w"), ("cl", "d"), ("li", "h"), ("I*", "i")]


def _clean_word(t: str) -> bool:
    """A dictionary word with no mark inside it ("le/i" is not "lei")."""
    # (lyrics end in a hyphen or a held-note line: "me._")
    return _norm(t) in dictionary() and not re.search(r"[^\w'’-]", t.strip(".,;:!?\"'’()[]_-"))


def _word(w: ocr.Word) -> str:
    if not dictionary() or _clean_word(w.text):
        return w.text
    found = ocr.best([w], _clean_word)
    if found:
        return found
    t = w.text
    # letters that print joined and read as other marks ("ft" in italics as "/i" or ")i"):
    # one such swap that makes a dictionary word, and only one
    swaps = {t.replace(a, b, 1) for a, b in LOOKALIKES if a in t}
    swaps = {x for x in swaps if _norm(x) in dictionary()}
    if len(swaps) == 1:
        return swaps.pop()
    # a note name run into the next word ("High Cposition"): the space was too narrow to see
    if len(t) > 4 and t[0] in "ABCDEFG" and t[1].islower() and _norm(t[1:]) in dictionary():
        return t[0] + " " + t[1:]
    return t


def _ocr_line(book: Book, sheet: int, box: tuple[int, int, int, int]) -> list[tuple[str, int, int, float]]:
    """Words on one lyric line: (text, x0, x1, confidence 0..100), in page coordinates."""
    x0, y0, x1, y1 = box
    page = book.pages[sheet - 1]
    crop = page[max(y0, 0):y1, max(x0, 0):x1]
    if crop.size == 0:
        return []
    return [(unicodedata.normalize("NFKC", _word(w)), w.x0 + max(x0, 0), w.x1 + max(x0, 0), 100 * w.confidence)
            for w in ocr.read_line(crop)]


def _recover_missing(score: ET.Element, book: Book) -> int:
    """Put back words Audiveris didn't see: OCR each lyric line under the voice staff, keep
    confident dictionary words that overlap no known syllable, and attach each one to the
    voice note right above it (only if that note has no lyric yet). Systems where Audiveris
    found no lyrics at all get a line predicted from the others."""
    if not dictionary():
        return 0
    parts = score.findall("part")
    if not parts:
        return 0
    measures = parts[0].findall("measure")
    known: dict[int, list] = {}  # system index -> [(baseline, text height, syllables)]
    offsets, heights = [], []
    for line in _lines(book):
        syls = [li for li in line if li.kind == "Syllable"]
        if len(syls) < 2:
            continue
        system = book.systems[syls[0].system]
        base = int(np.median([li.y for li in syls]))
        bottom, il = system.staves[0][1], system.interline
        if bottom < base < bottom + 8 * il:  # lyrics under the top (voice) staff
            th = int(np.median([li.box[3] for li in syls]))
            known.setdefault(syls[0].system, []).append((base, th, syls))
            offsets.append((base - bottom) / il)
            heights.append(th / il)
    added = 0
    for si, system in enumerate(book.systems):
        il = system.interline
        lines = known.get(si)
        predicted = lines is None
        if predicted:
            if len(offsets) < 3:
                continue
            lines = [(int(system.staves[0][1] + np.median(offsets) * il), int(np.median(heights) * il), [])]
        left, right = system.stacks[0].left, system.stacks[-1].right
        staff_top, staff_bottom = system.staves[0]
        heads = [h for h in book.heads if h.sheet == system.sheet and h.part == 0 and h.staff == 1
                 and staff_top - 6 * il < h.box[1] < staff_bottom + 2 * il and left <= h.box[0] <= right]
        for base, th, syls in lines:
            band = (left, base - int(1.4 * th), right, base + th // 2)
            for text, x0, x1, syllabic in _line_words(book, system.sheet, band, predicted):
                x1 = min(x1, x0 + int(0.6 * th * len(text)))  # the letters, not the line after them
                if any(min(x1, li.box[0] + li.box[2]) - max(x0, li.box[0]) > 0.3 * min(x1 - x0, li.box[2])
                       for li in syls):
                    continue  # already known
                near = [h for h in heads if x0 - il <= h.box[0] + h.box[2] / 2 <= x1 + 0.3 * il]
                if not near:
                    continue
                target = min(near, key=lambda h: abs(h.box[0] + h.box[2] / 2 - (x0 + x1) / 2))
                if predicted and target.grade < 0.35:
                    continue  # e.g. an instrument label ("Brass") under cue notes
                note = _note_for_head(measures, book, target)
                if note is None or note.find("lyric") is not None:
                    continue
                ly = ET.SubElement(note, "lyric", {"number": "1"})
                ET.SubElement(ly, "syllabic").text = syllabic
                ET.SubElement(ly, "text").text = text
                added += 1
    return added


HYPHENS = "-_\u2010\u2011\u2012\u2013\u2014\u2015"


def _line_words(book: Book, sheet: int, band: tuple[int, int, int, int], predicted: bool) -> list[tuple[str, int, int, str]]:
    """The words of a lyric line: (text, x0, x1, syllabic). A born-digital page gives its
    own words, in any alphabet (no italic performance words: "cresc."); a picture of a page
    is read, keeping confident dictionary words only."""
    x0, y0, x1, y1 = band
    if getattr(book, "text", None) is not None and book.text.chars.get(sheet - 1):
        # The line printed nearest where the band expects one, whole (a word may start left
        # of the first bar, under its first note; the band's height is a guess on a line
        # the reader found no lyrics on).
        th = (y1 - y0) / 1.9   # (the band: 1.4 text heights above the baseline, half one below)
        reach = 2 * (y1 - y0)
        words = [w for w in book.text.line_near(sheet - 1, (x0 - reach, int(y0 - th), x1 - x0 + 2 * reach, int(y1 - y0 + 2 * th)),
                                                 y1 - th / 2)
                 if w[2] > x0 and w[1] < x1]
        out = []
        for k, (t, a, b, italic) in enumerate(words):
            core = t.strip(HYPHENS)
            if not core or italic or not re.search(r"[^\W\d_]", core):
                continue
            before = t[0] in HYPHENS or (k > 0 and not words[k - 1][0].strip(HYPHENS))
            after = t[-1] in HYPHENS or (k + 1 < len(words) and not words[k + 1][0].strip(HYPHENS))
            kind = {(False, False): "single", (False, True): "begin", (True, True): "middle", (True, False): "end"}[before, after]
            out.append((_unligature(core), int(a), int(b), kind))
        return out
    out = []
    for text, a, b, conf in _ocr_line(book, sheet, band):
        # A held syllable's "____" line runs into the word and drags confidence down.
        text = re.sub(r"[_\-—–|]+$", "", re.sub(r"^[_\-—–|]+", "", text))
        if conf < (60 if predicted else 50) or not re.search(r"[A-Za-z]{2,}|^[AaI]$", text) or not is_word(text):
            continue
        out.append((text, a, b, "single"))
    return out


def _note_for_head(measures: list[ET.Element], book: Book, head) -> ET.Element | None:
    """The MusicXML note (voice 1, staff 1, part 1) drawn with this notehead: the k-th chord
    left to right in the measure is the k-th sounding note, if the counts agree."""
    if head.measure >= len(measures):
        return None
    m = measures[head.measure]
    notes = [n for n in m.findall("note") if n.find("chord") is None and n.find("rest") is None
             and n.find("grace") is None and n.findtext("staff", "1") == "1" and n.findtext("voice", "1") == "1"]
    same = sorted((h for h in book.heads if h.sheet == head.sheet and h.measure == head.measure
                   and h.part == head.part and h.staff == head.staff), key=lambda h: h.box[0])
    chords, last_x = [], None  # heads within ~a head width of each other share a stem
    for h in same:
        if last_x is None or h.box[0] - last_x > 1.2 * h.box[2]:
            chords.append([])
        chords[-1].append(h)
        last_x = h.box[0]
    if len(chords) != len(notes):
        return None
    k = next(i for i, c in enumerate(chords) if any(h is head for h in c))
    return notes[k]


def _chords_above(book: Book, measures: list[ET.Element], sheet: int, system_index: int, below_y: int):
    """(centre x, note) of each chord of the voice staff (part 1, staff 1) on a line, left to
    right, for the notes found in the MusicXML."""
    system = book.systems[system_index]
    il = system.interline
    heads = sorted((h for h in book.heads if h.sheet == sheet and h.part == 0 and h.staff == 1
                    and system.staves[0][0] - 6 * il < h.box[1] < below_y), key=lambda h: h.box[0])
    out, last = [], None
    for h in heads:
        if last is not None and h.measure == last.measure and h.box[0] - last.box[0] <= 1.2 * h.box[2]:
            continue  # another head of the same chord
        note = _note_for_head(measures, book, h)
        if note is not None:
            out.append((h.box[0] + h.box[2] / 2, note))
        last = h
    return out


def _unligature(text: str) -> str:
    """"ﬂy" -> "fly": a PDF may print letter pairs as one ligature character."""
    return re.sub("[\ufb00-\ufb06]", lambda m: unicodedata.normalize("NFKC", m.group()), text)


def _split(score: ET.Element, book: Book, ly: ET.Element, li: LyricItem) -> bool:
    """Spread the printed syllables of one lyric item over the notes above them. Audiveris
    joins syllables set closer than its word space (tight lyrics under sixteenths) into one
    ("heartbeau") on one note, which left the notes around it bare. The pieces: where the
    PDF breaks words, and, inside a string that is no word, where each piece centres best
    under its note. Done only if every piece finds a note of its own, bare or the item's."""
    parts = score.findall("part")
    if not parts or not 0 <= li.system < len(book.systems):
        return False
    own = next((n for n in parts[0].iter("note") if any(ly is x for x in n.findall("lyric"))), None)
    chars = book.text.chars_in_box(li.sheet - 1, li.box, pad=li.box[3] / 4)
    # Hyphens join the syllables either side; they are not themselves syllables.
    cs: list[list] = []  # [char, left, right, break before, hyphen after]
    for ch, a, b, brk in chars:
        if re.fullmatch(r"[-_\u2010-\u2015]", ch):
            if cs:
                cs[-1][4] = True
            continue
        cs.append([ch, a, b, brk or (bool(cs) and cs[-1][4]), False])
    if own is None or len(cs) < 2:
        return False
    il = book.systems[li.system].interline
    x0, x1 = cs[0][1], cs[-1][2]
    chords = [(x, n) for x, n in _chords_above(book, parts[0].findall("measure"), li.sheet, li.system, li.y)
              if x0 - il <= x <= x1 + il and (n is own or n.find("lyric") is None)]
    m = len(chords)
    if m < 2:
        return False
    # Where to cut: where the PDF starts a word or a run, or letters stand well apart (wider
    # than twice the usual gap between letters of the string); failing enough of those,
    # anywhere in a string that is no word.
    gaps = [cs[k][1] - cs[k - 1][2] for k in range(1, len(cs))]
    usual = float(np.median(gaps))
    allowed = [k for k in range(1, len(cs)) if cs[k][3] or gaps[k - 1] > max(2 * usual, usual + 2)]
    anywhere = len(allowed) < m - 1
    if anywhere:
        if not dictionary() or is_word("".join(c[0] for c in cs)):
            return False
        allowed = list(range(2, len(cs) - 1))  # (pieces of two letters or more)
    if len(allowed) < m - 1:
        return False
    # Cut into m pieces, each centred as near as can be under its chord.
    def miss(a: int, b: int, j: int) -> float:
        return abs((cs[a][1] + cs[b - 1][2]) / 2 - chords[j][0])
    ends = [0] + allowed + [len(cs)]
    best = {(0, 0): (0.0, [0])}  # (pieces so far, end) -> (cost, bounds)
    for j in range(m):
        nxt = {}
        for (k, a), (cost, bounds) in best.items():
            if k != j:
                continue
            for b in ends:
                if b <= a or (j == m - 1) != (b == len(cs)):
                    continue
                c = cost + miss(a, b, j)
                if (j + 1, b) not in nxt or c < nxt[j + 1, b][0]:
                    nxt[j + 1, b] = (c, bounds + [b])
        best = nxt
    if (m, len(cs)) not in best:
        return False
    bounds = best[m, len(cs)][1]
    pieces = [cs[bounds[j]:bounds[j + 1]] for j in range(m)]
    if any(abs((p[0][1] + p[-1][2]) / 2 - chords[j][0]) > 1.5 * il for j, p in enumerate(pieces)):
        return False  # a piece not under its note: not this layout
    syl = ly.findtext("syllabic", "single")
    if not any(own is n for _, n in chords):
        own.remove(ly)
    for j, piece in enumerate(pieces):
        text = _unligature("".join(c[0] for c in piece))
        before = syl in ("middle", "end") if j == 0 else pieces[j - 1][-1][4]
        after = piece[-1][4] or (j == m - 1 and syl in ("begin", "middle"))
        kind = {(False, False): "single", (False, True): "begin", (True, True): "middle", (True, False): "end"}[before, after]
        note = chords[j][1]
        if note is own:
            ly.find("text").text = text
            _set_syllabic(ly, kind)
            continue
        new = ET.SubElement(note, "lyric", {"number": ly.get("number", "1")})
        ET.SubElement(new, "syllabic").text = kind
        ET.SubElement(new, "text").text = text
    return True


def _bar_of_item(book: Book, li: LyricItem) -> int | None:
    """The bar (0-based) a lyric item stands under, by its place on its line."""
    if not 0 <= li.system < len(book.systems):
        return None
    x = li.box[0] + li.box[2] / 2
    return next((st.measure for st in book.systems[li.system].stacks if st.left <= x <= st.right), None)


def _to_direction(score: ET.Element, ly: ET.Element, text: str):
    """A performance word read as a syllable ("marc." under the voice line) becomes what
    it is: a direction under the staff, at its note."""
    for part in score.findall("part"):
        for m in part.findall("measure"):
            for k, el in enumerate(m):
                if el.tag == "note" and any(x is ly for x in el.findall("lyric")):
                    el.remove(ly)
                    n = sum(1 for _ in score.iter("direction"))
                    d = ET.Element("direction", {"placement": "below", "id": f"mp-printed-{n}"})
                    ET.SubElement(ET.SubElement(d, "direction-type"), "words", {"font-style": "italic"}).text = text
                    ET.SubElement(d, "staff").text = el.findtext("staff") or "1"
                    # before the note (and before the chord it heads; a direction ends a chord)
                    while k > 0 and m[k].find("chord") is not None:
                        k -= 1
                    m.insert(k, d)
                    return


def _recover_printed(score: ET.Element, book: Book) -> int:
    """A born-digital PDF: put back printed syllables Audiveris did not see at all (a lone
    "o" of "o-cean"), each on the bare voice note right above it."""
    parts = score.findall("part")
    if not parts:
        return 0
    measures = parts[0].findall("measure")
    added = 0
    for line in _lines(book):
        syls = [li for li in line if li.kind == "Syllable"]
        if len(syls) < 2 or not 0 <= syls[0].system < len(book.systems):
            continue
        sheet, si = syls[0].sheet, syls[0].system
        system = book.systems[si]
        il = system.interline
        top = min(li.box[1] for li in syls)
        bottom = max(li.box[1] + li.box[3] for li in syls)
        left, right = system.stacks[0].left, system.stacks[-1].right
        chords = _chords_above(book, measures, sheet, si, top)
        hyphens = [li for li in line if li.kind != "Syllable"]
        for text, a, b in book.text.words_in_box(sheet - 1, (left, top, right - left, bottom - top)):
            word = text.strip("-_\u2010\u2011\u2012\u2013\u2014\u2015")
            if not re.search(r"[^\W\d_]", word) or any(min(b, li.box[0] + li.box[2]) - max(a, li.box[0]) > 0 for li in syls):
                continue
            near = [(abs(x - (a + b) / 2), n) for x, n in chords if abs(x - (a + b) / 2) <= il]
            if not near:
                continue
            note = min(near, key=lambda t: t[0])[1]
            if note.find("lyric") is not None:
                continue
            joined = text.endswith(("-", "\u2010", "\u2013")) or any(0 <= h.box[0] - b <= 2 * il for h in hyphens)
            ly = ET.SubElement(note, "lyric", {"number": "1"})
            ET.SubElement(ly, "syllabic").text = "begin" if joined else "single"
            ET.SubElement(ly, "text").text = _unligature(word)
            added += 1
    return added


def _renumber(score: ET.Element, book: Book):
    """Verses numbered from 1 on every line of music. Audiveris counts a line's lyric lines
    from what it took for a first one (a line of text above them), so the only verse of a
    line could come out as verse 2, shown under an empty verse 1."""
    lines: dict[int, int] = {}  # measure -> line of music
    for k, system in enumerate(book.systems):
        for st in system.stacks:
            lines.setdefault(st.measure, k)
    for part in score.findall("part"):
        by_line: dict[int, list[ET.Element]] = {}
        for i, m in enumerate(part.findall("measure")):
            by_line.setdefault(lines.get(i, -1), []).extend(m.iter("lyric"))
        for lys in by_line.values():
            numbers = sorted({int(n) for ly in lys if (n := ly.get("number", "1")).isdigit()})
            if numbers and numbers[0] > 1:
                shift = {n: str(k + 1) for k, n in enumerate(numbers)}
                for ly in lys:
                    if ly.get("number", "1").isdigit():
                        ly.set("number", shift[int(ly.get("number", "1"))])


# ---------------------------------------------------------------- MusicXML

def _lyrics(score: ET.Element) -> list[ET.Element]:
    return [ly for part in score.findall("part") for ly in part.iter("lyric") if ly.find("text") is not None]


def _set_syllabic(ly: ET.Element, value: str):
    syl = ly.find("syllabic")
    if syl is None:
        syl = ET.Element("syllabic")
        ly.insert(0, syl)
    syl.text = value


def _relink(score: ET.Element):
    """Make begin/middle/end chains consistent after syllables were split or removed."""
    for part in score.findall("part"):
        by_verse: dict[str, list[ET.Element]] = {}
        for ly in part.iter("lyric"):
            if ly.find("text") is not None:
                by_verse.setdefault(ly.get("number", "1"), []).append(ly)
        for seq in by_verse.values():
            for i, ly in enumerate(seq):
                syl = ly.findtext("syllabic", "single")
                prev_open = i > 0 and seq[i - 1].findtext("syllabic", "single") in ("begin", "middle")
                next_cont = i + 1 < len(seq) and seq[i + 1].findtext("syllabic", "single") in ("middle", "end")
                if syl in ("middle", "end") and not prev_open:
                    syl = "begin" if syl == "middle" else "single"
                if syl in ("begin", "middle") and not next_cont:
                    syl = "end" if syl == "middle" else "single"
                _set_syllabic(ly, syl)


def _words(score: ET.Element) -> list[list[ET.Element]]:
    words, cur = [], []
    for ly in _lyrics(score):
        cur.append(ly)
        if ly.findtext("syllabic", "single") in ("single", "end"):
            words.append(cur)
            cur = []
    return words + ([cur] if cur else [])


def fix(score: ET.Element, book: Book):
    lyrics = _lyrics(score)
    # Junk: dashed 8va lines, "(8)", stray dots. A lyric has letters.
    for part in score.findall("part"):
        for note in part.iter("note"):
            for ly in note.findall("lyric"):
                if ly.find("text") is not None and not re.search(r"[^\W\d_]", ly.findtext("text")):
                    note.remove(ly)
    lyrics = _lyrics(score)
    for ly in lyrics:  # "for..." -> "for": dot runs are bits of an extender line
        t = ly.find("text")
        t.text = re.sub(r"\s*\.{2,}$|\s+\.$", "", t.text)

    # Align MusicXML lyrics with Audiveris' lyric items by their text.
    syls = _syllables(book)
    # (the score's text was cleaned already, "K0" -> "Ko": compare cleaned text with cleaned)
    a = [clean_text(ly.findtext("text")) for ly in lyrics]
    b = [clean_text(re.sub(r"\s*\.{2,}$|\s+\.$", "", s["item"].value)) for s in syls]
    match: dict[int, dict] = {}
    for blk in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            match[blk.a + k] = syls[blk.b + k]
    # Left over (the two list their lines in another order): the same text in the same bar,
    # if it is the only one of its kind left there on both sides.
    bar_of = {id(ly): mi for part in score.findall("part")
              for mi, m in enumerate(part.findall("measure")) for ly in m.iter("lyric")}
    taken = {id(s) for s in match.values()}
    free_a = [(i, bar_of.get(id(lyrics[i]))) for i in range(len(a)) if i not in match]
    free_b = [(k, _bar_of_item(book, syls[k]["item"])) for k in range(len(b)) if id(syls[k]) not in taken]
    for i, bar in free_a:
        same = [k for k, kb in free_b if b[k] == a[i] and kb == bar is not None]
        if len(same) == 1 and sum(a[j] == a[i] and jb == bar for j, jb in free_a) == 1:
            match[i] = syls[same[0]]

    # A born-digital PDF prints each syllable as text: take it as printed. Where it prints
    # several words in one item's box, Audiveris read them as one ("heartbeau"): give each
    # word after the first to the note above it.
    if getattr(book, "text", None) is not None:
        split, directions = [], []
        printed_ids = set()   # syllables as the PDF prints them: no spelling guesses on those
        boxes: dict[int, list] = {}   # sheet -> the boxes of all syllables read on it
        for s in syls:
            boxes.setdefault(s["item"].sheet, []).append(s["item"].box)
        for i, s in match.items():
            li = s["item"]
            others = [b for b in boxes.get(li.sheet, []) if b != li.box]
            words = [(w, it) for w, a, b, it in book.text.words_at(li.sheet - 1, li.box, pad=li.box[3] / 4, avoid=others)
                     if w.strip(HYPHENS)]
            printed = _unligature(" ".join(w for w, _ in words).strip("-_ "))
            t = lyrics[i].find("text")
            if printed:
                printed_ids.add(id(lyrics[i]))
            if words and all(it for _, it in words) and DIRECTION_WORD.fullmatch(printed):
                # "marc." under the voice: no syllable (its own words only, not one beside it)
                directions.append((i, printed))
            elif not s["extender"] and _split(score, book, lyrics[i], li):
                split.append(i)
            elif printed and " " not in printed and printed != t.text:
                t.text = printed
        for i in split:
            del match[i]  # (its connector follows the last word, not this one)
        for i, text in directions:
            _to_direction(score, lyrics[i], text)
            del match[i]
        _recover_printed(score, book)
    else:
        printed_ids = set()

    # Extenders vs hyphens, from where the connector sits.
    for i, ly in enumerate(lyrics):
        s = match.get(i)
        if s is None:
            continue
        syl = ly.findtext("syllabic", "single")
        if s["extender"] and syl in ("begin", "middle"):
            _set_syllabic(ly, "single" if syl == "begin" else "end")
            if ly.find("extend") is None:
                ly.insert(list(ly).index(ly.find("text")) + 1, ET.Element("extend"))
            # the next syllable of the same verse starts a word
            later = next((x for x in lyrics[i + 1:] if x.get("number", "1") == ly.get("number", "1")), None)
            if later is not None:
                nxt = later.findtext("syllabic", "single")
                if nxt in ("middle", "end"):
                    _set_syllabic(later, "begin" if nxt == "middle" else "single")
    _renumber(score, book)
    _relink(score)
    _recover_missing(score, book)

    # Spelling: words the dictionary doesn't know are read again from the page.
    if not dictionary():
        return
    item_of = {id(lyrics[i]): s for i, s in match.items()}
    for word in _words(score):
        if any(id(ly) in printed_ids for ly in word):
            continue
        s = item_of.get(id(word[0]))
        if s is not None and s["prefix"] is not None:  # "1" + "t's": the ink is part of the word
            t = word[0].find("text")
            rest = "".join(ly.findtext("text") for ly in word[1:])
            for p in ("i", "I", "l"):
                if is_word(p + t.text + rest):
                    t.text = p + t.text
                    break
        texts = [ly.findtext("text") for ly in word]
        joined = "".join(texts)
        if not _norm(joined):
            continue
        if is_word(joined):
            # "IS-n't" -> "is-n't": shouting caps inside lowercase lyrics are OCR noise.
            for ly in word:
                t = ly.find("text")
                if len(t.text) > 1 and t.text.isupper() and not joined.isupper():
                    t.text = t.text.lower()
            continue
        candidates = []
        for k, ly in enumerate(word):
            s = item_of.get(id(ly))
            if s is None:
                continue
            if s["prefix"] is not None:  # "1" + "t's" -> "it's"
                candidates += [(k, p + texts[k]) for p in ("i", "I", "l")]
                candidates.append((k, _reread(book, s["item"], s["prefix"])))
            candidates.append((k, _reread(book, s["item"])))
        for k, new in candidates:
            # Keep the original's punctuation: the crop may catch a bit of an extender as "."
            core = re.sub(r"[^\w'’]+$", "", new)
            new = core + re.search(r"[^\w'’]*$", texts[k]).group(0)
            trial = texts[:k] + [new] + texts[k + 1:]
            if new and is_word("".join(trial)):
                word[k].find("text").text = new
                break
