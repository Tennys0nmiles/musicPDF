"""Check saved scores (library.py, the app's Saved tab): a score saved under any name,
in any alphabet, comes back as saved; saving again keeps one folder; copies and deletes
touch only their own folder.

    .venv/bin/python tests/library.py          (Windows: .venv\\Scripts\\python.exe tests\\library.py)
"""
import os, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import library  # noqa: E402

failed = 0


def ok(what: str, good: bool, got=""):
    global failed
    print(("ok   " if good else "FAIL ") + what + (f"  ({got})" if not good and got != "" else ""))
    failed += not good


FILES = {"pdf": b"%PDF-1.4 test", "musicxml": b"<score-partwise/>", "score": b"<score-partwise>as read</score-partwise>",
         "originals": [{"w": 10, "h": 20, "img": "data:image/png;base64,", "bars": []}]}

with tempfile.TemporaryDirectory() as t:
    os.environ["MUSICPDF_LIBRARY"] = t
    ok("an empty library lists nothing", library.items() == [])

    a = library.save("Нет, только тот (F)", FILES, {"key": "F major / D minor", "flagged": [8]})
    folder = Path(a["folder"])
    ok("saved in a folder of its own name", folder.name == "Нет, только тот (F)", folder.name)
    ok("its PDF and MusicXML beside each other", (folder / "Нет, только тот (F).pdf").read_bytes() == FILES["pdf"]
       and (folder / "Нет, только тот (F).musicxml").read_bytes() == FILES["musicxml"])
    it, files = library.load(a["id"])
    ok("loaded as saved", files == FILES and it["key"] == "F major / D minor" and it["flagged"] == [8])

    b = library.save('a/b: "c"?*', FILES, {})
    ok("a name no system allows in a file name made safe", Path(b["folder"]).name == "a b c", Path(b["folder"]).name)
    ok("a reserved Windows name avoided", Path(library.save("CON", FILES, {})["folder"]).name == "_CON")

    again = library.save("Нет, только тот (F)", {**FILES, "pdf": b"%PDF-1.4 edited"}, {"key": "G"}, a["id"])
    ok("saving again writes over the same score", again["id"] == a["id"] and again["folder"] == a["folder"]
       and library.load(a["id"])[1]["pdf"] == b"%PDF-1.4 edited")
    renamed = library.save("Lonely heart", FILES, {}, a["id"])
    ok("a new name renames its folder and files", Path(renamed["folder"]).name == "Lonely heart"
       and not folder.exists() and sorted(p.name for p in Path(renamed["folder"]).iterdir() if p.is_file())
       == ["Lonely heart.musicxml", "Lonely heart.pdf"], sorted(os.listdir(renamed["folder"])))

    c = library.copy(a["id"])
    ok("a copy is a score of its own", c["id"] != a["id"] and c["name"] == "Lonely heart (copy)"
       and library.load(c["id"])[1] == FILES)
    other = library.save("Lonely heart", FILES, {})
    ok("the same name twice: a second folder", Path(other["folder"]).name == "Lonely heart (2)", Path(other["folder"]).name)

    n = len(library.items())
    ok("delete takes only that score", library.delete(c["id"]) and len(library.items()) == n - 1
       and library.load(a["id"]) is not None)
    ok("an unknown id is refused", library.load("../../etc") is None and not library.delete("nope"))

print("all good" if not failed else f"{failed} failed")
sys.exit(1 if failed else 0)
