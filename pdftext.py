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
# a treble or bass clef with a small 8 under (over) it: the SMuFL clef an octave down (up)
OCTAVE_CLEFS = {0xE050: (0xE052, 0xE053), 0xE07A: (0xE052, 0xE053), 0xE062: (0xE064, 0xE065),
                0xE07C: (0xE064, 0xE065)}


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
        m = re.search(rb"/BaseFont\s*/([^\s/<>\[\]()]*(?:Emmentaler|emmentaler|feta)[^\s/<>\[\]()]*)", body)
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


def _accent(ch: str) -> bool:
    return ch in COMBINING or unicodedata.category(ch[0]) == "Mn"


class PdfText:
    def __init__(self, pdf: Path, dpi: int):
        import pypdfium2
        import pypdfium2.raw as raw
        # per page: (x0, y0, x1, y1 in page pixels, character, its index in the PDF's text,
        # a space before it there, the index of the character kept before it)
        self.chars: dict[int, list[tuple]] = {}
        # per page: (x0, y0, x1, y1 in page pixels, code point) of signs in a SMuFL font
        self.music: dict[int, list[tuple]] = {}
        import ctypes
        name = ctypes.create_string_buffer(256)
        flags = ctypes.c_int()
        k = dpi / 72
        lily = lily_encodings(Path(pdf))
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
                for j in range(tp.count_chars()):
                    if lily and not raw.FPDFText_IsGenerated(tp.raw, j):
                        raw.FPDFText_GetFontInfo(tp.raw, j, name, len(name), ctypes.byref(flags))
                        if re.search(r"(Emmentaler|emmentaler|feta)(?!-alphabet)", name.value.decode("latin-1").split("+", 1)[-1]):
                            sign = LILY.get(lily_names(tp, j).get(raw.FPDFText_GetUnicode(tp.raw, j), ""))
                            if sign:
                                l, b, r, t = tp.get_charbox(j)
                                music.append(((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k, sign))
                            gap = True
                            continue
                    ch = tp.get_text_range(j, 1)
                    if not ch or ch.isspace():
                        gap = True
                        continue
                    if any(PUA[0] <= ord(c) <= PUA[1] for c in ch):
                        raw.FPDFText_GetFontInfo(tp.raw, j, name, len(name), ctypes.byref(flags))
                        font = name.value.decode("latin-1").split("+", 1)[-1].replace(" ", "")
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
                    out.append(((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k, ch, j, gap, last))
                    gap, last = False, j
                if music:
                    music += _dropped_twins(page, music, left, top, k, raw, ctypes, lily)
                if lily:
                    music = _octave_clefs(music, out)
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

    def words_in_box(self, page: int, box: tuple[int, int, int, int], pad: float = 0.0) -> list[tuple[str, float, float]]:
        """The words of one line of text in the box (see in_box), left to right, each with
        its left and right edge in page pixels."""
        x, y, w, h = box
        cs = sorted((c for c in self.chars.get(page, [])
                     if x - pad <= (c[0] + c[2]) / 2 <= x + w + pad and y - pad <= (c[1] + c[3]) / 2 <= y + h + pad),
                    key=lambda c: (c[0] + c[2]) / 2)
        if not cs:
            return []
        height = sorted(c[3] - c[1] for c in cs)[len(cs) // 2]
        words: list[list] = []
        prev = None
        for c in cs:
            if prev is not None and _accent(c[4]):
                words[-1][0] += COMBINING.get(c[4], c[4])
                continue
            if prev is None or (c[6] if c[7] == prev[5] else c[0] - prev[2] > 0.2 * height):
                words.append([c[4], c[0], c[2]])
            else:
                words[-1][0] += c[4]
                words[-1][2] = c[2]
            prev = c
        return [(unicodedata.normalize("NFC", t), a, b) for t, a, b in words]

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
