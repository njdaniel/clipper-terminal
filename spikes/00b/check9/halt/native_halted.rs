// Supplemental probe using the Rust libraries that were linked into the proof 0B wheel.
use std::{cell::RefCell, rc::Rc};

use nautilus_common::{
    actor::DataActor, enums::Environment, live::get_runtime, logging::logger::LoggerConfig,
};
use nautilus_core::DurationNanos;
use nautilus_execution::models::{
    fee::{FeeModelAny, MakerTakerFeeModel},
    latency::{LatencyModelAny, StaticLatencyModel},
};
use nautilus_live::node::{LiveNode, LiveNodeHandle, NodeRunMode};
use nautilus_model::{
    data::QuoteTick,
    enums::{AccountType, OrderSide, OrderStatus, TradingState},
    events::{OrderAccepted, OrderCanceled, OrderDenied, OrderModifyDenied, OrderSubmitted},
    identifiers::{AccountId, ClientOrderId, InstrumentId, Symbol, TraderId, Venue},
    instruments::{Equity, InstrumentAny},
    orders::{Order, OrderAny},
    types::{Currency, Money, Price, Quantity},
};
use nautilus_risk::engine::RiskEngine;
use nautilus_sandbox::{SandboxExecutionClientConfig, SandboxExecutionClientFactory};
use nautilus_trading::{
    nautilus_strategy,
    strategy::{Strategy, StrategyCore},
};

#[derive(Debug)]
struct Probe {
    core: StrategyCore,
    risk: Rc<RefCell<RiskEngine>>,
    handle: LiveNodeHandle,
    instrument: InstrumentId,
    submit_reason: Option<String>,
    modify_reason: Option<String>,
    canceled: bool,
}

impl DataActor for Probe {
    fn on_start(&mut self) -> nautilus_trading::_macro_reexports::anyhow::Result<()> {
        let order = self.limit("working");
        self.submit_order(order, None, None, None)
    }
}

impl Probe {
    fn limit(&mut self, id: &str) -> OrderAny {
        self.order().limit(
            self.instrument,
            OrderSide::Buy,
            Quantity::from(1),
            Price::from("100.00"),
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            Some(ClientOrderId::from(id)),
        )
    }

    fn finish_if_resolved(&mut self) {
        if self.canceled && self.submit_reason.is_some() && self.modify_reason.is_some() {
            assert_eq!(self.submit_reason.as_deref(), Some("TRADING_HALTED"));
            assert_eq!(self.modify_reason.as_deref(), Some("TRADING_HALTED"));
            self.risk
                .borrow_mut()
                .set_trading_state(TradingState::Active);
            self.handle.stop();
        }
    }
}

nautilus_strategy!(Probe, {
    fn on_order_submitted(&mut self, event: OrderSubmitted) {
        assert_eq!(event.client_order_id, ClientOrderId::from("working"));
        self.risk
            .borrow_mut()
            .set_trading_state(TradingState::Halted);
    }

    fn on_order_accepted(&mut self, event: OrderAccepted) {
        assert_eq!(event.client_order_id, ClientOrderId::from("working"));
        assert_eq!(self.risk.borrow().trading_state(), TradingState::Halted);
        let order = self.limit("new-while-halted");
        self.submit_order(order, None, None, None).unwrap();
        self.modify_order(
            event.client_order_id,
            None,
            Some(Price::from("99.00")),
            None,
            None,
            None,
        )
        .unwrap();
    }

    fn on_order_denied(&mut self, event: OrderDenied) {
        assert_eq!(
            event.client_order_id,
            ClientOrderId::from("new-while-halted")
        );
        self.submit_reason = Some(event.reason.to_string());
        self.finish_if_resolved();
    }

    fn on_order_modify_denied(&mut self, event: OrderModifyDenied) {
        assert_eq!(event.client_order_id, ClientOrderId::from("working"));
        self.modify_reason = Some(event.reason.to_string());
        self.cancel_order(event.client_order_id, None, None)
            .unwrap();
        self.finish_if_resolved();
    }

    fn on_order_canceled(&mut self, event: &OrderCanceled) {
        assert_eq!(self.risk.borrow().trading_state(), TradingState::Halted);
        assert_eq!(event.client_order_id, ClientOrderId::from("working"));
        self.canceled = true;
        self.finish_if_resolved();
    }
});

fn main() {
    let venue = Venue::new("SIM");
    let symbol = Symbol::new("HALT");
    let instrument = InstrumentId::new(symbol, venue);
    let usd = Currency::USD();
    let sandbox = SandboxExecutionClientConfig::builder()
        .venue(venue)
        .account_id(AccountId::from("SIM-001"))
        .starting_balances(vec![Money::new(100_000.0, usd)])
        .base_currency(usd)
        .account_type(AccountType::Cash)
        .fee_model(FeeModelAny::MakerTaker(MakerTakerFeeModel::zero()))
        .latency_model(LatencyModelAny::Static(StaticLatencyModel::new(
            DurationNanos::ZERO,
            DurationNanos::new(250_000_000),
            DurationNanos::ZERO,
            DurationNanos::ZERO,
        )))
        .liquidity_consumption(true)
        .queue_position(true)
        .build();
    let mut node = LiveNode::builder(TraderId::from("CLIPPER-001"), Environment::Sandbox)
        .unwrap()
        .with_reconciliation(false)
        .with_delay_post_stop_secs(0)
        .with_logging(LoggerConfig {
            bypass_logging: true,
            ..Default::default()
        })
        .add_simulated_exec_client(
            None,
            Box::new(SandboxExecutionClientFactory::new()),
            Box::new(sandbox),
        )
        .unwrap()
        .build()
        .unwrap();

    let equity = Equity::builder()
        .instrument_id(instrument)
        .raw_symbol(symbol)
        .currency(usd)
        .price_precision(2)
        .price_increment(Price::from("0.01"))
        .ts_event(0.into())
        .ts_init(0.into())
        .build()
        .unwrap();
    let cache = node.kernel().cache.clone();
    cache
        .borrow_mut()
        .add_instrument(InstrumentAny::Equity(equity))
        .unwrap();
    cache
        .borrow_mut()
        .add_quote(QuoteTick::new(
            instrument,
            Price::from("100.20"),
            Price::from("100.24"),
            Quantity::from(40),
            Quantity::from(50),
            0.into(),
            0.into(),
        ))
        .unwrap();
    let risk = node.kernel().risk_engine().clone();
    node.add_strategy(Probe {
        core: StrategyCore::new(Default::default()),
        risk: risk.clone(),
        handle: node.handle(),
        instrument,
        submit_reason: None,
        modify_reason: None,
        canceled: false,
    })
    .unwrap();

    get_runtime()
        .block_on(node.run_with_mode(NodeRunMode::Hosted))
        .unwrap();
    assert_eq!(risk.borrow().trading_state(), TradingState::Active);
    let cache = cache.borrow();
    let working = cache.order(&ClientOrderId::from("working")).unwrap();
    assert_eq!(working.status(), OrderStatus::Canceled);
    assert_eq!(working.price(), Some(Price::from("100.00")));
    assert_eq!(
        cache
            .order(&ClientOrderId::from("new-while-halted"))
            .unwrap()
            .status(),
        OrderStatus::Denied
    );
    println!(
        r#"{{"submit":"OrderDenied: TRADING_HALTED","modify":"OrderModifyDenied: TRADING_HALTED","cancel":"OrderCanceled","native_queued_submit_while_halted":"OrderAccepted","final_trading_state":"ACTIVE"}}"#
    );
}
