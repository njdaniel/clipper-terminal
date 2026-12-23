# D37 frame-rate split and indicator thinning, native shell, 2026-12-22

WebKitGTK shell on a virtual desktop (Xvfb, software rendering, `LIBGL_ALWAYS_SOFTWARE=1`), SYNM 1m, scripted
pan/zoom (`panZoomBenchmark`, 20 s, 10,000 requested visible bars), `spikes/00c/harness/d37_fps_split.sh`.
The host was shared with other work (load average 10 to 17, recorded per run); compare setups within a run.

## 1. Capped runs (`run1-capped`, `run2-capped`; shell `f009a93a…`)

The page still had Lightweight Charts' default `minBarSpacing` (0.5 px), so the chart showed at most about
**2,640** bars (1,320 px wide), not 10,000. Medians of three rounds (run 1):

| Setup | Median FPS | p5 FPS |
|---|---|---|
| No indicators | 62.5 | 52.6 |
| Four drawings only | 62.5 | 52.6 |
| EMA 20 + VWAP (price pane) | 55.6 | 41.7 |
| RMI + Δ + CVD (own panes) | 43.5 | 33.3 |
| All five indicators | 37.0 | 28.6 |
| All five + drawings | 40.0 | 31.2 |

Drawings cost nothing measurable. Run 2 (one indicator at a time, noisier) puts the cost on jagged lines
(RMI, the Δ histogram, even one EMA cost 7 to 15 FPS; the smoother CVD line about 2).

## 2. 10,000 bars shown, thinning off vs on (`ab-*`)

`minBarSpacing: 0.05` lets the chart show the full 10,000 bars (the reports' `shown_bars_median` is 9,924 to
10,034). Thinning: zoomed out past 2 bars per pixel, each indicator line is drawn from every bucket's min and max
(bucket ≈ bars per pixel, a power of two) and each histogram from its largest bar; the legend reads the service's
values. Runs alternated off, on, off, on; medians of two rounds each:

| Setup | Off (run 1 / 2) | On (run 1 / 2) | p5 off → on |
|---|---|---|---|
| No indicators | 27.8 / 26.5 | 26.0 / 26.1 | 19–21 → 18–19 |
| EMA 20 + VWAP | 19.9 / 20.0 | 22.2 / 24.1 | 15 → 16–18 |
| RMI + Δ + CVD | 14.8 / 14.5 | 18.0 / 19.4 | 11–12 → 14–15 |
| All five | 11.4 / 11.8 | 17.2 / 17.9 | 9 → 13–14 |

Thinning lifts five indicators by about 50%. **With 10,000 bars shown even the plain chart is below the 30 FPS
floor here** (median about 27, p5 about 19): the 10,000 candles and the volume histogram are now the cost.
Software rendering on a loaded host is not the reference machine; #14 decides on the GPU machine, with the
benchmark that now really shows 10,000 bars.

## 3. Volume histogram thinned too (`vol-*`)

The volume histogram on the price pane is thinned like the indicator histograms (each bucket's largest bar).
Previous thinning build vs this one (shell `8cfe2fe9…`), alternated, medians of three rounds:

| Setup | Indicators thinned (a / b) | + volume thinned (a / b) | p5 |
|---|---|---|---|
| No indicators | 28.6 / 29.4 | 40.0 / 38.5 | 21–22 → 29–30 |
| All five | 18.5 / 19.2 | 22.7 / 22.2 | 15 → 17 |

With 10,000 bars shown, the plain chart is now about 39 FPS median and p5 about 30 in software rendering on a
loaded host; what remains is the 10,000 candles themselves.
