#!/usr/bin/env bash
# Proof 0C: record the run environment as JSON (stdout). No hostnames, serials or monitor make/model.
#   spikes/00c/harness/env.sh [shell_binary] > env.json
# Reads only: package versions, kernel, GPU/driver, cosmic-randr, xrandr, Vulkan device list, display env flags.
set -uo pipefail
SHELL_BIN=${1:-}
exec python3 -I - "$SHELL_BIN" <<'PY'
import json, os, re, subprocess, sys, hashlib, platform, time
def run(*cmd):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired): return ""
def pkg(name):
    out = sorted(set(run("dpkg-query", "-W", "-f=${Version}\\n", name).split()))   # multi-arch prints one per arch
    return out[0] if len(out) == 1 else (out or None)
ansi = re.compile(r"\x1b\[[0-9;]*m")
def cosmic_outputs():
    outs, cur = [], None
    for line in ansi.sub("", run("cosmic-randr", "list")).splitlines():
        m = re.match(r"^(\S+) \((enabled|disabled)\)", line)
        if m:
            cur = {"connector": m.group(1), "enabled": m.group(2) == "enabled"}; outs.append(cur); continue
        if cur is None: continue
        s = line.strip()
        for key in ("Position", "Scale", "Transform", "Xwayland primary", "Adaptive Sync"):
            if s.startswith(key + ":"):
                cur[key.lower().replace(" ", "_")] = s.split(":", 1)[1].strip()
        if "(current)" in s:
            m = re.match(r"(\d+x\d+) @ +([\d.]+) Hz", s)
            if m: cur["mode"], cur["refresh_hz"] = m.group(1), float(m.group(2))
    return outs
gpu = run("nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader").strip().splitlines()
vk = [l.split("=", 1)[1].strip() for l in run("vulkaninfo", "--summary").splitlines() if "deviceName" in l]
os_rel = dict(l.split("=", 1) for l in open("/etc/os-release").read().splitlines() if "=" in l)
shell = sys.argv[1] or None
env = {
    "recorded": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    "os": os_rel.get("PRETTY_NAME", "").strip('"'), "kernel": platform.release(),
    "packages": {n: pkg(n) for n in ("cosmic-comp", "xwayland", "libwebkit2gtk-4.1-0", "libgtk-3-0t64", "mesa-vulkan-drivers",
                                       "clipper", "systemd", "libsqlite3-0")},
    "installed_clipper_runtimes": sorted(l.split()[0] for l in run("dpkg-query", "-W", "clipper-runtime-*").splitlines() if l.split()[1:]),
    "nvidia": gpu, "vulkan_devices": vk,
    "gpus_pci": [l.split(": ", 1)[1] for l in run("lspci").splitlines() if re.search(r"VGA|3D controller", l)],
    "outputs": cosmic_outputs(),
    "xrandr_monitors": run("xrandr", "--listmonitors").strip().splitlines()[1:],
    "session": {k: os.environ.get(k) for k in ("XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP", "DISPLAY", "WAYLAND_DISPLAY",
                                               "GDK_BACKEND", "WEBKIT_DISABLE_DMABUF_RENDERER", "CLIPPER_GDK_BACKEND")},
    "cpu": next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), None),
    "mem_total_kib": int(next(l.split()[1] for l in open("/proc/meminfo") if l.startswith("MemTotal"))),
    # swap changes what PSS means (pages swapped out leave PSS): memreport judges PSS + SwapPss
    "swap": {"swappiness": (open("/proc/sys/vm/swappiness").read().strip() if os.path.exists("/proc/sys/vm/swappiness") else None),
             "devices": [l.split()[:2] for l in open("/proc/swaps").read().splitlines()[1:]],
             "swap_total_kib": int(next(l.split()[1] for l in open("/proc/meminfo") if l.startswith("SwapTotal"))),
             "swap_free_kib": int(next(l.split()[1] for l in open("/proc/meminfo") if l.startswith("SwapFree")))},
}
if shell:
    env["shell_binary"] = {"path": shell, "sha256": hashlib.sha256(open(shell, "rb").read()).hexdigest()}
json.dump(env, sys.stdout, indent=1); print()
PY
