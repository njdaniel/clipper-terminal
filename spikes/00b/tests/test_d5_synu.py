"""Draft issues B2/D5: the sessioned synthetic US equity SYNU. Run: python -I tests/test_d5_synu.py"""
import datetime as dt, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import fixtures as f, sessions as se, indicators as ind, tape
from zoneinfo import ZoneInfo
NY = ZoneInfo("America/New_York")

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))

t, o, h, l, c, v = f.series("SYNU", "1m")
loc = [dt.datetime.fromtimestamp(x, dt.timezone.utc).astimezone(NY) for x in t]
check("every 1m bar is 04:00-20:00 New York on a weekday", all(x.weekday() < 5 and 4 * 60 <= x.hour * 60 + x.minute < 20 * 60 for x in loc))
days = {x.date().isoformat() for x in loc}
check("no bars on NYSE holidays in range (Labor Day, Thanksgiving)", "2026-09-07" not in days and "2026-11-26" not in days
      and "2026-09-08" in days)
check("gaps between sessions", sum(1 for a, b in zip(t, t[1:]) if b - a > 60) == len(days) - 1, (len(days)))
check("ends before END", t[-1] < f.END and f.history("SYNU", "1m") == len(t))
rth = se.session_ids(t, "us-equity-rth", 60)
vr = [x for x, r in zip(v, rth) if r is not None]; ve = [x for x, r in zip(v, rth) if r is None]
check("regular hours carry more volume per bar", sum(vr) / len(vr) > 5 * sum(ve) / len(ve))
check("OHLC sane", all(l[i] <= min(o[i], c[i]) and h[i] >= max(o[i], c[i]) for i in range(len(t))))
for tf in ("5m", "1h", "1d"):
    T, O, H, L, C, V = f.series("SYNU", tf)
    check(f"{tf}: volume equals the 1m total; first open and last close agree", sum(V) == sum(v) and O[0] == o[0] and C[-1] == c[-1])
T, *_ = f.series("SYNU", "1h")
check("1h bars on the hour, only where trading happened", all(x % 3600 == 0 for x in T) and len(set(T)) == len(T))
D = f.series("SYNU", "1d")[0]
check("1d: one bar per session day, at the day's 00:00 UTC", len(D) == len(days) and all(x % 86400 == 0 for x in D))
p = f.provenance("SYNU", "1h")
check("provenance names the calendars", p["calendar"] == "us-equity-eth" and p["regular_calendar"] == "us-equity-rth"
      and p["real_market_data"] is False and "time bucket" in p["aggregated_from"])
r = ind.indicators("SYNU", "1m", 2000, None, "vwap")
item = r["indicators"][0]
check("VWAP says it anchors on the ETH session", item["anchor"] == "session" and item["session"]["calendar"] == "us-equity-eth"
      and item["session"]["holidays_known"])
vw, tt = item["lines"]["vwap"], r["t"]
first = [i for i in range(1, len(tt)) if tt[i] - tt[i - 1] > 60]
i0 = first[-1]
tp0 = (f.series("SYNU", "1m")[1 + 1][r["start_index"] + i0] + f.series("SYNU", "1m")[3][r["start_index"] + i0]
       + f.series("SYNU", "1m")[4][r["start_index"] + i0]) / 3
check("VWAP resets at the session's first bar (04:00)", abs(vw[i0] - tp0) < 1e-6, (vw[i0], tp0))
s1 = tape.bar_sides("SYNU", "1m", 0, f.history("SYNU", "1m"))
s60 = tape.bar_sides("SYNU", "1h", 0, f.history("SYNU", "1h"))
d1 = sum(s1["buy"]) - sum(s1["sell"]); d60 = sum(s60["buy"]) - sum(s60["sell"])
check("volume delta agrees across timeframes (1h sides are sums of 1m)", d1 == d60 and len(s60["buy"]) == f.history("SYNU", "1h"), (d1, d60))
part = tape.bar_sides("SYNU", "1h", 100, 110)
check("a range of 1h bars equals the same slice of the whole", part["buy"] == s60["buy"][100:110])
cvd = ind.indicators("SYNU", "5m", 500, None, "cvd")["indicators"][0]
check("CVD on SYNU computes, measured from trades", cvd["source"]["measured"] and len(cvd["lines"]["cvd"]) == 500)
# Session marks on bar requests (D5)
b5 = f.bars("SYNU", "5m", 400)
m = b5["sessions"]
tb = b5["t"]
check("marks: a break at each session's first bar in the window", m["breaks"] == [i for i in range(len(tb)) if i and tb[i] - tb[i - 1] > 300]
      or m["breaks"] == [i for i in range(len(tb)) if tb[i] - tb[i - 1] > 300 and i], m["breaks"])
ext_expected = [i for i, r in enumerate(se.session_ids(tb, "us-equity-rth", 300)) if r is None]
check("marks: extended bars are those outside regular hours (early close counted)", m["extended"] == ext_expected)
check("marks: 1d has none", f.bars("SYNU", "1d", 50)["sessions"]["breaks"] == [] and f.bars("SYNU", "1d", 50)["sessions"]["extended"] == [])
ba = f.bars("SYNA", "1h", 100)
check("marks: 24/7 symbol breaks at UTC midnight only", all(ba["t"][i] % 86400 == 0 for i in ba["sessions"]["breaks"])
      and len(ba["sessions"]["breaks"]) == sum(1 for x in ba["t"] if x % 86400 == 0) and ba["sessions"]["extended"] == [])
w0 = f.bars("SYNA", "1h", 24, end=f.history("SYNA", "1h"))
check("marks: a window starting exactly at a session start marks it", (w0["t"][0] % 86400 == 0) == (0 in w0["sessions"]["breaks"]))
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
