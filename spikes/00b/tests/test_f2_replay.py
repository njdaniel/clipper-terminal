"""Draft issue F2: tick replay. The trades endpoint (replay.py) and no look-ahead in what replay reads.

    dev-venv/bin/python -I spikes/00b/tests/test_f2_replay.py      (needs fastapi/httpx for the route checks)

Uses a temporary CLIPPER_REAL_DATA holding a made-up derived file and a made-up tick file (not real data).
"""
import json
import os
import random
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="f2-replay-")
os.environ["CLIPPER_REAL_DATA"] = tmp
os.environ["XDG_STATE_HOME"] = os.path.join(tmp, "state")
os.environ["XDG_CONFIG_HOME"] = os.path.join(tmp, "config")

# A made-up real symbol: two UTC days of 1m bars, a few trades in most minutes (none in some), built bar by bar
# from the trades the way spikes/00c/realdata/binance_import.py builds them, and the trades in a tick file.
day = 1796000000 - 1796000000 % 86400
rng = random.Random(7)
cols = {k: [] for k in ("t", "o", "h", "l", "c", "v", "buy", "sell", "trades")}
recs, px = [], 1_000_000                                       # price * 100
for m in range(2 * 1440):
    t0 = day + 60 * m
    n = 0 if m % 97 == 5 else rng.randint(1, 6)
    ps, qs, bq = [], 0, 0
    for k in range(n):
        px += rng.randint(-50, 50)
        q = rng.randint(1, 300_000)                            # size * 100000
        side = 1 if rng.random() < 0.5 else -1
        ts = (t0 * 1_000_000 + k * (59_000_000 // n) + 1000) * 1000      # ns, on whole microseconds
        recs.append((ts, px, q, side))
        ps.append(px); qs += q; bq += q if side > 0 else 0
    if not ps:
        ps = [cols["c"][-1] * 100 if cols["c"] else px]
    cols["t"].append(t0); cols["o"].append(ps[0] / 100); cols["h"].append(max(ps) / 100); cols["l"].append(min(ps) / 100)
    cols["c"].append(ps[-1] / 100); cols["v"].append(qs / 100000); cols["buy"].append(bq / 100000)
    cols["sell"].append((qs - bq) / 100000); cols["trades"].append(n)
prov = {"provider": "test", "licence": "CC BY-NC-SA 4.0", "attribution": "test", "real_market_data": True,
        "built_from": "made-up trades (test)"}
with open(os.path.join(tmp, "TESTUSDT-derived-1m.json"), "w") as f:
    json.dump({"symbol": "TESTUSDT", "bar_seconds": 60, "columns": cols, "provenance": prov}, f)
with open(os.path.join(tmp, "NOTICKS-derived-1m.json"), "w") as f:
    json.dump({"symbol": "NOTICKS", "bar_seconds": 60, "columns": cols, "provenance": prov}, f)
REC = struct.Struct("<qqqb")
with open(os.path.join(tmp, "TESTUSDT-ticks.bin"), "wb") as f:
    for r in recs:
        f.write(REC.pack(*r))
with open(os.path.join(tmp, "TESTUSDT-ticks.json"), "w") as f:
    json.dump({"record": "<qqqb", "count": len(recs), "price_scale": 100, "size_scale": 100000}, f)

sys.path.insert(0, os.path.join(HERE, "..", "src"))
from clipper_spike import fixtures, indicators, replay, tape  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {str(detail)[:400]}"))


def raises(f, exc=replay.ReplayError):
    try:
        f()
    except exc:
        return True
    return False


def window(sym, tf, start, end, limit=replay.MAX_TICKS):
    """Every trade of a window, paging with the cursor; returns (ticks as tuples, batches, last response)."""
    out, cur, n = [], None, 0
    while True:
        r = replay.ticks(sym, tf, start, end, cur, limit)
        n += 1
        out += list(zip(*(r["ticks"][k] for k in ("t", "p", "s", "side", "b"))))
        cur = r["next"]
        if cur is None:
            return out, n, r


# ---------------------------------------------------------------- synthetic: ticks rebuild the bars and the delta
for sym, tf, nb in (("SYNA", "1m", 120), ("SYNA", "5m", 60), ("SYNM", "15m", 20), ("SYNU", "1h", 40), ("SYNU", "1d", 4),
                    ("SYNB", "1h", 30)):
    t, o, h, l, c, v = fixtures.series(sym, tf)
    n = len(t)
    bad = []
    for i in range(n - nb, n):
        b = replay.bar_from_ticks(sym, tf, i)
        want = (o[i], h[i], l[i], c[i], v[i])
        if b is None and v[i] == 0:
            continue
        if b is None or (b["o"], b["h"], b["l"], b["c"], b["v"]) != want:
            bad.append((i, b, want))
    check(f"{sym} {tf}: each of the last {nb} bars built from its trades is the bar (OHLCV)", not bad, bad[:2])
    d = indicators.indicators(sym, tf, nb, None, "vdelta")["indicators"][0]["lines"]["delta"]
    got = []
    for i in range(n - nb, n):
        b = replay.bar_from_ticks(sym, tf, i)
        got.append(float(b["buy"] - b["sell"]) if b else 0.0)
    check(f"{sym} {tf}: buy minus sell from the trades is the vdelta indicator", got == d,
          [(x, y) for x, y in zip(got, d) if x != y][:3])

t = fixtures.series("SYNA", "1m")[0]
a, z = t[-50], t[-40]
ticks1, nb1, r1 = window("SYNA", "1m", a, z)
ticks7, nb7, _ = window("SYNA", "1m", a, z, limit=7)
check("bounded batches: paging by 7 gives the same trades as one batch", ticks7 == ticks1 and nb7 > 1 and nb1 == 1,
      (len(ticks7), len(ticks1), nb7))
check("every batch holds at most its limit", all(replay.ticks("SYNA", "1m", a, z, None, 7)["count"] <= 7 for _ in [0]))
check("trades inside the window, in time order", all(a <= x[0] < z for x in ticks1)
      and all(p[0] <= q[0] for p, q in zip(ticks1, ticks1[1:])), ticks1[:2])
check("each trade names its chart bar", all(t[x[4]] <= x[0] < t[x[4]] + 60 for x in ticks1))
check("bar_times maps those bars to their times", [x[:2] for x in r1["bar_times"]] == [[i, t[i]] for i in sorted({x[4] for x in ticks1})])
su = fixtures.series("SYNU", "5m")[0]
mk = fixtures.session_marks("SYNU", "5m", len(su) - 400, len(su))
allbt = []
cur_ = None
while True:
    r_ = replay.ticks("SYNU", "5m", su[-400], su[-1] + 300, cur_, replay.MAX_TICKS)
    allbt += r_["bar_times"]; cur_ = r_["next"]
    if cur_ is None:
        break
check("bar_times carry each bar's session start and extended-hours flag (D5), as the bars route marks them",
      {x[0] - (len(su) - 400) for x in allbt if x[2]} == set(mk["breaks"]) and {x[0] - (len(su) - 400) for x in allbt if x[3]}
      == set(mk["extended"]) and mk["breaks"] and mk["extended"], (len(mk["breaks"]), len(mk["extended"])))
check("window exhausted: next is None and next_tick_t is the first trade at or after the end",
      r1["next"] is None and r1["next_tick_t"] == window("SYNA", "1m", z, z + 60)[0][0][0], r1["next_tick_t"])
mid = ticks1[5][0]
check("a window starting inside a bar starts at its first trade at or after the start",
      window("SYNA", "1m", mid, z)[0] == ticks1[5:])
check("limit out of range refused", all(raises(lambda lim=lim: replay.ticks("SYNA", "1m", a, z, None, lim))
                                        for lim in (0, replay.MAX_TICKS + 1)))
check("an empty or reversed window refused", raises(lambda: replay.ticks("SYNA", "1m", z, a)))
check("a bad cursor refused", raises(lambda: replay.ticks("SYNA", "1m", a, z, "x")))

# A closed market: SYNU has no trades overnight; an empty window says where trading starts again.
tu = fixtures.series("SYNU", "1m")[0]
g = next(i for i in range(len(tu) - 2000, len(tu)) if tu[i + 1] - tu[i] > 3600)
r = replay.ticks("SYNU", "1m", tu[g] + 60, tu[g] + 3600)
check("SYNU overnight: an empty window, and next_tick_t at the next session's first trade",
      r["count"] == 0 and r["next"] is None and tu[g + 1] <= r["next_tick_t"] < tu[g + 1] + 60, (r["count"], r["next_tick_t"]))

# ---------------------------------------------------------------- real development data (made-up here)
td = fixtures.series("TESTUSDT", "1m")
bad = [m for m in range(0, 2 * 1440, 7) if cols["trades"][m] and (lambda b: (b["o"], b["h"], b["l"], b["c"], b["v"],
       b["buy"], b["trades"]) != (cols["o"][m], cols["h"][m], cols["l"][m], cols["c"][m], round(cols["v"][m], 8),
       round(cols["buy"][m], 8), cols["trades"][m]))(replay.bar_from_ticks("TESTUSDT", "1m", m))]
check("real (made-up): 1m bars rebuilt from the tick file are the derived bars, buy volume too", not bad, bad[:3])
check("real: a minute without trades has no trades in replay", replay.bar_from_ticks("TESTUSDT", "1m", 5) is None)
b15 = replay.bar_from_ticks("TESTUSDT", "15m", 3)
f15 = fixtures.bars("TESTUSDT", "15m", 1, 4)
check("real 15m: trades map to the 15m bar (index from the trade's minute)", b15 and (b15["o"], b15["h"], b15["l"], b15["c"],
      b15["v"]) == (f15["o"][0], f15["h"][0], f15["l"][0], f15["c"][0], f15["v"][0]), (b15, f15["o"], f15["v"]))
rt, nrt, last = window("TESTUSDT", "1m", day + 600, day + 1200, limit=5)
check("real: paging the tick file by 5 gives every trade of the window once, in order",
      [x[0] for x in rt] == [round(r_[0] / 1e9, 6) for r_ in recs if day + 600 <= r_[0] / 1e9 < day + 1200] and nrt > 1,
      (len(rt), nrt))
check("real: sides are the exchange flag (+1 buy, -1 sell)", [x[3] for x in rt] == [r_[3] for r_ in recs
      if day + 600 <= r_[0] / 1e9 < day + 1200])
r = replay.ticks("NOTICKS", "1m", day, day + 60)
check("real symbol without a tick file: available false with the reason, no trades", r["available"] is False
      and r["count"] == 0 and "replay_ticks.py" in r["reason"], r)

# ---------------------------------------------------------------- no look-ahead
# What replay reads at clock bar e (bars and indicators with end=e, trades before t[e]) must not change when every
# bar from e on is replaced by something else. The future is perturbed through fixtures.series itself (prices x1.5,
# volume x3), the caches built from it are cleared, and every indicator kind is compared.
orig_series = fixtures.series
SPEC_A = ",".join(list(indicators.KINDS)[:8])          # every kind, at most 8 per request
SPEC_B = ",".join(list(indicators.KINDS)[8:])


def perturbed(cut):
    memo = {}

    def series(symbol, timeframe):
        key = (symbol, timeframe)
        if key not in memo:
            t_, o_, h_, l_, c_, v_ = orig_series(symbol, timeframe)
            j = next((i for i, x in enumerate(t_) if x >= cut), len(t_))
            f = lambda xs, k: list(xs[:j]) + [round(x * k, 2) for x in xs[j:]]
            memo[key] = (t_, f(o_, 1.5), f(h_, 1.5), f(l_, 1.5), f(c_, 1.5), list(v_[:j]) + [x * 3 for x in v_[j:]])
        return memo[key]
    return series


def clear():
    indicators.full.cache_clear(); tape._chunk.cache_clear(); indicators._heikin_ashi_full.cache_clear()
    for fn in ("_crossover_full",):
        getattr(indicators, fn).cache_clear() if hasattr(getattr(indicators, fn), "cache_clear") else None


def snapshot(sym, tf, e):
    tt = orig_series(sym, tf)[0]
    ind = indicators.indicators(sym, tf, 400, e, SPEC_A)["indicators"] + indicators.indicators(sym, tf, 400, e, SPEC_B)["indicators"]
    bars = fixtures.bars(sym, tf, 400, e)
    ha = indicators.heikin_ashi(fixtures.bars(sym, tf, 400, e))
    tr = indicators.trades(sym, tf, 400, e, 10, 30)
    tk = window(sym, tf, tt[e - 30], tt[e])[0]
    return {"ind": [x["lines"] for x in ind], "bars": [bars[k] for k in "tohlcv"],
            "ha": [ha[k] for k in "ohlc"], "trades": tr["trades"], "ticks": tk}


for sym, tf in (("SYNA", "1m"), ("SYNM", "15m"), ("SYNU", "1h")):
    tt = orig_series(sym, tf)[0]
    e = len(tt) - 37
    clear()
    base = snapshot(sym, tf, e)
    fixtures.series = perturbed(tt[e])
    clear()
    try:
        after = snapshot(sym, tf, e)
        leak = {k for k in base if base[k] != after[k]}
        check(f"{sym} {tf}: no look-ahead: bars, every indicator kind, HA, trade markers and trades before the clock "
              f"are unchanged when the future is replaced", not leak, sorted(leak))
        b1 = fixtures.bars(sym, tf, 1, e + 1)
        check(f"{sym} {tf}: the perturbation is live (bar e itself did change)", b1["c"][0] != orig_series(sym, tf)[4][e],
              (b1["c"], orig_series(sym, tf)[4][e]))
    finally:
        fixtures.series = orig_series
        clear()

# ---------------------------------------------------------------- routes (both apps) and the dev proxy
from fastapi.testclient import TestClient  # noqa: E402
from clipper_spike import service  # noqa: E402
class FakeCreds:                                       # the service's credentials, stubbed: one MCP grant "test"
    expected_origins = ["clipper://localhost"]

    def check_grant(self, token):
        return {"principal": "mcp:test", "scopes": ["market:read"]} if token == "test" else None


service.creds = FakeCreds()
service._expected_host = lambda: "testserver"
service._web_auth = lambda request: ({"scopes": ["workspace:read"]}, None)     # the page's bearer, stubbed
native, web = TestClient(service.native), TestClient(service.web)
q = {"symbol": "SYNA", "timeframe": "1m", "start": a, "end": z, "limit": 7}
rn, rw = native.get("/v1/market/replay/ticks", params=q), web.get("/v1/replay/ticks", params=q)
check("native and web routes serve the same batch", rn.status_code == rw.status_code == 200 and rn.json() == rw.json()
      and rn.json()["ticks"]["t"] == [x[0] for x in ticks1[:7]], (rn.status_code, rw.status_code))
r2 = web.get("/v1/replay/ticks", params={**q, "cursor": rw.json()["next"]}).json()
check("web: the cursor continues the window", r2["ticks"]["t"] == [x[0] for x in ticks1[7:14]])
check("limit over the cap refused (400)", web.get("/v1/replay/ticks", params={**q, "limit": replay.MAX_TICKS + 1}).status_code == 400
      and native.get("/v1/market/replay/ticks", params={**q, "limit": 0}).status_code == 400)
check("reversed window refused (400 bad_window)", web.get("/v1/replay/ticks", params={**q, "start": z, "end": a}).json().get("error")
      == "bad_window")
check("MCP principal with market:read is served", native.get("/v1/market/replay/ticks", params=q,
      headers={"X-Clipper-Grant": "test"}).status_code == 200)
check("unknown series 404", web.get("/v1/replay/ticks", params={**q, "symbol": "NOPE"}).status_code == 404)
check("default window: the last bar", web.get("/v1/replay/ticks", params={"symbol": "SYNA", "timeframe": "1m"}).json()["start"]
      == t[-1])
import contextlib, io  # noqa: E401,E402
from clipper_spike import cli, market  # noqa: E402


def run_cli(*argv):
    """The real CLI parser and command code, with its socket call answered by the service app in-process."""
    cli.native_request = lambda method, path, body=None, headers=None, timeout=30, **kw: (
        lambda r: (r.status_code, r.json()))(native.request(method, path, json=body, headers=headers or {}))
    sys.argv = ["clipper", *argv]
    o = io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main()
    return code, o.getvalue()


code, o = run_cli("market", "ticks", "SYNA", "1m", "--start", str(a), "--end", str(z), "--limit", "7", "--json")
v = json.loads(o) if code == 0 else {}
check("CLI market ticks: one batch as rows (aggressor, bar index), next to continue", code == 0 and v["count"] == 7
      and [r_["price"] for r_ in v["trades"]] == [x[1] for x in ticks1[:7]] and v["next"] and v["synthetic"], (code, o[:200]))
check("MCP view: the same rows (market.tick_rows on the native route)", market.tick_rows(rn.json())["trades"] == v.get("trades"))
src_mcp = open(os.path.join(HERE, "..", "src", "clipper_spike", "mcp_stub.py")).read()
check("MCP tool get_replay_ticks calls the native replay route", "def get_replay_ticks" in src_mcp and '"replay/ticks"' in src_mcp)
src = open(os.path.join(HERE, "..", "..", "00c", "dev-browser.py")).read()
check("dev proxy allows the web route", '"/v1/replay/ticks"' in src)

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
