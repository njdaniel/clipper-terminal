"""Draft issue D5: session spans from the calendar (across the 2026-03-08 US DST change, holidays, early closes),
the `days` field on bar responses (and the rows agents read), and the per-chart session-marks setting in the
workspace (validation, merge, migration, CLI and MCP). Run: python -I tests/test_d5_sessions.py"""
import contextlib, datetime as dt, io, os, sqlite3, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import fixtures as f, sessions as se, market, workspace as ws
from clipper_spike.workspace import WorkspaceError
from zoneinfo import ZoneInfo
NY = ZoneInfo("America/New_York")

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
def refused(fn, code="bad_sessions"):
    try:
        fn()
    except WorkspaceError as e:
        return e.body.get("error") == code
    return False
utc = lambda y, m, d, h=0, mi=0: int(dt.datetime(y, m, d, h, mi, tzinfo=dt.timezone.utc).timestamp())
hm = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).astimezone(NY).strftime("%H:%M")

# ---- calendar spans
w = se.session_days("us-equity-eth", utc(2026, 3, 5, 12), utc(2026, 3, 11), "us-equity-rth")
check("DST week: trading days only (Sat 7, Sun 8 skipped)", [x["day"] for x in w] ==
      ["2026-03-05", "2026-03-06", "2026-03-09", "2026-03-10"], [x["day"] for x in w])
fri, mon = w[1], w[2]
check("a session that ends after t0 counts (03-04 ran to 01:00 UTC 03-05)", se.session_days("us-equity-eth", utc(2026, 3, 5), utc(2026, 3, 5, 1))[0]["day"] == "2026-03-04")
check("Fri 03-06 (EST): pre 09:00 UTC, regular 14:30-21:00 UTC, close 01:00 UTC",
      (fri["open"], fri["regular_open"], fri["regular_close"], fri["close"]) ==
      (utc(2026, 3, 6, 9), utc(2026, 3, 6, 14, 30), utc(2026, 3, 6, 21), utc(2026, 3, 7, 1)), fri)
check("Mon 03-09 (EDT): an hour earlier in UTC", (mon["open"], mon["regular_open"], mon["regular_close"], mon["close"]) ==
      (utc(2026, 3, 9, 8), utc(2026, 3, 9, 13, 30), utc(2026, 3, 9, 20), utc(2026, 3, 10, 0)), mon)
check("New York wall clock the same both sides of the change",
      all([hm(x["open"]), hm(x["regular_open"]), hm(x["regular_close"]), hm(x["close"])] == ["04:00", "09:30", "16:00", "20:00"]
          for x in w))
h = se.session_days("us-equity-eth", utc(2026, 11, 25, 12), utc(2026, 11, 28, 12), "us-equity-rth")
check("Thanksgiving (11-26) has no session; 11-27 closes regular hours at 13:00",
      [x["day"] for x in h] == ["2026-11-25", "2026-11-27"] and hm(h[1]["regular_close"]) == "13:00"
      and hm(h[1]["close"]) == "20:00", h)
check("regular calendar alone has no regular_* keys", "regular_open" not in se.session_days("us-equity-rth", utc(2026, 3, 9), utc(2026, 3, 10))[0])
u = se.session_days("utc-day", utc(2026, 3, 7, 5), utc(2026, 3, 9, 1))
check("continuous calendar: UTC days, no regular hours", [(x["day"], x["open"]) for x in u] ==
      [("2026-03-07", utc(2026, 3, 7)), ("2026-03-08", utc(2026, 3, 8)), ("2026-03-09", utc(2026, 3, 9))]
      and all("regular_open" not in x for x in u), u)
check("empty range: none", se.session_days("us-equity-eth", 100, 100) == [])
try:
    se.session_days("lse", 0, 1); ok = False
except se.CalendarError:
    ok = True
check("unknown calendar raises CalendarError", ok)

# ---- the bars' `days` agree with the bars (every SYNU bar sits in a session; extended bars outside regular hours)
for tf, n in (("1m", 5000), ("5m", 2000), ("1h", 400)):
    b = f.bars("SYNU", tf, n)
    m = b["sessions"]
    secs = f.TIMEFRAMES[tf]
    days = m["days"]
    def where(t):
        for x in days:
            if x["open"] <= t < x["close"]:
                return x
        return None
    homes = [where(t) for t in b["t"]]
    check(f"SYNU {tf}: every bar starts inside a listed session, sessions cover the bars' span",
          all(x is not None for x in homes) and days[0]["open"] <= b["t"][0] and days[-1]["close"] >= b["t"][-1], tf)
    ext = [i for i, (t, x) in enumerate(zip(b["t"], homes)) if not (x["regular_open"] <= t < x["regular_close"])]
    check(f"SYNU {tf}: bars outside [regular_open, regular_close) are exactly the extended bars", ext == m["extended"],
          (len(ext), len(m["extended"])))
    opens = [i for i, x in enumerate(homes) if i == 0 and b["t"][0] == x["open"] or i and homes[i - 1] is not x]
    check(f"SYNU {tf}: a break at each session's first bar", set(opens) <= set(m["breaks"]) | {0} and
          set(m["breaks"]) - {0} <= set(opens), (opens[:5], m["breaks"][:5]))
# across the 2026-03-08 change: SYNU 15m bars 03-06 .. 03-09; extended bars are the ones outside 09:30-16:00 New York
t15 = f.series("SYNU", "15m")[0]
i0 = next(i for i, x in enumerate(t15) if x >= utc(2026, 3, 6)); i1 = next(i for i, x in enumerate(t15) if x >= utc(2026, 3, 10))
b = f.bars("SYNU", "15m", i1 - i0, end=i1)
loc = [dt.datetime.fromtimestamp(x, dt.timezone.utc).astimezone(NY) for x in b["t"]]
want = [i for i, x in enumerate(loc) if not (9 * 60 + 30 <= x.hour * 60 + x.minute < 16 * 60)]
check("SYNU 15m across 03-08: extended bars by New York wall clock (EST Friday, EDT Monday)", b["sessions"]["extended"] == want
      and [x["day"] for x in b["sessions"]["days"]] == ["2026-03-05", "2026-03-06", "2026-03-09"]   # 03-05 after hours run past 00:00 UTC
      and b["sessions"]["days"][2]["regular_open"] - b["sessions"]["days"][1]["regular_open"] == 3 * 86400 - 3600, b["sessions"]["days"])
check("SYNU starts before the March DST change", f.series("SYNU", "1m")[0][0] < utc(2026, 3, 1))
check("SYNU marks name the extended hours in words (legend text)", "pre-market" in f.bars("SYNU", "5m", 10)["sessions"]["extended_hours"])
d1 = f.bars("SYNU", "1d", 50)["sessions"]
check("SYNU 1d: no days, not intraday", d1["days"] == [] and d1["intraday"] is False and d1["breaks"] == [])
a = f.bars("SYNA", "15m", 500)["sessions"]
check("24/7 symbol: UTC days, nothing extended, no regular hours", a["calendar"] == "utc-day" and a["days"]
      and all("regular_open" not in x for x in a["days"]) and a["extended"] == [] and "extended_hours" not in a, a["calendar"])
r = market.bar_rows(f.bars("SYNU", "5m", 300))
check("agents' bar rows carry the sessions with ISO times", r["sessions"]["calendar"] == "us-equity-eth"
      and r["sessions"]["days"] and r["sessions"]["days"][0]["regular_open"].endswith("Z"), r["sessions"]["days"][:1])

# ---- workspace setting
c = sqlite3.connect(":memory:", isolation_level=None)
ws.init_db(c)
g = ws.get(c, "main")
check("new chart: breaks and shading on", g["sessions"] == {"breaks": True, "shading": True}, g["sessions"])
r = ws.update(c, "main", g["revision"], {"sessions": {"shading": False}}, "test")
check("one key changes, the other is kept; change log holds the key given",
      r["sessions"] == {"breaks": True, "shading": False} and r["changed"] == {"sessions": {"shading": False}}, r)
r = ws.update(c, "main", r["revision"], {"symbol": "SYNU", "sessions": {"breaks": False}}, "test")
check("both off, kept across other changes", ws.get(c, "main")["sessions"] == {"breaks": False, "shading": False}
      and ws.get(c, "main")["symbol"] == "SYNU")
rev = ws.get(c, "main")["revision"]
for name, bad in [("not an object", True), ("empty", {}), ("unknown key", {"labels": True}), ("not bool", {"breaks": 1}),
                  ("string", {"shading": "on"})]:
    check(f"refused: {name}", refused(lambda: ws.update(c, "main", rev, {"sessions": bad}, "test")))
check("refusals changed nothing", ws.get(c, "main")["revision"] == rev)
check("another chart keeps its own defaults", ws.get(c, "chart-951")["sessions"] == ws.DEFAULT_SESSIONS)
old = sqlite3.connect(":memory:", isolation_level=None)
old.execute("""CREATE TABLE ws_charts(chart_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
    chart_type TEXT NOT NULL, indicators TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL,
    updated_by TEXT NOT NULL, styles TEXT NOT NULL DEFAULT '{}', compare TEXT NOT NULL DEFAULT '[]',
    timezone TEXT NOT NULL DEFAULT 'UTC', sync TEXT NOT NULL DEFAULT '{}')""")
old.execute("""INSERT INTO ws_charts VALUES ('main','SYNU','5m','candles','[]',3,0,'service','{}','[]','Asia/Tokyo','{"time": true}')""")
ws.init_db(old)
g = ws.get(old, "main")
check("old database migrated: chart kept, session defaults", g["revision"] == 3 and g["timezone"] == "Asia/Tokyo"
      and g["sync"]["time"] is True and g["sessions"] == ws.DEFAULT_SESSIONS, g)
ws.update(old, "main", 3, {"sessions": {"breaks": False}}, "test"); ws.init_db(old)
check("migrated database stores it; init_db idempotent", ws.get(old, "main")["sessions"] == {"breaks": False, "shading": True})
from clipper_spike.service import ChartChange
check("ChartChange passes sessions through", ChartChange(expected_revision=1, sessions={"shading": False}).fields()
      == {"sessions": {"shading": False}})

# CLI: --session-breaks / --session-shading build one partial change
from clipper_spike import cli
sent = []
def fake_request(method, path, body=None, **_):
    if method == "GET":
        return 200, {"revision": 5}
    sent.append((path, body)); return 200, {"ok": True}
orig, argv = cli.native_request, sys.argv
with contextlib.redirect_stdout(io.StringIO()):
    try:
        cli.native_request = fake_request
        sys.argv = ["clipper", "chart", "set", "chart-952", "--session-shading", "off"]
        cli.main()
        sys.argv = ["clipper", "chart", "set", "chart-952", "--session-breaks", "on", "--session-shading", "on"]
        cli.main()
    except SystemExit:
        pass
    finally:
        cli.native_request, sys.argv = orig, argv
check("CLI sends partial session changes", sent == [
    ("/v1/workspace/charts/chart-952", {"expected_revision": 5, "sessions": {"shading": False}}),
    ("/v1/workspace/charts/chart-952", {"expected_revision": 5, "sessions": {"breaks": True, "shading": True}})], sent)

# MCP: the tool is registered and sends only the keys given (set_chart_sync is registered too: it had lost its
# decorator in a merge)
from clipper_spike import mcp_stub
src = open(mcp_stub.__file__).read()
check("MCP registers set_chart_sessions and set_chart_sync", "@server.tool()\n    def set_chart_sessions(" in src
      and "@server.tool()\n    def set_chart_sync(" in src)

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
