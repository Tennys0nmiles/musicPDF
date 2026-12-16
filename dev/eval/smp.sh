#!/bin/bash
# smp.sh TAG: smp scans and photos rescored with the working tree, re-reader off / doubt / all
S=${WORK:-/internal/sheets-test/work}; E=/internal/sheets-test/external/smp/set
cd ~/projects/transposer
for v in scan photo; do for mode in 0 doubt all; do
  R=$HOME/projects/transposer/dev/eval/$1-$v-$mode; rm -rf $R
  MUSICPDF_REBAR=$mode REPO=$S/snap/$1 PYTHONPATH=/internal/sheets-test/kept/ort OMP_NUM_THREADS=2 FONTS=1 systemd-run --user --scope -q -p MemoryMax=2500M -p MemorySwapMax=0 nice .venv/bin/python $HOME/projects/transposer/dev/eval/layers.py 5 /internal/sheets-test/kept/ext-keep/fork-smp-$v $R $(cat $E/args-$v.txt) > $R.log 2>&1
  .venv/bin/python $HOME/projects/transposer/dev/eval/xbars.py $R $(cat $E/args-$v.txt) > $R-xbars.log 2>&1
  .venv/bin/python $HOME/projects/transposer/dev/eval/ser.py $R $(cat $E/args-$v.txt) > $R-ser.log 2>&1
  echo "$v $mode: $(tail -1 $R-xbars.log) $(tail -1 $R-ser.log)"
done; done
