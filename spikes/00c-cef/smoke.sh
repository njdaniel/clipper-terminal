#!/usr/bin/env bash
# One chart render only, on an authenticated private :90–:99 Xvfb display.
set -euo pipefail
cd "$(dirname "$0")"
root=$PWD
binary=$root/.work/target/release/clipper-cef-spike
[[ -x "$binary" ]] || { echo 'Build the release binary first.' >&2; exit 1; }

if [[ ${1:-} != --inner ]]; then
  display=${1:-:99}
  [[ $display =~ ^:9[0-9]$ ]] || { echo 'Use a private :90–:99 display.' >&2; exit 1; }
  [[ ! -e /tmp/.X${display#:}-lock && ! -e /tmp/.X11-unix/X${display#:} ]] || { echo "Display $display is occupied." >&2; exit 1; }
  run=$(mktemp -d "$root/.work/rXXX")
  export XDG_RUNTIME_DIR=$run XDG_STATE_HOME=$run/state XDG_DATA_HOME=$run/data XDG_CONFIG_HOME=$run/config XDG_CACHE_HOME=$run/cache
  export XAUTHORITY=$run/Xauthority DISPLAY=$display GDK_BACKEND=x11 XDG_SESSION_TYPE=x11 XDG_SESSION_ID=cef-viability
  export LIBGL_ALWAYS_SOFTWARE=1 NO_AT_BRIDGE=1 PYTHONDONTWRITEBYTECODE=1 XDG_CURRENT_DESKTOP=XFCE
  # Avoid probing the NVIDIA EGL vendor in the software-only virtual display.
  export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
  unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS SESSION_MANAGER CLIPPER_HARNESS CLIPPER_SHELL_PAGE
  # A private session bus, and no access to the host's system bus from the test service.
  export DBUS_SYSTEM_BUS_ADDRESS="unix:path=$run/no-system-bus"
  mkdir -p "$XDG_STATE_HOME/clipper" "$XDG_CONFIG_HOME/clipper" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$run/runtimes" "$run/home"
  touch "$run/cef-viability-marker"
  printf '%s\n' "$display" > "$run/display"
  printf '%s\n' '{"webview_origins":["http://clipper.localhost"]}' > "$XDG_CONFIG_HOME/clipper/spike.json"
  touch "$XAUTHORITY"
  xauth -f "$XAUTHORITY" add "$display" MIT-MAGIC-COOKIE-1 "$(mcookie)"
  export CEF_SPIKE_EVIDENCE="$root/evidence/smoke-$(date -u +%Y%m%dT%H%M%SZ)"
  mkdir "$CEF_SPIKE_EVIDENCE"
  printf 'Smoke evidence: %s\n' "$CEF_SPIKE_EVIDENCE"
  exec env HOME="$run/home" dbus-run-session -- "$root/smoke.sh" --inner > "$CEF_SPIKE_EVIDENCE/session.log" 2>&1
fi

[[ $DISPLAY =~ ^:9[0-9]$ && -f $XDG_RUNTIME_DIR/cef-viability-marker && -z ${WAYLAND_DISPLAY:-} ]]
out=$CEF_SPIKE_EVIDENCE
xp= wp= sp= bp=
cleanup() {
  if [[ -n $bp ]]; then
    kill -TERM -- "-$bp" 2>/dev/null || true
    wait "$bp" 2>/dev/null || true
  fi
  for pid in "$sp" "$wp" "$xp"; do
    [[ -z $pid ]] || kill -TERM "$pid" 2>/dev/null || true
  done
  for pid in "$sp" "$wp" "$xp"; do
    [[ -z $pid ]] || wait "$pid" 2>/dev/null || true
  done
  for filename in chart-reports.jsonl webview-headers.log; do
    [[ ! -f $XDG_STATE_HOME/clipper/$filename ]] || cp "$XDG_STATE_HOME/clipper/$filename" "$out/"
  done
  printf 'Owned process cleanup complete\n' >> "$out/result.txt"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
printf 'DISPLAY=%s\nXDG_RUNTIME_DIR=%s\nGDK_BACKEND=%s\nLIBGL_ALWAYS_SOFTWARE=%s\nNO_AT_BRIDGE=%s\n' \
  "$DISPLAY" "$XDG_RUNTIME_DIR" "$GDK_BACKEND" "$LIBGL_ALWAYS_SOFTWARE" "$NO_AT_BRIDGE" > "$out/environment.txt"
printf "__EGL_VENDOR_LIBRARY_FILENAMES=%s\n" "$__EGL_VENDOR_LIBRARY_FILENAMES" >> "$out/environment.txt"
Xvfb "$DISPLAY" -screen 0 1440x900x24 +extension RANDR -nolisten tcp -auth "$XAUTHORITY" > "$out/xvfb.log" 2>&1 & xp=$!
for _ in $(seq 50); do xdpyinfo > /dev/null 2>&1 && break; sleep .1; done
kill -0 "$xp"
xdpyinfo > "$out/xdpyinfo.txt"
xfwm4 --compositor=off > "$out/xfwm4.log" 2>&1 & wp=$!
# Run the actual base service from source, with fresh data and its runtime discovery confined to an empty directory.
# No worker/job/paper operations in this smoke. -B prevents bytecode writes in 00B.
PYTHONPATH="$root/../00b/src" "$root/.work/service-venv/bin/python" -B -c '
import os
from pathlib import Path
from clipper_spike import paths, service
paths.RUNTIMES_ROOT = Path(os.environ["XDG_RUNTIME_DIR"]) / "runtimes"
raise SystemExit(service.main())
' > "$out/service.log" 2>&1 & sp=$!
for _ in $(seq 100); do [[ -S $XDG_RUNTIME_DIR/clipper/service.sock ]] && break; kill -0 "$sp"; sleep .1; done
[[ -S $XDG_RUNTIME_DIR/clipper/service.sock ]] || { echo 'Private service unavailable' > "$out/result.txt"; exit 1; }
# The CEF runtime requires an enabled sandbox. No command-line sandbox or GPU overrides.
LD_LIBRARY_PATH="$(dirname "$binary")" setsid "$binary" > "$out/shell.log" 2>&1 & bp=$!
printf 'Xvfb PID=%s\nWM PID=%s\nservice PID=%s\nshell PID=%s\n' "$xp" "$wp" "$sp" "$bp" >> "$out/environment.txt"
reports=$XDG_STATE_HOME/clipper/chart-reports.jsonl
rendered=0
prompt_seen=0
for _ in $(seq 120); do
  kill -0 "$bp" 2>/dev/null || break
  if [[ -f $reports ]] && grep -q '"kind":"first_chart"' "$reports"; then rendered=1; break; fi
  # Capture the initial prompt for inspection. A reviewer may acknowledge only
  # the CEF origin's own loopback prompt by creating the marker in this evidence directory.
  if [[ $prompt_seen == 0 ]] && (( _ >= 8 )); then
    if xwininfo -root -tree | grep -F 'Clipper (0C CEF viability)' > /dev/null; then
      import -window root "$out/before-loopback-permission.png" 2>/dev/null || true
      prompt_seen=1
    fi
  fi
  if [[ $prompt_seen == 1 && -f $out/allow-loopback-prompt ]]; then
    # Coordinates are relative to the identified Clipper window. Only use the
    # marker after inspecting before-loopback-permission.png for the actual prompt.
    "$root/.work/service-venv/bin/python" -B "$root/../00c/harness/vdesk/xdrive.py" click 'Clipper (0C CEF viability)' 311 162 > "$out/prompt-action.txt" 2>&1
    prompt_seen=2
  fi
  sleep .5
done
# Read only this Xvfb and the app's own descendants.
xwininfo -root -tree > "$out/windows.txt" 2>&1 || true
import -window root "$out/screenshot.png" > "$out/screenshot.log" 2>&1 || true
python3 "$root/process-evidence.py" "$bp" > "$out/processes.txt"
if [[ -f $XDG_CACHE_HOME/com.whalesback.clipper.cefviability/cef/cef.log ]]; then
  cp "$XDG_CACHE_HOME/com.whalesback.clipper.cefviability/cef/cef.log" "$out/cef.log"
fi
if [[ $rendered == 1 ]]; then
  echo 'first_chart received; inspect screenshot and sandbox process evidence' > "$out/result.txt"
else
  echo 'FAIL: first_chart not received within smoke window' > "$out/result.txt"
  exit 1
fi
