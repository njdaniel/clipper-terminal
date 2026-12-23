#!/usr/bin/env bash
# Saved layouts in the native shell (draft issue E2) on the virtual desktop. Synthetic data only.
#  0. The CLI sets charts chart-940 and chart-941 and applies a seed layout naming them: the shell's main window
#     sees the apply on the change log and opens both windows (arrange_windows, the detach path with the layout's ids).
#  1. The window manager moves and sizes all three windows (xdrive, _NET_MOVERESIZE_WINDOW, as a person dragging);
#     the CLI gives each chart its own state. The CLI saves layout "Desk" WITHOUT naming windows: the service uses
#     the window set the main window reported. Screenshot 1-saved.
#  2. Everything changes: every chart's state, chart-940 and the main window move and resize, chart-941 closes,
#     a new window (chart-942) is detached. Screenshot 2-changed.
#  3. The CLI applies "Desk". The charts take their saved states; the shell closes chart-942, reopens chart-941 and
#     places all three. Screenshot 3-applied; verdict.json compares windows and chart states with the layout.
#   spikes/00c/harness/d37_layout_native.sh <build_dir> <display> <out_dir>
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
XLIB_DIR=${XLIB_DIR:-$HOME/vms/clipper-0b/build-0c-unparent/xlib/root/usr/lib/python3/dist-packages}
XD() { V python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); sys.argv = sys.argv[2:]
exec(compile(open(sys.argv[0]).read(), sys.argv[0], "exec"))' "$XLIB_DIR" "$H/vdesk/xdrive.py" "$@" >> "$OUT/run.log" 2>&1; }
REP="$B/sandbox/state/clipper/chart-reports.jsonl"
cleanup() {
  SP=$(pgrep -f "^$B/shell/clipper-shell" | head -1); [ -n "$SP" ] && kill "$SP"; sleep 3
  SVC=$(cat "$B/sandbox/service.pid" 2>/dev/null); [ -n "$SVC" ] && kill "$SVC"
  for _ in $(seq 60); do [ -n "$SVC" ] && kill -0 "$SVC" 2>/dev/null || break; sleep 1; done
  [ -n "$VPG" ] && kill -- -"$VPG" 2>/dev/null; sleep 1
  cp "$B/sandbox/shell.log" "$OUT/shell.log" 2>/dev/null
  grep -h '"layout_arranged"\|"chart_closed"\|"chart_detached"' "$B"/sandbox/state/clipper/shell-events.jsonl > "$OUT/shell-events.jsonl" 2>/dev/null
  mountpoint -q "$B/run/gvfs" 2>/dev/null && fusermount -u "$B/run/gvfs"; rm -rf "$B/run"
}
trap cleanup EXIT
V env CLIPPER_HARNESS=1 "$REPO/spikes/00c/dev-run.sh" "$B" > "$OUT/dev-run.log" 2>&1 &
for _ in $(seq 120); do grep -q '"first_chart"' "$REP" 2>/dev/null && break; sleep 0.5; done
grep -q '"first_chart"' "$REP" 2>/dev/null || { log "no first chart"; exit 1; }
log "shell up; load $(cut -d' ' -f1-3 /proc/loadavg)"
shot() { V import -window root "$OUT/$1.png" 2>/dev/null; log "screenshot $1"; }
states() { for id in main chart-940 chart-941 chart-942; do CLI chart show "$id" | python3 -I -c '
import json, sys; b = json.load(sys.stdin)["body"]; b = b.get("state", b)
print(b["chart_id"], b["revision"], b["symbol"], b["timeframe"], b["chart_type"], ",".join(b["indicators"]) or "-",
      "cmp=" + (",".join(b["compare"]) or "-"), b["timezone"], "link=" + str(b["sync"]["link"]))'; done; }
NOSYNC='--sync-crosshair on --sync-time off'

# 0. seed: two charts the shell does not have open; applying a layout naming them opens them
CLI chart set main --symbol SYNA --timeframe 1h --type candles --indicators ema:20 --compare '' > /dev/null
CLI chart set chart-940 --symbol SYNB --timeframe 15m > /dev/null
CLI chart set chart-941 --symbol SYND --timeframe 1h > /dev/null
CLI layout save Seed --windows '["main", "chart-940", "chart-941"]' > "$OUT/0-seed-save.json"
CLI layout apply Seed > "$OUT/0-seed-apply.json"; sleep 10
HC windows > "$OUT/0-windows.json"
# 1. the window manager places the windows; each chart gets its own state; save without naming windows
XD move "Clipper (0C spike)" 0 0;    XD resize "Clipper (0C spike)" 1270 1380
XD move "chart 940 (" 1290 0;        XD resize "chart 940 (" 1260 690
XD move "chart 941 (" 1290 730;      XD resize "chart 941 (" 1000 640
CLI chart set main --symbol SYNA --timeframe 1h --type candles --indicators ema:20,rsi:14 --compare SYNB \
    --timezone America/New_York --link A $NOSYNC > /dev/null
CLI chart set chart-940 --symbol SYNB --timeframe 15m --type ha --indicators bb:20:2,macd:12:26:9 --compare '' \
    --timezone UTC --link A $NOSYNC > /dev/null
CLI chart set chart-941 --symbol SYND --timeframe 1h --type line --indicators sma:200 --compare SYNA \
    --timezone Asia/Tokyo --link '' $NOSYNC > /dev/null
sleep 8                                                  # the main window reports its windows every 3 s
CLI layout windows > "$OUT/1-reported-windows.json"
CLI layout save Desk > "$OUT/1-save.json"
HC windows > "$OUT/1-windows.json"
{ echo "# 1 saved"; states; } >> "$OUT/states.txt"
shot 1-saved
# 2. change everything
CLI chart set main --symbol SYNM --timeframe 5m --type area --indicators '' --compare '' --timezone UTC --link '' > /dev/null
CLI chart set chart-940 --symbol SYNA --timeframe 1d --type bars --indicators atr:14 --compare SYND \
    --timezone Europe/London --link '' > /dev/null
CLI chart set chart-941 --symbol SYNM --timeframe 5m > /dev/null
HC close chart-941 > "$OUT/2-close.json"; sleep 2
HC detach SYNM 5m > "$OUT/2-detach.json"; sleep 6
XD move "Clipper (0C spike)" 700 400; XD resize "Clipper (0C spike)" 900 600
XD move "chart 940 (" 100 750;       XD resize "chart 940 (" 800 500
XD move "chart 942 (" 1500 100
sleep 4
HC windows > "$OUT/2-windows.json"
{ echo "# 2 changed"; states; } >> "$OUT/states.txt"
shot 2-changed
# 3. apply the layout
CLI layout apply Desk > "$OUT/3-apply.json"; sleep 12
HC windows > "$OUT/3-windows.json"
CLI layout show Desk > "$OUT/3-layout.json"
{ echo "# 3 applied"; states; } >> "$OUT/states.txt"
for id in main chart-940 chart-941; do CLI chart show "$id"; done > "$OUT/3-charts.json"
shot 3-applied
XD list
python3 -I - "$OUT" <<'EOF' | tee -a "$OUT/run.log"
import json, sys, os
out = sys.argv[1]
lay = json.load(open(os.path.join(out, "3-layout.json")))["body"]
wins = {w["label"]: w for w in json.load(open(os.path.join(out, "3-windows.json")))["windows"]}
dec = json.JSONDecoder(); txt = open(os.path.join(out, "3-charts.json")).read(); charts, i = {}, 0
while i < len(txt):
    if txt[i].isspace(): i += 1; continue
    o, i = dec.raw_decode(txt, i); b = o["body"]; b = b.get("state", b); charts[b["chart_id"]] = b
rows, ok = [], True
want = {w["chart_id"] for w in lay["windows"]}
have = {l for l, w in wins.items() if (l == "main" or l.startswith("chart-")) and w.get("visible")}
ok &= want == have
for w in lay["windows"]:
    got = wins.get(w["chart_id"], {})
    d = [abs(a - b) for a, b in zip([w.get("x"), w.get("y"), w.get("w"), w.get("h")],
                                    (got.get("position") or [None] * 2) + (got.get("size") or [None] * 2))
         if a is not None and b is not None]
    state_ok = all(charts.get(w["chart_id"], {}).get(k) == v for k, v in w["state"].items())
    geo_ok = "x" in w and len(d) == 4 and max(d) <= 2
    ok &= state_ok and geo_ok
    rows.append({"chart_id": w["chart_id"], "saved": [w.get(k) for k in ("x", "y", "w", "h")],
                 "now": (got.get("position") or []) + (got.get("size") or []), "max_px_off": max(d) if d else None,
                 "state_restored": state_ok})
v = {"pass": bool(ok), "windows_saved": sorted(want), "windows_open": sorted(have), "per_window": rows}
json.dump(v, open(os.path.join(out, "verdict.json"), "w"), indent=1)
print(json.dumps(v))
EOF
log "done; load $(cut -d' ' -f1-3 /proc/loadavg)"
