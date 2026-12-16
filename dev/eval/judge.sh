#!/bin/bash
# judge.sh KEEPDIR TRUTH: per bar where the re-reader differs from the score, which matches the answer
S=${WORK:-/internal/sheets-test/work}
cd ~/projects/transposer
NODRIFT=$NODRIFT PYTHONPATH=/internal/sheets-test/kept/ort OMP_NUM_THREADS=2 systemd-run --user --scope -q -p MemoryMax=2000M -p MemorySwapMax=0 .venv/bin/python $HOME/projects/transposer/dev/eval/judge.py "$1" "$2" 2>&1 | grep -v Warn
