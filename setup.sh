#!/usr/bin/env bash
# Download the tools musicPDF drives (about 250 MB of downloads, 250 MB unpacked)
# into ./vendor and make a Python venv. Linux x86_64 (tested on Ubuntu 24.04) and
# macOS (Apple silicon or Intel; on a Mac, double-click setup.command instead).
# Safe to re-run: finished steps are skipped. Needs no admin rights.
set -euo pipefail
cd "$(dirname "$0")"

# Our music reader: musicPDF-omr, our own copy of Audiveris 5.11 (AGPL-3.0), built by that
# repository's release workflow. Changing OMR_RELEASE makes setup replace an older copy.
OMR_RELEASE=mp10
UV=https://github.com/astral-sh/uv/releases/download/0.13.13
TESSDATA_URL=https://github.com/tesseract-ocr/tessdata/raw/main/eng.traineddata

OS=$(uname -s)
case "$OS" in
  Linux) [ "$(uname -m)" = x86_64 ] || { echo "Linux: only x86_64 is supported"; exit 1; } ;;
  Darwin) case "$(uname -m)" in arm64) ARCH=arm64 ;; *) ARCH=x86_64 ;; esac ;;
  *) echo "unsupported system: $OS (on Windows, run setup.bat)"; exit 1 ;;
esac
# (mp8's Mac installers are not built yet: GitHub had no Mac runner for it. Macs keep mp7,
# which lacks only mp8's fix for a photo whose brace the reader cannot place.)
[ "$OS" = Darwin ] && [ "$ARCH" = x86_64 ] && OMR_RELEASE=mp7   # (no Intel Mac build of mp9 or mp10: GitHub had no runner)
AUDIVERIS=https://github.com/Tennys0nmiles/musicPDF-omr/releases/download/$OMR_RELEASE/Audiveris-5.11.0

need="curl unzip"
[ "$OS" = Linux ] && need="$need python3"
for cmd in $need; do
  command -v "$cmd" >/dev/null || { echo "missing '$cmd' (on Ubuntu: sudo apt install python3-venv curl unzip)"; exit 1; }
done

mkdir -p vendor/download
get() { curl -fL --progress-bar -o "$2" "$1"; }

# Copy the .app out of a disk image (mounted privately, without showing it in Finder).
from_dmg() {  # url, destination folder
  local dmg=vendor/download/image.dmg mnt
  get "$1" "$dmg"
  mnt=$(mktemp -d)
  if ! hdiutil attach -nobrowse -readonly -noautoopen -mountpoint "$mnt" "$dmg" </dev/null >/dev/null; then
    # An image that shows a license on opening can't be opened unattended; open a plain copy.
    # (Its license is a free-software one, AGPL-3.0.)
    echo "   (opening a plain copy of the disk image)"
    hdiutil convert -quiet "$dmg" -format UDTO -o vendor/download/plain
    hdiutil attach -nobrowse -readonly -noautoopen -mountpoint "$mnt" vendor/download/plain.cdr </dev/null >/dev/null
    rm -f vendor/download/plain.cdr
  fi
  rm -rf "$2" && mkdir -p "$2"
  ditto "$mnt"/*.app "$2/$(basename "$mnt"/*.app)"
  hdiutil detach -quiet "$mnt" || hdiutil detach -quiet -force "$mnt"
  rm -f "$dmg"
}

# Change a line in place (BSD and GNU sed disagree on -i).
edit() { perl -pi -e "$1" "$2"; }

if [ "$OS" = Darwin ]; then
  AUDIVERIS_BIN=vendor/audiveris/Audiveris.app/Contents/MacOS/Audiveris
else
  AUDIVERIS_BIN=vendor/audiveris/opt/audiveris/bin/Audiveris
fi
if [ ! -x "$AUDIVERIS_BIN" ] || [ "$(cat vendor/audiveris/RELEASE 2>/dev/null)" != "$OMR_RELEASE" ]; then
  echo "== Music reader (musicPDF-omr $OMR_RELEASE)"
  if [ "$OS" = Darwin ]; then
    from_dmg "$AUDIVERIS-macosx-$ARCH.dmg" vendor/audiveris
  else
    get "$AUDIVERIS-ubuntu24.04-x86_64.deb" vendor/download/audiveris.deb
    rm -rf vendor/audiveris && mkdir -p vendor/audiveris
    if command -v dpkg-deb >/dev/null; then
      dpkg-deb -x vendor/download/audiveris.deb vendor/audiveris
    else  # a .deb is an ar archive holding data.tar.*
      (cd vendor/download && ar x audiveris.deb) && tar -xf vendor/download/data.tar.* -C vendor/audiveris
    fi
  fi
  # (Our build has a 2 GB Java heap and no Dock icon built in.)
  echo "$OMR_RELEASE" > vendor/audiveris/RELEASE
fi

# The music reader reads titles and lyrics with Tesseract's English model (our own text
# reader, ocr.py, does the rest).
if [ ! -s vendor/tesseract/tessdata/eng.traineddata ]; then
  echo "== English text model (for the music reader)"
  mkdir -p vendor/tesseract/tessdata
  get "$TESSDATA_URL" vendor/tesseract/tessdata/eng.traineddata
fi

if [ "$OS" = Darwin ]; then
  # Python: uv fetches its own copy into vendor/python (a Mac's python3 may be missing or a stub).
  if [ ! -x vendor/uv/uv ]; then
    echo "== Python"
    mkdir -p vendor/uv
    get "$UV/uv-$( [ "$ARCH" = arm64 ] && echo aarch64 || echo x86_64 )-apple-darwin.tar.gz" vendor/download/uv.tar.gz
    tar -xzf vendor/download/uv.tar.gz -C vendor/uv --strip-components 1
  fi
  export UV_PYTHON_INSTALL_DIR="$PWD/vendor/python" UV_CACHE_DIR="$PWD/vendor/download/uv-cache"
  [ -x .venv/bin/python ] || vendor/uv/uv venv --quiet --managed-python --python 3.12 .venv
  vendor/uv/uv pip install --quiet --python .venv/bin/python -r requirements.txt
  # The symbol detector's runtime: optional, the app reads scans without it
  vendor/uv/uv pip install --quiet --python .venv/bin/python onnxruntime || echo "(no onnxruntime for this computer: scans and photos are read without the symbol detector)"
else
  if [ ! -x .venv/bin/python ]; then
    echo "== Python venv"
    python3 -m venv .venv
  fi
  .venv/bin/pip install -q -r requirements.txt
  .venv/bin/pip install -q onnxruntime || echo "(no onnxruntime for this computer: scans and photos are read without the symbol detector)"
fi

if [ "$OS" = Darwin ]; then
  # App: musicPDF in ~/Applications (Launchpad, Spotlight). It opens the page in the browser
  # and quits once the page is closed, so it has no Dock icon or window of its own.
  app="$HOME/Applications/musicPDF.app"
  rm -rf "$app" && mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
  cp icon.icns "$app/Contents/Resources/musicPDF.icns"
  cat > "$app/Contents/MacOS/musicPDF" <<EOF
#!/bin/sh
exec "$PWD/.venv/bin/python" "$PWD/musicpdf.py" --app
EOF
  chmod +x "$app/Contents/MacOS/musicPDF"
  cat > "$app/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>musicPDF</string>
  <key>CFBundleDisplayName</key><string>musicPDF</string>
  <key>CFBundleIdentifier</key><string>io.github.musicpdf</string>
  <key>CFBundleExecutable</key><string>musicPDF</string>
  <key>CFBundleIconFile</key><string>musicPDF</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSUIElement</key><true/>
</dict></plist>
EOF
else
  # App launcher: "musicPDF" in the applications menu (opens the page in the browser).
  apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$apps"
  cat > "$apps/musicpdf.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=musicPDF
Comment=Transpose sheet-music PDFs and make practice tracks
Exec="$PWD/.venv/bin/python" "$PWD/musicpdf.py" --app
Icon=$PWD/icon.png
Terminal=false
Categories=AudioVideo;Audio;Music;
EOF
fi

rm -rf vendor/download
[ -e /usr/share/dict/words ] || echo "note: no /usr/share/dict/words; lyric spell-check will be skipped (sudo apt install wamerican)"
if [ "$OS" = Darwin ]; then
  echo "Done. Open musicPDF from Launchpad or Spotlight (it is in your Applications folder)."
else
  echo "Done. Open \"musicPDF\" from your applications menu, or: ./musicpdf.py your-score.pdf --key Am --track both"
fi
