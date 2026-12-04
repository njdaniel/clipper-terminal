#!/usr/bin/env python3
"""Place paper orders from the controller's login via the same native transport as the CLI."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import sys
import time

from clipper_spike.peer import NativeError, native_request


def request(path, body):
    return native_request("POST", path, body, headers={"X-Clipper-Client": "cli"}, timeout=4)


def report(event, **fields):
    print(json.dumps({"event": event, "time": time.time(), **fields}), file=sys.stderr, flush=True)


def emit(record):
    print(json.dumps(record, separators=(",", ":")), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session")
    parser.add_argument("--count", type=int, default=0, help="stop after this many attempts; 0 loops indefinitely")
    parser.add_argument("--interval", type=float, default=0.1)
    parser.add_argument("--fill-after", type=float, default=0.2)
    parser.add_argument("--prepare-only", action="store_true", help="exercise app.db writes during disk pressure")
    args = parser.parse_args()
    if args.count < 0 or args.interval < 0 or (args.prepare_only and not args.count):
        parser.error("provide a finite positive count for --prepare-only and a nonnegative interval")
    base = f"/v1/sessions/{args.session}"
    order = {"side": "buy", "qty": 1, "price": 1, "delay": 0, "fill_after": args.fill_after}
    sequence = acknowledged = 0
    prep_statuses = Counter()
    while not args.count or sequence < args.count:
        sequence += 1
        approval_id = None
        stage = "prepare"
        try:
            status, prepared = request(f"{base}/orders", order)
            prep_statuses[status] += 1
            if not args.prepare_only:
                if status == 200:
                    approval_id = prepared["approval_id"]
                    report("approval_prepared", session=args.session, sequence=sequence, approval_id=approval_id)
                    stage = "approve"
                    status, approved = request(f"{base}/approvals/{approval_id}/approve", {})
                    if status == 200:
                        receipt = (approved.get("worker") or {}).get("receipt")
                        if receipt is not None:
                            receipt = {key: receipt[key] for key in ("command_id", "digest", "event_id", "status")}
                        emit({"session": args.session, "sequence": sequence, "time": time.time(),
                              "approval_id": approved["approval_id"], "approval_state": "consumed",
                              "command_id": approved["command_id"], "receipt": receipt})
                        acknowledged += 1
                if status != 200:
                    report("request_refused", stage=stage, session=args.session, sequence=sequence,
                           approval_id=approval_id, http_status=status)
            elif status == 500:
                break  # the driver verifies that SQLite reported FULL for this request
        except (NativeError, OSError) as exc:
            report("transport_error", stage=stage, session=args.session, sequence=sequence, approval_id=approval_id,
                   error=exc.code if isinstance(exc, NativeError) else type(exc).__name__)
        time.sleep(args.interval)
    if args.prepare_only:
        emit({"session": args.session, "prepare_statuses": dict(prep_statuses)})
    else:
        report("load_finished", session=args.session, attempts=sequence, acknowledgements=acknowledged)


if __name__ == "__main__":
    main()
