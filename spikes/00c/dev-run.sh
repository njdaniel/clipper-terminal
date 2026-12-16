#!/usr/bin/env bash
# Proof 0C: run the chart workspace from source on the workstation, before any packaging (no install, no sudo).
#   spikes/00c/dev-run.sh [build_dir]      (default ~/vms/clipper-0b/build-0c)
# Needs <build_dir>/shell/clipper-shell (spikes/00b/build/build-shell22.sh <build_dir>) and <build_dir>/dev-venv
# (uv venv + spikes/00b/pkg/runtime/requirements.lock). Service and shell state go to <build_dir>/sandbox, not ~/.
# CLIPPER_NO_SHELL=1 starts only the service (for spikes/00c/dev-browser.py).
# Extra environment is passed through, e.g. CLIPPER_SHELL_PAGE=probe, WEBKIT_DISABLE_DMABUF_RENDERER=1.
# The shell always runs under XWayland (GDK_BACKEND=x11, D7), whatever the session sets (Pop!_OS sets
# GDK_BACKEND=wayland,x11). CLIPPER_GDK_BACKEND=wayland selects native Wayland, diagnostic only (check 11).
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
B=$(realpath "${1:-$HOME/vms/clipper-0b/build-0c}")
SB="$B/sandbox"
mkdir -p "$SB/state" "$SB/data" "$SB/config"
export XDG_STATE_HOME="$SB/state" XDG_DATA_HOME="$SB/data" XDG_CONFIG_HOME="$SB/config"
SOCK="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/clipper/service.sock"

if [[ -S "$SOCK" ]] && pgrep -u "$(id -u)" -f 'clipper_spike.service' >/dev/null; then
  echo "using the running dev service"
else
  PYTHONPATH="$REPO/spikes/00b/src" nohup "$B/dev-venv/bin/python" -I -c \
    'import sys; sys.path.insert(0, sys.argv[1]); from clipper_spike.service import main; sys.exit(main())' \
    "$REPO/spikes/00b/src" > "$SB/service.log" 2>&1 &
  echo $! > "$SB/service.pid"
  echo "service pid $! (log $SB/service.log)"
  for _ in $(seq 1 50); do [[ -S "$SOCK" ]] && break; sleep 0.2; done
  [[ -S "$SOCK" ]] || { echo "service did not start; see $SB/service.log" >&2; exit 1; }
fi
if [[ -n "${CLIPPER_NO_SHELL:-}" ]]; then echo "CLIPPER_NO_SHELL set: service only (for dev-browser.py)"; exit 0; fi
echo "shell log: $SB/shell.log; reports: $SB/state/clipper/chart-reports.jsonl; stop with spikes/00c/dev-stop.sh"
GDK_BACKEND="${CLIPPER_GDK_BACKEND:-x11}" exec "$B/shell/clipper-shell" > "$SB/shell.log" 2>&1
