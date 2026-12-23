"""D37 prototype: chart drawings (trend line, ray, horizontal line, rectangle) as workspace state of record.

Drawings belong to a symbol, not a window: every window showing the symbol shows them, on any timeframe, because
points are (unix time, price) pairs, not bar indexes. Each drawing has its own revision; a change carries the
revision it expects and a stale one is a `conflict` (the same rule as charts). Every change appends to the
workspace change log (`ws_changes`) under the key `drawings:<symbol>`, so windows follow drawings with the same
durable cursor they use for their chart. Throwaway prototype (informs Epic 07); not the Epic 07 workspace.
"""
from __future__ import annotations

import json
import math
import re
import secrets
import time

from . import fixtures
from .workspace import WorkspaceError

KINDS = {"trend": 2, "ray": 2, "xline": 2, "hline": 1, "rect": 2, "vline": 1, "fib": 2, "channel": 3, "note": 1, "position": 3}
MAX_TEXT = 200                    # a note's text: printable, one line or a few, at most this many characters          # kind -> number of points
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
MAX_PER_SYMBOL = 500
T_MIN, T_MAX = 0, 4102444800                                 # 1970 .. 2100
DRAWING_ID = re.compile(r"d[0-9a-f]{12}")


def init_db(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS ws_drawings(
        id TEXT PRIMARY KEY, symbol TEXT NOT NULL, kind TEXT NOT NULL, points TEXT NOT NULL, style TEXT NOT NULL,
        revision INTEGER NOT NULL, updated REAL NOT NULL, updated_by TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0)""")
    c.execute("CREATE INDEX IF NOT EXISTS ws_drawings_symbol ON ws_drawings(symbol, deleted)")


def log_key(symbol: str) -> str:
    return f"drawings:{symbol}"


def check_symbol(symbol) -> str:
    if symbol not in fixtures.SYMBOLS:
        raise WorkspaceError(400, "unknown_symbol", known=sorted(fixtures.SYMBOLS))
    return symbol


def _points(kind: str, raw) -> list[dict]:
    if not isinstance(raw, list) or len(raw) != KINDS[kind]:
        raise WorkspaceError(400, "bad_points", needed=KINDS[kind])
    out = []
    for p in raw:
        if not isinstance(p, dict) or set(p) != {"t", "p"}:
            raise WorkspaceError(400, "bad_points", hint="each point is {t: unix seconds, p: price}")
        t, pr = p["t"], p["p"]
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not T_MIN <= t <= T_MAX:
            raise WorkspaceError(400, "bad_points", hint="t in unix seconds, 1970..2100")
        if isinstance(pr, bool) or not isinstance(pr, (int, float)) or not math.isfinite(pr) or abs(pr) > 1e12:
            raise WorkspaceError(400, "bad_points", hint="p a finite price")
        out.append({"t": round(float(t), 3), "p": float(pr)})
    if kind == "position":            # entry, target (its time is the box's end), stop: on opposite sides of the entry
        e, tg, sp = out
        if not (tg["p"] - e["p"]) * (sp["p"] - e["p"]) < 0 or tg["t"] <= e["t"]:
            raise WorkspaceError(400, "bad_points", hint="position: entry, target, stop; target and stop on opposite "
                                                         "sides of the entry, target time after the entry")
    return out


def _style(raw, kind: str | None = None) -> dict:
    raw = raw or {}
    keys = {"color", "width", "text"} if kind == "note" else {"color", "width"}
    if not isinstance(raw, dict) or not set(raw) <= keys:
        raise WorkspaceError(400, "bad_style", allowed=sorted(keys))
    color = raw.get("color", "#2962ff")
    width = raw.get("width", 2)
    if not isinstance(color, str) or not COLOR.fullmatch(color):
        raise WorkspaceError(400, "bad_style", hint="color #rrggbb")
    if isinstance(width, bool) or not isinstance(width, int) or not 1 <= width <= 6:
        raise WorkspaceError(400, "bad_style", hint="width 1..6")
    out = {"color": color.lower(), "width": width}
    if kind == "note":                    # text is data, drawn on the canvas as text (never as markup)
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT \
                or any(ord(ch) < 32 and ch != "\n" or ord(ch) == 127 for ch in text):
            raise WorkspaceError(400, "bad_style", hint=f"a note needs text: 1..{MAX_TEXT} printable characters")
        out["text"] = text.strip()
    return out


def _row(r) -> dict:
    return {"id": r[0], "symbol": r[1], "kind": r[2], "points": json.loads(r[3]), "style": json.loads(r[4]),
            "revision": r[5], "updated": r[6], "updated_by": r[7], "deleted": bool(r[8])}


def _log(c, symbol: str, revision: int, actor: str, fields: dict, at: float) -> int:
    return c.execute("INSERT INTO ws_changes(chart_id, revision, actor, fields, at) VALUES (?,?,?,?,?)",
                     (log_key(symbol), revision, actor, json.dumps(fields), at)).lastrowid


def _tx(c, fn):
    c.execute("BEGIN IMMEDIATE")
    try:
        out = fn()
        c.execute("COMMIT")
        return out
    except BaseException:
        c.execute("ROLLBACK")
        raise


def snapshot(c, symbol: str) -> dict:
    """Live drawings for the symbol and the change-log cursor, read in one transaction."""
    check_symbol(symbol)
    c.execute("BEGIN")
    try:
        rows = c.execute("SELECT * FROM ws_drawings WHERE symbol=? AND deleted=0 ORDER BY updated, id",
                         (symbol,)).fetchall()
        cur = c.execute("SELECT COALESCE(MAX(seq), 0) FROM ws_changes").fetchone()[0]
    finally:
        c.execute("COMMIT")
    return {"symbol": symbol, "drawings": [_row(r) for r in rows], "cursor": cur}


def create(c, symbol: str, kind, points, style, actor: str) -> dict:
    check_symbol(symbol)
    if kind not in KINDS:
        raise WorkspaceError(400, "unknown_kind", known=list(KINDS))
    pts, sty = _points(kind, points), _style(style, kind)

    def go():
        n = c.execute("SELECT COUNT(*) FROM ws_drawings WHERE symbol=? AND deleted=0", (symbol,)).fetchone()[0]
        if n >= MAX_PER_SYMBOL:
            raise WorkspaceError(409, "too_many_drawings", max=MAX_PER_SYMBOL)
        did, now = "d" + secrets.token_hex(6), time.time()
        c.execute("INSERT INTO ws_drawings VALUES (?,?,?,?,?,?,?,?,0)",
                  (did, symbol, kind, json.dumps(pts), json.dumps(sty), 1, now, actor))
        seq = _log(c, symbol, 1, actor, {"drawing": did, "op": "create"}, now)
        return {**_row(c.execute("SELECT * FROM ws_drawings WHERE id=?", (did,)).fetchone()), "seq": seq}
    return _tx(c, go)


def get(c, drawing_id: str) -> dict:
    """One live drawing (404 once deleted or never made)."""
    if not isinstance(drawing_id, str) or not DRAWING_ID.fullmatch(drawing_id):
        raise WorkspaceError(400, "bad_drawing_id")
    r = c.execute("SELECT * FROM ws_drawings WHERE id=?", (drawing_id,)).fetchone()
    if r is None or r[8]:
        raise WorkspaceError(404, "unknown_drawing")
    return _row(r)


def change(c, drawing_id: str, expected_revision, points, style, delete: bool, actor: str) -> dict:
    if not isinstance(drawing_id, str) or not DRAWING_ID.fullmatch(drawing_id):
        raise WorkspaceError(400, "bad_drawing_id")
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
        raise WorkspaceError(400, "expected_revision_required")
    if points is None and style is None and not delete:
        raise WorkspaceError(400, "nothing_to_change", fields=["points", "style", "delete"])

    def go():
        r = c.execute("SELECT * FROM ws_drawings WHERE id=?", (drawing_id,)).fetchone()
        if r is None or r[8]:
            raise WorkspaceError(404, "unknown_drawing")
        cur = _row(r)
        if cur["revision"] != expected_revision:
            raise WorkspaceError(409, "conflict", current=cur)
        new = dict(cur)
        if points is not None:
            new["points"] = _points(cur["kind"], points)
        if style is not None:
            new["style"] = (_style({**cur["style"], **style}, cur["kind"]) if isinstance(style, dict)
                            else _style(style, cur["kind"]))
        now = time.time()
        new.update(revision=cur["revision"] + 1, updated=now, updated_by=actor, deleted=bool(delete))
        c.execute("UPDATE ws_drawings SET points=?, style=?, revision=?, updated=?, updated_by=?, deleted=? WHERE id=?",
                  (json.dumps(new["points"]), json.dumps(new["style"]), new["revision"], now, actor,
                   int(new["deleted"]), drawing_id))
        seq = _log(c, cur["symbol"], new["revision"], actor,
                   {"drawing": drawing_id, "op": "delete" if delete else "update"}, now)
        return {**new, "seq": seq}
    return _tx(c, go)
