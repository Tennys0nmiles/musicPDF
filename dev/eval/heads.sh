#!/bin/bash
# heads.sh: heads.py over the real scans and photos; totals per kind of page
cd ~/projects/transposer
for v in ${KINDS:-scan photo}; do
  for pair in $(cat /internal/sheets-test/external/smp/set/args-$v.txt); do
    name=$(basename ${pair%%=*} .pdf); truth=${pair#*=}
    OMP_NUM_THREADS=2 systemd-run --user --scope -q -p MemoryMax=3000M -p MemorySwapMax=0 nice .venv/bin/python dev/eval/heads.py /internal/sheets-test/kept/ext-keep/fork-smp-$v/$name $truth 2>/dev/null | grep -v Warn | sed "s/^/$v $name /"
  done
done > ${WORK:-/internal/sheets-test/work}/heads${TAG}.txt
for v in scan photo; do for l in ledger staff; do
  echo "$v $l: $(grep "^$v .*: [a-z]*$" ${WORK:-/internal/sheets-test/work}/heads${TAG}.txt | grep -v TOTAL | grep "ledger $([ $l = ledger ] && echo True || echo False):" | awk '{print $NF}' | sort | uniq -c | tr '\n' ' ')"
done; done
