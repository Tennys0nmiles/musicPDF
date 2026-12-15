#!/bin/bash
# On the pod (Ubuntu 24.04 with PyTorch): system and Python packages, MuseScore, and the scores
# (OpenScore Lieder, CC0; PDMX, CC BY 4.0 of public-domain and CC0 scores). Everything goes in /workspace;
# a download that finished before (its log says ok) is not made again.
set -e
W=/workspace
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
for p in rsync git curl fontconfig fonts-urw-base35 libegl1 libgl1 libopengl0 libglx0 libx11-6 libxcb1 libbsd0 libexpat1 \
         libfreetype6 libfontconfig1 "libglib2.0-0t64 libglib2.0-0" "libasound2t64 libasound2" \
         "libpipewire-0.3-0t64 libpipewire-0.3-0" "libpng16-16t64 libpng16-16"; do
  ok=0; for q in $p; do apt-get install -y -qq --no-install-recommends $q > /dev/null 2>&1 && { ok=1; break; }; done
  [ $ok = 1 ] || echo "no package: $p"
done
python3 -m pip install -q --break-system-packages pypdfium2==5.15.2 pillow==13.0.0 scipy==1.18.1 onnx==1.23.2 2>&1 | grep -v -iE "notice|warning: running pip" || true
python3 -c "import torch, pypdfium2, PIL, scipy, onnx, numpy; print('torch', torch.__version__, 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0), 'numpy', numpy.__version__, 'onnx', onnx.__version__)"
cd $W
grep -qs "musescore ok" ms.log || ( curl -sSfL -o ms.AppImage https://github.com/musescore/MuseScore/releases/download/v4.7.5/MuseScore-Studio-4.7.5.260831071-x86_64.AppImage \
  && chmod +x ms.AppImage && mkdir -p musescore && cd musescore && ../ms.AppImage --appimage-extract > /dev/null && rm ../ms.AppImage \
  && echo "musescore ok" ) > ms.log 2>&1 &
grep -qs "lieder ok" lieder.log || ( rm -rf Lieder; git clone -q --depth 1 https://github.com/OpenScore/Lieder.git && echo "lieder ok: $(find Lieder/scores -name 'lc*.mscx' | wc -l) songs" ) > lieder.log 2>&1 &
fetch() {   # fetch URL OUT: in 8 parallel pieces (Zenodo gives each connection only about 1 MB/s)
  local n k=8 i
  n=$(curl -sIL "$1" | grep -i '^content-length' | tail -1 | tr -dc 0-9)
  [ -n "$n" ] && [ "$n" -gt 0 ] || return 1
  local piece=$(( (n + k - 1) / k ))
  for i in $(seq 0 $((k - 1))); do
    curl -sSfL --retry 5 -r $((i * piece))-$(( (i + 1) * piece - 1 )) -o "$2.$i" "$1" &
  done
  wait
  cat $(for i in $(seq 0 $((k - 1))); do echo "$2.$i"; done) > "$2" && rm -f "$2".?
  [ "$(stat -c %s "$2")" = "$n" ] || { echo "$2: $(stat -c %s "$2") of $n bytes"; return 1; }
}
Z=https://zenodo.org/records/15571083/files
grep -qs "pdmx ok" pdmx.log || ( rm -rf pdmx; mkdir -p pdmx && cd pdmx && fetch "$Z/PDMX.csv?download=1" PDMX.csv && fetch "$Z/mxl.tar.gz?download=1" mxl.tar.gz \
  && tar xzf mxl.tar.gz && rm mxl.tar.gz && echo "pdmx ok: $(find mxl -name '*.mxl' | wc -l) files" ) > pdmx.log 2>&1 &
wait
cat ms.log lieder.log pdmx.log
grep -q "musescore ok" ms.log && grep -q "lieder ok" lieder.log && grep -q "pdmx ok" pdmx.log
MS=$W/musescore/squashfs-root/bin/mscore4portable
ldd $MS | grep "not found" && exit 1
MU_QT_QPA_PLATFORM=offscreen QT_QPA_PLATFORM=offscreen $MS --version
echo SETUP_OK
