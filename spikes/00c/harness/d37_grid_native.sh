#!/usr/bin/env bash
# Multi-chart grid in the native shell (draft issue E3) on the virtual desktop. Synthetic data only.
#  1. The CLI gives chart main and chart-1011..1013 their own states (link A between main and chart-1011, a New York
#     and a Tokyo zone) and sets main's grid to 2x2 with those cells: the main window follows its chart's state and
#     becomes a grid of four chart pages. Screenshot 1-grid-2x2; each cell's first_chart report comes through the
#     window's IPC (the page's report says which cell).
#  2. Keyboard: a click in cell 1, then Alt+3, F6, F6, Shift+F6 (XTEST keys on the virtual display). The grid reports
#     each focus change; screenshot 2-focus-3 after Alt+3.
#  3. An agent-style change to one cell (chart-1012 to 1h) and to the arrangement (1+2). Screenshot 3-1p2.
#  4. E2: layout "Grid" saved with the main window; main set back to one chart (screenshot 4-single); the layout
#     applied: the grid and its cells come back (screenshot 5-applied).
#  5. Pan/zoom FPS: one chart vs the 2x2 grid in the same 1920x1080 window, rounds interleaved; in the grid every
#     cell runs the 20 s scripted pan/zoom over 10,000 bars at the same time (each reports its own numbers; the
#     case of four linked charts with time sync), then only the focused cell does (three idle). Load average
#     recorded with each run.
#   spikes/00c/harness/d37_grid_native.sh <build_dir> <display> <out_dir> [rounds]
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
CLI() { V "$REPO/spikes/00c/dev-clipper" "$@"; }
HC() { V python3 -I "$H/hctl.py" "$@"; }
XLIB_DIR=${XLIB_DIR:-$HOME/vms/clipper-0b/build-0c-unparent/xlib/root/usr/lib/python3/dist-packages}
XD() { V python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); sys.argv = sys.argv[2:]
exec(compile(open(sys.argv[0]).read(), sys.argv[0], "exec"))' "$XLIB_DIR" "$H/vdesk/xdrive.py" "$@" >> "$OUT/run.log" 2>&1; }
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
log "shell up; load $(cut -d' ' -f1-3 /proc/loadavg)"
shot() { V import -window root "$OUT/$1.png" 2>/dev/null; log "screenshot $1"; }
nrep() { grep -c "\"kind\": *\"$1\"" "$REP"; }
waitn() { for _ in $(seq "${3:-240}"); do [ "$(nrep "$1")" -ge "$2" ] && return 0; sleep 0.5; done; return 1; }
lastgrid() { grep '"kind": *"grid"' "$REP" | tail -1 | python3 -I -c 'import json,sys; r=json.load(sys.stdin)["report"]; print(r["what"], r["arrangement"], ",".join(r["cells"]), "focus", r["focus"])'; }
XD move "Clipper (0C spike)" 0 0; XD resize "Clipper (0C spike)" 1920 1080; sleep 2
C1=chart-1011 C2=chart-1012 C3=chart-1013

# 1. four charts with their own states; main's grid 2x2
CLI chart set main --symbol SYNA --timeframe 5m --type candles --indicators ema:20 --compare '' --timezone America/New_York \
    --link A --sync-crosshair on --sync-time on > /dev/null
CLI chart set $C1 --symbol SYNB --timeframe 5m --type candles --indicators rsi:14 --compare '' --timezone Asia/Tokyo \
    --link A --sync-crosshair on --sync-time on > /dev/null
CLI chart set $C2 --symbol SYNC --timeframe 15m --type candles --indicators '' --compare '' --timezone UTC --link '' > /dev/null
CLI chart set $C3 --symbol SYNM --timeframe 1h --type candles --indicators macd:12:26:9 --compare '' --timezone UTC --link '' > /dev/null
n0=$(nrep first_chart)
CLI chart set main --grid 2x2 --cells $C1,$C2,$C3 > "$OUT/1-set-grid.json"
waitn first_chart $((n0 + 4)) || log "fewer than four cell loads"
sleep 4; log "grid: $(lastgrid)"
grep '"first_chart"' "$REP" | tail -4 | python3 -I -c '
import json, sys
for l in sys.stdin:
    r = json.loads(l); p = r["report"]
    print("cell load:", r["window"], p.get("chart"), p.get("symbol"), p.get("timeframe"), p.get("bars"), "bars", round(p.get("total_ms", 0)), "ms")' | tee -a "$OUT/run.log"
shot 1-grid-2x2
# 2. keyboard: focus cell 1 with a click, then Alt+3, F6, F6, Shift+F6
XD click "Clipper (0C spike)" 480 330; sleep 1; log "after click: $(lastgrid)"
XD key alt+3; sleep 1; log "after Alt+3: $(lastgrid)"; shot 2-focus-3
XD key F6; sleep 0.5; log "after F6: $(lastgrid)"
XD key F6; sleep 0.5; log "after F6: $(lastgrid)"
XD key shift+F6; sleep 0.5; log "after Shift+F6: $(lastgrid)"
# 3. a change to one cell and to the arrangement, as an agent would make them
CLI chart set $C2 --timeframe 1h > /dev/null
CLI chart set main --grid 1+2 > "$OUT/3-set-1p2.json"; sleep 8; log "grid: $(lastgrid)"; shot 3-1p2
# 4. E2: save the window with its grid, back to one chart, apply the layout
CLI chart set main --grid 2x2 > /dev/null; sleep 8
CLI layout save Grid --windows '["main"]' > "$OUT/4-layout-save.json"
CLI chart set $C1 --symbol SYNA > /dev/null
CLI chart set main --grid single > /dev/null; sleep 10; shot 4-single
CLI layout apply Grid > "$OUT/5-layout-apply.json"; sleep 14; log "grid after apply: $(lastgrid)"; shot 5-applied
for id in main $C1 $C2 $C3; do CLI chart show $id; done > "$OUT/5-charts.json"

# 5. FPS: one chart vs the 2x2 grid in the same window, plain candles + volume, 10,000 visible bars
for id in main $C1 $C2 $C3; do CLI chart set $id --timeframe 1m --indicators '' --link '' --sync-time off --timezone UTC > /dev/null; done
CLI chart set main --symbol SYNM > /dev/null
bench() {  # bench <setup> <round> <reports expected> [cells: all|focused]
  local n load; n=$(nrep pan_zoom); load=$(cut -d' ' -f1 /proc/loadavg); HC bench main 20 10000 "${4:-all}" > /dev/null
  if waitn pan_zoom $((n + $3)) 360; then
    grep '"kind": *"pan_zoom"' "$REP" | tail -n "$3" | while read -r l; do
      echo "{\"setup\": \"$1\", \"round\": $2, \"loadavg_before\": $load, \"loadavg_after\": $(cut -d' ' -f1 /proc/loadavg), \"report\": $l}"; done >> "$OUT/bench.jsonl"
    log "$1 r$2: $(tail -n "$3" "$OUT/bench.jsonl" | python3 -I -c 'import json,sys
for l in sys.stdin:
    r=json.loads(l)["report"]; p=r["report"]; print(p.get("chart") or r["window"], round(p["median_fps"],1), round(p["p5_fps"],1), round(p.get("shown_bars_median") or 0), end="; ")') load $load"
  else log "$1 r$2: fewer than $3 reports"; fi
}
for r in $(seq "$ROUNDS"); do
  CLI chart set main --grid single > /dev/null; sleep 12; bench single "$r" 1
  CLI chart set main --grid 2x2 > /dev/null; sleep 16; bench grid-2x2 "$r" 4
  bench grid-2x2-one "$r" 1 focused                     # one cell pans (the focused one), three idle on screen
  [ "$r" = 1 ] && shot 6-bench-grid
done
python3 -I - "$OUT/bench.jsonl" > "$OUT/summary.txt" <<'EOF'
import json, statistics, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
print(f"{'setup':10} {'chart':13} {'median FPS (runs)':30} {'p5 FPS (runs)':30} {'p99 ms':>7} {'load':>5} {'shown':>6}")
for s in dict.fromkeys(r["setup"] for r in rows):
    rs = [r for r in rows if r["setup"] == s]
    for ch in dict.fromkeys(r["report"]["report"].get("chart") or r["report"]["window"] for r in rs):
        xs = [r for r in rs if (r["report"]["report"].get("chart") or r["report"]["window"]) == ch]
        med = [round(r["report"]["report"]["median_fps"], 1) for r in xs]
        p5 = [round(r["report"]["report"]["p5_fps"], 1) for r in xs]
        p99 = statistics.median(r["report"]["report"]["p99_frame_ms"] for r in xs)
        load = statistics.mean(r["loadavg_before"] for r in xs)
        shown = statistics.median(r["report"]["report"].get("shown_bars_median") or 0 for r in xs)
        print(f"{s:10} {ch:13} {statistics.median(med):6.1f} {str(med):23} {statistics.median(p5):6.1f} {str(p5):23} {p99:7.1f} {load:5.1f} {shown:6.0f}")
EOF
cat "$OUT/summary.txt" | tee -a "$OUT/run.log"
log "done; load $(cut -d' ' -f1-3 /proc/loadavg)"
