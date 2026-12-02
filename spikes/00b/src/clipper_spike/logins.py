"""Login sessions (logind) for the controller model and the logout drain (overview §4 "Logout of the controller's
login", §7 "Controller"; D24; proof 0B check 8).

* **Which login is a caller in?** A controller is a human principal bound to a logind session. The service finds
  the caller's login from the peer process (SO_PEERCRED pid on the native socket):
  1. its **audit session ID** (/proc/<pid>/sessionid), when that names a live logind session of this user. With
     audit enabled, logind uses the audit session ID as the session ID, and it is inherited by every descendant
     of the login, whatever cgroup the process is moved to. This covers SSH and VT logins and terminals in them.
  2. otherwise the **display server** the process uses: its WAYLAND_DISPLAY (or DISPLAY) socket's SO_PEERCRED pid
     is the compositor, whose audit session is the graphical login. Finding M4-1: on COSMIC, apps started from the
     launcher, the dock or a desktop terminal run as transient services of the *user manager* (audit session 1,
     cgroup user@<uid>.service/app.slice), so neither the audit session nor the cgroup names the graphical login.
  3. otherwise the caller has no login (a user service, an MCP server started by an AI client): it can view and
     prepare, never control.
  A same-user process can still claim another login (by setting its display variables); that stays inside the
  accepted same-user threat model (D2). The point is correct attribution for honest clients.
* **Session state** comes from sd-login (libsystemd, through ctypes: no D-Bus library in the runtime):
  `active`, `online`, `closing`, or None when the session is gone.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import select
import socket
import struct

_UNSET_AUDIT = "4294967295"
_sd = None
_libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)


def _lib():
    global _sd
    if _sd is None:
        _sd = ctypes.CDLL("libsystemd.so.0", use_errno=True)
        _sd.sd_session_get_state.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_char_p)]
        _sd.sd_session_get_uid.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint32)]
        _sd.sd_session_get_class.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_char_p)]
        _sd.sd_login_monitor_new.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
        _sd.sd_login_monitor_get_fd.argtypes = [ctypes.c_void_p]
        _sd.sd_login_monitor_flush.argtypes = [ctypes.c_void_p]
    return _sd


ENXIO = 6
GONE_ERRNOS = (ENXIO, 2)   # ENXIO: no such session; ENOENT: its state file is gone


def _get_str(fn, sid: str) -> tuple[int, str | None]:
    out = ctypes.c_char_p()
    r = fn(sid.encode(), ctypes.byref(out))
    if r < 0 or not out.value:
        return r, None
    v = out.value.decode()
    _libc.free(out)
    return r, v


def session_state(sid: str | None) -> str | None:
    """'active' | 'online' | 'closing'; None when logind no longer knows the session; 'error:<errno>' for any other
    failure, which callers must NOT read as a logout (Codex review: a transient error is not a disappearance)."""
    if not sid:
        return None
    r, v = _get_str(_lib().sd_session_get_state, sid)
    if v is not None:
        return v
    return None if -r in GONE_ERRNOS else f"error:{-r}"


def logged_out(state: str | None) -> bool:
    return state is None or state == "closing"


def session_uid(sid: str) -> int | None:
    uid = ctypes.c_uint32()
    return uid.value if _lib().sd_session_get_uid(sid.encode(), ctypes.byref(uid)) >= 0 else None


def session_class(sid: str) -> str | None:
    return _get_str(_lib().sd_session_get_class, sid)[1]


def audit_session(pid: int) -> str | None:
    try:
        v = open(f"/proc/{pid}/sessionid").read().strip()
    except OSError:
        return None
    return None if v in ("", _UNSET_AUDIT) else v


def _own_login(sid: str | None) -> bool:
    return bool(sid) and session_uid(sid) == os.getuid() and session_class(sid) in ("user", "user-early")


def _environ(pid: int) -> dict:
    try:
        raw = open(f"/proc/{pid}/environ", "rb").read()
    except OSError:
        return {}
    return dict(kv.split("=", 1) for kv in raw.decode(errors="replace").split("\0") if "=" in kv)


def _display_socket(env: dict) -> list[tuple[str, str]]:
    out = []
    w = env.get("WAYLAND_DISPLAY")
    if w:
        rd = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        out.append((f"WAYLAND_DISPLAY={w}", w if w.startswith("/") else os.path.join(rd, w)))
    d = env.get("DISPLAY")
    if d and d.startswith(":"):
        out.append((f"DISPLAY={d}", f"/tmp/.X11-unix/X{d[1:].split('.')[0]}"))
    return out


def server_pid(path: str) -> tuple[int, int] | None:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    s.settimeout(1)
    try:
        s.connect(path)
        pid, uid, _ = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return pid, uid
    except OSError:
        return None
    finally:
        s.close()


def login_of_pid(pid: int) -> dict:
    """{"login": sid | None, "via": ..., "state": ...} for the process `pid` (see the module docstring)."""
    a = audit_session(pid)
    if _own_login(a):
        return {"login": a, "via": "audit_session", "state": session_state(a), "pid": pid}
    for label, path in _display_socket(_environ(pid)):
        srv = server_pid(path)
        if not srv or srv[1] != os.getuid():
            continue
        sa = audit_session(srv[0])
        if _own_login(sa):
            return {"login": sa, "via": f"display:{label}", "display_server_pid": srv[0],
                    "state": session_state(sa), "pid": pid, "audit_session": a}
    return {"login": None, "via": "none", "audit_session": a, "pid": pid}


def my_login() -> dict:
    return login_of_pid(os.getpid())


class Monitor:
    """sd-login change notification (inotify on logind's session state): wait() returns early on any session
    change, so a watcher sees `closing` within milliseconds; the timeout is the polling fallback."""

    def __init__(self):
        self.m = ctypes.c_void_p()
        self.fd = None
        try:
            if _lib().sd_login_monitor_new(b"session", ctypes.byref(self.m)) >= 0:
                self.fd = _lib().sd_login_monitor_get_fd(self.m)
        except OSError:
            self.fd = None

    def wait(self, timeout: float) -> None:
        if self.fd is None or self.fd < 0:
            select.select([], [], [], timeout)
            return
        r, _, _ = select.select([self.fd], [], [], timeout)
        if r:
            _lib().sd_login_monitor_flush(self.m)
