"""Draft F2 (rest): indicators with a provisional last bar, for the replay's forming bar.

While a bar forms in replay, the page sends its OHLCV so far (built from the trades up to the clock) and gets every
indicator's value for that bar as if it closed now. The closed bars are the service's own [0, end); the forming bar
is the page's; nothing at or after `end` is read (no look-ahead: tests/test_f2_replay.py replaces every later bar).

Why here and not in the page: the service computes indicators so the chart and agents see the same numbers
(overview §3). Fifteen kinds with their own seeds, warm-ups, Wilder smoothing, session calendars and the Heikin Ashi
seed would be a second implementation in JavaScript to keep equal to this one. Here each step starts from the
service's own unrounded running state at bar end - 1 (the running sums, averages and session totals the indicator
code records through its `keep` hooks) and applies the indicator's own next step to the forming bar, in the same
order of floating-point operations, so when the forming bar equals the closed bar the value is the same float as
the closed series' (tolerance zero, checked for every kind in the tests and in the browser at each close).
Cost: O(period) per request once a series' state is cached; near the start of the data (end < PREFIX_BELOW, the
warm-up and seeding steps) the indicator code itself is run over the closed bars plus the forming bar instead.
Volume delta and CVD are left to the page, which builds them from the trades themselves.
Throwaway prototype (informs Epic 07).
"""
from __future__ import annotations

import functools
import math

from . import fixtures, indicators as I

PREFIX_BELOW = 3 * I.MAX_PERIOD + 100        # past every warm-up and seed (stoch: n + k + d - 2 <= 1498)
FROM_PAGE = ("vdelta", "cvd")                 # built in the page from the forming bar's trades


class ProvisionalError(ValueError):
    pass


@functools.lru_cache(maxsize=16)
def _sids(symbol: str, timeframe: str) -> list:
    """Session id of every bar (from bar times and the calendar only), as _vwap and _session_cumsum compute it."""
    return I.session_ids(fixtures.series(symbol, timeframe)[0], I.calendar_for(symbol, timeframe))


@functools.lru_cache(maxsize=64)
def _state(symbol: str, timeframe: str, kind: str, params: tuple) -> dict:
    """The indicator's running state after each bar, from the indicator code itself (its keep hooks)."""
    t, o, h, l, c, v = fixtures.series(symbol, timeframe)
    if kind in ("sma", "vma"):
        acc = []
        I._sma(c if kind == "sma" else v, int(params[0]), acc)
        return {"acc": acc}
    if kind == "ema":
        return {"ema": I._ema(c, params[0])}
    if kind == "bb":
        acc, acc2 = [], []
        I._sma(c, params[0], acc)
        I._sma([x * x for x in c], params[0], acc2)    # the same sums, in the same order, as compute()'s acc2
        return {"acc": acc, "acc2": acc2}
    if kind == "rsi":
        n = params[0]
        gains = [0.0] + [max(0.0, c[i] - c[i - 1]) for i in range(1, len(c))]
        losses = [0.0] + [max(0.0, c[i - 1] - c[i]) for i in range(1, len(c))]
        return {"ag": I._wilder(gains, n, 1), "al": I._wilder(losses, n, 1)}
    if kind == "macd":
        f, s, sig = params
        ef, es = I._ema(c, f), I._ema(c, s)
        macd = [None if a is None or b is None else a - b for a, b in zip(ef, es)]
        return {"ef": ef, "es": es, "signal": I._ema(macd, sig)}
    if kind == "atr":
        return {"atr": I.full(symbol, timeframe, "atr", params)["atr"]}
    if kind == "rmi":
        n, m = int(params[0]), int(params[1])
        up, dn = [0.0] * len(c), [0.0] * len(c)
        for i in range(m, len(c)):
            d = c[i] - c[i - m]
            up[i], dn[i] = max(0.0, d), max(0.0, -d)
        return {"au": I._wilder(up, n, m), "ad": I._wilder(dn, n, m)}
    if kind == "wma":
        keep = []
        I._wma(c, int(params[0]), keep)
        return {"pw": keep}
    if kind == "stoch":
        keep = {}
        k, _ = I._stoch(h, l, c, int(params[0]), int(params[1]), int(params[2]), keep)
        return {**keep, "k": k}
    if kind == "vwap":
        keep = []
        I._vwap(t, h, l, c, v, I.calendar_for(symbol, timeframe), keep)
        return {"pv": keep}
    if kind == "cvd_est":
        return {"cvd": I.full(symbol, timeframe, "cvd_est", params)["cvd"]}
    return {}


def _step(symbol: str, timeframe: str, kind: str, params: tuple, end: int, bar: tuple) -> dict:
    """One indicator's lines at bar `end` from the state at end - 1 and the forming bar (o, h, l, c, v)."""
    t, O, H, L, C, V = fixtures.series(symbol, timeframe)
    bo, bh, bl, bc, bv = bar
    S = _state(symbol, timeframe, kind, params)
    if kind in ("sma", "vma"):
        n, xs, x = int(params[0]), (C if kind == "sma" else V), (bc if kind == "sma" else bv)
        return {kind: ((S["acc"][end - 1] + x) - xs[end - n]) / n}
    if kind == "ema":
        a = 2.0 / (params[0] + 1)
        return {"ema": a * bc + (1 - a) * S["ema"][end - 1]}
    if kind == "bb":
        n, k = params
        acc = (S["acc"][end - 1] + bc) - C[end - n]
        acc2 = (S["acc2"][end - 1] + bc * bc) - C[end - n] * C[end - n]
        mid = acc / n
        sd = math.sqrt(max(0.0, acc2 / n - mid * mid))
        return {"upper": mid + k * sd, "middle": mid, "lower": mid - k * sd}
    if kind == "rsi":
        n = params[0]
        g, lo = max(0.0, bc - C[end - 1]), max(0.0, C[end - 1] - bc)
        ag = (S["ag"][end - 1] * (n - 1) + g) / n
        al = (S["al"][end - 1] * (n - 1) + lo) / n
        return {"rsi": 100.0 if al == 0 else 100 - 100 / (1 + ag / al)}
    if kind == "macd":
        f, s, sig = params
        af, as_, ag = 2.0 / (f + 1), 2.0 / (s + 1), 2.0 / (sig + 1)
        ef = af * bc + (1 - af) * S["ef"][end - 1]
        es = as_ * bc + (1 - as_) * S["es"][end - 1]
        m = ef - es
        sg = ag * m + (1 - ag) * S["signal"][end - 1]
        return {"macd": m, "signal": sg, "hist": m - sg}
    if kind == "atr":
        n, pc = params[0], C[end - 1]
        tr = max(bh - bl, abs(bh - pc), abs(bl - pc))
        return {"atr": (S["atr"][end - 1] * (n - 1) + tr) / n}
    if kind == "rmi":
        n, m = int(params[0]), int(params[1])
        d = bc - C[end - m]
        u = (S["au"][end - 1] * (n - 1) + max(0.0, d)) / n
        w = (S["ad"][end - 1] * (n - 1) + max(0.0, -d)) / n
        return {"rmi": 50.0 if u + w == 0 else 100.0 * u / (u + w)}
    if kind == "wma":
        n = int(params[0])
        plain, weighted = S["pw"][end - 1]
        weighted += n * bc - plain
        return {"wma": weighted / (n * (n + 1) / 2)}
    if kind == "stoch":
        n, sk, sd = (int(x) for x in params)
        hh, ll = max(max(H[end - n + 1:end], default=bh), bh), min(min(L[end - n + 1:end], default=bl), bl)
        raw = 50.0 if hh == ll else 100.0 * (bc - ll) / (hh - ll)
        if sk == 1:
            k = raw
        else:
            k = ((S["acc_k"][end - 1] + raw) - S["raw"][end - sk]) / sk
        kd = S["k"]
        d = ((S["acc_d"][end - 1] + k) - kd[end - sd]) / sd
        return {"k": k, "d": d}
    if kind == "vwap":
        sid = _sids(symbol, timeframe)[end]
        if sid is None:
            return {"vwap": None}
        prev = S["pv"][end - 1]
        pv, vv = (prev[1], prev[2]) if prev is not None and prev[0] == sid else (0.0, 0.0)
        tp = (bh + bl + bc) / 3
        pv += tp * bv
        vv += bv
        return {"vwap": pv / vv if vv > 0 else tp}
    if kind == "vdelta_est":
        return {"delta": I._delta_estimate([bh], [bl], [bc], [bv])[0]}
    if kind == "cvd_est":
        ids = _sids(symbol, timeframe)
        if ids[end] is None:
            return {"cvd": None}
        prev = S["cvd"][end - 1] if ids[end - 1] == ids[end] else None
        x = I._delta_estimate([bh], [bl], [bc], [bv])[0]
        return {"cvd": x if prev is None else prev + x}
    raise ProvisionalError(kind)


def _prefix(symbol: str, timeframe: str, kind: str, params: tuple, end: int, bar: tuple) -> dict:
    """Near the start of the data: the indicator code over the closed bars [0, end) and the forming bar."""
    t, o, h, l, c, v = fixtures.series(symbol, timeframe)
    cols = [list(t[:end + 1])] + [list(xs[:end]) + [x] for xs, x in zip((o, h, l, c, v), bar)]
    return {k: vs[end] for k, vs in I.compute(kind, params, *cols, I.calendar_for(symbol, timeframe)).items()}


def heikin_ashi_bar(symbol: str, timeframe: str, end: int, bar: tuple) -> dict:
    """The forming bar as Heikin Ashi, seeded from the service's unrounded HA open and close of bar end - 1."""
    o, h, l, c = bar[:4]
    xc = (o + h + l + c) / 4
    if end == 0:
        xo = (o + c) / 2
    else:
        ro, rc = I._heikin_ashi_full(symbol, timeframe)[4:6]
        xo = (ro[end - 1] + rc[end - 1]) / 2
    return {"o": round(xo, 2), "h": round(max(h, xo, xc), 2), "l": round(min(l, xo, xc), 2), "c": round(xc, 2)}


def provisional(symbol: str, timeframe: str, end: int, spec_text: str, bar: tuple, transform: str = "") -> dict:
    """Every indicator of `spec_text` at bar `end` with the forming bar's (o, h, l, c, v), rounded as /v1/indicators
    rounds them. KeyError: unknown series; SpecError: bad spec; ProvisionalError: bad end or bar."""
    specs = I.parse_specs(spec_text) if spec_text else []
    t = fixtures.series(symbol, timeframe)[0]
    if not 0 <= end < len(t):
        raise ProvisionalError(f"end must be a bar of the series, in [0, {len(t)})")
    if len(bar) != 5 or not all(isinstance(x, (int, float)) and math.isfinite(x) for x in bar):
        raise ProvisionalError("the forming bar needs finite o, h, l, c and v")
    o, h, l, c, v = bar
    if not (l <= min(o, c) and h >= max(o, c) and v >= 0):
        raise ProvisionalError("the forming bar must have l <= o, c <= h and v >= 0")
    out = []
    for kind, params in specs:
        item = {"id": ":".join([kind, *map(str, params)]), "kind": kind, "params": list(params)}
        if kind in FROM_PAGE:
            item.update(lines=None, from_page=True)
        else:
            lines = (_prefix if end < PREFIX_BELOW else _step)(symbol, timeframe, kind, params, end, bar)
            item["lines"] = {k: I._r(x) for k, x in lines.items()}
        out.append(item)
    res = {"symbol": symbol, "timeframe": timeframe, "end_index": end, "t": t[end], "bar": dict(zip("ohlcv", bar)),
           "indicators": out, "provisional": True, "computed_by": "service",
           "method": "prefix" if end < PREFIX_BELOW else "step"}
    if transform == "heikin_ashi":
        res["heikin_ashi"] = heikin_ashi_bar(symbol, timeframe, end, bar)
    return res


def bar_at(symbol: str, timeframe: str, ts: float) -> dict:
    """The bar a replay clock at `ts` (UTC seconds) is in: the chart bar of the latest source bar (1m where coarse
    bars are built from 1m bars) that started at or before it. Bars before it have closed by then; it may be
    forming. Times only (no prices), so nothing past the clock is read."""
    import bisect
    from . import replay
    src = replay.source_timeframe(symbol, timeframe)
    st = fixtures.series(symbol, src)[0]
    j = bisect.bisect_right(st, ts) - 1
    t = fixtures.series(symbol, timeframe)[0]
    i = replay._to_chart(symbol, timeframe)(j) if j >= 0 else None
    if i is None or i < 0:
        return {"symbol": symbol, "timeframe": timeframe, "t": ts, "index": 0, "bar_t": t[0], "before_first": True}
    i = min(i, len(t) - 1)
    return {"symbol": symbol, "timeframe": timeframe, "t": ts, "index": i, "bar_t": t[i], "before_first": False}
