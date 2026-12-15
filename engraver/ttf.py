"""Just enough of a TrueType font for a PDF: its character map, glyph widths and the
numbers a PDF font descriptor asks for. (The PDF embeds the whole font file.)"""
import struct
from functools import lru_cache
from pathlib import Path

FONTS = Path(__file__).resolve().parent.parent / "fonts"


class TrueType:
    def __init__(self, path: Path):
        self.path = path
        self.data = data = path.read_bytes()
        n = struct.unpack(">H", data[4:6])[0]
        self.tables = {}
        for i in range(n):
            tag, _, off, length = struct.unpack(">4sIII", data[12 + 16 * i:28 + 16 * i])
            self.tables[tag.decode("latin-1")] = (off, length)
        head = self._t("head")
        self.upem = struct.unpack(">H", head[18:20])[0]
        self.bbox = struct.unpack(">hhhh", head[36:44])
        hhea = self._t("hhea")
        self.ascent, self.descent = struct.unpack(">hh", hhea[4:8])
        n_metrics = struct.unpack(">H", hhea[34:36])[0]
        hmtx = self._t("hmtx")
        adv = [struct.unpack(">H", hmtx[4 * i:4 * i + 2])[0] for i in range(n_metrics)]
        n_glyphs = struct.unpack(">H", self._t("maxp")[4:6])[0]
        self.advance = adv + [adv[-1]] * max(n_glyphs - n_metrics, 0)
        post = self._t("post")
        self.italic_angle = struct.unpack(">i", post[4:8])[0] / 65536
        os2 = self._t("OS/2")
        self.cap_height = struct.unpack(">h", os2[88:90])[0] if len(os2) >= 90 else self.ascent
        self.name = path.stem
        self.cmap = self._cmap()

    def _t(self, tag: str) -> bytes:
        off, length = self.tables[tag]
        return self.data[off:off + length]

    def _cmap(self) -> dict[int, int]:
        """Unicode code point -> glyph index (format 12 if the font has it, else 4)."""
        t = self._t("cmap")
        n = struct.unpack(">H", t[2:4])[0]
        subs = {}
        for i in range(n):
            pid, eid, off = struct.unpack(">HHI", t[4 + 8 * i:12 + 8 * i])
            subs[(pid, eid)] = off
        out: dict[int, int] = {}
        off = subs.get((3, 10)) or subs.get((0, 4))
        if off is not None and struct.unpack(">H", t[off:off + 2])[0] == 12:
            ngroups = struct.unpack(">I", t[off + 12:off + 16])[0]
            for g in range(ngroups):
                start, end, gid = struct.unpack(">III", t[off + 16 + 12 * g:off + 28 + 12 * g])
                for c in range(start, end + 1):
                    out[c] = gid + c - start
            return out
        off = subs.get((3, 1)) or subs.get((0, 3))
        if off is None:
            return out
        seg2 = struct.unpack(">H", t[off + 6:off + 8])[0]
        ends = struct.unpack(f">{seg2 // 2}H", t[off + 14:off + 14 + seg2])
        p = off + 16 + seg2
        starts = struct.unpack(f">{seg2 // 2}H", t[p:p + seg2])
        deltas = struct.unpack(f">{seg2 // 2}h", t[p + seg2:p + 2 * seg2])
        ro_at = p + 2 * seg2
        ranges = struct.unpack(f">{seg2 // 2}H", t[ro_at:ro_at + seg2])
        for i, (s, e) in enumerate(zip(starts, ends)):
            for c in range(s, e + 1):
                if c == 0xFFFF:
                    continue
                if ranges[i] == 0:
                    gid = (c + deltas[i]) & 0xFFFF
                else:
                    a = ro_at + 2 * i + ranges[i] + 2 * (c - s)
                    gid = struct.unpack(">H", t[a:a + 2])[0]
                    gid = (gid + deltas[i]) & 0xFFFF if gid else 0
                if gid:
                    out[c] = gid
        return out

    def glyph(self, ch: str) -> int:
        """The glyph for a character; the font's '?' when it has none."""
        return self.cmap.get(ord(ch)) or self.cmap.get(ord("?"), 0)

    def width(self, gid: int) -> float:
        """Advance width in thousandths of the font size."""
        return self.advance[gid] * 1000 / self.upem if gid < len(self.advance) else 500


# The embedded faces for the standard fonts' styles (Liberation Serif has Times's widths).
FILES = {"Times-Roman": "LiberationSerif-Regular.ttf", "Times-Italic": "LiberationSerif-Italic.ttf",
         "Times-Bold": "LiberationSerif-Bold.ttf", "Times-BoldItalic": "LiberationSerif-BoldItalic.ttf",
         "Helvetica": "LiberationSerif-Regular.ttf", "Helvetica-Bold": "LiberationSerif-Bold.ttf"}


@lru_cache(maxsize=None)
def load(standard: str) -> TrueType:
    return TrueType(FONTS / FILES.get(standard, FILES["Times-Roman"]))
