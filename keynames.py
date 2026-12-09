"""Key names written on the page ("G Major", "A harmonic minor", "(Bb Concert)", "Key of Eb")
and how they read after transposing. MuseScore transposes notes, key signatures and chord
symbols, but leaves text alone, so a scale sheet would keep its old labels."""
import re

# Positions on the line of fifths: C=0, G=1, F=-1; a sharp adds 7, a flat takes 7.
LETTER = {"F": -1, "C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5}
ACC = {"": 0, "#": 7, "♯": 7, "b": -7, "♭": -7, "bb": -14}
NAMES = "FCGDAEB"

_ACC = r"(?P<acc>bb|[#♯b♭](?![a-z])|\s?-?\s?(?:sharp|flat)\b)?"
_TONIC = r"(?P<tonic>(?-i:[A-G]))"  # capital only: "a major scale" is not A major
_MODE = r"(?:major|minor|harmonic|melodic|natural|concert|dorian|phrygian|lydian|mixolydian|aeolian|locrian|pentatonic|blues|scale|key)\b"
# A key name followed by a mode word ("Bb Major", "F# harmonic minor", "Eb Concert")...
AFTER = re.compile(rf"(?<![A-Za-z]){_TONIC}{_ACC}(?=\s*-?\s*{_MODE})", re.I)
# ...or after "key of" / "in" ("Key of Bb", "Scale in D").
BEFORE = re.compile(rf"(?:\bkey\s+of|\bin)\s+{_TONIC}{_ACC}(?![A-Za-z])", re.I)
LABEL = re.compile(rf"^\s*\(?{_TONIC}{_ACC}\s*-?\s*{_MODE}", re.I)


def is_label(text: str) -> bool:
    """True for text that starts with a key name: "G Major", "A harmonic minor (2 octaves)"."""
    return bool(LABEL.match(text or "")) and len(text) <= 60


def respace(text: str) -> str:
    """A key label that a stray space split ("F Maj or") made whole again; other text as it is."""
    if not text or is_label(text):
        return text
    parts = text.split(" ")
    for i in range(1, min(len(parts), 4)):
        joined = " ".join(parts[:i - 1] + [parts[i - 1] + parts[i]] + parts[i + 1:])
        if is_label(joined):
            return joined
    return text


def _acc(m: re.Match) -> str:
    a = (m.group("acc") or "").strip().lstrip("-").strip().lower()
    return {"sharp": "#", "flat": "b"}.get(a, a)


def _minor_after(text: str, end: int) -> bool:
    return bool(re.match(r"\s*-?\s*(?:(?:harmonic|melodic|natural)\s+)?minor\b", text[end:], re.I))


def name(tpc: int) -> str:
    """Spelling of a line-of-fifths position: 0 -> C, 6 -> F♯, -2 -> B♭."""
    letter = NAMES[(tpc + 1) % 7]
    n = (tpc + 1) // 7
    return letter + ("♯" * n if n > 0 else "♭" * -n)


def transpose_name(tonic: str, delta: int, minor: bool = False) -> str:
    """Move a key's tonic by `delta` fifths (the change in key signature), respelling a key
    past seven sharps or flats as MuseScore respells key signatures (F♭ major -> E major;
    C♯ and C♭ major stay)."""
    letter, acc = tonic[0].upper(), tonic[1:]
    tpc = LETTER[letter] + ACC.get(acc, 0) + delta
    sig = tpc - 3 if minor else tpc  # key signature of the new key
    while sig > 7:
        sig, tpc = sig - 12, tpc - 12
    while sig < -7:
        sig, tpc = sig + 12, tpc + 12
    return name(tpc)


def transpose_text(text: str, delta: int) -> str:
    """Rewrite every key name in `text` for a transposition of `delta` fifths."""
    if not delta or not text:
        return text
    spans = {}
    for rx in (BEFORE, AFTER):
        for m in rx.finditer(text):
            start, end = m.start("tonic"), m.end()
            if not any(s < end and start < e for s, e in spans):
                spans[(start, end)] = transpose_name(m.group("tonic") + _acc(m), delta, _minor_after(text, end))
    for (start, end), new in sorted(spans.items(), reverse=True):
        text = text[:start] + new + text[end:]
    return text
