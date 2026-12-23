# D2 five-indicator split and line width, native shell, 2026-12-23

Same benchmark as `../fps-split-2026-12-23-candles/`: WebKitGTK shell (WebKitGTK 2.50.4) on a virtual desktop (Xvfb :94,
software rendering, device pixel ratio 1, 1280 px wide), SYNM 1m, scripted pan/zoom (`panZoomBenchmark`, 20 s,
10,000 requested visible bars), `spikes/00c/harness/d37_fps_split.sh <build> :94 <out> <rounds>` with `SETUPS`.
"Five indicators" is `ema:20,vwap,rmi:14:5,vdelta,cvd`: EMA and VWAP lines on the price pane, RMI line, volume
delta histogram and CVD line in three own panes. Shells built from this branch with `build-shell22.sh`, differing
only in `chart.js`; each run dir has its binary's `clipper-shell.sha256`. The host was shared and loaded (load
average recorded per benchmark in `bench.jsonl`, `loadavg_before`); numbers only compare within a block.

## 1. Split (base page, `split-base-1`, load 36-82)

Load was very high here (36 to 82), so only the shape is usable: on its own, RMI (an own pane with a dense,
jagged line) cost most; EMA, VWAP and CVD (smooth lines) each cost something; the volume-delta histogram least;
three own panes (RMI, delta, CVD) about as much as all five.

| Setup | Median FPS | p5 FPS | Load |
|---|---|---|---|
| no indicators | 52.8 | 28.4 | 48.6 |
| ema | 41.2 | 21.5 | 49.4 |
| vwap | 42.2 | 20.2 | 49.4 |
| rmi | 28.8 | 15.3 | 51.9 |
| vdelta | 45.9 | 19.6 | 57.0 |
| cvd | 41.0 | 19.1 | 61.0 |
| ema + vwap | 37.9 | 17.4 | 57.5 |
| rmi + vdelta + cvd | 23.9 | 6.2 | 54.3 |
| all five | 22.0 | 12.4 | 60.5 |

## 2. Headless Chromium (`headless/`)

In-page variants, fresh page each, interleaved (`exp.mjs`, `v1.json`..`v3.json`), with vsync off
(`--disable-gpu-vsync --disable-frame-rate-limit`) for v2/v3 so the frame rate is not quantised to 60/30/20:
hiding every indicator line gives back the plain chart's rate with all three panes still there; hiding the
histogram, turning the grid off, dropping the axis labels and titles, or fixing the panes' price scales
(no autoscale) change little. Line width is the lever: 1.5 px lines 38-43 FPS, 1 px 125-135, 2 px 40-43
(v2, load 25-30); halving the points per line (bucket 2k) 40 vs 30, quartering 56-63 vs 30, 1 px 91-102
(v3, load 45-50). The CPU profile (`profile-plain-all5.txt`) shows the time outside JS ("(program)", the
browser's own drawing), not in the library's JS.

## 3. Line width in the native shell (`split-widths-1`, `split-widths-2`, base page, widths set through the
chart's styles)

| Setup | Median FPS | p5 FPS | Load |
|---|---|---|---|
| five, lines 1.5 px (default) | 22.2-22.7 | 12.0-12.7 | 35-43 |
| five, lines 2 px | 21.3 | 7.9 | 41.0 |
| five, RMI 1 px, others 1.5 | 29.4 | 16.4 | 43.2 |
| five, EMA/VWAP/CVD 1 px, RMI 1.5 | 29.4 | 17.9 | 42.2 |
| five, lines 1 px | 38.5-40.0 | 18.2-24.4 | 38-40 |
| no indicators | 55.6-58.8 | 33.3-35.7 | 36-40 |

In WebKitGTK (Skia, software) every line wider than 1 px costs, the smooth ones too, not only the jagged RMI.

## 4. Variants (`var1-*`, all five, each shell twice, alternated v0, hair, hairkx2, kx2, v0, ...)

- `v0`: base page. `hair`: zoomed out (thinned), lines drawn 1 px wide. `kx2`: line buckets twice as wide (half
  the points), widths kept. `hairkx2`: both.

| Shell | Median FPS (median of 6; range) | p5 FPS (median of 6; range) | Load (mean; range) |
|---|---|---|---|
| v0 | 28.6 (24.4-30.3) | 20.6 (17.9-22.7) | 28.0 (19.4-38.9) |
| hair | 50.5 (43.5-62.5) | 35.8 (31.2-45.5) | 22.8 (18.6-27.4) |
| hairkx2 | 54.1 (43.5-58.8) | 38.5 (30.3-45.5) | 17.6 (14.2-22.2) |
| kx2 | 27.8 (25.6-28.6) | 18.8 (14.3-21.3) | 27.4 (24.7-29.6) |

Halving the points does nothing on its own; with 1 px lines it may add a little (at lower load, and the second
`hairkx2`/`kx2` runs overlapped a headless browser-suite run on the host), not enough to justify a coarser picture.
Kept: `hair` only.

## 5. Before/after (`final-*`, alternated v1, new, v1, new; 3 rounds each)

- `v1` (`f611b37a…`): branch head before the change. `new` (`07a0eb24…`): zoomed out, lines up to 2 px drawn 1 px
  wide (`chart.js` `fitWidth`, `THIN_HAIR_MAX`); wider lines keep their width; zoomed in, every line its chosen width.

| Setup | Shell | Median FPS (median of 6; range) | p5 FPS (median of 6; range) | Load (mean; range) |
|---|---|---|---|---|
| No indicators | v1 | 62.5 (62.5-62.5) | 51.3 (50.0-58.8) | 14.3 (11.4-15.7) |
| No indicators | new | 62.5 (58.8-62.5) | 50.0 (45.5-50.0) | 16.9 (15.0-19.5) |
| Five indicators | v1 | 26.7 (25.6-28.6) | 20.8 (20.0-21.3) | 14.9 (13.2-17.4) |
| Five indicators | new | **45.5** (43.5-47.6) | **35.7** (33.3-37.0) | 16.9 (15.0-19.3) |

Five indicators now clear D26's 30 FPS at p5 in every benchmark here (lowest 33.3), at load 15-19. Software
rendering on a loaded host, not the reference machine.

## Picture

Headless Chromium, 10,000 bars in 1,330 px (k = 8), price scales fixed: drawn (1 px) against the chosen widths
(1.5 px) differ in 4.4% of pixels at 10% fuzz (40,853 of 927,010). Side by side: same shapes and extremes; the
lines are thinner, and the dense RMI band is less filled (more of the background shows between the strokes).
Screenshots not kept (synthetic data; remade with `headless/look.mjs`).
