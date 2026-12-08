"""Before/after audit of a run.

Two questions, answered separately:
- Was the music read right? Only a person can tell for sure: the page shows each line
  of the original next to the same bars as read, so the two can be compared by eye.
- Was it transposed right? This is checked note by note: every note, chord symbol and
  key signature of the score as read must reappear in the transposed score, in the
  same place, moved by exactly the chosen number of semitones.
"""
import base64, html, io, json, re, shutil, subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import engrave

STEPS = "CDEFGAB"
PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NAMES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"]
DPI = 120          # resolution of the pictures in the audit
GOOD, BAD, UNSURE = (30, 142, 62), (200, 40, 30), (230, 140, 0)


# ------------------------------------------------------------------ reading MusicXML

@dataclass
class Note:
    onset: Fraction   # quarter notes from the start of the bar
    midi: int
    step: int         # diatonic step number: 7 * octave + letter
    name: str         # as written, e.g. "F♯4"
    grace: bool


@dataclass
class Bar:
    notes: list[Note] = field(default_factory=list)
    chords: list[tuple[int, str, int | None]] = field(default_factory=list)  # (root pc, kind, bass pc)
    keys: list[int] = field(default_factory=list)                             # key signatures written here
    key: int = 0                                                              # key signature in force


def _pitch(p: ET.Element) -> tuple[int, int, str]:
    step, octave = p.findtext("step"), int(p.findtext("octave"))
    alter = round(float(p.findtext("alter") or 0))
    name = step + {-2: "𝄫", -1: "♭", 0: "", 1: "♯", 2: "𝄪"}.get(alter, "?") + str(octave)
    return 12 * (octave + 1) + PC[step] + alter, 7 * octave + STEPS.index(step), name


def bars(xml: bytes) -> list[list[Bar]]:
    """Per part, per bar: its notes (with onsets), chord symbols and key signatures."""
    root = ET.fromstring(xml)
    parts = []
    for part in root.findall("part"):
        divisions, key, out = 1, 0, []
        for m in part.findall("measure"):
            bar, t, last = Bar(), Fraction(0), Fraction(0)
            for el in m:
                if el.tag == "attributes":
                    divisions = int(el.findtext("divisions") or 0) or divisions  # (Audiveris may write 0)
                    bar.keys += [int(k.findtext("fifths")) for k in el.findall("key") if k.find("fifths") is not None]
                elif el.tag == "harmony":
                    r = el.find("root")
                    if r is None:
                        continue
                    pc = (PC[r.findtext("root-step")] + round(float(r.findtext("root-alter") or 0))) % 12
                    b = el.find("bass")
                    bass = (PC[b.findtext("bass-step")] + round(float(b.findtext("bass-alter") or 0))) % 12 \
                        if b is not None else None
                    k = el.find("kind")
                    kind = (k.text or "").strip() if k is not None else ""
                    if kind == "none" and "N.C" in (k.get("text") or "") or kind == "none" and r.find("root-step").get("text") == "":
                        kind = "N.C."   # no chord: the root is a placeholder
                    elif kind in ("none", ""):
                        kind = "major"  # MuseScore exports a plain triad it has transposed as "none"
                    bar.chords.append((pc, kind, bass))
                elif el.tag in ("backup", "forward"):
                    d = Fraction(int(el.findtext("duration") or 0), divisions)
                    t += -d if el.tag == "backup" else d
                elif el.tag == "note":
                    grace = el.find("grace") is not None
                    dur = Fraction(0) if grace else Fraction(int(el.findtext("duration") or 0), divisions)
                    onset = last if el.find("chord") is not None else t
                    if el.find("chord") is None:
                        last, t = t, t + dur
                    p = el.find("pitch")
                    if p is not None and el.find("cue") is None:
                        midi, step, name = _pitch(p)
                        bar.notes.append(Note(onset, midi, step, name, grace))
            # A restated key (a courtesy repeat of the one in force) is not a change.
            bar.keys = [k for k in bar.keys if k != key] if len(set(bar.keys)) == 1 else bar.keys
            key = bar.key = bar.keys[-1] if bar.keys else key
            out.append(bar)
        parts.append(out)
    return parts


# ------------------------------------------------------------------ the transposition check

@dataclass
class Check:
    semitones: int
    bars: int = 0
    notes: int = 0
    chords: int = 0
    keys: int = 0
    wrong: dict[int, list[str]] = field(default_factory=dict)  # bar index -> what is wrong there
    respelled: dict[int, list[str]] = field(default_factory=dict)  # bar index -> enharmonic spellings

    @property
    def ok(self) -> bool:
        return not self.wrong

    def summary(self) -> str:
        n = self.semitones
        moved = f"{'+' if n > 0 else '−' if n < 0 else ''}{abs(n)} semitone{'' if abs(n) == 1 else 's'}"
        what = f"{self.notes} notes" + (f", {self.chords} chord symbols" if self.chords else "") + \
            f" and {self.keys} key signature{'' if self.keys == 1 else 's'}"
        if self.ok:
            return f"All {what} in {self.bars} bars moved by exactly {moved}."
        return (f"Checked {what} in {self.bars} bars: {len(self.wrong)} bar{'' if len(self.wrong) == 1 else 's'} "
                f"did not move by exactly {moved}.")


def diatonic_steps(src_key: int, dst_key: int, semitones: int) -> int:
    """Letter names the transposition moves by (G major -> A major: +1, i.e. a second)."""
    if abs(semitones) == 12:
        return 7 if semitones > 0 else -7
    tonic = lambda f: STEPS.index(engrave.MAJOR[f][0])
    d = (tonic(dst_key) - tonic(src_key)) % 7
    if semitones < 0 and d:
        d -= 7
    return d


def check(before: bytes, after: bytes, semitones: int, src_key: int, dst_key: int,
          notes_only: bool = False) -> Check:
    """Compare the score as read with the transposed one, bar by bar (`notes_only`: just
    the notes, not chord symbols or key signatures)."""
    a, b = bars(before), bars(after)
    c = Check(semitones)
    steps = diatonic_steps(src_key, dst_key, semitones)
    if len(a) != len(b):
        c.wrong[0] = [f"{len(a)} parts as read, {len(b)} after transposing"]
        return c
    c.bars = max((len(p) for p in a), default=0)
    c.keys = 1 + sum(len(bar.keys) for bar in a[0][1:]) if a else 0  # the opening key and each change
    for pa, pb in zip(a, b):
        if len(pa) != len(pb):
            c.wrong.setdefault(min(len(pa), len(pb)), []).append(f"{len(pa)} bars as read, {len(pb)} after")
        for i, (x, y) in enumerate(zip(pa, pb)):
            problems = c.wrong.setdefault(i, [])
            want = Counter((n.onset, n.midi + semitones, n.grace) for n in x.notes)
            got = Counter((n.onset, n.midi, n.grace) for n in y.notes)
            for (t, midi, _), k in (want - got).items():
                problems.append(f"missing {NAMES[midi % 12]}{midi // 12 - 1} at beat {float(t) + 1:g}")
            for (t, midi, _), k in (got - want).items():
                problems.append(f"unexpected {NAMES[midi % 12]}{midi // 12 - 1} at beat {float(t) + 1:g}")
            c.notes += len(x.notes)
            # Same pitch, but spelled other than the interval implies (E♯ written as F).
            later = {(n.onset, n.midi): n for n in y.notes}
            for n in x.notes:
                m = later.get((n.onset, n.midi + semitones))
                if m and m.step - n.step != steps:
                    c.respelled.setdefault(i, []).append(f"{n.name} → {m.name}")
            # (N.C., no chord, has a placeholder root that stays put)
            want_ch = Counter(("N.C.",) if k == "N.C." else
                              ((r + semitones) % 12, k, None if s is None else (s + semitones) % 12)
                              for r, k, s in x.chords)
            got_ch = Counter(("N.C.",) if k == "N.C." else (r, k, s) for r, k, s in y.chords)
            if want_ch != got_ch and not notes_only:
                problems.append("chord symbols differ")
            c.chords += len(x.chords)
            if (x.key * 7 + semitones) % 12 != (y.key * 7) % 12 and not notes_only:
                problems.append(f"key signature: {engrave.MAJOR[y.key]} major, expected "
                                f"{engrave.MAJOR[engrave.target_key(x.key, semitones)]} major")
            if not problems:
                del c.wrong[i]
    return c


# ------------------------------------------------------------------ pictures

@dataclass
class Strip:
    """One line of music as a picture, and where its bars are in it."""
    image: Image.Image
    bars: list[tuple[int, int, int]]   # (bar index, left x, right x)


def _font(size: int):
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
    except OSError:
        try:
            return ImageFont.truetype("arialbd.ttf", size)
        except OSError:
            return ImageFont.load_default()


def engraved_pages(scores: dict[str, Path], out: Path, exports: bool = False
                   ) -> dict[str, tuple[list[Image.Image], list[tuple]]]:
    """Page pictures and bar boxes (page, x, y, w, h in pixels) of MuseScore scores, all in
    one MuseScore run (`exports`: also NAME.musicxml, the score as MuseScore holds it)."""
    job = [{"in": str(path), "out": [str(out / f"{name}.png"), str(out / f"{name}.mpos")] +
            ([str(out / f"{name}.musicxml")] if exports else [])} for name, path in scores.items()]
    (out / "audit-job.json").write_text(json.dumps(job), encoding="utf-8")
    engrave._run("-r", str(DPI), "-S", str(engrave.STYLE), "-j", str(out / "audit-job.json"))
    result = {}
    for name in scores:
        pages = [Image.open(p).convert("RGB") for p in
                 sorted(out.glob(f"{name}-*.png"), key=lambda p: int(p.stem.rsplit("-", 1)[1]))]
        boxes = []
        for e in ET.parse(out / f"{name}.mpos").getroot().iter("element"):
            # positions are in twelfths of a pixel at the export resolution
            boxes.append((int(e.get("page")), *(float(e.get(k)) / 12 for k in ("x", "y", "sx", "sy"))))
        result[name] = (pages, boxes)
    return result


def _systems(boxes: list[tuple]) -> list[list[int]]:
    """Bar indices grouped by line of music (same page, same top)."""
    lines: list[list[int]] = []
    for i, (page, x, y, w, h) in enumerate(boxes):
        if lines and boxes[lines[-1][-1]][0] == page and abs(boxes[lines[-1][-1]][2] - y) < 1:
            lines[-1].append(i)
        else:
            lines.append([i])
    return lines


def _stitch(pages: list[Image.Image], boxes: list[tuple], wanted: list[int]) -> Strip:
    """The given bars of an engraved score, cut out and put side by side."""
    pieces, marks, x0 = [], [], 0
    for i in wanted:
        if i >= len(boxes):
            continue
        page, x, y, w, h = boxes[i]
        im = pages[page]
        # Room above and below for ledger lines, chord symbols and lyrics, but only up to
        # halfway to the next line of music on the page.
        pad = 0.6 * h + 25
        above = [b[2] + b[4] for b in boxes if b[0] == page and b[2] + b[4] <= y]
        below = [b[2] for b in boxes if b[0] == page and b[2] >= y + h]
        top = max(y - pad, (max(above) + y) / 2 if above else 0, 0)
        bottom = min(y + h + pad, (min(below) + y + h) / 2 if below else im.height, im.height)
        piece = im.crop((int(x), int(top), int(x + w) + 1, int(bottom)))
        pieces.append((piece, int(top)))
        marks.append((i, x0, x0 + piece.width))
        x0 += piece.width
    if not pieces:
        return Strip(Image.new("RGB", (10, 10), "white"), [])
    top = min(t for _, t in pieces)
    height = max(t - top + p.height for p, t in pieces)
    strip = Image.new("RGB", (x0, height), "white")
    x = 0
    for p, t in pieces:
        strip.paste(p, (x, t - top))
        x += p.width
    return Strip(strip, marks)


def _original_lines(book, page_files: list[Path]) -> list[Strip]:
    """Each line of music of the original pages, with its bars, at the audit's resolution."""
    scale = DPI / 300
    pages = [Image.open(p).convert("RGB") for p in page_files]
    lines = []
    for s in book.systems:
        im = pages[s.sheet - 1]
        il = s.interline
        top, bottom = s.staves[0][0] - 7 * il, s.staves[-1][1] + 7 * il
        left, right = s.stacks[0].left - 2 * il, s.stacks[-1].right + il
        crop = im.crop((max(0, int(left)), max(0, int(top)), min(im.width, int(right)), min(im.height, int(bottom))))
        crop = crop.resize((max(1, round(crop.width * scale)), max(1, round(crop.height * scale))), Image.LANCZOS)
        x0 = max(0, int(left))
        lines.append(Strip(crop, [(st.measure, round((st.left - x0) * scale), round((st.right - x0) * scale))
                                  for st in s.stacks]))
    return lines


def _label(strip: Strip, status: dict[int, tuple]) -> Image.Image:
    """Bar numbers above each bar, and a colored band under it."""
    font = _font(15)
    band = 7
    im = Image.new("RGB", (strip.image.width, strip.image.height + 20 + band), "white")
    im.paste(strip.image, (0, 20))
    d = ImageDraw.Draw(im)
    for i, l, r in strip.bars:
        color = status.get(i, (110, 110, 110))
        d.text((l + 3, 2), str(i + 1), fill=color, font=font)
        d.line([(l, 0), (l, 18)], fill=(170, 170, 170), width=1)
        d.rectangle([l + 2, im.height - band, r - 2, im.height - 1], fill=color)
    return im


def _png(im: Image.Image) -> str:
    buf = io.BytesIO()
    im.convert("P", palette=Image.ADAPTIVE, colors=64).save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


# ------------------------------------------------------------------ the page

def build(work: Path, xml: Path, transposed_mscz: bytes | None, book=None, flagged=(),
          semitones: int = 0, src_key: int = 0, dst_key: int = 0, title: str = "") -> str:
    """The audit page (self-contained HTML). `work` holds the run's files (page-*.png from
    reading the PDF); `xml` is the score as read; `book` the reader's geometry (None when
    the input was MusicXML: then there is no original page to show)."""
    out = work / "audit"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    scores = {"read": xml}
    if transposed_mscz is not None:
        (out / "transposed.mscz").write_bytes(transposed_mscz)
        scores["transposed"] = out / "transposed.mscz"
    pics = engraved_pages(scores, out, exports=True)
    engraved = (out / "read.musicxml").read_bytes()
    # 1. Did everything read make it into the engraved score? (MuseScore drops what it
    #    can't place, such as a fifth voice on a staff.)
    lost = check(xml.read_bytes(), engraved, 0, src_key, src_key, notes_only=True)
    # 2. Was the engraved score transposed exactly?
    result = None
    if transposed_mscz is not None:
        result = check(engraved, (out / "transposed.musicxml").read_bytes(), semitones, src_key, dst_key)

    flagged0 = {b - 1 for b in flagged}
    status = {}
    for i in range(len(pics["read"][1])):
        status[i] = UNSURE if i in flagged0 or i in lost.wrong else GOOD
        if result and i in result.wrong:
            status[i] = BAD

    page_files = sorted(work.glob("page-*.png"))
    originals = _original_lines(book, page_files) if book is not None and page_files else None
    groups = [[i for i, _, _ in s.bars] for s in originals] if originals else _systems(pics["read"][1])

    rows = []
    for n, bar_ids in enumerate(groups):
        cells = []
        if originals:
            cells.append(("Original", _label(originals[n], {i: status.get(i, GOOD) for i in bar_ids})))
        cells.append(("As read", _label(_stitch(*pics["read"], bar_ids), status)))
        if "transposed" in pics:
            cells.append(("Transposed", _label(_stitch(*pics["transposed"], bar_ids), status)))
        notes = []
        for i in bar_ids:
            if result and i in result.wrong:
                notes.append(f"<li class=bad>Bar {i + 1}: {html.escape('; '.join(result.wrong[i]))}</li>")
            if i in lost.wrong:
                notes.append(f"<li class=unsure>Bar {i + 1}: not all of what was read fits in the engraved score "
                             f"(MuseScore holds at most 4 voices per staff): "
                             f"{html.escape('; '.join(lost.wrong[i][:6]))}</li>")
            if i in flagged0:
                notes.append(f"<li class=unsure>Bar {i + 1}: the reader was unsure of this bar "
                             f"(rhythm doesn't add up, or faint notes): compare it with the original.</li>")
            if result and i in result.respelled:
                notes.append(f"<li class=muted>Bar {i + 1}: spelled differently than the interval implies "
                             f"(same pitch): {html.escape(', '.join(result.respelled[i]))}</li>")
        rows.append(f"<section><h3>Line {n + 1} <span class=muted>· bars {bar_ids[0] + 1}–{bar_ids[-1] + 1}</span></h3>" +
                    "".join(f"<figure><figcaption>{c}</figcaption><img src='{_png(im)}' alt='{c}, line {n + 1}'></figure>"
                            for c, im in cells) +
                    (f"<ul>{''.join(notes)}</ul>" if notes else "") + "</section>")

    head = []
    if result:
        head.append(f"<p class={'good' if result.ok else 'bad'}><b>{'✓' if result.ok else '✗'} Transposition:</b> "
                    f"{html.escape(result.summary())}</p>")
        head.append(f"<p>{html.escape(engrave.key_name(src_key))} → <b>{html.escape(engrave.key_name(dst_key))}</b></p>")
        if result.respelled:
            k = sum(len(v) for v in result.respelled.values())
            head.append(f"<p class=muted>{k} note{'' if k == 1 else 's'} spelled enharmonically "
                        f"(same pitch, other name; listed under their lines).</p>")
    if lost.wrong:
        head.append(f"<p class=unsure><b>Engraving:</b> some notes as read could not be placed in bar"
                    f"{'s' if len(lost.wrong) > 1 else ''} {', '.join(str(b + 1) for b in sorted(lost.wrong))}.</p>")
    if flagged0:
        head.append(f"<p class=unsure><b>Reading:</b> unsure of bar{'s' if len(flagged0) > 1 else ''} "
                    f"{', '.join(str(b + 1) for b in sorted(flagged0))} (orange). Compare those with the original first.</p>")
    how = ("Compare <b>Original</b> with <b>As read</b> to catch reading mistakes: wrong or missing notes, "
           "rhythms, accidentals. " if originals else "") + \
          ("<b>Transposed</b> is checked against <b>As read</b> automatically, note by note. " if result else "") + \
          "Bands under the bars: <span class=good>■ checked</span> <span class=unsure>■ reader unsure</span>" + \
          (" <span class=bad>■ not transposed exactly</span>" if result else "") + "."
    return PAGE.format(title=html.escape(title or "musicPDF audit"), head="".join(head), how=how, rows="".join(rows))


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Audit · {title}</title>
<style>
body{{font:15px system-ui;margin:1.5rem auto;max-width:72rem;padding:0 1rem;color:#1d1d1f;background:#fff;line-height:1.45}}
h1{{font-size:1.4rem;margin:.2rem 0}} h3{{font-size:1rem;margin:1.6rem 0 .4rem}}
section{{border-top:1px solid #ddd}}
figure{{margin:.3rem 0}} figcaption{{font-size:.8rem;color:#5f6368;text-transform:uppercase;letter-spacing:.04em}}
img{{max-width:100%;height:auto;display:block;border:1px solid #eee}}
ul{{margin:.3rem 0;padding-left:1.2rem}}
.good{{color:#1e8e3e}} .bad{{color:#c8281e}} .unsure{{color:#b06000}} .muted{{color:#5f6368}}
.how{{background:#f6f8fa;border-radius:8px;padding:.6rem .9rem}}
</style>
<h1>{title}</h1>
{head}
<p class=how>{how}</p>
{rows}
"""
