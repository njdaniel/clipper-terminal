# D37 charting prototype (browser first)

Maintainer decision D37 (2026-12-22, `docs/architecture/maintainer-decisions.md`) moves RMI, VWAP, volume delta
and basic drawings into alpha. This is the prototype, built on the 0C chart page and the 0C/0D prototype service
in `spikes/00b`, on branch `spike/d37-charting`. It is throwaway code that informs Epic 07, like the rest of 0C.
It was started before the Phase 0 gate on the maintainer's instruction ("start D37 in the browser").

## Run it

    CLIPPER_NO_SHELL=1 spikes/00c/dev-run.sh ~/vms/clipper-0b/build-0c-view   # the dev service, from this checkout
    python3 -I spikes/00c/dev-browser.py --port 5174                          # then open http://127.0.0.1:5174/

The page loads from disk on every reload; service changes need a service restart. The native shell serves the
same files (`drawings.js` is embedded like `chart.js`).

## What is in

| Item | Where | Notes |
|---|---|---|
| RMI (default 14, 5) | `indicators.py` `_rmi` | RSI with the one-bar change replaced by the change over m bars, Wilder-smoothed over n. Own pane, 70/30 guides. |
| VWAP (session) | `indicators.py` `_vwap` | Typical price × volume, reset at each session start. The synthetic fixtures trade 24/7, so the session is the UTC day (`anchor: "utc_day"` in every response). Real data anchors at its calendar's regular-hours open (Epic 03). |
| Volume delta (`vdelta`) and cumulative delta (`cvd`) from trades | `tape.py`, `indicators.py` | Buy-initiated minus sell-initiated volume per bar. Trades are classified with the **Lee–Ready** rule (above the prevailing quote midpoint: buy; below: sell; at the midpoint: tick rule); volume that cannot be classified is counted apart (`unclassified_volume`), never guessed. Until a provider is chosen the trades and quotes are a **deterministic synthetic tape** made from each fixture bar (opens at the open, touches the high and low, closes at the close, sizes sum to the bar's volume), with its own seed so the bars are unchanged. Responses carry `source: {measured: true, from: "trades", classification, unclassified_volume, tape: {..., real_market_data: false}}`; the chart titles the pane "Δ (synthetic trades)". About 2% of volume comes out unclassified (midpoint trades before any price change in the bar). Real trades and quotes go through the same `classify()` and `aggregate()`. |
| Bar-estimated delta (`vdelta_est`, `cvd_est`) | `indicators.py` | For data without trades: `volume × ((close − low) − (high − close)) / (high − low)`, with `estimate: {measured: false, method, formula, note}`; panes titled "(estimate from bars)", legend "Δ est." / "CVD est.". On the synthetic tape the two correlate weakly (r ≈ 0.26 over 5,000 1m bars), which is the reason to prefer trades. |
| Drawings: trend line, ray, horizontal line, rectangle | `drawings.py` (service), `shell/ui/drawings.js` (page) | Stored per symbol in the workspace database, anchored at (unix time, price), so they show on every timeframe and in every window on that symbol. Each drawing has a revision; a stale write is a `conflict` and the page shows the latest. Changes go on the workspace change log under `drawings:<symbol>`, which every window follows next to its chart (same durable cursor). |
| Drawing tools in the page | toolbar: Trend, Ray, H-line, Rect, colour, Delete | Click a tool, click the points (Esc cancels). Click a drawing to select it; drag its body or a handle to move it; Delete removes it. Alt+T/R/H/G pick a tool. Placing points uses the page's own pointer events: the chart reports no click for a quick second click (it counts as a double-click). |
| Indicator parameters | Indicators menu: kind + parameters + Add | Any kind from the service catalog with its own parameters (e.g. EMA 21, RMI 10 → `rmi:10:5`); the service validates first, so a bad one is refused before it is saved, and each added indicator gets its own checkbox to turn it off. Fixed with it: a reply to a quick earlier indicator change no longer undoes a later one (the race was already in the 0C page). |
| Drawings list | toolbar "Drawings (n)" | Every drawing as a button (select and bring into view) with its own delete button, for keyboard and screen-reader users; the canvas alone is neither. A click on the chart takes focus back from toolbar controls so Delete and Esc work. |
| Agent access (MCP) | `mcp_stub.py` | `list_drawings`, `create_drawing`, `change_drawing` (workspace:read/write); `get_indicators` documents the new kinds and passes the `estimate` and `anchor` fields through. |
| CLI | `cli.py`, `drawings.get` | `clipper drawing list SYM \| create SYM KIND T:P [T:P] \| move ID T:P [T:P] \| style ID \| delete ID`, each change with `--rev` or the current revision read first (native `GET /v1/workspace/drawings/{id}`). Checked against the dev service: create, move, style, stale-revision 409, delete, 404 after delete, bad points 400. |
| Dev browser proxy | `spikes/00c/dev-browser.py` | Forwards `/v1/workspace/drawings[/<id>]` (GET and same-origin POST). |

## Tests

| Test | Result |
|---|---|
| `python3 -I spikes/00b/tests/test_d37_indicators.py`: hand-calculated RMI, VWAP, delta and CVD values; ids, panes, labels; VWAP inside the session's range; trade CVD per session and mid-session requests; workspace accepts the ids | 18/18 |
| `python3 -I spikes/00b/tests/test_d37_tape.py`: Lee–Ready hand cases (quote rule, prevailing quote strictly before, tick rule, zero tick, unclassified), per-bar aggregation, the tape matches its bar, determinism, every bar's volume accounted for, range independence across a cache chunk | 9/9 |
| `python3 -I spikes/00b/tests/test_d37_drawings.py`: create, revisions, conflict, style merge, delete, change log, 12 refusals | 26/26 |
| `spikes/00c/harness/browser/d37_e2e.mjs` (headless Chromium through dev-browser, its own chart `chart-900` and symbol SYND): panes and legend, each tool creates a stored drawing, a second window sees it through the change feed, drag moves it without panning, Delete removes it in both windows, the drawings list names and selects them, custom indicator parameters (added, canonical, refused out of range, removed), stale write refused, drawings survive a timeframe change, no unexpected page errors | 23/23 |

Run the browser test with `PLAYWRIGHT=<playwright package dir> CHROME=<chromium binary> node
spikes/00c/harness/browser/d37_e2e.mjs http://127.0.0.1:5174 <out dir>`; it deletes every drawing it made.

## Not yet

- **Real trades and quotes**: needs a provider (D5 check). The classification and aggregation are ready for them;
  until then `vdelta`/`cvd` run on the synthetic tape and say so.
- **Synthetic timeframes are not one market for SYNA–SYND**: each of their timeframes is its own random walk (SYND
  is about 0.75 on 5m and about 7.5 on 15m), so a drawing made on one timeframe lands off-price on another. **Use
  SYNM for drawings**: only its 1m series is generated and every other timeframe is aggregated from it (as bars
  will be from ticks under D38), and its volume delta is summed from the 1m tape, so drawings, VWAP and delta agree
  across timeframes. Its history is the 1m history (about 69 days; 1d has 69 bars). Tests:
  `spikes/00b/tests/test_d37_coherent.py` (17/17).
- **Native shell run**: the files are embedded in the shell, but the drawings have only been exercised in a
  browser (Chromium). WebKitGTK and frame-rate checks with drawings on screen come with the next shell build.
- **Spec text**: overview §10 still says "No drawing tools or editor in alpha"; D37 amends it, to be applied
  with the other ADR amendments in Epic 00E.
- Magnet snap to OHLC, text labels, extended lines: not in D37's basic set.
