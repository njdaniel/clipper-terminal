"""Proof 0C prototype: service-computed indicators, Heikin Ashi and a synthetic backtest's trades.

Indicators are computed in the service, not the webview, so an agent over MCP and the chart see the same numbers
(overview §3, claude-review-2 P1-D5). Each series is computed once over all fixture bars and cached; a request
slices [start, end). Values before an indicator's warm-up are None. Throwaway prototype code (0C), not Epic 07.
D37 adds RMI, session VWAP, and bar-estimated volume delta and cumulative delta (labelled as estimates).
"""
import bisect
import functools
import math

from . import fixtures, sessions, tape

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
    # D37 (alpha charting): RMI, VWAP, volume delta and cumulative volume delta
    "rmi": ((14, 5), "own", ("rmi",)),
    "vwap": ((), "price", ("vwap",)),
    "vdelta": ((), "own", ("delta",)),                # from classified trades (the synthetic tape here)
    "cvd": ((), "own", ("cvd",)),
    "vdelta_est": ((), "own", ("delta",)),            # estimate from bars alone, for when there are no trades
    "cvd_est": ((), "own", ("cvd",)),
    # Alpha basics still missing after D37 (draft issue B3): WMA, Stochastic, volume moving average.
    "wma": ((20,), "price", ("wma",)),
    "stoch": ((14, 1, 3), "own", ("k", "d")),        # TradingView's defaults: %K length, %K smoothing, %D smoothing
    "vma": ((20,), "volume", ("vma",)),              # drawn over the volume histogram
}
TRADE_KINDS = ("vdelta", "cvd")                       # computed over the request's range, not cached whole
# Lines drawn as histograms instead of lines (the chart reads this from each response).
HISTOGRAM_LINES = {("macd", "hist"), ("vdelta", "delta"), ("vdelta_est", "delta")}
# VWAP and CVD reset at each session start. The fixtures trade 24/7 (fixtures.provenance "session"), so the
# session here is the UTC calendar day; real data will anchor at its calendar's regular-hours open (D37, Epic 03).
SESSION_ANCHOR = "utc_day"                            # kept for older readers; "session" below says which calendar


def calendar_for(symbol: str, timeframe: str = "1m") -> str:
    """The session calendar for a symbol: its data's provenance names one, else continuous (UTC day) (draft B2)."""
    return fixtures.provenance(symbol, timeframe).get("calendar", "utc-day")
# Volume delta from bars alone is an estimate (D37): the bar's volume split by where it closed in its range,
# delta = volume * ((close - low) - (high - close)) / (high - low), 0 for a bar with no range.
# True delta needs trades classified by aggressor side; this series never claims to be that.
DELTA_ESTIMATE = {"measured": False, "method": "close_location_bar_estimate",
                  "formula": "volume * ((close - low) - (high - close)) / (high - low)",
                  "note": "estimate from OHLCV bars; true volume delta needs trade-level data"}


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


def _sma(xs: list, n: int, keep: list | None = None) -> list:
    """keep (F2 provisional.py): receives the running sum after each value, the state the next step starts from."""
    out, acc = [None] * len(xs), 0.0
    for i, x in enumerate(xs):
        acc += x
        if i >= n:
            acc -= xs[i - n]
        if i >= n - 1:
            out[i] = acc / n
        if keep is not None:
            keep.append(acc)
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


def _sma_skip(xs: list, n: int, keep: list | None = None) -> list:
    """SMA over a series that starts with Nones (None until n real values)."""
    first = next((i for i, x in enumerate(xs) if x is not None), len(xs))
    if keep is not None:
        keep.extend([None] * first)
    return [None] * first + _sma(xs[first:], n, keep)


def _wma(xs: list, n: int, keep: list | None = None) -> list:
    """Linearly weighted moving average: weights 1..n, newest heaviest, divided by n(n+1)/2."""
    out, den = [None] * len(xs), n * (n + 1) / 2
    plain = weighted = 0.0                    # running sum and weighted sum of the last n values
    for i, x in enumerate(xs):
        if i < n:
            plain += x
            weighted += (i + 1) * x
        else:
            weighted += n * x - plain         # every old weight drops by one, the new value gets n
            plain += x - xs[i - n]
        if i >= n - 1:
            out[i] = weighted / den
        if keep is not None:
            keep.append((plain, weighted))
    return out


def _stoch(h: list, l: list, c: list, n: int, smooth_k: int, smooth_d: int, keep: dict | None = None) -> tuple[list, list]:
    """Stochastic: raw %K = 100 (close - lowest low) / (highest high - lowest low) over n bars (50 when the range
    is zero), %K = SMA(raw, smooth_k), %D = SMA(%K, smooth_d)."""
    raw = [None] * len(c)
    for i in range(n - 1, len(c)):
        hh, ll = max(h[i - n + 1:i + 1]), min(l[i - n + 1:i + 1])
        raw[i] = 50.0 if hh == ll else 100.0 * (c[i] - ll) / (hh - ll)
    if keep is not None:
        keep.update(raw=raw, acc_k=[], acc_d=[])
    k = raw if smooth_k == 1 else _sma_skip(raw, smooth_k, None if keep is None else keep["acc_k"])
    return k, _sma_skip(k, smooth_d, None if keep is None else keep["acc_d"])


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
    return compute(kind, params, *fixtures.series(symbol, timeframe), calendar_for(symbol, timeframe))


def compute(kind: str, params: tuple, t: list, o: list, h: list, l: list, c: list, v: list,
            calendar: str = "utc-day") -> dict:
    """{line name: values} of one indicator over the given bars (full() over a symbol's; F2's provisional bar)."""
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
    if kind == "rmi":
        return {"rmi": _rmi(c, int(params[0]), int(params[1]))}
    if kind == "wma":
        return {"wma": _wma(c, int(params[0]))}
    if kind == "stoch":
        k, d = _stoch(h, l, c, int(params[0]), int(params[1]), int(params[2]))
        return {"k": k, "d": d}
    if kind == "vma":
        return {"vma": _sma(v, int(params[0]))}
    if kind == "vwap":
        return {"vwap": _vwap(t, h, l, c, v, calendar)}
    if kind == "vdelta_est":
        return {"delta": _delta_estimate(h, l, c, v)}
    if kind == "cvd_est":
        return {"cvd": _session_cumsum(t, _delta_estimate(h, l, c, v), calendar)}
    raise SpecError(kind)


def _trade_lines(symbol: str, timeframe: str, kind: str, start: int, end: int) -> tuple[dict, dict]:
    """vdelta / cvd over [start, end) from classified trades. CVD starts at its session's first bar."""
    t = fixtures.series(symbol, timeframe)[0]
    cal = calendar_for(symbol, timeframe)
    s0 = start
    if kind == "cvd" and start < len(t):
        sid = session_ids(t, cal)
        while s0 > 0 and sid[start] is not None and sid[s0 - 1] == sid[start]:
            s0 -= 1
    sides = tape.bar_sides(symbol, timeframe, s0, end)
    delta = [b - s for b, s in zip(sides["buy"], sides["sell"])]
    unk = sum(sides["unclassified"][start - s0:])
    source = {"measured": True, "from": "trades",
              "classification": "exchange_flag" if symbol in fixtures.REAL else "lee_ready",
              "unclassified_volume": unk, "tape": tape.provenance(symbol, timeframe)}
    if kind == "vdelta":
        return {"delta": [float(x) for x in delta[start - s0:]]}, source
    return {"cvd": _session_cumsum(t[s0:end], [float(x) for x in delta], cal,
                                   sessions.bar_seconds(t))[start - s0:]}, source


def _rmi(c: list, n: int, m: int) -> list:
    """Relative Momentum Index: RSI with the one-bar change replaced by the change over m bars,
    Wilder-smoothed over n, i.e. 100 * up / (up + down). First value at index m + n - 1."""
    up = [0.0] * len(c)
    dn = [0.0] * len(c)
    for i in range(m, len(c)):
        d = c[i] - c[i - m]
        up[i], dn[i] = max(0.0, d), max(0.0, -d)
    au, ad = _wilder(up, n, m), _wilder(dn, n, m)
    return [None if u is None else (50.0 if u + d == 0 else 100.0 * u / (u + d)) for u, d in zip(au, ad)]


def session_ids(t: list, calendar: str = "utc-day", bar_s: int | None = None) -> list:
    """Session of each bar under a calendar (sessions.py); None outside every session."""
    return sessions.session_ids(t, calendar, bar_s)


def _vwap(t: list, h: list, l: list, c: list, v: list, calendar: str = "utc-day", keep: list | None = None) -> list:
    """Session-anchored VWAP of the typical price (h + l + c) / 3, reset at each session start.
    Before any volume in the session the value is the typical price itself; no value outside a session."""
    out, sid, pv, vv = [None] * len(c), None, 0.0, 0.0
    for i, s in enumerate(session_ids(t, calendar)):
        if s is None:
            sid = None
            if keep is not None:
                keep.append(None)
            continue
        if s != sid:
            sid, pv, vv = s, 0.0, 0.0
        tp = (h[i] + l[i] + c[i]) / 3
        pv += tp * v[i]
        vv += v[i]
        out[i] = pv / vv if vv > 0 else tp
        if keep is not None:
            keep.append((s, pv, vv))
    return out


def _delta_estimate(h: list, l: list, c: list, v: list) -> list:
    return [0.0 if h[i] == l[i] else v[i] * ((c[i] - l[i]) - (h[i] - c[i])) / (h[i] - l[i]) for i in range(len(c))]


def _session_cumsum(t: list, xs: list, calendar: str = "utc-day", bar_s: int | None = None) -> list:
    out, sid, acc = [None] * len(xs), None, 0.0
    for i, s in enumerate(session_ids(t, calendar, bar_s)):
        if s is None:
            sid = None
            continue
        if s != sid:
            sid, acc = s, 0.0
        acc += xs[i]
        out[i] = acc
    return out


def _r(x):
    return None if x is None else round(x, 8)   # 8: crypto sizes have 5+ decimals (D39)


def indicators(symbol: str, timeframe: str, count: int, end: int | None, spec_text: str) -> dict:
    specs = parse_specs(spec_text)
    fixtures.series(symbol, timeframe)                      # KeyError for an unknown series
    n = len(fixtures.series(symbol, timeframe)[0])
    end = n if end is None else max(0, min(end, n))
    start = max(0, end - max(0, count))
    out = []
    for kind, params in specs:
        source = None
        if kind in TRADE_KINDS:                       # already just [start, end)
            lines, source = _trade_lines(symbol, timeframe, kind, start, end)
        else:
            lines = {k: vs[start:end] for k, vs in full(symbol, timeframe, kind, params).items()}
        item = {"id": ":".join([kind, *map(str, params)]), "kind": kind, "params": list(params),
                "pane": KINDS[kind][1], "lines": {k: [_r(x) for x in vs] for k, vs in lines.items()},
                "line_types": {k: "histogram" if (kind, k) in HISTOGRAM_LINES else "line" for k in lines}}
        if kind in ("vwap", "cvd", "cvd_est"):
            cal = calendar_for(symbol, timeframe)
            item["anchor"] = SESSION_ANCHOR if cal == "utc-day" else "session"
            item["session"] = sessions.describe(cal, fixtures.series(symbol, timeframe)[0])
        if kind in ("vdelta_est", "cvd_est"):
            item["estimate"] = DELTA_ESTIMATE
        if source:
            item["source"] = source
        out.append(item)
    return {"symbol": symbol, "timeframe": timeframe, "start_index": start, "end_index": end,
            "t": fixtures.series(symbol, timeframe)[0][start:end], "indicators": out,
            "computed_by": "service", "provenance": fixtures.provenance(symbol, timeframe)}


@functools.lru_cache(maxsize=32)
def _heikin_ashi_full(symbol: str, timeframe: str) -> tuple[list, list, list, list, list, list]:
    """Rounded HA open, high, low, close, and the unrounded open and close (each bar's seed for the next)."""
    t, o, h, l, c, v = fixtures.series(symbol, timeframe)
    ho, hh, hl, hc, ro, rc = [], [], [], [], [], []
    prev_o, prev_c = o[0], c[0]
    for i in range(len(c)):
        xc = (o[i] + h[i] + l[i] + c[i]) / 4
        xo = (o[i] + c[i]) / 2 if i == 0 else (prev_o + prev_c) / 2
        ho.append(round(xo, 2)); hc.append(round(xc, 2))
        hh.append(round(max(h[i], xo, xc), 2)); hl.append(round(min(l[i], xo, xc), 2))
        prev_o, prev_c = xo, xc
        ro.append(xo); rc.append(xc)
    return ho, hh, hl, hc, ro, rc


def heikin_ashi(d: dict) -> dict:
    """Replace o/h/l/c of a fixtures.bars() result with Heikin Ashi values (seeded from bar 0, not the slice)."""
    ho, hh, hl, hc = _heikin_ashi_full(d["symbol"], d["timeframe"])[:4]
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


def _equity(trades: list[dict], t0) -> tuple[list[dict], float]:
    """Draft F1: closed-trade equity over the shown range (0 at its first bar, a step at each sell) and the largest
    fall from a peak. Sells on one bar are one step: the chart needs one value per time."""
    pts, cum, peak, mdd = [{"time": t0, "value": 0.0}], 0.0, 0.0, 0.0
    for x in trades:
        if x["side"] != "sell":
            continue
        cum += x["pnl"]; peak = max(peak, cum); mdd = max(mdd, peak - cum)
        p = {"time": x["time"], "value": round(cum, 6)}
        if pts[-1]["time"] == p["time"]:
            pts[-1] = p
        else:
            pts.append(p)
    return pts, round(mdd, 6)


def _nautilus_trades(symbol: str, timeframe: str, start: int, end: int, bt: dict) -> dict:
    """Draft F1: a real Nautilus backtest's round trips as markers, each on the bar its fill time falls in (the
    marker carries that bar's time, the fill's own time as fill_time)."""
    t = fixtures.series(symbol, timeframe)[0]
    out, buy = [], None
    for x in bt["trades"]:
        i = bisect.bisect_right(t, x["time"]) - 1
        if x["side"] == "buy":
            buy = x
        elif "pnl_pct" not in x and buy:             # files from before pnl_pct: gross, from the two prices
            x = {**x, "pnl_pct": round(100 * (x["price"] - buy["price"]) / buy["price"], 4)}
        if start <= i < end:
            out.append({**x, "i": i, "time": t[i], "fill_time": x["time"]})
    closed = [x for x in out if x["side"] == "sell"]
    wins = sum(1 for x in closed if x["pnl"] > 0)
    equity, mdd = _equity(out, t[start]) if start < end else ([], 0.0)
    return {"symbol": symbol, "timeframe": timeframe, "strategy": f"{bt['strategy']} ({bt['engine']} {bt['nautilus_trader']})",
            "start_index": start, "end_index": end, "trades": out, "equity": equity,
            "summary": {"closed_trades": len(closed), "wins": wins,
                        "win_rate": round(wins / len(closed), 3) if closed else None,
                        "net_pnl": round(sum(x["pnl"] for x in closed), 2), "max_drawdown": round(mdd, 2),
                        "whole_run": bt["summary"]},
            "engine": {"name": bt["engine"], "version": bt["nautilus_trader"], "data": bt["data"], "range": bt["range"]},
            "provenance": fixtures.provenance(symbol, timeframe)}


def trades(symbol: str, timeframe: str, count: int, end: int | None, fast: int, slow: int) -> dict:
    if not (0 < fast < slow <= MAX_PERIOD):
        raise SpecError("need 0 < fast < slow <= 500")
    fixtures.series(symbol, timeframe)
    if symbol in fixtures.REAL:
        bt = fixtures.realdata.backtest(symbol)
        if bt is not None:
            n = len(fixtures.series(symbol, timeframe)[0])
            e = n if end is None else max(0, min(end, n))
            return _nautilus_trades(symbol, timeframe, max(0, e - max(0, count)), e, bt)
    n = len(fixtures.series(symbol, timeframe)[0])
    end = n if end is None else max(0, min(end, n))
    start = max(0, end - max(0, count))
    inside = [x for x in _crossover_full(symbol, timeframe, fast, slow) if start <= x["i"] < end]
    closed = [x for x in inside if x["side"] == "sell"]
    wins = sum(1 for x in closed if x["pnl"] > 0)
    t = fixtures.series(symbol, timeframe)[0]
    equity, mdd = _equity(inside, t[start]) if start < end else ([], 0.0)
    return {"symbol": symbol, "timeframe": timeframe, "strategy": f"sma_cross:{fast}:{slow} (long only, synthetic)",
            "start_index": start, "end_index": end, "trades": inside, "equity": equity,
            "summary": {"closed_trades": len(closed), "wins": wins,
                        "win_rate": round(wins / len(closed), 3) if closed else None,
                        "net_pnl": round(sum(x["pnl"] for x in closed), 2), "max_drawdown": round(mdd, 2)},
            "provenance": fixtures.provenance(symbol, timeframe)}
