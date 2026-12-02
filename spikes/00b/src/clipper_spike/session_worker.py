"""Synthetic paper-session worker (proof 0B check 7). Runs as a transient systemd user unit launched by the
service's worker launcher, pinned to the runtime interpreter by absolute path:

  /opt/clipper/<v>/venv/bin/python -I -m clipper_spike.session_worker <session> <generation> <dev>:<ino>:<nonce> <seconds> [fault]

Startup, in order (a refusal exits before anything is written to the journal):
  1. refuse any inherited descriptor that refers to the session's lease or journal (`inherited_descriptor`);
  2. take the lease on the recorded inode (lease.acquire: `lease_missing`, `lease_path_replaced`, `lease_held`);
  3. check the journal (meta inode matches, not sealed, generation is newer) and commit the generation row;
  4. listen on its private socket ($XDG_RUNTIME_DIR/clipper/sessions/<id>.sock, peer UID checked) for
     `hello` (adoption reads the generation, InvocationID and lease from here) and `drain`.
Then it commits one synthetic event a second. It ends through the end procedure, writing the terminal record
and seal in one transaction under the lease: `drained` on a drain request, `stopped` when its duration elapses
(reason `completed`) or on SIGTERM. A SIGTERM's reason records what stopped the unit: `system_shutdown` (the system
manager is stopping), `user_manager_stopping`, or `unit_stop` (review I4). It spawns children only with close_fds and no passed descriptors.

Faults (spike only): hang_before_lease (leaves the launch intent in `starting`), children (spawns an exec'd
child with and without close_fds and forks an un-exec'd one, and records what each could see and do),
drop_lease_after_start (releases the flock after starting: the negative control for adoption's lease check).
"""

from __future__ import annotations

import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

from . import __version__, lease, paths

EX_INHERITED, EX_LEASE, EX_JOURNAL = 65, 66, 67


def stop_context(session: str) -> str:
    """Why did SIGTERM arrive? Asked of the system and user managers when the worker ends. During shutdown the
    system bus may already be gone, so /run/nologin (created by systemd-user-sessions when it stops) backs it up."""
    seen = {}
    for name, scope in (("system", ["systemctl"]), ("user", ["systemctl", "--user"])):
        try:
            r = subprocess.run([*scope, "is-system-running"], capture_output=True, text=True, timeout=3)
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
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    with open(paths.state_dir() / "worker.log", "a") as f:
        f.write(json.dumps({"t": time.time(), "event": event, "pid": os.getpid(), **kw}) + "\n")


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
    def __init__(self, session: str, generation: int, lease_id: lease.LeaseId, seconds: float, fault: str):
        self.session, self.generation, self.lease_id = session, generation, lease_id
        self.seconds, self.fault = seconds, fault
        self.invocation = os.environ.get("INVOCATION_ID")
        self.lock = threading.Lock()
        self.end_request: tuple[str, str] | None = None
        self.ended = threading.Event()
        self.result: dict | None = None
        self.replaced_seen = False

    # ---------------------------------------------------------------------------------------------- startup
    def start(self) -> int:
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
        meta = self.db.execute("SELECT lease_dev, lease_ino, lease_nonce FROM meta").fetchone()
        head = lease.journal_head(self.db)
        if tuple(meta) != tuple(self.lease_id):
            return refuse("journal_lease_mismatch", EX_JOURNAL, session=self.session)
        if head["sealed"]:
            return refuse("session_sealed", EX_JOURNAL, session=self.session)
        if (head["generation"] or 0) >= self.generation:
            return refuse("stale_generation", EX_JOURNAL, session=self.session, journal=head["generation"])
        with self.lock:
            self.db.execute("INSERT INTO generations VALUES (?,?,?,?,?,?)",
                            (self.generation, self.invocation, os.getpid(), lease.boot_id(),
                             paths.this_runtime(), time.time()))
        log("worker_started", session=self.session, generation=self.generation, invocation_id=self.invocation,
            lease_fds=session_fds(self.session, self.lease_id))
        signal.signal(signal.SIGTERM, lambda *_: self.request_end("stopped", "sigterm"))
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
        s.listen(8)
        self.sock = s
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.getuid():
                log("worker_peer_refused", peer_uid=uid)
                return
            conn.settimeout(60)
            req = json.loads(conn.makefile().readline() or "{}")
            if req.get("cmd") == "hello":
                rep = {"session": self.session, "generation": self.generation, "invocation_id": self.invocation,
                       "pid": os.getpid(), "lease_ino": self.lease_id.ino, "code_version": __version__,
                       "runtime": paths.this_runtime(), "state": "ending" if self.end_request else "running"}
            elif req.get("cmd") == "drain":
                self.request_end("drained", req.get("reason", "drain"))
                self.ended.wait(30)
                rep = {"ended": self.ended.is_set(), **(self.result or {})}
            else:
                rep = {"error": "unknown_command"}
            conn.sendall((json.dumps(rep) + "\n").encode())

    def request_end(self, status: str, reason: str) -> None:
        if self.end_request is None:
            self.end_request = (status, reason)

    # ---------------------------------------------------------------------------------------------- run
    def run(self) -> int:
        end = time.monotonic() + self.seconds
        while self.end_request is None:
            with self.lock:
                self.db.execute("INSERT INTO events(generation, kind, payload, t) VALUES (?,?,?,?)",
                                (self.generation, "tick", None, time.time()))
            if not self.replaced_seen and not lease.path_still_names(self.session, self.lease_id):
                self.replaced_seen = True  # we still hold the real inode; the new path is refused to everyone
                with self.lock:
                    self.db.execute("INSERT INTO events(generation, kind, payload, t) VALUES (?,?,?,?)",
                                    (self.generation, "lease_path_replaced", None, time.time()))
                log("lease_path_replaced_detected", session=self.session)
            if time.monotonic() >= end:
                self.request_end("stopped", "completed")
                break
            for _ in range(5):
                if self.end_request:
                    break
                time.sleep(0.2)
        status, reason = self.end_request
        if reason == "sigterm":
            reason = stop_context(self.session)
            if self.fault == "stop_overrun":  # the stop procedure overruns TimeoutStopSec (check 7.8o, D34)
                with self.lock:
                    self.db.execute("INSERT INTO events(generation, kind, payload, t) VALUES (?,?,?,?)",
                                    (self.generation, "fault_stop_overrun", reason, time.time()))
                log("fault_stop_overrun", session=self.session, reason=reason)
                time.sleep(600)  # SIGKILL arrives first; no terminal record is written
        # end procedure: (no orders in the synthetic session) then the terminal record + seal, under the lease
        with self.lock:
            self.result = lease.write_terminal(self.db, status, reason, "worker", self.generation)
        log("worker_terminal", session=self.session, status=status, reason=reason, result=self.result)
        self.ended.set()
        time.sleep(0.5)  # let a waiting drain caller read the result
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
        with self.lock:
            self.db.execute("INSERT INTO events(generation, kind, payload, t) VALUES (?,?,?,?)",
                            (self.generation, "children_probe", json.dumps(res), time.time()))
        log("children_probe", session=self.session, result=res)


def main() -> int:
    session, generation, lid, seconds = sys.argv[1], int(sys.argv[2]), lease.LeaseId.parse(sys.argv[3]), float(sys.argv[4])
    fault = sys.argv[5] if len(sys.argv) > 5 else ""
    import nautilus_trader  # noqa: F401  (maps the engine's native library, as a real worker does)
    from nautilus_trader.model import Price  # noqa: F401

    return Worker(session, generation, lid, seconds, fault).start()


if __name__ == "__main__":
    sys.exit(main())
