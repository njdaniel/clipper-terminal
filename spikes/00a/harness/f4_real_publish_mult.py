"""Build the publishable F4 size-multiple sweep evidence (D29: aggregates only) from local results.
Usage: python f4_real_publish_mult.py <inventory_dir> <out_json> <horizon_s>=<local_dir> [<horizon_s>=<local_dir> ...]
Each <local_dir> holds a scored F4_PROBESET=mult run (f4_real_experiment.py ... score) at that horizon.
Everything written passes f4_real_guard.publishable(): counts, unitless ratios, config, input SHA-256,
contract and date. No prices, sizes, timestamps or order ids."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import f4_real_guard as g

inv = json.loads((g.local_out(sys.argv[1]) / "inventory.json").read_text())
grid = {}
for arg in sys.argv[3:]:
    h, d = arg.split("=", 1)
    grid[f"horizon_{int(h)}s"] = json.loads((g.local_out(d) / "PUBLISHABLE_aggregate.json").read_text())["counts_by_config"]

out = g.publishable({
    "input_sha256": inv["input_sha256"], "contract": "MESU6 (Nautilus id MESU26.GLBX), GLBX.MDP3 mbo, MES.FUT parent",
    "date": "2026-07-15",
    "config": {"engine": "stock PyPI nautilus_trader 2.0.0rc9", "probe_set": "F4_PROBESET=mult",
               "windows_utc": ["13:35-13:45", "16:00-16:10", "19:45-19:55"],
               "probes_per_window": {"x3": 10, "x5": 10, "x10": 10, "x20": 10},
               "probe": "aggressive limit at the opposite best, qty = multiple x that level's aggregate displayed size; "
                        "one probe every 15 s in the order x3, x5, x10, x20; sides alternate; cancelled at the horizon",
               "gate": "release on first strictly later event batch; cancel at horizon",
               "venue": "MARGIN/NETTING, zero fees, FillModel(), latency 0, trade_execution on",
               "trades": "from databento-dbn decode at ts_recv-1ns (Nautilus MBO decode drops T/F records)",
               "instrument": "constructed from public CME spec (tick 0.25, multiplier 5)"},
    "counts_by_config": grid,
    "notes": "Truth = order-identity model from raw records (independent decoder). Aggregates only per D29. "
             "max_probe_ratio = largest per-probe engine/truth fill ratio; truth_fill_fraction = truth fills / "
             "requested quantity, summed over the probes of that kind.",
})
Path(sys.argv[2]).write_text(json.dumps(out, indent=1))
print(json.dumps({k: sorted(v) for k, v in grid.items()}))
