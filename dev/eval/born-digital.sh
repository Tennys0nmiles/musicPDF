#!/bin/bash
# run.sh TAG: rescore all four kept sets with snapshot TAG, one after another
TAG=$1
cd ~/projects/transposer
for pair in os5:args-os.txt ms-b26:binx-args34.txt set3-b26:binx-args3.txt mut5:args-mut.txt; do
  k=${pair%%:*}; a=${pair#*:}
  [ -f ${WORK:-/internal/sheets-test/work}/reg/$TAG-$k.log ] && grep -q TOTAL ${WORK:-/internal/sheets-test/work}/reg/$TAG-$k.log && continue
  REPO=${WORK:-/internal/sheets-test/work}/snap/$TAG TEXT=1 FONTS=1 systemd-run --user --scope -q -p MemoryMax=2300M -p MemorySwapMax=0     .venv/bin/python /internal/sheets-test/kept/gen/rescore.py /internal/sheets-test/kept/bd-keep/$k ${WORK:-/internal/sheets-test/work}/reg/$TAG-$k $(cat /internal/sheets-test/kept/gen/$a) > ${WORK:-/internal/sheets-test/work}/reg/$TAG-$k.log 2>&1
done
