"""Proof 0B check 7 guest-side probe. Run inside the guest as `clipper` with the runtime interpreter:

  /opt/clipper/0.0.3/venv/bin/python ~/check7/probe7.py <command> [args]

  tray                         is the shell's StatusNotifierItem registered? (and its menu layout)
  tray-click LABEL             activate a tray menu item the way the panel does (com.canonical.dbusmenu Event)
  journal SESSION              journal head, generations, event counts, integrity_check (read-only)
  session SESSION              app.db row and intents for a session (read-only)
  tamper SESSION FIELD VALUE   (service stopped) rewrite a launch intent's invocation_id or generation
  fdinfo PID                   the process's descriptors on session files, with O_CLOEXEC
  integrity                    PRAGMA integrity_check on app.db and every journal
  beat JOB                     a backtest job's heartbeat file
Prints one JSON document.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

HOME = Path.home()
STATE = HOME / ".local/state/clipper"
SESS = HOME / ".local/share/clipper/sessions"
WATCHER = ["org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher"]



def _payload(p):
    """Event payloads are JSON or a plain string (e.g. fault_stop_overrun's reason)."""
    if not p:
        return None
    try:
        return json.loads(p)
    except ValueError:
        return p

def bus(*args: str):
    r = subprocess.run(["busctl", "--user", "--json=short", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(json.dumps({"error": "busctl", "args": args, "stderr": r.stderr.strip()}))
    return json.loads(r.stdout)["data"] if r.stdout.strip() else None


def tray_item() -> dict:
    items = bus("get-property", *WATCHER, "RegisteredStatusNotifierItems")
    found = None
    for it in items:
        name, _, path = it.partition("/")
        path = "/" + path
        try:
            pid = bus("call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                      "GetConnectionUnixProcessID", "s", name)[0]
        except SystemExit:
            continue
        comm = Path(f"/proc/{pid}/comm").read_text().strip() if Path(f"/proc/{pid}/comm").exists() else "?"
        if comm == "clipper-shell":
            menu = bus("get-property", name, path, "org.kde.StatusNotifierItem", "Menu")
            found = {"item": it, "bus_name": name, "path": path, "pid": pid, "menu_path": menu}
    return {"registered_items": items, "clipper": found}


def menu_items(t: dict) -> list[dict]:
    layout = bus("call", t["bus_name"], t["menu_path"], "com.canonical.dbusmenu", "GetLayout", "iias", "--",
                 "0", "-1", "0")
    out = []
    for child in layout[1][2]:
        cid, props, _ = child["data"]
        out.append({"id": cid, "label": props.get("label", {}).get("data")})
    return out


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def journal(session: str) -> dict:
    c = ro(SESS / f"{session}.journal.db")
    q = lambda s: c.execute(s).fetchall()  # noqa: E731
    out = {
        "generations": [dict(zip(["generation", "invocation_id", "pid", "boot_id", "runtime", "started"], r))
                        for r in q("SELECT * FROM generations")],
        "events_by_kind": dict(q("SELECT kind, COUNT(*) FROM events GROUP BY kind")),
        "last_event": dict(zip(["id", "generation", "kind", "t"],
                               (q("SELECT id, generation, kind, t FROM events ORDER BY id DESC LIMIT 1") or [[None] * 4])[0])),
        "special_events": [dict(zip(["id", "kind", "payload"], (r[0], r[1], _payload(r[2]))))
                           for r in q("SELECT id, kind, payload FROM events WHERE kind != 'tick'")],
        "terminal": [dict(zip(["status", "reason", "written_by", "generation", "last_event_id", "unresolved", "t"], r[1:]))
                     for r in q("SELECT * FROM terminal")],
        "seal": [dict(zip(["terminal_status", "t"], r[1:])) for r in q("SELECT * FROM seal")],
        "integrity_check": q("PRAGMA integrity_check")[0][0],
    }
    return out


def session(sid: str) -> dict:
    c = ro(STATE / "app.db")
    cols = [d[1] for d in c.execute("PRAGMA table_info(sessions)")]
    row = c.execute("SELECT * FROM sessions WHERE session=?", (sid,)).fetchone()
    icols = [d[1] for d in c.execute("PRAGMA table_info(session_intents)")]
    its = [dict(zip(icols, r)) for r in c.execute("SELECT * FROM session_intents WHERE session=?", (sid,))]
    return {"session": dict(zip(cols, row)) if row else None, "intents": its}


def main() -> None:
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "tray":
        t = tray_item()
        if t["clipper"]:
            t["menu"] = menu_items(t["clipper"])
        out = t
    elif cmd == "tray-click":
        t = tray_item()["clipper"]
        if not t:
            raise SystemExit(json.dumps({"error": "no clipper tray item"}))
        item = next((m for m in menu_items(t) if m["label"] == args[0]), None)
        if not item:
            raise SystemExit(json.dumps({"error": "no such menu item", "label": args[0]}))
        bus("call", t["bus_name"], t["menu_path"], "com.canonical.dbusmenu", "Event", "isvu", "--",
            str(item["id"]), "clicked", "s", "", "0")
        out = {"clicked": item, "tray": t["item"]}
    elif cmd == "journal":
        out = journal(args[0])
    elif cmd == "session":
        out = session(args[0])
    elif cmd == "tamper":
        sid, field, value = args
        assert field in ("invocation_id", "generation")
        c = sqlite3.connect(STATE / "app.db")
        before = c.execute(f"SELECT {field} FROM session_intents WHERE session=?", (sid,)).fetchone()[0]
        with c:
            c.execute(f"UPDATE session_intents SET {field}=? WHERE session=?",
                      (int(value) if field == "generation" else value, sid))
        out = {"session": sid, "field": field, "before": before, "after": value}
    elif cmd == "fdinfo":
        pid = args[0]
        out = []
        for n in os.listdir(f"/proc/{pid}/fd"):
            try:
                tgt = os.readlink(f"/proc/{pid}/fd/{n}")
            except OSError:
                continue
            if str(SESS) in tgt:
                flags = next(ln for ln in open(f"/proc/{pid}/fdinfo/{n}") if ln.startswith("flags:")).split()[1]
                out.append({"fd": int(n), "target": tgt, "flags_octal": flags,
                            "O_CLOEXEC": bool(int(flags, 8) & 0o2000000)})
    elif cmd == "integrity":
        out = {"app.db": ro(STATE / "app.db").execute("PRAGMA integrity_check").fetchone()[0]}
        for j in sorted(SESS.glob("*.journal.db")):
            out[j.name] = ro(j).execute("PRAGMA integrity_check").fetchone()[0]
    elif cmd == "beat":
        out = json.loads((STATE / "jobs" / f"{args[0]}.json").read_text())
    else:
        raise SystemExit(f"unknown command {cmd}")
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
