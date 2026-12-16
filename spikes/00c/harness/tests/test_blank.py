"""perf.py's blank-window measure: python3 -I spikes/00c/harness/tests/test_blank.py [real_chart.png]
A uniform window and a window with only its toolbar drawn must be blank; a real chart screenshot (optional
argument) must not."""
import os, subprocess, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import perf

def stddev(path):
    r = subprocess.run(["convert", path, "-gravity", "center", "-crop", "80%x65%+0+0", "+repage", "-format",
                        "%[fx:standard_deviation]", "info:"], capture_output=True, text=True)
    return float(r.stdout)

ok = True
with tempfile.TemporaryDirectory() as d:
    cases = {"uniform": ["xc:#0f1117"], "toolbar only": ["xc:#0f1117", "-fill", "#d1d4dc", "-draw", "rectangle 0,0 1280,40"],
             "toolbar + footer": ["xc:#0f1117", "-fill", "#d1d4dc", "-draw", "rectangle 0,0 1280,80", "-draw", "rectangle 0,780 1280,800"]}
    for name, args in cases.items():
        p = os.path.join(d, "x.png")
        subprocess.run(["convert", "-size", "1280x800", *args, p], check=True)
        v = stddev(p); blank = v < perf.BLANK_STDDEV; ok &= blank
        print(("ok  " if blank else "FAIL"), f"{name}: {v:.4f} -> blank")
if len(sys.argv) > 1:
    v = stddev(sys.argv[1]); ok &= v >= perf.BLANK_STDDEV
    print(("ok  " if v >= perf.BLANK_STDDEV else "FAIL"), f"real chart {os.path.basename(sys.argv[1])}: {v:.4f} -> not blank")
sys.exit(0 if ok else 1)
