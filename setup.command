#!/bin/bash
# musicPDF setup for macOS: double-click this file (it opens in Terminal).
cd "$(dirname "$0")" || exit 1
bash setup.sh
status=$?
[ $status -ne 0 ] && echo && echo "Setup failed: see the message above."
echo
read -n 1 -s -r -p "Press any key to close this window."
exit $status
