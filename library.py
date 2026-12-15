"""Saved scores: the app's "Saved" tab. Each is a folder in the library (Documents/musicPDF
by default; MUSICPDF_LIBRARY sets another), holding the score as made, to print or open
anywhere:

    <name>/<name>.pdf           the score (in its new key, if transposed)
    <name>/<name>.musicxml      the same, to open in any notation app
    <name>/.musicpdf/           what reopening it for review and edits needs: item.json,
                                score.musicxml (as read and corrected, before transposing),
                                originals.json (the original's pages, as the review shows them)

Saved scores are found by the id in their item.json, never by a path a page sends.
"""
import json, os, re, secrets, shutil, time
from pathlib import Path


def root() -> Path:
    if os.environ.get("MUSICPDF_LIBRARY"):
        return Path(os.environ["MUSICPDF_LIBRARY"]).expanduser()
    docs = Path.home() / "Documents"
    return (docs if docs.is_dir() else Path.home()) / "musicPDF"


def _safe(name: str) -> str:
    """A folder and file name from a score's name, on any system."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).strip(" .")
    name = re.sub(r"\s+", " ", name)[:80].strip(" .")
    if name.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                      *(f"LPT{i}" for i in range(1, 10))}:
        name = "_" + name
    return name or "score"


def items() -> list[dict]:
    """Every saved score's item.json (with "folder"), newest change first."""
    out = []
    base = root()
    if not base.is_dir():
        return out
    for d in base.iterdir():
        f = d / ".musicpdf" / "item.json"
        if f.is_file():
            try:
                it = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            it["folder"] = str(d)
            out.append(it)
    return sorted(out, key=lambda it: it.get("modified", 0), reverse=True)


def find(item_id: str) -> dict | None:
    return next((it for it in items() if it.get("id") == item_id), None)


def _folder_for(name: str, keep: Path | None = None) -> Path:
    """A free folder for `name` (or `keep`, the item's own folder, when it fits the name)."""
    base = root()
    safe = _safe(name)
    want = base / safe
    if keep is not None and (keep == want or re.fullmatch(re.escape(safe) + r" \(\d+\)", keep.name)):
        return keep
    n = 2
    while want.exists():
        want = base / f"{safe} ({n})"
        n += 1
    return want


def save(name: str, files: dict, meta: dict, item_id: str | None = None) -> dict:
    """Write a score: `files` holds "pdf", "musicxml" (as made), "score" (MusicXML before
    transposing) and "originals" (the review's original pages, a list). `item_id`: the saved
    score to write over (its folder renamed if the name changed); None for a new one."""
    old = find(item_id) if item_id else None
    folder = _folder_for(name, Path(old["folder"]) if old else None)
    if old and Path(old["folder"]) != folder:
        Path(old["folder"]).rename(folder)
        for f in folder.glob("*.pdf"):
            f.unlink()
        for f in folder.glob("*.musicxml"):
            f.unlink()
    hidden = folder / ".musicpdf"
    hidden.mkdir(parents=True, exist_ok=True)
    stem = _safe(name)
    (folder / f"{stem}.pdf").write_bytes(files["pdf"])
    (folder / f"{stem}.musicxml").write_bytes(files["musicxml"])
    (hidden / "score.musicxml").write_bytes(files["score"])
    if files.get("originals") is not None:
        (hidden / "originals.json").write_text(json.dumps(files["originals"]), encoding="utf-8")
    now = time.time()
    item = {**meta, "id": old["id"] if old else secrets.token_urlsafe(9), "name": name, "file": stem,
            "created": old.get("created", now) if old else now, "modified": now}
    (hidden / "item.json").write_text(json.dumps(item, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**item, "folder": str(folder)}


def load(item_id: str) -> tuple[dict, dict] | None:
    """(item, files) of a saved score, files as save() takes them; None if it is gone."""
    it = find(item_id)
    if it is None:
        return None
    folder = Path(it["folder"])
    hidden = folder / ".musicpdf"
    orig = hidden / "originals.json"
    files = {"pdf": (folder / f"{it['file']}.pdf").read_bytes(),
             "musicxml": (folder / f"{it['file']}.musicxml").read_bytes(),
             "score": (hidden / "score.musicxml").read_bytes(),
             "originals": json.loads(orig.read_text(encoding="utf-8")) if orig.is_file() else None}
    return it, files


def copy(item_id: str) -> dict | None:
    got = load(item_id)
    if got is None:
        return None
    it, files = got
    meta = {k: v for k, v in it.items() if k not in ("id", "name", "file", "created", "modified", "folder")}
    return save(f"{it['name']} (copy)", files, meta)


def delete(item_id: str) -> bool:
    it = find(item_id)
    if it is None:
        return False
    folder = Path(it["folder"])
    if folder.parent != root():   # (only ever a folder of the library itself)
        return False
    shutil.rmtree(folder)
    return True
