# Check 9 durability harness

Run from the repository root with the spike's Python 3.13 runtime dependencies installed.

```sh
PYTHONPATH=spikes/00b/src python3.13 -m unittest discover -s spikes/00b/check9/tests -v
```

The tests use isolated XDG paths, a fake unit manager, real SQLite databases and worker subprocesses. If Unix socket
binds are restricted, the subprocess suite uses pipes. It then skips the listener integration test and exercises
the admission/lookup ordering through a separate handler test.

In the VM, prepare an order with `clipper session order ID --fill-after 0.2`, then `clipper session approve ID
APPROVAL` from the controller's login. The `order` command prepares the approval and prints its ID.
`clipper session outbox ID`, `clipper session published ID [--after SEQ]`, `clipper session state ID` and
`clipper sessions` expose the durable chain. `--after` uses the last `publish_seq` from the preceding page.
Session repair and publication run automatically. The publication head and terminal head can lag one another.

Runtime configuration in `$XDG_CONFIG_HOME/clipper/spike.json` includes `dispatch_ttl_seconds` (default 30),
`storage_budget_seconds` (default 30 from the first write failure on the monotonic clock),
`strategy_orders_per_second` (default 0), `strategy_fill_after` (default 0.2), and the existing
`cancel_latency_seconds` (default 0.5). Each strategy order is one unit at price 1. A submit without `fill_after`
keeps working until cancelled. This venue has one synthetic instrument, with lot and tick sizes of 0.00000001 and a
gross open notional cap of 10¹². Each price is an explicit limit and each fill is complete. The first venue event
by scheduled time wins a fill/cancel race, with a cancel acknowledgement winning an exact tie. The cash ledger
observes changes from zero. This spike uses no feed-derived collar or partial fills.

Arm one gateway or worker boundary at a time by atomically placing `{"name":"BOUNDARY","skip":0}` in
`$XDG_CONFIG_HOME/clipper/killpoints.json`. The fired file includes the boundary, PID and wall-clock time.
See [faults.py](../src/clipper_spike/faults.py) for every boundary. Use fresh sessions or IDs between runs and
disable strategy-generated orders when targeting a particular human approval. Worker deaths end the session through
takeover. A receipt left open at that point is evidence in the terminal's unresolved list.

Admission refusals commit a `refused` command and its reason in the receipt payload. They finish the outbox row.
If a write is unavailable, `refusal_pending` identifies the uncommitted result. After sealing, new IDs get
`admission_closed`, and changed digests still get `conflict` with `journaled: false` for an existing ID.

Use `clipper --as-mcp CLIENT session halt ID --reason REASON` with `paper:halt`, or `clipper session halt ID`
from the controller's login. The MCP stdio adapter also exposes `halt_session`. The gateway persists the latch
and checks each pre-halt pending ID for a receipt. On authoritative absence the row becomes `expired_by_halt`.
The worker journals withdrawals in the same transaction as halt. Working orders and new controller cancels
remain live. `clipper session reenable ID` requires the controller and completed reconciliation of the pre-halt
rows. A reply with `applied: false` indicates a durable gate transition still awaiting delivery or confirmation.

| Check | VM evidence |
|---|---|
| 9.1 | Run every boundary. Save the approval ID, command ID, fired marker, outbox attempts, commands, event and projection rows, and terminal if the worker died. Compare the acknowledged and committed prefixes and check for duplicates. |
| 9.2 | Kill the gateway at `gw_after_receipt_reply`. Keep the worker running and let the TTL elapse before starting the gateway again. Expect `receipted` without another delivery attempt. Repeat with the worker also gone to exercise journal lookup after takeover. A separate expired ID with no receipt should become `expired_undelivered`. |
| 9.3 | Replay the saved outbox payload on the private worker socket with the same ID and a different digest. Save the `conflict` reply, the `command_conflict` event and the unchanged original receipt. |
| 9.4 | Generate strategy fills with the gateway down. Compare the native published feed before and after restart to the ordered journal events, including the last events from an ended session. Each `(session, event_id)` should appear once. |
| 9.5 | Run both `wk_after_terminal_commit` and `gw_after_takeover_terminal`. Save both databases before and after two gateway restarts. Check one journal terminal and seal, a matching copied head, and stable app.db status and timestamps on the second repair. |
| 9.6 | On a sealed test journal with a filled order, attempt INSERT, UPDATE and DELETE on all ten `LEDGER_TABLES`, including `seal`. Record each `journal sealed` error. |
| 9.7 | Use a small dedicated data filesystem. Verify the 8 MiB `<session>.reserve` has allocated blocks, fill the filesystem while the worker is committing, and inspect the seal and reserve. Test recovery after freeing space if finalization is pending. Repeat with the state directory on the same disk to exercise app.db write failure. |
| 9.8 | Keep a client acknowledgement ledger outside the guest. During repeated hard power cuts with approvals and fills active, compare every returned approval and receipt to the rebooted databases, verify takeover and replay, and run `integrity_check` on both databases. Record the writer connections' WAL/FULL settings. |
| 9.9 | Use the MCP halt tool and a controller halt on the synthetic path. Save the halt principal, one withdrawal, an expired outbox ID, a live order's later fill, and a controller cancel. Record that a withdrawn ID stays withdrawn after re-enable. Run the engine probe separately. |

## Review carry-forward

- **9.2** An outbox row stays `pending` while a fence prevents authoritative lookup and takeover cannot run.
- **8.2** A transfer can commit in the worker and then fail in app.db, leaving the gateway on the previous controller until reconciliation.
- **8.5** A storage stall can overrun the logout seal's one-second commit margin. M4 accepted this limitation.
- **9.9** `expired_by_halt` for an ID the worker never saw exists only in app.db. A same-UID caller on the private
  worker socket could replay the ID after re-enable and before its original TTL. The gateway never retries it.
