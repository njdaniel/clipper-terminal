#!/usr/bin/env bash
# F2 tick replay in the native shell: main window SYNM 1m with EMA 20 and CVD, zoomed in. The Replay button is
# clicked, then a bar about two thirds across the chart (XTest clicks, virtual desktop only); the replay toolbar
# must appear and the chart end at that bar. Step bar is clicked five times (five bars close), then Play at 1x for a few seconds
# (the forming bar, clock and CVD move on), then Play again pauses. Then Exit gives the whole chart back. Judged by the screenshots and the page's replay state
# in the shell's chart reports. Synthetic data only.
#   REPLAY_XY="<replay button x> <y>" STEP_XY=... PLAY_XY=... EXIT_XY=... d37_replay_native.sh <build> <display> <out>
#   (coordinates inside the main window; run once without them to get 0-start.png and read them off)
set -uo pipefail
H=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$H/../../.." && pwd)
B=$(realpath "$1"); DISP=$2; OUT=$(realpath -m "$3"); mkdir -p "$OUT"
export CLIPPER_DEV_BUILD=$B
log() { echo "$(date +%T) $*" | tee -a "$OUT/run.log"; }
[ -e "$B/run" ] && { echo "$B/run exists: another desktop on this build dir?"; exit 2; }
rm -rf "$B/sandbox"
setsid "$H/vdesk/vdesk.sh" "$B" "$DISP" > "$OUT/vdesk.log" 2>&1 &
for _ in $(seq 300); do grep -q ready "$OUT/vdesk.log" 2>/dev/null && break; sleep 0.2; done
grep -q ready "$OUT/vdesk.log" || { log "vdesk not ready"; cat "$OUT/vdesk.log"; exit 1; }
VPG=$(pgrep -f "vdesk.sh $B $DISP" | head -1 | xargs -r ps -o pgid= -p | tr -d ' ')
V() { "$H/vdesk/vrun.sh" "$B" "$@"; }
CLI() { V "$REPO/spikes/00c/dev-clipper" "$@"; }
HC() { V python3 -I "$H/hctl.py" "$@"; }
# xdrive.py needs python-xlib; XLIB_DIR is a directory holding the Xlib package if the system python lacks it
XLIB_DIR=${XLIB_DIR:-$HOME/vms/clipper-0b/build-0c-unparent/xlib/root/usr/lib/python3/dist-packages}
XD() { V python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); sys.argv = sys.argv[2:]
exec(compile(open(sys.argv[0]).read(), sys.argv[0], "exec"))' "$XLIB_DIR" "$H/vdesk/xdrive.py" "$@"; }
REP="$B/sandbox/state/clipper/chart-reports.jsonl"
cleanup() {
  SP=$(pgrep -f "^$B/shell/clipper-shell" | head -1); [ -n "$SP" ] && kill "$SP"; sleep 3
  SVC=$(cat "$B/sandbox/service.pid" 2>/dev/null); [ -n "$SVC" ] && kill "$SVC"
  for _ in $(seq 60); do [ -n "$SVC" ] && kill -0 "$SVC" 2>/dev/null || break; sleep 1; done
  [ -n "$VPG" ] && kill -- -"$VPG" 2>/dev/null; sleep 1
  cp "$B/sandbox/shell.log" "$OUT/shell.log" 2>/dev/null
  mountpoint -q "$B/run/gvfs" 2>/dev/null && fusermount -u "$B/run/gvfs"; rm -rf "$B/run"
}
trap cleanup EXIT
V env CLIPPER_HARNESS=1 "$REPO/spikes/00c/dev-run.sh" "$B" > "$OUT/dev-run.log" 2>&1 &
for _ in $(seq 120); do grep -q '"first_chart"' "$REP" 2>/dev/null && break; sleep 0.5; done
grep -q '"first_chart"' "$REP" 2>/dev/null || { log "no first chart"; exit 1; }
log "shell up; load $(cut -d' ' -f1-3 /proc/loadavg)"
shot() { V import -window root "$OUT/$1.png" 2>/dev/null; log "screenshot $1"; }
syncstate() { for id in main chart-1 chart-2; do CLI chart show "$id" | python3 -I -c '
import json, sys; b = json.load(sys.stdin)["body"]; print(b["chart_id"], b["symbol"], b["timeframe"], json.dumps(b["sync"]))'; done; }

CLI chart set main --symbol SYNM --timeframe 1m --indicators 'ema:20,cvd' --compare '' --timezone UTC > "$OUT/set-main.json"; sleep 6
W="Clipper (0C"
XD move "$W" 0 0 >> "$OUT/run.log" 2>&1; XD resize "$W" 1600 900 >> "$OUT/run.log" 2>&1; sleep 3
shot 0-start
if [ -n "${REPLAY_XY:-}" ]; then
  XD click "$W" $REPLAY_XY >> "$OUT/run.log" 2>&1; sleep 2
  shot 1-picking
  XD click "$W" 1000 450 >> "$OUT/run.log" 2>&1; sleep 4
  shot 2-started
  if [ -n "${PLAY_XY:-}" ]; then
  if [ -n "${STEP_XY:-}" ]; then for _ in 1 2 3 4 5; do XD click "$W" $STEP_XY >> "$OUT/run.log" 2>&1; sleep 1.5; done; shot 2b-stepped5; fi
  XD click "$W" $PLAY_XY >> "$OUT/run.log" 2>&1; sleep 8
  shot 3-playing
  XD click "$W" $PLAY_XY >> "$OUT/run.log" 2>&1; sleep 2
  shot 4-paused
  XD click "$W" $EXIT_XY >> "$OUT/run.log" 2>&1; sleep 4
  shot 5-exited
  fi
fi
grep -h '"replay' "$REP" | tail -20 > "$OUT/replay-reports.jsonl" 2>/dev/null
log "done; load $(cut -d' ' -f1-3 /proc/loadavg)"
