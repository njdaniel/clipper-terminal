"""Fixture backtest worker (proof 0C, check 10.10; maintainer answer Q2, 2026-12-14).

Runs one NautilusTrader BacktestEngine (one engine per process, as upstream advises and 0A did) over the
synthetic fixture bars (D25) with a long-only SMA(fast)/SMA(slow) crossover strategy, so a run's memory peak is
real engine memory. Like the 0B worker it runs as a transient systemd user unit (clipper-job-<id>.service) under
the runtime interpreter:

  /opt/clipper/<v>/venv/bin/python -I -m clipper_spike.backtest_worker <job_id> '<spec json>'
  spec: {"symbol": "SYNA", "timeframe": "1m", "bars": 100000, "fast": 10, "slow": 30, "qty": 10}

It writes $XDG_STATE_HOME/clipper/jobs/<job_id>.json: "running" at start, then "finished" (or "failed") with
bars, signals, fills, the signal check against the service's own crossover rule over the same bars
(indicators._sma, the rule behind /v1/trades), elapsed time and the process's peak RSS (VmHWM).
"""

from __future__ import annotations

import json
import os
import sys
import time
from decimal import Decimal

from . import __version__, fixtures, indicators, paths

SEC = 1_000_000_000
DEFAULT_SPEC = {"symbol": "SYNA", "timeframe": "1m", "bars": 100_000, "fast": 10, "slow": 30, "qty": 10}


def vm_hwm_kib() -> int | None:
    for line in open("/proc/self/status"):
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    return None


def parse_spec(text: str) -> dict:
    spec = {**DEFAULT_SPEC, **json.loads(text or "{}")}
    if spec["symbol"] not in fixtures.SYMBOLS or spec["timeframe"] not in fixtures.TIMEFRAMES:
        raise ValueError("unknown symbol or timeframe")
    spec["bars"] = max(100, min(int(spec["bars"]), fixtures.history(spec["symbol"], spec["timeframe"])))
    spec["fast"], spec["slow"], spec["qty"] = int(spec["fast"]), int(spec["slow"]), int(spec["qty"])
    if not (0 < spec["fast"] < spec["slow"] <= 500) or not (0 < spec["qty"] <= 1_000_000):
        raise ValueError("need 0 < fast < slow <= 500 and 0 < qty <= 1e6")
    return spec


def expected_signals(closes: list, fast: int, slow: int) -> list[tuple[int, str]]:
    """The service's crossover rule (indicators._crossover_full) over exactly these bars."""
    f, s = indicators._sma(closes, fast), indicators._sma(closes, slow)
    out, long = [], False
    for i in range(1, len(closes)):
        if None in (f[i - 1], s[i - 1]):
            continue
        if not long and f[i - 1] <= s[i - 1] and f[i] > s[i]:
            out.append((i, "buy")); long = True
        elif long and f[i - 1] >= s[i - 1] and f[i] < s[i]:
            out.append((i, "sell")); long = False
    return out


def run(spec: dict) -> dict:
    from nautilus_trader.backtest import BacktestEngine
    from nautilus_trader.common import LoggerConfig, LogLevel
    from nautilus_trader.config import BacktestEngineConfig, StrategyConfig
    from nautilus_trader.execution import FillModel, MakerTakerFeeModel, StaticLatencyModel
    from nautilus_trader.model import (AccountType, Bar, BarType, Currency, Equity, InstrumentId, Money, OmsType,
                                       OrderSide, Price, Quantity, Symbol, TimeInForce, TraderId, Venue)
    from nautilus_trader.trading import Strategy

    sym, tf, fast, slow, qty = spec["symbol"], spec["timeframe"], spec["fast"], spec["slow"], spec["qty"]
    t, o, h, l, c, v = (col[-spec["bars"]:] for col in fixtures.series(sym, tf))
    usd, venue = Currency.from_str("USD"), Venue("SIM")
    iid = InstrumentId(Symbol(sym), venue)
    step = {"1m": "1-MINUTE", "5m": "5-MINUTE", "15m": "15-MINUTE", "1h": "1-HOUR", "1d": "1-DAY"}[tf]
    bar_type = BarType.from_str(f"{sym}.SIM-{step}-LAST-EXTERNAL")
    secs = fixtures.TIMEFRAMES[tf]

    class SmaCross(Strategy):
        def __init__(self, config):
            super().__init__(config)
            self.closes: list[float] = []
            self.signals: list[tuple[int, str]] = []
            self.fills = 0
            self.long = False
            # running sums in the same order of operations as indicators._sma, so both round identically
            self.acc_f = self.acc_s = 0.0
            self.prev = (None, None)

        def on_start(self):
            self.subscribe_bars(bar_type)

        def on_bar(self, b):
            x = float(b.close)
            self.closes.append(x)
            i = len(self.closes) - 1
            self.acc_f += x
            self.acc_s += x
            if i >= fast:
                self.acc_f -= self.closes[i - fast]
            if i >= slow:
                self.acc_s -= self.closes[i - slow]
            f1 = self.acc_f / fast if i >= fast - 1 else None
            s1 = self.acc_s / slow if i >= slow - 1 else None
            (f0, s0), self.prev = self.prev, (f1, s1)
            if None in (f0, s0):
                return
            side = None
            if not self.long and f0 <= s0 and f1 > s1:
                side, self.long = OrderSide.BUY, True
            elif self.long and f0 >= s0 and f1 < s1:
                side, self.long = OrderSide.SELL, False
            if side is not None:
                self.signals.append((i, "buy" if side == OrderSide.BUY else "sell"))
                self.submit_order(self.order_factory.market(instrument_id=iid, order_side=side,
                                                            quantity=Quantity.from_int(qty),
                                                            time_in_force=TimeInForce.GTC))

        def on_order_filled(self, e):
            self.fills += 1

    engine = BacktestEngine(config=BacktestEngineConfig(
        trader_id=TraderId.from_str("CLIPPER-0C"), logging=LoggerConfig(stdout_level=LogLevel.ERROR)))
    engine.add_venue(venue=venue, oms_type=OmsType.NETTING, account_type=AccountType.CASH,
                     starting_balances=[Money(10_000_000.0, usd)], base_currency=usd, default_leverage=Decimal(1),
                     fill_model=FillModel(), latency_model=StaticLatencyModel(base_latency_nanos=0),
                     fee_model=MakerTakerFeeModel(maker_rate=Decimal(0), taker_rate=Decimal(0)))   # explicit (ADR-013)
    engine.add_instrument(Equity(instrument_id=iid, raw_symbol=Symbol(sym), currency=usd, price_precision=2,
                                 price_increment=Price.from_str("0.01"), ts_event=0, ts_init=0,
                                 lot_size=Quantity.from_int(1)))
    # bar timestamps are the bar close (t is the open), as Nautilus expects for EXTERNAL bars
    engine.add_data([Bar(bar_type=bar_type, open=Price.from_str(f"{o[i]:.2f}"), high=Price.from_str(f"{h[i]:.2f}"),
                         low=Price.from_str(f"{l[i]:.2f}"), close=Price.from_str(f"{c[i]:.2f}"),
                         volume=Quantity.from_int(v[i]), ts_event=(t[i] + secs) * SEC, ts_init=(t[i] + secs) * SEC)
                     for i in range(len(t))])
    strat = SmaCross(StrategyConfig())
    engine.add_strategy(strat)
    t_run = time.monotonic()
    engine.run()
    run_s = time.monotonic() - t_run
    expected = expected_signals(list(c), fast, slow)
    result = {"bars": len(t), "signals": len(strat.signals), "fills": strat.fills, "run_s": round(run_s, 3),
              "expected_signals": len(expected), "signals_match": strat.signals == expected,
              "first_mismatch": next(({"engine": a, "expected": b} for a, b in zip(strat.signals, expected) if a != b),
                                     None)}
    try:
        acct = engine.cache.account_for_venue(venue)
        result["final_balance_usd"] = str(acct.balance_total(usd))
    except Exception as exc:  # reporting only; the engine API differs across v2 releases
        result["final_balance_usd"] = f"unavailable: {type(exc).__name__}"
    engine.dispose()
    return result


def main() -> int:
    job_id = sys.argv[1]
    out = paths.state_dir() / "jobs" / f"{job_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    info = {"job_id": job_id, "kind": "backtest", "pid": os.getpid(), "code_version": __version__,
            "runtime": paths.this_runtime(), "invocation_id": os.environ.get("INVOCATION_ID"), "started": started}

    def write(rec: dict) -> None:
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec))
        os.replace(tmp, out)

    try:
        spec = parse_spec(sys.argv[2] if len(sys.argv) > 2 else "")
        import nautilus_trader
        info.update(spec=spec, engine=nautilus_trader.__version__,
                    fixture=fixtures.provenance(spec["symbol"], spec["timeframe"]))
        write({**info, "state": "running"})
        result = run(spec)
        write({**info, **result, "state": "finished", "elapsed_s": round(time.time() - started, 3),
               "peak_rss_kib": vm_hwm_kib(), "ended": time.time()})
        return 0 if result["signals_match"] else 3
    except Exception as exc:
        write({**info, "state": "failed", "error": f"{type(exc).__name__}: {exc}", "peak_rss_kib": vm_hwm_kib(),
               "ended": time.time()})
        raise


if __name__ == "__main__":
    sys.exit(main())
