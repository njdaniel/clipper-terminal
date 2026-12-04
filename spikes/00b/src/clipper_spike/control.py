"""Session controllers, approvals and delivery (overview §7, D24; proof 0B checks 8–9).

* Each paper session has exactly one controller: a human principal bound to a logind session (its *login*) and a
  client. It is set at session creation to the creating caller, who must be a human in an `active` login (paper
  workers start only while the requesting login is active, §4).
* Only the controller may approve, cancel, stop or end the session, or release control. Everyone else (other
  logins of the same user, callers with no login, MCP principals) may view and prepare; MCP can never control.
* Control moves only by an explicit transfer: *release* (the controller names the login that receives it) or
  *take* (a human in another active login, with confirmation; the previous controller is notified). The worker
  journals `control_transferred` with both principals, both logins and the reason (the journal has one writer);
  then one app.db transaction moves the controller, bumps its epoch and invalidates every approval still pending
  under the previous one.
* Approving consumes the approval and writes the outbox row in one app.db transaction, checking that the approval
  was prepared under the current controller (its epoch); the command is then delivered to the worker, which
  commits the receipt with the approval binding. A retry loop resumes pending rows with the same ID after a
  restart. At expiry only an authoritative lookup can settle an unknown outcome.
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import sqlite3
import threading
import time
import uuid

from . import launcher, lease, logins
from .faults import killpoint
from .session_worker import LEGACY_POLICY_REVISION, POLICY_REVISION, digest

DEFAULT_DISPATCH_TTL = 30.0


def init_db(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS controllers(
        session TEXT PRIMARY KEY, principal TEXT NOT NULL, login TEXT NOT NULL, client TEXT, via TEXT,
        boot_id TEXT NOT NULL, epoch INTEGER NOT NULL, since REAL NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS approvals(
        approval_id TEXT PRIMARY KEY, session TEXT NOT NULL, intent TEXT NOT NULL, digest TEXT NOT NULL,
        prepared_by TEXT NOT NULL, controller_epoch INTEGER NOT NULL, state TEXT NOT NULL, reason TEXT,
        command_id TEXT, created REAL NOT NULL, updated REAL NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS outbox(
        command_id TEXT PRIMARY KEY, session TEXT NOT NULL, generation INTEGER NOT NULL, kind TEXT NOT NULL,
        digest TEXT NOT NULL, approval_id TEXT, actor TEXT NOT NULL, login TEXT, reason TEXT, payload TEXT NOT NULL,
        state TEXT NOT NULL, receipt TEXT, created REAL NOT NULL, updated REAL NOT NULL,
        dispatch_expiry REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        policy_revision TEXT NOT NULL DEFAULT 'synthetic-v1')""")
    if "dispatch_expiry" not in {r[1] for r in c.execute("PRAGMA table_info(outbox)")}:
        c.execute("BEGIN IMMEDIATE")
        try:
            if "dispatch_expiry" not in {r[1] for r in c.execute("PRAGMA table_info(outbox)")}:
                c.execute("ALTER TABLE outbox ADD COLUMN dispatch_expiry REAL NOT NULL DEFAULT 0")
                c.execute("ALTER TABLE outbox ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
                c.execute("ALTER TABLE outbox ADD COLUMN policy_revision TEXT NOT NULL DEFAULT 'synthetic-v1'")
                c.execute("UPDATE outbox SET dispatch_expiry=created+?, attempts=(state!='pending'), policy_revision=?, "
                          "state=CASE WHEN state='delivery_failed' THEN 'pending' ELSE state END",
                          (dispatch_ttl(), LEGACY_POLICY_REVISION))
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
    c.execute("""CREATE TABLE IF NOT EXISTS control_transfers(
        transfer_id TEXT PRIMARY KEY, session TEXT NOT NULL, mode TEXT NOT NULL, frm TEXT NOT NULL, too TEXT NOT NULL,
        reason TEXT, journal_event INTEGER, invalidated TEXT NOT NULL, t REAL NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS notifications(
        id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, to_login TEXT, kind TEXT NOT NULL,
        detail TEXT, t REAL NOT NULL)""")


_ctl_lock = threading.Lock()   # control actions are serialised: a transfer and an approval never interleave
_delivery_lock = threading.Lock()  # socket attempts and expiry lookups cannot overtake one another


def dispatch_ttl() -> float:
    return float(launcher.spike_config().get("dispatch_ttl_seconds", DEFAULT_DISPATCH_TTL))


def serialised(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        with _ctl_lock:
            return fn(*a, **kw)
    return wrapper


@contextlib.contextmanager
def tx():
    c = launcher.db()
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()


CTRL_COLS = ["session", "principal", "login", "client", "via", "boot_id", "epoch", "since"]


def controller(session: str) -> dict | None:
    c = launcher.db()
    try:
        r = c.execute(f"SELECT {', '.join(CTRL_COLS)} FROM controllers WHERE session=?", (session,)).fetchone()
    finally:
        c.close()
    return dict(zip(CTRL_COLS, r)) if r else None


def who(pid: int | None, grant: dict | None, client: str | None) -> dict:
    """The caller: an MCP principal (grant), or a human principal with the login its process belongs to."""
    if grant:
        return {"kind": "mcp", "principal": grant["principal"], "login": None, "via": "grant", "client": client}
    lg = logins.login_of_pid(pid) if pid else {"login": None, "via": "no_peer_pid"}
    return {"kind": "human", "principal": f"human:{os.getuid()}", "login": lg.get("login"), "via": lg.get("via"),
            "login_state": lg.get("state"), "client": client or "unknown", "pid": pid}


def party(w: dict) -> dict:
    return {"principal": w["principal"], "login": w["login"], "client": w.get("client")}


class Refused(Exception):
    def __init__(self, status: int, code: str, **detail):
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail

    def body(self) -> dict:
        return {"error": self.code, **self.detail}


def _log(event: str, **kw) -> None:
    launcher.log(event, **kw)


def check_creator(w: dict) -> None:
    """Session creation: refused unless the caller is a human in an active login (it becomes the controller)."""
    if w["kind"] != "human":
        raise Refused(403, "mcp_cannot_control", caller=w)
    if not w["login"]:
        raise Refused(403, "no_login", caller=w)
    if w.get("login_state") != "active":
        raise Refused(403, "login_not_active", caller=w)


def bind_creator(session: str, w: dict) -> dict:
    check_creator(w)
    rec = {"session": session, "principal": w["principal"], "login": w["login"], "client": w["client"],
           "via": w["via"], "boot_id": launcher.lease.boot_id(), "epoch": 1, "since": time.time()}
    with tx() as c:
        c.execute("INSERT INTO controllers VALUES (?,?,?,?,?,?,?,?)", tuple(rec[k] for k in CTRL_COLS))
    _log("controller_bound", **rec)
    return rec


_unsure: set[str] = set()   # sessions whose controller the gateway could not confirm with the worker


def ensure_known(session: str) -> None:
    """After a transfer whose outcome is unknown and the worker could not be asked, every control action on the
    session is refused until the worker answers and app.db follows it (Codex pass 3)."""
    if session not in _unsure:
        return
    its = launcher.intents("session=? AND state='running'", (session,))
    s = launcher.unit_show(its[0]["unit"]) if its else {}
    hello = launcher.worker_call(session, {"cmd": "hello"}, timeout=5,
                                 expect_pid=int(s.get("MainPID") or 0)) if its else {}
    if (hello.get("controller") or {}).get("login"):
        reconcile(session, hello["controller"])
        _unsure.discard(session)
        _log("controller_confirmed", session=session, controller=hello["controller"])
        return
    raise Refused(503, "controller_unknown", detail="the worker could not confirm who controls this session")


def require_controller(session: str, w: dict, action: str) -> dict:
    ensure_known(session)
    ctrl = controller(session)
    if ctrl is None:
        raise Refused(404, "no_such_session")
    if ctrl["boot_id"] != launcher.lease.boot_id():   # logind IDs are reused across boots
        raise Refused(409, "controller_not_current", action=action)
    if w.get("login_state") not in ("active", "online") and w["kind"] == "human" and w["login"] == ctrl["login"]:
        _log("control_refused", session=session, action=action, why="login_not_active", caller=w)
        raise Refused(403, "login_not_active", action=action, login_state=w.get("login_state"))
    if w["kind"] == "mcp":
        _log("control_refused", session=session, action=action, why="mcp_cannot_control", caller=w)
        raise Refused(403, "mcp_cannot_control", action=action)
    if not w["login"] or w["login"] != ctrl["login"] or w["principal"] != ctrl["principal"]:
        _log("control_refused", session=session, action=action, why="not_controller", caller=w,
             controller_login=ctrl["login"])
        raise Refused(403, "not_controller", action=action, caller_login=w["login"], controller_login=ctrl["login"])
    return ctrl


def running_intent(session: str) -> dict:
    if (launcher.session_row(session) or {}).get("status") == "finalization_pending":
        raise Refused(409, "finalization_pending")
    its = launcher.intents("session=? AND state='running'", (session,))
    if not its:
        raise Refused(409, "session_not_running")
    return its[0]


def reconcile(session: str, journal_controller: dict) -> None:
    """Adoption: if the worker (the journal's one writer) names another controller than app.db, as after a crash
    between the worker's control_transferred commit and the app.db update, app.db follows the worker."""
    ctrl = controller(session)
    if not ctrl or not journal_controller.get("login") or journal_controller["login"] == ctrl["login"]:
        return
    now = time.time()
    with tx() as c:
        pend = [r[0] for r in c.execute("SELECT approval_id FROM approvals WHERE session=? AND state='pending'",
                                        (session,))]
        c.execute("UPDATE approvals SET state='invalidated', reason='control_transferred', updated=? "
                  "WHERE session=? AND state='pending'", (now, session))
        c.execute("UPDATE controllers SET principal=?, login=?, client=?, via=?, epoch=epoch+1, since=? WHERE session=?",
                  (journal_controller.get("principal"), journal_controller["login"], journal_controller.get("client"),
                   "reconciled_from_journal", now, session))
    _log("controller_reconciled_from_journal", session=session, app_db=ctrl, journal=journal_controller,
         approvals_invalidated=pend)


# ---------------------------------------------------------------------------------------------------- orders
@serialised
def prepare(session: str, w: dict, order: dict, delay: float) -> dict:
    ctrl = controller(session)
    if ctrl is None:
        raise Refused(404, "no_such_session")
    intent = {"session": session, "order": order, "delay": delay}
    rec = {"approval_id": uuid.uuid4().hex[:12], "session": session, "intent": json.dumps(intent),
           "digest": digest(intent), "prepared_by": json.dumps(party(w)), "controller_epoch": ctrl["epoch"],
           "state": "pending"}
    now = time.time()
    with tx() as c:
        c.execute("INSERT INTO approvals VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (rec["approval_id"], session, rec["intent"], rec["digest"], rec["prepared_by"],
                   rec["controller_epoch"], "pending", None, None, now, now))
    _log("approval_prepared", session=session, approval_id=rec["approval_id"], controller_epoch=ctrl["epoch"],
         prepared_by=party(w))
    return {**rec, "intent": intent, "prepared_by": party(w)}


def approval(approval_id: str) -> dict | None:
    c = launcher.db()
    try:
        r = c.execute("SELECT approval_id, session, intent, digest, prepared_by, controller_epoch, state, reason, "
                      "command_id FROM approvals WHERE approval_id=?", (approval_id,)).fetchone()
    finally:
        c.close()
    if not r:
        return None
    keys = ["approval_id", "session", "intent", "digest", "prepared_by", "controller_epoch", "state", "reason",
            "command_id"]
    a = dict(zip(keys, r))
    a["intent"], a["prepared_by"] = json.loads(a["intent"]), json.loads(a["prepared_by"])
    return a


def outbox(where: str, args: tuple = ()) -> list[dict]:
    with contextlib.closing(launcher.db_readonly()) as c:
        c.row_factory = sqlite3.Row
        out = [dict(r) for r in c.execute(f"SELECT * FROM outbox WHERE {where} ORDER BY created, command_id", args)]
    for row in out:
        row["payload"] = {**json.loads(row["payload"]), "generation": row["generation"],
                          "policy_revision": row["policy_revision"], "dispatch_expiry": row["dispatch_expiry"]}
        row["receipt"] = json.loads(row["receipt"]) if row["receipt"] else None
    return out


def enqueue(c, it: dict, row: dict, now: float) -> None:
    c.execute("INSERT INTO outbox (command_id, session, generation, kind, digest, approval_id, actor, login, reason, "
              "payload, state, created, updated, dispatch_expiry, policy_revision) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?)",
              (row["command_id"], it["session"], it["generation"], row["cmd"], row["digest"], row["approval_id"],
               row["actor"], row["login"], row["reason"], json.dumps(row), now, now, now + dispatch_ttl(), POLICY_REVISION))


def record_delivery(command_id: str, state: str, rep: dict) -> None:
    with tx() as c:
        c.execute("UPDATE outbox SET state=?, receipt=?, updated=? WHERE command_id=? AND state='pending'",
                  (state, json.dumps(rep), time.time(), command_id))


def expiry_lookup(it: dict, row: dict, session_row: dict, unit: dict, pid: int | None) -> dict:
    command_id = row["command_id"]
    session = row["session"]
    if pid is not None:
        return launcher.worker_call(session, {"cmd": "lookup", "command_id": command_id,
                                              "generation": it["generation"]}, timeout=2, expect_pid=pid)
    if not launcher.unit_inactive(unit) or not launcher.same_invocation(it, unit) or it["state"] != "ended":
        return {"error": "receipt_lookup_pending"}
    lid = launcher.lease_id(session_row)
    try:
        fd = lease.acquire(session, lid)
    except lease.LeaseError:
        return {"error": "receipt_lookup_pending"}
    try:
        with contextlib.closing(lease.open_journal(session, readonly=True)) as c:
            lease.check_journal_identity(c, session, lid)
            head = lease.journal_head(c)
            if head["sealed"] and (head["generation"] or 0) <= it["generation"]:
                return {"lookup": True, "receipt": lease.receipt(c, command_id)}
        return {"error": "receipt_lookup_pending"}
    finally:
        os.close(fd)


def deliver(command_id: str) -> dict:
    """Attempt one delivery, or settle an expired row. Only an authoritative answer can settle expiry."""
    with _delivery_lock:
        row, = outbox("command_id=?", (command_id,))
        if row["state"] != "pending":
            return row["receipt"]
        session, generation = row["session"], row["generation"]
        intents = launcher.intents("session=? AND generation=?", (session, generation))
        if not intents:
            return {"error": "no_launch_intent"}
        it = intents[0]
        session_row = launcher.session_row(session)
        if not session_row:
            return {"error": "no_such_session"}
        unit = launcher.unit_show(it["unit"])
        pid = launcher.worker_pid(it, session_row, unit)
        expires = row["dispatch_expiry"]
        if time.time() >= expires:
            rep = expiry_lookup(it, row, session_row, unit, pid)
            if not rep.get("lookup"):
                return rep
            killpoint("gw_after_expiry_lookup")
            receipt = rep.get("receipt")
            if receipt is None:
                record_delivery(command_id, "expired_undelivered", rep)
            elif receipt["digest"] == row["digest"]:
                record_delivery(command_id, "receipted", rep)
            else:
                rep = {"error": "conflict", "command_id": command_id}
                record_delivery(command_id, "conflict", rep)
            return rep
        if pid is None or it["state"] != "running" or session_row["status"] == "finalization_pending":
            return {"error": "delivery_pending"}
        with tx() as c:
            updated = c.execute("UPDATE outbox SET attempts=attempts+1, updated=? WHERE command_id=? "
                                "AND state='pending' AND dispatch_expiry>?", (time.time(), command_id, time.time()))
            if not updated.rowcount:
                return {"error": "dispatch_expired"}
        rep = launcher.worker_call(session, row["payload"], timeout=2, expect_pid=pid, deadline=expires)
        if rep.get("receipt"):
            killpoint("gw_after_receipt_reply")
            record_delivery(command_id, "receipted", rep)
        elif rep.get("error") == "conflict":
            record_delivery(command_id, "conflict", rep)
    return rep


def try_delivery(command_id: str) -> dict:
    try:
        return deliver(command_id)
    except (sqlite3.Error, OSError, lease.LeaseError, lease.JournalMissing) as exc:
        launcher.log_once(f"outbox:{command_id}", "outbox_retry", command_id=command_id, error=str(exc))
        return {"error": "storage_failure" if lease.disk_full(exc) else "delivery_pending"}


def delivery_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            for row in outbox("state='pending'"):
                if stop.is_set():
                    return
                try_delivery(row["command_id"])
        except (sqlite3.Error, OSError) as exc:
            launcher.log_once("delivery_loop", "outbox_scan_failed", error=str(exc))
        stop.wait(0.25)


@serialised
def approve(session: str, approval_id: str, w: dict) -> dict:
    ctrl = require_controller(session, w, "approve")
    it = running_intent(session)
    cid = uuid.uuid4().hex[:12]
    with _delivery_lock:
        with tx() as c:
            a = c.execute("SELECT session, intent, digest, controller_epoch, state, command_id FROM approvals "
                          "WHERE approval_id=?", (approval_id,)).fetchone()
            if not a or a[0] != session:
                raise Refused(404, "no_such_approval")
            if a[4] != "pending":
                raise Refused(409, f"approval_{a[4]}", approval_id=approval_id, command_id=a[5])
            cur = c.execute("SELECT principal, login, boot_id, epoch FROM controllers WHERE session=?",
                            (session,)).fetchone()
            if not cur or cur[:3] != (w["principal"], w["login"], ctrl["boot_id"]):
                raise Refused(409, "controller_not_current", action="approve")
            now = time.time()
            stale = a[3] != cur[3]
            if stale:
                c.execute("UPDATE approvals SET state='invalidated', reason='controller_changed', updated=? "
                          "WHERE approval_id=?", (now, approval_id))
            else:
                intent = json.loads(a[1])
                c.execute("UPDATE approvals SET state='consumed', command_id=?, updated=? WHERE approval_id=?",
                          (cid, now, approval_id))
                row = {"cmd": "submit", "command_id": cid, "digest": a[2], "approval_id": approval_id,
                       "actor": w["principal"], "login": w["login"], "reason": "approved", "order": intent["order"],
                       "delay": intent["delay"]}
                enqueue(c, it, row, now)
        if stale:
            raise Refused(409, "approval_invalidated", approval_id=approval_id)
        killpoint("gw_after_outbox_commit")
    _log("approval_consumed", session=session, approval_id=approval_id, command_id=cid, controller=ctrl["login"])
    return {"approval_id": approval_id, "command_id": cid, "worker": try_delivery(cid)}


@serialised
def cancel(session: str, order_id: str, w: dict, delay: float) -> dict:
    require_controller(session, w, "cancel")
    it = running_intent(session)
    cid = uuid.uuid4().hex[:12]
    body = {"order": None, "order_id": order_id, "delay": delay}
    row = {"cmd": "cancel", "command_id": cid, "digest": digest(body), "approval_id": None, "actor": w["principal"],
           "login": w["login"], "reason": "controller_cancel", "order_id": order_id, "delay": delay}
    now = time.time()
    with _delivery_lock:
        with tx() as c:
            enqueue(c, it, row, now)
        killpoint("gw_after_outbox_commit")
    return {"command_id": cid, "worker": try_delivery(cid)}


@serialised
def end(session: str, w: dict) -> dict:
    require_controller(session, w, "end")
    it = running_intent(session)
    s = launcher.unit_show(it["unit"])
    return launcher.worker_call(session, {"cmd": "end", "login": w["login"]}, timeout=35,
                                expect_pid=int(s.get("MainPID") or 0))


@serialised
def stop(session: str, w: dict) -> dict:
    require_controller(session, w, "stop")
    it = running_intent(session)
    s = launcher.unit_show(it["unit"])
    return launcher.worker_call(session, {"cmd": "stop", "login": w["login"]}, timeout=35,
                                expect_pid=int(s.get("MainPID") or 0))


# ---------------------------------------------------------------------------------------------------- transfer
def transfer(session: str, w: dict, mode: str, to: dict, reason: str) -> dict:
    """Journal first (the worker, under the lease), then one app.db transaction: controller, epoch, approvals."""
    ensure_known(session)
    ctrl = controller(session)
    it = running_intent(session)
    if launcher.ending(session):
        raise Refused(409, "session_ending")
    tid = uuid.uuid4().hex[:12]
    frm = {"principal": ctrl["principal"], "login": ctrl["login"], "client": ctrl["client"]}
    s = launcher.unit_show(it["unit"])
    rep = launcher.worker_call(session, {"cmd": "control", "from": frm, "to": to, "reason": reason, "mode": mode,
                                         "transfer_id": tid}, timeout=10, expect_pid=int(s.get("MainPID") or 0))
    if not rep.get("event_id"):
        # No journal event ID: refused, or the reply was lost (timeout, EOF) after the worker may have committed.
        # Ask the worker, which is the authority, and make app.db follow it either way (Codex pass 2).
        hello = launcher.worker_call(session, {"cmd": "hello"}, timeout=5, expect_pid=int(s.get("MainPID") or 0))
        now_ctrl = (hello.get("controller") or {})
        _log("transfer_unclear", session=session, transfer_id=tid, reply=rep, worker_controller=now_ctrl)
        if not now_ctrl.get("login"):   # outcome unknown: fence control until the worker answers
            _unsure.add(session)
            raise Refused(503, "controller_unknown", worker=rep)
        reconcile(session, now_ctrl)
        if now_ctrl.get("login") == to["login"]:   # it was journalled: the transfer happened
            return {"transfer_id": tid, "mode": mode, "from": frm, "to": to, "journal_event": None,
                    "reply_lost": True, "controller": controller(session)}
        raise Refused(409, "transfer_not_journalled", worker=rep, controller=controller(session))
    now = time.time()
    with tx() as c:
        pend = [r[0] for r in c.execute("SELECT approval_id FROM approvals WHERE session=? AND state='pending'",
                                        (session,))]
        c.execute("UPDATE approvals SET state='invalidated', reason='control_transferred', updated=? "
                  "WHERE session=? AND state='pending'", (now, session))
        c.execute("UPDATE controllers SET principal=?, login=?, client=?, via=?, epoch=epoch+1, since=? WHERE session=?",
                  (to["principal"], to["login"], to.get("client"), to.get("via"), now, session))
        c.execute("INSERT INTO control_transfers VALUES (?,?,?,?,?,?,?,?,?)",
                  (tid, session, mode, json.dumps(frm), json.dumps(to), reason, rep.get("event_id"), json.dumps(pend),
                   now))
        c.execute("INSERT INTO notifications(session, to_login, kind, detail, t) VALUES (?,?,?,?,?)",
                  (session, frm["login"], {"take": "control_taken", "release": "control_released"}[mode],
                   json.dumps({"to": to, "reason": reason}), now))
    _log("control_transferred", session=session, transfer_id=tid, mode=mode, frm=frm, to=to, reason=reason,
         journal_event=rep.get("event_id"), approvals_invalidated=pend)
    return {"transfer_id": tid, "mode": mode, "from": frm, "to": to, "journal_event": rep.get("event_id"),
            "approvals_invalidated": pend, "controller": controller(session)}


@serialised
def take(session: str, w: dict, confirm: bool, reason: str) -> dict:
    ctrl = controller(session)
    if ctrl is None:
        raise Refused(404, "no_such_session")
    if w["kind"] != "human":
        raise Refused(403, "mcp_cannot_control")
    if not w["login"] or w.get("login_state") != "active":
        raise Refused(403, "login_not_active", caller=w)
    if w["login"] == ctrl["login"]:
        raise Refused(409, "already_controller")
    if not confirm:
        raise Refused(428, "confirmation_required", controller_login=ctrl["login"])
    return transfer(session, w, "take", {**party(w), "via": w["via"]}, reason or "taken")


@serialised
def release(session: str, w: dict, to_login: str, reason: str) -> dict:
    require_controller(session, w, "release")
    st = logins.session_state(to_login)
    if st != "active" or logins.session_uid(to_login) != os.getuid():
        raise Refused(409, "target_login_not_active", to_login=to_login, state=st)
    return transfer(session, w, "release", {"principal": w["principal"], "login": to_login, "client": None,
                                            "via": "release"}, reason or "released")
