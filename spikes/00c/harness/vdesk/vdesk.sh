#!/usr/bin/env bash
# Proof 0C harness development: a private virtual desktop (Xvfb + xfwm4) with its own D-Bus session and runtime dir,
# so the shell can be driven with synthetic input without touching the maintainer's session. No GPU: its numbers
# never count as results.
#   spikes/00c/harness/vdesk/vdesk.sh <build_dir> [display, default :90]   (runs until killed; starts its own bus)
#   Stop it with: kill -- -<pgid of this script> (Xvfb, xfwm4, the private bus and anything it activated).
#   spikes/00c/harness/vdesk/vrun.sh <build_dir> <command...>                                 (run inside it)
# <build_dir> needs shell/clipper-shell and dev-venv like spikes/00c/dev-run.sh; its sandbox/ and run/ are private.
set -uo pipefail
B=$(realpath "$1"); DISP=${2:-:90}
# Start our own session bus with DISPLAY and XDG_RUNTIME_DIR already private, so services it activates (the
# accessibility bus launcher in particular) bind sockets under $B/run, never the maintainer's /run/user/<uid>/at-spi
# (an earlier version let a vdesk a11y bus take over the session's at-spi/bus_1 socket).
if [ -z "${VDESK_INNER:-}" ]; then
  mkdir -p "$B/run" && chmod 700 "$B/run"
  export DISPLAY=$DISP XDG_RUNTIME_DIR=$B/run VDESK_INNER=1; unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS
  exec dbus-run-session -- "$0" "$@"
fi
if [ -e "/tmp/.X${DISP#:}-lock" ]; then echo "display $DISP is already in use (a vdesk left running?)" >&2; exit 1; fi
mkdir -p "$B/run" && chmod 700 "$B/run"
export DISPLAY=$DISP XDG_RUNTIME_DIR=$B/run
unset WAYLAND_DISPLAY
echo "$DBUS_SESSION_BUS_ADDRESS" > "$B/run/dbus.addr"; echo "$DISP" > "$B/run/display"
Xvfb "$DISP" -screen 0 2560x1440x24 +extension RANDR -nolisten tcp > "$B/xvfb.log" 2>&1 & XP=$!
for _ in $(seq 50); do [ -e "/tmp/.X11-unix/X${DISP#:}" ] && break; sleep 0.1; done
xfwm4 --compositor=off > "$B/xfwm4.log" 2>&1 & WP=$!
# Own the desktop portal name so GtkApplication startup does not block ~25 s on portal activation.
/usr/bin/python3 -I "$(dirname "$(realpath "$0")")/portal-stub.py" > "$B/portal-stub.log" 2>&1 & PP=$!
trap 'kill $PP $WP $XP 2>/dev/null' EXIT TERM INT
echo "vdesk ready on $DISP"
wait $XP
