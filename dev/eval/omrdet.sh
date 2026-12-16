#!/bin/bash
# omrdet.sh: Audiveris (fork + detector hook) on the smp scans and photos, detector given (det) or not (nodet); then rescored
S=${WORK:-/internal/sheets-test/work}; E=/internal/sheets-test/external/smp/set
cd ~/projects/transposer
for v in scan photo; do for m in nodet det det0; do
  O=$S/omrdet/$m-$v; D=$([ $m = nodet ] && echo 0 || echo 1); U=$([ $m = det0 ] && echo 0 || echo 0.3333)
  MUSICPDF_UNSEEN=$U DET=$D PYTHONPATH=/internal/sheets-test/kept/ort OMP_NUM_THREADS=2 systemd-run --user --scope -q -p MemoryMax=3500M -p MemorySwapMax=0 nice .venv/bin/python $HOME/projects/transposer/dev/eval/omrdet.py /internal/sheets-test/kept/ext-keep/fork-smp-$v $O $S/omrdet/audiveris/bin/Audiveris > $O.run.log 2>&1
  R=$S/omrdet/r-$m-$v; rm -rf $R
  MUSICPDF_REBAR=doubt REPO=$HOME/projects/transposer PYTHONPATH=/internal/sheets-test/kept/ort OMP_NUM_THREADS=2 FONTS=1 systemd-run --user --scope -q -p MemoryMax=2500M -p MemorySwapMax=0 nice .venv/bin/python $HOME/projects/transposer/dev/eval/layers.py 5 $O $R $(cat $E/args-$v.txt) > $R.log 2>&1
  .venv/bin/python $HOME/projects/transposer/dev/eval/xbars.py $R $(cat $E/args-$v.txt) > $R-xbars.log 2>&1
  echo "$v $m: $(tail -1 $R-xbars.log)"
done; done
