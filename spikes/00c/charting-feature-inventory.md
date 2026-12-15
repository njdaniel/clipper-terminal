# Charting feature inventory: TradingView vs Clipper (0C spike), 2026-12-14

Purpose: list what a mature charting product offers, what Clipper's chart has today, what Lightweight Charts
5.3 (ADR-009) gives us, and where each feature lands in the plan. TradingView is the reference point because it
is what the maintainer uses; this is a feature survey, not a look-and-feel target. Product copy says
"professional charting", never "TradingView-style" (claude-review P2-6).

Sources: the TradingView feature set as known at mid-2026 (not re-verified feature by feature against
their site); Lightweight Charts 5.3.0 API and the official plugin catalog; overview §10, implementation plan
Epics 07 and 10.

Legend for **LWC 5.3**: *native* = built in; *plugin* = official plugin package; *primitive* = we draw it
with the series/pane primitives API; *service* = computed in the Clipper service (overview §3: indicators are
service-computed so the agent and the chart agree); *none* = needs our own UI around the chart.

Legend for **Plan**: **0C** = in the spike now; **E07** = Epic 07, Phase 3 alpha; **E10** = Epic 10, later
(advanced indicators and drawing tools); **later** = named in the plan's Later row; **out** = not planned.

## 1. Chart types

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Candles, OHLC bars, line, area, baseline, histogram/columns | candles + volume columns | native | E07 |
| Hollow candles, high-low, step line, line with markers | – | native options / custom series | E07 (cheap) |
| Heikin Ashi | – | data transform (service) | E07 (cheap) |
| Renko, Kagi, Point & Figure, Line break, range bars | – | custom series + service bricks | E10 |
| Volume footprint, TPO / market profile | – | custom series; needs tick/L2 data | out for alpha |

## 2. Price and time scales

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Linear / log / percent / indexed-to-100 scale | linear | native (4 modes) | E07 (cheap) |
| Auto-scale, lock scale, invert scale | auto | native (invert, autoScale) | E07 |
| Left + right scales, overlay scales | right + overlay (volume) | native | E07 |
| Countdown to bar close, last-price line | last-price line | primitive (countdown) | E07 |
| Session breaks, extended-hours shading | – | plugin (session-highlighting) | E07 (named in ADR-009) |
| Time zone selection | UTC | our formatter | E07 |
| Go-to date, date-range presets (1D, 5D, 1M, YTD…) | – | none (setVisibleRange) | E07 |

## 3. Panes, layouts and windows

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Separate indicator panes (RSI, MACD below price) | – | native (panes, new in v5) | E07 |
| Multi-chart grid layouts (2–16 charts per tab) | – | several chart instances | E07 docked, later grids |
| Detached windows on other monitors | yes (0C) | n/a (shell) | E07 |
| Sync symbol / interval / crosshair / time across charts | – | API events | E07 (workspace, 0D) |
| Saved layouts, chart templates | window positions only | none | E07 (workspace state) |

## 4. Data, legend and inspection

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Symbol search with exchange/type filters | fixed list | none | E07 (catalog-backed) |
| OHLC + change legend at crosshair, data window | – | crosshair events | E07 (cheap) |
| Compare / overlay another symbol (percent) | – | native (2nd series, percent scale) | E07 |
| Spread / ratio symbols (A/B, A-B) | – | service | later |
| Seconds, ticks, ranges, custom timeframes | 1m–1d | data only | E07 for custom minutes; ticks later |
| Watchlist, screener, news, calendar, fundamentals | – | none | out for alpha |

## 5. Indicators

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Built-in basics: SMA/EMA/WMA, VWAP, Bollinger, RSI, MACD, ATR, Stochastic, volume MA | SMA 20 (service) | service + line/histogram series | E07 (service-computed basics) |
| 100+ built-ins (Ichimoku, Supertrend, Keltner, Donchian, ADX, OBV…) | – | service | E10 |
| Indicator settings dialog, visibility, styles | – | none | E07 basics |
| Indicator-on-indicator, multi-timeframe inputs | – | service | E10 |
| Visible-range / session volume profile | – | custom primitive | E10 |
| Scripting language (Pine) + community scripts | – | n/a | out; Clipper's equivalent is Python strategies/indicators via the service and MCP |

## 6. Drawing tools and annotations

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Horizontal price line (user-set) | – | plugin (user-price-lines) | E07 (named in ADR-009) |
| Trend line, ray, horizontal/vertical line, rectangle, text | – | primitive (official plugin examples exist) | E10 |
| Fibonacci retracement/extension, channels, pitchfork, Gann | – | primitive | E10 |
| Measure / price-range / date-range, long/short position tool | – | primitive | E10 |
| Patterns (XABCD, H&S, Elliott), brushes, icons | – | primitive | out for alpha |
| Object tree, magnet snap, drawing sync across charts | – | none | E10 |

## 7. Backtesting, trading and alerts

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Trade markers (entries/exits) on the chart | – | native (createSeriesMarkers) | E07 |
| Strategy report: equity, drawdown, trade list, metrics | – | line/area series + our tables | E07 (Phase 3 core) |
| Bar replay (step through history) | – | data feed control | later (good fit for research) |
| Price / indicator alerts | – | service | later |
| Paper trading, order entry from the chart | – | primitives + service | later (paper sessions in plan) |
| Broker trading panel, DOM / depth | – | none | out for alpha |

## 8. General UX

| Feature | Clipper today | LWC 5.3 | Plan |
|---|---|---|---|
| Dark/light themes | dark | native options | E07 |
| Keyboard shortcuts (interval by typing, Alt+R reset…) | – | none | E07 |
| Screenshot / export image | – | native (takeScreenshot) | E07 (cheap) |
| Undo/redo, right-click menus | – | none | E07 basics |
| Accessibility (keyboard, screen reader) | – | plugin (accessibility) | E07 (named in ADR-009) |
| AI control of the chart | – | n/a | E07 via MCP (Clipper's differentiator, 0D) |

## Where Clipper differs on purpose

- Indicators come from the service, not the browser, so Claude/Codex over MCP see the same numbers the chart
  draws (overview §3, claude-review-2 P1-D5).
- No scripting language in the chart; strategies and custom indicators are Python, run by the service.
- Research first: backtest results, markers and reports are core; live trading and social features are not.

## Suggested first batch for the spike (cheap with LWC, no plan conflict)

1. Crosshair OHLC legend (symbol, O/H/L/C, change %, volume).
2. Chart-type switcher: candles / hollow / bars / line / area / Heikin Ashi.
3. Scale modes: linear / log / percent / indexed-to-100, plus auto-scale toggle.
4. Indicator panes: service-computed EMA, Bollinger, RSI and MACD in their own panes, with a simple picker.
5. Date-range presets and go-to date.
6. Trade markers from a synthetic backtest, ready for 0C's backtest runs.
7. Keyboard: type an interval, Esc to reset, screenshot.
