#!/usr/bin/env python3
"""Proof 0C (check 10.8-10.11, D27): memory verdicts from memsample.py output and the soak driver's events.

  python3 -I memreport.py mem.jsonl [--events events.jsonl] [--json out.json]
         [--warmup 900] [--level-window 300] [--final-window 600] [--cycle 600]

Events (JSONL, one object per line, "t" in epoch seconds), written by the soak driver:
  {"event": "cycle_start", "t": ...}                      a workload cycle begins
  {"event": "release_baseline", "t": ...}                 before the cycle opens windows / starts jobs
  {"event": "release_after", "t": ...}                    windows closed, jobs finished, settle time elapsed
  {"event": "backtest_end", "t": ..., "run": n, "peak_kib": ...}   one fixture backtest (worker peak)
  {"event": "shell_stopped", "t": ..., "webkit_left": [pids]}    WebKit processes still alive 10 s after the shell

How D27's words are made testable (harness interpretation, for review):
  level L     median PSS over [warmup, warmup + level-window]
  steady      median PSS over everything after warm-up
  10.8 growth (median over the last final-window - L) / L < 5%
  10.8 trend  per-cycle medians after warm-up (cycles from cycle_start events, else fixed --cycle windows), at least
              4 cycles. Rising = Theil-Sen slope x (cycles - 1) >= 5% of L, or each of the last 4 cycle medians
              above the previous by more than 0.5% of L. Not rising is required.
  10.9        for each release pair whose baseline is after warm-up (earlier pairs are reported, not judged:
              the warm-up fills caches by design) and each of shell, webviews, service: median over the 60 s before
              release_baseline vs median over the 120 s after release_after; after <= 1.10 x before.
              No sample may list an orphaned webview.
  10.10       >= 20 backtest peaks (events, else worker cgroup memory.peak per unit from the samples):
              median of the last 5 <= 1.05 x median of the first 5, and Theil-Sen slope x (runs - 1) < 5% of
              the first-5 median.
  10.10 paper the paper session unit (clipper-session-*.service) alive through the run: the same growth and trend
              tests on its cgroup memory.current (D27: "a 2-hour replay-fed paper session must reach a plateau")
  10.11       peak and steady PSS per group (workers separately).
A verdict is PASS, FAIL or NOT RUN (not enough data). Exit status 0 only if nothing FAILs.
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys

GROUPS = ("shell", "webviews", "service", "workers")
RELEASE_GROUPS = ("shell", "webviews", "service")


def theil_sen(ys: list[float]) -> float:
    slopes = [(ys[j] - ys[i]) / (j - i) for i in range(len(ys)) for j in range(i + 1, len(ys))]
    return st.median(slopes) if slopes else 0.0


def med(xs):
    return st.median(xs) if xs else None


def series(samples, g):
    return [(s["t"], s["groups"][g]["pss_kib"]) for s in samples if s["groups"].get(g, {}).get("n")]


def growth_and_trend(ser, t0, a, cycle_bounds):
    out = {}
    post = [(t, v) for t, v in ser if t >= t0 + a.warmup]
    lvl = med([v for t, v in post if t < t0 + a.warmup + a.level_window])
    if not post or not lvl:
        return {"growth": "NOT RUN", "trend": "NOT RUN", "reason": "no samples after warm-up"}
    t_end = post[-1][0]
    if t_end - (t0 + a.warmup) < a.level_window + a.final_window:
        return {"growth": "NOT RUN", "trend": "NOT RUN", "reason": "run too short after warm-up"}
    final = med([v for t, v in post if t >= t_end - a.final_window])
    g = (final - lvl) / lvl
    out.update(level_kib=lvl, final_kib=final, growth_pct=round(100 * g, 2), growth="PASS" if g < 0.05 else "FAIL")
    bounds = [b for b in cycle_bounds if b >= t0 + a.warmup] or \
        [t0 + a.warmup + k * a.cycle for k in range(int((t_end - t0 - a.warmup) // a.cycle) + 1)]
    cyc = []
    for lo, hi in zip(bounds, bounds[1:] + [t_end + 1]):
        m = med([v for t, v in post if lo <= t < hi])
        if m is not None:
            cyc.append(m)
    out["cycle_medians_kib"] = cyc
    if len(cyc) < 4:
        out["trend"] = "NOT RUN"; out["reason"] = f"{len(cyc)} cycles after warm-up (need 4)"
        return out
    proj = theil_sen(cyc) * (len(cyc) - 1)
    stepping = all(cyc[i] - cyc[i - 1] > 0.005 * lvl for i in range(len(cyc) - 3, len(cyc)))
    out.update(trend_projected_pct=round(100 * proj / lvl, 2), last4_stepping_up=stepping,
               trend="FAIL" if proj >= 0.05 * lvl or stepping else "PASS")
    return out


def release(samples, events, judge_from=0.0):
    pairs, base = [], None
    for e in events:
        if e["event"] == "release_baseline":
            base = e["t"]
        elif e["event"] == "release_after" and base is not None:
            pairs.append((base, e["t"])); base = None
    if not pairs:
        return {"verdict": "NOT RUN", "reason": "no release_baseline/release_after pairs"}
    rows, ok = [], True
    for b, af in pairs:
        row = {"baseline_t": b, "after_t": af, "judged": b >= judge_from}
        for g in RELEASE_GROUPS:
            before = med([s["groups"][g]["pss_kib"] for s in samples if b - 60 <= s["t"] <= b and s["groups"][g]["n"]])
            after = med([s["groups"][g]["pss_kib"] for s in samples if af <= s["t"] <= af + 120 and s["groups"][g]["n"]])
            if before is None or after is None:
                row[g] = "NOT RUN"; ok = False if ok is True else ok
                continue
            r = after / before
            row[g] = {"before_kib": before, "after_kib": after, "ratio": round(r, 3), "pass": r <= 1.10}
            ok = ok and r <= 1.10
        rows.append(row)
    judged = [row for row in rows if row["judged"]]
    if not judged:
        return {"verdict": "NOT RUN", "reason": "no release pair after warm-up", "pairs": rows}
    any_missing = any(row[g] == "NOT RUN" for row in judged for g in RELEASE_GROUPS)
    verdict = "FAIL" if any(isinstance(row[g], dict) and not row[g]["pass"] for row in judged for g in RELEASE_GROUPS) \
        else ("NOT RUN" if any_missing else "PASS")
    return {"verdict": verdict, "pairs": rows}


def backtests(samples, events):
    peaks = [e["peak_kib"] for e in sorted((e for e in events if e["event"] == "backtest_end"), key=lambda e: e["t"])]
    source = "events"
    if not peaks:
        per_unit: dict[str, tuple[float, int]] = {}
        for s in samples:
            for u, m in s["groups"]["workers"].get("units", {}).items():
                if m.get("peak_kib") is not None and u.startswith("clipper-job-"):
                    first, pk = per_unit.get(u, (s["t"], 0))
                    per_unit[u] = (first, max(pk, m["peak_kib"]))
        peaks = [pk for _, pk in sorted(per_unit.values())]
        source = "cgroup memory.peak (sampled; misses peaks after the last sample of a unit)"
    if len(peaks) < 20:
        return {"verdict": "NOT RUN", "runs": len(peaks), "reason": "need 20 backtests", "peaks_kib": peaks}
    first5, last5 = med(peaks[:5]), med(peaks[-5:])
    proj = theil_sen(peaks) * (len(peaks) - 1)
    ok = last5 <= 1.05 * first5 and proj < 0.05 * first5
    return {"verdict": "PASS" if ok else "FAIL", "runs": len(peaks), "source": source, "first5_median_kib": first5,
            "last5_median_kib": last5, "projected_rise_pct": round(100 * proj / first5, 2),
            "peak_kib": max(peaks), "peaks_kib": peaks}


def report(samples, events, a):
    t0 = samples[0]["t"]
    cycle_bounds = sorted(e["t"] for e in events if e["event"] == "cycle_start")
    out = {"samples": len(samples), "duration_s": round(samples[-1]["t"] - t0), "groups": {}}
    for g in GROUPS:
        ser = series(samples, g)
        if not ser:
            out["groups"][g] = {"verdict": "NOT RUN", "reason": "group never present"}
            continue
        post = [v for t, v in ser if t >= t0 + a.warmup]
        info = {"peak_kib": max(v for _, v in ser), "steady_kib": med(post)}
        if g != "workers":                      # workers come and go per job: judged by 10.10, reported by 10.11
            info.update(growth_and_trend(ser, t0, a, cycle_bounds))
        out["groups"][g] = info
    orphans = sorted({p for s in samples for p in s.get("orphan_webviews", [])} |
                     {p for e in events if e["event"] == "shell_stopped" for p in e.get("webkit_left", [])})
    out["orphans"] = {"verdict": "FAIL" if orphans else "PASS", "pids": orphans}
    out["release"] = release(samples, events, t0 + a.warmup)   # pairs in the warm-up are reported, not judged
    out["backtests"] = backtests(samples, events)
    sess: dict[str, list] = {}
    for smp in samples:
        for u, m in smp["groups"]["workers"].get("units", {}).items():
            if u.startswith("clipper-session-") and m.get("current_kib") is not None:
                sess.setdefault(u, []).append((smp["t"], m["current_kib"]))
    if sess:
        unit, ser = max(sess.items(), key=lambda kv: len(kv[1]))       # the longest-lived session
        ps = {"unit": unit, "peak_kib": max(v for _, v in ser), **growth_and_trend(ser, t0, a, cycle_bounds)}
        ps["verdict"] = "FAIL" if "FAIL" in (ps.get("growth"), ps.get("trend")) else \
            ("PASS" if ps.get("growth") == ps.get("trend") == "PASS" else "NOT RUN")
    else:
        ps = {"verdict": "NOT RUN", "reason": "no clipper-session-* unit in the samples"}
    out["paper_session"] = ps
    w = out["groups"]["workers"]
    if "peak_kib" not in w and out["backtests"].get("peaks_kib"):     # workers seen only through backtest peaks
        out["groups"]["workers"] = {"peak_kib": max(out["backtests"]["peaks_kib"]), "steady_kib": None,
                                    "source": "backtest peaks"}
    v8 = [out["groups"][g].get(k) for g in RELEASE_GROUPS for k in ("growth", "trend")]
    out["verdicts"] = {
        "10.8": "FAIL" if "FAIL" in v8 else ("NOT RUN" if any(x in (None, "NOT RUN") for x in v8) else "PASS"),
        "10.9": "FAIL" if "FAIL" in (out["release"]["verdict"], out["orphans"]["verdict"])
                else out["release"]["verdict"],
        "10.10": out["backtests"]["verdict"],
        "10.10_paper": ps["verdict"],
        "10.11": "PASS" if all("peak_kib" in out["groups"][g] for g in GROUPS) else "NOT RUN",
    }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mem")
    ap.add_argument("--events")
    ap.add_argument("--json")
    ap.add_argument("--warmup", type=float, default=900)
    ap.add_argument("--level-window", type=float, default=300)
    ap.add_argument("--final-window", type=float, default=600)
    ap.add_argument("--cycle", type=float, default=600)
    a = ap.parse_args()
    samples = [json.loads(l) for l in open(a.mem) if l.strip()]
    events = [json.loads(l) for l in open(a.events) if l.strip()] if a.events else []
    if not samples:
        print("no samples", file=sys.stderr); return 2
    out = report(samples, sorted(events, key=lambda e: e["t"]), a)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(out, f, indent=1)
    for g in GROUPS:
        i = out["groups"][g]
        mib = lambda k: f"{i[k] / 1024:.0f} MiB" if i.get(k) is not None else "-"
        print(f"{g:9} peak {mib('peak_kib'):>9}  steady {mib('steady_kib'):>9}  growth {i.get('growth', '-'):8}"
              f" {str(i.get('growth_pct', '')) + '%' if 'growth_pct' in i else '':>7}  trend {i.get('trend', '-')}")
    print("verdicts:", json.dumps(out["verdicts"]))
    return 1 if "FAIL" in out["verdicts"].values() else 0


if __name__ == "__main__":
    sys.exit(main())
