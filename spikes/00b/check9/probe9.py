#!/usr/bin/env python3
"""Guest evidence probe. Database inspection uses read-only transactions and explicit table allowlists."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from unittest.mock import patch

from clipper_spike import lease, paths

APP_TABLES = (
    "sessions", "session_intents", "approvals", "outbox", "published", "publication_heads",
    "session_terminal_heads", "session_halts",
)
JSON_COLUMNS = {"intent", "prepared_by", "payload", "receipt", "terminal", "outcome", "unresolved_receipts"}


def readonly(path):
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, isolation_level=None, timeout=3)
    db.row_factory = sqlite3.Row
    return db


def rows(db, sql, args=()):
    result = [dict(row) for row in db.execute(sql, args)]
    for row in result:
        for key, value in row.items():
            if key in JSON_COLUMNS and value is not None:
                row[key] = json.loads(value)
        # The lease nonce is a fencing secret. The inode/device suffice for this evidence.
        row.pop("lease_nonce", None)
        row.pop("exec_start", None)
    return result


def settings(db):
    return {"journal_mode": db.execute("PRAGMA journal_mode").fetchone()[0],
            "synchronous": db.execute("PRAGMA synchronous").fetchone()[0]}


def integrity(db):
    return [row[0] for row in db.execute("PRAGMA integrity_check")]


def reserve(session):
    try:
        stat = lease.reserve_path(session).stat()
    except FileNotFoundError:
        return {"exists": False, "allocated_bytes": 0}
    return {"exists": True, "size": stat.st_size, "blocks_512": stat.st_blocks,
            "allocated_bytes": stat.st_blocks * 512}


def journal(session):
    with closing(readonly(lease.journal_path(session))) as db:
        db.execute("BEGIN")
        tables = {table: rows(db, f'SELECT * FROM "{table}" ORDER BY rowid') for table in lease.LEDGER_TABLES}
        return {**tables, "head": lease.journal_head(db), "reserve": reserve(session),
                "reader_settings": settings(db), "integrity_check": integrity(db)}


def appdb(session):
    with closing(readonly(paths.state_dir() / "app.db")) as db:
        db.execute("BEGIN")
        tables = {table: rows(db, f'SELECT * FROM "{table}" WHERE session=? ORDER BY rowid', (session,))
                  for table in APP_TABLES}
        return {**tables, "reader_settings": settings(db), "integrity_check": integrity(db)}


def all_integrity():
    files = [paths.state_dir() / "app.db", *sorted(lease.sessions_dir().glob("*.journal.db"))]
    with_result = {}
    for file in files:
        try:
            with closing(readonly(file)) as db:
                with_result[file.name] = integrity(db)
        except (OSError, sqlite3.Error) as exc:
            with_result[file.name] = [str(exc)]
    return with_result


def publication_backlog():
    with closing(readonly(paths.state_dir() / "app.db")) as db:
        writer_heads = list(db.execute(
            "SELECT s.session, COALESCE(p.event_id, 0) FROM sessions s "
            "LEFT JOIN publication_heads p USING (session)"))
    pending = {}
    for session, head in writer_heads:
        with closing(readonly(lease.journal_path(session))) as db:
            ids = [row[0] for row in db.execute("SELECT id FROM events WHERE id>? ORDER BY id", (head,))]
        if ids:
            pending[session] = ids
    return pending


def commit_sample(session):
    def wal_size(path):
        wal = path.with_name(f"{path.name}-wal")
        try:
            return wal.stat().st_size
        except FileNotFoundError:
            return 0

    file = lease.journal_path(session)
    with closing(readonly(file)) as db:
        event = db.execute("SELECT id, kind, t FROM events ORDER BY id DESC LIMIT 1").fetchone()
        admission = db.execute("SELECT id, kind, t FROM events WHERE kind IN "
                               "('command_received','order_accepted','order_filled') ORDER BY id DESC LIMIT 1").fetchone()
    return {"guest_time": time.time(), "last_event": dict(event) if event else None,
            "last_order_event": dict(admission) if admission else None, "journal_wal_bytes": wal_size(file),
            "app_wal_bytes": wal_size(paths.state_dir() / "app.db")}


def watch_terminal(session, stop):
    from clipper_spike.peer import NativeError, native_request

    # The API's guest timestamp precedes the independent journal read. A later journal
    # terminal cannot validate an earlier API claim even if it arrives before our probe.
    while not stop.exists():
        sample = {}
        try:
            status, body = native_request("GET", "/v1/sessions", timeout=2)
            sample.update(http_status=status, observed_at=time.time())
            if status == 200:
                row, = [row for row in body if row["session"] == session]
                sample.update(status=row["status"], terminal=row["terminal"], api_journal=row["journal"])
                try:
                    with closing(readonly(lease.journal_path(session))) as db:
                        sample["journal"] = lease.journal_head(db)
                except sqlite3.Error as exc:
                    sample["journal_read_error"] = str(exc)
            else:
                sample["error"] = body.get("error") if isinstance(body, dict) else None
        except (NativeError, OSError) as exc:
            sample.update(observed_at=time.time(), transport_error=type(exc).__name__)
        print(json.dumps(sample), flush=True)
        time.sleep(0.15)


async def mcp_halt(session, client, reason):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    grant = paths.config_dir() / "grants" / f"{client}.token"
    command = StdioServerParameters(command="/usr/bin/clipper-mcp", args=["--grant-file", str(grant)])

    async def call(connection, name, args):
        response = await connection.call_tool(name, args)
        structured = getattr(response, "structured_content", None) or getattr(response, "structuredContent", None)
        return structured if structured is not None else json.loads(response.content[0].text)

    async with asyncio.timeout(25), stdio_client(command) as (read, write), ClientSession(read, write) as connection:
        await connection.initialize()
        tools = sorted(tool.name for tool in (await connection.list_tools()).tools)
        principal = await call(connection, "whoami", {})
        result = await call(connection, "halt_session", {"session_id": session, "reason": reason})
        return {"transport": "stdio", "tools": tools, "principal": principal["principal"],
                "http_status": result.get("http_status", 200),
                "body": {key: result[key] for key in ("error", "scope", "halted", "applied") if key in result}}


def progress(session):
    with closing(readonly(paths.state_dir() / "app.db")) as app:
        app.execute("BEGIN")
        row = app.execute("SELECT status FROM sessions WHERE session=?", (session,)).fetchone()
        intents = [row[0] for row in app.execute("SELECT state FROM session_intents WHERE session=?", (session,))]
        pub = app.execute("SELECT event_id FROM publication_heads WHERE session=?", (session,)).fetchone()
        gate = app.execute("SELECT halt_event FROM session_halts WHERE session=?", (session,)).fetchone()
        pending = app.execute("SELECT count(*) FROM outbox WHERE session=? AND state='pending'", (session,)).fetchone()[0]
    with closing(readonly(lease.journal_path(session))) as db:
        db.execute("BEGIN")
        head = lease.journal_head(db)
        fills = db.execute("SELECT count(*) FROM cash").fetchone()[0]
        order_status = dict(db.execute("SELECT order_id, status FROM orders"))
        strategy_receipts = db.execute("SELECT count(*) FROM commands WHERE actor='strategy'").fetchone()[0]
    return {"status": row[0] if row else None, "intents": intents, "publish_head": pub[0] if pub else 0,
            "pending": pending, "head": head, "fills": fills, "reserve": reserve(session),
            "order_status": order_status, "strategy_receipts": strategy_receipts,
            "halt_event": gate[0] if gate else None}


def writer_settings():
    from clipper_spike import launcher

    # synchronous is per connection. Exercise the installed production writer factories on scratch databases.
    with tempfile.TemporaryDirectory(prefix="check9-settings-") as directory:
        root = Path(directory)
        with patch.object(paths, "state_dir", return_value=root / "state"), \
                patch.object(paths, "data_dir", return_value=root / "data"):
            lid = lease.create_lease("scratch")
            lease.create_journal("scratch", lid)
            with closing(launcher.db()) as app, closing(lease.open_journal("scratch")) as journal_db:
                return {"source": "installed writer factories on disposable databases",
                        "sqlite_version": sqlite3.sqlite_version, "app.db": settings(app),
                        "journal": settings(journal_db)}


def seal_attempts(session):
    file = lease.journal_path(session)
    before = journal(session)
    if not before["head"]["sealed"] or not before["cash"]:
        raise SystemExit("seal-attempts requires a sealed journal with a committed fill")
    attempts = []
    with closing(sqlite3.connect(f"{file.as_uri()}?mode=rw", uri=True, isolation_level=None)) as db:
        for table in lease.LEDGER_TABLES:
            if not before[table]:
                raise SystemExit(f"seal-attempts requires an existing row in {table}")
            primary = db.execute(f'PRAGMA table_info("{table}")').fetchone()[1]
            statements = {
                "INSERT": f'INSERT INTO "{table}" SELECT * FROM "{table}" LIMIT 1',
                "UPDATE": f'UPDATE "{table}" SET "{primary}"="{primary}"',
                "DELETE": f'DELETE FROM "{table}"',
            }
            for operation, sql in statements.items():
                error = code = None
                db.execute("SAVEPOINT mutation")
                try:
                    db.execute(sql)
                except sqlite3.Error as exc:
                    error, code = str(exc), exc.sqlite_errorname
                finally:
                    db.execute("ROLLBACK TO mutation")
                    db.execute("RELEASE mutation")
                attempts.append({"table": table, "operation": operation, "error": error, "code": code})
    return {"target": "real sealed journal", "path": str(file), "tables": lease.LEDGER_TABLES,
            "attempts": attempts, "unchanged": before == journal(session)}


def worker_request(session, action, value):
    from clipper_spike.launcher import worker_call
    from clipper_spike.session_worker import digest

    if action == "stop":
        return worker_call(session, {"cmd": "stop", "login": value}, timeout=35)
    row, = [row for row in appdb(session)["outbox"] if row["command_id"] == value]
    payload = {**row["payload"], "generation": row["generation"], "dispatch_expiry": row["dispatch_expiry"],
               "policy_revision": row["policy_revision"]}
    if action == "replay":
        return worker_call(session, payload)
    if action == "replay-held":
        # Deliver precisely the committed outbox packet to the same listener while the gateway's
        # usual pathname is unavailable. This stages a committed receipt the gateway has not seen.
        file = lease.worker_socket(session)
        with patch.object(lease, "worker_socket", return_value=file.with_suffix(".check9-held")):
            return worker_call(session, payload)
    order = {**payload["order"], "price": payload["order"]["price"] + 1}
    changed = {**payload, "order": order, "digest": digest({"session": session, "order": order, "delay": payload["delay"]})}
    if action == "sealed-conflict":
        # The real worker answers in its brief exit grace. Use the same process and open
        # the second socket immediately after the worker confirms that the journal is sealed.
        stopped = worker_call(session, {"cmd": "stop", "login": payload["login"]}, timeout=35)
        return {"stop": stopped, "reply": worker_call(session, changed)}
    return {
        "command_id": value, "original_digest": row["digest"], "changed_digest": changed["digest"],
        "generation_mismatch": worker_call(session, {**changed, "login": "check9-foreign",
                                                     "generation": row["generation"] + 1}),
        "wrong_controller": worker_call(session, {**changed, "login": "check9-foreign"}),
        "reply": worker_call(session, changed),
    }


def lifecycle(session):
    evidence = {}
    for name in ("lifecycle.log", "worker.log"):
        file = paths.state_dir() / name
        with file.open() as stream:
            rows, unparsed = [], []
            for line in stream:
                if session not in line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    unparsed.append(line.rstrip("\n"))  # e.g. a traceback line naming the session
                    continue
                if isinstance(row, dict) and row.get("session") == session:
                    rows.append(row)
            evidence[name] = rows
            if unparsed:
                evidence[f"{name}:unparsed"] = unparsed
    return evidence


def pin_app(ready):
    """Keep an app.db read snapshot open so checked WAL frames cannot be recycled under pressure."""
    with closing(readonly(paths.state_dir() / "app.db")) as db:
        db.execute("BEGIN")
        db.execute("SELECT count(*) FROM sessions").fetchone()
        Path(ready).touch()
        time.sleep(180)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("appdb", "journal", "dump", "progress", "seal-attempts", "worker-call", "lifecycle",
                 "commit-sample", "watch-terminal", "mcp-halt"):
        command = sub.add_parser(name)
        command.add_argument("session")
        if name == "worker-call":
            command.add_argument("action", choices=("conflict", "sealed-conflict", "replay", "replay-held", "stop"))
            command.add_argument("value")
        elif name == "watch-terminal":
            command.add_argument("stop", type=Path)
        elif name == "mcp-halt":
            command.add_argument("client", choices=("check9-halt", "check9-read"))
            command.add_argument("reason")
    for name in ("integrity", "writer-settings", "publication-backlog"):
        sub.add_parser(name)
    sub.add_parser("pin-app").add_argument("ready")
    args = parser.parse_args()
    if hasattr(args, "session") and not re.fullmatch(r"[a-f0-9]{12}", args.session):
        parser.error("invalid session ID")
    if args.command == "pin-app":
        pin_app(args.ready)
        return
    if args.command == "watch-terminal":
        watch_terminal(args.session, args.stop)
        return
    if args.command == "worker-call":
        result = worker_request(args.session, args.action, args.value)
    elif args.command == "mcp-halt":
        result = asyncio.run(mcp_halt(args.session, args.client, args.reason))
    elif args.command == "dump":
        result = {"session": args.session, "app": appdb(args.session), "journal": journal(args.session)}
    elif args.command == "integrity":
        result = all_integrity()
    elif args.command == "writer-settings":
        result = writer_settings()
    elif args.command == "publication-backlog":
        result = publication_backlog()
    else:
        query = {"appdb": appdb, "journal": journal, "progress": progress, "seal-attempts": seal_attempts,
                 "lifecycle": lifecycle, "commit-sample": commit_sample}
        result = query[args.command](args.session)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
