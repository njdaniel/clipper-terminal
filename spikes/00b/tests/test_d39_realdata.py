"""D39: real development symbols beside the fixtures. Uses a small made-up derived file in a temp dir (the real
Binance-derived files never enter the repo). Run: python3 -I this file."""
import json
import os
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


def derived(symbol, days, t0=1797292800):        # 2026-12-14T00:00Z
    rng = random.Random(7)
    cols = {k: [] for k in ("t", "o", "h", "l", "c", "v", "buy", "sell", "trades")}
    px = 47000.0
    for i in range(1440 * days):
        o = px
        px = round(px + rng.choice((-1, 1)) * rng.randint(0, 500) / 100, 2)
        buy, sell = rng.randint(0, 10 ** 6) / 10 ** 5, rng.randint(0, 10 ** 6) / 10 ** 5
        cols["t"].append(t0 + 60 * i); cols["o"].append(o); cols["c"].append(px)
        cols["h"].append(round(max(o, px) + 1.5, 2)); cols["l"].append(round(min(o, px) - 1.5, 2))
        cols["buy"].append(buy); cols["sell"].append(sell); cols["v"].append(round(buy + sell, 5))
        cols["trades"].append(rng.randint(1, 900))
    prov = {"provider": "test provider", "licence": "test licence", "terms": "test", "attribution": "Data: test",
            "real_market_data": True, "built_from": "test", "aggressor": "exchange flag", "days": []}
    return {"symbol": symbol, "bar_seconds": 60, "columns": cols, "provenance": prov}


tmp = tempfile.mkdtemp(prefix="d39-")
data = derived("TESTUSDT", 2)
with open(os.path.join(tmp, "TESTUSDT-derived-1m.json"), "w") as f:
    json.dump(data, f)
os.environ["CLIPPER_REAL_DATA"] = tmp
sys.path.insert(0, SRC)
from clipper_spike import fixtures, indicators, tape  # noqa: E402

cat = fixtures.catalog()
check("real symbol listed with licence and attribution",
      "TESTUSDT" in cat["symbols"] and cat["real_symbols"]["TESTUSDT"]["licence"] == "test licence"
      and cat["real_symbols"]["TESTUSDT"]["attribution"] == "Data: test")
check("fixture symbols still listed", {"SYNA", "SYNM"} <= set(cat["symbols"]))
m = fixtures.series("TESTUSDT", "1m")
check("1m series is the derived file", list(m[0]) == data["columns"]["t"] and list(m[4]) == data["columns"]["c"])
d1 = fixtures.series("TESTUSDT", "1d")
check("1d: two bars at 00:00 UTC", list(d1[0]) == [1797292800, 1797379200])
s15 = fixtures.series("TESTUSDT", "15m")
j = 37
a, b = j * 15, (j + 1) * 15
c = data["columns"]
check("15m OHLCV aggregated from 1m",
      (s15[1][j], s15[2][j], s15[3][j], s15[4][j]) == (c["o"][a], max(c["h"][a:b]), min(c["l"][a:b]), c["c"][b - 1])
      and abs(s15[5][j] - sum(c["v"][a:b])) < 1e-6)
p = fixtures.provenance("TESTUSDT", "15m")
check("provenance is real, with provider and range",
      p["real_market_data"] is True and p["provider"] == "test provider" and p["aggregated_from"] == "1m"
      and p["start"] == 1797292800 and p["end"] == 1797292800 + 2 * 86400 and p["bars"] == 192)
check("fixture provenance unchanged", fixtures.provenance("SYNA", "1m")["real_market_data"] is False)
sides = tape.bar_sides("TESTUSDT", "15m", 10, 14)
check("15m sides: sums of the 1m exchange-flagged sides, nothing unclassified",
      sides["unclassified"] == [0] * 4
      and all(abs(sides["buy"][i] - sum(c["buy"][(10 + i) * 15:(11 + i) * 15])) < 1e-6 for i in range(4)))
r = indicators.indicators("TESTUSDT", "1m", 200, None, "ema:20,rmi:14:5,vwap,vdelta,cvd")
by = {x["kind"]: x for x in r["indicators"]}
src = by["vdelta"]["source"]
check("vdelta from real trades: exchange flag, real tape",
      src["classification"] == "exchange_flag" and src["tape"]["real_market_data"] is True
      and src["unclassified_volume"] == 0)
dl = by["vdelta"]["lines"]["delta"] if "lines" in by["vdelta"] else by["vdelta"]["values"]["delta"]
check("vdelta equals buy minus sell",
      all(abs(dl[i] - (c["buy"][2880 - 200 + i] - c["sell"][2880 - 200 + i])) < 1e-6 for i in range(200)))
check("bars() reports real provenance", fixtures.bars("TESTUSDT", "1h", 5)["provenance"]["real_market_data"] is True)

# A file that isn't whole UTC days is refused, and no CLIPPER_REAL_DATA means no real symbols.
bad = tempfile.mkdtemp(prefix="d39-bad-")
half = derived("BADUSDT", 1)
for k in half["columns"]:
    half["columns"][k] = half["columns"][k][:700]
with open(os.path.join(bad, "BADUSDT-derived-1m.json"), "w") as f:
    json.dump(half, f)
code = "import sys; sys.path.insert(0, sys.argv[1]); from clipper_spike import fixtures; print(sorted(fixtures.REAL))"
env = {k: v for k, v in os.environ.items() if k != "CLIPPER_REAL_DATA"}
out = subprocess.run([sys.executable, "-I", "-c", code, SRC], env={**env, "CLIPPER_REAL_DATA": bad},
                     capture_output=True, text=True)
check("partial-day file refused", out.returncode != 0 and "whole UTC days" in out.stderr)
out = subprocess.run([sys.executable, "-I", "-c", code, SRC], env=env, capture_output=True, text=True)
check("unset CLIPPER_REAL_DATA: no real symbols", out.returncode == 0 and out.stdout.strip() == "[]")

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
