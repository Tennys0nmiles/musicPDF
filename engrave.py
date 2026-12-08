"""MuseScore: transpose a MusicXML score and engrave it (PDF, .mscz) or play it (MP3)."""
import base64, json, os, re, subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import keynames, tools

HERE = Path(__file__).resolve().parent
MUSESCORE = tools.MUSESCORE
STYLE = HERE / "style.mss"
# On Linux MuseScore picks its Qt platform from MU_QT_QPA_PLATFORM (it overrides
# QT_QPA_PLATFORM); without it, it needs a display and fails headless or over ssh.
# (Linux only: Windows and macOS builds draw off-screen without it, and the macOS build has
# no "offscreen" plugin.)
ENV = dict(os.environ) if tools.WINDOWS or tools.MAC else dict(os.environ, QT_QPA_PLATFORM="offscreen",
                                                               MU_QT_QPA_PLATFORM="offscreen")


# Key signatures by number of sharps (+) or flats (-), with their major and minor keys.
MAJOR = {-7: "C♭", -6: "G♭", -5: "D♭", -4: "A♭", -3: "E♭", -2: "B♭", -1: "F", 0: "C",
         1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F♯", 7: "C♯"}
KEYS = list(range(-7, 8))  # every key signature, 7 flats .. 7 sharps
MINOR = {-7: "A♭", -6: "E♭", -5: "B♭", -4: "F", -3: "C", -2: "G", -1: "D", 0: "A",
         1: "E", 2: "B", 3: "F♯", 4: "C♯", 5: "G♯", 6: "D♯", 7: "A♯"}


def key_name(fifths: int) -> str:
    return f"{MAJOR[fifths]} major / {MINOR[fifths]} minor"


def parse_key(text: str) -> int:
    """Key signature (fifths) for a key name: "Am", "A minor", "Bb", "F# major", "E♭m",
    or a pair like "C major / A minor"."""
    t = text.split("/")[0].strip().replace("♯", "#").replace("♭", "b")
    m = re.fullmatch(r"([A-Ga-g])([#b]?)\s*(m|min|minor|maj|major|M)?", t)
    if not m:
        raise ValueError(f"not a key: {text!r} (try e.g. Am, Bb, F# major)")
    tonic = m.group(1).upper() + m.group(2)
    minor = (m.group(3) or "") in ("m", "min", "minor")
    table = MINOR if minor else MAJOR
    for fifths, name in table.items():
        if name.replace("♯", "#").replace("♭", "b") == tonic:
            return fifths
    # Spelled with more than 7 accidentals (D# major): use the enharmonic key.
    pc = ("C D EF G A B".index(tonic[0]) + {"#": 1, "b": -1}.get(tonic[1:], 0)) % 12
    if minor:
        pc = (pc + 3) % 12  # relative major
    return target_key(0, pc)


def semitones_between(src: int, dst: int, direction: str = "closest") -> int:
    """Semitones from key signature src to dst: up, down, or whichever is nearer."""
    up = (7 * (dst - src)) % 12
    if up == 0:
        return 0
    if direction == "up":
        return up
    if direction == "down":
        return up - 12
    return up if up <= 6 else up - 12


def target_key(fifths: int, semitones: int) -> int:
    """Key signature (in fifths) after transposing, spelled with the fewest accidentals."""
    pc = (fifths * 7 + semitones) % 12
    options = [f for f in range(-7, 8) if (f * 7) % 12 == pc]
    return min(options, key=lambda f: (abs(f), f > 0))


def first_key(xml: Path) -> int:
    """Key signature at the first note. A piece in C often has no <key> in its first bar
    (Audiveris writes none), so the first <key> found may belong to a later key change."""
    part = ET.parse(xml).getroot().find("part")
    for el in part.iter() if part is not None else ():
        if el.tag == "key" and el.find("fifths") is not None:
            return int(el.findtext("fifths"))
        if el.tag == "note":
            return 0
    return 0


def _relabel(xml: Path, delta: int, out: Path) -> Path:
    """Copy of the score with key names in its text ("G Major", "Key of Bb") moved by
    `delta` fifths; MuseScore transposes the notes but not the words."""
    if not delta:
        return xml
    tree = ET.parse(xml)
    changed = False
    for el in tree.getroot().iter():
        if el.tag in ("words", "credit-words", "work-title", "movement-title") and el.text:
            new = keynames.transpose_text(el.text, delta)
            changed |= new != el.text
            el.text = new
    if not changed:
        return xml
    copy = out / "engrave.musicxml"
    tree.write(copy, encoding="UTF-8", xml_declaration=True)
    return copy


def _hands_separately(xml: Path) -> bool:
    """True when, in at least half of the systems, some part has nothing but rests: one
    line per hand or instrument, the others silent (scale books, exercise sheets)."""
    parts = [p.findall("measure") for p in ET.parse(xml).getroot().findall("part")]
    if len(parts) < 2:
        return False
    starts = [i for i, m in enumerate(parts[0]) if i == 0 or m.find("print[@new-system='yes']") is not None
              or m.find("print[@new-page='yes']") is not None]
    systems = [range(a, b) for a, b in zip(starts, starts[1:] + [len(parts[0])])]
    sparse = sum(any(all(n.find("rest") is not None for i in rng if i < len(ms) for n in ms[i].iter("note"))
                     for ms in parts) for rng in systems)
    return sparse >= max(len(systems) / 2, 1)


def _style(xml: Path, out: Path) -> Path:
    """The house style, plus hidden empty staves for hands-separately layouts."""
    if not _hands_separately(xml):
        return STYLE
    style = out / "style.mss"
    style.write_text(STYLE.read_text(encoding="utf-8").replace("</Style>", "    <hideEmptyStaves>1</hideEmptyStaves>\n"
                     "    <dontHideStavesInFirstSystem>0</dontHideStavesInFirstSystem>\n  </Style>"), encoding="utf-8")
    return style


def _run(*args: str) -> subprocess.CompletedProcess:
    """Run MuseScore; a stuck run (it once stalled for two minutes) becomes an error."""
    try:
        return subprocess.run([str(MUSESCORE), *args], env=ENV, check=True, capture_output=True, timeout=300,
                              **tools.TEXT, **tools.NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError("MuseScore did not finish within 5 minutes") from None
    except subprocess.CalledProcessError as e:
        tail = "\n".join(((e.stderr or "") + (e.stdout or "")).strip().splitlines()[-8:])
        raise RuntimeError(f"MuseScore failed (exit code {e.returncode})" + (f":\n{tail}" if tail else "")) from None
    except FileNotFoundError:
        raise RuntimeError(f"MuseScore not found at {MUSESCORE}: run setup first") from None


def musescore(xml: Path, semitones: int, out: Path, key: int | None = None) -> tuple[bytes, bytes]:
    """Transpose `xml` by `semitones` (into key signature `key` if given, which fixes the
    spelling, e.g. G-flat vs F-sharp major) and return (pdf, mscz)."""
    src = first_key(xml)
    style = str(_style(xml, out))
    if key is not None and key != src:
        xml = _relabel(xml, key - src, out)
        opts = {"mode": "to_key", "targetKey": key,
                "direction": "up" if semitones > 0 else "down" if semitones < 0 else "closest"}
        opts.update(transposeKeySignatures=True, transposeChordNames=True, useDoubleSharpsFlats=False)
        return _transpose(xml, opts, style, out)
    if semitones == 0:
        pdf, mscz = out / "out.pdf", out / "out.mscz"
        for target in (pdf, mscz):
            _run("-S", style, "-o", str(target), str(xml))
        return pdf.read_bytes(), mscz.read_bytes()
    if abs(semitones) == 12:
        opts = {"mode": "by_interval", "transposeInterval": 25}  # perfect octave
    else:
        opts = {"mode": "to_key", "targetKey": target_key(src, semitones)}
        xml = _relabel(xml, opts["targetKey"] - src, out)
    opts.update(direction="up" if semitones > 0 else "down", transposeKeySignatures=True,
                transposeChordNames=True, useDoubleSharpsFlats=False)
    return _transpose(xml, opts, style, out)


def _transpose(xml: Path, opts: dict, style: str, out: Path) -> tuple[bytes, bytes]:
    """MuseScore's --score-transpose; its result (PDF and .mscz, base64) goes to a JSON file
    (MuseScore on Windows is a GUI program, so its stdout is not reliable)."""
    result = out / "transposed.json"
    _run("-S", style, "-o", str(result), str(xml), "--score-transpose", json.dumps(opts))
    data = json.loads(result.read_text(encoding="utf-8"))
    return base64.b64decode(data["pdf"]), base64.b64decode(data["mscz"])


def export(score: Path, target: Path):
    """Convert with MuseScore; the format follows target's extension (.mp3, .mid, .pdf...).
    Audio uses the bundled basic sounds, so no download or account is needed."""
    args = ["-o", str(target), str(score)]
    if target.suffix.lower() in (".mp3", ".wav", ".ogg", ".flac"):
        args = ["--sound-profile", "MuseScore Basic", *args]
    _run(*args)
