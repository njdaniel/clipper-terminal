"""`clipper` CLI for the proof 0B spike. Talks to the service only over the Unix socket.

  clipper status | jobs | job start [--seconds N] | service start
  clipper runtime info | list | prune [--yes]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

from . import __version__, paths


def call(method: str, path: str, body: dict | None = None):
    import httpx

    transport = httpx.HTTPTransport(uds=str(paths.socket_path()))
    with httpx.Client(transport=transport, base_url="http://clipper", timeout=30) as c:
        r = c.request(method, path, json=body)
        return r.status_code, r.json()


def out(obj) -> None:
    print(json.dumps(obj, indent=1, default=str))


def runtime_info() -> dict:
    import os

    return {"code_version": __version__, "runtime": paths.this_runtime(), "sys_executable": sys.executable,
            "sys_prefix": sys.prefix, "sys_base_prefix": sys.base_prefix,
            "exe": os.readlink("/proc/self/exe"), "state_file_active": paths.read_active()}


def prune(yes: bool) -> int:
    active = paths.read_active()
    report = []
    rc = 0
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
    sub.add_parser("status")
    sub.add_parser("jobs")
    job = sub.add_parser("job").add_subparsers(dest="sub", required=True)
    js = job.add_parser("start")
    js.add_argument("--seconds", type=float, default=60)
    svc = sub.add_parser("service").add_subparsers(dest="sub", required=True)
    svc.add_parser("start")
    rt = sub.add_parser("runtime").add_subparsers(dest="sub", required=True)
    rt.add_parser("info")
    rt.add_parser("list")
    pr = rt.add_parser("prune")
    pr.add_argument("--yes", action="store_true")
    a = ap.parse_args()

    if a.cmd == "status":
        code, body = call("GET", "/v1/status")
    elif a.cmd == "jobs":
        code, body = call("GET", "/v1/jobs")
    elif a.cmd == "job":
        code, body = call("POST", "/v1/jobs", {"seconds": a.seconds})
    elif a.cmd == "service":
        r = subprocess.run(["systemctl", "--user", "start", "clipper.service"])
        return r.returncode
    elif a.sub == "info":
        out(runtime_info())
        return 0
    elif a.sub == "list":
        out([{"runtime": v, "active": v == paths.read_active(), "in_use_by": paths.prefix_users(v)}
             for v in paths.installed_runtimes()])
        return 0
    else:
        return prune(a.yes)
    out({"http_status": code, "body": body})
    return 0 if code < 400 else 1


if __name__ == "__main__":
    sys.exit(main())
