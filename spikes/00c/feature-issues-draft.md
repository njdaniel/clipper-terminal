# Draft feature issues (charting, real data), 2026-12-22

**Status: filed 2026-12-23 as GitHub issues #18–#40** (labels `feature`, `lane:*`, `needs account`); the issues are now the source of truth and this file is kept as the record of the drafts. The ADR review protocol creates the backlog after Phase 0
acceptance; D37 is an approved overlap. These drafts turn the [feature inventory](charting-feature-inventory.md)
into pickable issues so work can run in parallel once filed. Labels and epics follow the implementation plan
(E07 = Epic 07 alpha charting; E10 = later; D37 = moved into alpha).

**Common definition of done** for every chart issue:
- Values come from the service (indicators) or workspace state (drawings, layouts), never only from the page.
- Reachable by an agent through MCP and by the CLI when it changes chart state (one command path).
- Tests: service unit tests; a browser test (Playwright, headless Chromium); a native-shell check on the virtual
  desktop (`spikes/00c/harness/d37_native.sh` pattern) for anything drawn.
- Pan/zoom stays at or above D26's 30 FPS sustained with the feature on (native shell, 10,000 visible bars).
- Keyboard path, and nothing relies on colour alone.

Parallel lanes: **A** data, **B** indicators, **C** drawings, **D** chart UI, **E** layouts/sync, **F** research
views. Issues in different lanes can run at the same time; dependencies are listed per issue.

---

## Lane A: real data

### A1. Free real US-equity bars and trades through an import adapter (Alpaca free plan) (#18)
- **Why:** real data without paying (D5, D38). Alpaca's free plan has bars since 2016 and historical trades and
  quotes; Nautilus has no Alpaca adapter, so this is an import into the Nautilus catalog.
- **Scope:** `clipper data import alpaca SYMBOL --from --to --kind bars|trades|quotes`; writes `Bar`, `TradeTick`,
  `QuoteTick` to the catalog with provider and licence recorded; the user's own key in a local config file.
- **First check:** whether the free plan can read consolidated (SIP) history older than 15 minutes or only IEX; if
  IEX only, every dataset and chart says "IEX only".
- **Done when:** a symbol's minute bars and one day of trades and quotes round-trip through the catalog; the chart
  and volume delta run on them; licence and provider show in the dataset's provenance.
- **Depends on:** the maintainer's Alpaca account and key. **Lane:** A. **Plan:** E03 (data), D38.

### A2. Databento trades and quotes through the Nautilus adapter (#19)
- **Why:** D38's first source; consolidated trades with the BBO (`tbbo`), the exact Lee–Ready input.
- **Scope:** pull a few symbols for a few days within the free credit; catalog round-trip; cost per GB recorded.
- **Done when:** real `TradeTick`/`QuoteTick` in the catalog; measured size and cost per symbol-day in the D5 doc.
- **Depends on:** the maintainer's Databento account and key. **Lane:** A. **Plan:** E03, D38.

### A3. Bars aggregated from ticks, matching the chart (#20)
- **Why:** ADR-012's acceptance evidence: bars built from ticks agree with what the chart shows.
- **Scope:** service aggregation (1m and up) from catalog ticks; property tests against provider bars.
- **Spike done on crypto (D39, 2026-12-22):** 33.45M Binance BTCUSDT trades through the Nautilus catalog; all
  10,080 1m bars built from the read-back ticks equal Binance's klines (`d37-charting.md`, "Real development
  data"). Left for this issue: the product service path and equity data (A1 or A2).
- **Depends on:** A1 or A2 for equities. **Lane:** A. **Plan:** D38.

### A4. Dataset licence and provenance in the catalog; export filter and purge on licence end (#21)
- **Spike progress (2026-12-22):** dataset records, a use check per purpose (licence terms plus D39), MCP/CLI, and a
  dry-run purge plan; tests 15/15.
- **Spike progress (2026-12-23, branch feat/21-provenance):** records inside the Nautilus catalog (one JSON per
  dataset at `<catalog>/clipper-provenance/<data_type>/<instrument_id>.json`, outside Nautilus's `data/`, written
  by `binance_import.py`); the check enforced on every route that hands out a symbol's data (native market routes
  for CLI and MCP with a `purpose`, the webview's bars/indicators/trades, backtest jobs; 451 with the reasons); a
  purge that shows the plan and deletes only with `clipper data purge --confirm <plan id>`, inside the data root
  only, human only (MCP refused), logged. Massive-style 30-day rule as the test case. Tests: test_a4_export 45/45,
  test_a4_catalog 14/14 (fixture ticks, temp dirs), browser 101/101 with a made-up ended dataset. Left: the
  existing real Binance catalog has no record until the next import; the screenshot button is a local save
  (personal) and is not checked separately; purpose is declared by the caller (an agent could say "personal" and
  still publish); the licence table is hand-written (two real licences plus the test one).
- **Scope:** each dataset records provider, licence, plan and retrieval date; exports pass the D25 filter; a
  command lists and purges datasets whose licence ended (Massive-style 30-day rule as the test case).
- **Depends on:** none (can use fixtures). **Lane:** A. **Plan:** ADR-012, D25.

## Lane B: indicators

### B1. Volume delta and CVD on real trades (#22)
- **Spike done on crypto (D39):** exchange-flagged delta on real BTCUSDT trades in the chart. Left: equities with
  Lee–Ready on real quotes (Databento `tbbo`), and the product path.
- **Scope:** `vdelta`/`cvd` read classified real trades from the catalog when present; the synthetic tape stays
  for fixtures; the pane title names the source ("IEX trades", "consolidated trades").
- **Depends on:** A1 or A2. **Lane:** B. **Plan:** E07 (D37).

### B2. Session-anchored VWAP on real trading sessions (#23)
- **Spike progress (2026-12-22):** session calendars (continuous UTC day; US RTH and ETH with DST, weekends, NYSE
  2025–2026 holidays and early closes) drive VWAP and CVD resets; tests 19/19. Left: a real exchange calendar,
  real US sessions (needs A1/A2), anchors other than session (week, month, custom).
- **Scope:** VWAP resets at the instrument's session open from the exchange calendar (not the UTC day); regular vs
  extended hours option.
- **Depends on:** A1 (real sessions) and a calendar. **Lane:** B. **Plan:** E07 (D37).

### B3. Remaining alpha basics: WMA, Stochastic, volume MA (#24)
- **Spike done (2026-12-22):** service-computed with hand-value tests, drawn in the browser page. Left: product path.
- **Depends on:** none. **Lane:** B. **Plan:** E07.

### B4. Indicator style and visibility settings (#25)
- **Spike done (2026-12-22):** colours, width and hidden per indicator in the chart's workspace state; Styles menu,
  MCP `set_chart_styles`, CLI `--styles`; tests 19/19, browser-checked. Left: product path, per-line widths.
- **Scope:** colour, width, visibility per indicator line, stored in the chart's workspace state; MCP and CLI can
  set them.
- **Depends on:** none. **Lane:** B (with D). **Plan:** E07.

## Lane C: drawings

### C1. Productise the D37 basic drawings (#26)
- **Scope:** port the spike (`drawings.js`, `drawings.py`) into the product UI and service with the Epic 07 code
  structure; revisions and change log; MCP `list/create/change_drawing`; `clipper drawing`.
- **Done when:** the D37 browser test (23 checks) and native check pass against product code.
- **Depends on:** Phase 0 acceptance (product code). **Lane:** C. **Plan:** E07 (D37).

### C2. Drawing usability: magnet snap to OHLC, extended lines, undo/redo (#27)
- **Spike progress (2026-12-22):** magnet snap to OHLC (toolbar, Alt+M); per-window undo/redo under revision checks
  (no service history needed); extended line (`xline`); all browser-checked. Left: undo across windows if wanted.
- **Depends on:** C1. **Lane:** C. **Plan:** E07 basics (undo) / E10 (snap, extend) — maintainer to place.

### C3. Advanced drawings: vertical line, text, Fibonacci, channels, measure, long/short tool (#28)
- **Depends on:** C1. **Lane:** C. **Plan:** E10.
- **Spike progress (12-22):** vertical line (1 point), Fib retracement (2 points; levels 0, .236, .382, .5, .618,
  .786, 1 labelled with their prices) and parallel channel (3 points; the third sets the parallel's offset; filled,
  dashed middle line, selectable by clicking inside). Saved and synced like the others; CLI and MCP take the new
  kinds. Text notes (1 point; text validated: 1..200 printable characters, drawn on the canvas as text, never markup;
  placed with a small in-page form, not window.prompt) and a measure tool (two clicks: price change, percent, bars,
  time; shown, never saved; also announced for screen readers) and a long/short position (entry, target, stop by
  three clicks; target and stop must sit on opposite sides of the entry, checked on the page and by the service; green
  and red boxes labelled with distance and percent, reward-to-risk at the entry; a refused drag snaps back). Service
  tests 55/55. All of C3 now has a spike version; left: the product path (C1).

## Lane D: chart UI

### D1. Indicator pane sizing (#29)
- **Why:** with three or more own-pane indicators the panes shrink to about 40 px (native check 2026-12-22).
- **Scope:** minimum pane height, price pane share, user resizing persisted in the workspace.
- **Spike done (31403f1):** panes ≥ 90 px each while the price pane keeps 40%, shared equally past that; the chart
  is its own stacking context so separators can't cover menus. Dragged sizes (12-23): a separator drag saves the
  pane's share of the chart in the indicator's style (`height`, 0.05..0.6), so it survives a reload, syncs to other
  windows and goes into templates; the price pane keeps at least 25%; Styles → Reset pane sizes forgets them.
  Compared as shares, so a window resize is not taken for a drag. Browser-checked.
- **Depends on:** none. **Lane:** D. **Plan:** E07.

### D2. Pan/zoom headroom with indicators and drawings (#30)
- **Why:** median 40 FPS, p5 30.3 with five indicators and four drawings (software rendering); D26 floor is 30.
- **Scope:** split the cost (indicators vs drawings vs panes); fix the larger; rerun on the reference machine.
- **Spike progress (2026-12-22):** drawings cost nothing measurable; jagged indicator lines do. Min/max thinning
  zoomed out: five indicators about 11.6 → 17.5 FPS with 10k bars shown. **Found:** the benchmark showed at most
  about 2,640 bars (library `minBarSpacing` 0.5 px); fixed, and with 10k really shown the plain chart is about
  27 FPS in software rendering. Left: candles and volume at 7+ bars per pixel, and the reference-machine rerun.
- **Spike progress (2026-12-23):** candles aggregated when zoomed out (one OHLC bar per bucket, the other bars kept
  as whitespace so every bar stays on the time scale; legend, keyboard readout, crosshair and drawings on real
  bars; markers at their bucket within a pixel); volume stays max per bucket; the thinning level has hysteresis.
  Native shell, software rendering, 10k bars shown, 12 benchmarks each, load 7 to 40: plain 36 → 62.5 FPS median
  (p5 23 → 57), five indicators 23 → 33 (p5 17 → 23, still under 30 here). Browser checks added (aggregation,
  real-bar legend and readout inside a bucket, no re-set at a level boundary, full candles zoomed in). Left: the
  reference-machine rerun (the maintainer's desktop), and five indicators' p5 if it is under 30 there too.
- **Spike progress (2026-12-23, later):** the remaining five-indicator cost split: panes, grid, labels, price-scale
  autoscale and the delta histogram cost little; the lines' width costs most (WebKitGTK/Skia, software: a line
  wider than 1 px is outlined and filled, several times a 1 px line; 1.5 and 2 px the same; smooth lines too, not
  only RMI; half the points per line did nothing on its own). Zoomed out (thinned), lines up to 2 px are now drawn
  1 px wide, chosen widths back zoomed in, wider (bold) lines keep theirs; values untouched. Native, 6 benchmarks
  each, alternated, load 13-19: five indicators 26.7 → 45.5 FPS median, p5 20.8 → 35.7 (lowest 33.3), plain
  unchanged at 62.5. Picture: thinner lines and a less filled RMI band when zoomed out (4.4% of pixels at 10% fuzz).
  Evidence: `evidence/d37-native/fps-split-2026-12-23-indicators/README.md`. Browser checks added (1 px zoomed
  out with exact points, a 3 px line kept, widths back zoomed in). Left: the reference-machine rerun; compare lines
  (also 1.5 px) not changed; maintainer: is the zoomed-out 1 px picture acceptable, and is 2 px the right cut-off.
- **Depends on:** none. **Lane:** D. **Plan:** E07, D26.

### D3. Symbol search backed by the catalog (#31)
- **Spike progress (2026-12-22):** search endpoint, MCP `search_symbols`, CLI `market search` over fixtures and real
  files; tests 13/13. Left: the page's search box, the Nautilus catalog's instruments as the source.
- **Spike progress (2026-12-23, feat/31-search):** the catalog's instruments are search entries: every Nautilus
  catalog under `CLIPPER_REAL_DATA` is read from its on-disk layout (instrument class and id from
  `data/<class>/<id>/`, each dataset's first and last time from its file names), not by importing Nautilus (the
  service has neither Nautilus nor pyarrow); provider and licence come from the catalog's provenance records. One the
  service has bars for is one entry with both sources; one it has none for is listed as not chartable. The page's
  box is a keyboard-first combobox: type to filter (150 ms debounce, older replies dropped), Up/Down, Enter opens
  through the chart's revisioned state, Escape closes; each result shows symbol, name, kind, venue, source and
  licence, as text only; the result count is announced. Tests: service 29/29 (two tiny catalogs written by
  NautilusTrader 2.0.0rc9 in a temp dir), browser suite 157/157 (15 search checks).
  Left: instrument details (base and quote currency, precision, so a currency pair can be told from FX) need a
  Parquet reader in the service; charting a catalog-only instrument needs bars built from its catalog data (A1/A2);
  no native-shell check (the box draws nothing on the chart).
- **Depends on:** A1 or A2 for real symbols (works on fixtures meanwhile). **Lane:** D. **Plan:** E07.

### D4. Compare / overlay a second symbol (percent scale) (#32)
- **Spike done (2026-12-22):** up to three symbols in percent, in the chart's workspace state; Compare menu, MCP
  `set_chart_compare`, CLI `--compare`; browser-checked. Left: product path, compare on real data with gaps.
- **Spike progress (2026-12-23):** gaps: the compare line breaks where the compared symbol has no bar (no segment
  across the gap), keeps only bars both symbols have, and meets the main series at the first common visible bar
  (an invisible anchor point, because the library measures each series from its own first visible bar). Browser-
  checked both ways with the synthetic SYNU (sessions) and SYNA (24/7), pixels included. Left: product path; a
  manual look on real data (dev only, never committed).
- **Depends on:** none. **Lane:** D. **Plan:** E07.

### D5. Session breaks and extended-hours shading (session-highlighting plugin) (#33)
- **Spike progress (2026-12-23):** built against the B2 calendars and SYNU (now 300 days, so both 2026 US DST
  changes are in its history). Every bar response lists the calendar's sessions over its bars (`sessions.days`,
  UTC; regular hours inside the extended session), and MCP `get_bars` / `clipper market bars` carry them with ISO
  times. The page draws them with a series primitive behind the bars: a dashed line at each session open, extended
  hours tinted, hatched and labelled Pre/Post, the legend naming the hovered bar's session; culled to the visible
  range by binary search, no per-frame allocation (about 0.03 ms a frame with 10,000 1m bars visible, headless).
  Shading is by bar index, so it stays on the same bars in every time zone (browser-checked in New York and Tokyo
  across 2026-03-08, and the 11-27 early close). None on daily bars, none (shading) on continuous symbols, and left
  out when zoomed out past 12 px a session. Per-chart setting `sessions: {breaks, shading}` in workspace state
  (migration, validation, merge), MCP `set_chart_sessions`, `clipper chart set --session-breaks/--session-shading`;
  the Sessions button and Alt+B set both (it was a per-browser preference before). Tests 40/40; 13 browser checks
  (suite 155/155); native screenshots and pan/zoom with marks on and off (no cost visible at the display cap,
  loaded host) in `evidence/d37-native/sessions-2026-12-23`. MCP `set_chart_sync` had lost its tool decorator in a
  merge; restored. Left: real US sessions and an exchange calendar (A1/A2, Epic 03; holidays typed in for 2025-2026
  only); after hours on early-close days are taken as 13:00-20:00 (to check against the venue); per-key toggles
  exist in state, MCP and CLI but the page has one button for both; the reference-machine FPS rerun.
- **Depends on:** real sessions (A1) and a calendar. **Lane:** D. **Plan:** E07 (ADR-009).

### D6. Time zone selection, countdown to bar close, light theme (#34)
- **Spike progress (2026-12-22):** light theme done (per-browser preference, Theme button, Alt+L), browser-checked.
- **Note (2026-12-22):** the chart library places day and month ticks in UTC, so a time-zone view means shifting
  every timestamp the page hands it (bars, indicators, drawings, crosshair sync, legend lookups) through one
  conversion; plan it as one change with tests, not a formatter tweak. The countdown needs live data.
- **Spike progress (2026-12-23):** time zone per chart (UTC, local, IANA) in workspace state, validated by the
  service, set from the zone menu, MCP `set_chart_timezone` and `clipper chart set --timezone`. One view-time layer
  in `chart.js` (per-bar offsets from Intl, so DST is right): day ticks land on local midnight across the 2026 US
  changes, a drawing placed in New York shows at the same bar in a Tokyo window, sync messages and saved data stay
  UTC. Daily bars are not shifted. Countdown to the bar's close on the wall clock, shown only while the last bar's
  period holds now (hidden on fixtures; the browser test sets the page's clock). Tests 24/24; 20 browser checks.
  Native check and FPS with a zone on done (12-23, `evidence/d37-native/timezone-2026-12-23/`: synced crosshair on one bar in New York, Tokyo and UTC windows; no measurable FPS cost). Left: on sub-hour
  timeframes the second pass of the hour repeated in November shows as the minute before 02:00; the countdown
  against a live feed (a new bar at the close) waits for live data; zone choices beyond the menu's list are taken
  from the state but not offered.
- **Depends on:** none. **Lane:** D. **Plan:** E07.

### D7. Accessibility plugin and screen-reader pass (#35)
- **Spike progress (2026-12-23), the browser page only:** an automated audit and a chart accessibility layer.
  - **Audit:** axe-core 4.14.1 (MPL-2.0; taken from the local npm cache, sha512 checked, injected by the browser test
    through the debugger only, so the page and its CSP stay as they are; the test needs `AXE=<axe.min.js>` and
    skips the audit without it), WCAG 2.0-2.2 A/AA and best-practice rules, on the page closed, in the light theme,
    with each menu open on its own and with the bar table focused. Before: 3 serious (contrast of the pressed
    timeframe button, the footer credit in both themes; target size of the indicator checkboxes) and 4 moderate or
    minor (`role="toolbar"` on the header, which also took away its banner landmark; no level-one heading; content
    outside landmarks). After: no violation of any level. Fixed in `style.css`/`index.html`: the pressed timeframe
    button's white text now wins over the toolbar colour, the footer uses the muted colour, indicator rows are 24 px
    and the menu panel covers the toolbar row it hangs over, the header is a banner landmark (no toolbar role: it
    has no arrow-key navigation, so the role promised behaviour it did not have), a hidden `h1` names the chart.
  - **Own rules, where axe cannot judge:** the legend over the canvas (axe cannot see the background) is held to
    4.5:1 against the chart in both themes (dark key text was 4.47, light up/down colours 3.0; now darker in the
    light theme); the date input's inner fields had no focus outline; Escape in a menu reset the chart view and
    left the menu open. Now Escape closes the menu focus is in and puts focus on its button, the view kept; only
    one menu is open at a time (panels covered each other); every Tab stop shows an outline and Tab goes round the
    page (no trap). Menus stay native `details`/`summary` disclosures (expanded state exposed by the browser).
  - **Chart layer** (`chart.js`, `A11Y`, in the spirit of the Lightweight Charts accessibility plugin, not vendored:
    the plugin knows nothing of the D6 zone or the D2 merged candles). The chart's description (its
    `aria-describedby`, read when it takes focus): symbol, timeframe, chart type, zone with its abbreviation, bars on
    screen and their range in the zone, last close on screen and its change from the first open, high, low,
    indicators, compared symbols. A table of the bars on screen after the chart in Tab order, hidden visually until
    focused (then shown over the chart; Escape goes back to the chart): one row per bar up to 100 bars, beyond that
    100 rows of consecutive real bars (first open, highest high, lowest low, last close, total volume, indicators
    at the row's last bar), with indicator and compare columns. Description and table read `bars` (the service's
    bars, never the merged candles) and give times in the chart's zone (daily bars by date); they follow pans and
    zooms 400 ms after they settle. The keyboard readout now names indicators as spoken words (EMA 20, RSI 14,
    volume delta, Bollinger 20, 2 upper...), includes histogram lines (MACD hist) and compared symbols' values.
    Keyboard zoom (+/-) and scroll (Page Up/Down) on the chart, each read out as the new range. One writer for the
    live region: a message goes out once input pauses (150 ms) and at most once a second while it does not, so
    held arrows or zoom keys give one or two announcements (checked: 30 quick arrow presses give at most 3, 8 zoom
    presses at most 2, the last reading the final state); pointer pans and zooms announce nothing. The library's own layout table and canvases are
    `aria-hidden`, so a screen reader meets the layer, not empty cells.
  - **Tests:** 16 browser checks (with `AXE` set; 15 without): the audit, legend contrast, library hidden, the
    description on a New York chart, the grouped table on merged candles against the real bars, the per-bar table
    zoomed in with New York times, Tab to the table and back, keyboard zoom and scroll, throttling of arrows and zoom
    keys, indicator and compare values in the readout, pointer zoom silent, Escape in menus, one menu at a time,
    no keyboard trap, focus outlines. The suite: 158/158 with `AXE`, 157/157 without (no real data). Service suites
    unchanged (17 suites pass; no service change).
  - **Left:** a real screen reader. Nothing here was heard: Orca on WebKitGTK through AT-SPI is untried, and the
    vdesk runs with `NO_AT_BRIDGE=1`, so the native shell exposes none of this there. Whether WebKitGTK maps the
    description, the table and the polite region the way Chromium's tree does is the next check (an AT-SPI walk
    like `evidence/issue-12`'s listener, then Orca by ear on the real desktop). The `NO_AT_BRIDGE` decision stays
    with the maintainer (README, crash 1: not reproduced on the vdesk; turning the bridge off removes screen-reader
    access); this change does not touch it. Also left: the native-shell check on the virtual desktop and pan/zoom
    FPS with the layer on (not run; the layer does one timer reset per range change and its work after 400 ms
    quiet, so no cost is expected mid-gesture, but that is not measured); drawings on the canvas are reached only
    through the Drawings list (no spatial description); the sonification and "jump to the next high/low" keys of
    other chart a11y tools; the target-size result depends on the toolbar's wrap at the test's 1,400 px width.
    Nothing here changes chart state, so there is no MCP or CLI path to add.
- **Depends on:** none. **Lane:** D. **Plan:** E07 (ADR-009); the a11y bridge decision (`NO_AT_BRIDGE`) is open.

## Lane E: layouts and sync

### E1. Crosshair and time sync across charts and windows (#36)
- **Spike progress (2026-12-22):** crosshair sync by symbol across windows and timeframes over a BroadcastChannel,
  browser- and native-checked. Time sync (12-22): a "Sync time" toggle (per browser, off by default) moves every
  window with it on to the same time range on any symbol or timeframe; only a person's scroll or zoom is sent, at
  most once a frame, so applying one never echoes; browser-checked.
- **Spike progress (2026-12-23):** sync settings per chart in the workspace state (`sync`: link group, crosshair,
  time; partial changes merged), page link menu (A to D) and buttons, MCP `set_chart_sync`, CLI `chart set --link
  --sync-crosshair --sync-time`. Charts in one link group follow each other on any symbol; unlinked charts keep the
  old rules (crosshair by symbol, time with every unlinked chart that has Sync time on). The per-browser preference
  moves onto the first chart opened, once. Tests 24/24, browser suite 116/116, native check of time sync in linked
  and unlinked windows (`evidence/d37-native/timesync-2026-12-23/`). Left: product path; linking symbol changes too
  (TradingView-style symbol link) if wanted; how groups appear in saved layouts (E2).
- **Depends on:** none. **Lane:** E. **Plan:** E07 (0D workspace).

### E2. Saved layouts and chart templates (#37)
- **Spike progress (2026-12-22):** chart templates done (indicators and styles by name; page, MCP, CLI; revisioned),
  tests 18/18 and browser-checked. Left: saved layouts (dock tree, detached windows), which need the product shell.
- **Spike progress (2026-12-23):** saved layouts at spike level: the main window and its detached chart windows, each
  with its place and size and its chart's whole state (symbol, timeframe, chart type, indicators, styles, compare,
  timezone, sync, sessions) read from the workspace. Save, list, show, rename, delete (revisioned, logged under
  `layouts`); apply changes each chart that differs (one revisioned change per chart) and the shell's main window
  closes, opens and places windows to match. MCP `list_layouts`, `get_layout`, `save_layout` (windows omitted: what
  the shell has open), `apply_layout`; CLI `clipper layout ...`; page Layouts menu (keyboard, axe-clean). Shell:
  two main-window commands, `chart_windows` and `arrange_windows` (opening reuses the detach path). Tests 36/36,
  browser suite 211/211, native check (main + two detached windows saved, everything changed, applied: windows,
  places and charts restored, 0 px off; `evidence/d37-native/layouts-2026-12-23/`). Left (product): the dock tree
  (splits, tabs, sizes as fractions), layouts per monitor set and scale, a layout's own drawings and replay state if
  wanted, layout switching without closing windows that hold unsaved work, link groups across layouts (E1).
- **Scope:** named layouts (dock tree, detached windows, charts with indicators and styles); MCP `get/set_layout`.
- **Depends on:** none. **Lane:** E. **Plan:** E07.

### E3. Multi-chart grid in one window (#38)
- **Spike progress (2026-12-23):** a window shows 1 to 4 charts (single, 1x2, 2x1, 1x3, 3x1, 1+2, 2x2). The grid is
  workspace state of the window's own chart (`grid`: arrangement, cells; new column, migrated); the window's chart
  is cell 1 and each other cell is an ordinary chart with its own state, so symbol, timeframe, indicators, drawings,
  zone and E1 link groups work per cell unchanged; missing cells are made as copies of the window's chart; no grids
  in grids. Page: each cell is the whole chart page in a same-origin frame (`grid.js`), the window's page lays them
  out; keyboard F6 / Shift+F6 / Alt+1..4, the focused cell said in text; toolbar grid menu and grid bar; axe-clean.
  MCP `set_chart_grid`, CLI `clipper chart set --grid --cells` (one path); saved layouts keep the grid and its
  cells' states. Shell: `grid.js` embedded, CSP `frame-ancestors 'self'`, one bearer per window shared by its cells.
  Tests 48/48, browser checks 17 (suite all-pass with AXE), native check on the virtual desktop
  (`evidence/d37-native/grid-2026-12-23/`). FPS (1920x1080, load ~32): one chart 30.3 median / 19.2 p5; 2x2 with
  all four panning at once 18.2 / ~7 per chart (fails D26); 2x2 with one cell panning 62.5 / 43.5. Left: the product
  path (dock tree splits holding chart ids, sizes as fractions); one render loop for many charts if four synced
  charts must hold 30 FPS; one change feed per window; memory per cell not measured; detached windows with grids
  only lightly covered (same code, not natively checked).
- **Depends on:** E2. **Lane:** E. **Plan:** E07 docked; grids later.

## Lane F: research views

### F1. Backtest trade markers and strategy report on the chart (#39)
- **Scope:** markers from a real Nautilus backtest (not the spike's SMA cross); equity, drawdown, trade list.
- **Depends on:** Epic 02/03 backtests. **Lane:** F. **Plan:** E07 (Phase 3 core).
- **Progress (spike, 12-22):** markers from a real NautilusTrader 2.0.0rc9 BacktestNode run on real trades
  (`spikes/00c/realdata/nautilus_backtest.py`): Binance BTCUSDT `TradeTick`s from the catalog, 1m bars built by Nautilus
  (`LAST-INTERNAL`), a long-only EMA cross with market orders on a simulated cash venue with the 0.1% taker fee. Fills
  are grouped per order (a market order fills in pieces against the trades it meets); round trips carry P&L after
  both fees. The service shows them as that symbol's trade markers, placed on the bar each fill falls in, on every
  timeframe, named by engine and version (`tests/test_f1_markers.py` 6/6). Output is derived from Binance data, so it
  stays out of the repo (D39). Full week run (12-22 night, Dec 14 to 20): 10,079 Nautilus-built 1m bars, 376
  fills in 207 orders, 103 round trips, 13 wins, net -95.10 USDT after fees (a toy EMA 20/50 losing to the 0.1%
  fee, as expected), 52.9 s and 8.4 GiB peak. Equity (closed trades, a step per bar) in its own pane below the
  indicators, max drawdown in the summary (96.05 USDT over the week), and a trade list (newest 500; each button
  brings the trade's bar into view, moves the crosshair and reads the trade out); legend and keyboard readout show
  the equity at the bar. Same for the synthetic strategy. Left: the product path (Epic 02/03 run records, not a
  file beside the bars).

### F2. Tick replay for research (bar replay with ticks) (#40)
- **Depends on:** A1 or A2 (ticks), D38. **Lane:** F. **Plan:** later — maintainer to place.
- **Progress (spike, 12-23):** replay on the chart page (`shell/ui/replay.js`, Replay button or Alt+K). Pick the bar
  to start after with a click, or with the arrow keys and Enter (or Alt+K on the bar); the chart then shows only the
  bars up to it. Play/pause (Space), step one bar (.), step one tick batch (,: the next trades with one timestamp,
  on real data one aggressive order's fills), speed 1x to 100x or as fast as possible (+ and -). The forming bar is
  built in the page from the service's trades (open, high, low, close, volume, and the trades' delta and CVD, live);
  when it closes the page asks the service for that bar and its indicator values (`end` = the new forming bar) and
  checks its own bar, delta and CVD against them. Every bars, indicators and trades request in replay carries `end`,
  so nothing is computed past the clock; other indicators get a bar's value when it closes. A silence over 30
  minutes (a closed market) is skipped. The trades come from `GET /v1/replay/ticks` (webview, through the dev proxy)
  and `/v1/market/replay/ticks` (native: CLI `clipper market ticks`, MCP `get_replay_ticks`): a window of time in
  bounded batches (at most 20,000, a cursor for the rest), each trade with its aggressor side and chart bar, the
  bars' session flags, and where trading resumes after an empty window; the A4 licence check applies. Synthetic
  symbols replay their tapes (coarse coherent and sessioned bars from the 1m tapes; tape v2 now prints every bar's
  high and low, which v1 missed on about 10% of bars); real symbols a flat tick file made from the Nautilus catalog
  by `spikes/00c/realdata/replay_ticks.py` (beside the derived bars, never in the repo). Replay is per window and
  not saved in the workspace (a way of looking at the chart, like the crosshair; other windows and agents keep the
  chart's state of record). D6: the clock shows in the chart's zone and the forming bar goes through `vt`; D2: the
  merged candle holding the forming bar is rebuilt as it grows. Tests: `tests/test_f2_replay.py` 47/47 (bars and
  delta rebuilt from trades on five synthetic series and a made-up real file; batches and cursor; windows; the
  overnight gap; session flags; no look-ahead: bars, every indicator kind, HA, trade markers and trades before the
  clock unchanged when every later bar is replaced, and a deliberately leaking indicator is caught; routes, CLI,
  MCP), A4 inventory and MCP purpose checks extended; browser 20 checks (162/162 without real data, 164/164 with).
  Binance week, manual run (12-23, load about 30; counts and timings in `evidence/f2-replay/`): tick file of
  33,451,550 trades, all 10,080 minutes rebuilt equal to the derived bars, all seven daily bars equal from the
  service; in the page on 1m, 672 closes and on 1h 11 closes, every one equal to the service's (OHLCV, delta, CVD),
  page values equal a fresh service read (22,688 indicator values on 1m); 100x ran 500 replay seconds in 5.0 s;
  as fast as possible about 116k trades/s on 1m (66 bars/s) and 147k on 1h, bounded by the 20k-trade batches
  (about 120 ms each under that load); stepping one 1h bar (about 200k trades) about 1 s. Left: quotes (D38 has trades and quotes; only trades are replayed, as there
  are no real quotes yet); the native shell embeds `replay.js` but was not rebuilt or checked on the virtual
  desktop; D26 pan/zoom FPS with replay on not measured in the shell. (12-23 rest: the forming bar's other
  indicators, compare, trades and timeframe changes, below.)
- **Progress (spike, 12-23, rest; #40 follow-ups):** every indicator kind now has a live value on the forming bar,
  and Heikin Ashi a live forming HA bar. Choice: a service route (`GET /v1/replay/provisional`, native
  `/v1/market/replay/provisional`; `provisional.py`) rather than a second implementation in the page: fifteen kinds
  with their own seeds, warm-ups, Wilder smoothing, session calendars and the HA seed would have to be kept equal in
  JavaScript, and overview §3 has indicators computed in the service so agents and the chart agree. The page sends
  the forming bar's OHLCV (built from the trades up to the clock) with `end` = the forming bar; the service steps
  each indicator once from its own unrounded running state at the previous bar (running sums, averages and session
  totals, recorded by small `keep` hooks in the indicator code itself) in the same order of floating-point
  operations, O(period) a request (about 0.03 ms for eight kinds with the state cached, 1.9 ms including building
  it; load 46). Near the start of the data (`end` < 1,600, the warm-ups and seeds) it runs the indicator code over
  the closed bars plus the forming bar instead. Volume delta and CVD stay in the page (from the trades, as before).
  Tolerance zero: with the closed bar as the forming bar the step gives the same float as the closed series (no
  rounding in between; both are then rounded to 8 places by the same function), so the page checks equality with
  `===`: at every close it asks for the provisional values of the final forming bar together with the closed
  values and counts any difference (`prov_mismatches`, `ha_mismatches`). The page asks at most about seven times a
  second, one request in flight, the latest forming bar only, so the values may trail the candle by up to one
  request while playing fast. `GET /v1/replay/at` (native `/v1/market/replay/at`) says which bar a clock time is in
  on any symbol and timeframe (times only). Compare lines in replay: each compared symbol's bars closed by the clock
  (`end` = the bar the clock is in on that symbol), added at every close; the forming bar has no compare point
  until it closes; D6 view times. Trade markers, the trade list and the equity pane are read again with `end` =
  the forming bar at every close. A timeframe change keeps the replay: the new timeframe's bar the clock is in
  becomes the forming bar, rebuilt from its trades up to the clock (the clock does not move), and play resumes if it
  was playing; a symbol change still ends replay. Tests: `test_f2_replay.py` 86/86 (provisional equal to the closed
  value for every bar kind on seven series incl. the made-up real one, step and prefix methods, unrounded too; HA;
  a partial forming bar equals the indicator code over closed + that bar; refusals; cheap; `bar_at` on coherent,
  sessioned, real 15m and daily; no look-ahead extended to the provisional values, HA and `bar_at`, and a
  deliberately leaking step caught; both routes, MCP grant, proxy), A4 inventory 57/57 with the four routes.
  Browser (chart-976..984): live values for all 13 bar kinds equal to a fresh provisional read, equal at every close
  stepping and at 100x, HA, the prefix method near the start, compare growing and ending before the forming bar in
  New York, trades and equity re-read and growing, 1m -> 5m -> 1h (while playing) -> 1m on SYNM and 5m -> 1h -> 1d
  on SYNU with every close equal, a symbol change ends replay: 227/227 with `AXE` set without real data; with
  `CLIPPER_REAL_DATA` 228/229, the one failure an axe target-size finding on `#drawcolor` with the compare menu
  open (a drawing control, not touched here; not checked on the branch start). Binance week, manual run (12-23,
  load 16-23; `evidence/f2-replay/real-run-2026-12-23-rest.json`, counts and timings only): two pages on BTCUSDT 1m
  (8 and 7 indicators), 998 closes in all, 128 of them checked against the provisional values of the final
  forming bar (1,156 values) with no difference, no OHLCV, delta or CVD mismatch, a provisional request about
  10-16 ms through the dev proxy, every forming value present; 100x as before (about 2,500 trades/s); as fast as
  possible about 87-91k trades/s (47-49 bars/s, against 116k and 66 without the provisional requests);
  1m -> 15m -> 1h -> 1m keeps the clock with no anomaly; page values equal a fresh service read (55,022 and 45,018
  indicator values).
  Left: an MCP tool and CLI command for the provisional route (the route is there; agents read closed bars today);
  the compared symbols' own forming bars (they appear at the close); a compared symbol in a closed market shows its
  last bar only once the clock passes the next one; while playing fast the forming values trail the trades by up to
  one request.

---

**Can start now, without accounts or Phase 0 acceptance (spike level):** A4, B3, B4, D1, D2, D4, D6, E1.
**Need an account:** A1 (Alpaca), A2 (Databento), then A3, B1, B2, D3, D5, F2.
**Need Phase 0 acceptance (product code):** C1 and everything productised.
