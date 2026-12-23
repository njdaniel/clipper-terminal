"""Draft F1 (part): a Nautilus backtest's trades as chart markers. Run: python -I tests/test_f1_markers.py
Uses a temporary CLIPPER_REAL_DATA with a made-up derived file and backtest file (not real data)."""
import json, os, sys, tempfile
tmp = tempfile.mkdtemp()
day = 1796000000 - 1796000000 % 86400
cols = {k: [] for k in ("t", "o", "h", "l", "c", "v", "buy", "sell", "trades")}
for i in range(1440):
    for k, v in zip(cols, (day + 60 * i, 1, 1, 1, 1, 2, 1, 1, 3)):
        cols[k].append(v)
with open(os.path.join(tmp, "TESTUSDT-derived-1m.json"), "w") as f:
    json.dump({"symbol": "TESTUSDT", "bar_seconds": 60, "columns": cols,
               "provenance": {"provider": "x", "licence": "CC BY-NC-SA 4.0", "attribution": "x", "real_market_data": True}}, f)
os.environ["CLIPPER_REAL_DATA"] = tmp
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import indicators as ind

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))

r0 = ind.trades("TESTUSDT", "1m", 1440, None, 10, 30)
check("no backtest file: the SMA-cross markers as before", "sma_cross" in r0["strategy"])
bt = {"strategy": "ema_cross:5:15 long only", "engine": "NautilusTrader BacktestNode", "nautilus_trader": "2.0.0rc9",
      "data": "TradeTick", "range": {"start": None, "end": None},
      "trades": [{"time": day + 125, "side": "buy", "price": 1.0}, {"time": day + 3599, "side": "sell", "price": 1.1, "pnl": 0.5},
                 {"time": day + 7200, "side": "buy", "price": 1.0}, {"time": day + 7290, "side": "sell", "price": 0.9, "pnl": -0.2}],
      "summary": {"closed_trades": 2}}
with open(os.path.join(tmp, "TESTUSDT-backtest.json"), "w") as f:
    json.dump(bt, f)
r = ind.trades("TESTUSDT", "1m", 1440, None, 10, 30)
check("backtest file: its trades, named by engine and version", "NautilusTrader BacktestNode 2.0.0rc9" in r["strategy"]
      and len(r["trades"]) == 4, r["strategy"])
check("1m: each on the bar its time falls in", [x["i"] for x in r["trades"]] == [2, 59, 120, 121], [x["i"] for x in r["trades"]])
r1 = ind.trades("TESTUSDT", "1h", 24, None, 10, 30)
check("1h: same trades on hour bars", [x["i"] for x in r1["trades"]] == [0, 0, 2, 2], [x["i"] for x in r1["trades"]])
check("summary over the shown range", r1["summary"]["closed_trades"] == 2 and r1["summary"]["wins"] == 1
      and r1["summary"]["net_pnl"] == 0.3 and r1["summary"]["whole_run"] == {"closed_trades": 2}, r1["summary"])
rw = ind.trades("TESTUSDT", "1m", 100, 100, 10, 30)
check("a window shows only its trades", [x["i"] for x in rw["trades"]] == [2, 59], rw["trades"])
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
