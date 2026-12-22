#!/usr/bin/env bash
# vdesk software rendering, not a check 10 result. Use only disposable copies.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
harness=$root/../00c/harness
runtime=${1:?webkit or cef}
display=${2:?private display :96-:99}
out=$(realpath -m "${3:?new evidence directory}")
duration=${4:-1800}
cycle=${5:-120}
[[ $runtime == cef || $runtime == webkit ]]
[[ $display =~ ^:9[6-9]$ && ! -e /tmp/.X${display#:}-lock && ! -e /tmp/.X11-unix/X${display#:} ]]
[[ ! -e $out ]]
mkdir -p "$out"
# Short socket paths; no credentials, config, cache, or existing service in this build.
build=$(mktemp -d "${TMPDIR:-/tmp}/cef2.XXXXXX")
chmod 700 "$build"
mkdir -p "$build"/{shell,run,runtimes,home,sandbox/{state/clipper,config/clipper,data,cache}}
chmod 700 "$build/run"
if [[ $runtime == webkit ]]; then
  cp --reflink=auto "$HOME/vms/clipper-0b/build-0c-vdesk/shell/clipper-shell" "$build/shell/"
  binary=$build/shell/clipper-shell
  origin=clipper://localhost
  modes=(--dmabuf "${WEBKIT_DISABLE_DMABUF_RENDERER:-1}")
else
  release=$root/.work/target/release
  cp --reflink=auto "$release"/{clipper-cef-spike,libcef.so,libvk_swiftshader.so,libvulkan.so.1,icudtl.dat,chrome_100_percent.pak,chrome_200_percent.pak,resources.pak,v8_context_snapshot.bin,vk_swiftshader_icd.json,chrome-sandbox} "$build/shell/"
  cp -a "$release/locales" "$build/shell/"
  binary=$build/shell/clipper-cef-spike
  origin=http://clipper.localhost
  modes=(--dmabuf unset)
fi
ln -s "$root/.work/service-venv" "$build/dev-venv"
printf '{"webview_origins":["%s"]}\n' "$origin" > "$build/sandbox/config/clipper/spike.json"
touch "$build/run/cef-viability-marker"
mkdir -p "$build/tmp"
export TMPDIR=$build/tmp
export HOME=$build/home DISPLAY=$display XDG_RUNTIME_DIR=$build/run XAUTHORITY=$build/run/Xauthority
export XDG_STATE_HOME=$build/sandbox/state XDG_CONFIG_HOME=$build/sandbox/config
export XDG_DATA_HOME=$build/sandbox/data XDG_CACHE_HOME=$build/sandbox/cache
# WebKit derives navigator.language from LC_ALL. "C" is an invalid BCP-47
# language tag for the chart's Intl formatter, leaving canvases blank.
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 LANGUAGE=en_US:en
export GDK_BACKEND=x11 XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=XFCE XDG_SESSION_ID=cef-comparison
export LIBGL_ALWAYS_SOFTWARE=1 NO_AT_BRIDGE=1 __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
# Mesa package naming differs across releases.
lavapipe=/usr/share/vulkan/icd.d/lvp_icd.json
[[ -r $lavapipe ]] || lavapipe=/usr/share/vulkan/icd.d/lvp_icd.x86_64.json
[[ -r $lavapipe ]]
export VK_ICD_FILENAMES=$lavapipe
export DBUS_SYSTEM_BUS_ADDRESS=unix:path=$build/run/no-system-bus VDESK_USE_XAUTH=1 PYTHONDONTWRITEBYTECODE=1
unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS SESSION_MANAGER CLIPPER_HARNESS CLIPPER_SHELL_PAGE
printf '%s\n' 'vdesk software rendering, not a check 10 result' > "$out/diagnostic.txt"
printf 'runtime=%s\nDISPLAY=%s\nbuild=%s\norigin=%s\nduration=%s\ncycle=%s\n' "$runtime" "$DISPLAY" "$build" "$origin" "$duration" "$cycle" >> "$out/diagnostic.txt"
printf 'LIBGL_ALWAYS_SOFTWARE=%s\n__EGL_VENDOR_LIBRARY_FILENAMES=%s\nVK_ICD_FILENAMES=%s\nWEBKIT_SKIA_ENABLE_CPU_RENDERING=%s\nWEBKIT_DISABLE_COMPOSITING_MODE=%s\nWEBKIT_DMABUF_RENDERER_FORCE_SHM=%s\nLANG=%s\nLC_ALL=%s\nLANGUAGE=%s\n' \
  "$LIBGL_ALWAYS_SOFTWARE" "$__EGL_VENDOR_LIBRARY_FILENAMES" "$VK_ICD_FILENAMES" \
  "${WEBKIT_SKIA_ENABLE_CPU_RENDERING:-unset}" "${WEBKIT_DISABLE_COMPOSITING_MODE:-unset}" "${WEBKIT_DMABUF_RENDERER_FORCE_SHM:-unset}" "$LANG" "$LC_ALL" "$LANGUAGE" >> "$out/diagnostic.txt"
# vdesk starts and owns the private bus; join it after readiness.
exec bash -s -- "$root" "$harness" "$build" "$binary" "$runtime" "$out" "$duration" "$cycle" "${modes[@]}" > "$out/session.log" 2>&1 <<'INNER'
set -euo pipefail
root=$1 harness=$2 build=$3 binary=$4 runtime=$5 out=$6 duration=$7 cycle=$8
shift 8
vp= sp= hp=
cleanup() {
  for pid in "$hp" "$sp"; do
    [[ -z $pid ]] || kill -TERM "$pid" 2>/dev/null || true
  done
  for pid in "$hp" "$sp"; do
    [[ -z $pid ]] || wait "$pid" 2>/dev/null || true
  done
  if [[ -n $vp ]]; then
    kill -TERM -- "-$vp" 2>/dev/null || true
    wait "$vp" 2>/dev/null || true
  fi
  for filename in chart-reports.jsonl webview-headers.log shell-events.jsonl; do
    [[ ! -f $XDG_STATE_HOME/clipper/$filename ]] || cp "$XDG_STATE_HOME/clipper/$filename" "$out/"
  done
  [[ ! -f $build/service.log ]] || cp "$build/service.log" "$out/"
  [[ ! -f $build/shell.log ]] || cp "$build/shell.log" "$out/"
  [[ ! -f $build/xvfb.log ]] || cp "$build/xvfb.log" "$out/"
  [[ ! -f $build/xfwm4.log ]] || cp "$build/xfwm4.log" "$out/"
  while IFS= read -r log; do cp "$log" "$out/cef.log"; done < <(find "$XDG_CACHE_HOME" -name cef.log -type f)
  if [[ $runtime == cef ]]; then
    while IFS= read -r log; do cp "$log" "$out/chrome_debug.log"; done < <(find "$XDG_CACHE_HOME" -name chrome_debug.log -type f)
    python3 - "$XDG_CACHE_HOME" "$out/permission-scope.json" <<'PY_SCOPE'
import json, pathlib, sys
rows = []
for p in pathlib.Path(sys.argv[1]).rglob("Preferences"):
    try:
        content = json.loads(p.read_text()).get("profile", {}).get("content_settings", {})
        rows.append({"profile": p.parent.name, "exceptions": {k: v for k, v in content.get("exceptions", {}).items()
                     if k in ("loopback_network", "local_network", "local_network_access")},
                     "defaults": {k: v for k, v in content.get("default_content_setting_values", {}).items()
                     if k in ("loopback_network", "local_network", "local_network_access")}})
    except (OSError, ValueError):
        continue
pathlib.Path(sys.argv[2]).write_text(json.dumps(rows, indent=2) + "\n")
PY_SCOPE
  fi
  printf 'Owned service and vdesk stopped. Private build retained at %s\n' "$build" >> "$out/diagnostic.txt"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
setsid "$harness/vdesk/vdesk.sh" "$build" "$DISPLAY" > "$out/vdesk.log" 2>&1 & vp=$!
for _ in $(seq 100); do grep -q '^vdesk ready on ' "$out/vdesk.log" && break; kill -0 "$vp"; sleep .1; done
grep -q '^vdesk ready on ' "$out/vdesk.log"
export DBUS_SESSION_BUS_ADDRESS=$(cat "$build/run/dbus.addr")
xdpyinfo > "$out/xdpyinfo.txt"
# Explicit runtime discovery isolation, even if installed packages exist on the host.
PYTHONPATH="$root/../00b/src" "$build/dev-venv/bin/python" -B -c '
import os
from pathlib import Path
from clipper_spike import paths, service
paths.RUNTIMES_ROOT = Path(os.environ["XDG_RUNTIME_DIR"]).parent / "runtimes"
raise SystemExit(service.main())
' > "$build/service.log" 2>&1 & sp=$!
for _ in $(seq 100); do [[ -S $XDG_RUNTIME_DIR/clipper/service.sock ]] && break; kill -0 "$sp"; sleep .1; done
[[ -S $XDG_RUNTIME_DIR/clipper/service.sock ]]
echo "$sp" > "$build/sandbox/service.pid"
export LD_LIBRARY_PATH="$build/shell"
# The shell is exec'd directly with the service already up; no activation of host services.
if [[ $duration == perf ]]; then
  [[ $runtime == cef ]] || { echo "perf diagnostic is scoped to the CEF copy" >&2; exit 1; }
  perf_status=0
  python3 -I "$harness/perf.py" "$build" --runtime cef --vdesk-diagnostic --out "$out" --launches 1 \
    --bench-runs 1 --bench-seconds 10 --timeout 60 --launch-cmd "$binary" --shell-exe "$binary" > "$out/driver.log" 2>&1 || perf_status=$?
  service_status=0
  python3 -I "$root/verify-loopback.py" > "$out/service-negative-checks.json" || service_status=$?
  exit "$((perf_status != 0 || service_status != 0))"
fi
python3 -I "$harness/soak.py" "$build" --runtime "$runtime" --out "$out" --duration "$duration" --cycle "$cycle" \
  --interval 10 --settle 20 --idle 20 --bench-seconds 20 --backtests-per-cycle 0 --no-paper \
  --vdesk-diagnostic --window-churn-only --launch-cmd "$binary" --shell-exe "$binary" --service-pid "$sp" \
  --report-args="--cycle $cycle --warmup 300 --level-window 60 --final-window 120" "$@" > "$out/driver.log" 2>&1 & hp=$!
# Capture chart and native process evidence without any display input. Wait for the persistent chart report.
reports=$XDG_STATE_HOME/clipper/chart-reports.jsonl
for _ in $(seq 30); do
  if [[ -f $reports ]] && grep -q '"window":"chart-1"' "$reports"; then break; fi
  kill -0 "$hp" 2>/dev/null || break
  sleep 1
done
if [[ -S $XDG_RUNTIME_DIR/clipper/harness.sock ]]; then
  python3 -I "$harness/hctl.py" windows > "$out/windows.json" || true
  stat -c '%a %U %n' "$XDG_RUNTIME_DIR/clipper/harness.sock" > "$out/harness-mode.txt"
fi
if [[ -f $reports ]]; then
  shellpid=$(python3 -c 'import json,sys; print(json.loads(open(sys.argv[1]).readline())["shell_pid"])' "$reports")
  python3 "$root/process-evidence.py" "$shellpid" > "$out/processes.txt" || true
fi
import -window root "$out/screenshot.png" 2>/dev/null || true
if wait "$hp"; then
  hp=
else
  code=$?; hp=; exit "$code"
fi
INNER
