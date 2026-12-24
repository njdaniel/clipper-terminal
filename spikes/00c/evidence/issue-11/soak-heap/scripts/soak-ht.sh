#!/usr/bin/env bash
#   soak-ht.sh <build_dir> <display> <duration_s> <cycle_s> <ht_out> <soak_out>
set -uo pipefail
R=/home/nick/code/github.com/njdaniel/clipper-terminal; H=$R/spikes/00c/harness
B=$1; DISP=$2; DUR=$3; CYC=$4; HO=$5; SO=$6
setsid "$H/vdesk/vdesk.sh" "$B" "$DISP" > "$HO.vdesk" 2>&1 &
for _ in $(seq 100); do grep -q ready "$HO.vdesk" 2>/dev/null && break; sleep 0.2; done
VPG=$(pgrep -f "vdesk.sh $B $DISP" | head -1 | xargs -r ps -o pgid= -p | tr -d ' ')
HT_OUT=$HO "$H/vdesk/vrun.sh" "$B" python3 -I "$H/soak.py" "$B" --out "$SO" --duration "$DUR" --cycle "$CYC" \
   --interval 20 --settle 10 --idle 30 --backtests-per-cycle 0 --no-paper --bench-seconds 10 --report-args "--warmup 60" > "$SO.log" 2>&1
echo "soak exit $?" >> "$SO.log"
sleep 5; SP=$(pgrep -f "^$B/shell/clipper-shell.bin" | head -1); [ -n "$SP" ] && kill "$SP"; sleep 5
SVC=$(pgrep -f "^$B/dev-venv/bin/python" | head -1); [ -n "$SVC" ] && kill "$SVC"; sleep 3
[ -n "$VPG" ] && kill -- -"$VPG"
