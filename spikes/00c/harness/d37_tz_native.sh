#!/usr/bin/env bash
# Time zones in the native shell (draft issue D6): three windows on SYNA 1h, side by side on the virtual desktop:
# main in America/New_York, a detached window in Asia/Tokyo, another in UTC, zones set through the CLI (the agents'
# path). A vertical line is drawn by the CLI at 2026-11-30 00:00 UTC; it must sit on the same bar in all three
# windows while each time axis reads its own zone (the line falls at 19:00 the day before in New York and at 09:00 in
# Tokyo). The pointer is then held on the main chart: the synced crosshair (same symbol) must sit on the same bar in
# the other two windows. Judged by the screenshots. Synthetic data only.
#   spikes/00c/harness/d37_tz_native.sh <build_dir> <display> <out_dir>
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

CLI chart set main --symbol SYNA --timeframe 1h --indicators '' --compare '' --timezone America/New_York > "$OUT/set-main.json"; sleep 4
HC detach SYNA 1h > "$OUT/detach-1.json"; sleep 6
HC detach SYNA 1h > "$OUT/detach-2.json"; sleep 6
XD move "chart 1 (" 1290 0 >> "$OUT/run.log" 2>&1; XD resize "chart 1 (" 1260 690 >> "$OUT/run.log" 2>&1
XD move "chart 2 (" 1290 730 >> "$OUT/run.log" 2>&1; XD resize "chart 2 (" 1260 690 >> "$OUT/run.log" 2>&1
sleep 3
CLI chart set chart-1 --timezone Asia/Tokyo > "$OUT/set-chart-1.json"
CLI chart set chart-2 --timezone UTC > "$OUT/set-chart-2.json"
T=$(date -u -d '2026-11-30 00:00' +%s)
P=$(CLI market bars SYNA 1h --count 200 --json | python3 -I -c 'import json,sys; b=json.load(sys.stdin)["bars"]; print(b[-1]["close"])')
for id in $(CLI drawing list SYNA | python3 -I -c 'import json,sys; print(" ".join(x["id"] for x in json.load(sys.stdin)["body"]["drawings"]))'); do
  CLI drawing delete "$id" > /dev/null; done
CLI drawing create SYNA vline "$T:$P" --color '#ff9800' --width 2 > "$OUT/vline.json"
sleep 5
HC windows > "$OUT/windows.json"
for id in main chart-1 chart-2; do CLI chart show "$id" | python3 -I -c '
import json, sys; b = json.load(sys.stdin)["body"]; print(b["chart_id"], b["symbol"], b["timeframe"], b["timezone"])'; done > "$OUT/zones.txt"
CLI drawing list SYNA > "$OUT/drawings.json"
shot 1-zones-vline
# hold the pointer on the main chart, a little left of its right edge: the other windows show the synced crosshair
V python3 -I "$H/vdesk/vpointer.py" "$(cat "$B/run/display")" 900 450 >> "$OUT/run.log" 2>&1; sleep 3
shot 2-crosshair
XD list > "$OUT/xwindows.txt" 2>&1
log "done; load $(cut -d' ' -f1-3 /proc/loadavg)"
