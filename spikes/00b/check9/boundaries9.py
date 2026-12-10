"""Identify the target of a fired 9.1 killpoint and check its exact durable prefix."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import traceback

from invariants import ledger


# Append-only journal tables: every row committed at the crash must survive recovery unchanged and in order.
APPEND_ONLY = ("meta", "generations", "events", "positions", "cash", "attribution", "terminal", "seal")
# Receipts and orders keep their identity columns; only an open one may later resolve.
MUTABLE = {"commands": ("status", "resolving_event", "order_id"), "orders": ("status",)}
OPEN = {"commands": lambda row: row["resolving_event"] is None,
        "orders": lambda row: row["status"] in {"working", "pending_cancel"}}
KEYS = {"commands": "command_id", "orders": "order_id"}


def preserve_journal(crash, recovered, evidence):
    """The whole committed journal prefix survives recovery, not only the target command's rows."""
    for table in APPEND_ONLY:
        before, after = crash[table], recovered[table]
        assert after[:len(before)] == before, f"committed {table} rows lost or changed during recovery"
    for table, mutable in MUTABLE.items():
        after = {row[KEYS[table]]: row for row in recovered[table]}
        for row in crash[table]:
            later = after.get(row[KEYS[table]])
            assert later is not None, f"committed {table} row {row[KEYS[table]]} lost during recovery"
            fixed = [k for k in row if k not in mutable or not OPEN[table](row)]
            if table == "commands" and row["order_id"] is not None:
                fixed.append("order_id")
            changed = [k for k in fixed if later[k] != row[k]]
            assert not changed, (table, row, later, changed)
    evidence["journal_prefix_preserved"] = {t: len(crash[t]) for t in APPEND_ONLY + tuple(MUTABLE)}


def check_boundary(boundary, directory, evidence):
    def read(name):
        return json.loads((directory / f"{name}.json").read_bytes())

    marker = read("fired")
    assert marker["name"] == boundary and marker["pid"] > 0, marker
    evidence["marker"] = marker
    recovered = read("recovered")

    if boundary in {"wk_after_terminal_commit", "gw_after_takeover_terminal"}:
        before, crash = read("before-terminal"), read("before-repair")
        assert not before["journal"]["terminal"] and not before["journal"]["seal"]
        assert not crash["app"]["sessions"][0]["terminal"] and not crash["app"]["session_terminal_heads"]
        term, = crash["journal"]["terminal"]
        seal, = crash["journal"]["seal"]
        expected = ("worker", "stopped", "user_stop") if boundary.startswith("wk_") else (
            "service-takeover", "interrupted", "worker_exited")
        assert (term["written_by"], term["status"], term["reason"]) == expected, term
        assert term["t"] == seal["t"] <= marker["time"], term
        assert recovered["journal"]["terminal"] == [term] and recovered["journal"]["seal"] == [seal]
        evidence.update(session=crash["session"], terminal=term)
        return

    crash = read("after-kill")
    if boundary in {"gw_in_publish_txn", "gw_after_publish_read"}:
        before = read("before-arm")
        assert before["journal"]["head"]["sealed"] and before["journal"]["events"] == crash["journal"]["events"]
        for key in ("published", "publication_heads"):
            assert before["app"][key] == crash["app"][key], f"{key} advanced across the killed publisher"
        session = before["session"]
        batch = read("publication-backlog")[session][:256]  # publication.BATCH_SIZE
        assert batch, "no identifiable publication batch"
        head = next((row["event_id"] for row in before["app"]["publication_heads"]), 0)
        candidates = [event for event in crash["journal"]["events"] if event["id"] > head][:256]
        assert [event["id"] for event in candidates] == batch
        assert all(event["t"] <= marker["time"] for event in candidates)
        published = recovered["app"]["published"]
        assert published[:len(before["app"]["published"])] == before["app"]["published"]
        assert [row["event_id"] for row in published if row["event_id"] > head][:len(batch)] == batch
        evidence.update(session=session, publication_batch=batch, previous_head=head)
        return

    before = read("expired-before-restart" if boundary == "gw_after_expiry_lookup" else "before-arm")
    old_ids = {row["command_id"] for row in before["app"]["outbox"]}
    if boundary == "gw_after_expiry_lookup":
        row, = [row for row in before["app"]["outbox"] if row["state"] == "pending"]
        cid = row["command_id"]
        assert row["dispatch_expiry"] <= marker["time"]
    else:
        row, = [row for row in crash["app"]["outbox"] if row["command_id"] not in old_ids]
        cid = row["command_id"]
    evidence.update(session=crash["session"], command_id=cid, approval_id=row["approval_id"])
    row, = [row for row in crash["app"]["outbox"] if row["command_id"] == cid]
    assert row["created"] <= marker["time"] and row["kind"] == (
        "cancel" if boundary == "wk_after_cancel_ack_commit" else "submit"), row
    approval = [a for a in crash["app"]["approvals"] if a["approval_id"] == row["approval_id"]]
    if row["kind"] == "submit":
        acks = list(ledger(directory / "target-load.jsonl", False, []))
        prepared, = [a for a in acks if a["event"] == "prepared"]
        assert prepared["approval_id"] == row["approval_id"] and prepared["digest"] == row["digest"], prepared
        assert len(approval) == 1 and approval[0]["state"] == "consumed" and approval[0]["command_id"] == cid, approval
        approved = [a for a in acks if a["event"] == "approved"]
        if boundary.startswith("gw_"):
            assert not approved, "the crashed gateway unexpectedly acknowledged the target approval"
        else:
            ack, = approved
            assert ack["command_id"] == cid
            if boundary in {"wk_before_receipt_commit", "wk_after_receipt_commit"}:
                assert ack["receipt"] is None, "the killed worker unexpectedly replied with a receipt"
            else:
                assert ack["receipt"]["status"] == "received", ack

    def prefix(snapshot):
        j = snapshot["journal"]
        commands = [c for c in j["commands"] if c["command_id"] == cid]
        assert len(commands) <= 1, commands
        events = [e for e in j["events"] if isinstance(e["payload"], dict) and e["payload"].get("command_id") == cid]
        model = {"receipt": commands[0] if commands else None, "events": events,
                 "orders": [o for o in j["orders"] if o["command_id"] == cid]}
        return model

    preserve_journal(crash["journal"], recovered["journal"], evidence)
    pre, post = prefix(crash), prefix(recovered)
    evidence["prefix_at_crash"] = pre
    assert all(event["t"] <= marker["time"] for event in pre["events"])
    assert post["events"][:len(pre["events"])] == pre["events"], "committed target events lost during recovery"
    assert before["journal"]["events"] == crash["journal"]["events"][:len(before["journal"]["events"])]
    if pre["receipt"]:
        assert pre["receipt"]["digest"] == row["digest"] and pre["receipt"]["t"] <= marker["time"]
        for key in ("digest", "received_event"):
            assert post["receipt"][key] == pre["receipt"][key]
    final, = [r for r in recovered["app"]["outbox"] if r["command_id"] == cid]
    evidence["recovered_outbox"] = {k: final[k] for k in ("state", "attempts", "receipt")}
    kinds = [e["kind"] for e in pre["events"]]
    status = pre["receipt"]["status"] if pre["receipt"] else None
    expected = {
        # Prefix ends before admission, after admission, after dispatch, or after outcome.
        "gw_after_outbox_commit": (None, [], None, "pending", 0),
        "gw_after_receipt_reply": ("received", ["command_received"], None, "pending", 1),
        "gw_after_expiry_lookup": ("filled", ["command_received", "command_dispatched", "order_accepted", "order_filled"],
                                   "filled", "pending", 1),
        "wk_before_receipt_commit": (None, [], None, "pending", 1),
        "wk_after_receipt_commit": ("received", ["command_received"], None, "pending", 1),
        "wk_after_dispatch_commit": ("accepted", ["command_received", "command_dispatched", "order_accepted"],
                                     "working", "receipted", 1),
        "wk_after_fill_commit": ("filled", ["command_received", "command_dispatched", "order_accepted", "order_filled"],
                                 "filled", "receipted", 1),
        "wk_after_cancel_ack_commit": ("cancelled", ["command_received", "cancel_requested"], None, "receipted", 1),
    }[boundary]
    order_status = [o["status"] for o in pre["orders"]]
    assert (status, kinds, order_status, row["state"], row["attempts"]) == (
        expected[0], expected[1], [expected[2]] if expected[2] else [], expected[3], expected[4]), evidence
    if status in {"accepted", "filled"}:
        outcome = pre["events"][-1]
        assert pre["receipt"]["resolving_event"] == outcome["id"]
        if status == "filled":
            for table in ("positions", "cash", "attribution"):
                assert sum(r["event_id"] == outcome["id"] for r in crash["journal"][table]) == 1, table

    if boundary in {"wk_before_receipt_commit", "wk_after_receipt_commit", "gw_after_expiry_lookup"}:
        reply = final["receipt"]
        assert final["attempts"] == 1 and reply["lookup"] is True, final
        if boundary == "wk_before_receipt_commit":
            # A dead paper worker cannot be relaunched into this session. The retry is a sealed-journal lookup.
            assert final["state"] == "expired_undelivered" and reply["receipt"] is None
            assert not post["receipt"] and not post["events"] and not post["orders"]
        else:
            assert final["state"] == "receipted" and reply["receipt"]["event_id"] == pre["receipt"]["received_event"]
            assert reply["receipt"]["status"] == status
    elif boundary == "gw_after_outbox_commit":
        assert final["state"] == "receipted" and final["attempts"] == 1 and post["receipt"]["status"] == "filled"
    elif boundary == "gw_after_receipt_reply":
        assert final["state"] == "receipted" and final["attempts"] == 2 and final["receipt"]["duplicate"] is True
        assert final["receipt"]["receipt"]["event_id"] == pre["receipt"]["received_event"]
        assert post["receipt"]["status"] == "withdrawn"  # the surviving worker subsequently stopped cleanly
    else:
        assert final == row and post == pre, "recovery changed the worker's committed outcome"
        if boundary == "wk_after_cancel_ack_commit":
            order_id = pre["receipt"]["order_id"]
            reply = read("cancel-reply")
            assert reply["http_status"] == 200 and reply["body"]["command_id"] == cid
            assert reply["body"]["worker"]["receipt"]["status"] == "received", reply
            assert [o["status"] for o in before["journal"]["orders"] if o["order_id"] == order_id] == ["working"]
            cancelled, = [o for o in crash["journal"]["orders"] if o["order_id"] == order_id]
            assert cancelled["status"] == "cancelled"
            event, = [e for e in crash["journal"]["events"] if e["id"] == pre["receipt"]["resolving_event"]]
            assert event["kind"] == "order_cancelled" and event["payload"]["order_id"] == order_id
            assert event["t"] <= marker["time"], event
            evidence["cancel_ack_event"] = event
    if boundary.startswith("wk_"):
        assert recovered["journal"]["head"]["terminal"]["written_by"] == "service-takeover"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boundary")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    evidence = {"boundary": args.boundary}
    try:
        check_boundary(args.boundary, args.directory, evidence)
    except (AssertionError, OSError, ValueError, KeyError, TypeError) as exc:
        location = traceback.extract_tb(exc.__traceback__)[-1]
        evidence.update(verdict="FAIL", error=str(exc) or location.line, line=location.lineno)
        print(json.dumps(evidence, indent=2))
        return 1
    print(json.dumps({**evidence, "verdict": "PASS"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
