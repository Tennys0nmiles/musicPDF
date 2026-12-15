#!/bin/sh
# On the pod, the first thing started: removes the pod (runpodctl remove pod, retried every 90 s) at the first of
#   (1) the hard deadline;
#   (2) 45 min after the last touch of /workspace/KEEPALIVE (the laptop's watch.sh touches it every 2 min);
#   (3) no job process for 20 min, counted only after a 40-min setup grace from the pod's creation.
#   sh watchdog.sh POD_ID DEADLINE_EPOCH CREATED_EPOCH [GRACE IDLE POLL]
# DRY=1 prints the removal instead (to test it).
POD=$1; END=$2; CREATED=${3:-$(date +%s)}
GRACE=${4:-2400}; IDLE=${5:-1200}; POLL=${6:-60}; KA_LIMIT=${KA_LIMIT:-2700}; KA=/workspace/KEEPALIVE
JOBS='^(bash /workspace/code/dev/detector/pod/setup\.sh|python3? /workspace/code/dev/detector/(make_data|train)\.py|curl |git clone|tar |apt-get|dpkg|(python3? -m )?pip|/workspace/musescore/.*mscore4portable)'
[ -f /etc/rp_environment ] && . /etc/rp_environment
touch $KA
last_job=$(date +%s)
echo "$(date -u +%FT%TZ) watchdog pid $$ for pod $POD: deadline $(date -u -d @$END +%FT%TZ), keepalive limit ${KA_LIMIT}s, idle limit ${IDLE}s after $(date -u -d @$((CREATED + GRACE)) +%FT%TZ)"
while :; do
  now=$(date +%s); ka=$(stat -c %Y $KA 2>/dev/null || echo 0)
  n=$(pgrep -f -c "$JOBS" 2>/dev/null); n=${n:-0}
  [ "$n" -gt 0 ] && last_job=$now
  why=""
  if [ $now -ge $END ]; then why="hard deadline"
  elif [ $((now - ka)) -ge $KA_LIMIT ]; then why="keepalive stale $((now - ka)) s"
  elif [ $now -ge $((CREATED + GRACE)) ] && [ $((now - last_job)) -ge $IDLE ]; then why="no job process for $((now - last_job)) s"
  fi
  if [ -n "$why" ]; then
    echo "$(date -u +%FT%TZ) removing pod $POD: $why"
    if [ "${DRY:-0}" = 1 ]; then echo "DRY: runpodctl remove pod $POD"; exit 0; fi
    runpodctl remove pod $POD
    sleep 90
  fi
  sleep $POLL
done
