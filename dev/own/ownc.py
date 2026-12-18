"""ownc.py SET PIECE...: ownpage.py with the detector's pages cached (foundcache.py): after a first
run a whole pass over every set takes minutes, not most of an hour. Six at a time, for instance:
    xargs -P 6 -n 2 sh -c 'OUT=... python dev/own/ownc.py "$0" "$1"' < jobs.txt  (lines "SET PIECE")
then own_tally.py OUT. OWN_REPO: the code to read with (a snapshot), default this one."""
import os, runpy, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
REPO = os.environ.get('OWN_REPO', str(HERE.parents[1]))
sys.path.insert(0, REPO)
sys.path.insert(0, str(HERE))
import foundcache  # noqa: F401  (patches detector.page)
sys.argv = [REPO + '/dev/own/ownpage.py'] + sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
