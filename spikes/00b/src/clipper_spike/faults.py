"""Proof 0B durability kill points, armed with config/clipper/killpoints.json ({"name": NAME, "skip": N}).

Gateway boundaries:
    gw_after_outbox_commit, gw_after_receipt_reply, gw_after_publish_read,
    gw_after_takeover_terminal, gw_after_expiry_lookup, gw_in_publish_txn.
Worker boundaries:
    wk_before_receipt_commit, wk_after_receipt_commit, wk_after_dispatch_commit,
    wk_after_fill_commit, wk_after_cancel_ack_commit, wk_after_terminal_commit.

The (N+1)th matching hit records the name, PID and wall time in killpoints.fired.json before SIGKILL.
Without an arm file each call costs one stat. An arm can be shared by several workers.
"""

from __future__ import annotations

import fcntl
import json
import os
import signal
import time

from . import lease, paths


def killpoint(name: str) -> None:
    arm = paths.config_dir() / "killpoints.json"
    try:
        arm.stat()
    except OSError:
        return
    while True:
        try:
            stream = arm.open("r+")
        except FileNotFoundError:
            return
        with stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                current = arm.stat()
            except FileNotFoundError:
                return
            if not os.path.samestat(current, os.fstat(stream.fileno())):
                continue  # another worker consumed a skip and replaced the arm
            try:
                config = json.load(stream)
            except ValueError:
                return
            if not isinstance(config, dict) or config.get("name") != name:
                return
            skip = config.get("skip", 0)
            if not isinstance(skip, int) or skip < 0:
                return
            if skip:
                tmp = arm.with_name(f".{arm.name}.{os.getpid()}")
                with tmp.open("w") as output:
                    json.dump({"name": name, "skip": skip - 1}, output)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(tmp, arm)
                lease._fsync_dir(arm.parent)
                return
            os.replace(arm, arm.with_name("killpoints.fired.json"))
            record = {"name": name, "pid": os.getpid(), "time": time.time()}
            stream.seek(0)
            json.dump(record, stream)
            stream.truncate()
            stream.flush()
            os.fsync(stream.fileno())
            lease._fsync_dir(arm.parent)
            try:
                with (paths.state_dir() / "lifecycle.log").open("a") as log:
                    log.write(json.dumps({"event": "killpoint_fired", **record}) + "\n")
            except OSError:
                pass  # the fired marker is the evidence, even if the log disk is full
            os.kill(os.getpid(), signal.SIGKILL)
            return
