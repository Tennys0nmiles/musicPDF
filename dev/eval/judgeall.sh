#!/bin/bash
# judgeall.sh OUT: judge.sh on every smp scan and photo page
S=${WORK:-/internal/sheets-test/work}; E=/internal/sheets-test/external/smp/set
for v in scan photo; do
  for arg in $(cat $E/args-$v.txt); do
    pdf=${arg%%=*}; truth=${arg#*=}; name=$(basename $pdf .pdf)
    echo "== $v $name"
    bash $HOME/projects/transposer/dev/eval/judge.sh /internal/sheets-test/kept/ext-keep/fork-smp-$v/$name $truth
  done
done > $1 2>&1
grep -h TALLY $1
