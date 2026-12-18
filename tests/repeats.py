"""Our own reader's repeats and endings (dev/own/repeats.py), on a made-up line of two bars:
repeat dots before the barline end a repeat, dots after it start one, and a bracket with a
hook over the second bar is its first ending."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "dev" / "own")]
import repeats  # noqa: E402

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

sys.exit(1 if failed else 0)
