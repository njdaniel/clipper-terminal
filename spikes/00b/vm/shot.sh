#!/usr/bin/env bash
# Capture the clipper-0b console as PNG.   ./shot.sh <out.png>
set -euo pipefail
out=$(realpath "$1"); tmp=$(mktemp --suffix=.ppm)
virsh -c qemu:///session screenshot clipper-0b "$tmp" >/dev/null
uv run -q --with pillow python -c "import sys; from PIL import Image; Image.open(sys.argv[1]).save(sys.argv[2])" "$tmp" "$out"
rm -f "$tmp"
