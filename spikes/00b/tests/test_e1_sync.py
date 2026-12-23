"""Draft issue E1: crosshair and time sync settings per chart in the workspace state (validation, merge, revisions,
migration, change log), and the CLI and MCP paths that set them. Run: python -I tests/test_e1_sync.py"""
import contextlib, io, json, os, sqlite3, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import workspace as ws
from clipper_spike.workspace import WorkspaceError

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
def refused(fn, code="bad_sync"):
    try:
        fn()
    except WorkspaceError as e:
        return e.body.get("error") == code
    return False

c = sqlite3.connect(":memory:", isolation_level=None)
ws.init_db(c)
g = ws.get(c, "main")
check("new chart: unlinked, crosshair on, time off", g["sync"] == {"link": None, "crosshair": True, "time": False}, g["sync"])
r = ws.update(c, "main", g["revision"], {"sync": {"time": True}}, "test")
check("one key changes, the others are kept", r["sync"] == {"link": None, "crosshair": True, "time": True}, r["sync"])
check("the change log holds only the keys given", r["changed"] == {"sync": {"time": True}}, r["changed"])
r = ws.update(c, "main", r["revision"], {"sync": {"link": "A", "crosshair": False}}, "test")
check("link and crosshair set, time kept", ws.get(c, "main")["sync"] == {"link": "A", "crosshair": False, "time": True})
check("revision bumped per change", ws.get(c, "main")["revision"] == g["revision"] + 2)
r = ws.update(c, "main", r["revision"], {"sync": {"link": ""}}, "test")
check("empty link unlinks", r["sync"]["link"] is None, r["sync"])
r = ws.update(c, "main", r["revision"], {"sync": {"link": "desk-2_b"}}, "test")
r = ws.update(c, "main", r["revision"], {"sync": {"link": None}}, "test")
check("null link unlinks", r["sync"]["link"] is None, r["sync"])
r = ws.update(c, "main", r["revision"], {"symbol": "SYNB"}, "test")
check("other changes keep the sync settings", r["sync"] == {"link": None, "crosshair": False, "time": True}, r["sync"])
check("stale revision is a conflict",
      refused(lambda: ws.update(c, "main", r["revision"] - 1, {"sync": {"time": False}}, "test"), "conflict"))
rev = ws.get(c, "main")["revision"]
for name, bad in [("not an object", ["A"]), ("empty object", {}), ("unknown key", {"group": "A"}),
                  ("time not bool", {"time": 1}), ("crosshair not bool", {"crosshair": "on"}),
                  ("link too long", {"link": "a" * 17}), ("link with a space", {"link": "a b"}),
                  ("link not a string", {"link": 3}), ("link markup", {"link": "<b>"})]:
    check(f"refused: {name}", refused(lambda: ws.update(c, "main", rev, {"sync": bad}, "test")))
check("refusals changed nothing", ws.get(c, "main")["revision"] == rev)
check("two charts keep their own settings", ws.get(c, "chart-2")["sync"] == ws.DEFAULT_SYNC)

# A database made before sync existed (with styles and compare) gains the column; its charts read the defaults.
old = sqlite3.connect(":memory:", isolation_level=None)
old.execute("""CREATE TABLE ws_charts(chart_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
    chart_type TEXT NOT NULL, indicators TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL,
    updated_by TEXT NOT NULL, styles TEXT NOT NULL DEFAULT '{}', compare TEXT NOT NULL DEFAULT '[]')""")
old.execute("INSERT INTO ws_charts VALUES ('main','SYNA','1m','candles','[]',4,0,'service','{}','[\"SYNB\"]')")
ws.init_db(old)
g = ws.get(old, "main")
check("old database migrated: chart kept, sync defaults", g["revision"] == 4 and g["compare"] == ["SYNB"]
      and g["sync"] == ws.DEFAULT_SYNC, g)
ws.update(old, "main", 4, {"sync": {"link": "B"}}, "test")
ws.init_db(old)
check("migrated database stores sync; init_db idempotent", ws.get(old, "main")["sync"]["link"] == "B")

# The service's change model passes sync through untouched (nested nulls kept: {"link": null} unlinks).
from clipper_spike.service import ChartChange
f = ChartChange(expected_revision=1, sync={"link": None}).fields()
check("ChartChange keeps sync with a null link", f == {"sync": {"link": None}}, f)

# CLI: --link/--sync-crosshair/--sync-time build one partial sync change (nothing else in it).
from clipper_spike import cli
sent = []
def fake_request(method, path, body=None, **_):
    if method == "GET":
        return 200, {"revision": 7}
    sent.append((path, body)); return 200, {"ok": True}
orig, argv = cli.native_request, sys.argv
with contextlib.redirect_stdout(io.StringIO()):
    try:
        cli.native_request = fake_request
        sys.argv = ["clipper", "chart", "set", "chart-3", "--link", "A", "--sync-time", "on", "--sync-crosshair", "off"]
        rc = cli.main()
    except SystemExit as e:
        rc = e.code
    finally:
        cli.native_request, sys.argv = orig, argv
check("CLI sends one partial sync change", sent == [("/v1/workspace/charts/chart-3",
      {"expected_revision": 7, "sync": {"link": "A", "crosshair": False, "time": True}})], (rc, sent))

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
