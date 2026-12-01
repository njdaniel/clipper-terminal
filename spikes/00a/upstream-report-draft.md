# Draft upstream issue for NautilusTrader (D30), not yet filed

**Status:** draft for maintainer review. File it on `nautechsystems/nautilus_trader` only after approval.
It uses synthetic fixtures and published aggregates only (D29): no real-data prices, sizes, timestamps or
order IDs.

---

**Title:** Liquidity consumption ignores order identity and re-offers consumed liquidity; backtest fills one order twice at a single quote

**Environment:**
- `nautilus_trader==2.0.0rc9` from PyPI, CPython 3.13, Linux x86_64.
- `BacktestEngine`, and the sandbox execution client fed by a replayed `LiveNode`.
- Venue: `FillModel()` defaults, zero fees, `StaticLatencyModel(0)`, `trade_execution=True`, `bar_execution=False`.
- `liquidity_consumption` and `queue_position` are set explicitly in each run.

**Summary.** For aggressive limit orders larger than the displayed size, simulated fills depend on how
often the book updates, not on how much liquidity actually exists. We see three behaviours:

1. **Backtest, L1, default settings: one order fills twice at a single quote.** A limit BUY 300 @ 11.02
   is decided on quote 1, and every later quote is 11.00 / 11.02 × 100.
   - **Backtest:** fills 100 + 100 at quote 2 (same event), then 100 at quote 3.
   - **Sandbox:** fills 100 at each of quotes 2, 3 and 4.

   The docs' rule (*a fresh book update at that level resets the record to the new displayed size*) gives
   the sandbox result. Filling 200 against one 100-lot quote goes beyond "the same displayed size can
   support more than one simulated order".
2. **`liquidity_consumption=True` resets only when the displayed size changes.** It ignores fresh updates
   at the same size. In both contexts, identical re-quotes and a level that leaves and returns at the same
   size fill 100 in total, where the docs' rule gives 300.
3. **With an `L3_MBO` book, consumption is still tracked per price level, not per order ID.** Two
   synthetic tapes with identical L1/L2 views:
   - **S1:** ask order #2 (11.02 × 100) rests unchanged; only the bid-side order is modified.
   - **S2:** ask #2 is deleted and a *new* ask #3 (11.02 × 100) is added, then #3 is replaced by #4.

   | Tape (order-identity truth) | Default, backtest | Default, sandbox | `liquidity_consumption=True` |
   |---|---|---|---|
   | S1 (100: only #2 exists) | 300: 100+100 at t2, 100 at t3 | 300: 100 each at t2, t3, t4 | **100** ✓ |
   | S2 (300: #2, #3, #4 are new orders) | 300, but 200 of it at t2 | **300** ✓ | 100 ✗ |

   In S1 the default re-offers order #2 after the simulated order has taken it. The refresh is triggered
   by an update on the *other* side of the book. `liquidity_consumption=True` fixes S1 but under-fills S2.
   **No setting is correct for both**, although an L3 book carries the order IDs needed to tell them apart.
   L1, L2 and L3 views of the same tape give identical aggressive fills.

**On real data.** We used one day of licensed CME Globex MBO data (MES front month) and scored against an
order-identity model built with Databento's own decoder. The best level updates almost continuously, so
consumption effectively never engages.
- Aggressive limits at **10×** displayed size typically complete within **0.1–0.5 s**. By order identity,
  only a few new lots arrived in that time.
- Aggregate engine/truth fill ratios at 10× and 20× displayed size were **1.11–1.80** over 2–5 s
  horizons. The worst single order reached 7.3×.
- At **3×**, fills matched exactly on 60 of 60 probes.
- `liquidity_consumption` made no material difference.
- Backtest and sandbox agreed with each other.

**Expected.**
- An L3 book tracks consumed quantity per resting order ID. Only genuinely new or increased orders
  replenish liquidity.
- L1/L2 consumption resets only on updates at the consumed level, consistently between backtest and sandbox.
- A single quote never fills more than its displayed size for one order.

**Reproduction** (scripts in a public repository; synthetic data only):
- [`spikes/00a/harness/liquidity_probe.py`](https://github.com/njdaniel/clipper-terminal/blob/main/spikes/00a/harness/liquidity_probe.py): L1 cases 1 and 2, 12 runs.
- [`spikes/00a/harness/f4_depth_probe.py`](https://github.com/njdaniel/clipper-terminal/blob/main/spikes/00a/harness/f4_depth_probe.py): S1–S4 at L1/L2/L3 in backtest and sandbox, 96 runs.
- Results: `spikes/00a/evidence/liquidity-probe.jsonl` and `spikes/00a/evidence/f4/synthetic-depth-grid-stock-rc9.jsonl`.

---

**Before filing:**
- [ ] The links above point at `main`. Merge the spike branch first, or pin them to a commit.
- [ ] Confirm the licence wording for the linked scripts; the repo's licence is AGPL core under D3.
- [ ] Consider attaching a single self-contained script, because upstream may not run our harness.
- [ ] Search existing upstream issues for liquidity consumption and `L3_MBO` matching to avoid a duplicate.
