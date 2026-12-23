"""Draft F2: the trades of a NautilusTrader catalog as a flat tick file for the prototype service's replay mode.

The service's environment has no Parquet reader, so this reads the TradeTicks back from the catalog (as
binance_import.py does) and writes fixed records the service maps into memory and binary-searches by time:
  <out>/<SYMBOL>-ticks.bin   records "<qqqb": ts_event ns, price * 10^price_prec, size * 10^size_prec, side
                             (1: buyer aggressor, -1: seller aggressor), in time order
  <out>/<SYMBOL>-ticks.json  the header: record format, count, scales, sha256 of the .bin, licence (D39)

Development data only (D39): both files stay beside the derived bars under CLIPPER_REAL_DATA, never in the repo.
Only the summary (counts, hashes, check results; no rows) is meant for evidence.

Check: 1m bars rebuilt from the written records (OHLCV, trade count, buy volume) equal <SYMBOL>-derived-1m.json
bar for bar (which binance_import.py checked against Binance's own klines).

  nautilus-venv/bin/python -I replay_ticks.py --data <dir with catalog/ and the derived file> --symbol BTCUSDT \
      --summary <evidence json>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import time

from nautilus_trader.model import AggressorSide
from nautilus_trader.persistence import ParquetDataCatalog

REC = struct.Struct("<qqqb")
DAY_NS = 86_400 * 1_000_000_000


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--venue", default="BINANCE")
    ap.add_argument("--price-prec", type=int, default=2)
    ap.add_argument("--size-prec", type=int, default=5)
    ap.add_argument("--summary", required=True)
    a = ap.parse_args()
    t_start = time.monotonic()
    with open(os.path.join(a.data, f"{a.symbol}-derived-1m.json")) as f:
        derived = json.load(f)
    cols = derived["columns"]
    ps, qs = 10 ** a.price_prec, 10 ** a.size_prec
    cat = ParquetDataCatalog(os.path.join(a.data, "catalog"))
    iid = f"{a.symbol}.{a.venue}"
    t0 = cols["t"][0]
    days = len(cols["t"]) // 1440
    out = os.path.join(a.data, f"{a.symbol}-ticks.bin")
    tmp = out + ".part"
    h, n, prev, per_day = hashlib.sha256(), 0, -1, []
    bars = {}
    with open(tmp, "wb") as f:
        for d in range(days):
            lo = (t0 + d * 86400) * 1_000_000_000
            ticks = cat.query_trade_ticks([iid], start=lo, end=lo + DAY_NS - 1)
            buf = bytearray()
            for k in ticks:
                ts = k.ts_event
                if ts < prev:
                    raise SystemExit("catalog ticks out of order")
                prev = ts
                p, q = round(k.price.as_double() * ps), round(k.size.as_double() * qs)
                side = 1 if k.aggressor_side == AggressorSide.BUY else -1
                buf += REC.pack(ts, p, q, side)
                m = ts // 60_000_000_000 * 60
                b = bars.get(m)
                if b is None:
                    bars[m] = [p, p, p, p, q, 1, q if side > 0 else 0]
                else:
                    b[1] = max(b[1], p); b[2] = min(b[2], p); b[3] = p
                    b[4] += q; b[5] += 1; b[6] += q if side > 0 else 0
            f.write(buf); h.update(buf)
            per_day.append(len(ticks)); n += len(ticks)
            print(json.dumps({"day": d, "ticks": len(ticks), "seconds": round(time.monotonic() - t_start, 1)}), flush=True)
            del ticks, buf
    mism = 0
    first = None
    for i, m in enumerate(cols["t"]):
        b = bars.get(m)
        want = [round(cols["o"][i] * ps), round(cols["h"][i] * ps), round(cols["l"][i] * ps), round(cols["c"][i] * ps),
                round(cols["v"][i] * qs), cols["trades"][i], round(cols["buy"][i] * qs)]
        got = b if b is not None else [round(cols["c"][i] * ps)] * 4 + [0, 0, 0]
        if got != want:
            mism += 1
            first = first or m
    os.replace(tmp, out)
    head = {"symbol": a.symbol, "instrument_id": iid, "record": REC.format, "count": n, "price_scale": ps, "size_scale": qs,
            "fields": ["ts_event_ns", "price_scaled", "size_scaled", "side (1 buyer aggressor, -1 seller aggressor)"],
            "sha256": h.hexdigest(), "built_from": "TradeTick read back from the NautilusTrader Parquet catalog",
            "licence": derived["provenance"].get("licence"), "terms": derived["provenance"].get("terms"),
            "attribution": derived["provenance"].get("attribution")}
    with open(os.path.join(a.data, f"{a.symbol}-ticks.json"), "w") as f:
        json.dump(head, f, indent=1)
    summary = {"symbol": a.symbol, "ticks": n, "ticks_per_day": per_day, "sha256_ticks_bin": h.hexdigest(),
               "bytes": n * REC.size, "minutes": len(cols["t"]), "bars_rebuilt_match_derived": mism == 0,
               "bar_mismatches": mism, "first_mismatch_minute": first,
               "nautilus_trader": __import__("nautilus_trader").__version__,
               "seconds": round(time.monotonic() - t_start, 1)}
    with open(a.summary, "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary))
    sys.exit(0 if mism == 0 else 1)


if __name__ == "__main__":
    main()
