"""Proof 0C/0D prototype: market-data reads for native clients (the `clipper market` CLI and clipper-mcp).

Both go through the service's native socket (/v1/market/*), which calls the same code that serves the chart, so
an agent sees exactly the numbers the chart draws. Results are turned into rows with ISO times, which read better
for people and for models than the chart's columnar arrays.
"""
from __future__ import annotations

import datetime as dt
from urllib.parse import urlencode


def path(kind: str, **params) -> str:
    return f"/v1/market/{kind}?" + urlencode({k: v for k, v in params.items() if v not in (None, "")})


def iso(t: int) -> str:
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def bar_rows(d: dict) -> dict:
    rows = [{"time": iso(t), "open": o, "high": h, "low": l, "close": c, "volume": v}
            for t, o, h, l, c, v in zip(d["t"], d["o"], d["h"], d["l"], d["c"], d["v"])]
    return {"symbol": d["symbol"], "timeframe": d["timeframe"], "transform": d.get("transform"),
            "bar_index_range": [d["start_index"], d["end_index"]], "bars": rows,
            **({"sessions": session_rows(d["sessions"])} if "sessions" in d else {}),
            "synthetic": not d["provenance"]["real_market_data"]}


def session_rows(m: dict) -> dict:
    """Draft D5: the sessions over the bars, as the chart marks them (ISO times; daily bars: none)."""
    keep = ("calendar", "regular_calendar", "extended_hours", "intraday")
    return {**{k: m[k] for k in keep if k in m},
            "days": [{k: (v if k == "day" else iso(v)) for k, v in x.items()} for x in m.get("days", [])]}


def indicator_rows(d: dict) -> dict:
    cols = []
    for ind in d["indicators"]:
        for line, vals in ind["lines"].items():
            name = ind["id"] if line == ind["kind"] else f"{ind['id']}.{line}"
            cols.append((name, vals))
    rows = [{"time": iso(t), **{name: vals[i] for name, vals in cols}} for i, t in enumerate(d["t"])]
    return {"symbol": d["symbol"], "timeframe": d["timeframe"], "computed_by": d["computed_by"],
            "indicators": [{"id": i["id"], "pane": i["pane"], "lines": list(i["lines"]),
                            **{k: i[k] for k in ("anchor", "estimate", "source") if k in i}} for i in d["indicators"]],
            "bar_index_range": [d["start_index"], d["end_index"]], "rows": rows,
            "synthetic": not d["provenance"]["real_market_data"]}


def trade_rows(d: dict) -> dict:
    rows = [{"time": iso(x["time"]), "side": x["side"], "price": x["price"],
             **({"pnl": x["pnl"], "pnl_pct": x["pnl_pct"]} if x["side"] == "sell" else {})} for x in d["trades"]]
    return {"symbol": d["symbol"], "timeframe": d["timeframe"], "strategy": d["strategy"], "summary": d["summary"],
            "bar_index_range": [d["start_index"], d["end_index"]], "trades": rows,
            "synthetic": not d["provenance"]["real_market_data"]}


def tick_rows(d: dict) -> dict:
    """Draft F2: one batch of a window's trades (the replay route); `next` continues the window."""
    T = d["ticks"]
    side = {1: "buy", -1: "sell", 0: None}
    rows = [{"time": dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "price": p,
             "size": s, "aggressor": side[x], "bar_index": b} for t, p, s, x, b in zip(T["t"], T["p"], T["s"], T["side"], T["b"])]
    return {"symbol": d["symbol"], "timeframe": d["timeframe"], "window": [d["start"], d["end"]], "count": d["count"],
            "next": d["next"], "next_tick_t": d["next_tick_t"], "available": d["available"],
            "classification": d.get("classification"), "trades": rows,
            "synthetic": not d["tape"]["real_market_data"], **({"reason": d["reason"]} if "reason" in d else {})}


def table(rows: list[dict]) -> str:
    """Plain aligned text table for a terminal."""
    if not rows:
        return "(no rows)"
    keys = list(rows[0])
    cells = [[("" if r.get(k) is None else str(r.get(k))) for k in keys] for r in rows]
    w = [max(len(k), *(len(c[i]) for c in cells)) for i, k in enumerate(keys)]
    line = lambda xs: "  ".join(x.rjust(w[i]) if i else x.ljust(w[i]) for i, x in enumerate(xs))  # noqa: E731
    return "\n".join([line(keys), line(["-" * n for n in w]), *map(line, cells)])
