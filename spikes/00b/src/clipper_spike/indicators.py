"""Proof 0C prototype: service-computed indicators, Heikin Ashi and a synthetic backtest's trades.

Indicators are computed in the service, not the webview, so an agent over MCP and the chart see the same numbers
(overview §3, claude-review-2 P1-D5). Each series is computed once over all fixture bars and cached; a request
slices [start, end). Values before an indicator's warm-up are None. Throwaway prototype code (0C), not Epic 07.
"""
import functools
import math

from . import fixtures

MAX_PERIOD = 500
MAX_SPECS = 8
# kind -> (default params, pane, line names)
KINDS = {
    "sma": ((20,), "price", ("sma",)),
    "ema": ((20,), "price", ("ema",)),
    "bb": ((20, 2), "price", ("upper", "middle", "lower")),
    "rsi": ((14,), "own", ("rsi",)),
    "macd": ((12, 26, 9), "own", ("macd", "signal", "hist")),
    "atr": ((14,), "own", ("atr",)),
}


class SpecError(ValueError):
    pass


def parse_specs(text: str) -> list[tuple[str, tuple]]:
    """'ema:20,bb:20:2,rsi' -> [('ema', (20,)), ('bb', (20, 2)), ('rsi', (14,))]."""
    out = []
    for item in filter(None, (s.strip() for s in text.split(","))):
        kind, *raw = item.split(":")
        if kind not in KINDS:
            raise SpecError(f"unknown indicator {kind!r}; known: {sorted(KINDS)}")
        defaults = KINDS[kind][0]
        if len(raw) > len(defaults):
            raise SpecError(f"{kind} takes at most {len(defaults)} parameters")
        try:
            params = tuple(float(x) if "." in x else int(x) for x in raw) + defaults[len(raw):]
        except ValueError:
            raise SpecError(f"bad parameter in {item!r}") from None
        if not all(0 < p <= MAX_PERIOD for p in params):
            raise SpecError(f"parameters must be in (0, {MAX_PERIOD}]")
        out.append((kind, params))
    if len(out) > MAX_SPECS:
        raise SpecError(f"at most {MAX_SPECS} indicators per request")
    return out


def _sma(xs: list, n: int) -> list:
    out, acc = [None] * len(xs), 0.0
    for i, x in enumerate(xs):
        acc += x
        if i >= n:
            acc -= xs[i - n]
        if i >= n - 1:
            out[i] = acc / n
    return out


def _ema(xs: list, n: int, seed_sma: bool = True) -> list:
    """EMA with alpha 2/(n+1), seeded with the SMA of the first n values. xs may start with Nones."""
    out = [None] * len(xs)
    a = 2.0 / (n + 1)
    first = next((i for i, x in enumerate(xs) if x is not None), len(xs))
    if first + n > len(xs):
        return out
    prev = sum(xs[first:first + n]) / n
    out[first + n - 1] = prev
    for i in range(first + n, len(xs)):
        prev = a * xs[i] + (1 - a) * prev
        out[i] = prev
    return out


def _wilder(xs: list, n: int, start: int) -> list:
    """Wilder's smoothing (RMA) of xs from index `start`, seeded with the mean of the first n values."""
    out = [None] * len(xs)
    if start + n > len(xs):
        return out
    prev = sum(xs[start:start + n]) / n
    out[start + n - 1] = prev
    for i in range(start + n, len(xs)):
        prev = (prev * (n - 1) + xs[i]) / n
        out[i] = prev
    return out


@functools.lru_cache(maxsize=64)
def full(symbol: str, timeframe: str, kind: str, params: tuple) -> dict:
    """{line name: values over all fixture bars} for one indicator."""
    t, o, h, l, c, v = fixtures.series(symbol, timeframe)
    if kind == "sma":
        return {"sma": _sma(c, params[0])}
    if kind == "ema":
        return {"ema": _ema(c, params[0])}
    if kind == "bb":
        n, k = params
        mid = _sma(c, n)
        up, lo = [None] * len(c), [None] * len(c)
        acc2 = 0.0
        for i, x in enumerate(c):
            acc2 += x * x
            if i >= n:
                acc2 -= c[i - n] * c[i - n]
            if mid[i] is not None:
                sd = math.sqrt(max(0.0, acc2 / n - mid[i] * mid[i]))
                up[i], lo[i] = mid[i] + k * sd, mid[i] - k * sd
        return {"upper": up, "middle": mid, "lower": lo}
    if kind == "rsi":
        n = params[0]
        gains = [0.0] + [max(0.0, c[i] - c[i - 1]) for i in range(1, len(c))]
        losses = [0.0] + [max(0.0, c[i - 1] - c[i]) for i in range(1, len(c))]
        ag, al = _wilder(gains, n, 1), _wilder(losses, n, 1)
        rsi = [None if g is None else (100.0 if lo_ == 0 else 100 - 100 / (1 + g / lo_)) for g, lo_ in zip(ag, al)]
        return {"rsi": rsi}
    if kind == "macd":
        f, s, sig = params
        ef, es = _ema(c, f), _ema(c, s)
        macd = [None if a is None or b is None else a - b for a, b in zip(ef, es)]
        signal = _ema(macd, sig)
        hist = [None if m is None or g is None else m - g for m, g in zip(macd, signal)]
        return {"macd": macd, "signal": signal, "hist": hist}
    if kind == "atr":
        tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
        return {"atr": _wilder(tr, params[0], 0)}
    raise SpecError(kind)


def _r(x):
    return None if x is None else round(x, 4)


def indicators(symbol: str, timeframe: str, count: int, end: int | None, spec_text: str) -> dict:
    specs = parse_specs(spec_text)
    fixtures.series(symbol, timeframe)                      # KeyError for an unknown series
    n = len(fixtures.series(symbol, timeframe)[0])
    end = n if end is None else max(0, min(end, n))
    start = max(0, end - max(0, count))
    out = []
    for kind, params in specs:
        lines = full(symbol, timeframe, kind, params)
        out.append({"id": ":".join([kind, *map(str, params)]), "kind": kind, "params": list(params),
                    "pane": KINDS[kind][1], "lines": {k: [_r(x) for x in vs[start:end]] for k, vs in lines.items()}})
    return {"symbol": symbol, "timeframe": timeframe, "start_index": start, "end_index": end,
            "t": fixtures.series(symbol, timeframe)[0][start:end], "indicators": out,
            "computed_by": "service", "provenance": fixtures.provenance(symbol, timeframe)}


@functools.lru_cache(maxsize=32)
def _heikin_ashi_full(symbol: str, timeframe: str) -> tuple[list, list, list, list]:
    t, o, h, l, c, v = fixtures.series(symbol, timeframe)
    ho, hh, hl, hc = [], [], [], []
    prev_o, prev_c = o[0], c[0]
    for i in range(len(c)):
        xc = (o[i] + h[i] + l[i] + c[i]) / 4
        xo = (o[i] + c[i]) / 2 if i == 0 else (prev_o + prev_c) / 2
        ho.append(round(xo, 2)); hc.append(round(xc, 2))
        hh.append(round(max(h[i], xo, xc), 2)); hl.append(round(min(l[i], xo, xc), 2))
        prev_o, prev_c = xo, xc
    return ho, hh, hl, hc


def heikin_ashi(d: dict) -> dict:
    """Replace o/h/l/c of a fixtures.bars() result with Heikin Ashi values (seeded from bar 0, not the slice)."""
    ho, hh, hl, hc = _heikin_ashi_full(d["symbol"], d["timeframe"])
    s, e = d["start_index"], d["end_index"]
    return {**d, "o": ho[s:e], "h": hh[s:e], "l": hl[s:e], "c": hc[s:e], "transform": "heikin_ashi"}


@functools.lru_cache(maxsize=32)
def _crossover_full(symbol: str, timeframe: str, fast: int, slow: int) -> list[dict]:
    """Long-only SMA(fast)/SMA(slow) crossover over all bars; fills at the signal bar's close, 1 unit."""
    t, o, h, l, c, v = fixtures.series(symbol, timeframe)
    f, s = _sma(c, fast), _sma(c, slow)
    trades, entry = [], None
    for i in range(1, len(c)):
        if None in (f[i - 1], s[i - 1]):
            continue
        up = f[i - 1] <= s[i - 1] and f[i] > s[i]
        down = f[i - 1] >= s[i - 1] and f[i] < s[i]
        if up and entry is None:
            entry = i
            trades.append({"i": i, "time": t[i], "side": "buy", "price": c[i]})
        elif down and entry is not None:
            pnl = c[i] - c[entry]
            trades.append({"i": i, "time": t[i], "side": "sell", "price": c[i], "pnl": round(pnl, 2),
                           "pnl_pct": round(100 * pnl / c[entry], 3), "entry_i": entry})
            entry = None
    return trades


def trades(symbol: str, timeframe: str, count: int, end: int | None, fast: int, slow: int) -> dict:
    if not (0 < fast < slow <= MAX_PERIOD):
        raise SpecError("need 0 < fast < slow <= 500")
    fixtures.series(symbol, timeframe)
    n = len(fixtures.series(symbol, timeframe)[0])
    end = n if end is None else max(0, min(end, n))
    start = max(0, end - max(0, count))
    inside = [x for x in _crossover_full(symbol, timeframe, fast, slow) if start <= x["i"] < end]
    closed = [x for x in inside if x["side"] == "sell"]
    wins = sum(1 for x in closed if x["pnl"] > 0)
    return {"symbol": symbol, "timeframe": timeframe, "strategy": f"sma_cross:{fast}:{slow} (long only, synthetic)",
            "start_index": start, "end_index": end, "trades": inside,
            "summary": {"closed_trades": len(closed), "wins": wins,
                        "win_rate": round(wins / len(closed), 3) if closed else None,
                        "net_pnl": round(sum(x["pnl"] for x in closed), 2)},
            "provenance": fixtures.provenance(symbol, timeframe)}
