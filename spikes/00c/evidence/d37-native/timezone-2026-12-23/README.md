# D6 time zones in the native shell, 2026-12-23

Merged `spike/d37-charting` at b7214f4 (A4, D6, E1/D4 gaps, D2 candles), shell built with
`spikes/00b/build/build-shell22.sh`, virtual desktop :96, synthetic data only.

## Three zones side by side (`spikes/00c/harness/d37_tz_native.sh`)
Main window SYNA 1h in America/New_York, detached windows in Asia/Tokyo and UTC, zones set through the CLI
(`zones.txt`). A vertical line drawn by the CLI at 2026-11-30 00:00 UTC.
- `2-crosshair.png`: pointer on the New York window at **06 Oct '26 18:00** (EDT). The synced crosshair (same symbol,
  unlinked) sits on the same bar in the other two: UTC window **06 Oct '26 22:00**, Tokyo window **07 Oct '26 07:00**,
  all at price 173.34. Each time axis and legend reads its own zone (EDT, GMT+9, UTC). **PASS** (by eye).
- `1-zones-vline.png`: the vertical line shows at the right edge in all three. At 5,000 bars on screen that is not a
  sharp test of the bar it sits on; the browser suite checks the drawing's bar exactly across zones. The Tokyo window
  also shows a leftover crosshair at 18 Jun: most likely its own hover from when the window opened under the
  pointer before it was moved (the UTC window has none); not seen once the pointer moved (shot 2).

## Frame rate with a zone on (`CHART_TZ=... spikes/00c/harness/d37_fps_split.sh`)
SYNM 1m, 10,000 bars shown, UTC and America/New_York interleaved, two passes of three rounds each:

| zone, pass | plain median / p5 | five indicators median / p5 | load |
|---|---|---|---|
| UTC 1 | 62.5 / 58.8 | 37.0 / 29.4 | 12.6–14.6 |
| New York 1 | 62.5 / 58.8 | 34.5 / 27.0 | 11.1–11.5 |
| UTC 2 | 62.5 / 55.6 | 33.3 / 26.3 | 13.9–14.5 |
| New York 2 | 62.5 / 58.8 | 31.2 / 23.3 | 10.6–11.1 |

The zone costs nothing measurable on the plain chart (held at the display's 62.5). With five indicators the spread
between passes of the same zone (UTC 37.0 vs 33.3) is as large as the gap between zones, so no cost is shown; the
conversion runs when data is set, not per frame. The five-indicator p5 is under D26's 30 in every pass here (D2's
open item).
