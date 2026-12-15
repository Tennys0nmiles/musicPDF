#!/bin/bash
# On the laptop, detached, under an idle/sleep inhibitor (bringup.sh starts it):
#   watch.sh POD_ENV DEADLINE_EPOCH DEST
# Every 2 min: touch /workspace/KEEPALIVE on the pod, pull /workspace/run to DEST. Once DONE is pulled:
# pull once more, then touch SYNCED on the pod (which then removes itself). After the deadline: ask the
# pod to remove itself. Exits once the pod has been unreachable for 15 min.
. "$1"; DEADLINE=$2; DEST=$3; REMOTE=/workspace/run
RSH="ssh -i $HOME/.ssh/runpod_claude -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=20 -o ServerAliveInterval=30 -p $POD_PORT"
mkdir -p "$DEST"; last_ok=$(date +%s); synced=0
echo "$(date -u +%FT%TZ) watcher pid $$ for pod $POD_ID ($POD_HOST:$POD_PORT) -> $DEST, deadline $(date -u -d @$DEADLINE +%FT%TZ)"
while :; do
  now=$(date +%s)
  timeout 60 $RSH root@$POD_HOST "touch /workspace/KEEPALIVE" && ka=ok || ka=FAIL
  if timeout 600 rsync -az -e "$RSH" root@$POD_HOST:$REMOTE/ "$DEST"/; then
    last_ok=$now
    echo "$(date -u +%FT%TZ) pulled (keepalive $ka): $(tail -1 "$DEST"/status.txt 2>/dev/null | cut -c1-150)"
    if [ -f "$DEST"/DONE ] && [ $synced = 0 ]; then
      if timeout 600 rsync -az -e "$RSH" root@$POD_HOST:$REMOTE/ "$DEST"/ && timeout 60 $RSH root@$POD_HOST "touch $REMOTE/SYNCED"; then
        synced=1; touch "$DEST"/SYNCED_LOCAL; echo "$(date -u +%FT%TZ) DONE pulled twice; SYNCED touched on the pod"
      fi
    fi
  else
    echo "$(date -u +%FT%TZ) pull failed (keepalive $ka); unreachable for $(( (now - last_ok) / 60 )) min"
  fi
  if [ $now -ge $DEADLINE ]; then
    timeout 60 $RSH root@$POD_HOST ". /etc/rp_environment 2>/dev/null; runpodctl remove pod $POD_ID" && echo "$(date -u +%FT%TZ) deadline passed: removal requested"
  fi
  if [ $((now - last_ok)) -ge 900 ]; then echo "$(date -u +%FT%TZ) unreachable for 15 min: exiting"; exit 0; fi
  sleep 120
done
