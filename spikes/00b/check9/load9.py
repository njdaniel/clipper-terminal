#!/usr/bin/env python3
"""Place paper orders from the controller's login via the same native transport as the CLI."""

from __future__ import annotations

import argparse
from collections import Counter
import http.client
import json
import sys
import time

from clipper_spike.peer import PROTOCOL_VERSION, NativeConnection, NativeError, native_request

ARGS = None


def check_version():
    """The CLI's per-request version check, done once up front so each write is a single native request."""
    _, hello = native_request("GET", "/v1/hello", check_version=False, timeout=4)
    if hello.get("protocol_version") != PROTOCOL_VERSION:
        raise SystemExit(f"service speaks {hello.get('protocol_version')}, load speaks {PROTOCOL_VERSION}")


def request(path, body, stage, approval_id=None):
    """POST over the native socket. With --mark-sends, a 'sent' frame is written only after the whole request has been
    written to the service's socket, and a 'request_closed' frame for any request that is not acknowledged, so the
    host ledger's last frame is 'sent' only while a delivered write is waiting for its reply."""
    c = NativeConnection(timeout=4)
    try:
        c.connect()
        c.request("POST", path, body=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json", "X-Clipper-Client": "cli"})
        marker(stage, "sent", approval_id)
        r = c.getresponse()
        raw = r.read()
    except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError) as exc:
        raise NativeError("service_disconnected", type(exc).__name__)
    finally:
        c.close()
    try:
        return r.status, json.loads(raw) if raw else {}
    except ValueError:
        return r.status, {"raw": raw.decode(errors="replace")}


def report(event, **fields):
    print(json.dumps({"event": event, "time": time.time(), **fields}), file=sys.stderr, flush=True)


def marker(stage, event, approval_id=None, **fields):
    if ARGS.mark_sends and not ARGS.prepare_only:
        emit({"event": event, "session": ARGS.session, "stage": stage, "time": time.time(),
              "approval_id": approval_id, **fields})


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
    global ARGS
    ARGS = args
    if args.count < 0 or args.interval < 0 or (args.prepare_only and not args.count):
        parser.error("provide a finite positive count for --prepare-only and a nonnegative interval")
    base = f"/v1/sessions/{args.session}"
    order = {"side": "buy", "qty": 1, "price": 1, "delay": args.delay, "fill_after": args.fill_after}
    check_version()
    sequence = acknowledged = 0
    attempt = 0
    prep_statuses = Counter()
    failure = None
    while not args.count or attempt < args.count:
        attempt += 1
        approval_id = None
        stage = "prepare"
        try:
            status, prepared = request(f"{base}/orders", order, "prepare")
            prep_statuses[status] += 1
            if not args.prepare_only:
                if status == 200:
                    approval_id = prepared["approval_id"]
                    sequence += 1
                    emit({"event": "prepared", "session": args.session, "sequence": sequence, "time": time.time(),
                          "approval_id": approval_id, "digest": prepared["digest"], "intent": prepared["intent"]})
                    stage = "approve"
                    status, approved = request(f"{base}/approvals/{approval_id}/approve", {}, "approve", approval_id)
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
                    marker(stage, "request_closed", approval_id, outcome=f"http_{status}")
                    report("request_refused", stage=stage, session=args.session, attempt=attempt,
                           approval_id=approval_id, http_status=status)
            elif status != 200:
                failure = {"http_status": status, "error": prepared.get("error"), "retryable": prepared.get("retryable")}
                break
        except (NativeError, OSError) as exc:
            marker(stage, "request_closed", approval_id, outcome="transport_error")
            report("transport_error", stage=stage, session=args.session, attempt=attempt, approval_id=approval_id,
                   error=exc.code if isinstance(exc, NativeError) else type(exc).__name__)
        time.sleep(args.interval)
    if args.prepare_only:
        emit({"session": args.session, "prepare_statuses": dict(prep_statuses), "failure": failure})
    else:
        report("load_finished", session=args.session, attempts=attempt, acknowledgements=acknowledged)


if __name__ == "__main__":
    main()
