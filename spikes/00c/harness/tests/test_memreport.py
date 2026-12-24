"""Synthetic traces for memreport.py: python3 -I spikes/00c/harness/tests/test_memreport.py"""
import argparse, os, random, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import memreport as mr

A = argparse.Namespace(warmup=900, level_window=300, final_window=600, cycle=600)
MIB = 1024
PIDS = {"shell": 100, "webviews": 200, "service": 300}


def trace(level=lambda g, t: 300 * MIB, minutes=120, orphans_at=None, seed=1):
    rnd = random.Random(seed)
    out = []
    for i in range(minutes + 1):
        t = 1_000_000 + 60 * i
        groups = {g: {"pss_kib": int(level(g, t - 1_000_000) * (1 + rnd.uniform(-0.01, 0.01))), "n": 1,
                      "pids": [PIDS[g]]} for g in ("shell", "webviews", "service")}
        groups["workers"] = {"pss_kib": 0, "n": 0, "pids": [], "units": {}}
        out.append({"t": t, "groups": groups, "orphan_webviews": [4242] if orphans_at == i else []})
    return out


def cycles(minutes=120, broken=()):
    """cycle_start events plus a full workload in each cycle (steps named in `broken` fail), then the shell stops."""
    ev = []
    for k in range(minutes // 10):
        c = 1_000_000 + 600 * k
        ev.append({"event": "cycle_start", "t": c})
        ev.append({"event": "release_baseline", "t": c + 1})
        ev.append({"event": "transient_opened", "t": c + 5, "ok": "transient" not in broken})
        ev.append({"event": "switch", "t": c + 30, "rendered": "switch" not in broken, "priming": False})
        ev.append({"event": "bench", "t": c + 60, "median_fps": None if "bench" in broken else 60})
        ev.append({"event": "reconnect", "t": c + 90, "ok": "reconnect" not in broken})
        ev.append({"event": "transient_closed", "t": c + 400, "ok": "transient" not in broken})
    ev.append({"event": "workload_done", "t": 1_000_000 + 60 * minutes})
    ev.append({"event": "shell_stopped", "t": 1_000_000 + 60 * minutes + 5, "webkit_left": [], "exit": -15})
    return ev


def releases(samples, factor=1.0):
    # baseline at minute 30, after at minute 37 (after the 15-minute warm-up, and the cycle's transient window opens
    # and closes in between, so judged); optionally scale the after window to fake a non-release
    b, af = 1_000_000 + 30 * 60, 1_000_000 + 37 * 60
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

# --- review findings (2026-12-14)
s6 = trace()
for smp in s6:                                    # the service dies at minute 60
    if smp["t"] >= 1_000_000 + 60 * 60:
        smp["groups"]["service"].update(pss_kib=0, n=0, pids=[])
results.append(check("service dying mid-run fails 10.8 (presence)", verdicts(s6, cycles()), {"10.8": "FAIL"}))

s7 = trace()
for smp in s7:                                    # the service restarts at minute 60 (new pid, memory reset)
    if smp["t"] >= 1_000_000 + 60 * 60:
        smp["groups"]["service"]["pids"] = [301]
results.append(check("service restarted mid-run fails 10.8 (presence)", verdicts(s7, cycles()), {"10.8": "FAIL"}))

s8 = trace()
for smp in s8:                                    # a persistent web process respawns at minute 80
    if smp["t"] >= 1_000_000 + 80 * 60:
        smp["groups"]["webviews"]["pids"] = [201]
results.append(check("persistent web process replaced fails 10.8", verdicts(s8, cycles()), {"10.8": "FAIL"}))

slow = trace(lambda g, t: 300 * MIB * (1 + (0.0045 * (t // 600) if g == "service" else 0)))
r = mr.report(slow, cycles(), A)
results.append(check("0.45%/cycle monotonic leak fails 10.8 (Mann-Kendall)", r["verdicts"], {"10.8": "FAIL"}))
print("     service:", {k: r["groups"]["service"].get(k) for k in ("growth_pct", "trend_projected_pct", "mann_kendall_z")})

for step in ("switch", "bench", "reconnect", "transient"):
    results.append(check(f"workload without a working {step} is NOT RUN for 10.8",
                         verdicts(trace(), cycles(broken=(step,))), {"10.8": "NOT RUN"}))

ev9 = [e for e in cycles() if e["event"] != "shell_stopped"]
s9 = trace(); results.append(check("no shell_stopped is NOT RUN for 10.9", verdicts(s9, ev9 + releases(s9)), {"10.9": "NOT RUN"}))

s10 = trace()
for smp in s10:                                   # one more WebKit process after the transient window closed
    if 1_000_000 + 37 * 60 <= smp["t"]:
        smp["groups"]["webviews"]["n"] = 2
results.append(check("a web process left after close fails 10.9", verdicts(s10, cycles() + releases(s10)), {"10.9": "FAIL"}))

s11 = trace(); ev11 = [e for e in cycles() if not (e["event"].startswith("transient") and 1_000_000 + 1800 <= e["t"] < 1_000_000 + 2400)]
results.append(check("a release pair whose transient never opened is not judged",
                     verdicts(s11, ev11 + releases(s11)), {"10.9": "NOT RUN"}))

failed = bt([500 * MIB] * 20) + [{"event": "backtest_failed", "t": 2_000_100, "run": 21}]
results.append(check("a failed backtest fails 10.10", verdicts(trace(), cycles() + failed), {"10.10": "FAIL"}))

ev12 = cycles() + [{"event": "switch", "t": 1_000_000 + 1500, "rendered": True, "priming": True}]
results.append(check("priming after warm-up is NOT RUN for 10.8", verdicts(trace(), ev12), {"10.8": "NOT RUN"}))

results.append(check("no driver events is NOT RUN for 10.8", verdicts(trace(), []), {"10.8": "NOT RUN"}))

ev13 = [dict(e, exit=-11) if e["event"] == "shell_stopped" else e for e in cycles()]
results.append(check("a shell crash (SIGSEGV) fails stability", verdicts(trace(), ev13), {"stability": "FAIL"}))
results.append(check("a clean stop passes stability", verdicts(trace(), cycles()), {"stability": "PASS"}))

# swap: a group whose pages move to swap is not shrinking, and one that grows only in swap is still growing
s14 = trace(lambda g, t: 300 * MIB)
for smp in s14:                                   # from minute 60 half the shell is swapped out: footprint unchanged
    if smp["t"] >= 1_000_000 + 3600:
        sh = smp["groups"]["shell"]; sh["swap_pss_kib"] = sh["pss_kib"] // 2; sh["pss_kib"] -= sh["swap_pss_kib"]
r14 = mr.report(s14, cycles(), A)
results.append(check("swapping out is not read as shrinking", {"shrink": r14["groups"]["shell"]["growth_pct"] < -5},
                     {"shrink": False}))
s15 = trace(lambda g, t: 300 * MIB)
for smp in s15:                                   # resident flat, swap rising 1 MiB a minute: growth
    smp["groups"]["shell"]["swap_pss_kib"] = int((smp["t"] - 1_000_000) / 60 * MIB)
results.append(check("growth that lands in swap fails 10.8", verdicts(s15, cycles()), {"10.8": "FAIL"}))

# webviews on the persistent processes only: a transient process that is noisy (or larger late in the run) is
# not growth; growth in a persistent process still fails
def wv(persistent_slope_mib_per_min=0.0, transient_mib=lambda k: 200):
    smp = trace()
    for x in smp:
        m = (x["t"] - 1_000_000) // 60; k = m // 10
        w = x["groups"]["webviews"]
        per = {"200": int((300 + persistent_slope_mib_per_min * m) * MIB)}
        if 1 <= m % 10 <= 6:                       # the transient window's process, alive inside each cycle
            per["201"] = int(transient_mib(k) * MIB)
        w["per_pid_kib"] = per; w["pids"] = sorted(int(p) for p in per); w["n"] = len(per)
        w["pss_kib"] = sum(per.values())
    return smp
r16 = mr.report(wv(transient_mib=lambda k: 200 + 15 * k), cycles(), A)
results.append(check("a growing transient process does not fail webviews 10.8",
                     {"g": r16["groups"]["webviews"]["growth"], "on": r16["groups"]["webviews"]["judged_on"]},
                     {"g": "PASS", "on": "persistent processes [200]"}))
r17 = mr.report(wv(persistent_slope_mib_per_min=0.5), cycles(), A)
results.append(check("growth in a persistent web process fails webviews 10.8",
                     {"g": r17["groups"]["webviews"]["growth"]}, {"g": "FAIL"}))
r18 = mr.report(trace(), cycles(), A)
results.append(check("a trace without per-process samples falls back to the whole group",
                     {"on": r18["groups"]["webviews"]["judged_on"]}, {"on": "whole group (trace has no per-process samples)"}))

# Maintainer decision 2026-12-23: growth is the median of the last three cycles against the level. One high
# final cycle (+8%, as noisy web pages give) no longer fails; a rise held over the last three cycles still does.
spike = trace(lambda g, t: 300 * MIB * (1.08 if g == "webviews" and t >= 6600 else 1))
r18 = mr.report(spike, cycles(), A)
results.append(check("one high last cycle does not fail growth", {"g": r18["groups"]["webviews"]["growth"]}, {"g": "PASS"}))
held = trace(lambda g, t: 300 * MIB * (1.08 if g == "webviews" and t >= 5400 else 1))
r19 = mr.report(held, cycles(), A)
results.append(check("a rise held over the last three cycles fails growth", {"g": r19["groups"]["webviews"]["growth"]}, {"g": "FAIL"}))
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
