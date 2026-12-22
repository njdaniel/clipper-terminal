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
    children = set()
    for task in (proc / "task").glob("*/children"):
        try:
            children.update(map(int, task.read_text().split()))
        except OSError:
            pass
    for child in sorted(children):
        visit(child, depth + 1)


visit(int(sys.argv[1]))
