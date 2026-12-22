"""D37 indicators (RMI, session VWAP, bar-estimated volume delta and CVD) against hand-calculated values.

    python3 -I spikes/00b/tests/test_d37_indicators.py      (stdlib only; prints N/N passed)
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from clipper_spike import indicators as ind, workspace  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))


def close(a, b, eps=1e-9):
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= eps)


# RMI(n=2, m=2) on c = 10 11 12 11 13 14 12. Momentum from bar 2: +2, 0, +1, +3, -1.
# Wilder up, seeded at bar 3 with mean(2, 0) = 1: 1, (1+1)/2 = 1, (1+3)/2 = 2, (2+0)/2 = 1.
# Wilder down: 0, 0, 0, (0+1)/2 = 0.5.  RMI = 100 * up / (up + down): 100, 100, 100, 66.667.
got = ind._rmi([10, 11, 12, 11, 13, 14, 12], 2, 2)
want = [None, None, None, 100.0, 100.0, 100.0, 100.0 / 1.5]
check("rmi hand values", all(close(a, b) for a, b in zip(got, want)), got)
check("rmi flat series is 50", ind._rmi([5.0] * 10, 3, 2)[-1] == 50.0)

# VWAP of the typical price, reset at the UTC day. Day 0: tp 10 x 100, tp 12 x 300 -> 4600 / 400 = 11.5.
# Day 1: tp 18 with no volume -> 18 (typical price), then tp 20 x 50 -> 20.
t = [0, 60, 86400, 86460]
h, l, c, v = [12, 14, 20, 21], [8, 10, 16, 19], [10, 12, 18, 20], [100, 300, 0, 50]
check("vwap hand values", [ind._vwap(t, h, l, c, v)[i] for i in range(4)] == [10.0, 11.5, 18.0, 20.0],
      ind._vwap(t, h, l, c, v))

# Delta estimate: v * ((c - l) - (h - c)) / (h - l).  h 12 l 8 c 11 v 100 -> 100 * (3 - 1) / 4 = 50.
# A bar closing at its low gives -v, at its high +v, a bar with no range 0.
dh, dl, dc, dv = [12, 12, 12, 5], [8, 8, 8, 5], [11, 8, 12, 5], [100, 40, 40, 70]
check("delta hand values", ind._delta_estimate(dh, dl, dc, dv) == [50.0, -40.0, 40.0, 0.0])
check("cvd resets per session", ind._session_cumsum([0, 60, 86400], [5.0, -2.0, 7.0]) == [5.0, 3.0, 7.0])

# Through the service function, on the synthetic fixtures.
r = ind.indicators("SYNA", "1m", 3000, None, "rmi,vwap,vdelta_est,cvd_est,vdelta,cvd")
by = {x["kind"]: x for x in r["indicators"]}
check("ids canonical", [x["id"] for x in r["indicators"]] == ["rmi:14:5", "vwap", "vdelta_est", "cvd_est", "vdelta", "cvd"],
      [x["id"] for x in r["indicators"]])
check("panes", (by["vwap"]["pane"], by["rmi"]["pane"], by["vdelta"]["pane"]) == ("price", "own", "own"))
check("delta drawn as histogram", by["vdelta"]["line_types"] == {"delta": "histogram"}
      and by["vdelta_est"]["line_types"] == {"delta": "histogram"} and by["cvd"]["line_types"] == {"cvd": "line"})
check("bar delta labelled estimate", by["vdelta_est"]["estimate"]["measured"] is False
      and by["cvd_est"]["estimate"]["measured"] is False
      and sorted(k for k in by if "estimate" in by[k]) == ["cvd_est", "vdelta_est"])
check("trade delta labelled measured from trades", by["vdelta"]["source"]["measured"] is True
      and by["vdelta"]["source"]["from"] == "trades" and by["vdelta"]["source"]["tape"]["real_market_data"] is False)
check("vwap and cvd declare the anchor", by["vwap"]["anchor"] == by["cvd"]["anchor"] == by["cvd_est"]["anchor"] == "utc_day")
check("rmi in [0, 100]", all(0 <= x <= 100 for x in by["rmi"]["lines"]["rmi"] if x is not None))

from clipper_spike import fixtures  # noqa: E402
T, O, H, L, C, V = fixtures.series("SYNA", "1m")
s, e = r["start_index"], r["end_index"]
vw = by["vwap"]["lines"]["vwap"]
# The slice can start mid-session; the session's range so far starts at the session's first bar, before the slice.
i0 = s
while i0 > 0 and T[i0 - 1] // 86400 == T[s] // 86400:
    i0 -= 1
lo = hi = None
ok = True
sid = None
for i in range(i0, e):
    if T[i] // 86400 != sid:
        sid, lo, hi = T[i] // 86400, L[i], H[i]
    lo, hi = min(lo, L[i]), max(hi, H[i])
    if i >= s:
        ok &= lo - 0.01 <= vw[i - s] <= hi + 0.01   # session VWAP stays inside the session's range so far
check("vwap inside session range", ok)
cvd = by["cvd_est"]["lines"]["cvd"]
d = by["vdelta_est"]["lines"]["delta"]
first_new_day = next(k for k, i in enumerate(range(s, e)) if k and T[i] // 86400 != T[i - 1] // 86400)
check("cvd restarts at a new day", math.isclose(cvd[first_new_day], d[first_new_day], abs_tol=0.01))
td, tc = by["vdelta"]["lines"]["delta"], by["cvd"]["lines"]["cvd"]
check("trade cvd restarts at a new day and adds up", tc[first_new_day] == td[first_new_day]
      and tc[first_new_day + 1] == td[first_new_day] + td[first_new_day + 1])
# a request starting mid-session still sums the session from its first bar
r2 = ind.indicators("SYNA", "1m", 10, None, "cvd")
check("trade cvd mid-session matches the long request", r2["indicators"][0]["lines"]["cvd"] == tc[-10:])

# The workspace accepts the new ids and canonicalises defaults.
check("workspace canonical ids", workspace.validate({"indicators": ["rmi", "vwap", "vdelta", "cvd_est"]})["indicators"]
      == ["rmi:14:5", "vwap", "vdelta", "cvd_est"])
try:
    ind.parse_specs("vwap:5")
    check("vwap takes no parameters", False)
except ind.SpecError:
    check("vwap takes no parameters", True)

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
