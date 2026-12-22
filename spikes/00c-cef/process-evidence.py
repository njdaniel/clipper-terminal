"""Capture only the dedicated shell PID and its descendants."""
import sys
from pathlib import Path


def visit(pid, depth=0):
    proc = Path("/proc") / str(pid)
    try:
        cmd = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        status = (proc / "status").read_text().splitlines()
    except OSError as exc:
        print(f"{pid}: {exc}")
        return
    indent = "  " * depth
    print(f"{indent}{pid} {cmd}")
    for line in status:
        if line.startswith(("Name:", "PPid:", "NSpid:", "Uid:", "CapEff:", "NoNewPrivs:", "Seccomp:", "Seccomp_filters:")):
            print(f"{indent}  {line}")
    for name in ("user", "pid", "net"):
        try:
            print(f"{indent}  {name} namespace: {(proc / 'ns' / name).readlink()}")
        except OSError as exc:
            print(f"{indent}  {name} namespace: {exc}")
    # Only explicit rendering controls, never the full environment.
    flags = {"LIBGL_ALWAYS_SOFTWARE", "WEBKIT_DISABLE_DMABUF_RENDERER", "WEBKIT_SKIA_ENABLE_CPU_RENDERING",
             "WEBKIT_DISABLE_COMPOSITING_MODE", "WEBKIT_DMABUF_RENDERER_FORCE_SHM",
             "__EGL_VENDOR_LIBRARY_FILENAMES", "VK_ICD_FILENAMES", "LANG", "LC_ALL", "LANGUAGE"}
    try:
        env = dict(item.split("=", 1) for item in (proc / "environ").read_bytes().decode(errors="replace").split("\0") if "=" in item)
        print(f"{indent}  rendering flags: " + ", ".join(f"{name}={env[name]}" for name in sorted(flags & env.keys())))
    except OSError:
        pass
    devices = set()
    for fd in (proc / "fd").glob("*"):
        try:
            target = str(fd.readlink())
            if target.startswith(("/dev/dri/", "/dev/nvidia")):
                devices.add(target)
        except OSError:
            pass
    print(f"{indent}  GPU device FDs: {', '.join(sorted(devices)) or 'none observed'}")
    threads = set()
    for task in (proc / "task").glob("*/comm"):
        try:
            threads.add(task.read_text().strip())
        except OSError:
            pass
    print(f"{indent}  threads: {', '.join(sorted(threads))}")
    children = set()
    for task in (proc / "task").glob("*/children"):
        try:
            children.update(map(int, task.read_text().split()))
        except OSError:
            pass
    for child in sorted(children):
        visit(child, depth + 1)


visit(int(sys.argv[1]))
