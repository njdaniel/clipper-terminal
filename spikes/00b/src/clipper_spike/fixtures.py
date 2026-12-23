"""Synthetic OHLCV fixtures for proof 0C (D25: synthetic data with full provenance).

Deterministic: the same (symbol, timeframe) always yields the same bars, from a seeded geometric random walk.
Bars are continuous (24/7, UTC) so bar counts are exact for the chart benchmarks (5k first chart, 10k pan/zoom).
No real market data, no corporate actions.

D39: with CLIPPER_REAL_DATA set, real development symbols (realdata.py, Binance public trades through the
NautilusTrader catalog) are served beside the fixtures through the same functions, with their own provenance.
"""

from __future__ import annotations

import functools
import hashlib
import math
import random

from . import realdata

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
# D37/D38: one market across timeframes. Only 1m is generated; every other timeframe is aggregated from it (as
# bars will be aggregated from ticks), so a drawing or an indicator lines up on every timeframe. History is the
# 1m history (100k minutes, about 69 days), so coarse timeframes are short (1d: 69 bars).
COHERENT = {"SYNM": (100.0, 0.30)}
SYMBOLS.update(COHERENT)
REAL = set(realdata.symbols())          # D39: real development data; every timeframe aggregated from 1m
SYMBOLS.update({sym: (None, None) for sym in REAL})


def seed_for(symbol: str, timeframe: str) -> int:
    h = hashlib.sha256(f"{BASE_SEED}:{symbol}:{timeframe}".encode()).digest()
    return int.from_bytes(h[:8], "big")


def history(symbol: str, timeframe: str) -> int:
    """Bars in the (symbol, timeframe) series."""
    if symbol in REAL:
        return len(realdata.columns(symbol)["t"]) * TIMEFRAMES["1m"] // TIMEFRAMES[timeframe]
    if symbol in COHERENT:
        return HISTORY["1m"] * TIMEFRAMES["1m"] // TIMEFRAMES[timeframe]
    return HISTORY[timeframe]


def provenance(symbol: str, timeframe: str) -> dict:
    if symbol in REAL:
        t = realdata.columns(symbol)["t"]
        out = {**realdata.provenance(symbol), "start": t[0], "end": t[-1] + 60, "bars": history(symbol, timeframe),
               "bar_seconds": TIMEFRAMES[timeframe], "real_market_data": True}
        if timeframe != "1m":
            out["aggregated_from"] = "1m"
        return out
    price, vol = SYMBOLS[symbol]
    n = history(symbol, timeframe)
    out = {"generator": GENERATOR, "generator_version": GENERATOR_VERSION, "seed": seed_for(symbol, timeframe),
           "base_seed": BASE_SEED, "start_price": price, "annual_volatility": vol,
           "start": END - n * TIMEFRAMES[timeframe], "end": END, "bars": n,
           "bar_seconds": TIMEFRAMES[timeframe], "substeps_per_bar": SUBSTEPS, "session": "continuous 24/7 UTC",
           "corporate_actions": "none (synthetic; no splits or dividends)", "real_market_data": False}
    if symbol in COHERENT and timeframe != "1m":
        out.update(seed=seed_for(symbol, "1m"), aggregated_from="1m")
    return out


@functools.lru_cache(maxsize=32)
def series(symbol: str, timeframe: str) -> tuple[list, list, list, list, list, list]:
    """All HISTORY[timeframe] bars as columns (t, o, h, l, c, v); prices rounded to 0.01."""
    if symbol not in SYMBOLS or timeframe not in TIMEFRAMES:
        raise KeyError(f"{symbol}/{timeframe}")
    if (symbol in COHERENT or symbol in REAL) and timeframe != "1m":
        return _aggregate(series(symbol, "1m"), TIMEFRAMES[timeframe] // TIMEFRAMES["1m"])
    if symbol in REAL:
        d = realdata.columns(symbol)
        return d["t"], d["o"], d["h"], d["l"], d["c"], d["v"]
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


def _aggregate(cols: tuple, k: int) -> tuple[list, list, list, list, list, list]:
    """Bars of k consecutive finer bars each: first open, max high, min low, last close, summed volume. The finer
    series ends at END and its length is a multiple of k, so coarse bars sit on their own boundaries."""
    t, o, h, l, c, v = cols
    n = len(t) // k
    r = (lambda x: round(x, 8)) if any(isinstance(x, float) for x in v[:1]) else (lambda x: x)
    first = len(t) - n * k
    T, O, H, L, C, V = [], [], [], [], [], []
    for j in range(n):
        a, b = first + j * k, first + (j + 1) * k
        T.append(t[a]); O.append(o[a]); H.append(max(h[a:b])); L.append(min(l[a:b])); C.append(c[b - 1])
        V.append(r(sum(v[a:b])))
    return T, O, H, L, C, V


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
            "coherent_symbols": {sym: {tf: history(sym, tf) for tf in TIMEFRAMES} for sym in COHERENT},
            "real_symbols": {sym: {"bars": {tf: history(sym, tf) for tf in TIMEFRAMES},
                                   "provider": realdata.provenance(sym)["provider"],
                                   "licence": realdata.provenance(sym)["licence"],
                                   "attribution": realdata.provenance(sym)["attribution"]} for sym in sorted(REAL)},
            "provenance": {"generator": GENERATOR, "generator_version": GENERATOR_VERSION, "base_seed": BASE_SEED,
                           "real_market_data": False, "note": "fixtures only; real_symbols carry their own"}}
