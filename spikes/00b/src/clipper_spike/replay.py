"""Draft issue F2: tick replay. The trades of a window of time, in bounded batches, for the chart's replay mode.

The chart page replays a symbol from a start bar: it shows only the bars before its replay clock (bars and
indicators asked for with `end`, so the service computes nothing past the clock), and builds the forming bar from
these trades as the clock passes them. Each trade carries the chart bar it falls in (`b`, an index into the
timeframe's series) and its aggressor side, so the page's forming bar and volume delta are the bar's own at its
close (checked in the tests and the browser suite).

Sources (D38: trades are the standard tick):
* synthetic symbols: tape.synthetic_tape, classified with Lee-Ready from the previous bar's close exactly as
  tape.bar_sides does, so delta built from these trades equals the vdelta indicator. A symbol whose coarse bars
  are built from 1m bars (fixtures.COHERENT, fixtures.SESSIONED) replays its 1m tapes on every timeframe;
* real development data (D39, realdata.py): the exchange-flagged trades read back from the NautilusTrader catalog
  into <SYMBOL>-ticks.bin beside the derived bars (spikes/00c/realdata/replay_ticks.py). Never in the repo.

A batch holds at most `limit` trades with start <= t < end; `next` is the cursor of the first trade not sent (pass
it back with the same window), None once the window is exhausted. Then `next_tick_t` is the time of the first
trade at or after `end`, if any, so a replay can skip a closed market instead of waiting through it (a time only).
`bar_times` lists each bar the batch touches: [index, time, a session starts at it, outside regular hours].
Throwaway prototype (informs Epic 03/07).
"""
from __future__ import annotations

import bisect
import functools
import json
import mmap
import os
import struct

from . import fixtures, realdata, tape

MAX_TICKS = 20_000
DEFAULT_TICKS = 5_000
TICK_REC = struct.Struct("<qqqb")         # ts_ns, price * PRICE_SCALE, size * SIZE_SCALE, side (1 buy, -1 sell)
TICKS_SUFFIX, HEADER_SUFFIX = "-ticks.bin", "-ticks.json"


class ReplayError(ValueError):
    pass


def source_timeframe(symbol: str, timeframe: str) -> str:
    """The timeframe whose bars the trades belong to (1m where coarse bars are built from 1m bars)."""
    if symbol in fixtures.REAL or symbol in fixtures.COHERENT or symbol in fixtures.SESSIONED:
        return "1m"
    return timeframe


@functools.lru_cache(maxsize=64)
def _to_chart(symbol: str, timeframe: str):
    """source bar index -> chart bar index (None before the first chart bar)."""
    src = source_timeframe(symbol, timeframe)
    if src == timeframe:
        return lambda j: j
    if symbol in fixtures.SESSIONED:                       # by time bucket (1d: session day)
        starts = [a for _, a, _ in fixtures.buckets(symbol, timeframe)]
        return lambda j: bisect.bisect_right(starts, j) - 1
    k = fixtures.TIMEFRAMES[timeframe] // fixtures.TIMEFRAMES[src]
    first = fixtures.history(symbol, src) - fixtures.history(symbol, timeframe) * k
    return lambda j: (j - first) // k if j >= first else None


# ---------------------------------------------------------------- real trades (D39)
@functools.lru_cache(maxsize=4)
def _tick_file(symbol: str, path: str, size: int, mtime: float):
    with open(path[:-len(TICKS_SUFFIX)] + HEADER_SUFFIX) as f:
        head = json.load(f)
    if head.get("record") != TICK_REC.format or size % TICK_REC.size or size // TICK_REC.size != head.get("count"):
        raise ReplayError(f"{path}: not a {TICK_REC.format} tick file of {head.get('count')} records")
    f = open(path, "rb")
    mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) if size else b""
    return mm, size // TICK_REC.size, head


def real_ticks(symbol: str):
    """(records, count, header) for a real symbol's tick file, or None when there is none."""
    root = os.environ.get("CLIPPER_REAL_DATA", "")
    path = os.path.join(root, symbol + TICKS_SUFFIX) if root else ""
    if not path or not os.path.exists(path):
        return None
    st = os.stat(path)
    return _tick_file(symbol, path, st.st_size, st.st_mtime)


def _ts_at(mm, i: int) -> int:
    return struct.unpack_from("<q", mm, i * TICK_REC.size)[0]


def _first_at_or_after(mm, n: int, ts_ns: int) -> int:
    lo, hi = 0, n
    while lo < hi:
        m = (lo + hi) // 2
        if _ts_at(mm, m) < ts_ns:
            lo = m + 1
        else:
            hi = m
    return lo


def _ns(x: float) -> int:
    return round(x * 1_000_000) * 1000                    # microseconds: Binance spot's own resolution


def _real(symbol: str, timeframe: str, start: float, end: float, cursor: str | None, limit: int) -> tuple:
    got = real_ticks(symbol)
    if got is None:
        return None
    mm, n, head = got
    ps, qs = head["price_scale"], head["size_scale"]
    t0 = realdata.columns(symbol)["t"][0]
    k = fixtures.TIMEFRAMES[timeframe] // 60
    lo = _first_at_or_after(mm, n, _ns(start))
    if cursor is not None:
        try:
            lo = max(lo, int(cursor))
        except ValueError:
            raise ReplayError("bad cursor") from None
    hi = _first_at_or_after(mm, n, _ns(end))
    take = min(hi, lo + limit) if lo < hi else lo
    out = []
    for ts, p, q, side in TICK_REC.iter_unpack(mm[lo * TICK_REC.size:take * TICK_REC.size]):
        out.append((round(ts / 1e9, 6), round(p / ps, 8), round(q / qs, 8), side,
                    (ts // 1_000_000_000 - t0) // 60 // k))
    nxt = str(take) if take < hi else None
    after = _ts_at(mm, hi) / 1e9 if nxt is None and hi < n else None
    return out, nxt, after


# ---------------------------------------------------------------- synthetic trades
def _synthetic_iter(symbol: str, src: str, start: float, j: int, q0: int):
    """(source bar, position, (t, price, size), side) from source bar j, position q0 on, times >= start."""
    ts, c = fixtures.series(symbol, src)[0], fixtures.series(symbol, src)[4]
    while j < len(ts):
        trades, quotes = tape.synthetic_tape(symbol, src, j)
        sides = tape.classify(trades, quotes, c[j - 1] if j else None)
        for q in range(q0, len(trades)):
            tr = (round(trades[q][0], 6), trades[q][1], trades[q][2])     # times as sent, compared as sent
            if tr[0] >= start:
                yield j, q, tr, sides[q]
        j, q0 = j + 1, 0


def _synthetic(symbol: str, timeframe: str, start: float, end: float, cursor: str | None, limit: int) -> tuple:
    src = source_timeframe(symbol, timeframe)
    ts = fixtures.series(symbol, src)[0]
    j = max(0, bisect.bisect_right(ts, start - fixtures.TIMEFRAMES[src]))   # first bar that can hold t >= start
    q0 = 0
    if cursor is not None:
        try:
            cj, cq = (int(x) for x in cursor.split(":"))
        except ValueError:
            raise ReplayError("bad cursor") from None
        if (cj, cq) > (j, 0):
            j, q0 = cj, cq
    to_chart = _to_chart(symbol, timeframe)
    out, nxt, after = [], None, None
    for sj, q, (t, px, size), side in _synthetic_iter(symbol, src, start, j, q0):
        if t >= end:
            after = t
            break
        if len(out) == limit:
            nxt = f"{sj}:{q}"
            break
        b = to_chart(sj)
        if b is None:
            continue
        out.append((t, px, size, 1 if side == "buy" else -1 if side == "sell" else 0, b))
    return out, nxt, after


def ticks(symbol: str, timeframe: str, start: float, end: float, cursor: str | None = None,
          limit: int = DEFAULT_TICKS) -> dict:
    """The trades with start <= t < end (UTC seconds), at most `limit`, in time order. KeyError: unknown series."""
    fixtures.series(symbol, timeframe)
    if not 1 <= limit <= MAX_TICKS:
        raise ReplayError(f"limit must be in [1, {MAX_TICKS}]")
    if not end > start:
        raise ReplayError("end must be after start")
    base = {"symbol": symbol, "timeframe": timeframe, "source_timeframe": source_timeframe(symbol, timeframe),
            "start": start, "end": end, "limit": limit, "tape": tape.provenance(symbol, timeframe)}
    if symbol in fixtures.REAL:
        got = _real(symbol, timeframe, start, end, cursor, limit)
        if got is None:
            return {**base, "available": False, "count": 0, "next": None, "next_tick_t": None,
                    "ticks": {k: [] for k in ("t", "p", "s", "side", "b")}, "bar_times": [],
                    "reason": f"no tick file for {symbol} (spikes/00c/realdata/replay_ticks.py makes one)"}
        rows, nxt, after = got
        base["classification"] = "exchange aggressor flag (is_buyer_maker)"
        base["size_scale"] = real_ticks(symbol)[2]["size_scale"]     # sum sizes as integers of 1/size_scale
    else:
        rows, nxt, after = _synthetic(symbol, timeframe, start, end, cursor, limit)
        base["size_scale"] = 1
        base["classification"] = "lee_ready (quote rule, tick rule at the midpoint), from the previous bar's close"
    t = fixtures.series(symbol, timeframe)[0]
    seen = sorted({r[4] for r in rows if 0 <= r[4] < len(t)})
    # each bar's own session marks (D5): a session starts at it, it is outside regular hours; times only
    sm = fixtures.session_marks(symbol, timeframe, seen[0], seen[-1] + 1) if seen else {"breaks": [], "extended": []}
    brk, ext = {seen[0] + x for x in sm["breaks"]} if seen else set(), {seen[0] + x for x in sm["extended"]} if seen else set()
    return {**base, "available": True, "count": len(rows), "next": nxt, "next_tick_t": after if nxt is None else None,
            "ticks": {"t": [r[0] for r in rows], "p": [r[1] for r in rows], "s": [r[2] for r in rows],
                      "side": [r[3] for r in rows], "b": [r[4] for r in rows]},
            "bar_times": [[i, t[i], i in brk, i in ext] for i in seen]}


def bar_from_ticks(symbol: str, timeframe: str, i: int) -> dict | None:
    """Bar i of the timeframe built from its trades alone (open, high, low, close, volume, buy, sell), or None."""
    t = fixtures.series(symbol, timeframe)[0]
    secs = fixtures.TIMEFRAMES[timeframe]
    nxt_t = t[i + 1] if i + 1 < len(t) else t[i] + secs
    if symbol in fixtures.SESSIONED and secs >= 86400:      # a session day can run past the next UTC midnight
        nxt_t = max(nxt_t, t[i] + 2 * secs)
    px, vol, buy, sell, cur = [], 0, 0, 0, None
    while True:
        r = ticks(symbol, timeframe, t[i], nxt_t, cur, MAX_TICKS)
        k = r["size_scale"]
        for p, s, side, b in zip(r["ticks"]["p"], r["ticks"]["s"], r["ticks"]["side"], r["ticks"]["b"]):
            if b != i:
                continue
            s = round(s * k)                                # integers: a float sum of millions of sizes drifts
            px.append(p); vol += s
            if side > 0:
                buy += s
            elif side < 0:
                sell += s
        cur = r["next"]
        if cur is None:
            break
    if not px:
        return None
    r8 = (lambda x: round(x / k, 8)) if k != 1 else (lambda x: x)
    return {"o": px[0], "h": max(px), "l": min(px), "c": px[-1], "v": r8(vol), "buy": r8(buy), "sell": r8(sell),
            "trades": len(px)}
