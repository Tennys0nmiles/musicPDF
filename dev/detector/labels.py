"""Training labels read from a PDF made by a notation program: no hand labelling.

Its symbols are font glyphs, each with its code and box (pdftext.py reads them).
Staff lines, ledger lines, stems, barlines, beams, slurs and ties are vector paths,
sorted here by their shape against the staves they make.

Each page is rendered so a staff space is classes.SP pixels and saved with its labels:

    python labels.py OUT.npz IN.pdf     (IN.pdf: one score; OUT.npz: its pages)

OUT.npz holds, per page i: img{i} (uint8, ink dark), mask{i} (uint8, bit k = classes.MASKS[k]),
glyph{i} (float32 rows: class, center x, center y, width, height, in pixels)."""
import ctypes, sys
from pathlib import Path

import numpy as np
import pypdfium2
import pypdfium2.raw as raw
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE))
import pdftext  # noqa: E402
from classes import MASKS, SP, class_of  # noqa: E402

HEADS = range(0xE0A0, 0xE100)
# Text faces make_data.py gives to tuplet numbers and to nothing else (font names in the PDF,
# without spaces and style): a digit in one of them is a tuplet's number.
TUPLET_FACES = {"C059", "NimbusRoman", "P052"}


def _paths(page) -> list[dict]:
    """Every path object of the page in page points, y down from the crop box top."""
    left, bottom, right, top = page.get_cropbox()
    out = []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH], max_depth=8):
        l, b, r, t = obj.get_bounds()
        fill, stroke = ctypes.c_int(), ctypes.c_int()
        raw.FPDFPath_GetDrawMode(obj.raw, ctypes.byref(fill), ctypes.byref(stroke))
        m = raw.FS_MATRIX()
        raw.FPDFPageObj_GetMatrix(obj.raw, ctypes.byref(m))
        sw = ctypes.c_float()
        raw.FPDFPageObj_GetStrokeWidth(obj.raw, ctypes.byref(sw))
        polys, cur, bez, curve = [], [], [], False
        for i in range(raw.FPDFPath_CountSegments(obj.raw)):
            seg = raw.FPDFPath_GetPathSegment(obj.raw, i)
            x, y = ctypes.c_float(), ctypes.c_float()
            raw.FPDFPathSegment_GetPoint(seg, ctypes.byref(x), ctypes.byref(y))
            X, Y = m.a * x.value + m.c * y.value + m.e, m.b * x.value + m.d * y.value + m.f
            p = (X - left, top - Y)
            kind = raw.FPDFPathSegment_GetType(seg)
            if kind == raw.FPDF_SEGMENT_MOVETO:
                if len(cur) > 1:
                    polys.append(cur)
                cur, bez = [p], []
            elif kind == raw.FPDF_SEGMENT_LINETO:
                cur.append(p)
            elif kind == raw.FPDF_SEGMENT_BEZIERTO:
                curve = True
                bez.append(p)
                if len(bez) == 3 and cur:
                    p0, (p1, p2, p3) = cur[-1], bez
                    for s in np.linspace(0.125, 1, 8):
                        u = 1 - s
                        cur.append((u**3 * p0[0] + 3 * u * u * s * p1[0] + 3 * u * s * s * p2[0] + s**3 * p3[0],
                                    u**3 * p0[1] + 3 * u * u * s * p1[1] + 3 * u * s * s * p2[1] + s**3 * p3[1]))
                    bez = []
        if len(cur) > 1:
            polys.append(cur)
        scale = abs(m.a * m.d - m.b * m.c) ** 0.5 or 1.0
        width = sw.value * scale if stroke.value else 0.0
        box = (l - left, top - t, r - left, top - b)
        if stroke.value and not fill.value and not curve and polys:
            # PDFium's bounds leave room for line joins: the ink of a drawn line is its two
            # ends, and half the pen's width on either side
            xs, ys = [x for q in polys for x, _ in q], [y for q in polys for _, y in q]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
            dx, dy = (width / 2, 0) if x1 - x0 < y1 - y0 else (0, width / 2)
            box = (x0 - dx, y0 - dy, x1 + dx, y1 + dy)
        out.append({"box": box, "fill": fill.value, "stroke": stroke.value, "polys": polys, "curve": curve, "sw": width})
    return out


def _staves(paths: list[dict]) -> tuple[float, list[tuple[float, float]]]:
    """The staff space and the staves (top line y, bottom line y), in points; (0, []) if none."""
    lines = [p for p in paths if not p["curve"] and (p["box"][3] - p["box"][1]) < 3
             and (p["box"][2] - p["box"][0]) > 8 * max(p["box"][3] - p["box"][1], 0.3)]
    ys = sorted({round((p["box"][1] + p["box"][3]) / 2, 1) for p in lines if p["box"][2] - p["box"][0] > 15})
    gaps = np.round(np.diff(ys), 1) if len(ys) > 1 else np.array([])
    gaps = gaps[(gaps > 2.5) & (gaps < 20)]
    if not len(gaps):
        return 0.0, []
    vals, counts = np.unique(gaps, return_counts=True)
    sp = float(vals[np.argmax(counts)])
    staves, used = [], set()
    for y in ys:
        if y in used:
            continue
        level = [next((v for v in ys if abs(v - (y + j * sp)) <= 0.15 * sp), None) for j in range(5)]
        if all(v is not None for v in level):
            staves.append((y, level[4]))
            used.update(level)
    return sp, staves


def _on_ledger_grid(y: float, staff: tuple[float, float], sp: float) -> bool:
    """Whether y is where a ledger line of this staff goes: a whole number of spaces above
    its top line or below its bottom line, up to 7."""
    top, bottom = staff
    d = top - y if y < top else y - bottom if y > bottom else 0.0
    if not 0.5 * sp <= d <= 7.2 * sp:
        return False
    r = d % sp
    return r <= 0.2 * sp or r >= 0.8 * sp


def _leads_to_head(box, heads: list[tuple], sp: float, staves: list) -> bool:
    """Is there a notehead on this ledger line, or past it on the side away from the staff?"""
    yc = (box[1] + box[3]) / 2
    for x0, y0, x1, y1 in heads:
        if x0 < box[2] and x1 > box[0]:
            y = (y0 + y1) / 2
            if abs(y - yc) <= 0.75 * sp:
                return True
            for top, bottom in staves:
                if y < yc < top and top - y <= 9 * sp or bottom < yc < y and y - bottom <= 9 * sp:
                    return True
    return False


def page_labels(page, glyphs: list[tuple], sp: float, staves: list, k: float, shape: tuple[int, int]):
    """The masks (H, W) uint8 and the glyph rows of one page; glyph boxes in pixels."""
    h, w = shape
    layers = [Image.new("1", (w, h), 0) for _ in MASKS]
    draws = [ImageDraw.Draw(im) for im in layers]
    heads = [g for g in glyphs if g[4] in HEADS]

    def staff_of(y, tol):
        return next((i for i, (a, b) in enumerate(staves) if a - tol <= y <= b + tol), None)

    def rect(cls, box):   # every pixel the line touches
        x0, y0, x1, y1 = (v * k for v in box)
        draws[MASKS.index(cls)].rectangle([int(x0), int(y0), max(int(np.ceil(x1)) - 1, int(x0)),
                                           max(int(np.ceil(y1)) - 1, int(y0))], fill=1)

    for p in _paths(page):
        x0, y0, x1, y1 = p["box"]
        bw, bh = x1 - x0, y1 - y0
        yc, xc = (y0 + y1) / 2, (x0 + x1) / 2
        if bw > 0.9 * shape[1] / k and bh > 0.9 * shape[0] / k:
            continue   # the page's own background
        if not p["curve"] and bh <= 0.35 * sp and bw >= 0.6 * sp:          # horizontal line
            on = [s for s in staves if any(abs(yc - (s[0] + j * sp)) <= 0.15 * sp for j in range(5))]
            if on and bw >= 0.9 * sp:
                rect("staffLine", p["box"])
            elif bw < 4 * sp and any(_on_ledger_grid(yc, st, sp) for st in staves) \
                    and _leads_to_head(p["box"], [tuple(v / k for v in g[:4]) for g in heads], sp, staves):
                rect("ledgerLine", p["box"])
            continue
        if not p["curve"] and bw <= 0.8 * sp and bh >= 1.5 * sp:          # vertical line
            top_s = staff_of(y0, 0.25 * sp)
            on_head = any(g[0] / k - 0.3 * sp <= xc <= g[2] / k + 0.3 * sp
                          and y0 - 0.7 * sp <= (g[1] + g[3]) / 2 / k <= y1 + 0.7 * sp for g in heads)
            if not on_head and top_s is not None and abs(y0 - staves[top_s][0]) <= 0.25 * sp and bh >= 3.5 * sp \
                    and any(abs(y1 - edge) <= 0.25 * sp for st in staves[top_s:] for edge in st):
                # (a barline joining staves is drawn from each staff's top line to the next one's;
                # a stem can span a staff exactly too, but it has a notehead)
                rect("barline", p["box"])
            elif on_head and bw <= 0.35 * sp:
                rect("stem", p["box"])
            continue
        if p["fill"] and not p["curve"] and p["polys"]:                    # beam: a filled band
            poly = max(p["polys"], key=len)
            if 4 <= len(poly) <= 6:
                a = np.array(poly)
                area = 0.5 * abs(np.dot(a[:, 0], np.roll(a[:, 1], 1)) - np.dot(a[:, 1], np.roll(a[:, 0], 1)))
                edge = max(np.hypot(*(a[i] - a[i - 1])) for i in range(len(a)))
                if edge >= 0.8 * sp and 0.3 * sp <= area / max(edge, 1e-6) <= 0.8 * sp:
                    draws[MASKS.index("beam")].polygon([(x * k, y * k) for x, y in poly], fill=1)
            continue
        if p["curve"] and 0.7 * sp <= bw <= 0.9 * shape[1] / k and bh <= 8 * sp:   # slur, tie
            d = draws[MASKS.index("slurTie")]
            for poly in p["polys"]:
                pts = [(x * k, y * k) for x, y in poly]
                if p["fill"]:
                    d.polygon(pts, fill=1)
                if p["stroke"] or not p["fill"]:
                    d.line(pts + pts[:1] * bool(p["fill"]), fill=1, width=max(1, round(p["sw"] * k)))
    mask = np.zeros((h, w), np.uint8)
    for b, im in enumerate(layers):
        mask |= (np.asarray(im, dtype=np.uint8) << b).astype(np.uint8)
    rows = [(class_of(g[4]), (g[0] + g[2]) / 2, (g[1] + g[3]) / 2, g[2] - g[0], g[3] - g[1]) for g in glyphs
            if g[2] > g[0] and g[3] > g[1]]
    return mask, np.array(rows, np.float32).reshape(-1, 5)


def _bitmap(doc, page, obj, scale: float = 4.0) -> np.ndarray | None:
    bm = raw.FPDFTextObj_GetRenderedBitmap(doc.raw, page.raw, obj.raw, ctypes.c_float(scale))
    if not bm:
        return None
    try:
        w, h, stride = raw.FPDFBitmap_GetWidth(bm), raw.FPDFBitmap_GetHeight(bm), raw.FPDFBitmap_GetStride(bm)
        buf = ctypes.cast(raw.FPDFBitmap_GetBuffer(bm), ctypes.POINTER(ctypes.c_ubyte * (stride * h))).contents
        a = np.frombuffer(buf, np.uint8).reshape(h, stride)[:, : 4 * w].reshape(h, w, 4)
        return (a[:, :, 3] > 127).copy()   # coverage (alpha)
    finally:
        raw.FPDFBitmap_Destroy(bm)


def _glyphs(doc, page, k: float, layer: list[tuple]) -> list[tuple]:
    """Every music-font glyph of the page, (x0, y0, x1, y1, code) in pixels, read from its
    text objects: PDFium's text layer (`layer`, pdftext's) leaves some out, among them a
    rest repeated in the staff below and the second head of a unison. An object holding one
    glyph gives its code; one PDFium shows no text for is the glyph rendered alike; one
    holding several takes the text layer's glyphs inside it."""
    left, bottom, right, top = page.get_cropbox()
    tp = page.get_textpage()
    out, empty, reps = [], [], {}
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], max_depth=8):
        font = raw.FPDFTextObj_GetFont(obj.raw)
        n = raw.FPDFFont_GetBaseFontName(font, None, 0)
        buf = ctypes.create_string_buffer(max(n, 1))
        raw.FPDFFont_GetBaseFontName(font, buf, n)
        name = buf.value.decode("latin-1").split("+", 1)[-1].replace(" ", "")
        tuplet = name.split("-")[0] in TUPLET_FACES
        if name not in pdftext.SMUFL_FONTS and not tuplet:
            continue
        l, b, r, t = obj.get_bounds()
        box = ((l - left) * k, (top - t) * k, (r - left) * k, (top - b) * k)
        n = raw.FPDFTextObj_GetText(obj.raw, tp.raw, None, 0)
        codes = []
        if n > 2:
            u = (ctypes.c_ushort * (n // 2))()
            raw.FPDFTextObj_GetText(obj.raw, tp.raw, u, n)
            codes = [c for c in u if c and not chr(c).isspace()]
            if tuplet:
                codes = [0xE880 + c - 48 for c in codes if 48 <= c <= 57]
                if len(codes) != 1:
                    continue
        if len(codes) == 1:
            code = pdftext.ALTERNATES.get(name, {}).get(codes[0], codes[0])
            out.append((*box, code))
            size = ctypes.c_float()
            raw.FPDFTextObj_GetFontSize(obj.raw, ctypes.byref(size))
            reps.setdefault((code, round(size.value, 2)), obj)
        elif not codes:
            empty.append((obj, box))
        else:
            out += [g for g in layer if box[0] - 1 <= (g[0] + g[2]) / 2 <= box[2] + 1
                    and box[1] - 1 <= (g[1] + g[3]) / 2 <= box[3] + 1]
    if empty:
        templates = [(code, bm) for (code, _), obj in reps.items()
                     if (bm := _bitmap(doc, page, obj)) is not None]
        for obj, box in empty:
            bm = _bitmap(doc, page, obj)
            if bm is None:
                continue
            best, code = 0.0, None   # by overlap: sub-pixel placing differs
            for c, tmpl in templates:
                if abs(tmpl.shape[0] - bm.shape[0]) > 1 or abs(tmpl.shape[1] - bm.shape[1]) > 1:
                    continue
                h, w = min(tmpl.shape[0], bm.shape[0]), min(tmpl.shape[1], bm.shape[1])
                a, t2 = bm[:h, :w], tmpl[:h, :w]
                iou = (a & t2).sum() / max((a | t2).sum(), 1)
                if iou > best:
                    best, code = iou, c
            if best >= 0.85:
                out.append((*box, code))
    return out


def score_labels(pdf: Path, max_pages: int = 10**6, rng=None) -> dict[str, np.ndarray] | None:
    """The labels of a PDF's pages (of `max_pages` of them, picked with `rng`, a random.Random)."""
    doc = pypdfium2.PdfDocument(str(pdf))
    sp = 0.0
    for i in range(len(doc)):
        sp, staves = _staves(_paths(doc[i]))
        if staves:
            break
    if not sp:
        return None
    k = SP / sp
    dpi = 72 * k
    guess = pdftext._dropped_twins
    pdftext._dropped_twins = lambda *a, **kw: []
    try:
        text = pdftext.PdfText(pdf, dpi)
    finally:
        pdftext._dropped_twins = guess
    out = {"sp_pt": np.array(sp, np.float32), "dpi": np.array(dpi, np.float32)}
    n = 0
    which = list(range(len(doc)))
    if len(which) > max_pages:
        which = sorted(rng.sample(which, max_pages))
    for i in which:
        page = doc[i]
        _, staves = _staves(_paths(page))
        if not staves:
            continue   # no music on the page
        img = np.asarray(page.render(scale=k, grayscale=True).to_pil().convert("L"))
        music = _glyphs(doc, page, k, text.music.get(i, []))
        mask, glyphs = page_labels(page, music, sp, staves, k, img.shape)
        out[f"img{n}"], out[f"mask{n}"], out[f"glyph{n}"] = img, mask, glyphs
        n += 1
    out["pages"] = np.array(n)
    return out if n else None


if __name__ == "__main__":
    labels = score_labels(Path(sys.argv[2]))
    if labels is None:
        sys.exit(f"{sys.argv[2]}: no staves or no music glyphs")
    np.savez_compressed(sys.argv[1], **labels)
