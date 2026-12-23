"""D37 drawings store: create, change with expected revision, conflict, delete, validation, change log.

    python3 -I spikes/00b/tests/test_d37_drawings.py      (stdlib only; prints N/N passed)
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from clipper_spike import drawings, workspace  # noqa: E402
from clipper_spike.workspace import WorkspaceError  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))


def err(fn):
    try:
        fn()
    except WorkspaceError as e:
        return e.status, e.body["error"]
    return None


c = sqlite3.connect(":memory:", isolation_level=None)
workspace.init_db(c)
drawings.init_db(c)
P2 = [{"t": 1795000000, "p": 101.5}, {"t": 1795003600, "p": 103.25}]

d = drawings.create(c, "SYNA", "trend", P2, {"color": "#FF9800"}, "webview:a")
check("create gives id and revision 1", d["id"].startswith("d") and d["revision"] == 1 and d["kind"] == "trend")
check("style normalised", d["style"] == {"color": "#ff9800", "width": 2}, d["style"])
snap = drawings.snapshot(c, "SYNA")
check("snapshot lists it with a cursor", [x["id"] for x in snap["drawings"]] == [d["id"]] and snap["cursor"] == d["seq"])
check("other symbol is empty", drawings.snapshot(c, "SYNB")["drawings"] == [])

moved = [{"t": 1795000000, "p": 99.0}, {"t": 1795007200, "p": 104.0}]
u = drawings.change(c, d["id"], 1, moved, None, False, "webview:b")
check("change bumps revision", u["revision"] == 2 and u["points"][0]["p"] == 99.0 and u["updated_by"] == "webview:b")
check("stale revision is a conflict", err(lambda: drawings.change(c, d["id"], 1, P2, None, False, "x")) == (409, "conflict"))
check("style merge keeps color", drawings.change(c, d["id"], 2, None, {"width": 4}, False, "x")["style"]
      == {"color": "#ff9800", "width": 4})
check("get returns the live drawing", drawings.get(c, d["id"])["revision"] == 3)
check("get of an unknown id is 404", err(lambda: drawings.get(c, "d" + "0" * 12)) == (404, "unknown_drawing"))
check("get of a malformed id is 400", err(lambda: drawings.get(c, "x1")) == (400, "bad_drawing_id"))
x = drawings.change(c, d["id"], 3, None, None, True, "webview:a")
check("get after delete is 404", err(lambda: drawings.get(c, d["id"])) == (404, "unknown_drawing"))
check("delete", x["deleted"] and drawings.snapshot(c, "SYNA")["drawings"] == [])
check("deleted is gone", err(lambda: drawings.change(c, d["id"], 4, P2, None, False, "x")) == (404, "unknown_drawing"))

log = workspace.changes_after(c, 0, drawings.log_key("SYNA"))
check("change log has every op", [ch["changed"]["op"] for ch in log] == ["create", "update", "update", "delete"],
      [ch["changed"] for ch in log])
check("chart key does not see drawings", workspace.changes_after(c, 0, "main") == [])
check("both keys together", len(workspace.changes_after(c, 0, ["main", drawings.log_key("SYNA")])) == 4)

h = drawings.create(c, "SYNA", "hline", [{"t": 1795000000, "p": 100}], None, "cli")
check("hline takes one point", h["kind"] == "hline" and len(h["points"]) == 1)
bad = {
    "unknown kind": lambda: drawings.create(c, "SYNA", "pitchfork", P2, None, "x"),
    "unknown symbol": lambda: drawings.create(c, "NOPE", "trend", P2, None, "x"),
    "wrong point count": lambda: drawings.create(c, "SYNA", "hline", P2, None, "x"),
    "extra point key": lambda: drawings.create(c, "SYNA", "trend", [{"t": 1, "p": 1, "x": 0}, P2[1]], None, "x"),
    "nan price": lambda: drawings.create(c, "SYNA", "trend", [{"t": 1, "p": float("nan")}, P2[1]], None, "x"),
    "time out of range": lambda: drawings.create(c, "SYNA", "trend", [{"t": -5, "p": 1}, P2[1]], None, "x"),
    "bool time": lambda: drawings.create(c, "SYNA", "trend", [{"t": True, "p": 1}, P2[1]], None, "x"),
    "bad color": lambda: drawings.create(c, "SYNA", "trend", P2, {"color": "red"}, "x"),
    "bad width": lambda: drawings.create(c, "SYNA", "trend", P2, {"width": 40}, "x"),
    "unknown style key": lambda: drawings.create(c, "SYNA", "trend", P2, {"font": "x"}, "x"),
    "bad id": lambda: drawings.change(c, "../x", 1, P2, None, False, "x"),
    "nothing to change": lambda: drawings.change(c, h["id"], 1, None, None, False, "x"),
}
for name, fn in bad.items():
    r = err(fn)
    check(f"refused: {name}", r is not None and r[0] == 400, r)
check("refusals left no rows", len(drawings.snapshot(c, "SYNA")["drawings"]) == 1)
P3 = P2 + [{"t": P2[1]["t"] + 3600, "p": P2[1]["p"] + 1}]
nt = drawings.create(c, "SYNA", "note", P3[:1], {"text": "  earnings gap\nwatch  "}, "x")
check("note: text kept, trimmed, newline allowed", nt["style"]["text"] == "earnings gap\nwatch", nt["style"])
for bad in (None, {}, {"text": ""}, {"text": "   "}, {"text": "x" * 201}, {"text": "a\x07b"}, {"text": 5}):
    try:
        drawings.create(c, "SYNA", "note", P3[:1], bad, "x"); check(f"note refuses {bad!r:.30}", False)
    except Exception:
        check(f"note refuses {bad!r:.30}", True)
try:
    drawings.create(c, "SYNA", "trend", P2, {"text": "no"}, "x"); check("text only on a note", False)
except Exception:
    check("text only on a note", True)
nt2 = drawings.change(c, nt["id"], nt["revision"], None, {"text": "new words"}, False, "x")
check("note: re-worded, colour kept", nt2["style"]["text"] == "new words" and nt2["style"]["color"] == nt["style"]["color"], nt2)
try:
    drawings.change(c, nt["id"], nt2["revision"], None, {"text": ""}, False, "x"); check("note: can't be emptied", False)
except Exception:
    check("note: can't be emptied", True)
E0 = P2[0]["t"]
pos = drawings.create(c, "SYNA", "position", [{"t": E0, "p": 100}, {"t": E0 + 600, "p": 110}, {"t": E0 + 600, "p": 95}], None, "x")
check("position: long (target above, stop below)", pos["kind"] == "position" and len(pos["points"]) == 3)
drawings.create(c, "SYNA", "position", [{"t": E0, "p": 100}, {"t": E0 + 600, "p": 90}, {"t": E0 + 600, "p": 104}], None, "x")
check("position: short (target below, stop above)", True)
for name, pts_ in (("same side", [{"t": E0, "p": 100}, {"t": E0 + 600, "p": 110}, {"t": E0 + 600, "p": 105}]),
                   ("stop at entry", [{"t": E0, "p": 100}, {"t": E0 + 600, "p": 110}, {"t": E0 + 600, "p": 100}]),
                   ("ends before entry", [{"t": E0, "p": 100}, {"t": E0 - 60, "p": 110}, {"t": E0, "p": 95}])):
    try:
        drawings.create(c, "SYNA", "position", pts_, None, "x"); check(f"position refuses {name}", False)
    except Exception:
        check(f"position refuses {name}", True)
try:
    drawings.change(c, pos["id"], pos["revision"], [{"t": E0, "p": 100}, {"t": E0 + 600, "p": 110}, {"t": E0 + 600, "p": 120}], None, False, "x")
    check("position: a move onto one side is refused", False)
except Exception:
    check("position: a move onto one side is refused", True)
for kind, n in (("vline", 1), ("fib", 2), ("channel", 3)):
    d_ = drawings.create(c, "SYNA", kind, P3[:n], None, "x")
    check(f"{kind} takes {n} point(s)", d_["kind"] == kind and len(d_["points"]) == n)
    try:
        drawings.create(c, "SYNA", kind, P3[:n - 1] if n > 1 else P3[:2], None, "x"); check(f"{kind} refuses a wrong count", False)
    except Exception:
        check(f"{kind} refuses a wrong count", True)
x = drawings.create(c, "SYNA", "xline", P2, None, "x")
check("xline (extended both ways) takes two points", x["kind"] == "xline" and len(x["points"]) == 2)
try:
    drawings.create(c, "SYNA", "xline", P2[:1], None, "x"); check("xline refuses one point", False)
except Exception as e:
    check("xline refuses one point", "point" in str(getattr(e, "detail", e)).lower() or "bad" in str(e).lower())

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
