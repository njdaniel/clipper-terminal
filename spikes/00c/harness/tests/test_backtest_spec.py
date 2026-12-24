"""Backtest worker checks that need no engine: python3 -I spikes/00c/harness/tests/test_backtest_spec.py

1. expected_signals (what the worker checks the engine against) is the service's /v1/trades rule
   (indicators._crossover_full) on the full history of every fixture series.
2. parse_spec rejects bad input and clamps bars.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "00b", "src"))
from clipper_spike import backtest_worker as bw, fixtures, indicators

ok = True
for sym in sorted(fixtures.SYMBOLS):
    for tf in ("1m", "1h"):
        closes = fixtures.series(sym, tf)[4]
        mine = bw.expected_signals(closes, 10, 30)
        theirs = [(t["i"], t["side"]) for t in indicators._crossover_full(sym, tf, 10, 30)]
        same = mine == theirs
        ok &= same
        print(("ok  " if same else "FAIL"), f"{sym} {tf}: {len(mine)} signals vs service {len(theirs)}")

def rejects(spec):
    try:
        bw.parse_spec(spec); return False
    except (ValueError, TypeError, KeyError):
        return True

for spec in ('{"symbol": "NOPE"}', '{"timeframe": "2m"}', '{"fast": 30, "slow": 10}', '{"qty": 0}', '{"slow": 501, "fast": 2}'):
    r = rejects(spec); ok &= r
    print(("ok  " if r else "FAIL"), "rejects", spec)
clamped = bw.parse_spec('{"timeframe": "1d", "bars": 10000000}')["bars"] == fixtures.HISTORY["1d"]
ok &= clamped
print(("ok  " if clamped else "FAIL"), "bars clamped to the series length")
sys.exit(0 if ok else 1)
