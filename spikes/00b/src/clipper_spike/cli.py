"""`clipper` CLI for the proof 0B spike. Talks to the service only over the Unix socket (never TCP), checks
the server's UID and the protocol version on every call.

  clipper status | jobs | job start [--seconds N] | service start | service stop [--yes] | hello
  clipper sessions | session start [--seconds N] [--fault F] [--no-launch] | session launch ID [--fault F]
  clipper session end ID
  clipper runtime info | list | prune [--yes]
  clipper mcp grant --client NAME --scopes a,b | rotate --client NAME [--grace S] | revoke --client NAME | grants
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

from . import __version__, paths
from .peer import PROTOCOL_VERSION, NativeError, native_request


def out(obj) -> None:
    print(json.dumps(obj, indent=1, default=str))


def runtime_info() -> dict:
    return {"code_version": __version__, "runtime": paths.this_runtime(), "sys_executable": sys.executable,
            "sys_prefix": sys.prefix, "sys_base_prefix": sys.base_prefix,
            "exe": os.readlink("/proc/self/exe"), "state_file_active": paths.read_active()}


def grant_file(client: str):
    return paths.config_dir() / "grants" / f"{client}.token"


def write_token(client: str, token: str) -> str:
    """0600 token file, written atomically; the token never appears in argv, logs or host config (§3)."""
    f = grant_file(client)
    f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(token)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, f)
    return str(f)


def prune(yes: bool) -> int:
    active = paths.read_active()
    report, rc = [], 0
    for v in paths.installed_runtimes():
        users = paths.prefix_users(v)
        entry = {"runtime": v, "active": v == active, "in_use_by": users}
        if v == active or users:
            entry["action"] = "kept"
        elif not yes:
            entry["action"] = "would_remove"
        else:
            r = subprocess.run(["sudo", "apt-get", "purge", "-y", f"clipper-runtime-{v}"],
                               capture_output=True, text=True)
            entry["action"] = "removed" if r.returncode == 0 else "remove_failed"
            entry["apt_tail"] = (r.stdout + r.stderr)[-800:]
            rc |= r.returncode != 0
        report.append(entry)
    out(report)
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(prog="clipper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "jobs", "hello"):
        sub.add_parser(name)
    job = sub.add_parser("job").add_subparsers(dest="sub", required=True)
    job.add_parser("start").add_argument("--seconds", type=float, default=60)
    svc = sub.add_parser("service").add_subparsers(dest="sub", required=True)
    svc.add_parser("start")
    svc.add_parser("stop").add_argument("--yes", action="store_true")
    sub.add_parser("sessions")
    ses = sub.add_parser("session").add_subparsers(dest="sub", required=True)
    ss = ses.add_parser("start")
    ss.add_argument("--seconds", type=float, default=600)
    ss.add_argument("--fault", default="")
    ss.add_argument("--no-launch", action="store_true")
    sl = ses.add_parser("launch")
    sl.add_argument("session")
    sl.add_argument("--fault", default="")
    ses.add_parser("end").add_argument("session")
    rt = sub.add_parser("runtime").add_subparsers(dest="sub", required=True)
    rt.add_parser("info")
    rt.add_parser("list")
    rt.add_parser("prune").add_argument("--yes", action="store_true")
    mcp = sub.add_parser("mcp").add_subparsers(dest="sub", required=True)
    g = mcp.add_parser("grant")
    g.add_argument("--client", required=True)
    g.add_argument("--scopes", required=True)
    r = mcp.add_parser("rotate")
    r.add_argument("--client", required=True)
    r.add_argument("--grace", type=float, default=10)
    mcp.add_parser("revoke").add_argument("--client", required=True)
    mcp.add_parser("grants")
    a = ap.parse_args()

    try:
        if a.cmd == "hello":
            code, body = native_request("GET", "/v1/hello", check_version=False)
            body["client_protocol_version"] = PROTOCOL_VERSION
        elif a.cmd == "status":
            code, body = native_request("GET", "/v1/status")
        elif a.cmd == "jobs":
            code, body = native_request("GET", "/v1/jobs")
        elif a.cmd == "job":
            code, body = native_request("POST", "/v1/jobs", {"seconds": a.seconds})
        elif a.cmd == "service" and a.sub == "start":
            return subprocess.run(["systemctl", "--user", "start", "clipper.service"]).returncode
        elif a.cmd == "service":
            if not a.yes:
                if not sys.stdin.isatty() or input("Stop the Clipper service? Running work is drained. [y/N] ") != "y":
                    out({"stop": "not confirmed"})
                    return 1
            code, body = native_request("POST", "/v1/service/drain", {}, timeout=300)
        elif a.cmd == "sessions":
            code, body = native_request("GET", "/v1/sessions")
        elif a.cmd == "session":
            if a.sub == "start":
                code, body = native_request("POST", "/v1/sessions", {"seconds": a.seconds, "fault": a.fault,
                                                                     "launch": not a.no_launch})
            elif a.sub == "launch":
                code, body = native_request("POST", f"/v1/sessions/{a.session}/launch", {"fault": a.fault})
            else:
                code, body = native_request("POST", f"/v1/sessions/{a.session}/end", {}, timeout=60)
        elif a.cmd == "runtime":
            if a.sub == "info":
                out(runtime_info())
                return 0
            if a.sub == "list":
                out([{"runtime": v, "active": v == paths.read_active(), "in_use_by": paths.prefix_users(v)}
                     for v in paths.installed_runtimes()])
                return 0
            return prune(a.yes)
        else:  # mcp grants
            if a.sub == "grant":
                code, body = native_request("POST", "/v1/grants",
                                            {"client": a.client, "scopes": [s for s in a.scopes.split(",") if s]})
                if code == 200:
                    body["token_file"] = write_token(a.client, body.pop("token"))
            elif a.sub == "rotate":
                code, body = native_request("POST", f"/v1/grants/{a.client}/rotate", {"grace_seconds": a.grace})
                if code == 200:
                    body["token_file"] = write_token(a.client, body.pop("token"))
            elif a.sub == "revoke":
                code, body = native_request("DELETE", f"/v1/grants/{a.client}")
                if code == 200:
                    grant_file(a.client).unlink(missing_ok=True)
            else:
                code, body = native_request("GET", "/v1/grants")
    except NativeError as e:
        out({"error": e.code, "detail": e.detail})
        return 3
    out({"http_status": code, "body": body})
    return 0 if code < 400 else 1


if __name__ == "__main__":
    sys.exit(main())
