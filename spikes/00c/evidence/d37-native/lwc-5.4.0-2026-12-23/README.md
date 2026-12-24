# Lightweight Charts 5.4.0 in the native shell, 2026-12-23 (D41)

Shell built from `feat/lwc-540` (vendored 5.4.0, npm integrity verified), sha256 `78ea581e0e411c1fed771b9ae4e4926a93f4d7a0dc412cbd3acfca940906e45a`,
virtual desktop :96, SYNM 1m, 10,000 bars, 3 rounds, host load 27-36 (busier than the 5.3.0 run at about 25).

| setup | median FPS (runs) | p5 FPS (runs) | 5.3.0 on 3958adf (median / p5) |
|---|---|---|---|
| plain | 62.5 [62.5, 62.5, 62.5] | 47.6 [41.7, 47.6, 55.6] | 62.5 / 50.0 |
| five indicators | 45.5 [45.5, 43.5, 52.6] | 34.5 [34.5, 28.6, 40] | 45.5 / 34.5 |

No measurable change from 5.3.0. Browser suite 252/252 with AXE set; all service suites pass.
