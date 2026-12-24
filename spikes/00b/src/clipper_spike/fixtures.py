"""Synthetic OHLCV fixtures for proof 0C (D25: synthetic data with full provenance).

Deterministic: the same (symbol, timeframe) always yields the same bars, from a seeded geometric random walk.
Bars are continuous (24/7, UTC) so bar counts are exact for the chart benchmarks (5k first chart, 10k pan/zoom).
No real market data, no corporate actions.
"""

from __future__ import annotations

import functools
import hashlib
import math
import random

GENERATOR = "clipper_spike.fixtures.random_walk"
GENERATOR_VERSION = 2   # v2: every series ends at END; history capped per timeframe (v1 ran daily bars to 2299)
BASE_SEED = 20261213
END = 1796083200    # 2026-12-01T00:00:00Z: the bar after the last one in every series
MAX_BARS = 100_000
HISTORY = {"1m": 100_000, "5m": 100_000, "15m": 100_000, "1h": 87_600, "1d": 3_650}   # 1h and 1d: 10 years

SYMBOLS = {  # symbol -> (start price, annualised volatility)
    "SYNA": (100.0, 0.25),
    "SYNB": (42.0, 0.45),
    "SYNC": (2500.0, 0.15),
    "SYND": (7.5, 0.80),
}
TIMEFRAMES = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400}
SUBSTEPS = 4


def seed_for(symbol: str, timeframe: str) -> int:
    h = hashlib.sha256(f"{BASE_SEED}:{symbol}:{timeframe}".encode()).digest()
    return int.from_bytes(h[:8], "big")


def provenance(symbol: str, timeframe: str) -> dict:
    price, vol = SYMBOLS[symbol]
    return {"generator": GENERATOR, "generator_version": GENERATOR_VERSION, "seed": seed_for(symbol, timeframe),
            "base_seed": BASE_SEED, "start_price": price, "annual_volatility": vol,
            "start": END - HISTORY[timeframe] * TIMEFRAMES[timeframe], "end": END, "bars": HISTORY[timeframe],
            "bar_seconds": TIMEFRAMES[timeframe], "substeps_per_bar": SUBSTEPS, "session": "continuous 24/7 UTC",
            "corporate_actions": "none (synthetic; no splits or dividends)", "real_market_data": False}


@functools.lru_cache(maxsize=32)
def series(symbol: str, timeframe: str) -> tuple[list, list, list, list, list, list]:
    """All HISTORY[timeframe] bars as columns (t, o, h, l, c, v); prices rounded to 0.01."""
    if symbol not in SYMBOLS or timeframe not in TIMEFRAMES:
        raise KeyError(f"{symbol}/{timeframe}")
    rng = random.Random(seed_for(symbol, timeframe))
    price, vol = SYMBOLS[symbol]
    secs = TIMEFRAMES[timeframe]
    sigma = vol * math.sqrt(secs / (365 * 86400) / SUBSTEPS)
    t, o, h, l, c, v = [], [], [], [], [], []
    n = HISTORY[timeframe]
    for i in range(n):
        op = hi = lo = price
        for _ in range(SUBSTEPS):
            price *= math.exp(rng.gauss(0.0, sigma))
            hi, lo = max(hi, price), min(lo, price)
        t.append(END - (n - i) * secs)
        o.append(round(op, 2))
        h.append(round(hi, 2))
        l.append(round(lo, 2))
        c.append(round(price, 2))
        v.append(int(rng.lognormvariate(8.0, 0.6)))
    return t, o, h, l, c, v


def sma(closes: list, period: int, start: int, end: int) -> list:
    """Simple moving average of closes over [start, end); None until `period` closes exist (service-computed)."""
    lo = max(0, start - period + 1)          # acc always holds closes[lo..i]
    out, acc = [], sum(closes[lo:start])
    for i in range(start, end):
        acc += closes[i]
        if i - lo + 1 > period:
            acc -= closes[lo]
            lo += 1
        out.append(round(acc / period, 4) if i + 1 >= period else None)
    return out


def bars(symbol: str, timeframe: str, count: int, end: int | None = None, sma_period: int = 0) -> dict:
    """The `count` bars ending before index `end` (default: the last bar), columnar, with an optional SMA."""
    t, o, h, l, c, v = series(symbol, timeframe)
    end = len(t) if end is None else max(0, min(end, len(t)))
    start = max(0, end - max(0, count))
    extra = {"sma": {"period": sma_period, "values": sma(c, sma_period, start, end)}} if sma_period > 0 else {}
    return {**extra, "symbol": symbol, "timeframe": timeframe, "start_index": start, "end_index": end,
            "t": t[start:end], "o": o[start:end], "h": h[start:end], "l": l[start:end], "c": c[start:end],
            "v": v[start:end], "provenance": provenance(symbol, timeframe)}


def catalog() -> dict:
    return {"symbols": sorted(SYMBOLS), "timeframes": list(TIMEFRAMES), "max_bars": MAX_BARS,
            "bars_per_timeframe": HISTORY, "last_bar_before": END,
            "provenance": {"generator": GENERATOR, "generator_version": GENERATOR_VERSION, "base_seed": BASE_SEED,
                           "real_market_data": False}}
