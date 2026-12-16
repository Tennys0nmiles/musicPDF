#!/bin/bash
# dev.sh TAG MODES...: the development scans (OpenScore and Mutopia pages printed and scanned) rescored
S=${WORK:-/internal/sheets-test/work}; GEN=/internal/sheets-test/kept/gen
cd ~/projects/transposer
TAG=$1; shift
for mode in "$@"; do
  for k in os mu; do
    R=$HOME/projects/transposer/dev/eval/$TAG-dev$k-$mode; rm -rf $R; A=$S/devscan/args-$k-scan.txt
    MUSICPDF_REBAR=$mode REPO=$S/snap/$TAG PYTHONPATH=/internal/sheets-test/kept/ort OMP_NUM_THREADS=2 FONTS=1 systemd-run --user --scope -q -p MemoryMax=3G -p MemorySwapMax=0 nice .venv/bin/python $HOME/projects/transposer/dev/eval/layers.py 5 $S/devscan/keep/$k-scan $R $(cat $A) > $R.log 2>&1
    if [ $k = mu ]; then
      .venv/bin/python /internal/sheets-test/harness/midibars.py $R.log $R $(cat $GEN/mid-mut.txt) > $R-bars.log 2>&1
      echo "dev$k $mode: $(tail -1 $R-bars.log)"
    else
      .venv/bin/python $HOME/projects/transposer/dev/eval/xbars.py $R $(cat $A) > $R-xbars.log 2>&1
      .venv/bin/python $HOME/projects/transposer/dev/eval/ser.py $R $(cat $A) > $R-ser.log 2>&1
      echo "dev$k $mode: $(tail -1 $R-xbars.log) $(tail -1 $R-ser.log)"
    fi
  done
done
