#!/usr/bin/env bash
# Run the existing heap-churn workload twice, leaving each arm alive for smoke checks.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../../../.." && pwd)
B=$(realpath "${1:-/home/nick/vms/clipper-0b/build-0c-unparent}")
DISP=:97
RAW=$(mktemp -d "$B/ab.XXXXXX")
echo "Raw evidence: $RAW"
H=$REPO/spikes/00c/harness
VR=("$H/vdesk/vrun.sh" "$B")
HC=("${VR[@]}" python3 -I "$H/hctl.py")
XD=("${VR[@]}" env "PYTHONPATH=$B/xlib/root/usr/lib/python3/dist-packages" /usr/bin/python3 "$H/vdesk/xdrive.py")
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
unset CLIPPER_WEBKIT_UNPARENT_WORKAROUND RESIZE CLIPPER_NO_SHELL CLIPPER_SHELL_PAGE CLIPPER_GDK_BACKEND
# Preserve the measurement loop. Use this worktree and record the PIDs of the two
# sessions we start so failure cleanup can target only those process groups.
python3 - "$HERE/../scripts/heap-churn.sh" "$RAW/heap-churn.sh" "$REPO" <<'PY'
import pathlib, shlex, sys
source, target, repo = sys.argv[1:]
s = pathlib.Path(source).read_text()
s = s.replace('REPO=/home/nick/code/github.com/njdaniel/clipper-terminal', 'REPO=' + shlex.quote(repo))
s = s.replace('2>&1 &\nfor _ in $(seq 100)', '2>&1 &\necho $! > "$OUT/vdesk.pid"\nfor _ in $(seq 100)', 1)
s = s.replace('env "$@" CLIPPER_HARNESS=1', 'setsid env "$@" CLIPPER_HARNESS=1')
s = s.replace('LP=$!\nSOCK=', 'LP=$!\necho "$LP" > "$OUT/launch.pid"\nSOCK=')
s = s.replace('SP=$(pgrep -P $LP -x clipper-shell || pgrep -f "^$B/shell/clipper-shell" | head -1)', 'SP=$LP\n[ "$(cat /proc/$SP/comm)" = clipper-shell ] || exit 1')
s = s.replace('[ -S "$SOCK" ] || { echo "no harness socket"; }', '[ -S "$SOCK" ] || { echo "no harness socket"; exit 1; }')
# Include swap, which can otherwise make heap RSS slopes misleading.
s = s.replace('local hp an', 'local hp an sw hs').replace('  echo "$1 $(date +%s) $k $n $p $hp $an"', '  sw=$(awk \'/^Swap:/{print $2}\' /proc/$SP/smaps_rollup 2>/dev/null)\n  hs=$(awk \'/\\[heap\\]/{f=1;next} /^[0-9a-f]+-/{f=0} f&&/^Swap:/{s+=$2} END{print s+0}\' /proc/$SP/smaps 2>/dev/null)\n  echo "$1 $(date +%s) $k $n $p $hp $an $sw $hs"')
# heap_swap_kib: the [heap] mapping's swapped pages; heap RSS + heap swap is the heap's footprint (12-22: zram swap)
s = s.replace('heap_rss_kib anon_kib"', 'heap_rss_kib anon_kib swap_kib heap_swap_kib"')
pathlib.Path(target).write_text(s)
PY
OUT=
cleanup() {
    [[ -n "$OUT" ]] || return 0
    local file pid
    for file in "$OUT/launch.pid" "$OUT/vdesk.pid"; do
        if [[ -f "$file" ]]; then
            pid=$(cat "$file")
            kill -TERM -- "-$pid" 2>/dev/null || true
        fi
    done
    sleep 2
    for file in "$OUT/launch.pid" "$OUT/vdesk.pid"; do
        if [[ -f "$file" ]]; then
            pid=$(cat "$file")
            kill -KILL -- "-$pid" 2>/dev/null || true
        fi
    done
}
trap cleanup EXIT
trap 'exit 130' INT TERM
for arm in off on; do
    # Both arms must begin with a fresh runtime, service, layout, and UI process.
    if [[ -e /tmp/.X97-lock || -e /tmp/.X11-unix/X97 || -e "$B/run" || -e "$B/sandbox" ]]; then
        echo "Display :97 or build state already exists; refusing to reuse" >&2
        exit 1
    fi
    OUT=$RAW/$arm
    mkdir -p "$OUT"
    # The 12-22 opt-in run used unset = off and =1 = on. Since the workaround became the default (unset = on),
    # off is =0 and on is left unset, so the "on" arm tests the default. Pass OPTIN=1 to replay the opt-in run.
    extra=()
    if [[ "${OPTIN:-}" = 1 && "$arm" = on ]]; then extra=(CLIPPER_WEBKIT_UNPARENT_WORKAROUND=1)
    elif [[ "${OPTIN:-}" != 1 && "$arm" = off ]]; then extra=(CLIPPER_WEBKIT_UNPARENT_WORKAROUND=0); fi
    sha256sum "$B/shell/clipper-shell" > "$OUT/binary.sha256"
    KEEP=1 bash "$RAW/heap-churn.sh" "$B" "$DISP" 100 "$OUT" "${extra[@]}"
    SP=$(cat "$OUT/launch.pid")
    [[ $(wc -l < "$OUT/samples.txt") = 102 ]]
    [[ $(cat /proc/$SP/comm) = clipper-shell ]]
    tr '\0' '\n' < "/proc/$SP/environ" | grep -E '^(DISPLAY|CLIPPER_WEBKIT_UNPARENT_WORKAROUND|WEBKIT_DISABLE_DMABUF_RENDERER|__EGL_VENDOR_LIBRARY_FILENAMES)=' > "$OUT/shell-env.txt"
    if [[ ${#extra[@]} -eq 0 ]]; then
        ! grep -q '^CLIPPER_WEBKIT_UNPARENT_WORKAROUND=' "$OUT/shell-env.txt"
    else
        grep -qx "${extra[0]}" "$OUT/shell-env.txt"
    fi
    # Smoke checks run after cycle 100 so they do not affect the samples.
    "${HC[@]}" windows > "$OUT/windows-after-churn.json"
    "${HC[@]}" detach SYNB 5m > "$OUT/native-detach.json"
    label=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["label"])' "$OUT/native-detach.json")
    sleep 5
    "${XD[@]}" list > "$OUT/native-before.txt"
    "${XD[@]}" close "chart ${label#chart-} " > "$OUT/native-close.txt"
    sleep 3
    "${HC[@]}" windows > "$OUT/windows-after-native-close.json"
    "${XD[@]}" list > "$OUT/native-after.txt"
    "${HC[@]}" bench main 4 > "$OUT/bench.json"
    sleep 12
    "${HC[@]}" windows > "$OUT/windows-after-bench.json"
    kill -0 "$SP"
    cp "$B/sandbox/state/clipper/"{shell-events,chart-reports}.jsonl "$OUT/"
    cp "$B/sandbox/shell.log" "$OUT/"
    echo "$arm: 100 cycles and post-churn smoke commands completed"
    cleanup
    OUT_SAVE=$OUT
    OUT=
    mv "$B/run" "$OUT_SAVE/runtime"
    mv "$B/sandbox" "$OUT_SAVE/sandbox"
    # Xvfb usually removes its lock before the cleanup grace expires.
    [[ ! -e /tmp/.X97-lock && ! -e /tmp/.X11-unix/X97 ]]
done
