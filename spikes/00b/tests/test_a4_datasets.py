"""Draft issue A4 (part): dataset licence records and export checks. Run: python -I tests/test_a4_datasets.py
Uses a temporary CLIPPER_REAL_DATA with a tiny made-up derived file (not real data)."""
import datetime as dt, json, os, sys, tempfile
tmp = tempfile.mkdtemp()
day = 1796000000 - 1796000000 % 86400
cols = {k: [] for k in ("t", "o", "h", "l", "c", "v", "buy", "sell", "trades")}
for i in range(1440):
    for k, v in zip(cols, (day + 60 * i, 1, 1, 1, 1, 2, 1, 1, 3)):
        cols[k].append(v)
def write(sym, prov):
    with open(os.path.join(tmp, f"{sym}-derived-1m.json"), "w") as f:
        json.dump({"symbol": sym, "bar_seconds": 60, "columns": cols, "provenance": prov}, f)
write("TESTUSDT", {"provider": "Binance public data (data.binance.vision)", "licence": "CC BY-NC-SA 4.0",
                   "attribution": "Data: Binance Vision", "real_market_data": True})
write("ENDED", {"provider": "Some vendor", "licence": "CC BY-NC-SA 4.0", "real_market_data": True,
                "licence_ends": "2026-01-31", "retrieved": "2025-12-01"})
write("ODD", {"provider": "Other", "licence": "Vendor EULA 3", "real_market_data": True})
os.environ["CLIPPER_REAL_DATA"] = tmp
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from clipper_spike import datasets as ds

results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))

recs = {r["id"]: r for r in ds.records()}
check("records: synthetic plus one per real file", set(recs) == {"synthetic-fixtures", "real-testusdt", "real-ended", "real-odd"}, list(recs))
check("synthetic covers the fixtures, not the real symbols", "SYNA" in recs["synthetic-fixtures"]["symbols"]
      and "TESTUSDT" not in recs["synthetic-fixtures"]["symbols"])
r = recs["real-testusdt"]
check("retrieval date falls back to the file's time, and says so", r["retrieved_from"] == "file time" and r["retrieved"], r)
check("retrieval date from provenance when given", recs["real-ended"]["retrieved"] == "2025-12-01"
      and recs["real-ended"]["retrieved_from"] == "provenance")
check("for_symbol", ds.for_symbol("TESTUSDT")["id"] == "real-testusdt" and ds.for_symbol("SYNA")["id"] == "synthetic-fixtures")
c = ds.export_check(r, "personal")
check("Binance: personal use allowed, with conditions", c["allowed"] and "attribution" in c["conditions"], c)
c = ds.export_check(r, "commercial")
check("Binance: commercial refused by licence and by D39", not c["allowed"]
      and any("commercial" in x for x in c["reasons"]) and any(x.startswith("D39") for x in c["reasons"]), c)
c = ds.export_check(r, "publish")
check("Binance: publishing refused by D39 although the licence would allow it", not c["allowed"]
      and c["reasons"] == ["D39: development data only; never committed or published (D39)"], c)
c = ds.export_check(r, "share")
check("Binance: private sharing allowed with the licence's conditions", c["allowed"] and "same licence for derived data" in c["conditions"], c)
check("synthetic: publishing allowed", ds.export_check(recs["synthetic-fixtures"], "publish")["allowed"])
c = ds.export_check(recs["real-odd"], "share")
check("unknown licence: only personal use", not c["allowed"] and ds.export_check(recs["real-odd"], "personal")["allowed"], c)
c = ds.export_check(recs["real-ended"], "personal")
check("ended licence: nothing allowed", not c["allowed"] and any("ended" in x for x in c["reasons"]), c)
check("bad purpose", ds.export_check(r, "resell").get("error") == "bad_purpose")
p = ds.purge_plan(dt.date(2026, 12, 22))
check("purge plan lists only the ended dataset and deletes nothing", p["dry_run"] and [x["id"] for x in p["datasets"]] == ["real-ended"]
      and os.path.exists(p["datasets"][0]["files"][0]), p)
check("before the end date nothing to purge", ds.purge_plan(dt.date(2026, 1, 1))["datasets"] == [])
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
