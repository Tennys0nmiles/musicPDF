"""What the detector finds: music symbols, named by their SMuFL code points (the codes a
PDF made by a notation program prints, see pdftext.py), and line-like marks as masks.

Each symbol class lists the codes it stands for; the first is the one the detector
reports (so its output reads like PdfText.music). A music-font glyph in no class is
labelled OTHER: it is a symbol, but not one we name."""

def _r(a: int, b: int) -> list[int]:
    return list(range(a, b + 1))


SYMBOLS: list[tuple[str, list[int]]] = [
    ("noteheadBlack", [0xE0A4]),
    ("noteheadHalf", [0xE0A3]),
    ("noteheadWhole", [0xE0A2]),
    ("noteheadDoubleWhole", [0xE0A0, 0xE0A1]),
    ("noteheadOther", [c for c in _r(0xE0A5, 0xE0FF)]),
    ("restWhole", [0xE4E3]),
    ("restHalf", [0xE4E4]),
    ("restQuarter", [0xE4E5]),
    ("rest8th", [0xE4E6]),
    ("rest16th", [0xE4E7]),
    ("rest32nd", [0xE4E8]),
    ("rest64th", [0xE4E9, 0xE4EA, 0xE4EB]),
    ("restHBar", _r(0xE4EE, 0xE4F2)),
    ("accidentalFlat", [0xE260]),
    ("accidentalNatural", [0xE261]),
    ("accidentalSharp", [0xE262]),
    ("accidentalDoubleSharp", [0xE263]),
    ("accidentalDoubleFlat", [0xE264]),
    ("gClef", [0xE050, 0xE07A]),
    ("gClef8vb", [0xE052]),
    ("gClef8va", [0xE053, 0xE054, 0xE055]),
    ("cClef", [0xE05C, 0xE07B]),
    ("fClef", [0xE062, 0xE07C]),
    ("fClef8vb", [0xE064, 0xE065, 0xE066]),
    ("unpitchedPercussionClef", [0xE069, 0xE06A]),
    *[(f"timeSig{d}", [0xE080 + d]) for d in range(10)],
    ("timeSigCommon", [0xE08A]),
    ("timeSigCutCommon", [0xE08B]),
    ("augmentationDot", [0xE1E7]),
    ("flag8thUp", [0xE240]),
    ("flag8thDown", [0xE241]),
    ("flag16thUp", [0xE242]),
    ("flag16thDown", [0xE243]),
    ("flag32ndUp", [0xE244]),
    ("flag32ndDown", [0xE245]),
    ("flag64thUp", [0xE246, 0xE248, 0xE24A]),
    ("flag64thDown", [0xE247, 0xE249, 0xE24B]),
    ("articStaccato", [0xE4A2, 0xE4A3]),
    ("articAccent", [0xE4A0, 0xE4A1]),
    ("articTenuto", [0xE4A4, 0xE4A5]),
    ("articMarcato", [0xE4AC, 0xE4AD]),
    ("articStaccatissimo", _r(0xE4A6, 0xE4A9)),
    ("fermata", _r(0xE4C0, 0xE4C9)),
    ("dynamicPiano", [0xE520]),
    ("dynamicMezzo", [0xE521]),
    ("dynamicForte", [0xE522]),
    ("dynamicRinforzando", [0xE523]),
    ("dynamicSforzando", [0xE524]),
    ("dynamicZ", [0xE525]),
    ("dynamicCombined", _r(0xE526, 0xE54F)),
    *[(f"tuplet{d}", [0xE880 + d]) for d in range(10)],
    ("ornamentTrill", [0xE566]),
    ("ornamentMordent", [0xE56C, 0xE56D]),
    ("ornamentTurn", [0xE567, 0xE568, 0xE569]),
    ("ottava", _r(0xE510, 0xE51C)),
    ("pedalPed", [0xE650]),
    ("pedalUp", [0xE655]),
    ("repeatDot", [0xE043, 0xE044]),
    ("segno", [0xE047]),
    ("coda", [0xE048]),
    ("tremolo", _r(0xE220, 0xE224)),
    ("brace", [0xE000]),
    ("arpeggio", [0xEAA9, 0xEAAA]),          # a piece of the wavy line
    ("accidentalParens", [0xE26C, 0xE26D]),
    ("other", []),
]
NAMES = [n for n, _ in SYMBOLS]
OTHER = NAMES.index("other")
CODE_CLASS = {c: k for k, (_, codes) in enumerate(SYMBOLS) for c in codes}
CLASS_CODE = [codes[0] if codes else 0 for _, codes in SYMBOLS]
N_SYMBOLS = len(SYMBOLS)

# Line-like marks, one mask (bit) each.
MASKS = ["staffLine", "ledgerLine", "stem", "barline", "beam", "slurTie"]
N_MASKS = len(MASKS)

SP = 12   # pixels per staff space the detector works at


def class_of(code: int) -> int:
    return CODE_CLASS.get(code, OTHER)
