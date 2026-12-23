#!/usr/bin/env bash
# D37 frame-rate split in the native shell (WebKitGTK, software rendering on a virtual desktop): which costs the
# pan/zoom frame rate, the indicators (price-pane overlays or own panes) or the drawings?
#   spikes/00c/harness/d37_fps_split.sh <build_dir> <display> <out_dir> [rounds]
#   SETUPS="name=spec name=spec ..." ...   benchmarks only those indicator sets (no drawings), e.g. rmi=rmi:14:5;
#     a spec may end in |<styles JSON without spaces>, e.g. 'ema1=ema:20|{"ema:20":{"width":1}}' (default: no styles)
#   CHART_TZ=America/New_York ...   the chart shows that zone (D6; default UTC)
#   NEWDRAW=1 ...   plain against the 12-22 kinds only (vline, Fib, channel, position, note), interleaved
# Six setups on SYNM 1m, each benchmarked once per round (20 s scripted pan/zoom over 10,000 bars), rounds
# interleaved so host-load drift spreads over all setups; the host load average is recorded with each run.
# Same desktop, service and cleanup rules as d37_native.sh.
set -uo pipefail
H=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$H/../../.." && pwd)
B=$(realpath "$1"); DISP=$2; OUT=$(realpath -m "$3"); ROUNDS=${4:-3}; mkdir -p "$OUT"
export CLIPPER_DEV_BUILD=$B
log() { echo "$(date +%T) $*" | tee -a "$OUT/run.log"; }
[ -e "$B/run" ] && { echo "$B/run exists: another desktop on this build dir?"; exit 2; }
rm -rf "$B/sandbox"

setsid "$H/vdesk/vdesk.sh" "$B" "$DISP" > "$OUT/vdesk.log" 2>&1 &
for _ in $(seq 300); do grep -q ready "$OUT/vdesk.log" 2>/dev/null && break; sleep 0.2; done
grep -q ready "$OUT/vdesk.log" || { log "vdesk not ready"; cat "$OUT/vdesk.log"; exit 1; }
VPG=$(pgrep -f "vdesk.sh $B $DISP" | head -1 | xargs -r ps -o pgid= -p | tr -d ' ')
V() { "$H/vdesk/vrun.sh" "$B" "$@"; }
CLI() { V "$REPO/spikes/00c/dev-clipper" "$@"; }     # the desktop's XDG_RUNTIME_DIR, so its own service
HC() { V python3 -I "$H/hctl.py" "$@"; }
REP="$B/sandbox/state/clipper/chart-reports.jsonl"
cleanup() {
  SP=$(pgrep -f "^$B/shell/clipper-shell" | head -1); [ -n "$SP" ] && kill "$SP"; sleep 3
  SVC=$(cat "$B/sandbox/service.pid" 2>/dev/null); [ -n "$SVC" ] && kill "$SVC"
  for _ in $(seq 60); do [ -n "$SVC" ] && kill -0 "$SVC" 2>/dev/null || break; sleep 1; done
  [ -n "$VPG" ] && kill -- -"$VPG" 2>/dev/null; sleep 1
  cp "$B/sandbox/shell.log" "$OUT/shell.log" 2>/dev/null; cp "$REP" "$OUT/chart-reports.jsonl" 2>/dev/null
  mountpoint -q "$B/run/gvfs" 2>/dev/null && fusermount -u "$B/run/gvfs"; rm -rf "$B/run"
}
trap cleanup EXIT

V env CLIPPER_HARNESS=1 "$REPO/spikes/00c/dev-run.sh" "$B" > "$OUT/dev-run.log" 2>&1 &
for _ in $(seq 120); do grep -q '"first_chart"' "$REP" 2>/dev/null && break; sleep 0.5; done
grep -q '"first_chart"' "$REP" 2>/dev/null || { log "no first chart"; exit 1; }
log "shell up"
waitrep() { for _ in $(seq 240); do [ "$(grep -c "\"kind\": *\"$1\"" "$REP")" -gt "$2" ] && return 0; sleep 0.5; done; return 1; }
nrep() { grep -c "\"kind\": *\"$1\"" "$REP"; }
bench() {  # bench <setup> <round>
  local n load; n=$(nrep pan_zoom); load=$(cut -d' ' -f1 /proc/loadavg); HC bench main 20 10000 > /dev/null
  if waitrep pan_zoom "$n"; then
    grep '"kind": *"pan_zoom"' "$REP" | tail -1 |
      sed "s/^/{\"setup\": \"$1\", \"round\": $2, \"loadavg_before\": $load, \"loadavg_after\": $(cut -d' ' -f1 /proc/loadavg), \"report\": /; s/\$/}/" >> "$OUT/bench.jsonl"
    log "$1 r$2: $(tail -1 "$OUT/bench.jsonl" | python3 -I -c 'import json,sys; r=json.load(sys.stdin)["report"]["report"]; print(r.get("median_fps"), r.get("p5_fps"), r.get("p99_frame_ms"))') load $load"
  else log "$1 r$2: no report"; fi
}

END=1796083200
CLI chart set main --symbol SYNM --timeframe 1m --indicators '' --timezone "${CHART_TZ:-UTC}" > /dev/null; sleep 6   # CHART_TZ: D6 zone for the run
P=$(CLI market bars SYNM 1m --count 2000 --json | python3 -I -c 'import json,sys; b=json.load(sys.stdin)["bars"]; print(min(x["low"] for x in b), max(x["high"] for x in b), b[0]["close"], b[-1]["close"])')
read -r LO HI C0 C1 <<< "$P"
mid() { python3 -c "print(round($LO+($HI-$LO)*$1,2))"; }
clear_drawings() {
  for id in $(CLI drawing list SYNM | python3 -I -c 'import json,sys; print(" ".join(x["id"] for x in json.load(sys.stdin)["body"]["drawings"]))'); do
    CLI drawing delete "$id" > /dev/null; done; }
make_drawings() {
  CLI drawing create SYNM trend $((END - 1990 * 60)):$C0 $((END - 60 * 60)):$C1 --color '#ff9800' --width 2 > /dev/null
  CLI drawing create SYNM ray $((END - 1800 * 60)):$LO $((END - 1200 * 60)):$(mid 0.5) --color '#2196f3' > /dev/null
  CLI drawing create SYNM hline $((END - 1500 * 60)):$HI --color '#e91e63' > /dev/null
  CLI drawing create SYNM rect $((END - 1100 * 60)):$(mid 0.6) $((END - 500 * 60)):$(mid 0.8) --color '#4caf50' > /dev/null; }
setind() { CLI chart set main --indicators "${1%%|*}" --styles "$( [[ $1 == *'|'* ]] && echo "${1#*|}" || echo '{}')" > /dev/null; sleep 6; }
make_new_drawings() {
  CLI drawing create SYNM vline $((END - 1700 * 60)):$C0 --color '#ff9800' > /dev/null
  CLI drawing create SYNM fib $((END - 1600 * 60)):$LO $((END - 1300 * 60)):$HI --color '#ab47bc' > /dev/null
  CLI drawing create SYNM channel $((END - 1200 * 60)):$(mid 0.3) $((END - 800 * 60)):$(mid 0.5) $((END - 800 * 60)):$(mid 0.6) --color '#29b6f6' > /dev/null
  CLI drawing create SYNM position $((END - 600 * 60)):$(mid 0.5) $((END - 300 * 60)):$(mid 0.8) $((END - 300 * 60)):$(mid 0.35) > /dev/null
  CLI drawing create SYNM note $((END - 200 * 60)):$(mid 0.9) --text 'bench note' > /dev/null; }

ALL=ema:20,vwap,rmi:14:5,vdelta,cvd
if [ -n "${SETUPS:-}" ]; then
  clear_drawings
  for r in $(seq "$ROUNDS"); do for kv in $SETUPS; do setind "${kv#*=}"; bench "${kv%%=*}" "$r"; done; done
  ROUNDS=0
fi
if [ -n "${NEWDRAW:-}" ]; then
  setind ''
  for r in $(seq "$ROUNDS"); do
    clear_drawings;     sleep 3; bench plain "$r"
    make_new_drawings;  sleep 3; bench new-drawings "$r"
    [ "$r" = 1 ] && { V import -window root "$OUT/new-drawings.png" 2>/dev/null; log "screenshot"; }
  done
  ROUNDS=0
fi
for r in $(seq "$ROUNDS"); do
  clear_drawings
  setind '';                   bench plain "$r"
  setind ema:20,vwap;          bench overlays "$r"           # price-pane lines only
  setind rmi:14:5,vdelta,cvd;  bench own-panes "$r"          # three own panes
  setind "$ALL";               bench all-indicators "$r"
  make_drawings
  setind '';                   bench drawings "$r"
  setind "$ALL";               bench all+drawings "$r"
  [ "$r" = 1 ] && { V import -window root "$OUT/all+drawings.png" 2>/dev/null; log "screenshot"; }
done
clear_drawings
python3 -I - "$OUT/bench.jsonl" > "$OUT/summary.txt" <<'EOF'
import json, statistics, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
order = list(dict.fromkeys(r["setup"] for r in rows))
print(f"{'setup':16} {'median FPS (runs)':28} {'p5 FPS (runs)':28} {'p99 ms (median)':>15} {'load':>6} {'shown bars':>10}")
for s in order:
    rs = [r for r in rows if r["setup"] == s]
    if not rs:
        continue
    med = [r["report"]["report"]["median_fps"] for r in rs]
    p5 = [r["report"]["report"]["p5_fps"] for r in rs]
    p99 = statistics.median(r["report"]["report"]["p99_frame_ms"] for r in rs)
    load = statistics.mean(r["loadavg_before"] for r in rs)
    shown = [r["report"]["report"].get("shown_bars_median") for r in rs]
    shown = "n/a" if None in shown else f"{statistics.median(shown):.0f}"
    med = [round(x, 1) for x in med]; p5 = [round(x, 1) for x in p5]
    print(f"{s:16} {statistics.median(med):6.1f} {str(med):21} {statistics.median(p5):6.1f} {str(p5):21} {p99:15.1f} {load:6.1f} {shown:>10}")
EOF
cat "$OUT/summary.txt" | tee -a "$OUT/run.log"
log "done"
