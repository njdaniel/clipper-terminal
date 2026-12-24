#!/usr/bin/env bash
#   ht-run.sh <build_dir> <display> <cycles> <ht_out_prefix>
set -uo pipefail
REPO=/home/nick/code/github.com/njdaniel/clipper-terminal; H=$REPO/spikes/00c/harness
B=$(realpath "$1"); DISP=$2; N=$3; HO=$4; LOG=$HO.log
setsid "$H/vdesk/vdesk.sh" "$B" "$DISP" > "$LOG.vdesk" 2>&1 &
for _ in $(seq 100); do grep -q ready "$LOG.vdesk" 2>/dev/null && break; sleep 0.2; done
VPG=$(pgrep -f "vdesk.sh $B $DISP" | head -1 | xargs -r ps -o pgid= -p | tr -d ' ')
VR="$H/vdesk/vrun.sh $B"
HT_OUT=$HO CLIPPER_HARNESS=1 $VR "$REPO/spikes/00c/dev-run.sh" "$B" > "$LOG" 2>&1 &
for _ in $(seq 240); do $VR python3 -I "$H/hctl.py" windows > /dev/null 2>&1 && break; sleep 1; done
sleep 10; SPM=$(pgrep -f "^$B/shell/clipper-shell.bin" | head -1); cat /proc/$SPM/maps > "$HO.maps"
for i in $(seq "$N"); do
  R=$($VR python3 -I "$H/hctl.py" detach SYNB 5m 2>&1); L=$(echo "$R" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("label",""))' 2>/dev/null)
  sleep 6; [ -n "$L" ] && $VR python3 -I "$H/hctl.py" close "$L" > /dev/null 2>&1; sleep 3
done
sleep 10; SPM=$(pgrep -f "^$B/shell/clipper-shell.bin" | head -1); cat /proc/$SPM/maps > "$HO.maps"
SP=$(pgrep -f "^$B/shell/clipper-shell.bin" | head -1); kill "$SP"; for _ in $(seq 60); do kill -0 "$SP" 2>/dev/null || break; sleep 1; done
sleep 5
SVC=$(pgrep -f "^$B/dev-venv/bin/python" | head -1); [ -n "$SVC" ] && kill "$SVC"; sleep 3
[ -n "$VPG" ] && kill -- -"$VPG" 2>/dev/null
ls -la "$HO"* ; echo "done $i"
