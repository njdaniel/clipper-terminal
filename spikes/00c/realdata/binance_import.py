"""Import Binance public spot trades into a NautilusTrader Parquet catalog, read them back, and derive 1m bars
with exchange-flagged buy/sell volume for the prototype chart service.

Development data only (D39): crypto, outside ADR-012's alpha scope. Licence CC BY-NC-SA 4.0 with Binance's
terms (personal, non-commercial; attribution "Binance Vision"). Nothing this script reads or writes belongs in
the repo: the raw zips, the catalog and the derived file stay under --out. Only the summary JSON (counts,
hashes, check results; no rows) is meant for evidence.

Run with the stock NautilusTrader 2.0.0rc9 environment, isolated:
  nautilus-venv/bin/python -I binance_import.py --raw <dir of zips + .CHECKSUM> --out <data dir> \
      --symbol BTCUSDT --days 2026-12-14 ... --summary <evidence json>

Checks, per day:
  1. every zip matches its published SHA-256 (.CHECKSUM);
  2. catalog round trip: TradeTicks read back from the catalog equal the CSV rows (count, ids, prices, sizes,
     aggressor side, timestamps), compared by a running hash over the canonical row tuple;
  3. bars from ticks: 1m OHLCV, trade count and taker-buy volume built from the read-back ticks equal Binance's
     own 1m klines for that day, bar for bar.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import sys
import time
import zipfile
from datetime import datetime, timezone

from nautilus_trader.model import (AggressorSide, Currency, CurrencyPair, InstrumentId, Price, Quantity, Symbol,
                                   TradeId, TradeTick)
from nautilus_trader.persistence import ParquetDataCatalog

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "00b", "src"))
from clipper_spike import catalog_provenance  # noqa: E402  (pure Python: A4 provenance beside the catalog data)

PRICE_PREC, SIZE_PREC = 2, 5              # BTCUSDT spot: tick 0.01, lot step 0.00001
SCALE_P, SCALE_Q = 10 ** PRICE_PREC, 10 ** SIZE_PREC
CHUNK = 500_000
LICENCE = {"provider": "Binance public data (data.binance.vision)", "licence": "CC BY-NC-SA 4.0",
           "terms": "personal, non-commercial use; attribution to Binance Vision; development data only (D39)",
           "attribution": "Data: Binance Vision (data.binance.vision)"}


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def verify(path: str) -> str:
    want = open(path + ".CHECKSUM").read().split()[0]
    got = sha256(path)
    if got != want:
        raise SystemExit(f"checksum mismatch: {path}")
    return got


def ns(ts: str) -> int:
    """Binance spot timestamps are microseconds from 2025; milliseconds before."""
    v = int(ts)
    return v * 1000 if v >= 10 ** 15 else v * 1_000_000


def fixed(s: str, scale: int) -> int:
    """Exact fixed-point integer from a decimal string; refuses digits beyond the scale."""
    whole, _, frac = s.partition(".")
    digits = len(str(scale)) - 1
    if frac[digits:].strip("0"):
        raise ValueError(f"{s} has more than {digits} decimals")
    return int(whole) * scale + int((frac + "0" * digits)[:digits] or 0)


def rows(zpath: str):
    z = zipfile.ZipFile(zpath)
    with z.open(z.namelist()[0]) as h:
        for r in csv.reader(io.TextIOWrapper(h, "ascii")):
            if r and r[0].isdigit():
                yield r


def instrument(symbol: str) -> CurrencyPair:
    base, quote = symbol[:-4], symbol[-4:]
    return CurrencyPair(InstrumentId.from_str(f"{symbol}.BINANCE"), Symbol(symbol), Currency.from_str(base),
                        Currency.from_str(quote), PRICE_PREC, SIZE_PREC, Price(0.01, PRICE_PREC),
                        Quantity(0.00001, SIZE_PREC), 0, 0)


def row_key(tid: int, p: int, q: int, buy: bool, t: int) -> bytes:
    return f"{tid},{p},{q},{int(buy)},{t}\n".encode()


def import_day(cat: ParquetDataCatalog, iid: InstrumentId, zpath: str) -> dict:
    h, n, batch, first, last = hashlib.sha256(), 0, [], None, None
    for r in rows(zpath):
        tid, p, q, t = int(r[0]), fixed(r[1], SCALE_P), fixed(r[2], SCALE_Q), ns(r[4])
        buy = r[5] == "False"             # is_buyer_maker False: the buyer took liquidity
        # Catalog files cover closed, disjoint [first, last] intervals and real trades share timestamps, so a
        # file may only end where the timestamp changes.
        if len(batch) >= CHUNK and t != last:
            cat.write_trade_ticks(batch)
            batch = []
        h.update(row_key(tid, p, q, buy, t))
        batch.append(TradeTick(iid, Price(p / SCALE_P, PRICE_PREC), Quantity(q / SCALE_Q, SIZE_PREC),
                               AggressorSide.BUY if buy else AggressorSide.SELL, TradeId(r[0]), t, t))
        first = first if first is not None else t
        last, n = t, n + 1
    if batch:
        cat.write_trade_ticks(batch)
    return {"rows": n, "sha256_rows": h.hexdigest(), "first_ns": first, "last_ns": last}


def read_back(cat: ParquetDataCatalog, iid: InstrumentId, start: int, end: int) -> tuple[dict, dict]:
    """Ticks in [start, end] from the catalog: their canonical hash and 1m bars built from them."""
    ticks = cat.query_trade_ticks([str(iid)], start=start, end=end)
    h, bars, prev = hashlib.sha256(), {}, -1
    for k in ticks:
        t = k.ts_event
        if t < prev:
            raise SystemExit("catalog ticks out of order")
        prev = t
        p = round(k.price.as_double() * SCALE_P)
        q = round(k.size.as_double() * SCALE_Q)
        buy = k.aggressor_side == AggressorSide.BUY
        h.update(row_key(int(str(k.trade_id)), p, q, buy, t))
        m = t // 60_000_000_000 * 60
        b = bars.get(m)
        if b is None:
            bars[m] = [p, p, p, p, q, 1, q if buy else 0]
        else:
            b[1] = max(b[1], p); b[2] = min(b[2], p); b[3] = p
            b[4] += q; b[5] += 1; b[6] += q if buy else 0
    return {"rows": len(ticks), "sha256_rows": h.hexdigest()}, bars


def klines(zpath: str) -> dict:
    out = {}
    for r in rows(zpath):
        out[ns(r[0]) // 1_000_000_000] = [fixed(r[1], SCALE_P), fixed(r[2], SCALE_P), fixed(r[3], SCALE_P),
                                          fixed(r[4], SCALE_P), fixed(r[5], SCALE_Q), int(r[8]),
                                          fixed(r[9], SCALE_Q)]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--days", nargs="+", required=True)
    ap.add_argument("--summary", required=True)
    a = ap.parse_args()
    catdir = os.path.join(a.out, "catalog")
    os.makedirs(catdir, exist_ok=True)
    cat = ParquetDataCatalog(catdir)
    inst = instrument(a.symbol)
    cat.write_instruments([inst])
    iid = inst.id
    cols = {k: [] for k in ("t", "o", "h", "l", "c", "v", "buy", "sell", "trades")}
    summary = {"symbol": a.symbol, "instrument_id": str(iid), "nautilus_trader": __import__("nautilus_trader").__version__,
               **LICENCE, "days": []}
    for day in sorted(a.days):
        t0 = time.monotonic()
        tz, kz = (os.path.join(a.raw, f"{a.symbol}-{k}-{day}.zip") for k in ("trades", "1m"))
        rec = {"day": day, "trades_zip_sha256": verify(tz), "klines_zip_sha256": verify(kz),
               # when the zip was downloaded (its file time), for the dataset record (A4)
               "retrieved": dt.datetime.fromtimestamp(os.path.getmtime(tz), dt.timezone.utc).date().isoformat()}
        src = import_day(cat, iid, tz)
        got, bars = read_back(cat, iid, src["first_ns"], src["last_ns"])
        k = klines(kz)
        mism = [m for m in sorted(set(k) | set(bars)) if k.get(m) != bars.get(m)]
        rec.update(source_rows=src["rows"], catalog_rows=got["rows"],
                   round_trip_ok=src["rows"] == got["rows"] and src["sha256_rows"] == got["sha256_rows"],
                   sha256_rows=src["sha256_rows"], bars=len(bars), kline_bars=len(k),
                   bars_match_klines=not mism, bar_mismatches=len(mism), first_mismatch=mism[:3],
                   seconds=round(time.monotonic() - t0, 1))
        summary["days"].append(rec)
        print(json.dumps(rec), flush=True)
        day0 = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())
        for i in range(1440):             # one row per minute of the day; a minute with no trades repeats the close
            m = day0 + 60 * i
            b = bars.get(m)
            if b is None:
                c = cols["c"][-1] if cols["c"] else None
                if c is None:
                    raise SystemExit(f"no trades in the first minute of {day}")
                b = [round(c * SCALE_P)] * 4 + [0, 0, 0]
            p = [x / SCALE_P for x in b[:4]]
            cols["t"].append(m); cols["o"].append(p[0]); cols["h"].append(p[1]); cols["l"].append(p[2])
            cols["c"].append(p[3]); cols["v"].append(b[4] / SCALE_Q); cols["buy"].append(b[6] / SCALE_Q)
            cols["sell"].append((b[4] - b[6]) / SCALE_Q); cols["trades"].append(b[5])
    summary["ok"] = all(d["round_trip_ok"] and d["bars_match_klines"] for d in summary["days"])
    derived = {"symbol": a.symbol, "bar_seconds": 60, "columns": cols,
               "provenance": {**LICENCE, "real_market_data": True, "instrument_id": str(iid),
                              "built_from": "TradeTick read back from the NautilusTrader Parquet catalog",
                              "aggressor": "exchange flag (is_buyer_maker), not inferred",
                              "days": [d["day"] for d in summary["days"]],
                              "trades_zip_sha256": {d["day"]: d["trades_zip_sha256"] for d in summary["days"]},
                              "session": "continuous 24/7; VWAP and CVD reset at 00:00 UTC",
                              "retrieved": min(d["retrieved"] for d in summary["days"]),   # A4 dataset record
                              "plan": "public bulk files (no account)"}}
    # A4: the dataset's record in the catalog itself, beside data/trades/<instrument>/ (days accumulate over runs)
    prev = next((e["record"] for e in catalog_provenance.read_all(catdir) if e["instrument_id"] == str(iid)
                 and e["data_type"] == "trades"), {})
    days = sorted(set(prev.get("days", [])) | {d["day"] for d in summary["days"]})
    catalog_provenance.write(catdir, "trades", str(iid), {
        **LICENCE, "real_market_data": True, "plan": "public bulk files (no account)", "licence_ends": None,
        "retrieved": min(([prev["retrieved"]] if prev.get("retrieved") else []) + [d["retrieved"] for d in summary["days"]]),
        "days": days, "trades_zip_sha256": {**prev.get("trades_zip_sha256", {}),
                                            **{d["day"]: d["trades_zip_sha256"] for d in summary["days"]}}})
    with open(os.path.join(a.out, f"{a.symbol}-derived-1m.json"), "w") as f:
        json.dump(derived, f, separators=(",", ":"))
    with open(a.summary, "w") as f:
        json.dump(summary, f, indent=1)
    print("ok" if summary["ok"] else "FAILED")
    sys.exit(0 if summary["ok"] else 1)


if __name__ == "__main__":
    main()
