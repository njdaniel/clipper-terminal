"""D37 trade classification (Lee-Ready) and the synthetic tape.

    python3 -I spikes/00b/tests/test_d37_tape.py      (stdlib only; prints N/N passed)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from clipper_spike import fixtures, tape  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))


# Quotes: bid/ask 10.00/10.02 from t=0, 10.04/10.06 from t=5.
Q = [(0, 10.00, 10.02), (5, 10.04, 10.06)]
# t=1 at 10.02 (ask, above mid 10.01): buy.  t=2 at 10.00 (bid): sell.  t=3 at 10.01 (mid), last change was down
# (10.02 -> 10.00 -> 10.01 is up): tick rule uptick -> buy.  t=4 at 10.01 again (zero tick): keeps buy.
# t=5 at 10.05: the quote AT t=5 is not prevailing (strictly before), so mid 10.01 -> buy.
# t=6 at 10.04 (bid of the t=5 quote, mid 10.05): sell.
T = [(1, 10.02, 100), (2, 10.00, 50), (3, 10.01, 30), (4, 10.01, 20), (5, 10.05, 10), (6, 10.04, 5)]
check("lee-ready hand cases", tape.classify(T, Q) == ["buy", "sell", "buy", "buy", "buy", "sell"], tape.classify(T, Q))
check("no quote, no earlier price: unclassified", tape.classify([(1, 5.0, 10)], []) == [None])
check("no quote: tick rule from last_px", tape.classify([(1, 5.0, 10), (2, 4.9, 10)], [], last_px=4.8) == ["buy", "sell"])
check("midpoint with zero tick and no history: unclassified", tape.classify([(1, 10.01, 7)], Q[:1]) == [None])
agg = tape.aggregate(T, tape.classify(T, Q), 0, 3, 3)
# bars [0,3): t1 buy 100, t2 sell 50; [3,6): t3 buy 30, t4 buy 20, t5 buy 10; [6,9): t6 sell 5
check("aggregate per bar", agg == {"buy": [100, 60, 0], "sell": [50, 0, 5], "unclassified": [0, 0, 0]}, agg)

t, o, h, l, c, v = fixtures.series("SYNB", "5m")
ok = True
for i in (0, 1, 500, 99_999):
    tr, qu = tape.synthetic_tape("SYNB", "5m", i)
    px = [x[1] for x in tr]
    ok &= sum(x[2] for x in tr) == v[i] and px[0] == o[i] and px[-1] == c[i] and max(px) == h[i] and min(px) == l[i]
    ok &= all(t[i] <= x[0] < t[i] + 300 for x in tr) and all(q[1] < q[2] for q in qu)
check("tape matches its bar (sizes sum to volume; open, high, low, close touched; inside the bar)", ok)
bad = []
for sym, tf in (("SYNA", "1m"), ("SYNM", "1m"), ("SYNU", "1m"), ("SYNB", "1h")):   # v2: every bar, not four
    t_, o_, h_, l_, c_, v_ = fixtures.series(sym, tf)
    for i in range(len(t_) - 1500, len(t_)):
        px = [x[1] for x in tape.synthetic_tape(sym, tf, i)[0]]
        if px and (px[0], max(px), min(px), px[-1]) != (o_[i], h_[i], l_[i], c_[i]):
            bad.append((sym, tf, i))
check("tape v2 prints every bar's open, high, low and close (last 1,500 bars of four series)", not bad, bad[:5])
check("tape deterministic", tape.synthetic_tape("SYNB", "5m", 77) == tape.synthetic_tape("SYNB", "5m", 77))
s = tape.bar_sides("SYNB", "5m", 990, 1010)
check("every bar's volume accounted for", all(b + se + u == v[990 + k] for k, (b, se, u)
                                              in enumerate(zip(s["buy"], s["sell"], s["unclassified"]))))
check("range independent across a chunk boundary", tape.bar_sides("SYNB", "5m", 1000, 1010)["buy"] == s["buy"][10:])
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
