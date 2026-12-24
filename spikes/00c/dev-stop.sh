#!/usr/bin/env bash
# Proof 0C: stop the from-source shell and dev service started by dev-run.sh (closing the window only hides it).
set -uo pipefail
B=$(realpath "${1:-$HOME/vms/clipper-0b/build-0c}")
pkill -u "$(id -u)" -x clipper-shell && echo "shell stopped"
if [[ -f "$B/sandbox/service.pid" ]] && pid=$(cat "$B/sandbox/service.pid") && kill "$pid" 2>/dev/null; then
  for _ in $(seq 1 50); do kill -0 "$pid" 2>/dev/null || break; sleep 0.2; done   # wait, so a restart can't race it
  echo "service stopped"; rm -f "$B/sandbox/service.pid"
fi
exit 0
