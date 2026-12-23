# D2 candles aggregated per bucket, native shell, 2026-12-23

WebKitGTK shell on a virtual desktop (Xvfb :94, software rendering), SYNM 1m, scripted pan/zoom
(`panZoomBenchmark`, 20 s, 10,000 requested visible bars, about 7 to 9 bars per pixel),
`SETUPS="plain= all5=ema:20,vwap,rmi:14:5,vdelta,cvd" spikes/00c/harness/d37_fps_split.sh <build> :94 <out> 3`.
Two shells built from this branch with `spikes/00b/build/build-shell22.sh`, differing only in the page:

- `base` (`de97f11d…`): the page before this change (indicator lines and volume thinned, every candle drawn).
- `new` (`a77e9bb4…`): candles aggregated per bucket when zoomed out (`chart.js` `thinMain`): one OHLC bar per
  bucket of k bars (first open, highest high, lowest low, last close), the other bar times kept as whitespace;
  thinning level with hysteresis.

Runs alternated base, new, base, new, base, new, base, new (`measure.log`), three rounds of each setup per run,
so 12 benchmarks per setup and shell. The host was shared and loaded: load average 6.5 to 39.5, recorded per
benchmark in `bench.jsonl` (`loadavg_before`). Pooled over the four runs:

| Setup | Shell | Median FPS (median of 12; range) | p5 FPS (median of 12; range) | Load (mean) | Bars shown (median) |
|---|---|---|---|---|---|
| No indicators | base | 36.4 (21.7–41.7) | 23.5 (9.8–31.2) | 16.1 | 9,997 |
| No indicators | new | **62.5** (58.8–62.5) | **57.2** (31.2–58.8) | 18.4 | 10,304 |
| Five indicators | base | 22.7 (15.2–23.3) | 16.8 (6.9–18.2) | 17.1 | 9,995 |
| Five indicators | new | **32.8** (23.3–37.0) | **23.4** (14.1–31.2) | 19.0 | 9,996 |

The plain chart now runs at the display's frame rate (about 60 FPS is the cap here) instead of about 36; five
indicators go from about 23 to 33 median (p5 17 → 23). The runs at the lowest load (base-3/base-4 at load 10–12,
new-3/new-4 at 7–14) agree: plain 36–39 → 62.5, five indicators 23 → 30–37. Five indicators' p5 is still below
D26's 30 here; with candles and volume now cheap, the remaining cost is presumably the indicator series and their
three panes (already thinned; not split further today).
`shown_bars_median` for the new plain shell is about 3% above 10,000 in every run (not explained: in headless Chromium
with the change, ranges past both ends are honoured exactly; it means slightly more bars drawn, not fewer). Software rendering on a loaded host is not the reference
machine; the reference-machine rerun is left (#14 machine, the maintainer's desktop).

Visual check (headless Chromium, 10,000 bars in 1,330 px, k = 8, price scale fixed): the aggregated and full
pictures of the price pane differ in 1.7% of pixels at 10% fuzz (14,368 of 864,500); side by side they show
the same shape and the same highs and lows by eye, the differences being single-pixel colours inside the candle
band (a bucket has one colour where the full picture mixes its bars). Screenshots not kept.
