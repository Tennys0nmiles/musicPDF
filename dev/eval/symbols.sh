#!/bin/bash
# symbols.sh KEEPROOT_SCAN KEEPROOT_PHOTO OUT: symbols.py over the real pages
cd ~/projects/transposer
for v in scan photo; do K=$1; [ $v = photo ] && K=$2
  for pair in $(cat /internal/sheets-test/external/smp/set/args-$v.txt); do
    name=$(basename ${pair%%=*} .pdf); truth=${pair#*=}
    [ -d $K/$name ] || continue
    MUSICPDF_REBAR=doubt PYTHONPATH=/internal/sheets-test/kept/ort OMP_NUM_THREADS=2 systemd-run --user --scope -q -p MemoryMax=3000M -p MemorySwapMax=0 nice .venv/bin/python dev/eval/symbols.py $K/$name $truth 2>/dev/null | grep "^BAR" | sed "s/^/$v $name /"
  done
done > $3
