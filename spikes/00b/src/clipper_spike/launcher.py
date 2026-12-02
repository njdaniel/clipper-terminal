"""Worker launcher for paper sessions (overview §3 "Worker launcher", §4 lifecycle, §7 "Lease and fencing").

* **Launch.** A session is created with its lease file (O_EXCL; inode and nonce recorded) and its journal, before
  launch. The launcher then records a launch intent `starting` (session, generation, unit, pinned runtime, boot
  ID), starts the worker as a transient user unit by absolute runtime path, and records the unit's InvocationID.
  The intent becomes `running` once the journal holds the intent's generation (the worker has the lease). If the
  service died before recording the InvocationID, it is filled from the journal's generation row, but only if it
  equals the running unit's (review I2).
* **Adoption** (service start): an intent `running` whose unit is active is adopted only if all hold: the unit's
  InvocationID is the intent's; the lock path still names the recorded file (inode and nonce) and the unit's main
  process holds its flock (/proc/locks: the lease is held BY THE WORKER, not just by someone; review M3); and
  the worker, reached on its private socket with SO_PEERCRED pid = the unit's MainPID, reports the intent's
  generation and InvocationID. Otherwise it is fenced, never adopted.
* **Takeover** requires: the unit's state is known and inactive (an unknown state refuses: review I5), the lease
  can be acquired (inode and nonce), and the journal's last generation matches the intent. It writes
  `interrupted`, with the reason, the last durable event and unresolved receipts, plus the seal, in one
  transaction under the lease. A journal that is already sealed needs no lease: app.db is repaired from it
  read-only (review I6). An intent stuck in `starting` (no journal generation) is resolved by stopping the unit,
  then taking over.
* **Isolation.** Each session is handled in its own try/except during adoption and monitoring: one broken session
  is fenced and logged, never crashes the service (review I3).
* **Drain** ("Stop service"): admit no new work, cancel backtests, end each paper session through its end
  procedure over the worker socket, report, exit. Only a worker-written `drained` counts as drained (review I4).
"""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid

from . import lease, paths
from .auth import open_db

RUNNING_STATES = {"active", "activating", "deactivating", "reloading"}
KNOWN_INACTIVE = {"inactive", "failed"}
FAULTS = {"", "hang_before_lease", "children", "drop_lease_after_start", "crash_after_intent",
          "crash_after_unit_request", "stop_overrun"}
WORKER_FAULTS = {"hang_before_lease", "children", "drop_lease_after_start", "stop_overrun"}  # passed on argv

_launching: set[str] = set()   # launches in flight in THIS process (between intent insert and InvocationID)
_mon_lock = threading.Lock()
_last_logged: dict[str, str] = {}


def spike_config() -> dict:
    try:
        return json.loads((paths.config_dir() / "spike.json").read_text())
    except (OSError, ValueError):
        return {}


def faults_allowed() -> bool:
    """Fault injection is a test hook: only when the spike config enables it (review M7)."""
    return bool(spike_config().get("allow_faults"))


def log(event: str, **kw) -> None:
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    with open(paths.state_dir() / "lifecycle.log", "a") as f:
        f.write(json.dumps({"t": time.time(), "event": event, "service_pid": os.getpid(), **kw}) + "\n")
        f.flush()
        os.fsync(f.fileno())


def log_once(key: str, event: str, **kw) -> None:
    sig = json.dumps([event, kw], sort_keys=True, default=str)
    if _last_logged.get(key) != sig:
        _last_logged[key] = sig
        log(event, **kw)


def db():
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    c = open_db(paths.state_dir() / "app.db")
    c.execute("""CREATE TABLE IF NOT EXISTS sessions(
        session TEXT PRIMARY KEY, lease_dev INTEGER NOT NULL, lease_ino INTEGER NOT NULL, lease_nonce TEXT NOT NULL,
        seconds REAL NOT NULL, fault TEXT, status TEXT NOT NULL, terminal TEXT, created REAL NOT NULL,
        updated REAL NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS session_intents(
        session TEXT NOT NULL, generation INTEGER NOT NULL, unit TEXT NOT NULL, runtime TEXT NOT NULL,
        exec_start TEXT NOT NULL, state TEXT NOT NULL, invocation_id TEXT, boot_id TEXT NOT NULL,
        outcome TEXT, created REAL NOT NULL, updated REAL NOT NULL, PRIMARY KEY(session, generation))""")
    return c


INTENT_COLS = ["session", "generation", "unit", "runtime", "exec_start", "state", "invocation_id", "boot_id",
               "outcome", "created", "updated"]
SESSION_COLS = ["session", "lease_dev", "lease_ino", "lease_nonce", "seconds", "fault", "status", "terminal",
                "created", "updated"]


def intents(where: str = "1=1", args: tuple = ()) -> list[dict]:
    with db() as c:
        rows = c.execute(f"SELECT {', '.join(INTENT_COLS)} FROM session_intents WHERE {where} "
                         "ORDER BY created", args).fetchall()
    return [dict(zip(INTENT_COLS, r)) for r in rows]


def session_row(session: str) -> dict | None:
    with db() as c:
        r = c.execute(f"SELECT {', '.join(SESSION_COLS)} FROM sessions WHERE session=?", (session,)).fetchone()
    return dict(zip(SESSION_COLS, r)) if r else None


def lease_id(row: dict) -> lease.LeaseId:
    return lease.LeaseId(row["lease_dev"], row["lease_ino"], row["lease_nonce"])


def set_intent(session: str, generation: int, **kw) -> None:
    sets = ", ".join(f"{k}=?" for k in kw)
    with db() as c:
        c.execute(f"UPDATE session_intents SET {sets}, updated=? WHERE session=? AND generation=?",
                  (*kw.values(), time.time(), session, generation))


def set_status(session: str, status: str, terminal: dict | None = None) -> None:
    with db() as c:
        c.execute("UPDATE sessions SET status=?, terminal=COALESCE(?, terminal), updated=? WHERE session=?",
                  (status, json.dumps(terminal) if terminal else None, time.time(), session))


def unit_show(unit: str) -> dict:
    """systemd's view of a unit. On any failure the dict carries no ActiveState: the state is UNKNOWN."""
    try:
        r = subprocess.run(["systemctl", "--user", "show", unit, "-p",
                            "LoadState,ActiveState,SubState,InvocationID,MainPID,Result"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"error": repr(exc)}
    if r.returncode != 0:
        return {"error": f"systemctl rc={r.returncode}: {r.stderr.strip()[-200:]}"}
    return dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)


def unit_inactive(s: dict) -> bool:
    """Known to be inactive. An unknown state (systemctl failed) is NOT inactive: fail closed (review I5)."""
    return s.get("ActiveState") in KNOWN_INACTIVE


def unit_running(s: dict) -> bool:
    return s.get("ActiveState") in RUNNING_STATES


def worker_call(session: str, cmd: dict, timeout: float = 5, expect_pid: int | None = None) -> dict:
    """One request on the worker's private socket; refuses a socket served by another UID, or (when given) by a
    process other than the unit's main process."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    s.settimeout(timeout)
    try:
        s.connect(str(lease.worker_socket(session)))
        pid, uid, _ = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            return {"error": "wrong_uid_worker", "uid": uid}
        if expect_pid is not None and pid != expect_pid:
            return {"error": "wrong_pid_worker", "pid": pid, "expected": expect_pid}
        s.sendall((json.dumps(cmd) + "\n").encode())
        return {"peer_pid": pid, **json.loads(s.makefile().readline() or "{}")}
    except (OSError, ValueError) as exc:
        return {"error": "worker_unreachable", "detail": str(exc)}
    finally:
        s.close()


def journal_head(session: str) -> dict:
    c = lease.open_journal(session, readonly=True)
    try:
        return lease.journal_head(c)
    finally:
        c.close()


# ======================================================================================================= launch
def create_session(seconds: float, fault: str = "") -> dict:
    session = uuid.uuid4().hex[:12]
    lid = lease.create_lease(session)
    lease.create_journal(session, lid)
    now = time.time()
    with db() as c:
        c.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (session, lid.dev, lid.ino, lid.nonce, seconds, fault, "created", None, now, now))
    log("session_created", session=session, lease_dev=lid.dev, lease_ino=lid.ino,
        lease_path=str(lease.lease_path(session)), journal=str(lease.journal_path(session)))
    return {"session": session, "lease": [lid.dev, lid.ino]}


def launch(session: str, fault: str = "") -> dict:
    row = session_row(session)
    if row is None:
        return {"error": "no_such_session"}
    if intents("session=?", (session,)):
        return {"error": "already_launched"}   # paper sessions are not restartable (sandbox, §7)
    generation = 1
    runtime = paths.this_runtime()
    python = str(paths.RUNTIMES_ROOT / runtime / "venv/bin/python") if runtime != "dev" else sys.executable
    unit = f"clipper-session-{session}.service"
    worker_fault = fault if fault in WORKER_FAULTS else ""
    exec_start = [python, "-I", "-m", "clipper_spike.session_worker", session, str(generation),
                  lease_id(row).arg(), str(row["seconds"])] + ([worker_fault] if worker_fault else [])
    now = time.time()
    _launching.add(session)
    try:
        with db() as c:
            c.execute("INSERT INTO session_intents VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (session, generation, unit, runtime, json.dumps(exec_start), "starting", None,
                       lease.boot_id(), None, now, now))
        set_status(session, "starting")
        log("intent_starting", session=session, generation=generation, unit=unit, runtime=runtime)
        if fault == "crash_after_intent":
            log("fault_crash_after_intent", session=session)
            os._exit(1)   # the service dies between the intent and the unit request (Restart=on-failure)
        r = subprocess.run(["systemd-run", "--user", "--collect", f"--unit={unit}",
                            "--property=TimeoutStopSec=30", "--property=KillMode=control-group",
                            "--", *exec_start], capture_output=True, text=True)
        if fault == "crash_after_unit_request":
            log("fault_crash_after_unit_request", session=session, systemd_run_rc=r.returncode)
            os._exit(1)   # the unit runs, but its InvocationID was never recorded (review I2)
        s = unit_show(unit)
        set_intent(session, generation, invocation_id=s.get("InvocationID") or None,
                   outcome=json.dumps({"systemd_run_rc": r.returncode}) if r.returncode else None)
        log("unit_requested", session=session, unit=unit, returncode=r.returncode,
            invocation_id=s.get("InvocationID"), active_state=s.get("ActiveState"))
    finally:
        _launching.discard(session)
    return {"session": session, "generation": generation, "unit": unit, "runtime": runtime,
            "invocation_id": s.get("InvocationID"), "systemd_run_rc": r.returncode}


def fill_invocation(it: dict, s: dict) -> dict:
    """An intent without an InvocationID (the service died after the unit request): take it from the journal's
    generation row, but only if the running unit has that same InvocationID. Returns the (updated) intent."""
    if it["invocation_id"] or not unit_running(s):
        return it
    c = lease.open_journal(it["session"], readonly=True)
    try:
        g = lease.generation_row(c, it["generation"])
    finally:
        c.close()
    if g and g["invocation_id"] and g["invocation_id"] == s.get("InvocationID"):
        set_intent(it["session"], it["generation"], invocation_id=g["invocation_id"])
        log("invocation_filled_from_journal", session=it["session"], invocation_id=g["invocation_id"],
            unit_invocation_id=s.get("InvocationID"))
        return {**it, "invocation_id": g["invocation_id"]}
    return it


# ======================================================================================================= takeover
def takeover(it: dict, reason: str) -> dict:
    """Terminal takeover. Returns {"result": ...}; refusals leave the session fenced and are retried."""
    session, gen = it["session"], it["generation"]
    row = session_row(session)
    lid = lease_id(row)
    s = unit_show(it["unit"])
    checks = {"unit_active_state": s.get("ActiveState"), "unit_invocation_id": s.get("InvocationID") or None,
              "intent_invocation_id": it["invocation_id"], "unit_error": s.get("error")}
    if not unit_inactive(s):
        refusal = "unit_state_unknown" if "ActiveState" not in s else "unit_active"
        out = {"result": "refused", "refusal": refusal, **checks}
        log_once(f"tk:{session}", "takeover_refused", session=session, **out)
        return out
    # a sealed journal is immutable (triggers): repair app.db from it without the lease (review I6)
    head = journal_head(session)
    if head["sealed"]:
        term = head["terminal"]
        set_intent(session, gen, state="ended", outcome=json.dumps({"repaired_from_journal": term}))
        set_status(session, f"ended:{term['status']}", term)
        log("takeover_repair_only", session=session, reason=reason, terminal=term, **checks)
        return {"result": "repaired", "terminal": term, **checks}
    try:
        fd = lease.acquire(session, lid)
    except lease.LeaseError as e:
        out = {"result": "refused", "refusal": e.code, "detail": e.detail, **checks}
        set_status(session, f"takeover_blocked:{e.code}")
        log_once(f"tk:{session}", "takeover_refused", session=session, **out)
        return out
    try:
        c = lease.open_journal(session)
        try:
            head = lease.journal_head(c)   # re-read under the lease
            checks.update(lease_acquired=True, journal_generation=head["generation"], intent_generation=gen,
                          intent_state=it["state"])
            if head["sealed"]:
                term = head["terminal"]
                set_intent(session, gen, state="ended", outcome=json.dumps({"repaired_from_journal": term}))
                set_status(session, f"ended:{term['status']}", term)
                log("takeover_repair_only", session=session, reason=reason, terminal=term, **checks)
                return {"result": "repaired", "terminal": term, **checks}
            if it["state"] == "starting":
                ok = head["generation"] is None or head["generation"] < gen
            else:
                ok = head["generation"] == gen
            if not ok:
                out = {"result": "refused", "refusal": "generation_mismatch", **checks}
                set_status(session, "takeover_blocked:generation_mismatch")
                log_once(f"tk:{session}", "takeover_refused", session=session, **out)
                return out
            res = lease.write_terminal(c, "interrupted", reason, "service-takeover", head["generation"],
                                       unresolved=[])
        finally:
            c.close()
    finally:
        os.close(fd)   # releases the lease
    term = res["terminal"]
    set_intent(session, gen, state="ended", outcome=json.dumps({"takeover": reason, "terminal": term}))
    set_status(session, f"ended:{term['status']}", term)
    log("takeover", session=session, reason=reason, terminal=term, last_event_id=res["last_event_id"], **checks)
    return {"result": "taken_over", "terminal": term, **checks}


def stop_unit(unit: str, wait: float = 40) -> dict:
    subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, text=True, timeout=wait + 5)
    s = unit_show(unit)
    return {"after_stop": s.get("ActiveState"), "result": s.get("Result")}


def reason_for_gone(it: dict) -> str:
    return "reboot" if it["boot_id"] != lease.boot_id() else "worker_exited"


def fence(it: dict, why: str, **kw) -> None:
    set_intent(it["session"], it["generation"], state="fenced")
    set_status(it["session"], why)
    log("session_fenced", session=it["session"], why=why, **kw)


# ======================================================================================================= adoption
def adopt_one(it: dict) -> dict:
    session, gen = it["session"], it["generation"]
    lid = lease_id(session_row(session))
    s = unit_show(it["unit"])
    if unit_inactive(s):
        return {"session": session, "action": "takeover", **takeover(it, reason_for_gone(it))}
    if not unit_running(s):
        fence(it, "adoption_refused:unit_state_unknown", unit=s)
        return {"session": session, "action": "adoption_refused", "failed": ["unit_state_unknown"]}
    it = fill_invocation(it, s)
    main_pid = int(s.get("MainPID") or 0)
    checks = {"unit_active_state": s.get("ActiveState"), "unit_invocation_id": s.get("InvocationID"),
              "intent_invocation_id": it["invocation_id"], "unit_main_pid": main_pid}
    checks["invocation_ok"] = bool(it["invocation_id"]) and s.get("InvocationID") == it["invocation_id"]
    checks["lease_path"] = lease.path_identity(session, lid)
    checks["lease_holders"] = lease.lease_holders(lid)
    checks["lease_held"] = checks["lease_path"] == "ok" and main_pid in checks["lease_holders"]
    hello = worker_call(session, {"cmd": "hello"}, expect_pid=main_pid)
    checks.update(worker_generation=hello.get("generation"), worker_invocation_id=hello.get("invocation_id"),
                  worker_peer_pid=hello.get("peer_pid"), worker_error=hello.get("error"))
    checks["generation_ok"] = hello.get("generation") == gen
    checks["worker_invocation_ok"] = hello.get("invocation_id") == it["invocation_id"]
    failed = [k for k in ("invocation_ok", "worker_invocation_ok", "generation_ok", "lease_held") if not checks[k]]
    if not failed:
        set_intent(session, gen, state="running")
        set_status(session, "running")
        log("adopted", session=session, generation=gen, **checks)
        return {"session": session, "action": "adopted", **checks}
    set_intent(session, gen, state="fenced")
    set_status(session, "adoption_refused:" + ",".join(failed))
    log("adoption_refused", session=session, generation=gen, failed=failed, **checks)
    return {"session": session, "action": "adoption_refused", "failed": failed, **checks}


def adopt_all() -> list[dict]:
    """At service start: adopt each live intent whose unit is active, or fence it; take over the rest.
    Intents still `starting` are left to the monitor (promotion or the launch timeout)."""
    out = []
    for it in intents("state IN ('running', 'fenced')"):
        try:
            out.append(adopt_one(it))
        except Exception as exc:  # one broken session must not stop the service (review I3)
            fence(it, "fenced:error", error=repr(exc))
            out.append({"session": it["session"], "action": "fenced_on_error", "error": repr(exc)})
    return out


# ======================================================================================================= monitor
def monitor_one(it: dict, timeout: float) -> None:
    session, gen = it["session"], it["generation"]
    s = unit_show(it["unit"])
    if it["state"] == "starting":
        head = journal_head(session)
        if head["generation"] == gen:
            it = fill_invocation(it, s)
            set_intent(session, gen, state="running")
            set_status(session, "running")
            log("intent_running", session=session, generation=gen, invocation_id=it["invocation_id"])
        elif unit_inactive(s):
            rc = json.loads(it["outcome"]).get("systemd_run_rc") if it["outcome"] else None
            takeover(it, "launch_failed" if rc else ("launch_lost" if it["invocation_id"] is None else "launch_failed"))
        elif unit_running(s) and time.time() - it["created"] > timeout:
            log("intent_stuck_starting", session=session, generation=gen, age=time.time() - it["created"],
                unit_active_state=s.get("ActiveState"), journal_generation=head["generation"])
            stopped = stop_unit(it["unit"])
            log("stuck_unit_stopped", session=session, **stopped)
            takeover(it, "launch_timeout")
    elif unit_inactive(s):
        takeover(it, reason_for_gone(it))


def monitor_once() -> None:
    with _mon_lock:
        timeout = float(spike_config().get("launch_timeout_seconds", 20))
        for it in intents("state IN ('starting', 'running', 'fenced')"):
            if it["session"] in _launching:
                continue
            try:
                monitor_one(it, timeout)
            except Exception as exc:  # isolate (review I3)
                log_once(f"mon:{it['session']}", "monitor_session_error", session=it["session"], error=repr(exc))


def monitor_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            monitor_once()
        except Exception as exc:  # keep supervising; record the fault
            log("monitor_error", error=repr(exc))
        stop.wait(1)


def live_sessions() -> list[dict]:
    """Intents not yet ended. A fenced (adoption- or takeover-blocked) session counts: it may still be running on
    this runtime, so it keeps holding the activation fence until a human resolves it (review I6, decided)."""
    return intents("state IN ('starting', 'running', 'fenced')")


# ======================================================================================================= drain
def drain_sessions() -> list[dict]:
    """End each paper session through its end procedure (worker writes `drained` + seal), then repair.
    Holds the monitor lock, so the monitor cannot race the drain's own takeover/repair."""
    out = []
    with _mon_lock:
        for it in live_sessions():
            session = it["session"]
            rec = {"session": session, "intent_state": it["state"]}
            try:
                rep = worker_call(session, {"cmd": "drain", "reason": "service_stop"}, timeout=35)
                rec["worker_reply"] = rep
                if not rep.get("error"):
                    deadline = time.time() + 35
                    while time.time() < deadline and not unit_inactive(unit_show(it["unit"])):
                        time.sleep(0.2)
                if not unit_inactive(unit_show(it["unit"])):
                    rec["forced_stop"] = stop_unit(it["unit"])
                cur = intents("session=? AND generation=?", (session, it["generation"]))[0]
                rec["takeover"] = takeover(cur, "drain_unreachable" if rep.get("error") else "drain")
            except Exception as exc:  # isolate (review I3)
                rec["error"] = repr(exc)
            term = (rec.get("takeover") or {}).get("terminal") or {}
            rec["drained"] = (term.get("status") == "drained" and term.get("written_by") == "worker"
                              and "forced_stop" not in rec)
            out.append(rec)
    return out
