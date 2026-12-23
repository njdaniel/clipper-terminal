"""Draft issue A4: provenance stored in a NautilusTrader ParquetDataCatalog, and a purge of one dataset in it.
Run: dev-venv/bin/python -I tests/test_a4_catalog.py. The Nautilus steps run in the stock NautilusTrader 2.0.0rc9
environment (NAUTILUS_PY, default ~/vms/clipper-0b/nautilus-venv/bin/python), isolated with -I.

A small catalog built from made-up fixture ticks in a temp dir (never real data): two instruments, two files each.
  AAAUSDT.TEST  Massive-style licence that ended 2026-11-15: listed for purge, purged
  BBBUSDT.TEST  same licence, running: must survive and still read back from the catalog
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
NPY = os.environ.get("NAUTILUS_PY", os.path.expanduser("~/vms/clipper-0b/nautilus-venv/bin/python"))
tmp = tempfile.mkdtemp(prefix="a4-catalog-")
root = os.path.join(tmp, "data")
cat = os.path.join(root, "catalog")
os.makedirs(cat)
os.environ["CLIPPER_REAL_DATA"] = root
os.environ["XDG_STATE_HOME"] = os.path.join(tmp, "state")
sys.path.insert(0, SRC)
from clipper_spike import catalog_provenance as cp, datasets as ds  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))


NAUTILUS = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from nautilus_trader.model import (AggressorSide, Currency, CurrencyPair, InstrumentId, Price, Quantity, Symbol,
                                   TradeId, TradeTick)
from nautilus_trader.persistence import ParquetDataCatalog
from clipper_spike import catalog_provenance as cp
cat, step = ParquetDataCatalog(sys.argv[2]), sys.argv[3]
IIDS = ("AAAUSDT.TEST", "BBBUSDT.TEST")
def inst(s):
    return CurrencyPair(InstrumentId.from_str(s), Symbol(s.split(".")[0]), Currency.from_str(s[:3]),
                        Currency.from_str("USDT"), 2, 5, Price(0.01, 2), Quantity(0.00001, 5), 0, 0)
def ticks(iid, t0, n):
    return [TradeTick(InstrumentId.from_str(iid), Price(100 + i / 100, 2), Quantity(0.001, 5),
                      AggressorSide.BUY if i % 2 else AggressorSide.SELL, TradeId(str(t0 + i)), t0 + i, t0 + i)
            for i in range(n)]
def count(iid):
    try:
        return len(cat.query_trade_ticks([iid]))
    except Exception as e:                      # noqa: BLE001
        return f"error: {e}"
out = {}
if step == "build":
    cat.write_instruments([inst(i) for i in IIDS])
    for iid in IIDS:
        cat.write_trade_ticks(ticks(iid, 1_000, 50)); cat.write_trade_ticks(ticks(iid, 1_050, 50))
    terms = {"provider": "test vendor (Massive-style terms)", "licence": "Massive-style subscription (test)",
             "plan": "Basic", "retrieved": "2026-10-01", "real_market_data": True}
    cp.write(sys.argv[2], "trades", IIDS[0], {**terms, "licence_ends": "2026-11-15"})
    cp.write(sys.argv[2], "trades", IIDS[1], {**terms, "licence_ends": "2099-01-01"})
    before = {e["instrument_id"]: e["record"] for e in cp.read_all(sys.argv[2])}
    cat.consolidate_catalog()                   # Nautilus rewrites the data files: the records must not change
    out["records_unchanged_by_consolidate"] = before == {e["instrument_id"]: e["record"] for e in cp.read_all(sys.argv[2])}
    import os
    out["files_after_consolidate"] = {i: sorted(os.listdir(cp.data_dir(sys.argv[2], "trades", i))) for i in IIDS}
out["counts"] = {i: count(i) for i in IIDS}
out["data_types"] = sorted(str(x) for x in cat.list_data_types())
print(json.dumps(out))
'''


def nautilus(step):
    r = subprocess.run([NPY, "-I", "-c", NAUTILUS, SRC, cat, step], capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise SystemExit(f"nautilus step {step} failed:\n{r.stderr[-2000:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


if not os.path.exists(NPY):
    print(f"SKIP: no NautilusTrader environment at {NPY} (set NAUTILUS_PY)")
    sys.exit(1)
b = nautilus("build")
check("catalog built from fixture ticks; 100 ticks each read back", b["counts"] == {"AAAUSDT.TEST": 100, "BBBUSDT.TEST": 100}, b)
check("consolidate_catalog rewrote the data files (one file each now)",
      all(len(v) == 1 for v in b["files_after_consolidate"].values()), b["files_after_consolidate"])
check("provenance records unchanged by Nautilus's rewrite", b["records_unchanged_by_consolidate"], b)
check("Nautilus does not see the provenance as data", b["data_types"] == ["CurrencyPair", "TradeTick"], b["data_types"])
check("record sits beside the data: <catalog>/clipper-provenance/trades/<instrument>.json",
      os.path.exists(os.path.join(cat, "clipper-provenance", "trades", "AAAUSDT.TEST.json")))

try:
    cp.write(cat, "trades", "X.TEST", {"provider": "p", "licence": "l"})
    check("a record without plan and retrieval date is refused", False)
except ValueError as e:
    check("a record without plan and retrieval date is refused", "plan" in str(e) and "retrieved" in str(e), e)
try:
    cp.write(cat, "trades", "../../escape", {"provider": "p", "licence": "l", "plan": None, "retrieved": "2026-01-01"})
    check("a path-like instrument id is refused", False)
except ValueError:
    check("a path-like instrument id is refused", True)

recs = {r["id"]: r for r in ds.records()}
a, bb = recs.get("catalog-trades-aaausdt.test", {}), recs.get("catalog-trades-bbbusdt.test", {})
check("the service lists each catalog dataset from its record (no Nautilus in its environment)",
      a.get("licence") == "Massive-style subscription (test)" and a.get("plan") == "Basic"
      and a.get("retrieved") == "2026-10-01" and a.get("purge_by") == "2026-12-15" and bb.get("expires") == "2099-01-01", recs)
plan = ds.purge_plan(dt.date(2026, 12, 23))
check("purge plan: only the ended dataset, its data directory and record",
      [x["id"] for x in plan["datasets"]] == ["catalog-trades-aaausdt.test"]
      and set(plan["datasets"][0]["files"]) == {cp.data_dir(cat, "trades", "AAAUSDT.TEST"),
                                                cp.record_path(cat, "trades", "AAAUSDT.TEST")}
      and plan["datasets"][0]["overdue"], plan)
check("purge without the plan id deletes nothing", ds.purge(None, dt.date(2026, 12, 23)).get("error") == "confirm_mismatch"
      and os.path.isdir(cp.data_dir(cat, "trades", "AAAUSDT.TEST")))
r = ds.purge(plan["plan_id"], dt.date(2026, 12, 23))
check("purge with the plan id deletes the dataset", r.get("purged") and not os.path.exists(cp.data_dir(cat, "trades", "AAAUSDT.TEST"))
      and not os.path.exists(cp.record_path(cat, "trades", "AAAUSDT.TEST")), r)
after = nautilus("query")
check("after the purge the catalog still reads: the other dataset intact, the purged one empty",
      after["counts"] == {"AAAUSDT.TEST": 0, "BBBUSDT.TEST": 100}, after)
check("the other dataset's record is intact", os.path.exists(cp.record_path(cat, "trades", "BBBUSDT.TEST"))
      and [x["id"] for x in ds.records() if x["id"].startswith("catalog-")] == ["catalog-trades-bbbusdt.test"])
log = [json.loads(x) for x in open(ds.purge_log()).read().splitlines()]
check("purge recorded", log[-1]["event"] == "purge_done" and log[-1]["datasets"][0]["id"] == "catalog-trades-aaausdt.test")
print(f"after purge: counts {after['counts']}")
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
