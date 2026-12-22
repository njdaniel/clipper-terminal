#!/usr/bin/env bash
# Proof 0B M1: build the Tauri shell on the Ubuntu 22.04 base. Uses Cargo.lock from the repo when present
# (--locked); otherwise generates one and copies it to <out_dir>/shell/Cargo.lock for committing.
#   ./build-shell22.sh <out_dir>
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
SHELL_SRC=/home/nick/tmp/claude-1000/s/885464975381/scratchpad/tao-patch/shell
OUT=$(realpath "$1"); mkdir -p "$OUT/shell"
docker run --rm \
  -v "$SHELL_SRC":/src:ro -v "$OUT/shell":/work \
  -v clipper0b-cargo-registry:/opt/cargo/registry \
  clipper-0b-build22 bash -euo pipefail -c '
    rm -rf /work/src-copy && cp -r /src /work/src-copy && cd /work/src-copy
    LOCKED=   # Cargo.lock from the repo pins existing versions; new direct deps are added to it
    START=$(date +%s)
    # no build-host paths in the binary: map the registry and source roots to neutral labels
    export RUSTFLAGS="--remap-path-prefix=/opt/cargo/registry/src=/cargo-registry --remap-path-prefix=/work/src-copy=/clipper-shell"
    CARGO_TARGET_DIR=/work/target cargo build --release $LOCKED --features custom-protocol 2>&1 | tail -3
    echo "build_seconds=$(( $(date +%s) - START ))" > /work/build-duration.txt
    cp Cargo.lock /work/Cargo.lock
    cp /work/target/release/clipper-shell /work/clipper-shell
    { rustc --version; cargo --version; cargo tree --locked -e normal --depth 1 2>/dev/null | head -20;
      dpkg-query -W -f="libwebkit2gtk-4.1-dev \${Version}\n" libwebkit2gtk-4.1-dev; } > /work/toolchain.txt
    sha256sum /work/clipper-shell | sed "s#/work/##" > /work/clipper-shell.sha256
    chown -R '"$(id -u):$(id -g)"' /work'
