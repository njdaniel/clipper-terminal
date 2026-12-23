"""Draft issue B3: WMA, Stochastic and volume MA against hand-calculated values.

    python3 -I spikes/00b/tests/test_b3_basics.py      (stdlib only; prints N/N passed)
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from clipper_spike import indicators as ind  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))


def close(a, b, eps=1e-9):
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= eps)


def same(xs, ys, eps=1e-9):
    return len(xs) == len(ys) and all(close(a, b, eps) for a, b in zip(xs, ys))


# WMA(3) on 1..5: weights 1, 2, 3 over 6. Bar 2: (1 + 4 + 9) / 6; bar 3: (2 + 6 + 12) / 6; bar 4: (3 + 8 + 15) / 6.
got = ind._wma([1, 2, 3, 4, 5], 3)
check("wma hand values", same(got, [None, None, 14 / 6, 20 / 6, 26 / 6]), got)
rng = random.Random(3)
xs = [rng.uniform(10, 20) for _ in range(300)]
naive = [None] * 9 + [sum((j + 1) * xs[i - 9 + j] for j in range(10)) / 55 for i in range(9, 300)]
check("wma running sums equal the direct formula over 300 random values", same(ind._wma(xs, 10), naive, 1e-7))

# Stochastic(3, 1, 2). h 10 12 11 13 14, l 8 9 9 10 12, c 9 11 10 12 13.
# Bar 2: (10 - 8) / (12 - 8) = 50; bar 3: (12 - 9) / (13 - 9) = 75; bar 4: (13 - 9) / (14 - 9) = 80.
h, l, c = [10, 12, 11, 13, 14], [8, 9, 9, 10, 12], [9, 11, 10, 12, 13]
k, d = ind._stoch(h, l, c, 3, 1, 2)
check("stochastic %K hand values", same(k, [None, None, 50.0, 75.0, 80.0]), k)
check("stochastic %D = SMA(%K, 2)", same(d, [None, None, None, 62.5, 77.5]), d)
k2, d2 = ind._stoch(h, l, c, 3, 2, 2)
check("stochastic with %K smoothing 2", same(k2, [None, None, None, 62.5, 77.5]) and same(d2, [None] * 4 + [70.0]),
      (k2, d2))
check("stochastic with no range is 50", ind._stoch([5] * 4, [5] * 4, [5] * 4, 3, 1, 1)[0][-1] == 50.0)
check("stochastic stays in [0, 100]", all(0 <= x <= 100 for x in ind._stoch(
    [x + 1 for x in xs], [x - 1 for x in xs], xs, 14, 3, 3)[1] if x is not None))

# Through the service on SYNM: ids, panes, lines, and volume MA is the plain SMA of volume.
r = ind.indicators("SYNM", "1m", 300, None, "wma,stoch,vma:10")
by = {x["id"]: x for x in r["indicators"]}
check("canonical ids with defaults", sorted(by) == ["stoch:14:1:3", "vma:10", "wma:20"], sorted(by))
check("panes: wma on price, stoch own, vma on volume",
      (by["wma:20"]["pane"], by["stoch:14:1:3"]["pane"], by["vma:10"]["pane"]) == ("price", "own", "volume"))
check("stoch has k and d lines", sorted(by["stoch:14:1:3"]["lines"]) == ["d", "k"])
from clipper_spike import fixtures  # noqa: E402
v = fixtures.series("SYNM", "1m")[5]
n = len(v)
want = [sum(v[i - 9:i + 1]) / 10 for i in range(n - 300, n)]
check("vma equals SMA of volume", same(by["vma:10"]["lines"]["vma"], [round(x, 8) for x in want], 1e-6))
for bad in ("stoch:0", "wma:501", "stoch:14:1:3:4"):
    try:
        ind.parse_specs(bad)
        check(f"refused {bad}", False)
    except ind.SpecError:
        check(f"refused {bad}", True)

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
