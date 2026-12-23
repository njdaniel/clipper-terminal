"""D37 prototype (draft issue A4): dataset provenance stored in a NautilusTrader ParquetDataCatalog, beside the data.

One small JSON record per dataset, at <catalog>/clipper-provenance/<data_type>/<instrument_id>.json, mirroring
Nautilus's own <catalog>/data/<data_type>/<instrument_id>/ layout. Why a sidecar file outside data/ and not
Parquet key-value metadata:
- Nautilus 2.0 writes and rewrites the Parquet files itself (Rust writer): consolidate_catalog merges files into
  new ones, delete_data_range splits them, reset_data_file_names renames them. Metadata we put in a file would have
  to survive every one of those, and there is no API to set it (the stock nautilus-venv has no pyarrow either).
- Nautilus only reads <catalog>/data/, so nothing it does can drop or corrupt a record under clipper-provenance/.
  (A sidecar inside data/<type>/<id>/ was also tolerated by query and consolidate in a check on 2.0.0rc9, but
  that is Nautilus's directory and a later version may clean it.)
- The service reads provenance as plain JSON, without Nautilus or pyarrow in its environment.
- One file per dataset: no shared file to contend for, and a purge removes the record with the data.
Pure Python on purpose: binance_import.py (nautilus-venv) and the service (dev-venv) both use it. Throwaway.
"""
from __future__ import annotations

import glob
import json
import os

DIRNAME = "clipper-provenance"
REQUIRED = ("provider", "licence", "plan", "retrieved")     # plan may be None (no plan), but must be stated


def record_path(catalog: str, data_type: str, instrument_id: str) -> str:
    for part in (data_type, instrument_id):
        if not part or "/" in part or part.startswith("."):
            raise ValueError(f"bad catalog path part {part!r}")
    return os.path.join(catalog, DIRNAME, data_type, instrument_id + ".json")


def data_dir(catalog: str, data_type: str, instrument_id: str) -> str:
    return os.path.join(catalog, "data", data_type, instrument_id)


def write(catalog: str, data_type: str, instrument_id: str, record: dict) -> str:
    """Write (atomically replace) the dataset's record. Refuses a record without provider, licence, plan, retrieved."""
    missing = [k for k in REQUIRED if k not in record]
    if missing:
        raise ValueError(f"provenance record lacks {missing}")
    path = record_path(catalog, data_type, instrument_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    body = {**record, "data_type": data_type, "instrument_id": instrument_id}
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(body, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return path


def read_all(catalog: str) -> list[dict]:
    """Every record in the catalog: {catalog, data_type, instrument_id, path, data_dir, record}."""
    out = []
    for path in sorted(glob.glob(os.path.join(catalog, DIRNAME, "*", "*.json"))):
        data_type = os.path.basename(os.path.dirname(path))
        iid = os.path.basename(path)[:-len(".json")]
        with open(path) as f:
            rec = json.load(f)
        out.append({"catalog": catalog, "data_type": data_type, "instrument_id": iid, "path": path,
                    "data_dir": data_dir(catalog, data_type, iid), "record": rec})
    return out


def catalogs_under(root: str) -> list[str]:
    """Catalogs directly under a data root (e.g. CLIPPER_REAL_DATA/catalog) that carry provenance records."""
    if not root or not os.path.isdir(root):
        return []
    return sorted(os.path.dirname(p) for p in glob.glob(os.path.join(root, "*", DIRNAME)) if os.path.isdir(p))
