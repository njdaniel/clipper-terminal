"""Draft issue B4: indicator styles in the chart's workspace state (validation, revisions, migration).

    python3 -I spikes/00b/tests/test_b4_styles.py      (stdlib only; prints N/N passed)
"""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from clipper_spike import workspace as ws  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))


def refused(fn, error="bad_styles"):
    try:
        fn()
    except ws.WorkspaceError as e:
        return e.body["error"] == error
    return False


c = sqlite3.connect(":memory:", isolation_level=None)
ws.init_db(c)
s0 = ws.get(c, "main")
check("new chart has empty styles", s0["styles"] == {})
r = ws.update(c, "main", s0["revision"], {"styles": {"rmi": {"colors": ["#FF0000"], "width": 2},
                                                      "macd:12:26:9": {"colors": ["#112233", "#445566cc"]},
                                                      "vwap": {"hidden": True}}}, "test")
st = r["state"]["styles"] if "state" in r else r["styles"]
check("styles stored with canonical ids and lower-case colours",
      st == {"rmi:14:5": {"colors": ["#ff0000"], "width": 2}, "macd:12:26:9": {"colors": ["#112233", "#445566cc"]},
             "vwap": {"hidden": True}}, json.dumps(st))
s1 = ws.get(c, "main")
check("revision bumped and read back", s1["revision"] == s0["revision"] + 1 and s1["styles"] == st)
check("stale revision is a conflict",
      refused(lambda: ws.update(c, "main", s0["revision"], {"styles": {}}, "test"), "conflict"))
r2 = ws.update(c, "main", s1["revision"], {"indicators": ["ema:20"]}, "test")
check("changing indicators keeps styles", ws.get(c, "main")["styles"] == st)
ws.update(c, "main", ws.get(c, "main")["revision"], {"styles": {}}, "test")
check("an empty map clears styles", ws.get(c, "main")["styles"] == {})
rev = ws.get(c, "main")["revision"]
for name, bad in [("not an object", ["rmi"]), ("unknown indicator", {"nope": {}}),
                  ("unknown style key", {"rmi": {"colour": ["#ffffff"]}}),
                  ("bad colour", {"rmi": {"colors": ["red"]}}), ("too many colours", {"rmi": {"colors": ["#ffffff"] * 2}}),
                  ("width not allowed", {"rmi": {"width": 7}}), ("width bool", {"rmi": {"width": True}}),
                  ("hidden not bool", {"rmi": {"hidden": "yes"}}), ("bad params", {"rmi:0": {}})]:
    check(f"refused: {name}", refused(lambda: ws.update(c, "main", rev, {"styles": bad}, "test")))
check("refusals changed nothing", ws.get(c, "main")["revision"] == rev)

# A database made before styles existed gains the column, and its charts read as unstyled.
old = sqlite3.connect(":memory:", isolation_level=None)
old.execute("""CREATE TABLE ws_charts(chart_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
    chart_type TEXT NOT NULL, indicators TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL,
    updated_by TEXT NOT NULL)""")
old.execute("INSERT INTO ws_charts VALUES ('main','SYNA','1m','candles','[\"ema:20\"]',3,0,'service')")
ws.init_db(old)
g = ws.get(old, "main")
check("old database migrated: chart kept, styles empty", g["revision"] == 3 and g["styles"] == {}
      and g["indicators"] == ["ema:20"])
ws.update(old, "main", 3, {"styles": {"ema:20": {"width": 3}}}, "test")
check("migrated database stores styles", ws.get(old, "main")["styles"] == {"ema:20": {"width": 3}})
ws.init_db(old)
check("init_db is idempotent", ws.get(old, "main")["styles"] == {"ema:20": {"width": 3}})

# Draft issue D4: compare symbols in the same state.
c3 = sqlite3.connect(":memory:", isolation_level=None)
ws.init_db(c3)
g = ws.get(c3, "main")
check("new chart compares nothing", g["compare"] == [])
ws.update(c3, "main", g["revision"], {"compare": ["SYNB", "SYNC", "SYNB"]}, "test")
check("compare stored, duplicates dropped", ws.get(c3, "main")["compare"] == ["SYNB", "SYNC"])
r3 = ws.get(c3, "main")["revision"]
check("refused: unknown compare symbol",
      refused(lambda: ws.update(c3, "main", r3, {"compare": ["NOPE"]}, "test"), "unknown_symbol"))
check("refused: more than three", refused(lambda: ws.update(c3, "main", r3, {"compare": ["SYNA", "SYNB", "SYNC", "SYND"]},
                                                           "test"), "bad_compare"))
check("migrated database reads compare as empty", ws.get(old, "main")["compare"] == [])

ok_ = ws.validate_styles({"rmi": {"height": 0.25}})
check("D1: a pane height is kept, on the canonical id", ok_ == {"rmi:14:5": {"height": 0.25}}, ok_)
for bad in (0.01, 0.9, "0.2", True, float("nan")):
    try:
        ws.validate_styles({"rmi": {"height": bad}}); check(f"D1: height {bad!r} refused", False)
    except ws.WorkspaceError:
        check(f"D1: height {bad!r} refused", True)
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
