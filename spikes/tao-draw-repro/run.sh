#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
work="$PWD/.work"
harness="$PWD/../00c/harness/vdesk"
desktop=/home/nick/vms/clipper-0b/build-0c-taorepro
mkdir -p "$work/bin" "$work/results"

build() {
    export CARGO_TARGET_DIR="$work/build"
    if [[ -d "$work/sysroot" ]]; then
        multiarch=$(dpkg-architecture -qDEB_HOST_MULTIARCH)
        export PKG_CONFIG_PATH="$work/sysroot/usr/lib/$multiarch/pkgconfig:$work/sysroot/usr/share/pkgconfig"
        export PKG_CONFIG_SYSROOT_DIR="$work/sysroot"
    fi
    cargo build --release --locked
    cp "$CARGO_TARGET_DIR/release/tao-draw-repro" "$work/bin/unpatched"
    # Checksum from Cargo.lock verifies the exact source used for the patch.
    crate="$work/tao-0.37.3.crate"
    if [[ ! -f "$crate" ]]; then
        curl -fsSL https://static.crates.io/crates/tao/tao-0.37.3.crate -o "$crate"
    fi
    checksum=$(awk '/^name = "tao"$/{found=1} found && /^checksum = /{gsub(/"/,"",$3); print $3; exit}' Cargo.lock)
    printf '%s  %s\n' "$checksum" "$crate" | sha256sum -c -
    local variants=(patched)
    if [[ "${1:-}" == diagnostic ]]; then
        variants+=(diag-unpatched diag-patched)
    fi
    for variant in "${variants[@]}"; do
        # Prepare a fresh local copy, leaving the registry copy intact.
        local dest="$work/$variant"
        mkdir -p "$dest"
        tar -xzf "$crate" -C "$dest"
        if [[ "$variant" != diag-unpatched ]]; then
            patch -d "$dest/tao-0.37.3" -p1 < drain-draws.patch
        fi
        if [[ "$variant" == diag-* ]]; then
            patch -d "$dest/tao-0.37.3" -p1 < queue-len.patch
        fi
        cp Cargo.toml Cargo.lock "$dest/"
        ln -sfn ../../src "$dest/src"
        printf '\n[patch.crates-io]\ntao = { path = "tao-0.37.3" }\n' >> "$dest/Cargo.toml"
        cargo build --release --offline --manifest-path "$dest/Cargo.toml"
        cp "$CARGO_TARGET_DIR/release/tao-draw-repro" "$work/bin/$variant"
    done
}

stop_desktop() {
    kill -TERM -- "-$desk_pid" 2>/dev/null || true
    wait "$desk_pid" 2>/dev/null || true
    # Let Xvfb finish its own socket and lock-file cleanup.
    for _ in $(seq 50); do
        if [[ ! -e /tmp/.X98-lock && ! -e /tmp/.X11-unix/X98 ]]; then break; fi
        sleep 0.1
    done
    # dbus-run-session may die before the harness's own EXIT trap runs.
    if [[ $(cat "$desktop/run/display" 2>/dev/null || true) == :98 ]]; then
        unlink "$desktop/run/display" 2>/dev/null || true
        unlink "$desktop/run/dbus.addr" 2>/dev/null || true
    fi
}

start_desktop() {
    # Never attach to an existing display or reuse an active harness directory.
    if [[ -e /tmp/.X98-lock || -e /tmp/.X11-unix/X98 || -e "$desktop/run/display" ]]; then
        echo "Refusing to start: :98 or the dedicated harness directory is in use" >&2
        exit 1
    fi
    LIBGL_ALWAYS_SOFTWARE=1 __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json setsid "$harness/vdesk.sh" "$desktop" :98 > "$work/vdesk.log" 2>&1 &
    desk_pid=$!
    trap stop_desktop EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    for _ in $(seq 100); do
        if grep -q 'vdesk ready on :98' "$work/vdesk.log"; then
            return
        fi
        kill -0 "$desk_pid" 2>/dev/null || break
        sleep 0.1
    done
    cat "$work/vdesk.log" >&2
    exit 1
}

run_one() {
    local variant=$1 flow=$2 seconds=$3 pace=$4 requests=$5
    [[ "$variant" == unpatched || "$variant" == patched || "$variant" == diag-unpatched || "$variant" == diag-patched ]]
    [[ "$flow" == poll || "$flow" == wait ]]
    [[ -x "$work/bin/$variant" ]]
    [[ $(cat "$desktop/run/display") == :98 ]]
    local label="$variant-$flow-${seconds}s-${pace}ms-${requests}req"
    echo "Running $label" >&2
    # The timeout is a watchdog in case Tao stops dispatching entirely.
    "$harness/vrun.sh" "$desktop" env GDK_BACKEND=x11 timeout "$((seconds + 30))" \
        "$work/bin/$variant" "$flow" "$seconds" "$pace" "$requests" \
        2> "$work/results/$label.stderr" | tee "$work/results/$label.csv"
}

case "${1:-}" in
    build)
        build "${2:-}"
        ;;
    run)
        start_desktop
        run_one "$2" "$3" "${4:-310}" "${5:-0}" "${6:-0}"
        ;;
    matrix|diag-matrix)
        start_desktop
        variants=(unpatched patched)
        if [[ "$1" == diag-matrix ]]; then variants=(diag-unpatched diag-patched); fi
        for variant in "${variants[@]}"; do
            for flow in poll wait; do
                run_one "$variant" "$flow" "${2:-310}" "${3:-0}" "${4:-0}"
            done
        done
        ;;
    *)
        echo "Usage: $0 build [diagnostic] | run VARIANT poll|wait [seconds] [pace_ms] [requests_per_tick] | matrix|diag-matrix [seconds] [pace_ms] [requests_per_tick]" >&2
        exit 2
        ;;
esac
