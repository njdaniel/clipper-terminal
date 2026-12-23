"""Draft issue F1 (part): a real NautilusTrader backtest on real trades, for trade markers on the chart.

Runs a long-only EMA cross on 1m bars that Nautilus builds itself from the catalog's TradeTicks (BarType ...-LAST-
INTERNAL), with market orders on a simulated BINANCE venue (cash account, taker fee), and writes the fills and the
round trips as `<SYMBOL>-backtest.json` beside the derived bars. The service shows them as the chart's trade markers
for that symbol. The output is derived from Binance public data: it stays out of the repo (D39); evidence holds
counts and hashes only.

  nautilus-venv/bin/python -I nautilus_backtest.py --catalog DIR --out DIR [--start ISO] [--end ISO]
                                                   [--fast 20] [--slow 50] [--qty 0.01] [--taker 0.001]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time
from decimal import Decimal

from nautilus_trader.backtest import (BacktestDataConfig, BacktestEngineConfig, BacktestNode, BacktestRunConfig,
                                      BacktestVenueConfig)
from nautilus_trader.common import LoggerConfig, LogLevel
from nautilus_trader.config import StrategyConfig
from nautilus_trader.execution import FillModel, MakerTakerFeeModel, StaticLatencyModel
from nautilus_trader.model import (BarType, Currency, InstrumentId, NautilusDataType, OrderSide, Quantity, TimeInForce,
                                   TraderId)
from nautilus_trader.persistence import DataCatalogConfig
from nautilus_trader.trading import Strategy

SEC = 1_000_000_000


class EmaCross(Strategy):
    """Long only: buy `qty` when the fast EMA of 1m closes crosses above the slow one, sell it on the cross back."""

    def __init__(self, config) -> None:
        super().__init__(config)

    def configure(self, iid: InstrumentId, fast: int, slow: int, qty: str) -> "EmaCross":
        self.iid, self.fast, self.slow, self.qty = iid, fast, slow, qty
        self.bar_type = BarType.from_str(f"{iid}-1-MINUTE-LAST-INTERNAL")
        self.ef = self.es = None
        self.n = 0
        self.prev = None
        self.long = False
        self.fills: list[dict] = []
        self.bars = 0
        self.refusals: list[dict] = []
        return self

    def on_start(self) -> None:
        self.subscribe_bars(self.bar_type)

    def on_bar(self, b) -> None:
        self.bars += 1
        c = float(str(b.close))
        kf, ks = 2 / (self.fast + 1), 2 / (self.slow + 1)
        self.ef = c if self.ef is None else self.ef + kf * (c - self.ef)
        self.es = c if self.es is None else self.es + ks * (c - self.es)
        self.n += 1
        if self.n < self.slow:                         # warm-up: both EMAs need the slow period
            return
        above = self.ef > self.es
        if self.prev is not None and above != self.prev:
            if above and not self.long:
                self._market(OrderSide.BUY); self.long = True
            elif not above and self.long:
                self._market(OrderSide.SELL); self.long = False
        self.prev = above

    def _market(self, side) -> None:
        o = self.order_factory.market(instrument_id=self.iid, order_side=side, quantity=Quantity.from_str(self.qty),
                                      time_in_force=TimeInForce.GTC)
        self.submit_order(o)

    def on_order_filled(self, e) -> None:
        self.fills.append({"coid": str(e.client_order_id), "ts_ns": int(e.ts_event),
                           "side": "buy" if e.order_side == OrderSide.BUY else "sell",
                           "price": float(str(e.last_px)), "qty": float(str(e.last_qty)),
                           "commission": str(e.commission), "trade_id": str(e.trade_id)})

    def on_order_denied(self, e) -> None:
        self.refusals.append({"denied": str(e.client_order_id), "reason": str(e.reason)})

    def on_order_rejected(self, e) -> None:
        self.refusals.append({"rejected": str(e.client_order_id), "reason": str(e.reason)})


def iso_ns(s: str | None):
    if not s:
        return None
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()) * SEC


def orders(fills: list[dict]) -> list[dict]:
    """A market order can fill in several pieces (one per trade it meets): one record per order, at its average
    price, with summed quantity and fees, timed at its last piece."""
    by, seq = {}, []
    for f in fills:
        if f["coid"] not in by:
            by[f["coid"]] = {"coid": f["coid"], "side": f["side"], "qty": 0.0, "notional": 0.0, "fee": 0.0, "ts_ns": 0,
                             "pieces": 0}
            seq.append(f["coid"])
        o = by[f["coid"]]
        o["qty"] += f["qty"]; o["notional"] += f["price"] * f["qty"]; o["pieces"] += 1
        o["fee"] += float(f["commission"].split()[0]) if f["commission"] else 0.0
        o["ts_ns"] = max(o["ts_ns"], f["ts_ns"])
    return [{**by[k], "price": by[k]["notional"] / by[k]["qty"]} for k in seq]


def round_trips(ords: list[dict]) -> list[dict]:
    """Markers in the chart's shape: each buy, and each sell with the round trip's P&L after both orders' fees."""
    out, entry = [], None
    for o in ords:
        t = o["ts_ns"] // SEC
        if o["side"] == "buy":
            entry = o
            out.append({"time": t, "side": "buy", "price": round(o["price"], 2)})
        elif entry:
            pnl = o["notional"] - entry["notional"] - entry["fee"] - o["fee"]
            out.append({"time": t, "side": "sell", "price": round(o["price"], 2), "qty": o["qty"],
                        "pnl": round(pnl, 6), "pnl_pct": round(100 * pnl / entry["notional"], 4)})
            entry = None
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--fast", type=int, default=20)
    ap.add_argument("--slow", type=int, default=50)
    ap.add_argument("--qty", default="0.01")
    ap.add_argument("--taker", default="0.001")      # Binance spot's base taker fee, 0.1%
    a = ap.parse_args()
    iid = InstrumentId.from_str(f"{a.symbol}.BINANCE")
    quote = Currency.from_str("USDT")
    run_id = "clipper-f1"
    venue = BacktestVenueConfig(
        name="BINANCE", oms_type="NETTING", account_type="CASH", starting_balances=["1000000 USDT"],
        base_currency=None, default_leverage=Decimal(1), support_gtd_orders=False,
        fee_model=MakerTakerFeeModel(maker_rate=Decimal(a.taker), taker_rate=Decimal(a.taker)),
        fill_model=FillModel(), latency_model=StaticLatencyModel(base_latency_nanos=0))
    data = BacktestDataConfig(data_type=NautilusDataType.TradeTick, catalog=DataCatalogConfig(a.catalog),
                              instrument_id=iid, start_time=iso_ns(a.start), end_time=iso_ns(a.end))
    cfg = BacktestRunConfig(venues=[venue], data=[data], id=run_id, raise_exception=True, dispose_on_completion=False,
                            engine=BacktestEngineConfig(trader_id=TraderId.from_str("CLIPPER-F1"),
                                                        logging=LoggerConfig(stdout_level=LogLevel.ERROR)))
    t0 = time.monotonic()
    node = BacktestNode(configs=[cfg])
    node.build()
    s = EmaCross(StrategyConfig()).configure(iid, a.fast, a.slow, a.qty)
    node.add_strategy(run_id, s)
    node.run()
    secs = time.monotonic() - t0
    cache = node.get_engine_cache(run_id)
    acct = cache.account_for_venue(iid.venue)
    ords = orders(s.fills)
    trades = round_trips(ords)
    closed = [x for x in trades if x["side"] == "sell"]
    wins = sum(1 for x in closed if x["pnl"] > 0)
    out = {"symbol": a.symbol, "strategy": f"ema_cross:{a.fast}:{a.slow} long only, qty {a.qty}, taker {a.taker}",
           "engine": "NautilusTrader BacktestNode", "nautilus_trader": __import__("nautilus_trader").__version__,
           "data": "TradeTick from the Parquet catalog; 1m bars built by Nautilus (LAST-INTERNAL)",
           "range": {"start": a.start, "end": a.end}, "bars_seen": s.bars, "fills": s.fills, "refusals": s.refusals,
           "trades": trades,
           "orders": len(ords),
           "summary": {"fills": len(s.fills), "orders": len(ords), "closed_trades": len(closed), "wins": wins,
                       "win_rate": round(wins / len(closed), 3) if closed else None,
                       "net_pnl": round(sum(x["pnl"] for x in closed), 6),
                       "cash_end": str(acct.balance_total(quote)) if acct else None,
                       "open_at_end": bool(ords and ords[-1]["side"] == "buy")},
           "run_seconds": round(secs, 1),
           "provenance": {"licence": "CC BY-NC-SA 4.0", "real_market_data": True,
                          "terms": "derived from Binance public data; development only (D39)"}}
    node.dispose()
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, f"{a.symbol}-backtest.json")
    body = json.dumps(out, indent=1)
    with open(path, "w") as f:
        f.write(body)
    print(json.dumps({"path": path, "sha256": hashlib.sha256(body.encode()).hexdigest(), "bars_seen": s.bars,
                      **out["summary"], "refusals": len(s.refusals), "run_seconds": out["run_seconds"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
