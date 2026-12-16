"""10.2 rule in perf.py: python3 -I spikes/00c/harness/tests/test_perf_rules.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import perf

def run(**kw):
    r = {"mode": "unset", "window": "main", "run": 1, "seconds": 30, "frames": 1800, "median_fps": 60.0, "p5_fps": 55.0}
    r.update(kw); return r

def verdict(*rows):
    return perf.summarize([], list(rows), ["unset"])["unset"]["10.2"]

cases = [
    ("steady 60 FPS passes", verdict(run()), "PASS"),
    # 70% of frames at 16.7 ms, 30% at 100 ms: median 60 FPS but about 24 FPS overall
    ("median 60 with stalls fails (avg ~24)", verdict(run(frames=720, p5_fps=10.0)), "FAIL"),
    ("good average with a slow tail fails (p5 25)", verdict(run(p5_fps=25.0)), "FAIL"),
    ("a stalled second fails (worst 1 s window 12)", verdict(run(min_1s_fps=12)), "FAIL"),
    ("elapsed_ms is preferred over seconds", verdict(run(frames=900, elapsed_ms=30000)), "PASS"),
    ("any errored run fails", verdict(run(), {"mode": "unset", "error": "no report"}), "FAIL"),
    ("no runs is NOT RUN", verdict(), "NOT RUN"),
]
ok = 0
for name, got, want in cases:
    print(("ok  " if got == want else "FAIL"), name, got); ok += got == want
print(f"{ok}/{len(cases)} passed"); sys.exit(0 if ok == len(cases) else 1)
