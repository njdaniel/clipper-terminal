# Charting feature inventory: TradingView vs Clipper (0C spike and D37), refreshed 2026-12-22

Purpose: list what a mature charting product offers, what Clipper's chart has today, what Lightweight Charts
5.3 (ADR-009) gives us, and where each feature lands in the plan. TradingView is the reference point because it
is what the maintainer uses; this is a feature survey, not a look-and-feel target. Product copy says
"professional charting", never "TradingView-style" (claude-review P2-6).

Sources: the TradingView feature set as known at mid-2026 (not re-verified feature by feature against
their site); Lightweight Charts 5.3.0 API and the official plugin catalog; overview §10, implementation plan
Epics 07 and 10; decisions D37 (alpha charting scope) and D38 (tick-level data).

**"Clipper today" is the prototype** in `spikes/00b/shell/ui` and `spikes/00b/src/clipper_spike` (branch
`spike/d37-charting`): throwaway code that informs Epic 07, on synthetic data, checked in a browser and, for D37,
in the native shell on a virtual desktop (2026-12-22). Product code starts after Phase 0 acceptance.

Legend for **LWC 5.3**: *native* = built in; *plugin* = official plugin package; *primitive* = we draw it
with the series/pane primitives API; *service* = computed in the Clipper service (overview §3: indicators are
service-computed so the agent and the chart agree); *none* = needs our own UI around the chart.

Legend for **Plan**: **0C** = in the spike now; **E07** = Epic 07, Phase 3 alpha; **E10** = Epic 10, later
(advanced indicators and drawing tools); **later** = named in the plan's Later row; **out** = not planned.
**D37** marks items D37 moved into alpha.

Changes since 2026-12-14: chart-type switcher, scale modes, date presets and go-to date, crosshair legend,
indicator panes with a picker and custom parameters, trade markers, keyboard interval entry, screenshots, and (D37)
RMI, VWAP, volume delta, CVD and four drawing tools with cross-window sync, MCP and CLI access.

## 1. Chart types

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Candles, OHLC bars, line, area, baseline, histogram/columns | candles, hollow, bars, line, area; volume columns | native | E07 |
| Hollow candles, high-low, step line, line with markers | hollow candles | native options / custom series | E07 (cheap) |
| Heikin Ashi | yes (service transform; `clipper market bars --ha`) | data transform (service) | E07 |
| Renko, Kagi, Point & Figure, Line break, range bars | – | custom series + service bricks | E10 |
| Volume footprint, TPO / market profile | – | custom series; needs tick data | E10 (was out; revisit, D38 makes ticks standard) |

## 2. Price and time scales

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Linear / log / percent / indexed-to-100 scale | all four | native (4 modes) | E07 (cheap) |
| Auto-scale, lock scale, invert scale | auto toggle | native (invert, autoScale) | E07 |
| Left + right scales, overlay scales | right + overlay (volume) | native | E07 |
| Countdown to bar close, last-price line | last-price line | primitive (countdown) | E07 |
| Session breaks, extended-hours shading | session breaks and extended-hours shading from the service's session marks (Sessions, Alt+B); SYNU trades only in US sessions (12-22) | plugin (session-highlighting) | E07 (named in ADR-009) |
| Time zone selection | UTC | our formatter | E07 |
| Go-to date, date-range presets (1D, 5D, 1M, YTD…) | 1D/5D/1M/3M/All, go-to date | none (setVisibleRange) | E07 |

## 3. Panes, layouts and windows

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Separate indicator panes (RSI, MACD below price) | yes, resizable; cramped with 3+ panes (to fix) | native (panes, new in v5) | E07 |
| Multi-chart grid layouts (2–16 charts per tab) | – | several chart instances | E07 docked, later grids |
| Detached windows on other monitors | yes (0C) | n/a (shell) | E07 |
| Sync symbol / interval / crosshair / time across charts | each chart follows the workspace; no crosshair/time sync | API events | E07 (workspace, 0D) |
| Saved layouts, chart templates | window positions and chart state in the workspace; chart templates (indicators and styles by name; page, MCP, CLI) (12-22) | none | E07 (workspace state) |

## 4. Data, legend and inspection

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Symbol search with exchange/type filters | search box, `/v1/symbols/search` with kind filter, MCP `search_symbols`, `clipper market search` (12-22) | none | E07 (catalog-backed) |
| OHLC + change legend at crosshair, data window | OHLC, change, volume and indicator values | crosshair events | E07 (cheap) |
| Compare / overlay another symbol (percent) | up to three symbols in percent, in chart state; menu, MCP, CLI (12-22) | native (2nd series, percent scale) | E07 |
| Spread / ratio symbols (A/B, A-B) | – | service | later |
| Seconds, ticks, ranges, custom timeframes | 1m–1d; SYNM timeframes aggregate from 1m | data only | E07 custom minutes; tick and range bars after real ticks (D38) |
| Real market data | none (synthetic only) | n/a | D38; free and paid sources in `docs/architecture/data-provider-check.md` |
| Watchlist, screener, news, calendar, fundamentals | – | none | out for alpha |

## 5. Indicators

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Built-in basics: SMA/EMA/WMA, VWAP, Bollinger, RSI, MACD, ATR, Stochastic, volume MA | SMA, EMA, Bollinger, RSI, MACD, ATR, VWAP with parameters (service); no WMA, Stochastic, volume MA | service + line/histogram series | E07 (service-computed basics) |
| 100+ built-ins (Ichimoku, Supertrend, Keltner, Donchian, ADX, OBV…) | – | service | E10 |
| RMI; volume delta and CVD (D37) | RMI; delta and CVD by Lee–Ready on a synthetic trade tape, bar estimate labelled apart | service | E07 (D37); real trades with D38 |
| Indicator settings dialog, visibility, styles | picker and custom parameters; colour, width and hide per indicator in chart state (Styles menu, MCP, CLI) (12-22) | none | E07 basics |
| Indicator-on-indicator, multi-timeframe inputs | – | service | E10 |
| Visible-range / session volume profile | – | custom primitive | E10 |
| Scripting language (Pine) + community scripts | – | n/a | out; Clipper's equivalent is Python strategies/indicators via the service and MCP |

## 6. Drawing tools and annotations

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Trend line, ray, horizontal line, rectangle (D37) | place, select, drag, delete, colour, width; keyboard list; synced across windows; MCP and `clipper drawing` | primitive | E07 (D37) |
| Horizontal price line (user-set) | covered by the D37 horizontal line | plugin (user-price-lines) | E07 (named in ADR-009) |
| Vertical line, text labels, extended lines | extended line (both ways) (12-22); vertical line and text not yet | primitive | E10 |
| Fibonacci retracement/extension, channels, pitchfork, Gann | – | primitive | E10 |
| Measure / price-range / date-range, long/short position tool | – | primitive | E10 |
| Patterns (XABCD, H&S, Elliott), brushes, icons | – | primitive | out for alpha |
| Object tree, magnet snap | drawings list; magnet snap to OHLC (Alt+M) (12-22) | none | E10 |

## 7. Backtesting, trading and alerts

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Trade markers (entries/exits) on the chart | from a synthetic SMA 10/30 backtest | native (createSeriesMarkers) | E07 |
| Strategy report: equity, drawdown, trade list, metrics | – | line/area series + our tables | E07 (Phase 3 core) |
| Bar replay (step through history) | – | data feed control | later (good fit for research) |
| Price / indicator alerts | – | service | later |
| Paper trading, order entry from the chart | – | primitives + service | later (paper sessions in plan) |
| Broker trading panel, DOM / depth | – | none | out for alpha |

## 8. General UX

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Dark/light themes | dark and light (Theme, Alt+L; per browser) (12-22) | native options | E07 |
| Keyboard shortcuts (interval by typing, Alt+R reset…) | type an interval; Alt+T/R/H/G tools; Delete, Esc | none | E07 |
| Screenshot / export image | yes | native (takeScreenshot) | E07 (cheap) |
| Undo/redo, right-click menus | drawing undo/redo per window under revision checks (Ctrl+Z, Ctrl+Shift+Z) (12-22); no right-click menus | none | E07 basics |
| Accessibility (keyboard, screen reader) | keyboard paths for drawings; arrow keys step bars with each bar read out (live region) (12-22); no screen-reader plugin yet | plugin (accessibility) | E07 (named in ADR-009) |
| AI control of the chart | symbol, timeframe, indicators, drawings over MCP and CLI | n/a | E07 via MCP (Clipper's differentiator, 0D) |

## Where Clipper differs on purpose

- Indicators come from the service, not the browser, so Claude/Codex over MCP see the same numbers the chart
  draws (overview §3, claude-review-2 P1-D5).
- No scripting language in the chart; strategies and custom indicators are Python, run by the service.
- Research first: backtest results, markers and reports are core; live trading and social features are not.

## Measured so far (native shell, virtual desktop, software rendering, 2026-12-22)

Pan/zoom on SYNM 1m, 10,000 visible bars: plain chart median 58.8 FPS (p5 35.7); with EMA, VWAP, RMI, volume delta,
CVD and four drawings, median 40 FPS (p5 30.3). D26's target is at least 30 FPS sustained. Splitting the cost
between indicators and drawings is the next measurement.

## Next

The 2026-12-14 "first batch" is done in the spike. Proposed issues for the rest:
[`feature-issues-draft.md`](feature-issues-draft.md) (filed as #18–#40).
