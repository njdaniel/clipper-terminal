"""Proof 0D prototype: chart workspace state of record, with revisions and a change log (overview §5, §8).

The service owns each chart's state (symbol, timeframe, chart type, indicators, indicator styles, compare symbols,
sync settings, session marks). Every change
bumps the chart's
revision and appends to `ws_changes`; the change-log sequence number is the durable cursor a window follows, so a
change committed between a window's snapshot and its subscription is never lost. A mutation carries the revision
it expects; a stale one is a `conflict`. Humans (chart page, CLI) and agents (MCP) go through the same code.
`presentation` says whether any window is following the chart right now ("delivered") or none is ("pending").
Throwaway prototype for 0C/0D; not the Epic 07 workspace.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
import zoneinfo

from . import fixtures, indicators

CHART_TYPES = ("candles", "hollow", "ha", "bars", "line", "area")
CHART_ID = re.compile(r"(main|chart-[0-9]{1,6}|b[0-9]{1,6})")
DEFAULT = {"symbol": "SYNA", "timeframe": "1m", "chart_type": "candles", "indicators": ["ema:20", "rsi:14"]}
STYLE_COLOR = re.compile(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?")
STYLE_WIDTHS = (1, 1.5, 2, 3, 4)
MAX_COMPARE = 3
# Draft issue D6: the zone a chart shows its times in. "UTC", "local" (each browser's own zone) or an IANA name the
# service's tz database knows. Display only: bars, drawings and sync messages stay in UTC.
TIMEZONE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{0,30}(/[A-Za-z0-9_+-]{1,30}){0,2}")
# Draft issue E1: how a chart follows other charts. `link` names a sync group (None: not linked); `crosshair` and
# `time` say what it shares with the charts it is synced with. Unlinked charts sync the crosshair with charts on the
# same symbol and the time range with every other unlinked chart that has time on; linked charts sync only within
# their group, on any symbol (see chart.js). A change may give some keys; the others are kept.
DEFAULT_SYNC = {"link": None, "crosshair": True, "time": False}
SYNC_LINK = re.compile(r"[A-Za-z0-9_-]{1,16}")
# Draft issue D5: session marks on intraday charts. `breaks`: a dashed line at each session's open; `shading`: the
# extended hours (pre-market, after hours) hatched and labelled. Display only; a change may give either key.
DEFAULT_SESSIONS = {"breaks": True, "shading": True}
FOLLOWING_TTL = 40.0          # a window that polled within this many seconds is following the chart

_followers: dict[str, float] = {}     # chart_id -> last poll (in-memory presentation hint, reset on restart)
_lock = threading.Lock()


class WorkspaceError(Exception):
    def __init__(self, status: int, error: str, **detail):
        super().__init__(error)
        self.status, self.body = status, {"error": error, **detail}


# Named columns: migrations add columns in the order a database met them, so never rely on SELECT * order.
CHART_COLS = "chart_id, symbol, timeframe, chart_type, indicators, revision, updated, updated_by, styles, compare, timezone, sync, sessions"


def init_db(c: sqlite3.Connection) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS ws_charts(
        chart_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL, chart_type TEXT NOT NULL,
        indicators TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL, updated_by TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS ws_changes(
        seq INTEGER PRIMARY KEY AUTOINCREMENT, chart_id TEXT NOT NULL, revision INTEGER NOT NULL,
        actor TEXT NOT NULL, fields TEXT NOT NULL, at REAL NOT NULL)""")
    # Indicator styles (draft issue B4), added after the first databases were made: add the column if missing.
    cols = [r[1] for r in c.execute("PRAGMA table_info(ws_charts)")]
    if "styles" not in cols:
        c.execute("ALTER TABLE ws_charts ADD COLUMN styles TEXT NOT NULL DEFAULT '{}'")
    if "compare" not in cols:                          # draft issue D4: symbols overlaid on the chart
        c.execute("ALTER TABLE ws_charts ADD COLUMN compare TEXT NOT NULL DEFAULT '[]'")
    if "timezone" not in cols:                         # draft issue D6: the zone times are shown in
        c.execute("ALTER TABLE ws_charts ADD COLUMN timezone TEXT NOT NULL DEFAULT 'UTC'")
    if "sync" not in cols:                             # draft issue E1: crosshair and time sync per chart
        c.execute("ALTER TABLE ws_charts ADD COLUMN sync TEXT NOT NULL DEFAULT '{}'")
    if "sessions" not in cols:                         # draft issue D5: session breaks and extended-hours shading
        c.execute("ALTER TABLE ws_charts ADD COLUMN sessions TEXT NOT NULL DEFAULT '{}'")


def check_id(chart_id: str) -> str:
    if not isinstance(chart_id, str) or not CHART_ID.fullmatch(chart_id):
        raise WorkspaceError(400, "bad_chart_id", hint="main, chart-N or bN")
    return chart_id


def _row(r) -> dict:
    return {"chart_id": r[0], "symbol": r[1], "timeframe": r[2], "chart_type": r[3], "indicators": json.loads(r[4]),
            "revision": r[5], "updated": r[6], "updated_by": r[7], "styles": json.loads(r[8]) if len(r) > 8 else {},
            "compare": json.loads(r[9]) if len(r) > 9 else [], "timezone": r[10] if len(r) > 10 else "UTC",
            "sync": {**DEFAULT_SYNC, **(json.loads(r[11]) if len(r) > 11 else {})},
            "sessions": {**DEFAULT_SESSIONS, **(json.loads(r[12]) if len(r) > 12 else {})}}


def presentation(chart_id: str) -> str:
    with _lock:
        t = _followers.get(chart_id)
    return "delivered" if t is not None and time.time() - t < FOLLOWING_TTL else "pending"


def _with_presentation(state: dict) -> dict:
    return {**state, "presentation": presentation(state["chart_id"])}


def validate(fields: dict) -> dict:
    out = {}
    if "symbol" in fields:
        if fields["symbol"] not in fixtures.SYMBOLS:
            raise WorkspaceError(400, "unknown_symbol", known=sorted(fixtures.SYMBOLS))
        out["symbol"] = fields["symbol"]
    if "timeframe" in fields:
        if fields["timeframe"] not in fixtures.TIMEFRAMES:
            raise WorkspaceError(400, "unknown_timeframe", known=list(fixtures.TIMEFRAMES))
        out["timeframe"] = fields["timeframe"]
    if "chart_type" in fields:
        if fields["chart_type"] not in CHART_TYPES:
            raise WorkspaceError(400, "unknown_chart_type", known=list(CHART_TYPES))
        out["chart_type"] = fields["chart_type"]
    if "indicators" in fields:
        raw = fields["indicators"]
        text = ",".join(raw) if isinstance(raw, list) else str(raw)
        try:
            specs = indicators.parse_specs(text)
        except indicators.SpecError as e:
            raise WorkspaceError(400, "bad_indicators", detail=str(e)) from None
        ids = [":".join([k, *map(str, p)]) for k, p in specs]
        out["indicators"] = list(dict.fromkeys(ids))          # canonical ids, order kept, no duplicates
    if "styles" in fields:
        out["styles"] = validate_styles(fields["styles"])
    if "compare" in fields:
        cmp_ = fields["compare"]
        if not isinstance(cmp_, list) or len(cmp_) > MAX_COMPARE or not all(isinstance(x, str) for x in cmp_):
            raise WorkspaceError(400, "bad_compare", detail=f"a list of at most {MAX_COMPARE} symbols")
        unknown = [x for x in cmp_ if x not in fixtures.SYMBOLS]
        if unknown:
            raise WorkspaceError(400, "unknown_symbol", symbols=unknown, known=sorted(fixtures.SYMBOLS))
        out["compare"] = list(dict.fromkeys(cmp_))
    if "timezone" in fields:
        out["timezone"] = validate_timezone(fields["timezone"])
    if "sync" in fields:
        out["sync"] = validate_sync(fields["sync"])
    if "sessions" in fields:
        out["sessions"] = validate_sessions(fields["sessions"])
    if not out:
        raise WorkspaceError(400, "nothing_to_change",
                             fields=["symbol", "timeframe", "chart_type", "indicators", "styles", "compare", "timezone", "sync",
                                     "sessions"])
    return out


def validate_sync(raw) -> dict:
    """{"link": group name or null ("" also unlinks), "crosshair": bool, "time": bool}, any subset (merged into the
    chart's current settings)."""
    if not isinstance(raw, dict) or not raw or not set(raw) <= set(DEFAULT_SYNC):
        raise WorkspaceError(400, "bad_sync", detail="an object with any of link, crosshair, time")
    out = {}
    if "link" in raw:
        link = raw["link"]
        if link is not None and not (isinstance(link, str) and (link == "" or SYNC_LINK.fullmatch(link))):
            raise WorkspaceError(400, "bad_sync", detail="link is null or 1 to 16 of A-Z, a-z, 0-9, _ and -")
        out["link"] = link or None
    for k in ("crosshair", "time"):
        if k in raw:
            if not isinstance(raw[k], bool):
                raise WorkspaceError(400, "bad_sync", detail=f"{k} is true or false")
            out[k] = raw[k]
    return out


def validate_sessions(raw) -> dict:
    """{"breaks": bool, "shading": bool}, either or both (merged into the chart's current settings)."""
    if not isinstance(raw, dict) or not raw or not set(raw) <= set(DEFAULT_SESSIONS):
        raise WorkspaceError(400, "bad_sessions", detail="an object with breaks and/or shading, each true or false")
    for k, v in raw.items():
        if not isinstance(v, bool):
            raise WorkspaceError(400, "bad_sessions", detail=f"{k} is true or false")
    return dict(raw)


def validate_timezone(tz) -> str:
    """ "UTC", "local" or an IANA zone name (e.g. America/New_York), canonical spelling for UTC/local."""
    if not isinstance(tz, str):
        raise WorkspaceError(400, "bad_timezone", detail="a string: UTC, local or an IANA zone name")
    if tz.upper() in ("UTC", "Z", "ETC/UTC"):
        return "UTC"
    if tz.lower() == "local":
        return "local"
    if not TIMEZONE_NAME.fullmatch(tz) or ".." in tz:
        raise WorkspaceError(400, "bad_timezone", detail=f"not a zone name: {tz[:40]!r}")
    try:
        zoneinfo.ZoneInfo(tz)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        raise WorkspaceError(400, "unknown_timezone", detail=f"{tz} is not in the tz database",
                             examples=["UTC", "local", "America/New_York", "Europe/London", "Asia/Tokyo"]) from None
    return tz


def validate_styles(raw) -> dict:
    """{indicator id: {"colors": ["#rrggbb[aa]", ...] (one per line), "width": 1|1.5|2|3|4, "hidden": bool,
    "height": fraction of the chart for its own pane, 0.05..0.6 (draft D1: a dragged pane size, kept)}}.
    Keys are canonicalised like indicator ids (e.g. "rmi" -> "rmi:14:5"); the whole map replaces the old one."""
    if not isinstance(raw, dict) or len(raw) > indicators.MAX_SPECS * 4:
        raise WorkspaceError(400, "bad_styles", detail="an object of indicator id -> style")
    out = {}
    for key, st in raw.items():
        try:
            (kind, params), = indicators.parse_specs(str(key))
        except (indicators.SpecError, ValueError):
            raise WorkspaceError(400, "bad_styles", detail=f"not an indicator id: {key!r}") from None
        if not isinstance(st, dict) or not set(st) <= {"colors", "width", "hidden", "height"}:
            raise WorkspaceError(400, "bad_styles", detail=f"{key}: keys are colors, width, hidden, height")
        lines = indicators.KINDS[kind][2]
        style = {}
        if "colors" in st:
            cs = st["colors"]
            if not isinstance(cs, list) or not 1 <= len(cs) <= len(lines) \
                    or not all(isinstance(x, str) and STYLE_COLOR.fullmatch(x) for x in cs):
                raise WorkspaceError(400, "bad_styles", detail=f"{key}: colors is 1 to {len(lines)} of #rrggbb[aa]")
            style["colors"] = [x.lower() for x in cs]
        if "width" in st:
            if isinstance(st["width"], bool) or st["width"] not in STYLE_WIDTHS:
                raise WorkspaceError(400, "bad_styles", detail=f"{key}: width is one of {list(STYLE_WIDTHS)}")
            style["width"] = st["width"]
        if "hidden" in st:
            if not isinstance(st["hidden"], bool):
                raise WorkspaceError(400, "bad_styles", detail=f"{key}: hidden is true or false")
            style["hidden"] = st["hidden"]
        if "height" in st:
            h = st["height"]
            if isinstance(h, bool) or not isinstance(h, (int, float)) or not math.isfinite(h) or not 0.05 <= h <= 0.6:
                raise WorkspaceError(400, "bad_styles", detail=f"{key}: height is a fraction of the chart, 0.05 to 0.6")
            style["height"] = round(float(h), 4)
        out[":".join([kind, *map(str, params)])] = style
    return out


def get(c: sqlite3.Connection, chart_id: str, create: bool = True) -> dict:
    check_id(chart_id)
    r = c.execute(f"SELECT {CHART_COLS} FROM ws_charts WHERE chart_id=?", (chart_id,)).fetchone()
    if r is None:
        if not create:
            raise WorkspaceError(404, "unknown_chart")
        now = time.time()
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute(f"INSERT OR IGNORE INTO ws_charts({CHART_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (chart_id, DEFAULT["symbol"], DEFAULT["timeframe"], DEFAULT["chart_type"],
                       json.dumps(DEFAULT["indicators"]), 1, now, "service", "{}", "[]", "UTC", "{}", "{}"))
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        r = c.execute(f"SELECT {CHART_COLS} FROM ws_charts WHERE chart_id=?", (chart_id,)).fetchone()
    return _with_presentation(_row(r))


def list_charts(c: sqlite3.Connection) -> list[dict]:
    return [_with_presentation(_row(r)) for r in c.execute(f"SELECT {CHART_COLS} FROM ws_charts ORDER BY chart_id")]


def update(c: sqlite3.Connection, chart_id: str, expected_revision: int, fields: dict, actor: str) -> dict:
    get(c, chart_id)                                   # creates "main" (or a new window's chart) on first use
    changes = validate(fields)
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
        raise WorkspaceError(400, "expected_revision_required")
    c.execute("BEGIN IMMEDIATE")
    try:
        cur = _row(c.execute(f"SELECT {CHART_COLS} FROM ws_charts WHERE chart_id=?", (chart_id,)).fetchone())
        if cur["revision"] != expected_revision:
            c.execute("ROLLBACK")
            raise WorkspaceError(409, "conflict", current=_with_presentation(cur))
        new = {**cur, **changes, "revision": cur["revision"] + 1, "updated": time.time(), "updated_by": actor}
        if "sync" in changes:                          # E1: the keys given are changed, the rest kept
            new["sync"] = {**cur["sync"], **changes["sync"]}
        if "sessions" in changes:                      # D5: likewise
            new["sessions"] = {**cur["sessions"], **changes["sessions"]}
        c.execute("UPDATE ws_charts SET symbol=?, timeframe=?, chart_type=?, indicators=?, revision=?, updated=?, "
                  "updated_by=?, styles=?, compare=?, timezone=?, sync=?, sessions=? WHERE chart_id=?",
                  (new["symbol"], new["timeframe"], new["chart_type"], json.dumps(new["indicators"]),
                   new["revision"], new["updated"], actor, json.dumps(new["styles"]), json.dumps(new["compare"]),
                   new["timezone"], json.dumps(new["sync"]), json.dumps(new["sessions"]), chart_id))
        seq = c.execute("INSERT INTO ws_changes(chart_id, revision, actor, fields, at) VALUES (?,?,?,?,?)",
                        (chart_id, new["revision"], actor, json.dumps(changes), new["updated"])).lastrowid
        c.execute("COMMIT")
    except WorkspaceError:
        raise
    except BaseException:
        c.execute("ROLLBACK")
        raise
    return {**_with_presentation(new), "seq": seq, "changed": changes}


def cursor(c: sqlite3.Connection) -> int:
    return c.execute("SELECT COALESCE(MAX(seq), 0) FROM ws_changes").fetchone()[0]


def changes_after(c: sqlite3.Connection, after: int, chart_id: str | list[str] | None) -> list[dict]:
    """Changes after the cursor, for one log key or several (a chart and its symbol's drawings, D37)."""
    q = "SELECT seq, chart_id, revision, actor, fields, at FROM ws_changes WHERE seq > ?"
    args: list = [after]
    keys = [chart_id] if isinstance(chart_id, str) else list(chart_id or [])
    if keys:
        q += f" AND chart_id IN ({','.join('?' * len(keys))})"
        args.extend(keys)
    rows = c.execute(q + " ORDER BY seq LIMIT 200", args).fetchall()
    return [{"seq": s, "chart_id": ch, "revision": rv, "actor": a, "changed": json.loads(f), "at": t}
            for s, ch, rv, a, f, t in rows]


def mark_following(chart_id: str) -> None:
    with _lock:
        _followers[chart_id] = time.time()


def snapshot(c: sqlite3.Connection, chart_id: str) -> dict:
    """The chart's state and the change-log cursor, read in one transaction: following changes from `cursor`
    loses nothing committed after this snapshot (durable cursor, 0D)."""
    get(c, chart_id)
    c.execute("BEGIN")
    try:
        state = _row(c.execute(f"SELECT {CHART_COLS} FROM ws_charts WHERE chart_id=?", (chart_id,)).fetchone())
        cur = cursor(c)
    finally:
        c.execute("COMMIT")
    return {"state": _with_presentation(state), "cursor": cur}
