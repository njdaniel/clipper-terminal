"""Proof 0B spike service (check 5 scope): FastAPI gateway on the user's Unix socket, a launcher that
starts workers as transient systemd user units pinned to the active runtime by absolute path, and runtime
activation behind an admission fence (D23, overview §4).

Activation: when a newer complete runtime is installed under /opt/clipper and no job is running, the
service closes admission (the fence), re-checks that nothing is running, writes the runtime state file,
runs `systemctl --user daemon-reload`, and exits with status 75. clipper.service has
RestartForceExitStatus=75, and its launcher resolves the runtime from the state file, so the service comes
back on the new runtime. Every step is appended to <state>/fence.log (JSON lines).
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import __version__, paths

EXIT_REEXEC = 75
RUNNING_STATES = {"active", "activating", "deactivating", "reloading"}

app = FastAPI(title="clipper-spike", version=__version__)
_admission = threading.Lock()
_state = {"admission": "open", "pending_runtime": None, "started": time.time()}
_server: uvicorn.Server | None = None


def log_fence(event: str, **kw) -> None:
    rec = {"t": time.time(), "event": event, "runtime": paths.this_runtime(), "pid": os.getpid(), **kw}
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    with open(paths.state_dir() / "fence.log", "a") as f:
        f.write(json.dumps(rec) + "\n")
        f.flush()
        os.fsync(f.fileno())


def db() -> sqlite3.Connection:
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(paths.state_dir() / "app.db", isolation_level=None, timeout=10)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=FULL")
    c.execute("""CREATE TABLE IF NOT EXISTS launch_intents(
        job_id TEXT PRIMARY KEY, unit TEXT NOT NULL, runtime TEXT NOT NULL, exec_start TEXT NOT NULL,
        state TEXT NOT NULL, invocation_id TEXT, created REAL NOT NULL)""")
    return c


def unit_show(unit: str) -> dict:
    r = subprocess.run(["systemctl", "--user", "show", unit, "-p", "ActiveState,SubState,InvocationID,MainPID"],
                       capture_output=True, text=True)
    return dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)


def running_jobs() -> list[dict]:
    out = []
    with db() as c:
        for job_id, unit, runtime, state in c.execute(
                "SELECT job_id, unit, runtime, state FROM launch_intents WHERE state != 'ended'"):
            s = unit_show(unit)
            if s.get("ActiveState") in RUNNING_STATES:
                out.append({"job_id": job_id, "unit": unit, "runtime": runtime, **s})
            else:
                c.execute("UPDATE launch_intents SET state='ended' WHERE job_id=?", (job_id,))
    return out


def fence_hold_seconds() -> float:
    try:
        return float(json.loads((paths.config_dir() / "spike.json").read_text()).get("fence_hold_seconds", 0))
    except (OSError, ValueError):
        return 0.0


class JobRequest(BaseModel):
    seconds: float = 60


@app.get("/v1/status")
def status():
    return {"code_version": __version__, "runtime": paths.this_runtime(), "pid": os.getpid(),
            "sys_executable": sys.executable, "sys_prefix": sys.prefix, "sys_base_prefix": sys.base_prefix,
            "state_file_active": paths.read_active(), "installed_runtimes": paths.installed_runtimes(),
            "admission": _state["admission"], "pending_runtime": _state["pending_runtime"],
            "jobs_running": running_jobs()}


@app.post("/v1/jobs")
def start_job(req: JobRequest):
    with _admission:
        if _state["admission"] != "open":
            log_fence("admission_refused", reason="fenced")
            return JSONResponse(status_code=503, content={"error": "admission_fenced", "retryable": True,
                                                          "pending_runtime": _state["pending_runtime"]})
        runtime = paths.this_runtime()
        python = str(paths.RUNTIMES_ROOT / runtime / "venv/bin/python")
        job_id = uuid.uuid4().hex[:12]
        unit = f"clipper-job-{job_id}.service"
        exec_start = [python, "-I", "-m", "clipper_spike.worker", job_id, str(req.seconds)]
        with db() as c:
            c.execute("INSERT INTO launch_intents VALUES (?,?,?,?,?,?,?)",
                      (job_id, unit, runtime, json.dumps(exec_start), "starting", None, time.time()))
        r = subprocess.run(["systemd-run", "--user", "--collect", f"--unit={unit}",
                            "--property=TimeoutStopSec=30", "--", *exec_start], capture_output=True, text=True)
        if r.returncode != 0:
            with db() as c:
                c.execute("UPDATE launch_intents SET state='ended' WHERE job_id=?", (job_id,))
            return JSONResponse(status_code=500, content={"error": "launch_failed", "detail": r.stderr[-500:]})
        s = unit_show(unit)
        with db() as c:
            c.execute("UPDATE launch_intents SET state='running', invocation_id=? WHERE job_id=?",
                      (s.get("InvocationID"), job_id))
        log_fence("job_started", job_id=job_id, unit=unit, job_runtime=runtime)
        return {"job_id": job_id, "unit": unit, "runtime": runtime, "exec_start": exec_start, **s}


@app.get("/v1/jobs")
def list_jobs():
    with db() as c:
        rows = c.execute("SELECT job_id, unit, runtime, exec_start, state, invocation_id, created "
                         "FROM launch_intents ORDER BY created").fetchall()
    keys = ["job_id", "unit", "runtime", "exec_start", "state", "invocation_id", "created"]
    return [dict(zip(keys, r)) | {"unit_state": unit_show(r[1])} for r in rows]


def activation_loop() -> None:
    me = paths.this_runtime()
    while True:
        time.sleep(2)
        installed = paths.installed_runtimes()
        newest = installed[-1] if installed else None
        if newest is None or newest == me or paths.version_key(newest) < paths.version_key(me):
            continue
        if _state["pending_runtime"] != newest:
            _state["pending_runtime"] = newest
            log_fence("activation_pending", candidate=newest, active=me)
        if running_jobs():
            continue
        with _admission:                       # close admission, then re-check under the fence
            _state["admission"] = "fenced"
            log_fence("fence_closed", candidate=newest)
        hold = fence_hold_seconds()
        if hold:
            log_fence("fence_hold", seconds=hold)
            time.sleep(hold)
        if running_jobs():                      # something slipped in before the fence: back off
            with _admission:
                _state["admission"] = "open"
            log_fence("fence_reopened", reason="job_running")
            continue
        paths.write_active(newest, previous=me, reason="activation")
        log_fence("state_file_written", active=newest, previous=me)
        r = subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True)
        log_fence("daemon_reload", returncode=r.returncode, stderr=r.stderr[-300:])
        log_fence("reexec", exit_status=EXIT_REEXEC)
        if _server is not None:
            _server.should_exit = True
        return


def main() -> int:
    global _server
    rd = paths.run_dir()
    rd.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(rd, 0o700)
    lock_fd = os.open(rd / "service.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another clipper service holds the lock", file=sys.stderr)
        return 1
    sock = paths.socket_path()
    if sock.exists():                            # we hold the lock, so any socket file is stale
        sock.unlink()
    for d in (paths.data_dir(), paths.config_dir(), paths.state_dir()):
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
    if paths.read_active() is None:
        paths.write_active(paths.this_runtime(), previous=None, reason="first_start")
    log_fence("service_started", code_version=__version__)
    threading.Thread(target=activation_loop, daemon=True).start()
    config = uvicorn.Config(app, uds=str(sock), log_level="warning", access_log=False)
    _server = uvicorn.Server(config)
    os.umask(0o077)
    _server.run()
    reexec = paths.read_active() != paths.this_runtime()
    return EXIT_REEXEC if reexec else 0


if __name__ == "__main__":
    sys.exit(main())
