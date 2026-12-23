"""Draft issue B2 (part): session calendars for VWAP and CVD. Run: python -I tests/test_b2_sessions.py"""
import datetime as dt, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import sessions as se, indicators as ind
from zoneinfo import ZoneInfo
NY = ZoneInfo("America/New_York")

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
def ny(y, m, d, hh, mm):
    return int(dt.datetime(y, m, d, hh, mm, tzinfo=NY).timestamp())
def sid(ts, cal="us-equity-rth", bar=60):
    return se.session_ids(ts, cal, bar)

# 2026-01-14 is a Wednesday (EST, UTC-5); 2026-03-11 a Wednesday after DST began on 03-08 (EDT, UTC-4).
w = [ny(2026, 1, 14, 9, 29), ny(2026, 1, 14, 9, 30), ny(2026, 1, 14, 15, 59), ny(2026, 1, 14, 16, 0)]
check("RTH: 09:29 out, 09:30 and 15:59 in, 16:00 out", sid(w) == [None, "2026-01-14", "2026-01-14", None], sid(w))
check("RTH open is 14:30 UTC in winter", dt.datetime.fromtimestamp(w[1], dt.timezone.utc).hour == 14)
s = [ny(2026, 3, 11, 9, 30)]
check("RTH open follows DST (13:30 UTC in March)", sid(s) == ["2026-03-11"]
      and dt.datetime.fromtimestamp(s[0], dt.timezone.utc).strftime("%H:%M") == "13:30")
check("a 5m bar at 15:55 is in, one at 16:00 out", sid([ny(2026, 1, 14, 15, 55), ny(2026, 1, 14, 16, 0)], bar=300)
      == ["2026-01-14", None])
check("1h bars 09:30 ... 15:30 are all in (the last is the closing half hour); 09:00 is out",
      sid([ny(2026, 1, 14, 9, 0), ny(2026, 1, 14, 9, 30), ny(2026, 1, 14, 15, 30)], bar=3600) == [None, "2026-01-14", "2026-01-14"])
check("weekend out", sid([ny(2026, 1, 17, 10, 0)]) == [None])
check("holiday (Independence Day observed, 2026-07-03) out", sid([ny(2026, 7, 3, 10, 0)]) == [None])
check("early close (2026-11-27): 12:59 in, 13:00 out", sid([ny(2026, 11, 27, 12, 59), ny(2026, 11, 27, 13, 0)])
      == ["2026-11-27", None])
check("ETH: 04:00 and 19:59 in, 03:59 and 20:00 out",
      sid([ny(2026, 1, 14, 3, 59), ny(2026, 1, 14, 4, 0), ny(2026, 1, 14, 19, 59), ny(2026, 1, 14, 20, 0)], "us-equity-eth")
      == [None, "2026-01-14", "2026-01-14", None])
check("daily bars: each its own session", se.session_ids([86400 * 20000, 86400 * 20001], "us-equity-rth", 86400) == [20000, 20001])
check("utc-day unchanged", se.session_ids([86399, 86400], "utc-day", 60) == [0, 1])
try:
    se.session_ids([0], "lse", 60); check("unknown calendar refused", False)
except se.CalendarError:
    check("unknown calendar refused", True)
check("holidays known for 2026, not 2028", se.describe("us-equity-rth", [ny(2026, 1, 14, 10, 0)])["holidays_known"]
      and not se.describe("us-equity-rth", [ny(2028, 1, 12, 10, 0)])["holidays_known"])

# VWAP over two RTH days with pre-market bars between: resets at each open, no value outside the session.
t = [ny(2026, 1, 14, 9, 30), ny(2026, 1, 14, 9, 31), ny(2026, 1, 15, 8, 0), ny(2026, 1, 15, 9, 30), ny(2026, 1, 15, 9, 31)]
h = [11, 13, 50, 21, 23]; l = [9, 11, 50, 19, 21]; c = [10, 12, 50, 20, 22]; v = [100, 300, 999, 200, 200]
vw = ind._vwap(t, h, l, c, v, "us-equity-rth")
check("VWAP: first bar = its typical price", abs(vw[0] - 10) < 1e-9, vw)
check("VWAP: volume-weighted within the day", abs(vw[1] - (10 * 100 + 12 * 300) / 400) < 1e-9, vw)
check("VWAP: no value pre-market", vw[2] is None, vw)
check("VWAP: resets at the next open, pre-market volume not counted", abs(vw[3] - 20) < 1e-9 and abs(vw[4] - 21) < 1e-9, vw)
cs = ind._session_cumsum(t, [1, 2, 99, 3, 4], "us-equity-rth")
check("CVD: per session, none outside", cs == [1, 3, None, 3, 7], cs)
check("fixtures keep the UTC-day calendar", ind.calendar_for("SYNA") == "utc-day")
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
