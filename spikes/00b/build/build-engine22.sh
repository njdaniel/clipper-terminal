#!/usr/bin/env bash
# Proof 0B M1: rebuild 0A's restricted NautilusTrader wheel on the Ubuntu 22.04 base (0A deviation 2).
#   ./build-engine22.sh <out_dir>
# Runs 0A's build_engine.sh UNCHANGED from a copy (so 0A's committed evidence is not overwritten), inside
# the clipper-0b-build22 image. Build-host paths are remapped through the target-triple rustflags, which cargo
# JOINS with the engine's own [target.cfg] rustflags (an env RUSTFLAGS would replace them). Results: <out_dir>/engine/dist/*.whl and <out_dir>/evidence/build/.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
OUT=$(realpath "$1"); mkdir -p "$OUT"
docker run --rm \
  -v "$REPO":/src:ro -v "$OUT":/work \
  -v clipper0b-cargo-registry:/opt/cargo/registry -v clipper0b-uv-cache:/cache/uv \
  -e CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS="--remap-path-prefix=/opt/cargo/registry/src=/cargo-registry --remap-path-prefix=/opt/cargo/git/checkouts=/cargo-git --remap-path-prefix=/work/engine/nt-build=/nautilus_trader" \
  clipper-0b-build22 bash -euo pipefail -c '
    git config --global --add safe.directory /work/engine/nt-build   # checkout is chowned to the host user
    rm -rf /work/engine-scripts && mkdir -p /work/engine-scripts
    cp -r /src/spikes/00a/build /work/engine-scripts/build
    /work/engine-scripts/build/build_engine.sh /work/engine
    rm -rf /work/evidence && mkdir -p /work/evidence && mv /work/engine-scripts/evidence/build /work/evidence/build
    chown -R '"$(id -u):$(id -g)"' /work'
