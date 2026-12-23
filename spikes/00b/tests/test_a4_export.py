"""Draft issue A4: the use check on every route that hands out data, and the purge with confirmation.
Run: dev-venv/bin/python -I tests/test_a4_export.py (needs fastapi/httpx: the service's environment).

Temp directories only: a made-up data root (CLIPPER_REAL_DATA) and state dir. The test case is the
Massive-style rule: use allowed while licensed, nothing once the licence ended, files deleted within 30 days.
  MASSV  licence ended 2026-11-15 (delete by 2026-12-15); provenance in a catalog record, plus derived bars,
         a backtest file and catalog data
  MASSL  same licence, still running (ends 2099): personal yes; share, publish, commercial no
  TESTUSDT  Binance-like (CC BY-NC-SA, D39): must survive the purge untouched
"""
import contextlib
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="a4-export-")
root = os.path.join(tmp, "data")
outside = os.path.join(tmp, "outside")
os.makedirs(root); os.makedirs(outside)
os.environ["CLIPPER_REAL_DATA"] = root
os.environ["XDG_STATE_HOME"] = os.path.join(tmp, "state")
os.environ["XDG_CONFIG_HOME"] = os.path.join(tmp, "config")
sys.path.insert(0, os.path.join(HERE, "..", "src"))

day = 1796000000 - 1796000000 % 86400
cols = {k: [] for k in ("t", "o", "h", "l", "c", "v", "buy", "sell", "trades")}
for i in range(1440):
    px = 100 + (i % 37) * 0.25
    for k, v in zip(cols, (day + 60 * i, px, px + 1, px - 1, px + 0.5, 2, 1, 1, 3)):
        cols[k].append(v)


def derived(sym, prov, where=root):
    path = os.path.join(where, f"{sym}-derived-1m.json")
    with open(path, "w") as f:
        json.dump({"symbol": sym, "bar_seconds": 60, "columns": cols, "provenance": prov}, f)
    return path


MASSIVE = "Massive-style subscription (test)"
derived("TESTUSDT", {"provider": "Binance public data (data.binance.vision)", "licence": "CC BY-NC-SA 4.0",
                     "attribution": "Data: Binance Vision", "real_market_data": True, "instrument_id": "TESTUSDT.BINANCE"})
derived("MASSV", {"provider": "test vendor", "licence": "unknown until the catalog says", "real_market_data": True,
                  "attribution": "Data: test vendor", "instrument_id": "MASSV.XNAS"})
derived("MASSL", {"provider": "test vendor", "licence": MASSIVE, "plan": "Basic", "retrieved": "2026-12-01",
                  "licence_ends": "2099-01-01", "real_market_data": True, "attribution": "Data: test vendor"})
with open(os.path.join(root, "MASSV-backtest.json"), "w") as f:
    json.dump({"note": "made-up"}, f)
with open(os.path.join(root, "notes.txt"), "w") as f:
    f.write("not a dataset; must survive\n")
from clipper_spike import catalog_provenance as cp  # noqa: E402
cat = os.path.join(root, "catalog")
ddir = cp.data_dir(cat, "trades", "MASSV.XNAS")
os.makedirs(ddir)
with open(os.path.join(ddir, "part-0.parquet"), "wb") as f:
    f.write(b"made-up")
os.makedirs(cp.data_dir(cat, "trades", "TESTUSDT.BINANCE"))
cp.write(cat, "trades", "MASSV.XNAS", {"provider": "test vendor (Massive-style terms)", "licence": MASSIVE,
                                        "plan": "Basic", "retrieved": "2026-10-01", "licence_ends": "2026-11-15"})

from fastapi.testclient import TestClient  # noqa: E402
from clipper_spike import cli, datasets as ds, fixtures, service  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))


# ---- records: the catalog's record is the dataset's
recs = {r["id"]: r for r in ds.records()}
v = recs.get("real-massv", {})
check("catalog record supplies licence, plan, retrieval and end", v.get("licence") == MASSIVE and v.get("plan") == "Basic"
      and v.get("retrieved") == "2026-10-01" and v.get("retrieved_from") == "provenance" and v.get("expires") == "2026-11-15", v)
check("30-day rule: delete by 30 days after the licence ends", v.get("purge_by") == "2026-12-15", v)
check("dataset files: derived bars, backtest, catalog data and its record",
      set(v.get("files", [])) == {os.path.join(root, "MASSV-derived-1m.json"), os.path.join(root, "MASSV-backtest.json"),
                                  ddir, cp.record_path(cat, "trades", "MASSV.XNAS")}, v.get("files"))
import datetime as dt  # noqa: E402
check("use allowed while licensed (2026-11-15), refused the day after",
      ds.export_check(v, "personal", dt.date(2026, 11, 15))["allowed"]
      and not ds.export_check(v, "personal", dt.date(2026, 11, 16))["allowed"])
c = ds.export_check(recs["real-massl"], "personal")
check("running Massive-style licence: personal allowed", c["allowed"] and c["conditions"] == ["personal, non-business use"], c)
check("running Massive-style licence: share, publish, commercial refused",
      not any(ds.export_check(recs["real-massl"], p)["allowed"] for p in ("share", "publish", "commercial")))
odd = {"id": "x", "licence": "Vendor EULA", "expires": "2026-01-01"}
check("unknown licence that ended: personal refused too", not ds.export_check(odd, "personal")["allowed"])

# ---- every route that hands out a symbol's data
native, web = TestClient(service.native), TestClient(service.web)


class FakeCreds:                                       # the service's credentials, stubbed: one MCP grant "test"
    expected_origins = ["clipper://localhost"]

    def check_grant(self, token):
        return {"principal": "mcp:test", "scopes": ["market:read", "workspace:read"]} if token == "test" else None


service.creds = FakeCreds()
service._expected_host = lambda: "testserver"
service._web_auth = lambda request: ({"scopes": ["workspace:read"]}, None)     # the page's bearer, stubbed
MCP = {"X-Clipper-Grant": "test"}
Q = {"timeframe": "1m", "count": 10, "spec": "sma:5"}


def get(client, path, symbol, headers=None, **kw):
    return client.get(path, params={**Q, "symbol": symbol, **kw}, headers=headers or {})


DATA_ROUTES = {(native, "/v1/market/bars"), (native, "/v1/market/indicators"), (native, "/v1/market/trades"),
               (web, "/v1/bars"), (web, "/v1/indicators"), (web, "/v1/trades"),
               (native, "/v1/market/replay/ticks"), (web, "/v1/replay/ticks"),          # F2: replay's trades
               (native, "/v1/market/replay/provisional"), (web, "/v1/replay/provisional"),  # F2: the forming bar's values
               (native, "/v1/market/replay/at"), (web, "/v1/replay/at")}                # F2: the bar a clock is in
PROV = {"end": 5, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}
EXTRA = {"/v1/market/replay/provisional": PROV, "/v1/replay/provisional": PROV,
         "/v1/market/replay/at": {"t": 1796000000}, "/v1/replay/at": {"t": 1796000000}}
EXEMPT = {"/v1/workspace/drawings": "the user's own drawings, not vendor data",
          "/v1/datasets/check": "the use check itself"}
found = set()
for client, app in ((native, service.native), (web, service.web)):
    for r in app.routes:
        dep = getattr(r, "dependant", None)
        if dep and "GET" in getattr(r, "methods", set()) and "symbol" in [q.name for q in dep.query_params]:
            found.add((client, r.path))
check("inventory: every GET route taking a symbol is a checked data route or exempt with a reason",
      {p for c, p in found} - {p for c, p in DATA_ROUTES} <= set(EXEMPT) and DATA_ROUTES <= found,
      sorted(p for c, p in found))
for client, path in sorted(DATA_ROUTES, key=lambda x: x[1]):
    who = "native" if client is native else "web"
    ex = EXTRA.get(path, {})
    r = get(client, path, "MASSV", **ex)
    b = r.json()
    check(f"{who} {path}: ended licence refused (451) with the reason", r.status_code == 451
          and b.get("error") == "licence_refused" and any("licence ended 2026-11-15" in x for x in b.get("reasons", [])), b)
    check(f"{who} {path}: licensed data still served", get(client, path, "MASSL", **ex).status_code == 200
          and get(client, path, "SYNA", **ex).status_code == 200)
for path in ("/v1/market/bars", "/v1/market/indicators", "/v1/market/trades"):
    r = get(native, path, "MASSL", purpose="publish")
    check(f"native {path} purpose=publish: refused by the licence terms", r.status_code == 451
          and any("does not allow publishing" in x for x in r.json()["reasons"]), r.json())
    r = get(native, path, "TESTUSDT", headers=MCP, purpose="commercial")
    check(f"MCP {path} purpose=commercial on Binance data: refused by licence and D39", r.status_code == 451
          and any(x.startswith("D39") for x in r.json()["reasons"]), r.json())
    check(f"MCP {path}: ended licence refused for an agent too", get(native, path, "MASSV", headers=MCP).status_code == 451)
    check(f"native {path}: unknown purpose is a 400", get(native, path, "SYNA", purpose="resell").status_code == 400)
r = native.post("/v1/jobs", json={"kind": "backtest", "spec": {"symbol": "MASSV", "timeframe": "1m", "bars": 200}})
check("backtest job on an ended dataset refused before it starts", r.status_code == 451, r.json())

# MCP tools pass the purpose through (the tools live inside mcp_stub.main; checked at the source)
src = open(os.path.join(HERE, "..", "src", "clipper_spike", "mcp_stub.py")).read()
check("MCP get_bars, get_indicators, get_backtest_trades, get_replay_ticks take and pass purpose",
      all(f"def {t}(" in src for t in ("get_bars", "get_indicators", "get_backtest_trades", "get_replay_ticks"))
      and src.count("purpose=purpose)") == 4 and src.count('purpose: str = "personal"') == 4)


def run_cli(*argv):
    """The real CLI parser and command code, with its socket call answered by the service app in-process."""
    def fake(method, path, body=None, headers=None, timeout=30, **kw):
        r = native.request(method, path, json=body, headers=headers or {})
        return r.status_code, r.json()
    cli.native_request = fake
    sys.argv = ["clipper", *argv]
    o, e = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        code = cli.main()
    return code, o.getvalue(), e.getvalue()


code, o, _ = run_cli("market", "bars", "MASSL", "1m", "--count", "5", "--purpose", "publish")
check("CLI market bars --purpose publish: refused, non-zero exit", code != 0 and "licence_refused" in o, (code, o))
check("CLI market bars (personal): served", run_cli("market", "bars", "MASSL", "1m", "--count", "5")[0] == 0)

# ---- purge
def exists_all():
    return {p: os.path.lexists(p) for p in v["files"] + [os.path.join(root, f) for f in
            ("TESTUSDT-derived-1m.json", "MASSL-derived-1m.json", "notes.txt")] + [cp.data_dir(cat, "trades", "TESTUSDT.BINANCE")]}


before = exists_all()
# a dataset whose file lies outside the data root (symlink) stops the whole purge before anything goes
target = derived("ENDX", {"provider": "x", "licence": MASSIVE, "plan": None, "retrieved": "2026-01-01",
                          "licence_ends": "2026-02-01", "real_market_data": True}, where=outside)
os.symlink(target, os.path.join(root, "ENDX-derived-1m.json"))
ds.realdata._load.cache_clear()
plan = ds.purge_plan()
r = ds.purge(plan["plan_id"])
check("purge refuses a file outside the data root, deletes nothing", r.get("error") == "outside_data_root"
      and exists_all() == before and os.path.exists(target), r.get("error"))
os.remove(os.path.join(root, "ENDX-derived-1m.json"))
ds._forget(["ENDX"])

code, o, e = run_cli("data", "purge")
plan = json.loads(o)["body"]                           # the CLI prints {"http_status", "body"}
check("CLI data purge: shows the plan (MASSV only), deletes nothing, says how to confirm",
      code == 0 and plan["dry_run"] and [x["id"] for x in plan["datasets"]] == ["real-massv"]
      and plan["datasets"][0]["purge_by"] == "2026-12-15" and f"--confirm {plan['plan_id']}" in e
      and exists_all() == before, (code, plan, e))
code, o, _ = run_cli("data", "purge", "--confirm", "000000000000")
check("CLI data purge with a wrong plan id: refused, nothing deleted", code != 0 and "confirm_mismatch" in o
      and exists_all() == before, (code, o[:200]))
r = native.post("/v1/datasets/purge", json={"confirm": plan["plan_id"]}, headers=MCP)
check("an MCP grant cannot purge", r.status_code == 403 and r.json()["error"] == "human_only" and exists_all() == before)
code, o, _ = run_cli("data", "purge", "--confirm", plan["plan_id"])
done = json.loads(o)["body"] if o.strip().startswith("{") else {}
after = exists_all()
check("CLI data purge --confirm: deletes exactly the listed dataset's files", code == 0 and done.get("purged")
      and all(not after[p] for p in v["files"]) and all(after[p] for p in after if p not in v["files"]), (code, after))
log = [json.loads(x) for x in open(ds.purge_log()).read().splitlines()]
check("purge recorded: started, then done with the files and the licence", [x["event"] for x in log] ==
      ["purge_started", "purge_done"] and log[1]["datasets"][0]["id"] == "real-massv"
      and log[1]["datasets"][0]["licence"] == MASSIVE and sorted(log[1]["deleted"]) == sorted(v["files"]), log)
lst = native.get("/v1/datasets").json()
check("after the purge: dataset gone from the list, purge listed, plan empty",
      "real-massv" not in [x["id"] for x in lst["datasets"]] and lst["purges"][-1]["plan_id"] == plan["plan_id"]
      and lst["purge_plan"]["datasets"] == [], lst["purge_plan"])
check("after the purge: the service no longer serves the symbol", get(native, "/v1/market/bars", "MASSV").status_code == 404
      and get(native, "/v1/market/bars", "MASSL").status_code == 200)
check("a second confirm has nothing to purge", run_cli("data", "purge", "--confirm", plan["plan_id"])[0] != 0)
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
