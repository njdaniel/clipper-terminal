#!/usr/bin/env bash
# #12 part 2: count SkiaGPUWorker teardown segfaults per window close, vdesk with the GPU (no software GL).
#   gpu-teardown.sh <build_dir> <display> <rounds> <outdir> <dmabuf: 1|unset>
set -uo pipefail
REPO=/home/nick/code/github.com/njdaniel/clipper-terminal; H=$REPO/spikes/00c/harness
B=$(realpath "$1"); DISP=$2; N=$3; OUT=$4; MODE=$5; mkdir -p "$OUT"
T0=$(date '+%Y-%m-%d %H:%M:%S')
setsid "$H/vdesk/vdesk.sh" "$B" "$DISP" > "$OUT/vdesk.log" 2>&1 &
for _ in $(seq 100); do grep -q ready "$OUT/vdesk.log" 2>/dev/null && break; sleep 0.2; done
VPG=$(pgrep -f "vdesk.sh $B $DISP" | head -1 | xargs -r ps -o pgid= -p | tr -d ' ')
VR="$H/vdesk/vrun.sh $B"
EX="WEBKIT_DISABLE_DMABUF_RENDERER=$MODE"   # explicit 0 or 1: the shell turns an unset value into 1 (c58a632)
$VR env -u LIBGL_ALWAYS_SOFTWARE $EX CLIPPER_HARNESS=1 "$REPO/spikes/00c/dev-run.sh" "$B" > "$OUT/launch.log" 2>&1 &
for _ in $(seq 120); do $VR python3 -I "$H/hctl.py" windows > /dev/null 2>&1 && break; sleep 1; done
sleep 3
SP=$(pgrep -f "^$B/shell/clipper-shell" | head -1)
grep -h '"renderer"' "$B/sandbox/state/clipper/shell-events.jsonl" 2>/dev/null | tail -1 > "$OUT/renderer-event.txt"
for i in $(seq "$N"); do
  R=$($VR python3 -I "$H/hctl.py" detach SYND 1h 2>&1); L=$(echo "$R" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("label",""))' 2>/dev/null)
  sleep 4
  for w in $(pgrep -f WebKitWebProcess); do tr '\0' '\n' < /proc/$w/environ 2>/dev/null | grep -qx "XDG_RUNTIME_DIR=$B/run" || continue; echo $w; ls /proc/$w/task 2>/dev/null; done >> "$OUT/own-ids.txt"
  if [ "$i" = 1 ] || [ $((i % 25)) = 0 ]; then for w in $(pgrep -f WebKitWebProcess); do tr '\0' '\n' < /proc/$w/environ 2>/dev/null | grep -qx "XDG_RUNTIME_DIR=$B/run" || continue; echo "round $i web $w: dmabuf_env=$(tr "\\0" "\\n" < /proc/$w/environ | grep ^WEBKIT_DISABLE_DMABUF) $(ls -l /proc/$w/fd 2>/dev/null | grep -oE '/dev/(dri/[a-zA-Z0-9]+|nvidia[a-z0-9-]*)' | sort | uniq -c | tr '\n' ' ') nvlibs=$(grep -c libnvidia /proc/$w/maps)" >> "$OUT/gpu-fds.txt"; done; fi
  [ -n "$L" ] && $VR python3 -I "$H/hctl.py" bench "$L" 3 > /dev/null 2>&1; sleep 1
  [ -n "$L" ] && $VR python3 -I "$H/hctl.py" close "$L" > /dev/null 2>&1; sleep 3
  kill -0 "$SP" 2>/dev/null || { echo "SHELL DIED round $i" >> "$OUT/result.txt"; break; }
done
# renderer actually used (first_chart reports carry glInfo)
grep -o '"renderer":"[^"]*"' "$B/sandbox/state/clipper/chart-reports.jsonl" | sort | uniq -c > "$OUT/renderers.txt"
kill "$SP" 2>/dev/null; sleep 3
SVC=$(pgrep -f "^$B/dev-venv/bin/python" | head -1); [ -n "$SVC" ] && kill "$SVC"; sleep 2
[ -n "$VPG" ] && kill -- -"$VPG" 2>/dev/null
sleep 2
journalctl -k --since "$T0" --no-pager | grep -E 'segfault|nvidia|NVRM' > "$OUT/kernel.txt"
sort -u "$OUT/own-ids.txt" -o "$OUT/own-ids.txt"
OWN=$(grep -oE '\[[0-9]+\]: segfault' "$OUT/kernel.txt" | grep -oE '[0-9]+' | grep -cxFf "$OUT/own-ids.txt")
echo "mode $MODE rounds $i segfaults_all $(grep -c segfault "$OUT/kernel.txt") own $OWN skia_all $(grep -c SkiaGPUWorker "$OUT/kernel.txt")" >> "$OUT/result.txt"
cat "$OUT/result.txt"
