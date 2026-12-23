"""D37 prototype (draft issue A4, part): what each dataset is, under which licence, and what may be done with it.

Every dataset the service can chart has a record: provider, licence, plan, when it was retrieved, when the licence
ends (if it does), and the symbols it covers. `export_check` answers whether data may leave the machine for a
purpose (personal use, commercial use, shared privately, published) from the licence's terms and the project's own
rules (D39: Binance public data is development data only and never goes in the repo). `purge_plan` lists the files a
dataset whose licence has ended would remove; this prototype only plans, it never deletes. Throwaway (informs E07).
"""
from __future__ import annotations

import datetime as dt
import os

from . import fixtures, realdata

# What a licence allows. "conditions" are what a permitted use must carry.
LICENCES = {
    "synthetic": {"commercial": True, "share": True, "publish": True, "conditions": [],
                  "summary": "seeded synthetic data made by Clipper; no third-party rights"},
    "CC BY-NC-SA 4.0": {"commercial": False, "share": True, "publish": True,
                        "conditions": ["attribution", "non-commercial", "same licence for derived data"],
                        "summary": "Creative Commons Attribution-NonCommercial-ShareAlike 4.0"},
}
PURPOSES = ("personal", "commercial", "share", "publish")
# Project rules that are stricter than a licence (decision id -> rule).
PROJECT_RULES = {
    "D39": {"providers": ("Binance public data",), "refuse": ("commercial", "publish"),
            "why": "development data only; never committed or published (D39)"},
}


def _retrieved(symbol: str) -> tuple[str | None, str]:
    p = realdata.provenance(symbol)
    if p.get("retrieved"):
        return p["retrieved"], "provenance"
    path = realdata.path_of(symbol)
    if path and os.path.exists(path):
        return dt.datetime.fromtimestamp(os.path.getmtime(path), dt.timezone.utc).date().isoformat(), "file time"
    return None, "unknown"


def records() -> list[dict]:
    out = [{"id": "synthetic-fixtures", "provider": "Clipper (seeded synthetic random walk)", "licence": "synthetic",
            "plan": None, "retrieved": None, "retrieved_from": "generated", "expires": None,
            "symbols": sorted(s for s in fixtures.SYMBOLS if s not in realdata.symbols()), "real_market_data": False,
            "files": []}]
    for sym in realdata.symbols():
        p = realdata.provenance(sym)
        retrieved, src = _retrieved(sym)
        out.append({"id": f"real-{sym.lower()}", "provider": p.get("provider"), "licence": p.get("licence"),
                    "plan": p.get("plan"), "retrieved": retrieved, "retrieved_from": src,
                    "expires": p.get("licence_ends"), "symbols": [sym], "real_market_data": True,
                    "attribution": p.get("attribution"), "terms": p.get("terms"),
                    "files": [f for f in [realdata.path_of(sym)] if f]})
    return out


def get(dataset_id: str) -> dict | None:
    return next((r for r in records() if r["id"] == dataset_id), None)


def for_symbol(symbol: str) -> dict | None:
    return next((r for r in records() if symbol in r["symbols"]), None)


def export_check(rec: dict, purpose: str) -> dict:
    if purpose not in PURPOSES:
        return {"error": "bad_purpose", "known": list(PURPOSES)}
    lic = LICENCES.get(rec["licence"])
    if lic is None:                                    # an unknown licence allows nothing beyond personal use
        ok = purpose == "personal"
        return {"dataset": rec["id"], "purpose": purpose, "allowed": ok, "conditions": [],
                "reasons": [f"licence {rec['licence']!r} is not known to Clipper: only personal use"]}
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
    if expired(rec):
        ok = False; reasons.append(f"licence ended {rec['expires']}")
    return {"dataset": rec["id"], "purpose": purpose, "allowed": ok,
            "conditions": lic["conditions"] if ok else [], "attribution": rec.get("attribution"),
            "reasons": reasons or [lic["summary"]]}


def expired(rec: dict, today: dt.date | None = None) -> bool:
    if not rec.get("expires"):
        return False
    return dt.date.fromisoformat(rec["expires"]) < (today or dt.datetime.now(dt.timezone.utc).date())


def purge_plan(today: dt.date | None = None) -> dict:
    gone = [r for r in records() if expired(r, today)]
    return {"dry_run": True, "datasets": [{"id": r["id"], "expires": r["expires"], "files": r["files"]} for r in gone],
            "note": "prototype: lists what a licence end would remove; it deletes nothing"}
