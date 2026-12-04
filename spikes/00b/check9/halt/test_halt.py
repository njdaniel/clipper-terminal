"""Run real-engine evidence cases in separate processes, one node per process."""

from __future__ import annotations
# ruff: noqa: E402

import asyncio
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
import errno
import json
from pathlib import Path
import random
import socket
import sys
import time
import traceback

# Isolated Python omits the checkout from sys.path. A deployed runtime imports
# the packaged module when this directory is run outside the source tree.
source = Path(__file__).resolve().parents[2] / "src"
if (source / "clipper_spike" / "engine_paper.py").is_file():
    sys.path.insert(0, str(source))

import nautilus_trader
from nautilus_trader.model import (
    ClientOrderId,
    OrderSide,
    Price,
    Quantity,
    TradingState,
)
from nautilus_trader.trading import Strategy

from clipper_spike.engine_paper import (
    INSTRUMENT,
    UPSTREAM_HALT_BLOCKER,
    EnginePaper,
    Limit,
    client_order_id,
)

SEED = 9900
JITTER_SEED = 9901
ITERATIONS = 240
CROSSED_LIMIT = Limit("BUY", 1, "100.00")
PASSIVE_LIMIT = Limit("BUY", 1, "90.00")
NATIVE_LATENCY_NS = 250_000_000
OBSERVATION_TIMEOUT_S = 2


class Events:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.changed = asyncio.Event()

    def record(self, kind: str, payload: dict) -> None:
        self.rows.append(
            {
                "seq": len(self.rows),
                "kind": kind,
                "monotonic": time.monotonic(),
                **payload,
            }
        )
        self.changed.set()

    async def wait(self, predicate: Callable[[dict], bool]) -> dict:
        async with asyncio.timeout(OBSERVATION_TIMEOUT_S):
            while True:
                row = next((row for row in reversed(self.rows) if predicate(row)), None)
                if row is not None:
                    return row
                self.changed.clear()
                await self.changed.wait()

    async def order(self, kind: str, command_id: str) -> dict:
        return await self.wait(
            lambda row: row["kind"] == kind and row.get("command_id") == command_id
        )

    def for_order(self, order_id: str) -> list[dict]:
        return [row for row in self.rows if row.get("order_id") == order_id]


def status(paper: EnginePaper, order_id: str) -> str | None:
    order = paper.cache.order(ClientOrderId(order_id))
    return order.status.name if order is not None else None


async def check_suspension(paper: EnginePaper, events: Events) -> dict:
    ids = ("strategy-first", "strategy-second")
    await paper.replay_quote()
    assert all(status(paper, oid) is None for oid in ids)
    await paper.replay_quote()
    for command_id in ids:
        await events.order("OrderAccepted", command_id)
    decisions = paper._strategy.decisions
    paper.halt("MCP suspension")
    assert paper.halted and not paper.can_admit
    assert paper._strategy.is_running()
    at_halt = {oid: status(paper, oid) for oid in ids}
    assert set(at_halt.values()) == {"ACCEPTED"}
    cross_ts = await paper.replay_quote(cross=True)
    fills = [await events.order("OrderFilled", command_id) for command_id in ids]
    halt_event = next(row for row in events.rows if row["kind"] == "halted")
    assert all(
        fill["seq"] > halt_event["seq"] and fill["event"]["ts_event"] >= cross_ts
        for fill in fills
    )
    assert all(
        not any(row["kind"] == "OrderCanceled" for row in events.for_order(oid))
        for oid in ids
    )
    assert paper._strategy.stop_calls == 0 and paper._strategy.decisions == decisions
    assert all(status(paper, oid) == "FILLED" for oid in ids)
    paper.reenable()
    await paper.replay_quote()
    assert paper.can_admit and paper._strategy.decisions == decisions + 1
    return {
        "status": "PASS",
        "working_at_halt": at_halt,
        "on_stop_calls_at_halt": 0,
        "strategy_callbacks_while_suspended": 0,
        "halt_event": halt_event,
        "crossing_quote_ts_ns": cross_ts,
        "fills_after_halt": fills,
    }


async def check_withdrawal(paper: EnginePaper, events: Events) -> dict:
    command_id = "delayed"
    order_id = paper.submit(command_id, CROSSED_LIMIT, delay_s=0.05)
    await paper.replay_quote(cross=True)
    assert status(paper, order_id) is None
    paper.halt("MCP while delayed")
    assert not paper.can_admit
    refused_id = paper.submit("stale-receipt", CROSSED_LIMIT)
    assert [row["kind"] for row in events.for_order(refused_id)] == ["refused"]
    await asyncio.sleep(0.06)
    await paper.replay_quote(cross=True)
    paper.reenable()
    await paper.replay_quote(cross=True)
    history = events.for_order(order_id)
    assert [row["kind"] for row in history] == ["queued", "withdrawn_by_halt"]
    assert history[1]["monotonic"] < history[0]["due"]
    assert status(paper, order_id) is None
    return {
        "status": "PASS",
        "events": history,
        "engine_cache_status": None,
        "new_exposure_admission": "refused",
    }


async def check_races(paper: EnginePaper, events: Events) -> dict:
    rng = random.Random(JITTER_SEED)
    loop = asyncio.get_running_loop()

    async def halt_at(when: float, order_id: str) -> str | None:
        await asyncio.sleep(max(0, when - loop.time()))
        paper.halt("MCP dispatch race")
        return status(paper, order_id)

    async def dispatch_at(when: float) -> None:
        await asyncio.sleep(max(0, when - loop.time()))
        await paper.replay_quote()

    trials = []
    for i in range(ITERATIONS):
        command_id = f"race-{i}"
        start = len(events.rows)
        order_id = paper.submit(command_id, CROSSED_LIMIT, delay_s=0.001)
        due = loop.time() + 0.008
        jitter = rng.uniform(-0.006, 0.006)
        _, at_halt = await asyncio.gather(
            dispatch_at(due), halt_at(due + jitter, order_id)
        )
        halt_event = next(row for row in events.rows[start:] if row["kind"] == "halted")
        if any(row["kind"] == "dispatched" for row in events.for_order(order_id)):
            await events.order("OrderAccepted", command_id)
            assert status(paper, order_id) == "ACCEPTED"
        await paper.replay_quote(cross=True)
        if status(paper, order_id) is not None:
            await events.order("OrderFilled", command_id)
        trials.append((command_id, order_id, halt_event["seq"], at_halt, jitter))
        paper.reenable()

    # Check after all iterations, including later quotes and re-enables, for late or duplicate events.
    ledger = []
    accepted_after_halt = 0
    for command_id, order_id, halt_seq, at_halt, jitter in trials:
        rows = events.for_order(order_id)
        kinds = [row["kind"] for row in rows]
        final = status(paper, order_id)
        if kinds == ["queued", "withdrawn_by_halt"] and final is None:
            assert at_halt is None and rows[0]["seq"] < halt_seq < rows[1]["seq"]
            outcome = "withdrawn_by_halt"
        elif (
            kinds
            == [
                "queued",
                "dispatched",
                "OrderInitialized",
                "OrderSubmitted",
                "OrderAccepted",
                "OrderFilled",
            ]
            and final == "FILLED"
        ):
            assert rows[1]["seq"] < halt_seq < rows[-1]["seq"]
            assert rows[1]["quote_ts_ns"] > rows[0]["watermark"]
            accepted_after_halt += int(rows[-2]["seq"] > halt_seq)
            outcome = "dispatched_then_filled"
        else:
            outcome = "inconsistent"
        ledger.append(
            {
                "command_id": command_id,
                "order_id": order_id,
                "halt_seq": halt_seq,
                "cache_at_halt": at_halt,
                "halt_jitter_ms": round(jitter * 1000, 4),
                "outcome": outcome,
                "events": [[row["seq"], row["kind"]] for row in rows],
                "cache_status": final,
            }
        )
    tally = Counter(row["outcome"] for row in ledger)
    passed = (
        tally["dispatched_then_filled"] > 0
        and tally["withdrawn_by_halt"] > 0
        and not tally["inconsistent"]
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "iterations": ITERATIONS,
        "jitter_seed": JITTER_SEED,
        "tally": {
            key: tally[key]
            for key in ("dispatched_then_filled", "withdrawn_by_halt", "inconsistent")
        },
        "dispatched_orders_accepted_after_halt": accepted_after_halt,
        "ledger": ledger,
    }


async def check_gate(paper: EnginePaper, events: Events) -> dict:
    order_id = paper._strategy.submit_limit("controller-target", PASSIVE_LIMIT)
    await paper.replay_quote()
    await events.order("OrderAccepted", "controller-target")
    paper._strategy.modify_order(ClientOrderId(order_id), price=Price.from_str("89.00"))
    await paper.replay_quote()
    updated = await events.wait(
        lambda row: row.get("order_id") == order_id and row["kind"] == "OrderUpdated"
    )
    paper.halt("MCP gate")
    start = len(events.rows)
    paper._strategy.submit_limit("blocked-submit", CROSSED_LIMIT)
    paper._strategy.modify_order(ClientOrderId(order_id), price=Price.from_str("88.00"))
    paper._strategy.cancel_order(ClientOrderId(order_id))
    refused = events.rows[start:]
    assert [(row["kind"], row["action"], row["reason"]) for row in refused] == [
        ("refused", "submit", "halted"),
        ("refused", "modify", "halted"),
        ("refused", "cancel", "halted"),
    ]
    await paper.replay_quote(cross=True)
    assert status(paper, "blocked-submit") is None
    assert paper.cache.order(ClientOrderId(order_id)).price == Price.from_str("89.00")
    assert status(paper, order_id) == "ACCEPTED"
    assert paper.cancel("controller-cancel", order_id)
    canceled = await events.order("OrderCanceled", "controller-cancel")
    assert paper.halted and status(paper, order_id) == "CANCELED"
    paper.reenable()
    restored = paper.submit("controller-reenabled", CROSSED_LIMIT)
    await paper.replay_quote(cross=True)
    await events.order("OrderFilled", "controller-reenabled")
    assert status(paper, restored) == "FILLED"
    return {
        "status": "PASS",
        "strategy_modify_before_halt": updated,
        "refusals": refused,
        "controller_cancel": canceled,
        "submit_after_reenable": "FILLED",
    }


async def check_upstream_binding(paper: EnginePaper, events: Events) -> dict:
    # Deliberately bypass the Clipper gate in this diagnostic only. This
    # distinguishes the engine's behavior from the gate's refusals.
    strategy = paper._strategy
    paper.halt("MCP upstream binding probe")
    order_id = client_order_id("binding-probe")
    order = strategy.order_factory.limit(
        instrument_id=INSTRUMENT,
        order_side=OrderSide.BUY,
        quantity=Quantity.from_int(1),
        price=Price.from_str("80.00"),
        client_order_id=ClientOrderId(order_id),
    )
    Strategy.submit_order(strategy, order)
    accepted = await events.wait(
        lambda row: row.get("order_id") == order_id and row["kind"] == "OrderAccepted"
    )
    Strategy.modify_order(
        strategy, ClientOrderId(order_id), price=Price.from_str("81.00")
    )
    updated = await events.wait(
        lambda row: row.get("order_id") == order_id and row["kind"] == "OrderUpdated"
    )
    Strategy.cancel_order(strategy, ClientOrderId(order_id))
    canceled = await events.wait(
        lambda row: row.get("order_id") == order_id and row["kind"] == "OrderCanceled"
    )
    paper.reenable()
    return {
        # D36: upstream HALTED is set only where the pinned engine's Python API can set it (not on rc9), so this
        # is recorded, not required; the native behaviour comes from the Rust probe (probe_native_halted.py)
        "status": "RECORDED",
        "d36": "upstream HALTED not settable from Python on the pin; the Clipper gate is the halt",
        "requested_state": TradingState.HALTED.name,
        "blocker": UPSTREAM_HALT_BLOCKER,
        "live_node_risk_members": [
            name
            for name in dir(paper._node)
            if "risk" in name or "trading_state" in name
        ],
        "while_clipper_latched_with_upstream_unchanged": {
            "submit": accepted,
            "modify": updated,
            "cancel": canceled,
        },
        "pinned_rust_source_when_halted": {
            "submit": "OrderDenied (TRADING_HALTED)",
            "modify": "OrderModifyDenied (TRADING_HALTED)",
            "cancel": "regular Strategy.cancel_order routes directly to execution, outside risk",
        },
    }


async def clipper_queue(events: Events) -> dict:
    paper = EnginePaper(events.record, seed=SEED)
    async with paper:
        checks = {}
        for name, test in (
            ("a_suspension_and_working_fills", check_suspension),
            ("b_delayed_submit", check_withdrawal),
            ("c_dispatch_race", check_races),
            ("d_strategy_gate_and_controller", check_gate),
            ("e_upstream_halted", check_upstream_binding),
        ):
            try:
                checks[name] = await test(paper, events)
            except (AssertionError, TimeoutError, RuntimeError) as exc:
                checks[name] = {
                    "status": "FAIL",
                    "error": str(exc),
                    "traceback": traceback.format_exc(),
                }
                if paper.halted:
                    paper.reenable()
        sentinel = paper._strategy.submit_limit("stop-control", PASSIVE_LIMIT)
        await paper.replay_quote()
        await events.order("OrderAccepted", "stop-control")
    stop = next((row for row in events.rows if row["kind"] == "on_stop"), None)
    stop_status = status(paper, sentinel)
    stop_pass = (
        stop is not None
        and stop["calls"] == 1
        and sentinel in stop["cancel_attempts"]
        and stop_status == "CANCELED"
    )
    checks["lifecycle_stop_positive_control"] = {
        "status": "PASS" if stop_pass else "FAIL",
        "on_stop": stop,
        "before_shutdown": "ACCEPTED",
        "after_shutdown": stop_status,
        "events": events.for_order(sentinel),
    }
    return {
        "status": "PASS"
        if all(check["status"] in ("PASS", "RECORDED") for check in checks.values())
        else "FAIL",
        "checks": checks,
        "fixture_provenance": paper.provenance(),
        "native_latency_ns": 0,
        "liquidity_consumption": True,
        "queue_position": True,
    }


async def native_queue(events: Events) -> dict:
    paper = EnginePaper(
        events.record,
        seed=SEED + 1,
        scripted=False,
        _native_latency_ns=NATIVE_LATENCY_NS,
    )
    async with paper:
        await paper.replay_quote()
        order_id = paper.submit("native-delay", CROSSED_LIMIT)
        release_ts = await paper.replay_quote()
        submitted = await events.order("OrderSubmitted", "native-delay")
        before = status(paper, order_id)
        had_venue_id = (
            paper.cache.order(ClientOrderId(order_id)).venue_order_id is not None
        )
        paper.halt("MCP while already in sandbox inbound queue")
        halt = events.rows[-1]
        accepted = await events.order("OrderAccepted", "native-delay")
        assert paper.halted and status(paper, order_id) == "ACCEPTED"
        cross_ts = await paper.replay_quote(cross=True)
        fill = await events.order("OrderFilled", "native-delay")
        assert status(paper, order_id) == "FILLED"
        assert before == "SUBMITTED" and not had_venue_id
        assert submitted["seq"] < halt["seq"] < accepted["seq"] < fill["seq"]
        assert fill["event"]["ts_event"] >= cross_ts
        history = events.for_order(order_id)
        assert not any(row["kind"] == "withdrawn_by_halt" for row in history)
    return {
        "status": "PASS",
        # D36: the engine's own latency queue cannot be withdrawn (this order was accepted while halted); the
        # withdrawable queue is Clipper's, in front of the engine, whose sandbox latency stays zero
        "native_queue_withdrawable": False,
        "native_latency_ns": NATIVE_LATENCY_NS,
        "cache_at_halt": before,
        "venue_id_at_halt": had_venue_id,
        "release_quote_ts_ns": release_ts,
        "crossing_quote_ts_ns": cross_ts,
        "halt_event": halt,
        "order_events": history,
        "fixture_provenance": paper.provenance(),
    }


def socketpair_can_send() -> bool:
    a, b = socket.socketpair()
    with a, b:
        try:
            a.send(b"x")
            return True
        except PermissionError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES):
                raise
            return False


async def wake_loop() -> None:
    while True:
        await asyncio.sleep(0.001)


async def main(mode: str) -> dict:
    # In a restricted test shell the hosted node's call_soon_threadsafe can
    # queue callbacks but its socketpair write cannot wake a sleeping selector.
    socket_wake = socketpair_can_send()
    wake = None if socket_wake else asyncio.create_task(wake_loop())
    try:
        result = await {"clipper_queue": clipper_queue, "native_queue": native_queue}[
            mode
        ](Events())
    finally:
        if wake is not None:
            wake.cancel()
            with suppress(asyncio.CancelledError):
                await wake
    return {
        **result,
        "asyncio_socketpair_wake": socket_wake,
        "fallback_wake_interval_ms": None if socket_wake else 1,
        "engine": nautilus_trader.__version__,
        "python": sys.version.split()[0],
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main(sys.argv[1]))))
