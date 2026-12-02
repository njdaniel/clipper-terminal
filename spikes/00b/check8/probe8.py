"""Proof 0B check 8 guest-side probe. Run inside the guest as `clipper` (directly, or `sudo -u clipper` from the
`observer` account, which opens no clipper login), with the runtime interpreter:

  /opt/clipper/<v>/venv/bin/python -I ~/check8/probe8.py <command> [args]

  journal SESSION    the whole session journal, read-only: generations, events (ticks counted, not listed),
                     receipts (commands), orders, terminal, seal, integrity_check
  appdb SESSION      app.db rows for the session: session, intents, controller, approvals, outbox, control
                     transfers, notifications, the persisted ending (read-only)
  integrity          PRAGMA integrity_check on app.db and every journal
  logins             logind sessions of this user with their state (sd-login), and this process's own login
  login-of PID       the login the service would attribute process PID to
  worker-call SESSION JSON   one request on the worker's private socket (negative controls)
Prints one JSON document.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

HOME = Path("/home/clipper")
STATE = HOME / ".local/state/clipper"
SESS = HOME / ".local/share/clipper/sessions"


def _payload(p):
    if not p:
        return None
    try:
        return json.loads(p)
    except ValueError:
        return p


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def rows(c, sql, args=()):
    cur = c.execute(sql, args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def journal(session: str) -> dict:
    c = ro(SESS / f"{session}.journal.db")
    ev = rows(c, "SELECT id, generation, kind, payload, t FROM events ORDER BY id")
    for e in ev:
        e["payload"] = _payload(e["payload"])
    term = rows(c, "SELECT * FROM terminal")
    for t in term:
        t["unresolved_receipts"] = _payload(t["unresolved_receipts"])
    return {
        "generations": rows(c, "SELECT * FROM generations"),
        "events_by_kind": dict(c.execute("SELECT kind, COUNT(*) FROM events GROUP BY kind").fetchall()),
        "max_event_id": c.execute("SELECT MAX(id) FROM events").fetchone()[0],
        "event_count": c.execute("SELECT COUNT(*) FROM events").fetchone()[0],
        "events": [e for e in ev if e["kind"] != "tick"],
        "last_tick": next((e for e in reversed(ev) if e["kind"] == "tick"), None),
        "commands": rows(c, "SELECT * FROM commands ORDER BY t"),
        "orders": rows(c, "SELECT * FROM orders ORDER BY t"),
        "terminal": term,
        "seal": rows(c, "SELECT * FROM seal"),
        "integrity_check": c.execute("PRAGMA integrity_check").fetchone()[0],
    }


def appdb(session: str) -> dict:
    c = ro(STATE / "app.db")
    out = {}
    for name, table in (("session", "sessions"), ("intents", "session_intents"), ("controller", "controllers"),
                        ("approvals", "approvals"), ("outbox", "outbox"), ("transfers", "control_transfers"),
                        ("notifications", "notifications"), ("ending", "session_ending")):
        out[name] = rows(c, f"SELECT * FROM {table} WHERE session=?", (session,))
    for a in out["approvals"]:
        a["intent"], a["prepared_by"] = _payload(a["intent"]), _payload(a["prepared_by"])
    for t in out["transfers"]:
        t["frm"], t["too"], t["invalidated"] = _payload(t["frm"]), _payload(t["too"]), _payload(t["invalidated"])
    for s in out["session"]:
        s["terminal"] = _payload(s["terminal"])
    return out


def integrity() -> dict:
    out = {"app.db": ro(STATE / "app.db").execute("PRAGMA integrity_check").fetchone()[0]}
    for j in sorted(SESS.glob("*.journal.db")):
        out[j.name] = ro(j).execute("PRAGMA integrity_check").fetchone()[0]
    return out


def logins_now() -> dict:
    from clipper_spike import logins
    r = subprocess.run(["loginctl", "list-sessions", "--no-legend"], capture_output=True, text=True)
    sess = []
    for line in r.stdout.splitlines():
        p = line.split()
        if p and p[2] == "clipper":
            sess.append({"login": p[0], "state": logins.session_state(p[0]), "class": logins.session_class(p[0]),
                         "line": line.strip()})
    return {"clipper_logins": sess, "me": logins.my_login()}


def main() -> None:
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "journal":
        out = journal(args[0])
    elif cmd == "appdb":
        out = appdb(args[0])
    elif cmd == "integrity":
        out = integrity()
    elif cmd == "logins":
        out = logins_now()
    elif cmd == "worker-call":
        import socket
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(f"/run/user/1000/clipper/sessions/{args[0]}.sock")
        s.sendall((args[1] + "\n").encode())
        out = json.loads(s.makefile().readline())
    elif cmd == "login-of":
        from clipper_spike import logins
        out = logins.login_of_pid(int(args[0]))
    else:
        raise SystemExit(f"unknown command {cmd}")
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
