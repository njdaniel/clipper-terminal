"""D37 prototype: trades and quotes to per-bar buy and sell volume (measured volume delta), and a synthetic tape.

Volume delta is buy-initiated minus sell-initiated volume. Real feeds give trades and quotes; this module
classifies each trade's aggressor side with the Lee–Ready rule and sums sides per bar:
* price above the prevailing quote midpoint: buy; below: sell (the quote rule);
* at the midpoint: the tick rule, against the last trade at a different price (uptick: buy, downtick: sell);
* no prevailing quote and no earlier different price: unclassified, reported apart, never guessed.
The prevailing quote is the last one strictly before the trade.

Until a provider is chosen (D5) the only tape is a deterministic synthetic one per fixture bar, made from the bar
(it opens at the open, touches the high and the low, closes at the close, and its sizes sum to the bar's volume)
with its own seed, so the fixture bars themselves are unchanged. Real trades and quotes go through the same
classify() and aggregate(). Throwaway prototype (informs Epic 03/07).
"""
from __future__ import annotations

import bisect
import functools
import hashlib
import random

from . import fixtures

TAPE_GENERATOR = "clipper_spike.tape.synthetic_tape"
TAPE_VERSION = 2   # v2: the high and the low are always printed (v1 missed them on ~10% of bars; F2 replay)


def classify(trades, quotes, last_px: float | None = None) -> list:
    """Aggressor side of each trade: "buy", "sell" or None. trades: (time, price, size) in time order;
    quotes: (time, bid, ask) in time order; last_px: the last trade price before these, if known."""
    qt = [q[0] for q in quotes]
    out, tick = [], None                             # tick: direction of the last price change (zero ticks keep it)
    for t, px, _size in trades:
        if last_px is not None and px != last_px:
            tick = "buy" if px > last_px else "sell"
        last_px = px
        k = bisect.bisect_left(qt, t) - 1               # last quote strictly before the trade
        mid = (quotes[k][1] + quotes[k][2]) / 2 if k >= 0 else None
        if mid is not None and px > mid:
            out.append("buy")
        elif mid is not None and px < mid:
            out.append("sell")
        else:
            out.append(tick)                          # at the midpoint or no quote: the tick rule (None if no tick yet)
    return out


def aggregate(trades: list[tuple], sides: list, t0: int, bar_seconds: int, nbars: int) -> dict:
    """Per-bar buy, sell and unclassified volume for bars starting at t0, t0 + bar_seconds, ..."""
    buy, sell, unk = [0] * nbars, [0] * nbars, [0] * nbars
    for (t, _px, size), side in zip(trades, sides):
        i = int((t - t0) // bar_seconds)
        if 0 <= i < nbars:
            (buy if side == "buy" else sell if side == "sell" else unk)[i] += size
    return {"buy": buy, "sell": sell, "unclassified": unk}


def _seed(symbol: str, timeframe: str, i: int) -> int:
    h = hashlib.sha256(f"tape:{fixtures.BASE_SEED}:{symbol}:{timeframe}:{i}".encode()).digest()
    return int.from_bytes(h[:8], "big")


def synthetic_tape(symbol: str, timeframe: str, i: int) -> tuple[tuple, tuple]:
    """Trades and quotes inside fixture bar i, deterministic. Each trade is printed at the ask (a buyer lifted it)
    or the bid (a seller hit it), or now and then at the midpoint; buyers are more likely on a rising step."""
    t, o, h, l, c, v = fixtures.series(symbol, timeframe)
    secs = fixtures.TIMEFRAMES[timeframe]
    if v[i] <= 0:
        return (), ()
    rng = random.Random(_seed(symbol, timeframe, i))
    k = max(4, min(12, v[i] // 250))
    way = [o[i], h[i], l[i], c[i]] if rng.random() < 0.5 else [o[i], l[i], h[i], c[i]]
    path = []
    for j in range(k):                                # piecewise-linear through the waypoints, small noise inside
        x = 3 * j / (k - 1)
        s = min(2, int(x))
        p = way[s] + (way[s + 1] - way[s]) * (x - s)
        if 0 < j < k - 1:
            p += rng.gauss(0, (h[i] - l[i]) * 0.05)
        path.append(round(min(h[i], max(l[i], p)), 2))
    # v2: print the second and third waypoints exactly (the high and the low, in the walk's order), so trades built
    # into a bar (F2 replay) give the bar's OHLC; with k - 1 not a multiple of 3 v1 passed between them.
    path[round((k - 1) / 3)], path[round(2 * (k - 1) / 3)] = way[1], way[2]
    w = [rng.random() + 0.05 for _ in range(k)]
    sizes = [int(v[i] * x / sum(w)) for x in w]
    sizes[-1] += v[i] - sum(sizes)
    trades, quotes = [], []
    prev = o[i]
    for j, px in enumerate(path):
        tt = t[i] + (j + 0.5) * secs / k
        spread = max(0.01, round(px * 0.0004, 2))
        p_buy = 0.75 if px > prev else 0.25 if px < prev else 0.5
        r = rng.random()
        if r < 0.08:                                  # at the midpoint: the tick rule decides
            bid, ask = px - spread / 2, px + spread / 2
        elif r < 0.08 + 0.92 * p_buy:                 # buyer lifts the ask
            bid, ask = px - spread, px
        else:                                         # seller hits the bid
            bid, ask = px, px + spread
        quotes.append((tt - min(1.0, secs / (4 * k)), round(bid, 4), round(ask, 4)))
        trades.append((tt, px, sizes[j]))
        prev = px
    return tuple(trades), tuple(quotes)


CHUNK = 1000


@functools.lru_cache(maxsize=512)
def _chunk(symbol: str, timeframe: str, k: int) -> tuple[tuple, tuple, tuple]:
    """Buy, sell and unclassified volume for fixture bars [k * CHUNK, (k + 1) * CHUNK). Each bar is classified on
    its own, the tick rule starting from the previous bar's close (the synthetic tape's last trade before it), so
    a bar's result never depends on which range a request asked for."""
    t, o, h, l, c, v = fixtures.series(symbol, timeframe)
    secs = fixtures.TIMEFRAMES[timeframe]
    buy, sell, unk = [], [], []
    for i in range(k * CHUNK, min(len(t), (k + 1) * CHUNK)):
        trades, quotes = synthetic_tape(symbol, timeframe, i)
        a = aggregate(trades, classify(trades, quotes, c[i - 1] if i else None), t[i], secs, 1)
        buy.append(a["buy"][0]); sell.append(a["sell"][0]); unk.append(a["unclassified"][0])
    return tuple(buy), tuple(sell), tuple(unk)


def _real_sides(symbol: str, timeframe: str, start: int, end: int) -> dict:
    """D39: exchange-flagged aggressor volume per bar (every trade has a side; nothing unclassified)."""
    d = fixtures.realdata.columns(symbol)
    k = fixtures.TIMEFRAMES[timeframe] // fixtures.TIMEFRAMES["1m"]
    out = {"buy": [], "sell": [], "unclassified": []}
    for j in range(start, end):
        out["buy"].append(round(sum(d["buy"][j * k:(j + 1) * k]), 8))
        out["sell"].append(round(sum(d["sell"][j * k:(j + 1) * k]), 8))
        out["unclassified"].append(0)
    return out


def bar_sides(symbol: str, timeframe: str, start: int, end: int) -> dict:
    """Buy, sell and unclassified volume per fixture bar in [start, end), from the synthetic tape. For a coherent
    symbol (fixtures.COHERENT) a coarse bar's sides are the sums of its 1m bars', so delta agrees across
    timeframes."""
    if symbol in fixtures.REAL:
        return _real_sides(symbol, timeframe, start, end)
    if symbol in fixtures.SESSIONED and timeframe != "1m":     # sums of each bar's 1m bars (by time bucket)
        bk = fixtures.buckets(symbol, timeframe)[start:end]
        if not bk:
            return {"buy": [], "sell": [], "unclassified": []}
        fine = bar_sides(symbol, "1m", bk[0][1], bk[-1][2])
        o0 = bk[0][1]
        return {key: [sum(vals[a - o0:b - o0]) for _, a, b in bk] for key, vals in fine.items()}
    if symbol in fixtures.COHERENT and timeframe != "1m":
        k = fixtures.TIMEFRAMES[timeframe] // fixtures.TIMEFRAMES["1m"]
        first = fixtures.history(symbol, "1m") - fixtures.history(symbol, timeframe) * k
        fine = bar_sides(symbol, "1m", first + start * k, first + end * k)
        return {key: [sum(vals[j * k:(j + 1) * k]) for j in range(max(0, end - start))] for key, vals in fine.items()}
    out = {"buy": [], "sell": [], "unclassified": []}
    for k in range(start // CHUNK, (end - 1) // CHUNK + 1 if end > start else start // CHUNK):
        b, s_, u = _chunk(symbol, timeframe, k)
        lo, hi = max(start, k * CHUNK) - k * CHUNK, min(end, (k + 1) * CHUNK) - k * CHUNK
        out["buy"] += b[lo:hi]; out["sell"] += s_[lo:hi]; out["unclassified"] += u[lo:hi]
    return out


def provenance(symbol: str, timeframe: str) -> dict:
    if symbol in fixtures.REAL:
        p = fixtures.realdata.provenance(symbol)
        return {"classification": "exchange aggressor flag (is_buyer_maker)", "real_market_data": True,
                "provider": p["provider"], "licence": p["licence"], "built_from": p.get("built_from")}
    return {"generator": TAPE_GENERATOR, "version": TAPE_VERSION, "base_seed": fixtures.BASE_SEED,
            "classification": "lee_ready (quote rule, tick rule at the midpoint)", "real_market_data": False,
            "note": "synthetic trades and quotes made from each fixture bar; sizes sum to the bar's volume"}
