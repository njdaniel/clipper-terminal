"""Draft issue E2 (part): chart templates. Run: python -I tests/test_e2_templates.py"""
import os, sqlite3, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import templates as tp, workspace as ws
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

c = sqlite3.connect(":memory:", isolation_level=None)
ws.init_db(c); tp.init_db(c)
check("empty list", tp.list_all(c) == {"templates": []})
t = tp.save(c, "Momentum", ["ema", "rmi:14:5"], {"ema": {"width": 3}}, None, "test")
check("save canonicalises ids and style keys", t["indicators"] == ["ema:20", "rmi:14:5"] and t["styles"] == {"ema:20": {"width": 3}}
      and t["revision"] == 1, t)
check("create-only refuses an existing name", refused(lambda: tp.save(c, "Momentum", ["ema:20"], {}, None, "x"), "conflict", 409))
t2 = tp.save(c, "Momentum", ["ema:50"], {}, 1, "test")
check("replace with its revision", t2["revision"] == 2 and t2["indicators"] == ["ema:50"])
check("stale replace is a conflict", refused(lambda: tp.save(c, "Momentum", ["ema:20"], {}, 1, "x"), "conflict", 409))
check("replace of an unknown template", refused(lambda: tp.save(c, "Nope", ["ema:20"], {}, 3, "x"), "unknown_template", 404))
check("bad name", refused(lambda: tp.save(c, "../x", ["ema:20"], {}, None, "x"), "bad_template_name"))
check("long name", refused(lambda: tp.save(c, "a" * 41, ["ema:20"], {}, None, "x"), "bad_template_name"))
check("no indicators", refused(lambda: tp.save(c, "Empty", [], {}, None, "x"), "bad_template"))
check("bad indicator", refused(lambda: tp.save(c, "Bad", ["nope:1"], {}, None, "x"), "bad_indicators"))
check("style for an indicator not in it", refused(lambda: tp.save(c, "S", ["ema:20"], {"rsi:14": {"width": 2}}, None, "x"),
                                                    "bad_styles"))
check("bad style value", refused(lambda: tp.save(c, "S", ["ema:20"], {"ema:20": {"width": 9}}, None, "x"), "bad_styles"))
tp.save(c, "abc", ["rsi:14"], {}, None, "test")
check("list sorted by name, case ignored", [x["name"] for x in tp.list_all(c)["templates"]] == ["abc", "Momentum"])
before = ws.cursor(c)
tp.save(c, "abc", ["rsi:7"], {}, 1, "test")
ch = ws.changes_after(c, before, "templates")
check("changes are logged under 'templates'", len(ch) == 1 and ch[0]["chart_id"] == "templates", ch)
check("stale delete is a conflict", refused(lambda: tp.delete(c, "abc", 1, "x"), "conflict", 409))
check("delete", tp.delete(c, "abc", 2, "test")["deleted"] and [x["name"] for x in tp.list_all(c)["templates"]] == ["Momentum"])
check("get unknown", refused(lambda: tp.get(c, "abc"), "unknown_template", 404))
check("failed saves left nothing", [x["name"] for x in tp.list_all(c)["templates"]] == ["Momentum"])
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
