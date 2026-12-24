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
LIVE_BUS="unix:path=/run/user/$(id -u)/bus"
# Start our own session bus with DISPLAY and XDG_RUNTIME_DIR already private, so services it activates (the
# accessibility bus launcher in particular) bind sockets under $B/run, never the maintainer's /run/user/<uid>/at-spi
# (an earlier version let a vdesk a11y bus take over the session's at-spi/bus_1 socket).
# The inner pass is recognised by a per-launch token, not by a marker a caller could inherit, and it refuses to run
# on the bus it was started from or on the user's session bus (fail closed on misconfiguration).
if [ "${VDESK_INNER:-}" != "${VDESK_TOKEN:-unset}-inner" ] || [ -z "${VDESK_TOKEN:-}" ]; then
  mkdir -p "$B/run" && chmod 700 "$B/run"
  export VDESK_OUTER_BUS=${DBUS_SESSION_BUS_ADDRESS:-none} VDESK_TOKEN=$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')
  export DISPLAY=$DISP XDG_RUNTIME_DIR=$B/run VDESK_INNER=$VDESK_TOKEN-inner; unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS
  exec dbus-run-session -- "$0" "$@"
fi
case "${DBUS_SESSION_BUS_ADDRESS:-}" in
  ""|"$VDESK_OUTER_BUS"|"$LIVE_BUS"|*"/run/user/$(id -u)/bus"*)
    echo "vdesk: refusing: not on a private bus (${DBUS_SESSION_BUS_ADDRESS:-none})" >&2; exit 1 ;;
esac
if [ -e "/tmp/.X${DISP#:}-lock" ]; then echo "display $DISP is already in use (a vdesk left running?)" >&2; exit 1; fi
PP= WP= XP=
trap 'kill $PP $WP $XP 2>/dev/null; rm -f "$B/run/dbus.addr" "$B/run/display"' EXIT
trap 'exit 143' TERM INT
mkdir -p "$B/run" && chmod 700 "$B/run"
export DISPLAY=$DISP XDG_RUNTIME_DIR=$B/run VDESK_LIVE_BUS=$LIVE_BUS
unset WAYLAND_DISPLAY
echo "$DBUS_SESSION_BUS_ADDRESS" > "$B/run/dbus.addr"; echo "$DISP" > "$B/run/display"
# Own the desktop portal name before anything else is on the bus, so GtkApplication startup does not block ~25 s on
# portal activation. About 1 start in 4 (12-22) the stub spun on the CPU and never wrote a line or joined the bus,
# for reasons not yet found (standalone, 28 of 28 starts worked); so give each try 10 s and make up to 3.
start_stub() {
  GIO_USE_VFS=local GSETTINGS_BACKEND=memory /usr/bin/python3 -I "$(dirname "$(realpath "$0")")/portal-stub.py" \
    >> "$B/portal-stub.log" 2>&1 & PP=$!
}
: > "$B/portal-stub.log"
for try in 1 2 3; do
  echo "vdesk: portal stub try $try" >> "$B/portal-stub.log"
  start_stub
  for _ in $(seq 100); do grep -q 'owns' "$B/portal-stub.log" 2>/dev/null && break; kill -0 $PP 2>/dev/null || break; sleep 0.1; done
  grep -q 'owns' "$B/portal-stub.log" && break
  if kill -0 $PP 2>/dev/null; then
    echo "vdesk: try $try: no name after 10 s; state $(awk '{print $3}' /proc/$PP/stat 2>/dev/null)" >> "$B/portal-stub.log"
    kill -KILL $PP 2>/dev/null; wait $PP 2>/dev/null
  else wait $PP; echo "vdesk: try $try: stub exited $?" >> "$B/portal-stub.log"; fi
done
if ! grep -q 'owns' "$B/portal-stub.log"; then
  echo "vdesk: portal stub failed: $(tr '\n' ' ' < "$B/portal-stub.log")" >&2; exit 1
fi
Xvfb "$DISP" -screen 0 2560x1440x24 +extension RANDR -nolisten tcp > "$B/xvfb.log" 2>&1 & XP=$!
for _ in $(seq 50); do [ -e "/tmp/.X11-unix/X${DISP#:}" ] && break; sleep 0.1; done
[ -e "/tmp/.X11-unix/X${DISP#:}" ] && kill -0 $XP 2>/dev/null || { echo "vdesk: Xvfb did not start on $DISP" >&2; exit 1; }
xfwm4 --compositor=off > "$B/xfwm4.log" 2>&1 & WP=$!
echo "vdesk ready on $DISP"
wait $XP
