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
  read-only (review I6). Terminal repair copies the head and updates both app.db rows atomically. Takeover
  releases the reserve on storage exhaustion and retries fenced `finalization_pending` sessions. An intent stuck
  in `starting` (no journal generation) is resolved by stopping the unit, then taking over.
* **Isolation.** Each session is handled in its own try/except during adoption and monitoring: one broken session
  is fenced and logged, never crashes the service (review I3).
* **Drain** ("Stop service"): admit no new work, cancel backtests, end each paper session through its end
  procedure over the worker socket, report, exit. Only a worker-written `drained` counts as drained (review I4).
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import uuid

from . import lease, logins, paths
from .auth import open_db
from .faults import killpoint

RUNNING_STATES = {"active", "activating", "deactivating", "reloading"}
KNOWN_INACTIVE = {"inactive", "failed"}
FAULTS = {"", "hang_before_lease", "children", "drop_lease_after_start", "crash_after_intent",
          "crash_after_unit_request", "stop_overrun", "cancel_stall", "end_hang", "no_self_watch",
          "late_last_ack"}
WORKER_FAULTS = {"hang_before_lease", "children", "drop_lease_after_start", "stop_overrun", "cancel_stall",
                 "end_hang", "no_self_watch", "late_last_ack"}  # passed to the worker

_launching: set[str] = set()   # launches in flight in THIS process (between intent insert and InvocationID)
SUPERVISOR_GRACE = 3.0   # seconds after the logout budget before the service's supervised stop
_logout_acked: set[str] = set()   # sessions whose worker accepted this service's logout request
_mon_lock = threading.Lock()
_last_logged: dict[str, str] = {}
_finalizing: dict[str, tuple[dict, dict]] = {}  # API overlay when app.db itself cannot persist the fence


def spike_config() -> dict:
    try:
        return json.loads((paths.config_dir() / "spike.json").read_text())
    except (OSError, ValueError):
        return {}


def faults_allowed() -> bool:
    """Fault injection is a test hook: only when the spike config enables it (review M7)."""
    return bool(spike_config().get("allow_faults"))


def log(event: str, **kw) -> None:
    try:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        with open(paths.state_dir() / "lifecycle.log", "a") as f:
            f.write(json.dumps({"t": time.time(), "event": event, "service_pid": os.getpid(), **kw}) + "\n")
            f.flush()
            os.fsync(f.fileno())
    except OSError as exc:
        if not lease.disk_full(exc):
            raise
        with contextlib.suppress(OSError):
            print(f"clipper: could not log {event}: {exc.strerror}", file=sys.stderr)


def log_once(key: str, event: str, **kw) -> None:
    sig = json.dumps([event, kw], sort_keys=True, default=str)
    if _last_logged.get(key) != sig:
        _last_logged[key] = sig
        log(event, **kw)


def db_readonly():
    p = paths.state_dir() / "app.db"
    return sqlite3.connect(f"{p.as_uri()}?mode=ro", uri=True, isolation_level=None, timeout=10)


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
    # check 8: the persisted cause of an end the service started (logout), so recovery can write logout_timeout
    c.execute("""CREATE TABLE IF NOT EXISTS session_ending(
        session TEXT PRIMARY KEY, cause TEXT NOT NULL, login TEXT, login_state TEXT, source TEXT NOT NULL,
        started REAL NOT NULL, deadline REAL NOT NULL, supervised_stop REAL)""")
    from . import control, publication
    control.init_db(c)
    publication.init_db(c)
    c.execute("""CREATE TABLE IF NOT EXISTS session_terminal_heads(
        session TEXT PRIMARY KEY, last_event_id INTEGER)""")
    return c


INTENT_COLS = ["session", "generation", "unit", "runtime", "exec_start", "state", "invocation_id", "boot_id",
               "outcome", "created", "updated"]
SESSION_COLS = ["session", "lease_dev", "lease_ino", "lease_nonce", "seconds", "fault", "status", "terminal",
                "created", "updated"]


def intents(where: str = "1=1", args: tuple = ()) -> list[dict]:
    with contextlib.closing(db_readonly()) as c:
        rows = c.execute(f"SELECT {', '.join(INTENT_COLS)} FROM session_intents WHERE {where} "
                         "ORDER BY created", args).fetchall()
    return [dict(zip(INTENT_COLS, r)) for r in rows]


def session_row(session: str) -> dict | None:
    return next(iter(session_rows(session)), None)


def session_rows(session: str | None = None) -> list[dict]:
    pending = _finalizing.copy()
    try:
        with contextlib.closing(db_readonly()) as c:
            query = f"SELECT {', '.join(SESSION_COLS)} FROM sessions"
            rows = c.execute(query + " WHERE session=?", (session,)) if session else c.execute(query + " ORDER BY created")
            out = {r[0]: dict(zip(SESSION_COLS, r)) for r in rows}
    except sqlite3.Error as exc:
        if not (lease.disk_full(exc) or pending or str(exc) == "no such table: sessions"
                or not (paths.state_dir() / "app.db").exists()):
            raise
        out = {}
    for sid, (row, _) in pending.items():
        if session is None or session == sid:
            current = out.get(sid, row)
            if current["terminal"] is None:
                out[sid] = {**current, "status": "finalization_pending"}
    return list(out.values())


def lease_id(row: dict) -> lease.LeaseId:
    return lease.LeaseId(row["lease_dev"], row["lease_ino"], row["lease_nonce"])


def set_intent(session: str, generation: int, **kw) -> None:
    sets = ", ".join(f"{k}=?" for k in kw)
    with contextlib.closing(db()) as c:
        c.execute(f"UPDATE session_intents SET {sets}, updated=? WHERE session=? AND generation=? AND state!='ended'",
                  (*kw.values(), time.time(), session, generation))


def set_status(session: str, status: str) -> None:
    with contextlib.closing(db()) as c:
        c.execute("UPDATE sessions SET status=?, updated=? WHERE session=? AND terminal IS NULL",
                  (status, time.time(), session))


def update_live_intent(it: dict, state: str, status: str) -> bool:
    """A stale adoption or fence must never overwrite a terminal repair."""
    from . import control
    session, gen = it["session"], it["generation"]
    with control.tx() as c:
        now = time.time()
        updated = c.execute("UPDATE session_intents SET state=?, updated=? WHERE session=? AND generation=? "
                            "AND state!='ended'", (state, now, session, gen))
        if not updated.rowcount:
            return False
        c.execute("UPDATE sessions SET status=?, updated=? WHERE session=? AND terminal IS NULL", (status, now, session))
    return True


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


def worker_call(session: str, cmd: dict, timeout: float = 5, expect_pid: int | None = None,
                deadline: float | None = None) -> dict:
    """One request on the worker's private socket; refuses a socket served by another UID, or (when given) by a
    process other than the unit's main process."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    s.settimeout(timeout)
    try:
        if deadline is not None and time.time() >= deadline:
            return {"error": "dispatch_expired"}
        s.connect(str(lease.worker_socket(session)))
        pid, uid, _ = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            return {"error": "wrong_uid_worker", "uid": uid}
        if expect_pid is not None and pid != expect_pid:
            return {"error": "wrong_pid_worker", "pid": pid, "expected": expect_pid}
        if deadline is not None and time.time() >= deadline:
            return {"error": "dispatch_expired"}
        s.sendall((json.dumps(cmd) + "\n").encode())
        with s.makefile() as stream:
            line = stream.readline()
        return {"peer_pid": pid, **json.loads(line)} if line else {"error": "worker_unreachable"}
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
    with contextlib.closing(db()) as c:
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
    from . import control
    ctrl = control.controller(session) or {}
    if not ctrl or ctrl["boot_id"] != lease.boot_id():
        return {"error": "controller_not_current", "controller": ctrl}   # bound in an earlier boot: rebind first
    settings = spike_config()
    cfg = {"logout_budget": float(settings.get("logout_budget_seconds", 30)),
           "storage_budget": float(settings.get("storage_budget_seconds", 30)), "seconds": row["seconds"], "fault": worker_fault,
           "controller": {k: ctrl.get(k) for k in ("principal", "login", "client")} if ctrl else {},
           "cancel_latency": float(settings.get("cancel_latency_seconds", 0.5)),
           "strategy_orders_per_second": float(settings.get("strategy_orders_per_second", 0)),
           "strategy_fill_after": float(settings.get("strategy_fill_after", 0.2))}
    exec_start = [python, "-I", "-m", "clipper_spike.session_worker", session, str(generation),
                  lease_id(row).arg(), json.dumps(cfg, separators=(",", ":"))]
    now = time.time()
    _launching.add(session)
    try:
        with contextlib.closing(db()) as c:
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
def same_invocation(it: dict, s: dict) -> bool:
    """A collected inactive unit can have no InvocationID. A different recorded invocation fences takeover."""
    current = s.get("InvocationID")
    return not (it["invocation_id"] and current and current.strip("0") and current != it["invocation_id"])


def worker_pid(it: dict, row: dict, s: dict) -> int | None:
    pid = int(s.get("MainPID") or 0)
    lid = lease_id(row)
    if (pid and unit_running(s) and it["invocation_id"] and it["invocation_id"] == s.get("InvocationID")
            and lease.path_identity(it["session"], lid) == "ok" and pid in lease.lease_holders(lid)):
        return pid
    return None


def repair_terminal(it: dict, head: dict) -> dict:
    """Copy a sealed journal's terminal and head. A repeated repair leaves rows and timestamps alone."""
    term = head["terminal"]
    session, gen = it["session"], it["generation"]
    last = head["last_event_id"]
    if not head["sealed"] or term is None or term["last_event_id"] != last:
        raise lease.LeaseError("invalid_terminal", session)
    if head["generation"] != gen and not (term["written_by"] == "service-takeover"
                                           and (head["generation"] or 0) < gen):
        raise lease.LeaseError("generation_mismatch", session)
    if term["generation"] != head["generation"]:
        raise lease.LeaseError("terminal_generation_mismatch", session)
    try:
        lease.release_reserve(session)  # a crash after seal may have left blocks that app.db now needs
    except OSError as exc:
        log("reserve_cleanup_failed", session=session, error=str(exc))
    outcome = ({"takeover": term["reason"], "terminal": term} if term["written_by"] == "service-takeover"
               else {"repaired_from_journal": term})
    encoded_outcome = json.dumps(outcome)
    encoded_terminal = json.dumps(term)
    status = f"ended:{term['status']}"
    from . import control
    with control.tx() as c:
        now = time.time()
        c.execute("UPDATE session_intents SET state='ended', outcome=?, updated=? WHERE session=? AND generation=? "
                  "AND (state!='ended' OR outcome IS NOT ?)", (encoded_outcome, now, session, gen, encoded_outcome))
        c.execute("UPDATE sessions SET status=?, terminal=?, updated=? WHERE session=? "
                  "AND (status!=? OR terminal IS NOT ?)", (status, encoded_terminal, now, session, status, encoded_terminal))
        c.execute("INSERT INTO session_terminal_heads VALUES (?,?) ON CONFLICT(session) DO UPDATE "
                  "SET last_event_id=excluded.last_event_id WHERE last_event_id IS NOT excluded.last_event_id",
                  (session, last))
    _finalizing.pop(session, None)
    return term


def pending_finalization(it: dict, row: dict, exc: Exception) -> dict:
    session = it["session"]
    _finalizing[session] = (row, it)
    try:
        with contextlib.closing(db()) as c:
            c.execute("UPDATE sessions SET status='finalization_pending', updated=? WHERE session=? "
                      "AND terminal IS NULL AND status!='finalization_pending'", (time.time(), session))
    except (sqlite3.Error, OSError):
        pass  # the monitor retries from the unchanged intent; the API uses the in-memory fence
    log_once(f"tk:{session}", "finalization_pending", session=session, error=str(exc))
    return {"result": "finalization_pending"}


def takeover(it: dict, reason: str) -> dict:
    """Terminal takeover. Returns {"result": ...}; refusals leave the session fenced and are retried."""
    session, gen = it["session"], it["generation"]
    row = session_row(session)
    lid = lease_id(row)
    s = unit_show(it["unit"])
    checks = {"unit_active_state": s.get("ActiveState"), "unit_invocation_id": s.get("InvocationID") or None,
              "intent_invocation_id": it["invocation_id"], "unit_error": s.get("error")}
    # a sealed journal is immutable (triggers): repair app.db from it without the lease (review I6)
    def repaired(head):
        term = repair_terminal(it, head)
        log("takeover_repair_only", session=session, reason_if_unsealed=reason, terminal=term, **checks)
        return {"result": "repaired", "terminal": term, **checks}

    head = None
    try:
        with contextlib.closing(lease.open_journal(session, readonly=True)) as c:
            lease.check_journal_identity(c, session, lid)
            head = lease.journal_head(c)
    except (sqlite3.Error, OSError) as exc:
        if not lease.disk_full(exc):
            raise
    else:
        if head["sealed"]:
            return repaired(head)
    if not unit_inactive(s) or not same_invocation(it, s):
        refusal = ("unit_invocation_mismatch" if unit_inactive(s) else
                   "unit_active" if "ActiveState" in s else "unit_state_unknown")
        out = {"result": "refused", "refusal": refusal, **checks}
        log_once(f"tk:{session}", "takeover_refused", session=session, **out)
        return out
    try:
        fd = lease.acquire(session, lid)
    except lease.LeaseError as e:
        out = {"result": "refused", "refusal": e.code, "detail": e.detail, **checks}
        if row["status"] != "finalization_pending":
            set_status(session, f"takeover_blocked:{e.code}")
        log_once(f"tk:{session}", "takeover_refused", session=session, **out)
        return out
    storage_failure = row["status"] == "finalization_pending"
    try:
        try:
            journal = lease.open_journal(session)
        except (sqlite3.Error, OSError) as exc:
            if not lease.disk_full(exc):
                raise
            lease.release_reserve(session)
            storage_failure = True
            journal = lease.open_journal(session)
        with contextlib.closing(journal) as c:
            lease.check_journal_identity(c, session, lid)
            head = lease.journal_head(c)   # re-read under the lease
            checks.update(lease_acquired=True, journal_generation=head["generation"], intent_generation=gen,
                          intent_state=it["state"])
            if head["sealed"]:
                return repaired(head)
            if it["state"] == "starting":
                ok = (head["generation"] or 0) <= gen  # the generation commit may have beaten promotion in app.db
            else:
                ok = head["generation"] == gen
            if not ok:
                out = {"result": "refused", "refusal": "generation_mismatch", **checks}
                if row["status"] != "finalization_pending":
                    set_status(session, "takeover_blocked:generation_mismatch")
                log_once(f"tk:{session}", "takeover_refused", session=session, **out)
                return out
            g = lease.generation_row(c, gen)
            if g and it["invocation_id"] and g["invocation_id"] != it["invocation_id"]:
                return {"result": "refused", "refusal": "journal_invocation_mismatch", **checks}
            started = lease.last_event(c, "end_started")
            observed = lease.last_event(c, "logout_observed")
            checks["end_started"] = started
            journal_logout = observed or (started and isinstance(started["payload"], dict)
                                          and started["payload"].get("status") == "logout")
            if it["boot_id"] != lease.boot_id():
                reason = "reboot"
            elif journal_logout or reason == "logout_timeout" or persisted_logout(session):
                reason = "logout_timeout"
            elif storage_failure or lease.last_event(c, "storage_failure") or lease.storage_recovery(c, session):
                reason = "storage_full"
            try:
                res = lease.write_terminal(c, "interrupted", reason, "service-takeover", head["generation"])
            except (sqlite3.Error, OSError) as exc:
                if not lease.disk_full(exc):
                    raise
                if reason not in ("reboot", "logout_timeout"):
                    reason = "storage_full"
                lease.release_reserve(session)
                res = lease.write_terminal(c, "interrupted", reason, "service-takeover", head["generation"])
            killpoint("gw_after_takeover_terminal")
    except (sqlite3.Error, OSError) as exc:
        if not lease.disk_full(exc) or (head and head["sealed"]):
            raise
        return pending_finalization(it, row, exc)
    finally:
        os.close(fd)   # releases the lease
    term = repair_terminal(it, res)
    log("takeover", session=session, reason=reason, terminal=term, last_event_id=res["last_event_id"],
        unresolved=term["unresolved_receipts"], **checks)
    return {"result": "taken_over", "terminal": term, **checks}


def stop_unit(unit: str, wait: float = 40) -> dict:
    subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, text=True, timeout=wait + 5)
    s = unit_show(unit)
    return {"after_stop": s.get("ActiveState"), "result": s.get("Result")}


def reason_for_gone(it: dict) -> str:
    if it["boot_id"] != lease.boot_id():
        return "reboot"
    if persisted_logout(it["session"]):
        return "logout_timeout"
    if (session_row(it["session"]) or {}).get("status") == "finalization_pending":
        return "storage_full"  # the journal check takes precedence over this fallback
    return "worker_exited"


ENDING_COLS = ["session", "cause", "login", "login_state", "source", "started", "deadline", "supervised_stop"]


def ending(session: str) -> dict | None:
    with contextlib.closing(db_readonly()) as c:
        r = c.execute(f"SELECT {', '.join(ENDING_COLS)} FROM session_ending WHERE session=?", (session,)).fetchone()
    return dict(zip(ENDING_COLS, r)) if r else None


def persisted_logout(session: str) -> bool:
    return (ending(session) or {}).get("cause") == "logout"


def record_ending(session: str, cause: str, login: str | None, login_state: str | None, source: str,
                  started: float) -> bool:
    budget = float(spike_config().get("logout_budget_seconds", 30))
    with contextlib.closing(db()) as c:
        cur = c.execute("INSERT OR IGNORE INTO session_ending VALUES (?,?,?,?,?,?,?,?)",
                        (session, cause, login, login_state, source, started, started + budget, None))
        return cur.rowcount == 1


def fence(it: dict, why: str, **kw) -> None:
    if update_live_intent(it, "fenced", why):
        log("session_fenced", session=it["session"], why=why, **kw)


# ======================================================================================================= adoption
def adopt_one(it: dict) -> dict:
    session, gen = it["session"], it["generation"]
    lid = lease_id(session_row(session))
    def repair_if_sealed():
        with contextlib.closing(lease.open_journal(session, readonly=True)) as c:
            lease.check_journal_identity(c, session, lid)
            head = lease.journal_head(c)
        if head["sealed"] or it["state"] == "ended":
            return {"session": session, "action": "repaired", "terminal": repair_terminal(it, head)}

    if it["state"] == "ended":
        return repair_if_sealed()
    s = unit_show(it["unit"])
    if unit_inactive(s):
        return {"session": session, "action": "takeover", **takeover(it, reason_for_gone(it))}
    if repaired := repair_if_sealed():
        return repaired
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
    if repaired := repair_if_sealed():
        return repaired
    if not failed:
        if not update_live_intent(it, "running", "running"):
            return {"session": session, "action": "already_ended"}
        log("adopted", session=session, generation=gen, **checks)
        from . import control
        control.reconcile(session, hello.get("controller") or {})   # the journal's writer is the authority
        req = hello.get("end_request") or []
        if hello.get("state") == "ending" and not ending(session) and req and req[0] in ("logout", None):
            c = lease.open_journal(session, readonly=True)
            try:
                started = lease.last_event(c, "end_started")
            finally:
                c.close()
            p = (started or {}).get("payload") or {}
            if req[0] == "logout" or (isinstance(p, dict) and p.get("status") == "logout"):
                # begun while the service was away (committed or only requested): supervise it from now on
                record_ending(session, "logout", (hello.get("controller") or {}).get("login"), None,
                              req[2] if len(req) > 2 else "worker", started["t"] if started else time.time())
                log("adopted_logout_in_progress", session=session, end_request=req, end_started=started)
        return {"session": session, "action": "adopted", **checks}
    if not update_live_intent(it, "fenced", "adoption_refused:" + ",".join(failed)):
        return {"session": session, "action": "already_ended"}
    log("adoption_refused", session=session, generation=gen, failed=failed, **checks)
    return {"session": session, "action": "adoption_refused", "failed": failed, **checks}


def adopt_all() -> list[dict]:
    """At service start: adopt each live intent whose unit is active, or fence it; take over the rest.
    Intents still `starting` are left to the monitor (promotion or the launch timeout)."""
    out = []
    for it in intents("state IN ('running', 'fenced', 'ended')"):
        try:
            out.append(adopt_one(it))
        except Exception as exc:  # one broken session must not stop the service (review I3)
            if lease.disk_full(exc):
                raise  # retry startup reconciliation after app.db becomes writable
            if it["state"] != "ended":
                fence(it, "fenced:error", error=repr(exc))
            out.append({"session": it["session"], "action": "fenced_on_error", "error": repr(exc)})
    return out


# ======================================================================================================= monitor
def monitor_one(it: dict, timeout: float) -> None:
    session, gen = it["session"], it["generation"]
    s = unit_show(it["unit"])
    if it["state"] == "starting":
        if unit_inactive(s):
            rc = json.loads(it["outcome"]).get("systemd_run_rc") if it["outcome"] else None
            try:
                started = journal_head(session)["generation"] == gen
            except (sqlite3.Error, OSError) as exc:
                if not lease.disk_full(exc):
                    raise
                started = False  # takeover will retry opening the journal under the lease
            reason = reason_for_gone(it) if started else (
                "launch_failed" if rc or it["invocation_id"] else "launch_lost")
            takeover(it, reason)
            return
        head = journal_head(session)
        if head["generation"] == gen:
            it = fill_invocation(it, s)
            if not update_live_intent(it, "running", "running"):
                return
            log("intent_running", session=session, generation=gen, invocation_id=it["invocation_id"])
        elif unit_running(s) and time.time() - it["created"] > timeout:
            log("intent_stuck_starting", session=session, generation=gen, age=time.time() - it["created"],
                unit_active_state=s.get("ActiveState"), journal_generation=head["generation"])
            stopped = stop_unit(it["unit"])
            log("stuck_unit_stopped", session=session, **stopped)
            takeover(it, "launch_timeout")
    elif unit_inactive(s):
        takeover(it, reason_for_gone(it))
    elif it["state"] == "running":
        supervise_ending(it, s)


def journal_logout_observed(session: str) -> dict | None:
    """The worker's own record of its controller's logout: the earliest detection journalled, and the budget."""
    c = lease.open_journal(session, readonly=True)
    try:
        rows = c.execute("SELECT payload FROM events WHERE kind='logout_observed'").fetchall()
    finally:
        c.close()
    obs = [json.loads(r[0]) for r in rows if r[0]]
    if not obs:
        return None
    first = min(obs, key=lambda o: float(o.get("detected_at") or 0))
    return {"detected_at": float(first["detected_at"]), "budget": float(first.get("budget") or 30), "login": first.get("login"),
            "count": len(obs)}


def supervise_ending(it: dict, s: dict) -> None:
    """D24 step 4: a logout end still running past its budget gets a supervised stop (the unit's TimeoutStopSec=30,
    then SIGKILL), then terminal takeover records `interrupted` / `logout_timeout`.

    What is supervised is only what the WORKER recorded (it is the authority on who controls and on whether its
    controller has logged out): its own report of the time left, or, if it does not answer, the journal's
    `logout_observed`. The app.db row (session_ending) only drives delivery of the service watcher's `logout` and
    names the takeover reason; it neither starts nor withholds supervision (Codex passes 4 to 6)."""
    if not unit_running(s):
        return
    e = ending(it["session"])
    if e and e["source"] == "service_watcher" and it["session"] not in _logout_acked and time.time() < e["deadline"]:
        _send_logout(it, e["login"], e["login_state"], e["started"])   # delivery is retried until accepted
    seen = journal_logout_observed(it["session"])
    if not seen:
        if e and e["source"] == "service_watcher" and time.time() > e["deadline"] + SUPERVISOR_GRACE:
            # the worker never observed this logout: if it names another controller the row is stale; withdraw it
            hello = worker_call(it["session"], {"cmd": "hello"}, timeout=5, expect_pid=int(s.get("MainPID") or 0))
            if hello.get("session") and (hello.get("controller") or {}).get("login") != e["login"]:
                with contextlib.closing(db()) as c:
                    c.execute("DELETE FROM session_ending WHERE session=? AND source='service_watcher'",
                              (it["session"],))
                from . import control
                control.reconcile(it["session"], hello.get("controller") or {})
                log("supervision_withdrawn", session=it["session"], why="not_controller_login", ending=e,
                    worker_controller=hello.get("controller"))
        return
    # the worker enforces the budget itself (it exits at the deadline, no terminal); the supervisor is the backstop
    # and acts only SUPERVISOR_GRACE later, so the two never race at the same instant (run 7)
    if time.time() < seen["detected_at"] + seen["budget"] + SUPERVISOR_GRACE:
        return
    if e and e["supervised_stop"] is not None:
        if time.time() - e["supervised_stop"] > 45:   # the stop was lost (crash, failed systemctl): retry it
            log("supervised_stop_retry", session=it["session"], first=e["supervised_stop"])
        else:
            return
    hello = worker_call(it["session"], {"cmd": "hello"}, timeout=5, expect_pid=int(s.get("MainPID") or 0))
    if hello.get("session"):   # a real answer (an EOF yields no `session`): the worker's own clock decides
        if (hello.get("controller") or {}).get("login") != seen["login"]:   # defence in depth: never stop a session
            log_once(f"sup:{it['session']}", "supervised_stop_withheld", session=it["session"],   # for another login
                     why="observed_login_not_controller", journal=seen, worker_controller=hello.get("controller"))
            return
        left = hello.get("logout_deadline_in")
        if left is not None and left + SUPERVISOR_GRACE > 0:
            return
        basis = {"worker_deadline_in": left, "journal": seen}
    else:
        basis = {"worker": hello, "journal": seen}
    if not e:   # the worker observed the logout itself (the service was away): record it so the stop is tracked
        record_ending(it["session"], "logout", seen["login"], None, "worker_journal", seen["detected_at"])
    now = time.time()
    with contextlib.closing(db()) as c:
        c.execute("UPDATE session_ending SET supervised_stop=? WHERE session=?", (now, it["session"]))
    log("logout_timeout_supervised_stop", session=it["session"], detected_at=seen["detected_at"],
        overran_by=round(now - seen["detected_at"] - seen["budget"], 3), unit_active_state=s.get("ActiveState"),
        basis=basis)
    threading.Thread(target=_supervised_stop, args=(it,), daemon=True).start()


def _supervised_stop(it: dict) -> None:
    stopped = stop_unit(it["unit"])
    log("supervised_stop_done", session=it["session"], **stopped)
    with _mon_lock:
        cur = intents("session=? AND generation=?", (it["session"], it["generation"]))[0]
        if cur["state"] in ("running", "fenced"):
            takeover(cur, "logout_timeout")


# ======================================================================================================= logind watcher
def watch_once() -> None:
    """The controller's login entering `closing`, or gone, starts the session's logout end (D24 steps 1-3)."""
    from . import control
    for it in intents("state='running'"):
        session = it["session"]
        try:
            with control._ctl_lock:   # no transfer can interleave between reading the controller and recording
                ctrl = control.controller(session)
                if not ctrl or ending(session) or session in control._unsure:   # unconfirmed controller: wait
                    continue
                st = logins.session_state(ctrl["login"])
                if not logins.logged_out(st):   # active/online, or an sd-login error: not a logout
                    continue
                now = time.time()
                recorded = record_ending(session, "logout", ctrl["login"], st or "gone", "service_watcher", now)
            if recorded:
                log("logout_detected", session=session, login=ctrl["login"], login_state=st or "gone",
                    by="service_watcher", deadline=now + float(spike_config().get("logout_budget_seconds", 30)))
                threading.Thread(target=_send_logout, args=(it, ctrl["login"], st or "gone", now),
                                 daemon=True).start()
        except Exception as exc:  # isolate (review I3)
            log_once(f"watch:{session}", "watcher_session_error", session=session, error=repr(exc))


def _send_logout(it: dict, login: str, st: str | None, detected_at: float) -> None:
    s = unit_show(it["unit"])
    rep = worker_call(it["session"], {"cmd": "logout", "reason": "controller_logout", "login": login,
                                      "login_state": st, "detected_at": detected_at},
                      timeout=5, expect_pid=int(s.get("MainPID") or 0))
    log("logout_requested", session=it["session"], reply=rep)
    if rep.get("accepted"):
        _logout_acked.add(it["session"])
    elif rep.get("error") in ("not_controller_login", "login_not_ended"):
        # the worker (the one arbiter of who controls) says this is not its controller's logout: forget it
        with contextlib.closing(db()) as c:
            c.execute("DELETE FROM session_ending WHERE session=? AND source='service_watcher'", (it["session"],))
        log("logout_withdrawn", session=it["session"], why=rep["error"], reply=rep)


def watcher_loop(stop: threading.Event) -> None:
    mon = logins.Monitor()
    log("logind_watcher_started", monitor_fd=mon.fd)
    while not stop.is_set():
        try:
            watch_once()
        except Exception as exc:  # keep watching; record the fault
            log("watcher_error", error=repr(exc))
        mon.wait(1.0)


def monitor_once() -> None:
    with _mon_lock:
        timeout = float(spike_config().get("launch_timeout_seconds", 20))
        try:
            live = live_sessions()
        except (sqlite3.Error, OSError):
            live = [it for _, it in _finalizing.copy().values()]
            if not live:
                raise
        for it in live:
            if it["session"] in _launching:
                continue
            try:
                monitor_one(it, timeout)
            except Exception as exc:  # isolate (review I3)
                log_once(f"mon:{it['session']}", "monitor_session_error", session=it["session"], error=repr(exc))


def monitor_loop(stop: threading.Event, retry_adoption: bool = False) -> None:
    while not stop.is_set():
        if retry_adoption:
            try:
                with contextlib.closing(db()):
                    pass  # finish schema initialization if the startup writes failed
                log("adoption_pass", results=adopt_all())
                retry_adoption = False
            except (sqlite3.Error, OSError) as exc:
                log_once("adoption", "adoption_retry", error=str(exc))
        try:
            monitor_once()
        except Exception as exc:  # keep supervising; record the fault
            log("monitor_error", error=repr(exc))
        stop.wait(1)


def live_sessions() -> list[dict]:
    """Intents not yet ended. A fenced (adoption- or takeover-blocked) session counts: it may still be running on
    this runtime, so it keeps holding the activation fence until a human resolves it (review I6, decided)."""
    return intents("state IN ('starting', 'running', 'fenced')")


def session_intents(session: str) -> list[dict]:
    pending = _finalizing.get(session)
    try:
        rows = intents("session=?", (session,))
    except (sqlite3.Error, OSError):
        if pending:
            return [pending[1].copy()]
        raise
    return rows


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
