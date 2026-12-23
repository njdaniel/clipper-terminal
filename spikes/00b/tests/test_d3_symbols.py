"""Draft issue D3 (part): symbol search. Run: python -I tests/test_d3_symbols.py
Uses a temporary CLIPPER_REAL_DATA with tiny made-up derived files (not real data)."""
import json, os, sys, tempfile
tmp = tempfile.mkdtemp()
day = 1796000000 - 1796000000 % 86400
cols = {k: [] for k in ("t", "o", "h", "l", "c", "v", "buy", "sell", "trades")}
for i in range(1440):
    for k, v in zip(cols, (day + 60 * i, 1, 1, 1, 1, 2, 1, 1, 3)):
        cols[k].append(v)
for sym, iid in (("BTCUSDT", "BTCUSDT.BINANCE"), ("ETHBTC", "ETHBTC.BINANCE")):
    with open(os.path.join(tmp, f"{sym}-derived-1m.json"), "w") as f:
        json.dump({"symbol": sym, "bar_seconds": 60, "columns": cols,
                   "provenance": {"provider": "Binance public data", "licence": "CC BY-NC-SA 4.0", "instrument_id": iid,
                                  "attribution": "x", "real_market_data": True}}, f)
os.environ["CLIPPER_REAL_DATA"] = tmp
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import symbols as sy

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
names = lambda r: [x["symbol"] for x in r["results"]]

e = {x["symbol"]: x for x in sy.entries()}
check("every chartable symbol has an entry", {"SYNA", "SYNM", "BTCUSDT", "ETHBTC"} <= set(e), list(e))
check("real crypto entry: base / quote and venue", e["BTCUSDT"]["description"] == "BTC / USDT spot, Binance"
      and e["BTCUSDT"]["kind"] == "crypto" and e["BTCUSDT"]["venue"] == "BINANCE" and e["BTCUSDT"]["real_market_data"], e["BTCUSDT"])
check("quote matched on the end (ETHBTC is ETH / BTC)", e["ETHBTC"]["description"].startswith("ETH / BTC"))
check("synthetic entries say so", e["SYNA"]["kind"] == "synthetic" and not e["SYNA"]["real_market_data"]
      and "one series" in e["SYNM"]["description"])
check("bars per timeframe", e["BTCUSDT"]["bars"]["1m"] == 1440 and e["BTCUSDT"]["bars"]["1h"] == 24, e["BTCUSDT"]["bars"])
r = sy.search("btc")
check("exact match first, then a symbol containing it", names(r)[:2] == ["BTCUSDT", "ETHBTC"]
      and r["results"][0]["match"] == "prefix" and r["results"][1]["match"] == "symbol", r)
check("exact symbol ranks first", sy.search("SYNM")["results"][0]["match"] == "exact" and names(sy.search("SYNM"))[0] == "SYNM")
check("prefix: SYN gives the six fixtures", names(sy.search("syn")) == ["SYNA", "SYNB", "SYNC", "SYND", "SYNM", "SYNU"], names(sy.search("syn")))
check("description match: the sessioned US equity", names(sy.search("new york")) == ["SYNU"], names(sy.search("new york")))
check("description match", names(sy.search("spot")) == ["BTCUSDT", "ETHBTC"]
      and sy.search("spot")["results"][0]["match"] == "description", sy.search("spot"))
check("kind filter", names(sy.search("", kind="crypto")) == ["BTCUSDT", "ETHBTC"])
check("bad kind", sy.search("x", kind="bonds").get("error") == "bad_kind")
check("no match", sy.search("zzz")["results"] == [] and sy.search("zzz")["total"] == 0)
check("limit and total", len(sy.search("", limit=2)["results"]) == 2 and sy.search("", limit=2)["total"] == len(e))
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
