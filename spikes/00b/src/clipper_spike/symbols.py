"""D37 prototype (draft issue D3): symbol search over what the service can chart and what the catalog holds.

Every chartable symbol has an entry: description, kind (synthetic, crypto, equity, future, option, other), venue,
provider, licence, whether it is real market data, and the bars it has per timeframe. `search` ranks an exact
symbol first, then symbols starting with the query, then symbols containing it, then descriptions (or instrument
ids) containing it (case ignored), chartable before catalog-only within a rank, and can filter by kind.
D3 rest: the instruments of every NautilusTrader catalog under CLIPPER_REAL_DATA are entries too
(catalog_instruments.py), with the catalog's provenance records (provider, licence) and the datasets it holds. A
catalog instrument the service also has bars for is one entry with both sources; one it has no bars for is listed
with chartable false (the page shows it and says so, and does not switch to it). Throwaway prototype (informs E07).
"""
from __future__ import annotations

import os

from . import catalog_instruments, fixtures, realdata

QUOTES = ("USDT", "USDC", "FDUSD", "BTC", "ETH", "EUR")
KINDS = ("synthetic", "crypto", "equity", "future", "option", "other")
MAX_RESULTS = 50


def _split(sym: str) -> tuple[str, str | None]:
    for q in QUOTES:
        if sym.endswith(q) and len(sym) > len(q):
            return sym[: -len(q)], q
    return sym, None


def _real_entry(sym: str) -> dict:
    p = realdata.provenance(sym)
    venue = (p.get("instrument_id") or "").rpartition(".")[2] or None
    base, quote = _split(sym)
    kind = p.get("asset_class") or ("crypto" if quote else "equity")
    desc = p.get("description") or (f"{base} / {quote} spot, {venue.title() if venue else 'unknown venue'}" if quote
                                    else f"{sym}, {venue or 'unknown venue'}")
    return {"symbol": sym, "description": desc, "kind": kind, "venue": venue, "provider": p.get("provider"),
            "licence": p.get("licence"), "real_market_data": True, "instrument_id": p.get("instrument_id"),
            "sources": ["derived bars"]}


def _catalog_fields(i: dict) -> dict:
    """What a catalog instrument adds to an entry: its catalog, class, datasets and provenance records."""
    return {"instrument_id": i["instrument_id"], "instrument_class": i["instrument_class"],
            "catalog": os.path.basename(i["catalog"]),     # its name under the data root, not a path
            "datasets": i["datasets"], "provenance": i["provenance"]}


def _catalog_entry(i: dict) -> dict:
    p = i["provenance"][0] if i["provenance"] else {}
    base, quote = _split(i["symbol"]) if i["instrument_class"] == "currency_pair" else (i["symbol"], None)
    desc = (f"{base} / {quote} {i['class_label'].lower()}, {i['venue']}" if quote
            else f"{i['symbol']}, {i['class_label'].lower()}, {i['venue']}")
    return {"symbol": i["symbol"], "description": desc, "kind": i["kind"], "venue": i["venue"],
            "provider": p.get("provider"), "licence": p.get("licence"),
            "real_market_data": p.get("real_market_data", True), "sources": ["Nautilus catalog"],
            "chartable": False, "bars": {}, **_catalog_fields(i)}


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
                 "real_market_data": False, "sources": ["Clipper fixtures"]}
        e["bars"] = {tf: fixtures.history(sym, tf) for tf in fixtures.TIMEFRAMES}
        e["chartable"] = True
        out.append(e)
    by_iid = {e["instrument_id"]: e for e in out if e.get("instrument_id")}
    for i in catalog_instruments.all_instruments(os.environ.get("CLIPPER_REAL_DATA", "")):
        e = by_iid.get(i["instrument_id"])
        if e is None:
            out.append(_catalog_entry(i))
            continue
        # the service charts it from derived bars, and the catalog holds its data: one entry, both sources; the
        # catalog's provenance record wins where both say something (as in datasets.py)
        e.update(_catalog_fields(i), sources=e["sources"] + ["Nautilus catalog"])
        if i["provenance"]:
            e.update({k: i["provenance"][0][k] for k in ("provider", "licence") if i["provenance"][0].get(k)})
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
        s, d = e["symbol"].upper(), e["description"].upper() + " " + (e.get("instrument_id") or "").upper()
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
    ranked.sort(key=lambda x: (x[0], not x[2]["chartable"], x[1], x[2].get("instrument_id") or ""))
    return {"query": query, "kind": kind, "results": [{**e, "match": ("exact", "prefix", "symbol", "description")[r]}
                                                     for r, _, e in ranked[:limit]], "total": len(ranked)}
