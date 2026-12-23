#!/usr/bin/env bash
# D37 night of 12-22 in the native shell (WebKitGTK) on a virtual desktop: vertical line, Fib, parallel channel,
# note and long/short position render; SYNU session shading with session VWAP; pan/zoom frame rate with the
# drawings on screen. Judged by the screenshots and the bench.
#   spikes/00c/harness/d37_native3.sh <build_dir> <display> <out_dir>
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

# 1. SYNM 1d (69 bars, so drawings come out large); one of each new kind, from the CLI (agents' path). The position
# and the note sit at the right edge (their labels must stay inside the pane); a second, small Fib must hide its labels.
CLI chart set main --symbol SYNM --timeframe 1d --indicators '' --styles '{}' --compare '' > "$OUT/set-1.json"; sleep 6
CLI market bars SYNM 1d --count 200 --json | python3 -I -c '
import json, sys, datetime as dt
b = json.load(sys.stdin)["bars"]
ts = lambda s: int(dt.datetime.strptime(s, "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc).timestamp())
P = lambda i, k=1.0: f"{ts(b[i]["time"])}:{b[i]["close"] * k:.4f}"
T = lambda i: ts(b[i]["time"])
lo = min(x["low"] for x in b[-60:-40]); hi = max(x["high"] for x in b[-60:-40])
print("VLINE", P(-64))
print("FIB", f"{T(-60)}:{lo:.4f}", f"{T(-42)}:{hi:.4f}")
print("FIBSMALL", P(-35), P(-33, 1.004))
print("CHAN", P(-30), P(-14), f"{T(-14)}:{b[-14]["close"] * 1.03:.4f}")
e = b[-5]["close"]
print("POS", f"{T(-5)}:{e:.4f}", f"{T(-1)}:{e * 1.03:.4f}", f"{T(-1)}:{e * 0.985:.4f}")
print("NOTE", P(-1, 1.05))' > "$OUT/points.txt"
pt() { grep "^$1 " "$OUT/points.txt" | cut -d' ' -f2-; }
CLI drawing create SYNM vline $(pt VLINE) --color '#ff9800' > "$OUT/d-vline.json"
CLI drawing create SYNM fib $(pt FIB) --color '#ab47bc' > "$OUT/d-fib.json"
CLI drawing create SYNM fib $(pt FIBSMALL) --color '#ab47bc' > "$OUT/d-fibsmall.json"
CLI drawing create SYNM channel $(pt CHAN) --color '#29b6f6' > "$OUT/d-channel.json"
CLI drawing create SYNM position $(pt POS) --color '#90a4ae' > "$OUT/d-position.json"
CLI drawing create SYNM note $(pt NOTE) --text 'native note <b>as text</b>' --color '#5c6bc0' > "$OUT/d-note.json"
sleep 6
shot 1-drawings
CLI drawing list SYNM > "$OUT/drawings.json"
# 2. SYNU 5m, session VWAP: extended hours shaded, session breaks dashed (Sessions on by default).
CLI chart set main --symbol SYNU --timeframe 5m --indicators vwap > "$OUT/set-2.json"; sleep 8
shot 2-sessions-synu
# 3. Frame rate at 1m with 10k bars, SYNM with the six drawings.
CLI chart set main --symbol SYNM --timeframe 1m --indicators '' > /dev/null; sleep 6
bench drawings6
CLI chart show main > "$OUT/chart-final.json" 2>&1
for id in $(CLI drawing list SYNM | python3 -I -c 'import json,sys; print(" ".join(x["id"] for x in json.load(sys.stdin)["body"]["drawings"]))'); do
  CLI drawing delete "$id" > /dev/null; done
log "done"
