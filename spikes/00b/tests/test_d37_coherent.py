"""D37/D38: SYNM is one market across timeframes (every timeframe aggregated from 1m). Run: python3 -I this file."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import fixtures, indicators, tape  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


m = fixtures.series("SYNM", "1m")
check("1m history is 100k bars ending at END", len(m[0]) == 100_000 and m[0][-1] == fixtures.END - 60)
for tf, secs in fixtures.TIMEFRAMES.items():
    if tf == "1m":
        continue
    k = secs // 60
    s = fixtures.series("SYNM", tf)
    n = fixtures.history("SYNM", tf)
    first = len(m[0]) - n * k
    ok = len(s[0]) == n and all(x % secs == 0 for x in s[0]) and s[0][-1] == fixtures.END - secs
    j = n // 2
    a, b = first + j * k, first + (j + 1) * k
    ok = ok and (s[1][j], s[2][j], s[3][j], s[4][j], s[5][j]) == (m[1][a], max(m[2][a:b]), min(m[3][a:b]),
                                                                  m[4][b - 1], sum(m[5][a:b]))
    check(f"{tf}: {n} bars on boundaries, OHLCV aggregated from 1m", ok)
    ok = all(s[4][i] == s[1][i + 1] or abs(s[4][i] - s[1][i + 1]) < 1.0 for i in range(n - 1))
    check(f"{tf}: consecutive bars continue (close ~ next open)", ok)

# The same instant has the same price on every timeframe: the last 1m close of an hour is the 1h close.
h = fixtures.series("SYNM", "1h")
check("1h close equals the 1m close at the hour's last minute",
      h[4][-1] == m[4][-1] and h[4][-10] == m[4][-1 - 9 * 60])

d1 = fixtures.series("SYNM", "1d")
check("1d has 69 bars", len(d1[0]) == 69)

p = fixtures.provenance("SYNM", "15m")
check("provenance says aggregated from 1m", p.get("aggregated_from") == "1m" and p["bars"] == len(fixtures.series("SYNM", "15m")[0]))
check("other symbols unchanged (not coherent)", "aggregated_from" not in fixtures.provenance("SYNA", "15m")
      and fixtures.history("SYNA", "1d") == fixtures.HISTORY["1d"])
check("catalog lists SYNM and its coherent bar counts",
      "SYNM" in fixtures.catalog()["symbols"] and fixtures.catalog()["coherent_symbols"]["SYNM"]["1d"] == 69)

# Volume delta agrees across timeframes: a 15m bar's buy/sell is the sum of its 1m bars'.
n15 = fixtures.history("SYNM", "15m")
s15 = tape.bar_sides("SYNM", "15m", n15 - 4, n15)
s1 = tape.bar_sides("SYNM", "1m", 100_000 - 60, 100_000)
ok = all(s15[key][j] == sum(s1[key][j * 15:(j + 1) * 15]) for key in ("buy", "sell", "unclassified") for j in range(4))
check("15m trade sides are sums of 1m sides", ok)
vol15 = fixtures.series("SYNM", "15m")[5][-4:]
check("15m sides sum to the 15m volume",
      all(s15["buy"][j] + s15["sell"][j] + s15["unclassified"][j] == vol15[j] for j in range(4)))

r = indicators.indicators("SYNM", "15m", 50, None, "ema:20,rmi:14:5,vwap,vdelta,cvd")
check("indicators compute on SYNM 15m", len(r["indicators"]) == 5 and len(r["t"]) == 50)

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
