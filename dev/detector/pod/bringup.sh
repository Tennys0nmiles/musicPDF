#!/bin/bash
# On the laptop, right after the pod is created (pod.env beside this file: POD_ID, POD_HOST, POD_PORT):
#   bringup.sh CREATED_EPOCH [HOURS_TO_DEADLINE=11.5]
# 1. the watchdog, first, and a test that the pod can remove a pod; 2. the laptop's watcher;
# 3. the code; 4. queue.sh, detached. Results arrive in /internal/sheets-test/detector-run.
set -e
P="$(cd "$(dirname "$0")" && pwd)"; cd "$P/../../.."
ENV=$P/pod.env; . $ENV
C=$1; DL=$(python3 -c "print(int($C + ${2:-11.5} * 3600))"); HARD=$((DL - 1200))
DEST=/internal/sheets-test/detector-run
SSH="ssh -i $HOME/.ssh/runpod_claude -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=20 -p $POD_PORT root@$POD_HOST"
for i in $(seq 1 30); do $SSH true 2>/dev/null && break; sleep 10; done
echo "== $(date -u +%T) watchdog: deadline $(date -u -d @$DL +%T), training ends by $(date -u -d @$HARD +%T)"
$SSH 'cat > /workspace/watchdog.sh' < $P/watchdog.sh
$SSH "pgrep -f '^sh /workspace/watchdog.sh' > /dev/null || (setsid nohup sh /workspace/watchdog.sh $POD_ID $DL $C >> /workspace/watchdog.log 2>&1 < /dev/null &)"
$SSH 'sleep 2; cat /workspace/watchdog.log; pgrep -af "^sh /workspace/watchdog.sh"; . /etc/rp_environment 2>/dev/null; runpodctl remove pod bogus000000000 2>&1 | tail -1'
echo "== $(date -u +%T) watcher"
mkdir -p $DEST
(setsid nohup systemd-inhibit --what=idle:sleep --who=detector --why="pod sync" $P/watch.sh $ENV $DL $DEST > $DEST.watcher.log 2>&1 < /dev/null &)
echo "== $(date -u +%T) code"
$SSH 'mkdir -p /workspace/code/dev'
rsync -az --exclude __pycache__ --exclude pod.env -e "${SSH% root@*}" pdftext.py root@$POD_HOST:/workspace/code/
rsync -az --exclude __pycache__ --exclude pod.env -e "${SSH% root@*}" dev/detector root@$POD_HOST:/workspace/code/dev/
echo "== $(date -u +%T) queue"
$SSH "cd /workspace && POD_ID=$POD_ID HARD=$HARD setsid nohup bash /workspace/code/dev/detector/pod/queue.sh > /workspace/queue.log 2>&1 < /dev/null & sleep 5; cat /workspace/run/status.txt"
echo "== $(date -u +%T) started"
