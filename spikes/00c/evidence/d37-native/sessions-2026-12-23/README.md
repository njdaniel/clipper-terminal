# Session breaks and extended-hours shading in the native shell (draft issue D5), 2026-12-23

`spikes/00c/harness/d5_native.sh <build> :98 <out>` on an Xvfb virtual desktop (software rendering), shell built
from `feat/33-sessions` (sha256 in `clipper-shell.sha256`). Synthetic data only (SYNU: US-style sessions, 04:00-20:00
New York with regular hours 09:30-16:00 on NYSE trading days; SYNA: 24/7). Every chart change went through the CLI
(`clipper chart set main ... --timezone ... --session-breaks on|off --session-shading on|off`, the agents' path;
replies in `set-*.json`). Two range presets (1M, 5D) were clicked with XTest on the virtual display only. Screenshots
cropped to the window. Host load 15 to 18 (1-minute average, in `bench.jsonl`); the headless browser suite was also
running during part of the benchmark.

- `0-synu-1h-all-history.png`: the whole SYNU 1h history (Feb to Dec, about 0.4 px a bar): no breaks and no
  shading, by design: below 12 px a session or 3 px an extended-hours run they are left out (a sliver per day only
  greyed the chart in the first run).
- `1-synu-1h-newyork.png`: 1M preset, New York. Extended hours hatched and tinted, a dashed line at each 04:00
  open; day ticks on New York midnight. On 27 Nov (early close) the unshaded part is shorter (09:30-13:00). Legend:
  "Session After hours" for the last bar.
- `2-synu-1h-tokyo.png`: the same range in Tokyo: the same bars shaded (the zone moves the axis labels by 14 h, not
  the shading); legend "GMT+9".
- `3-synu-5m-newyork.png`: 5D preset, 5m: Fri 27 Nov (pre 04:00-09:30, regular to 13:00, after hours 13:00-20:00),
  weekend gap, Mon 30 Nov; runs wide enough carry "Pre" / "Post" labels (not colour alone).
- `4-synu-5m-breaks-only.png`: `--session-shading off`: breaks stay, no shading, no "Session" in the legend.
- `5-syna-15m-continuous.png`: SYNA (24/7): no shading (no regular hours); session breaks are the UTC days.
- `6-synu-1d-none.png`: 1d: nothing drawn.
- `browser-d5-*-march.png`: from the headless browser suite (d37_e2e.mjs, D5 block), SYNU 1h around the
  2026-03-08 DST change in New York and in Tokyo.
- `market-bars-synu-1h.json`: what an agent reads (`clipper market bars SYNU 1h --json`): the sessions with ISO
  times, regular hours inside the extended session.

Frame rate (`bench.jsonl`; `panZoomBenchmark`, 20 s, SYNU 1m, 50,000 loaded, about 10,000 visible), marks on and
off alternated:

| Run | Marks | Load before | Median FPS | p5 FPS | Bars shown |
|---|---|---|---|---|---|
| on-1 | on | 16.0 | 55.6 | 35.7 | 10,088 |
| off-1 | off | 17.6 | 62.5 | 52.6 | 10,331 |
| on-2 | on | 16.3 | 62.5 | 52.6 | 10,309 |
| off-2 | off | 15.5 | 62.5 | 47.6 | 10,307 |

Three of four runs sit at the display cap (62.5); on-1, the first after the timeframe change, is lower in median
and p5 and on-2 matches the off runs, so no cost from the marks is visible at this precision (two runs each, loaded
host, software rendering). The browser suite times the primitive's own draw at about 0.03 ms a frame with 10,000
1m bars visible (headless Chromium). Not the reference machine.
