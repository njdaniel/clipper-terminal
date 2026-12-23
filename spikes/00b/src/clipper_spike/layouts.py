"""D37 prototype (draft issue E2): saved layouts, the set of open windows and each window's whole chart state.

At spike level a layout is the main window and its detached chart windows: for each window its chart id (`main`
or `chart-N`, the shell's window label), where it is and how big (outer position, inner size, physical pixels, when
the window manager gave them) and a snapshot of its chart's state (symbol, timeframe, chart type, indicators,
styles, compare, timezone, sync, sessions). The snapshot is read from the workspace when the layout is saved, so a
layout holds the service's values, never only a page's. The product's dock tree (splits, tabs) needs the product
shell; it is not here.

Layouts are workspace state like templates: saved, listed, renamed and deleted by any window, the CLI or an agent,
each with its own revision (a stale change is a `conflict`), and logged under the key `layouts`. Applying one
changes each chart that differs from its snapshot, one revisioned chart change per chart (so every window on it
follows), then logs `{"applied": name, "windows": [...]}` under `layouts`; the main window of the native shell
follows that key and opens, closes and places the detached windows to match (the browser has no shell: there the
charts change and the windows do not). Applying is not atomic across charts: each chart change is its own
transaction (a failure part way names the charts already changed).

The window set the shell has open is reported by its main window (`report_windows`, in memory, a hint like
`presentation`), so an agent can save "what is open now" without knowing the windows. Throwaway prototype (Epic 07).

E3: a window whose chart shows a grid also saves the state of each chart in its shown cells (`cells`: chart id,
state, chart revision); applying gives the cells their states first, then the window's chart its grid. A layout
saved before grids existed has no `grid` key: applying it leaves the window's grid as it is.
"""
from __future__ import annotations

import json
import re
import threading
import time

from . import workspace
from .workspace import WorkspaceError

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}")
WINDOW_ID = re.compile(r"(main|chart-[0-9]{1,6}|b[0-9]{1,6})")
MAX_LAYOUTS = 100
MAX_WINDOWS = 16
LOG_KEY = "layouts"
STATE_KEYS = ("symbol", "timeframe", "chart_type", "indicators", "styles", "compare", "timezone", "sync", "sessions",
              "grid")             # E3: a window's grid (arrangement and cells); the cells' own states go in `cells`
GEOMETRY = ("x", "y", "w", "h")
POS_RANGE = (-32768, 32767)
SIZE_RANGE = (100, 16384)
REPORT_TTL = 40.0                  # a window set reported longer ago than this is not "what is open now"

_reported: dict = {}
_lock = threading.Lock()


def init_db(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS ws_layouts(
        name TEXT PRIMARY KEY, windows TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL,
        updated_by TEXT NOT NULL)""")


def check_name(name) -> str:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise WorkspaceError(400, "bad_layout_name",
                             detail="1-40 letters, digits, space, _ . - (starting with a letter or digit)")
    return name


def validate_windows(raw) -> list[dict]:
    """[{"chart_id": "main"|"chart-N"|"bN", "x", "y", "w", "h": ints (optional, all four or none),
    "monitor": name (optional)}] or plain chart ids; 1..16 windows, each chart once, at most one main."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_WINDOWS:
        raise WorkspaceError(400, "bad_windows", detail=f"a list of 1 to {MAX_WINDOWS} windows")
    out, seen = [], set()
    for w in raw:
        if isinstance(w, str):
            w = {"chart_id": w}
        if not isinstance(w, dict) or not set(w) <= {"chart_id", "monitor", *GEOMETRY}:
            raise WorkspaceError(400, "bad_windows", detail="each window: chart_id, and x, y, w, h, monitor if known")
        cid = w.get("chart_id")
        if not isinstance(cid, str) or not WINDOW_ID.fullmatch(cid):
            raise WorkspaceError(400, "bad_windows", detail=f"chart_id is main, chart-N or bN: {str(cid)[:20]!r}")
        if cid in seen:
            raise WorkspaceError(400, "bad_windows", detail=f"{cid} appears twice")
        seen.add(cid)
        win = {"chart_id": cid}
        geo = [k for k in GEOMETRY if w.get(k) is not None]
        if geo:
            if len(geo) != 4:
                raise WorkspaceError(400, "bad_windows", detail=f"{cid}: x, y, w and h together, or none")
            for k in GEOMETRY:
                v, (lo, hi) = w[k], (POS_RANGE if k in ("x", "y") else SIZE_RANGE)
                if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                    raise WorkspaceError(400, "bad_windows", detail=f"{cid}: {k} is an integer {lo}..{hi}")
                win[k] = v
        if w.get("monitor") is not None:
            m = w["monitor"]
            if not isinstance(m, str) or not 1 <= len(m) <= 64 or not m.isprintable():
                raise WorkspaceError(400, "bad_windows", detail=f"{cid}: monitor is a name of 1 to 64 characters")
            win["monitor"] = m
        out.append(win)
    return out


def _row(r) -> dict:
    return {"name": r[0], "windows": json.loads(r[1]), "revision": r[2], "updated": r[3], "updated_by": r[4]}


def _log(c, revision: int, actor: str, fields: dict, at: float) -> int:
    return c.execute("INSERT INTO ws_changes(chart_id, revision, actor, fields, at) VALUES (?,?,?,?,?)",
                     (LOG_KEY, revision, actor, json.dumps(fields), at)).lastrowid


def _tx(c, fn):
    c.execute("BEGIN IMMEDIATE")
    try:
        out = fn()
        c.execute("COMMIT")
        return out
    except BaseException:
        c.execute("ROLLBACK")
        raise


def _summary(lay: dict) -> dict:
    return {**{k: lay[k] for k in ("name", "revision", "updated", "updated_by")},
            "windows": [{"chart_id": w["chart_id"], "symbol": w["state"]["symbol"],
                         "timeframe": w["state"]["timeframe"]} for w in lay["windows"]]}


def list_all(c) -> dict:
    rows = c.execute("SELECT name, windows, revision, updated, updated_by FROM ws_layouts "
                     "ORDER BY name COLLATE NOCASE").fetchall()
    return {"layouts": [_summary(_row(r)) for r in rows]}


def _get(c, name):
    return c.execute("SELECT name, windows, revision, updated, updated_by FROM ws_layouts WHERE name=?",
                     (name,)).fetchone()


def get(c, name: str) -> dict:
    check_name(name)
    r = _get(c, name)
    if r is None:
        raise WorkspaceError(404, "unknown_layout", name=name)
    return _row(r)


# ---- the window set the shell has open, as its main window last reported it (in memory, like presentation)
def report_windows(raw, actor: str) -> dict:
    wins = validate_windows(raw)
    with _lock:
        _reported.clear()
        _reported.update({"windows": wins, "at": time.time(), "by": actor})
    return reported()


def reported() -> dict:
    with _lock:
        r = dict(_reported)
    if not r:
        return {"windows": None, "fresh": False}
    return {**r, "age_s": round(time.time() - r["at"], 1), "fresh": time.time() - r["at"] < REPORT_TTL}


def save(c, name, windows, expected_revision, actor: str) -> dict:
    """Create (expected_revision None) or replace (its revision now) a layout of these windows, each with its
    chart's state as the workspace has it now. windows None: the window set the shell reported (if fresh)."""
    check_name(name)
    if windows is None:
        rep = reported()
        if not rep["fresh"]:
            raise WorkspaceError(400, "no_window_set",
                                 detail="no shell reported its windows lately: pass windows (chart ids)")
        windows = rep["windows"]
    wins = validate_windows(windows)

    def run():
        snap = []
        for w in wins:
            r = c.execute(f"SELECT {workspace.CHART_COLS} FROM ws_charts WHERE chart_id=?", (w["chart_id"],)).fetchone()
            if r is None:
                raise WorkspaceError(404, "unknown_chart", chart_id=w["chart_id"])
            st = workspace._row(r)
            item = {**w, "state": {k: st[k] for k in STATE_KEYS}, "chart_revision": st["revision"]}
            shown = st["grid"]["cells"][:workspace.GRID_ARRANGEMENTS[st["grid"]["arrangement"]] - 1]
            if shown:                                  # E3: the charts in the window's other grid cells
                item["cells"] = []
                for cell in shown:
                    cr = c.execute(f"SELECT {workspace.CHART_COLS} FROM ws_charts WHERE chart_id=?", (cell,)).fetchone()
                    if cr is None:
                        raise WorkspaceError(404, "unknown_chart", chart_id=cell)
                    cs = workspace._row(cr)
                    item["cells"].append({"chart_id": cell, "state": {k: cs[k] for k in STATE_KEYS if k != "grid"},
                                          "chart_revision": cs["revision"]})
            snap.append(item)
        cur, now = _get(c, name), time.time()
        if cur is None:
            if expected_revision is not None:
                raise WorkspaceError(404, "unknown_layout", name=name)
            if c.execute("SELECT COUNT(*) FROM ws_layouts").fetchone()[0] >= MAX_LAYOUTS:
                raise WorkspaceError(400, "too_many_layouts", limit=MAX_LAYOUTS)
            rev = 1
            c.execute("INSERT INTO ws_layouts VALUES (?,?,?,?,?)", (name, json.dumps(snap), rev, now, actor))
        else:
            cur = _row(cur)
            if expected_revision != cur["revision"]:
                raise WorkspaceError(409, "conflict", current=_summary(cur),
                                     detail="exists: pass its revision to replace it" if expected_revision is None
                                     else "changed since you read it")
            rev = cur["revision"] + 1
            c.execute("UPDATE ws_layouts SET windows=?, revision=?, updated=?, updated_by=? WHERE name=?",
                      (json.dumps(snap), rev, now, actor, name))
        _log(c, rev, actor, {"layout": name}, now)
        return _row(_get(c, name))
    return _tx(c, run)


def rename(c, name, new_name, expected_revision, actor: str) -> dict:
    check_name(name)
    check_name(new_name)

    def run():
        cur = get(c, name)
        if expected_revision != cur["revision"]:
            raise WorkspaceError(409, "conflict", current=_summary(cur))
        if new_name != name and _get(c, new_name) is not None:
            raise WorkspaceError(409, "name_taken", name=new_name)
        now, rev = time.time(), cur["revision"] + 1
        c.execute("UPDATE ws_layouts SET name=?, revision=?, updated=?, updated_by=? WHERE name=?",
                  (new_name, rev, now, actor, name))
        _log(c, rev, actor, {"layout": new_name, "renamed_from": name}, now)
        return _row(_get(c, new_name))
    return _tx(c, run)


def delete(c, name, expected_revision, actor: str) -> dict:
    check_name(name)

    def run():
        cur = get(c, name)
        if expected_revision != cur["revision"]:
            raise WorkspaceError(409, "conflict", current=_summary(cur))
        c.execute("DELETE FROM ws_layouts WHERE name=?", (name,))
        _log(c, cur["revision"] + 1, actor, {"layout": name, "deleted": True}, time.time())
        return {"name": name, "deleted": True}
    return _tx(c, run)


def _diff(cur: dict, saved: dict) -> dict:
    return {k: saved[k] for k in STATE_KEYS if k in saved and cur.get(k) != saved[k]}   # older layouts: no grid


def apply(c, name, actor: str) -> dict:
    """Give each chart its saved state (one revisioned chart change per chart that differs), then log the window
    set for the shell. Every snapshot is validated before any chart changes."""
    lay = get(c, name)
    for w in lay["windows"]:
        for x in [*w.get("cells", []), w]:
            try:
                workspace.validate(x["state"])
            except WorkspaceError as e:
                raise WorkspaceError(e.status, "layout_invalid", chart_id=x["chart_id"], reason=e.body) from None
    charts, done = [], []
    # E3: each window's grid cells first, then the window's own chart (so its grid never meets a cell still
    # showing a grid of its own)
    for w in [x for win in lay["windows"] for x in [*win.get("cells", []), win]]:
        cid = w["chart_id"]
        for attempt in range(3):                       # a window's own change may get in between: read again
            cur = workspace.get(c, cid)
            diff = _diff(cur, w["state"])
            if not diff:
                charts.append({"chart_id": cid, "revision": cur["revision"], "changed": []})
                break
            try:
                r = workspace.update(c, cid, cur["revision"], diff, actor)
            except WorkspaceError as e:
                if e.body.get("error") == "conflict" and attempt < 2:
                    continue
                raise WorkspaceError(e.status, "apply_failed", chart_id=cid, reason=e.body, changed=done) from None
            charts.append({"chart_id": cid, "revision": r["revision"], "changed": sorted(diff)})
            done.append(cid)
            break
    windows = [{**{k: w[k] for k in ("chart_id", *GEOMETRY, "monitor") if k in w},
                "symbol": w["state"]["symbol"], "timeframe": w["state"]["timeframe"]} for w in lay["windows"]]

    def log():
        return _log(c, lay["revision"], actor, {"layout": name, "applied": True, "windows": windows}, time.time())
    seq = _tx(c, log)
    return {"name": name, "revision": lay["revision"], "charts": charts, "windows": windows, "seq": seq}
