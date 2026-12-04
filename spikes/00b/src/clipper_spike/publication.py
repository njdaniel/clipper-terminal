"""Copy committed journal events, in journal order, to the gateway's durable app.db feed.

The feed cursor and its rows commit together. Sessions remain eligible after sealing, until their terminal
head is reached. The copied terminal head is a target for replay and the publication head is its progress.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading

from . import control, launcher, lease
from .faults import killpoint

BATCH_SIZE = 256


def init_db(c: sqlite3.Connection) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS published(
        publish_seq INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, event_id INTEGER NOT NULL,
        kind TEXT NOT NULL, payload TEXT, UNIQUE(session, event_id))""")
    c.execute("""CREATE TABLE IF NOT EXISTS publication_heads(
        session TEXT PRIMARY KEY, event_id INTEGER NOT NULL)""")


def head(c: sqlite3.Connection, session: str) -> int:
    row = c.execute("SELECT event_id FROM publication_heads WHERE session=?", (session,)).fetchone()
    return row[0] if row else 0


def publish_session(row: dict) -> int:
    session = row["session"]
    with contextlib.closing(launcher.db_readonly()) as app:
        after = head(app, session)
        terminal = app.execute("SELECT last_event_id FROM session_terminal_heads WHERE session=?", (session,)).fetchone()
    if terminal and (terminal[0] or 0) == after:
        return 0
    with contextlib.closing(lease.open_journal(session, readonly=True)) as journal:
        lease.check_journal_identity(journal, session, launcher.lease_id(row))
        events = journal.execute("SELECT id, kind, payload FROM events WHERE id>? ORDER BY id LIMIT ?",
                                 (after, BATCH_SIZE)).fetchall()
    if not events:
        return 0
    killpoint("gw_after_publish_read")
    with control.tx() as c:
        if head(c, session) != after:
            return 0  # another publisher already moved the cursor; take a fresh snapshot next time
        c.executemany("INSERT INTO published(session, event_id, kind, payload) VALUES (?,?,?,?)",
                      ((session, *event) for event in events))
        c.execute("INSERT INTO publication_heads VALUES (?,?) ON CONFLICT(session) DO UPDATE SET event_id=excluded.event_id",
                  (session, events[-1][0]))
        killpoint("gw_in_publish_txn")
    return len(events)


def listing(session: str, after: int, limit: int) -> dict:
    with contextlib.closing(launcher.db_readonly()) as c:
        columns = ("publish_seq", "session", "event_id", "kind", "payload")
        c.execute("BEGIN")  # a single snapshot for the cursor and the page
        rows = c.execute(f"SELECT {', '.join(columns)} FROM published WHERE session=? AND publish_seq>? "
                         "ORDER BY publish_seq LIMIT ?", (session, after, limit)).fetchall()
        return {"head": head(c, session), "events": [dict(zip(columns, (*r[:4], json.loads(r[4]) if r[4] else None)))
                                                    for r in rows]}


def publisher_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        backlog = False
        try:
            for row in launcher.session_rows():
                if stop.is_set():
                    return
                try:
                    backlog |= publish_session(row) == BATCH_SIZE
                except (sqlite3.Error, OSError, lease.LeaseError, lease.JournalMissing) as exc:
                    launcher.log_once(f"publish:{row['session']}", "publish_retry", session=row["session"], error=str(exc))
        except (sqlite3.Error, OSError) as exc:
            launcher.log_once("publisher_loop", "publish_scan_failed", error=str(exc))
        if not backlog:
            stop.wait(0.25)
