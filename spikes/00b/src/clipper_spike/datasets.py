"""D37 prototype (draft issue A4, part): what each dataset is, under which licence, and what may be done with it.

Every dataset the service can chart has a record: provider, licence, plan, when it was retrieved, when the licence
ends (if it does), and the symbols it covers. `export_check` answers whether data may leave the machine for a
purpose (personal use, commercial use, shared privately, published) from the licence's terms and the project's own
rules (D39: Binance public data is development data only and never goes in the repo). `purge_plan` lists the files of
every dataset whose licence has ended, with the date they must be gone by (e.g. Massive: within 30 days after the
licence ends), and an id for that exact plan; `purge` deletes those files only when given that id, refuses any
path outside the data root, and records the purge. `guard` is what every route that hands out data calls.
Records come from the derived files (realdata.py) and from provenance stored in the Nautilus catalog itself
(catalog_provenance.py); the catalog's record wins where both say something. Throwaway (informs E07).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import time

from . import catalog_provenance, fixtures, paths, realdata

# What a licence allows. "conditions" are what a permitted use must carry.
LICENCES = {
    "synthetic": {"commercial": True, "share": True, "publish": True, "conditions": [],
                  "summary": "seeded synthetic data made by Clipper; no third-party rights"},
    "CC BY-NC-SA 4.0": {"commercial": False, "share": True, "publish": True,
                        "conditions": ["attribution", "non-commercial", "same licence for derived data"],
                        "summary": "Creative Commons Attribution-NonCommercial-ShareAlike 4.0"},
    # A4's test case, modelled on Massive Basic (docs/architecture/data-provider-check.md): personal, non-business
    # use while licensed; delete within 30 days after the licence ends. Not Massive's full terms.
    "Massive-style subscription (test)": {"commercial": False, "share": False, "publish": False,
                                          "conditions": ["personal, non-business use"], "delete_within_days": 30,
                                          "summary": "vendor subscription: personal use while licensed; "
                                                     "delete within 30 days after the licence ends"},
}
PURPOSES = ("personal", "commercial", "share", "publish")
# Project rules that are stricter than a licence (decision id -> rule).
PROJECT_RULES = {
    "D39": {"providers": ("Binance public data",), "refuse": ("commercial", "publish"),
            "why": "development data only; never committed or published (D39)"},
}


def _root() -> str:
    return os.environ.get("CLIPPER_REAL_DATA", "")


def _catalog_entries() -> list[dict]:
    return [e for cat in catalog_provenance.catalogs_under(_root()) for e in catalog_provenance.read_all(cat)]


def _retrieved(p: dict, path: str | None) -> tuple[str | None, str]:
    if p.get("retrieved"):
        return p["retrieved"], "provenance"
    if path and os.path.exists(path):
        return dt.datetime.fromtimestamp(os.path.getmtime(path), dt.timezone.utc).date().isoformat(), "file time"
    return None, "unknown"


def _purge_by(p: dict) -> str | None:
    days = (LICENCES.get(p.get("licence")) or {}).get("delete_within_days")
    if not p.get("licence_ends") or days is None:
        return None
    return (dt.date.fromisoformat(p["licence_ends"]) + dt.timedelta(days=days)).isoformat()


def _record(rid: str, p: dict, symbols: list, files: list, retrieved: tuple, catalog: list) -> dict:
    return {"id": rid, "provider": p.get("provider"), "licence": p.get("licence"), "plan": p.get("plan"),
            "retrieved": retrieved[0], "retrieved_from": retrieved[1], "expires": p.get("licence_ends"),
            "purge_by": _purge_by(p), "symbols": symbols, "real_market_data": p.get("real_market_data", True),
            "attribution": p.get("attribution"), "terms": p.get("terms"), "catalog": catalog,
            "files": [f for f in files if f]}


def records() -> list[dict]:
    out = [{"id": "synthetic-fixtures", "provider": "Clipper (seeded synthetic random walk)", "licence": "synthetic",
            "plan": None, "retrieved": None, "retrieved_from": "generated", "expires": None, "purge_by": None,
            "symbols": sorted(s for s in fixtures.SYMBOLS if s not in realdata.symbols()), "real_market_data": False,
            "catalog": [], "files": []}]
    cats, used = _catalog_entries(), set()
    for sym in realdata.symbols():
        p = realdata.provenance(sym)
        linked = [e for e in cats if p.get("instrument_id") and e["instrument_id"] == p["instrument_id"]]
        for e in linked:
            used.add(e["path"])
            p.update(e["record"])                       # the catalog's record is the dataset's record of truth
        path = realdata.path_of(sym)
        bt = os.path.join(os.path.dirname(path), f"{sym}-backtest.json") if path else None
        files = [path, bt if bt and os.path.exists(bt) else None]
        files += [f for e in linked for f in (e["data_dir"], e["path"])]
        out.append(_record(f"real-{sym.lower()}", p, [sym], files, _retrieved(p, path),
                           [f"{e['data_type']}/{e['instrument_id']}" for e in linked]))
    for e in cats:                                      # catalog data no derived file serves (not charted)
        if e["path"] not in used:
            out.append(_record(f"catalog-{e['data_type']}-{e['instrument_id']}".lower(), e["record"], [],
                               [e["data_dir"], e["path"]], _retrieved(e["record"], None),
                               [f"{e['data_type']}/{e['instrument_id']}"]))
    return out


def get(dataset_id: str) -> dict | None:
    return next((r for r in records() if r["id"] == dataset_id), None)


def for_symbol(symbol: str) -> dict | None:
    return next((r for r in records() if symbol in r["symbols"]), None)


def export_check(rec: dict, purpose: str, today: dt.date | None = None) -> dict:
    if purpose not in PURPOSES:
        return {"error": "bad_purpose", "known": list(PURPOSES)}
    lic = LICENCES.get(rec["licence"])
    if lic is None:                                    # an unknown licence allows nothing beyond personal use
        reasons = [f"licence {rec['licence']!r} is not known to Clipper: only personal use"]
        if expired(rec, today):
            reasons.append(f"licence ended {rec['expires']}")
        ok = purpose == "personal" and not expired(rec, today)
        return {"dataset": rec["id"], "purpose": purpose, "allowed": ok, "conditions": [], "reasons": reasons}
    reasons, ok = [], True
    if purpose == "commercial" and not lic["commercial"]:
        ok = False; reasons.append(f"{rec['licence']} does not allow commercial use")
    if purpose == "share" and not lic["share"]:
        ok = False; reasons.append(f"{rec['licence']} does not allow sharing")
    if purpose == "publish" and not lic["publish"]:
        ok = False; reasons.append(f"{rec['licence']} does not allow publishing")
    for rule_id, rule in PROJECT_RULES.items():
        if any((rec.get("provider") or "").startswith(p) for p in rule["providers"]) and purpose in rule["refuse"]:
            ok = False; reasons.append(f"{rule_id}: {rule['why']}")
    if expired(rec, today):
        ok = False; reasons.append(f"licence ended {rec['expires']}"
                                   + (f"; delete by {rec['purge_by']}" if rec.get("purge_by") else ""))
    return {"dataset": rec["id"], "purpose": purpose, "allowed": ok,
            "conditions": lic["conditions"] if ok else [], "attribution": rec.get("attribution"),
            "reasons": reasons or [lic["summary"]]}


def expired(rec: dict, today: dt.date | None = None) -> bool:
    if not rec.get("expires"):
        return False
    return dt.date.fromisoformat(rec["expires"]) < (today or dt.datetime.now(dt.timezone.utc).date())


def guard(symbol: str, purpose: str = "personal") -> dict | None:
    """None when the symbol's data may be used for the purpose (or the symbol is unknown: the route's own 404
    applies); otherwise the refusal body every data route returns (HTTP 451)."""
    rec = for_symbol(symbol)
    if rec is None:
        return None
    c = export_check(rec, purpose)
    if "error" in c:
        return c
    return None if c["allowed"] else {"error": "licence_refused", "symbol": symbol, **c}


def _today(today: dt.date | None) -> dt.date:
    return today or dt.datetime.now(dt.timezone.utc).date()


def purge_plan(today: dt.date | None = None) -> dict:
    day = _today(today)
    gone = [r for r in records() if expired(r, day)]
    items = [{"id": r["id"], "licence": r["licence"], "expires": r["expires"], "purge_by": r["purge_by"],
              "overdue": bool(r["purge_by"]) and dt.date.fromisoformat(r["purge_by"]) < day,
              "symbols": r["symbols"], "files": r["files"]} for r in gone]
    pid = hashlib.sha256(json.dumps([[x["id"], x["files"]] for x in items]).encode()).hexdigest()[:12] if items else None
    return {"dry_run": True, "date": day.isoformat(), "plan_id": pid, "datasets": items,
            "note": "nothing is deleted until the purge is confirmed with this plan_id" if items else "nothing to purge"}


def purge_log() -> str:
    return str(paths.state_dir() / "dataset-purges.jsonl")


def _log(rec: dict) -> None:
    os.makedirs(os.path.dirname(purge_log()), exist_ok=True)
    with open(purge_log(), "a") as f:
        f.write(json.dumps({"t": time.time(), **rec}) + "\n")
        f.flush()
        os.fsync(f.fileno())


def purges(limit: int = 20) -> list[dict]:
    try:
        with open(purge_log()) as f:
            return [json.loads(x) for x in f.read().splitlines() if x][-limit:]
    except OSError:
        return []


def _forget(symbols: list) -> None:
    """Drop purged symbols from the running service (the data is in memory as well as on disk)."""
    realdata._load.cache_clear()
    for sym in symbols:
        fixtures.REAL.discard(sym)
        fixtures.SYMBOLS.pop(sym, None)
    fixtures.series.cache_clear()


def purge(confirm: str | None, today: dt.date | None = None) -> dict:
    """Delete the files of every dataset in today's purge plan, only if `confirm` is that plan's id. Every path
    must lie inside the data root (CLIPPER_REAL_DATA); one that does not stops the purge before anything goes."""
    plan = purge_plan(today)
    if not plan["datasets"]:
        return {"error": "nothing_to_purge", "plan": plan}
    if confirm != plan["plan_id"]:
        return {"error": "confirm_mismatch", "detail": "confirm with the plan_id of the plan shown", "plan": plan}
    root = os.path.realpath(_root())
    files = [f for x in plan["datasets"] for f in x["files"]]
    outside = [f for f in files if not _root() or os.path.commonpath([root, os.path.realpath(f)]) != root
               or os.path.realpath(f) == root]
    if outside:
        return {"error": "outside_data_root", "files": outside, "plan": plan}
    _log({"event": "purge_started", "plan_id": plan["plan_id"], "date": plan["date"], "datasets": plan["datasets"]})
    deleted, missing = [], []
    for f in files:
        if os.path.isdir(f) and not os.path.islink(f):
            shutil.rmtree(f)
            deleted.append(f)
        elif os.path.lexists(f):
            os.remove(f)
            deleted.append(f)
        else:
            missing.append(f)
    done = {"event": "purge_done", "plan_id": plan["plan_id"], "date": plan["date"],
            "datasets": [{k: x[k] for k in ("id", "licence", "expires", "purge_by", "overdue")} for x in plan["datasets"]],
            "deleted": deleted, "missing": missing}
    _log(done)
    _forget([s for x in plan["datasets"] for s in x["symbols"]])
    return {"purged": True, **done, "log": purge_log()}
