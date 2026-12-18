#!/bin/bash
# flags.sh TAG: how well the red flags work, on every set's kept readings (flags.py), two at a time.
# TAG names a copy of the code made by snap.sh ($WORK/snap/TAG). Results: $WORK/flags/TAG/, table.txt the tables.
# The sets: /internal/sheets-test/kept/sets/NAME (keep/ the readings, args.txt, and PDFs and answers kept nowhere else).
W=${WORK:-/internal/sheets-test/work}; R=$W/flags/$1; K=/internal/sheets-test/kept; D=$K/sets
HERE=$(cd "$(dirname "$0")" && pwd); cd "$HERE/../.."; mkdir -p $R
one() { # one SET
  REPO=$W/snap/$T PYTHONPATH=$K/ort OMP_NUM_THREADS=2 FONTS=1 TEXT=1 MUSICPDF_REBAR=${MUSICPDF_REBAR:-all} systemd-run --user --scope -q -p MemoryMax=2500M -p MemorySwapMax=0 \
    nice .venv/bin/python $HERE/flags.py run $D/$1/keep $R/$1 $(cat $D/$1/args.txt) > $R/$1.log 2>&1
  echo "$1: $(grep -c ': flagged' $R/$1.log) read, $(grep -c ERROR $R/$1.log) failed"
}
T=$1
one scan & one photo; wait
one old & one devos; wait
one devmu & one os5; wait
one ms & one set3; wait
one mut5 & one gp1; wait
one gp2 & one song; wait
one shen
for h in "" --html; do
  .venv/bin/python $HERE/flags.py show $h "Real scans=$R/scan" "Real phone photos=$R/photo" "iPhone photos=$R/gp1,$R/gp2" "Old prints=$R/old" \
    "Simulated scans, OpenScore=$R/devos" "Simulated scans, Mutopia=$R/devmu=midi:$D/mid-mut.txt" "Born-digital, OpenScore=$R/os5" \
    "Born-digital, MuseScore set=$R/ms" "Born-digital, set 3=$R/set3" "Born-digital, Mutopia=$R/mut5=midi:$D/mid-mut.txt" > $R/table$h.txt
done
cat $R/table.txt
