#!/usr/bin/env bash
# D37 follow-ups in the native shell (WebKitGTK) on a virtual desktop: indicator styles, compare lines and the
# extended line render; pan/zoom frame rate with compare lines on. Judged by the screenshots and the bench.
#   spikes/00c/harness/d37_native2.sh <build_dir> <display> <out_dir>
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
    log "bench $1: $(tail -1 "$OUT/bench.jsonl" | python3 -I -c 'import json,sys; r=json.load(sys.stdin)["report"]["report"]; print(r.get("median_fps"), r.get("p5_fps"), r.get("shown_bars_median"))')"
  else log "bench $1: no report"; fi
}
for id in $(CLI drawing list SYNM | python3 -I -c 'import json,sys; print(" ".join(x["id"] for x in json.load(sys.stdin)["body"]["drawings"]))'); do
  CLI drawing delete "$id" > /dev/null; done

# 1. Default look: SYNM 1h, EMA 20 and RMI.
CLI chart set main --symbol SYNM --timeframe 1h --indicators ema:20,rmi:14:5 --styles '{}' --compare '' > "$OUT/set-1.json"; sleep 6
shot 1-default
# 2. Styles: EMA thick cyan, RMI hidden (its pane goes; it stays on the list).
CLI chart set main --styles '{"ema:20": {"colors": ["#00e5ff"], "width": 4}, "rmi:14:5": {"hidden": true}}' > "$OUT/set-2.json"; sleep 6
shot 2-styled
# 3. Compare SYNA and SYNB: percent scale, two lines.
CLI chart set main --compare SYNA,SYNB > "$OUT/set-3.json"; sleep 6
shot 3-compare
# 4. No compare; an extended line through two bars in the middle of the view.
CLI chart set main --compare '' --styles '{}' > "$OUT/set-4.json"; sleep 4
P=$(CLI market bars SYNM 1h --count 200 --json | python3 -I -c '
import json, sys, datetime as dt
b = json.load(sys.stdin)["bars"]
ts = lambda s: int(dt.datetime.strptime(s, "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc).timestamp())
print(ts(b[-150]["time"]), b[-150]["close"], ts(b[-120]["time"]), b[-120]["close"])')
read -r T1 P1 T2 P2 <<< "$P"
CLI drawing create SYNM xline "$T1:$P1" "$T2:$P2" --color '#ffeb3b' --width 2 > "$OUT/xline.json"; sleep 6
shot 4-xline
# 5. Frame rate at 1m with 10k bars: plain, then two compare lines.
CLI chart set main --timeframe 1m --indicators '' > /dev/null; sleep 6
bench plain
CLI chart set main --compare SYNA,SYNB > /dev/null; sleep 8
bench compare2
CLI chart set main --compare '' > /dev/null
CLI chart show main > "$OUT/chart-final.json" 2>&1
log "done"
