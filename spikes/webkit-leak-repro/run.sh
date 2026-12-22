#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
# SPDX-License-Identifier: AGPL-3.0-or-later
# Run from any directory. Requires this checkout's private vdesk harness.
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
HERE=$PWD
WORK=$HERE/.work
HARNESS=$HERE/../00c/harness/vdesk
BUILD_DIR=${1:-/home/nick/vms/clipper-0b/build-0c-wkrepro}
HT=${HEAPTRACK_ROOT:-/home/nick/tmp/claude-1000/s/885464975381/scratchpad/heaptrack-dl/root}
DEBUG_FILE=${WEBKIT_DEBUG_FILE:-/home/nick/tmp/claude-1000/s/885464975381/scratchpad/wk-dbg/x/usr/lib/debug/.build-id/7e/3b2f005c987eea7abf5c2dbd6e2c997ad9057e.debug}
mkdir -p "$WORK/debs" "$WORK/root"

# Use exactly the versions present on the test host. Nothing is installed.
packages=(
    libwebkit2gtk-4.1-dev=2.52.6-0ubuntu0.24.04.2
    libgtk-3-dev=3.24.41-4ubuntu1.3
    gir1.2-webkit2-4.1=2.52.6-0ubuntu0.24.04.2
    libjavascriptcoregtk-4.1-dev=2.52.6-0ubuntu0.24.04.2
    gir1.2-javascriptcoregtk-4.1=2.52.6-0ubuntu0.24.04.2
    libsoup-3.0-dev=3.4.4-5ubuntu0.11
    gir1.2-soup-3.0=3.4.4-5ubuntu0.11
    libatk1.0-dev=2.58.1-1pop1~1763772815~24.04~4c8203d
    libpango1.0-dev=1.52.1+ds-1build1
    libcairo2-dev=1.18.0-3build1
    libharfbuzz-dev=8.3.0-2ubuntu0.1
    libepoxy-dev=1.5.10-1build1
    libgdk-pixbuf-2.0-dev=2.42.10+dfsg-3ubuntu3.3
)
for spec in "${packages[@]}"; do
    package=${spec%=*}
    version=${spec#*=}
    deb=${package}_${version}_amd64.deb
    if [[ ! -f "$WORK/debs/$deb" ]]; then
        if ! (cd "$WORK/debs" && apt-get download "$spec"); then
            # Superseded by 3.4 in the live apt index on the test host.
            (cd "$WORK/debs" && curl -fL -o "$deb" \
                "https://launchpad.net/ubuntu/+archive/primary/+files/$deb")
        fi
    fi
    [[ $(dpkg-deb -f "$WORK/debs/$deb" Version) == "$version" ]]
    dpkg-deb -x "$WORK/debs/$deb" "$WORK/root"
done

# The extracted .so symlinks have no local targets. Link directly to the
# installed SONAMEs and use the already installed GLib headers/pkg-config.
includes=()
for dir in "$WORK/root/usr/include/"*; do
    includes+=(-I"$dir")
done
read -ra glib_cflags <<< "$(pkg-config --cflags gio-2.0)"
read -ra glib_libs <<< "$(pkg-config --libs gio-2.0)"
gcc -g -O2 -Wall -Wextra -Werror "${includes[@]}" \
    "${glib_cflags[@]}" repro.c -o "$WORK/repro" \
    -l:libwebkit2gtk-4.1.so.0 -l:libgtk-3.so.0 "${glib_libs[@]}"

OUT=$(mktemp -d "$WORK/run.XXXXXX")
echo "Results: $OUT"
ldd "$WORK/repro" > "$OUT/ldd.txt"
# Restrict EGL to Mesa; NVIDIA's EGL crashed Xvfb in this environment.
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
export LIBGL_ALWAYS_SOFTWARE=1
# Keep all test processes on the private display and bus. Only terminate the
# process group started by this script. Never attach to an existing display.
desk=
cleanup() {
    if [[ -n "$desk" ]]; then
        kill -- -"$desk" 2>/dev/null || true
        wait "$desk" 2>/dev/null || true
        desk=
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for attempt in 1 2; do
    [[ ! -e /tmp/.X96-lock && ! -e /tmp/.X11-unix/X96 ]]
    setsid "$HARNESS/vdesk.sh" "$BUILD_DIR" :96 > "$OUT/vdesk-$attempt.log" 2>&1 &
    desk=$!
    for ((i=0; i<100; ++i)); do
        if rg -q '^vdesk ready on :96$' "$OUT/vdesk-$attempt.log"; then break; fi
        kill -0 "$desk" 2>/dev/null || break
        sleep 0.1
    done
    if rg -q '^vdesk ready on :96$' "$OUT/vdesk-$attempt.log"; then break; fi
    cleanup
    sleep 1
done
rg -q '^vdesk ready on :96$' "$OUT/vdesk-$attempt.log"
[[ $(cat "$BUILD_DIR/run/display") == :96 ]]
vrun=("$HARNESS/vrun.sh" "$BUILD_DIR")
for n in 20 200; do
    echo "Unprofiled run: $n windows"
    "${vrun[@]}" "$WORK/repro" "$n" "$OUT/plain-$n.maps" \
        > "$OUT/plain-$n.csv" 2> "$OUT/plain-$n.log"
done
for n in 20 200; do
    echo "Heaptrack run: $n windows"
    "${vrun[@]}" "$HT/usr/bin/heaptrack" --record-only -o "$OUT/ht-$n" \
        "$WORK/repro" "$n" "$OUT/ht-$n.maps" > "$OUT/ht-$n.log" 2>&1
    rg '^(cycle,|[0-9]+,)' "$OUT/ht-$n.log" > "$OUT/ht-$n.csv"
done
for n in 20 200; do
    [[ $(wc -l < "$OUT/plain-$n.csv") == $((n + 2)) ]]
    [[ $(wc -l < "$OUT/ht-$n.csv") == $((n + 2)) ]]
    rg -q "After final settle: views [0-9]+/$n, windows [0-9]+/$n" "$OUT/plain-$n.log"
    rg -q "After final settle: views [0-9]+/$n, windows [0-9]+/$n" "$OUT/ht-$n.log"
    LD_LIBRARY_PATH="$HT/usr/lib/x86_64-linux-gnu" "$HT/usr/bin/heaptrack_print" \
        -f "$OUT/ht-$n.zst" -l 1 -a 0 -p 0 -T 0 > "$OUT/ht-$n.txt"
done
LD_LIBRARY_PATH="$HT/usr/lib/x86_64-linux-gnu" "$HT/usr/bin/heaptrack_print" \
    -f "$OUT/ht-200.zst" -d "$OUT/ht-20.zst" -l 1 -a 0 -p 0 -T 0 > "$OUT/diff.txt"
cleanup
trap - EXIT
if [[ -r "$DEBUG_FILE" ]]; then
    runtime=$(awk '/libwebkit2gtk-4.1.so.0 =>/ {print $3}' "$OUT/ldd.txt")
    runtime_id=$(readelf -n "$runtime" | awk '/Build ID:/ {print $3}')
    debug_id=$(readelf -n "$DEBUG_FILE" | awk '/Build ID:/ {print $3}')
    if [[ -z "$runtime_id" || "$runtime_id" != "$debug_id" ]]; then
        echo "WebKit debug file does not match the installed runtime" >&2
        exit 1
    fi
    "$HERE/attribute.py" "$DEBUG_FILE" "$OUT/ht-20.zst" "$OUT/ht-20.maps" \
        "$OUT/ht-200.zst" "$OUT/ht-200.maps" > "$OUT/attribution.tsv"
fi
echo "Complete: $OUT"
