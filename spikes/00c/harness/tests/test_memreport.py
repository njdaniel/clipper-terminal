"""Synthetic traces for memreport.py: python3 -I spikes/00c/harness/tests/test_memreport.py"""
import argparse, os, random, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import memreport as mr

A = argparse.Namespace(warmup=900, level_window=300, final_window=600, cycle=600)
MIB = 1024


def trace(level=lambda g, t: 300 * MIB, minutes=120, orphans_at=None, seed=1):
    rnd = random.Random(seed)
    out = []
    for i in range(minutes + 1):
        t = 1_000_000 + 60 * i
        groups = {g: {"pss_kib": int(level(g, t - 1_000_000) * (1 + rnd.uniform(-0.01, 0.01))), "n": 1}
                  for g in ("shell", "webviews", "service")}
        groups["workers"] = {"pss_kib": 0, "n": 0, "units": {}}
        out.append({"t": t, "groups": groups, "orphan_webviews": [4242] if orphans_at == i else []})
    return out


def cycles(minutes=120):
    return [{"event": "cycle_start", "t": 1_000_000 + 600 * k} for k in range(minutes // 10)]


def releases(samples, factor=1.0):
    # baseline at minute 30, after at minute 40 (after the 15-minute warm-up, so judged); optionally scale the after window to fake a non-release
    b, af = 1_000_000 + 30 * 60, 1_000_000 + 40 * 60
    for s in samples:
        if af <= s["t"] <= af + 120:
            for g in ("shell", "webviews", "service"):
                s["groups"][g]["pss_kib"] = int(s["groups"][g]["pss_kib"] * factor)
    return [{"event": "release_baseline", "t": b}, {"event": "release_after", "t": af}]


def bt(peaks):
    return [{"event": "backtest_end", "t": 2_000_000 + i, "run": i + 1, "peak_kib": p} for i, p in enumerate(peaks)]


def verdicts(samples, events):
    return mr.report(samples, sorted(events, key=lambda e: e["t"]), A)["verdicts"]


def check(name, got, want):
    ok = all(got[k] == v for k, v in want.items())
    print(("ok  " if ok else "FAIL"), name, {k: got[k] for k in want})
    return ok


results = []
s = trace(); ev = cycles() + releases(s) + bt([500 * MIB * (1 + random.Random(i).uniform(-0.02, 0.02)) for i in range(20)])
results.append(check("flat trace passes everything", verdicts(s, ev), {"10.8": "PASS", "10.9": "PASS", "10.10": "PASS", "10.11": "PASS"}))

leak = trace(lambda g, t: 300 * MIB * (1 + (0.12 * t / 7200 if g == "webviews" else 0)))
results.append(check("12%/2h webview leak fails 10.8", verdicts(leak, cycles()), {"10.8": "FAIL"}))

step = trace(lambda g, t: 300 * MIB * (1 + (0.008 * (t // 600) if g == "service" else 0)))
r = mr.report(step, cycles(), A)
results.append(check("0.8%/cycle service step-up fails 10.8 (trend)", r["verdicts"], {"10.8": "FAIL"}))
print("     service:", {k: r["groups"]["service"][k] for k in ("growth", "growth_pct", "trend", "trend_projected_pct")})

warm = trace(lambda g, t: 300 * MIB * (1 + 0.3 * min(t, 600) / 600))   # rises during warm-up only, then flat
results.append(check("growth confined to warm-up passes", verdicts(warm, cycles()), {"10.8": "PASS"}))

s2 = trace(); results.append(check("release at +15% fails 10.9", verdicts(s2, cycles() + releases(s2, 1.15)), {"10.9": "FAIL"}))
s3 = trace(); results.append(check("release at +8% passes 10.9", verdicts(s3, cycles() + releases(s3, 1.08)), {"10.9": "PASS"}))
s4 = trace(orphans_at=50); results.append(check("an orphaned webview fails 10.9", verdicts(s4, cycles() + releases(s4)), {"10.9": "FAIL"}))

rising = bt([500 * MIB * (1 + 0.01 * i) for i in range(20)])
results.append(check("1%/run backtest peak rise fails 10.10", verdicts(trace(), cycles() + rising), {"10.10": "FAIL"}))
results.append(check("19 backtests is NOT RUN", verdicts(trace(), cycles() + bt([500 * MIB] * 19)), {"10.10": "NOT RUN"}))

short = trace(minutes=20)
results.append(check("20-minute run is NOT RUN for 10.8", verdicts(short, cycles(20)), {"10.8": "NOT RUN"}))

def with_session(samples, rise=0.0):
    for k, smp in enumerate(samples):
        smp["groups"]["workers"]["units"] = {"clipper-session-abc.service":
                                             {"current_kib": int(400 * MIB * (1 + rise * k / len(samples))), "peak_kib": None}}
    return samples

results.append(check("flat paper session passes", verdicts(with_session(trace()), cycles()), {"10.10_paper": "PASS"}))
results.append(check("10%/2h paper session rise fails", verdicts(with_session(trace(), 0.10), cycles()), {"10.10_paper": "FAIL"}))
results.append(check("no paper session is NOT RUN", verdicts(trace(), cycles()), {"10.10_paper": "NOT RUN"}))

s5 = trace()
for smp in s5:                                    # +50% after a release pair inside the warm-up
    if 1_000_000 + 6 * 60 <= smp["t"] <= 1_000_000 + 8 * 60:
        smp["groups"]["service"]["pss_kib"] = int(smp["groups"]["service"]["pss_kib"] * 1.5)
ev5 = cycles() + [{"event": "release_baseline", "t": 1_000_000 + 5 * 60}, {"event": "release_after", "t": 1_000_000 + 6 * 60}]
results.append(check("a release pair inside the warm-up is not judged", verdicts(s5, ev5), {"10.9": "NOT RUN"}))

print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
