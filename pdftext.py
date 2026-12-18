"""Words a born-digital PDF prints, found by place on the page.

A PDF made by a notation program carries its text (title, lyrics, tempo words) as
text: exact, where reading the same words back from pixels may not be ("Ma'or Scales"
for "Major Scales"). The music reader finds where each text is; this gives the PDF's
own characters in that box. A scanned page (one picture covering most of the page) is
left alone: any text it carries is a scanner's guess. Music-font characters (in the
Unicode private-use area: noteheads, dynamics...) are not words; those of a SMuFL font are
kept apart, as signs at their place (signs.py reads clefs, keys and times from them).
LilyPond's own font (Emmentaler, older "feta") has no Unicode for its signs: the PDF's
font encoding names each one ("accidentals.sharp", "clefs.G"), and those named here are
kept as the SMuFL signs they are.
"""
import os
import re
import unicodedata
from pathlib import Path

PUA = (0xE000, 0xF8FF)
# Signs a SMuFL font's text companion ("Leland Text") sets in words: a chord name's flat
# ("B♭sus4"), a part name's ("B♭ Clarinet").
TEXT_SIGNS = {0xED60: "♭", 0xED61: "♮", 0xED62: "♯", 0xE260: "♭", 0xE261: "♮", 0xE262: "♯",
              0xE870: "°", 0xE871: "ø", 0xE872: "+", 0xE873: "Δ", 0xE874: "−"}
# Music fonts laid out by SMuFL (Standard Music Font Layout): each sign at a fixed character
# (a treble clef at U+E050, a flat at U+E260...). Their text companions ("Leland Text") set
# signs in words (a chord name's flat) and are not taken.
SMUFL_FONTS = {"Leland", "Bravura", "Petaluma", "MuseJazz", "Sebastian", "Gootville", "Leipzig",
               "Gonville", "Emmentaler", "MScore", "Maestro", "FinaleMaestro", "FinaleJazz", "FinaleBroadway",
               "FinaleAsh", "FinaleEngraver", "FinaleLegacy"}
# Older music fonts (Finale's Maestro before SMuFL, Sibelius' Opus, Adobe's Sonata...) set
# their signs at plain letters and marks: "&" a treble clef, "œ" a notehead, "˙" a
# half note's head, "p" and "f" dynamics. They are no words; only an accidental set right after
# a chord's letter ("B" then a Maestro "b") is kept, as the sign it is.
LEGACY_MUSIC_FONTS = re.compile(
    r"(Maestro(Wide|Percussion)?|Petrucci|Sonata|Opus(Special(Extra)?|Chords|Ornaments|Percussion|Metronome)?"
    r"|Jazz(Perc)?|Engraver(FontSet)?|BroadwayCopyist(Perc)?|Helsinki(Special)?|Inkpen2(Special)?"
    r"|Reprise(Special)?|Tamburo|Toccata|GoldenAge|Kousaku)(Std)?(-\w+)?")
LEGACY_ACCIDENTALS = {"b": "\u266d", "#": "\u266f", "n": "\u266e"}
# ...and a dynamic set in the same line as words ("più f"), as its letters
LEGACY_DYNAMICS = {"p": "p", "f": "f", "m": "m", "s": "s", "z": "z", "r": "r", "F": "mf", "P": "mp",
                   "\u0192": "ff", "\u03c0": "pp", "S": "sf", "Z": "sfz"}
# Bravura's and Petaluma's own codes for the larger noteheads MuseScore prints with them
ALTERNATES = {"Bravura": {0xF4BC: 0xE0A2, 0xF4BD: 0xE0A3, 0xF4BE: 0xE0A4},
              "Petaluma": {0xF4BC: 0xE0A2, 0xF4BD: 0xE0A3, 0xF4BE: 0xE0A4}}
# LilyPond glyph names -> SMuFL code points (the signs signs.py reads)
LILY = {"clefs.G": 0xE050, "clefs.G_change": 0xE07A, "clefs.F": 0xE062, "clefs.F_change": 0xE07C,
        "clefs.C": 0xE05C, "clefs.C_change": 0xE07B,
        "accidentals.flat": 0xE260, "accidentals.natural": 0xE261, "accidentals.sharp": 0xE262,
        "accidentals.doublesharp": 0xE263, "accidentals.flatflat": 0xE264,
        # (older LilyPond: an accidental named by its alteration in quarter tones)
        "accidentals.M2": 0xE260, "accidentals.0": 0xE261, "accidentals.2": 0xE262,
        "accidentals.4": 0xE263, "accidentals.M4": 0xE264,
        "noteheads.sM1": 0xE0A0, "noteheads.s0": 0xE0A2, "noteheads.s1": 0xE0A3, "noteheads.s2": 0xE0A4,
        "rests.0": 0xE4E3, "rests.0o": 0xE4E3, "rests.1": 0xE4E4, "rests.1o": 0xE4E4, "rests.2": 0xE4E5,
        "rests.3": 0xE4E6, "rests.4": 0xE4E7, "rests.5": 0xE4E8, "rests.6": 0xE4E9,
        "dots.dot": 0xE1E7, "timesig.C44": 0xE08A, "timesig.C22": 0xE08B}
if os.environ.get("MUSICPDF_LILY_FLAGS", "1") != "0":
    # (a flag: 3 is an eighth's, 4 a sixteenth's...; u on a stem up, d down. Without them a
    # LilyPond PDF's flagged eighth was a stem and a head, a quarter to the re-reader)
    LILY.update({f"flags.{w}{n}": 0xE240 + 2 * (n - 3) + (w == "d") for n in range(3, 8) for w in "ud"})
if os.environ.get("MUSICPDF_LILY_SCRIPTS", "1") != "0":
    # (articulations and fermatas: staccato, tenuto, accent, staccatissimo and marcato as
    # SMuFL's above and below forms; LilyPond's staccato, tenuto and accent are one glyph
    # either side, given as above. Without them a LilyPond page showed none: every staccato
    # Audiveris read there was one "the page does not show")
    LILY.update({"scripts.staccato": 0xE4A2, "scripts.tenuto": 0xE4A4, "scripts.sforzato": 0xE4A0,
                 "scripts.ustaccatissimo": 0xE4A6, "scripts.dstaccatissimo": 0xE4A7,
                 "scripts.umarcato": 0xE4AC, "scripts.dmarcato": 0xE4AD,
                 "scripts.ufermata": 0xE4C0, "scripts.dfermata": 0xE4C1})
# a treble or bass clef with a small 8 under (over) it: the SMuFL clef an octave down (up)
OCTAVE_CLEFS = {0xE050: (0xE052, 0xE053), 0xE07A: (0xE052, 0xE053), 0xE062: (0xE064, 0xE065),
                0xE07C: (0xE064, 0xE065)}


# Older LilyPond sets its digits (a time signature's, a fingering's) in a font of their own,
# feta-alphabet, as plain text: without them a time signature on such a page went unread.
ALPHABET_DIGITS = os.environ.get("MUSICPDF_LILY_DIGITS", "1") != "0"
# Newer LilyPond sets its digits in Emmentaler itself: a volta's 1. and 2. and a fingering's
# too, read as a time signature's (arioso: a 1/2 time in its endings). They are kept by the
# same test, their height. MUSICPDF_LILY_DIGIT_HEIGHT
DIGIT_HEIGHT = os.environ.get("MUSICPDF_LILY_DIGIT_HEIGHT", "1") != "0"
# A tempo mark's note (arioso's "(♪ = 63)"), in the music font: not a note of the music.
# MUSICPDF_LILY_TEMPO_NOTE
TEMPO_NOTE = os.environ.get("MUSICPDF_LILY_TEMPO_NOTE", "1") != "0"
# LilyPond's braces (glyphs "brace<n>", in Emmentaler-Brace or, older, Aybabtu) as SMuFL's
# brace: what joins a piano's staves into one part. Without them a LilyPond page read from its
# own signs timed each hand alone.
LILY_BRACES = os.environ.get("MUSICPDF_LILY_BRACES", "1") != "0"


def lily_encodings(pdf: Path) -> dict[str, dict[int, str]]:
    """{font name as the PDF gives it (subset prefix and all): {code: glyph name}} for the
    LilyPond music fonts whose encoding the PDF spells out (objects not packed into
    compressed object streams); {} for any other PDF."""
    try:
        data = pdf.read_bytes()
    except OSError:
        return {}
    if b"Emmentaler" not in data and b"feta" not in data:
        return {}
    objs = {int(m.group(1)): m.group(2) for m in re.finditer(rb"(\d+) 0 obj(.*?)endobj", data, re.S)}
    out = {}
    for body in objs.values():
        m = re.search(rb"/BaseFont\s*/([^\s/<>\[\]()]*(?:Emmentaler|emmentaler|feta|Aybabtu|aybabtu)[^\s/<>\[\]()]*)", body)
        if not m or b"alphabet" in m.group(1):
            continue
        enc = re.search(rb"/Encoding\s*(\d+)\s+0\s+R", body)
        enc_body = objs.get(int(enc.group(1)), b"") if enc else body
        diff = re.search(rb"/Differences\s*\[(.*?)\]", enc_body, re.S)
        if not diff:
            continue
        codes, code = {}, 0
        for tok in re.findall(rb"\d+|/[^\s/\[\]]+", diff.group(1)):
            if tok[:1] == b"/":
                codes[code] = tok[1:].decode("latin-1")
                code += 1
            else:
                code = int(tok)
        out[m.group(1).decode("latin-1")] = codes
    # pdfium names a font without its subset prefix: by that name too, where only one
    # font (or fonts that agree) has it
    bare: dict[str, list[dict]] = {}
    for full, codes in out.items():
        bare.setdefault(full.split("+", 1)[-1], []).append(codes)
    for name, encs in bare.items():
        merged = {}
        for codes in encs:
            if any(merged.get(c, n) != n for c, n in codes.items()):
                break
            merged.update(codes)
        else:
            out.setdefault(name, merged)
    return out


# accents a PDF may print as characters of their own, as the combining marks they stand for
COMBINING = {"\u00b4": "\u0301", "`": "\u0300", "\u00a8": "\u0308", "^": "\u0302", "\u02c6": "\u0302",
             "\u02dc": "\u0303", "~": "\u0303", "\u00b8": "\u0327", "\u02c7": "\u030c"}


def _beside(c: tuple, box: tuple, left: float, top: float, k: float) -> bool:
    """Does the PDF box (l, b, r, t in points) stand on the kept character c's line, just
    after it?"""
    l, b, r, t = box
    x0, y1 = (l - left) * k, (top - b) * k
    h = c[3] - c[1]
    return abs(y1 - c[3]) < 0.6 * h and -0.2 * h < x0 - c[2] < 1.5 * h


def _accent(ch: str) -> bool:
    return ch in COMBINING or unicodedata.category(ch[0]) == "Mn"


class PdfText:
    def __init__(self, pdf: Path, dpi: int):
        import pypdfium2
        import pypdfium2.raw as raw
        # per page: (x0, y0, x1, y1 in page pixels, character, its index in the PDF's text,
        # a space before it there, the index of the character kept before it, italic)
        self.chars: dict[int, list[tuple]] = {}
        # per page: (x0, y0, x1, y1 in page pixels, code point) of signs in a SMuFL font
        self.music: dict[int, list[tuple]] = {}
        import ctypes
        name = ctypes.create_string_buffer(256)
        flags = ctypes.c_int()
        k = dpi / 72
        lily = lily_encodings(Path(pdf))
        # (pdfshapes.py reads the drawn shapes from the PDF; which program drew them matters there)
        self.pdf, self.dpi, self.lily = Path(pdf), dpi, bool(lily)
        fonts: dict[int, dict[int, str]] = {}   # text object's font handle -> its LilyPond names
        def lily_names(tp, j) -> dict[int, str]:
            font = raw.FPDFTextObj_GetFont(raw.FPDFText_GetTextObject(tp.raw, j))
            key = ctypes.cast(font, ctypes.c_void_p).value or 0
            if key not in fonts:
                n = raw.FPDFFont_GetBaseFontName(font, None, 0)
                buf = ctypes.create_string_buffer(max(n, 1))
                raw.FPDFFont_GetBaseFontName(font, buf, n)
                fonts[key] = lily.get(buf.value.decode("latin-1"), {})
            return fonts[key]
        doc = pypdfium2.PdfDocument(str(pdf))
        try:
            for i, page in enumerate(doc):
                if page.get_rotation():
                    continue
                left, bottom, right, top = page.get_cropbox()
                area = max((right - left) * (top - bottom), 1.0)
                pictures = 0.0
                for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
                    a, b, c, d = (obj.get_bounds if hasattr(obj, "get_bounds") else obj.get_pos)()  # (5.x, 4.x)
                    pictures += max(c - a, 0) * max(d - b, 0)
                if pictures > 0.5 * area:
                    continue
                tp = page.get_textpage()
                out, music = [], []
                gap = True   # a space (or line break) since the last character kept
                last = -1    # index of the last character kept
                digits = []   # (LilyPond's digits: a time signature's kept by their height)
                for j in range(tp.count_chars()):
                    if lily and not raw.FPDFText_IsGenerated(tp.raw, j):
                        raw.FPDFText_GetFontInfo(tp.raw, j, name, len(name), ctypes.byref(flags))
                        u = raw.FPDFText_GetUnicode(tp.raw, j)
                        if ALPHABET_DIGITS and 0x30 <= u <= 0x39 and re.search(r"feta-alphabet", name.value.decode("latin-1")):
                            l, b, r, t = tp.get_charbox(j)
                            digits.append(((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k, 0xE080 + u - 0x30))
                            gap = True
                            continue
                        if re.search(r"(Emmentaler|emmentaler|feta|Aybabtu|aybabtu)(?!-alphabet)", name.value.decode("latin-1").split("+", 1)[-1]):
                            u = raw.FPDFText_GetUnicode(tp.raw, j)
                            glyph = lily_names(tp, j).get(u, "")
                            sign = LILY.get(glyph) or (0xE000 if LILY_BRACES and re.fullmatch(r"brace\d+", glyph) else None)
                            if not sign and 0x30 <= u <= 0x39 and u not in lily_names(tp, j):
                                sign = 0xE080 + u - 0x30   # its digits keep their own codes (a time signature's)
                            if sign:
                                l, b, r, t = tp.get_charbox(j)
                                box = ((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k, sign)
                                (digits if DIGIT_HEIGHT and 0xE080 <= sign <= 0xE089 else music).append(box)
                            gap = True
                            continue
                    ch = tp.get_text_range(j, 1)
                    if not ch or ch.isspace():
                        gap = True
                        continue
                    raw.FPDFText_GetFontInfo(tp.raw, j, name, len(name), ctypes.byref(flags))
                    font = name.value.decode("latin-1").split("+", 1)[-1].replace(" ", "")
                    pua = any(PUA[0] <= ord(c) <= PUA[1] for c in ch)
                    if not pua and LEGACY_MUSIC_FONTS.fullmatch(font):
                        if ch in LEGACY_ACCIDENTALS and last == j - 1 and out and out[-1][4] in "ABCDEFG":
                            ch = LEGACY_ACCIDENTALS[ch]
                        elif ch in LEGACY_DYNAMICS and last >= j - 2 and out and out[-1][4].isalpha() \
                                and _beside(out[-1], tp.get_charbox(j), left, top, k):
                            ch = LEGACY_DYNAMICS[ch]
                        else:
                            gap = True
                            continue
                    if pua:
                        if font.endswith("Text") and font[:-4] in SMUFL_FONTS and ord(ch[0]) in TEXT_SIGNS:
                            ch = TEXT_SIGNS[ord(ch[0])]   # a sign in a word: kept as text
                        else:
                            gap = True
                            if font in SMUFL_FONTS:
                                l, b, r, t = tp.get_charbox(j)
                                code = ALTERNATES.get(font, {}).get(ord(ch[0]), ord(ch[0]))
                                music.append(((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k, code))
                            continue
                    l, b, r, t = tp.get_charbox(j)
                    if r <= l or t <= b:
                        continue
                    italic = bool(flags.value & 64) or bool(re.search(r"Ital|Obli|Slant|Kursiv", font))
                    out.append(((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k, ch, j, gap, last, italic))
                    gap, last = False, j
                if digits:
                    # a time signature's digit stands two spaces high, twice a black head; a
                    # fingering's, in the same font, about one
                    heads = sorted(g[3] - g[1] for g in music if g[4] == 0xE0A4) or sorted(g[3] - g[1] for g in music if g[4] == 0xE0A3)
                    if heads:
                        h = heads[len(heads) // 2]
                        music += [g for g in digits if g[3] - g[1] > 1.5 * h]
                if music:
                    music += _dropped_twins(page, music, left, top, k, raw, ctypes, lily)
                if lily:
                    music = _octave_clefs(music, out)
                    if TEMPO_NOTE:
                        music = _tempo_notes(music, out)
                self.chars[i] = out
                self.music[i] = music
        finally:
            doc.close()

    def __bool__(self) -> bool:
        return any(self.chars.values()) or any(self.music.values())

    def chars_in_box(self, page: int, box: tuple[int, int, int, int], pad: float = 0.0) -> list[tuple[str, float, float, bool]]:
        """The characters of one line of text in the box, left to right: (character, left,
        right edge in page pixels, whether a word or text run starts with it)."""
        x, y, w, h = box
        cs = sorted((c for c in self.chars.get(page, [])
                     if x - pad <= (c[0] + c[2]) / 2 <= x + w + pad and y - pad <= (c[1] + c[3]) / 2 <= y + h + pad),
                    key=lambda c: (c[0] + c[2]) / 2)
        if not cs:
            return []
        height = sorted(c[3] - c[1] for c in cs)[len(cs) // 2]
        out, prev = [], None
        for c in cs:
            if prev is not None and _accent(c[4]):
                ch, a, _, brk = out[-1]
                out[-1] = (unicodedata.normalize("NFC", ch + COMBINING.get(c[4], c[4])), a, c[2], brk)
                continue
            # A break: a space, or a run of its own (not next in the PDF's text: lyrics are
            # written syllable by syllable, in any order), or letters standing apart.
            brk = prev is not None and (c[6] or c[7] != prev[5] or c[0] - prev[2] > 0.2 * height)
            out.append((c[4], c[0], c[2], brk))
            prev = c
        return out

    def words_in_box(self, page: int, box: tuple[int, int, int, int], pad: float = 0.0,
                     style: bool = False) -> list[tuple]:
        """The words of one line of text in the box (see in_box), left to right, each with
        its left and right edge in page pixels (and with `style`, whether it is all in italics)."""
        x, y, w, h = box
        cs = [c for c in self.chars.get(page, [])
              if x - pad <= (c[0] + c[2]) / 2 <= x + w + pad and y - pad <= (c[1] + c[3]) / 2 <= y + h + pad]
        words = _words(cs)
        return words if style else [(t, a, b) for t, a, b, _ in words]

    def line_near(self, page: int, box: tuple[int, int, int, int], baseline: float) -> list[tuple[str, float, float, bool]]:
        """The words (as words_in_box with style) of the line of text in the box whose
        letters stand nearest `baseline`, whole even where the box cuts through it."""
        x, y, w, h = box
        sel = [c for c in self.chars.get(page, []) if x <= (c[0] + c[2]) / 2 <= x + w and c[3] > y and c[1] < y + h]
        lines: list[list] = []   # [top, bottom, chars], as in_box finds them
        for c in sorted(sel, key=lambda c: -(c[3] - c[1])):
            for ln in lines:
                if min(c[3], ln[1]) - max(c[1], ln[0]) > 0.3 * min(c[3] - c[1], ln[1] - ln[0]):
                    ln[0], ln[1] = min(ln[0], c[1]), max(ln[1], c[3])
                    ln[2].append(c)
                    break
            else:
                lines.append([c[1], c[3], [c]])
        if not lines:
            return []
        def foot(ln):   # the letters' baseline: the usual bottom of its letters
            bottoms = sorted(c[3] for c in ln[2] if c[4].isalnum()) or [ln[1]]
            return bottoms[len(bottoms) // 2]
        return _words(min(lines, key=lambda ln: abs(foot(ln) - baseline))[2])

    def words_at(self, page: int, box: tuple[int, int, int, int], pad: float = 0.0,
                 avoid: list[tuple[int, int, int, int]] = ()) -> list[tuple[str, float, float, bool]]:
        """The printed words a box catches, whole: a reader's box may stop short of a word's
        first or last letter ("нал" of "знал"). The box's line only (the one nearest its
        middle); a word grows only by letters the PDF writes in one string with it, on that
        line, and not into the `avoid` boxes (the other syllables)."""
        x, y, w, h = box
        chars = self.chars.get(page, [])
        cx = lambda c: (c[0] + c[2]) / 2
        cy = lambda c: (c[1] + c[3]) / 2
        inside = [c for c in chars if x - pad <= cx(c) <= x + w + pad and y - pad <= cy(c) <= y + h + pad]
        if not inside:
            return []
        letters = [c for c in inside if c[4].isalnum()] or inside   # (dots and commas are short)
        height = sorted(c[3] - c[1] for c in letters)[len(letters) // 2]
        line = cy(min(letters, key=lambda c: abs(cy(c) - (y + h / 2))))
        core = [c for c in letters if abs(cy(c) - line) < 0.5 * height]
        top, bottom = min(c[1] for c in core), max(c[3] for c in core)
        on_line = lambda c: c[1] < bottom and c[3] > top   # (a full stop, a comma too)
        free = lambda c: not any(a <= cx(c) <= a + aw and b <= cy(c) <= b + bh for a, b, aw, bh in avoid)
        sel = {c[5]: c for c in inside if on_line(c)}
        by_index = {c[5]: c for c in chars}
        after = {c[7]: c for c in chars if not c[6]}   # the character written right after one
        grow = list(sel.values())
        while grow:
            c = grow.pop()
            for n in (by_index.get(c[7]) if not c[6] else None, after.get(c[5])):
                if n is not None and n[5] not in sel and on_line(n) and free(n) \
                        and min(abs(n[0] - c[2]), abs(c[0] - n[2])) < 0.6 * height:
                    sel[n[5]] = n
                    grow.append(n)
        return _words(list(sel.values()))

    def in_box(self, page: int, box: tuple[int, int, int, int], pad: float = 0.0) -> str:
        """The text whose characters' centres lie in the box (page 0-based, box x, y, w, h
        in page pixels), line by line, with spaces where the letters part."""
        x, y, w, h = box
        sel = [c for c in self.chars.get(page, [])
               if x - pad <= (c[0] + c[2]) / 2 <= x + w + pad and y - pad <= (c[1] + c[3]) / 2 <= y + h + pad]
        if not sel:
            return ""
        # Lines: characters overlapping a line's height join it (raised "ère", a
        # descender, an accent set apart all stay on their line).
        lines: list[list] = []
        for c in sorted(sel, key=lambda c: -(c[3] - c[1])):
            for ln in lines:
                overlap = min(c[3], ln[1]) - max(c[1], ln[0])
                if overlap > 0.3 * min(c[3] - c[1], ln[1] - ln[0]):
                    ln[0], ln[1] = min(ln[0], c[1]), max(ln[1], c[3])
                    ln[2].append(c)
                    break
            else:
                lines.append([c[1], c[3], [c]])
        text = []
        for top, bottom, cs in sorted(lines, key=lambda ln: ln[0]):
            cs.sort(key=lambda c: (c[0] + c[2]) / 2)
            height = sorted(c[3] - c[1] for c in cs)[len(cs) // 2]
            s, prev = "", None
            for c in cs:
                ch = c[4]
                if prev is not None and _accent(ch):
                    s += COMBINING.get(ch, ch)   # an accent printed apart: onto the letter before
                    continue
                # A word break: between characters the PDF writes one after the other, where
                # it writes a space; between others (separate runs), where they stand apart
                if prev is not None and (c[6] if c[7] == prev[5] else c[0] - prev[2] > 0.2 * height):
                    s += " "
                s += ch
                prev = c
            text.append(unicodedata.normalize("NFC", s))
        return " ".join(text)


def _words(cs: list[tuple]) -> list[tuple[str, float, float, bool]]:
    """Characters of one line as words, left to right: (text, left, right, all italic)."""
    cs = sorted(cs, key=lambda c: (c[0] + c[2]) / 2)
    if not cs:
        return []
    height = sorted(c[3] - c[1] for c in cs)[len(cs) // 2]
    words: list[list] = []
    prev = None
    for c in cs:
        if prev is not None and _accent(c[4]):
            words[-1][0] += COMBINING.get(c[4], c[4])
            continue
        # a break: where the PDF writes a space between characters it writes one after the
        # other; between others (separate runs), where they stand apart
        if prev is None or (c[6] if c[7] == prev[5] else c[0] - prev[2] > 0.2 * height):
            words.append([c[4], c[0], c[2], c[8]])
        else:
            words[-1][0] += c[4]
            words[-1][2] = c[2]
            words[-1][3] = words[-1][3] and c[8]
        prev = c
    return [(unicodedata.normalize("NFC", t), a, b, it) for t, a, b, it in words]


def _tempo_notes(music: list[tuple], chars: list[tuple]) -> list[tuple]:
    """Without the note of a tempo mark, "(♩ = 63)": LilyPond sets its head and flag in the
    music font, on the text's line, just before the "="."""
    out = music
    for c in chars:
        if c[4] != "=":
            continue
        w, h = c[2] - c[0], c[3] - c[1]
        out = [g for g in out if not (c[0] - 4 * w <= g[2] <= c[0] + 0.5 * w and g[3] > c[1] - 1.5 * h
                                      and g[1] < c[3] + 2 * h and g[3] - g[1] < 6 * h)]
    return out


def _octave_clefs(music: list[tuple], chars: list[tuple]) -> list[tuple]:
    """LilyPond sets a clef's small 8 (treble_8, a tenor's clef) as text: a clef with an 8
    centred just under (over) it becomes the SMuFL clef an octave down (up)."""
    eights = [c for c in chars if c[4] == "8"]
    out = []
    for g in music:
        if g[4] in OCTAVE_CLEFS and eights:
            h, xc = g[3] - g[1], (g[0] + g[2]) / 2
            for c in eights:
                if g[0] <= (c[0] + c[2]) / 2 <= g[2] and abs((c[0] + c[2]) / 2 - xc) < 0.35 * (g[2] - g[0]) + 1:
                    if -0.25 * h <= c[1] - g[3] <= 0.15 * h:
                        g = (*g[:4], OCTAVE_CLEFS[g[4]][0])
                        break
                    if -0.15 * h <= g[1] - c[3] <= 0.25 * h:
                        g = (*g[:4], OCTAVE_CLEFS[g[4]][1])
                        break
        out.append(g)
    return out


def _dropped_twins(page, music: list[tuple], left: float, top: float, k: float, raw, ctypes, lily) -> list[tuple]:
    """PDFium's text layer drops a character that repeats one just before it close by (it
    takes it for text printed twice, as some PDFs fake bold): the lower 4 of a 4/4, a
    third's second head. Each such text object of a music font is still there, its text
    empty: it is the sign of the same size printed nearest it."""
    out = []
    tp = None
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT]):
        font = raw.FPDFTextObj_GetFont(obj.raw)
        n = raw.FPDFFont_GetBaseFontName(font, None, 0)
        buf = ctypes.create_string_buffer(max(n, 1))
        raw.FPDFFont_GetBaseFontName(font, buf, n)
        name = buf.value.decode("latin-1").split("+", 1)[-1].replace(" ", "")
        if name not in SMUFL_FONTS and not (lily and re.search(r"(Emmentaler|emmentaler|feta)(?!-alphabet)", name)):
            continue
        if tp is None:
            tp = page.get_textpage()
        if raw.FPDFTextObj_GetText(obj.raw, tp.raw, None, 0) > 2:
            continue   # its text kept: already read
        l, b, r, t = obj.get_bounds()
        box = ((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k)
        w, h = box[2] - box[0], box[3] - box[1]
        if w <= 0 or h <= 0:
            continue
        if any(abs(g[0] - box[0]) < 0.2 * w and abs(g[1] - box[1]) < 0.2 * h for g in music):
            continue   # read already (LilyPond's signs have no text to give)
        twins = [g for g in music if abs((g[2] - g[0]) - w) < 0.05 * w + 1 and abs((g[3] - g[1]) - h) < 0.05 * h + 1
                 and abs(g[0] - box[0]) < 0.5 * w and abs(g[1] - box[1]) < 3 * h]
        if twins:
            g = min(twins, key=lambda g: abs(g[1] - box[1]))
            out.append((*box, g[4]))
    return out
