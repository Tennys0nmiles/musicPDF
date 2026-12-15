#!/bin/bash
# The pod's whole job, unattended: setup, a short test, the data, the training, hand-over, self-removal.
#   POD_ID=... HARD=<epoch training must end by> [TRAIN_H=9 DATA_MIN=60] bash queue.sh
# Writes /workspace/run (the laptop's watch.sh pulls it): status.txt, the logs, last.pt (resumable),
# detector.onnx, DONE. Once the laptop answers with SYNCED (or after 20 min), the pod removes itself.
W=/workspace; R=$W/run; C=$W/code/dev/detector
TRAIN_H=${TRAIN_H:-9}; DATA_MIN=${DATA_MIN:-60}
mkdir -p $R
say() { echo "$(date -u +%FT%TZ) $*" | tee -a $R/status.txt; }
fail() { say "FAILED: $*"; touch $R/FAILED; exit 1; }
# the CPUs this container may use (nproc counts the whole host)
NW=$(awk '{ if ($1 == "max") print 8; else print int($1 / $2) }' /sys/fs/cgroup/cpu.max 2>/dev/null || nproc)
[ "$NW" -ge 2 ] 2>/dev/null || NW=8
MS=$W/musescore/squashfs-root/bin/mscore4portable
say "setup ($NW cpus)"
bash $C/pod/setup.sh > $R/setup.log 2>&1 || fail "setup: $(tail -3 $R/setup.log | tr '\n' ' ')"
say "setup done: $(grep -E '^torch|ok' $R/setup.log | tr '\n' ' ')"
say "test: 40 prints, then 2 minutes of training on the GPU"
python3 $C/make_data.py $W/t/data --mscore $MS --lieder $W/Lieder --pdmx $W/pdmx --limit 40 --workers $NW > $R/test_data.log 2>&1 \
  || fail "test data: $(tail -2 $R/test_data.log | tr '\n' ' ')"
python3 $C/train.py $W/t/data $W/t/out --hours 0.03 --workers 4 > $R/test_train.log 2>&1 && [ -f $W/t/out/DONE ] \
  || fail "test training: $(tail -3 $R/test_train.log | tr '\n' ' ')"
say "test ok: $(tail -1 $R/test_data.log); $(grep ' step ' $R/test_train.log | tail -1)"
say "data (at most $DATA_MIN min)"
python3 $C/make_data.py $W/data --mscore $MS --lieder $W/Lieder --pdmx $W/pdmx --minutes $DATA_MIN --workers $NW > $R/data.log 2>&1 \
  || fail "data: $(tail -2 $R/data.log | tr '\n' ' ')"
say "data done: $(tail -1 $R/data.log); $(du -sh $W/data | cut -f1)"
H=$(python3 -c "print(round(min($TRAIN_H, ($HARD - $(date +%s) - 1800) / 3600), 2))")
say "training for $H h"
for try in 1 2 3; do
  python3 $C/train.py $W/data $R --hours $H --workers $NW >> $R/train.out 2>&1 && [ -f $R/DONE ] && break
  say "training stopped (try $try): $(tail -2 $R/train.out | tr '\n' ' ')"
  sleep 30
done
[ -f $R/DONE ] || fail "training"
say "trained: $(grep 'final val' $R/log.txt | tr '\n' ' ')"
for i in $(seq 1 40); do [ -f $R/SYNCED ] && break; sleep 30; done
say "removing the pod (synced: $([ -f $R/SYNCED ] && echo yes || echo no))"
. /etc/rp_environment 2>/dev/null
runpodctl remove pod $POD_ID
