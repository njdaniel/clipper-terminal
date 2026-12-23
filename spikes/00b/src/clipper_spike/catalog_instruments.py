"""D37 prototype (draft issue D3, rest): the instruments in a NautilusTrader ParquetDataCatalog, for symbol search.

Read from the catalog's on-disk layout, without Nautilus or pyarrow in the service's environment (it has neither).
Nautilus 2.0.0rc9 writes (checked by writing instruments, trades and bars with it, tests/test_d3_symbols.py):
  <catalog>/data/<instrument class>/<instrument id>/<start>_<end>.parquet   e.g. data/currency_pair/BTCUSDT.BINANCE/
  <catalog>/data/<data type>/<instrument id>/<start>_<end>.parquet          e.g. data/trades/BTCUSDT.BINANCE/
  <catalog>/data/bars/<bar type>/...                                        bar type = <instrument id>-1-MINUTE-...
The instrument class directory names the instrument and its class; the file names give each dataset's first and
last timestamps. What the instrument Parquet row holds (currencies, precisions, multiplier) needs a Parquet reader,
which the service does not have: the product's catalog reader (Epic 07) can add it. Provenance (provider, licence)
comes from the catalog's own records (catalog_provenance.py), matched by instrument id. Throwaway.
"""
from __future__ import annotations

import os
import re

from . import catalog_provenance

# Nautilus instrument classes as catalog directory names -> (label, search kind). currency_pair is spot crypto in
# this project's data (Binance); an FX pair would need the instrument row to tell (see above).
CLASSES = {
    "currency_pair": ("Currency pair", "crypto"), "crypto_perpetual": ("Crypto perpetual", "crypto"),
    "crypto_future": ("Crypto future", "crypto"), "crypto_option": ("Crypto option", "option"),
    "equity": ("Equity", "equity"), "futures_contract": ("Futures contract", "future"),
    "futures_spread": ("Futures spread", "future"), "option_contract": ("Option contract", "option"),
    "option_spread": ("Option spread", "option"), "binary_option": ("Binary option", "option"),
    "betting_instrument": ("Betting instrument", "other"), "cfd": ("CFD", "other"),
    "commodity": ("Commodity", "other"), "index_instrument": ("Index", "other"),
}
STAMP = re.compile(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d)-(\d\d)-(\d\d)-(\d{9})Z$")


def _stamp(s: str) -> str | None:
    m = STAMP.match(s)
    return f"{m[1]}-{m[2]}-{m[3]}T{m[4]}:{m[5]}:{m[6]}Z" if m else None


def _span(d: str) -> dict:
    """Files in a dataset directory and the first and last timestamps their names cover."""
    starts, ends, n = [], [], 0
    for f in os.listdir(d):
        if not f.endswith(".parquet"):
            continue
        n += 1
        a, _, b = f[:-len(".parquet")].partition("_")
        if _stamp(a) and _stamp(b):
            starts.append(_stamp(a)); ends.append(_stamp(b))
    return {"files": n, "first": min(starts) if starts else None, "last": max(ends) if ends else None}


def is_catalog(path: str) -> bool:
    data = os.path.join(path, "data")
    return os.path.isdir(data) and any(os.path.isdir(os.path.join(data, c)) for c in CLASSES)


def catalogs_under(root: str) -> list[str]:
    """Nautilus catalogs directly under a data root (CLIPPER_REAL_DATA), with or without provenance records."""
    if not root or not os.path.isdir(root):
        return []
    found = {os.path.join(root, d) for d in os.listdir(root) if is_catalog(os.path.join(root, d))}
    return sorted(found | set(catalog_provenance.catalogs_under(root)))


def instruments(catalog: str) -> list[dict]:
    """Every instrument the catalog defines, with the datasets it holds for it and their provenance records."""
    data = os.path.join(catalog, "data")
    if not os.path.isdir(data):
        return []
    prov = {}
    for e in catalog_provenance.read_all(catalog):
        prov.setdefault(e["instrument_id"], []).append({"data_type": e["data_type"], **e["record"]})
    types = sorted(t for t in os.listdir(data) if t not in CLASSES and os.path.isdir(os.path.join(data, t)))
    out = []
    for cls in sorted(c for c in CLASSES if os.path.isdir(os.path.join(data, c))):
        for iid in sorted(os.listdir(os.path.join(data, cls))):
            if not os.path.isdir(os.path.join(data, cls, iid)) or "." not in iid:
                continue
            datasets = {}
            for t in types:
                for ident in sorted(os.listdir(os.path.join(data, t))):
                    # a dataset is keyed by the instrument id, or (bars) by a bar type that starts with it
                    if ident == iid or (t == "bars" and ident.startswith(iid + "-")):
                        key = t if ident == iid else f"{t}:{ident[len(iid) + 1:]}"
                        datasets[key] = _span(os.path.join(data, t, ident))
            sym, _, venue = iid.rpartition(".")
            label, kind = CLASSES[cls]
            out.append({"instrument_id": iid, "symbol": sym, "venue": venue, "instrument_class": cls,
                        "class_label": label, "kind": kind, "catalog": catalog, "datasets": datasets,
                        "provenance": prov.get(iid, [])})
    return out


def all_instruments(root: str) -> list[dict]:
    return [i for cat in catalogs_under(root) for i in instruments(cat)]
