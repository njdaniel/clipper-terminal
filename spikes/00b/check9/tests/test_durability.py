"""Local check 9 regressions. Uses real SQLite, Unix sockets and worker subprocesses, with a fake unit manager."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import functools
import io
import json
import os
from pathlib import Path
import signal
import select
import struct
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from clipper_spike import cli, control, launcher, lease, paths, publication, service
from clipper_spike.session_worker import POLICY_REVISION, Worker, digest

HUMAN = {"kind": "human", "principal": "human:test", "login": "test-login", "login_state": "active",
         "client": "test", "via": "test"}
ACTIVE = {"ActiveState": "active", "InvocationID": "test-invocation"}
INACTIVE = {"ActiveState": "inactive", "InvocationID": "test-invocation"}
FULL = "database or disk is full"


def can_bind(root):
    with socket.socket(socket.AF_UNIX) as sock:
        try:
            sock.bind(f"{root}/test.sock")
        except OSError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES):
                return False
            raise
        return True


def pipe_call(write_fd, read_fd, session, command, timeout=5, expect_pid=None, deadline=None):
    """Test-only transport for a sandbox that disallows bind(), still across a real process boundary."""
    if deadline is not None and time.time() >= deadline:
        return {"error": "dispatch_expired"}
    try:
        os.write(write_fd, (json.dumps(command) + "\n").encode())
    except BrokenPipeError:
        return {"error": "worker_unreachable"}
    if not select.select([read_fd], [], [], timeout)[0]:
        return {"error": "worker_unreachable"}
    with os.fdopen(os.dup(read_fd), "rb", buffering=0) as stream:
        line = stream.readline()
    return json.loads(line) if line else {"error": "worker_unreachable"}


def serve_pipes(worker):
    from types import SimpleNamespace

    worker.sock = SimpleNamespace(close=lambda: None)

    def run():
        with os.fdopen(0, "rb", buffering=0, closefd=False) as stream:
            for line in stream:
                reply = worker.dispatch_request(json.loads(line))
                os.write(1, (json.dumps(reply) + "\n").encode())

    threading.Thread(target=run, daemon=True).start()


class DurabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="check9-"))
        self.env = {f"XDG_{name}_HOME": f"{tmp}/{name.lower()}" for name in ("CONFIG", "STATE", "DATA")}
        self.env["XDG_RUNTIME_DIR"] = f"{tmp}/run"
        self.enterContext(patch.dict(os.environ, self.env))
        self.bind = can_bind(tmp)
        paths.config_dir().mkdir(parents=True)
        self.unit = self.enterContext(patch.object(launcher, "unit_show", return_value=INACTIVE))
        launcher._finalizing.clear()
        self.addCleanup(launcher._finalizing.clear)

    def make_session(self, *, seconds=30, strategy_rate=0, run=True):
        session = launcher.create_session(seconds)["session"]
        control.bind_creator(session, HUMAN)
        with control.tx() as c:
            c.execute("INSERT INTO session_intents VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (session, 1, "fake-unit", "dev", "[]", "running", ACTIVE["InvocationID"], lease.boot_id(),
                       None, time.time(), time.time()))
        launcher.set_status(session, "running")
        if not run:
            return session, None
        cfg = {"seconds": seconds, "fault": "no_self_watch", "controller": HUMAN,
               "strategy_orders_per_second": strategy_rate, "cancel_latency": 0.2}
        lid = launcher.lease_id(launcher.session_row(session))
        env = {**os.environ, "INVOCATION_ID": ACTIVE["InvocationID"]}
        if self.bind:
            proc = subprocess.Popen([sys.executable, "-m", "clipper_spike.session_worker", session, "1", lid.arg(),
                                     json.dumps(cfg)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        else:
            code = "from test_durability import Worker, serve_pipes; from clipper_spike.session_worker import main; " \
                   "import sys; Worker.serve_socket = serve_pipes; sys.argv = sys.argv[1:]; sys.exit(main())"
            proc = subprocess.Popen([sys.executable, "-c", code, "worker", session, "1", lid.arg(), json.dumps(cfg)],
                                    env=self.import_test_module(env), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE)
            self.pipe_fds = (proc.stdin.fileno(), proc.stdout.fileno())
            self.enterContext(patch.object(launcher, "worker_call", functools.partial(pipe_call, *self.pipe_fds)))
        self.addCleanup(self.reap, proc)
        self.unit.return_value = {**ACTIVE, "MainPID": str(proc.pid)}
        self.wait_for(lambda: launcher.worker_call(session, {"cmd": "hello"}, timeout=5 if not self.bind else 0.1).get("session"),
                      proc=proc)
        self.wait_for(lambda: launcher.worker_pid(self.intent(session), launcher.session_row(session),
                                                 self.unit.return_value), proc=proc)
        return session, proc

    @staticmethod
    def reap(proc):
        if proc.poll() is None:
            proc.kill()  # SIGTERM would run the real unit-manager classification
        proc.wait(timeout=5)
        proc.stderr.close()
        if proc.stdin is not None:
            proc.stdin.close()
        if proc.stdout is not None:
            proc.stdout.close()

    @staticmethod
    def import_test_module(env):
        return {**env, "PYTHONPATH": str(Path(__file__).parent) + os.pathsep + env.get("PYTHONPATH", "")}

    def wait_for(self, check, *, proc=None, timeout=8):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            if result := check():
                return result
            if proc is not None and proc.poll() is not None:
                self.fail(f"worker exited {proc.returncode}: {proc.stderr.read().decode()}")
            time.sleep(0.02)
        self.fail("condition did not become true")

    @staticmethod
    def intent(session):
        return launcher.intents("session=?", (session,))[0]

    @staticmethod
    def journal(session, query, args=()):
        with contextlib.closing(lease.open_journal(session, readonly=True)) as c:
            return c.execute(query, args).fetchall()

    @staticmethod
    def app(query, args=()):
        with contextlib.closing(launcher.db_readonly()) as c:
            return c.execute(query, args).fetchall()

    @staticmethod
    def config(**kwargs):
        (paths.config_dir() / "spike.json").write_text(json.dumps(kwargs))

    @staticmethod
    def arm(name, skip=0):
        (paths.config_dir() / "killpoints.json").write_text(json.dumps({"name": name, "skip": skip}))

    def fired(self, name, pid=None):
        record = json.loads((paths.config_dir() / "killpoints.fired.json").read_text())
        self.assertEqual(record["name"], name)
        self.assertGreater(record["time"], 0)
        if pid is not None:
            self.assertEqual(record["pid"], pid)
        self.assertFalse((paths.config_dir() / "killpoints.json").exists())

    def gateway_crash(self, name, command):
        self.arm(name)
        pass_fds = ()
        override = ""
        if not self.bind and launcher.unit_running(self.unit.return_value):
            pass_fds = self.pipe_fds
            override = f"from test_durability import pipe_call\nfrom functools import partial\nlauncher.worker_call = partial(pipe_call, *{pass_fds!r})"
        code = f"""
from unittest.mock import patch
from clipper_spike import control, launcher, publication
{override}
with patch.object(launcher, 'unit_show', return_value={self.unit.return_value!r}):
    {command}
"""
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=10, pass_fds=pass_fds,
                              env=self.import_test_module(os.environ))
        self.assertEqual(proc.returncode, -signal.SIGKILL, proc.stderr.decode())
        self.fired(name)

    def approve(self, session, **order):
        a = control.prepare(session, HUMAN, order, 0)
        return control.approve(session, a["approval_id"], HUMAN)

    def enqueue_without_worker(self, session, **order):
        with patch.object(launcher, "worker_pid", return_value=None):
            return self.approve(session, **order)["command_id"]

    def outbox_row(self, cid):
        return control.outbox("command_id=?", (cid,))[0]

    def expire(self, cid):
        with control.tx() as c:
            c.execute("UPDATE outbox SET dispatch_expiry=? WHERE command_id=?", (time.time() - 1, cid))

    def settle(self, session, proc):
        rep = launcher.worker_call(session, {"cmd": "stop", "login": HUMAN["login"]}, timeout=5)
        self.assertTrue(rep["ended"], rep)
        proc.wait(timeout=5)
        self.assertEqual(proc.returncode, 0, proc.stderr.read().decode())
        self.unit.return_value = INACTIVE
        return launcher.takeover(self.intent(session), "worker_exited")

    def test_outbox_commit_crash_restart_and_fill(self):
        session, proc = self.make_session()
        approval = control.prepare(session, HUMAN, {"side": "sell", "qty": 2, "price": 3, "fill_after": 0}, 0)
        aid = approval["approval_id"]
        self.gateway_crash("gw_after_outbox_commit", f"control.approve({session!r}, {aid!r}, {HUMAN!r})")
        cid = control.approval(aid)["command_id"]
        self.assertEqual(control.approval(aid)["state"], "consumed")
        self.assertEqual(self.outbox_row(cid)["attempts"], 0)
        self.assertEqual(self.journal(session, "SELECT COUNT(*) FROM commands"), [(0,)])
        stop = threading.Event()
        delivery = threading.Thread(target=control.delivery_loop, args=(stop,), daemon=True)
        delivery.start()
        try:
            self.wait_for(lambda: self.outbox_row(cid)["state"] == "receipted")
        finally:
            stop.set()
            delivery.join(timeout=5)
        fill = self.wait_for(lambda: self.journal(session, "SELECT event_id, delta, quantity FROM positions"), proc=proc)
        eid = fill[0][0]
        self.assertEqual(fill, [(eid, -2, -2)])
        self.assertEqual(self.journal(session, "SELECT * FROM cash"), [(eid, 6, 6)])
        self.assertEqual(self.journal(session, "SELECT * FROM attribution"), [(eid, cid, aid, HUMAN["principal"])])
        self.assertEqual(self.journal(session, "SELECT status, resolving_event, order_id FROM commands"),
                         [("filled", eid, f"{cid}-o")])
        self.assertEqual(self.outbox_row(cid)["attempts"], 1)
        self.assertEqual(self.settle(session, proc)["terminal"]["status"], "stopped")
        with contextlib.closing(launcher.db()) as c, contextlib.closing(lease.open_journal(session)) as j:
            for db in (c, j):
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
                self.assertEqual(db.execute("PRAGMA synchronous").fetchone(), (2,))
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_approval_and_outbox_roll_back_together(self):
        session, _ = self.make_session(run=False)
        self.config(dispatch_ttl_seconds=4)
        aid = control.prepare(session, HUMAN, {"qty": 1}, 0)["approval_id"]
        with control.tx() as c:
            c.execute("CREATE TRIGGER fail_outbox BEFORE INSERT ON outbox BEGIN SELECT RAISE(ABORT, 'injected'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected"):
            control.approve(session, aid, HUMAN)
        self.assertEqual(control.approval(aid)["state"], "pending")
        self.assertEqual(control.outbox("session=?", (session,)), [])
        with control.tx() as c:
            c.execute("DROP TRIGGER fail_outbox")
        self.assertEqual(control.approve(session, aid, HUMAN)["worker"], {"error": "delivery_pending"})
        row, = control.outbox("session=?", (session,))
        self.assertEqual(row["dispatch_expiry"] - row["created"], 4)

    def test_live_retry_reuses_id_after_reply_cannot_be_recorded(self):
        session, proc = self.make_session()
        cid = self.enqueue_without_worker(session, fill_after=0)
        with patch.object(control, "record_delivery", side_effect=sqlite3.OperationalError(FULL)):
            self.assertEqual(control.try_delivery(cid), {"error": "storage_failure"})
        row = self.outbox_row(cid)
        self.assertEqual((row["state"], row["attempts"]), ("pending", 1))
        reply = control.deliver(cid)
        self.assertTrue(reply["duplicate"])
        self.assertEqual(reply["receipt"]["command_id"], cid)
        row = self.outbox_row(cid)
        self.assertEqual((row["state"], row["attempts"]), ("receipted", 2))
        self.assertEqual(self.journal(session, "SELECT command_id FROM commands"), [(cid,)])
        self.settle(session, proc)

    def test_lost_reply_expiry_lookup_crash_and_retry(self):
        session, proc = self.make_session()
        cid = self.enqueue_without_worker(session, fill_after=0)
        self.gateway_crash("gw_after_receipt_reply", f"control.deliver({cid!r})")
        self.assertEqual(self.outbox_row(cid)["state"], "pending")
        self.assertEqual(len(self.journal(session, "SELECT * FROM commands")), 1)
        self.expire(cid)
        self.gateway_crash("gw_after_expiry_lookup", f"control.deliver({cid!r})")
        self.assertEqual(self.outbox_row(cid)["state"], "pending")
        self.assertEqual(control.deliver(cid)["receipt"]["command_id"], cid)
        self.assertEqual(self.outbox_row(cid)["state"], "receipted")
        self.assertEqual(self.outbox_row(cid)["attempts"], 1)
        missing = self.enqueue_without_worker(session, fill_after=0)
        self.expire(missing)
        self.assertIsNone(control.deliver(missing)["receipt"])
        self.assertEqual(self.outbox_row(missing)["state"], "expired_undelivered")
        self.assertEqual(self.outbox_row(missing)["attempts"], 0)
        self.settle(session, proc)

    def test_expiry_lookup_waits_for_inflight_expired_refusal(self):
        if not self.bind:
            self.skipTest("the transport integration case needs Unix socket bind permission")
        session, _ = self.make_session()
        cid = self.enqueue_without_worker(session, fill_after=0)
        payload = self.outbox_row(cid)["payload"]
        payload["dispatch_expiry"] = time.time() + 0.15
        self.expire(cid)
        with socket.socket(socket.AF_UNIX) as first:
            first.connect(str(lease.worker_socket(session)))
            first.settimeout(5)
            body = json.dumps(payload).encode()
            first.sendall(body[:10])
            answer = {}
            lookup = threading.Thread(target=lambda: answer.update(control.deliver(cid)), daemon=True)
            lookup.start()
            time.sleep(0.25)
            self.assertTrue(lookup.is_alive(), "the lookup overtook an earlier delivery")
            first.sendall(body[10:] + b"\n")
            with first.makefile() as stream:
                refusal = json.loads(stream.readline())["receipt"]
            lookup.join(timeout=5)
            self.assertFalse(lookup.is_alive())
        self.assertEqual((refusal["status"], refusal["refusal_reason"]), ("refused", "refused_expired"))
        self.assertEqual(refusal["event_id"], refusal["resolving_event"])
        self.assertEqual(answer["receipt"], refusal)
        self.assertEqual(self.outbox_row(cid)["state"], "refused")
        same = launcher.worker_call(session, payload)
        self.assertTrue(same["duplicate"])
        self.assertEqual(same["receipt"], refusal)

    def test_lookup_handler_waits_for_earlier_admission(self):
        session, _ = self.make_session(run=False)
        worker = Worker(session, 1, launcher.lease_id(launcher.session_row(session)), {"controller": HUMAN})
        fd = lease.acquire(session, worker.lease_id)
        self.addCleanup(os.close, fd)
        worker.db = self.enterContext(contextlib.closing(lease.open_journal(session)))
        cid = self.enqueue_without_worker(session, fill_after=0)
        payload = self.outbox_row(cid)["payload"]
        payload["dispatch_expiry"] = time.time() - 1
        admission_done = threading.Event()
        lookup_done = threading.Event()
        replies = []

        def conn(request):
            proxy = MagicMock()
            proxy.getsockopt.return_value = struct.pack("3i", os.getpid(), os.getuid(), os.getgid())
            proxy.makefile.return_value = io.BytesIO(json.dumps(request).encode())
            proxy.sendall.side_effect = lambda data: replies.append(json.loads(data))
            return proxy

        lookup = conn({"cmd": "lookup", "command_id": cid, "generation": 1})
        thread = threading.Thread(target=worker._handle, args=(lookup, (admission_done,), lookup_done), daemon=True)
        thread.start()
        self.assertFalse(lookup_done.wait(0.1))
        worker._handle(conn(payload), (), admission_done)
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(replies), 2)
        self.assertEqual(replies[0]["receipt"], replies[1]["receipt"])
        receipt = replies[0]["receipt"]
        self.assertEqual((receipt["status"], receipt["refusal_reason"]), ("refused", "refused_expired"))
        self.assertEqual(receipt["event_id"], receipt["resolving_event"])

    def test_digest_conflict_is_journalled_and_old_controller_cannot_deliver(self):
        session, _ = self.make_session()
        cid = self.approve(session, qty=1)["command_id"]
        payload = self.outbox_row(cid)["payload"]
        changed = {**payload, "digest": "changed"}
        self.assertEqual(launcher.worker_call(session, changed)["error"], "conflict")
        self.assertTrue(launcher.worker_call(session, {**payload, "order": {"qty": 2}})["duplicate"])
        self.assertEqual(len(self.journal(session, "SELECT * FROM events WHERE kind='command_conflict'")), 1)
        self.assertEqual(len(self.journal(session, "SELECT * FROM commands")), 1)
        rep = launcher.worker_call(session, {"cmd": "control", "from": HUMAN, "to": {**HUMAN, "login": "next"}})
        self.assertIn("event_id", rep)
        cid = self.enqueue_without_worker(session, qty=1)
        self.assertEqual(control.deliver(cid)["error"], "not_controller_login")
        self.assertEqual(self.outbox_row(cid)["state"], "refused")

    def test_delayed_controller_cancel_still_resolves_during_clean_end(self):
        session, proc = self.make_session()
        submit = self.approve(session, qty=1)["command_id"]
        self.wait_for(lambda: self.journal(session, "SELECT order_id FROM orders WHERE status='working'"))
        cancel = control.cancel(session, f"{submit}-o", HUMAN, 10.0)
        self.assertEqual(cancel["worker"]["receipt"]["status"], "received")
        terminal = self.settle(session, proc)["terminal"]
        self.assertEqual(terminal["unresolved_receipts"], [])
        rows = self.journal(session, "SELECT status, resolving_event FROM commands ORDER BY t")
        self.assertEqual([row[0] for row in rows], ["cancelled", "cancelled"])
        self.assertEqual(rows[0][1], rows[1][1])

    def test_worker_kills_preserve_exactly_the_committed_prefix(self):
        expectations = {"wk_before_receipt_commit": None, "wk_after_receipt_commit": "received",
                        "wk_after_dispatch_commit": "accepted", "wk_after_fill_commit": "filled"}
        for boundary, status in expectations.items():
            with self.subTest(boundary=boundary):
                session, proc = self.make_session()
                self.arm(boundary)
                cid = self.approve(session, fill_after=0)["command_id"]
                self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
                self.fired(boundary, proc.pid)
                self.unit.return_value = INACTIVE
                self.expire(cid)
                if self.outbox_row(cid)["state"] == "pending":
                    self.assertEqual(control.deliver(cid)["error"], "receipt_lookup_pending")
                term = launcher.takeover(self.intent(session), "worker_exited")["terminal"]
                self.assertEqual(term["status"], "interrupted")
                self.assertEqual(len(term["unresolved_receipts"]), int(status in ("received", "accepted")))
                control.deliver(cid)
                self.assertEqual(self.outbox_row(cid)["state"], "receipted" if status else "expired_undelivered")
                self.assertEqual(self.journal(session, "SELECT status FROM commands"), [(status,)] if status else [])
                for table in ("cash", "positions", "attribution"):
                    self.assertEqual(self.journal(session, f"SELECT COUNT(*) FROM {table}"),
                                     [(int(status == "filled"),)])
                self.assertEqual(self.journal(session, "PRAGMA integrity_check"), [("ok",)])

    def test_publication_replays_commits_while_down_including_after_end(self):
        session, proc = self.make_session(strategy_rate=10)
        row = launcher.session_row(session)
        self.wait_for(lambda: self.journal(session, "SELECT * FROM cash"))
        self.assertGreater(publication.publish_session(row), 0)
        before = publication.listing(session, 0, 1000)
        self.wait_for(lambda: len(self.journal(session, "SELECT * FROM cash")) >= 5, proc=proc)
        self.gateway_crash("gw_after_publish_read", f"publication.publish_session(launcher.session_row({session!r}))")
        self.assertEqual(publication.listing(session, 0, 1000), before)
        self.gateway_crash("gw_in_publish_txn", f"publication.publish_session(launcher.session_row({session!r}))")
        self.assertEqual(publication.listing(session, 0, 1000), before)
        with control.tx() as c:
            c.execute("CREATE TRIGGER fail_head BEFORE UPDATE ON publication_heads "
                      "BEGIN SELECT RAISE(ABORT, 'injected'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected"):
            publication.publish_session(row)
        self.assertEqual(publication.listing(session, 0, 1000), before)
        with control.tx() as c:
            c.execute("DROP TRIGGER fail_head")
        terminal = self.settle(session, proc)["terminal"]
        self.assertEqual(publication.listing(session, 0, 1000)["head"], before["head"])
        while publication.publish_session(row):
            pass
        page = publication.listing(session, 0, 1000)
        self.assertEqual(page["head"], terminal["last_event_id"])
        self.assertEqual([(e["event_id"], e["kind"]) for e in page["events"]],
                         self.journal(session, "SELECT id, kind FROM events ORDER BY id"))
        seq = [e["publish_seq"] for e in page["events"]]
        self.assertEqual(seq, sorted(set(seq)))
        self.assertEqual(publication.listing(session, seq[0], 2)["events"], page["events"][1:3])

    def test_repair_worker_and_takeover_terminals_is_idempotent(self):
        for clean in (True, False):
            with self.subTest(clean=clean):
                session, proc = self.make_session()
                if clean:
                    self.arm("wk_after_terminal_commit")
                    rep = launcher.worker_call(session, {"cmd": "stop", "login": HUMAN["login"]})
                    self.assertEqual(rep["error"], "worker_unreachable")
                    self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
                    self.fired("wk_after_terminal_commit", proc.pid)
                else:
                    self.reap(proc)
                self.unit.return_value = INACTIVE
                if not clean:
                    self.gateway_crash("gw_after_takeover_terminal",
                                       f"launcher.takeover(launcher.intents('session=?', ({session!r},))[0], 'worker_exited')")
                self.assertEqual(launcher.session_row(session)["status"], "running")
                self.assertEqual(self.journal(session, "SELECT COUNT(*) FROM terminal"), [(1,)])
                launcher.adopt_all()
                result = launcher.session_row(session)
                intent = self.intent(session)
                term = json.loads(result["terminal"])
                self.assertEqual(term["status"], "stopped" if clean else "interrupted")
                self.assertEqual(self.app("SELECT last_event_id FROM session_terminal_heads WHERE session=?", (session,)),
                                 [(term["last_event_id"],)])
                launcher.adopt_all()
                self.assertEqual(launcher.session_row(session), result)
                self.assertEqual(self.intent(session), intent)
                self.assertEqual(self.journal(session, "SELECT COUNT(*) FROM terminal"), [(1,)])

    def test_takeover_before_worker_generation_copies_empty_head(self):
        session, _ = self.make_session(run=False)
        launcher.set_intent(session, 1, state="starting", invocation_id=None)
        terminal = launcher.takeover(self.intent(session), "launch_lost")["terminal"]
        self.assertIsNone(terminal["last_event_id"])
        self.assertEqual(self.app("SELECT last_event_id FROM session_terminal_heads WHERE session=?", (session,)),
                         [(None,)])
        self.assertEqual(publication.publish_session(launcher.session_row(session)), 0)

    def test_all_sealed_ledger_mutations_abort(self):
        session, proc = self.make_session()
        self.approve(session, fill_after=0)
        self.wait_for(lambda: self.journal(session, "SELECT * FROM cash"))
        self.settle(session, proc)
        with contextlib.closing(lease.open_journal(session)) as c:
            actual = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(actual - {"sqlite_sequence"}, set(lease.LEDGER_TABLES))
            for table in lease.LEDGER_TABLES:
                first_col = c.execute(f"PRAGMA table_info({table})").fetchone()[1]
                for sql in (f"INSERT INTO {table} SELECT * FROM {table}",
                            f"UPDATE {table} SET {first_col}={first_col}", f"DELETE FROM {table}"):
                    with self.subTest(sql=sql), self.assertRaisesRegex(sqlite3.IntegrityError, "journal sealed"):
                        c.execute(sql)

    def test_storage_full_freezes_worker_and_releases_allocated_reserve(self):
        session, _ = self.make_session(run=False)
        row = launcher.session_row(session)
        worker = Worker(session, 1, launcher.lease_id(row), {"fault": "no_self_watch", "controller": HUMAN})
        fd = lease.acquire(session, worker.lease_id)
        self.addCleanup(os.close, fd)
        c = lease.open_journal(session)
        self.addCleanup(c.close)
        reserve = lease.reserve_path(session)
        self.assertGreaterEqual(reserve.stat().st_blocks * 512, lease.RESERVE_BYTES)
        worker.db = c
        with worker.tx():
            c.execute("INSERT INTO generations VALUES (1,?,1,?,'dev',?)",
                      (ACTIVE["InvocationID"], lease.boot_id(), time.time()))
        order = {"qty": 1}
        payload = {"generation": 1, "command_id": "cid", "order": order, "actor": HUMAN["principal"],
                   "login": HUMAN["login"], "approval_id": "aid", "policy_revision": POLICY_REVISION,
                   "dispatch_expiry": time.time() + 30,
                   "digest": digest({"session": session, "order": order, "delay": 0})}
        self.assertIn("receipt", worker.receive_command("submit", payload))
        worker.dispatch_due(time.monotonic())
        original = worker.ev

        def rejected_write(kind, payload=None):
            if reserve.exists():  # no space until the allocated blocks have been returned
                raise sqlite3.OperationalError(FULL)
            return original(kind, payload)

        with patch.object(worker, "ev", side_effect=rejected_write):
            with self.assertRaisesRegex(sqlite3.OperationalError, FULL), worker.tx():
                worker.ev("tick")
            self.assertTrue(worker.receive_command("submit", payload)["duplicate"])
            refusal = {**payload, "command_id": "storage-cid"}
            self.assertEqual(worker.receive_command("submit", refusal)["error"], "refusal_pending")
            self.assertIsNone(lease.receipt(c, "storage-cid"))
            self.assertFalse(lease.journal_head(c)["sealed"])
            lease.release_reserve(session)
            self.assertEqual(worker.receive_command("submit", refusal)["error"], "storage_failure")
            self.assertEqual(lease.receipt(c, "storage-cid")["status"], "refused")
            worker.end_for_storage()
        self.assertFalse(reserve.exists())
        self.assertEqual(worker.result["terminal"]["reason"], "storage_full")
        self.assertEqual(worker.result["terminal"]["unresolved_receipts"], [])
        self.assertEqual(c.execute("SELECT status FROM orders").fetchone(), ("cancelled",))

    def test_storage_full_fallback_seals_unresolved_work(self):
        session, _ = self.make_session(run=False)
        lid = launcher.lease_id(launcher.session_row(session))
        worker = Worker(session, 1, lid, {"fault": "no_self_watch", "controller": HUMAN})
        fd = lease.acquire(session, lid)
        self.addCleanup(os.close, fd)
        worker.db = self.enterContext(contextlib.closing(lease.open_journal(session)))
        with worker.tx():
            worker.db.execute("INSERT INTO generations VALUES (1,?,1,?,'dev',?)",
                              (ACTIVE["InvocationID"], lease.boot_id(), time.time()))
            worker.db.execute("INSERT INTO orders VALUES ('live','test','buy',1,1,'working',?)", (time.time(),))
        worker.freeze_storage()
        with patch.object(worker, "ev", side_effect=sqlite3.OperationalError(FULL)):
            worker.end_for_storage()
        term = worker.result["terminal"]
        self.assertEqual((term["status"], term["reason"]), ("stopped", "storage_full"))
        self.assertEqual(term["unresolved_receipts"], [{"order_id": "live", "status": "working", "command_id": "test"}])

    def test_takeover_retries_when_both_databases_refuse_writes(self):
        session, proc = self.make_session()
        self.reap(proc)
        self.unit.return_value = INACTIVE
        it = self.intent(session)
        with patch.object(lease, "write_terminal", side_effect=sqlite3.OperationalError(FULL)) as seal, \
                patch.object(launcher, "db", side_effect=sqlite3.OperationalError(FULL)):
            self.assertEqual(launcher.takeover(it, "worker_exited")["result"], "finalization_pending")
            self.assertEqual(seal.call_count, 2)
            self.assertEqual(service.list_sessions()[0]["status"], "finalization_pending")
            self.assertEqual(service.worker_state(session)["state"], "finalization_pending")
            self.assertIsNone(service.list_sessions()[0]["terminal"])
        self.assertFalse(lease.reserve_path(session).exists())
        self.assertFalse(launcher.journal_head(session)["sealed"])
        launcher._finalizing.clear()  # even a restart can infer storage recovery from the released reserve
        launcher.monitor_once()
        row = launcher.session_row(session)
        self.assertEqual(row["status"], "ended:interrupted")
        self.assertEqual(json.loads(row["terminal"])["reason"], "storage_full")

    def test_migrates_old_outbox_rows_without_changing_identity(self):
        session, _ = self.make_session(run=False)
        with control.tx() as c:
            c.execute("DROP TABLE outbox")
            c.execute("CREATE TABLE outbox(command_id TEXT PRIMARY KEY, session TEXT, generation INTEGER, kind TEXT,"
                      "digest TEXT, approval_id TEXT, actor TEXT, login TEXT, reason TEXT, payload TEXT,"
                      "state TEXT, receipt TEXT, created REAL, updated REAL)")
            c.execute("INSERT INTO outbox VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      ("old", session, 1, "submit", "d", "a", "human:test", "test-login", "approved", "{}",
                       "delivery_failed", None, 10, 11))
        with contextlib.closing(launcher.db()):
            pass
        record = self.outbox_row("old")
        self.assertEqual((record["state"], record["attempts"], record["dispatch_expiry"]), ("pending", 1, 40))
        self.assertEqual(record["command_id"], "old")
        self.assertEqual(record["digest"], "d")
        with control.tx() as c:
            c.execute("ALTER TABLE outbox DROP COLUMN halt_pending")
            c.execute("UPDATE outbox SET state='receipted', receipt=? WHERE command_id='old'",
                      (json.dumps({"receipt": {"status": "refused_expired"}}),))
        with contextlib.closing(launcher.db()):
            pass
        historical = self.outbox_row("old")
        self.assertEqual((historical["state"], historical["refusal_reason"]), ("refused", "refused_expired"))

    def direct_worker(self, session, **cfg):
        lid = launcher.lease_id(launcher.session_row(session))
        worker = Worker(session, 1, lid, {"fault": "no_self_watch", "controller": HUMAN, **cfg})
        self.addCleanup(os.close, lease.acquire(session, lid))
        worker.db = self.enterContext(contextlib.closing(lease.open_journal(session)))
        with worker.tx():
            worker.db.execute("INSERT INTO generations VALUES (1,?,1,?,'dev',?)",
                              (ACTIVE["InvocationID"], lease.boot_id(), time.time()))
        return worker

    def test_refused_cancel_cannot_execute_when_target_later_works(self):
        session, _ = self.make_session()
        aid = control.prepare(session, HUMAN, {"qty": 1}, 0.5)["approval_id"]
        submit = control.approve(session, aid, HUMAN)["command_id"]
        cancel = control.cancel(session, f"{submit}-o", HUMAN, 0)
        cid = cancel["command_id"]
        worker = cancel["worker"]
        self.assertEqual(worker["error"], "order_not_working")
        self.assertEqual((worker["receipt"]["status"], self.outbox_row(cid)["state"]), ("refused", "refused"))
        self.wait_for(lambda: self.journal(session, "SELECT * FROM orders WHERE status='working'"))
        self.assertEqual(control.deliver(cid), worker)
        replay = launcher.worker_call(session, self.outbox_row(cid)["payload"])
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["receipt"], worker["receipt"])
        self.assertEqual(self.outbox_row(cid)["attempts"], 1)
        self.assertEqual(self.journal(session, "SELECT reason FROM commands WHERE command_id=?", (cid,)),
                         [("order_not_working",)])
        self.assertEqual(self.journal(session, "SELECT COUNT(*) FROM events WHERE kind='command_refused'"), [(1,)])
        self.assertEqual(self.journal(session, "SELECT COUNT(*) FROM events WHERE kind='cancel_requested'"), [(0,)])

    def test_admission_order_and_conflict_during_exit_grace(self):
        session, _ = self.make_session(run=False)
        worker = self.direct_worker(session)
        cid = self.enqueue_without_worker(session, qty=1)
        payload = self.outbox_row(cid)["payload"]
        wrong_login = {"cmd": "submit", "command_id": "check8-3-foreign", "login": "other", "order": {"price": 9}}
        self.assertEqual(worker.dispatch_request(wrong_login)["error"], "not_controller_login")
        self.assertEqual(worker.dispatch_request({**wrong_login, "generation": 2})["error"], "generation_mismatch")
        old_packet = dict(payload)
        del old_packet["generation"]
        self.assertEqual(worker.dispatch_request(old_packet)["error"], "generation_mismatch")
        self.assertEqual(self.journal(session, "SELECT COUNT(*) FROM commands"), [(0,)])
        worker.request_end("stopped", "user_stop", "controller")
        refusal = worker.dispatch_request(payload)
        self.assertEqual(refusal["error"], "session_ending")
        self.assertEqual(refusal["receipt"]["status"], "refused")
        self.assertTrue(worker.dispatch_request(payload)["duplicate"])
        lease.write_terminal(worker.db, "stopped", "user_stop", "worker", 1)
        before = self.journal(session, "SELECT * FROM events")
        changed = worker.dispatch_request({**payload, "digest": "changed"})
        self.assertEqual(changed, {"error": "conflict", "command_id": cid, "journaled": False,
                                   "detail": "journal_sealed"})
        self.assertEqual(worker.dispatch_request(payload)["receipt"], refusal["receipt"])
        self.assertEqual(worker.dispatch_request({**payload, "command_id": "new"})["error"], "admission_closed")
        self.assertEqual(self.journal(session, "SELECT * FROM events"), before)

    def test_stale_adoption_loses_to_terminal_repair(self):
        session, proc = self.make_session()
        it = self.intent(session)
        original = launcher.update_live_intent

        def repair_before_update(saved, state, status):
            rep = launcher.worker_call(session, {"cmd": "stop", "login": HUMAN["login"]})
            self.assertTrue(rep["ended"])
            proc.wait(timeout=5)
            launcher.repair_terminal(it, launcher.journal_head(session))
            self.assertFalse(original(saved, state, status))
            return False

        with patch.object(launcher, "update_live_intent", side_effect=repair_before_update):
            self.assertEqual(launcher.adopt_one(it)["action"], "already_ended")
        self.assertEqual(self.intent(session)["state"], "ended")
        self.assertEqual(launcher.session_row(session)["status"], "ended:stopped")
        self.unit.return_value = {**INACTIVE, "InvocationID": "not-the-sealed-worker"}
        self.assertEqual(launcher.takeover(it, "worker_exited")["result"], "repaired")

    def test_storage_budget_exits_cancel_stall_without_sealing(self):
        session, _ = self.make_session(run=False)
        worker = self.direct_worker(session, fault="cancel_stall", storage_budget=0.25)
        worker.watch_controller = lambda: None
        with worker.tx():
            worker.db.execute("INSERT INTO orders VALUES ('live','test','buy',1,1,'working',?)", (time.time(),))
        started = time.monotonic()
        with patch.object(worker, "ev", side_effect=sqlite3.OperationalError(FULL)):
            with self.assertRaisesRegex(sqlite3.OperationalError, FULL), worker.tx():
                worker.ev("tick")
        first_deadline = worker.storage_deadline
        worker.freeze_storage()
        self.assertEqual(worker.storage_deadline, first_deadline)
        worker.end_for_storage()
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(worker.result, {"abandoned": "storage_budget_exceeded"})
        self.assertFalse(lease.journal_head(worker.db)["sealed"])
        self.assertEqual(worker.db.execute("SELECT status FROM orders").fetchone(), ("pending_cancel",))

    def test_storage_watchdog_exits_even_when_worker_loop_is_blocked(self):
        code = """
import time
from clipper_spike import lease
from clipper_spike.session_worker import Worker
w = Worker('test', 1, lease.LeaseId(1, 2, 'test'), {'storage_budget': 0.1})
w.process_worker = True
w.freeze_storage()
time.sleep(10)
"""
        proc = subprocess.run([sys.executable, "-c", code], timeout=3, capture_output=True)
        self.assertEqual(proc.returncode, 1, proc.stderr.decode())

    def test_full_drain_report_and_logs_do_not_prevent_exit(self):
        full = OSError(errno.ENOSPC, "disk full")
        server = SimpleNamespace(should_exit=False)
        logs = io.StringIO()
        # The thread starts synchronously in this test and never touches a real unit manager.
        def start_exit(*, target, daemon):
            return SimpleNamespace(start=target)

        with (patch.object(service, "caller", return_value=HUMAN),
              patch.object(service, "creds", SimpleNamespace(epoch="epoch")),
              patch.dict(service._state, {"admission": "open"}),
              patch.object(service, "_servers", [server]),
              patch.object(service, "running_jobs", return_value=[{"job_id": "job", "unit": "fake"}]),
              patch.object(service, "db", side_effect=sqlite3.OperationalError(FULL)),
              patch.object(launcher, "stop_unit", return_value={"after_stop": "inactive"}) as stop,
              patch.object(launcher, "log", side_effect=full),
              patch.object(launcher, "drain_sessions", return_value=[{"drained": True}]) as drain,
              patch.object(Path, "write_text", side_effect=full),
              patch.object(service.threading, "Thread", side_effect=start_exit),
              patch.object(service.time, "sleep"), contextlib.redirect_stderr(logs)):
            report = service.drain_service(None)
        stop.assert_called_once_with("fake")
        drain.assert_called_once()
        self.assertTrue(server.should_exit)
        self.assertIn("backtest status", report["storage_errors"])
        self.assertIn("clipper: drain report", logs.getvalue())
        self.assertIn("clipper: drain exit log", logs.getvalue())

    def test_takeover_reason_precedence_even_when_seal_needs_reserve(self):
        for changed_boot, logout, expected in ((True, True, "reboot"), (False, True, "logout_timeout"),
                                                (False, False, "storage_full")):
            with self.subTest(changed_boot=changed_boot, logout=logout):
                session, _ = self.make_session(run=False)
                if changed_boot:
                    launcher.set_intent(session, 1, boot_id="before-reboot")
                with contextlib.closing(lease.open_journal(session)) as c:
                    c.execute("INSERT INTO generations VALUES (1,?,1,?,'dev',?)",
                              (ACTIVE["InvocationID"], lease.boot_id(), time.time()))
                    for kind in (["logout_observed", "storage_failure"] if logout else ["storage_failure"]):
                        c.execute("INSERT INTO events(generation, kind, payload, t) VALUES (1,?,'{}',?)",
                                  (kind, time.time()))
                write_terminal = lease.write_terminal
                with patch.object(lease, "write_terminal") as first:
                    # Simulate a first write failing and the retry using the released reserve.
                    def retry(*args, **kwargs):
                        if first.call_count == 1:
                            raise sqlite3.OperationalError(FULL)
                        return write_terminal(*args, **kwargs)
                    first.side_effect = retry
                    term = launcher.takeover(self.intent(session), "drain")["terminal"]
                self.assertEqual(term["reason"], expected)
                self.assertFalse(lease.reserve_path(session).exists())

    def test_persisted_logout_outranks_storage_in_every_takeover_path(self):
        for status, changed_boot, expected in (("running", False, "logout_timeout"),
                                              ("finalization_pending", False, "logout_timeout"),
                                              ("finalization_pending", True, "reboot")):
            with self.subTest(status=status, changed_boot=changed_boot):
                session, _ = self.make_session(run=False)
                with contextlib.closing(lease.open_journal(session)) as c:
                    c.execute("INSERT INTO generations VALUES (1,?,1,?,'dev',?)",
                              (ACTIVE["InvocationID"], lease.boot_id(), time.time()))
                    c.execute("INSERT INTO events(generation, kind, payload, t) VALUES (1,'storage_failure','{}',?)",
                              (time.time(),))
                launcher.record_ending(session, "logout", HUMAN["login"], "gone", "service_watcher", time.time())
                launcher.set_status(session, status)
                if changed_boot:
                    launcher.set_intent(session, 1, boot_id="before-reboot")
                it = self.intent(session)
                self.assertEqual(launcher.reason_for_gone(it), expected)
                # Drain supplies its own fallback, so takeover has to consult app.db too.
                write_terminal = lease.write_terminal

                def first_write_full(*args, **kwargs):
                    if seal.call_count == 1:
                        raise sqlite3.OperationalError(FULL)
                    return write_terminal(*args, **kwargs)

                with patch.object(lease, "write_terminal", side_effect=first_write_full) as seal:
                    term = launcher.takeover(it, "drain")["terminal"]
                self.assertEqual(term["reason"], expected)
                self.assertEqual(seal.call_count, 2)

    def test_first_session_fsyncs_parent_directory(self):
        self.assertFalse(lease.sessions_dir().exists())
        with patch.object(lease, "_fsync_dir", wraps=lease._fsync_dir) as sync:
            self.make_session(run=False)
        synced = [call.args[0] for call in sync.call_args_list]
        self.assertIn(lease.sessions_dir().parent, synced)
        self.assertIn(lease.sessions_dir(), synced)

    def test_cancel_ack_killpoint_preserves_outcome(self):
        session, proc = self.make_session()
        cid = self.approve(session, qty=1)["command_id"]
        self.wait_for(lambda: self.journal(session, "SELECT * FROM orders WHERE status='working'"))
        self.arm("wk_after_cancel_ack_commit")
        cancel = control.cancel(session, f"{cid}-o", HUMAN, 0)
        self.assertIn("receipt", cancel["worker"])
        self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
        self.fired("wk_after_cancel_ack_commit", proc.pid)
        self.assertEqual(self.journal(session, "SELECT DISTINCT status FROM commands"), [("cancelled",)])
        self.assertEqual(self.journal(session, "SELECT status FROM orders"), [("cancelled",)])
        self.unit.return_value = INACTIVE
        self.assertEqual(launcher.takeover(self.intent(session), "worker_exited")["terminal"]["unresolved_receipts"], [])

    def test_cancel_rejected_at_dispatch_does_not_hit_dispatch_killpoint(self):
        session, _ = self.make_session(run=False)
        worker = self.direct_worker(session)
        cid = self.enqueue_without_worker(session, fill_after=0)
        worker.dispatch_request(self.outbox_row(cid)["payload"])
        worker.dispatch_due(time.monotonic())
        with patch.object(launcher, "worker_pid", return_value=None):
            cancel = control.cancel(session, f"{cid}-o", HUMAN, 10)["command_id"]
        worker.dispatch_request(self.outbox_row(cancel)["payload"])
        worker.dispatch_due(time.monotonic())  # fill before the cancel is due
        with patch("clipper_spike.session_worker.killpoint") as point:
            worker.dispatch_due(time.monotonic() + 20)
        point.assert_not_called()
        self.assertEqual(lease.receipt(worker.db, cancel)["status"], "rejected")

    def test_halt_endpoint_withdraws_and_expires_while_working_orders_stay_live(self):
        from fastapi import Request
        from clipper_spike.auth import Credentials

        session, _ = self.make_session(strategy_rate=8)
        working = self.approve(session, fill_after=3)["command_id"]
        cancel_target = self.approve(session, qty=1)["command_id"]
        self.wait_for(lambda: len(self.journal(session, "SELECT * FROM orders WHERE command_id IN (?,?)",
                                               (working, cancel_target))) == 2)
        delayed = control.prepare(session, HUMAN, {"qty": 1}, 10)["approval_id"]
        with patch.object(control, "record_delivery", side_effect=sqlite3.OperationalError(FULL)):
            withdrawn = control.approve(session, delayed, HUMAN)["command_id"]
        lost_payload = self.outbox_row(withdrawn)["payload"]
        absent = self.enqueue_without_worker(session, qty=1)

        creds = Credentials("instance", "epoch", [], service.db)
        permitted = creds.create_grant("bot", ["paper:halt"])
        denied = creds.create_grant("observer", ["workspace:read"])

        def request(token):
            return Request({"type": "http", "client": ("peer-pid", 123),
                            "headers": [(b"x-clipper-grant", token.encode())] if token else []})

        with patch.object(service, "creds", creds), patch.object(control.logins, "login_of_pid", return_value={
            "login": HUMAN["login"], "state": "active", "via": "test",
        }):
            denied_resp = service.halt_session(session, service.HaltRequest(reason="risk"), request(denied))
            self.assertEqual(denied_resp.status_code, 403)
            self.assertIsNone(control.halt_row(session))
            halt = service.halt_session(session, service.HaltRequest(reason="risk"), request(permitted))
            self.assertTrue(halt["applied"])
            self.assertEqual(self.outbox_row(absent)["state"], "expired_by_halt")
            self.assertEqual(self.outbox_row(absent)["attempts"], 0)
            self.assertEqual(self.outbox_row(withdrawn)["state"], "receipted")
            self.assertEqual(self.outbox_row(withdrawn)["receipt"]["receipt"]["status"], "withdrawn")
            halt_event = halt["worker"]["event_id"]
            payload = self.journal(session, "SELECT payload FROM events WHERE id=?", (halt_event,))[0][0]
            self.assertEqual((json.loads(payload)["actor"], json.loads(payload)["reason"]), ("mcp:bot", "risk"))
            hold = control.prepare(session, HUMAN, {"qty": 1}, 0)["approval_id"]
            with self.assertRaisesRegex(control.Refused, "halted"):
                control.approve(session, hold, HUMAN)
            self.assertEqual(control.approval(hold)["state"], "pending")
            fresh = launcher.worker_call(session, {**lost_payload, "command_id": "fresh-while-halted"})
            self.assertEqual(fresh["receipt"]["refusal_reason"], "halted")

            cancelled = control.cancel(session, f"{cancel_target}-o", HUMAN, 0)["command_id"]
            self.wait_for(lambda: self.journal(session, "SELECT 1 FROM commands WHERE command_id=? AND status='cancelled'",
                                               (cancelled,)))
            eid = self.wait_for(lambda: self.journal(session, "SELECT event_id FROM attribution WHERE command_id=?",
                                                     (working,)))[0][0]
            self.assertGreater(eid, halt_event)
            self.assertEqual(self.journal(session, "SELECT id FROM events WHERE id>? AND kind='command_received' "
                                          "AND json_extract(payload,'$.actor')='strategy'", (halt_event,)), [])
            self.assertEqual(service.reenable_session(session, request(permitted)).status_code, 403)

        # The controller ID in this fixture is synthetic, so supply the verified caller here.
        with patch.object(service, "caller", return_value=HUMAN):
            result = service.reenable_session(session, None)
        self.assertTrue(result["applied"])
        self.assertIsNone(control.halt_row(session))
        self.assertFalse(service.worker_state(session)["halted"])
        replay = launcher.worker_call(session, lost_payload)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["receipt"]["status"], "withdrawn")
        self.assertEqual(self.journal(session, "SELECT 1 FROM orders WHERE command_id=?", (withdrawn,)), [])
        self.assertEqual(control.approve(session, hold, HUMAN)["worker"]["receipt"]["status"], "received")
        self.wait_for(lambda: self.journal(session, "SELECT id FROM events WHERE id>? AND kind='command_received' "
                                           "AND json_extract(payload,'$.actor')='strategy'",
                                           (result["worker"]["event_id"],)))

    def test_halt_and_reenable_converge_after_lost_ipc(self):
        session, _ = self.make_session()
        call = launcher.worker_call
        pending = self.enqueue_without_worker(session, qty=1)

        def unreachable(session, cmd, **kwargs):
            if cmd["cmd"] == "halt":
                return {"error": "worker_unreachable"}
            return call(session, cmd, **kwargs)

        with patch.object(launcher, "worker_call", side_effect=unreachable):
            self.assertFalse(control.halt(session, HUMAN, "retry")["applied"])
        self.assertEqual(self.outbox_row(pending)["state"], "expired_by_halt")
        self.assertIsNone(control.halt_row(session)["halt_event"])
        with self.assertRaisesRegex(control.Refused, "halt_pending"):
            control.reenable(session, HUMAN)
        control.retry_gates()
        self.assertTrue(service.worker_state(session)["halted"])

        def lost_reply(session, cmd, **kwargs):
            reply = call(session, cmd, **kwargs)
            return {"error": "worker_unreachable"} if cmd["cmd"] == "reenable" else reply

        with patch.object(launcher, "worker_call", side_effect=lost_reply):
            self.assertFalse(control.reenable(session, HUMAN)["applied"])
        self.assertIsNotNone(control.halt_row(session)["reenable_id"])
        control.retry_gates()
        self.assertIsNone(control.halt_row(session))
        self.assertFalse(service.worker_state(session)["halted"])
        self.assertEqual(self.journal(session, "SELECT kind FROM events WHERE kind IN ('halted','reenabled') ORDER BY id"),
                         [("halted",), ("reenabled",)])

    def test_halt_cli_and_mcp_tool_use_native_endpoint(self):
        from clipper_spike import mcp_stub

        with (patch.object(sys, "argv", ["clipper", "session", "halt", "s", "--reason", "risk"]),
              patch.object(cli, "native_request", return_value=(200, {"halted": True})) as request,
              contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(cli.main(), 0)
        self.assertEqual(request.call_args.args[:3], ("POST", "/v1/sessions/s/halt", {"reason": "risk"}))
        with (patch.object(sys, "argv", ["clipper", "session", "reenable", "s"]),
              patch.object(cli, "native_request", return_value=(200, {"halted": False})) as request,
              contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(cli.main(), 0)
        self.assertEqual(request.call_args.args[:3], ("POST", "/v1/sessions/s/reenable", {}))

        tools = {}

        def tool():
            def register(function):
                tools[function.__name__] = function
                return function
            return register

        server = SimpleNamespace(tool=tool, run=lambda _: None)
        grant_file = paths.config_dir() / "test.token"
        grant_file.write_text("TEST\n")
        session_id = "012345abcdef"
        with (patch.object(sys, "argv", ["clipper-mcp", "--grant-file", str(grant_file)]),
              patch.object(mcp_stub, "native_request", side_effect=[(200, {"principal": "mcp:bot"}),
                                                                    (200, {"halted": True})]) as request,
              patch.object(mcp_stub.threading, "Thread", return_value=SimpleNamespace(start=lambda: None)),
              patch("mcp.server.mcpserver.MCPServer", return_value=server)):
            self.assertEqual(mcp_stub.main(), 0)
            self.assertEqual(tools["halt_session"](session_id, "risk"), {"halted": True})
            for suffix in ("/", "?", "#", "..", "%2f", "\n"):
                with self.subTest(suffix=suffix):
                    self.assertEqual(tools["halt_session"](session_id + suffix), {"error": "invalid_session_id"})
            for invalid in ("", session_id[:-1], session_id.upper()):
                self.assertEqual(tools["halt_session"](invalid), {"error": "invalid_session_id"})
            self.assertEqual(request.call_count, 2)
            grant_file.unlink()
            self.assertEqual(tools["halt_session"](session_id), {"error": "grant_invalid", "http_status": 401})
            for empty in ("", " \n"):
                grant_file.write_text(empty)
                self.assertEqual(tools["halt_session"](session_id), {"error": "grant_invalid", "http_status": 401})
                self.assertEqual(tools["whoami"](), {"error": "grant_invalid", "http_status": 401})
            self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.args, ("POST", f"/v1/sessions/{session_id}/halt", {"reason": "risk"}))
        self.assertEqual(request.call_args.kwargs["headers"], {"X-Clipper-Grant": "TEST"})

    def test_native_rejects_invalid_grants_and_launch_requires_the_active_creator(self):
        from httpx import ASGITransport, AsyncClient
        from clipper_spike.auth import Credentials

        creds = Credentials("instance", "epoch", [], service.db)
        token = creds.create_grant("bot", ["paper:halt"])
        revoked = creds.create_grant("revoked", ["paper:halt"])
        self.assertTrue(creds.revoke_grant("revoked"))
        session = launcher.create_session(30)["session"]
        login = {"login": HUMAN["login"], "state": "active", "via": "test"}
        with patch.object(control.logins, "login_of_pid", return_value=login):
            control.bind_creator(session, control.who(123, None, "cli"))

        async def inline(func, *args, **kwargs):
            # The sandbox blocks the event-loop wakeup socket used by the thread-pool boundary.
            return func(*args)

        async def probe():
            base = f"/v1/sessions/{session}"
            transport = ASGITransport(app=service.native, client=("peer-pid", 123))
            async with AsyncClient(transport=transport, base_url="http://clipper") as client:
                for headers in ([('X-Clipper-Grant', '')], [('X-Clipper-Grant', 'invalid')],
                                [('X-Clipper-Grant', revoked)], [('X-Clipper-Grant', token), ('X-Clipper-Grant', '')]):
                    for suffix in ("halt", "launch"):
                        reply = await client.post(f"{base}/{suffix}", headers=headers, json={})
                        self.assertEqual((reply.status_code, reply.json()), (401, {"error": "invalid_grant"}))
                reply = await client.get("/v1/hello", headers={"X-Clipper-Grant": ""})
                self.assertEqual(reply.status_code, 401)
                lookup.assert_not_called()
                halt.assert_not_called()

                reply = await client.post(f"{base}/launch", headers={"X-Clipper-Grant": token}, json={})
                self.assertEqual(reply.status_code, 403)
                self.assertEqual(reply.json()["error"], "mcp_cannot_control")
                lookup.assert_not_called()

                reply = await client.post(f"{base}/halt", headers={"X-Clipper-Grant": token}, json={})
                self.assertEqual(reply.status_code, 200)
                self.assertEqual(halt.call_args.args[1]["principal"], "mcp:bot")
                lookup.assert_not_called()

                for wrong, state, error in (("another-login", "active", "not_controller"),
                                             (HUMAN["login"], "online", "login_not_active"),
                                             (None, None, "no_login")):
                    lookup.return_value = {**login, "login": wrong, "state": state}
                    reply = await client.post(f"{base}/launch", json={})
                    self.assertEqual(reply.status_code, 403)
                    self.assertEqual(reply.json()["error"], error)
                lookup.return_value = login
                with patch.object(lease, "boot_id", return_value="another-boot"):
                    reply = await client.post(f"{base}/launch", json={})
                self.assertEqual((reply.status_code, reply.json()["error"]), (409, "controller_not_current"))
                launch.assert_not_called()

                reply = await client.post(f"{base}/launch", json={})
                self.assertEqual((reply.status_code, reply.json()), (200, {"session": session}))
                launch.assert_called_once_with(session, "")

        with (patch("anyio.to_thread.run_sync", new=inline), patch.object(service, "creds", creds),
              patch.dict(service._state, {"admission": "open"}),
              patch.object(control.logins, "login_of_pid", return_value=login) as lookup,
              patch.object(control, "halt", return_value={"halted": True}) as halt,
              patch.object(launcher, "launch", return_value={"session": session}) as launch):
            asyncio.run(probe())

    def test_engine_adapter_rejects_withdrawn_id_after_reenable(self):
        from clipper_spike.engine_paper import EnginePaper, Limit

        async def probe():
            events = []
            with patch("clipper_spike.engine_paper.LiveNode"), patch("clipper_spike.engine_paper._PaperStrategy"):
                paper = EnginePaper(lambda kind, payload: events.append(kind), seed=9900, scripted=False)
            paper._running = True
            limit = Limit("BUY", 1, "100.00")
            paper.submit("withdrawn", limit, delay_s=30)
            paper.halt("test")
            paper.reenable()
            with self.assertRaisesRegex(ValueError, "withdrawn by halt"):
                paper.submit("withdrawn", limit)
            self.assertFalse(paper.cancel("withdrawn", "working"))
            self.assertEqual(events.count("withdrawn_by_halt"), 1)
            self.assertEqual(events.count("queued"), 1)
            paper.submit("fresh", limit)

        asyncio.run(probe())

    def test_killpoint_skip(self):
        self.arm("test", skip=2)
        result = subprocess.run([sys.executable, "-c", "from clipper_spike.faults import killpoint; "
                                 "killpoint('other'); killpoint('test'); killpoint('test'); "
                                 "print('next', flush=True); killpoint('test')"], capture_output=True, timeout=5)
        self.assertEqual(result.stdout, b"next\n")
        self.assertEqual(result.returncode, -signal.SIGKILL)
        self.fired("test")


if __name__ == "__main__":
    unittest.main()
