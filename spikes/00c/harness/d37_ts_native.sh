#!/usr/bin/env bash
# Time sync between native windows (draft issue E1), per chart: main window SYNA 1h, a detached SYNB 15m window and
# a detached SYND 1h window, side by side on the virtual desktop. Sync settings are set through the CLI (the agents'
# path): main and SYNB in link group A with Sync time on; SYND unlinked with Sync time on. A wheel zoom (XTest,
# virtual desktop only) on the main chart must move the SYNB window to the same time range and leave SYND alone;
# after the CLI unlinks SYNB, another zoom must leave it alone too; after SYND joins group A, it follows. Judged by
# the screenshots (time axes). Synthetic data only.
#   spikes/00c/harness/d37_ts_native.sh <build_dir> <display> <out_dir>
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

CLI chart set main --symbol SYNA --timeframe 1h --indicators '' --compare '' > /dev/null; sleep 4
HC detach SYNB 15m > "$OUT/detach-1.json"; sleep 6
HC detach SYND 1h > "$OUT/detach-2.json"; sleep 6
XD move "chart 1 (" 1290 0 >> "$OUT/run.log" 2>&1; XD resize "chart 1 (" 1260 690 >> "$OUT/run.log" 2>&1
XD move "chart 2 (" 1290 730 >> "$OUT/run.log" 2>&1; XD resize "chart 2 (" 1260 690 >> "$OUT/run.log" 2>&1
sleep 3
CLI chart set main --link A --sync-time on > "$OUT/set-main.json"
CLI chart set chart-1 --link A --sync-time on > "$OUT/set-chart-1.json"
CLI chart set chart-2 --link '' --sync-time on > "$OUT/set-chart-2.json"
sleep 4
HC windows > "$OUT/windows.json"
{ echo "# before"; syncstate; } >> "$OUT/sync-state.txt"
shot 1-before
# The wheel is turned with the pointer near the main chart's right edge (the newest bars stay in view, so the 15m
# window's 52 days of bars cover the range); the pointer then leaves the chart, so no synced crosshair is drawn.
wheel() { XD wheel 1180 450 "$1" >> "$OUT/run.log" 2>&1; sleep 1
  V python3 -I "$H/vdesk/vpointer.py" "$(cat "$B/run/display")" 1180 860 >> "$OUT/run.log" 2>&1; sleep 3; }
# 1. zoom the main chart in: chart-1 (SYNB 15m, link A) follows, chart-2 (SYND, unlinked) stays
wheel -10
shot 2-zoom-linked
# 2. the CLI unlinks chart-1; zoom the main chart again: neither detached window moves
CLI chart set chart-1 --link '' > "$OUT/unlink-chart-1.json"; sleep 4
{ echo "# after unlinking chart-1"; syncstate; } >> "$OUT/sync-state.txt"
wheel -4
shot 3-zoom-unlinked
# 3. the CLI links chart-2 (SYND 1h) into group A; zoom out on the main chart: chart-2 follows, chart-1 stays
CLI chart set chart-2 --link A > "$OUT/link-chart-2.json"; sleep 4
{ echo "# after linking chart-2"; syncstate; } >> "$OUT/sync-state.txt"
wheel 3
shot 4-zoom-relinked
XD list > "$OUT/xwindows.txt" 2>&1
log "done; load $(cut -d' ' -f1-3 /proc/loadavg)"
