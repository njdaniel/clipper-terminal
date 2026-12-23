"""Draft issue E3: several charts in one window. The grid (arrangement and cells) in the workspace state of the
window's own chart: validation, merge, new cells made from the host, refusals that change nothing, no grids in
grids, migration, the change log, saved layouts (cells saved and restored), and the CLI and MCP paths.
Run: python -I tests/test_e3_grid.py"""
import contextlib, io, json, os, re, sqlite3, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import workspace as ws, layouts as ly
from clipper_spike.workspace import WorkspaceError

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
def refused(fn, code="bad_grid"):
    try:
        fn()
    except WorkspaceError as e:
        return e.body.get("error") == code
    return False
def setc(cid, **f):
    return ws.update(c, cid, ws.get(c, cid)["revision"], f, "test")
def ids():
    return [r[0] for r in c.execute("SELECT chart_id FROM ws_charts ORDER BY chart_id")]

c = sqlite3.connect(":memory:", isolation_level=None)
ws.init_db(c)
ly.init_db(c)
g = ws.get(c, "main")
check("new chart: a single chart, no cells", g["grid"] == {"arrangement": "single", "cells": []}, g["grid"])
setc("main", symbol="SYNB", timeframe="5m", indicators=["ema:20"], timezone="America/New_York",
     sync={"link": "A", "time": True}, styles={"ema:20": {"width": 2}}, compare=["SYNC"])
rev0 = ws.get(c, "main")["revision"]
r = setc("main", grid={"arrangement": "2x2"})
check("2x2 with no cells: three new cells made", r["grid"] == {"arrangement": "2x2",
      "cells": ["chart-800000", "chart-800001", "chart-800002"]}, r["grid"])
check("the change log holds the whole grid it led to", r["changed"] == {"grid": r["grid"]}, r["changed"])
check("one revision on the host", r["revision"] == rev0 + 1, r["revision"])
cell = ws.get(c, "chart-800001")
check("a new cell is a copy of the host (symbol, timeframe, indicators, styles, zone, sync), revision 1",
      (cell["symbol"], cell["timeframe"], cell["indicators"], cell["styles"], cell["timezone"], cell["sync"],
       cell["revision"]) == ("SYNB", "5m", ["ema:20"], {"ema:20": {"width": 2}}, "America/New_York",
                             {"link": "A", "crosshair": True, "time": True}, 1), cell)
check("a new cell has no compare list and no grid", cell["compare"] == [] and cell["grid"] == ws.DEFAULT_GRID, cell)
r = setc("main", grid={"arrangement": "1x2"})
check("fewer cells shown: the cells are kept", r["grid"]["cells"] == ["chart-800000", "chart-800001", "chart-800002"]
      and r["changed"]["grid"]["arrangement"] == "1x2", r["grid"])
r = setc("main", grid={"arrangement": "2x2"})
check("back to 2x2: the same charts, nothing new", r["grid"]["cells"] == ["chart-800000", "chart-800001", "chart-800002"]
      and len([i for i in ids() if i.startswith("chart-8")]) == 3, ids())
r = setc("main", symbol="SYNA")
check("other changes keep the grid", r["grid"]["arrangement"] == "2x2" and r["changed"] == {"symbol": "SYNA"}, r)
check("a cell is an ordinary chart: its own changes", setc("chart-800000", symbol="SYND")["symbol"] == "SYND"
      and ws.get(c, "main")["symbol"] == "SYNA")
r = setc("main", grid={"arrangement": "1+2", "cells": ["chart-1011", "b7"]})
check("named cells: kept in order; ones no window opened yet are made", r["grid"] == {"arrangement": "1+2",
      "cells": ["chart-1011", "b7"]} and ws.get(c, "chart-1011", create=False)["symbol"] == "SYNA"
      and ws.get(c, "b7", create=False)["revision"] == 1, r["grid"])
r = setc("main", grid={"arrangement": "2x2"})
check("more cells needed than named: the next free new id", r["grid"]["cells"] == ["chart-1011", "b7", "chart-800003"],
      r["grid"])
r = setc("chart-5", grid={"arrangement": "1x2"})
check("another window's grid gets its own new cell", r["grid"]["cells"] == ["chart-800004"], r["grid"])
r = setc("main", grid={"arrangement": "single"})
check("single: one chart, cells kept for later", r["grid"] == {"arrangement": "single",
      "cells": ["chart-1011", "b7", "chart-800003"]}, r["grid"])

rev, n = ws.get(c, "main")["revision"], len(ids())
for name, bad in [("not an object", ["2x2"]), ("empty object", {}), ("unknown key", {"rows": 2}),
                  ("unknown arrangement", {"arrangement": "3x3"}), ("arrangement not a string", {"arrangement": 4}),
                  ("cells not a list", {"cells": "chart-1"}), ("four cells", {"cells": ["b1", "b2", "b3", "b4"]}),
                  ("a cell twice", {"cells": ["b1", "b1"]}), ("main as a cell", {"cells": ["main"]}),
                  ("bad cell id", {"cells": ["window-1"]}), ("cell id not a string", {"cells": [3]}),
                  ("markup", {"cells": ["<b>"]})]:
    check(f"refused: {name}", refused(lambda: ws.update(c, "main", rev, {"grid": bad}, "test")))
check("refused: the host as its own cell", refused(lambda: ws.update(c, "chart-5", ws.get(c, "chart-5")["revision"],
      {"grid": {"cells": ["chart-5"]}}, "test")))
check("refused: a cell that shows a grid itself (no grids in grids)",
      refused(lambda: ws.update(c, "main", rev, {"grid": {"arrangement": "1x2", "cells": ["chart-5"]}}, "test")))
check("refused: a shown cell of another grid gets a grid", refused(lambda: ws.update(
      c, "chart-800004", 1, {"grid": {"arrangement": "1x2"}}, "test")))
check("refusals changed nothing and made no charts", ws.get(c, "main")["revision"] == rev and len(ids()) == n
      and not c.in_transaction, (len(ids()), n))
r = setc("chart-800004", grid={"arrangement": "single"})
check("a cell may be set to single (nothing to nest)", r["grid"]["arrangement"] == "single")
r = setc("main", grid={"arrangement": "2x2", "cells": []})
check("cells [] with 2x2: three new cells", len(r["grid"]["cells"]) == 3
      and all(re.fullmatch(r"chart-8\d{5}", x) for x in r["grid"]["cells"]), r["grid"])
check("stale revision is a conflict, nothing made",
      refused(lambda: ws.update(c, "main", r["revision"] - 1, {"grid": {"arrangement": "1x3", "cells": []}}, "test"),
              "conflict") and len(ids()) == n + 3, (len(ids()), n))
ch = ws.changes_after(c, 0, "main")
check("change log under the host's key", ch[-1]["changed"] == {"grid": r["grid"]}, ch[-1])

# A database made before grids existed (with sync and sessions) gains the column; its charts read the default.
old = sqlite3.connect(":memory:", isolation_level=None)
old.execute("""CREATE TABLE ws_charts(chart_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
    chart_type TEXT NOT NULL, indicators TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL,
    updated_by TEXT NOT NULL, styles TEXT NOT NULL DEFAULT '{}', compare TEXT NOT NULL DEFAULT '[]',
    timezone TEXT NOT NULL DEFAULT 'UTC', sync TEXT NOT NULL DEFAULT '{}', sessions TEXT NOT NULL DEFAULT '{}')""")
old.execute("INSERT INTO ws_charts VALUES ('main','SYNA','1m','candles','[]',4,0,'service','{}','[]','UTC',"
            "'{\"link\": \"B\"}','{}')")
ws.init_db(old)
g = ws.get(old, "main")
check("old database migrated: chart kept, grid default", g["revision"] == 4 and g["sync"]["link"] == "B"
      and g["grid"] == ws.DEFAULT_GRID, g)
ws.update(old, "main", 4, {"grid": {"arrangement": "1x2"}}, "test")
ws.init_db(old)
check("migrated database stores the grid; init_db idempotent", ws.get(old, "main")["grid"]["cells"] == ["chart-800000"])

# Saved layouts (E2): a grid window saves its shown cells' states; applying restores cells and grid.
cells = ws.get(c, "main")["grid"]["cells"]
setc(cells[0], symbol="SYND", timeframe="1h")
setc(cells[2], indicators=["rsi:14"], sync={"link": "A"})
setc("chart-5", grid={"arrangement": "single"})
L = ly.save(c, "Grid", ["main", "chart-5"], None, "test")
w0 = L["windows"][0]
check("layout: the window's grid and each shown cell's state", w0["state"]["grid"]["arrangement"] == "2x2"
      and [x["chart_id"] for x in w0["cells"]] == cells and w0["cells"][0]["state"]["symbol"] == "SYND"
      and "grid" not in w0["cells"][0]["state"], w0)
check("layout: a single-chart window has no cells", "cells" not in L["windows"][1], L["windows"][1])
setc(cells[0], symbol="SYNA", timeframe="1m")
setc(cells[2], indicators=[])
setc("main", grid={"arrangement": "1x2"})
A = ly.apply(c, "Grid", "agent")
check("apply: cells first, then the window's chart", [x["chart_id"] for x in A["charts"]] == [*cells, "main", "chart-5"]
      and A["charts"][-2]["changed"] == ["grid"], A["charts"])
check("apply restores the cells and the grid", ws.get(c, cells[0])["timeframe"] == "1h"
      and ws.get(c, cells[2])["indicators"] == ["rsi:14"] and ws.get(c, cells[2])["sync"]["link"] == "A"
      and ws.get(c, "main")["grid"]["arrangement"] == "2x2", [ws.get(c, x) for x in cells])
check("apply again changes nothing", all(x["changed"] == [] for x in ly.apply(c, "Grid", "agent")["charts"]))
# a layout saved before grids existed (no grid key, no cells) leaves the window's grid alone
lay = ly.get(c, "Grid")
pre = [{k: v for k, v in w.items() if k != "cells"} for w in lay["windows"]]
for w in pre:
    w["state"] = {k: v for k, v in w["state"].items() if k != "grid"}
c.execute("UPDATE ws_layouts SET windows=? WHERE name='Grid'", (json.dumps(pre),))
setc("main", symbol="SYNC")
A = ly.apply(c, "Grid", "agent")
check("an older layout (no grid key) applies and keeps the grid", ws.get(c, "main")["symbol"] == "SYNA"
      and ws.get(c, "main")["grid"]["arrangement"] == "2x2" and A["charts"][0]["changed"] == ["symbol"], A["charts"])

# The service's change model passes the grid through.
from clipper_spike.service import ChartChange
f = ChartChange(expected_revision=1, grid={"arrangement": "2x2"}).fields()
check("ChartChange keeps the grid", f == {"grid": {"arrangement": "2x2"}}, f)

# CLI: --grid/--cells build one partial grid change.
from clipper_spike import cli
def run_cli(*args):
    sent = []
    def fake_request(method, path, body=None, **_):
        if method == "GET":
            return 200, {"revision": 7}
        sent.append((path, body)); return 200, {"ok": True}
    orig, argv = cli.native_request, sys.argv
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            cli.native_request = fake_request
            sys.argv = ["clipper", "chart", "set", *args]
            cli.main()
        except SystemExit:
            pass
        finally:
            cli.native_request, sys.argv = orig, argv
    return sent
check("CLI --grid sends the arrangement only", run_cli("main", "--grid", "2x2") ==
      [("/v1/workspace/charts/main", {"expected_revision": 7, "grid": {"arrangement": "2x2"}})])
check("CLI --grid --cells sends both", run_cli("chart-3", "--grid", "1+2", "--cells", "chart-1011,b2") ==
      [("/v1/workspace/charts/chart-3", {"expected_revision": 7, "grid": {"arrangement": "1+2",
                                                                          "cells": ["chart-1011", "b2"]}})])
check("CLI --cells '' clears the cells", run_cli("main", "--cells", "") ==
      [("/v1/workspace/charts/main", {"expected_revision": 7, "grid": {"cells": []}})])
check("CLI refuses an unknown arrangement", run_cli("main", "--grid", "3x3") == [])

# MCP: set_chart_grid is a server tool and sends one partial grid change through the chart route.
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "clipper_spike", "mcp_stub.py")).read()
m = re.search(r"@server\.tool\(\)\n    def set_chart_grid\(.*?\n\n", src, re.S)
check("MCP set_chart_grid is a server tool and sends grid=", m is not None and "grid=grid" in m.group(0)
      and '("arrangement", arrangement), ("cells", cells)' in m.group(0))

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
