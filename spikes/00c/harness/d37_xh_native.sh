#!/usr/bin/env bash
# Crosshair sync between native windows (draft issue E1): main window on SYNM 1m, a detached window on SYNM 15m and
# one on SYND 1m; the pointer (XTest, virtual desktop only) hovers the main chart, then leaves it. Screenshots show
# whether the 15m window draws the crosshair at the same time and the SYND window does not.
#   spikes/00c/harness/d37_xh_native.sh <build_dir> <display> <out_dir>
set -uo pipefail
H=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$H/../../.." && pwd)
B=$(realpath "$1"); DISP=$2; OUT=$(realpath -m "$3"); mkdir -p "$OUT"
export CLIPPER_DEV_BUILD=$B
log() { echo "$(date +%T) $*" | tee -a "$OUT/run.log"; }
[ -e "$B/run" ] && { echo "$B/run exists: another desktop on this build dir?"; exit 2; }
rm -rf "$B/sandbox"
setsid "$H/vdesk/vdesk.sh" "$B" "$DISP" > "$OUT/vdesk.log" 2>&1 &
for _ in $(seq 300); do grep -q ready "$OUT/vdesk.log" 2>/dev/null && break; sleep 0.2; done
grep -q ready "$OUT/vdesk.log" || { log "vdesk not ready"; exit 1; }
VPG=$(pgrep -f "vdesk.sh $B $DISP" | head -1 | xargs -r ps -o pgid= -p | tr -d ' ')
V() { "$H/vdesk/vrun.sh" "$B" "$@"; }
CLI() { V "$REPO/spikes/00c/dev-clipper" "$@"; }
HC() { V python3 -I "$H/hctl.py" "$@"; }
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
CLI chart set main --symbol SYNM --timeframe 1m --indicators '' > /dev/null; sleep 5
HC detach SYND 1m > "$OUT/detach-1.json"; sleep 6      # detached windows open at the same place: the last is on top
HC detach SYNM 15m > "$OUT/detach-2.json"; sleep 6
HC windows > "$OUT/windows-before.json"
# hover the main window's chart, left of where detached windows open (harness positions, frame excluded)
read -r PX PY <<< "$(python3 -I -c 'import json,sys; w={x["label"]: x for x in json.load(open(sys.argv[1]))["windows"]}; m=w["main"]; print(m["position"][0] + 400, m["position"][1] + 400)' "$OUT/windows-before.json")"
log "hover main at $PX,$PY"
V python3 -I "$H/vdesk/vpointer.py" "$(cat "$B/run/display")" $((PX - 40)) "$PY" $((PX - 20)) "$PY" "$PX" "$PY"
sleep 1.5; V import -window root "$OUT/hover.png"
V python3 -I "$H/vdesk/vpointer.py" "$(cat "$B/run/display")" "$PX" 5
sleep 1.5; V import -window root "$OUT/left.png"
HC windows > "$OUT/windows.json"
log "done"
