#!/usr/bin/env python3
"""Check host acknowledgement ledgers against recovered check 9 snapshots."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys


# 9.8 --mark-sends frames: 'sent' (request written to the socket; runs before run 8 used 'sending', written before the
# CLI's version preflight) and 'request_closed' (request not acknowledged). None carries a sequence.
MARKERS = {"sending", "sent", "request_closed"}


def ledger(path, allow_partial, interrupted_frames):
    with path.open("rb") as stream:
        for line in stream:
            unterminated = not line.endswith(b"\n")
            if unterminated and not allow_partial:
                raise ValueError(f"{path}: unterminated acknowledgement line")
            try:
                yield json.loads(line)
            except ValueError as exc:
                if unterminated:
                    interrupted_frames.append({"ledger": str(path), "bytes": len(line)})
                    return  # SSH can lose the tail of the last frame on a power cut.
                raise ValueError(f"{path}: malformed acknowledgement line") from exc


def receipt_status_matches(ack, command, events, command_events):
    """Validate the status the caller saw, even if a later commit advanced it."""
    status = ack["status"]
    resolved = events.get(ack.get("resolving_event"), {})
    payload = resolved.get("payload") or {}
    by_kind = {
        "accepted": {"order_accepted"},
        "filled": {"order_filled"},
        "withdrawn": {"command_withdrawn", "withdrawn_by_halt"},
        "rejected": {"cancel_rejected"},
    }
    if status in by_kind:
        return resolved.get("kind") in by_kind[status] and payload.get("command_id") == command["command_id"]
    if status == "received":
        return events[ack["event_id"]]["kind"] == "command_received" and ack.get("resolving_event") is None
    if status == "dispatched":
        return (ack.get("resolving_event") is None
                and any(event["kind"] == "cancel_requested" for event in command_events))
    if status == "cancelled":
        return (resolved.get("kind") == "order_cancelled" and payload.get("order_id") == command["order_id"]
                and command["status"] == status and resolved["id"] == command["resolving_event"])
    if status == "refused":
        return (command["status"] == status and resolved.get("id") == command["received_event"]
                and ack.get("refusal_reason") == command["payload"].get("refusal_reason"))
    return False


def verify(data, acks, errors):
    session, app, journal = (data[name] for name in ("session", "app", "journal"))

    def need(condition, detail):
        if not condition:
            errors.append(f"{session}: {detail}")

    def unique(entries, key, label):
        indexed = {entry[key]: entry for entry in entries}
        need(len(indexed) == len(entries), f"duplicate {label}")
        return indexed

    for source, db in (("app.db", app), ("journal", journal)):
        need(db["integrity_check"] == ["ok"], f"{source} integrity_check failed")
        need(db["reader_settings"]["journal_mode"] == "wal", f"{source} is outside WAL mode")

    commands = unique(journal["commands"], "command_id", "receipt")
    orders = unique(journal["orders"], "command_id", "order for a command")
    events = unique(journal["events"], "id", "journal event")
    outbox = unique(app["outbox"], "command_id", "outbox command")
    approvals = unique(app["approvals"], "approval_id", "approval")
    fills = Counter()
    fill_ids = set()
    command_events = {}
    dispatches = {name: Counter() for name in ("command_dispatched", "order_accepted", "cancel_requested", "cancel_rejected")}
    cancellations = Counter()
    for event in events.values():
        kind = event["kind"]
        payload = event["payload"] or {}
        if not isinstance(payload, dict):
            continue
        cid = payload.get("command_id")
        if cid:
            command_events.setdefault(cid, []).append(event)
        if kind in dispatches:
            dispatches[kind][cid] += 1
            need(cid in commands, f"{kind}: event has no command {cid}")
        if kind == "order_cancelled":
            cancellations[payload.get("order_id")] += 1
        if kind != "order_filled":
            continue
        fills[cid] += 1
        fill_ids.add(event["id"])
        need(cid in orders and orders[cid]["order_id"] == event["payload"]["order_id"], f"{cid}: fill has no order")
        need(cid in commands and commands[cid]["status"] == "filled"
             and commands[cid]["resolving_event"] == event["id"], f"{cid}: fill has no matching receipt outcome")
    need(all(count == 1 for count in fills.values()), "duplicate fill for a command")
    for kind, counts in dispatches.items():
        need(all(count == 1 for count in counts.values()), f"duplicate {kind} for a command")
    for kind in ("command_dispatched", "order_accepted"):
        need(dispatches[kind] == Counter({cid: 1 for cid in orders}), f"{kind} events disagree with orders")
    need(all(count == 1 for count in cancellations.values()), "duplicate venue cancel acknowledgement for an order")
    need(cancellations == Counter(order["order_id"] for order in orders.values() if order["status"] == "cancelled"),
         "cancel acknowledgement events disagree with cancelled orders")
    for name in ("positions", "cash", "attribution"):
        projected = unique(journal[name], "event_id", f"{name} projection")
        need(projected.keys() == fill_ids, f"{name} projection differs from committed fills")
    for row in journal["attribution"]:
        event = events.get(row["event_id"], {})
        payload = event.get("payload") or {}
        need(all(row[k] == payload.get(k) for k in ("command_id", "approval_id", "actor")),
             f"incorrect fill attribution at {row['event_id']}")
    for cid, order in orders.items():
        need(cid in commands and commands[cid]["order_id"] == order["order_id"], f"{cid}: order has no receipt")
        need((order["status"] == "filled") == (cid in fills), f"{cid}: order status disagrees with fill ledger")
    receipts = Counter(event["payload"]["command_id"] for event in events.values()
                       if event["kind"] in {"command_received", "command_refused", "refused_expired", "refused_policy"})
    need(receipts == Counter({cid: 1 for cid in commands}), "receipt events and receipt rows disagree")
    for cid, row in commands.items():
        received = events.get(row["received_event"], {})
        need((received.get("payload") or {}).get("command_id") == cid, f"{cid}: missing receipt event")
        if row["resolving_event"] is not None:
            need(row["resolving_event"] in events, f"{cid}: missing resolving event")
        if row["approval_id"] is not None:
            need(cid in outbox and outbox[cid]["approval_id"] == row["approval_id"],
                 f"{cid}: human receipt has no corresponding outbox row")

    for approval in approvals.values():
        if approval["state"] == "consumed":
            row = outbox.get(approval["command_id"], {})
            need(row.get("approval_id") == approval["approval_id"] and row.get("digest") == approval["digest"],
                 f"{approval['approval_id']}: consumed approval has no matching outbox row")
    for cid, row in outbox.items():
        receipt = commands.get(cid)
        outcome = row["receipt"] or {}
        saved = outcome.get("receipt") or {}
        if row["approval_id"] is not None:
            approval = approvals.get(row["approval_id"], {})
            need(approval.get("command_id") == cid and approval.get("state") == "consumed"
                 and approval.get("digest") == row["digest"], f"{cid}: orphan outbox command")
        need(not row["halt_pending"], f"{cid}: halt reconciliation did not clear the pending flag")
        if row["state"] == "receipted" or (row["state"] == "refused" and saved):
            need(receipt is not None and receipt["digest"] == row["digest"]
                 and saved.get("command_id") == cid and saved.get("digest") == row["digest"]
                 and saved.get("event_id") == receipt["received_event"], f"{cid}: outbox receipt disagrees with journal")
            if receipt is not None:
                reason = receipt["payload"].get("refusal_reason")
                if receipt["status"] in {"refused_expired", "refused_policy"}:
                    reason = receipt["status"]  # A migrated outbox can refer to a pre-fix journal.
                if row["state"] == "refused":
                    need(bool(reason) and outcome.get("error") == saved.get("refusal_reason") == reason
                         and saved.get("status") == "refused"
                         and receipt["resolving_event"] == receipt["received_event"],
                         f"{cid}: durable refusal or its reason disagrees with the journal")
                else:
                    need(not reason and saved.get("status") != "refused", f"{cid}: refusal recorded as a receipt")
        elif row["state"] == "refused":
            # Authority refusals are made before worker admission. The gateway checks for a prior receipt.
            need(receipt is None and outcome.get("error") in {"not_controller_login", "not_controller_actor"},
                 f"{cid}: final authority refusal has a receipt or lacks a reason")
        elif row["state"] in {"expired_undelivered", "expired_by_halt"}:
            need(receipt is None and outcome.get("lookup") is True and outcome.get("receipt", False) is None,
                 f"{cid}: expiration lacks a verified absence of receipt")
            if row["state"] == "expired_undelivered":
                need(row["updated"] >= row["dispatch_expiry"], f"{cid}: expired before its dispatch deadline")
        elif row["state"] == "conflict":
            need(False, f"{cid}: unexpected digest conflict during ordinary delivery")
        else:
            need(False, f"{cid}: outbox has no final disposition ({row['state']})")

    # Request markers (9.8's outstanding-request evidence) acknowledge nothing.
    acks = [ack for ack in acks if ack.get("event") not in MARKERS]
    prepares = [ack for ack in acks if ack.get("event") == "prepared"]
    approved = [ack for ack in acks if ack.get("event", "approved") == "approved"]
    need(len(prepares) + len(approved) == len(acks), "unknown acknowledgement event")
    unique(prepares, "approval_id", "acknowledged prepare")
    unique(approved, "command_id", "acknowledged command")
    unique(approved, "approval_id", "acknowledged approval consumption")
    prepared_ids = {ack["approval_id"] for ack in prepares}
    for ack in prepares:
        approval = approvals.get(ack["approval_id"], {})
        need(approval.get("session") == session and approval.get("digest") == ack["digest"]
             and approval.get("intent") == ack["intent"],
             f"{ack['approval_id']}: acknowledged prepare is missing or changed")
    for ack in approved:
        cid = ack["command_id"]
        if ack.get("event") == "approved":
            need(ack["approval_id"] in prepared_ids, f"{cid}: approval consumption has no prepare acknowledgement")
        approval = approvals.get(ack["approval_id"], {})
        row = outbox.get(cid, {})
        need(ack["approval_state"] == "consumed" and approval.get("state") == "consumed"
             and approval.get("command_id") == cid and row.get("approval_id") == ack["approval_id"],
             f"{cid}: acknowledged approval/command is missing from app.db")
        if ack["receipt"] is not None:
            received = ack["receipt"]
            committed = commands.get(cid, {})
            identity = (received["command_id"] == cid and received["digest"] == committed.get("digest")
                        and received["event_id"] == committed.get("received_event"))
            need(identity,
                 f"{cid}: acknowledged receipt is missing or changed")
            if identity:
                need(receipt_status_matches(received, committed, events, command_events.get(cid, [])),
                     f"{cid}: acknowledged receipt status {received['status']} lacks a matching committed event")

    by_seq = sorted(app["published"], key=lambda row: row["publish_seq"])
    unique(by_seq, "publish_seq", "publish sequence")
    need(all(row["session"] == session for row in by_seq), "published row has wrong session")
    expected = [(event["id"], event["kind"], event["payload"])
                for event in sorted(events.values(), key=lambda event: event["id"])]
    need([(p["event_id"], p["kind"], p["payload"]) for p in by_seq] == expected,
         "published events differ from journal in content, count or order")
    last = max(events, default=None)
    heads = app["publication_heads"]
    need(([row["event_id"] for row in heads] or [0]) == [last or 0], "publication head disagrees with journal")
    term, seal, head = journal["terminal"], journal["seal"], journal["head"]
    sessions, intents = app["sessions"], app["session_intents"]
    need(len(sessions) == 1 and sessions[0]["session"] == session, "missing or duplicated app.db session")
    need(len(term) == len(seal) == 1 and head["sealed"], "expected exactly one terminal and seal after recovery")
    if len(term) == len(seal) == 1:
        terminal = {key: value for key, value in term[0].items() if key != "key"}
        status = terminal["status"]
        need(terminal == head["terminal"] and terminal["last_event_id"] == head["last_event_id"] == last
             and terminal["generation"] == head["generation"], "journal terminal differs from journal head")
        need(seal[0]["terminal_status"] == status and seal[0]["t"] == terminal["t"], "terminal and seal disagree")
        need(len(sessions) == 1 and sessions[0]["terminal"] == terminal and sessions[0]["status"] == f"ended:{status}",
             "app.db session terminal differs from sealed journal")
        need(bool(intents) and all(i["state"] == "ended" and i["outcome"][
            "terminal" if terminal["written_by"] == "service-takeover" else "repaired_from_journal"] == terminal
            for i in intents), "ended intent differs from sealed journal")
        need([row["last_event_id"] for row in app["session_terminal_heads"]] == [last], "incorrect copied terminal head")
        unresolved = [
            {k: row[k] for k in ("command_id", "kind", "status", "order_id", "approval_id", "actor", "received_event")}
            for row in commands.values() if row["status"] in {"received", "dispatched"}
        ] + [{k: row[k] for k in ("order_id", "status", "command_id")}
             for row in orders.values() if row["status"] in {"working", "pending_cancel"}]
        canonical = lambda rows: sorted(json.dumps(row, sort_keys=True) for row in rows)
        need(canonical(terminal["unresolved_receipts"]) == canonical(unresolved), "unresolved work missing from terminal")
    return {"session": session, "acks": len(approved), "prepare_acks": len(prepares),
            "receipts": len(commands), "orders": len(orders),
            "fills": sum(fills.values()), "journal_events": len(events), "published": len(by_seq)}


def read_json(path):
    return json.loads(path.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dump", type=Path, action="append", required=True)
    parser.add_argument("--ledger", type=Path, action="append", default=[])
    parser.add_argument("--integrity", type=Path, help="all-database integrity report from probe9.py")
    parser.add_argument("--require-ack", action="store_true")
    parser.add_argument("--require-prepare", action="store_true")
    parser.add_argument("--allow-partial-tail", action="store_true", help="allow an interrupted final SSH frame")
    args = parser.parse_args()
    errors, results, interrupted_frames = [], [], []
    try:
        dumps = [read_json(path) for path in args.dump]
        sessions = {data["session"] for data in dumps}
        if len(sessions) != len(dumps):
            errors.append("multiple recovery dumps for the same session")
        acks = {session: [] for session in sessions}
        for path in args.ledger:
            last_sequence = 0
            for ack in ledger(path, args.allow_partial_tail, interrupted_frames):
                if ack.get("event") in MARKERS:
                    # Request-start markers (9.8 --mark-sends) carry no sequence and acknowledge nothing.
                    if ack.get("session") not in acks:
                        errors.append(f"{path}: request marker has no recovered session")
                    continue
                if type(ack["sequence"]) is not int or ack["sequence"] <= last_sequence:
                    errors.append(f"{path}: invalid acknowledgement sequence")
                last_sequence = ack["sequence"]
                if ack["session"] not in acks:
                    errors.append(f"{path}: acknowledgement has no recovered session")
                else:
                    acks[ack["session"]].append(ack)
        for data in dumps:
            results.append(verify(data, acks[data["session"]], errors))
        if args.require_ack and any(not result["acks"] for result in results):
            errors.append("missing host acknowledgement evidence")
        if args.require_prepare and any(not result["prepare_acks"] for result in results):
            errors.append("missing host prepare acknowledgement evidence")
        if args.integrity:
            dbs = read_json(args.integrity)
            expected = {"app.db", *(f"{session}.journal.db" for session in sessions)}
            if not expected <= dbs.keys():
                errors.append("missing database from full integrity report")
            errors.extend(f"{name}: integrity_check failed: {result}" for name, result in dbs.items() if result != ["ok"])
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        errors.append(f"invalid evidence: {exc}")
    verdict = {"verdict": "FAIL" if errors else "PASS", "sessions": results, "violations": errors,
               "interrupted_frames": interrupted_frames}
    print(json.dumps(verdict, indent=2))
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
