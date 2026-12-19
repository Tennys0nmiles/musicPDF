"""Our own reader's repeats and endings (reader/repeats.py), on a made-up line of two bars:
repeat dots before the barline end a repeat, dots after it start one, and a bracket with a
hook over the second bar is its first ending. Its lyrics (reader/words.py): syllables run
together over two notes parted, a long one over a quick run not. Its other words and
dynamics (reader/texts.py)."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from reader import repeats  # noqa: E402

failed = False


def check(name: str, ok: bool):
    global failed
    print(("ok    " if ok else "FAIL  ") + name)
    failed |= not ok


class Stack:
    def __init__(self, left, right):
        self.left, self.right = left, right


class System:
    sheet, staves, interline = 1, [(100.0, 140.0)], 10.0
    stacks = [Stack(50, 300), Stack(300, 550)]


class Found:
    signs = [(100, 110, 110, 120, 0xE0A4, 1.0), (400, 110, 410, 120, 0xE0A4, 1.0),          # a head in each bar
             (290, 113, 294, 117, 0xE043, 1.0), (290, 123, 294, 127, 0xE043, 1.0),          # dots before the barline
             (306, 113, 310, 117, 0xE043, 1.0), (306, 123, 310, 127, 0xE043, 1.0)]          # and after it


class Book:
    systems, _found = [System()], {0: Found()}


page = np.full((400, 600), 255, np.uint8)
page[60:62, 310:540] = 0   # a bracket over the second bar,
page[60:80, 310:312] = 0   # its hook down at its start
got = repeats.find(Book(), [page], lambda c: c == 0xE0A4)
check("dots before a barline end a repeat", got.get((0, 0), {}).get("backward") is True)
check("dots after it start one", got.get((0, 1), {}).get("forward") is True)
check("a hooked bracket over a bar is a first ending", got.get((0, 1), {}).get("ending") == ("1", "start"))
page[60:80, 310:312] = 255
got = repeats.find(Book(), [page], lambda c: c == 0xE0A4)
check("a line with no hook is no ending", "ending" not in got.get((0, 1), {}))

from reader import words  # noqa: E402

letters = [("r", 466, 480), ("o", 482, 496), ("w", 497, 520), ("b", 526, 545), ("e", 548, 562), ("a", 565, 580), ("u", 582, 632)]
got = words._parted([("rowbeau", 466, 632, "single", letters)], [((480, 0, 500, 10), None), ((585, 0, 605, 10), None)], 20)
check("two syllables set close over two notes parted", [w[0] for w in got] == ["row", "beau"])
letters = [("S", 100, 118), ("e", 120, 138), ("h", 140, 158), ("n", 160, 180)]
got = words._parted([("Sehn", 100, 180, "single", letters)], [((110, 0, 120, 10), None), ((160, 0, 170, 10), None)], 20)
check("one syllable over a quick run kept whole", [w[0] for w in got] == ["Sehn"])
got = words._syllables([("Lie-", 0, 30, None), ("be", 40, 60, None), ("dich", 70, 100, None)])
check("a hyphen joins syllables", [(w[0], w[3]) for w in got] == [("Lie", "begin"), ("be", "end"), ("dich", "single")])

from types import SimpleNamespace  # noqa: E402
from reader import texts  # noqa: E402

# dynamics letters side by side are one dynamic; a lone "s" is no dynamic
found = SimpleNamespace(signs=[(100, 50, 112, 62, 0xE521, 0.9), (113, 50, 124, 62, 0xE522, 0.9),
                               (300, 50, 311, 62, 0xE520, 0.9), (500, 50, 510, 62, 0xE524, 0.9)])
check("m f side by side: mf; a p alone; a lone s none", [t for t, _ in texts._dynamics(found)] == ["mf", "p"])


def letters(word, x, y, h=20, italic=False):
    out = []
    for i, ch in enumerate(word):
        out.append((x + 12 * i, y, x + 12 * i + 10, y + h, ch, 0, i == 0, 0, italic))
    return out


cs = letters("Andante", 100, 100) + letters("Schubert", 900, 104) + letters("rit.", 300, 400, italic=True)
got = [(t, it) for t, _, _, it in texts._pdf_items(cs, 300)]
check("a PDF row parted where its words stand far apart", got == [("Andante", False), ("Schubert", False), ("rit.", True)])

sys.exit(1 if failed else 0)
