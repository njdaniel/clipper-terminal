#!/usr/bin/env bash
# D37 in the native shell (WebKitGTK) on a virtual desktop: indicators and drawings render, a detached window on
# the same symbol follows a drawing change, and pan/zoom frame rate with and without them.
#   spikes/00c/harness/d37_native.sh <build_dir> <display> <out_dir>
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
  local n; n=$(nrep pan_zoom); HC bench main 20 10000 > /dev/null
  if waitrep pan_zoom "$n"; then grep '"kind": *"pan_zoom"' "$REP" | tail -1 | sed "s/^/{\"tag\": \"$1\", \"report\": /; s/\$/}/" >> "$OUT/bench.jsonl"
    log "bench $1: $(tail -1 "$OUT/bench.jsonl" | python3 -I -c 'import json,sys; r=json.load(sys.stdin)["report"]["report"]; print(r.get("median_fps"), r.get("p5_fps"), r.get("p99_frame_ms"))')"
  else log "bench $1: no report"; fi
}

# 1. Baseline: SYNM 1m, no indicators, no drawings.
CLI chart set main --symbol SYNM --timeframe 1m --indicators '' > "$OUT/set-1.json"; sleep 6
bench plain

# 2. Indicators and drawings on SYNM 1m (within the last 5000 minutes).
CLI chart set main --indicators ema:20,vwap,rmi:14:5,vdelta,cvd > "$OUT/set-2.json"; sleep 6
T=$((END - 2000 * 60))
P=$(CLI market bars SYNM 1m --count 2000 --json | python3 -I -c 'import json,sys; b=json.load(sys.stdin)["bars"]; print(min(x["low"] for x in b), max(x["high"] for x in b), b[0]["close"], b[-1]["close"])')
read -r LO HI C0 C1 <<< "$P"
for id in $(CLI drawing list SYNM | python3 -I -c 'import json,sys; print(" ".join(x["id"] for x in json.load(sys.stdin)["body"]["drawings"]))'); do
  CLI drawing delete "$id" > /dev/null; done
mk() { CLI drawing create SYNM "$@" | python3 -I -c 'import json,sys; d=json.load(sys.stdin); print(d["body"].get("id", d))'; }
D1=$(mk trend $((END - 1990 * 60)):$C0 $((END - 60 * 60)):$C1 --color '#ff9800' --width 2)
D2=$(mk ray $((END - 1800 * 60)):$LO $((END - 1200 * 60)):$(python3 -c "print(round(($LO+$HI)/2,2))") --color '#2196f3')
D3=$(mk hline $((END - 1500 * 60)):$HI --color '#e91e63')
D4=$(mk rect $((END - 1100 * 60)):$(python3 -c "print(round($LO+($HI-$LO)*0.6,2))") $((END - 500 * 60)):$(python3 -c "print(round($LO+($HI-$LO)*0.8,2))") --color '#4caf50')
log "drawings: $D1 $D2 $D3 $D4"
sleep 6; shot main-1m-drawings
bench indicators+drawings

# 3. 15m view, detached window on SYNM 15m, then a drawing change must reach both windows.
CLI chart set main --timeframe 15m > /dev/null; sleep 6
HC detach SYNM 15m > "$OUT/detach.json"; sleep 8
shot both-before-move
CLI drawing move "$D3" $((END - 1500 * 60)):$LO > "$OUT/move.json"; sleep 6
shot both-after-move
HC windows > "$OUT/windows.json"
CLI drawing list SYNM > "$OUT/drawings-final.json"
log "done"
