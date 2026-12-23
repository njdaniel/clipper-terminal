"""Draft issue D3: symbol search. Run: dev-venv/bin/python -I tests/test_d3_symbols.py
Uses a temporary CLIPPER_REAL_DATA with tiny made-up derived files (not real data), then two tiny NautilusTrader
catalogs in it, written by the stock NautilusTrader 2.0.0rc9 environment (NAUTILUS_PY, default
~/vms/clipper-0b/nautilus-venv/bin/python, isolated with -I) from made-up instruments, ticks and bars."""
import json, os, subprocess, sys, tempfile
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

# D3 rest: the Nautilus catalog's instruments. Catalog "catalog" (with provenance records): BTCUSDT.BINANCE, which
# the service also has derived bars for; ZZZ.XNAS, an equity with 1m bars and a test licence; catalog "other" (no
# provenance records at all): QQQUSDT.TEST, an instrument with no data.
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
NPY = os.environ.get("NAUTILUS_PY", os.path.expanduser("~/vms/clipper-0b/nautilus-venv/bin/python"))
BUILD = r"""
import sys
sys.path.insert(0, sys.argv[1])
from nautilus_trader.model import (AggressorSide, Bar, BarType, Currency, CurrencyPair, Equity, InstrumentId, Price,
                                   Quantity, Symbol, TradeId, TradeTick)
from nautilus_trader.persistence import ParquetDataCatalog
from clipper_spike import catalog_provenance as cp
def pair(s, base, quote):
    return CurrencyPair(InstrumentId.from_str(s), Symbol(s.split(".")[0]), Currency.from_str(base),
                        Currency.from_str(quote), 2, 5, Price(0.01, 2), Quantity(0.00001, 5), 0, 0)
cat = ParquetDataCatalog(sys.argv[2])
btc = InstrumentId.from_str("BTCUSDT.BINANCE")
cat.write_instruments([pair("BTCUSDT.BINANCE", "BTC", "USDT"),
                       Equity(InstrumentId.from_str("ZZZ.XNAS"), Symbol("ZZZ"), Currency.from_str("USD"), 2,
                              Price(0.01, 2), 0, 0)])
T0 = 1_796_000_000_000_000_000
cat.write_trade_ticks([TradeTick(btc, Price(100 + i, 2), Quantity(0.001, 5), AggressorSide.BUY, TradeId(str(i)),
                                 T0 + i * 1_000_000_000, T0 + i * 1_000_000_000) for i in range(10)])
bt = BarType.from_str("ZZZ.XNAS-1-MINUTE-LAST-EXTERNAL")
cat.write_bars([Bar(bt, Price(1, 2), Price(2, 2), Price(1, 2), Price(2, 2), Quantity(5, 0), T0 + i * 60_000_000_000,
                    T0 + i * 60_000_000_000) for i in range(1, 4)])
cp.write(sys.argv[2], "trades", "BTCUSDT.BINANCE", {"provider": "Binance public data (test record)",
         "licence": "CC BY-NC-SA 4.0", "plan": "public bulk files (no account)", "retrieved": "2026-12-20",
         "real_market_data": True})
cp.write(sys.argv[2], "bars", "ZZZ.XNAS", {"provider": "test vendor", "licence": "Massive-style subscription (test)",
         "plan": "Basic", "retrieved": "2026-12-01", "real_market_data": True})
ParquetDataCatalog(sys.argv[3]).write_instruments([pair("QQQUSDT.TEST", "ETH", "USDT")])
"""
if not os.path.exists(NPY):
    check(f"NautilusTrader environment at {NPY} (set NAUTILUS_PY)", False)
else:
    for d in ("catalog", "other"):
        os.makedirs(os.path.join(tmp, d))
    r = subprocess.run([NPY, "-I", "-c", BUILD, SRC, os.path.join(tmp, "catalog"), os.path.join(tmp, "other")],
                       capture_output=True, text=True, timeout=300)
    check("tiny catalogs written by NautilusTrader", r.returncode == 0, r.stderr[-1500:])
    if r.returncode:
        sys.exit(1)
    from clipper_spike import catalog_instruments as ci
    check("catalogs found under the data root, with or without provenance records",
          [os.path.basename(c) for c in ci.catalogs_under(tmp)] == ["catalog", "other"], ci.catalogs_under(tmp))
    inst = {i["instrument_id"]: i for i in ci.all_instruments(tmp)}
    check("instruments read from the on-disk layout (no Nautilus in this process)",
          sorted(inst) == ["BTCUSDT.BINANCE", "QQQUSDT.TEST", "ZZZ.XNAS"] and "nautilus_trader" not in sys.modules, sorted(inst))
    check("instrument class and kind", (inst["ZZZ.XNAS"]["instrument_class"], inst["ZZZ.XNAS"]["kind"]) == ("equity", "equity")
          and inst["BTCUSDT.BINANCE"]["kind"] == "crypto", inst["ZZZ.XNAS"])
    tr = inst["BTCUSDT.BINANCE"]["datasets"].get("trades", {})
    check("datasets and their span from the file names", tr == {"files": 1, "first": "2026-11-30T00:53:20Z",
          "last": "2026-11-30T00:53:29Z"} and list(inst["ZZZ.XNAS"]["datasets"]) == ["bars:1-MINUTE-LAST-EXTERNAL"]
          and inst["QQQUSDT.TEST"]["datasets"] == {}, inst["BTCUSDT.BINANCE"]["datasets"])
    e = {(x["symbol"], x.get("instrument_id")): x for x in sy.entries()}
    btc, zzz, qqq = e[("BTCUSDT", "BTCUSDT.BINANCE")], e[("ZZZ", "ZZZ.XNAS")], e[("QQQUSDT", "QQQUSDT.TEST")]
    check("a catalog instrument the service charts is one entry with both sources, catalog provenance winning",
          sum(1 for k in e if k[0] == "BTCUSDT") == 1 and btc["sources"] == ["derived bars", "Nautilus catalog"]
          and btc["chartable"] and btc["provider"] == "Binance public data (test record)" and btc["bars"]["1m"] == 1440
          and btc["catalog"] == "catalog" and "trades" in btc["datasets"], btc)
    check("catalog-only instruments: listed, not chartable, provenance from the record",
          not zzz["chartable"] and zzz["bars"] == {} and zzz["sources"] == ["Nautilus catalog"]
          and zzz["licence"] == "Massive-style subscription (test)" and zzz["provider"] == "test vendor"
          and zzz["description"] == "ZZZ, equity, XNAS" and zzz["venue"] == "XNAS", zzz)
    check("no provenance record: provider and licence unknown, not made up", qqq["provider"] is None
          and qqq["licence"] is None and qqq["provenance"] == [] and qqq["description"] == "QQQ / USDT currency pair, TEST", qqq)
    check("the catalog is named, not its path", all("/" not in (x.get("catalog") or "") for x in e.values()))
    check("search by symbol finds the catalog equity", [x["instrument_id"] for x in sy.search("zzz")["results"]] == ["ZZZ.XNAS"]
          and sy.search("zzz")["results"][0]["match"] == "exact")
    check("search by instrument id", [x["symbol"] for x in sy.search("xnas")["results"]] == ["ZZZ"])
    check("kind filter covers catalog kinds", [x["symbol"] for x in sy.search("", kind="equity")["results"]] == ["ZZZ"]
          and [x["symbol"] for x in sy.search("", kind="crypto")["results"]] == ["BTCUSDT", "ETHBTC", "QQQUSDT"])
    check("chartable symbols rank before catalog-only ones in the same rank",
          [x["symbol"] for x in sy.search("usdt")["results"]][:2] == ["BTCUSDT", "QQQUSDT"], sy.search("usdt"))
    # a directory that is not an instrument (no venue) and a stray file are ignored
    os.makedirs(os.path.join(tmp, "other", "data", "equity", "notaninstrument"))
    open(os.path.join(tmp, "other", "data", "equity", "README"), "w").close()
    check("stray directories and files ignored", sorted(i["instrument_id"] for i in ci.all_instruments(tmp))
          == ["BTCUSDT.BINANCE", "QQQUSDT.TEST", "ZZZ.XNAS"])
    check("no catalog configured: no catalog entries", ci.all_instruments("") == [] and ci.all_instruments(os.path.join(tmp, "nope")) == [])
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
