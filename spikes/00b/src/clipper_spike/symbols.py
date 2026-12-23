"""D37 prototype (draft issue D3, part): symbol search over what the service can chart.

Every chartable symbol has an entry: description, kind (synthetic, crypto, equity), venue, provider, licence, whether it
is real market data, and the bars it has per timeframe. `search` ranks an exact symbol first, then symbols starting
with the query, then symbols containing it, then descriptions containing it (case ignored), and can filter by kind.
Throwaway prototype (informs Epic 07); the product searches the Nautilus catalog's instruments.
"""
from __future__ import annotations

from . import fixtures, realdata

QUOTES = ("USDT", "USDC", "FDUSD", "BTC", "ETH", "EUR")
KINDS = ("synthetic", "crypto", "equity")
MAX_RESULTS = 50


def _real_entry(sym: str) -> dict:
    p = realdata.provenance(sym)
    venue = (p.get("instrument_id") or "").rpartition(".")[2] or None
    base, quote = sym, None
    for q in QUOTES:
        if sym.endswith(q) and len(sym) > len(q):
            base, quote = sym[: -len(q)], q
            break
    kind = p.get("asset_class") or ("crypto" if quote else "equity")
    desc = p.get("description") or (f"{base} / {quote} spot, {venue.title() if venue else 'unknown venue'}" if quote
                                    else f"{sym}, {venue or 'unknown venue'}")
    return {"symbol": sym, "description": desc, "kind": kind, "venue": venue, "provider": p.get("provider"),
            "licence": p.get("licence"), "real_market_data": True}


def entries() -> list[dict]:
    out = []
    for sym in sorted(fixtures.SYMBOLS):
        if sym in fixtures.REAL:
            e = _real_entry(sym)
        else:
            coherent = sym in fixtures.COHERENT
            desc = ("Synthetic US equity, trades 04:00-20:00 New York on NYSE days (regular 09:30-16:00)"
                    if sym in fixtures.SESSIONED else "Synthetic market, one series across timeframes" if coherent
                    else f"Synthetic random walk {sym[-1]} (each timeframe its own series)")
            e = {"symbol": sym, "description": desc,
                 "kind": "synthetic", "venue": None, "provider": "Clipper fixtures", "licence": "synthetic",
                 "real_market_data": False}
        e["bars"] = {tf: fixtures.history(sym, tf) for tf in fixtures.TIMEFRAMES}
        out.append(e)
    return out


def search(query: str = "", kind: str | None = None, limit: int = 20) -> dict:
    if kind is not None and kind not in KINDS:
        return {"error": "bad_kind", "known": list(KINDS)}
    q = (query or "").strip().upper()
    limit = max(1, min(int(limit), MAX_RESULTS))
    ranked = []
    for e in entries():
        if kind and e["kind"] != kind:
            continue
        s, d = e["symbol"].upper(), e["description"].upper()
        if not q:
            rank = 3
        elif s == q:
            rank = 0
        elif s.startswith(q):
            rank = 1
        elif q in s:
            rank = 2
        elif q in d:
            rank = 3
        else:
            continue
        ranked.append((rank, e["symbol"], e))
    ranked.sort(key=lambda x: (x[0], x[1]))
    return {"query": query, "kind": kind, "results": [{**e, "match": ("exact", "prefix", "symbol", "description")[r]}
                                                     for r, _, e in ranked[:limit]], "total": len(ranked)}
