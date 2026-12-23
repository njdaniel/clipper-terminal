#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Summarize measure.py JSON files: python3 -I summarize.py DIR"""
import json, os, statistics, sys

d = sys.argv[1]
for n in ("opentern", "sandchart", "clipper", "degenview"):
    p = os.path.join(d, f"{n}.json")
    if not os.path.exists(p):
        print(n, "missing"); continue
    r = json.load(open(p))
    g = r.get("gesture", {})
    soak = r.get("soak", [])
    line = {
        "name": n, "window_s": r.get("window_s"), "error": r.get("error"),
        "procs": r.get("procs"),
        "settle_pss": r.get("after_settle"), "idle_ups": r.get("idle_updates_per_s"),
        "gesture": g, "after_gesture": r.get("after_gesture"),
        "alive": r.get("alive_at_end"), "final": r.get("final"),
    }
    if soak:
        tot = [s["tree_pss_mib"] + s["cgroup_pss_mib"] for s in soak]
        line["soak_n"] = len(soak)
        line["soak_first_last_total_pss"] = (tot[0], tot[-1])
        line["soak_min_max_total_pss"] = (min(tot), max(tot))
        k = max(1, len(tot) // 4)
        line["soak_growth_last_quarter_vs_first_quarter_pct"] = round(
            100 * (statistics.median(tot[-k:]) / statistics.median(tot[:k]) - 1), 2)
    if r.get("hctl_bench_report"):
        rep = r["hctl_bench_report"]["report"]
        line["hctl"] = {k: rep.get(k) for k in ("median_fps", "p5_fps", "p99_frame_ms", "frames", "elapsed_ms",
                                                 "visible_bars", "loaded_bars", "shown_bars_median")}
        line["hctl_damage_ups"] = r.get("hctl_bench_damage_updates_per_s")
    print(json.dumps(line))
