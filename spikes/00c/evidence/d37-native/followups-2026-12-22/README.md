# D37 follow-ups in the native shell (2026-12-22)

`spikes/00c/harness/d37_native2.sh` on virtual display :93 (Xvfb, software rendering; host load 10–17 from other
jobs). Everything is driven through the CLI against the desktop's own service; screenshots are cropped to the window.

| Shot | What it shows |
|---|---|
| `1-default.png` | SYNM 1h, EMA 20 and RMI 14,5 in their default look. |
| `2-styled.png` | `--styles`: EMA cyan at 4 px, RMI hidden (its pane goes; it stays on the chart's list). |
| `3-compare.png` | `--compare SYNA,SYNB`: price scale in percent, two lines labelled on the scale. |
| `4-xline-before-fix.png` | Extended line through two bars, out to both edges. **Bug:** the RMI pane came back on a percent scale (new panes take the price pane's right-scale options; RMI's pane was made while compare was on). |
| `4-xline.png` | Same after the fix (`applyScaleMode`: indicator panes always linear). |

Frame rate, SYNM 1m with 10k bars shown (`bench*.jsonl`, median / p5 FPS):

| Run | Plain | Two compare lines |
|---|---|---|
| Before fix (compare lines not thinned) | 40 / 27.0 | 23.3 / 16.4 |
| After fix (thinned like the other series) | 37.0 / 28.6 | 31.3 / 22.7 |

Both findings were added to the browser test (`d37_e2e.mjs`, 59/59). Builds: `build-0c-d37g` shell 7b970037 (before),
190d10fb (after). Undo/redo and the magnet are page logic with no WebKit-specific code; they were checked in Chromium only.
