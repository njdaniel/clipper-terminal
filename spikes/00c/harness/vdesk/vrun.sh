#!/usr/bin/env bash
# Run a command inside a virtual desktop started by vdesk.sh for the same <build_dir>.
B=$(realpath "$1"); shift
export DISPLAY=$(cat "$B/run/display") XDG_RUNTIME_DIR=$B/run DBUS_SESSION_BUS_ADDRESS=$(cat "$B/run/dbus.addr") \
       WEBKIT_DISABLE_DMABUF_RENDERER=1 LIBGL_ALWAYS_SOFTWARE=1 NO_AT_BRIDGE=1
if [[ -f $B/run/Xauthority ]]; then export XAUTHORITY=$B/run/Xauthority; fi
unset WAYLAND_DISPLAY
exec "$@"
