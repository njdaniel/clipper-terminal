#!/usr/bin/env bash
# #12: detach/close churn with the AT-SPI bridge ON and an event-listening client, on a private vdesk.
#   a11y-churn.sh <build_dir> <display> <rounds> <outdir>
set -uo pipefail
REPO=/home/nick/code/github.com/njdaniel/clipper-terminal; H=$REPO/spikes/00c/harness; SP_DIR=$(dirname "$(realpath "$0")")
B=$(realpath "$1"); DISP=$2; N=$3; OUT=$4; mkdir -p "$OUT"
setsid "$H/vdesk/vdesk.sh" "$B" "$DISP" > "$OUT/vdesk.log" 2>&1 &
for _ in $(seq 100); do grep -q ready "$OUT/vdesk.log" 2>/dev/null && break; sleep 0.2; done
VPG=$(pgrep -f "vdesk.sh $B $DISP" | head -1 | xargs -r ps -o pgid= -p | tr -d ' ')
VR="$H/vdesk/vrun.sh $B"
$VR /usr/libexec/at-spi-bus-launcher --launch-immediately > "$OUT/atspi-bus.log" 2>&1 & ABP=$!
sleep 1
$VR /usr/libexec/at-spi2-registryd > "$OUT/atspi-reg.log" 2>&1 & ARP=$!
sleep 1
$VR env -u NO_AT_BRIDGE ${A11Y_EXTRA:-} CLIPPER_HARNESS=1 "$REPO/spikes/00c/dev-run.sh" "$B" > "$OUT/launch.log" 2>&1 &
for _ in $(seq 120); do $VR python3 -I "$H/hctl.py" windows > /dev/null 2>&1 && break; sleep 1; done
$VR env -u NO_AT_BRIDGE /usr/bin/python3 -I "$SP_DIR/atspi-listen.py" > "$OUT/listener.log" 2>&1 & LIS=$!
sleep 5
grep -h '"renderer"' "$B/sandbox/state/clipper/shell-events.jsonl" 2>/dev/null | tail -1 > "$OUT/renderer-event.txt"
SP=$(pgrep -f "^$B/shell/clipper-shell" | head -1); echo "shell $SP vdesk-pgid $VPG listener $LIS" > "$OUT/pids.txt"
grep -c atk-bridge /proc/$SP/maps >> "$OUT/pids.txt"
for i in $(seq "$N"); do
  R=$($VR python3 -I "$H/hctl.py" detach SYNC 15m 2>&1); L=$(echo "$R" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("label",""))' 2>/dev/null)
  sleep $(( 2 + RANDOM % 4 ))
  [ -n "$L" ] && $VR python3 -I "$H/hctl.py" close "$L" > /dev/null 2>&1
  sleep 1
  if ! kill -0 "$SP" 2>/dev/null; then echo "SHELL DIED at round $i $(date +%T)" | tee -a "$OUT/pids.txt"; break; fi
  if [ $((i % 25)) = 0 ]; then echo "round $i ok $(date +%T)" >> "$OUT/progress.txt"
    for w in $(pgrep -f WebKitWebProcess); do tr '\0' '\n' < /proc/$w/environ 2>/dev/null | grep -qx "XDG_RUNTIME_DIR=$B/run" || continue; echo "round $i web $w $(tr '\0' '\n' < /proc/$w/environ | grep -E '^(WEBKIT_DISABLE_DMABUF|LIBGL_ALWAYS)' | tr '\n' ' ') $(ls -l /proc/$w/fd 2>/dev/null | grep -oE '/dev/(dri/[a-zA-Z0-9]+|nvidia[a-z0-9-]*)' | sort | uniq -c | tr '\n' ' ') nvlibs=$(grep -c libnvidia /proc/$w/maps)" >> "$OUT/gpu-fds.txt"; done
  fi
done
echo "finished $i rounds" >> "$OUT/progress.txt"
cp "$B/sandbox/shell.log" "$OUT/" 2>/dev/null
kill "$LIS" "$SP" 2>/dev/null; kill "$ARP" "$ABP" 2>/dev/null; sleep 2; SVC=$(pgrep -f "^$B/dev-venv/bin/python" | head -1); [ -n "$SVC" ] && kill "$SVC" && for _ in $(seq 30); do kill -0 "$SVC" 2>/dev/null || break; sleep 0.5; done
[ -n "$VPG" ] && kill -- -"$VPG" 2>/dev/null
for p in $(pgrep -u "$(id -u)" at-spi); do tr '\0' '\n' < /proc/$p/environ 2>/dev/null | grep -qx "XDG_RUNTIME_DIR=$B/run" && kill $p; done
echo done
