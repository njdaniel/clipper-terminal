"""Session lease and journal (overview §7 "Lease and fencing", "Terminal record and seal"; proof 0B check 7).

* The lease file `sessions/<id>.lock` is created ONCE, at session creation, and never replaced. Its identity is
  recorded then (app.db and the journal's meta row) and passed to the worker on its command line:
  (dev, inode) AND a random nonce written into the file. Inode numbers are reused once a file is freed (review
  I1: the evidence showed a new session's lock getting a freed session's inode), so the nonce is what makes a
  replacement - delete and re-create, or another session's lock moved over the path - detectable.
* Whoever takes the lease (the worker at launch, the service at takeover) opens the path with O_CLOEXEC and
  O_NOFOLLOW, never O_CREAT, and is refused unless the descriptor's inode AND nonce are the recorded ones,
  `flock` succeeds without blocking, and the path still names that inode once the lock is held. A replaced or
  removed lock path is therefore refused, never silently re-created.
* Who holds the lease is read from /proc/locks (holder PID), without taking it (review M3).
* The journal (WAL, synchronous=FULL) is created with the session, before launch, and is never created again:
  every later open uses mode=rw (review I3). The terminal record and the seal row are written in one
  transaction under the lease; triggers abort every later INSERT/UPDATE/DELETE on every ledger table,
  including the seal row.
"""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

from . import paths

LEDGER_TABLES = ("meta", "generations", "events", "commands", "orders", "terminal", "seal")
COMMAND_OPEN = ("received", "dispatched")          # a receipt not yet resolved
ORDER_OPEN = ("working", "pending_cancel")          # an order still live at the (synthetic) venue
NONCE_LEN = 32  # hex characters


class LeaseError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


class LeaseId(tuple):
    """(dev, ino, nonce). Serialised as 'dev:ino:nonce' on the worker's command line."""

    def __new__(cls, dev: int, ino: int, nonce: str):
        return super().__new__(cls, (int(dev), int(ino), str(nonce)))

    dev = property(lambda s: s[0])
    ino = property(lambda s: s[1])
    nonce = property(lambda s: s[2])

    def arg(self) -> str:
        return f"{self.dev}:{self.ino}:{self.nonce}"

    @classmethod
    def parse(cls, s: str) -> "LeaseId":
        dev, ino, nonce = s.split(":")
        return cls(int(dev), int(ino), nonce)


def sessions_dir() -> Path:
    return paths.data_dir() / "sessions"


def lease_path(session: str) -> Path:
    return sessions_dir() / f"{session}.lock"


def journal_path(session: str) -> Path:
    return sessions_dir() / f"{session}.journal.db"


def worker_socket(session: str) -> Path:
    return paths.run_dir() / "sessions" / f"{session}.sock"


def boot_id() -> str:
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def _fsync_dir(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def create_lease(session: str) -> LeaseId:
    """Session creation only: O_EXCL, so an existing path is never reused or replaced."""
    d = sessions_dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    nonce = secrets.token_hex(NONCE_LEN // 2)
    fd = os.open(lease_path(session), os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, nonce.encode())
        os.fsync(fd)
        st = os.fstat(fd)
    finally:
        os.close(fd)
    _fsync_dir(d)
    return LeaseId(st.st_dev, st.st_ino, nonce)


def _read_nonce(fd: int) -> str:
    return os.pread(fd, NONCE_LEN + 1, 0).decode(errors="replace")


def acquire(session: str, expected: LeaseId) -> int:
    """Take the lease or raise LeaseError(lease_missing | lease_path_replaced | lease_held). Returns the fd."""
    p = lease_path(session)
    try:
        fd = os.open(p, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise LeaseError("lease_missing", str(p))
    except OSError as exc:  # ELOOP: a symlink was put at the path
        raise LeaseError("lease_path_replaced", f"open: {exc}")
    st = os.fstat(fd)
    if (st.st_dev, st.st_ino) != (expected.dev, expected.ino):
        os.close(fd)
        raise LeaseError("lease_path_replaced", f"path names inode {st.st_ino}, recorded {expected.ino}")
    if _read_nonce(fd) != expected.nonce:
        os.close(fd)
        raise LeaseError("lease_path_replaced", f"inode {st.st_ino} matches but its nonce does not (inode reused)")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise LeaseError("lease_held", "flock would block")
    try:  # the path must still name the locked inode (it could have been swapped between open and flock)
        st2 = os.stat(p, follow_symlinks=False)
    except FileNotFoundError:
        os.close(fd)
        raise LeaseError("lease_missing", "removed while locking")
    if (st2.st_dev, st2.st_ino) != (expected.dev, expected.ino):
        os.close(fd)
        raise LeaseError("lease_path_replaced", f"swapped while locking: {st2.st_ino}")
    return fd


def lease_holders(expected: LeaseId) -> list[int]:
    """PIDs holding an flock on the recorded inode, from /proc/locks; never takes the lock itself."""
    want = f"{os.major(expected.dev):02x}:{os.minor(expected.dev):02x}:{expected.ino}"
    pids = []
    with open("/proc/locks") as f:
        for line in f:
            parts = line.split()
            if "->" in parts:  # a blocked waiter, not a holder
                continue
            if len(parts) >= 6 and parts[1] == "FLOCK" and parts[5] == want:
                pids.append(int(parts[4]))
    return pids


def path_identity(session: str, expected: LeaseId) -> str:
    """Does the lock path still name the recorded file (inode and nonce)? Never locks. Returns 'ok' or a code."""
    try:
        fd = os.open(lease_path(session), os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    except FileNotFoundError:
        return "lease_missing"
    except OSError:
        return "lease_path_replaced"
    try:
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) != (expected.dev, expected.ino) or _read_nonce(fd) != expected.nonce:
            return "lease_path_replaced"
        return "ok"
    finally:
        os.close(fd)


def path_still_names(session: str, expected: LeaseId) -> bool:
    try:
        st = os.stat(lease_path(session), follow_symlinks=False)
    except FileNotFoundError:
        return False
    return (st.st_dev, st.st_ino) == (expected.dev, expected.ino)


# ---------------------------------------------------------------------------------------------------- journal
class JournalMissing(Exception):
    pass


def open_journal(session: str, readonly: bool = False) -> sqlite3.Connection:
    """Never creates: a journal exists from session creation on, so a missing one is an error (review I3)."""
    p = journal_path(session)
    if not p.exists():
        raise JournalMissing(str(p))
    c = sqlite3.connect(f"file:{p}?mode={'ro' if readonly else 'rw'}", uri=True, isolation_level=None, timeout=10,
                        check_same_thread=False)
    if not readonly:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")
    return c


def create_journal(session: str, lease_id: LeaseId) -> None:
    c = sqlite3.connect(journal_path(session), isolation_level=None, timeout=10)
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")
        c.execute("BEGIN IMMEDIATE")
        c.execute("CREATE TABLE meta(key INTEGER PRIMARY KEY CHECK(key=1), session TEXT NOT NULL, "
                  "lease_dev INTEGER NOT NULL, lease_ino INTEGER NOT NULL, lease_nonce TEXT NOT NULL, "
                  "created REAL NOT NULL)")
        c.execute("CREATE TABLE generations(generation INTEGER PRIMARY KEY, invocation_id TEXT, pid INTEGER, "
                  "boot_id TEXT, runtime TEXT, started REAL NOT NULL)")
        c.execute("CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, generation INTEGER NOT NULL, "
                  "kind TEXT NOT NULL, payload TEXT, t REAL NOT NULL)")
        # check 8 (M4): receipts with their approval binding, and the orders they produce (synthetic venue)
        c.execute("CREATE TABLE commands(command_id TEXT PRIMARY KEY, kind TEXT NOT NULL, digest TEXT NOT NULL, "
                  "approval_id TEXT, actor TEXT, login TEXT, reason TEXT, order_id TEXT, payload TEXT, "
                  "status TEXT NOT NULL, received_event INTEGER, resolving_event INTEGER, t REAL NOT NULL)")
        c.execute("CREATE TABLE orders(order_id TEXT PRIMARY KEY, command_id TEXT NOT NULL, side TEXT NOT NULL, "
                  "qty REAL NOT NULL, price REAL NOT NULL, status TEXT NOT NULL, t REAL NOT NULL)")
        c.execute("CREATE TABLE terminal(key INTEGER PRIMARY KEY CHECK(key=1), status TEXT NOT NULL, "
                  "reason TEXT, written_by TEXT NOT NULL, generation INTEGER, last_event_id INTEGER, "
                  "unresolved_receipts TEXT NOT NULL, t REAL NOT NULL)")
        c.execute("CREATE TABLE seal(key INTEGER PRIMARY KEY CHECK(key=1), terminal_status TEXT NOT NULL, "
                  "t REAL NOT NULL)")
        for t in LEDGER_TABLES:
            for op in ("INSERT", "UPDATE", "DELETE"):
                c.execute(f"CREATE TRIGGER sealed_{t}_{op.lower()} BEFORE {op} ON {t} "
                          f"WHEN EXISTS (SELECT 1 FROM seal) BEGIN SELECT RAISE(ABORT, 'journal sealed'); END")
        c.execute("INSERT INTO meta VALUES (1,?,?,?,?,?)",
                  (session, lease_id.dev, lease_id.ino, lease_id.nonce, time.time()))
        c.execute("COMMIT")
    finally:
        c.close()
    _fsync_dir(sessions_dir())


def journal_head(c: sqlite3.Connection) -> dict:
    gen = c.execute("SELECT MAX(generation) FROM generations").fetchone()[0]
    last = c.execute("SELECT MAX(id) FROM events").fetchone()[0]
    term = c.execute("SELECT status, reason, written_by, generation, t FROM terminal").fetchone()
    sealed = c.execute("SELECT COUNT(*) FROM seal").fetchone()[0] == 1
    return {"generation": gen, "last_event_id": last, "sealed": sealed,
            "terminal": dict(zip(["status", "reason", "written_by", "generation", "t"], term)) if term else None}


def unresolved(c: sqlite3.Connection) -> list[dict]:
    """Receipts not yet resolved and orders still live: what a takeover lists, and what a clean end must clear.
    A journal created before M4 has no commands/orders tables: nothing is unresolved (Codex pass 2)."""
    have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"commands", "orders"} <= have:
        return []
    out = [{"command_id": r[0], "kind": r[1], "status": r[2], "order_id": r[3]} for r in c.execute(
        f"SELECT command_id, kind, status, order_id FROM commands WHERE status IN {COMMAND_OPEN} ORDER BY t")]
    out += [{"order_id": r[0], "status": r[1]} for r in c.execute(
        f"SELECT order_id, status FROM orders WHERE status IN {ORDER_OPEN} ORDER BY t")]
    return out


def last_event(c: sqlite3.Connection, kind: str) -> dict | None:
    r = c.execute("SELECT id, payload, t FROM events WHERE kind=? ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
    if not r:
        return None
    try:
        payload = json.loads(r[1]) if r[1] else None
    except ValueError:
        payload = r[1]
    return {"id": r[0], "payload": payload, "t": r[2]}


def generation_row(c: sqlite3.Connection, generation: int) -> dict | None:
    r = c.execute("SELECT generation, invocation_id, pid, boot_id FROM generations WHERE generation=?",
                  (generation,)).fetchone()
    return dict(zip(["generation", "invocation_id", "pid", "boot_id"], r)) if r else None


def write_terminal(c: sqlite3.Connection, status: str, reason: str | None, written_by: str,
                   generation: int | None, unresolved: list | None = None, in_time=None) -> dict:
    """Terminal record + seal in ONE transaction. Idempotent: an already sealed journal is left untouched.
    With `in_time` (a callable), the deadline is checked inside the transaction, after the write lock is held: if it
    returns False, nothing is written (a logout end may not seal a clean record after its budget, D24). The caller
    builds in a margin for the inserts and the COMMIT itself."""
    c.execute("BEGIN IMMEDIATE")
    try:
        if c.execute("SELECT COUNT(*) FROM seal").fetchone()[0]:
            c.execute("ROLLBACK")
            return {"already_sealed": True, **journal_head(c)}
        if in_time is not None and not in_time():
            c.execute("ROLLBACK")
            return {"past_deadline": True, **journal_head(c)}
        last = c.execute("SELECT MAX(id) FROM events").fetchone()[0]
        now = time.time()
        c.execute("INSERT INTO terminal VALUES (1,?,?,?,?,?,?,?)",
                  (status, reason, written_by, generation, last, json.dumps(unresolved or []), now))
        c.execute("INSERT INTO seal VALUES (1,?,?)", (status, now))
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    return {"already_sealed": False, **journal_head(c)}
