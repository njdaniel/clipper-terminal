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
| WMA, Stochastic, volume MA (draft issue B3) | `indicators.py` `_wma`, `_stoch`, `vma`; `chart.js` | WMA (weights 1..n), Stochastic with TradingView's defaults (14, 1, 3; 50 when the range is zero; 80/20 guides), volume MA drawn over the volume histogram on its scale (new pane kind `volume`). Tests: `spikes/00b/tests/test_b3_basics.py` 14/14 (hand values, running WMA = direct formula, bounds, refusals). |
| Extended line (draft issue C2, part) | `drawings.py` kind `xline`, `drawings.js`, toolbar Ext (Alt+E), MCP/CLI kind `xline` | Two points; drawn and hit-tested out to both edges of the price pane. |
| Drawing undo/redo (draft issue C2, part) | `drawings.js` `step`, toolbar Undo/Redo, Ctrl+Z, Ctrl+Shift+Z / Ctrl+Y | Per window and per symbol: this window's own creates, moves, colour changes and deletes, up to 100 steps. Each step is an ordinary change under the service's revision rules, so a drawing changed elsewhere since is not undone over that change (the step is dropped with a message). Undoing a delete draws it again with a new id, which later steps follow. Agents and the CLI have no undo; they change drawings directly. |
| Native check of the follow-ups | `spikes/00c/harness/d37_native2.sh`, `evidence/d37-native/followups-2026-12-22/` | Styles, compare and the extended line render in WebKitGTK. It found two bugs, both fixed and added to the browser test: an indicator pane made while compare was on kept the percent scale, and compare lines were not thinned (two lines at 10k bars: 23 → 31 FPS median after the fix, plain 37). |
| Symbol search (draft issue D3, part) | `symbols.py`, `GET /v1/symbols/search` (native and webview), MCP `search_symbols`, `clipper market search` | Every chartable symbol with a description (crypto pairs split into base / quote from the symbol and venue from the instrument id), kind, venue, provider, licence, real or synthetic, and bars per timeframe. Ranked exact symbol, prefix, contains, then description; kind filter; limit and total. Page search box not yet done. Tests: `spikes/00b/tests/test_d3_symbols.py` 13/13 (made-up files). |
| Session calendars (draft issue B2, part) | `sessions.py`, `indicators.calendar_for`, VWAP and CVD responses' `session` | VWAP and CVD reset per session of the symbol's calendar, named by its data's provenance (`calendar`), else continuous (UTC day) as before. `us-equity-rth` (09:30–16:00 New York, 13:00 on early-close days) and `us-equity-eth` (04:00–20:00) follow DST, skip weekends and NYSE holidays, and give no value outside the session; a bar counts in the session it starts in; daily bars are each their own session. Holiday and early-close lists are typed in for 2025–2026 only (`holidays_known` says so) and must be replaced by an exchange calendar (Epic 03). Nothing uses the US calendars until US data arrives (A1/A2). Tests: `spikes/00b/tests/test_b2_sessions.py` 19/19. |
| Dataset licences (draft issue A4, part) | `datasets.py`, `GET /v1/datasets`, `/v1/datasets/check`, MCP `list_datasets`, `check_data_use`, `clipper data list|check` | One record per dataset (synthetic fixtures; each real file): provider, licence, plan, retrieval date (from provenance, else the file's time, and it says which), licence end, symbols. `check` answers personal / commercial / share / publish from the licence's terms and the project's rules: Binance data allows personal use and private sharing with attribution, non-commercial and same-licence conditions; commercial use is refused by the licence and D39, publishing by D39. Unknown licences allow personal use only; an ended licence allows nothing. `purge_plan` lists what an ended licence would remove and deletes nothing. The importer now records the download date and plan (takes effect at the next import). Tests: `spikes/00b/tests/test_a4_datasets.py` 15/15 (made-up files, not real data). |
| Chart templates (draft issue E2, part) | `templates.py`, native and webview routes `/v1/workspace/templates`, Templates menu, MCP `list/save/delete/apply_chart_template`, `clipper template list|save|delete|apply` | Named indicator sets with their styles, shared by every window, the CLI and agents, each with a revision (create-only unless the revision is given; stale changes are `conflict`). Applying is one chart change (indicators and styles) under the chart's own revision. Names are 1–40 safe characters; at most 100 templates; styles only for the template's own indicators. Logged under `templates` in the change log. Tests: `spikes/00b/tests/test_e2_templates.py` 18/18. The browser dev proxy now forwards the templates route. |
| Light theme (draft issue D6, part) | `style.css` theme variables, `chart.js` `applyTheme`, Theme button (Alt+L) | Dark (default) or light, kept per browser like the magnet, not in chart state. Page colours come from CSS variables; the chart's background, text, grid and borders are set to match. Indicator and drawing colours are unchanged in both. |
| Compare symbols (draft issue D4) | `workspace.py` `compare`, `chart.js` `drawCompare`, Compare menu, MCP `set_chart_compare`, `clipper chart set --compare` | Up to three other symbols as lines in percent from the first visible bar, stored in the chart's workspace state (new `compare` column, migrated), so windows, the CLI and agents share it. While any are shown the price scale is forced to percent (the menu is disabled) and restored after. A compare line keeps only the main series' bar times so the time scale, drawings and crosshair code are unaffected; a symbol with no common bars is named in the status line. Unknown symbols are `unknown_symbol`; more than three `bad_compare`. |
| Magnet (draft issue C2, part) | `drawings.js` `snap`, toolbar Magnet (Alt+M) | With the magnet on, a point within 30 px of the bar's open, high, low or close takes that price and the bar's time, while placing and dragging. A view preference kept in the browser, not chart state. |
| Chart changes in a race (fix) | `chart.js` `push`, `applyState` | Found by the styles test: a change-feed snapshot that predated this window's own change in flight undid it locally, and a change refused as stale was dropped. Now feed snapshots wait while this window has changes in flight (then the state is read once more), and a change refused as stale is sent once more on top of the latest revision ("your change was applied on top"); a second refusal shows the latest. The service's revision rules are unchanged; agents and the CLI still get `conflict`. The 0C test page has the same race and is left as measured. |
| Indicator styles (draft issue B4) | `workspace.py` `validate_styles`, `chart.js` Styles menu, MCP `set_chart_styles`, `clipper chart set --styles` | Per indicator: line colours, width (1, 1.5, 2, 3, 4 px) and hidden, stored in the chart's workspace state (new `styles` column, added to older databases on start) under the usual revision rules, so other windows on the chart, the CLI and agents see the same look. Ids are canonicalised; bad colours, widths, keys or ids are `bad_styles`. Tests: `spikes/00b/tests/test_b4_styles.py` 24/24 (validation, revisions, conflict, migration, compare). |
| Crosshair sync (draft issue E1) | `chart.js` (`XH`, `floorIndex`) | Every window on the same symbol shows the crosshair at the same time whatever its timeframe (the bar containing it), over a `BroadcastChannel` (same origin; nothing through the service). Only pointer moves are sent, so a synced position is never echoed; a window being pointed at ignores the others for 250 ms; leaving the chart clears the others. Browser-checked, and in the native shell (WebKitGTK windows share the channel: `evidence/d37-native/crosshair-2026-12-22/`). |
| Pane sizing (draft issue D1) | `chart.js` `paneHeights`, `style.css` | Each indicator pane gets up to a fifth of the chart and at least 90 px while the price pane keeps 40%; with more panes than fit, they share 60% equally. Set as stretch factors from the chart's height (panes just added have no height yet). Before: the price pane took 3 shares per indicator pane, so three panes were about 40 px each. Also fixed: the library's pane separators (z-index 50) covered the Indicators menu once a separator sat under it; the chart is now its own stacking context. |
| Indicator thinning and true 10k-bar pan/zoom (draft issue D2) | `chart.js` `thin`, `applyThin`, `minBarSpacing` | Zoomed out past 2 bars per pixel, indicator lines are drawn from each bucket's min and max and histograms from each bucket's largest bar; zoomed in, full data. `minBarSpacing` 0.05 px: the default 0.5 px capped a 1,320 px chart at about 2,640 bars, so the "10k visible bars" benchmark never showed 10k; reports now carry `shown_bars_median`/`shown_bars_min`. With 10k really shown, thinning lifts five indicators from about 11.6 to 17.5 FPS (software rendering), and thinning the volume histogram too takes the plain chart from about 29 to 39 FPS. Evidence and tables: `evidence/d37-native/fps-split-2026-12-22/README.md`. |
| Dev browser proxy | `spikes/00c/dev-browser.py` | Forwards `/v1/workspace/drawings[/<id>]` (GET and same-origin POST). |

## Real development data (D39)

Binance public spot trades for BTCUSDT, 2026-12-14 to 2026-12-20 (7 UTC days), through NautilusTrader:

1. `spikes/00c/realdata/binance_import.py` (stock `nautilus_trader==2.0.0rc9`, run with `-I`) checks each zip
   against Binance's published SHA-256, writes every trade as a `TradeTick` (`BTCUSDT.BINANCE`, aggressor from
   `is_buyer_maker`) to a `ParquetDataCatalog`, reads the day back, and builds 1m bars with buy and sell volume
   **from the read-back ticks**.
2. **Catalog round trip:** 33,451,550 trades written and read back, equal row for row (a running SHA-256 over id,
   price, size, side and timestamp matches the CSV's) on all 7 days.
3. **Bars from ticks:** all 10,080 1m bars equal Binance's own 1m klines exactly: open, high, low, close, volume,
   trade count and taker-buy volume. This is D38's "bars built from ticks match" evidence, on real data.
4. The service serves the derived bars as symbol `BTCUSDT` when `CLIPPER_REAL_DATA` names the data directory
   (`realdata.py`); every timeframe is aggregated from 1m (like SYNM), and volume delta and CVD use the exchange's
   aggressor flag (`classification: "exchange_flag"`, nothing unclassified). The page shows a green
   **REAL · DEV DATA** badge and the credit "Data: Binance Vision (data.binance.vision) (CC BY-NC-SA 4.0)".

Evidence: `evidence/d39-binance/import-2026-12-22/` (summary with hashes and check results, and the import log;
no data rows). The import took 258 s and peaked at 3.9 GiB (one day of ticks in memory at a time). Real trades
share microsecond timestamps, and catalog files need disjoint closed intervals, so the importer only ends a file
where the timestamp changes (the first try failed on exactly that).

The raw zips, the catalog and the derived file stay outside the repo (licence: personal, non-commercial, with
attribution). To reproduce: download `BTCUSDT-trades-<day>.zip` and `BTCUSDT-1m-<day>.zip` with their
`.CHECKSUM` files from `data.binance.vision/data/spot/daily/`, run the importer with `--raw <zips> --out <dir>
--days ...`, then start the dev service with `CLIPPER_REAL_DATA=<dir>`.

Limits: trades only (spot public data has no top-of-book history, so no quotes and no quote-driven fills);
crypto trades 24/7, so the session is the UTC day; 7 days of history (1d has 7 bars).

## Tests

| Test | Result |
|---|---|
| `python3 -I spikes/00b/tests/test_d37_indicators.py`: hand-calculated RMI, VWAP, delta and CVD values; ids, panes, labels; VWAP inside the session's range; trade CVD per session and mid-session requests; workspace accepts the ids | 18/18 |
| `python3 -I spikes/00b/tests/test_d37_tape.py`: Lee–Ready hand cases (quote rule, prevailing quote strictly before, tick rule, zero tick, unclassified), per-bar aggregation, the tape matches its bar, determinism, every bar's volume accounted for, range independence across a cache chunk | 9/9 |
| `python3 -I spikes/00b/tests/test_d37_drawings.py`: create, revisions, conflict, style merge, delete, change log, read one (404 unknown, 400 malformed), 12 refusals | 30/30 |
| `python3 -I spikes/00b/tests/test_d39_realdata.py`: real symbols beside the fixtures from a made-up derived file: catalog with licence and attribution, 1m equals the file, coarser timeframes aggregated, real provenance, exchange-flagged sides summed per bar, delta = buy − sell, partial days refused, nothing real without `CLIPPER_REAL_DATA` | 13/13 |
| `spikes/00c/harness/browser/d37_e2e.mjs` (headless Chromium through dev-browser, its own chart `chart-900` and symbol SYND): panes and legend, each tool creates a stored drawing, a second window sees it through the change feed, drag moves it without panning, Delete removes it in both windows, the drawings list names and selects them, custom indicator parameters (added, canonical, refused out of range, removed), stale write refused, drawings survive a timeframe change, SYNTHETIC badge on fixtures; with real data: REAL badge, Binance credit, delta titled "(trades)"; no 404 on any page request, pane sizes (indicator panes ≥ 90 px, price ≥ 40%), indicator lines thinned zoomed out and full zoomed in, WMA/Stochastic/volume MA drawn in the right panes and legend, crosshair sync (15m window at the right bar, not another symbol, no echo, cleared on leave), indicator styles (applied, stored, followed by a second window, a stale-revision change re-applied on top, hide, bad style refused), magnet snap on and off, compare (percent line, stored, second window follows, scale restored), drawing undo/redo (move, redo, undo of a delete, refusal over a change made elsewhere), extended line (stored, selectable beyond both points), compare follow-ups from the native check (thinned; indicator panes linear after compare), light theme (switch, kept after reload, readable pressed buttons), templates (saved from one window, applied in another, deleted), no unexpected page errors | 66/66 |

Run the browser test with `PLAYWRIGHT=<playwright package dir> CHROME=<chromium binary> node
spikes/00c/harness/browser/d37_e2e.mjs http://127.0.0.1:5174 <out dir>`; it deletes every drawing it made.

## Not yet

- **Real quotes, and real US-equity trades**: need a provider account (D38). Real crypto trades are in (D39, above);
  the Lee–Ready classifier stays for feeds without an aggressor flag.
- **Synthetic timeframes are not one market for SYNA–SYND**: each of their timeframes is its own random walk (SYND
  is about 0.75 on 5m and about 7.5 on 15m), so a drawing made on one timeframe lands off-price on another. **Use
  SYNM for drawings**: only its 1m series is generated and every other timeframe is aggregated from it (as bars
  will be from ticks under D38), and its volume delta is summed from the 1m tape, so drawings, VWAP and delta agree
  across timeframes. Its history is the 1m history (about 69 days; 1d has 69 bars). Tests:
  `spikes/00b/tests/test_d37_coherent.py` (17/17).
- Magnet snap to OHLC, text labels, extended lines: not in D37's basic set.
