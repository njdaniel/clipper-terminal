"""Draft issue E2: saved layouts. Run: python -I tests/test_e2_layouts.py"""
import os, sqlite3, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import layouts as ly, workspace as ws
from clipper_spike.workspace import WorkspaceError

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
def refused(fn, code, status=None):
    try:
        fn()
    except WorkspaceError as e:
        return e.body.get("error") == code and (status is None or e.status == status)
    return False
def setc(cid, **f):
    return ws.update(c, cid, ws.get(c, cid)["revision"], f, "test")
names = lambda: [x["name"] for x in ly.list_all(c)["layouts"]]

c = sqlite3.connect(":memory:", isolation_level=None)
ws.init_db(c); ly.init_db(c)
check("empty list", ly.list_all(c) == {"layouts": []})
setc("main", symbol="SYNA", timeframe="1h", chart_type="ha", indicators=["ema:50", "rsi:14"],
     styles={"ema:50": {"width": 3}}, compare=["SYNB"], timezone="America/New_York",
     sync={"link": "A", "time": True}, sessions={"shading": False})
setc("chart-940", symbol="SYNB", timeframe="15m", indicators=["macd:12:26:9"])
setc("chart-941", symbol="SYND", timeframe="5m", chart_type="line", indicators=[])
wins = [{"chart_id": "main", "x": 0, "y": 0, "w": 1280, "h": 800, "monitor": "VIRT-1"},
        {"chart_id": "chart-940", "x": 1290, "y": 0, "w": 900, "h": 600}, "chart-941"]
L = ly.save(c, "Morning", wins, None, "test")
m = L["windows"][0]["state"]
check("save snapshots every chart's whole state from the workspace",
      L["revision"] == 1 and len(L["windows"]) == 3 and m == {
          "symbol": "SYNA", "timeframe": "1h", "chart_type": "ha", "indicators": ["ema:50", "rsi:14"],
          "styles": {"ema:50": {"width": 3}}, "compare": ["SYNB"], "timezone": "America/New_York",
          "sync": {"link": "A", "crosshair": True, "time": True}, "sessions": {"breaks": True, "shading": False},
          "grid": {"arrangement": "single", "cells": []}}           # E3: the window's grid too
      and L["windows"][1]["state"]["indicators"] == ["macd:12:26:9"], L)
check("geometry kept, a plain chart id has none", L["windows"][0]["monitor"] == "VIRT-1" and L["windows"][1]["w"] == 900
      and "x" not in L["windows"][2], L["windows"])
check("get returns it", ly.get(c, "Morning") == L)
check("list summarises windows", ly.list_all(c)["layouts"][0]["windows"][1] == {"chart_id": "chart-940", "symbol": "SYNB",
                                                                               "timeframe": "15m"})
check("create-only refuses an existing name", refused(lambda: ly.save(c, "Morning", ["main"], None, "x"), "conflict", 409))
check("stale replace is a conflict", refused(lambda: ly.save(c, "Morning", ["main"], 7, "x"), "conflict", 409))
check("replace of an unknown layout", refused(lambda: ly.save(c, "Nope", ["main"], 1, "x"), "unknown_layout", 404))
check("bad name", refused(lambda: ly.save(c, "../x", ["main"], None, "x"), "bad_layout_name"))
check("unknown chart", refused(lambda: ly.save(c, "X", ["chart-949"], None, "x"), "unknown_chart", 404))
check("no windows", refused(lambda: ly.save(c, "X", [], None, "x"), "bad_windows"))
check("a chart twice", refused(lambda: ly.save(c, "X", ["main", "main"], None, "x"), "bad_windows"))
check("bad chart id", refused(lambda: ly.save(c, "X", ["window-1"], None, "x"), "bad_windows"))
check("partial geometry", refused(lambda: ly.save(c, "X", [{"chart_id": "main", "x": 1}], None, "x"), "bad_windows"))
check("size out of range", refused(lambda: ly.save(c, "X", [{"chart_id": "main", "x": 0, "y": 0, "w": 5, "h": 600}],
                                                    None, "x"), "bad_windows"))
check("unknown window key", refused(lambda: ly.save(c, "X", [{"chart_id": "main", "state": {}}], None, "x"), "bad_windows"))
check("no reported window set: refused", refused(lambda: ly.save(c, "X", None, None, "x"), "no_window_set"))
ly.report_windows([{"chart_id": "main", "x": 5, "y": 6, "w": 1000, "h": 700}, {"chart_id": "chart-941"}], "shell")
R = ly.save(c, "Reported", None, None, "test")
check("windows omitted: the shell's reported set", [w["chart_id"] for w in R["windows"]] == ["main", "chart-941"]
      and R["windows"][0]["x"] == 5, R)
check("failed saves left nothing", names() == ["Morning", "Reported"], names())

# apply: change everything, then restore
setc("main", symbol="SYNM", timeframe="5m", chart_type="candles", indicators=["bb:20:2"], styles={}, compare=[],
     timezone="UTC", sync={"link": None, "time": False}, sessions={"shading": True})
setc("chart-940", symbol="SYNA")
before = ws.cursor(c)
revs = {cid: ws.get(c, cid)["revision"] for cid in ("main", "chart-940", "chart-941")}
A = ly.apply(c, "Morning", "agent")
after = {cid: ws.get(c, cid) for cid in ("main", "chart-940", "chart-941")}
check("apply restores every saved field", all({k: after[w["chart_id"]][k] for k in ly.STATE_KEYS} == w["state"]
                                               for w in L["windows"]), after)
check("one revisioned change per chart that differed, none for one that did not",
      after["main"]["revision"] == revs["main"] + 1 and after["chart-940"]["revision"] == revs["chart-940"] + 1
      and after["chart-941"]["revision"] == revs["chart-941"] and A["charts"][2]["changed"] == [], [A["charts"], revs])
ch = ws.changes_after(c, before, None)
check("change log: a chart change each, then the window set under 'layouts'",
      [x["chart_id"] for x in ch] == ["main", "chart-940", "layouts"] and ch[-1]["changed"]["applied"] is True
      and ch[-1]["changed"]["windows"][1] == {"chart_id": "chart-940", "x": 1290, "y": 0, "w": 900, "h": 600,
                                              "symbol": "SYNB", "timeframe": "15m"}, ch)
check("chart changes are by the applying actor", ch[0]["actor"] == "agent")
check("apply again changes no chart", all(x["changed"] == [] for x in ly.apply(c, "Morning", "agent")["charts"]))
check("apply unknown", refused(lambda: ly.apply(c, "Nope", "x"), "unknown_layout", 404))
# a stored snapshot the service no longer accepts: refused before any chart changes
c.execute("UPDATE ws_layouts SET windows=? WHERE name='Reported'",
          ('[{"chart_id": "main", "state": {"symbol": "GONE", "timeframe": "1m", "chart_type": "candles", "indicators": [],'
           ' "styles": {}, "compare": [], "timezone": "UTC", "sync": {"link": null, "crosshair": true, "time": false},'
           ' "sessions": {"breaks": true, "shading": true}}}]',))
r0 = ws.get(c, "main")["revision"]
check("invalid snapshot refused, nothing changed", refused(lambda: ly.apply(c, "Reported", "x"), "layout_invalid", 400)
      and ws.get(c, "main")["revision"] == r0)

# rename and delete
check("stale rename is a conflict", refused(lambda: ly.rename(c, "Morning", "AM", 5, "x"), "conflict", 409))
check("rename onto another layout refused", refused(lambda: ly.rename(c, "Morning", "Reported", 1, "x"), "name_taken", 409))
N = ly.rename(c, "Morning", "AM", 1, "test")
check("rename keeps windows, bumps the revision", N["name"] == "AM" and N["revision"] == 2 and N["windows"] == L["windows"]
      and names() == ["AM", "Reported"], names())
check("old name gone", refused(lambda: ly.get(c, "Morning"), "unknown_layout", 404))
check("stale delete is a conflict", refused(lambda: ly.delete(c, "AM", 1, "x"), "conflict", 409))
before = ws.cursor(c)
check("delete", ly.delete(c, "AM", 2, "test")["deleted"] and names() == ["Reported"])
ch = ws.changes_after(c, before, "layouts")
check("delete logged under 'layouts'", len(ch) == 1 and ch[0]["changed"] == {"layout": "AM", "deleted": True}, ch)
# MCP: the four tools exist as server tools and go to the layouts route with the right action (like test_d6)
import ast, pathlib
SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "clipper_spike"
tree = ast.parse((SRC / "mcp_stub.py").read_text())
fns = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
def tool(name):
    f = fns.get(name)
    return f is not None and any(ast.unparse(d) == "server.tool()" for d in f.decorator_list)
check("MCP list_layouts, get_layout, save_layout, apply_layout are server tools",
      all(tool(n) for n in ("list_layouts", "get_layout", "save_layout", "apply_layout")))
src = {n: ast.unparse(fns[n]) for n in ("save_layout", "apply_layout", "get_layout")}
check("MCP save/apply post the action, get reads by name", "'action': 'save'" in src["save_layout"]
      and "'action': 'apply'" in src["apply_layout"] and "layouts?name=" in src["get_layout"], src)
cli = (SRC / "cli.py").read_text()
check("CLI clipper layout list/windows/show/save/apply/rename/delete",
      all(f'lps.add_parser("{x}"' in cli for x in ("list", "windows")) and all(f'lps.add_parser("{x}"' in cli
      for x in ("show", "save", "apply", "rename", "delete")))
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
