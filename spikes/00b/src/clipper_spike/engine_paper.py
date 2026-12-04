"""Synthetic proof 0B paper adapter for the restricted NautilusTrader rc9 wheel."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from itertools import count

from nautilus_trader.adapters.sandbox import (
    SandboxExecutionClientConfig,
    SandboxExecutionClientFactory,
)
from nautilus_trader.common import Environment, LoggerConfig, LogLevel
from nautilus_trader.config import (
    DataClientConfig,
    LiveRiskEngineConfig,
    StrategyConfig,
)
from nautilus_trader.execution import FillModel, MakerTakerFeeModel, StaticLatencyModel
from nautilus_trader.live import LiveNode
from nautilus_trader.live.clients import DataClientFactory, MarketDataClient
from nautilus_trader.model import (
    AccountId,
    AccountType,
    BookType,
    ClientOrderId,
    Currency,
    Equity,
    InstrumentId,
    Money,
    OmsType,
    OrderSide,
    OrderType,
    Price,
    Quantity,
    QuoteTick,
    Symbol,
    TimeInForce,
    TraderId,
    Venue,
)
from nautilus_trader.trading import Strategy

VENUE = Venue("SIM")
SYMBOL = Symbol("HALT")
INSTRUMENT = InstrumentId(SYMBOL, VENUE)
USD = Currency.from_str("USD")
TICK = Decimal("0.01")
UPSTREAM_HALT_BLOCKER = (
    "rc9 Python LiveNode exposes no risk-engine trading-state setter"
)


@dataclass(frozen=True)
class Limit:
    side: str
    quantity: int
    price: str

    def __post_init__(self) -> None:
        price = Decimal(self.price)
        if (
            self.side not in ("BUY", "SELL")
            or type(self.quantity) is not int
            or self.quantity <= 0
        ):
            raise ValueError("expected BUY or SELL and a positive whole-share quantity")
        if not price.is_finite() or price <= 0 or price % TICK:
            raise ValueError("expected a positive price on the 0.01 tick")


@dataclass(frozen=True)
class _Pending:
    command_id: str
    order_id: str
    origin: str
    action: str
    order: Limit
    due: float
    watermark: int


def client_order_id(command_id: str) -> str:
    return "C-" + hashlib.sha256(command_id.encode()).hexdigest()


class _ReplayClient(MarketDataClient):
    async def _connect(self) -> None:
        self._handle_instrument(
            Equity(
                instrument_id=INSTRUMENT,
                raw_symbol=SYMBOL,
                currency=USD,
                price_precision=2,
                price_increment=Price.from_str("0.01"),
                lot_size=Quantity.from_int(1),
                ts_event=0,
                ts_init=0,
            )
        )

    async def _disconnect(self) -> None:
        pass

    async def _subscribe_quotes(self, command) -> None:
        pass

    async def _unsubscribe_quotes(self, command) -> None:
        pass

    def emit(self, bid: str, ask: str, bid_size: int, ask_size: int) -> int:
        ts = self.clock.timestamp_ns()
        self._handle_data(
            QuoteTick(
                INSTRUMENT,
                Price.from_str(bid),
                Price.from_str(ask),
                Quantity.from_int(bid_size),
                Quantity.from_int(ask_size),
                ts,
                ts,
            )
        )
        return ts


class _PaperStrategy(Strategy):
    def __new__(cls, paper: EnginePaper, scripted: bool):
        return super().__new__(cls, StrategyConfig())

    def __init__(self, paper: EnginePaper, scripted: bool) -> None:
        super().__init__(StrategyConfig())
        self.paper = paper
        self.scripted = scripted
        self.decisions = 0
        self.stop_calls = 0
        self._changes = count(1)

    def on_start(self) -> None:
        self.subscribe_quotes(INSTRUMENT)
        self.paper._started.set()

    def on_quote(self, quote: QuoteTick) -> None:
        self.paper._on_quote(quote)
        if self.paper.halted:
            return
        self.decisions += 1
        if self.scripted and self.decisions == 1:
            for command_id in ("strategy-first", "strategy-second"):
                self.submit_limit(command_id, Limit("BUY", 1, "100.00"))

    def submit_limit(self, command_id: str, order: Limit) -> str:
        self.submit_order(self.paper._make_limit(command_id, order))
        return command_id

    def submit_order(
        self, order, position_id=None, client_id=None, params=None
    ) -> None:
        order_id = str(order.client_order_id)
        if self.paper._blocked(order_id, order_id, "strategy", "submit"):
            return
        if (
            order.instrument_id != INSTRUMENT
            or order.order_type != OrderType.LIMIT
            or order.time_in_force != TimeInForce.GTC
            or position_id is not None
            or client_id is not None
            or params
        ):
            raise ValueError(
                "the synthetic strategy submits single GTC limits on HALT.SIM"
            )
        limit = Limit(order.side.name, int(str(order.quantity)), str(order.price))
        self.paper._queue(order_id, order_id, limit, "strategy", "submit")

    def modify_order(
        self,
        client_order_id,
        quantity=None,
        price=None,
        trigger_price=None,
        client_id=None,
        params=None,
    ) -> None:
        order_id = str(client_order_id)
        command_id = f"strategy-modify-{next(self._changes)}"
        if self.paper._blocked(command_id, order_id, "strategy", "modify"):
            return
        if trigger_price is not None or client_id is not None or params:
            raise ValueError("the synthetic strategy modifies limit price and quantity")
        order = self.paper._working_order(command_id, order_id, "strategy", "modify")
        if order is not None:
            limit = Limit(
                order.side.name,
                int(str(quantity if quantity is not None else order.quantity)),
                str(price if price is not None else order.price),
            )
            self.paper._queue(command_id, order_id, limit, "strategy", "modify")

    def cancel_order(self, client_order_id, client_id=None, params=None) -> None:
        order_id = str(client_order_id)
        command_id = f"strategy-cancel-{next(self._changes)}"
        if self.paper._blocked(command_id, order_id, "strategy", "cancel"):
            return
        if client_id is not None or params:
            raise ValueError("the synthetic strategy cancels by ClientOrderId")
        self.paper._cancel(command_id, order_id, "strategy")

    def on_stop(self) -> None:
        self.stop_calls += 1
        order_ids = [
            str(order.client_order_id)
            for order in self.cache.orders_open(
                instrument_id=INSTRUMENT, strategy_id=self.strategy_id
            )
            if self.paper._submits.get(str(order.client_order_id), (None, None))[1]
            == "strategy"
        ]
        self.paper._emit("on_stop", calls=self.stop_calls, cancel_attempts=order_ids)
        # This deliberate lifecycle behavior would violate MCP halt if halt stopped the strategy.
        for order_id in order_ids:
            Strategy.cancel_order(self, ClientOrderId(order_id))

    def on_order_event(self, event) -> None:
        self.paper._on_order_event(event)


class EnginePaper:
    """One sandbox node, hosted on the worker's asyncio loop with one caller thread.

    Call submit/cancel only after committing the receipt, once per newly admitted ID.
    Admission, halt and quote-triggered dispatch are synchronous on the owner loop.
    The journal hook runs inline on that loop and must not reenter the adapter.
    Controller authorization and receipt idempotency belong to the worker.
    """

    def __init__(
        self,
        on_event: Callable[[str, dict], None],
        *,
        seed: int,
        scripted: bool = True,
        _native_latency_ns: int = 0,
    ) -> None:
        self._loop = asyncio.get_running_loop()
        self._on_event = on_event
        self._halt_reason: str | None = None
        self._running = False
        self._started = asyncio.Event()
        self._watermark = 0
        self._pending: dict[str, _Pending] = {}
        self._withdrawn: set[str] = set()
        self._submits: dict[str, tuple[str, str]] = {}
        self._changes: dict[tuple[str, str], tuple[str, str]] = {}
        self._reported: set[str] = set()
        self._seed = seed
        self._random = random.Random(seed)
        self._tape: list[tuple[str, str, int, int]] = []
        self._quote_seen: asyncio.Future | None = None

        class ReplayFactory(DataClientFactory):
            @staticmethod
            def create(*, name, config, cache, clock):
                self._replay = _ReplayClient(
                    name=name, config=config, cache=cache, clock=clock, venue=VENUE
                )
                return self._replay

        latency = (
            StaticLatencyModel(base_latency_nanos=_native_latency_ns)
            if _native_latency_ns
            else None
        )
        sandbox = SandboxExecutionClientConfig(
            venue=VENUE,
            account_id=AccountId.from_str("SIM-001"),
            starting_balances=[Money(100_000, USD)],
            base_currency=USD,
            account_type=AccountType.CASH,
            oms_type=OmsType.NETTING,
            default_leverage=Decimal(1),
            book_type=BookType.L1_MBP,
            fill_model=FillModel(),
            fee_model=MakerTakerFeeModel(maker_rate=Decimal(0), taker_rate=Decimal(0)),
            latency_model=latency,
            liquidity_consumption=True,
            queue_position=True,
            bar_execution=False,
            trade_execution=False,
        )
        self._node = (
            LiveNode.builder(
                "CLIPPER-HALT", TraderId.from_str("CLIPPER-001"), Environment.SANDBOX
            )
            .with_reconciliation(False)
            .with_risk_engine_config(LiveRiskEngineConfig(bypass=False))
            .with_logging(LoggerConfig(stdout_level=LogLevel.OFF))
            .with_delay_post_stop_secs(0)
            .add_data_client("REPLAY", ReplayFactory(), DataClientConfig())
            .add_simulated_exec_client("SIM", SandboxExecutionClientFactory(), sandbox)
            .build()
        )
        self.cache = self._node.cache
        self._handle = self._node.handle()
        self._strategy = _PaperStrategy(self, scripted)
        self._node.add_strategy(self._strategy)

    async def __aenter__(self) -> EnginePaper:
        self._run_task = asyncio.create_task(self._node.run_async())
        ready = asyncio.create_task(self._started.wait())
        try:
            await asyncio.wait_for(
                asyncio.wait(
                    (self._run_task, ready), return_when=asyncio.FIRST_COMPLETED
                ),
                10,
            )
            if self._run_task.done():
                await self._run_task
                raise RuntimeError("sandbox stopped before strategy startup")
        except BaseException:
            await self.__aexit__()
            raise
        finally:
            ready.cancel()
        self._running = True
        return self

    async def __aexit__(self, *_exc) -> None:
        self._running = False
        self._handle.stop()
        await asyncio.wait_for(self._run_task, 10)
        # rc9 stops strategy callbacks during shutdown. Read final order events from the cache.
        final_events = [
            event for order in self.cache.orders() for event in order.events()
        ]
        for event in sorted(final_events, key=lambda event: event.ts_init):
            self._on_order_event(event)

    def _require_owner(self) -> None:
        if asyncio.get_running_loop() is not self._loop or not self._running:
            raise RuntimeError("paper commands require the running node's owner loop")

    @property
    def halted(self) -> bool:
        return self._halt_reason is not None

    @property
    def can_admit(self) -> bool:
        """Read on the owner loop before committing a new exposure receipt."""
        return self._running and not self.halted

    def submit(self, command_id: str, order: Limit, *, delay_s: float = 0) -> str:
        """Queue a receipted order and return its stable ClientOrderId."""
        self._require_owner()
        return self._queue(
            command_id,
            client_order_id(command_id),
            order,
            "controller",
            "submit",
            delay_s,
        )

    def cancel(self, command_id: str, order_id: str) -> bool:
        """Send a receipted controller cancel, including during halt."""
        self._require_owner()
        return self._cancel(command_id, order_id, "controller")

    def halt(self, reason: str) -> None:
        self._require_owner()
        if self.halted:
            return
        self._halt_reason = reason
        withdrawn = tuple(self._pending.values())
        self._withdrawn.update(self._pending)
        self._pending.clear()
        self._emit(
            "halted",
            reason=reason,
            upstream_state="unavailable",
            blocker=UPSTREAM_HALT_BLOCKER,
        )
        for intent in withdrawn:
            self._intent_event("withdrawn_by_halt", intent, reason=reason)

    def reenable(self) -> None:
        """Clear the latch after controller authorization by the caller."""
        self._require_owner()
        if self.halted:
            self._halt_reason = None
            self._emit("reenabled", upstream_state="unavailable")

    def _emit(self, kind: str, **payload) -> None:
        self._on_event(kind, payload)

    def _intent_event(self, kind: str, intent: _Pending, **payload) -> None:
        self._emit(
            kind,
            command_id=intent.command_id,
            order_id=intent.order_id,
            origin=intent.origin,
            action=intent.action,
            **payload,
        )

    def _blocked(
        self, command_id: str, order_id: str, origin: str, action: str
    ) -> bool:
        if self.halted and (origin == "strategy" or action != "cancel"):
            self._emit(
                "refused",
                command_id=command_id,
                order_id=order_id,
                origin=origin,
                action=action,
                reason="halted",
                halt_reason=self._halt_reason,
            )
            return True
        return False

    def _queue(
        self,
        command_id: str,
        order_id: str,
        order: Limit,
        origin: str,
        action: str,
        delay_s: float = 0,
    ) -> str:
        if not math.isfinite(delay_s) or delay_s < 0:
            raise ValueError("delay_s must be finite and nonnegative")
        if command_id in self._withdrawn:
            raise ValueError(f"withdrawn by halt: {command_id}")
        if self._blocked(command_id, order_id, origin, action):
            return order_id
        if command_id in self._pending or (
            action == "submit" and order_id in self._submits
        ):
            raise ValueError(f"already queued or dispatched: {command_id}")
        intent = _Pending(
            command_id,
            order_id,
            origin,
            action,
            order,
            self._loop.time() + delay_s,
            self._watermark,
        )
        self._pending[command_id] = intent
        self._intent_event(
            "queued",
            intent,
            delay_s=delay_s,
            due=intent.due,
            watermark=intent.watermark,
        )
        return order_id

    def _working_order(self, command_id: str, order_id: str, origin: str, action: str):
        order = self.cache.order(ClientOrderId(order_id))
        if (
            order is None
            or not order.is_open
            or any(key[0] == order_id for key in self._changes)
        ):
            self._emit(
                "refused",
                command_id=command_id,
                order_id=order_id,
                origin=origin,
                action=action,
                reason="order_not_working_or_change_pending",
            )
            return None
        return order

    def _cancel(self, command_id: str, order_id: str, origin: str) -> bool:
        if command_id in self._withdrawn:
            self._emit("refused", command_id=command_id, order_id=order_id, origin=origin, action="cancel",
                       reason="withdrawn_by_halt")
            return False
        if self._blocked(command_id, order_id, origin, "cancel"):
            return False
        if self._working_order(command_id, order_id, origin, "cancel") is None:
            return False
        self._changes[order_id, "cancel"] = command_id, origin
        self._emit(
            "dispatched",
            command_id=command_id,
            order_id=order_id,
            origin=origin,
            action="cancel",
        )
        Strategy.cancel_order(self._strategy, ClientOrderId(order_id))
        return True

    def _on_quote(self, quote: QuoteTick) -> None:
        if quote.ts_init > self._watermark:
            self._watermark = quote.ts_init
            now = self._loop.time()
            # The latency timer only makes an intent due. A fresh quote releases it.
            # No await between taking an intent out of this queue and handing it to the engine.
            for intent in tuple(self._pending.values()):
                if intent.due <= now and intent.watermark < quote.ts_init:
                    del self._pending[intent.command_id]
                    self._dispatch(intent, quote)
        if self._quote_seen is not None and not self._quote_seen.done():
            self._quote_seen.set_result(quote.ts_init)

    def _dispatch(self, intent: _Pending, quote: QuoteTick) -> None:
        buy = intent.order.side == "BUY"
        opposite = quote.ask_price if buy else quote.bid_price
        displayed = quote.ask_size if buy else quote.bid_size
        price = Price.from_str(f"{Decimal(intent.order.price):.2f}")
        aggressive = price >= opposite if buy else price <= opposite
        if aggressive and intent.order.quantity > 3 * int(str(displayed)):
            self._intent_event("refused", intent, reason="aggressive_size_cap")
            return
        order_id = ClientOrderId(intent.order_id)
        attribution = intent.command_id, intent.origin
        if intent.action == "modify":
            if (
                self._working_order(
                    intent.command_id, intent.order_id, intent.origin, "modify"
                )
                is None
            ):
                return
            self._changes[intent.order_id, "modify"] = attribution
        else:
            self._submits[intent.order_id] = attribution
        self._intent_event(
            "dispatched", intent, quote_ts_ns=quote.ts_init, watermark=intent.watermark
        )
        if intent.action == "modify":
            Strategy.modify_order(
                self._strategy,
                order_id,
                quantity=Quantity.from_int(intent.order.quantity),
                price=price,
            )
        else:
            Strategy.submit_order(
                self._strategy, self._make_limit(intent.order_id, intent.order)
            )

    def _make_limit(self, order_id: str, order: Limit):
        return self._strategy.order_factory.limit(
            instrument_id=INSTRUMENT,
            order_side=OrderSide.BUY if order.side == "BUY" else OrderSide.SELL,
            quantity=Quantity.from_int(order.quantity),
            price=Price.from_str(f"{Decimal(order.price):.2f}"),
            time_in_force=TimeInForce.GTC,
            client_order_id=ClientOrderId(order_id),
        )

    def _on_order_event(self, event) -> None:
        payload = event.to_dict()
        event_id = payload["event_id"]
        if event_id in self._reported:
            return
        kind = type(event).__name__
        order_id = str(event.client_order_id)
        command_id, origin = self._submits.get(order_id, (None, None))
        action = "submit"
        if kind in (
            "OrderPendingCancel",
            "OrderCanceled",
            "OrderCancelDenied",
            "OrderCancelRejected",
        ):
            action = "cancel"
        elif kind in (
            "OrderPendingUpdate",
            "OrderUpdated",
            "OrderModifyDenied",
            "OrderModifyRejected",
        ):
            action = "modify"
        if action != "submit":
            key = order_id, action
            attribution = (
                self._changes.get(key)
                if kind.startswith("OrderPending")
                else self._changes.pop(key, None)
            )
            command_id, origin = attribution or (None, origin)
        self._emit(
            kind,
            command_id=command_id,
            order_id=order_id,
            origin=origin,
            action=action,
            event=payload,
        )
        self._reported.add(event_id)

    async def replay_quote(self, *, cross: bool = False) -> int:
        """Replay one seeded synthetic L1 event and wait for its strategy callback."""
        self._require_owner()
        if self._quote_seen is not None:
            raise RuntimeError("replay quotes sequentially")
        ask_cents = (
            self._random.randrange(9990, 10000)
            if cross
            else self._random.randrange(10020, 10030)
        )
        bid_cents = ask_cents - self._random.randrange(2, 6)
        quote = (
            f"{Decimal(bid_cents).scaleb(-2):.2f}",
            f"{Decimal(ask_cents).scaleb(-2):.2f}",
            self._random.randrange(40, 61),
            self._random.randrange(40, 61),
        )
        self._tape.append(quote)
        self._quote_seen = self._loop.create_future()
        try:
            ts = self._replay.emit(*quote)
            seen = await asyncio.wait_for(self._quote_seen, 2)
            if seen != ts:
                raise RuntimeError(f"expected quote timestamp {ts}, received {seen}")
            return ts
        finally:
            self._quote_seen = None

    def provenance(self) -> dict:
        return {
            "generator": "clipper-00b-halt-seeded-quotes-v1",
            "seed": self._seed,
            "instrument": str(INSTRUMENT),
            "rows": len(self._tape),
            "quotes_sha256": hashlib.sha256(
                json.dumps(self._tape, separators=(",", ":")).encode()
            ).hexdigest(),
            "source": "synthetic only",
            "corporate_actions": "none",
            "timestamps": "sandbox clock",
        }
