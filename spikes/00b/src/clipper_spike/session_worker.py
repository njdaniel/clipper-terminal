"""Synthetic paper-session worker (proof 0B checks 7–9). Runs as a transient systemd user unit launched by the
service's worker launcher, pinned to the runtime interpreter by absolute path:

  /opt/clipper/<v>/venv/bin/python -I -m clipper_spike.session_worker <session> <generation> <dev>:<ino>:<nonce> <config-json>

config: {"seconds": N, "fault": F, "controller": {"principal", "login", "client"}, "cancel_latency": S,
         "logout_budget": 30, "strategy_orders_per_second": 0, "strategy_fill_after": 0.2}

Startup, in order (a refusal exits before anything is written to the journal):
  1. refuse any inherited descriptor that refers to the session's lease or journal (`inherited_descriptor`);
  2. take the lease on the recorded inode (lease.acquire: `lease_missing`, `lease_path_replaced`, `lease_held`);
  3. check the journal (meta inode matches, not sealed, generation is newer) and commit the generation row and the
     controller it was launched for;
  4. listen on its private socket ($XDG_RUNTIME_DIR/clipper/sessions/<id>.sock, peer UID checked).

Running: a synthetic strategy commits one tick a second and can submit small orders on a timer. A
`submit` or `cancel` is committed as a **receipt** (with its approval binding) and enters a **latency queue**; when
due it is dispatched to a synthetic venue. An order with `fill_after` receives a full fill at its limit price;
cancel acknowledgements arrive after `cancel_latency`. Fill, order/command status, position, cash and attribution
commit together. Ordered socket lookup settles earlier admission attempts before answering. Control transfers are journalled here
(`control_transferred`), since the journal has one writer, the lease holder.

**End procedure** (one, idempotent, whatever asked for it): close admission; suspend the strategy and withdraw
deferred (queued, undispatched) submissions; dispatch queued cancels; cancel every working order; process venue
events until each cancel resolves; then write the terminal record and seal in one transaction under the lease.
Statuses: `stopped` (duration elapsed: `completed`; the controller's stop: `user_stop`; SIGTERM: see below),
`drained` ("Stop service"), `logout` (the controller's login ended, D24).
Storage exhaustion freezes admission and strategy, frees the terminal reserve, and attempts a `stopped` /
`storage_full` seal within the monotonic storage budget. If cleanup writes fail, the seal records unresolved work.
Halt withdraws queued submits and suspends strategy orders while leaving working orders and controller cancels live.

Who starts a logout end: the service's logind watcher (primary), or this worker's own watch of its controller's
login (a backstop that needs no gateway: check 8.6), or SIGTERM when the user manager stops at the last logout.
The worker is the authority on its controller's logout, as on who controls: it *observes* a logout only for its
current controller's login, and only once that login is closing or gone, whoever reported it (its own watch, the
service's watcher, SIGTERM), and journals `logout_observed`. From the earliest observation the logout budget runs
(D24: 30 s, monotonic clock) over whatever end is under way: past it the worker journals `end_budget_exceeded` and
exits without a terminal record, so the only outcome left is takeover's `interrupted` / `logout_timeout`; a clean seal
is decided inside the terminal transaction at least 1 s before the deadline. The service supervises only what the
worker recorded: `hello` reports the time left, or the journal's `logout_observed` if the worker does not answer;
its supervised stop is the backstop for a worker that cannot end itself (fault end_hang).
A logout end that begins while the system is stopping is recorded as D34's `stopped` / `system_shutdown`.
A SIGTERM is classified (D34, D24): the system is stopping -> `stopped`/`system_shutdown`; the controller's login
is closing or gone -> `logout` (`user_manager_stopping` when the user manager is stopping, else
`controller_logout`); the user manager is stopping with the controller still logged in -> `stopped`/
`user_manager_stopping`; otherwise `stopped`/`unit_stop`. A SIGTERM during an end already under way changes nothing.
§4 names `ExecStop=` for this; the spike uses the SIGTERM handler, which systemd reaches at the same point when no
ExecStop= is set, without starting another process inside the user manager's 5 s stop budget (M3-7).

Faults (spike only): hang_before_lease, children, drop_lease_after_start, stop_overrun (check 7); cancel_stall (the
venue never acknowledges a cancel: the end procedure overruns, check 8.5), end_hang (as cancel_stall, and the worker
also ignores its own logout budget: only the service's supervised stop ends it, check 8.5s), no_self_watch (this worker does not
watch its controller's login, so only the service or SIGTERM can start a logout end: check 8.7), late_last_ack (the
venue acknowledges a cancel after 29 s and the terminal write is delayed 2 s, so the last cancel resolves inside the
budget but the clean seal would land after it: check 8.5t).
"""

from __future__ import annotations

import contextlib
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

from . import __version__, lease, logins, paths
from .faults import killpoint

EX_INHERITED, EX_LEASE, EX_JOURNAL = 65, 66, 67
POLICY_REVISION = "synthetic-v1"
LEGACY_POLICY_REVISION = "legacy-m4"
MAX_OPEN_NOTIONAL = 1e12


def stop_context(session: str) -> str:
    """Why did SIGTERM arrive? Asked of the system and user managers. During shutdown the system bus may already be
    gone, so /run/nologin (created by systemd-user-sessions when it stops) backs it up. 1 s per query: the whole
    stop budget can be 5 s (M3-7)."""
    seen = {}
    for name, scope in (("system", ["systemctl"]), ("user", ["systemctl", "--user"])):
        try:
            r = subprocess.run([*scope, "is-system-running"], capture_output=True, text=True, timeout=1)
            seen[name] = r.stdout.strip() or f"rc={r.returncode}"
        except (OSError, subprocess.SubprocessError) as exc:
            seen[name] = f"error:{type(exc).__name__}"
    seen["nologin"] = os.path.exists("/run/nologin")
    log("stop_context", session=session, **seen)
    if seen["system"] == "stopping" or (seen["system"] not in ("running", "degraded") and seen["nologin"]):
        return "system_shutdown"
    if seen["user"] == "stopping":
        return "user_manager_stopping"
    return "unit_stop"


def log(event: str, **kw) -> None:
    try:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        with open(paths.state_dir() / "worker.log", "a") as f:
            f.write(json.dumps({"t": time.time(), "event": event, "pid": os.getpid(), **kw}) + "\n")
    except OSError as exc:
        if not lease.disk_full(exc):
            raise


def digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def session_fds(session: str, lease_id: "lease.LeaseId | None" = None) -> list[dict]:
    """Descriptors this process holds on the session's lease or journal files: matched by path AND by (dev, ino),
    so a descriptor opened through another name (a hard link, a moved file) is caught too (review M2)."""
    ids = set()
    if lease_id is not None:
        ids.add((lease_id.dev, lease_id.ino))
    for f in (lease.journal_path(session), lease.journal_path(session).with_name(lease.journal_path(session).name + "-wal")):
        try:
            st = os.stat(f)
            ids.add((st.st_dev, st.st_ino))
        except OSError:
            pass
    prefix = str(lease.sessions_dir()) + "/" + session
    out = []
    for name in os.listdir("/proc/self/fd"):
        try:
            tgt = os.readlink(f"/proc/self/fd/{name}")
            st = os.stat(f"/proc/self/fd/{name}")
        except OSError:
            continue
        if (st.st_dev, st.st_ino) in ids or tgt.startswith(prefix):
            flags = 0
            try:
                with open(f"/proc/self/fdinfo/{name}") as fi:
                    flags = int(next(ln for ln in fi if ln.startswith("flags:")).split()[1], 8)
            except (OSError, StopIteration):
                pass
            out.append({"fd": int(name), "target": tgt, "cloexec": bool(flags & 0o2000000)})
    return out


def refuse(code: str, rc: int, **kw) -> int:
    log("worker_refused", reason=code, **kw)
    print(json.dumps({"refused": code, **kw}), file=sys.stderr)
    return rc


class Worker:
    def __init__(self, session: str, generation: int, lease_id: lease.LeaseId, cfg: dict):
        self.session, self.generation, self.lease_id = session, generation, lease_id
        self.seconds = float(cfg.get("seconds", 600))
        self.fault = cfg.get("fault", "")
        self.controller = cfg.get("controller") or {}
        self.cancel_latency = float(cfg.get("cancel_latency", 0.5))
        self.strategy_rate = float(cfg.get("strategy_orders_per_second", 0))
        self.strategy_fill_after = float(cfg.get("strategy_fill_after", 0.2))
        self.logout_budget = float(cfg.get("logout_budget", 30))
        self.storage_budget = float(cfg.get("storage_budget", 30))
        self.end_deadline: float | None = None   # monotonic deadline from the earliest observed controller logout
        self.storage_deadline: float | None = None
        self.storage_done = threading.Event()
        self.process_worker = False
        self.logout_seen = False
        self.logout_detected_at: float | None = None
        self.invocation = os.environ.get("INVOCATION_ID")
        self.lock = threading.RLock()          # the journal connection and the in-memory queues
        self.end_request: tuple[str | None, str, str] | None = None   # (status, reason, source)
        self.ending = False
        self.ended = threading.Event()
        self.result: dict | None = None
        self.replaced_seen = False
        self.queue: list[dict] = []            # latency queue: receipted commands not yet dispatched
        self.venue: list[tuple[float, str, str]] = []   # (monotonic due, kind, order_id)
        self.storage_failed = False
        self.halted = False
        self.gate_events: dict[str, int] = {}

    # ---------------------------------------------------------------------------------------------- journal
    def ev(self, kind: str, payload=None) -> int:
        """One event row (caller holds the lock, usually inside tx())."""
        cur = self.db.execute("INSERT INTO events(generation, kind, payload, t) VALUES (?,?,?,?)",
                              (self.generation, kind, None if payload is None else json.dumps(payload), time.time()))
        return cur.lastrowid

    @contextlib.contextmanager
    def tx(self):
        with self.lock:
            try:
                self.db.execute("BEGIN IMMEDIATE")
                yield
                self.db.execute("COMMIT")
            except BaseException as exc:
                if isinstance(exc, Exception) and lease.disk_full(exc):
                    self.freeze_storage()
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def freeze_storage(self) -> None:
        with self.lock:
            if not self.storage_failed:
                self.storage_failed = True
                self.storage_deadline = time.monotonic() + self.storage_budget
                self.end_request = ("stopped", "storage_full", "storage_failure")
                if self.process_worker:
                    threading.Thread(target=self.storage_watchdog, daemon=True).start()
                log("storage_failure", session=self.session)

    def storage_watchdog(self) -> None:
        # The main loop usually exits first. Bound an unresponsive venue or a blocked SQLite call too.
        if not self.storage_done.wait(max(0, self.storage_deadline - time.monotonic())):
            os._exit(1)  # SIGTERM would run the ordinary stop path again

    # ---------------------------------------------------------------------------------------------- startup
    def start(self) -> int:
        self.process_worker = True
        inherited = session_fds(self.session, self.lease_id)
        if inherited:
            return refuse("inherited_descriptor", EX_INHERITED, session=self.session, fds=inherited)
        if self.fault == "hang_before_lease":
            log("fault_hang_before_lease", session=self.session, generation=self.generation)
            while True:
                time.sleep(3600)
        try:
            self.lease_fd = lease.acquire(self.session, self.lease_id)
        except lease.LeaseError as e:
            return refuse(e.code, EX_LEASE, session=self.session, detail=e.detail)
        try:
            self.db = lease.open_journal(self.session)
        except lease.JournalMissing as e:
            return refuse("journal_missing", EX_JOURNAL, session=self.session, detail=str(e))
        try:
            lease.check_journal_identity(self.db, self.session, self.lease_id)
        except lease.LeaseError as exc:
            return refuse(exc.code, EX_JOURNAL, session=self.session)
        head = lease.journal_head(self.db)
        if head["sealed"]:
            return refuse("session_sealed", EX_JOURNAL, session=self.session)
        if (head["generation"] or 0) >= self.generation:
            return refuse("stale_generation", EX_JOURNAL, session=self.session, journal=head["generation"])
        lease.upgrade_unsealed(self.db, self.session)
        with self.tx():
            self.db.execute("INSERT INTO generations VALUES (?,?,?,?,?,?)",
                            (self.generation, self.invocation, os.getpid(), lease.boot_id(),
                             paths.this_runtime(), time.time()))
            self.ev("controller_bound", {"controller": self.controller, "generation": self.generation})
        log("worker_started", session=self.session, generation=self.generation, invocation_id=self.invocation,
            controller=self.controller, lease_fds=session_fds(self.session, self.lease_id))
        signal.signal(signal.SIGTERM, lambda *_: self.on_sigterm())
        if self.fault == "drop_lease_after_start":
            import fcntl
            fcntl.flock(self.lease_fd, fcntl.LOCK_UN)
            log("fault_lease_dropped", session=self.session)
        if self.fault == "children":
            self.children_probe()  # before any thread exists, so the fork is clean
        self.serve_socket()
        return self.run()

    # ---------------------------------------------------------------------------------------------- socket
    def serve_socket(self) -> None:
        p = lease.worker_socket(self.session)
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        p.unlink(missing_ok=True)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        s.bind(str(p))
        os.chmod(p, 0o600)
        s.listen(16)
        self.sock = s
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        admissions = []
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            admissions = [event for event in admissions if not event.is_set()]
            admitted = threading.Event()
            threading.Thread(target=self._handle, args=(conn, tuple(admissions), admitted), daemon=True).start()
            admissions.append(admitted)

    def _handle(self, conn: socket.socket, previous: tuple[threading.Event, ...], admitted: threading.Event) -> None:
        with conn:
            try:
                _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.getuid():
                    log("worker_peer_refused", peer_uid=uid)
                    return
                conn.settimeout(10)
                with conn.makefile() as stream:
                    req = json.loads(stream.readline() or "{}")
                if not isinstance(req, dict):
                    return
                # A lost or timed-out delivery can still be in flight. A later lookup cannot overtake it.
                if req.get("cmd") in ("lookup", "halt", "reenable"):
                    for event in previous:
                        event.wait()
                elif req.get("cmd") not in ("submit", "cancel"):
                    admitted.set()  # a slow drain must not block later lookups or admission refusals
                try:
                    rep = self.dispatch_request(req)
                except Exception as exc:  # report the failure to the caller
                    if lease.disk_full(exc):
                        self.freeze_storage()
                        rep = {"error": "storage_failure"}
                    else:
                        log("request_error", cmd=req.get("cmd"), error=repr(exc))
                        rep = {"error": "worker_error"}
                admitted.set()
                conn.sendall((json.dumps(rep, default=str) + "\n").encode())
            except (OSError, ValueError):
                pass  # the peer vanished or the request could not be parsed
            finally:
                admitted.set()

    def dispatch_request(self, req: dict) -> dict:
        cmd = req.get("cmd")
        if cmd == "hello":
            return {"session": self.session, "generation": self.generation, "invocation_id": self.invocation,
                    "pid": os.getpid(), "lease_ino": self.lease_id.ino, "code_version": __version__,
                    "runtime": paths.this_runtime(), "controller": self.controller,
                    "state": "ending" if (self.end_request or self.ending) else "running",
                    "end_request": self.end_request,
                    "logout_deadline_in": (None if self.end_deadline is None
                                           else round(self.end_deadline - time.monotonic(), 3))}
        if cmd in ("submit", "cancel"):
            return self.receive_command(cmd, req)
        if cmd == "lookup":
            with self.lock:
                if req.get("generation") != self.generation:
                    return {"error": "generation_mismatch"}
                return {"lookup": True, "receipt": lease.receipt(self.db, req["command_id"])}
        if cmd == "control":
            return self.control(req)
        if cmd in ("halt", "reenable"):
            return self.paper_gate(req)
        if cmd == "state":
            return self.state()
        if cmd in ("stop", "end"):   # the controller's stop / end: checked and requested under one lock hold
            with self.lock:
                if self.storage_failed:
                    return {"error": "storage_failure"}
                if (bad := self.not_controller(req, cmd)) is not None:
                    return bad
                if cmd == "stop":
                    self.request_end("stopped", "user_stop", "controller")
                else:
                    self.request_end("drained", "user_end", "controller")
            self.ended.wait(30)
            return {"ended": bool((self.result or {}).get("terminal")), **(self.result or {})}
        if cmd == "drain":       # "Stop service"
            self.request_end("drained", req.get("reason", "drain"), "service_drain")
            self.ended.wait(30)
            return {"ended": bool((self.result or {}).get("terminal")), **(self.result or {})}
        if cmd == "logout":      # the service's logind watcher: returns at once; the service supervises the end
            with self.lock:      # checked against the CURRENT controller, under the lock control() takes
                mine = self.controller.get("login")
                st = logins.session_state(mine)
                if req.get("login") != mine:
                    log("logout_refused", session=self.session, why="not_controller_login", login=req.get("login"),
                        controller_login=mine)
                    return {"error": "not_controller_login", "controller_login": mine}
                if not logins.logged_out(st):
                    log("logout_refused", session=self.session, why="login_not_ended", login=mine, state=st)
                    return {"error": "login_not_ended", "state": st}
                self.observe_logout(mine, st, "service_watcher", float(req.get("detected_at") or time.time()))
                first = self.request_end("logout", req.get("reason", "controller_logout"), "service_watcher",
                                         detail={"login": mine, "login_state": st})
            return {"accepted": True, "first_request": first, "end_request": self.end_request,
                    "logout_deadline_in": round(self.end_deadline - time.monotonic(), 3)}
        return {"error": "unknown_command"}

    # ---------------------------------------------------------------------------------------------- authority
    def not_controller(self, req: dict, cmd: str) -> dict | None:
        """The worker is the authority on who controls (it journals every transfer). An order-changing request must
        name its current controller's login, whatever the gateway's app.db said. Called with self.lock held, in the
        same hold as the action it guards, so a transfer cannot slip in between (Codex passes 2 and 3)."""
        mine = self.controller.get("login")
        if req.get("login") == mine:
            return None
        log("command_refused", session=self.session, cmd=cmd, why="not_controller_login", login=req.get("login"),
            controller_login=mine)
        return {"error": "not_controller_login", "controller_login": mine, "controller": self.controller}

    def observe_logout(self, login: str, state: str | None, by: str, detected_wall: float) -> None:
        """Self.lock held; `login` already checked to be the current controller's, closing or gone. The budget runs
        from the earliest observation, whatever end is under way (a stop or drain that stalls is cut short too).
        Journal first, publish after: if the write fails nothing changes (Codex pass 6). Every observation that moves
        the deadline earlier is journalled too, so the service's fallback for a silent worker sees the earliest."""
        journalled = False
        if not self.logout_seen or detected_wall < self.logout_detected_at - 0.5:
            try:
                with self.tx():
                    self.ev("logout_observed", {"by": by, "login": login, "state": state, "detected_at": detected_wall,
                                                "budget": self.logout_budget})
            except Exception as exc:
                if lease.disk_full(exc):
                    self.set_deadline(detected_wall)  # enforce D24 even when the observation cannot be committed
                raise
            journalled = True
            self.logout_detected_at = min(self.logout_detected_at or detected_wall, detected_wall)
        self.logout_seen = True          # set right after the commit, before anything that could raise (pass 7)
        self.set_deadline(detected_wall)
        if journalled:
            log("logout_observed", session=self.session, by=by, login=login, state=state, detected_at=detected_wall)

    def set_deadline(self, detected_wall: float) -> None:
        """Logout budget on the monotonic clock, from the earliest detection (a wall-clock detection time from the
        service is converted once, on arrival)."""
        d = time.monotonic() - max(0.0, time.time() - detected_wall) + self.logout_budget
        self.end_deadline = d if self.end_deadline is None else min(self.end_deadline, d)

    COMMIT_MARGIN = 1.0   # a clean seal must START this long before the deadline, so its COMMIT lands before it

    def in_time(self) -> bool:
        return self.end_deadline is None or time.monotonic() <= self.end_deadline - self.COMMIT_MARGIN

    # ---------------------------------------------------------------------------------------------- commands
    def receive_command(self, kind: str, req: dict, *, strategy: bool = False) -> dict:
        """A command is admitted only after its receipt or final refusal commits."""
        cid = req["command_id"]
        supplied_digest = req.get("digest")
        with self.lock:
            # The M4 authority probe omits generation. An explicit mismatch always fails first;
            # missing generation never admits a command, even from the correct controller.
            if req.get("generation", self.generation) != self.generation:
                return {"error": "generation_mismatch"}
            if not strategy and (bad := self.not_controller(req, kind)) is not None:
                return bad
            if "generation" not in req:
                return {"error": "generation_mismatch"}
            if not strategy and (not self.controller.get("principal") or req.get("actor") != self.controller["principal"]):
                return {"error": "not_controller_actor"}
            if row := lease.receipt(self.db, cid):
                if row["digest"] == supplied_digest:
                    return {**self.admission_reply(row), "duplicate": True}
                conflict = {"error": "conflict", "command_id": cid, "journaled": False}
                if self.db.execute("SELECT 1 FROM seal").fetchone():
                    return {**conflict, "detail": "journal_sealed"}
                try:
                    with self.tx():
                        self.ev("command_conflict", {"command_id": cid, "digest": supplied_digest,
                                                     "existing_digest": row["digest"]})
                except Exception as exc:
                    if not lease.disk_full(exc):
                        raise
                    return {**conflict, "detail": "storage_failure"}
                return {**conflict, "journaled": True}
            if self.db.execute("SELECT 1 FROM seal").fetchone():
                # Immutable: there can never be an admission record for this new ID.
                return {"error": "admission_closed", "reason": "session_ending", "detail": "journal_sealed"}
            if not isinstance(supplied_digest, str):
                return {"error": "missing_digest"}

            body = {k: req.get(k) for k in ("order", "order_id")}
            delay = req.get("delay", 0)
            binding = {k: req.get(k) for k in ("approval_id", "actor", "login", "reason", "policy_revision")}
            try:
                with self.tx():
                    why = self.admission_refusal(kind, req, body, strategy)
                    status = "refused" if why else "received"
                    event = "command_received"
                    if why:
                        body["refusal_reason"] = why
                        body["authorization_reason"] = binding["reason"]
                        event = why if why in ("refused_expired", "refused_policy") else "command_refused"
                    eid = self.ev(event, {"command_id": cid, "kind": kind, "digest": supplied_digest, **binding,
                                          **body, "why": why, "delay": delay, "dispatch_expiry": req.get("dispatch_expiry")})
                    self.db.execute("INSERT INTO commands VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                    (cid, kind, supplied_digest, binding["approval_id"], binding["actor"],
                                     binding["login"], why or binding["reason"], body["order_id"], json.dumps(body),
                                     status, eid, eid if why else None, time.time()))
                    killpoint("wk_before_receipt_commit")
            except Exception as exc:
                if not lease.disk_full(exc):
                    raise
                return {"error": "refusal_pending", "reason": "storage_failure"}
            killpoint("wk_after_receipt_commit")
            if not why:
                self.queue.append({"command_id": cid, "kind": kind, **body, "due": time.monotonic() + delay})
            rec = lease.receipt(self.db, cid)
        log(event, session=self.session, command_id=cid, kind=kind, event_id=eid, refusal_reason=why)
        return self.admission_reply(rec)

    @staticmethod
    def admission_reply(receipt: dict) -> dict:
        if receipt["status"] == "refused":
            return {"error": receipt["refusal_reason"], "receipt": receipt}
        return {"receipt": receipt}

    def admission_refusal(self, kind: str, req: dict, body: dict, strategy: bool) -> str | None:
        """Run under the journal write lock, after generation, authority and idempotency checks."""
        if self.storage_failed:
            return "storage_failure"
        if self.end_request or self.ending:
            return "session_ending"
        if kind == "submit" and self.halted:
            return "halted"
        delay, expiry, policy = req.get("delay", 0), req.get("dispatch_expiry"), req.get("policy_revision")
        if not (isinstance(expiry, (int, float)) and math.isfinite(expiry)
                and isinstance(delay, (int, float)) and math.isfinite(delay) and delay >= 0):
            return "invalid_dispatch_timing"
        if time.time() >= expiry:
            return "refused_expired"
        if kind == "submit":
            intent = {"session": self.session, "order": body["order"], "delay": delay}
        else:
            intent = body if policy == LEGACY_POLICY_REVISION else {**body, "delay": delay}
        if req["digest"] != digest(intent):
            return "digest_mismatch"
        approved = kind == "cancel" or strategy or req.get("approval_id")
        if policy not in (POLICY_REVISION, LEGACY_POLICY_REVISION) or not approved:
            return "authorization_mismatch"
        if kind == "submit" and not self.permitted_order(body["order"]):
            return "refused_policy"
        if kind == "cancel":
            order = self.db.execute("SELECT status FROM orders WHERE order_id=?", (body["order_id"],)).fetchone()
            if not order or order[0] not in lease.ORDER_OPEN:
                return "order_not_working"
        return None

    def permitted_order(self, order: dict) -> bool:
        """One synthetic instrument. Reserve gross open notional in the receipt/working order projections."""
        if not isinstance(order, dict) or order.get("side", "buy") not in ("buy", "sell"):
            return False
        try:
            qty, price = (Decimal(str(order.get(k, 1))) for k in ("qty", "price"))
            for value in (qty, price):
                if not (value.is_finite() and 0 < value <= 1e9 and value % Decimal("0.00000001") == 0):
                    return False
        except (InvalidOperation, ValueError):
            return False
        fill = order.get("fill_after")
        if fill is not None and not (isinstance(fill, (int, float)) and math.isfinite(fill) and fill >= 0):
            return False
        # Dispatch moves a reservation from the command to the order in one transaction. Refusals,
        # withdrawals, fills and cancel acks release it by changing status.
        open_orders = self.db.execute("SELECT COALESCE(SUM(qty * price), 0) FROM orders "
                                      f"WHERE status IN {lease.ORDER_OPEN}").fetchone()[0]
        queued = self.db.execute("SELECT COALESCE(SUM(COALESCE(json_extract(payload, '$.order.qty'),1) * "
                                 "COALESCE(json_extract(payload, '$.order.price'),1)), 0) FROM commands "
                                 "WHERE kind='submit' AND status='received'").fetchone()[0]
        return open_orders + queued + float(qty * price) <= MAX_OPEN_NOTIONAL

    def control(self, req: dict) -> dict:
        # one lock hold (RLock) around the transaction AND the in-memory switch: nobody sees the new controller before
        # the COMMIT, nobody sees the old one after it, and a failed commit leaves the old one (Codex pass 4)
        with self.lock:
            if self.storage_failed:
                return {"error": "storage_failure"}
            with self.tx():   # commits on leaving this block, with the lock still held
                if self.end_request or self.ending or self.logout_seen:
                    return {"error": "session_ending"}
                if (req.get("from") or {}).get("login") != self.controller.get("login"):   # the gateway is stale
                    log("control_refused", session=self.session, why="controller_mismatch", frm=req.get("from"),
                        controller=self.controller)
                    return {"error": "controller_mismatch", "controller": self.controller}
                eid = self.ev("control_transferred", {"from": req["from"], "to": req["to"],
                                                      "reason": req.get("reason"),
                                                      "transfer_id": req.get("transfer_id"), "mode": req.get("mode")})
            self.controller = req["to"]   # only after the COMMIT, in the same lock hold
        log("control_transferred", session=self.session, event_id=eid, frm=req["from"], to=req["to"])
        return {"event_id": eid, "controller": self.controller}

    def state(self) -> dict:
        with self.lock:
            orders = [dict(zip(["order_id", "command_id", "side", "qty", "price", "status"], r)) for r in
                      self.db.execute("SELECT order_id, command_id, side, qty, price, status FROM orders ORDER BY t")]
            columns = ("command_id", "kind", "status", "order_id", "approval_id", "received_event", "resolving_event")
            cmds = [dict(zip(columns, r)) for r in self.db.execute(f"SELECT {', '.join(columns)} FROM commands ORDER BY t")]
            queued = [q["command_id"] for q in self.queue]
        return {"orders": orders, "commands": cmds, "queued": queued, "controller": self.controller,
                "ending": bool(self.end_request or self.ending), "storage_failure": self.storage_failed,
                "halted": self.halted}

    def paper_gate(self, req: dict) -> dict:
        """Commit the latch and all queued submit withdrawals under the dispatch lock."""
        halt = req["cmd"] == "halt"
        with self.lock:
            if req.get("generation") != self.generation:
                return {"error": "generation_mismatch"}
            actor = req.get("actor")
            mcp_halt = halt and req.get("actor_kind") == "mcp" and isinstance(actor, str) and actor.startswith("mcp:")
            if not mcp_halt:
                if (bad := self.not_controller(req, req["cmd"])) is not None:
                    return bad
                if req.get("actor_kind") != "human" or actor != self.controller.get("principal"):
                    return {"error": "not_controller_actor"}
            op = req["operation_id"]
            if op in self.gate_events:
                return {"event_id": self.gate_events[op], "halted": self.halted}
            if self.end_request or self.ending or self.db.execute("SELECT 1 FROM seal").fetchone():
                return {"error": "session_ending"}
            withdrawn = [q for q in self.queue if halt and q["kind"] == "submit"]
            with self.tx():
                eid = self.ev("halted" if halt else "reenabled", {"actor": actor, "login": req.get("login"),
                              "reason": req.get("reason"), "operation_id": op})
                for q in withdrawn:
                    cid = q["command_id"]
                    resolving = self.ev("withdrawn_by_halt", {"command_id": cid, "halt_event": eid})
                    self.db.execute("UPDATE commands SET status='withdrawn', resolving_event=? WHERE command_id=?",
                                    (resolving, cid))
            self.halted = halt
            self.gate_events[op] = eid
            for q in withdrawn:
                self.queue.remove(q)
            return {"event_id": eid, "halted": halt}

    def dispatch_due(self, now: float, submits: bool = True) -> None:
        """Dispatch due queued commands, then apply due venue acknowledgements."""
        with self.lock:
            if self.storage_failed and not self.ending:
                return
            submits = submits and not (self.end_request or self.ending or self.storage_failed or self.halted)
            due = [q for q in self.queue if q["due"] <= now and (submits or q["kind"] == "cancel")]
            for q in due:
                (self._dispatch_submit if q["kind"] == "submit" else self._dispatch_cancel)(q)
                self.queue.remove(q)
            for v in sorted(v for v in self.venue if v[0] <= now):
                (self._fill if v[1] == "fill" else self._cancel_acked)(v[2])
                self.venue.remove(v)

    def _dispatch_submit(self, q: dict) -> None:
        oid = f"{q['command_id']}-o"
        o = q["order"] or {}
        with self.tx():
            self.ev("command_dispatched", {"command_id": q["command_id"]})
            self.db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?)",
                            (oid, q["command_id"], o.get("side", "buy"), float(o.get("qty", 1)),
                             float(o.get("price", 1.0)), "working", time.time()))
            eid = self.ev("order_accepted", {"order_id": oid, "command_id": q["command_id"], **o})
            self.db.execute("UPDATE commands SET status='accepted', order_id=?, resolving_event=? WHERE command_id=?",
                            (oid, eid, q["command_id"]))
        killpoint("wk_after_dispatch_commit")
        if o.get("fill_after") is not None:
            self.venue.append((time.monotonic() + o["fill_after"], "fill", oid))

    def _dispatch_cancel(self, q: dict) -> None:
        with self.tx():
            st = self.db.execute("SELECT status FROM orders WHERE order_id=?", (q["order_id"],)).fetchone()
            if not st or st[0] not in lease.ORDER_OPEN:   # the order already resolved
                eid = self.ev("cancel_rejected", {"command_id": q["command_id"], "order_id": q["order_id"],
                                                  "why": "order_not_working"})
                self.db.execute("UPDATE commands SET status='rejected', resolving_event=? WHERE command_id=?",
                                (eid, q["command_id"]))
            else:
                self.ev("cancel_requested", {"command_id": q["command_id"], "order_id": q["order_id"]})
                self.db.execute("UPDATE orders SET status='pending_cancel' WHERE order_id=?", (q["order_id"],))
                self.db.execute("UPDATE commands SET status='dispatched' WHERE command_id=?", (q["command_id"],))
        if st and st[0] == "working":
            killpoint("wk_after_dispatch_commit")
        if st and st[0] == "working" and self.fault not in ("cancel_stall", "end_hang"):
            lat = 29.0 if self.fault == "late_last_ack" else self.cancel_latency
            self.venue.append((time.monotonic() + lat, "cancel", q["order_id"]))

    def _cancel_acked(self, oid: str) -> None:
        row = self.db.execute("SELECT status, command_id FROM orders WHERE order_id=?", (oid,)).fetchone()
        if row[0] != "pending_cancel":
            return  # a fill won the race
        with self.tx():
            eid = self.ev("order_cancelled", {"order_id": oid})
            self.db.execute("UPDATE orders SET status='cancelled' WHERE order_id=?", (oid,))
            self.db.execute("UPDATE commands SET status='cancelled', resolving_event=? WHERE command_id=? "
                            "OR (kind='cancel' AND order_id=? AND status='dispatched')", (eid, row[1], oid))
        killpoint("wk_after_cancel_ack_commit")

    def _fill(self, oid: str) -> None:
        cid, side, qty, price, status, approval, actor = self.db.execute(
            "SELECT o.command_id, o.side, o.qty, o.price, o.status, c.approval_id, c.actor FROM orders o "
            "JOIN commands c ON o.command_id=c.command_id WHERE o.order_id=?", (oid,)).fetchone()
        if status not in lease.ORDER_OPEN:
            return  # a cancel won the race
        position_delta = qty if side == "buy" else -qty
        cash_delta = -position_delta * price
        with self.tx():
            eid = self.ev("order_filled", {"order_id": oid, "command_id": cid, "approval_id": approval,
                                           "actor": actor, "side": side, "qty": qty, "price": price})
            self.db.execute("UPDATE orders SET status='filled' WHERE order_id=?", (oid,))
            self.db.execute("UPDATE commands SET status='filled', resolving_event=? WHERE command_id=?", (eid, cid))
            self.db.execute("INSERT INTO positions SELECT ?, ?, ? + COALESCE((SELECT quantity FROM positions "
                            "ORDER BY event_id DESC LIMIT 1), 0)", (eid, position_delta, position_delta))
            self.db.execute("INSERT INTO cash SELECT ?, ?, ? + COALESCE((SELECT balance FROM cash "
                            "ORDER BY event_id DESC LIMIT 1), 0)", (eid, cash_delta, cash_delta))
            self.db.execute("INSERT INTO attribution VALUES (?,?,?,?)", (eid, cid, approval, actor))
            cancels = self.db.execute("SELECT command_id FROM commands WHERE kind='cancel' AND order_id=? "
                                      "AND status='dispatched'", (oid,)).fetchall()
            for (cancel_id,) in cancels:
                rejected = self.ev("cancel_rejected", {"command_id": cancel_id, "order_id": oid, "why": "filled"})
                self.db.execute("UPDATE commands SET status='rejected', resolving_event=? WHERE command_id=?",
                                (rejected, cancel_id))
        killpoint("wk_after_fill_commit")

    # ---------------------------------------------------------------------------------------------- ending
    def request_end(self, status: str | None, reason: str, source: str, detail: dict | None = None) -> bool:
        """First request wins; later ones are logged and change nothing (the end procedure is idempotent)."""
        with self.lock:
            if self.end_request is None and not self.ending:
                self.end_request = (status, reason, source)
                log("end_requested", session=self.session, status=status, reason=reason, source=source, **(detail or {}))
                return True
        log("end_request_ignored", session=self.session, status=status, reason=reason, source=source,
            current=self.end_request)
        return False

    def on_sigterm(self) -> None:
        log("sigterm", session=self.session, ending=self.ending, end_request=self.end_request)
        self.request_end(None, "sigterm", "sigterm")

    def classify_sigterm(self) -> tuple[str, str]:
        ctx = stop_context(self.session)
        login_state = logins.session_state(self.controller.get("login"))
        log("sigterm_classified", session=self.session, stop_context=ctx, controller_login=self.controller.get("login"),
            controller_login_state=login_state)
        if ctx == "system_shutdown":
            return "stopped", "system_shutdown"
        if self.controller.get("login") and logins.logged_out(login_state):
            return "logout", ("user_manager_stopping" if ctx == "user_manager_stopping" else "controller_logout")
        return "stopped", ctx

    def watch_controller(self) -> None:
        """Backstop for the service's logind watcher: needs no gateway (check 8.6). Runs during an end too, so a
        stop or drain under way when the controller logs out gets the logout budget."""
        if self.fault == "no_self_watch" or self.logout_seen or not self.controller.get("login"):
            return
        login = self.controller.get("login")
        st = logins.session_state(login)
        if not logins.logged_out(st):
            return
        with self.lock:   # a transfer (control(), same lock) may have moved control meanwhile: re-check
            if self.controller.get("login") != login:
                return
            self.observe_logout(login, st, "worker", time.time())
            self.request_end("logout", "controller_logout", "worker_watcher", detail={"login": login, "login_state": st})

    def end_procedure(self) -> None:
        status, reason, source = self.end_request
        if reason == "sigterm":
            status, reason = self.classify_sigterm()
            with self.lock:
                self.end_request = (status, reason, source)
                if status == "logout":
                    self.observe_logout(self.controller.get("login"), None, "sigterm", time.time())
        elif status == "logout" and stop_context(self.session) == "system_shutdown":
            status, reason = "stopped", "system_shutdown"   # logins close during shutdown too: that is D34's case
        self.ending = True
        t0 = time.time()
        if status == "logout" and not self.logout_seen:   # (cannot happen: every logout path observes first)
            with self.lock:
                self.observe_logout(self.controller.get("login"), None, source, t0)
        # The budget applies once a controller logout is observed, whatever this end is; the deadline is re-read
        # live (a later report may carry an earlier detection).
        budgeted = lambda: self.end_deadline is not None and self.fault != "end_hang"   # noqa: E731
        with self.tx():
            self.ev("end_started", {"status": status, "reason": reason, "source": source,
                                    "controller": self.controller})
            self.ev("strategy_suspended", None)
        log("end_started", session=self.session, status=status, reason=reason, source=source)
        if status == "stopped" and reason in ("system_shutdown", "unit_stop", "user_manager_stopping") \
                and self.fault == "stop_overrun":   # the stop procedure overruns its budget (check 7.8o, D34)
            with self.tx():
                self.ev("fault_stop_overrun", reason)
            log("fault_stop_overrun", session=self.session, reason=reason)
            time.sleep(600)  # SIGKILL arrives first; no terminal record is written
        with self.lock:
            # deferred submissions are withdrawn, never dispatched; queued cancels go out now
            for q in [q for q in self.queue if q["kind"] == "submit"]:
                with self.tx():
                    eid = self.ev("command_withdrawn", {"command_id": q["command_id"], "why": f"withdrawn_by_{status}"})
                    self.db.execute("UPDATE commands SET status='withdrawn', resolving_event=? WHERE command_id=?",
                                    (eid, q["command_id"]))
                self.queue.remove(q)
            for q in [q for q in self.queue if q["kind"] == "cancel"]:
                self._dispatch_cancel(q)
                self.queue.remove(q)
            # every order still working gets a cancel from the end procedure (receipted like any command)
            for (oid,) in self.db.execute("SELECT order_id FROM orders WHERE status='working'").fetchall():
                cid = f"end-{status}-{oid}"
                with self.tx():
                    eid = self.ev("command_received", {"command_id": cid, "kind": "cancel", "order_id": oid,
                                                       "actor": "end_procedure", "reason": status})
                    self.db.execute("INSERT INTO commands VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                    (cid, "cancel", digest({"order_id": oid}), None, "end_procedure", None, status,
                                     oid, json.dumps({"order_id": oid}), "received", eid, None, time.time()))
                    killpoint("wk_before_receipt_commit")
                killpoint("wk_after_receipt_commit")
                q = {"command_id": cid, "order_id": oid, "kind": "cancel", "due": time.monotonic()}
                self.queue.append(q)
                self._dispatch_cancel(q)
                self.queue.remove(q)
        log("end_cancels_sent", session=self.session, unresolved=lease.unresolved(self.db))
        while True:   # process venue events until each cancel resolves (cancel_stall: never)
            if self.storage_overdue():
                self.result = {"abandoned": "storage_budget_exceeded"}
                return
            self.dispatch_due(time.monotonic(), submits=False)
            self.watch_controller()
            if self.storage_failed and reason != "storage_full":
                return  # a socket write failed after this end started; run() enters storage recovery
            with self.lock:
                left = lease.unresolved(self.db)
            if not left:
                break
            if budgeted() and time.monotonic() > self.end_deadline:
                # D24: past the budget the end is no longer graceful; leave the terminal record to takeover
                with self.tx():
                    self.ev("end_budget_exceeded", {"status": status, "reason": reason, "budget": self.logout_budget,
                                                    "unresolved": left})
                log("end_budget_exceeded", session=self.session, budget=self.logout_budget, unresolved=left,
                    seconds=round(time.time() - t0, 3))
                self.result = {"abandoned": "end_budget_exceeded"}
                return
            time.sleep(0.05)
        if self.fault == "late_last_ack":
            time.sleep(2)
        with self.lock:
            if self.storage_failed and reason != "storage_full":
                return
            res = self.seal(status, reason, self.in_time if budgeted() else None)
        if res.get("past_deadline"):   # the last cancel resolved, but after the budget: still not a clean end
            if self.storage_overdue():
                self.result = {"abandoned": "storage_budget_exceeded"}
                return
            with self.tx():
                self.ev("end_budget_exceeded", {"status": status, "reason": reason, "budget": self.logout_budget,
                                                "unresolved": [], "at": "terminal"})
            log("end_budget_exceeded", session=self.session, budget=self.logout_budget, unresolved=[], at="terminal")
            self.result = {"abandoned": "end_budget_exceeded"}
            return
        log("worker_terminal", session=self.session, status=status, reason=reason, source=source,
            seconds=round(time.time() - t0, 3), result=self.result)

    def seal(self, status: str, reason: str, in_time) -> dict:
        def before_deadlines():
            return not self.storage_overdue() and (in_time is None or in_time())

        res = lease.write_terminal(self.db, status, reason, "worker", self.generation, in_time=before_deadlines)
        if res.get("terminal"):
            self.storage_done.set()
            if not res["already_sealed"]:
                killpoint("wk_after_terminal_commit")
            self.result = res
            try:
                lease.release_reserve(self.session)
            except OSError as exc:
                log("reserve_cleanup_failed", session=self.session, error=str(exc))
        return res

    def storage_overdue(self) -> bool:
        return self.storage_deadline is not None and time.monotonic() >= self.storage_deadline

    def end_for_storage(self) -> None:
        try:
            lease.release_reserve(self.session)
            if self.storage_overdue():
                self.result = {"abandoned": "storage_budget_exceeded"}
                return
            with self.tx():
                self.ev("storage_failure", {"budget": self.storage_budget})
            self.end_procedure()
        except Exception as exc:
            if not lease.disk_full(exc):
                raise
            try:
                # Cleanup itself could not commit. The terminal records the last durable event and unresolved work.
                with self.lock:
                    self.seal("stopped", "storage_full", self.in_time)
            except Exception as terminal_exc:
                if not lease.disk_full(terminal_exc):
                    raise
        if not self.result:
            self.result = {"abandoned": "storage_budget_exceeded" if self.storage_overdue() else "storage_full"}
            log("storage_terminal_pending", session=self.session)

    # ---------------------------------------------------------------------------------------------- run
    def run_strategy(self) -> None:
        end = time.monotonic() + self.seconds
        next_tick = time.monotonic()
        next_order = next_tick
        poll = min(0.1, 1 / self.strategy_rate) if self.strategy_rate > 0 else 0.1
        while self.end_request is None:
            now = time.monotonic()
            self.dispatch_due(now)
            if now >= next_tick and self.end_request is None:
                next_tick += 1
                with self.tx():
                    if not self.storage_failed:
                        self.ev("tick")
                if not self.replaced_seen and not lease.path_still_names(self.session, self.lease_id):
                    self.replaced_seen = True  # we still hold the real inode; the new path is refused to everyone
                    with self.tx():
                        self.ev("lease_path_replaced")
                    log("lease_path_replaced_detected", session=self.session)
            if self.strategy_rate > 0 and now >= next_order:
                next_order = now + 1 / self.strategy_rate
                with self.lock:
                    if not self.halted and self.end_request is None:
                        order = {"side": "buy", "qty": 1, "price": 1.0, "fill_after": self.strategy_fill_after}
                        self.receive_command("submit", {
                            "command_id": f"strategy-{self.generation}-{time.monotonic_ns()}",
                            "generation": self.generation, "actor": "strategy", "policy_revision": POLICY_REVISION,
                            "dispatch_expiry": time.time() + 30, "reason": "synthetic_strategy", "order": order,
                            "digest": digest({"session": self.session, "order": order, "delay": 0})}, strategy=True)
            self.watch_controller()
            if now >= end:
                self.request_end("stopped", "completed", "duration")
                break
            time.sleep(poll)

    def run(self) -> int:
        try:
            self.run_strategy()
            if not self.storage_failed:
                self.end_procedure()
        except Exception as exc:
            if not lease.disk_full(exc):
                raise
            self.freeze_storage()
        if self.storage_failed and not self.result:
            self.end_for_storage()
        self.ended.set()
        if not self.storage_failed or (self.result or {}).get("terminal"):
            time.sleep(0.5)  # let a waiting caller read the result
        self.sock.close()
        lease.worker_socket(self.session).unlink(missing_ok=True)
        return 0

    # ---------------------------------------------------------------------------------------------- fault: children
    def children_probe(self) -> None:
        lp = str(lease.lease_path(self.session))
        probe = ("import os,json,sys;fds={n:os.readlink('/proc/self/fd/'+n) for n in os.listdir('/proc/self/fd') "
                 "if os.path.exists('/proc/self/fd/'+n)};print(json.dumps([v for v in fds.values() "
                 f"if v.startswith({lp!r})]))")
        res = {}
        for label, kw in (("exec_close_fds_false", {"close_fds": False}),
                          ("exec_close_fds_true", {"close_fds": True, "pass_fds": ()})):
            r = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, **kw)
            res[label] = {"lease_descriptors_seen": json.loads(r.stdout or "[]")}
        # an un-exec'd fork shares every descriptor, O_CLOEXEC or not: it must not be able to act as the holder
        rfd, wfd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(rfd)
            out = {"inherited": session_fds(self.session, self.lease_id)}
            try:
                fd = lease.acquire(self.session, self.lease_id)
                out["acquire"] = "ACQUIRED"
                os.close(fd)
            except lease.LeaseError as e:
                out["acquire"] = e.code
            out["startup_check"] = "inherited_descriptor" if out["inherited"] else "passed"
            os.write(wfd, json.dumps(out).encode())
            os._exit(0)
        os.close(wfd)
        data = b""
        while chunk := os.read(rfd, 65536):
            data += chunk
        os.close(rfd)
        os.waitpid(pid, 0)
        res["fork_without_exec"] = json.loads(data)
        res["worker_lease_fds"] = session_fds(self.session, self.lease_id)
        with self.tx():
            self.ev("children_probe", res)
        log("children_probe", session=self.session, result=res)


def main() -> int:
    session, generation, lid = sys.argv[1], int(sys.argv[2]), lease.LeaseId.parse(sys.argv[3])
    cfg = json.loads(sys.argv[4])
    import nautilus_trader  # noqa: F401  (maps the engine's native library, as a real worker does)
    from nautilus_trader.model import Price  # noqa: F401

    return Worker(session, generation, lid, cfg).start()


if __name__ == "__main__":
    sys.exit(main())
