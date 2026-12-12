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
| 9.8 | Keep a client acknowledgement ledger outside the guest. During repeated hard power cuts with approvals and fills active, compare every returned approval and receipt to the rebooted databases, verify takeover and replay, and run `integrity_check` on both databases. Record the writer connections' WAL/FULL settings. The load checks the protocol version once, then runs with `--mark-sends`: it writes a `sent` frame after each write request is fully written to the service socket, and `request_closed` for a request that is refused or fails. A cut counts as during commits only if the ledger's last complete frame is `sent`, and at least 80% of cuts must be. Runs before run 8 wrote `sending` before the CLI's version preflight (Codex review 4). |
| 9.9 | Use the MCP halt tool and a controller halt on the synthetic path. Save the halt principal, one withdrawal, an expired outbox ID, a live order's later fill, and a controller cancel. Record that a withdrawn ID stays withdrawn after re-enable. Run the engine probe separately. |

## Review carry-forward

- **9.2** An outbox row stays `pending` while a fence prevents authoritative lookup and takeover cannot run.
- **8.2** A transfer can commit in the worker and then fail in app.db, leaving the gateway on the previous controller until reconciliation.
- **8.5** A storage stall can overrun the logout seal's one-second commit margin. M4 accepted this limitation.
- **9.9** `expired_by_halt` for an ID the worker never saw exists only in app.db. A same-UID caller on the private
  worker socket could replay the ID after re-enable and before its original TTL. The gateway never retries it.
- **9.7** Whether a terminal state is ever reported before its commit is checked from outside, by sampling the native
  session list against journal reads. A claim made between `COMMIT` starting and the follow-up journal read cannot be
  told apart (`terminal.t` is assigned before `COMMIT`). The ordering is a code property of `write_terminal` and the
  service's read of the sealed journal. Run 3's timelines saw the seal before the first `ended` in both layouts.
- **9.7** Under shared-disk pressure, `GET /v1/sessions` returned `500 service_io_error` three times in run 3
  (a gap in the timeline). The write path's handled `503 storage_failure` is what 9.7 asserts.
- **9.7** `finalization_pending` was not reached: both layouts used the reserve to seal.
- **9.9** The halt-versus-dispatch race is exercised in the engine probe (`check9/halt`), not through the service's
  halt entry point. The service cases stage the receipt before halting, so they fix the order.
- **Logs** In run 2, `worker.log` held a run of NUL bytes before a record. That fits an unsynced append lost in one
  of 9.8's power cuts (9.9 runs after 9.8 on the same guest). The lifecycle probe keeps it under
  `worker.log:unparsed`. The logs are diagnostic, are not fsynced, and no check relies on them.
