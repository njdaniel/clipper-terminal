"""Peer-credential checks for the native Unix socket (overview §4, ADR-016).

Server side: `PeerCheckedH11` drops any connection whose SO_PEERCRED UID differs from the service's own UID
before a single byte of HTTP is parsed. Client side: `NativeConnection` checks the *server's* UID the same
way, so a socket left at the path by another UID is refused too.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import struct
import time

from uvicorn.protocols.http.h11_impl import H11Protocol

from . import paths

PROTOCOL_VERSION = 1
_UCRED = struct.Struct("3i")


def peer_cred(sock: socket.socket) -> tuple[int, int, int]:
    pid, uid, gid = _UCRED.unpack(sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _UCRED.size))
    return pid, uid, gid


def _log(event: str, **kw) -> None:
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    with open(paths.state_dir() / "peer.log", "a") as f:
        f.write(json.dumps({"t": time.time(), "event": event, **kw}) + "\n")


class PeerCheckedH11(H11Protocol):
    """uvicorn HTTP protocol for the Unix socket: refuse other UIDs at connection time."""

    def connection_made(self, transport, *args, **kwargs):  # type: ignore[override]
        sock = transport.get_extra_info("socket")
        try:
            pid, uid, gid = peer_cred(sock)
        except OSError as exc:
            _log("peer_refused", reason=f"no_peercred:{exc}")
            transport.close()
            return
        if uid != os.getuid():
            _log("peer_refused", reason="wrong_uid", peer_pid=pid, peer_uid=uid, service_uid=os.getuid())
            transport.abort()
            return
        r = super().connection_made(transport, *args, **kwargs)
        # the caller's pid reaches handlers as scope["client"] = ("peer-pid", pid): the controller model needs the
        # caller's login (logins.login_of_pid), and a Unix socket has no remote address to put there anyway
        self.client = ("peer-pid", pid)
        return r


class NativeError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


class NativeConnection(http.client.HTTPConnection):
    """HTTP over the service's Unix socket, refusing a server that runs as another UID."""

    def __init__(self, path: str | None = None, timeout: float = 30):
        super().__init__("clipper", timeout=timeout)
        self._path = path or str(paths.socket_path())

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        s.settimeout(self.timeout)
        try:
            s.connect(self._path)
        except FileNotFoundError:
            s.close()
            raise NativeError("service_not_running", "no socket")
        except ConnectionRefusedError:
            s.close()
            raise NativeError("service_not_running", "stale socket: no listener")
        except PermissionError as exc:
            s.close()
            raise NativeError("permission_denied", str(exc))
        _, uid, _ = peer_cred(s)
        if uid != os.getuid():
            s.close()
            raise NativeError("wrong_uid_server", f"socket served by uid {uid}, expected {os.getuid()}")
        self.sock = s


def native_request(method: str, path: str, body: dict | None = None, headers: dict | None = None,
                   check_version: bool = True, timeout: float = 30) -> tuple[int, dict]:
    """One request over the native socket. Verifies the protocol version first unless told not to."""
    if check_version and path != "/v1/hello":
        code, hello = native_request("GET", "/v1/hello", check_version=False, timeout=timeout)
        if hello.get("protocol_version") != PROTOCOL_VERSION:
            raise NativeError("wrong_version", f"service speaks {hello.get('protocol_version')}, "
                                               f"client speaks {PROTOCOL_VERSION}")
    c = NativeConnection(timeout=timeout)
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json", **(headers or {})}
    try:
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
    except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError) as exc:
        raise NativeError("service_disconnected", f"{type(exc).__name__}: the service closed the connection")
    c.close()
    try:
        return r.status, json.loads(raw) if raw else {}
    except ValueError:
        return r.status, {"raw": raw.decode(errors="replace")}
