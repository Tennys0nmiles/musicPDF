#!/usr/bin/env bash
# Download the tools musicPDF drives (about 400 MB of downloads, 800 MB unpacked)
# into ./vendor and make a Python venv. Linux x86_64 (tested on Ubuntu 24.04) and
# macOS (Apple silicon or Intel; on a Mac, double-click setup.command instead).
# Safe to re-run: finished steps are skipped. Needs no admin rights.
set -euo pipefail
cd "$(dirname "$0")"

AUDIVERIS=https://github.com/Audiveris/audiveris/releases/download/5.11.0/Audiveris-5.11.0
MUSESCORE=https://github.com/musescore/MuseScore/releases/download/v4.7.5/MuseScore-Studio-4.7.5.260831071
MAVEN=https://repo1.maven.org/maven2/org/bytedeco
UV=https://github.com/astral-sh/uv/releases/download/0.13.13
TESSDATA_URL=https://github.com/tesseract-ocr/tessdata/raw/main/eng.traineddata
TESSDATA_BEST_URL=https://github.com/tesseract-ocr/tessdata_best/raw/main/eng.traineddata

OS=$(uname -s)
case "$OS" in
  Linux) [ "$(uname -m)" = x86_64 ] || { echo "Linux: only x86_64 is supported"; exit 1; } ;;
  Darwin) case "$(uname -m)" in arm64) ARCH=arm64 ;; *) ARCH=x86_64 ;; esac ;;
  *) echo "unsupported system: $OS (on Windows, run setup.bat)"; exit 1 ;;
esac

need="curl unzip"
[ "$OS" = Linux ] && need="$need python3 pdftoppm"
for cmd in $need; do
  command -v "$cmd" >/dev/null || { echo "missing '$cmd' (on Ubuntu: sudo apt install python3-venv curl poppler-utils unzip)"; exit 1; }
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
    # (The licenses are free-software ones: AGPL-3.0 for Audiveris, GPL-3.0 for MuseScore.)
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
  AUDIVERIS_CFG=vendor/audiveris/Audiveris.app/Contents/app/Audiveris.cfg
else
  AUDIVERIS_BIN=vendor/audiveris/opt/audiveris/bin/Audiveris
  AUDIVERIS_CFG=vendor/audiveris/opt/audiveris/lib/app/Audiveris.cfg
fi
if [ ! -x "$AUDIVERIS_BIN" ]; then
  echo "== Audiveris (music recognition)"
  if [ "$OS" = Darwin ]; then
    from_dmg "$AUDIVERIS-macosx-$ARCH.dmg" vendor/audiveris
    # No Dock icon each time it reads a page.
    edit 's/^\[JavaOptions\]$/[JavaOptions]\njava-options=-Dapple.awt.UIElement=true/' "$AUDIVERIS_CFG"
  else
    get "$AUDIVERIS-ubuntu24.04-x86_64.deb" vendor/download/audiveris.deb
    rm -rf vendor/audiveris && mkdir -p vendor/audiveris
    if command -v dpkg-deb >/dev/null; then
      dpkg-deb -x vendor/download/audiveris.deb vendor/audiveris
    else  # a .deb is an ar archive holding data.tar.*
      (cd vendor/download && ar x audiveris.deb) && tar -xf vendor/download/data.tar.* -C vendor/audiveris
    fi
  fi
  # Audiveris ships with an 8 GB Java heap; 2 GB is plenty for a song and leaves room on 16 GB machines.
  edit 's/^java-options=-Xmx.*/java-options=-Xmx2G/' "$AUDIVERIS_CFG"
fi

if [ "$OS" = Darwin ]; then
  if ! ls vendor/musescore/*.app/Contents/MacOS/mscore >/dev/null 2>&1; then
    echo "== MuseScore (transposing and engraving)"
    from_dmg "$MUSESCORE.dmg" vendor/musescore
  fi
elif [ ! -x vendor/musescore/AppRun ]; then
  echo "== MuseScore (transposing and engraving)"
  get "$MUSESCORE-x86_64.AppImage" vendor/download/musescore.AppImage
  chmod +x vendor/download/musescore.AppImage
  rm -rf vendor/musescore
  (cd vendor/download && ./musescore.AppImage --appimage-extract >/dev/null && mv squashfs-root ../musescore)
fi

if [ ! -x vendor/tesseract/tesseract ]; then
  echo "== Tesseract (chord-name OCR)"
  mkdir -p vendor/tesseract
  if [ "$OS" = Darwin ]; then
    # The JavaCPP builds Audiveris itself uses: the program and its two libraries.
    get "$MAVEN/tesseract/5.5.2-1.5.13/tesseract-5.5.2-1.5.13-macosx-$ARCH.jar" vendor/download/tesseract.jar
    get "$MAVEN/leptonica/1.87.0-1.5.13/leptonica-1.87.0-1.5.13-macosx-$ARCH.jar" vendor/download/leptonica.jar
    unzip -ojq vendor/download/tesseract.jar "org/bytedeco/tesseract/macosx-$ARCH/*" -d vendor/tesseract
    unzip -ojq vendor/download/leptonica.jar "org/bytedeco/leptonica/macosx-$ARCH/*.dylib" -d vendor/tesseract
    rm -f vendor/tesseract/libjni*.dylib
  else  # taken from Audiveris' bundled copy
    app=vendor/audiveris/opt/audiveris/lib/app
    unzip -ojq "$app"/tesseract-*-linux-x86_64.jar 'org/bytedeco/tesseract/linux-x86_64/*' -d vendor/tesseract
    unzip -ojq "$app"/leptonica-*-linux-x86_64.jar 'org/bytedeco/leptonica/linux-x86_64/*.so*' -d vendor/tesseract
    rm -f vendor/tesseract/libjni*.so
  fi
  chmod +x vendor/tesseract/tesseract
fi

for dir in tessdata tessdata_best; do
  url=$TESSDATA_URL; [ "$dir" = tessdata_best ] && url=$TESSDATA_BEST_URL
  if [ ! -s "vendor/tesseract/$dir/eng.traineddata" ]; then
    echo "== Tesseract English model ($dir)"
    mkdir -p "vendor/tesseract/$dir"
    get "$url" "vendor/tesseract/$dir/eng.traineddata"
  fi
done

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
else
  if [ ! -x .venv/bin/python ]; then
    echo "== Python venv"
    python3 -m venv .venv
  fi
  .venv/bin/pip install -q -r requirements.txt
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
  # MuseScore's own libraries are bundled; a few come from the system (present on desktops).
  missing=$(ldd vendor/musescore/bin/mscore4portable 2>/dev/null | awk '/not found/ {print $1}' | sort -u | tr '\n' ' ')
  if [ -n "$missing" ]; then
    echo "warning: MuseScore needs system libraries that are missing: $missing"
    echo "  on Ubuntu 24.04: sudo apt install libegl1 libopengl0 libgl1 libfontconfig1 libasound2t64 libglib2.0-0t64 libpipewire-0.3-0t64"
  fi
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
