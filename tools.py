"""Where the programs musicPDF drives live (setup.sh / setup.ps1 put them in vendor/),
and how to call them, on Linux, macOS and Windows."""
import os, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"
WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"


def _exe(folder: Path, pattern: str) -> Path:
    """The program setup.ps1 unpacked (its exact name varies between releases)."""
    found = sorted(folder.glob(pattern), key=lambda p: len(p.name))
    return found[0] if found else folder / pattern.replace("*", "")


if WINDOWS:
    AUDIVERIS = _exe(VENDOR / "audiveris", "Audiveris*.exe")
elif MAC:
    AUDIVERIS = VENDOR / "audiveris/Audiveris.app/Contents/MacOS/Audiveris"
else:
    AUDIVERIS = VENDOR / "audiveris/opt/audiveris/bin/Audiveris"
TESSDATA = VENDOR / "tesseract"

# Child processes print UTF-8 (OCR text); Windows would otherwise decode it as cp1252.
TEXT = dict(text=True, encoding="utf-8", errors="replace")
# Don't flash a console window for each child process when run as a Windows app.
NO_WINDOW = dict(creationflags=subprocess.CREATE_NO_WINDOW) if WINDOWS else {}
