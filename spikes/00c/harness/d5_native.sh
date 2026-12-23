#!/usr/bin/env bash
# Draft issue D5 in the native shell (WebKitGTK) on a virtual desktop: session breaks and extended-hours shading on
# the synthetic SYNU (US-style sessions), in New York and in Tokyo; breaks only; a 24/7 symbol (no shading); daily
# (nothing); pan/zoom frame rate on SYNU 1m with session marks on and off. Every change goes through the CLI (the
# path agents use). Judged by the screenshots and bench.jsonl.
#   spikes/00c/harness/d5_native.sh <build_dir> <display> <out_dir>
# <build_dir> holds shell/ (a build of this branch) and dev-venv/. Everything runs inside the virtual desktop; the
# service, shell and desktop are stopped by their own PIDs / process group at the end.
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
# the CLI must run with the desktop's XDG_RUNTIME_DIR, or it reaches another dev service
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
  for _ in $(seq 20); do [ -n "$SVC" ] && kill -0 "$SVC" 2>/dev/null || break; sleep 1; done
  [ -n "$VPG" ] && kill -- -"$VPG" 2>/dev/null; sleep 1
  cp "$B/sandbox/shell.log" "$OUT/shell.log" 2>/dev/null; cp "$REP" "$OUT/chart-reports.jsonl" 2>/dev/null
  cp "$B/sandbox/state/clipper/workspace.log" "$OUT/" 2>/dev/null
  mountpoint -q "$B/run/gvfs" 2>/dev/null && fusermount -u "$B/run/gvfs"; rm -rf "$B/run"
}
trap cleanup EXIT

V env CLIPPER_HARNESS=1 "$REPO/spikes/00c/dev-run.sh" "$B" > "$OUT/dev-run.log" 2>&1 &
for _ in $(seq 120); do grep -q '"first_chart"' "$REP" 2>/dev/null && break; sleep 0.5; done
grep -q '"first_chart"' "$REP" 2>/dev/null || { log "no first chart"; exit 1; }
log "shell up: $(grep -c . "$REP") reports"
shot() { V import -window root "$OUT/$1.png" 2>/dev/null; log "screenshot $1"; }
waitrep() {  # waitrep <kind> <count before>: wait for one more report of that kind
  for _ in $(seq 240); do [ "$(grep -c "\"kind\": *\"$1\"" "$REP")" -gt "$2" ] && return 0; sleep 0.5; done; return 1; }
nrep() { grep -c "\"kind\": *\"$1\"" "$REP"; }


END=1796083200
bench() {  # bench <tag>
  local n l; n=$(nrep pan_zoom); l=$(cut -d' ' -f1 /proc/loadavg); HC bench main 20 10000 > /dev/null
  if waitrep pan_zoom "$n"; then grep '"kind": *"pan_zoom"' "$REP" | tail -1 | sed "s/^/{\"tag\": \"$1\", \"loadavg_before\": $l, \"report\": /; s/\$/}/" >> "$OUT/bench.jsonl"
    log "bench $1: $(tail -1 "$OUT/bench.jsonl" | python3 -I -c 'import json,sys; r=json.load(sys.stdin)["report"]["report"]; print(r.get("median_fps"), r.get("p5_fps"), r.get("shown_bars_median"))')"
  else log "bench $1: no report"; fi
}
# a range preset button, clicked on the virtual display only (XTest through xdrive.py). Screen positions of the
# buttons as this build lays out its 1290 px main window (1M at x 1134, 5D at x 1103, y 52; see 0-*.png); xdrive
# clicks relative to the window, whose origin is read from `xdrive.py list`.
preset() {
  local sx sy ox oy; case $1 in 1M) sx=1134;; 5D) sx=1103;; *) return 1;; esac; sy=52
  read -r ox oy < <(grep -m1 "Clipper (0C" "$OUT/xwindows.txt" | sed 's/.*(\(-\?[0-9]*\), \(-\?[0-9]*\), .*/\1 \2/')
  XD click "Clipper (0C" $((sx - ox)) $((sy - oy)) >> "$OUT/run.log" 2>&1; sleep 3; }
set_() { CLI chart set main "$@" > "$OUT/set-$TAG.json"; sleep 8; }
XD list > "$OUT/xwindows.txt" 2>&1
TAG=1; set_ --symbol SYNU --timeframe 1h --indicators '' --styles '{}' --compare '' --timezone America/New_York \
  --session-breaks on --session-shading on
shot 0-synu-1h-all-history
preset 1M
shot 1-synu-1h-newyork
TAG=2; set_ --timezone Asia/Tokyo
shot 2-synu-1h-tokyo
TAG=3; set_ --timeframe 5m --timezone America/New_York
preset 5D
shot 3-synu-5m-newyork
TAG=4; set_ --session-shading off
shot 4-synu-5m-breaks-only
TAG=5; set_ --symbol SYNA --timeframe 15m --session-shading on
shot 5-syna-15m-continuous
TAG=6; set_ --symbol SYNU --timeframe 1d
shot 6-synu-1d-none
CLI market bars SYNU 1h --count 40 --json > "$OUT/market-bars-synu-1h.json"
# frame rate: SYNU 1m, 50,000 loaded, 10,000 visible; marks on and off, alternated
TAG=7; set_ --timeframe 1m --timezone UTC --session-breaks on --session-shading on
for r in 1 2; do
  CLI chart set main --session-breaks on --session-shading on > /dev/null; sleep 4; bench on-$r
  CLI chart set main --session-breaks off --session-shading off > /dev/null; sleep 4; bench off-$r
done
CLI chart set main --session-breaks on --session-shading on > /dev/null
CLI chart show main > "$OUT/chart-final.json" 2>&1
log "done"
