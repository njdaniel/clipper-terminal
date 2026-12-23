"""Real development data (D39): 1m bars with exchange-flagged buy/sell volume, derived from TradeTicks read back
from a NautilusTrader Parquet catalog by spikes/00c/realdata/binance_import.py.

Off unless CLIPPER_REAL_DATA names a directory holding <SYMBOL>-derived-1m.json files. The files are never in
the repo: Binance public data is CC BY-NC-SA 4.0, personal and non-commercial, with attribution.
"""
from __future__ import annotations

import functools
import glob
import json
import os

SUFFIX = "-derived-1m.json"


@functools.lru_cache(maxsize=1)
def _load() -> dict:
    root = os.environ.get("CLIPPER_REAL_DATA", "")
    out = {}
    if not root or not os.path.isdir(root):
        return out
    for path in sorted(glob.glob(os.path.join(root, "*" + SUFFIX))):
        with open(path) as f:
            d = json.load(f)
        cols = d["columns"]
        n = len(cols["t"])
        if d.get("bar_seconds") != 60 or n == 0 or n % 1440 or any(len(v) != n for v in cols.values()):
            raise ValueError(f"{path}: expected whole UTC days of 1m bars")
        if any(b - a != 60 for a, b in zip(cols["t"], cols["t"][1:])) or cols["t"][0] % 86400:
            raise ValueError(f"{path}: 1m bars must be contiguous from 00:00 UTC")
        d["_path"] = path
        out[d["symbol"]] = d
    return out


def symbols() -> list:
    return sorted(_load())


def columns(symbol: str) -> dict:
    return _load()[symbol]["columns"]


def provenance(symbol: str) -> dict:
    return dict(_load()[symbol]["provenance"])


def path_of(symbol: str) -> str | None:
    d = _load().get(symbol)
    return d["_path"] if d else None


def backtest(symbol: str) -> dict | None:
    """Draft F1: a NautilusTrader backtest on this symbol's real trades (spikes/00c/realdata/nautilus_backtest.py),
    if one was run: <SYMBOL>-backtest.json beside the derived bars. Not cached, so a new run shows at once."""
    root = os.environ.get("CLIPPER_REAL_DATA", "")
    path = os.path.join(root, f"{symbol}-backtest.json") if root else ""
    if not path or not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f)
