"""Words a born-digital PDF prints, found by place on the page.

A PDF made by a notation program carries its text (title, lyrics, tempo words) as
text: exact, where reading the same words back from pixels may not be ("Ma'or Scales"
for "Major Scales"). The music reader finds where each text is; this gives the PDF's
own characters in that box. A scanned page (one picture covering most of the page) is
left alone: any text it carries is a scanner's guess. Music-font characters (in the
Unicode private-use area: noteheads, dynamics...) are not words and are skipped.
"""
import unicodedata
from pathlib import Path

PUA = (0xE000, 0xF8FF)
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
        k = dpi / 72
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
                out = []
                gap = True   # a space (or line break) since the last character kept
                last = -1    # index of the last character kept
                for j in range(tp.count_chars()):
                    ch = tp.get_text_range(j, 1)
                    if not ch or ch.isspace():
                        gap = True
                        continue
                    if any(PUA[0] <= ord(c) <= PUA[1] for c in ch):
                        gap = True
                        continue
                    l, b, r, t = tp.get_charbox(j)
                    if r <= l or t <= b:
                        continue
                    out.append(((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k, ch, j, gap, last))
                    gap, last = False, j
                self.chars[i] = out
        finally:
            doc.close()

    def __bool__(self) -> bool:
        return any(self.chars.values())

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
