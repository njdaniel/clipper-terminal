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


def sending(args, stage, approval_id=None):
    if args.mark_sends and not args.prepare_only:
        emit({"event": "sending", "session": args.session, "stage": stage, "time": time.time(),
              "approval_id": approval_id})


def emit(record):
    print(json.dumps(record, separators=(",", ":")), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session")
    parser.add_argument("--count", type=int, default=0, help="stop after this many attempts; 0 loops indefinitely")
    parser.add_argument("--interval", type=float, default=0.1)
    parser.add_argument("--fill-after", type=float, default=0.2)
    parser.add_argument("--delay", type=float, default=0)
    parser.add_argument("--prepare-only", action="store_true", help="exercise app.db writes during disk pressure")
    parser.add_argument("--mark-sends", action="store_true",
                        help="emit a 'sending' frame before each request so a power cut can show one outstanding")
    args = parser.parse_args()
    if args.count < 0 or args.interval < 0 or (args.prepare_only and not args.count):
        parser.error("provide a finite positive count for --prepare-only and a nonnegative interval")
    base = f"/v1/sessions/{args.session}"
    order = {"side": "buy", "qty": 1, "price": 1, "delay": args.delay, "fill_after": args.fill_after}
    sequence = acknowledged = 0
    attempt = 0
    prep_statuses = Counter()
    failure = None
    while not args.count or attempt < args.count:
        attempt += 1
        approval_id = None
        stage = "prepare"
        try:
            sending(args, "prepare")
            status, prepared = request(f"{base}/orders", order)
            prep_statuses[status] += 1
            if not args.prepare_only:
                if status == 200:
                    approval_id = prepared["approval_id"]
                    sequence += 1
                    emit({"event": "prepared", "session": args.session, "sequence": sequence, "time": time.time(),
                          "approval_id": approval_id, "digest": prepared["digest"], "intent": prepared["intent"]})
                    stage = "approve"
                    sending(args, "approve", approval_id)
                    status, approved = request(f"{base}/approvals/{approval_id}/approve", {})
                    if status == 200:
                        receipt = (approved.get("worker") or {}).get("receipt")
                        if receipt is not None:
                            receipt = {key: receipt[key] for key in (
                                "command_id", "digest", "event_id", "status", "order_id", "resolving_event",
                                "refusal_reason") if key in receipt}
                        sequence += 1
                        emit({"event": "approved", "session": args.session, "sequence": sequence, "time": time.time(),
                              "approval_id": approved["approval_id"], "approval_state": "consumed",
                              "command_id": approved["command_id"], "receipt": receipt})
                        acknowledged += 1
                if status != 200:
                    report("request_refused", stage=stage, session=args.session, attempt=attempt,
                           approval_id=approval_id, http_status=status)
            elif status != 200:
                failure = {"http_status": status, "error": prepared.get("error"), "retryable": prepared.get("retryable")}
                break
        except (NativeError, OSError) as exc:
            report("transport_error", stage=stage, session=args.session, attempt=attempt, approval_id=approval_id,
                   error=exc.code if isinstance(exc, NativeError) else type(exc).__name__)
        time.sleep(args.interval)
    if args.prepare_only:
        emit({"session": args.session, "prepare_statuses": dict(prep_statuses), "failure": failure})
    else:
        report("load_finished", session=args.session, attempts=attempt, acknowledgements=acknowledged)


if __name__ == "__main__":
    main()
