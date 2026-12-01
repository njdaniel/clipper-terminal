"""Filesystem layout (overview §4, §7). All paths are absolute and per user, except the runtimes."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

RUNTIMES_ROOT = Path("/opt/clipper")
PACKAGE_DEFAULT = Path("/usr/lib/clipper/default-runtime")


def _xdg(var: str, fallback: str) -> Path:
    v = os.environ.get(var)
    return Path(v) if v else Path.home() / fallback


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / "clipper"


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "clipper"


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "clipper"


def run_dir() -> Path:
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(rt) / "clipper"


def socket_path() -> Path:
    return run_dir() / "service.sock"


def runtime_state_file() -> Path:
    return state_dir() / "runtime.json"


def this_runtime() -> str:
    """The runtime version this interpreter belongs to: /opt/clipper/<v>/venv -> <v>."""
    p = Path(sys.prefix).resolve()
    if p.parent.parent == RUNTIMES_ROOT and p.name == "venv":
        return p.parent.name
    return "dev"


def installed_runtimes() -> list[str]:
    """Complete runtime installs: each has RUNTIME.json written last by the package."""
    out = []
    if RUNTIMES_ROOT.is_dir():
        for d in RUNTIMES_ROOT.iterdir():
            if (d / "RUNTIME.json").is_file() and (d / "venv/bin/python").exists():
                out.append(d.name)
    return sorted(out, key=version_key)


def version_key(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else x for x in v.split("."))


def read_active() -> str | None:
    try:
        return json.loads(runtime_state_file().read_text())["active"]
    except (OSError, ValueError, KeyError):
        return None


def write_active(version: str, previous: str | None, reason: str) -> None:
    """Atomic replace of the runtime state file (write, fsync, rename, fsync dir)."""
    import time

    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".runtime.json.{os.getpid()}"
    body = json.dumps({"active": version, "previous": previous, "reason": reason,
                       "activated_at": time.time()}).encode()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
    try:
        os.write(fd, body)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, runtime_state_file())
    dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def prefix_users(version: str) -> list[dict]:
    """Processes (readable by this user) that execute or map /opt/clipper/<version>/."""
    prefix = str(RUNTIMES_ROOT / version) + "/"
    users, unreadable = [], 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            exe = ""
        hit = exe.startswith(prefix)
        if not hit:
            try:
                with open(f"/proc/{pid}/maps") as f:
                    hit = any(prefix in line for line in f)
            except PermissionError:
                unreadable += 1
                continue
            except OSError:
                continue
        if hit:
            try:
                cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace").strip()
            except OSError:
                cmd = "?"
            users.append({"pid": int(pid), "exe": exe, "cmd": cmd[:200]})
    return users
