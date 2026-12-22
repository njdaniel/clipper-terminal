#!/usr/bin/env python3
"""Proof 0C (check 10.8-10.11, D27): memory verdicts from memsample.py output and the soak driver's events.

  python3 -I memreport.py mem.jsonl [--events events.jsonl] [--json out.json]
         [--warmup 900] [--cycle 600]   (--level-window/--final-window are accepted and ignored)

Events (JSONL, one object per line, "t" in epoch seconds), written by the soak driver:
  {"event": "cycle_start", "t": ...}                      a workload cycle begins
  {"event": "release_baseline", "t": ...}                 before the cycle opens windows / starts jobs
  {"event": "release_after", "t": ...}                    windows closed, jobs finished, settle time elapsed
  {"event": "backtest_end", "t": ..., "run": n, "peak_kib": ...}   one fixture backtest (worker peak)
  {"event": "shell_stopped", "t": ..., "webkit_left": [pids]}    WebKit processes still alive 10 s after the shell
  plus the workload steps (switch, bench, reconnect, transient_opened/closed, backtest_end/failed, workload_done)

How D27's words are made testable (harness interpretation, for review; revised after an independent review):
  presence    shell and service: the same process (first PID seen) in every sample up to the end of the workload,
              and webviews: every WebKit process alive at the first judged release baseline (the persistent windows
              and the network process) alive at the end. A process that died or was replaced makes the group FAIL:
              a crash or an OOM kill resets memory and would otherwise read as a plateau.
  workload    a cycle counts only if its transient window opened and closed, and it has at least one rendered
              switch, one benchmark with a result and one reconnect; a priming switch after warm-up means the caches
              were still filling. If fewer than 90% of cycles after warm-up count, 10.8 is NOT RUN.
  cycles      per-cycle medians (cycle_start events to the next, the last up to workload_done); cycles after
              warm-up only. Whole-cycle medians compare like with like (every cycle has the same phases).
  10.8 growth (median of the last cycle - median of the first) / first < 5%           (needs 4 cycles)
  10.8 trend  rising across cycles fails: Mann-Kendall one-sided p < 0.05 with a Theil-Sen projection of at
              least 1% of the level over the run, or a projection >= 5%, or the last 4 cycle medians each above
              the previous by more than 0.5%.
  10.9        release pairs whose baseline is after warm-up (earlier pairs are reported, not judged: the warm-up
              fills caches by design) and whose transient window opened and closed in between. For shell, webviews,
              service: median over the 60 s before release_baseline vs median over the 120 s after release_after (cut at the next
              cycle_start);
              after <= 1.10 x before, and no more WebKit processes after than before. No sample may list an
              orphaned webview; no shell_stopped event (WebKit left 10 s after the shell) means NOT RUN.
  10.10       >= 20 backtests, none failed and every one with signals matching: median of the last 5 peaks
              <= 1.05 x median of the first 5, and Theil-Sen slope x (runs - 1) < 5% of the first-5 median. The
              per-run peak is the worker's VmHWM (RSS, not PSS).
  10.10 paper the paper session unit (clipper-session-*.service): the same growth and trend tests on its cgroup
              memory.current (includes page cache the unit charged).
  10.11       peak and steady PSS per group; the NautilusTrader worker peak as max VmHWM (RSS).
  stability   FAIL if the workload aborted or the shell exited other than by the driver's SIGTERM (a crash).
A verdict is PASS, FAIL or NOT RUN. Exit status: 0 all PASS, 1 any FAIL, 3 none FAIL but something NOT RUN.
"""
from __future__ import annotations

import argparse
import json
import math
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


def mann_kendall_z(ys: list[float]) -> float:
    n = len(ys)
    sgn = sum((ys[j] > ys[i]) - (ys[j] < ys[i]) for i in range(n) for j in range(i + 1, n))
    var = n * (n - 1) * (2 * n + 5) / 18
    return 0.0 if sgn == 0 or var == 0 else (sgn - math.copysign(1, sgn)) / math.sqrt(var)


def cycle_spans(cycle_bounds, t_end, judge_from):
    spans = [(lo, hi) for lo, hi in zip(cycle_bounds, cycle_bounds[1:] + [t_end])]
    return [(lo, hi) for lo, hi in spans if lo >= judge_from and hi > lo]


def growth_and_trend(ser, spans):
    cyc = []
    for lo, hi in spans:
        m = med([v for t, v in ser if lo <= t < hi])
        if m is not None:
            cyc.append(m)
    out = {"cycle_medians_kib": cyc}
    if len(cyc) < 4:
        out.update(growth="NOT RUN", trend="NOT RUN", reason=f"{len(cyc)} cycles after warm-up (need 4)")
        return out
    lvl, final = cyc[0], cyc[-1]
    g = (final - lvl) / lvl
    proj = theil_sen(cyc) * (len(cyc) - 1)
    z = mann_kendall_z(cyc)
    stepping = all(cyc[i] - cyc[i - 1] > 0.005 * lvl for i in range(len(cyc) - 3, len(cyc)))
    rising = (z > 1.645 and proj >= 0.01 * lvl) or proj >= 0.05 * lvl or stepping
    out.update(level_kib=lvl, final_kib=final, growth_pct=round(100 * g, 2), growth="PASS" if g < 0.05 else "FAIL",
               trend_projected_pct=round(100 * proj / lvl, 2), mann_kendall_z=round(z, 2),
               last4_stepping_up=stepping, trend="FAIL" if rising else "PASS")
    return out


def presence(samples, g, t_judge, t_end, events=()):
    """The same processes throughout: FAIL if the group's anchor processes died or were replaced."""
    run = [s for s in samples if s["t"] <= t_end]
    if not run:
        return {"presence": "NOT RUN"}
    if g in ("shell", "service"):
        first = next((s["groups"][g]["pids"] for s in run if s["groups"][g].get("pids")), None)
        if not first:
            return {"presence": "FAIL", "presence_reason": "never present"}
        anchor = min(first)
        missing = [s["t"] for s in run if anchor not in s["groups"][g].get("pids", [])]
        return {"presence": "FAIL" if missing else "PASS", "anchor_pid": anchor,
                **({"presence_reason": f"pid {anchor} absent in {len(missing)} of {len(run)} samples",
                    "absent_from_t": missing[0]} if missing else {})}
    if g == "webviews":
        # reference: the last sample before the first release baseline after warm-up (transient window closed)
        base = next((e["t"] for e in events if e["event"] == "release_baseline" and e["t"] >= t_judge), None)
        ref = next((s for s in reversed(run) if base is not None and s["t"] <= base), None)
        if ref is None:
            return {"presence": "NOT RUN", "presence_reason": "no release baseline after warm-up"}
        persistent = set(ref["groups"][g].get("pids", []))
        last = set(run[-1]["groups"][g].get("pids", []))
        gone = sorted(persistent - last)
        kind = "CEF child" if any(s.get("runtime") == "cef" for s in run) else "WebKit"
        return {"presence": "FAIL" if gone or not persistent else "PASS", "persistent_pids": sorted(persistent),
                **({"presence_reason": f"persistent {kind} processes gone or replaced: {gone}"} if gone else {})}
    return {"presence": "PASS"}


def workload(events, spans, t_judge):
    """Did each judged cycle actually exercise the workload D27 names?"""
    rows, bad = [], 0
    for lo, hi in spans:
        ev = [e for e in events if lo <= e["t"] < hi]
        c = {"from_t": lo,
             "transient": any(e["event"] == "transient_opened" and e.get("ok") for e in ev) and
                          any(e["event"] == "transient_closed" and e.get("ok") for e in ev),
             "switch_rendered": sum(1 for e in ev if e["event"] == "switch" and e.get("rendered")),
             "switch_failed": sum(1 for e in ev if e["event"] == "switch" and not e.get("rendered")),
             "bench_ok": sum(1 for e in ev if e["event"] == "bench" and e.get("median_fps")),
             "reconnect_ok": sum(1 for e in ev if e["event"] == "reconnect" and e.get("ok")),
             "backtests": sum(1 for e in ev if e["event"] == "backtest_end"),
             "priming": any(e["event"] == "switch" and e.get("priming") for e in ev)}
        c["counts"] = c["transient"] and c["switch_rendered"] and c["bench_ok"] and c["reconnect_ok"] and not c["priming"]
        bad += not c["counts"]
        rows.append(c)
    late_priming = any(e["event"] == "switch" and e.get("priming") and e["t"] >= t_judge for e in events)
    ok = bool(rows) and (len(rows) - bad) >= 0.9 * len(rows) and not late_priming
    return {"verdict": "PASS" if ok else "NOT RUN", "cycles": len(rows), "cycles_not_counted": bad,
            "late_priming": late_priming, "per_cycle": rows}


def release(samples, events, judge_from=0.0):
    pairs, base = [], None
    for e in events:
        if e["event"] == "release_baseline":
            base = e["t"]
        elif e["event"] == "release_after" and base is not None:
            pairs.append((base, e["t"])); base = None
    if not pairs:
        return {"verdict": "NOT RUN", "reason": "no release_baseline/release_after pairs"}
    starts = sorted(e["t"] for e in events if e["event"] == "cycle_start")
    rows = []
    for b, af in pairs:
        # the "after" window ends where the next cycle begins (it opens windows again)
        af_end = min([af + 120] + [c for c in starts if c > af])
        between = [e for e in events if b <= e["t"] <= af]
        exercised = any(e["event"] == "transient_opened" and e.get("ok") for e in between) and \
            any(e["event"] == "transient_closed" and e.get("ok") for e in between)
        row = {"baseline_t": b, "after_t": af, "exercised": exercised, "judged": b >= judge_from and exercised}
        for g in RELEASE_GROUPS:
            bs = [s for s in samples if b - 60 <= s["t"] <= b and s["groups"][g]["n"]]
            as_ = [s for s in samples if af <= s["t"] < af_end and s["groups"][g]["n"]]
            if not bs or not as_:
                row[g] = "NOT RUN"
                continue
            before, after = med([s["groups"][g]["pss_kib"] for s in bs]), med([s["groups"][g]["pss_kib"] for s in as_])
            r = after / before
            row[g] = {"before_kib": before, "after_kib": after, "ratio": round(r, 3), "pass": r <= 1.10}
            if g == "webviews":           # a web process left behind after its window closed
                nb, na = bs[-1]["groups"][g]["n"], max(s["groups"][g]["n"] for s in as_)
                row[g].update({"n_before": nb, "n_after": na, "pass": row[g]["pass"] and na <= nb})
        rows.append(row)
    judged = [row for row in rows if row["judged"]]
    if not judged:
        return {"verdict": "NOT RUN", "reason": "no exercised release pair after warm-up", "pairs": rows}
    any_missing = any(row[g] == "NOT RUN" for row in judged for g in RELEASE_GROUPS)
    verdict = "FAIL" if any(isinstance(row[g], dict) and not row[g]["pass"] for row in judged for g in RELEASE_GROUPS) \
        else ("NOT RUN" if any_missing else "PASS")
    return {"verdict": verdict, "judged_pairs": len(judged), "pairs": rows}


def backtests(samples, events):
    ends = sorted((e for e in events if e["event"] == "backtest_end"), key=lambda e: e["t"])
    failed = [e for e in events if e["event"] == "backtest_failed"]
    mismatched = [e for e in ends if e.get("signals_match") is False]
    peaks = [e["peak_kib"] for e in ends]
    source = "events (worker VmHWM: RSS)"
    if failed or mismatched:
        return {"verdict": "FAIL", "runs": len(peaks), "failed": len(failed), "signals_mismatched": len(mismatched),
                "reason": "a backtest failed or its signals did not match", "peaks_kib": peaks}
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
            "peak_rss_kib": max(peaks), "peaks_kib": peaks, "failed": 0}


def report(samples, events, a):
    t0 = samples[0]["t"]
    t_judge = t0 + a.warmup
    done = [e["t"] for e in events if e["event"] == "workload_done"]
    t_end = done[-1] if done else samples[-1]["t"]
    cycle_bounds = sorted(e["t"] for e in events if e["event"] == "cycle_start")
    if not cycle_bounds:                       # no driver events: fixed windows from the start
        cycle_bounds = [t0 + k * a.cycle for k in range(int((t_end - t0) // a.cycle) + 1)]
    spans = cycle_spans(cycle_bounds, t_end, t_judge)
    out = {"samples": len(samples), "duration_s": round(samples[-1]["t"] - t0), "groups": {}}
    out["workload"] = workload(events, spans, t_judge) if events else \
        {"verdict": "NOT RUN", "reason": "no driver events: the workload cannot be checked"}
    for g in GROUPS:
        ser = series(samples, g)
        if not ser:
            out["groups"][g] = {"verdict": "NOT RUN", "reason": "group never present"}
            continue
        post = [v for t, v in ser if t_judge <= t <= t_end]
        info = {"peak_kib": max(v for _, v in ser), "steady_kib": med(post)}
        if g != "workers":                      # workers come and go per job: judged by 10.10, reported by 10.11
            info.update(growth_and_trend([(t, v) for t, v in ser if t <= t_end], spans))
            info.update(presence(samples, g, t_judge, t_end, events))
        out["groups"][g] = info
    orphans = sorted({p for s in samples for p in s.get("orphan_webviews", [])} |
                     {p for e in events if e["event"] == "shell_stopped" for p in e.get("webkit_left", [])})
    stopped = any(e["event"] == "shell_stopped" for e in events)
    out["orphans"] = {"verdict": "FAIL" if orphans else ("PASS" if stopped else "NOT RUN"), "pids": orphans,
                      **({} if stopped else {"reason": "no shell_stopped event: shell exit not observed"})}
    # a crash ends the soak early: the run is not a pass, whatever the memory looked like until then
    aborted = [e for e in events if e["event"] == "workload_aborted"]
    crash = [e.get("exit") for e in events if e["event"] == "shell_stopped" and e.get("exit") not in (0, -15, None)]
    out["stability"] = {"verdict": "FAIL" if aborted or crash else ("PASS" if stopped else "NOT RUN"),
                        "workload_aborted": aborted, "shell_exit": crash or None}
    out["release"] = release(samples, events, t_judge)   # pairs in the warm-up are reported, not judged
    out["backtests"] = backtests(samples, events)
    sess: dict[str, list] = {}
    for smp in samples:
        for u, m in smp["groups"]["workers"].get("units", {}).items():
            if u.startswith("clipper-session-") and m.get("current_kib") is not None:
                sess.setdefault(u, []).append((smp["t"], m["current_kib"]))
    if sess:
        unit, ser = max(sess.items(), key=lambda kv: len(kv[1]))       # the longest-lived session
        alive_to_end = ser[-1][0] >= t_end - 2 * max(60.0, a.cycle / 10)
        ps = {"unit": unit, "peak_kib": max(v for _, v in ser), "measure": "cgroup memory.current (incl. page cache)",
              "alive_to_end": alive_to_end, **growth_and_trend(ser, spans)}
        ps["verdict"] = "FAIL" if "FAIL" in (ps.get("growth"), ps.get("trend")) or not alive_to_end else \
            ("PASS" if ps.get("growth") == ps.get("trend") == "PASS" else "NOT RUN")
    else:
        ps = {"verdict": "NOT RUN", "reason": "no clipper-session-* unit in the samples"}
    out["paper_session"] = ps
    if out["backtests"].get("peaks_kib"):
        out["groups"].setdefault("workers", {})
        out["groups"]["workers"]["backtest_peak_rss_kib"] = max(out["backtests"]["peaks_kib"])
        if "peak_kib" not in out["groups"]["workers"]:
            out["groups"]["workers"].update(peak_kib=None, steady_kib=None, source="backtest peaks (RSS) only")
    v8 = [out["groups"][g].get(k) for g in RELEASE_GROUPS for k in ("growth", "trend", "presence")]
    v8_verdict = "FAIL" if "FAIL" in v8 else ("NOT RUN" if any(x in (None, "NOT RUN") for x in v8) else "PASS")
    if v8_verdict == "PASS" and out["workload"]["verdict"] != "PASS":
        v8_verdict = "NOT RUN"                 # flat memory under a workload that did not run proves nothing
    out["verdicts"] = {
        "10.8": v8_verdict,
        "10.9": "FAIL" if "FAIL" in (out["release"]["verdict"], out["orphans"]["verdict"])
                else ("NOT RUN" if "NOT RUN" in (out["release"]["verdict"], out["orphans"]["verdict"]) else "PASS"),
        "stability": out["stability"]["verdict"],
        "10.10": out["backtests"]["verdict"],
        "10.10_paper": ps["verdict"],
        "10.11": "PASS" if all(out["groups"][g].get("peak_kib") is not None for g in RELEASE_GROUPS)
                 and (out["groups"].get("workers", {}).get("peak_kib") is not None
                      or out["groups"].get("workers", {}).get("backtest_peak_rss_kib") is not None) else "NOT RUN",
    }
    return out


def diagnostic_metrics(samples: list[dict], events: list[dict]) -> dict:
    """Descriptive totals and browser process roles for the matched virtual-display run."""
    metrics = ("pss_kib", "fds", "sync_file_fds", "sysv_shm_kib", "n")
    by_sample = []
    series_by_role: dict[str, list[dict]] = {}
    for sample in samples:
        groups = sample["groups"]
        roles = {group: value for group, value in groups.items() if group != "workers"}
        roles.update({"webviews/" + role: value for role, value in groups["webviews"].get("by_kind", {}).items()})
        app = [groups["shell"], groups["webviews"]]
        roles["application_total"] = {metric: sum(row.get(metric, 0) for row in app) for metric in metrics}
        roles["application_total"]["memory_unreadable_pids"] = [p for row in app for p in row.get("memory_unreadable_pids", [])]
        roles["application_total"]["sync_file_unreadable"] = sum(row.get("sync_file_unreadable", 0) for row in app)
        by_sample.append((sample["t"], roles))
        for role, value in roles.items():
            series_by_role.setdefault(role, []).append(value)
    result = {}
    for role, rows in series_by_role.items():
        result[role] = {"samples_present": len(rows)}
        for metric in metrics:
            values = [r[metric] for r in rows if r.get(metric) is not None]
            if values:
                result[role][metric] = {"first": values[0], "last": values[-1],
                                        "median": med(values), "peak": max(values)}
        result[role]["samples_with_unreadable_memory"] = sum(bool(r.get("memory_unreadable_pids") or r.get("memory_unreadable")) for r in rows)
        result[role]["samples_with_unreadable_sync_files"] = sum(bool(r.get("sync_file_unreadable")) for r in rows)
    counts = {event: sum(e.get("event") == event and e.get("ok", True) and not e.get("error") for e in events)
              for event in ("cycle_start", "transient_opened", "transient_closed", "bench", "reconnect", "release_after")}
    # Idle samples after the settle period and before the next detach: compare
    # the two-window release state independent of transient window peaks.
    release_cycles = []
    end = max(t for t, _ in by_sample) + 1
    boundaries = sorted(e["t"] for e in events if e["event"] in ("cycle_start", "workload_done"))
    for event in events:
        if event["event"] != "release_after":
            continue
        start = event["t"]
        stop = next((t for t in boundaries if t > start), end)
        rows = [roles for t, roles in by_sample if start <= t < stop]
        if rows:
            roles = sorted({role for row in rows for role in row})
            release_cycles.append({"cycle": event.get("cycle"), "samples": len(rows), "roles": {
                role: {metric: med([row[role][metric] for row in rows if role in row and row[role].get(metric) is not None])
                       for metric in metrics} for role in roles}})
    return {"roles": result, "successful_events": counts, "release_cycles": release_cycles}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mem")
    ap.add_argument("--events")
    ap.add_argument("--json")
    ap.add_argument("--warmup", type=float, default=900)
    ap.add_argument("--level-window", type=float, default=300)
    ap.add_argument("--final-window", type=float, default=600)
    ap.add_argument("--cycle", type=float, default=600)
    ap.add_argument("--vdesk-diagnostic", action="store_true")
    a = ap.parse_args()
    samples = [json.loads(l) for l in open(a.mem) if l.strip()]
    events = [json.loads(l) for l in open(a.events) if l.strip()] if a.events else []
    if not samples:
        print("no samples", file=sys.stderr); return 2
    out = report(samples, sorted(events, key=lambda e: e["t"]), a)
    if a.vdesk_diagnostic:
        out["diagnostic"] = "vdesk software rendering, not a check 10 result"
        del out["verdicts"]
        out["diagnostic_metrics"] = diagnostic_metrics(samples, events)
        print(out["diagnostic"])
    if a.json:
        with open(a.json, "w") as f:
            json.dump(out, f, indent=1)
    for g in GROUPS:
        i = out["groups"][g]
        mib = lambda k: f"{i[k] / 1024:.0f} MiB" if i.get(k) is not None else "-"
        print(f"{g:9} peak {mib('peak_kib'):>9}  steady {mib('steady_kib'):>9}  growth {i.get('growth', '-'):8}"
              f" {str(i.get('growth_pct', '')) + '%' if 'growth_pct' in i else '':>7}  trend {i.get('trend', '-'):8}"
              f" presence {i.get('presence', '-')}")
    print("workload:", out["workload"]["verdict"], {k: out["workload"].get(k) for k in ("cycles", "cycles_not_counted", "late_priming")})
    if a.vdesk_diagnostic:
        print("Measured workload:", json.dumps(out["diagnostic_metrics"]["successful_events"]))
        print("Stability:", out["stability"]["verdict"], "live orphans:", out["orphans"]["pids"])
        return 1 if "FAIL" in (out["stability"]["verdict"], out["orphans"]["verdict"]) else 0
    print("verdicts:", json.dumps(out["verdicts"]))
    v = out["verdicts"].values()
    return 1 if "FAIL" in v else (3 if "NOT RUN" in v else 0)


if __name__ == "__main__":
    sys.exit(main())
