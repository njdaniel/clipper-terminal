"""Draft issue D6: the chart's time zone in its workspace state (validation, revisions, change log, migration),
and the CLI and MCP paths that set it.

    python3 -I spikes/00b/tests/test_d6_timezone.py      (stdlib only; prints N/N passed)
"""
import ast
import sqlite3
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
from clipper_spike import workspace as ws  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))


def refused(fn, error):
    try:
        fn()
    except ws.WorkspaceError as e:
        return e.body["error"] == error
    return False


c = sqlite3.connect(":memory:", isolation_level=None)
ws.init_db(c)
g = ws.get(c, "main")
check("a new chart shows UTC", g["timezone"] == "UTC", g)
for tz in ("America/New_York", "Europe/London", "Asia/Tokyo", "local"):
    r = ws.update(c, "main", ws.get(c, "main")["revision"], {"timezone": tz}, "test")
    check(f"{tz} stored and logged", ws.get(c, "main")["timezone"] == tz and r["changed"] == {"timezone": tz}, r)
r = ws.update(c, "main", ws.get(c, "main")["revision"], {"timezone": "utc"}, "test")
check("utc spelled canonically", r["timezone"] == "UTC" and ws.validate_timezone("LOCAL") == "local", r)
log = ws.changes_after(c, 0, "main")
check("each change is in the change log with its zone", [x["changed"].get("timezone") for x in log]
      == ["America/New_York", "Europe/London", "Asia/Tokyo", "local", "UTC"], log)
rev = ws.get(c, "main")["revision"]
check("stale revision is a conflict", refused(lambda: ws.update(c, "main", rev - 1, {"timezone": "Asia/Tokyo"}, "t"),
                                              "conflict"))
check("other fields keep the zone", ws.update(c, "main", rev, {"timezone": "Asia/Tokyo"}, "t")["timezone"] == "Asia/Tokyo"
      and ws.update(c, "main", rev + 1, {"timeframe": "1h"}, "t")["timezone"] == "Asia/Tokyo")
for bad, err in (("Mars/Olympus", "unknown_timezone"), ("America/Nowhere", "unknown_timezone"),
                 ("../etc/passwd", "bad_timezone"), ("/etc/localtime", "bad_timezone"), ("", "bad_timezone"),
                 (5, "bad_timezone"), (None, "bad_timezone"), ("x" * 200, "bad_timezone"),
                 ("America/../../etc", "bad_timezone")):
    check(f"refused: {str(bad)[:24]!r}", refused(lambda: ws.validate_timezone(bad), err))
try:
    ws.validate({})
except ws.WorkspaceError as e:
    check("nothing_to_change lists the timezone field", "timezone" in e.body["fields"], e.body)

# A database made before D6 (no timezone column) is migrated and reads UTC.
old = sqlite3.connect(":memory:", isolation_level=None)
old.execute("""CREATE TABLE ws_charts(chart_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
    chart_type TEXT NOT NULL, indicators TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL,
    updated_by TEXT NOT NULL, styles TEXT NOT NULL DEFAULT '{}', compare TEXT NOT NULL DEFAULT '[]')""")
old.execute("INSERT INTO ws_charts VALUES ('main','SYNA','1m','candles','[]',4,0,'service','{}','[]')")
ws.init_db(old)
check("migrated database reads UTC", ws.get(old, "main")["timezone"] == "UTC" and ws.get(old, "main")["revision"] == 4)
ws.update(old, "main", 4, {"timezone": "Europe/London"}, "t")
ws.init_db(old)
check("migrated database stores a zone; init_db idempotent", ws.get(old, "main")["timezone"] == "Europe/London")

# One command path: the service's change model, the CLI and the MCP tool all carry the field.
svc = (SRC / "clipper_spike" / "service.py").read_text()
check("service ChartChange has timezone", "timezone: str | None = None" in svc)
cli = (SRC / "clipper_spike" / "cli.py").read_text()
check("CLI chart set --timezone", '"--timezone"' in cli and '"chart_type", "timezone"' in cli)
mcp = ast.parse((SRC / "clipper_spike" / "mcp_stub.py").read_text())
fn = [n for n in ast.walk(mcp) if isinstance(n, ast.FunctionDef) and n.name == "set_chart_timezone"]
check("MCP set_chart_timezone tool", len(fn) == 1 and [a.arg for a in fn[0].args.args]
      == ["timezone", "expected_revision", "chart_id"])
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
