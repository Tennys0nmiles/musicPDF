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
    MUSESCORE = _exe(VENDOR / "musescore/bin", "MuseScore*.exe")
    TESSERACT = VENDOR / "tesseract/tesseract.exe"
elif MAC:
    AUDIVERIS = VENDOR / "audiveris/Audiveris.app/Contents/MacOS/Audiveris"
    MUSESCORE = next(iter(sorted(VENDOR.glob("musescore/*.app/Contents/MacOS/mscore"))),
                     VENDOR / "musescore/MuseScore.app/Contents/MacOS/mscore")
    TESSERACT = VENDOR / "tesseract/tesseract"
else:
    AUDIVERIS = VENDOR / "audiveris/opt/audiveris/bin/Audiveris"
    MUSESCORE = VENDOR / "musescore/AppRun"
    TESSERACT = VENDOR / "tesseract/tesseract"
TESSDATA = VENDOR / "tesseract"

# Child processes print UTF-8 (OCR text); Windows would otherwise decode it as cp1252.
TEXT = dict(text=True, encoding="utf-8", errors="replace")
# Don't flash a console window for each child process when run as a Windows app.
NO_WINDOW = dict(creationflags=subprocess.CREATE_NO_WINDOW) if WINDOWS else {}


def tesseract(image: Path, model: str = "tessdata_best", psm: int = 7, *config: str) -> str:
    """OCR one image with the bundled Tesseract; `config` are -c settings."""
    env = dict(os.environ, TESSDATA_PREFIX=str(TESSDATA / model), OMP_THREAD_LIMIT="1")
    if not WINDOWS and not MAC:  # (macOS finds them next to the program by itself)
        env["LD_LIBRARY_PATH"] = str(TESSERACT.parent)  # its own libtesseract/leptonica
    args = [str(TESSERACT), str(image), "-", "--psm", str(psm)]
    for c in config:
        args += ["-c", c]
    return subprocess.run(args, capture_output=True, env=env, **TEXT, **NO_WINDOW).stdout
