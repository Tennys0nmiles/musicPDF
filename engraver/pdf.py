"""A minimal PDF writer: pages of filled and stroked paths and text in the standard PDF
fonts (Times, Helvetica), which every PDF viewer provides, so nothing is embedded. Text with
letters those fonts lack (Cyrillic, Greek, Hebrew...) is set in Liberation Serif, which has
Times's widths, embedded in the file (fonts/: SIL Open Font License).

Coordinates are in points (1/72 inch) with the origin at the top left and y pointing
down, like the layout; they are flipped to PDF's bottom-left origin on output.
"""
import math, zlib

from . import ttf
from .fontmetrics import WIDTHS

FONTS = {name: f"F{i}" for i, name in enumerate(WIDTHS, 1)}


def _num(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def _encode(s: str) -> bytes:
    """Text as Windows-1252 (the standard fonts' encoding); other characters become '?'."""
    return s.replace("♯", "#").replace("♭", "b").replace("♮", "").encode("cp1252", errors="replace")


def _plain(s: str) -> str:
    return s.replace("♯", "#").replace("♭", "b").replace("♮", "")


def needs_unicode(s: str) -> bool:
    """Has the text a letter the standard fonts (Windows-1252) lack?"""
    try:
        _plain(s).encode("cp1252")
        return False
    except UnicodeEncodeError:
        return True


def text_width(s: str, font: str, size: float) -> float:
    if needs_unicode(s):
        f = ttf.load(font)
        return sum(f.width(f.glyph(ch)) for ch in _plain(s)) * size / 1000
    w = WIDTHS[font]
    return sum(w[c - 32] if 32 <= c <= 255 else 500 for c in _encode(s)) * size / 1000


class Page:
    def __init__(self, width: float = 612, height: float = 792):
        self.width, self.height = width, height
        self.ops: list[str] = []
        self._color = (0, 0, 0)
        self.unicode: dict[str, dict[int, str]] = {}   # standard font -> glyphs used of its stand-in

    # -- state
    def _set_color(self, rgb):
        rgb = rgb or (0, 0, 0)
        if rgb != self._color:
            r, g, b = (_num(c / 255 if max(rgb) > 1 else c) for c in rgb)
            self.ops.append(f"{r} {g} {b} rg {r} {g} {b} RG")
            self._color = rgb

    def _y(self, y: float) -> float:
        return self.height - y

    # -- shapes
    def path(self, cmds, fill: bool = True, width: float = 0.0, color=None, evenodd: bool = False):
        """cmds: ('M', x, y), ('L', x, y), ('C', x1, y1, x2, y2, x, y), ('Z',)."""
        self._set_color(color)
        out = []
        for c in cmds:
            if c[0] == "M":
                out.append(f"{_num(c[1])} {_num(self._y(c[2]))} m")
            elif c[0] == "L":
                out.append(f"{_num(c[1])} {_num(self._y(c[2]))} l")
            elif c[0] == "C":
                out.append(" ".join(_num(v) for v in (c[1], self._y(c[2]), c[3], self._y(c[4]), c[5], self._y(c[6]))) + " c")
            elif c[0] == "Z":
                out.append("h")
        if fill:
            out.append("f*" if evenodd else "f")
        else:
            out.insert(0, f"{_num(width)} w 1 J 1 j")
            out.append("S")
        self.ops.append(" ".join(out))

    def polygon(self, pts, color=None, evenodd: bool = False):
        if len(pts) < 3:
            return
        self.path([("M", *pts[0])] + [("L", *p) for p in pts[1:]] + [("Z",)], color=color, evenodd=evenodd)

    def line(self, x1, y1, x2, y2, width: float, color=None, cap: int = 0, dash: tuple | None = None):
        self._set_color(color)
        d = f"[{' '.join(_num(v) for v in dash)}] 0 d " if dash else ""
        self.ops.append(f"{d}{_num(width)} w {cap} J {_num(x1)} {_num(self._y(y1))} m "
                        f"{_num(x2)} {_num(self._y(y2))} l S" + (" [] 0 d" if dash else ""))

    def rect(self, x, y, w, h, color=None):
        self._set_color(color)
        self.ops.append(f"{_num(x)} {_num(self._y(y + h))} {_num(w)} {_num(h)} re f")

    def ellipse(self, cx, cy, rx, ry, angle: float = 0.0, color=None, hole=None):
        """Filled ellipse (angle in degrees, counterclockwise as seen); `hole`: (rx, ry, angle)
        of an inner ellipse cut out of it (half and whole noteheads)."""
        cmds = _ellipse_cmds(cx, cy, rx, ry, angle)
        if hole:
            cmds += _ellipse_cmds(cx, cy, *hole)
        self.path(cmds, color=color, evenodd=bool(hole))

    def text(self, x, y, s: str, font: str = "Times-Roman", size: float = 10, color=None, anchor: str = "left"):
        """Text with its baseline at y; anchor left, center or right at x."""
        if not s:
            return
        if anchor != "left":
            w = text_width(s, font, size)
            x -= w / 2 if anchor == "center" else w
        self._set_color(color)
        if needs_unicode(s):
            f = ttf.load(font)
            used = self.unicode.setdefault(font, {})
            gids = []
            for ch in _plain(s):
                g = f.glyph(ch)
                used.setdefault(g, ch if g == f.cmap.get(ord(ch)) else "?")
                gids.append(g)
            self.ops.append(f"BT /U{FONTS[font][1:]} {_num(size)} Tf {_num(x)} {_num(self._y(y))} Td <" +
                            "".join(f"{g:04X}" for g in gids) + "> Tj ET")
            return
        raw = _encode(s).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        self.ops.append(f"BT /{FONTS[font]} {_num(size)} Tf {_num(x)} {_num(self._y(y))} Td (" +
                        raw.decode("latin-1") + ") Tj ET")


def _ellipse_cmds(cx, cy, rx, ry, angle):
    k = 0.5523
    a = math.radians(-angle)
    ca, sa = math.cos(a), math.sin(a)
    rot = lambda x, y: (cx + x * ca - y * sa, cy + x * sa + y * ca)
    p = [rot(rx, 0), rot(rx, k * ry), rot(k * rx, ry), rot(0, ry), rot(-k * rx, ry), rot(-rx, k * ry),
         rot(-rx, 0), rot(-rx, -k * ry), rot(-k * rx, -ry), rot(0, -ry), rot(k * rx, -ry), rot(rx, -k * ry)]
    return [("M", *p[0]), ("C", *p[1], *p[2], *p[3]), ("C", *p[4], *p[5], *p[6]),
            ("C", *p[7], *p[8], *p[9]), ("C", *p[10], *p[11], *p[0]), ("Z",)]


def write(pages: list[Page], title: str = "") -> bytes:
    """The PDF file."""
    objs: list[bytes] = []

    def add(b: bytes) -> int:
        objs.append(b)
        return len(objs)

    catalog = add(b"")  # filled in below
    pages_id = add(b"")
    font_ids = {name: add(f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} /Encoding /WinAnsiEncoding >>".encode())
                for name in FONTS}
    fonts = " ".join(f"/{FONTS[n]} {i} 0 R" for n, i in font_ids.items())
    used: dict[str, dict[int, str]] = {}
    for p in pages:
        for name, glyphs in p.unicode.items():
            used.setdefault(name, {}).update(glyphs)
    files: dict[str, int] = {}   # one embedded file per face, even when two styles share it
    for name, glyphs in used.items():
        fonts += f" /U{FONTS[name][1:]} {_embed(ttf.load(name), glyphs, add, files)} 0 R"
    kids = []
    for p in pages:
        data = zlib.compress("\n".join(p.ops).encode("latin-1"))
        content = add(f"<< /Length {len(data)} /Filter /FlateDecode >>\nstream\n".encode() + data + b"\nendstream")
        kids.append(add(f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {_num(p.width)} {_num(p.height)}] "
                        f"/Resources << /Font << {fonts} >> >> /Contents {content} 0 R >>".encode()))
    objs[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
    objs[pages_id - 1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
    if needs_unicode(title):
        info = add(b"<< /Producer (musicPDF) /Title <FEFF" + title.encode("utf-16-be").hex().upper().encode() + b"> >>")
    else:
        info = add(b"<< /Producer (musicPDF) /Title (" + _encode(title).replace(b"(", b"\\(").replace(b")", b"\\)") + b") >>")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, b in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + b + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _embed(f: ttf.TrueType, glyphs: dict[int, str], add, files: dict[str, int]) -> int:
    """A Type 0 font over the TrueType file (glyph indices as character codes), with the
    widths of the glyphs used and a map back to their characters (for search and copy)."""
    if f.name not in files:
        data = zlib.compress(f.data)
        files[f.name] = add(f"<< /Length {len(data)} /Length1 {len(f.data)} /Filter /FlateDecode >>\nstream\n".encode()
                            + data + b"\nendstream")
    k = 1000 / f.upem
    flags = 2 | 32 | (64 if f.italic_angle else 0)   # serif, nonsymbolic, italic
    desc = add((f"<< /Type /FontDescriptor /FontName /{f.name} /Flags {flags} "
                f"/FontBBox [{' '.join(_num(v * k) for v in f.bbox)}] /ItalicAngle {_num(f.italic_angle)} "
                f"/Ascent {_num(f.ascent * k)} /Descent {_num(f.descent * k)} /CapHeight {_num(f.cap_height * k)} "
                f"/StemV 80 /FontFile2 {files[f.name]} 0 R >>").encode())
    widths = " ".join(f"{g} [{_num(f.width(g))}]" for g in sorted(glyphs))
    cid = add((f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{f.name} "
               f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
               f"/FontDescriptor {desc} 0 R /CIDToGIDMap /Identity /DW 500 /W [{widths}] >>").encode())
    cmap = ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
            "1 begincodespacerange <0000> <FFFF> endcodespacerange\n")
    items = sorted(glyphs.items())
    for i in range(0, len(items), 100):   # (at most 100 to a block)
        chunk = items[i:i + 100]
        cmap += f"{len(chunk)} beginbfchar\n" + "\n".join(
            f"<{g:04X}> <{ch.encode('utf-16-be').hex().upper()}>" for g, ch in chunk) + "\nendbfchar\n"
    cmap += "endcmap CMapName currentdict /CMap defineresource pop end end"
    data = zlib.compress(cmap.encode())
    to_unicode = add(f"<< /Length {len(data)} /Filter /FlateDecode >>\nstream\n".encode() + data + b"\nendstream")
    return add((f"<< /Type /Font /Subtype /Type0 /BaseFont /{f.name} /Encoding /Identity-H "
                f"/DescendantFonts [{cid} 0 R] /ToUnicode {to_unicode} 0 R >>").encode())
