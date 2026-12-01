#!/usr/bin/env bash
# Cut or restore the 0B guest's only network link at run time (offline install tests, check 5.3).
#   ./net.sh off|on|status
set -euo pipefail
NAME=${NAME:-clipper-0b}
CONN=qemu:///session
case "$1" in
  off|on) virsh -c "$CONN" qemu-monitor-command "$NAME" --hmp "set_link n0 $1" ;;
  status) virsh -c "$CONN" qemu-monitor-command "$NAME" --hmp "info network" ;;
  *) echo "usage: $0 off|on|status" >&2; exit 2 ;;
esac
