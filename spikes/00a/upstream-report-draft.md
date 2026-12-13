# Upstream report for NautilusTrader (D30): superseded, nothing to file

**Status (2026-12-13):** **not to be filed.** Re-running both probes on `2.0.0rc10` and on the development wheel
`2.0.0rc11.dev20261212`, and searching upstream, shows that each of the three behaviours in the original draft
(2026-12-01, against rc9) has been fixed, declined or documented upstream. The original draft is in git history at
commit `5e0ffcc` (`spikes/00a/upstream-report-draft.md`).

Synthetic fixtures only (D29). Evidence, in [`evidence/f4/`](evidence/f4):
- rc9 (original): `synthetic-l1-probe-stock-rc9.jsonl`, `synthetic-depth-grid-stock-rc9.jsonl`
- rc10: `synthetic-l1-probe-stock-rc10.jsonl`, `synthetic-depth-grid-stock-rc10.jsonl`
- develop: `synthetic-l1-probe-dev20261212.jsonl`, `synthetic-depth-grid-dev20261212.jsonl`
- exact wheels: `rerun-2026-12-12-versions.txt`

Depth grid runs matching order-identity truth: rc9 30/96, rc10 34/96, develop 42/96. The 12-run L1 probe is
identical on all three versions.

| Original item | rc10 / develop | Upstream | Outcome |
|---|---|---|---|
| 1. Backtest, default settings, fills one order twice at a single quote (100 + 100 at quote 2) | Unchanged on both | **#5633**, closed *not planned* (2026-11-09): same-timestamp re-matching with consumption off is a change to the non-consuming model, "to be revisited later as maintainer-owned work" | Duplicate of a declined issue. Not filed. |
| 2. `liquidity_consumption=True` resets only when displayed size changes, not on a fresh update at the same size | L1 unchanged (identical re-quotes and a returning level fill 100, not 300). L2: a level that leaves and returns now resets (fixed in rc10); a same-size re-quote still does not. | Commit `ba0018bb09` (2026-12-09, develop) **rewrote the docs** to match: *"For L1 and L2 books, a change in displayed size resets consumption at that price. In L2, a `Delete` with a specified side also resets consumption at that price, even if the level returns at the same size."* The rc9/rc10 sentence *"a fresh book update at that level resets the record"* is gone. | Now documented behaviour, so not a bug under upstream's template (an expectation mismatch belongs in Discussions). Not filed. |
| 3. L3 consumption tracked per price level, not per order ID | **Fixed on develop**: with an L3 book and consumption on, S1–S4 all match truth in backtest and sandbox. Still wrong on rc10. | **#5877**, fixed in `ba0018bb09` (2026-12-09): *"The backtest now tracks L3 consumption per displayed order."* Not yet in a release. | Fixed upstream. Not filed. |

**What remains, and why it is not an upstream bug:** at L1 and L2, a same-size re-quote of the same resting order
(S1) and a new order of the same size (S2) produce identical book updates, so no consumption rule can be right for
both. Upstream's documented rule favours S1. Order identity needs an L3 book, which develop now handles correctly.

**For Clipper (F4 / D30):** with the next engine pin that includes `ba0018bb09` (rc11 or later), L3 books with
`liquidity_consumption=True` and `queue_position=True` match order-identity truth on all four synthetic scenarios.
Re-run stage B (real MES MBO, local only) and stage C on that pin before relying on it; the size cap stays until then.
