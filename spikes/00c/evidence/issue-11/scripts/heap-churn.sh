#!/usr/bin/env bash
# #11 reproduction: detach/close churn on a private vdesk, sampling the shell's attached SysV shm each cycle.
#   shm-churn.sh <build_dir> <display> <cycles> <outdir> [extra env assignments...]
set -uo pipefail
REPO=/home/nick/code/github.com/njdaniel/clipper-terminal
B=$(realpath "$1"); DISP=$2; N=$3; OUT=$4; shift 4
mkdir -p "$OUT"
H=$REPO/spikes/00c/harness
setsid "$H/vdesk/vdesk.sh" "$B" "$DISP" > "$OUT/vdesk.log" 2>&1 &
for _ in $(seq 100); do grep -q ready "$OUT/vdesk.log" 2>/dev/null && break; sleep 0.2; done
grep -q ready "$OUT/vdesk.log" || { echo "vdesk failed"; cat "$OUT/vdesk.log"; exit 1; }
VP=$(pgrep -f "vdesk.sh $B $DISP" | head -1 | xargs -r ps -o pgid= -p | tr -d ' ')
VR="$H/vdesk/vrun.sh $B"
env "$@" CLIPPER_HARNESS=1 $VR "$REPO/spikes/00c/dev-run.sh" "$B" > "$OUT/launch.log" 2>&1 & LP=$!
SOCK=$B/run/clipper/harness.sock
for _ in $(seq 300); do [ -S "$SOCK" ] && break; sleep 0.2; done
[ -S "$SOCK" ] || { echo "no harness socket"; }
for _ in $(seq 120); do $VR python3 -I "$H/hctl.py" windows > /dev/null 2>&1 && break; sleep 1; done
sleep 5
SP=$(pgrep -P $LP -x clipper-shell || pgrep -f "^$B/shell/clipper-shell" | head -1)
echo "shell pid $SP" | tee "$OUT/pids.txt"
sample(){ # cycle sysv_kib nsegs pss_kib
  local k n p
  k=$(awk '/SYSV/{f=1;next} /^[0-9a-f]+-/{f=0} f&&/^Rss:/{s+=$2} END{print s+0}' /proc/$SP/smaps 2>/dev/null)
  n=$(grep -c SYSV /proc/$SP/maps 2>/dev/null)
  p=$(awk '/^Pss:/{print $2}' /proc/$SP/smaps_rollup 2>/dev/null)
  local hp an
  hp=$(awk '/\[heap\]/{f=1;next} /^[0-9a-f]+-/{f=0} f&&/^Rss:/{s+=$2} END{print s+0}' /proc/$SP/smaps 2>/dev/null)
  an=$(awk '/^Anonymous:/{print $2}' /proc/$SP/smaps_rollup 2>/dev/null)
  echo "$1 $(date +%s) $k $n $p $hp $an" >> "$OUT/samples.txt"
}
echo "cycle t sysv_rss_kib sysv_maps pss_kib heap_rss_kib anon_kib" > "$OUT/samples.txt"
sample 0
for i in $(seq "$N"); do
  R=$($VR python3 -I "$H/hctl.py" detach SYNB 5m 2>&1); echo "$i detach $R" >> "$OUT/hctl.log"
  L=$(echo "$R" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("label",""))' 2>/dev/null)
  sleep 5
  if [ -n "${RESIZE:-}" ] && [ -n "$L" ]; then
    W=$(( 800 + RANDOM % 1760 )); Hh=$(( 600 + RANDOM % 800 ))
    T=$($VR "${XLIB_PYTHON:-python3}" -I "$H/vdesk/xdrive.py" list 2>/dev/null | grep -i "${L#chart-}" | head -1)
    $VR "${XLIB_PYTHON:-python3}" -I "$H/vdesk/xdrive.py" list > "$OUT/xlist-$i.txt" 2>&1
    echo "$i size ${W}x${Hh}" >> "$OUT/hctl.log"
    $VR "${XLIB_PYTHON:-python3}" -I "$H/vdesk/xdrive.py" resize "chart ${L#chart-} " $W $Hh >> "$OUT/hctl.log" 2>&1
    sleep 2
    $VR python3 -I "$H/hctl.py" bench "$L" 4 >> "$OUT/hctl.log" 2>&1
  fi
  [ -n "$L" ] && $VR python3 -I "$H/hctl.py" close "$L" >> "$OUT/hctl.log" 2>&1
  sleep 3
  sample "$i"
  kill -0 "$SP" 2>/dev/null || { echo "shell died at cycle $i" | tee -a "$OUT/pids.txt"; break; }
done
ipcs -m -p > "$OUT/ipcs-end.txt" 2>&1
grep SYSV /proc/$SP/maps > "$OUT/sysv-maps-end.txt" 2>/dev/null
[ "${KEEP:-}" = 1 ] && { echo "kept running; vdesk pgid $VP"; exit 0; }
kill "$SP" 2>/dev/null; sleep 2
SVC=$(pgrep -f "^$B/dev-venv/bin/python" | head -1); [ -n "$SVC" ] && kill "$SVC" && for _ in $(seq 30); do kill -0 "$SVC" 2>/dev/null || break; sleep 0.5; done
kill -- -$VP 2>/dev/null
echo done
