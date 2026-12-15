#!/bin/bash
# smoke.sh PYTHON DATA OUT: a few training steps on this computer's CPU, to test the code.
# In a scope of its own with a memory cap: if it runs over, only it dies (twice it took the
# terminal it ran in down with it).
cd "$(dirname "$0")" || exit 1
exec systemd-run --user --scope --quiet -p MemoryMax=3G -p MemorySwapMax=0 nice "$1" train.py "$2" "$3" --smoke
